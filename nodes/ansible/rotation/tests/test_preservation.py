import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile

import pytest

import snapshot


PROFILES = [{'id': 4, 'service': 'xhttp-cdn', 'api_port': 9102},
            {'id': 14, 'service': 'self-steal-reality', 'api_port': 9111},
            {'id': 15, 'service': 'self-steal-xhttp', 'api_port': 9112}]
SCHEMA = Path(__file__).parent / 'fixtures/xui.sql'


def create_database(path, populated=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA.read_text())
    if not populated:
        db.commit()
        db.close()
        return
    db.execute('INSERT INTO users VALUES(1,?,?,37)', ('original-panel-user', 'original-password-hash'))
    settings = {'webBasePath': '/original-secret-path/', 'webPort': '2054', 'webListen': '127.0.0.1',
                'secret': 'original-session-and-api-secret', 'twoFactorToken': 'original-totp',
                'xrayTemplateConfig': json.dumps({'outbounds': [{'tag': 'Helsinki-most', 'protocol': 'vless',
                    'settings': {'id': 'original-egress-uuid'}}], 'routing': {'balancers': [{'tag': 'Helsinki-most'}]}}),
                'subEnable': 'false', 'smtpPassword': 'original-smtp-secret'}
    db.executemany('INSERT INTO settings(key,value) VALUES(?,?)', settings.items())
    db.execute('INSERT INTO api_tokens(name,token) VALUES(?,?)', ('manual token', 'original-token'))
    for client_id, name, enabled, expiry in [(1, 'managed', 1, 0), (2, 'manual-disabled', 0, 0),
                                          (3, 'manual-expired', 1, 1), (4, 'orphan-archived', 0, 99)]:
        client_uuid = '00000000-0000-4000-8000-' + str(client_id).zfill(12)
        db.execute('INSERT INTO clients(id,email,uuid,password,auth,enable,expiry_time,comment,sub_id) VALUES(?,?,?,?,?,?,?,?,?)',
                   (client_id, name, client_uuid, 'client-password-' + name, 'client-auth-' + name,
                    enabled, expiry, 'manual note\nсохранить', 'sub-' + name))
    for inbound_id, service, port, network, security, enabled in [
        (1, 'old-direct', 8443, 'xhttp', 'reality', 1),
        (4, 'xhttp-cdn', 8003, 'xhttp', 'none', 1),
        (8, 'manual-disabled-inbound', 51820, 'wireguard', 'none', 0),
        (14, 'self-steal-reality', 24446, 'tcp', 'reality', 1),
        (15, 'self-steal-xhttp', 18879, 'xhttp', 'none', 1)]:
        clients = [{'id': 'json-only-uuid-' + str(n), 'email': name, 'enable': enable,
                    'expiryTime': expiry, 'password': 'json-client-password', 'flow': '', 'unknownField': ['opaque', n]}
                   for n, name, enable, expiry in [(1, 'managed', True, 0), (2, 'manual-disabled', False, 0), (3, 'manual-expired', True, 1)]]
        stream = {'network': network, 'security': security,
                  'externalProxy': [{'dest': 'neth2.example.invalid' if inbound_id in (14, 15) else 'cdn.example.invalid',
                                     'port': 443, 'forceTls': 'same' if security == 'reality' else 'tls',
                                     'sni': 'neth2.example.invalid', 'fingerprint': 'chrome'}]}
        if network == 'xhttp':
            stream['xhttpSettings'] = {'path': '/static/media/live/segment9.ts' if inbound_id == 15 else '/api-test',
                                       'mode': 'packet-up', 'xPaddingBytes': '4-10'}
        if security == 'reality':
            stream['realitySettings'] = {'target': '127.0.0.1:24447', 'serverNames': ['neth2.example.invalid', 'neth1.example.invalid'],
                                         'privateKey': 'original-reality-secret', 'shortIds': ['original-short-id']}
        db.execute('INSERT INTO inbounds(id,user_id,remark,enable,listen,port,protocol,settings,stream_settings,tag,up,down) VALUES(?,1,?,?,?,?,?,?,?,?,111,222)',
                   (inbound_id, service, enabled, '127.0.0.1', port, 'vless' if network != 'wireguard' else 'wireguard',
                    json.dumps({'clients': clients, 'decryption': 'none'}, indent=2), json.dumps(stream, indent=2), 'tag-' + str(inbound_id)))
        for client_id in (1, 2, 3):
            db.execute('INSERT INTO client_inbounds VALUES(?,?,?,?)', (client_id, inbound_id, 'original-flow', 1700000000))
    db.execute("INSERT INTO client_external_links(client_id,kind,value) VALUES(2,'manual','opaque://secret')")
    db.execute("INSERT INTO client_groups(name) VALUES('manual-group')")
    db.execute("INSERT INTO hosts(inbound_id,address,sni) VALUES(14,'neth2.example.invalid','neth2.example.invalid')")
    db.execute("INSERT INTO client_traffics(inbound_id,email,enable,expiry_time,up,down,total) VALUES(14,'manual-disabled',0,1,123,456,999)")
    db.execute("INSERT INTO inbound_client_ips(client_email,ips) VALUES('manual-disabled','original-ip-data')")
    db.execute("INSERT INTO nodes(name,guid,api_token) VALUES('manual-panel-node','original-guid','original-node-token')")
    db.execute("INSERT INTO outbound_subscriptions(remark,url,last_fetched_outbounds) VALUES('Helsinki','https://private.invalid/token','opaque-egress')")
    db.execute('INSERT INTO unknown_future_table VALUES(1,?,NULL)', (b'\x00\xffopaque\x00',))
    db.commit()
    db.close()


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'source/x-ui.db'
    create_database(path)
    return path


