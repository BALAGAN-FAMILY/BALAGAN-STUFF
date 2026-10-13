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
    monkeypatch.setattr(monitor, "alerts", lambda _: current.copy())
    monkeypatch.setattr(monitor, "notify", lambda _, message: sent.append(message))
    state = tmp_path / "state.json"
    config = {"role": "core"}
    monitor.check(config, state)
    monitor.check(config, state)
    assert len(sent) == 1
    current.clear()
    monitor.check(config, state)
    assert len(sent) == 2
    assert "Восстановлено" in sent[-1]
