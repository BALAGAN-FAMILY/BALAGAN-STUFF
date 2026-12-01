import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
import yaml

import runtime
from snapshot import IntegrityError, private_json, digest
from test_preservation import PROFILES, create_database

REPOSITORY = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPOSITORY / 'nodes/vpn-agent/src'), str(REPOSITORY / 'nodes/node-agent/src')]


@pytest.mark.parametrize('label', ['Public key', 'PublicKey', 'Password', 'Password (PublicKey)'])
def test_xray_key_labels_including_actual_pinned_release(monkeypatch, label):
    monkeypatch.setattr(runtime, 'run', lambda *args:
                        'PrivateKey: test-private\n' + label + ': test-public\nHash32: not-the-public-key\n')
    assert runtime.key_pair() == ('test-private', 'test-public')


@pytest.fixture
def test_plan(tmp_path, monkeypatch):
    database = tmp_path / 'candidate/x-ui.db'
    create_database(database, populated=False)
    monkeypatch.setattr(runtime, 'key_pair', lambda: ('test-private-key', 'test-public-key'))
    calls = []

    def cli(*args):
        calls.append(args)
        return 'apiToken: test-native-api-token\n' if '-getApiToken' in args else 'done\n'

    monkeypatch.setattr(runtime, 'run', cli)
    monkeypatch.setattr(runtime, 'own_tree', lambda path: None)
    egress_file = tmp_path / 'egress.json'
    from egress import select_template
    from test_egress import source_template
    private_json(egress_file, select_template(source_template(), 'Helsinki-most'))
    plan = {'rotation_id': 'test-attempt', 'work_dir': str(tmp_path / 'work'), 'database': str(database),
            'profiles': PROFILES, 'images': {'vpn_agent': {'ref': 'test-adapter:local'},
                                            'node_agent': {'ref': 'test-node:local'}},
            'test': {'hostname': 'test.example.invalid', 'core_url': 'https://rotation-core.invalid:18443',
                     'enrollment_token': '', 'egress_config_file': str(egress_file),
                     'egress_sha256': digest(egress_file.read_bytes())}}
    return plan, calls


def test_bootstrap_creates_only_two_test_clients_and_valid_local_agent_configs(test_plan):
    from vpn_agent.config import AgentFileConfig, InboundConfig, XUIApiConfig
    from node_agent.config import NodeAgentConfig
    from node_agent.descriptors import DescriptorLoader

    plan, calls = test_plan
    runtime.bootstrap(plan)
    work = Path(plan['work_dir'])
    state = json.loads((work / 'test-state.json').read_text())
    assert state['hostname'] == plan['test']['hostname']
    with sqlite3.connect(plan['database']) as db:
        assert db.execute('SELECT id,enable,listen,port FROM inbounds ORDER BY id').fetchall() == [
            (1, 1, '127.0.0.1', 24446), (2, 1, '127.0.0.1', 18879)]
        assert db.execute('SELECT uuid FROM clients').fetchall() == [(state['uuid'],)]
        assert db.execute('SELECT inbound_id FROM client_inbounds ORDER BY inbound_id').fetchall() == [(1,), (2,)]
        for (settings,) in db.execute('SELECT settings FROM inbounds'):
            clients = json.loads(settings)['clients']
            assert len(clients) == 1 and clients[0]['id'] == state['uuid']
        streams = [json.loads(row[0]) for row in db.execute('SELECT stream_settings FROM inbounds ORDER BY id')]
        assert streams[0]['realitySettings']['target'] == '127.0.0.1:24447'
        assert streams[0]['realitySettings']['serverNames'] == [state['hostname']]
        assert streams[0]['externalProxy'][0]['forceTls'] == 'same'
        assert streams[1]['externalProxy'][0]['forceTls'] == 'tls'
    for service, port in [('self-steal-reality', 9111), ('self-steal-xhttp', 9112)]:
        config = AgentFileConfig.load(work / 'test/adapters' / service / 'config.yml')
        assert config.http.listen_host == '127.0.0.1' and config.http.listen_port == port
        assert not config.heartbeat.enabled
        assert config.agent.id.startswith('rotation-test-test-attempt-')
        inbound = InboundConfig.load(work / 'test/adapters' / service / 'inbound.yml')
        assert inbound.public.host == state['hostname']
    api = XUIApiConfig.load(work / 'test/xui-api.json')
    assert api.local_api_url == 'http://127.0.0.1:2054'
    node = NodeAgentConfig.load(work / 'test/node/config.yml')
    assert node.core_url == 'https://rotation-core.invalid:18443'
    assert node.node_name.startswith('rotation-test-')
    descriptors = DescriptorLoader().discover(work / 'test/descriptors')
    assert len(descriptors) == 2
    assert all(d.instance_id.startswith('rotation-test-') for d in descriptors)
    document = yaml.safe_load((work / 'compose.yml').read_text())
    assert document['services']['node_agent']['volumes'] == [
        str(work / 'test/node') + ':/etc/balagan/node-agent:ro',
        str(work / 'test/descriptors') + ':/etc/balagan/node-agent/inbounds.d:ro',
        str(work / 'test/adapters') + ':/etc/vpn-agents:ro',
        str(work / 'test/state') + ':/var/lib/balagan/node-agent',
    ]
    assert (work / 'test/node/inbounds.d').is_dir()
    assert set(document['services']) == {'node_agent', 'vpn_agent_self_steal_reality', 'vpn_agent_self_steal_xhttp'}
    assert document['services']['node_agent']['extra_hosts'] == ['rotation-core.invalid:127.0.0.1']
    assert all(s['network_mode'] == 'host' and s['user'] == '10001:10001' for s in document['services'].values())
    assert not (work / 'test/state/enrollment.token').exists()
    assert not (work / 'test/state/identity/node.key').exists()
    assert len(calls) == 2


