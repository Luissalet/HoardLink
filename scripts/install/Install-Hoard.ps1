param(
  [ValidateSet('Previo','Instalar','Volver','CerrarPrueba')][string]$Accion='Previo',
  [string]$Configuracion,
  [string]$Registro,
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$HubSha,
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$BoltagonSha,
  [ValidatePattern('^[a-fA-F0-9]{7,40}$')][string]$VitruviusSha,
  [ValidateSet('INSTALAR','VOLVER','CERRAR-PRUEBA')][string]$Confirmacion,
  [switch]$PrepararPrueba
)
$ErrorActionPreference='Stop'
$Utf8=[Text.UTF8Encoding]::new($false)
$BlockedPorts=8810,5253,5191,5232,5220,8815,59018
. (Join-Path $PSScriptRoot 'hub-config.ps1')

function FullPath([string]$Path) {
  if (!$Path -or ![IO.Path]::IsPathRooted($Path)) { throw "Ruta absoluta requerida: $Path" }
  [IO.Path]::GetFullPath($Path).TrimEnd('\','/')
}
function Inside($Path,$Root) {
  (FullPath $Path).StartsWith("$Root\",[StringComparison]::OrdinalIgnoreCase)
}
function PlainTestPath($Path,$Temp) {
  if (!(Inside $Path $Temp)) { throw "Ruta fuera del directorio temporal: $Path" }
  for ($here=$Path;$here -ne $Temp;$here=Split-Path -Parent $here) {
    $item=Get-Item -LiteralPath $here -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Enlace o unión en la prueba: $here" }
  }
}
function Save($Name,$Object) {
  $path=Join-Path $Registro $Name
  $temp="$path.pending"
  [IO.File]::WriteAllText($temp,(ConvertTo-Json -InputObject $Object -Depth 32),$Utf8)
  if ([IO.File]::Exists($path)) { [IO.File]::Replace($temp,$path,"$path.previous") }
  else { [IO.File]::Move($temp,$path) }
}
function Read($Name) { Get-Content -LiteralPath (Join-Path $Registro $Name) -Raw -Encoding UTF8|ConvertFrom-Json }
function Until([scriptblock]$Probe,[int]$Seconds,[string]$Label) {
  $clock=[Diagnostics.Stopwatch]::StartNew()
  do {
    $value=& $Probe
    if ($value) { return $value }
    Start-Sleep -Milliseconds 200
  } while ($clock.Elapsed.TotalSeconds -lt $Seconds)
  throw "Plazo agotado: $Label"
}
function ProcessHelper($Operation,$Request) {
  if ($Desktop) { $Request.desktop=$Desktop }
  $prefix='proceso-'+[Guid]::NewGuid().ToString('N')
  Save "$prefix.json" $Request
  $reply="$Registro\$prefix.result.json"
  $arguments='-B "{0}" {1} "{2}\{3}.json" "{4}"' -f $Helper,$Operation,$Registro,$prefix,$reply
  if ($Operation -eq 'launch') {
    # Win32_ProcessStartup.CreateFlags caused ReturnValue 21. The GUI broker sets the child flags.
    $startup=New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0}
    $created=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
      CommandLine=('"'+$cfg.hub.pythonw+'" '+$arguments)
      CurrentDirectory=$cfg.hub.repo
      ProcessStartupInformation=$startup
    }
    if ($created.ReturnValue -or !$created.ProcessId) { throw "WMI devolvió $($created.ReturnValue)" }
  } else {
    # Read-only and Git helpers are short-lived. They never create a console or use the shell.
    $start=[Diagnostics.ProcessStartInfo]::new($cfg.hub.pythonw,$arguments)
    $start.WorkingDirectory=$cfg.hub.repo
    $start.UseShellExecute=$false
    $start.CreateNoWindow=$true
    $child=[Diagnostics.Process]::Start($start)
    try {
      if (!$child.WaitForExit(130000) -or $child.ExitCode) { throw "Falló el auxiliar $Operation" }
    } finally { $child.Dispose() }
  }
  $answer=Until { if (Test-Path -LiteralPath $reply -PathType Leaf) { Read "$prefix.result.json" } } 135 $Operation
  if (!$answer.ok) { throw "$Operation falló: $($answer.type), Win32 $($answer.winerror). Ver $reply" }
  if ($Operation -eq 'launch') {
    $helperRoot=if ($answer.helper_launcher_pid) { $answer.helper_launcher_pid } else { $answer.helper_pid }
    if ($helperRoot -ne $created.ProcessId) { throw 'El auxiliar no coincide con el recibo de WMI' }
  }
  $answer
}
function Git($Repo,[string[]]$Argv,[switch]$AllowExitOne) {
  $options=@('--no-optional-locks','-c','core.hooksPath=NUL','-c','core.fsmonitor=false','-c','submodule.recurse=false')
  $answer=ProcessHelper 'console' @{cwd=$Repo;argv=@($GitExe)+$options+@('-C',$Repo)+$Argv}
  if ($answer.exit -and !($AllowExitOne -and $answer.exit -eq 1)) { throw "Git $($Argv[0]) falló en $Repo. $($answer.err)" }
  if ($AllowExitOne) { return ($answer.exit -eq 0) }
  $answer.out.TrimEnd()
}
function ListenerPids([int]$Port) {
  $errors=@()
  $rows=@(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue -ErrorVariable errors)
  foreach ($entry in $errors) {
    if ($entry.FullyQualifiedErrorId -notlike 'CmdletizationQuery_NotFound*') { throw "No se pudo inspeccionar el puerto $Port" }
  }
  $rows|Select-Object -ExpandProperty OwningProcess -Unique
}
function HubProcess {
  $port=[int]$cfg.hub.port
  $ids=@(ListenerPids $port)
  if (!$ids.Count) { return }
  if ($ids.Count -ne 1) { throw "Varios propietarios en $port" }
  $process=Get-CimInstance Win32_Process -Filter "ProcessId=$($ids[0])"
  if (!$process) {
    Until { !@(ListenerPids $port).Count } 30 "fila TCP residual en $port" | Out-Null
    return
  }
  if ($process.CommandLine -notmatch '(?i)(?:^|\s)-m\s+hoard_link\.hub(?:\s|$)') { throw "El propietario de $port no es el Hub previsto" }
  $meta=ProcessHelper 'inspect' @{pid=[int]$process.ProcessId}
  if ((FullPath $meta.cwd) -ne $cfg.hub.repo -or (FullPath $meta.argv[0]) -ne $cfg.hub.pythonw) {
    throw "El Hub de $port tiene otro directorio o intérprete"
  }
  $meta
}
function HubRequest($Route,$Body=$null,[switch]$Auth,[int]$Timeout=10) {
  $request=@{Uri=$Url+$Route;MaximumRedirection=0;TimeoutSec=$Timeout}
  if ($Auth) {
    $token=[IO.File]::ReadAllText("$($cfg.hub.data)\mcp-token").Trim()
    $request.Headers=@{Authorization="Bearer $token"}
  }
  if ($null -ne $Body) {
    $request.Method='Post'
    $request.ContentType='application/json'
    $request.Body=ConvertTo-Json -InputObject $Body -Depth 24 -Compress
  }
  Invoke-RestMethod @request
}
function CheckHub($Expected=$HubBefore) {
  $state=HubRequest '/api/health'
  $config=HubRequest '/api/config' -Auth
  if (!$state.ok -or $state.service -ne 'hoard-hub' -or $config.port -ne $cfg.hub.port -or
      (FullPath $config.data_dir) -ne $cfg.hub.data -or [bool]$config.isolated -ne $Isolated -or
      (RootsKey $config.roots -Unordered) -ne (RootsKey $Expected.roots -Unordered)) { throw 'El Hub no coincide con el perfil de ejecución' }
  if ($ConfigChange) {
    AssertSameConfig $config $Expected
    $state|Add-Member -NotePropertyName config_proof -NotePropertyValue @{
      roots=@($config.roots);override_ids=@($config.launch_overrides.PSObject.Properties.Name | Sort-Object)
    }
  }
  $state
}
function StopHub($Cut=$null) {
  $owner=HubProcess
  if ($owner) {
    if ($Cut) { $Cut.Start() }
    Stop-Process -Id $owner.pid -ErrorAction Stop
    # A dead PID can outlive its process in the TCP table. Wait on the socket table itself.
    Until { !@(ListenerPids $cfg.hub.port).Count } 30 "liberar el puerto $($cfg.hub.port)" | Out-Null
  }
}
function StartHub($Plan,$Tag,$Cut=$null,$Expected=$HubBefore) {
  if (@(ListenerPids $cfg.hub.port).Count) { throw 'El puerto del Hub sigue ocupado' }
  $request=@{cwd=$Plan.cwd;argv=@($Plan.argv)}
  if ($Plan.seal) { $request.seal=$Plan.seal }
  else { $request.env=$Plan.env }
  $launched=ProcessHelper 'launch' $request
  $owner=Until { HubProcess } 60 'escucha del Hub'
  $rootPid=if ($owner.launcher_pid) { $owner.launcher_pid } else { $owner.pid }
  if ($rootPid -ne $launched.pid) {
    throw 'El nuevo listener no pertenece al lanzamiento'
  }
  if ((ConvertTo-Json -InputObject @($owner.argv) -Compress) -cne (ConvertTo-Json -InputObject @($Plan.argv) -Compress) -or
      ($Plan.environment_sha256 -and $owner.environment_sha256 -ne $Plan.environment_sha256)) {
    throw 'El nuevo proceso no coincide con la orden de arranque'
  }
  Until { try { (HubRequest '/api/health').ok } catch {} } 60 'salud del Hub' | Out-Null
  if ($Cut) { $Cut.Stop() }
  $health=CheckHub $Expected
  if ($Isolated) {
    $proof=Get-Content -LiteralPath "$scope\desktop-support\hub-$($owner.pid).json" -Raw -Encoding UTF8|ConvertFrom-Json
    if ($proof.pid -ne $owner.pid -or $proof.desktop -ne $Desktop) { throw 'El Hub está fuera del escritorio de prueba' }
    $owner|Add-Member -NotePropertyName desktop -NotePropertyValue $proof.desktop
  }
  Save "hub-$Tag.json" @{process=$owner;helper=$launched.helper_pid;launch=$launched;health=$health;hub_cut_ms=if ($Cut) { $Cut.Elapsed.TotalMilliseconds }}
}
function Fixture($Body) {
  $wire=HubRequest '/api/agent/tools/hub_isolated_app' $Body -Auth
  if (!$wire.ok -or !$wire.result -or $wire.result.ok -eq $false) { throw 'Falló la operación de app de prueba' }
  $wire.result
}
function FixturePort($Instance) {
  $endpoint=[uri]$Instance.url
  if ($endpoint.Scheme -ne 'http' -or $endpoint.Host -ne '127.0.0.1' -or
      $endpoint.Port -in $BlockedPorts -or $endpoint.Port -eq $cfg.hub.port) {
    throw "Puerto de app de prueba no permitido: $($Instance.url)"
  }
  $endpoint.Port
}
function AppState($App) {
  if (!$HttpApps) {
    $items=@((Fixture @{action='list'}).instances|Where-Object {$_.app -eq $App.id -and $_.state -eq 'running'})
    if ($items.Count -gt 1) { throw "Varias instancias activas de $($App.id)" }
    if ($items.Count) { return $items[0] }
    return
  }
  $pids=@(ListenerPids $App.port)
  if (!$pids.Count) { return }
  if ($pids.Count -ne 1) { throw "Varios propietarios en el puerto de $($App.id)" }
  $catalog=HubRequest "/api/apps/$($App.id)/tools" -Auth
  $catalogId=$catalog.app
  $voiceIds=@('cyrano','boltagon')
  $sameVoiceApp=$App.id -in $voiceIds -and $catalogId -in $voiceIds
  if (!$catalog.ok -or $catalogId -isnot [string] -or ($catalogId -ne $App.id -and !$sameVoiceApp)) {
    throw "Catálogo inesperado para $($App.id)"
  }
  $state=@{id=$App.id;state='running';pid=$pids[0]}
  if ($Isolated) { $state.catalog=$catalog }
  $state
}
function ProcessStamp($ProcessId) {
  (Get-Process -Id $ProcessId -ErrorAction Stop).StartTime.ToUniversalTime().Ticks.ToString()
}
function RetainedListener($App,$Record) {
  $ids=@(ListenerPids $App.port)
  if (!$ids.Count) { return }
  if ($Record.port -ne $App.port -or $ids.Count -ne 1 -or $ids[0] -ne $Record.pid -or
      (ProcessStamp $ids[0]) -ne $Record.started_ticks) {
    throw "El puerto de $($App.id) ya no pertenece a la app conservada"
  }
  $ids[0]
}
function StopApps($Kept=@()) {
  foreach ($app in $Apps) {
    if ($app.id -in @($Kept|ForEach-Object id)) { continue }
    $active=AppState $app
    if (!$active) { continue }
    if (!$HttpApps) {
      $stopped=(Fixture @{action='stop';instance_id=$active.id}).instance
      if ($stopped.state -ne 'stopped') { throw "Sigue activa $($app.id)" }
      $port=FixturePort $active
    } else {
      $closed=HubRequest "/api/apps/$($app.id)/stop" @{} -Auth
      if (!$closed.ok) { throw "Sigue activa $($app.id)" }
      $port=$app.port
    }
    Until { !@(ListenerPids $port).Count } 20 "liberar el puerto de $($app.id)"|Out-Null
  }
}
function StartApps($Tag,$Kept=@()) {
  $report=@(foreach ($app in $Apps) {
    $record=$Kept|Where-Object id -eq $app.id
    if ($record) {
      $listener=RetainedListener $app $record
      if (!$listener) {
        [pscustomobject]@{id=$app.id;state='down';retained=$false}
        continue
      }
      $state=AppState $app
      if (!$state -or $state.pid -ne $listener) { throw "Cambió la app conservada $($app.id)" }
      $state.retained=$true
      $state
      continue
    }
    if (!$HttpApps) {
      $appInfo=(Fixture @{action='start';app=$app.id;worktree=$app.repo}).instance
      $null=FixturePort $appInfo
      $health=Until {
        try {
          Fixture @{action='call';instance_id=$appInfo.id;tool='installation_revision';arguments=@{}}
        } catch {}
      } 20 "herramienta viva de $($app.id)"
      [pscustomobject]@{app=$app.id;instance=$appInfo;tool=$health}
    } else {
      $reply=HubRequest "/api/apps/$($app.id)/start" @{wait=$true} -Auth -Timeout 120
      if (!$reply.ok -or !$reply.pid) { throw "No arrancó $($app.id)" }
      $state=AppState $app
      if (!$state) { throw "No escucha $($app.id)" }
      $state
    }
  })
  Save "apps-$Tag.json" $report
}
function CheckLatency($Tag) {
  function Sample {
    $tick=[Diagnostics.Stopwatch]::StartNew()
    $health=HubRequest '/api/health'
    if (!$health.ok) { throw 'La salud no respondió' }
    $tick.Elapsed.TotalMilliseconds
  }
  $cold=Sample
  $warm=@(1..5|ForEach-Object { Sample })
  Save "latencia-$Tag.json" @{excluded_first_ms=$cold;samples_ms=$warm;budget_ms=$cfg.latency_ms}
  if (@($warm|Where-Object {$_ -gt $cfg.latency_ms}).Count) { throw "Latencia caliente fuera de presupuesto en $Tag" }
}
function RepoStatus($Repo) { Git $Repo @('status','--porcelain=v1','--untracked-files=normal') }
function CheckRepos($Rows,[switch]$AcceptCandidate) {
  foreach ($r in $Rows) {
    $head=Git $r.repo @('rev-parse','HEAD')
    if ($head -ne $r.base -and !($AcceptCandidate -and $head -eq $r.target)) { throw "HEAD inesperado en $($r.repo)" }
    if ((Git $r.repo @('symbolic-ref','--short','HEAD')) -ne $r.branch -or (RepoStatus $r.repo) -cne $r.status) {
      throw "Cambió la rama o el estado local en $($r.repo)"
    }
    foreach ($flag in 'MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-merge','rebase-apply','sequencer') {
      if (Test-Path -LiteralPath (Git $r.repo @('rev-parse','--path-format=absolute','--git-path',$flag))) { throw "Operación Git en curso en $($r.repo)" }
    }
  }
}
function CheckOverrideHash($Expected) {
  $config=Get-Content -LiteralPath "$($cfg.hub.data)\hub.json" -Raw -Encoding UTF8|ConvertFrom-Json
  $value=ConvertTo-Json -InputObject $config.launch_overrides -Depth 24 -Compress
  if ($null -ne $Expected -and $value -cne $Expected) { throw 'Cambió launch_overrides' }
  $value
}

