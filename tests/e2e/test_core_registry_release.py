from pathlib import Path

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
