param(
  [Parameter(Mandatory)][string]$Source,
  [Parameter(Mandatory)][string]$Evidence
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

& 'C:\Python313\pythonw.exe' -B "$PSScriptRoot\desktop-run.py" --source $Source --evidence $Evidence | Out-Host
exit $LASTEXITCODE
