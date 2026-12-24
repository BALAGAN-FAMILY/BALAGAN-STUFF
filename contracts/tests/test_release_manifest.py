"""Keep the GHCR publisher and the Core release role on the same image contract."""

import ast
import re
import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = {
    "billing", "core", "edge", "family-bot", "node-agent", "postgres",
    "rotation-worker", "telegram-bot", "vpn-agent",
}


def test_published_images_match_core_release_role():
    workflow = yaml.safe_load((ROOT / ".github/workflows/publish-images.yml").read_text())
    (script,) = [
        step["run"]
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if "components=(" in step.get("run", "")
    ]
    components = script.split("components=(", 1)[1].split(")", 1)[0]
    names = [entry.split("|")[0] for entry in shlex.split(components, comments=True)]
    # Nginx is pinned separately after the image build loop.
    assert 'data["images"][name] = reference' in script
    names.extend(re.findall(r'data\["images"\]\["([^"]+)"\]\s*=', script))
    assert sorted(names) == sorted(REQUIRED)

    role = ROOT / "infra/ansible/roles/core_registry_release/tasks/main.yml"
    tasks = yaml.safe_load(role.read_text())
    checks = [
        check
        for task in tasks
        for child in task.get("block", [])
        for check in child.get("ansible.builtin.assert", {}).get("that", [])
        if check.startswith("core_release_manifest.images.keys()")
    ]
    (check,) = checks
    prefix = "core_release_manifest.images.keys() | list | sort == "
    assert check.startswith(prefix)
    assert ast.literal_eval(check[len(prefix):]) == sorted(REQUIRED)
