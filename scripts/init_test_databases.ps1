$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$targets = @(
    @{ Service='orders-db'; Database='eventhub_orders_test'; Folder='orders' },
    @{ Service='availability-db'; Database='eventhub_availability_test'; Folder='availability' },
    @{ Service='payments-db'; Database='eventhub_payments_test'; Folder='payments' },
    @{ Service='tickets-db'; Database='eventhub_tickets_test'; Folder='tickets' },
    @{ Service='identity-db'; Database='eventhub_identity_test'; Folder='identity' },
    @{ Service='dashboard-db'; Database='eventhub_dashboard_test'; Folder='dashboard' },
    @{ Service='notifications-db'; Database='eventhub_notifications_test'; Folder='notifications' }
)
Push-Location $repo
try {
    foreach ($target in $targets) {
        $service = $target.Service
        $database = $target.Database
        $found = & docker compose exec -T $service psql -U eventhub -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$database'"
        if ($LASTEXITCODE -ne 0) { throw "Could not query $service. Is Docker Compose running?" }
        if ("$found".Trim() -ne '1') {
            & docker compose exec -T $service createdb -U eventhub $database
            if ($LASTEXITCODE -ne 0) { throw "Could not create $database." }
        }
        $sqlFolder = Join-Path $repo "services\$($target.Folder)\sql"
        foreach ($file in Get-ChildItem -File -LiteralPath $sqlFolder -Filter '*.sql' | Sort-Object Name) {
            Get-Content -Raw -LiteralPath $file.FullName | & docker compose exec -T $service psql -v ON_ERROR_STOP=1 -U eventhub -d $database
            if ($LASTEXITCODE -ne 0) { throw "Could not apply $($file.Name) to $database." }
        }
    }
    Write-Host 'Isolated service test databases are ready.'
} finally {
    Pop-Location
}
