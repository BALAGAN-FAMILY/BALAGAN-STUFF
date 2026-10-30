"""Forced SSH command: receive named dumps only, no shell or arbitrary paths."""

import hashlib
import os
import re
import sys
import tempfile
import time
from pathlib import Path

DIRECTORY = Path("/var/backups/balagan-core")
RETENTION_DAYS = 7


def receive(command, stream, directory=DIRECTORY):
    match = re.fullmatch(
        r"put ((?:balagan|balagan_billing)-\d{8}T\d{6}Z\.dump) ([0-9a-f]{64})", command
    )
    if not match:
        raise ValueError("Unsupported backup command")
    os.umask(0o077)
    filename, expected = match.groups()
    digest = hashlib.sha256()
    fd, temporary = tempfile.mkstemp(prefix=".incoming-", dir=directory)
    try:
        size = 0
        with os.fdopen(fd, "wb") as output:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > 2 * 1024**3:
                    raise ValueError("Backup exceeds allowed size")
                output.write(chunk)
                digest.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        if digest.hexdigest() != expected or size == 0:
            raise ValueError("Backup checksum mismatch")
        os.replace(temporary, directory / filename)
        # Keep one week; restrict pruning to our exact database dump names.
        for item in directory.iterdir():
            if (
                re.fullmatch(
                    r"(?:balagan|balagan_billing)-\d{8}T\d{6}Z\.dump", item.name
                )
                and item.stat().st_mtime < time.time() - RETENTION_DAYS * 86400
            ):
                item.unlink()
        print("Backup received and checksum verified")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


if __name__ == "__main__":
    receive(os.environ.get("SSH_ORIGINAL_COMMAND", ""), sys.stdin.buffer)
