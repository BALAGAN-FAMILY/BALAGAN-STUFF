#!/usr/bin/env python3
"""Candidate-only runtime assembly. Never called on a production source."""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
import urllib.request
import uuid
from urllib.parse import urlsplit

import yaml

from snapshot import (IntegrityError, digest, import_database, private_json, readonly,
                      sqlite_bytes, unpack, validate_profiles, verify_archive)


def run(*args):
    return subprocess.check_output(list(args), text=True, stderr=subprocess.PIPE)


def write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    path.write_text(data, encoding='utf-8')
    path.chmod(mode)


def write_yaml(path, data):
    write(path, yaml.safe_dump(data, sort_keys=False))


def own_tree(path):
    path = Path(path)
    for item in [path, *path.rglob('*')]:
        if not item.is_symlink():
            os.chown(item, 10001, 10001)


def insert(db, table, values):
    columns = {r[1] for r in db.execute('PRAGMA table_info(' + table + ')')}
    filtered = {k: v for k, v in values.items() if k in columns}
    names = ','.join('"' + k + '"' for k in filtered)
    marks = ','.join('?' for _ in filtered)
    return db.execute('INSERT INTO ' + table + ' (' + names + ') VALUES (' + marks + ')', list(filtered.values())).lastrowid


def key_pair():
    output = run('/usr/local/x-ui/bin/xray-linux-amd64', 'x25519')
    values = {re.sub('[^a-z]', '', k.lower()): v.strip()
              for line in output.splitlines() if ':' in line for k, v in [line.split(':', 1)]}
    private = values.get('privatekey') or values.get('private')
    public = (values.get('publickey') or values.get('passwordpublickey')
              or values.get('password') or values.get('public'))
    if not private or not public:
        raise IntegrityError('XRAY_KEY_OUTPUT_UNKNOWN')
    return private, public


def agent_config(instance_id, port):
    return {'agent': {'id': instance_id}, 'backend': {'url': 'http://127.0.0.1:9080',
            'token_file': '/etc/vpn-agents/secrets/node_agent_token'},
            'http': {'listen_host': '127.0.0.1', 'listen_port': port},
            'heartbeat': {'enabled': False, 'interval_seconds': 30, 'path': '/agents/heartbeat'}}


def descriptor(instance_id, service, port):
    return {'descriptor_version': '1.0', 'instance_id': instance_id, 'name': service,
            'inbound_type': 'xray-vless', 'profile': 'vless-tcp' if service.endswith('reality') else 'xhttp-direct',
            'adapter': 'legacy_vpn_agent_v0', 'base_url': 'http://127.0.0.1:' + str(port),
            'token_file': '/etc/vpn-agents/secrets/node_agent_token',
            'config_schema': 'balagan://schemas/inbounds/' + ('vless-tcp' if service.endswith('reality') else 'xhttp-direct') + '/1.0.0',
            'capabilities': ['user.create', 'user.get', 'user.enable', 'user.disable', 'user.delete', 'client_config.get']}


