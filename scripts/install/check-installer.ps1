$ErrorActionPreference='Stop'
$parseErrors=$null
$tokens=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(
  (Join-Path $PSScriptRoot 'Install-Hoard.ps1'),[ref]$tokens,[ref]$parseErrors
)
if ($parseErrors) { throw ($parseErrors|Out-String) }
foreach ($name in 'Until','HubProcess','StopHub','StartHub','CheckLatency','RetainedListener','AppState') {
  $definition=$ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
  },$false)
  if (!$definition) { throw "Missing function $name" }
  . ([scriptblock]::Create($definition.Extent.Text))
}

$cfg=@{hub=@{port=59901};latency_ms=50}
$script:socketQueries=0
function ListenerPids($Port) {
  if ($Port -ne 59901) { throw "Unexpected port $Port" }
  $script:socketQueries++
  if ($script:socketQueries -lt 4) { 500 }
}
function Get-CimInstance { return }
function Start-Sleep { return }
if ((HubProcess) -or $script:socketQueries -ne 4) {
  throw "A vanished process must wait until the stale socket row is gone"
}

$script:socketQueries=0
$script:stopped=$false
function HubProcess { @{pid=500} }
function Stop-Process {
  [CmdletBinding()]param([int]$Id)
  if ($Id -ne 500 -or $script:stopped) { throw 'Wrong stop request for the synthetic process' }
  $script:stopped=$true
}
StopHub
if (!$script:stopped -or $script:socketQueries -ne 4) {
  throw 'Stopping the process must also wait for the listener table'
}

$script:requests=0
$script:receipt=$null
function HubRequest($Route) {
  if ($Route -ne '/api/health') { throw "Unexpected route $Route" }
  if (++$script:requests -eq 1) { [Threading.Thread]::Sleep(100) }
  @{ok=$true}
}
function Save($Name,$Value) {
  if ($Name -ne 'latencia-prueba.json') { throw "Unexpected receipt $Name" }
  $script:receipt=$Value
}
CheckLatency 'prueba'
if ($script:requests -ne 6 -or $script:receipt.samples_ms.Count -ne 5 -or
    $script:receipt.excluded_first_ms -lt 100) { throw 'The cold request must be recorded and excluded' }

'Passed stale TCP listener and warm latency checks'

$Isolated=$false
$cfg.hub.repo='C:\fixture'
$argv=@('C:\fixture\venv\Scripts\pythonw.exe','-m','hoard_link.hub','--no-window')
$script:launchPid=500
function ListenerPids { return }
function ProcessHelper { @{pid=$script:launchPid;helper_pid=502;helper_launcher_pid=503} }
function HubProcess { @{pid=501;launcher_pid=500;argv=$argv} }
function HubRequest { @{ok=$true} }
function CheckHub { @{ok=$true} }
function Save($Name,$Value) { $script:receipt=$Value }
StartHub @{cwd=$cfg.hub.repo;argv=$argv;env=@{}} 'venv'
if ($script:receipt.process.pid -ne 501 -or $script:receipt.launch.pid -ne 500) {
  throw 'The verified venv child must be recorded as the listener'
}
$script:launchPid=504
try {
  StartHub @{cwd=$cfg.hub.repo;argv=$argv;env=@{}} 'foreign'
  throw 'An unrelated listener was accepted'
} catch {
  if ($_.Exception.Message -ne 'El nuevo listener no pertenece al lanzamiento') { throw }
}
'Passed launcher child and unrelated listener checks'

$app=@{id='retained-fixture';port=59901}
$record=@{id=$app.id;port=$app.port;pid=500;started_ticks='100'}
function ListenerPids { 500 }
function ProcessStamp { '100' }
if ((RetainedListener $app $record) -ne 500) { throw 'The recorded process must remain eligible' }
function ProcessStamp { '200' }
try {
  RetainedListener $app $record
  throw 'A reused PID was accepted'
} catch {
  if ($_.Exception.Message -notlike 'El puerto de *') { throw }
}
function ListenerPids { return }
if (RetainedListener $app $record) { throw 'An absent preserved process must stay down' }
'Passed preserved listener, reused PID and absent listener checks'

$HttpApps=$true
$Isolated=$true
function ListenerPids($Port) {
  if ($Port -ne 59901) { throw "Unexpected test port $Port" }
  500
}
function HubRequest($Route,$Body=$null,[switch]$Auth) {
  if ($Route -cne "/api/apps/$($case.requested)/tools" -or !$Auth -or $null -ne $Body) {
    throw "Unexpected catalogue request $Route"
  }
  [pscustomobject]@{ok=$case.ok;app=$case.reported}
}
$catalogueCases=@(
  @{requested='cyrano';reported='boltagon';ok=$true;accept=$true},
  @{requested='boltagon';reported='cyrano';ok=$true;accept=$true},
  @{requested='cyrano';reported='cyrano';ok=$true;accept=$true},
  @{requested='boltagon';reported='boltagon';ok=$true;accept=$true},
  @{requested='vitruvius';reported='vitruvius';ok=$true;accept=$true},
  @{requested='cyrano';reported='vitruvius';ok=$true;accept=$false},
  @{requested='vitruvius';reported='boltagon';ok=$true;accept=$false},
  @{requested='cyrano';reported='boltagon';ok=$false;accept=$false},
  @{requested='cyrano';reported=$null;ok=$true;accept=$false},
  @{requested='cyrano';reported=@('cyrano','vitruvius');ok=$true;accept=$false}
)
foreach ($case in $catalogueCases) {
  $app=@{id=$case.requested;port=59901}
  if ($case.accept) {
    $state=AppState $app
    if ($state.id -ne $app.id -or $state.pid -ne 500 -or $state.catalog.app -ne $case.reported) {
      throw "Catalogue check did not preserve the requested ID, PID and returned catalogue"
    }
  } else {
    try {
      AppState $app
      throw "Unexpected catalogue was accepted for $($app.id)"
    } catch {
      if ($_.Exception.Message -notlike "*inesperado para $($app.id)") { throw }
    }
  }
}
"Passed $($catalogueCases.Count) catalogue ID checks"
