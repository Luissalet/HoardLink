# Ventanas de trabajadores en Windows

El diagnóstico opcional de ventanas se aplica a los árboles de trabajo seleccionados. El Hub no lo instala ni lo activa al arrancar. La comprobación de cada proceso usa el PID y su instante de creación para distinguir un PID reutilizado. El vigía vuelve a comprobar al propietario de la ventana antes de pedir a Windows que la oculte. No detiene el proceso.

El script scripts/window_watchdog.py recibe el archivo de registro mediante --log y exige un ámbito explícito. --root-pid identifica la raíz de un trabajador. --hub-pid selecciona solo los trabajadores reconocidos del Hub. --once realiza una comprobación. --launcher-directory identifica una carpeta de lanzadores gestionados. El registro omite argumentos, rutas de comandos y mensajes.

Los comprobantes de relevo (--handoff-dir y --handoff-pid) y los registros de pertenencia a grupos de Windows (--nw-membership-dir) solo se deben leer de carpetas reservadas al operador. Para registrar miembros, el lanzador opcional scripts/lanza-nw.pyw usa HOARD_NW_MEMBERSHIP_DIR. Sin esa variable no genera registros de pertenencia. El propio registro de salida del trabajador contiene lo que escriba el programa y debe protegerse por separado.
