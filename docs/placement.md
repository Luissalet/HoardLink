# Placement recovery

After the Hub requests remote activation, the Spark holds the current data. If a
health check fails, the Hub keeps the PC apps stopped even when it confirms the
remote shutdown. Choose **PC** to bring back the Spark data before restarting
local apps, or retry activation on the same Spark.

SQLite databases travel with their journals and shared-memory files as a set.
Placement rejects a transfer if that set changes while it copies the data.
It checks the source again before returning the receipt, including databases
that matched the destination at the start. In a move, it checks all sources
after copying the last directory and before switching the active copy.
Large files outside these sets can still transfer by changed blocks.

Before sending code again, the Hub reconciles the staged changes for that app.
A recorded but interrupted promotion is rolled back before the next attempt.
If an older interrupted promotion lacks the file inventory required for
rollback, the Hub keeps the backup in place and reports the affected stage.

Before returning to the PC, the Hub records each remote unit's enablement and
activity. It leaves already failed units stopped and preserves their failure
state. If the return fails before switching to the PC, the Hub restores the
prior state and reports any difference it cannot resolve.

The Hub checks each remote helper upload before publishing it. It confirms the
helper protocol before continuing with a move, refresh or return.

If another Spark went on with the apps while this one was off (the relay of
Prometheus), the current data is there. The Hub asks before moving, refreshing
or returning, and does nothing until they are back on their Spark.

While Faustus runs on the Spark, the Hub keeps one SSH connection open that
carries two things: the Hub's own address for Faustus, and the port where
Faustus waits for the browser extension, so the tabs open on this PC stay within
its reach. A module hosted inside an app that moved is called and shown at that
app's address.

# Recuperación de la colocación

Desde que el Hub solicita el arranque en la Spark, allí queda la copia vigente.
Si falla la comprobación de salud, las apps del PC siguen paradas aunque se
confirme la parada remota. Elige **PC** para traer los datos de la Spark antes de
arrancar las apps locales, o reintenta el arranque en la misma Spark.

Las bases SQLite se trasladan junto con sus diarios y ficheros de memoria
compartida. El Hub rechaza la transferencia si el conjunto cambia durante la
copia. Los ficheros grandes que quedan fuera de estos conjuntos pueden
transferirse por bloques modificados. Antes de emitir el acuse, el Hub vuelve a
comprobar el origen, incluidas las bases que coincidían al comenzar la copia.
Durante un traslado, comprueba todos los orígenes tras copiar el último
directorio y antes de cambiar de copia activa.

Antes de volver a enviar código, el Hub revisa los preparativos de esa app.
Si una publicación registrada se interrumpió, recupera el código previo antes
del siguiente intento. Si una publicación antigua interrumpida carece del
inventario necesario para revertirla, conserva la copia previa e indica qué
directorio quedó afectado.

Antes de volver al PC, el Hub registra si cada servicio remoto está habilitado
y en marcha. Mantiene parados los servicios que ya habían fallado y conserva
su estado de fallo. Si el retorno falla antes de cambiar al PC, el Hub recupera
el estado previo e informa de cualquier diferencia que no pueda resolver.

El Hub comprueba cada fichero del ayudante remoto antes de publicarlo.
Confirma el protocolo del ayudante antes de continuar con el traslado, la
actualización o el retorno.

Si otra Spark ha seguido con las apps mientras esta estaba apagada (el relevo de
Prometheus), lo último está allí. El Hub lo pregunta antes de trasladar,
actualizar o volver, y no hace nada hasta que estén de vuelta en su Spark.

Mientras Faustus corre en la Spark, el Hub mantiene abierta una conexión SSH que
lleva dos cosas: la dirección del propio Hub para Faustus y el puerto donde
Faustus espera a la extensión del navegador, para que siga viendo las pestañas
abiertas en este PC. A un módulo alojado en una app que se ha movido se le llama
y se le muestra en la dirección de esa app.
