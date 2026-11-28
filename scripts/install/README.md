# Plantilla de instalación de Hoard Hub

`Install-Hoard.ps1` ejecuta una instalación por avance rápido y su vuelta por SHA para Hub, Boltagon y Vitruvius. El perfil JSON fija los tres árboles, el puerto, los datos, las raíces registradas y el presupuesto de salud. El registro de cada operación queda fuera de los repositorios.

| Acción | Confirmación | SHA |
| --- | --- | --- |
| `Previo` | | Destino de cada árbol |
| `Instalar` | `INSTALAR` | Destino de cada árbol |
| `Volver` | `VOLVER` | Partida de cada árbol, tal como consta en `plan.json` |
| `CerrarPrueba` | `CERRAR-PRUEBA` | Usar solo en el perfil aislado |

Ejecuta el script desde una sesión PowerShell existente y no visible. Conserva `Install-Hoard.ps1`, `hub-config.ps1` y `win-process.py` de la misma revisión en la misma carpeta. Usa un perfil por conjunto de árboles y un registro nuevo por instalación. Para revertir, usa el mismo archivo de configuración y el mismo registro. El diario guarda el SHA de partida, el de destino, la rama y el estado Git de cada árbol. Si hay cambios locales que se deben conservar, indica sus líneas literales de `git status --porcelain=v1` en `allowed_status` del componente. `example.json` muestra el formato. El ensayo genera su propio perfil con rutas absolutas debajo de la carpeta temporal del usuario.

Usa la cuenta de Windows del Hub y Git en `PATH`. En `hub.pythonw` pon el ejecutable con el que se arrancó el Hub, ya sea el intérprete directo o `Scripts\pythonw.exe` de su entorno virtual. Ese Python debe poder importar `psutil`. Conserva la carpeta del registro para poder descifrar el entorno con esa misma cuenta durante la vuelta.

```powershell
& $Template -Accion Previo -Configuracion $Perfil -Registro $Previo -HubSha $HubNuevo -BoltagonSha $VozNueva -VitruviusSha $VitNuevo
& $Template -Accion Instalar -Confirmacion INSTALAR -Configuracion $Perfil -Registro $Registro -HubSha $HubNuevo -BoltagonSha $VozNueva -VitruviusSha $VitNuevo
& $Template -Accion Volver -Confirmacion VOLVER -Configuracion $Perfil -Registro $Registro -HubSha $HubAnterior -BoltagonSha $VozAnterior -VitruviusSha $VitAnterior
```

### Cambios de configuración y apps conservadas

Para cambiar `hub.json` durante la misma maniobra, sustituye `hub.roots` en el perfil por
`hub.config_change`. Indica en `before` las listas y los valores exactos de `roots` y
`launch_overrides` que usa el Hub actual. `patch_file` es una ruta absoluta a un JSON con
solo esas dos propiedades y sus valores completos de destino. Añade el SHA-256 del archivo
en `patch_sha256`, tal como lo devuelve `Get-FileHash -Algorithm SHA256`.

```json
{
  "before": {
    "roots": ["C:\\Hoard roots"],
    "launch_overrides": {}
  },
  "patch_file": "C:\\Releases\\hub-patch.json",
  "patch_sha256": "<SHA-256 del archivo de parche>"
}
```

`Previo` valida el archivo, las raíces y los valores declarados contra `hub.json` y la
configuración del Hub vivo. Si la línea de órdenes o `HOARD_HUB_ROOTS` fijan las raíces del
Hub en curso, el script rechaza un cambio de raíces en Previo. Usa un registro nuevo al
lanzar Instalar. El script vuelve a validar, guarda `hub-antes.json` y `hub-despues.json` en el
registro y aplica el estado nuevo con el Hub parado. Volver restaura la copia original byte
a byte. Ante una edición de `hub.json` distinta de las dos copias registradas, Volver se
detiene antes de parar procesos. Protege la carpeta del registro como la carpeta de datos
del Hub, porque conserva una copia completa de su configuración.

