# Changelog

## Sin publicar

- Corrige el fallo real del worker en 60209: el subproceso coordinado usa negocio_coordinado.lock, separado de arranque.lock del padre, conserva exclusividad y valida/procesa los inputs web en vez del buzon NO_AUTOMATE. Propaga el contexto coordinado al cierre local. El perfil web hereda URL/timeout tecnicos anteriores y usa extensiones Excel por defecto cuando faltan, sin modificar .env. Regresion end-to-end con servidor loopback, runner/subproceso reales y solo navegador/precios simulados; conserva una Queue y una entrega.

- Corrige la seleccion de modo de Supermercado: AUTOMATE es el selector canonico y WEYLAND_MODO_LANZADOR deja de imponerse sobre el .env o las variables de la corrida. Unifica la misma decision en modo y extensiones, conservando BACKEND_ACTIVO solo para perfiles sin AUTOMATE. Regresiones .bat con .env ficticio y selectores contradictorios: SI reserva/entrega una vez y conserva input local; NO genera reporte local sin peticiones web.

- Corrige el bloqueo DB_SQLITE del arranque de Supermercado: acepta rutas relativas/absolutas .db heredadas y el campo opcional vacio mantiene DB_PATH o temporales/scraper.db. Elimina la segunda validacion incompatible del cargador sin mover bases. Conserva rechazo de aliases contradictorios y extensiones invalidas. Valida el .bat con .env ficticio inmutable, reporte local unico y evidencia/checkpoint temporales intactos.

- Corrige el doble clic real: los limites MAX_ARCHIVO/MAX_EXPANDIDO/MAX_FILAS/MAX_COLUMNAS se cargan en configuracion despues del .env, sin lecturas obligatorias al importar supermercados. El negocio consulta los ajustes vigentes en vez de congelar valores del entorno. registrar_fallo usa un nombre de respaldo si la configuracion no llego a cargar y conserva nombres tecnicos permitidos ante validacion fallida. Regresiones con entorno limpio y .env ficticio inmutable, tanto local como web simulado, y fallo de importacion sanitizado.

- Alinea el arranque ordinario de Supermercado con el worker de ACME: sin AUTOMATE/BACKEND_ACTIVO usa Weyland y conserva el modo local explicito. Publica MODO DE ARRANQUE y mantiene visible el error del .bat sin cambiar su codigo. El modo local sin extensiones web usa las extensiones Excel ya soportadas. Regresiones con reserva/reporte unicos, filtro de proceso, inputs locales intactos y red externa bloqueada; login real sin cola reconoce la maquina por IPv4/hostname.

- Alinea la validacion inicial de entradas locales con input/NO_AUTOMATE/ o RUTA_INPUT_EXTERNA y el filtro de extensiones del procesamiento; evita rechazar un Excel valido por buscarlo en input/.

- Permite el arranque local AUTOMATE=NO sin Monitor simulado: usa REPROCESO=NO cuando no se configura un proveedor, conserva la matriz de ID/reanudacion y rechaza los proveedores explicitos invalidos. Valida ejecutar.bat con Excel, SQLite y reporte reales en una copia temporal, con consultas de supermercado simuladas y red externa bloqueada.

- Corrige el bloqueo de conexion de la configuracion canonica: el coordinador usa cola_actual/weyland por defecto, igual que crear_cliente_api, sin exigir BACKEND_CONTRATO ni BACKEND_AUTH_MODE ausentes de la plantilla. Los valores explicitos incompatibles siguen rechazados antes del login.
- Agrega regresion HTTP loopback con ejecutar.bat: API key, IPv4/hostname, filtro de proceso, refresh tras 401, ID de Weyland y un solo reporte con cierre compatible. Incluye rechazo de contrato incompatible y maquina no encontrada sin tomar solicitudes.

