import hashlib
import importlib.util
import io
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
