from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import pytest
import yaml

import runtime
from snapshot import IntegrityError


@contextmanager
def origin(status):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers['Host']))
            self.send_response(status)
            if status == 302:
                self.send_header('Location', 'https://public.invalid/never-contact')
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def config(tmp_path, port):
    root = tmp_path / 'host'
    path = root / 'etc/vpn-agents/xhttp-cdn/inbound.yml'
    value = {'inbound': {'id': 4, 'public': {'host': 'cdn.invalid', 'port': 443},
                        'listen': {'host': '127.0.0.1', 'port': port},
                        'public_probe': {'url': 'https://cdn.invalid/api-test/probe?k=v',
                                         'expected_status': 404}}}
    runtime.write_yaml(path, value)
    plan = {'work_dir': str(tmp_path / 'work'),
            'profiles': [{'service': 'xhttp-cdn', 'api_port': 9102, 'id': 4}]}
    return root, path, value, plan


@pytest.mark.parametrize('status', [404, 502, 302])
def test_pre_dns_probes_local_origin_and_never_public_dns(tmp_path, status):
    with origin(status) as (port, seen):
        root, path, value, plan = config(tmp_path, port)
        runtime.local_health_config(plan, root)
        runtime.local_health_config(plan, root)
        assert 'public_probe' not in yaml.safe_load(path.read_text())['inbound']
        assert yaml.safe_load(path.read_text())['inbound']['public'] == value['inbound']['public']
        if status == 404:
            runtime.probe_local(plan, root)
        else:
            with pytest.raises(IntegrityError, match='LOCAL_CDN_PROBE_STATUS_MISMATCH'):
                runtime.probe_local(plan, root)
        assert seen == [('/api-test/probe?k=v', 'cdn.invalid')]
        # Restoration survives retries and retains unrelated operator settings.
        current = yaml.safe_load(path.read_text())
        current['inbound']['operator_note'] = 'keep'
        runtime.write_yaml(path, current)
        runtime.restore_public_health(plan, root)
        runtime.restore_public_health(plan, root)
        actual = yaml.safe_load(path.read_text())
        assert actual['inbound'].pop('operator_note') == 'keep'
        assert actual == value


def test_pre_dns_gate_rejects_dead_listener_and_non_loopback_target(tmp_path):
    with origin(404) as (port, _):
        root, path, _, plan = config(tmp_path, port)
    runtime.local_health_config(plan, root)
    with pytest.raises(OSError):
        runtime.probe_local(plan, root)
    document = yaml.safe_load(path.read_text())
    document['inbound']['listen']['host'] = '198.51.100.2'
    runtime.write_yaml(path, document)
    with pytest.raises(IntegrityError, match='LOCAL_PROBE_NOT_LOOPBACK'):
        runtime.probe_local(plan, root)


def test_public_gate_only_restarts_adapters_and_is_after_dns():
    play = yaml.safe_load((Path(__file__).parents[1] / 'verify-public.yml').read_text())[0]
    commands = [t['ansible.builtin.command']['argv'] for t in play['tasks']
                if 'ansible.builtin.command' in t]
    assert commands[0][2] == 'restore-public-health'
    restart = commands[1]
    assert 'restart' in restart
    assert set(restart[restart.index('restart') + 1:]) == {
        'vpn_agent_xhttp_cdn', 'vpn_agent_self_steal_reality', 'vpn_agent_self_steal_xhttp'}
