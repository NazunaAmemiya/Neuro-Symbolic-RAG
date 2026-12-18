param(
    [Parameter(Mandatory = $true)][string]$SecretFile,
    [Parameter(Mandatory = $true)][string]$Question,
    [string]$QdrantUrl = 'http://127.0.0.1:6335',
    [string]$PackageFilter,
    [string]$Model = 'deepseek-flash'
)

$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectDir '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'Run uv sync --python 3.11 --extra baseline first.'
}
if (-not (Test-Path -LiteralPath $SecretFile)) {
    throw 'DeepSeek secret file was not found.'
}

$entry = Get-Content -LiteralPath $SecretFile |
    Where-Object { $_ -match '^DEEPSEEK_API_KEY=' } |
    Select-Object -First 1
if ([string]::IsNullOrWhiteSpace($entry)) {
    throw 'DEEPSEEK_API_KEY is missing from the external secret file.'
}
$key = $entry.Substring('DEEPSEEK_API_KEY='.Length).Trim()
if ([string]::IsNullOrWhiteSpace($key) -or $key -match 'REPLACE_WITH|CHANGE_ME|replace-with') {
    throw 'Replace the placeholder in the external secret file.'
}

$previousKey = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'Process')
try {
    [Environment]::SetEnvironmentVariable('DEEPSEEK_API_KEY', $key, 'Process')
    Push-Location -LiteralPath $projectDir
    try {
        $arguments = @(
            '-X', 'utf8', 'scripts/hybrid_baseline.py', 'ask',
            '--runtime-dir', 'data/runtime/full_corpus',
            '--qdrant-url', $QdrantUrl,
            '--question', $Question,
            '--deepseek-model', $Model
        )
        if (-not [string]::IsNullOrWhiteSpace($PackageFilter)) {
            $arguments += @('--package-filter', $PackageFilter)
        }
        & $python @arguments
        if ($LASTEXITCODE -ne 0) { throw 'DeepSeek baseline command failed.' }
    }
    finally {
        Pop-Location
    }
}
finally {
    [Environment]::SetEnvironmentVariable('DEEPSEEK_API_KEY', $previousKey, 'Process')
}
