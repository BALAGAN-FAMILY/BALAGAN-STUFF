import hashlib
import importlib.util
import io
import os
import time
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "backup_receiver", Path(__file__).parents[1] / "ops" / "backup-receive.py"
)
receiver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receiver)


def test_receive_requires_safe_filename_and_matching_checksum(tmp_path):
    data = b"synthetic backup"
    filename = "balagan-20261006T120000Z.dump"
    digest = hashlib.sha256(data).hexdigest()
    receiver.receive(f"put {filename} {digest}", io.BytesIO(data), tmp_path)
    assert (tmp_path / filename).read_bytes() == data
    with pytest.raises(ValueError):
        receiver.receive(f"put ../../{filename} {digest}", io.BytesIO(data), tmp_path)
    with pytest.raises(ValueError):
        receiver.receive(f"put {filename} {'0' * 64}", io.BytesIO(b"bad"), tmp_path)
    assert (tmp_path / filename).read_bytes() == data
    assert len(list(tmp_path.iterdir())) == 1


def test_receive_prunes_only_our_dumps_older_than_seven_days(tmp_path):
    old_dump = tmp_path / "balagan-20261001T120000Z.dump"
    old_billing_dump = tmp_path / "balagan_billing-20261001T120000Z.dump"
    unrelated = tmp_path / "manual-recovery.dump"
    for path in (old_dump, old_billing_dump, unrelated):
        path.write_bytes(b"old")
        os.utime(path, (time.time() - 8 * 86400, time.time() - 8 * 86400))

    data = b"current backup"
    filename = "balagan-20261030T120000Z.dump"
    receiver.receive(
        f"put {filename} {hashlib.sha256(data).hexdigest()}", io.BytesIO(data), tmp_path
    )

    assert not old_dump.exists()
    assert not old_billing_dump.exists()
    assert unrelated.read_bytes() == b"old"
    assert (tmp_path / filename).read_bytes() == data
