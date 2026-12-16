"""Find ansi or install a verified, private copy without changing the user's PATH."""

import fcntl
import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

VERSION = "0.11.0"
CHECKSUMS = {
    "aarch64-apple-darwin": "dd926c6906690fe2ecf3564efb3249f070e602ae7731a37ff966f968ff4b9cdf",
    "aarch64-unknown-linux-gnu": "f7f7e7b7ad3774418a3ee59644b51f5f53fd862c6ba5baeb690f3f0669e55679",
    "x86_64-unknown-linux-gnu": "8c211540872d9102d11ccc4a8e4905da248c5403304deb4ccd2db1ab4ff686aa",
}


BOOT = {
    "x86_64": "6b2fa727e47aade719cbf2639540f20dc0a990ee57f1cbc12fa1709a2f0971a4",
    "aarch64": "dd4396d0ba91754ac5b18ca8afb93a61d1428337ab6b19871d5b255172356aa0",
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


def network_rom(qemu):
    paths = subprocess.run(
        [qemu, "-L", "help"], check=True, capture_output=True, timeout=10
    )
    for line in paths.stdout.splitlines():
        rom = Path(os.fsdecode(line)) / "efi-virtio.rom"
        if rom.is_absolute() and rom.is_file() and os.access(rom, os.R_OK):
            return True
    return False


def check_kvm():
    try:
        with open("/dev/kvm", "rb+", buffering=0) as device:
            if fcntl.ioctl(device, 0xAE00) != 12:
                raise ValueError("Unsupported KVM API version.")
    except PermissionError:
        raise ValueError("Join the kvm group and sign in again before setup.") from None
    except OSError:
        raise ValueError(
            "KVM unavailable. Enable hardware or nested virtualization and check /dev/kvm."
        ) from None


def check_host():
    if target().endswith("darwin"):
        if not shutil.which("vfkit"):
            raise ValueError("Install vfkit with brew install vfkit.")
        if (
            subprocess.run(
                ["/usr/sbin/sysctl", "-n", "kern.hv_support"],
                check=True,
                capture_output=True,
                timeout=10,
            ).stdout.strip()
            != b"1"
        ):
            raise ValueError(
                "Hardware virtualization is unavailable. Run directly on an Apple Silicon Mac."
            )
    else:
        check_kvm()
        arch = target().split("-")[0]
        qemu = shutil.which(f"qemu-system-{arch}")
        if not qemu:
            pkg = "qemu-system-x86" if arch == "x86_64" else "qemu-system-arm"
            raise ValueError(f"Install {pkg} with your package manager.")

        if arch == "aarch64" and not network_rom(qemu):
            raise ValueError(
                "Missing efi-virtio.rom. On Ubuntu run sudo apt-get install ipxe-qemu and repeat setup."
            )


def compatible(path):
    try:
        version = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
        return version == f"ansi {VERSION}"
    except (OSError, subprocess.SubprocessError):
        return False


BINARIES = ("ansi", "ansi-runtime", "ansi-acp", "ansi-shell-guest")
GUEST = ("vmlinuz", "initramfs.cpio.gz")


def download(destination, *, boot=False):
    triple = target()
    arch = triple.split("-")[0]
    archive = (
        f"ansi-microvm-{arch}.tar.gz" if boot else f"ansi-{VERSION}-{triple}.tar.gz"
    )
    expected = BOOT[arch] if boot else CHECKSUMS[triple]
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
            if digest.hexdigest() != expected:
                raise ValueError(
                    "ansi checksum mismatch. No binaries installed. Retry setup."
                )
            stage = Path(tmp) / "bin"
            stage.mkdir(mode=0o700)
            with tarfile.open(bundle) as tar:
                for name in GUEST if boot else BINARIES:
                    member = tar.getmember(name)
                    if not member.isfile():
                        raise ValueError("Unexpected ansi release contents.")
                    with (
                        tar.extractfile(member) as source,
                        (stage / name).open("wb") as out,
                    ):
                        shutil.copyfileobj(source, out)
                    (stage / name).chmod(0o600 if boot else 0o700)
            if not boot and not compatible(stage / "ansi"):
                raise ValueError("The downloaded ansi version cannot run on this host.")
            stage.rename(destination)
        except (OSError, tarfile.TarError, KeyError) as exc:
            raise ValueError(
                "Could not install ansi. Check your connection and free space, then retry setup."
            ) from exc


def bundled():
    return Path(__file__).parent / "_host"


def boot_path():
    return root() / f"boot-{VERSION}-{target().split('-')[0]}"


def prepare_boot():
    directory = boot_path()
    if not directory.exists():
        print(f"Preparing verified ansi {VERSION} VM boot files…", flush=True)
        download(directory, boot=True)
    if not all((directory / name).is_file() for name in GUEST):
        raise ValueError(
            f"Incomplete VM boot files in {directory}. Restore the installation before continuing."
        )


def find_cli(install=False):
    target()
    directory = root() / f"ansi-{VERSION}"
    if bundled().is_dir():
        directory = bundled()
        if not all(
            os.access(directory / name, os.X_OK) for name in BINARIES
        ) or not compatible(directory / "ansi"):
            raise ValueError("Incomplete bundled ansi tools. Reinstall Assistant.")
        return str(directory / "ansi")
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
