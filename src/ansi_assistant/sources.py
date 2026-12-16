"""Project Markdown overlays personal agents. Never follow repository symlinks."""

import hashlib
import os
import stat


def fingerprints(files):
    return {
        slug: scope + ":" + hashlib.sha256(raw).hexdigest()
        for slug, (scope, raw) in files.items()
    }


class Sources:
    def __init__(self, project, personal):
        self.local = project / ".ansi" / "agents"
        self.personal = personal / ".ansi" / "agents"

    def read(self):
        files = {}
        for scope, folder in (("local", self.local), ("global", self.personal)):
            if folder.is_symlink() or folder.parent.is_symlink():
                raise ValueError(f"Symlinks are unsupported in {folder}.")
            if not folder.exists():
                continue
            for path in sorted(folder.iterdir()):
                if path.suffix != ".md" or path.stem in files:
                    continue
                if len(files) >= 60:
                    raise ValueError("A workspace can hold up to 60 agents.")
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Expected a regular file at {path}.")
                with os.fdopen(
                    os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
                ) as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError(f"Expected a regular file at {path}.")
                    raw = stream.read(65537)
                if len(raw) > 65536:
                    raise ValueError(f"{path.name} exceeds 64 KiB.")
                files[path.stem] = scope, raw
        return files

    def apply(self, files, changes, write_atomic):
        """Write only changed definitions. Restore earlier writes if a later step fails."""
        self.local.mkdir(parents=True, exist_ok=True)
        for slug, content in changes.items():
            path = self.local / (slug + ".md")
            scope, original = files.get(slug, (None, None))
            if scope == "local":
                if path.is_symlink() or path.read_bytes() != original:
                    raise ValueError(f"{path.name} changed. Reload before saving.")
                if content is None:
                    path.unlink()
                else:
                    write_atomic(path, content)
            elif content is None:
                raise ValueError("Remove personal agents in ~/.ansi/agents/ directly.")
            else:
                with path.open("x", encoding="utf-8") as stream:
                    stream.write(content)
            yield path, original if scope == "local" else None, content
