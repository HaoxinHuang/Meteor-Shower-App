"""Put a finished file in its place.

Every result is written under a temporary name first and then renamed, so that a half-written file is never read.  Windows
refuses the rename ("[WinError 32] ... used by another process", or "[WinError 5] Access is denied") while another program has
one of the two files open.  A virus scanner or the search index opens a new file just after it was written, for a moment only.
So the rename is tried again for a few seconds before it counts as failed.
"""
import os
import time


def put(tmp, path, patience_s=8.0):
    """Rename tmp to path (an older file there is replaced); waits up to patience_s while another program holds a file."""
    t0, pause = time.monotonic(), 0.02
    while True:
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if time.monotonic() - t0 + pause > patience_s:
                raise
            time.sleep(pause)
            pause = min(2 * pause, 0.5)
