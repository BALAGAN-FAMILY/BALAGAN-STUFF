import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "ops_monitor", Path(__file__).parents[1] / "ops" / "ops-monitor.py"
)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


def test_incident_alert_is_not_repeated_and_recovery_is_sent(tmp_path, monkeypatch):
    sent = []
    current = {"disk": "Disk full"}
    now = 0.0
    monkeypatch.setattr(monitor, "alerts", lambda _: current.copy())
    monkeypatch.setattr(monitor, "notify", lambda _, message: sent.append(message))
    monkeypatch.setattr(monitor.time, "time", lambda: now)
    state = tmp_path / "state.json"
    config = {"role": "core"}
    monitor.check(config, state)
    monitor.check(config, state)
    assert len(sent) == 1
    current.clear()
    now += 1
    monitor.check(config, state)
    assert len(sent) == 1
    now += monitor.RECOVERY_STABLE_SECONDS
    monitor.check(config, state)
    assert len(sent) == 2
    assert "Восстановлено" in sent[-1]


def test_flapping_incident_is_not_reported_as_recovered_then_new(tmp_path, monkeypatch):
    sent = []
    current = {"subscription-edge": "Edge unavailable"}
    now = 1_000.0

    monkeypatch.setattr(monitor, "alerts", lambda _: current.copy())
    monkeypatch.setattr(monitor, "notify", lambda _, message: sent.append(message))
    monkeypatch.setattr(monitor.time, "time", lambda: now)
    state = tmp_path / "state.json"
    config = {"role": "core"}

    monitor.check(config, state)
    current.clear()
    now += 60
    monitor.check(config, state)
    current["subscription-edge"] = "Edge unavailable"
    now += 60
    monitor.check(config, state)

    assert len(sent) == 1
    assert "Edge unavailable" in sent[0]
    assert "recovery_started_at" not in state.read_text()
