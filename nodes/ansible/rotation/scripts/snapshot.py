#!/usr/bin/env python3
"""Read-only SSH capture and lossless x-ui import; stdlib only on source."""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time


class IntegrityError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def private_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=30)


def sqlite_bytes(path):
    with closing(readonly(path)) as source, closing(sqlite3.connect(':memory:')) as snapshot:
        source.backup(snapshot)
        if snapshot.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            raise IntegrityError('SQLITE_INTEGRITY')
        data = bytearray(snapshot.serialize())
        # Backup has checkpointed all pages in memory. A standalone serialized DB
        # cannot resolve external WAL files; normalize only the file-format flags.
        data[18:20] = b'\x01\x01'
        return bytes(data)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def semantics(connection, ignore_activation=False):
    """Hash every row (including unknown future tables), preserving SQLite types."""
    def encode(value):
        if isinstance(value, bytes):
            return {'blob': base64.b64encode(value).decode()}
        return value
    schema = connection.execute(
        'SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'
    ).fetchall()
    result = {'schema': digest(json.dumps(schema).encode()), 'tables': {}}
    for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        columns = [row[1] for row in connection.execute('PRAGMA table_info(' + quote(name) + ')')]
        rows = []
        for row in connection.execute('SELECT * FROM ' + quote(name)):
            row = list(row)
            if ignore_activation and name == 'inbounds':
                row[columns.index('enable')] = None
            rows.append(json.dumps([encode(v) for v in row], ensure_ascii=True, separators=(',', ':')))
        result['tables'][name] = {'columns': columns, 'count': len(rows),
                                  'sha256': digest('\n'.join(sorted(rows)).encode())}
    return result


def bytes_semantics(data):
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(data)
        return semantics(db)


def checked_path(value):
    path = PurePosixPath(value)
    allowed = ('/etc/', '/opt/', '/var/www/', '/var/lib/balagan/', '/usr/local/x-ui/')
    if not str(path).startswith(allowed) or '..' in path.parts or str(path) in ('/etc', '/opt'):
        raise IntegrityError('UNSAFE_CAPTURE_PATH')
    return path


def capture(plan, output, root=Path('/'), quiesced=False, versions=None):
    paths = [checked_path(p) for p in plan['paths']]
    snapshots = {p: sqlite_bytes(root / p.lstrip('/')) for p in (plan['database'], plan['journal'])}
    manifest = {'format': 1, 'rotation_id': plan['rotation_id'], 'quiesced': quiesced,
                'captured_at': int(time.time()), 'versions': versions or {},
                'profiles': plan['profiles'], 'files': {}, 'databases': {}}
    identity = root / 'var/lib/balagan/node-agent/identity/node-id'
    if identity.exists():
        manifest['node_id'] = identity.read_text().strip()
    enabled_instances = []
    for profile in plan['profiles']:
        descriptor = root / 'etc/balagan/node-agent/inbounds.d' / (profile['service'] + '.yml')
        if descriptor.is_file():
            matches = re.findall(r'^instance_id:\s*[\"\']?([a-zA-Z0-9_.-]+)[\"\']?\s*$', descriptor.read_text(), re.MULTILINE)
            if len(matches) != 1:
                raise IntegrityError('SOURCE_DESCRIPTOR_ID_UNREADABLE')
            enabled_instances.extend(matches)
    if enabled_instances:
        if len(enabled_instances) != 3 or len(set(enabled_instances)) != 3:
            raise IntegrityError('SOURCE_DESCRIPTOR_SET_INCOMPLETE')
        manifest['enabled_instance_ids'] = enabled_instances
    for path, data in snapshots.items():
        manifest['databases'][path] = bytes_semantics(data)
    seen = set()
    with tarfile.open(fileobj=output, mode='w|gz') as archive:
        def add(path):
            relative = path.relative_to(root).as_posix()
            if relative in seen:
                return
            seen.add(relative)
            absolute = '/' + relative
            if any(absolute == p + suffix for p in snapshots for suffix in ('-wal', '-shm', '-journal')):
                return
            info = archive.gettarinfo(str(path), 'rootfs/' + relative)
            if info.isreg():
                data = snapshots.get(absolute)
                if data is None:
                    data = path.read_bytes()
                info.size = len(data)
                manifest['files'][info.name] = {'type': 'file', 'sha256': digest(data), 'size': len(data)}
                archive.addfile(info, io.BytesIO(data))
            elif info.isdir() or info.issym():
                manifest['files'][info.name] = {'type': 'dir' if info.isdir() else 'symlink',
                                                'target': info.linkname}
                archive.addfile(info)
                if info.isdir():
                    for child in sorted(path.iterdir()):
                        add(child)
            else:
                raise IntegrityError('UNSUPPORTED_CAPTURE_FILE')
        for path in paths:
            add(root / str(path).lstrip('/'))
        for path in snapshots:
            if 'rootfs/' + path.lstrip('/') not in manifest['files']:
                raise IntegrityError('DATABASE_NOT_CAPTURED')
        data = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo('manifest.json')
        info.size, info.mode = len(data), 0o600
        archive.addfile(info, io.BytesIO(data))
    return manifest