$Configuracion=FullPath $Configuracion
$Registro=FullPath $Registro
$cfg=Get-Content -LiteralPath $Configuracion -Raw -Encoding UTF8|ConvertFrom-Json
if ($cfg.mode -notin @('installed','isolated')) { throw 'Perfil instalado o aislado explícito requerido' }
$Isolated=$cfg.mode -eq 'isolated'
$HttpApps=!$Isolated -or $cfg.app_control -eq 'http'
$ConfigChange=$cfg.hub.config_change
$SkipUnchanged=$cfg.skip_unchanged_apps
if (($null -ne $SkipUnchanged -and $SkipUnchanged -isnot [bool]) -or ($SkipUnchanged -and !$HttpApps)) {
  throw 'skip_unchanged_apps requiere un valor booleano y puertos por app'
}
$Desktop=$env:HOARD_INSTALL_TEST_DESKTOP
$Helper=Join-Path $PSScriptRoot 'win-process.py'
$GitExe=(Get-Command git.exe -CommandType Application -ErrorAction Stop).Source
$Url="http://127.0.0.1:$([int]$cfg.hub.port)"
$Apps=@($cfg.boltagon,$cfg.vitruvius)
$Targets=@($HubSha,$BoltagonSha,$VitruviusSha)
$Roles=@($cfg.hub)+$Apps
$required=@{Instalar='INSTALAR';Volver='VOLVER';CerrarPrueba='CERRAR-PRUEBA'}[$Accion]
if ($required -and $Confirmacion -ne $required) { throw "Falta -Confirmacion $required" }
if ($cfg.hub.port -lt 1024 -or $cfg.hub.port -gt 65535 -or $cfg.latency_ms -le 0) { throw 'Puerto o presupuesto inválido' }
if ($cfg.boltagon.id -notin @('cyrano','boltagon') -or $cfg.vitruvius.id -ne 'vitruvius') { throw 'Identificadores de apps inesperados' }
foreach ($role in $Roles) {
  $role.repo=FullPath $role.repo
  if (Inside $Registro $role.repo) { throw 'El registro queda fuera de los repositorios' }
}
if (@($Roles.repo|Select-Object -Unique).Count -ne 3) { throw 'Se requieren tres worktrees distintos' }
$cfg.hub.data=FullPath $cfg.hub.data
$HubConfigFile=Join-Path $cfg.hub.data 'hub.json'
$cfg.hub.pythonw=FullPath $cfg.hub.pythonw
$HubBefore=if ($ConfigChange) { $ConfigChange.before } else { @{roots=@($cfg.hub.roots|ForEach-Object { FullPath $_ })} }
if (!$HubBefore.roots.Count -or !(Test-Path -LiteralPath $cfg.hub.pythonw -PathType Leaf)) { throw 'Raíces o pythonw ausentes' }
if ($Isolated) {
  $scope=Split-Path -Parent $cfg.hub.data
  $temp=FullPath ([IO.Path]::GetTempPath())
  if ($cfg.hub.port -in $BlockedPorts -or !$Desktop -or $Desktop -notmatch '^WinSta0\\HoardInstall-[a-f0-9]+$' -or
      !(Inside $scope $temp)) { throw 'El ensayo requiere puerto propio, carpeta temporal y escritorio privado' }
  foreach ($path in @($Roles.repo)+@($HubBefore.roots)+@($cfg.hub.data)) {
    if (!(Inside $path $scope)) { throw "Ruta fuera del ensayo: $path" }
    PlainTestPath $path $temp
  }
  if ($HttpApps) {
    $ports=@($Apps | ForEach-Object { [int]$_.port })
    if (@($ports | Where-Object { $_ -lt 1024 -or $_ -gt 65535 -or $_ -in $BlockedPorts -or $_ -eq $cfg.hub.port }).Count -or
        @($ports | Select-Object -Unique).Count -ne $Apps.Count) { throw 'Los puertos de las apps de prueba deben ser propios' }
  }
} elseif ($PrepararPrueba -or $Accion -eq 'CerrarPrueba' -or $cfg.hub.port -ne 8810 -or
    $cfg.boltagon.port -ne 5253 -or $cfg.vitruvius.port -ne 5191) { throw 'Configuración instalada inesperada' }
