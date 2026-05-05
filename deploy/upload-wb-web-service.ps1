# Upload wb-web.service next to this script, install to systemd, restart wb-web.
# Uses "type | ssh cat" instead of scp (works when scp/sftp subsystem closes the connection).
#
# Run:
#   Set-Location "c:\Users\li\Desktop\curosr\deploy"
#   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned   # once if blocked
#   .\upload-wb-web-service.ps1
#
# You will be prompted for SSH password; sudo may ask again on the server.
# Change Host / Port / User below if needed.

$ErrorActionPreference = "Stop"

$HostName = "81.68.81.201"
$SshPort = 10813
$User    = "ubuntu"

$ServiceFile = Join-Path $PSScriptRoot "wb-web.service"
if (-not (Test-Path -LiteralPath $ServiceFile)) {
    Write-Error "Missing wb-web.service next to this script. Expected: $ServiceFile"
}

# Normalize line endings to LF for Linux
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
$text = [System.IO.File]::ReadAllText($ServiceFile)
$text = $text -replace "`r`n", "`n" -replace "`r", "`n"
$tmp = Join-Path $env:TEMP ("wb-web-upload-{0}.service" -f [guid]::NewGuid().ToString("n"))
$tmpWin = $tmp -replace '/', '\'
try {
    [System.IO.File]::WriteAllText($tmp, $text, $utf8NoBom)
} catch {
    Write-Error "Failed to write temp file: $_"
}

Write-Host ""
Write-Host "=== 1/2 upload via ssh stdin (enter SSH password when asked) ===" -ForegroundColor Cyan
Write-Host "    (not using scp; avoids broken scp/sftp on some servers)" -ForegroundColor DarkGray

# cmd pipe: password on console; file bytes go to remote "cat > ..."
$sshHost = "${User}@${HostName}"
$cmdLine = "type `"$tmpWin`" | ssh -p $SshPort -o StrictHostKeyChecking=accept-new $sshHost `"cat > ~/wb-web.service`""
& cmd.exe /c $cmdLine
$uploadExit = $LASTEXITCODE

Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue

if ($uploadExit -ne 0) {
    Write-Error "Upload step failed (exit $uploadExit). Try: ssh -p $SshPort $sshHost"
}

$remoteCmd =
    "sudo cp ~/wb-web.service /etc/systemd/system/wb-web.service && " +
    "sudo chmod 644 /etc/systemd/system/wb-web.service && " +
    "sudo systemctl daemon-reload && " +
    "sudo systemctl restart wb-web.service && " +
    "sudo systemctl is-active wb-web.service && " +
    "sudo systemctl status wb-web.service --no-pager -l"

Write-Host ""
Write-Host "=== 2/2 install unit + restart (sudo password if asked) ===" -ForegroundColor Cyan
ssh -t -p $SshPort -o StrictHostKeyChecking=accept-new $sshHost "$remoteCmd"

if ($LASTEXITCODE -ne 0) {
    Write-Error "ssh remote command failed, exit code $LASTEXITCODE"
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
