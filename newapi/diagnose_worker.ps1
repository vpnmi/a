$headers = @{
    "Content-Type" = "application/json"
}

# 这是一个测试你 Cloudflare Workers 代理是否真的能把请求传给 Google 的脚本
# 我们尝试请求一个不存在的路径，看 Google 机器人会不会回话
$WorkerUrl = "https://dailigemini.shenjiewang1.workers.dev/v1/models"

try {
    $response = Invoke-WebRequest -Uri $WorkerUrl -Method Get -Headers $headers -ErrorAction Stop
    Write-Host ">>> 代理连接成功！ Google 已响应。 <<<"
} catch {
    Write-Host ">>> 代理似乎有问题或被封锁了。 <<<"
    Write-Host "错误详情: " $_.Exception.Message
}