- Corrige configuración/esquema v1.3.2: importación sin .env ni secretos, ajustes dinámicos al arrancar, validación estricta y plantilla canónica con lectura compatible de perfiles anteriores.
- Adopta Queue por ID y Details por registro, preservando IDs/FKs/resultados del esquema anterior; completa metadatos y rutas portables y conserva lectores de checkpoints aislados.
- Solicitudes nuevas de varios Excel usan una SQLite del proyecto y un input derivado con manifiesto/huellas; la Queue se persiste antes de publicar el ID/etapas/estado.
- Conserva el cierre por reporte del backend y valida .bat y esquema en copias temporales sin solicitudes reales ni cambios de .env privados.

- Adapta funciones de conexión a Weyland v1.3.2: GET/POST/PUT/PATCH y endpoints públicos independientes, sin clases de cliente, con adaptadores compatibles.
- Añade el contrato de cierre por etapa 100, conservando reporte para el backend actual; no repite un cierre incierto ni afirma éxito por un recibo de reporte.
- La reanudación explícita trabaja localmente con ID e inputs persistidos, sin nueva reserva ni subida a una solicitud anterior.
- El reproceso conserva el origen y crea un ID nuevo; valida modos/selecciones antes de reservar, amplía estados/columnas de forma aditiva y prueba relaciones.
- Centraliza SQL del outbox, integridad y preflight en base_datos.py; actualiza plantillas públicas y documenta la matriz de adopción pendiente sin tocar .env privados.


- Unifica formato y contexto de logs, imprime el ID al finalizar la configuración y registra las etapas de Weyland hasta la entrega confirmada; conserva los handlers del log principal y distingue envíos inciertos sin duplicarlos.

- Elimina del main las ramas y datos de comandos retirados. Mantiene un arranque único por configuración y clasifica errores con match/case, conservando prioridades y códigos de salida.

- Deja ejecutar.bat como lanzador único, retira los argumentos públicos y transmite el contexto del subproceso web por variables internas.

- Adapta el reproceso manual a /siguiente con filtro de proceso y valida reproceso_de en la respuesta. Conserva la Queue original y registra un ID web nuevo para el reproceso.

- Filtra la reserva normal de Supermercado por BACKEND_PROCESO_CODIGO al llamar a /siguiente.

- Registra en SQLite las solicitudes, inputs y avance local de Weyland Automate.

- Usa el ID de ejecución confirmado por Weyland y evita volver a registrarlo.

- Conserva el checkpoint de inputs por reserva y concilia reportes mediante una sesión WEB de solo lectura.

- Reanuda varios Excel con el ID original y entrega un solo reporte consolidado.

- Completa ajustes de operación de Weyland v1.2.6.

- Restablece el arranque web ordinario sin Monitor simulado, conservando la validación del reproceso manual.

- Filtra la reserva manual por el origen de reproceso y exige que Weyland confirme soporte antes de reservar.

- Vincula una nueva reserva de Automate con la Queue del reproceso manual y conserva el ID original.

- Implementa la matriz de REPROCESO de Weyland v1.2.6 con Monitor simulado y subcarpetas por intento.

- Consume el ID manual de `.env` en un solo intento. Serializa el arranque y conserva intacta la Queue si falla el reemplazo del archivo.

- Migra los estados de Queue de SQLite sin perder las entregas pendientes. Mueve el cliente a `config/automate.py` y organiza las entradas locales en `input/NO_AUTOMATE/`.

- Adopta el ID, la política de caída y los hitos de Weyland v1.2.6 para ejecuciones nuevas. Conserva los IDs y checkpoints existentes. Añade la fecha a los diagnósticos y activa WAL en SQLite.

- Publica en Weyland los hitos de carga, consulta de precios, generación del Excel y entrega mientras se procesa la solicitud.

- Empaqueta el Excel de Supermercado en la raíz del ZIP con el nombre `resultados_YYYYMMDD-HHMMSS.xlsx`.

- Envía el hostname al abrir sesión BOT y detiene el arranque si Weyland devuelve un 404 de máquina no encontrada.

- Añade escenarios Weyland controlados de éxito, error y ejecución lenta con cancelación desde el portal.

- Simplifica el estado y el bloqueo de la sesión BOT. Conserva la renovación y el bloqueo de archivos de la cola.

