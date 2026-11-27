# Plantilla de instalación de Hoard Hub

`Install-Hoard.ps1` ejecuta una instalación por avance rápido y su vuelta por SHA para Hub, Boltagon y Vitruvius. El perfil JSON fija los tres árboles, el puerto, los datos, las raíces registradas y el presupuesto de salud. El registro de cada operación queda fuera de los repositorios.

| Acción | Confirmación | SHA |
| --- | --- | --- |
| `Previo` | | Destino de cada árbol |
| `Instalar` | `INSTALAR` | Destino de cada árbol |
| `Volver` | `VOLVER` | Partida de cada árbol, tal como consta en `plan.json` |
| `CerrarPrueba` | `CERRAR-PRUEBA` | Usar solo en el perfil aislado |

Ejecuta el script desde una sesión PowerShell existente y no visible. Usa un perfil por conjunto de árboles y un registro nuevo por instalación. Para revertir, usa el mismo archivo de configuración y el mismo registro. El diario guarda el SHA de partida, el de destino, la rama y el estado Git de cada árbol. Si hay cambios locales que se deben conservar, indica sus líneas literales de `git status --porcelain=v1` en `allowed_status` del componente. `example.json` muestra el formato. El ensayo genera su propio perfil con rutas absolutas debajo de la carpeta temporal del usuario.

Usa la cuenta de Windows del Hub, Git en `PATH` y un `pythonw.exe` directo que ya tenga `psutil`. Conserva la carpeta del registro para poder descifrar el entorno con esa misma cuenta durante la vuelta.

```powershell
& $Template -Accion Previo -Configuracion $Perfil -Registro $Previo -HubSha $HubNuevo -BoltagonSha $VozNueva -VitruviusSha $VitNuevo
& $Template -Accion Instalar -Confirmacion INSTALAR -Configuracion $Perfil -Registro $Registro -HubSha $HubNuevo -BoltagonSha $VozNueva -VitruviusSha $VitNuevo
& $Template -Accion Volver -Confirmacion VOLVER -Configuracion $Perfil -Registro $Registro -HubSha $HubAnterior -BoltagonSha $VozAnterior -VitruviusSha $VitAnterior
```

### Procesos y comprobaciones

- PowerShell valida rutas y estado. Para arrancar el Hub, WMI crea un auxiliar `pythonw.exe` con `ShowWindow=0`. El auxiliar crea el proceso del Hub con `CREATE_NO_WINDOW` y prioridad BelowNormal. PowerShell ejecuta los auxiliares breves de inspección y Git de forma síncrona con `CreateNoWindow`.
- PowerShell para únicamente el PID del listener identificado por módulo, intérprete y directorio. Espera a que el puerto deje de figurar en la tabla TCP, incluso si el PID ya desapareció.
- El auxiliar arranca el nuevo Hub con el intérprete, los argumentos, el directorio y el entorno capturados. El entorno se guarda cifrado para la cuenta de Windows. Las confirmaciones, los tres SHA y las huellas del registro se comprueban antes de cambiar Git.
- PowerShell comprueba el perfil del Hub por HTTP. El presupuesto de salud usa cinco muestras después de descartar la primera de cada tanda. Se conserva ese primer tiempo por separado para poder revisarlo.
- En el perfil aislado, el Hub controla dos apps sintéticas por `hub_isolated_app`. En el perfil instalado, los controles y las sondas van por ID. Configura `mode` como `installed` y declara los puertos de las tres fichas. La reversión usa `git reset --keep` y vuelve a arrancar los componentes con la configuración registrada. Si el Hub ya no escucha y queda viva una app instalada, la reversión se detiene antes de modificar Git.

### Ensayo aislado

La prueba crea un escritorio privado que no activa, tres árboles de trabajo temporales, dos apps sintéticas y un Hub real en un puerto de prueba. Crea el árbol del Hub con `git worktree add` desde el worktree del Ágora que pases en `$WorktreeHub`. Cada ensayo usa una rama distinta. Verifica la revisión publicada por cada app mediante la herramienta normal de agente del Hub, instala, vuelve y cierra sus procesos. El ensayo añade `lpDesktop` a los arranques de los trabajos de prueba del Hub. Hub y apps comprueban su escritorio al arrancar.

Desde tu PowerShell, pasa la carpeta del paquete en `$Scripts`, una carpeta de evidencias nueva en `$Evidencia` y un fichero de salida nuevo en `$Log`. `run-exercise.ps1` aplica CAMINO CERRADO dentro del proceso que crea el lanzador. Comprueba las ventanas visibles y el recuento de líneas `VENTANA` del vigía antes y después de lanzar.

```powershell
& 'E:\Development\IA\Research\_qa\capataz\t24v\nw.ps1' -Log $Log -Cmd @(
  'powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
  '-File',"$Scripts\run-exercise.ps1",'-Source',$WorktreeHub,'-Evidence',$Evidencia
)
```

`desktop.json` contiene la enumeración de ventanas del escritorio privado. `exercise.json` contiene los SHA, las muestras y las respuestas de las apps. El modo aislado requiere un puerto propio, rutas de prueba temporales y el nombre de un escritorio privado. La opción `-PrepararPrueba` sirve al ejercicio y exige que el puerto esté libre.

`check-installer.ps1` usa respuestas sintéticas para verificar que una fila TCP residual se vuelve a consultar y que la primera solicitud lenta se registra fuera del presupuesto.

El instalador controla Git y los procesos. Si la entrega de Vitruvius incluye un cliente precompilado o cambios de datos, documenta esos pasos y su vuelta por separado para esa entrega.

## English

The installer takes a JSON profile, three target revisions and a receipt directory outside the repositories. `Instalar` advances checked-out branches with `merge --ff-only`. Use `Volver` with the same profile and receipt, supplying the three recorded original revisions. The rollback uses `reset --keep`. The Hub process is identified before it is stopped and its listener must clear before the next launch. The latency receipt separates the first sample from the five samples that count towards the budget.

The isolated exercise runs the actual Hub and its managed fixture tools on a private Windows desktop. It creates a linked Hub worktree from the supplied Agora worktree. Launch it through the documented windowless runner. Check `desktop.json` and `exercise.json` in the evidence folder for the observed process results. The installer handles Git and processes. Document any release-specific prebuilt client or data changes and their rollback separately.
