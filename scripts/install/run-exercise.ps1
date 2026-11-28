param(
  [Parameter(Mandatory)][string]$Source,
  [Parameter(Mandatory)][string]$Evidence,
  [string]$Pythonw,
  [ValidateSet('direct','venv')][string]$Launcher='direct',
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$Base='bbabdfe',
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$Target='fb501f8',
  [string]$Dependencies,
  [switch]$ConfigChange,
  [switch]$FailureAfterPatch,
  [switch]$Browse
)
$ErrorActionPreference='Stop'
if ([string]::IsNullOrWhiteSpace($Pythonw)) {
  throw 'Falta -Pythonw. Indica la ruta absoluta a pythonw.exe.'
}
if ($Pythonw -notmatch '^(?:[a-zA-Z]:[\\/]|[\\/]{2}[^\\/]+[\\/][^\\/]+[\\/])') {
  throw '-Pythonw requiere una ruta absoluta a pythonw.exe.'
}
if ([IO.Path]::GetFileName($Pythonw) -ine 'pythonw.exe' -or !(Test-Path -LiteralPath $Pythonw -PathType Leaf)) {
  throw "No existe pythonw.exe en la ruta indicada por -Pythonw: $Pythonw"
}
$driver=(Get-Item -LiteralPath $Pythonw).FullName
$closedRoot=Join-Path ([IO.Path]::GetTempPath()) ('hoard-install-closed-' + [guid]::NewGuid().ToString('N'))
$env:HOARD_HUB_URL='http://127.0.0.1:9'
$env:HOARD_HUB_TOKEN_FILE=Join-Path $closedRoot 'hub-token'
$env:HOARD_HUB_AUTOSTART='0'
$env:CYRANO_URL='http://127.0.0.1:9'
$env:CYRANO_TOKEN_FILE=Join-Path $closedRoot 'cyrano-token'
$env:VITRUVIUS_URL='http://127.0.0.1:9'
$env:VITRUVIUS_TOKEN_FILE=Join-Path $closedRoot 'vitruvius-token'
$env:HOARD_FAUSTUS_URL='http://127.0.0.1:9'
$env:HOARD_FAUSTUS_TOKEN=''
$env:HOARD_LLM_URL='http://127.0.0.1:9'
$env:HOARD_COMFY_URL='http://127.0.0.1:9'
$env:FAUSTUS_DIR=$closedRoot
$env:OMP_NUM_THREADS='1'
$env:CUDA_VISIBLE_DEVICES='-1'
$env:PYTHONDONTWRITEBYTECODE='1'

$argsForDriver=@('--source',$Source,'--evidence',$Evidence,'--launcher',$Launcher,'--base',$Base,'--target',$Target)
if ($Dependencies) {
  $env:PYTHONPATH=$Dependencies
  $argsForDriver+=@('--dependencies',$Dependencies)
}
if ($Browse) { $argsForDriver+='--browse' }
if ($ConfigChange) { $argsForDriver+='--config-change' }
if ($FailureAfterPatch) { $argsForDriver+='--failure-after-patch' }
& $driver -B "$PSScriptRoot\desktop-run.py" @argsForDriver | Out-Host
exit $LASTEXITCODE