if ($ConfigChange) { AssertConfigState $HubBefore }
$null=New-Item -ItemType Directory -Path $Registro -Force
if ($Accion -eq 'CerrarPrueba') {
  if (HubProcess) {
    $expected=if ($ConfigChange) { ConfigObject ([IO.File]::ReadAllBytes($HubConfigFile)) } else { $HubBefore }
    $null=CheckHub $expected;StopApps;StopHub
  }
  return
}

$shaConfig=(Get-FileHash -LiteralPath $Configuracion -Algorithm SHA256).Hash
if ($Accion -eq 'Volver') {
  $plan=Read 'plan.json'
  if ($plan.config_sha256 -ne $shaConfig) { throw 'La configuración difiere del registro original' }
  $rows=$plan.repos
  for ($i=0;$i -lt 3;$i++) {
    if (!$Targets[$i] -or (Git $rows[$i].repo @('rev-parse','--verify',"$($Targets[$i])^{commit}")) -ne $rows[$i].base) {
      throw 'Volver requiere los tres SHA de partida del registro'
    }
  }
  CheckRepos $rows -AcceptCandidate
  $kept=@($plan.kept_apps|Where-Object { $_ })
  foreach ($app in $Apps) {
    $record=$kept|Where-Object id -eq $app.id
    if ($record) { $null=RetainedListener $app $record }
  }
  $expected=$HubBefore
  if ($ConfigChange) {
    $files=$plan.hub_config
    $onDisk=HubConfigSha
    if ($onDisk -notin @($files.before_sha256,$files.after_sha256)) { throw 'hub.json difiere de los dos estados registrados' }
    $null=SnapshotBytes 'hub-antes.json' $files.before_sha256
    $after=ConfigObject (SnapshotBytes 'hub-despues.json' $files.after_sha256)
    if ($onDisk -eq $files.after_sha256) { $expected=$after }
  } else {
    $null=CheckOverrideHash $plan.overrides
  }
  $cut=$null
  if (HubProcess) { $null=CheckHub $expected;StopApps $kept;$cut=[Diagnostics.Stopwatch]::new();StopHub $cut }
  elseif ($HttpApps) {
    $open=@($Apps|Where-Object {$_.id -notin @($kept|ForEach-Object id) -and @(ListenerPids $_.port).Count}|
      ForEach-Object {"$($_.id) ($($_.port))"})
    if ($open.Count) { throw "El Hub está caído y sigue escuchando: $($open -join ', ')" }
  }
  foreach ($r in $rows) {
    if ((Git $r.repo @('rev-parse','HEAD')) -ne $r.base) { Git $r.repo @('reset','--keep',$r.base)|Out-Null }
  }
  CheckRepos $rows
  if ($ConfigChange) { ReplaceHubConfig $onDisk 'hub-antes.json' $files.before_sha256 }
  else { $null=CheckOverrideHash $plan.overrides }
  StartHub $plan.launch 'vuelta' $cut
  StartApps 'vuelta' $kept
  CheckLatency 'vuelta'
  Save 'vuelta.json' @{ok=$true;commits=@($rows.base)}
  return
}

