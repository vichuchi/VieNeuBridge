$body = @{
    text = "Xin chao, day la thu nghiem pyVideoTrans"
    language = "vi"
    voice = "narrator"
    rate = "0"
    ostype = "win32"
    extra = ""
}

Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/tts" -ContentType "application/x-www-form-urlencoded" -Body $body | ConvertTo-Json -Depth 5
