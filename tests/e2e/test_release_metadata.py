from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

REPO = Path(__file__).resolve().parents[2]


def test_release_manifest_example_is_valid_and_secret_free() -> None:
    schema = json.loads(
        (REPO / "release/manifest.schema.json").read_text(encoding="utf-8")
    )
    example = json.loads(
        (REPO / "release/manifest.example.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(example)
    serialized = json.dumps(example, sort_keys=True)
    assert "password" not in serialized
    assert "private_key" not in serialized
    assert "token" not in serialized
