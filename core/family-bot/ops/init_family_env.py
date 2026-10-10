"""Create the private family deployment environment from stdin once."""

from __future__ import annotations

import os
import re
import secrets
import sys
from pathlib import Path


def main() -> None:
    release = Path(sys.argv[1]).resolve(strict=True)
    admin_ids = sys.argv[2]
    expected_parent = Path("/opt/balagan/deployments")
    if release.parent != expected_parent or not release.name.startswith("family-"):
        raise ValueError("unexpected release directory")
    if not re.fullmatch(r"[0-9]+(,[0-9]+)*", admin_ids):
        raise ValueError("invalid admin IDs")
    token = sys.stdin.readline().strip()
    if not re.fullmatch(r"[0-9]{8,}:[A-Za-z0-9_-]{35,}", token):
        raise ValueError("invalid Telegram token format")
    key = secrets.token_urlsafe(48)
    lines = (
        f"BALAGAN_FAMILY_RELEASE_DIR={release}",
        f"BALAGAN_FAMILY_RELEASE_TAG={release.name.removeprefix('family-')}",
        f"BALAGAN_FAMILY_API_KEY={key}",
        f"BALAGAN_FAMILY_BOT_TOKEN={token}",
        f"BALAGAN_FAMILY_BOT_ADMIN_IDS={admin_ids}",
    )
    target = release / "family.env"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, ("\n".join(lines) + "\n").encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    print("family environment created")


if __name__ == "__main__":
    main()