def compose(plan, base, services, production=False):
    # Docker cannot create a nested mountpoint inside the read-only config mount.
    (base / 'node/inbounds.d').mkdir(parents=True, exist_ok=True, mode=0o750)
    state = '/var/lib/balagan/node-agent' if production else str(base / 'state')
    node = '/etc/balagan/node-agent' if production else str(base / 'node')
    descriptors = node + '/inbounds.d' if production else str(base / 'descriptors')
    adapters = '/etc/vpn-agents' if production else str(base / 'adapters')
    xui_api = '/opt/xui_api_config.json' if production else str(base / 'xui-api.json')
    document = {'services': {'node_agent': {
        'image': plan['images']['node_agent']['ref'], 'container_name': 'balagan-rotation-node-agent',
        'user': '10001:10001', 'restart': 'unless-stopped', 'network_mode': 'host',
        'volumes': [node + ':/etc/balagan/node-agent:ro',
                    descriptors + ':/etc/balagan/node-agent/inbounds.d:ro',
                    adapters + ':/etc/vpn-agents:ro',
                    str(state) + ':/var/lib/balagan/node-agent'],
        'security_opt': ['no-new-privileges:true'], 'cap_drop': ['ALL']}}}
    if not production and urlsplit(plan['test']['core_url']).port == 18443:
        document['services']['node_agent']['extra_hosts'] = [urlsplit(plan['test']['core_url']).hostname + ':127.0.0.1']
    for service in services:
        document['services']['vpn_agent_' + service.replace('-', '_')] = {
            'image': plan['images']['vpn_agent']['ref'],
            'container_name': 'balagan-rotation-' + service, 'user': '10001:10001',
            'restart': 'unless-stopped', 'network_mode': 'host',
            'command': ['vpn-agent', '--type', service, '--base-dir', '/etc/vpn-agents',
                        '--xui-config', '/opt/xui_api_config.json'],
            'volumes': [adapters + ':/etc/vpn-agents:ro',
                        xui_api + ':/opt/xui_api_config.json:ro'],
            'security_opt': ['no-new-privileges:true'], 'cap_drop': ['ALL']}
    write_yaml(Path(plan['work_dir']) / 'compose.yml', document)
    return document


