# Almacenes de conocimiento de la familia

Mopple es el dueño de las notas, memorias, fragmentos de documentos, vectores de texto
y grafos de conocimiento compartidos. Cada Hoard registra y consulta ese conocimiento
mediante Hoard Link y enlaza sus registros con identificadores
`hoard://<app>/<tipo>/<id>`. El estado operativo sigue en la app que lo produce.
Mopple puede catalogarlo cuando su manifiesto lo declara.

## Escáner del Hub

Para consultar un Hub en marcha desde Windows, ejecuta desde la carpeta que
contiene el lanzador o invócalo por su ruta absoluta.

```powershell
.\hub.cmd knowledge-scan
.\hub.cmd knowledge-scan --app hypatia --json
```

La tool de lectura `hub_knowledge_scan` recibe `{}` para todo el registro
o `{"app": "hypatia"}` para una app. Usa el token del Hub como las demás tools.
La salida JSON de la CLI conserva el envoltorio habitual del Hub y el informe
está en `result`.

El informe incluye el estado de cada app, el número de ficheros examinados y
los candidatos con tipo, nombre, ruta relativa y línea de la declaración.
El escáner busca DDL de tablas e índices en SQL y en código, declaraciones
comunes de ORM y colecciones vectoriales con nombre literal. Reconoce, por
ejemplo, índices de notas, fragmentos con FTS, esquemas con vectores y tablas
de relaciones. Es una heurística estática. Los nombres en ejecución y los
esquemas generados pueden escapar a la detección.

El índice de Git delimita los ficheros de código y esquema que se pueden leer.
Se examina el contenido actual de esos ficheros. Quedan fuera las bases
de datos, el directorio de datos de la app, directorios de ejecución, volcados,
dependencias copiadas, pruebas, fixtures y enlaces. El escáner no ejecuta el
código que encuentra ni arranca apps. Los manifiestos sin un checkout reciben
el estado `not_checkout` y los errores de Git, `git_error`. Si un fichero
candidato supera 2 MiB o no se puede leer como UTF-8, el informe indica el motivo.

La [lista permitida](../hoard_link/_data/knowledge-allowlist.json) registra
el inventario fechado por app. Una excepción coincide por app, fichero,
tipo y nombre de la declaración. La línea se toma del código examinado.
`allowed` señala una excepción inventariada, `new` un candidato fuera de
la lista y `owner` una declaración del almacén de Mopple. Revisa los hallazgos
antes de incorporar una excepción y retírala cuando desaparezca el almacén.
Los hallazgos son informativos, la CLI devuelve cero con un informe válido y
la batería no usa el escáner como condición de paso.

## Extensión del manifiesto

El Hub admite el bloque opcional `x-knowledge` en `faustus-plugin.json`
con la versión habitual del manifiesto.

```json
{
  "x-knowledge": {
    "writes": ["link", "digest"],
    "catalog": {
      "engine": "sqlite",
      "path": "{DATA_DIR}/links-hoard.db",
      "tables": ["links", "link_digest", "watches"],
      "hidden_columns": ["sessions.cookies"]
    },
    "events": ["links.saved", "links.watch.new"]
  }
}
```

| Campo | Esquema |
|---|---|
| `writes` | Lista opcional de tipos de ítem que la app escribe en Mopple. |
| `events` | Lista opcional de nombres del bus que Mopple puede convertir en conocimiento. |
| `catalog` | Objeto opcional con el origen que Mopple puede catalogar en solo lectura. |
| `catalog.engine` | Obligatorio si hay catálogo. Admite `sqlite` o `duckdb`. |
| `catalog.path` | Ruta obligatoria como cadena. El registro conserva plantillas como `{DATA_DIR}`. |
| `catalog.tables` | Lista obligatoria de tablas declaradas. La lista vacía no declara ninguna tabla. |
| `catalog.hidden_columns` | Lista opcional de columnas excluidas, indicando tabla y columna, por ejemplo `sessions.cookies`. |

Las cadenas deben contener un valor y las claves del bloque deben ajustarse
al esquema. El registro expone la declaración válida como `x-knowledge`
en la ficha de la app. Si el bloque tiene errores, la app sigue registrada
y la ficha expone `knowledge_errors` con los campos que hay que corregir.
La validación es estructural y el Hub conserva las rutas literalmente.
