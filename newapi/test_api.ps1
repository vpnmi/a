$headers = @{
    "Content-Type" = "application/json"
    "Authorization" = "Bearer sk-DYy807TLoRAwH1yels6MnsVVvULecmI6MsO8NleFHaVObySR"
}

$body = @{
    model = "deepseek-chat"
    messages = @(
        @{
            role = "user"
            content = "Hello! Please reply 'Test Successful' in Chinese if you receive this."
        }
    )
} | ConvertTo-Json -Depth 3

# Send the request and format the response to show the text cleanly
try {
    $response = Invoke-RestMethod -Uri "http://81.68.81.201:3000/v1/chat/completions" -Method Post -Headers $headers -Body $body
    Write-Host ">>> Request passed seamlessly through your New API! <<<"
    Write-Host "Model Reply: " $response.choices[0].message.content
} catch {
    Write-Host "Error occurred:"
    Write-Host $_.Exception.Response
}
