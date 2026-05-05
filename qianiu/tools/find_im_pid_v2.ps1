# v2 - detect which Qianniu process actually loads wtnet.dll
# This avoids parsing pitfalls by keeping syntax simple.

Write-Host "Scanning Qianniu processes for IM modules..." -ForegroundColor Cyan
Write-Host ""

$results = @()
$qn = Get-Process | Where-Object { $_.Name -match '^(AliWorkbench|AliRender|windmillworker|AliWorkBenchAssist|AliFairing)$' }

foreach ($p in $qn) {
    $aim = $false
    $msgsdk = $false
    $accs = $false
    $wtnet = $false
    $sqlite = $false
    $cef = $false
    $wm = $false

    try {
        foreach ($m in $p.Modules) {
            $n = $m.ModuleName
            if ($n -ieq 'aim.dll') { $aim = $true; continue }
            if ($n -ieq 'MessageSDKBiz.dll') { $msgsdk = $true; continue }
            if ($n -ieq 'libaccs.dll') { $accs = $true; continue }
            if ($n -ieq 'wtnet.dll') { $wtnet = $true; continue }
            if ($n -ieq 'sqlite3.dll') { $sqlite = $true; continue }
            if ($n -ieq 'libcef.dll') { $cef = $true; continue }
            if ($n -ieq 'windmill.dll') { $wm = $true; continue }
        }
    } catch {
        # Access denied - skip module enumeration
    }

    $tagList = @()
    if ($aim) { $tagList += 'aim' }
    if ($msgsdk) { $tagList += 'msgsdk' }
    if ($accs) { $tagList += 'accs' }
    if ($wtnet) { $tagList += 'wtnet' }
    if ($sqlite) { $tagList += 'sqlite' }
    if ($cef) { $tagList += 'cef' }
    if ($wm) { $tagList += 'wm' }

    $tagStr = '(no IM modules)'
    if ($tagList.Count -gt 0) { $tagStr = '[' + ($tagList -join '+') + ']' }

    $results += [PSCustomObject]@{
        Pid   = $p.Id
        Name  = $p.Name
        MemMB = [int]($p.WorkingSet64 / 1MB)
        Wtnet = $wtnet
        Aim   = $aim
        Tags  = $tagStr
    }
}

$results = $results | Sort-Object -Property Wtnet -Descending | Sort-Object -Property MemMB -Descending

Write-Host "PID      Name                       Mem(MB)   Tags" -ForegroundColor Cyan
Write-Host "------   ------------------------   -------   --------------------------------" -ForegroundColor Cyan

foreach ($r in $results) {
    $line = "{0,-8} {1,-26} {2,7}    {3}" -f $r.Pid, $r.Name, $r.MemMB, $r.Tags
    if ($r.Wtnet) { Write-Host $line -ForegroundColor Green }
    elseif ($r.Aim) { Write-Host $line -ForegroundColor Yellow }
    else { Write-Host $line -ForegroundColor DarkGray }
}

Write-Host ""
$w = $results | Where-Object { $_.Wtnet }
if (-not $w -or $w.Count -eq 0) {
    Write-Host "[!] No process loaded wtnet.dll" -ForegroundColor Red
} elseif ($w.Count -eq 1) {
    Write-Host ("==> wtnet carrier PID: {0}" -f $w[0].Pid) -ForegroundColor Green
} else {
    Write-Host "==> multiple wtnet carriers (pick the one you test):" -ForegroundColor Green
    foreach ($r in $w) {
        Write-Host ("    PID {0}  {1}  {2}MB  {3}" -f $r.Pid, $r.Name, $r.MemMB, $r.Tags) -ForegroundColor Cyan
    }
}
