# mcp_bekotes.ps1  (v2)
# Az ALPACA MCP SZERVER bekotese a Claude Desktopba -- KIZAROLAG ELEMZESRE.
#
# MIT CSINAL:
#   1. A .env-bol olvassa az Alpaca kulcsokat (nem irja ki, nem masolja mashova).
#   2. Ha van 'uvx': azt hasznalja. Ha NINCS: kulon Python venv-et keszit
#      (D:\Alpaca_Kereskedo_Bot\mcp_venv) es abba telepiti a szervert --
#      a bot sajat venv-jehez NEM nyul, igy fuggoseg-utkozes nem lehet.
#   3. Beirja az "alpaca" szervert a claude_desktop_config.json-ba ugy, hogy a
#      KERESKEDO eszkozok KI VANNAK ZARVA (ALPACA_TOOLSETS szures).
#   4. A meglevo configrol biztonsagi mentest keszit.
#
# MIERT NINCS 'trading' TOOLSET:
#   A hivatalos szerver 'trading' csomagja EGYUTT tartalmazza az olvasast
#   (get_orders, poziciok) es az IRAST (order-kuldes, cancel_all, zaras).
#   Nem valaszthato szet, ezert teljesen kimarad. A megbizas-eletciklus
#   tovabbra is a bot sajat naplojabol jon (logs/megbizas_esemenyek.csv).
#
# FUTTATAS (PowerShell, a bot mappajabol):
#   cd D:\Alpaca_Kereskedo_Bot
#   powershell -ExecutionPolicy Bypass -File .\mcp_bekotes.ps1
#
# Utana: Claude Desktop TELJES ujrainditasa.

$ErrorActionPreference = "Stop"

# ---------- 1. kulcsok a .env-bol ----------
$envPath = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"
if (-not (Test-Path $envPath)) { throw ".env nem talalhato itt: $envPath" }

$kulcsok = @{}
Get-Content $envPath | ForEach-Object {
    if ($_ -match '^\s*(ALPACA_API_KEY|ALPACA_SECRET_KEY)\s*=\s*(.+?)\s*$') {
        $kulcsok[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
    }
}
if (-not $kulcsok["ALPACA_API_KEY"] -or -not $kulcsok["ALPACA_SECRET_KEY"]) {
    throw "Az ALPACA_API_KEY / ALPACA_SECRET_KEY nem talalhato a .env-ben."
}
Write-Host "[1/4] Kulcsok beolvasva a .env-bol (nem irodnak ki)." -ForegroundColor Green

# ---------- 2. futtato kivalasztasa: uvx VAGY sajat venv ----------
$uvxVan = $false
try { $null = Get-Command uvx -ErrorAction Stop; $uvxVan = $true } catch {}

if ($uvxVan) {
    Write-Host "[2/4] uvx elerheto -- azt hasznaljuk." -ForegroundColor Green
    $parancs = "uvx"
    $argok   = @("alpaca-mcp-server")
} else {
    Write-Host "[2/4] Nincs uvx -- kulon Python venv keszul (a bot venv-jet NEM erinti)..." -ForegroundColor Yellow

    # python kereses: py launcher, majd python
    $py = $null
    foreach ($jelolt in @("py", "python")) {
        try { $null = & $jelolt --version 2>$null; $py = $jelolt; break } catch {}
    }
    if (-not $py) { throw "Nem talalok Pythont (se 'py', se 'python'). Telepitsd, vagy telepitsd az uv-t." }

    $venvDir = Join-Path (Split-Path $PSScriptRoot -Parent) "mcp_venv"
    $exe     = Join-Path $venvDir "Scripts\alpaca-mcp-server.exe"

    if (-not (Test-Path $exe)) {
        Write-Host "      venv letrehozasa: $venvDir"
        if ($py -eq "py") { & py -3 -m venv $venvDir } else { & python -m venv $venvDir }
        $pip = Join-Path $venvDir "Scripts\pip.exe"
        Write-Host "      alpaca-mcp-server telepitese (ez eltarthat 1-2 percig)..."
        & $pip install --quiet --upgrade pip
        & $pip install --quiet alpaca-mcp-server
        if (-not (Test-Path $exe)) { throw "A telepites lefutott, de nem jott letre: $exe" }
    } else {
        Write-Host "      mar telepitve: $exe" -ForegroundColor Green
    }
    $parancs = $exe
    $argok   = @()
}

# ---------- 3. Claude Desktop config ----------
$configPath = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
if (Test-Path $configPath) {
    $mentes = "$configPath.mentes_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
    Copy-Item $configPath $mentes
    Write-Host "[3/4] Biztonsagi mentes: $mentes" -ForegroundColor Yellow
    $config = Get-Content $configPath -Raw | ConvertFrom-Json
} else {
    Write-Host "[3/4] Meg nincs config -- uj keszul." -ForegroundColor Yellow
    $config = [pscustomobject]@{}
}
if (-not $config.PSObject.Properties["mcpServers"]) {
    $config | Add-Member -NotePropertyName "mcpServers" -NotePropertyValue ([pscustomobject]@{})
}

# ---------- 4. az alpaca bejegyzes -- ELEMZO toolsetek, 'trading' NELKUL ----------
$alpaca = [pscustomobject]@{
    command = $parancs
    args    = $argok
    env     = [pscustomobject]@{
        ALPACA_API_KEY     = $kulcsok["ALPACA_API_KEY"]
        ALPACA_SECRET_KEY  = $kulcsok["ALPACA_SECRET_KEY"]
        ALPACA_PAPER_TRADE = "true"
        # elemzo csomagok -- a 'trading' (order-kuldes/zaras) SZANDEKOSAN nincs benne:
        ALPACA_TOOLSETS    = "account,assets,stock-data,crypto-data,news,index-data,corporate-actions"
    }
}

if ($config.mcpServers.PSObject.Properties["alpaca"]) {
    $config.mcpServers.alpaca = $alpaca
    Write-Host "[4/4] A meglevo 'alpaca' bejegyzes frissitve." -ForegroundColor Yellow
} else {
    $config.mcpServers | Add-Member -NotePropertyName "alpaca" -NotePropertyValue $alpaca
    Write-Host "[4/4] Uj 'alpaca' bejegyzes hozzaadva." -ForegroundColor Green
}

$configDir = Split-Path $configPath
if (-not (Test-Path $configDir)) { New-Item -ItemType Directory -Path $configDir | Out-Null }
# BOM NELKULI UTF-8 (a PS 5.1 Set-Content BOM-ot irna, azt a JSON-olvaso nem szereti)
$json = $config | ConvertTo-Json -Depth 10
[System.IO.File]::WriteAllText($configPath, $json, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "KESZ: $configPath" -ForegroundColor Green
Write-Host ""
Write-Host "Kovetkezo lepes: Claude Desktop TELJES ujrainditasa (kilepes + inditas)."
Write-Host "Ellenorzes a chatben:"
Write-Host "  1. 'Kerd le az Alpaca szamlam egyenleget'  -> mennie kell"
Write-Host "  2. 'Adj le egy megbizast 1 AAPL-re'        -> vissza kell utasitania"
Write-Host "     (a trading eszkozok nincsenek bekotve)"
