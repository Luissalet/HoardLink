# Launch the isolated fixture or supervise the administrative pilot phases.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Hub', 'Custodia', 'Aceptar', 'Quitar', 'Vigia', 'Fixture')][string]$Modo,
    [Parameter(Mandatory)][string]$Controlador,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$ControladorSHA256,
    [Parameter(Mandatory)][string]$Plan,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$PlanSHA256,
    [Parameter(Mandatory)][string]$Evidencia,
    [switch]$OperadorAvisado
)

$ErrorActionPreference = 'Stop'
if ($Modo -in @('Hub','Custodia','Aceptar','Vigia') -and !$OperadorAvisado) {
    throw 'El piloto requiere aviso previo al operador.'
}
$controllerFile = Get-Item -LiteralPath $Controlador
$planFile = Get-Item -LiteralPath $Plan
$evidenceRoot = Get-Item -LiteralPath $Evidencia
if ($controllerFile.PSIsContainer -or $controllerFile.Extension -ne '.exe' -or
    $planFile.PSIsContainer -or !$evidenceRoot.PSIsContainer) {
    throw 'Indique el ejecutable revisado, el plan y una carpeta de evidencia existente.'
}
foreach ($item in @($controllerFile, $planFile, $evidenceRoot)) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Ruta con enlace: $($item.FullName)"
    }
}
if ((Get-FileHash -LiteralPath $controllerFile.FullName -Algorithm SHA256).Hash -ne $ControladorSHA256) {
    throw 'La huella del controlador no coincide con la revisada.'
}

if ((Get-FileHash -LiteralPath $planFile.FullName -Algorithm SHA256).Hash -ne $PlanSHA256) {
    throw 'La huella del plan no coincide con la revisada.'
}

$env:HOARD_HUB_URL = 'http://127.0.0.1:9'
$env:HOARD_HUB_TOKEN_FILE = 'E:\nonexistent\hub-token'
$env:HOARD_HUB_AUTOSTART = '0'
$env:CYRANO_URL = 'http://127.0.0.1:9'
$env:CYRANO_TOKEN_FILE = 'E:\nonexistent\token'
$env:VITRUVIUS_URL = 'http://127.0.0.1:9'
$env:VITRUVIUS_TOKEN_FILE = 'E:\nonexistent\token'
$env:HOARD_FAUSTUS_URL = 'http://127.0.0.1:9'
$env:HOARD_FAUSTUS_TOKEN = ''
$env:HOARD_LLM_URL = 'http://127.0.0.1:9'
$env:HOARD_COMFY_URL = 'http://127.0.0.1:9'

$spec = Get-Content -LiteralPath $planFile.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
if ($spec.installation_id -cnotmatch '^[0-9a-f]{32}$' -or
    $spec.hub_sid -notmatch '^S-1-5-21-(?:[0-9]+-){3}[0-9]+$' -or
    $spec.hub_url -cne 'http://127.0.0.1:54167') {
    throw 'Plan de piloto inválido.'
}
$pilotData = Join-Path (Join-Path $evidenceRoot.Parent.FullName 'pilot-data') $spec.installation_id
if ($spec.hub_data_dir -ine $pilotData) {
    throw 'El plan debe limitar los datos del Hub aislado a su hoja del piloto.'
}

if ($Modo -eq 'Hub') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    if ($identity.User.Value -ne $spec.hub_sid) {
        throw 'Lance el Hub desde la sesión autorizada de su cuenta dedicada.'
    }
    $handoff = Get-Item -LiteralPath (Join-Path $evidenceRoot.FullName 'hub-handoff')
    if (!$handoff.PSIsContainer -or ($handoff.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'La entrega del Hub debe ser una carpeta real del piloto.'
    }
    $ready = Join-Path $handoff.FullName ($spec.installation_id + '.hub-ready.json')
    if (Test-Path -LiteralPath $ready) { throw 'Ya hay un recibo de Hub para este id.' }
    $env:FAUSTUS_DIR = Join-Path $pilotData 'faustus'
    & ($controllerFile.FullName) isolated-hub --plan $planFile.FullName --ready-receipt $ready
    exit $LASTEXITCODE
}

if ($Modo -eq 'Vigia') {
    $env:FAUSTUS_DIR = Join-Path $pilotData 'watch-faustus'
    $watch = Join-Path $evidenceRoot.FullName 'watch-handoff'
    & ($controllerFile.FullName) watch --handoff $watch --installation-id $spec.installation_id
    exit $LASTEXITCODE
}

$run = Join-Path $evidenceRoot.FullName ("acceptance-" + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $run | Out-Null
$env:FAUSTUS_DIR = Join-Path $run 'faustus'
if ($Modo -eq 'Fixture') {
    $receipt = Join-Path $run 'ordinary-fixture.json'
    & ($controllerFile.FullName) fixture-private --plan $planFile.FullName --receipt $receipt
    exit $LASTEXITCODE
}
$supervisor = Join-Path $PSScriptRoot 'acceptance_supervisor.py'
& 'C:\Python313\python.exe' -I -B $supervisor $Modo $controllerFile.FullName $planFile.FullName $run $evidenceRoot.FullName
exit $LASTEXITCODE