def test_full_import_preserves_every_table_and_all_credentials(database, tmp_path):
    target = tmp_path / 'candidate/x-ui.db'
    record = tmp_path / 'activation.json'
    original_bytes = database.read_bytes()
    snapshot.import_database(database, target, PROFILES, record)
    assert database.read_bytes() == original_bytes
    with snapshot.readonly(database) as source, snapshot.readonly(target) as imported:
        assert snapshot.semantics(source, True) == snapshot.semantics(imported, True)
        assert imported.execute('SELECT id FROM inbounds WHERE enable=1 ORDER BY id').fetchall() == [(4,), (14,), (15,)]
        for table in ('settings', 'users', 'api_tokens', 'clients', 'client_inbounds', 'client_external_links',
                      'client_traffics', 'nodes', 'hosts', 'outbound_subscriptions', 'unknown_future_table', 'sqlite_sequence'):
            assert source.execute('SELECT * FROM ' + table).fetchall() == imported.execute('SELECT * FROM ' + table).fetchall()
        assert source.execute('SELECT id,settings,stream_settings FROM inbounds ORDER BY id').fetchall() == imported.execute('SELECT id,settings,stream_settings FROM inbounds ORDER BY id').fetchall()
        assert imported.execute('SELECT email,enable,expiry_time FROM clients WHERE id IN(2,3,4)').fetchall() == [
            ('manual-disabled', 0, 0), ('manual-expired', 1, 1), ('orphan-archived', 0, 99)]
    activation = json.loads(record.read_text())['inbounds']
    assert next(r for r in activation if r['id'] == 1)['before'] == 1
    assert next(r for r in activation if r['id'] == 1)['after'] == 0
    assert next(r for r in activation if r['id'] == 8)['before'] == 0
    if os.name != 'nt':
        assert target.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('change', ['missing', 'duplicate', 'wrong-protocol', 'wrong-target', 'wrong-port', 'missing-proxy', 'disabled'])
def test_invalid_profile_leaves_candidate_untouched(database, tmp_path, change):
    profiles = copy.deepcopy(PROFILES)
    if change == 'missing':
        profiles.pop()
    elif change == 'duplicate':
        profiles[0]['id'] = 14
    else:
        with sqlite3.connect(database) as db:
            if change == 'wrong-protocol':
                db.execute("UPDATE inbounds SET protocol='trojan' WHERE id=14")
            elif change == 'wrong-port':
                db.execute('UPDATE inbounds SET port=12345 WHERE id=14')
            elif change == 'disabled':
                db.execute('UPDATE inbounds SET enable=0 WHERE id=14')
            else:
                stream = json.loads(db.execute('SELECT stream_settings FROM inbounds WHERE id=14').fetchone()[0])
                if change == 'wrong-target':
                    stream['realitySettings']['target'] = 'remote.invalid:443'
                else:
                    stream.pop('externalProxy')
                db.execute('UPDATE inbounds SET stream_settings=? WHERE id=14', (json.dumps(stream),))
            db.commit()
    target = tmp_path / 'candidate.db'
    target.write_bytes(b'original candidate')
    with pytest.raises(snapshot.IntegrityError):
        snapshot.import_database(database, target, profiles, tmp_path / 'activation.json')
    assert target.read_bytes() == b'original candidate'


