"""Enforce the public tree, identity, release and workflow rules on real Git objects."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from tools import BLOOD, CACHE, ROOT

WORKFLOW = ".github/workflows/verify.yml"
ALLOWED = re.compile(
    r"(?:[A-Za-z0-9_-]+\.md|\.gitignore|\.tool-versions|Dockerfile|Makefile|"
    r"\.githooks/(?:pre-commit|commit-msg|pre-push)|\.github/workflows/verify\.yml|"
    r"package\.(?:lock|blood)|workspace\.blood|src/[a-z_0-9]+\.blood|"
    r"docs/[a-z0-9-]+\.md|examples/[A-Za-z0-9_-]+\.(?:json|service|plist)|"
    r"(?:scripts|tests)/[a-z_0-9]+\.py)"
)
PRIVATE = re.compile(
    r"/(?:Users|home)/(?!runner/)[\w.-]+/|/(?:private/)?var/folders/|"
    r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2}\b|"
    r"\b[\w.+-]+@(?:gmail|outlook|icloud|hotmail|protonmail)\.[a-z]+\b|"
    r"\b(?:[a-z0-9-]+\.)+home\.arpa\b|-----BEGIN [\w ]*PRIVATE KEY-----",
    re.IGNORECASE,
)
NOREPLY = re.compile(r"(?:[a-z0-9_+.\[\]-]+@users\.noreply\.github\.com|noreply@github\.com)", re.I)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def scan(*args, data=None):
    command = [CACHE / "gitleaks/gitleaks", *args, "--redact", "--no-banner", "--no-color"]
    subprocess.run(command, cwd=ROOT, input=data, check=True)


def check_identity(mail):
    require(NOREPLY.fullmatch(mail), "Use a GitHub no-reply address for public commits")


def check_text(data):
    require(len(data) <= 512 * 1024 and b"\0" not in data, "Binary or oversized file")
    text = data.decode("utf-8")
    require(not PRIVATE.search(text), "Personal path, private network, private key or personal address detected")
    require(not any(ch in text for ch in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"),
            "Bidirectional control character detected")
    return text


def check_workflow(text):
    # Keep the trust boundary small. Only this one workflow and its fixed
    # hosted matrix are admitted. actionlint separately validates the YAML.
    for forbidden in ("pull_request_target", "workflow_run", "self-hosted", "secrets.",
                      "write-all", ": write", "id-token:", "continue-on-error", "uses: ./"):
        require(forbidden not in text, "Unexpected CI privilege, trigger or execution mode")
    require(text.count("permissions:") == 1 and "\npermissions:\n  contents: read\n" in text,
            "Workflow permissions must be read only")
    for key, allowed in {
        "runs-on": ["${{ matrix.os }}", "ubuntu-24.04"],
        "os": ["ubuntu-24.04", "ubuntu-24.04-arm", "macos-15"],
        "ref": ["${{ github.event.pull_request.head.sha || github.sha }}"],
        "persist-credentials": ["false"], "fetch-depth": ["0"], "needs": ["[verify]"]
    }.items():
        values = re.findall(r"^ +(?:- )?" + key + r": +(.+)$", text, re.M)
        require(values == allowed, f"Unexpected workflow field {key}")
    actions = re.findall(r"^ +(?:- )?uses: +([^ ]+)(?: +# .*)?$", text, re.M)
    require(len(actions) == text.count("uses:") == 2, "Unexpected CI steps")
    for action, name in zip(actions, ("checkout", "upload-artifact")):
        require(re.fullmatch("actions/" + name + r"@[a-f0-9]{40}", action), "Pin actions by commit")
    require("      - run: make ci\n" in text and "name: CrowdCI gate" in text and
            'run: test "$RESULT" = success' in text and "    if: always()" in text,
            "The required gate must fail if any matrix job fails")


def check_tree(entries, *, current=True):
    files = {}
    for mode, name, data in entries:
        require(ALLOWED.fullmatch(name), "Unexpected file in public source tree")
        require(mode == ("100755" if name.startswith(".githooks/") else "100644"),
                f"Unsafe or unexpected mode for {name}")
        require(not name.endswith(".local.json"), "Local configuration in public tree")
        files[name] = check_text(data)
    if not current:
        return
    check_workflow(files[WORKFLOW])
    for key in ["package.blood", "src/main.blood", "workspace.blood", "Makefile", "package.lock",
                "Dockerfile", ".githooks/pre-commit", ".githooks/commit-msg", ".githooks/pre-push"]:
        require(key in files, f"Missing required file {key}")
    version = re.search(r'version: "(\d+\.\d+\.\d+)"', files["package.blood"])
    require(version and f'VERSION: str = "{version.group(1)}"' in files["src/main.blood"],
            "Update package and binary versions together")
    require(f'toolchain: "{BLOOD}"' in files["workspace.blood"] and
            files[".tool-versions"].strip() == f"github:anomalyco/blood {BLOOD}" and
            f"blood-{BLOOD}" in files["Makefile"], "Inconsistent Blood toolchain pins")
    lock = files["package.lock"]
    require(lock.count('url: "https://github.com/anomalyco/blood.git"') == lock.count("LockedDep {") and
            lock.count(f'ref: "refs/tags/v{BLOOD}"') == 2 and
            len(set(re.findall(r'commit: "([0-9a-f]{40})"', lock))) == 1, "Unexpected package provenance")
    require(re.fullmatch(r"FROM gcr.io/distroless/base-debian13@sha256:[a-f0-9]{64}",
                         files["Dockerfile"].splitlines()[0]), "Pin the runtime image by digest")


def entries(tree):
    for line in git("ls-tree", "-r", "-z", tree).split(b"\0"):
        if not line:
            continue
        meta, name = line.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        require(kind == "blob" and mode in ("100644", "100755"), "Links and submodules are forbidden")
        yield mode, name.decode(), oid


def history():
    scan("git", "--log-opts=--all")
    messages = git("log", "--all", "-z", "--format=%ae%x00%ce%x00%B")
    for index, field in enumerate(messages.rstrip(b"\0").split(b"\0")):
        if index % 3 == 2:
            check_text(field)
        else:
            check_identity(field.decode())
    scan("stdin", data=messages)
    # Check removed files as well as today's tree. Read identical blobs once.
    seen = set()
    for tree in set(git("log", "--all", "--format=%T").decode().splitlines()):
        def changed():
            for mode, path, oid in entries(tree):
                key = mode, path, oid
                if key not in seen:
                    seen.add(key)
                    yield mode, path, git("cat-file", "blob", oid)
        check_tree(changed(), current=False)
    check_tree((mode, path, git("cat-file", "blob", oid)) for mode, path, oid in entries("HEAD"))


def verify_tree(tree):
    # Staged and unstaged edits can differ. Materialize exactly the tree about
    # to be committed or pushed, with no symlinks, filters or untracked inputs.
    files = [(mode, name, git("cat-file", "blob", oid)) for mode, name, oid in entries(tree)]
    check_tree(files)
    with tempfile.TemporaryDirectory(prefix="crowdci-check-") as tmp:
        base = Path(tmp)
        for mode, name, data in files:
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(int(mode, 8) & 0o777)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "MAKE"))}
        env["TOOL_ROOT"] = str(CACHE)
        subprocess.run(["make", "check"], cwd=base, env=env, check=True)


def main(args):
    if args == ["history"]:
        history()
    elif args == ["pre-commit"]:
        for key in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            check_identity(git("var", key).decode().split("<")[-1].split(">")[0])
        subprocess.run(["git", "diff", "--cached", "--check"], cwd=ROOT, check=True)
        scan("git", "--pre-commit", "--staged")
        verify_tree(git("write-tree").decode().strip())
    elif args[0] == "commit-msg":
        data = Path(args[1]).read_bytes()
        check_text(data)
        scan("stdin", data=data)
    elif args[0] == "pre-push":
        tips = {line.split()[1] for line in sys.stdin if line.strip()}
        history()
        for tip in sorted(tips):
            if set(tip) != {"0"}:
                verify_tree(tip)
    else:
        sys.exit("Unknown validation command")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except subprocess.CalledProcessError as error:
        sys.exit(f"Verification failed in {Path(error.cmd[0]).name} (exit {error.returncode})")
    except (ValueError, KeyError) as error:
        sys.exit(f"Public source policy failed. {error}")
