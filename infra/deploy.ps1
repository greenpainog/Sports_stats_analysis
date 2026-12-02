<#
Deploys the stats API to Azure (see docs/AZURE.md). Run from the project root, after `az login`:

    powershell -ExecutionPolicy Bypass -File infra\deploy.ps1

Code changes merged to main deploy themselves (.github/workflows/deploy.yml); run this
for the first deploy, after changing infra/main.bicep, or to change a key in .env.

Safe to run again: it updates what exists. Steps:
  1. select the subscription and make sure the Azure services we use are enabled on it
  2. create the resource group, the storage account and the registry (infra/main.bicep, deployApp=false)
  3. upload a consistent copy of the database to the private blob container
  4. build the Docker image and push it to the registry, tagged with the git commit
  5. deploy the Container App (main.bicep again, deployApp=true) and wait for /health

Reads OPENAI_API_KEY and SPORTS_API_KEY from .env and passes them to Azure as secrets.
They are never printed, and the temporary parameters file holding them is deleted at the end.
#>
param(
    [string]$Subscription = "b7297341-1539-4056-ae61-4237de4938a8",
    [string]$ResourceGroup = "basketball-stats",
    [string]$Location = "northeurope",
    [switch]$SkipDatabase  # keep the database already in Azure (e.g. for a code-only deploy)
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Invoke-Az {
    # az is a .cmd file: a failure shows up in $LASTEXITCODE, not as an exception.
    $output = az @args --only-show-errors
    if ($LASTEXITCODE -ne 0) { throw "az $($args[0]) $($args[1]) failed (exit $LASTEXITCODE)" }
    $output
}

function Read-DotEnv([string]$Name) {
    $line = Get-Content .env | Where-Object { $_ -match "^\s*$Name\s*=" } | Select-Object -First 1
    if (-not $line) { throw "$Name is missing from .env" }
    ($line -split "=", 2)[1].Trim().Trim('"').Trim("'")
}

$openAiKey = Read-DotEnv "OPENAI_API_KEY"
$appKey = Read-DotEnv "SPORTS_API_KEY"
if ($appKey.Length -lt 32) { throw "SPORTS_API_KEY in .env should be at least 32 characters" }

Write-Host "1/5 Subscription and services"
Invoke-Az account set --subscription $Subscription | Out-Null
foreach ($provider in "Microsoft.App", "Microsoft.ContainerRegistry", "Microsoft.OperationalInsights",
                      "Microsoft.Storage", "Microsoft.ManagedIdentity") {
    Invoke-Az provider register --namespace $provider --wait | Out-Null
}
$deployer = (Invoke-Az ad signed-in-user show --query id -o tsv).Trim()

Write-Host "2/5 Resource group, storage and registry"
Invoke-Az group create --name $ResourceGroup --location $Location | Out-Null
$outputs = Invoke-Az deployment group create --resource-group $ResourceGroup --name infra `
    --template-file infra/main.bicep --parameters deployApp=false deployerPrincipalId=$deployer `
    --query properties.outputs -o json | Out-String | ConvertFrom-Json
$server = $outputs.registryServer.value

if (-not $SkipDatabase) {
    Write-Host "3/5 Database upload"
    # SQLite's backup API gives a consistent copy even if the daily update is writing.
    $snapshot = "data/upload-snapshot.db"
    & .venv\Scripts\python.exe -c "import sqlite3; s = sqlite3.connect('data/sports_analytics.db'); d = sqlite3.connect('$snapshot'); s.backup(d); d.close(); s.close()"
    if ($LASTEXITCODE -ne 0) { throw "Could not copy the database" }
    try {
        # A new role assignment can take a few minutes to reach Storage: retry until it does.
        for ($try = 1; ; $try++) {
            az storage blob upload --auth-mode login --account-name $outputs.storageAccount.value `
                --container-name $outputs.databaseContainer.value --name $outputs.databaseBlob.value `
                --file $snapshot --overwrite --only-show-errors | Out-Null
            if ($LASTEXITCODE -eq 0) { break }
            if ($try -ge 8) { throw "Database upload failed" }
            Write-Host "   upload not allowed yet (permissions still spreading), retrying in 30 s"
            Start-Sleep 30
        }
    } finally { Remove-Item $snapshot -ErrorAction SilentlyContinue }
} else { Write-Host "3/5 Database upload skipped" }

Write-Host "4/5 Docker image"
$tag = (git rev-parse --short HEAD).Trim()
if (git status --porcelain -- api agent analysis database ingestion llm Dockerfile requirements.txt) {
    $tag = "$tag-dirty"  # the image has changes that aren't committed yet
}
$image = "$server/stats-api:$tag"
docker build -t $image .
if ($LASTEXITCODE -ne 0) { throw "docker build failed" }
Invoke-Az acr login --name $outputs.registryName.value | Out-Null
docker push $image
if ($LASTEXITCODE -ne 0) { throw "docker push failed" }

Write-Host "5/5 Container App"
# Secrets go in a temporary parameters file, not on the command line.
$parameters = Join-Path $env:TEMP "stats-deploy-$([guid]::NewGuid()).json"
$json = @{
    '$schema' = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
    contentVersion = "1.0.0.0"
    parameters = @{
        deployApp = @{ value = $true }
        imageTag = @{ value = $tag }
        deployerPrincipalId = @{ value = $deployer }
        openAiApiKey = @{ value = $openAiKey }
        appApiKey = @{ value = $appKey }
    }
} | ConvertTo-Json -Depth 5
# UTF-8 without a byte-order mark (Windows PowerShell's utf8 adds one, which az may reject).
[IO.File]::WriteAllText($parameters, $json, (New-Object Text.UTF8Encoding $false))
try {
    $outputs = Invoke-Az deployment group create --resource-group $ResourceGroup --name app `
        --template-file infra/main.bicep --parameters "@$parameters" `
        --query properties.outputs -o json | Out-String | ConvertFrom-Json
} finally { Remove-Item $parameters -ErrorAction SilentlyContinue }

$url = $outputs.appUrl.value
Write-Host "Waiting for $url/health (the first start downloads the database)"
for ($try = 1; $try -le 20; $try++) {
    try {
        $health = Invoke-RestMethod "$url/health" -TimeoutSec 60
        Write-Host "Up: $($health | ConvertTo-Json -Compress)"
        Write-Host "Done. Open $url/docs, click Authorize and paste SPORTS_API_KEY from .env."
        exit 0
    } catch { Start-Sleep 15 }
}
throw "The app didn't answer /health; check the logs: az containerapp logs show -g $ResourceGroup -n stats-api"