if (Test-Path -LiteralPath "$Registro\plan.json") { throw 'Usa un registro nuevo para esta operación' }
$rows=@(for ($i=0;$i -lt 3;$i++) {
  $repo=$Roles[$i].repo
  if (!$Targets[$i]) { throw 'Indica los tres SHA de destino' }
  $base=Git $repo @('rev-parse','HEAD')
  $target=Git $repo @('rev-parse','--verify',"$($Targets[$i])^{commit}")
  if (!(Git $repo @('merge-base','--is-ancestor',$base,$target) -AllowExitOne)) { throw "No hay avance rápido en $repo" }
  $status=RepoStatus $repo
  $dirty=@($status -split '\r?\n'|Where-Object {$_})
  if (@($dirty|Where-Object {$_ -cnotin @($Roles[$i].allowed_status)}).Count) { throw "Cambios locales inesperados en $repo" }
  [pscustomobject]@{repo=$repo;base=$base;target=$target;branch=(Git $repo @('symbolic-ref','--short','HEAD'));status=$status}
})
CheckRepos $rows
$files=$null
$HubAfter=$HubBefore
if ($ConfigChange) {
  $files=StageHubConfig $ConfigChange
  $HubAfter=ConfigObject (SnapshotBytes 'hub-despues.json' $files.after_sha256)
}
if ($PrepararPrueba) {
  if (!$Isolated -or (HubProcess) -or $Accion -notin @('Previo','Instalar')) { throw 'PrepararPrueba solo inicia una instalación aislada sin Hub previo' }
  $envCopy=@{}
  foreach ($name in 'SystemRoot','WINDIR','PATH','LANG','TEMP','TMP','PROCESSOR_ARCHITECTURE') {
    $value=[Environment]::GetEnvironmentVariable($name)
    if ($value) { $envCopy[$name]=$value }
  }
  $envCopy.HOME=$scope
  $envCopy.USERPROFILE=$scope
  $envCopy.APPDATA="$scope\data"
  $envCopy.LOCALAPPDATA="$scope\data"
  $envCopy.FAUSTUS_DIR="$scope\faustus"
  $envCopy.HOARD_HUB_URL=$Url
  $envCopy.HOARD_HUB_DATA_DIR=$cfg.hub.data
  $envCopy.HOARD_HUB_TOKEN_FILE="$($cfg.hub.data)\mcp-token"
  if (!$ConfigChange) { $envCopy.HOARD_HUB_ROOTS=$HubBefore.roots -join ';' }
  $envCopy.HOARD_HUB_AUTOSTART='0'
  $envCopy.HOARD_INSTALL_TEST_DESKTOP=$Desktop
  if ($HttpApps) { $envCopy.HOARD_INSTALL_HTTP_FIXTURES="$scope\http-fixtures.json" }
  foreach ($name in 'CYRANO_URL','VITRUVIUS_URL','HOARD_FAUSTUS_URL','HOARD_LLM_URL','HOARD_COMFY_URL') {
    $envCopy[$name]='http://127.0.0.1:9'
  }
  $envCopy.CYRANO_TOKEN_FILE="$scope\data\cyrano-unused-token"
  $envCopy.VITRUVIUS_TOKEN_FILE="$scope\data\vitruvius-unused-token"
  $envCopy.OMP_NUM_THREADS='1'
  $envCopy.CUDA_VISIBLE_DEVICES=''
  $envCopy.HOARD_FAUSTUS_TOKEN=''
  $envCopy.PYTHONDONTWRITEBYTECODE='1'
  $envCopy.PYTHONPATH=$env:HOARD_INSTALL_FIXTURE_PYTHONPATH
  foreach ($entry in ($envCopy.PYTHONPATH -split ';')) {
    if (!(Inside $entry $scope)) { throw "pythonpath fuera del ensayo: $entry" }
  }
  $boot=@($cfg.hub.pythonw,'-m','hoard_link.hub','--no-window','--port',[string]$cfg.hub.port,'--data-dir',$cfg.hub.data)
  if (!$ConfigChange) { $boot+=@('--roots',($HubBefore.roots -join ';')) }
  StartHub @{cwd=$cfg.hub.repo;env=$envCopy;argv=$boot} 'base'
  StartApps 'base'
}
$owner=HubProcess
if (!$owner) { throw 'No hay Hub inicial' }
$null=CheckHub
$kept=@(for ($i=0;$i -lt $Apps.Count;$i++) {
  $app=$Apps[$i]
  $state=AppState $app
  if (!$state) { throw "Falta la app inicial $($app.id)" }
  if ($SkipUnchanged -and $rows[$i+1].base -eq $rows[$i+1].target) {
    @{id=$app.id;port=$app.port;pid=$state.pid;started_ticks=(ProcessStamp $state.pid)}
  }
})
$meta=ProcessHelper 'inspect' @{pid=$owner.pid;seal="$Registro\entorno.dpapi"}
if ($ConfigChange -and $meta.roots_override -and (RootsKey $HubBefore.roots) -ne (RootsKey $HubAfter.roots)) {
  throw 'Las raíces del arranque impiden cargar las nuevas raíces de hub.json'
}
$arguments=@($meta.argv)
if ('--no-window' -notin $arguments) { $arguments+=@('--no-window') }
$launch=@{cwd=$meta.cwd;argv=$arguments;seal="$Registro\entorno.dpapi";environment_sha256=$meta.environment_sha256}
$overrides=CheckOverrideHash $null
CheckLatency 'antes'
Save 'plan.json' @{config_sha256=$shaConfig;repos=$rows;launch=$launch;overrides=$overrides;hub_config=$files;kept_apps=$kept}
if ($Accion -eq 'Previo') { return }

if ((HubProcess).pid -ne $owner.pid) { throw 'Cambió el Hub antes de parar las apps' }
if ($ConfigChange -and (HubConfigSha) -ne $files.before_sha256) { throw 'Cambió hub.json antes de la parada' }
StopApps $kept
$cut=[Diagnostics.Stopwatch]::new()
StopHub $cut
foreach ($row in $rows) {
  if ($row.target -ne $row.base) { Git $row.repo @('merge','--ff-only',$row.target)|Out-Null }
  if ((Git $row.repo @('rev-parse','HEAD')) -ne $row.target -or (RepoStatus $row.repo) -cne $row.status) {
    throw "Avance o estado inesperado en $($row.repo)"
  }
}
if ($ConfigChange) { ReplaceHubConfig $files.before_sha256 'hub-despues.json' $files.after_sha256 }
else { $null=CheckOverrideHash $overrides }
StartHub $launch 'instalado' $cut $HubAfter
StartApps 'instalado' $kept
CheckLatency 'instalado'
Save 'instalacion.json' @{ok=$true;commits=@($rows.target)}