def remote_capture(plan):
    name = plan['node_container']
    state = json.loads(subprocess.check_output(['docker', 'inspect', name], text=True))[0]
    stopped = not state['State']['Running'] and state['HostConfig']['RestartPolicy']['Name'] in ('no', 'unless-stopped')
    # A second Compose Node Agent must never survive an identity handoff.
    running = subprocess.check_output(['docker', 'ps', '--filter', 'label=com.docker.compose.service=node_agent',
                                       '--format', '{{.Names}}'], text=True).strip()
    if plan.get('require_stopped', True) and (not stopped or running):
        raise IntegrityError('SOURCE_AGENT_NOT_QUIESCED')
    versions = {}
    for key, binary, args in [('xui', '/usr/local/x-ui/x-ui', ['-v']),
                              ('xray', '/usr/local/x-ui/bin/xray-linux-amd64', ['version'])]:
        output = subprocess.check_output([binary, *args], text=True).strip()
        match = re.search(r'(?<![0-9])([0-9]+\.[0-9]+\.[0-9]+)(?![0-9])', output)
        if not match:
            raise IntegrityError('SOURCE_VERSION_UNKNOWN')
        versions[key] = {'version': match[1], 'binary_sha256': digest(Path(binary).read_bytes())}
    capture(plan, sys.stdout.buffer, quiesced=bool(stopped and not running and plan.get('require_stopped', True)),
            versions=versions)


