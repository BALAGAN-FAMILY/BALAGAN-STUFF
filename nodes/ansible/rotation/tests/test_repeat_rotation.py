import json
import os
from pathlib import Path
import sqlite3

import yaml
import pytest

import runtime
import snapshot
from test_preservation import PROFILES, create_database


@pytest.mark.parametrize('disk_clone', [False, True])
def test_promoted_node_can_be_captured_and_promoted_again_with_latest_state(tmp_path, monkeypatch, disk_clone):
    monkeypatch.setattr(runtime, 'own_tree', lambda path: None)
    source = tmp_path / 'source'
    defaults = yaml.safe_load((Path(__file__).parents[1] / 'defaults.yml').read_text())
    capture_plan = {'rotation_id': 'first', 'profiles': PROFILES,
                    'database': defaults['rotation_database'], 'journal': defaults['rotation_journal'],
                    'paths': defaults['rotation_capture_paths']}
    create_database(source / 'etc/x-ui/x-ui.db')
    journal = source / 'var/lib/balagan/node-agent/journal.sqlite3'
    journal.parent.mkdir(parents=True)
    with sqlite3.connect(journal) as db:
        db.execute('CREATE TABLE commands(id text PRIMARY KEY, payload text)')
        db.execute("INSERT INTO commands VALUES('original','original-command')")
    for name in ('node.key', 'node.crt', 'ca.crt', 'node-id'):
        runtime.write(source / 'var/lib/balagan/node-agent/identity' / name, 'original-' + name)
    runtime.write_yaml(source / 'etc/balagan/node-agent/config.yml', {
        'core_url': 'https://production.invalid', 'node_name': 'original-node',
        'state_dir': '/var/lib/balagan/node-agent',
        'descriptors_dir': '/etc/balagan/node-agent/inbounds.d'})
    for profile in PROFILES:
        service = profile['service']
        runtime.write_yaml(source / 'etc/vpn-agents' / service / 'config.yml',
                           runtime.agent_config('original-' + service, profile['api_port']))
        runtime.write_yaml(source / 'etc/vpn-agents' / service / 'inbound.yml', {
            'inbound': {'id': profile['id'], 'listen': {'host': '127.0.0.1'}}})
        runtime.write_yaml(source / 'etc/balagan/node-agent/inbounds.d' / (service + '.yml'),
                           runtime.descriptor('original-' + service, service, profile['api_port']))
    runtime.write(source / 'etc/vpn-agents/secrets/node_agent_token', 'original-token')
    runtime.private_json(source / 'opt/xui_api_config.json', {
        'local_api_url': 'http://127.0.0.1:2054', 'port': 2054, 'api_token': 'original-panel-token'})
    files = {'etc/nginx/nginx.conf': 'original routing',
             'etc/nginx/conf.d/egress.conf': 'Helsinki-most routing',
             'etc/letsencrypt/archive/node/fullchain1.pem': 'original certificate',
             'etc/letsencrypt/archive/node/privkey1.pem': 'original certificate key',
             'var/www/balagan/index.html': 'original site',
             'opt/balagan/node/docker-compose.yml': 'services: {}\n'}
    for name, data in files.items():
        runtime.write(source / name, data)
    if os.name != 'nt':
        live = source / 'etc/letsencrypt/live/node'
        live.mkdir(parents=True)
        (live / 'fullchain.pem').symlink_to('../../archive/node/fullchain1.pem')
    versions = {key: {'version': version, 'binary_sha256': snapshot.digest(key.encode())}
                for key, version in [('xui', '3.6.0'), ('xray', '26.6.27')]}

    def transfer(source_root, target_root, attempt):
        plan = dict(capture_plan, rotation_id=attempt)
        archive = tmp_path / (attempt + '.tar.gz')
        with archive.open('wb') as stream:
            snapshot.capture(plan, stream, root=source_root, quiesced=True, versions=versions)
        checksum = snapshot.digest(archive.read_bytes())
        manifest = snapshot.verify_archive(archive, checksum)
        target_root.mkdir()
        runtime.write(target_root / 'etc/nginx/nginx.conf', 'candidate config')
        for key, binary in [('xui', 'x-ui'), ('xray', 'bin/xray-linux-amd64')]:
            runtime.write(target_root / 'usr/local/x-ui' / binary, key)
        work = tmp_path / ('work-' + attempt)
        request = dict(plan, work_dir=str(work), archive=str(archive), archive_sha256=checksum,
                       xui_version='3.6.0', xray_version='26.6.27',
                       images={'vpn_agent': {'ref': 'new-adapter-' + attempt},
                               'node_agent': {'ref': 'new-node-' + attempt}})
        if disk_clone:
            request.update(disk_clone=True, xui_version='0.0.0', xray_version='0.0.0')
        runtime.prepare(request, host_root=target_root)
        if disk_clone:
            binary = target_root / 'usr/local/x-ui/x-ui'
            original = binary.read_bytes()
            binary.write_bytes(b'wrong binary')
            with pytest.raises(snapshot.IntegrityError, match='SOURCE_BINARY_MISMATCH'):
                runtime.prepare(request, host_root=target_root)
            binary.write_bytes(original)
        runtime.promote(request, host_root=target_root)
        return request, manifest

    promoted = tmp_path / 'promoted'
    first, _ = transfer(source, promoted, 'first')
    stable_compose = promoted / 'opt/balagan/node/docker-compose.yml'
    assert stable_compose.read_bytes() == (Path(first['work_dir']) / 'compose.yml').read_bytes()
    document = yaml.safe_load(stable_compose.read_text())
    assert document['services']['node_agent']['volumes'] == [
        '/etc/balagan/node-agent:/etc/balagan/node-agent:ro',
        '/etc/balagan/node-agent/inbounds.d:/etc/balagan/node-agent/inbounds.d:ro',
        '/etc/vpn-agents:/etc/vpn-agents:ro',
        '/var/lib/balagan/node-agent:/var/lib/balagan/node-agent',
    ]
    for name, service in document['services'].items():
        if name != 'node_agent':
            assert service['volumes'] == [
                '/etc/vpn-agents:/etc/vpn-agents:ro',
                '/opt/xui_api_config.json:/opt/xui_api_config.json:ro',
            ]
    for service in document['services'].values():
        for volume in service['volumes']:
            host_path = volume.split(':', 1)[0]
            assert (promoted / host_path.lstrip('/')).exists()
            assert '/rotation/' not in host_path

    def mounted_file(service, container_path):
        # Resolve the longest bind target, just as Docker does for nested mounts.
        matches = []
        for volume in document['services'][service]['volumes']:
            host_path, target, *_ = volume.split(':')
            if container_path == target or container_path.startswith(target + '/'):
                matches.append((len(target), host_path + container_path[len(target):]))
        _, effective = max(matches)
        return promoted / effective.lstrip('/')

    # Simulate normal operations after cutover: renewal, config edits and new work.
    latest_files = {
        'var/lib/balagan/node-agent/identity/node.key': 'renewed-private-key',
        'var/lib/balagan/node-agent/identity/node.crt': 'renewed-certificate',
        'var/lib/balagan/node-agent/identity/ca.crt': 'newest-ca',
        'var/lib/balagan/node-agent/identity/node-id': '17',
        'etc/vpn-agents/secrets/node_agent_token': 'newest-adapter-token',
        'etc/letsencrypt/archive/node/fullchain1.pem': 'renewed-web-certificate',
        'etc/letsencrypt/archive/node/privkey1.pem': 'renewed-web-key',
        'var/www/balagan/index.html': 'latest-site',
        'etc/nginx/conf.d/egress.conf': 'latest Helsinki-most routing',
    }
    for name, data in latest_files.items():
        path = (mounted_file('node_agent', '/' + name)
                if name.startswith(('var/lib/balagan/node-agent/', 'etc/vpn-agents/'))
                else promoted / name)
        assert path == promoted / name
        runtime.write(path, data)
    node_path = mounted_file('node_agent', '/etc/balagan/node-agent/config.yml')
    node = yaml.safe_load(node_path.read_text())
    node['heartbeat_interval_seconds'] = 11
    runtime.write_yaml(node_path, node)
    latest_files['etc/balagan/node-agent/config.yml'] = node_path.read_text()
    api_path = mounted_file('vpn_agent_xhttp_cdn', '/opt/xui_api_config.json')
    api = json.loads(api_path.read_text())
    api['api_token'] = 'newest-panel-token'
    runtime.private_json(api_path, api)
    latest_files['opt/xui_api_config.json'] = api_path.read_text()
    descriptor = mounted_file('node_agent', '/etc/balagan/node-agent/inbounds.d/xhttp-cdn.yml')
    value = yaml.safe_load(descriptor.read_text())
    value['instance_id'] = 'latest-cdn-instance'
    runtime.write_yaml(descriptor, value)
    latest_files['etc/balagan/node-agent/inbounds.d/xhttp-cdn.yml'] = descriptor.read_text()
    with sqlite3.connect(mounted_file('node_agent', '/var/lib/balagan/node-agent/journal.sqlite3')) as db:
        db.execute("INSERT INTO commands VALUES('newest','newest-command')")
    # Staging is deliberately stale; the next capture must follow the live mounts.
    staging = Path(first['work_dir']) / 'production'
    assert (staging / 'adapters/secrets/node_agent_token').read_text() == 'original-token'
    assert json.loads((staging / 'xui-api.json').read_text())['api_token'] == 'original-panel-token'
    assert yaml.safe_load((staging / 'node/config.yml').read_text()) != node
    with sqlite3.connect(promoted / 'etc/x-ui/x-ui.db') as db:
        db.execute("UPDATE users SET password='newest-panel-hash'")
        db.execute("INSERT INTO clients(email,uuid,enable) VALUES('newest-client','newest-uuid',1)")
    # Same snapshot receipt cannot replay old state on an already imported candidate.
    runtime.promote(first, host_root=promoted)
    second_target = tmp_path / 'second-promoted'
    second, manifest = transfer(promoted, second_target, 'second')
    assert manifest['node_id'] == '17'
    assert 'latest-cdn-instance' in manifest['enabled_instance_ids']
    for name, data in latest_files.items():
        assert (second_target / name).read_text() == data
    for name in ['etc/x-ui/x-ui.db', 'var/lib/balagan/node-agent/journal.sqlite3']:
        with snapshot.readonly(promoted / name) as a, snapshot.readonly(second_target / name) as b:
            assert snapshot.semantics(a) == snapshot.semantics(b)
    with snapshot.readonly(second_target / 'etc/x-ui/x-ui.db') as db:
        assert db.execute('SELECT id FROM inbounds WHERE enable=1 ORDER BY id').fetchall() == [(4,), (14,), (15,)]
    if os.name != 'nt':
        link = second_target / 'etc/letsencrypt/live/node/fullchain.pem'
        assert link.is_symlink() and link.read_text() == 'renewed-web-certificate'
    assert (second_target / 'opt/balagan/node/docker-compose.yml').read_bytes() == (Path(second['work_dir']) / 'compose.yml').read_bytes()
