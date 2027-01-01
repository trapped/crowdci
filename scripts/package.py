"""Package only the tested executable and upstream legal notices."""
import gzip
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

from tools import CACHE, ROOT, SHARED, machine, sha

BIN = ROOT / ".build" / "crowdci"


def verify_binary():
    data = BIN.read_bytes()
    if re.search(rb"/(?:home|Users)/(?!runner/)[A-Za-z0-9._-]+/|/(?:private/)?var/folders/|/root/\.", data):
        sys.exit("A local home directory or build path is embedded in the binary")
    if sys.platform == "darwin":
        paths = subprocess.check_output(["otool", "-L", BIN], text=True).splitlines()[1:]
        if not paths or any(not p.lstrip().startswith(("/System/Library/", "/usr/lib/")) for p in paths):
            sys.exit("Unexpected dynamic dependency")
        subprocess.run(["codesign", "--verify", BIN], check=True)
    else:
        info = subprocess.check_output(["readelf", "-d", BIN], text=True, env=dict(os.environ, LC_ALL="C"))
        libs = set(re.findall(r"NEEDED.*\[(.+?)\]", info))
        if "libc.so.6" not in libs or libs - {"libc.so.6", "ld-linux-x86-64.so.2", "ld-linux-aarch64.so.1"}:
            sys.exit(f"Unexpected dynamic dependencies {sorted(libs)}")


def contents():
    yield "crowdci", BIN
    blood = Path(os.environ.get("TOOL_ROOT", CACHE)) / "blood"
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "UNICODE-LICENSE.txt"):
        yield f"notices/blood/{name}", blood / name
    native = SHARED / "v1/pkgs/native"
    for name in ("LICENSE.aws-lc", "NOTICE.aws-lc", "LICENSE.argon2"):
        copies = list(native.glob(f"*/licenses/{name}"))
        if not copies or len(set(map(sha, copies))) != 1:
            sys.exit(f"Missing or ambiguous native notice {name}")
        yield f"notices/{name}", copies[0]


def package():
    version = re.search(r'version: "([0-9.]+)"', (ROOT / "package.blood").read_text()).group(1)
    if subprocess.check_output([BIN, "version"], text=True).strip() != f"crowdci {version}":
        sys.exit("Executable version does not match package.blood")
    verify_binary()
    host = machine().replace("x86_64", "amd64")
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    archive = out / f"crowdci-{version}-{host}.tar.gz"
    with archive.open("wb") as target, gzip.GzipFile(filename="", mode="wb", fileobj=target, mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w") as tar:
            for name, path in contents():
                data = path.read_bytes()
                mode = 0o755 if name == "crowdci" else 0o644
                output = out / host / name
                output.parent.mkdir(exist_ok=True, parents=True)
                output.write_bytes(data)
                output.chmod(mode)
                entry = tarfile.TarInfo(f"{host}/{name}")
                entry.mode, entry.size = mode, len(data)
                tar.addfile(entry, io.BytesIO(data))
    print(sha(archive), archive.name)


if __name__ == "__main__":
    package()