def bootstrap(plan):
    work = Path(plan['work_dir'])
    egress_path = Path(plan['test']['egress_config_file'])
    egress_hash = digest(egress_path.read_bytes())
    if egress_hash != plan['test']['egress_sha256']:
        raise IntegrityError('TEST_EGRESS_CHECKSUM_MISMATCH')
    egress = json.loads(egress_path.read_text())
    if egress.get('schema_version') != 1:
        raise IntegrityError('TEST_EGRESS_EXPORT_INVALID')
    if (work / 'promotion.json').exists() or (work / 'imported.json').exists():
        raise IntegrityError('ALREADY_PROMOTED')
    base = work / 'test'
    state_file = work / 'test-state.json'
    if state_file.exists():
        state = json.loads(state_file.read_text())
        if state['hostname'] != plan['test']['hostname']:
            raise IntegrityError('TEST_HOSTNAME_CHANGED')
        if state.get('egress_sha256') != egress_hash:
            raise IntegrityError('TEST_EGRESS_CHANGED')
    else:
        private, public = key_pair()
        state = {'hostname': plan['test']['hostname'], 'uuid': str(uuid.uuid4()),
                 'private_key': private, 'public_key': public, 'short_id': secrets.token_hex(8),
                 'panel_username': 'rotation-test', 'panel_password': secrets.token_urlsafe(32),
                 'panel_base_path': '/' + secrets.token_urlsafe(24) + '/',
                 'agent_token': secrets.token_urlsafe(32), 'subscription_token': secrets.token_urlsafe(32)}
        state['egress_sha256'] = egress_hash
        private_json(state_file, state)
    if not (base / 'database-ready').exists():
        if Path(plan['database']).exists():
            with readonly(plan['database']) as existing:
                has_inbounds = existing.execute("SELECT 1 FROM sqlite_master WHERE name='inbounds'").fetchone()
                if has_inbounds and existing.execute('SELECT COUNT(*) FROM inbounds').fetchone()[0]:
                    raise IntegrityError('BOOTSTRAP_DATABASE_NOT_EMPTY')
        run('/usr/local/x-ui/x-ui', 'setting', '-username', state['panel_username'],
            '-password', state['panel_password'], '-port', '2054', '-listenIP', '127.0.0.1',
            '-webBasePath', state['panel_base_path'])
        output = run('/usr/local/x-ui/x-ui', 'setting', '-getApiToken', 'true')
        token = re.search(r'apiToken:\s*(\S+)', output)
        if not token:
            raise IntegrityError('TEST_API_TOKEN_UNAVAILABLE')
        state['api_token'] = token.group(1)
        private_json(state_file, state)
        hostname = state['hostname']
        client = {'id': state['uuid'], 'email': 'rotation-test@invalid', 'enable': True,
                  'flow': '', 'limitIp': 0, 'totalGB': 0, 'expiryTime': 0, 'subId': state['subscription_token']}
        with sqlite3.connect(plan['database']) as db:
            if db.execute('SELECT COUNT(*) FROM inbounds').fetchone()[0]:
                raise IntegrityError('BOOTSTRAP_DATABASE_NOT_EMPTY')
            for inbound_id, service, port, network, security in (
                (1, 'self-steal-reality', 24446, 'tcp', 'reality'),
                (2, 'self-steal-xhttp', 18879, 'xhttp', 'none')):
                stream = {'network': network, 'security': security,
                          'externalProxy': [{'dest': hostname, 'port': 443,
                                             'forceTls': 'same' if security == 'reality' else 'tls',
                                             'sni': hostname, 'fingerprint': 'chrome'}]}
                if security == 'reality':
                    stream['realitySettings'] = {'show': False, 'target': '127.0.0.1:24447', 'xver': 0,
                        'serverNames': [hostname], 'privateKey': state['private_key'], 'shortIds': [state['short_id']],
                        'settings': {'publicKey': state['public_key'], 'fingerprint': 'chrome', 'serverName': hostname}}
                    stream['tcpSettings'] = {'header': {'type': 'none'}}
                else:
                    stream['xhttpSettings'] = {'path': '/static/media/live/segment9.ts',
                                               'mode': 'packet-up', 'xPaddingBytes': '4-10', 'scMaxBufferedPosts': 30}
                insert(db, 'inbounds', {'id': inbound_id, 'user_id': 1, 'up': 0, 'down': 0, 'total': 0,
                    'remark': service, 'enable': 1, 'expiry_time': 0, 'traffic_reset': 'never',
                    'listen': '127.0.0.1', 'port': port, 'protocol': 'vless',
                    'settings': json.dumps({'clients': [client], 'decryption': 'none', 'fallbacks': []}),
                    'stream_settings': json.dumps(stream), 'tag': 'rotation-test-' + service,
                    'sniffing': json.dumps({'enabled': True, 'destOverride': ['http', 'tls']}),
                    'share_addr_strategy': 'custom', 'share_addr': hostname})
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {'clients', 'client_inbounds'} <= tables:
                client_id = insert(db, 'clients', {'email': client['email'], 'uuid': state['uuid'],
                    'sub_id': state['subscription_token'], 'flow': '', 'enable': 1, 'limit_ip': 0,
                    'total_gb': 0, 'expiry_time': 0, 'created_at': int(time.time() * 1000),
                    'updated_at': int(time.time() * 1000)})
                for inbound_id in (1, 2):
                    insert(db, 'client_inbounds', {'client_id': client_id, 'inbound_id': inbound_id, 'flow_override': ''})
            for key, value in [('webCertFile', ''), ('webKeyFile', ''), ('subEnable', 'false')]:
                db.execute('UPDATE settings SET value=? WHERE key=?', (value, key))
                if not db.execute('SELECT 1 FROM settings WHERE key=?', (key,)).fetchone():
                    insert(db, 'settings', {'key': key, 'value': value})
            value = json.dumps(egress['template'])
            db.execute("UPDATE settings SET value=? WHERE key='xrayTemplateConfig'", (value,))
            if not db.execute("SELECT 1 FROM settings WHERE key='xrayTemplateConfig'").fetchone():
                insert(db, 'settings', {'key': 'xrayTemplateConfig', 'value': value})
            db.commit()
        write(base / 'database-ready', 'ready\n')
    hostname = state['hostname']
    private_json(base / 'xui-api.json', {'api_token': state['api_token'], 'port': 2054,
        'web_base_path': state['panel_base_path'], 'local_api_url': 'http://127.0.0.1:2054', 'domain_name': hostname})
    write(base / 'adapters/secrets/node_agent_token', state['agent_token'])
    for inbound_id, service, port, api_port, network, security in (
        (1, 'self-steal-reality', 24446, 9111, 'tcp', 'reality'),
        (2, 'self-steal-xhttp', 18879, 9112, 'xhttp', 'none')):
        instance = 'rotation-test-' + plan['rotation_id'] + '-' + service
        write_yaml(base / 'adapters' / service / 'config.yml', agent_config(instance, api_port))
        inbound = {'id': inbound_id, 'protocol': 'vless', 'listen': {'host': '127.0.0.1', 'port': port},
            'public': {'host': hostname, 'port': 443}, 'network': network, 'security': security,
            'client': {'flow': '', 'fingerprint': 'chrome', 'security': 'tls' if security == 'none' else 'reality'}}
        if network == 'tcp':
            inbound['reality'] = {'sni': hostname, 'fingerprint': 'chrome', 'public_key': state['public_key'], 'short_id': state['short_id']}
        else:
            inbound['xhttp'] = {'path': '/static/media/live/segment9.ts', 'host': hostname, 'mode': 'packet-up', 'xPaddingBytes': '4-10'}
        write_yaml(base / 'adapters' / service / 'inbound.yml', {'inbound': inbound})
        write_yaml(base / 'descriptors' / (service + '.yml'), descriptor(instance, service, api_port))
    write_yaml(base / 'node/config.yml', {'core_url': plan['test']['core_url'],
        'state_dir': '/var/lib/balagan/node-agent', 'descriptors_dir': '/etc/balagan/node-agent/inbounds.d',
        'node_name': 'rotation-test-' + plan['rotation_id'], 'heartbeat_interval_seconds': 5})
    (base / 'state/identity').mkdir(parents=True, exist_ok=True, mode=0o700)
    if plan['test'].get('enrollment_token') and not (base / 'state/identity/node.crt').exists():
        write(base / 'state/enrollment.token', plan['test']['enrollment_token'])
    compose(plan, base, ['self-steal-reality', 'self-steal-xhttp'])
    own_tree(base)
    # nginx needs traversal to the opaque subscription path; other state stays private.
    work.chmod(0o755)
    (work / 'subscriptions').mkdir(exist_ok=True, mode=0o755)
    write(work / 'site/index.html', '<!doctype html><title>Hinterland</title><h1>Hinterland</h1>\n', 0o644)
    (work / 'site').chmod(0o755)


