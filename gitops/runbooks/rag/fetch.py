"""Downloads the Python packages and the models into /cache, once, and checks them against pinned checksums.

The only part with internet access. Runs as a Job, so the pod that answers queries needs no way out.
To update: change url and sha256 together. For the packages, change requirements.txt, which holds their checksums.
"""
import hashlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

REQUIREMENTS = Path(__file__).with_name("requirements.txt")
# all-MiniLM-L6-v2, Apache 2.0, as published by Chroma.
MODELS = {
    "embedder": {
        "archive": ("https://chroma-onnx-models.s3.amazonaws.com/all-MiniLM-L6-v2/onnx.tar.gz",
                    "913d7300ceae3b2dbc2c50d1de4baacab4be7b9380491c27fab7418616a16ec3"),
        "members": {"onnx/model.onnx": "model.onnx", "onnx/tokenizer.json": "tokenizer.json"}},
}
# What the cache must hold. Changes with every pin, so a pod never starts with files of an older version.
VERSION = hashlib.sha256(REQUIREMENTS.read_bytes() + repr(MODELS).encode()).hexdigest()[:16]


def download(url: str, sha256: str, target: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as response, target.open("wb") as file:
        shutil.copyfileobj(response, file, 1024 * 1024)
    with target.open("rb") as file:
        actual = hashlib.file_digest(file, "sha256").hexdigest()
    if actual != sha256:
        target.unlink()
        sys.exit(f"{url}: checksum is {actual}, expected {sha256}")


def models(folder: Path) -> None:
    for name, spec in MODELS.items():
        (folder / name).mkdir(parents=True)
        archive = folder / f"{name}.download"
        download(*spec["archive"], archive)
        with tarfile.open(archive) as tar:
            for member, target in spec["members"].items():
                with tar.extractfile(member) as source, (folder / name / target).open("wb") as file:
                    shutil.copyfileobj(source, file, 1024 * 1024)
        archive.unlink()
        print(f"{name}: installed", flush=True)


def install(cache: Path) -> None:
    final = cache / VERSION
    if final.exists():
        print(f"{VERSION}: up to date")
        return
    new = cache / "new"
    shutil.rmtree(new, ignore_errors=True)
    models(new / "models")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir", "--no-deps", "--require-hashes",
                    "--only-binary", ":all:", "--target", new / "packages", "-r", REQUIREMENTS], check=True)
    new.rename(final)  # complete or not there at all
    for old in cache.iterdir():
        if old != final and old.name != "lost+found":
            shutil.rmtree(old, ignore_errors=True)
    print(f"{VERSION}: installed")


def wait(cache: Path, link: Path) -> None:
    """In the serving pod: wait for the Job, then point a fixed path at the version this code needs."""
    deadline = time.monotonic() + 600
    while not (cache / VERSION).exists():
        if time.monotonic() > deadline:
            sys.exit(f"{cache / VERSION} is missing, see the Job fetch")
        time.sleep(2)
    link.symlink_to(cache / VERSION)


if __name__ == "__main__":
    if sys.argv[1:] == ["wait"]:
        wait(Path("/cache"), Path("/run/rag/current"))
    else:
        install(Path("/cache"))
