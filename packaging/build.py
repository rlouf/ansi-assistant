"""Build relocatable archives from verified, unmodified native distributions (Python 3.12+)."""

import argparse
import gzip
import hashlib
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ansi_assistant.install import BINARIES, CHECKSUMS, VERSION, target

PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
PYTHON = {
    "x86_64-unknown-linux-gnu": "6a9e62dad033790aef722dbd370e0ce76ce17b73627ba3ae679f537049350b39",
    "aarch64-unknown-linux-gnu": "b6a41defec4975d94b4ff1950236e7383e5c02ba40ea48c9ec33c66087a35aab",
    "aarch64-apple-darwin": "2f11b8aa3726bdbd87dd9eb76568412faddf4f47e26913fa45d6a2e424972acd",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source(path, url, expected):
    if not path.exists():
        with urllib.request.urlopen(url, timeout=120) as stream, path.open("xb") as out:
            shutil.copyfileobj(stream, out)
    if digest(path) != expected:
        raise ValueError(f"Checksum mismatch: {path}")
    return tarfile.open(path)


def portable(info):
    info.mtime = 0
    info.pax_headers.clear()
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    if info.isfile() or info.isdir():
        info.mode = 0o755 if info.isdir() or info.mode & 0o111 else 0o644
    return info


def build(triple, cache, app):
    prefix = "https://github.com/"
    url = (
        prefix
        + f"astral-sh/python-build-standalone/releases/download/20261110/cpython-3.12.16%2B20261110-{triple}-install_only_stripped.tar.gz"
    )
    with source(cache / f"python-{triple}.tar.gz", url, PYTHON[triple]) as tar:
        tar.extractall(app, filter="data")
    python = app / "python"
    for folder in (
        "include",
        "share",
        "lib/pkgconfig",
        "lib/python3.12/ensurepip",
        "lib/python3.12/site-packages",
    ):
        shutil.rmtree(python / folder, ignore_errors=True)
    for entry in (python / "bin").iterdir():
        if entry.name not in ("python", "python3", "python3.12"):
            entry.unlink()
    package = python / "lib/python3.12/site-packages/ansi_assistant"
    shutil.copytree(
        ROOT / "src/ansi_assistant",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_host"),
    )
    host = package / "_host"
    host.mkdir()
    url = (
        prefix
        + f"rlouf/ansi/releases/download/v{VERSION}/ansi-{VERSION}-{triple}.tar.gz"
    )
    with source(cache / f"ansi-{triple}.tar.gz", url, CHECKSUMS[triple]) as tar:
        for name in BINARIES:
            member = tar.getmember(name)
            if not member.isfile():
                raise ValueError(name)
            tar.extract(member, host, filter="data")
            (host / name).chmod(0o755)
    (app / "bin").mkdir()
    shutil.copy(ROOT / "packaging/ansi-assistant", app / "bin")
    shutil.copy(ROOT / "LICENSE", app)
    shutil.copy(ROOT / "README.md", app)
    archive = ROOT / "dist" / (app.name + ".tar.gz")
    archive.parent.mkdir(exist_ok=True)
    with (
        archive.open("wb") as stream,
        gzip.GzipFile(
            filename="", fileobj=stream, mode="wb", mtime=0, compresslevel=5
        ) as zipped,
        tarfile.open(fileobj=zipped, mode="w") as tar,
    ):
        tar.add(app, arcname=app.name, filter=portable)
    checksum = f"{digest(archive)}  {archive.name}\n"
    archive.with_suffix(".gz.sha256").write_text(checksum)
    print(checksum, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=PYTHON, default=target())
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        cache = args.cache or Path(tmp)
        cache.mkdir(exist_ok=True, parents=True)
        build(
            args.target,
            cache,
            Path(tmp) / f"ansi-assistant-{PROJECT['version']}-{args.target}",
        )
