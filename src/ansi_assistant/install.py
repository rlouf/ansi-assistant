"""Find ansi or install a verified, private copy without changing the user's PATH."""

import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

VERSION = "0.10.1"
CHECKSUMS = {
    "aarch64-apple-darwin": "2f269e8adbc2502594368a00ba20cade57f3533d166eba85b45001a0816f4af3",
    "aarch64-unknown-linux-gnu": "5d126a9ebbc279e97def11e63a3b1a718b2857b0d52833b6993cd1a16005c2b6",
    "x86_64-unknown-linux-gnu": "98155488434caa2e21f8f838e6527be68531742da605ab6201799d382a3d0871",
}


def root():
    return Path.home() / ".local/share/ansi-assistant"


def target():
    cpu = platform.machine().replace("arm64", "aarch64")
    system = {"Darwin": "apple-darwin", "Linux": "unknown-linux-gnu"}.get(
        platform.system()
    )
    triple = f"{cpu}-{system}"
    if triple not in CHECKSUMS:
        raise ValueError(
            "Live mode needs Apple Silicon or Linux x86_64/arm64. Run ./ansi-assistant for the demo."
        )
    return triple


def check_host():
    if target().endswith("darwin"):
        if not shutil.which("vfkit"):
            raise ValueError(
                "Install vfkit with brew install vfkit or use --chat-only."
            )
    else:
        if not os.access("/dev/kvm", os.R_OK | os.W_OK):
            raise ValueError(
                "Enable KVM and check your kvm group membership, or use --chat-only."
            )
        arch = target().split("-")[0]
        if not shutil.which(f"qemu-system-{arch}"):
            pkg = "qemu-system-x86" if arch == "x86_64" else "qemu-system-arm"
            raise ValueError(
                f"Install {pkg} with your package manager or use --chat-only."
            )


def compatible(path):
    try:
        version = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
        return version == f"ansi {VERSION}"
    except (OSError, subprocess.SubprocessError):
        return False


def download(destination):
    triple = target()
    archive = f"ansi-{VERSION}-{triple}.tar.gz"
    url = f"https://github.com/rlouf/ansi/releases/download/v{VERSION}/{archive}"
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        bundle = Path(tmp) / archive
        digest = hashlib.sha256()
        try:
            with urlopen(url, timeout=45) as response, bundle.open("wb") as file:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    file.write(chunk)
            if digest.hexdigest() != CHECKSUMS[triple]:
                raise ValueError(
                    "ansi checksum mismatch. No binaries installed. Retry setup."
                )
            stage = Path(tmp) / "bin"
            stage.mkdir(mode=0o700)
            with tarfile.open(bundle) as tar:
                for name in ("ansi", "ansi-runtime", "ansi-acp", "ansi-shell-guest"):
                    member = tar.getmember(name)
                    if not member.isfile():
                        raise ValueError("Unexpected ansi release contents.")
                    with (
                        tar.extractfile(member) as source,
                        (stage / name).open("wb") as out,
                    ):
                        shutil.copyfileobj(source, out)
                    (stage / name).chmod(0o700)
            if not compatible(stage / "ansi"):
                raise ValueError("The downloaded ansi version cannot run on this host.")
            stage.rename(destination)
        except (OSError, tarfile.TarError, KeyError) as exc:
            raise ValueError(
                "Could not install ansi. Check your connection and free space, then retry setup."
            ) from exc


def find_cli(install=False):
    target()
    directory = root() / f"ansi-{VERSION}"
    for path in (directory / "ansi", shutil.which("ansi")):
        if path and compatible(path):
            return str(Path(path).resolve())
    if not install:
        raise ValueError(
            f"ansi {VERSION} is required. Run ./ansi-assistant setup or use the offline demo."
        )
    if directory.exists():
        raise ValueError(
            f"Check the incomplete installation at {directory} and move it aside before retrying."
        )
    print(
        f"Download ansi {VERSION} from GitHub, verify its SHA-256 and install in {directory}?"
    )
    if input("Continue [y/N] ").strip().lower() not in ("y", "yes"):
        raise ValueError(
            "Setup paused. Rerun setup to continue, or run ./ansi-assistant for the demo."
        )
    download(directory)
    return str(directory / "ansi")