def capture_ssh(plan, output, host, user='root', port=22, ssh_args=()):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if output.exists():
        sidecar = output.with_name(output.name + '.sha256')
        manifest = verify_archive(output, sidecar.read_text().strip())
        if manifest['rotation_id'] != plan['rotation_id'] or manifest['profiles'] != plan['profiles'] or (plan.get('require_stopped', True) and not manifest['quiesced']):
            raise IntegrityError('EXISTING_CAPTURE_CONTRACT_CHANGED')
        return
    program = Path(__file__).read_text(encoding='utf-8')
    program = program.replace("if __name__ == '__main__':", "if False:")
    program += '\nremote_capture(' + repr(plan) + ')\n'
    fd, temporary = tempfile.mkstemp(dir=output.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                                     '-p', str(port), *ssh_args, user + '@' + host, 'python3 -'],
                                    input=program.encode(), stdout=stream, stderr=subprocess.PIPE)
        if result.returncode:
            raise IntegrityError('SOURCE_CAPTURE_FAILED')
        verify_archive(temporary)
        os.replace(temporary, output)
        checksum = digest(output.read_bytes())
        checksum_path = output.with_name(output.name + '.sha256')
        checksum_path.write_text(checksum + '\n')
        checksum_path.chmod(0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def verify_archive(path, expected_sha256=None):
    if expected_sha256 and digest(Path(path).read_bytes()) != expected_sha256.strip():
        raise IntegrityError('ARCHIVE_CHECKSUM_MISMATCH')
    with tarfile.open(path, 'r:gz') as archive:
        members = archive.getmembers()
        names = [m.name for m in members]
        if len(names) != len(set(names)) or names.count('manifest.json') != 1:
            raise IntegrityError('DUPLICATE_ARCHIVE_MEMBER')
        if not archive.getmember('manifest.json').isfile():
            raise IntegrityError('INVALID_MANIFEST_TYPE')
        manifest = json.load(archive.extractfile('manifest.json'))
        if manifest.get('format') != 1:
            raise IntegrityError('UNKNOWN_ARCHIVE_FORMAT')
        if set(names) != {'manifest.json', *manifest['files']}:
            raise IntegrityError('ARCHIVE_FILE_SET_MISMATCH')
        links = {m.name for m in members if m.issym()}
        for member in members:
            if member.name == 'manifest.json':
                continue
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != 'rootfs' or '..' in parts or '\\' in member.name:
                raise IntegrityError('UNSAFE_ARCHIVE_PATH')
            if any(str(parent) in links for parent in PurePosixPath(member.name).parents):
                raise IntegrityError('ARCHIVE_SYMLINK_TRAVERSAL')
            entry = manifest['files'][member.name]
            if member.isfile() and entry['type'] == 'file':
                data = archive.extractfile(member).read()
                if len(data) != entry['size'] or digest(data) != entry['sha256']:
                    raise IntegrityError('ARCHIVE_MEMBER_CHECKSUM_MISMATCH')
            elif member.issym() and entry['type'] == 'symlink':
                if member.linkname != entry['target']:
                    raise IntegrityError('ARCHIVE_SYMLINK_MISMATCH')
                target = PurePosixPath(member.linkname)
                # Absolute source symlinks are retained, never followed during extraction.
                if not target.is_absolute() and '..' in target.parts:
                    depth = len(parts) - 2
                    for part in target.parts:
                        depth += -1 if part == '..' else (0 if part == '.' else 1)
                        if depth < 0:
                            raise IntegrityError('ARCHIVE_SYMLINK_ESCAPE')
            elif not (member.isdir() and entry['type'] == 'dir'):
                raise IntegrityError('UNSUPPORTED_ARCHIVE_MEMBER')
        for name, expected in manifest['databases'].items():
            if bytes_semantics(archive.extractfile('rootfs/' + name.lstrip('/')).read()) != expected:
                raise IntegrityError('SQLITE_SEMANTICS_MISMATCH')
        return manifest


def unpack(path, target):
    verify_archive(path)
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if any(target.iterdir()):
        raise IntegrityError('UNPACK_REQUIRES_EMPTY_DIRECTORY')
    with tarfile.open(path, 'r:gz') as archive:
        for member in archive.getmembers():
            destination = target / member.name
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if member.isdir():
                destination.mkdir(exist_ok=True)
            elif member.issym():
                destination.symlink_to(member.linkname)
            else:
                with destination.open('wb') as stream:
                    shutil.copyfileobj(archive.extractfile(member), stream)
            if not member.issym():
                destination.chmod(member.mode & 0o777)


def validate_profiles(db, profiles):
    if len(profiles) != 3 or len({p['id'] for p in profiles}) != 3:
        raise IntegrityError('EXPECTED_THREE_UNIQUE_PROFILES')
    expected = {'xhttp-cdn': (8003, 'xhttp', 'none'),
                'self-steal-reality': (24446, 'tcp', 'reality'),
                'self-steal-xhttp': (18879, 'xhttp', 'none')}
    if {p['service'] for p in profiles} != set(expected):
        raise IntegrityError('EXPECTED_THREE_SERVICE_NAMES')
    if len({p['api_port'] for p in profiles}) != 3:
        raise IntegrityError('DUPLICATE_AGENT_PORT')
    db.row_factory = sqlite3.Row
    for profile in profiles:
        row = db.execute('SELECT * FROM inbounds WHERE id=?', (profile['id'],)).fetchone()
        port, network, security = expected[profile['service']]
        if row is None or row['protocol'] != 'vless' or not row['enable'] or row['listen'] != '127.0.0.1' or row['port'] != port:
            raise IntegrityError('SOURCE_PROFILE_MISMATCH')
        stream = json.loads(row['stream_settings'])
        if stream.get('network') != network or stream.get('security') != security:
            raise IntegrityError('SOURCE_TRANSPORT_MISMATCH')
        proxies = stream.get('externalProxy', [])
        if not proxies or proxies[0].get('port') != 443 or not proxies[0].get('dest'):
            raise IntegrityError('SOURCE_NATIVE_SHARE_PROXY_MISSING')
        if profile['service'] == 'self-steal-reality':
            reality = stream.get('realitySettings', {})
            if reality.get('target', reality.get('dest')) != '127.0.0.1:24447':
                raise IntegrityError('SOURCE_REALITY_TARGET_MISMATCH')
        elif not stream.get('xhttpSettings', {}).get('path', '').startswith('/'):
            raise IntegrityError('SOURCE_XHTTP_PATH_MISSING')


def import_database(source, destination, profiles, record):
    """No API updates: all clients, JSON, passwords and unknown tables stay intact."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(readonly(source)) as original:
        validate_profiles(original, profiles)
        original.row_factory = None
        before = semantics(original, ignore_activation=True)
        activation = [dict(zip(('id', 'remark', 'before'), row)) for row in
                      original.execute('SELECT id,remark,enable FROM inbounds ORDER BY id')]
        fd, temporary = tempfile.mkstemp(dir=destination.parent)
        os.close(fd)
        try:
            with closing(sqlite3.connect(temporary)) as imported:
                original.backup(imported)
                selected = {p['id'] for p in profiles}
                for row in activation:
                    row['after'] = int(row['id'] in selected)
                    imported.execute('UPDATE inbounds SET enable=? WHERE id=?', (row['after'], row['id']))
                imported.commit()
                if semantics(imported, ignore_activation=True) != before:
                    raise IntegrityError('IMPORT_SEMANTIC_DRIFT')
                if imported.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                    raise IntegrityError('IMPORT_SQLITE_INTEGRITY')
            private_json(record, {'inbounds': activation, 'preserved': before})
            # Caller has stopped x-ui. Old WAL must not replay into a replacement database.
            for suffix in ('-wal', '-shm', '-journal'):
                Path(str(destination) + suffix).unlink(missing_ok=True)
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['capture', 'verify', 'unpack', 'import'])
    parser.add_argument('--request', type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--target', type=Path)
    args = parser.parse_args()
    plan = json.loads(args.request.read_text()) if args.request else {}
    if args.action == 'capture':
        capture_ssh(plan, args.archive, plan['ssh_host'], plan.get('ssh_user', 'root'),
                    plan.get('ssh_port', 22), plan.get('ssh_args', []))
    elif args.action == 'verify':
        manifest = verify_archive(args.archive, args.sha256)
        if plan:
            if not manifest['quiesced'] or manifest['rotation_id'] != plan['rotation_id']:
                raise IntegrityError('FINAL_QUIESCED_CAPTURE_REQUIRED')
            if manifest['profiles'] != plan['profiles']:
                raise IntegrityError('CAPTURE_PROFILE_CONTRACT_CHANGED')
            for key in ('xui', 'xray'):
                if manifest['versions'][key]['version'] != str(plan[key + '_version']):
                    raise IntegrityError('CAPTURE_RELEASE_MISMATCH')
        print(json.dumps({'verified': True, 'quiesced': manifest['quiesced']}))
    elif args.action == 'unpack':
        unpack(args.archive, args.target)
    elif args.action == 'import':
        import_database(plan['source'], plan['destination'], plan['profiles'], plan['record'])


if __name__ == '__main__':
    try:
        main()
    except (IntegrityError, OSError, sqlite3.Error, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(type(exc).__name__ + ': ' + (str(exc) if isinstance(exc, IntegrityError) else 'ROTATION_IO_FAILED'), file=sys.stderr)
        raise SystemExit(1)