def test_subscription(plan):
    work = Path(plan['work_dir'])
    state = json.loads((work / 'test-state.json').read_text())
    links = []
    for port in (9111, 9112):
        request = urllib.request.Request('http://127.0.0.1:' + str(port) + '/users/' + state['uuid'] + '/config',
                    headers={'Authorization': 'Bearer ' + state['agent_token']})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.load(response)
        link = data.get('config')
        if not isinstance(link, str) or not link.startswith('vless://') or state['uuid'] not in link:
            raise IntegrityError('TEST_NATIVE_LINK_INVALID')
        links.append(link)
    write(work / 'subscriptions' / state['subscription_token'], base64.b64encode(('\n'.join(links) + '\n').encode()).decode(), 0o644)
    receipt = {'rotation_id': plan['rotation_id'],
        'test_subscription_url': 'https://' + state['hostname'] + '/sub/' + state['subscription_token'],
        'enabled_instance_ids': [p.get('instance_id', 'canary-ru-01-' + p['service']) for p in plan['profiles']],
        'node_container': 'balagan-rotation-node-agent', 'test_uuid': state['uuid'],
        'test_node_state': str(work / 'test/state'), 'compose_path': str(work / 'compose.yml')}
    node_id = work / 'test/state/identity/node-id'
    if node_id.exists():
        receipt['test_node_id'] = node_id.read_text().strip()
    private_json(work / 'bootstrap.json', receipt)


