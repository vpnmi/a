Add-Type -AssemblyName System.Security

$chromeUserData = "C:\Users\Administrator\AppData\Local\Google\Chrome\User Data"
$cookieDbPath = Join-Path $chromeUserData "Default\Network\Cookies"
$localStatePath = Join-Path $chromeUserData "Local State"
$outFile = Join-Path $PSScriptRoot "yemei-cookies.json"

# 1. Get master key from Local State
Write-Host "[1] Reading Local State..."
$localState = Get-Content $localStatePath -Raw | ConvertFrom-Json
$encKeyB64 = $localState.os_crypt.encrypted_key
$encKeyBytes = [Convert]::FromBase64String($encKeyB64)
# Remove DPAPI prefix (5 bytes: "DPAPI")
$dpapiBlob = $encKeyBytes[5..($encKeyBytes.Length - 1)]

Write-Host "[2] Decrypting master key with DPAPI..."
$masterKey = [System.Security.Cryptography.ProtectedData]::Unprotect(
    [byte[]]$dpapiBlob, $null,
    [System.Security.Cryptography.DataProtectionScope]::CurrentUser
)
Write-Host "    Master key length: $($masterKey.Length) bytes"

# 2. Copy cookie DB to avoid locks
Write-Host "[3] Copying cookie database..."
$tmpDb = Join-Path $PSScriptRoot "_tmp_cookies.db"
Copy-Item $cookieDbPath $tmpDb -Force

# 3. Use System.Data.SQLite via ADO.NET with embedded SQLite
# Since we might not have System.Data.SQLite, use sqlite3.exe if available,
# or fall back to reading with a simple binary approach
# Let's try using the Microsoft.Data.Sqlite NuGet or sqlite3 CLI

# Check if sqlite3 is available
$sqlite3 = $null
if (Get-Command sqlite3 -ErrorAction SilentlyContinue) {
    $sqlite3 = "sqlite3"
}

if (-not $sqlite3) {
    # Try to find sqlite3 in common locations
    $possiblePaths = @(
        "C:\sqlite\sqlite3.exe",
        "C:\tools\sqlite3.exe",
        "$env:LOCALAPPDATA\Programs\sqlite3.exe"
    )
    foreach ($p in $possiblePaths) {
        if (Test-Path $p) { $sqlite3 = $p; break }
    }
}

if (-not $sqlite3) {
    Write-Host "[!] sqlite3.exe not found. Downloading..."
    $zipUrl = "https://www.sqlite.org/2024/sqlite-tools-win-x64-3460100.zip"
    $zipPath = Join-Path $PSScriptRoot "sqlite-tools.zip"
    $extractPath = Join-Path $PSScriptRoot "sqlite-tools"
    
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
        Expand-Archive -Path $zipPath -DestinationPath $extractPath -Force
        $sqlite3 = Get-ChildItem $extractPath -Recurse -Filter "sqlite3.exe" | Select-Object -First 1 -ExpandProperty FullName
        Remove-Item $zipPath -Force
    } catch {
        Write-Host "[!] Failed to download sqlite3: $_"
        Write-Host "[!] Falling back to raw hex dump approach..."
    }
}

if ($sqlite3) {
    Write-Host "[4] Querying cookies with sqlite3..."
    $query = "SELECT hex(host_key), hex(name), hex(path), hex(encrypted_value), expires_utc, is_secure, is_httponly, samesite FROM cookies WHERE host_key LIKE '%yemeidata%';"
    $rawOutput = & $sqlite3 $tmpDb $query 2>&1
    
    $cookies = @()
    foreach ($line in $rawOutput) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        $parts = $line -split '\|'
        if ($parts.Length -lt 8) { continue }
        
        $hostKey = [System.Text.Encoding]::UTF8.GetString([byte[]](@(0..($parts[0].Length/2-1) | ForEach-Object { [Convert]::ToByte($parts[0].Substring($_*2, 2), 16) })))
        $name = [System.Text.Encoding]::UTF8.GetString([byte[]](@(0..($parts[1].Length/2-1) | ForEach-Object { [Convert]::ToByte($parts[1].Substring($_*2, 2), 16) })))
        $cookiePath = [System.Text.Encoding]::UTF8.GetString([byte[]](@(0..($parts[2].Length/2-1) | ForEach-Object { [Convert]::ToByte($parts[2].Substring($_*2, 2), 16) })))
        
        $encHex = $parts[3]
        $encBytes = [byte[]](@(0..($encHex.Length/2-1) | ForEach-Object { [Convert]::ToByte($encHex.Substring($_*2, 2), 16) }))
        
        $value = ""
        if ($encBytes.Length -gt 15) {
            $version = [System.Text.Encoding]::ASCII.GetString($encBytes[0..2])
            if ($version -eq "v10" -or $version -eq "v20") {
                $nonce = $encBytes[3..14]
                $cipherAndTag = $encBytes[15..($encBytes.Length - 1)]
                $tagStart = $cipherAndTag.Length - 16
                $ciphertext = $cipherAndTag[0..($tagStart - 1)]
                $tag = $cipherAndTag[$tagStart..($cipherAndTag.Length - 1)]
                
                try {
                    $aes = [System.Security.Cryptography.AesGcm]::new($masterKey)
                    $plaintext = New-Object byte[] $ciphertext.Length
                    $aes.Decrypt([byte[]]$nonce, [byte[]]$ciphertext, [byte[]]$tag, $plaintext)
                    $value = [System.Text.Encoding]::UTF8.GetString($plaintext)
                    $aes.Dispose()
                } catch {
                    Write-Host "    Failed to decrypt $name : $_"
                }
            }
        }
        
        Write-Host "  $name = $($value.Substring(0, [Math]::Min($value.Length, 60)))$(if($value.Length -gt 60){'...'})"
        
        $expiresUtc = [long]$parts[4]
        $expiresUnix = if ($expiresUtc -gt 0) { ($expiresUtc / 1000000) - 11644473600 } else { -1 }
        
        $cookies += @{
            name = $name
            value = $value
            domain = $hostKey
            path = $cookiePath
            secure = [bool][int]$parts[5]
            httpOnly = [bool][int]$parts[6]
            sameSite = switch ([int]$parts[7]) { 0 { "None" } 1 { "Lax" } default { "Strict" } }
            expires = $expiresUnix
        }
    }
    
    $json = $cookies | ConvertTo-Json -Depth 3
    Set-Content -Path $outFile -Value $json -Encoding UTF8
    Write-Host "`n[5] Wrote $($cookies.Length) cookies to $outFile"
} else {
    Write-Host "[!] No sqlite3 available and download failed."
}

# Cleanup
if (Test-Path $tmpDb) { Remove-Item $tmpDb -Force }
Write-Host "[Done]"
