import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansi_assistant import install


class InstallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_check_dependencies(self):
        with (
            patch.object(install, "target", return_value="aarch64-apple-darwin"),
            patch("shutil.which", return_value=None),
            self.assertRaisesRegex(ValueError, "vfkit"),
        ):
            install.check_host()
        with (
            patch.object(install, "target", return_value="x86_64-unknown-linux-gnu"),
            patch("builtins.open", side_effect=PermissionError),
            self.assertRaisesRegex(ValueError, "kvm"),
        ):
            install.check_host()

    def test_corrupted_download_is_removed(self):
        destination = self.root / "install"
        with (
            patch.object(install, "urlopen", return_value=io.BytesIO(b"damaged")),
            self.assertRaisesRegex(ValueError, "checksum mismatch"),
        ):
            install.download(destination)
        self.assertFalse(list(self.root.iterdir()))

    def test_reuse_installed_cli_without_downloading(self):
        with (
            patch.object(install, "root", return_value=self.root),
            patch.object(install, "download") as download,
        ):
            with patch.object(install, "compatible", return_value=True):
                self.assertEqual(Path(install.find_cli(install=True)).name, "ansi")
            download.assert_not_called()
