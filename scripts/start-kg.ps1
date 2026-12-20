$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $root
$secret = Join-Path $root 'data/runtime/neo4j/password.txt'
New-Item -ItemType Directory -Force (Split-Path $secret) | Out-Null
if (-not (Test-Path -LiteralPath $secret)) {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [IO.File]::WriteAllText($secret, [BitConverter]::ToString($bytes).Replace('-', ''))
}
$env:NEO4J_PASSWORD = [IO.File]::ReadAllText($secret).Trim()
try {
    docker compose -f compose.yaml -f compose.kg.yaml up -d neo4j
    if ($LASTEXITCODE -ne 0) { throw 'Neo4j startup failed' }
    Write-Host 'Neo4j pilot is starting at bolt://127.0.0.1:7688'
} finally {
    Remove-Item Env:NEO4J_PASSWORD -ErrorAction SilentlyContinue
}