Activa `skip_unchanged_apps: true` en el nivel superior del perfil para mantener las apps
cuyo SHA resuelto de destino coincide con el de partida. El registro guarda su identidad
de proceso y las dos operaciones respetan esa misma selección. Si una app conservada deja
de escuchar por su cuenta, el instalador la registra como caída al comprobar el resultado.

### Procesos y comprobaciones

- PowerShell valida rutas y estado. Para arrancar el Hub, WMI crea un auxiliar `pythonw.exe` con `ShowWindow=0`. El auxiliar crea el proceso del Hub con `CREATE_NO_WINDOW` y prioridad BelowNormal. PowerShell ejecuta los auxiliares breves de inspección y Git de forma síncrona con `CreateNoWindow`.
- PowerShell identifica el proceso que escucha por módulo, intérprete y directorio. Si lo arrancó un entorno virtual, también comprueba que su padre inmediato es el ejecutable del perfil, que ambos tienen los mismos argumentos y directorio y que el hijo usa el intérprete base de `pyvenv.cfg`. Para solo el listener y espera a que la tabla TCP libere el puerto.
- El auxiliar arranca el nuevo Hub con el ejecutable original, los argumentos, el directorio y el entorno capturados. Verifica el PID de arranque o la relación directa entre el lanzador y el listener. El recibo apunta ambos PID cuando hay lanzador. El entorno se guarda cifrado para la cuenta de Windows. Las confirmaciones, los tres SHA y las huellas del registro se comprueban antes de cambiar Git.
- PowerShell comprueba el perfil del Hub por HTTP. El presupuesto de salud usa cinco muestras después de descartar la primera de cada tanda. Se conserva ese primer tiempo por separado para poder revisarlo.
- En el perfil aislado, el Hub controla dos apps sintéticas por `hub_isolated_app`. En el perfil instalado, los controles y las sondas van por ID. Configura `mode` como `installed` y declara los puertos de las tres fichas. La reversión usa `git reset --keep` y vuelve a arrancar los componentes con la configuración registrada. Si el Hub ya no escucha y queda viva una app que debe reiniciarse, la reversión se detiene antes de modificar Git.

En perfiles instalados nuevos, usa `"id": "boltagon"` en el bloque `boltagon` si el Hub reconoce ese ID. Los perfiles existentes con `"id": "cyrano"` siguen funcionando en el Hub actualizado: la comprobación acepta ambos nombres en la respuesta de catálogo. Conserva `cyrano` en perfiles que deban volver a un Hub anterior al alias y usa el mismo perfil durante toda la operación.

### Ensayo aislado

La prueba crea un escritorio privado que no activa, tres árboles de trabajo temporales, dos apps sintéticas con servidor HTTP y un Hub real en un puerto de prueba. Crea el árbol del Hub con `git worktree add` desde el worktree del Ágora que pases en `$WorktreeHub`. Cada ensayo usa una rama distinta. Usa las rutas HTTP de catálogo, parada y arranque con espera, con un adaptador del ensayo que conecta esas rutas a los trabajos aislados de las dos apps. Comprueba la revisión publicada por cada app mediante MCP por entrada y salida estándar. El ensayo añade `lpDesktop` a los arranques de los trabajos de prueba. Hub y apps comprueban su escritorio al arrancar.

Desde tu PowerShell, pasa la carpeta del paquete en `$Scripts`, una carpeta de evidencias nueva en `$Evidencia`, un fichero de salida nuevo en `$Log` y la ruta absoluta al `pythonw.exe` que inicia el ensayo en `$Pythonw`. `run-exercise.ps1` aplica CAMINO CERRADO dentro del proceso que crea el lanzador. Sustituye `<lanzador>` por la ruta de un script de PowerShell que ejecuta el comando de `-Cmd` sin abrir una ventana y guarda su salida en `-Log`. Comprueba las ventanas visibles y el recuento de líneas `VENTANA` del vigía antes y después de lanzar.

```powershell
& '<lanzador>' -Log $Log -Cmd @(
  'powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
  '-File',"$Scripts\run-exercise.ps1",'-Source',$WorktreeHub,'-Evidence',$Evidencia,
  '-Pythonw',$Pythonw,'-Launcher',$Lanzador,'-Base',$HubAnterior,'-Target',$HubNuevo
)
```

