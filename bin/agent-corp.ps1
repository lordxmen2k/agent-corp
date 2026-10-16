# Agent Corp — PowerShell wrapper (for users who prefer PS over bash).
# Same commands as bin/agent-corp.sh and the Makefile.
#
# Run from the repo root:    .\bin\agent-corp.ps1 verify
# Or via pwsh:                pwsh .\bin\agent-corp.ps1 verify

param(
    [Parameter(Position=0)]
    [string]$Command = "help"
)

$ErrorActionPreference = "Stop"
$env:GIT_SSL_NO_VERIFY = if ($env:GIT_SSL_NO_VERIFY) { $env:GIT_SSL_NO_VERIFY } else { "1" }

# Load .env if present
if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        if ($_ -match "^\s*([^#][^=]+)=(.*)$") {
            $name = $matches[1].Trim()
            $value = $matches[2].Trim()
            [System.Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

$Compose = "docker compose"

function Show-Help {
    @"
agent-corp.ps1 - Agent Corp PowerShell wrapper

Usage: .\bin\agent-corp.ps1 <command>

Commands:
  build              Build all docker images
  up                 Start control-plane + dashboard (detached)
  down               Stop containers (keeps volumes)
  down-v             Stop + wipe volumes
  restart            down + up
  logs               Tail control-plane logs (Ctrl-C to exit)
  logs-all           Tail logs for all services
  status             Show running containers + control plane env
  verify             Hit /api/health, /api/companies, /api/catalog/quickstart
  v084-test          Confirm a spawned company has MINIMAX_API_KEY in its env
  v084-proxy-test    End-to-end: create company, hit proxy endpoints, cleanup
  test               Run offline unit tests
  test-live          Run e2e control plane boot test (needs fastapi)
  help               This message
"@
}

switch ($Command) {
    "build" {
        Write-Host "Building all images (this takes a few minutes the first time)..."
        & $Compose build --no-cache control-plane dashboard company-image
    }
    "up" {
        Write-Host "Building images from current source (this is what picks up v0.8.5)..."
        & $Compose build control-plane dashboard company-image
        Write-Host "Starting control-plane + dashboard..."
        & $Compose up -d control-plane dashboard
        Write-Host "Stack is starting. Wait ~5s then run:  .\bin\agent-corp.ps1 verify"
        Write-Host "(If a 500 mentions 'no such column: company.base_url', the image"
        Write-Host " wasn't rebuilt — re-run '.\bin\agent-corp.ps1 up' and check"
        Write-Host " the boot log for the 'migration v0.8.5' line.)"
    }
    "down"  { & $Compose down }
    "down-v" { & $Compose down -v }
    "restart" {
        & $Compose down
        Write-Host "Building images from current source (--no-cache)..."
        & $Compose build --no-cache control-plane dashboard company-image
        & $Compose up -d control-plane dashboard
        Write-Host "Stack restarted. Wait ~5s then run:  .\bin\agent-corp.ps1 verify"
    }
    "logs"     { & $Compose logs -f control-plane }
    "logs-all" { & $Compose logs -f }
    "status" {
        & $Compose ps
        Write-Host "---"
        Write-Host "Control plane env (API keys should appear below):"
        try {
            & $Compose exec -T control-plane env 2>$null | Select-String -Pattern "API_KEY|AGENT_CORP_"
        } catch { Write-Host "  (control plane not running)" }
    }
    "verify" {
        Write-Host "1. /api/health"
        try { (Invoke-WebRequest "http://localhost:8080/api/health" -UseBasicParsing).Content } catch { Write-Host "  FAILED: $_" }
        Write-Host ""
        Write-Host "2. /api/companies (was 500 in v0.8.1)"
        try { (Invoke-WebRequest "http://localhost:8080/api/companies" -UseBasicParsing).Content } catch { Write-Host "  FAILED: $_" }
        Write-Host ""
        Write-Host "3. /api/catalog/quickstart"
        try {
            $r = (Invoke-WebRequest "http://localhost:8080/api/catalog/quickstart" -UseBasicParsing).Content
            Write-Host ($r.Substring(0, [Math]::Min(300, $r.Length)))
        } catch { Write-Host "  FAILED: $_" }
        Write-Host ""
    }
    "v084-test" {
        $cid = (& $Compose ps --filter "name=agent-corp-company-" -q | Select-Object -First 1)
        if (-not $cid) {
            Write-Host "  (none - create a company in the dashboard first)"
            exit 1
        }
        Write-Host "Company container: $cid"
        Write-Host "Env (looking for *_API_KEY):"
        docker exec $cid env 2>$null | Select-String -Pattern "API_KEY|COMPANY_ID|COMPANY_PORT"
    }
    "v084-proxy-test" {
        Write-Host "Creating test company via Quick Start..."
        $body = '{"name":"agent-corp-ps-test","quickstart":true}'
        $resp = Invoke-RestMethod -Uri "http://localhost:8080/api/companies" -Method Post -ContentType "application/json" -Body $body
        $cid = $resp.id
        Write-Host "  company id: $cid"
        Write-Host "  base_url:   $($resp.base_url)"
        Write-Host ""
        foreach ($ep in @("agents", "tasks", "pings")) {
            try {
                $r = Invoke-WebRequest "http://localhost:8080/api/companies/$cid/$ep" -UseBasicParsing
                Write-Host "  /api/companies/$cid/$ep -> HTTP $($r.StatusCode)"
            } catch {
                $code = $_.Exception.Response.StatusCode.value__
                Write-Host "  /api/companies/$cid/$ep -> HTTP $code"
            }
        }
        Write-Host ""
        Write-Host "Cleaning up..."
        Invoke-RestMethod -Uri "http://localhost:8080/api/companies/$cid" -Method Delete | Out-Null
        Write-Host "  done"
    }
    "test" {
        Push-Location control-plane
        try { python -m unittest discover -s tests -v 2>&1 | Select-Object -Last 30 } finally { Pop-Location }
    }
    "test-live" {
        Push-Location control-plane
        try { python -m unittest tests.test_control_plane_boot -v 2>&1 | Select-Object -Last 40 } finally { Pop-Location }
    }
    "help" { Show-Help }
    default {
        Write-Host "Unknown command: $Command"
        Show-Help
        exit 1
    }
}