def restore_tree(source, destination):
    """Copy source metadata/content without following source symlinks."""
    source, destination = Path(source), Path(destination)
    if source.is_symlink():
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            if destination.is_dir() and not destination.is_symlink():
                raise IntegrityError('RESTORE_TYPE_MISMATCH')
            destination.unlink()
        destination.symlink_to(os.readlink(source))
    elif source.is_dir():
        if destination.is_symlink():
            raise IntegrityError('RESTORE_DESTINATION_SYMLINK')
        destination.mkdir(parents=True, exist_ok=True)
        destination.chmod(source.stat().st_mode & 0o777)
        for child in source.iterdir():
            restore_tree(child, destination / child.name)
    else:
        if destination.is_symlink():
            destination.unlink()
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def prepare(plan, host_root=Path('/')):
    work = Path(plan['work_dir'])
    manifest = verify_archive(plan['archive'], plan['archive_sha256'])
    if not manifest['quiesced'] or manifest['rotation_id'] != plan['rotation_id'] or manifest['profiles'] != plan['profiles']:
        raise IntegrityError('FINAL_QUIESCED_CAPTURE_REQUIRED')
    for value in plan.get('restore_extra_paths', []):
        __import__('snapshot').checked_path(value)
    for key, binary in [('xui', '/usr/local/x-ui/x-ui'), ('xray', '/usr/local/x-ui/bin/xray-linux-amd64')]:
        if not plan.get('disk_clone', False) and manifest['versions'][key]['version'] != str(plan[key + '_version']):
            raise IntegrityError('SOURCE_VERSION_MISMATCH')
        if digest((Path(host_root) / binary.lstrip('/')).read_bytes()) != manifest['versions'][key]['binary_sha256']:
            raise IntegrityError('SOURCE_BINARY_MISMATCH')
    imported = work / 'imported.json'
    if imported.exists():
        if json.loads(imported.read_text())['archive_sha256'] != plan['archive_sha256']:
            raise IntegrityError('PROMOTION_ARCHIVE_CHANGED')
        return
    stage = work / 'captured'
    if stage.exists():
        shutil.rmtree(stage)
    unpack(plan['archive'], stage)
    root = stage / 'rootfs'
    with readonly(root / plan['database'].lstrip('/')) as db:
        validate_profiles(db, plan['profiles'])
    for profile in plan['profiles']:
        config = yaml.safe_load((root / 'etc/vpn-agents' / profile['service'] / 'config.yml').read_text())
        inbound = yaml.safe_load((root / 'etc/vpn-agents' / profile['service'] / 'inbound.yml').read_text())['inbound']
        if config['http'] != {'listen_host': '127.0.0.1', 'listen_port': profile['api_port']} or config['heartbeat']['enabled']:
            raise IntegrityError('SOURCE_AGENT_NOT_LOOPBACK')
        if inbound['id'] != profile['id']:
            raise IntegrityError('SOURCE_AGENT_INBOUND_MISMATCH')
        if inbound['listen']['host'] != '127.0.0.1':
            raise IntegrityError('SOURCE_AGENT_LISTENER_MISMATCH')
    api = json.loads((root / 'opt/xui_api_config.json').read_text())
    if api.get('local_api_url') != 'http://127.0.0.1:2054' or api.get('port') != 2054:
        raise IntegrityError('SOURCE_PANEL_NOT_LOOPBACK')
    with readonly(root / plan['database'].lstrip('/')) as db:
        settings = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('webListen','webPort')"))
        if settings != {'webListen': '127.0.0.1', 'webPort': '2054'}:
            raise IntegrityError('SOURCE_PANEL_SETTINGS_NOT_LOOPBACK')
    required = ['var/lib/balagan/node-agent/identity/node.key', 'var/lib/balagan/node-agent/identity/node.crt',
                'var/lib/balagan/node-agent/identity/node-id', 'var/lib/balagan/node-agent/journal.sqlite3']
    if not all((root / p).is_file() for p in required):
        raise IntegrityError('SOURCE_IDENTITY_OR_JOURNAL_MISSING')


