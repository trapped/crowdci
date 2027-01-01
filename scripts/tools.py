"""Install verified build tools and isolate Blood's package cache from other projects."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
BLOOD = "0.0.30"
LEAKS = "8.30.1"
LINT = "1.7.12"
SHARED = Path.home() / ".cache" / "crowdci" / f"blood-{BLOOD}"
PINS = {
    # GitHub release assets, in Blood, Gitleaks and actionlint order.
    "linux-arm64": (
        "db755c912a1de54152ba1cb7bebcc0cf7266356416df4f29e650df3bae96a387",
        "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
        "325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6",
    ),
    "linux-x86_64": (
        "634709a5df3dcea0b6922ad6d48c426cfe92987f1457c4a13e678ab4915cf1ab",
        "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
        "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8",
    ),
    "macos-arm64": (
        "302e8fa1c7cdf15822870f8c4577eb7fd1f4796f06beedba6f545f2ac55007ed",
        "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
        "aba9ced2dee8d27fecca3dc7feb1a7f9a52caefa1eb46f3271ea66b6e0e6953f",
    ),
}


def machine():
    os_name = {"Darwin": "macos", "Linux": "linux"}.get(platform.system())
    arch = platform.machine().replace("aarch64", "arm64")
    name = f"{os_name}-{arch}"
    if name not in PINS:
        sys.exit(f"Unsupported development host {name}")
    return name


def packages():
    host = machine()
    system, arch = host.split("-")
    system = system.replace("macos", "darwin")
    yield "blood", f"anomalyco/blood/releases/download/v{BLOOD}/blood-{BLOOD}-{host}.tar.gz"
    cpu = arch.replace("x86_64", "x64")
    yield "gitleaks", f"gitleaks/gitleaks/releases/download/v{LEAKS}/gitleaks_{LEAKS}_{system}_{cpu}.tar.gz"
    cpu = arch.replace("x86_64", "amd64")
    yield "actionlint", f"rhysd/actionlint/releases/download/v{LINT}/actionlint_{LINT}_{system}_{cpu}.tar.gz"


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install(name, url, pin):
    dest = CACHE / name
    stamp = dest / ".verified"
    if stamp.is_file() and (dest / name).is_file() and stamp.read_text() == pin + sha(dest / name):
        return
    print(f"Installing {name} from {url.rsplit('/', 1)[1]}", flush=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        asset = Path(tmp) / "download"
        unpack = Path(tmp) / "unpacked"
        unpack.mkdir()
        subprocess.run(["curl", "-q", "--fail", "--silent", "--show-error", "--location",
                        "--proto", "=https", "--retry", "4", "--max-time", "300",
                        "-o", asset, "https://github.com/" + url], check=True)
        if sha(asset) != pin:
            sys.exit(f"Wrong SHA-256 for {name}")
        with tarfile.open(asset, "r:gz") as archive:
            for info in archive:
                path = Path(info.name)
                if path.is_absolute() or ".." in path.parts or not (info.isdir() or info.isreg()):
                    sys.exit(f"Unexpected member in {name}")
                if info.isdir() or (name != "blood" and path.name != name):
                    continue
                target = unpack / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o755 if info.mode & 0o111 else 0o644)
        if not (unpack / name).is_file():
            sys.exit(f"Missing binary for {name}")
        (unpack / ".verified").write_text(pin + sha(unpack / name))
        if dest.exists():
            shutil.rmtree(dest)
        unpack.rename(dest)


def setup():
    if sys.version_info < (3, 9):
        sys.exit("Python 3.9 or newer required")
    for tool in ("git", "curl", "cc", "make"):
        if not shutil.which(tool):
            sys.exit(f"Install {tool} before setup")
    if CACHE.is_symlink():
        sys.exit("Refusing symlinked .cache")
    CACHE.mkdir(exist_ok=True)
    for (name, url), pin in zip(packages(), PINS[machine()]):
        install(name, url, pin)
    blood = CACHE / "blood" / "blood"
    if BLOOD not in subprocess.check_output([blood, "--version"], text=True):
        sys.exit("Unexpected Blood version")
    lock = ROOT / "package.lock"
    original = lock.read_bytes()
    env = dict(os.environ, BLOOD_CACHE_DIR=str(SHARED))
    for flag in ([], ["--frozen", "--offline"]):
        subprocess.run([blood, *flag[:1], "pkg", "fetch", *flag[1:]], cwd=ROOT, env=env, check=True)
        if lock.read_bytes() != original:
            sys.exit("Unexpected change to package.lock. Check dependencies before continuing.")
    if (ROOT / ".git").exists() and os.environ.get("CI") != "true":
        subprocess.run(["git", "config", "--local", "core.hooksPath", ".githooks"], cwd=ROOT, check=True)


def clean(prune):
    # Never follow links out of the known generated tree.
    paths = [ROOT / ".build", ROOT / ".blood" / "build", ROOT / "dist",
             ROOT / "scripts" / "__pycache__", ROOT / "tests" / "__pycache__"]
    if prune:
        paths += [CACHE / key for key in ("blood", "gitleaks", "actionlint")] + [SHARED]
    for path in paths:
        if path.parent.is_symlink():
            sys.exit(f"Refusing a symlinked parent at {path.parent}")
        if path.exists() or path.is_symlink():
            print(f"Remove {path}")
            if os.environ.get("DRY_RUN") == "1":
                continue
            if path.is_symlink():
                path.unlink()
            else:
                shutil.rmtree(path)


if __name__ == "__main__":
    if sys.argv[1:] == ["setup"]:
        setup()
    elif sys.argv[1:] in (["clean"], ["prune"]):
        clean(sys.argv[1] == "prune")
    else:
        sys.exit("Use make setup, clean or prune")
