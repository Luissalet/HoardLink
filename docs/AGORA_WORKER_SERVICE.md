# Trabajadores de Ágora mediante un servicio de Windows

El adaptador conecta la consola del Hub con un servicio de trabajadores previamente aprovisionado. Es opcional. Con la configuración habitual, el Hub conserva el lanzador local. El módulo no instala servicios, no modifica el inicio de Windows ni crea cuentas al importar o arrancar el Hub.

## Configuración y uso

La variable `HOARD_AGORA_WORKER_SERVICE_CONFIG` del proceso del Hub selecciona el archivo de política del adaptador en Windows. Debe ser un archivo de confianza administrado junto con el servicio. La política identifica la instancia, el canal local, los proveedores permitidos, los directorios de intercambio y los árboles de trabajo registrados. El ejemplo de `scripts/worker_service/pilot-plan.example.json` es un plan ficticio de ensayo, distinto de la política del adaptador.

Desde la consola de Ágora o la herramienta `hub_agora_console_worker`, la creación de una sesión de Codex o Claude requiere una tarea vinculada mediante `task_id` cuando el servicio está configurado. El adaptador coteja el espacio, la tarea, el proveedor y el directorio de trabajo. Una solicitud que carece de registro válido falla sin arrancar un proceso alternativo. Los trabajadores nativos de Faustus conservan su propio entorno. Las pruebas comparativas conservan su vía local.

El servicio usa su propia cuenta de Windows y sus autorizaciones. El Hub le envía la solicitud mediante una bandeja de entrada y órdenes firmadas por un canal local. El trabajador de servicio no hereda el entorno del Hub ni recibe la credencial emitida para un trabajador local. El registro de inicio se guarda antes de solicitar el arranque. Cuando el servicio no confirma el resultado, la consola indica un estado desconocido y consulta el mismo trabajo. Al continuar comprueba de nuevo el árbol registrado. Al recuperar una sesión coteja el recibo, el identificador de trabajo y la ejecución antes de volver a observar el proceso.

## Componentes y comprobaciones

- `hoard_link/hub/worker_service/adapter.py` conecta la consola, el registro de trabajos y los recibos de proceso.
- `protocol.py`, `runtime.py` y `host.py` validan el formato, la identidad y la repetición de operaciones. Los módulos de Windows gestionan la tubería, el perfil restringido, el directorio de trabajo y los procesos de la sesión de servicio.
- `scripts/worker_service` contiene el controlador del banco de pruebas, el ejemplo de plan y las herramientas de aceptación. Las fases administrativas se ejecutan por separado y requieren su propia autorización. El parámetro `-OperadorAvisado` indica que se ha avisado al operador.
- La aceptación comprueba la separación de cuentas y sesiones, el acceso a los archivos, la revocación y la retirada del servicio. Los recibos de pruebas con dobles no acreditan una instalación real.

Para probar el protocolo y la integración de consola con datos temporales, ejecuta desde la raíz del repositorio lo siguiente.

```powershell
python -m pytest -q tests/hub/test_worker_service.py tests/hub/test_worker_service_acceptance.py tests/hub/test_worker_service_windows.py tests/test_agora_console.py
```
