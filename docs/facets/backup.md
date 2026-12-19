# Copias de seguridad

En **Sistema → Copias** se pueden crear copias, verificar los objetos guardados y restaurar los datos de cada aplicación. Una copia de todo el inventario se distingue de una selección de aplicaciones. La plantilla nocturna añade la etiqueta `nightly`.

Las bases SQLite se copian con su API de copia en línea, incluidos los cambios confirmados en el WAL. El bloque `backup` de `hub.json` admite `max_sqlite_mb` (8.192 MiB por defecto) y `max_file_mb` (512 MiB por defecto). El resultado indica cuántas bases se omitieron por tamaño, bloqueo o error. El detalle de la instantánea muestra los ficheros y sus motivos.

Las carpetas de datos solapadas se recorren una vez. Los ficheros compartidos siguen apareciendo en el manifiesto de cada aplicación que los necesita para restaurarse. Se excluyen cachés, entornos virtuales, paquetes instalables y pesos de modelos descargados en las carpetas correspondientes. `backup.exclude` permite añadir patrones.

Una copia completa cubre todo el inventario con todos los orígenes presentes, sin errores ni bases SQLite omitidas. La limpieza conserva las N copias completas más recientes y la última instantánea de cada aplicación con datos presentes. También protege la última copia utilizable cuando la más reciente tuvo incidencias, el último intento de todo el inventario y los manifiestos antiguos cuyo alcance es ambiguo. Solo se eliminan objetos que carecen de referencias en las instantáneas conservadas.

Las herramientas MCP correspondientes son `hub_backup_run`, `hub_backup_status`, `hub_backup_verify`, `hub_backup_restore` y `hub_backup_prune`. La interfaz HTTP usa `/api/backups`. Verificar una instantánea comprueba la integridad de sus objetos guardados e indica por separado las bases SQLite omitidas.

La memoria central siempre forma parte de **Mantener vivas**. El Hub sigue respetando su parada manual y las condiciones normales de arranque. Consulta [los avisos de la portada](today.md#avisos-de-operación-en-la-portada).
