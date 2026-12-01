import base64
import json
import sys
from copy import deepcopy

import egress
import pytest
import vpn_probe
from snapshot import digest, private_json


def source_template():
    return {
        'inbounds': [
            {'tag': 'api', 'listen': '127.0.0.1', 'port': 62789,
             'protocol': 'dokodemo-door', 'settings': {'address': '127.0.0.1'}},
            {'tag': 'production', 'settings': {'clients': [{'id': 'do-not-copy-client'}]}},
        ],
        'api': {'tag': 'api', 'services': ['HandlerService', 'StatsService']},
        'stats': {},
        'outbounds': [
            {'tag': 'direct', 'protocol': 'freedom'},
            {'tag': 'blocked', 'protocol': 'blackhole'},
            {'tag': 'most-tcp', 'protocol': 'vless', 'settings': {'id': 'transit-secret'}},
            {'tag': 'most-wg', 'protocol': 'wireguard', 'settings': {'secretKey': 'transit-wg-secret'}},
            {'tag': 'unrelated', 'protocol': 'vless', 'settings': {'id': 'do-not-copy-unrelated'}},
        ],
        'routing': {'domainStrategy': 'AsIs', 'rules': [
            {'domain': ['domain:ru'], 'outboundTag': 'direct'},
        ], 'balancers': [{'tag': 'Helsinki-most', 'selector': ['most-'],
                          'strategy': {'type': 'leastPing'}, 'fallbackTag': 'direct'}]},
        'observatory': {'subjectSelector': ['most-'], 'probeURL': 'https://example.com/'},
    }


def test_selected_transit_only_without_clients_and_no_direct_fallback():
    source = source_template()
    original = deepcopy(source)
    result = egress.select_template(source, 'Helsinki-most')
    template = result['template']
    assert source == original
    assert [o['tag'] for o in template['outbounds']] == [egress.BLOCKED, 'most-tcp']
    assert template['outbounds'][0]['protocol'] == 'blackhole'
    assert template['routing']['balancers'][0]['fallbackTag'] == egress.BLOCKED
    assert template['routing']['rules'][-1]['inboundTag'] == egress.TEST_TAGS
    assert all(r.get('outboundTag') != 'direct' for r in template['routing']['rules'])
    assert template['observatory']['subjectSelector'] == ['most-tcp']
    serialized = json.dumps(result)
    assert 'transit-secret' in serialized
    assert 'do-not-copy-client' not in serialized
    assert 'do-not-copy-unrelated' not in serialized
    assert 'transit-wg-secret' not in serialized
    assert len(template['inbounds']) == 1


@pytest.mark.parametrize('broken', ['missing', 'direct', 'empty', 'dependency', 'api', 'wireguard_only', 'wireguard_dependency'])
def test_invalid_transit_cannot_silently_fall_back_to_direct(broken):
    source = source_template()
    if broken == 'missing':
        source['routing']['balancers'] = []
    elif broken == 'direct':
        source['routing']['balancers'][0]['selector'] = ['direct']
    elif broken == 'empty':
        source['routing']['balancers'][0]['selector'] = []
    elif broken == 'dependency':
        source['outbounds'][2]['proxySettings'] = {'tag': 'missing'}
    elif broken == 'api':
        source['inbounds'][0]['listen'] = '0.0.0.0'
    elif broken == 'wireguard_only':
        source['routing']['balancers'][0]['selector'] = ['most-wg']
    elif broken == 'wireguard_dependency':
        source['outbounds'][2]['proxySettings'] = {'tag': 'most-wg'}
    with pytest.raises(ValueError):
        egress.select_template(source, 'Helsinki-most')


def test_outbound_dependencies_are_preserved():
    source = source_template()
    source['outbounds'][2]['streamSettings'] = {'sockopt': {'dialerProxy': 'unrelated'}}
    template = egress.select_template(source, 'Helsinki-most')['template']
    assert 'unrelated' in {o['tag'] for o in template['outbounds']}


@pytest.mark.parametrize('exit_ip', ['1.1.1.1', '8.8.8.8'])
def test_full_path_probe_receipt_and_direct_bypass_rejection(tmp_path, monkeypatch, exit_ip):
    egress_file = tmp_path / 'test-egress.json'
    private_json(egress_file, egress.select_template(source_template(), 'Helsinki-most'))
    sha = digest(egress_file.read_bytes())
    private_json(tmp_path / 'test-state.json', {'subscription_token': 'opaque-token', 'egress_sha256': sha})
    (tmp_path / 'subscriptions').mkdir()
    (tmp_path / 'subscriptions/opaque-token').write_bytes(base64.b64encode(
        b'vless://test@candidate:443?type=tcp&security=reality\nvless://test@candidate:443?type=xhttp&security=tls'))
    calls = []
    def smoke(binary, uri, directory):
        calls.append(uri)
        return {'transport': 'tcp' if len(calls) == 1 else 'xhttp',
                'security': 'reality' if len(calls) == 1 else 'tls', 'http_status': 200, 'exit_ip': exit_ip}
    monkeypatch.setattr(vpn_probe, 'smoke', smoke)
    monkeypatch.setattr(sys, 'argv', ['probe', '--work-dir', str(tmp_path), '--candidate-ip', '8.8.8.8', '--rotation-id', 'attempt'])
    if exit_ip == '8.8.8.8':
        with pytest.raises(ValueError, match='bypassed Helsinki'):
            vpn_probe.main()
        assert not (tmp_path / 'test-vpn-check.json').exists()
    else:
        vpn_probe.main()
        receipt = json.loads((tmp_path / 'test-vpn-check.json').read_text())
        assert receipt['egress_sha256'] == sha
        assert len(receipt['passed']) == 2
        assert receipt['rotation_id'] == 'attempt'
