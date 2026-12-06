"""Persistent, per-operation diagnostics without collecting the process environment."""
from contextlib import contextmanager, redirect_stderr
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import uuid


class _Tee:
    def __init__(self, console, log):
        self.console, self.log = console, log

    def write(self, text):
        result = self.console.write(text)
        self.log.write(text)
        self.log.flush()
        return result

    def flush(self):
        self.console.flush()
        self.log.flush()

    def __getattr__(self, name):
        return getattr(self.console, name)


@contextmanager
def record_operation(root: Path, action: str, *, exe=None, host=None, runtime=None):
    if any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError("Redirected operation log directory: " + str(root))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    identifier = uuid.uuid4().hex
    path = root / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + identifier + ".log")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace", buffering=1) as log:
        log.write(json.dumps({"id": identifier, "action": action, "game": str(exe) if exe else None,
                              "host": host, "runtime": runtime,
                              "started": datetime.now(timezone.utc).isoformat()}) + "\n")
        print("Operation log: " + str(path), file=sys.stderr, flush=True)
        with redirect_stderr(_Tee(sys.stderr, log)):
            try:
                yield path
            except BaseException as error:
                log.write("FAILED: " + type(error).__name__ + ": " + str(error) + "\n")
                raise
            else:
                log.write("COMPLETED\n")
            finally:
                log.write("Finished: " + datetime.now(timezone.utc).isoformat() + "\n")
                print("Operation log: " + str(path), file=sys.stderr, flush=True)
                log.flush()
