param(
  [Parameter(Mandatory)][string]$Source,
  [Parameter(Mandatory)][string]$Evidence,
  [ValidateSet('direct','venv')][string]$Launcher='direct',
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$Base='bbabdfe',
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$Target='fb501f8',
  [string]$Dependencies,
  [switch]$ConfigChange,
  [switch]$FailureAfterPatch,
  [switch]$Browse
)
$ErrorActionPreference='Stop'
$env:HOARD_HUB_URL='http://127.0.0.1:9'
$env:HOARD_HUB_TOKEN_FILE='E:\nonexistent\hub-token'
$env:HOARD_HUB_AUTOSTART='0'
$env:CYRANO_URL='http://127.0.0.1:9'
$env:CYRANO_TOKEN_FILE='E:\nonexistent\token'
$env:VITRUVIUS_URL='http://127.0.0.1:9'
$env:VITRUVIUS_TOKEN_FILE='E:\nonexistent\token'
$env:HOARD_FAUSTUS_URL='http://127.0.0.1:9'
$env:HOARD_FAUSTUS_TOKEN=''
$env:HOARD_LLM_URL='http://127.0.0.1:9'
$env:HOARD_COMFY_URL='http://127.0.0.1:9'
$env:FAUSTUS_DIR=Join-Path ([IO.Path]::GetTempPath()) 'hoard-install-closed'
$env:OMP_NUM_THREADS='1'
$env:CUDA_VISIBLE_DEVICES=''
$env:PYTHONDONTWRITEBYTECODE='1'

$argsForDriver=@('--source',$Source,'--evidence',$Evidence,'--launcher',$Launcher,'--base',$Base,'--target',$Target)
if ($Dependencies) {
  $env:PYTHONPATH=$Dependencies
  $argsForDriver+=@('--dependencies',$Dependencies)
}
if ($Browse) { $argsForDriver+='--browse' }
if ($ConfigChange) { $argsForDriver+='--config-change' }
if ($FailureAfterPatch) { $argsForDriver+='--failure-after-patch' }
& 'C:\Python313\pythonw.exe' -B "$PSScriptRoot\desktop-run.py" @argsForDriver | Out-Host
exit $LASTEXITCODE