Repite con `$Lanzador` igual a `venv` y a `direct`, en carpetas de evidencias distintas. Si las dependencias de Hub están en una carpeta externa, añade `-Dependencies` y su ruta. Usa `-Browse` en un ensayo aparte para guardar una captura con Playwright y Chrome sin ventana. Windows puede crear indicadores de entrada en el escritorio privado al iniciar el navegador. El informe registra estas ventanas del sistema y el ensayo devuelve un código de salida distinto de cero.

Añade `-ConfigChange` para ensayar el paso de 15 a 17 raíces, la vuelta a la copia original
y la conservación de una app cuyo SHA coincide. El ensayo valida el rechazo de un parche
con SHA incorrecto y comprueba por HTTP que la app conservada mantiene el mismo PID durante
las dos operaciones.

Para ensayar la recuperación tras un fallo, repite con `-ConfigChange -FailureAfterPatch` en
otro registro. El adaptador de pruebas termina el Hub candidato después de cargar el parche
y antes de arrancar la app que cambió de SHA. El ensayo comprueba los puertos y ejecuta
Volver con el Hub caído y la app conservada todavía viva.

`desktop.json` contiene la enumeración de ventanas del escritorio privado. `exercise.json` contiene los SHA, los PID, las muestras y las respuestas de las apps. El corte del Hub mide desde la orden de parada hasta la primera respuesta de salud del nuevo proceso verificado. El modo aislado requiere puertos propios, rutas de prueba temporales y el nombre de un escritorio privado. La opción `-PrepararPrueba` sirve al ejercicio y exige que el puerto esté libre.

`check-installer.ps1` usa respuestas sintéticas para verificar que una fila TCP residual se vuelve a consultar y que la primera solicitud lenta se registra fuera del presupuesto.

El instalador controla Git y los procesos. Si la entrega de Vitruvius incluye un cliente precompilado o cambios de datos, documenta esos pasos y su vuelta por separado para esa entrega.

## English

The installer takes a JSON profile, three target revisions and a receipt directory outside the repositories. `Instalar` advances checked-out branches with `merge --ff-only`. Use `Volver` with the same profile and receipt, supplying the three recorded original revisions. The rollback uses `reset --keep`. The Hub process is identified before it is stopped and its listener must clear before the next launch. The latency receipt separates the first sample from the five samples that count towards the budget.

Set `hub.pythonw` to the executable that started the Hub. The installer supports a direct interpreter and the Windows venv launcher. It checks the immediate launcher, base interpreter, command and working directory when the listener is a child. Install and rollback both reuse the original executable.

To change Hub configuration during the install, set `hub.config_change.before` to the current
roots and launch overrides, and provide `patch_file` and `patch_sha256` for a JSON file with
both complete destination values. Roots supplied by the running command or its environment
must allow the Hub to load the declared change from the file. The installer saves both
snapshots, applies the update with the Hub stopped and restores the exact original bytes
on rollback. Set the top-level `skip_unchanged_apps` flag to preserve processes for apps
whose resolved commits are unchanged. Both operations use the process identities recorded
at install time. Use `-ConfigChange` to rehearse the combined operation.

In new installed profiles, set the `boltagon` block to `"id": "boltagon"` when the Hub recognizes that ID. Existing `"id": "cyrano"` profiles still work on the updated Hub because the catalogue check accepts either name. Keep `cyrano` in profiles that need to roll back to a Hub from before the alias, and use the same profile throughout the operation.

The exercise runs the actual Hub and two managed HTTP fixtures on a private Windows desktop. It exercises the app catalogue, stop and wait-for-start routes with a fixture adapter, then queries both fixtures over MCP stdio. Pass the absolute path to the interpreter that runs the exercise as `-Pythonw`. Run it once with each launcher through the windowless runner. Replace `<lanzador>` with the path to a PowerShell script that runs the command in `-Cmd` without opening a window and saves its output to `-Log`. Check `desktop.json` and `exercise.json` for windows, PIDs, health cut timings and the original SHAs after rollback. The installer handles Git and processes. Document release-specific prebuilt client or data changes and their rollback separately.
