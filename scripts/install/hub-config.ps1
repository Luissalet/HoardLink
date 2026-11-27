function JsonKey($Value) {
  if ($Value -is [pscustomobject]) {
    [string[]]$names=@($Value.PSObject.Properties.Name)
    [Array]::Sort($names,[StringComparer]::Ordinal)
    $parts=foreach ($name in $names) {
      (ConvertTo-Json -InputObject $name -Compress)+':'+(JsonKey $Value.PSObject.Properties[$name].Value)
    }
    return '{'+($parts -join ',')+'}'
  }
  if ($Value -is [array]) {
    $parts=foreach ($item in $Value) { JsonKey $item }
    return '['+($parts -join ',')+']'
  }
  ConvertTo-Json -InputObject $Value -Compress
}
function RootsKey($Roots,[switch]$Unordered) {
  $paths=@($Roots|ForEach-Object { FullPath $_ })
  if ($Unordered) { $paths=@($paths|Sort-Object) }
  $paths -join '|'
}
function AssertConfigState($State) {
  if ($State -isnot [pscustomobject] -or
      (($State.PSObject.Properties.Name|Sort-Object) -join ',') -cne 'launch_overrides,roots' -or
      $State.roots -isnot [array] -or !$State.roots.Count -or $State.launch_overrides -isnot [pscustomobject]) {
    throw 'El estado declarado requiere únicamente roots y launch_overrides'
  }
  $roots=@(foreach ($root in $State.roots) {
    if ($root -isnot [string]) { throw 'Cada raíz debe ser una ruta absoluta' }
    $path=FullPath $root
    if (!(Test-Path -LiteralPath $path -PathType Container)) { throw "No existe la raíz $path" }
    if ($Isolated) {
      if (!(Inside $path $scope)) { throw "Raíz fuera del ensayo: $path" }
      PlainTestPath $path $temp
    }
    $path
  })
  if (@($roots|Select-Object -Unique).Count -ne $roots.Count) { throw 'Hay raíces repetidas' }
}
function AssertSameConfig($Actual,$Expected) {
  $actualOverrides=$Actual.launch_overrides
  if ($null -eq $actualOverrides) { $actualOverrides=[pscustomobject]@{} }
  if ((RootsKey $Actual.roots) -ne (RootsKey $Expected.roots) -or
      (JsonKey $actualOverrides) -cne (JsonKey $Expected.launch_overrides)) {
    throw 'No coinciden las raíces o launch_overrides declarados del Hub'
  }
}
function BytesSha([byte[]]$Bytes) {
  $sha=[Security.Cryptography.SHA256]::Create()
  try { [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-','') }
  finally { $sha.Dispose() }
}
function ConfigObject([byte[]]$Bytes) {
  $object=$Utf8.GetString($Bytes).TrimStart([char]0xfeff)|ConvertFrom-Json
  if ($object -isnot [pscustomobject]) { throw 'hub.json debe ser un objeto JSON' }
  $object
}
function StageHubConfig($Change) {
  $patch=FullPath $Change.patch_file
  if ($patch -eq $HubConfigFile -or $Change.patch_sha256 -notmatch '^[a-fA-F0-9]{64}$') {
    throw 'El parche requiere un archivo separado y su SHA-256'
  }
  if ($Isolated -and !(Inside $patch $scope)) { throw 'Parche fuera del ensayo' }
  if ($Isolated) { PlainTestPath $patch $temp }
  $bytes=[IO.File]::ReadAllBytes($patch)
  $patchSha=BytesSha $bytes
  if ($patchSha -ne $Change.patch_sha256) { throw 'El SHA-256 del parche no coincide' }
  $after=ConfigObject $bytes
  AssertConfigState $after
  $beforeBytes=[IO.File]::ReadAllBytes($HubConfigFile)
  $current=ConfigObject $beforeBytes
  AssertSameConfig $current $Change.before
  $beforePath=Join-Path $Registro 'hub-antes.json'
  $afterPath=Join-Path $Registro 'hub-despues.json'
  $beforeSha=BytesSha $beforeBytes
  [IO.File]::WriteAllBytes($beforePath,$beforeBytes)
  $built=ProcessHelper 'config-patch' @{before=$beforePath;before_sha256=$beforeSha;patch=$patch;
    patch_sha256=$patchSha;after=$afterPath}
  @{before_sha256=$beforeSha;after_sha256=$built.sha256;patch_sha256=$patchSha}
}
function SnapshotBytes($Name,$Sha) {
  $bytes=[IO.File]::ReadAllBytes((Join-Path $Registro $Name))
  if ((BytesSha $bytes) -ne $Sha) { throw "Cambió el archivo de registro $Name" }
  ,$bytes
}
function HubConfigSha { (Get-FileHash -LiteralPath $HubConfigFile -Algorithm SHA256).Hash }
function ReplaceHubConfig($FromSha,$ToName,$ToSha) {
  $bytes=SnapshotBytes $ToName $ToSha
  if ((HubConfigSha) -ne $FromSha) { throw 'Cambió hub.json desde la comprobación anterior' }
  if ($FromSha -eq $ToSha) { return }
  $pending="$HubConfigFile.$([Guid]::NewGuid().ToString('N')).pending"
  try {
    [IO.File]::WriteAllBytes($pending,$bytes)
    [IO.File]::Replace($pending,$HubConfigFile,[System.Management.Automation.Language.NullString]::Value)
  } finally {
    if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending }
  }
  if ((HubConfigSha) -ne $ToSha) { throw 'hub.json cambió durante la sustitución' }
}
