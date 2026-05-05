# PowerShell: 精确测每个 SSE chunk 到达时刻 (.NET HttpClient)
param(
  [string]$Url = "http://127.0.0.1:8080/v1/chat/completions",
  [string]$Key = "sk-bridge-a1ae434c57fa9f265debd700349af5da904eaa2711e7fc5c66c353b87fe18069",
  [string]$Label = "bridge-local"
)

$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [TimeSpan]::FromSeconds(60)

$req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Url)
$req.Headers.Authorization = [System.Net.Http.Headers.AuthenticationHeaderValue]::new("Bearer", $Key)

$body = '{"model":"gemini-2.5-flash","messages":[{"role":"user","content":"用大概 200 字介绍一下黑洞"}],"stream":true}'
$req.Content = New-Object System.Net.Http.StringContent($body, [System.Text.Encoding]::UTF8, "application/json")

Write-Host "=== [$Label] ==="
$t0 = [DateTime]::Now
$resp = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).Result
$stream = $resp.Content.ReadAsStreamAsync().Result
$reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)

$cnt = 0
$first = $null
$last = $null
while (-not $reader.EndOfStream) {
  $line = $reader.ReadLine()
  if ($line -and $line.StartsWith("data: ")) {
    $cnt++
    $now = [DateTime]::Now
    $ms = [int]($now - $t0).TotalMilliseconds
    if ($cnt -eq 1) { $first = $ms }
    $last = $ms
    if ($cnt -le 25) { Write-Host ("  #{0,2} +{1,5}ms  {2}" -f $cnt, $ms, $line.Substring(0, [Math]::Min(60, $line.Length))) }
  }
}
$reader.Close()
$client.Dispose()
Write-Host ("  total: $cnt chunks, first +${first}ms, last +${last}ms, span: $($last-$first)ms")
