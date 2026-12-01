$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
# Keep local sandbox and the domestic model endpoint outside the system proxy.
$bypass = @($env:NO_PROXY -split ',' | Where-Object { $_ }) + @('127.0.0.1', 'localhost', '::1', 'dashscope.aliyuncs.com')
$env:NO_PROXY = ($bypass | Select-Object -Unique) -join ','
$env:no_proxy = $env:NO_PROXY
& uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
exit $LASTEXITCODE
