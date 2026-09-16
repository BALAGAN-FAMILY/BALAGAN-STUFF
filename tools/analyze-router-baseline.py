import re
import statistics
from pathlib import Path

log_path = Path(__file__).with_name('router-baseline-20260916.log')
rows = {}
current = None

for raw in log_path.read_text(encoding='utf-8', errors='replace').splitlines():
    line = raw.replace('\r', '').strip()
    header = re.match(r'^---(.+?) port=(\d+) gateway=(.+?)---$', line)
    if header:
        current = header.group(1)
        rows.setdefault(current, [])
        continue
    if not current:
        continue
    load = re.match(r'^(\d+\.\d+) (\d+\.\d+) (\d+\.\d+) ', line)
    if load:
        rows[current].append({
            'load1': float(load.group(1)),
            'load5': float(load.group(2)),
            'load15': float(load.group(3)),
        })
        continue
    if line.startswith('MemAvailable:') and rows[current]:
        rows[current][-1]['mem_available_mb'] = int(line.split()[1]) / 1024
        continue
    if '/usr/bin/sing-box run' in line and rows[current]:
        match = re.search(r'\s(\d+)([m]?)\s+S\s+', line)
        if match:
            value = float(match.group(1))
            if match.group(2) == 'm':
                value *= 1024
            rows[current][-1]['vsz_mb'] = value / 1024
        continue
    if line.endswith('% /') and rows[current]:
        match = re.search(r'\s(\d+)%\s+/$', line)
        if match:
            rows[current][-1]['disk_pct'] = int(match.group(1))

def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    index = (len(values) - 1) * p
    low = int(index)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (index - low)

print(f'log={log_path}')
for name, items in rows.items():
    print(f'\n{name}: samples={len(items)}')
    for field in ('load1', 'load5', 'load15', 'mem_available_mb', 'vsz_mb', 'disk_pct'):
        values = [item[field] for item in items if field in item]
        if values:
            print(f'  {field}: mean={statistics.mean(values):.2f} median={statistics.median(values):.2f} p95={percentile(values, .95):.2f} min={min(values):.2f} max={max(values):.2f}')
