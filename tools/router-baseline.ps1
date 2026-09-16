$targets = @(
    @('2201', 'root@95.181.174.224', 'gribanov-apartments163'),
    @('2202', 'root@31.56.204.196', 'gribanov-apartments189'),
    @('2203', 'root@irving.balaganet.site', 'Tatarskaya-1-7'),
    @('2204', 'root@31.56.204.196', 'gribanov-telek'),
    @('2205', 'root@31.56.204.196', 'gribanov-podval')
)

for ($i = 0; $i -lt 30; $i++) {
    Write-Output ("===SAMPLE {0}/30 UTC {1}===" -f ($i + 1), [DateTime]::UtcNow.ToString('o'))
    foreach ($target in $targets) {
        $port = $target[0]
        $gateway = $target[1]
        $label = $target[2]
        Write-Output ("---{0} port={1} gateway={2}---" -f $label, $port, $gateway)
        $remote = 'date -u +%Y-%m-%dT%H:%M:%SZ; hostname; cat /proc/loadavg; grep MemTotal /proc/meminfo; grep MemAvailable /proc/meminfo; grep SwapFree /proc/meminfo; ps w | grep sing-box | grep -v grep; /etc/init.d/sing-box status 2>&1; ip link show tun0 2>&1; df -h / | tail -n 1; cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || true'
        & ssh -o BatchMode=yes -o ConnectTimeout=10 $gateway "ssh -o BatchMode=yes -o ConnectTimeout=8 -p $port root@127.0.0.1 '$remote'"
    }
    if ($i -lt 29) {
        Start-Sleep -Seconds 55
    }
}