def test_repeated_bootstrap_keeps_credentials_and_test_uuid_and_existing_clients(test_plan):
    plan, calls = test_plan
    runtime.bootstrap(plan)
    work = Path(plan['work_dir'])
    before = (work / 'test-state.json').read_bytes()
    with sqlite3.connect(plan['database']) as db:
        db.execute("INSERT INTO clients(email,uuid,enable) VALUES('later-test-user','same-uuid',0)")
        db.execute("INSERT INTO users(username,password) VALUES('test-panel','unchanged-hash')")
        db.execute("INSERT INTO settings(key,value) VALUES('secret','unchanged-secret')")
        db.commit()
    (work / 'test/state/identity/ca.crt').write_text('isolated-core-ca')
    plan['test']['enrollment_token'] = 'second-bootstrap-token'
    runtime.bootstrap(plan)
    assert (work / 'test-state.json').read_bytes() == before
    assert len(calls) == 2
    assert (work / 'test/state/identity/ca.crt').read_text() == 'isolated-core-ca'
    assert (work / 'test/state/enrollment.token').read_text() == 'second-bootstrap-token'
    with sqlite3.connect(plan['database']) as db:
        assert db.execute("SELECT uuid,enable FROM clients WHERE email='later-test-user'").fetchone() == ('same-uuid', 0)
        assert db.execute('SELECT username,password FROM users').fetchall() == [('test-panel', 'unchanged-hash')]
        assert db.execute("SELECT value FROM settings WHERE key='secret'").fetchone() == ('unchanged-secret',)


def test_bootstrap_refuses_to_reset_populated_panel_identity(test_plan):
    plan, calls = test_plan
    with sqlite3.connect(plan['database']) as db:
        db.execute("INSERT INTO inbounds(id,remark) VALUES(99,'pre-existing')")
        db.execute("INSERT INTO users(username,password) VALUES('original','original-hash')")
        db.commit()
    with pytest.raises(IntegrityError, match='DATABASE_NOT_EMPTY'):
        runtime.bootstrap(plan)
    assert calls == []
    with sqlite3.connect(plan['database']) as db:
        assert db.execute('SELECT username,password FROM users').fetchall() == [('original', 'original-hash')]


def test_optional_enrollment_token_is_test_state_only(test_plan):
    plan, _ = test_plan
    plan['test']['enrollment_token'] = 'isolated-test-enrollment'
    runtime.bootstrap(plan)
    work = Path(plan['work_dir'])
    assert (work / 'test/state/enrollment.token').read_text() == 'isolated-test-enrollment'
    (work / 'test/state/identity/node.crt').write_text('test-certificate')
    (work / 'test/state/enrollment.token').unlink()
    runtime.bootstrap(plan)
    assert not (work / 'test/state/enrollment.token').exists()


def test_native_two_link_subscription_and_private_receipt(test_plan, monkeypatch):
    plan, _ = test_plan
    runtime.bootstrap(plan)
    work = Path(plan['work_dir'])
    state = json.loads((work / 'test-state.json').read_text())
    links = ['vless://' + state['uuid'] + '@test.example.invalid:443?security=' + security
             for security in ('reality', 'tls')]
    requests = []

    def urlopen(request, timeout):
        import io
        requests.append(request)
        assert request.get_header('Authorization') == 'Bearer ' + state['agent_token']
        return io.BytesIO(json.dumps({'uuid': state['uuid'], 'config': links[len(requests) - 1]}).encode())

    monkeypatch.setattr(runtime.urllib.request, 'urlopen', urlopen)
    runtime.test_subscription(plan)
    payload = (work / 'subscriptions' / state['subscription_token']).read_text()
    assert base64.b64decode(payload).decode().splitlines() == links
    receipt = json.loads((work / 'bootstrap.json').read_text())
    assert receipt['test_subscription_url'] == 'https://test.example.invalid/sub/' + state['subscription_token']
    assert receipt['enabled_instance_ids'] == ['canary-ru-01-' + p['service'] for p in PROFILES]
    assert receipt['node_container'] == 'balagan-rotation-node-agent'
    assert 'private_key' not in receipt and 'agent_token' not in receipt
    if os.name != 'nt':
        assert (work / 'bootstrap.json').stat().st_mode & 0o777 == 0o600


