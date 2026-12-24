"""Downloads Claude Code and kubectl into /tools, as published, and checks them against pinned checksums.

To update: change version and sha256 together. For Claude Code, take the checksum of the npm tarball; for kubectl, the
.sha256 file next to the binary.
"""
import hashlib
import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

CLAUDE = "2.1.358"
KUBECTL = "v1.37.4"
TOOLS = {
    "claude": (f"https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-{CLAUDE}.tgz",
               "2da49c7c61ec87f27789f9f2e0cbd40b39a1dffa156f10df74c3e674cd83368a", "package/claude"),
    "kubectl": (f"https://dl.k8s.io/release/{KUBECTL}/bin/linux/amd64/kubectl",
                "dbb78632a3ce9f64c5dbe98bf4200d3063ef67f806745cdf95caf0e1497f4ca8", None),
}

CHUNK = 1024 * 1024


def install(target: Path) -> None:
    for name, (url, sha256, member) in TOOLS.items():
        stamp = target / f"{name}.sha256"
        if stamp.exists() and stamp.read_text() == sha256:
            print(f"{name}: up to date")
            continue
        # Through files, not memory: the archive and the binary in it are hundreds of MB, and the container has a limit.
        new, download = target / f"{name}.new", target / f"{name}.download"
        with urllib.request.urlopen(url, timeout=60) as response, download.open("wb") as file:
            shutil.copyfileobj(response, file, CHUNK)
        with download.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        if actual != sha256:
            download.unlink()
            sys.exit(f"{name}: checksum is {actual}, expected {sha256}")
        if member:
            with tarfile.open(download) as archive, new.open("wb") as file:
                shutil.copyfileobj(archive.extractfile(member), file, CHUNK)
            download.unlink()
        else:
            download.replace(new)
        new.chmod(0o755)
        os.replace(new, target / name)  # a run that has the old file open keeps it
        stamp.write_text(sha256)
        print(f"{name}: installed {url}")


if __name__ == "__main__":
    install(Path("/tools"))
