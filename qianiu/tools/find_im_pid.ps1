# 找出真正加载了 aim.dll 的千牛进程(IM 业务进程,不是渲染/助手)
# 用法:powershell -ExecutionPolicy Bypass -File find_im_pid.ps1

Write-Host "Scanning Qianniu processes for aim.dll..." -ForegroundColor Cyan

$found = @()
$qn = Get-Process | Where-Object { $_.Name -match '^(AliWorkbench|AliRender|windmillworker|AliWorkBenchAssist)$' }

foreach ($p in $qn) {
    $hasAim = $false
    $hasMsgSDK = $false
    $hasAccs = $false
    $hasSqlite = $false
    try {
        $mods = $p.Modules
        foreach ($m in $mods) {
            switch -Wildcard ($m.ModuleName) {
                'aim.dll'              { $hasAim = $true }
                'MessageSDKBiz.dll'    { $hasMsgSDK = $true }
                'libaccs.dll'          { $hasAccs = $true }
                'sqlite3.dll'          { $hasSqlite = $true }
            }
        }
    } catch {
        # Access denied for some processes — that's fine
    }
    $marks = @()
    if ($hasAim)    { $marks += 'aim' }
    if ($hasMsgSDK) { $marks += 'msgsdk' }
    if ($hasAccs)   { $marks += 'accs' }
    if ($hasSqlite) { $marks += 'sqlite' }
    $marker = if ($marks.Count -eq 0) { '(no IM modules)' } else { '[' + ($marks -join '+') + ']' }

    $line = "PID={0,6}  {1,-25} mem={2,6:N0}MB  {3}" -f $p.Id, $p.Name, ($p.WorkingSet64/1MB), $marker
    if ($hasAim) {
        Write-Host $line -ForegroundColor Green
        $found += $p.Id
    } else {
        Write-Host $line -ForegroundColor DarkGray
    }
}

Write-Host ""
if ($found.Count -eq 0) {
    Write-Host "No process has aim.dll loaded — Qianniu may not be fully started, or modules denied." -ForegroundColor Yellow
} elseif ($found.Count -eq 1) {
    Write-Host "==> IM process PID: $($found[0])" -ForegroundColor Green
    Write-Host "==> Run:  frida -p $($found[0]) -l probe_qianniu_v3.js" -ForegroundColor Cyan
} else {
    Write-Host "==> Multiple IM processes (multi-shop): $($found -join ', ')" -ForegroundColor Green
    Write-Host "==> Pick one shop and run:" -ForegroundColor Cyan
    foreach ($pid_ in $found) {
        Write-Host "    frida -p $pid_ -l probe_qianniu_v3.js" -ForegroundColor Cyan
    }
}
