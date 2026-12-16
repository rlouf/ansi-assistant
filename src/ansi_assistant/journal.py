"""Read-only continuity checks for the pinned ansi journal schema."""

import sqlite3
from contextlib import closing

RESTORE = "Journal missing or mismatched. Stop Assistant and restore the matching state and sessions.sqlite backup. No message was resent."


def checkpoint(path, previous=None):
    if path.is_symlink():
        raise ValueError(RESTORE)
    if not path.exists():
        if previous:
            raise ValueError(RESTORE)
        return None
    info = path.stat()
    identity = [info.st_dev, info.st_ino]
    try:
        # Never create a replacement database. An event address commits to the
        # hash chain, so a valid restored backup may have a different inode.
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.execute("BEGIN")
            if previous:
                if "cursor" in previous:
                    row = db.execute(
                        "SELECT hex(entry_address) FROM journal_entries WHERE cursor=?",
                        (previous["cursor"],),
                    ).fetchone()
                    if not row or row[0] != previous["address"]:
                        raise ValueError(RESTORE)
                elif previous["file"] != identity:
                    raise ValueError(RESTORE)
            head = db.execute(
                "SELECT cursor, hex(entry_address) FROM journal_entries ORDER BY cursor DESC LIMIT 1"
            ).fetchone()
            if head:
                return {"cursor": head[0], "address": head[1]}
            return {"file": identity}
    except sqlite3.Error as exc:
        raise ValueError(
            "Cannot verify the ansi journal. Check the database and retry. Pending work is preserved."
        ) from exc