def promote(plan, host_root=Path('/')):
    host_root = Path(host_root)
    def host(path):
        return host_root / str(path).lstrip('/')
    work = Path(plan['work_dir'])
    marker = work / 'imported.json'
    if marker.exists():
        if json.loads(marker.read_text())['archive_sha256'] != plan['archive_sha256']:
            raise IntegrityError('PROMOTION_ARCHIVE_CHANGED')
        return
    root = work / 'captured/rootfs'
    backup = work / 'before-promote'
    backup.mkdir(exist_ok=True, mode=0o700)
    if host(plan['database']).exists() and not (backup / 'x-ui.db').exists():
        (backup / 'x-ui.db').write_bytes(sqlite_bytes(host(plan['database'])))
        (backup / 'x-ui.db').chmod(0o600)
    if not (backup / 'nginx').exists():
        restore_tree(host('/etc/nginx'), backup / 'nginx')
    # Keep all source archives; activate only the selected agent descriptors in a new runtime tree.
    for path in ['/etc/nginx', '/etc/letsencrypt', '/var/www/balagan', *plan.get('restore_extra_paths', [])]:
        restore_tree(root / path.lstrip('/'), host(path))
    # Keep operator recovery files at their original locations, too.
    if (root / 'etc/balagan/x-ui').exists():
        restore_tree(root / 'etc/balagan/x-ui', host('/etc/balagan/x-ui'))
    import_database(root / plan['database'].lstrip('/'), host(plan['database']), plan['profiles'], work / 'activation.json')
    base = work / 'production'
    for source, destination in [('etc/vpn-agents', base / 'adapters'),
                                ('opt/xui_api_config.json', base / 'xui-api.json'),
                                ('var/lib/balagan/node-agent', host('/var/lib/balagan/node-agent'))]:
        restore_tree(root / source, destination)
    node = yaml.safe_load((root / 'etc/balagan/node-agent/config.yml').read_text())
    node.update(state_dir='/var/lib/balagan/node-agent', descriptors_dir='/etc/balagan/node-agent/inbounds.d')
    write_yaml(base / 'node/config.yml', node)
    descriptors = root / 'etc/balagan/node-agent/inbounds.d'
    enabled = []
    for profile in plan['profiles']:
        descriptor_path = descriptors / (profile['service'] + '.yml')
        value = yaml.safe_load(descriptor_path.read_text())
        if value['base_url'] != 'http://127.0.0.1:' + str(profile['api_port']):
            raise IntegrityError('SOURCE_DESCRIPTOR_PORT_MISMATCH')
        write_yaml(base / 'descriptors' / descriptor_path.name, value)
        enabled.append(value['instance_id'])
    # The promoted node is the next rotation's source. Capture and Docker must
    # read the same stable host files, including later credential/config changes.
    for source, destination in [(base / 'adapters', host('/etc/vpn-agents')),
                                (base / 'xui-api.json', host('/opt/xui_api_config.json')),
                                (base / 'node', host('/etc/balagan/node-agent'))]:
        restore_tree(source, destination)
    active = host('/etc/balagan/node-agent/inbounds.d')
    if active.exists():
        if active.is_symlink():
            raise IntegrityError('RESTORE_DESTINATION_SYMLINK')
        shutil.rmtree(active)
    restore_tree(base / 'descriptors', active)
    document = compose(plan, base, [p['service'] for p in plan['profiles']], production=True)
    write_yaml(host('/opt/balagan/node/docker-compose.yml'), document)
    for path in [base, host('/etc/vpn-agents'), host('/etc/balagan/node-agent'),
                 host('/opt/xui_api_config.json'), host('/var/lib/balagan/node-agent')]:
        own_tree(path)
    private_json(marker, {'archive_sha256': plan['archive_sha256'], 'enabled_instance_ids': enabled,
                          'imported_at': int(time.time()), 'node_container': 'balagan-rotation-node-agent'})


def local_health_config(plan, host_root=Path('/')):
    work = Path(plan['work_dir'])
    saved = work / 'public-probes.json'
    if saved.exists():
        probes = json.loads(saved.read_text())
    else:
        probes = {}
        for profile in plan['profiles']:
            path = Path(host_root) / 'etc/vpn-agents' / profile['service'] / 'inbound.yml'
            inbound = yaml.safe_load(path.read_text())['inbound']
            if 'public_probe' in inbound:
                probes[profile['service']] = inbound['public_probe']
        # Retry must not forget the original probe after changing mounted config.
        private_json(saved, probes)
    for service in probes:
        if service not in {p['service'] for p in plan['profiles']}:
            raise IntegrityError('PUBLIC_PROBE_OWNER_MISMATCH')
        path = Path(host_root) / 'etc/vpn-agents' / service / 'inbound.yml'
        document = yaml.safe_load(path.read_text())
        document['inbound'].pop('public_probe', None)
        write_yaml(path, document)


