"""Putting a finished file in place, on Windows as well as everywhere else.

Every state file here is written beside itself and then swapped in, so a
reader never sees half a file. On Windows that swap can be refused for a
moment ("Access is denied", WinError 5 or 32) when something else has the old
file open: an antivirus scan, the search indexer, a sync client, or this
app's own page reading it. It is not a real failure and it passes in a few
milliseconds, but unhandled it turned a job into an error about one time in
thirty when the same file was rewritten quickly.

`replace` is os.replace that waits and tries again a few times for exactly
that refusal, and raises what it got if it never clears.
"""
from __future__ import annotations

import os
import time

TRIES = 8                    # about 1.3 seconds in all before it is given up on
FIRST_WAIT_S = 0.01


def replace(src, dst, tries: int = TRIES) -> None:
    """Swap `src` into place as `dst`, trying again when Windows says the
    file is in use. Any other error, and the last refusal, are raised."""
    wait = FIRST_WAIT_S
    for attempt in range(max(1, int(tries))):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt >= tries - 1:
                raise
            time.sleep(wait)
            wait = min(wait * 2, 0.4)