def test_online_backup_includes_uncheckpointed_wal(database):
    connection = sqlite3.connect(database)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA wal_autocheckpoint=0')
    connection.execute("INSERT INTO settings(key,value) VALUES('wal-only-secret','preserve-me')")
    connection.commit()
    before = database.read_bytes()
    data = snapshot.sqlite_bytes(database)
    with sqlite3.connect(':memory:') as backup:
        backup.deserialize(data)
        assert backup.execute("SELECT value FROM settings WHERE key='wal-only-secret'").fetchone() == ('preserve-me',)
    assert database.read_bytes() == before
    connection.close()


@pytest.fixture
def archive(tmp_path):
    root = tmp_path / 'root'
    db = root / 'etc/x-ui/x-ui.db'
    create_database(db)
    journal = root / 'var/lib/balagan/node-agent/journal.sqlite3'
    journal.parent.mkdir(parents=True)
    with sqlite3.connect(journal) as connection:
        connection.execute('CREATE TABLE commands(command_id text PRIMARY KEY, state text, payload blob)')
        connection.execute('INSERT INTO commands VALUES(?,?,?)', ('applied-command', 'succeeded', b'original-journal'))
        connection.commit()
    for name in ('etc/nginx/nginx.conf', 'etc/letsencrypt/archive/test/fullchain1.pem',
                 'etc/letsencrypt/archive/test/privkey1.pem', 'var/www/balagan/index.html',
                 'var/lib/balagan/node-agent/identity/node.key', 'var/lib/balagan/node-agent/identity/node.crt'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('original content ' + name)
    plan = {'rotation_id': 'attempt', 'profiles': PROFILES, 'database': '/etc/x-ui/x-ui.db',
            'journal': '/var/lib/balagan/node-agent/journal.sqlite3',
            'paths': ['/etc/x-ui', '/etc/nginx', '/etc/letsencrypt', '/var/www/balagan', '/var/lib/balagan/node-agent']}
    path = tmp_path / 'capture.tar.gz'
    with path.open('wb') as stream:
        snapshot.capture(plan, stream, root=root, quiesced=True)
    return path, root, plan


def test_archive_round_trip_keeps_full_database_files_and_journal(archive, tmp_path):
    path, original, plan = archive
    manifest = snapshot.verify_archive(path, snapshot.digest(path.read_bytes()))
    assert manifest['profiles'] == PROFILES
    assert manifest['quiesced']
    target = tmp_path / 'unpacked'
    snapshot.unpack(path, target)
    for source in original.rglob('*'):
        if source.is_file() and not str(source).endswith(('-wal', '-shm')):
            dest = target / 'rootfs' / source.relative_to(original)
            if source.suffix in ('.db', '.sqlite3'):
                with snapshot.readonly(source) as first, snapshot.readonly(dest) as second:
                    assert snapshot.semantics(first) == snapshot.semantics(second)
            else:
                assert dest.read_bytes() == source.read_bytes()
    assert not list(target.rglob('*-wal'))


def test_archive_rejects_changed_content_even_if_tar_is_valid(archive, tmp_path):
    original, _, _ = archive
    target = tmp_path / 'tampered.tar.gz'
    with tarfile.open(original) as source, tarfile.open(target, 'w:gz') as output:
        for member in source.getmembers():
            data = source.extractfile(member).read() if member.isfile() else None
            if member.name.endswith('nginx.conf'):
                data = b'evil replacement'
                member.size = len(data)
            output.addfile(member, io.BytesIO(data) if data is not None else None)
    with pytest.raises(snapshot.IntegrityError, match='MEMBER_CHECKSUM'):
        snapshot.verify_archive(target)


def test_outer_checksum_mismatch_rejected(archive):
    with pytest.raises(snapshot.IntegrityError, match='CHECKSUM_MISMATCH'):
        snapshot.verify_archive(archive[0], '0' * 64)


@pytest.mark.parametrize('path', ['/', '/root/.ssh', '/etc/../root/.ssh', '/proc/1', '/sys', '/dev', '/etc', '/opt'])
def test_capture_refuses_unrelated_or_traversing_paths(path):
    with pytest.raises(snapshot.IntegrityError, match='UNSAFE_CAPTURE_PATH'):
        snapshot.checked_path(path)
