"""Read-only export of a selected transit; never exports source VPN clients."""

import json
import sqlite3
import sys
from copy import deepcopy

BLOCKED = 'rotation-test-blocked'
TEST_TAGS = ['rotation-test-self-steal-reality', 'rotation-test-self-steal-xhttp']


def select_template(source, balancer_tag):
    routing = source.get('routing', {})
    matches = [b for b in routing.get('balancers', []) if b.get('tag') == balancer_tag]
    if len(matches) != 1 or not balancer_tag:
        raise ValueError('TEST_EGRESS_BALANCER_NOT_FOUND')
    balancer = deepcopy(matches[0])
    selectors = balancer.get('selector', [])
    if not selectors or any(not isinstance(s, str) or not s for s in selectors):
        raise ValueError('TEST_EGRESS_SELECTORS_INVALID')
    outbounds = source.get('outbounds', [])
    by_tag = {o['tag']: o for o in outbounds}
    if len(by_tag) != len(outbounds) or BLOCKED in by_tag:
        raise ValueError('TEST_EGRESS_TAGS_INVALID')
    selected = {tag for tag in by_tag if any(tag.startswith(s) for s in selectors)}
    if not selected or any(by_tag[t].get('protocol') in {'freedom', 'blackhole', 'dns', 'loopback'} for t in selected):
        raise ValueError('TEST_EGRESS_PROXY_REQUIRED')
    # A WireGuard peer has one roaming endpoint: reusing its key on a live
    # source and a candidate can steal the source's return traffic.
    selected = {tag for tag in selected if by_tag[tag].get('protocol') != 'wireguard'}
    if not selected:
        raise ValueError('TEST_EGRESS_STATELESS_PROXY_REQUIRED')
    required = set(selected)
    pending = list(selected)
    while pending:
        tag = pending.pop()
        outbound = by_tag[tag]
        if outbound.get('protocol') == 'wireguard':
            raise ValueError('TEST_EGRESS_STATEFUL_DEPENDENCY_UNSAFE')
        refs = [outbound.get('proxySettings', {}).get('tag'),
                outbound.get('streamSettings', {}).get('sockopt', {}).get('dialerProxy')]
        for reference in filter(None, refs):
            if reference not in by_tag:
                raise ValueError('TEST_EGRESS_DEPENDENCY_MISSING')
            if reference not in required:
                required.add(reference)
                pending.append(reference)
    balancer['selector'] = sorted(selected)
    balancer['fallbackTag'] = BLOCKED
    template = {k: deepcopy(source[k]) for k in ('api', 'stats', 'policy', 'dns') if k in source}
    api = [deepcopy(i) for i in source.get('inbounds', []) if i.get('tag') == 'api']
    if len(api) != 1 or api[0].get('listen') not in {'127.0.0.1', '::1'}:
        raise ValueError('TEST_EGRESS_LOCAL_API_REQUIRED')
    if api[0].get('protocol') not in {'dokodemo-door', 'tunnel'}:
        raise ValueError('TEST_EGRESS_LOCAL_API_REQUIRED')
    template['inbounds'] = api
    template['log'] = {'loglevel': 'warning'}
    template['outbounds'] = [{'tag': BLOCKED, 'protocol': 'blackhole', 'settings': {}}] + [
        deepcopy(o) for o in outbounds if o['tag'] in required]
    template['routing'] = {
        'domainStrategy': routing.get('domainStrategy', 'AsIs'),
        'balancers': [balancer],
        'rules': [
            {'type': 'field', 'inboundTag': ['api'], 'outboundTag': 'api'},
            {'type': 'field', 'ip': ['geoip:private'], 'outboundTag': BLOCKED},
            {'type': 'field', 'inboundTag': TEST_TAGS, 'network': 'tcp,udp', 'balancerTag': balancer_tag},
        ],
    }
    for key in ('observatory', 'burstObservatory'):
        if key in source:
            template[key] = deepcopy(source[key])
            template[key]['subjectSelector'] = sorted(selected)
    return {'schema_version': 1, 'balancer_tag': balancer_tag, 'template': template}


def main():
    request = json.load(sys.stdin)
    with sqlite3.connect('file:' + request['database'] + '?mode=ro', uri=True) as db:
        row = db.execute("SELECT value FROM settings WHERE key='xrayTemplateConfig'").fetchone()
    if row is None:
        raise ValueError('TEST_EGRESS_TEMPLATE_MISSING')
    result = select_template(json.loads(row[0]), request['balancer_tag'])
    print(json.dumps(result))


if __name__ == '__main__':
    main()