- Publica fallos confirmados mediante `/error` y los hitos de procesamiento y entrega mediante `/etapa`. Conserva el checkpoint si el cierre queda incierto.

- Conserva la fase de la solicitud web ante una caída de Weyland y reanuda la misma Queue sin repetir POST inciertos.

- Activa la contingencia local ante un HTTP 404 durante la verificación inicial, sin repetir tomas inciertas.

- Reconoce el túnel ngrok inactivo durante la verificación inicial de Weyland y habilita la contingencia cuando es seguro.

- Activa la contingencia local en el arranque automático cuando Weyland no responde antes de tomar trabajo y no hay checkpoints web abiertos.

- Unifica el diagnóstico `api-verificar` con el flujo de sesión por IPv4 de ACME.

- Centraliza la lectura de configuración y el formato de ID. Separa las fases de preparación, ejecución y publicación del reporte en el coordinador Weyland.

- Genera IDs YYYYMMDD-HHMMSS, conserva los IDs históricos y registra el ID web en el diagnóstico de fallos.

- Abre la sesión por IPv4 con direccion_ip, valida la máquina confirmada y concilia cierres externos antes de volver a consultar la cola.

- Verifica la IPv4 del equipo y de la asignación con el contrato vigente de Weyland. El perfil de máquina se guarda fuera del .env.

- Distingue una discrepancia confirmada de máquina o IPv4 de una cola sin solicitudes para este equipo.

- Permite guardar una máquina y una IPv4 pública confirmadas para usar el lanzador con doble clic, sin cambiar el .env.

- Permite indicar el ID de máquina para una sola corrida web cuando Weyland usa el contrato de sesión con ID explícito.

- Resuelve la máquina por IP pública al abrir sesión y conserva los checkpoints por ID de máquina.

- Abre la sesión de Weyland Automate con API key y registra el ID de la corrida al iniciar, conservando el checkpoint.

- Los mensajes operativos usan el logger Weyland y los fallos incluyen la traza y el contexto del log sanitizados. La plantilla deja ID_EJECUCION vacío para el worker web.

- Se incorporó el módulo de Key Vault a la estructura del proyecto. El arranque de desarrollo conserva la configuración privada y SQLite.

- Se sustituyeron las clases técnicas por funciones y errores estándar con categoría, manteniendo el contrato de Queue y checkpoints.

- Se retiraron el generador de una plantilla de ejemplo y el diagnóstico de navegador sin punto de entrada. Los fallos nuevos usan el nombre de Weyland v1.2.1.

- La validación de arranque usa la misma versión del esquema SQLite que el inicializador de la base.

- La reanudación conserva la Queue, omite el aviso inicial ya asociado a la ejecución y reutiliza el Excel y la confirmación de correo del cierre persistido. La migración conserva una fila por ID y ruta aunque un Excel se use en otra ejecución.

- Un ID cerrado detiene el arranque antes de correo, módulos o toma web. El diagnóstico añade contexto estructurado permitido y una guía de reproducción controlada.

- Los IDs de ejecuciones cerradas no reabren el negocio. Se simplificaron los registros de rutas, diagnóstico y resultados, y se retiraron las anotaciones de producción.

- Adopción de Weyland v1.2.0 para el diagnóstico local, la privacidad del correo de error y las etiquetas de log.

- Favicon de Weyland incorporado como logo del cliente y de Weyland en los correos.

### Cambiado

- La sesión JWT, el cliente HTTP y los checkpoints de Weyland Automate viven en \`integraciones/weyland.py\`.
- El bot usa el formato mensual de logging, el registro de fallos y la plantilla HTML Weyland.
- Se genera un ZIP histórico por ejecución y se documenta el perfil de desarrollo con SQLite.

- Migración transaccional de los nombres de tablas SQLite a QUEUE, DETAILS y AUX para Supermercado, con lectura de checkpoints anteriores.

- Migra estados de archivos y búsquedas. Persiste el cierre SQLite tras la confirmación de entrega y añade las hojas Queue, Details y Aux.
