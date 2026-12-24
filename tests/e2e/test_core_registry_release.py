import base64
import json
import os
from pathlib import Path

from jinja2 import Environment, StrictUndefined

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_core_registry_release_is_manifest_pinned_and_application_only() -> None:
    playbook_path = ROOT / "infra/ansible/playbooks/deploy-core-release.yml"
    tasks_path = (
        ROOT / "infra/ansible/roles/core_registry_release/tasks/main.yml"
    )
    template_path = (
        ROOT
        / "infra/ansible/roles/core_registry_release/templates/docker-compose.json.j2"
    )

    playbook = yaml.safe_load(playbook_path.read_text(encoding="utf-8"))
    tasks = yaml.safe_load(tasks_path.read_text(encoding="utf-8"))
    source = tasks_path.read_text(encoding="utf-8")
    template = template_path.read_text(encoding="utf-8")

    assert playbook[0]["hosts"] == "core"
    assert playbook[0]["roles"] == ["core_registry_release"]
    assert "balagan-core-release-manifest@sha256" in source
    assert "Log out from GHCR after the release operation" in {
        task["name"] for task in tasks[-1]["always"]
    }
    assert "Run the existing verified PostgreSQL backup before application rollout" in source
    assert "up -d --no-build --no-deps core" in source
    assert "up -d --no-build --no-deps billing" in source
    assert "up -d --no-build --no-deps telegram_bot family_bot" in source
    assert "core_release_runtime_containers[item]" in source
    assert "Restart Nginx edge to refresh the recreated Core DNS address" in source
    assert "Verify public Core ingress after edge DNS refresh" in source
    assert "alembic" not in source.lower()
    assert "up -d --no-build --no-deps postgres" not in source
    assert "balagan-live_live_pgdata" not in template
    assert '"{{ core_release_postgres_volume_key }}:/var/lib/postgresql/data"' in template
    assert '"{{ core_release_telegram_bot_volume_key }}:/var/lib/balagan-telegram-bot"' in template
    assert '"{{ core_release_family_bot_volume_key }}:/var/lib/family-bot"' in template


def test_rotation_override_preserves_private_worker_settings_and_pins_images():
    role = ROOT / "infra/ansible/roles/core_registry_release"
    defaults = yaml.safe_load((role / "defaults/main.yml").read_text())
    worker = "node_rotation_worker"
    assert worker in defaults["core_release_runtime_services"]
    assert worker in defaults["core_release_required_services"]
    assert defaults["core_release_runtime_containers"][worker] == "balagan-live-node-rotation-worker"
    previous = {
        "services": {
            "core": {"image": "old", "environment": {"ROTATION": "true"}},
            "family_bot": {"image": "old", "environment": {"NODES": "example"}},
            worker: {
                "image": "old",
                "env_file": ["/private/cloud.env", {"path": "worker.env", "required": False}],
                "volumes": ["/private:/run/rotation:ro", "./state:/var/lib/balagan/rotation",
                    {"type": "bind", "source": "../data", "target": "/data"}, "logs:/logs"],
                "read_only": True,
                "networks": ["backend", "egress"],
            },
        }
    }
    images = {name: f"ghcr.io/example/{name}@sha256:{'a' * 64}" for name in previous["services"]}
    env = Environment(undefined=StrictUndefined)
    env.filters.update(
        dirname=os.path.dirname,
        b64decode=base64.b64decode,
        from_json=json.loads,
        combine=lambda left, right: left | right,
        to_json=json.dumps,
    )
    template = env.from_string((role / "templates/rotation.override.json.j2").read_text())
    rendered = template.render(
        core_worker_previous_files=["/old/docker-compose.json", "/other/rotation.override.json"],
        core_rotation_source={"content": base64.b64encode(json.dumps(previous).encode()).decode()},
        core_release_image_refs=images,
    )
    for name, service in previous["services"].items():
        service["image"] = images[name]
    previous["services"][worker]["env_file"][1]["path"] = "/old/worker.env"
    previous["services"][worker]["volumes"][1] = "/old/./state:/var/lib/balagan/rotation"
    previous["services"][worker]["volumes"][2]["source"] = "/old/../data"
    assert json.loads(rendered) == previous


def test_worker_is_pulled_updated_and_restored_inside_release():
    role = ROOT / "infra/ansible/roles/core_registry_release"
    tasks = yaml.safe_load((role / "tasks/main.yml").read_text())[-1]["block"]
    facts = next(t["ansible.builtin.set_fact"] for t in tasks
                 if "core_release_image_refs" in t.get("ansible.builtin.set_fact", {}))
    for key in ("core_release_image_refs", "core_release_application_image_refs"):
        assert facts[key]["node_rotation_worker"] == "{{ core_release_manifest.images['rotation-worker'] }}"
    assert facts["core_release_compose_files"][-1].endswith("/rotation.override.json")
    rollout = next(t for t in tasks if "rescue" in t)
    commands = [t["ansible.builtin.command"]["cmd"] for t in rollout["block"]
                if "cmd" in t.get("ansible.builtin.command", {})]
    assert all("core_release_compose_files" in cmd for cmd in commands if "up -d" in cmd)
    assert commands[-1].endswith("up -d --no-build --no-deps node_rotation_worker")
    restore = next(t for t in rollout["rescue"] if "node_rotation_worker" in str(t))
    assert "core_worker_previous_files" in restore["ansible.builtin.command"]["cmd"]
    assert restore["when"] == "core_worker_update is defined"
