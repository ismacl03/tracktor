"""The language of the terminal interface: English (as the window) or Spanish (Esc > Language).  The texts are written
in English in the code and tr() gives them in the chosen language; ES has the Spanish of each.  What comes from the
jobs themselves (names, Slurm states, results, errors of ssh) is shown as it is."""
import os

LANGUAGES = {"en": "English", "es": "Español"}
_chosen = ["en"]                      # the language of the whole interface (one per process)


def set_language(code):
    _chosen[0] = code if code in LANGUAGES else "en"


def language():
    return _chosen[0]


def system_language():
    """Spanish if the system speaks it (LC_ALL, LC_MESSAGES or LANG), else English."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        if value:
            return "es" if value.lower().startswith("es") else "en"
    return "en"


def tr(text, **values):
    """`text` in the chosen language, with the {fields} filled in from `values`."""
    chosen = ES.get(text, text) if _chosen[0] == "es" else text
    return chosen.format(**values) if values else chosen


ES = {
    # the panes, the lists and their columns
    "Jobs": "Trabajos", "Log": "Log", "Progress": "Progreso", "Running": "En marcha", "History": "Historial",
    "All": "Todos", "Errors only": "Solo errores", "OK only": "Solo OK", "Local": "Local",
    "Job": "Trabajo", "Time": "Tiempo", "RAM": "RAM", "CPU": "CPU", "GPU": "GPU", "State": "Estado",
    "Est. start": "Inicio est.", "Partition": "Partición", "Ended": "Terminó", "Duration": "Duración",
    "Result": "Resultado",
    "{n} running": "{n} en marcha", "{run} running, {queued} queued": "{run} en marcha, {queued} en cola",
    "{n} (last {days} days)": "{n} (últimos {days} días)", "local: {n} running": "local: {n} en marcha",
    "clusters: {run} running, {queued} queued": "clústeres: {run} en marcha, {queued} en cola",
    "connecting…": "conectando…", "not connected ({hint})": "sin conexión ({hint})",
    "press {key} to log in": "pulsa {key} para iniciar sesión",
    "(nothing running)": "(nada en marcha)", "(no finished jobs)": "(no hay trabajos terminados)",
    "The usual order": "El orden de siempre", "Sort by (again: reverse)": "Ordenar por (otra vez: al revés)",
    "Jobs that start or finish are announced here": "Aquí se avisa de los trabajos que empiezan o terminan",
    "Tracktor: the terminal is too small": "Tracktor: la terminal es demasiado pequeña",
    "{key}: next pane": "{key}: siguiente panel",
    "menu": "menú", "pane": "panel", "actions": "acciones", "keys": "teclas", "charts": "gráficas",
    # the log
    "job {id}": "trabajo {id}", "array {id}": "array {id}",
    "Array {id} ({n} tasks in this list).\nUnfold it (Enter) and choose a task to see its log.":
        "Array {id} ({n} tareas en esta lista).\nDespliégalo (Enter) y elige una tarea para ver su log.",
    "({out} / {err} to switch)": "({out} / {err} para cambiar)",
    "output and errors go to the same file": "la salida y los errores van al mismo archivo",
    "(reading the log from the cluster…)": "(leyendo el log del clúster…)", "(reading the log…)": "(leyendo el log…)",
    "(cannot read the log: {error})": "(no se puede leer el log: {error})",
    "Choose a job to see its log   (↑ ↓ · Enter: open it · Esc: menu · {help}: all the keys)":
        "Elige un trabajo para ver su log   (↑ ↓ · Enter: abrirlo · Esc: menú · {help}: todas las teclas)",
    "Search the history": "Buscar en el historial", "Find in the log": "Buscar en el log",
    "Search the history (name, job id, state…)   Enter: keep   Esc: clear":
        "Buscar en el historial (nombre, id, estado…)   Enter: mantener   Esc: borrar",
    "Find in the log   Enter: next   Esc: close": "Buscar en el log   Enter: siguiente   Esc: cerrar",
    "Enter: keep · Esc: clear": "Enter: mantener · Esc: borrar",
    "find «{what}»: {where}   (Enter / {next}: next · {prev}: previous · Esc: close)":
        "buscar «{what}»: {where}   (Enter / {next}: siguiente · {prev}: anterior · Esc: cerrar)",
    "not found": "no encontrado", "{n} lines": "{n} líneas",
    "Long log lines: wrapped": "Líneas largas del log: partidas",
    "Long log lines: whole (← → in the log)": "Líneas largas del log: enteras (← → en el log)",
    # the progress
    "Choose a job to see its progress here: the values it prints at each step (loss, energy…).":
        "Elige un trabajo para ver aquí su progreso: los valores que escribe en cada paso (loss, energía…).",
    "No progress in its log (yet): lines with the step number and its values, like  "
    "step 250  loss=0.52 acc=0.81  or the progress bar of NetKet":
        "No hay progreso en su log (aún): líneas con el número de paso y sus valores, como  "
        "step 250  loss=0.52 acc=0.81  o la barra de progreso de NetKet",
    "An array: unfold it (Enter) and open one of its tasks.": "Un array: despliégalo (Enter) y abre una de sus tareas.",
    "epoch": "época", "step": "paso", "log scale": "escala log",
    "mean of the last {n} epochs: {value}": "media de las últimas {n} épocas: {value}",
    "mean of the last {n} values: {value}": "media de los últimos {n} valores: {value}",
    "showing {what} ({key})": "mostrando {what} ({key})",
    "the whole run": "toda la ejecución", "the last half": "la última mitad",
    "the last tenth": "la última décima parte",
    # the actions and their questions
    "Show the output (.out)": "Ver la salida (.out)", "Show the errors (.err)": "Ver los errores (.err)",
    "Terminate (SIGTERM)": "Terminar (SIGTERM)", "Kill (SIGKILL)": "Matar (SIGKILL)",
    "Cancel (scancel)": "Cancelar (scancel)", "Run again…": "Ejecutar de nuevo…",
    "Remove from the history": "Quitar del historial", "Remove and delete its logs…": "Quitar y borrar sus logs…",
    "Clear the history of this group…": "Vaciar el historial de este grupo…",
    "Delete the history of this group and its logs…": "Borrar el historial de este grupo y sus logs…",
    "Clear the whole history…": "Vaciar todo el historial…",
    "Delete the whole history and the logs…": "Borrar todo el historial y los logs…",
    "Refresh now": "Refrescar ahora", "Log in…": "Iniciar sesión…", "Disconnect": "Desconectar",
    "Yes": "Sí", "No": "No", "Cancel": "Cancelar", "Terminate": "Terminar", "Kill": "Matar", "Delete": "Borrar",
    "Terminate «{label}»?": "¿Terminar «{label}»?", "Kill «{label}»?": "¿Matar «{label}»?",
    "the whole array {id}": "el array {id} entero", "«{label}» (job {id})": "«{label}» (trabajo {id})",
    "Cancel {what} on {cluster}?": "¿Cancelar {what} en {cluster}?",
    "Run again": "Ejecutar de nuevo", "Run": "Ejecutar",
    "Run, overwriting that log": "Ejecutar sobrescribiendo ese log",
    "Run with a new temporary log": "Ejecutar con un log temporal nuevo",
    "`track` not found (did you run install.sh?).": "No se encuentra `track` (¿ejecutaste install.sh?).",
    "Run «{label}» again?": "¿Ejecutar «{label}» de nuevo?",
    "Command (exactly as it will be run):": "Orden (tal cual se ejecutará):", "Folder:": "Carpeta:",
    "Label:  {label}  (one with the same name is already running)":
        "Etiqueta:  {label}  (ya hay uno en marcha con el mismo nombre)",
    "This is an old job: the command is run again as it was saved (check it if it had arguments with spaces or "
    "quotes).": "Es un trabajo antiguo: la orden se ejecuta tal como se guardó (revísala si tenía argumentos con "
                "espacios o comillas).",
    "Its log was permanent: {log}": "Su log era permanente: {log}",
    "all {n} tasks of the array": "las {n} tareas del array", "its temporary log": "su log temporal",
    "the .out/.err on the cluster": "el .out/.err en el clúster",
    "Remove {what} from the history and delete {where}?  (Logs saved with -l are never deleted.)":
        "¿Quitar {what} del historial y borrar {where}?  (Los logs guardados con -l nunca se borran.)",
    "of {group}": "de {group}", "Clear history": "Vaciar el historial", "Delete history": "Borrar el historial",
    "Remove all finished jobs{where} from the history?\n\nNothing is deleted: their logs stay where they are (use "
    "«Delete history» to also delete them).":
        "¿Quitar todos los trabajos terminados{where} del historial?\n\nNo se borra nada: sus logs se quedan donde "
        "están (usa «Borrar el historial» para borrarlos también).",
    "Remove all finished jobs{where} from the history AND delete their logs?":
        "¿Quitar todos los trabajos terminados{where} del historial Y borrar sus logs?",
    "Local: {n} temporary log(s) will be deleted (jobs launched without -l).  Logs saved with -l and those of "
    "running jobs are not touched.": "Local: se borrarán {n} log(s) temporal(es) (trabajos lanzados sin -l).  No se "
                                    "tocan los logs guardados con -l ni los de trabajos en marcha.",
    "Local: there are no temporary logs to delete.": "Local: no hay logs temporales que borrar.",
    "Clusters: the .out/.err of {n} finished job(s) will be deleted ({each}); only files whose name contains the "
    "job number.": "Clústeres: se borrarán los .out/.err de {n} trabajo(s) terminado(s) ({each}); solo los archivos "
                   "cuyo nombre contiene el número del trabajo.",
    "This cannot be undone.": "No se puede deshacer.",
    "Logging in to {name} ({host})…": "Iniciando sesión en {name} ({host})…",
    "Connected: the connection stays open for {time}.": "Conectado: la conexión queda abierta durante {time}.",
    "Could not connect.": "No se pudo conectar.",
    "Press Enter to go back to Tracktor.": "Pulsa Enter para volver a Tracktor.",
    "{name}: log in from another terminal with:  {command}":
        "{name}: inicia sesión desde otra terminal con:  {command}",
    # notices
    "{label}: started again as «{new}»": "{label}: lanzado de nuevo como «{new}»",
    "{label} had already finished": "{label} ya había terminado", "{label}: {signal} sent": "{label}: {signal} enviado",
    "{label}: not allowed to send a signal to that process (or it is not a job started with track)":
        "{label}: no se puede enviar una señal a ese proceso (o no es un trabajo lanzado con track)",
    "{label} ({cluster} {id}): cancelled": "{label} ({cluster} {id}): cancelado",
    "{name} ({cluster} {id}): started": "{name} ({cluster} {id}): empezó",
    "{cluster}: {n} jobs started": "{cluster}: empezaron {n} trabajos",
    "finished": "terminado", "ok": "ok", "error": "error", "error {code}": "error {code}", "terminated": "detenido",
    "killed": "matado", "interrupted": "interrumpido", "cancelled": "cancelado", "timeout": "límite de tiempo",
    "out of memory": "sin memoria", "node failure": "fallo de nodo", "preempted": "desalojado",
    "boot failure": "fallo de arranque", "deadline": "fecha límite",
    # the welcome box, the menu and the keys
    "Welcome to Tracktor": "Bienvenido a Tracktor", "Start": "Empezar", "Do not show this again": "No volver a mostrar",
    "Your jobs, local and on the clusters: their logs, their progress and what to do with them.":
        "Tus trabajos, locales y en los clústeres: sus logs, su progreso y qué hacer con ellos.",
    "move through the jobs (the log of each one is shown)": "moverse por los trabajos (se ve el log de cada uno)",
    "its charts (loss, energy… per step); again: full screen, where the arrows go from job to job":
        "sus gráficas (loss, energía… por paso); otra vez: pantalla completa, donde las flechas pasan de un "
        "trabajo a otro",
    "next pane (jobs → log → progress)": "siguiente panel (trabajos → log → progreso)",
    "the log sideways ({key}: Running ⇄ History)": "el log a los lados ({key}: En marcha ⇄ Historial)",
    "Running ⇄ History": "En marcha ⇄ Historial",
    "progress in full screen: the arrows go from job to job (Esc: back)":
        "el progreso a pantalla completa: las flechas pasan de un trabajo a otro (Esc: volver)",
    "progress: the next charts (when not all fit)": "progreso: las siguientes gráficas (si no caben todas)",
    "↑ ↓ ← →: another job · {pane}: another chart · {zoom}: zoom · Esc: back":
        "↑ ↓ ← →: otro trabajo · {pane}: otra gráfica · {zoom}: zoom · Esc: volver",
    "another job": "otro trabajo",
    "back": "volver", "another chart": "otra gráfica", "zoom": "zoom", "log": "log", "sideways": "a los lados",
    "wrap": "partir", "find": "buscar", "full screen": "pantalla completa",
    "what to do with the selected job (cancel, kill, run again…)":
        "qué hacer con el trabajo seleccionado (cancelar, matar, ejecutar de nuevo…)",
    "the menu (settings, controls, language, quit)": "el menú (ajustes, controles, idioma, salir)",
    "all the keys": "todas las teclas",
    "The mouse works too, and on a phone (Termux) a tap selects a job (its log and its charts) and a swipe "
    "scrolls.": "El ratón también funciona, y en el móvil (Termux) un toque selecciona un trabajo (su log y sus "
                "gráficas) y deslizar desplaza.",
    "The mouse works too: click a line, a tab or a button; the wheel scrolls.":
        "El ratón también funciona: clic en una línea, una pestaña o un botón; la rueda desplaza.",
    "Settings": "Ajustes", "Controls": "Controles", "Controls (keys)": "Controles (teclas)", "Language": "Idioma",
    "Quit": "Salir",
    "next pane: jobs → log → progress": "siguiente panel: trabajos → log → progreso",
    "the actions of the selected line": "las acciones de la línea seleccionada",
    "search the history": "buscar en el historial", "history: all / errors only / OK only":
        "historial: todos / solo errores / solo OK",
    "sort the list by a column": "ordenar la lista por una columna", "find in the log": "buscar en el log",
    "find: next": "buscar: siguiente", "find: previous": "buscar: anterior", "scroll the log up": "subir el log",
    "scroll the log down": "bajar el log", "the start of the log": "el principio del log",
    "the end of the log (it follows the end again)": "el final del log (vuelve a seguir el final)",
    "wrap long log lines": "partir las líneas largas del log",
    "progress: the whole run / the last half / the last tenth":
        "progreso: toda la ejecución / la última mitad / la última décima parte",
    "the keys (Controls)": "las teclas (Controles)", "quit": "salir",
    "show the output (.out) of a cluster job": "ver la salida (.out) de un trabajo de clúster",
    "show the errors (.err) of a cluster job": "ver los errores (.err) de un trabajo de clúster",
    "terminate a local job (SIGTERM)": "terminar un trabajo local (SIGTERM)",
    "kill a local job (SIGKILL)": "matar un trabajo local (SIGKILL)",
    "cancel a cluster job or a whole array (scancel)": "cancelar un trabajo de clúster o un array entero (scancel)",
    "run a finished local job again": "ejecutar de nuevo un trabajo local terminado",
    "remove from the history (logs kept); on a group: clear its history":
        "quitar del historial (se quedan los logs); en un grupo: vaciar su historial",
    "remove from the history and delete the logs; on a group: delete its history":
        "quitar del historial y borrar los logs; en un grupo: borrar su historial",
    "clear the whole history (logs kept)": "vaciar todo el historial (se quedan los logs)",
    "delete the whole history and the logs": "borrar todo el historial y los logs",
    "ask the cluster now (on a cluster's line; elsewhere: every cluster)":
        "preguntar ahora al clúster (en la línea de un clúster; en otra: a todos)",
    "log in to the cluster (password, 2FA…) in this terminal":
        "iniciar sesión en el clúster (contraseña, 2FA…) en esta terminal",
    "close the connection to the cluster": "cerrar la conexión con el clúster",
    "move (Home / End: to the ends) · the log: scroll it · the charts: another job":
        "moverse (Inicio / Fin: a los extremos) · el log: desplazarlo · las gráficas: otro trabajo",
    "the log sideways (also from the list) · the charts: another job":
        "el log a los lados (también desde la lista) · las gráficas: otro trabajo",
    "a job: its charts; again: full screen · unfold a group or an array":
        "un trabajo: sus gráficas; otra vez: pantalla completa · desplegar un grupo o un array",
    "close what is open · the menu: settings, controls, language, quit":
        "cerrar lo que esté abierto · el menú: ajustes, controles, idioma, salir",
    "Enter: change a key · Esc: back": "Enter: cambiar una tecla · Esc: volver",
    "Press the new key for «{what}»   (Esc: leave it)": "Pulsa la nueva tecla para «{what}»   (Esc: dejarla)",
    "{key} cannot be given to a command (it moves, opens or closes, or the terminal takes it).":
        "{key} no se puede dar a una orden (mueve, abre o cierra, o la usa la terminal).",
    "{key}: {what}.": "{key}: {what}.", "«{what}» now has {key}.": "«{what}» tiene ahora {key}.",
    "Restore the default keys": "Volver a las teclas por defecto", "The default keys are back.":
        "Vuelven las teclas por defecto.",
    # Settings
    "Enter: change · ← →: less / more · Esc: back": "Enter: cambiar · ← →: menos / más · Esc: volver",
    "Esc: back": "Esc: volver", "This terminal": "Esta terminal", "Show the welcome box at start":
        "Mostrar la bienvenida al arrancar",
    "Each change is saved at once ({settings}; each cluster's in {clusters}).  A window that is already open keeps "
    "its settings until it starts again.": "Cada cambio se guarda al momento ({settings}; los de cada clúster, en "
                                          "{clusters}).  Una ventana que ya esté abierta mantiene sus ajustes hasta "
                                          "que vuelva a arrancar.",
    "General": "General", "Clusters": "Clústeres", "Notifications": "Avisos", "All clusters": "Todos los clústeres",
    "On this computer (desktop notifications):": "En este ordenador (avisos de escritorio):",
    "Telegram: on your phone, with the log and the plots.  The bot is connected in the window (Settings > "
    "Notifications); here, what is sent:": "Telegram: en tu móvil, con el log y las gráficas.  El bot se conecta en "
                                           "la ventana (Ajustes > Avisos); aquí, qué se envía:",
    "(window)": "(ventana)", "all shown": "se ven todas", "hidden: {names}": "ocultas: {names}", "none": "ninguna",
    "Restore the defaults…": "Volver a los valores por defecto…", "Restore the defaults": "Valores por defecto",
    "Put every setting of the window and of each cluster back to its default?":
        "¿Devolver cada ajuste de la ventana y de cada clúster a su valor por defecto?",
    "a whole number from {lo} to {hi}": "un número entero de {lo} a {hi}", "from {lo} to {hi} {unit}":
        "de {lo} a {hi} {unit}", "folders separated by commas": "carpetas separadas por comas",
    "names as in the log, separated by commas (F, loss, Energy); empty: automatic":
        "nombres como en el log, separados por comas (F, loss, Energy); vacío: automático",
    "names as in the log, separated by commas (lr, |g|)": "nombres como en el log, separados por comas (lr, |g|)",
    "Plots": "Gráficas", "Plots shown first": "Gráficas que salen primero", "Plots never shown":
        "Gráficas que no se muestran", "automatic": "automática", "linear": "lineal",
    "Vertical scale of the plots": "Escala vertical de las gráficas",
    "Open the logs on their plots, if they have any": "Abrir los logs por sus gráficas, si las tienen",
    "Plots in the window": "Gráficas en la ventana", "per row": "por fila",
    "Type the value and press Enter (Esc: leave it as it was)":
        "Escribe el valor y pulsa Enter (Esc: dejarlo como estaba)",
    "Enter / Space: show or hide · Esc: done": "Enter / Espacio: mostrar u ocultar · Esc: hecho",
    "s": "s", "KB": "KB", "pt": "pt", "min": "min", "lines": "líneas", "plots": "gráficas", "days": "días", "h": "h",
    "Date format": "Formato de fecha", "Local refresh interval": "Intervalo de refresco local",
    "Amount of log shown (end of file)": "Cantidad de log mostrada (final del archivo)",
    "Log font size": "Tamaño de letra del log",
    "Show queued cluster jobs (PENDING)": "Mostrar los trabajos de clúster en cola (PENDING)",
    "Show on which node and GPU(s) each cluster job runs (also in the queue of the status panel)":
        "Mostrar en qué nodo y GPU(s) corre cada trabajo de clúster (también en la cola del panel de estado)",
    "Wrap long log lines": "Partir las líneas largas del log",
    "Cluster jobs: show the output (.out) in the upper half of the viewer and the errors (.err) in the lower half, "
    "instead of one at a time with two buttons": "Trabajos de clúster: mostrar la salida (.out) en la mitad de "
                                                 "arriba del visor y los errores (.err) en la de abajo, en vez de "
                                                 "uno cada vez con dos botones",
    "Notify when a local job finishes": "Avisar cuando termina un trabajo local",
    "Notify when a cluster job finishes": "Avisar cuando termina un trabajo de clúster",
    "Also notify jobs that finish fine (otherwise only errors)":
        "Avisar también de los trabajos que acaban bien (si no, solo de los errores)",
    "Notify when a cluster job starts (goes from PD to R)":
        "Avisar cuando empieza un trabajo de clúster (pasa de PD a R)",
    "Cluster jobs that finish": "Trabajos de clúster que terminan",
    "Local jobs that finish (started with track)": "Trabajos locales que terminan (lanzados con track)",
    "Also jobs that finish fine (otherwise only errors, timeouts, out of memory…)":
        "También los que acaban bien (si no, solo errores, límites de tiempo, falta de memoria…)",
    "Only if they lasted at least (errors: always)": "Solo si duraron al menos (errores: siempre)",
    "Lines of the log in the message": "Líneas del log en el mensaje",
    "Attach the whole log (and the .err of failed jobs)": "Adjuntar el log completo (y el .err de los fallidos)",
    "Send the plots the job made (see «Which plots» above)":
        "Enviar las gráficas que hizo el trabajo (ver «Qué gráficas» arriba)",
    "At most": "Como mucho", "Without sound from 23:00 to 8:00": "Sin sonido de 23:00 a 8:00",
    "Answer the commands sent to the bot (/running, /log, /usage…; only from your chat)":
        "Responder a las órdenes enviadas al bot (/running, /log, /usage…; solo desde tu chat)",
    "Check once a day whether there is a newer Tracktor on GitHub (it only asks GitHub for the latest version; "
    "updating is up to you)": "Comprobar una vez al día si hay un Tracktor más nuevo en GitHub (solo pregunta a "
                              "GitHub por la última versión; actualizar es cosa tuya)",
    "When the window is closed, keep running in the system tray (and keep notifying)":
        "Al cerrar la ventana, seguir en la bandeja del sistema (y seguir avisando)",
    "Every time the window is closed, show a reminder that Tracktor keeps running":
        "Cada vez que se cierra la ventana, recordar que Tracktor sigue en marcha",
    "When quitting, also close the cluster connections (nothing is left in the background; you will have to log in "
    "again)": "Al salir, cerrar también las conexiones a los clústeres (no queda nada en segundo plano; tendrás que "
              "volver a iniciar sesión)",
    "Poll its jobs every": "Consultar sus trabajos cada",
    "Refresh the log of a running job every": "Refrescar el log de un trabajo en marcha cada",
    "Days of history": "Días de historial",
    "Keep the connection open after «Connect…» for": "Mantener la conexión abierta tras «Conectar…» durante",
    "Refresh its status panel every": "Refrescar su panel de estado cada",
    "Queue columns": "Columnas de la cola", "Partition columns": "Columnas de las particiones",
    "Extra storage folders": "Carpetas de almacenamiento extra",
    "Job ID": "ID", "User": "Usuario", "Name": "Nombre", "Limit": "Límite", "Nodes": "Nodos", "CPUs": "CPUs",
    "Mem": "Mem", "GPUs": "GPUs", "Nodes / reason": "Nodos / motivo", "Time limit": "Límite de tiempo",
    "Idle nodes": "Nodos libres", "Down": "Caídos", "Free CPUs": "CPUs libres", "Free GPUs": "GPUs libres",
    "Free mem": "Mem. libre", "All R/PD": "Todos R/PD", "Mine R/PD": "Míos R/PD",
}