def test_cleanup_preserves_production_runtime_and_scrubs_test_request(test_plan):
    plan, _ = test_plan
    runtime.bootstrap(plan)
    work = Path(plan['work_dir'])
    with pytest.raises(IntegrityError, match='COMPLETED_PROMOTION'):
        runtime.cleanup(plan)
    assert (work / 'test-state.json').exists()
    private_json(work / 'promotion.json', {'applied': True})
    private_json(work / 'request.json', plan)
    (work / 'production').mkdir()
    (work / 'production/keep.key').write_text('preserved-source-key')
    runtime.cleanup(plan)
    runtime.cleanup(plan)
    assert not (work / 'test').exists()
    assert not (work / 'subscriptions').exists()
    assert not (work / 'test-state.json').exists()
    assert (work / 'production/keep.key').read_text() == 'preserved-source-key'
    assert 'test' not in json.loads((work / 'request.json').read_text())
    assert json.loads((work / 'test-cleanup.json').read_text())['completed']


def test_import_marker_prevents_replaying_identity_journal_and_clients(test_plan):
    plan, _ = test_plan
    work = Path(plan['work_dir'])
    work.mkdir()
    plan['archive_sha256'] = 'a' * 64
    private_json(work / 'imported.json', {'archive_sha256': 'a' * 64})
    runtime.promote(plan)
    plan['archive_sha256'] = 'b' * 64
    with pytest.raises(IntegrityError, match='ARCHIVE_CHANGED'):
        runtime.promote(plan)


def test_production_compose_has_three_adapters_one_agent_and_source_state_mount(test_plan):
    plan, _ = test_plan
    work = Path(plan['work_dir'])
    doc = runtime.compose(plan, work / 'production', [p['service'] for p in PROFILES], production=True)
    assert (work / 'production/node/inbounds.d').is_dir()
    assert len(doc['services']) == 4
    node = doc['services']['node_agent']
    assert node['volumes'] == [
        '/etc/balagan/node-agent:/etc/balagan/node-agent:ro',
        '/etc/balagan/node-agent/inbounds.d:/etc/balagan/node-agent/inbounds.d:ro',
        '/etc/vpn-agents:/etc/vpn-agents:ro',
        '/var/lib/balagan/node-agent:/var/lib/balagan/node-agent',
    ]
    for name, service in doc['services'].items():
        if name != 'node_agent':
            assert service['volumes'] == [
                '/etc/vpn-agents:/etc/vpn-agents:ro',
                '/opt/xui_api_config.json:/opt/xui_api_config.json:ro',
            ]
    assert 'extra_hosts' not in node
    assert all('ports' not in service for service in doc['services'].values())
    assert all('/test/' not in volume for service in doc['services'].values() for volume in service['volumes'])


@pytest.mark.skipif(not os.environ.get('ROTATION_XUI_BINARY'), reason='requires local Linux x-ui binary')
def test_bootstrap_with_actual_xui_cli_and_migrations(test_plan, monkeypatch):
    plan, _ = test_plan
    binary = Path(os.environ['ROTATION_XUI_BINARY']).resolve()
    database = Path(plan['database'])
    database.unlink()
    environment = dict(os.environ, XUI_DB_FOLDER=str(database.parent))
    calls = []

    def cli(*args):
        calls.append(args[1:])
        return subprocess.check_output([str(binary), *args[1:]], env=environment,
                                       text=True, stderr=subprocess.PIPE)

    monkeypatch.setattr(runtime, 'run', cli)
    runtime.bootstrap(plan)
    state = json.loads((Path(plan['work_dir']) / 'test-state.json').read_text())
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT username FROM users').fetchall() == [('rotation-test',)]
        assert db.execute('SELECT uuid,email FROM clients').fetchall() == [(state['uuid'], 'rotation-test@invalid')]
        assert db.execute('SELECT client_id,inbound_id FROM client_inbounds ORDER BY inbound_id').fetchall() == [(1, 1), (1, 2)]
        assert len(state['api_token']) >= 32
        before = db.iterdump()
        before = '\n'.join(before)
    runtime.bootstrap(plan)
    assert len(calls) == 2
    with sqlite3.connect(database) as db:
        assert '\n'.join(db.iterdump()) == before
