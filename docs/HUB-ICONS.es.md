# Actualización de iconos del Hub

El Hub comprueba los iconos seleccionados durante la consulta normal de aplicaciones, cada cinco segundos. Detecta iconos nuevos, reemplazos, eliminaciones y candidatos de mayor prioridad sin reiniciar el Hub ni volver a escanear los manifiestos. Los nombres locales de cada aplicación tienen prioridad; un archivo coincidente en una carpeta compartida `Icons` configurada sirve como alternativa.

La clave de caché del navegador combina la ruta seleccionada, el tamaño y la fecha de modificación. Los archivos estables conservan la misma URL y siguen en caché; cuando cambia la selección, cambia la URL. Las demás vistas del Hub que usan `/api/apps/{id}/icon` se actualizan con la misma consulta. Esto actualiza el archivo seleccionado; no copia un icono maestro compartido a la carpeta de una aplicación.

La revisión usa metadatos del archivo, no un hash de contenido. Si una herramienta conserva deliberadamente el tamaño y la fecha al cambiar los bytes, también debe actualizar la fecha de modificación para que el cambio se detecte automáticamente; volver a escanear no cambia esta clave de caché.

## Selección del icono

Coloca `app-icon.png` junto a `faustus-plugin.json` para versionar el icono con la aplicación. El Hub busca `app-icon.png`, `icon.png`, `Icon.png`, `app-icon.svg` e `icon.svg` en ese orden junto al manifiesto registrado. Si no encuentra ninguno, busca en `icon_dirs` de `hub.json` un PNG, SVG, ICO o JPEG cuyo nombre base coincida con el ID o el nombre visible de la aplicación, sin distinguir mayúsculas ni signos de puntuación. Si no hay coincidencias, la tarjeta muestra el icono predeterminado del Hub.

El PNG del repositorio es cuadrado y se debe distinguir a 20 píxeles para que el manual pueda reutilizarlo. Si la aplicación proporciona `static/icon-192.png` y `static/icon-512.png`, exporta ambos tamaños desde el mismo diseño para su interfaz web.
Cada PNG nuevo debe pesar menos de 100 KB (100.000 bytes), incluidas las variantes web y los iconos compartidos.

Usa un `{app-id}.png` compartido cuando el manifiesto registrado sea una ficha independiente fuera del repositorio de la aplicación. El ID mantiene el nombre del archivo aunque cambie el nombre visible. Hoard Window recibe el mismo icono de mapa de bits que la tarjeta del Hub. Una ventana de aplicación de Chromium usa el favicon que sirve la página de la aplicación.

La hoja común `hoard-theme.css` define los colores de la aplicación. Las paletas se definen en `scripts/hoard_palettes.py` para los ID que usa `data-hoard-app`.
