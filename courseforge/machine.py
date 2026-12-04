"""A stable name for this computer, so the record of changes can say where
each one was made."""
from __future__ import annotations

import json
import socket
from pathlib import Path


def machine(user_dir: Path) -> dict:
    """A stable name for this computer, so the record can say where a change came from.

    Kept outside the project folder on purpose. Inside it, copying the directory
    to a second machine would copy the identity with it, and both would claim to
    be the same one.
    """
    path = Path(user_dir) / "machine.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("id"):
            return saved
    except (OSError, json.JSONDecodeError):
        pass
    import secrets
    info = {"id": secrets.token_hex(6), "name": socket.gethostname() or "unknown"}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(info, indent=2), encoding="utf-8")
        tmp.replace(path)
        # Two processes starting for the first time at once would otherwise each
        # keep the id it invented, while only one of them is on disk. Read back
        # whichever won so they converge on the same answer.
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("id"):
            return saved
    except (OSError, json.JSONDecodeError):
        pass
    return info
