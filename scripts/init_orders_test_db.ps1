$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $repo
try {
    $found = & docker compose exec -T orders-db psql -U eventhub -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='eventhub_orders_test'"
    if ($LASTEXITCODE -ne 0) { throw 'Could not query the orders database. Is Docker Compose running?' }
    if ("$found".Trim() -ne '1') {
        & docker compose exec -T orders-db createdb -U eventhub eventhub_orders_test
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the isolated order test database.' }
    }
    foreach ($file in Get-ChildItem -File -LiteralPath (Join-Path $repo 'services\orders\sql') -Filter '*.sql' | Sort-Object Name) {
        Get-Content -Raw -LiteralPath $file.FullName | & docker compose exec -T orders-db psql -v ON_ERROR_STOP=1 -U eventhub -d eventhub_orders_test
        if ($LASTEXITCODE -ne 0) { throw "Could not apply $($file.Name) to the order test database." }
    }
    Write-Host 'Order test database is ready.'
} finally {
    Pop-Location
}