def restore_public_health(plan, host_root=Path('/')):
    probes = json.loads((Path(plan['work_dir']) / 'public-probes.json').read_text())
    for service, probe in probes.items():
        if service not in {p['service'] for p in plan['profiles']}:
            raise IntegrityError('PUBLIC_PROBE_OWNER_MISMATCH')
        path = Path(host_root) / 'etc/vpn-agents' / service / 'inbound.yml'
        document = yaml.safe_load(path.read_text())
        document['inbound']['public_probe'] = probe
        write_yaml(path, document)


def probe_local(plan, host_root=Path('/')):
    import socket
    from urllib.error import HTTPError

    probes = json.loads((Path(plan['work_dir']) / 'public-probes.json').read_text())
    for profile in plan['profiles']:
        path = Path(host_root) / 'etc/vpn-agents' / profile['service'] / 'inbound.yml'
        inbound = yaml.safe_load(path.read_text())['inbound']
        host, port = inbound['listen']['host'], inbound['listen']['port']
        if host != '127.0.0.1' or isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise IntegrityError('LOCAL_PROBE_NOT_LOOPBACK')
        with socket.create_connection((host, port), timeout=5):
            pass
        probe = probes.get(profile['service'])
        if probe is None:
            continue
        original = urlsplit(probe['url'])
        if original.scheme != 'https' or not original.hostname or original.username or original.password:
            raise IntegrityError('PUBLIC_PROBE_INVALID')
        target = 'http://127.0.0.1:' + str(port) + (original.path or '/')
        if original.query:
            target += '?' + original.query
        request = urllib.request.Request(target, headers={
            'Host': original.netloc, 'Cache-Control': 'no-cache',
            'User-Agent': 'balagan-rotation-local-health/1'})

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            response = opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            if response.code != probe.get('expected_status', 404):
                raise IntegrityError('LOCAL_CDN_PROBE_STATUS_MISMATCH')


def receipt(plan):
    work = Path(plan['work_dir'])
    result = json.loads((work / 'imported.json').read_text())
    if not (work / 'promotion.json').exists():
        result.update(applied=True, started_at=int(time.time()),
                      node_id=Path('/var/lib/balagan/node-agent/identity/node-id').read_text().strip())
        private_json(work / 'promotion.json', result)


def cleanup(plan):
    work = Path(plan['work_dir'])
    if not (work / 'promotion.json').exists():
        raise IntegrityError('CLEANUP_REQUIRES_COMPLETED_PROMOTION')
    for name in ('test', 'subscriptions', 'test-state.json', 'bootstrap.json', 'test-egress.json', 'test-vpn-check.json'):
        path = work / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    request_path = work / 'request.json'
    if request_path.exists():
        request = json.loads(request_path.read_text())
        request.pop('test', None)
        private_json(request_path, request)
    private_json(work / 'test-cleanup.json', {'completed': True, 'rotation_id': plan['rotation_id']})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['bootstrap', 'subscription', 'prepare', 'promote', 'local-health-config', 'restore-public-health', 'probe-local', 'receipt', 'cleanup'])
    parser.add_argument('--request', type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(args.request.read_text())
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', plan['rotation_id']):
        raise IntegrityError('INVALID_ROTATION_ID')
    expected = '/opt/balagan/rotation/' + plan['rotation_id']
    if plan['work_dir'] != expected:
        raise IntegrityError('INVALID_WORK_DIRECTORY')
    {'bootstrap': bootstrap, 'subscription': test_subscription, 'prepare': prepare,
     'promote': promote, 'local-health-config': local_health_config,
     'restore-public-health': restore_public_health, 'probe-local': probe_local,
     'receipt': receipt, 'cleanup': cleanup}[args.action](plan)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(type(exc).__name__ + ': ' + (str(exc) if isinstance(exc, IntegrityError) else 'CANDIDATE_RUNTIME_FAILED'), file=__import__('sys').stderr)
        raise SystemExit(1)
