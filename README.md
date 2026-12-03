# RPA de supermercados

Consulta productos y precios de los supermercados configurados.

Los Excel contienen productos y los filtros opcionales del catálogo del proyecto.

Dependencias del sistema: El motor y los selectores actuales se conservan; Chrome y las dependencias de requirements.txt.


## Adaptación al estándar Weyland v1.3.2

Referencia ESTANDAR_WEYLAND_v1.3.2.md, estado Propuesta. Este es un perfil de
desarrollo; no certifica producción ni reemplaza las validaciones del despliegue.
La matriz siguiente distingue cambios de código, compatibilidad y adopción pendiente.

### Funciones HTTP y endpoints

Todas las funciones públicas viven en config/automate.py y se pueden importar
individualmente. No se introdujeron clases de cliente ni type hints.

- get, post, put y patch reutilizan solicitar y enviar_http: timeout, Bearer,
  renovación controlada, redirecciones deshabilitadas y logging sin secretos.
- iniciar, renovar, cerrar_cliente y verificar_ipv4 manejan la conexión.
- tomar_siguiente, descargar_input, informar_etapa, entregar_resultado e
  informar_error corresponden a los endpoints.
- enviar_etapa_api, enviar_reporte_api y enviar_error_api no hacen nada si
  configuracion.AUTOMATE_EJECUCION_ID es None.

crear_cliente_api() prepara el contexto una vez; iniciar() lo autentica.
Después pueden llamarse get(endpoint, params=...) y post(endpoint, json=...).
Las funciones también aceptan cliente= para inyección en pruebas; no necesitan
que el consumidor pase una requests.Session. El adaptador anterior conserva sus
atributos mediante partial para no romper integraciones ni tests existentes.
La única sesión HTTP pertenece a esa conexión y se cierra siempre.

Ejemplo de estructura de uso, no de toma automática de trabajo:

    from config.automate import crear_cliente_api, iniciar, get, cerrar_cliente
    crear_cliente_api()
    iniciar()
    # with get(ruta_de_lectura, params=parametros) as respuesta: ...
    cerrar_cliente()

No copiar tokens ni API keys en este ejemplo ni en código del negocio.

### Contratos de cierre: diferencia comprobada

| AUTOMATE_CIERRE | Orden y confirmación |
|---|---|
| reporte | Compatibilidad con el backend actualmente presente en el repositorio: etapa 100 antes del multipart; el reporte confirma y cierra |
| etapa_100 | Referencia v1.3.2: reporte 2xx confirma recepción, después PROCESO FINALIZADO 100 confirma el cierre |

La plantilla pública deja reporte para mantener el contrato real observado.
Cambiarlo a etapa_100 requiere que el backend desplegado haya adoptado ese
contrato; AUTOMATE_VERSION_BOT es obligatorio en ese perfil.
No se cambió ningún backend ni se probó contra solicitudes reales.

En el código local del backend, registrar_reporte todavía cambia EN_PROCESO a
COMPLETADA y registrar_etapa solo acepta EN_PROCESO. Publicar 100 después del
reporte contra ese contrato daría un conflicto; no se oculta ni se reintenta.
Ambos contratos están cubiertos por respuestas y solicitudes simuladas.

En etapa_100:
1. El POST de reporte se registra antes de intentar la entrega.
2. Un recibo 2xx no se presenta como cierre.
3. Solo entonces se publica la etapa 100.
4. Un cierre incierto queda CIERRE_INCIERTO y no repite el POST.
5. Tras intentar la etapa final no hay otro POST de cierre de sesión.
6. La reserva de la Queue nueva no se conserva en id_automate; la memoria de
   la corrida controla los envíos. Las columnas antiguas no se eliminan.

### Configuración pública

Mantener el .env privado fuera de Git. Esta adaptación no lo modificó.
Las instalaciones anteriores conservan sus aliases explícitos para no apuntar
a bases vacías ni perder checkpoints.

| Variable | Uso |
|---|---|
| ENTORNO | DEV para este perfil; producción no habilitada |
| MOTOR_BD | sqlite en este perfil |
| AUTOMATE | SI o NO; vacía es error; sin integración declarada se trabaja localmente |
| BACKEND_ACTIVO | Compatibilidad explícita de instalaciones anteriores |
| AUTOMATE_URL | URL base del API, sin credenciales |
| AUTOMATE_VERSION_BOT | Versión enviada junto al hostname en la sesión |
| AUTOMATE_TIMEOUT_SEGUNDOS | Timeout positivo |
| SECRET_AUTOMATE_API_KEY | DEV: valor: seguido de la key; no se resuelve con AUTOMATE=NO |
| AUTOMATE_CIERRE | reporte para backend actual; etapa_100 para contrato v1.3.2 |
| BACKEND_PROCESO_CODIGO | Código exacto del proceso registrado en el portal |
| AUTOMATE_EXTENSIONES_INPUT | Filtro de extensiones, normalizado |
| RUTA_INPUT_EXTERNA | Buzón absoluto fuera del repositorio |
| DB_SQLITE | Basename .db en la raíz para una instalación nueva |
| DB_PATH | Compatibilidad de la base instalada; no cambiar al reanudar |
| ID_EJECUCION | Vacío: nueva; existente: reanudación o reproceso según Monitor |

La identidad web se verifica por IPv4 pública y hostname real en nombre_equipo.
CREDENCIALES_VM, si existe en una instalación anterior, nombra credenciales:
no selecciona la máquina ni sustituye su verificación por IP/hostname.
API key autentica /bot/sesion; las llamadas posteriores usan el token BOT.

USA_INPUTS declara que se admiten archivos. INPUTS_OBLIGATORIOS distingue si
una solicitud puede trabajar sin ellos. No introducir datos funcionales
ni selecciones de reproceso en el .env técnico.

### Reanudación, reproceso y SQLite

Una reanudación explícita con ID_EJECUCION conserva ID, snapshots y Details.
Trabaja localmente: no inicia sesión, no reserva, no descarga y no sube nada
a una reserva anterior, aunque una columna legacy tenga id_automate.
El cierre web anterior se revisa por separado; no se borra su journal.

Las unidades de varios Excel se recuperan en el orden de su manifiesto.
Si una unidad aún no tenía Queue por el corte, se crea con el mismo ID del
lote y su input ya verificado, sin tomar otra solicitud.
Un POST incierto del contrato anterior conserva su evidencia para conciliación.

Un reproceso crea otro ID con id_origen y modo_reproceso. Nunca reinicia ni
borra resultados del origen. El modo admite TODO, listas de Details y las
combinaciones reconocidas por el estándar; los IDs se validan antes de reservar.
Una selección ambigua entre bases aisladas se rechaza y requiere TODO.

La ampliación de columnas y CHECK de estados es aditiva y transaccional,
preserva IDs, índices y relaciones y comprueba foreign_key_check. Solo se
ejecutó en bases temporales durante esta tarea; no se abrieron ni migraron
las bases operativas para validar cambios.

El cierre clasifica pendientes, problemas y resueltos. Un EN_PROCESO restante
en las funciones de cierre actualizadas lanza error crítico. YA_PROCESADO
no cuenta como fallo. El SQL del negocio, del outbox y de integridad está
centralizado en config/base_datos.py.

### Logging

Consola y archivo mensual comparten fecha, nivel, proceso, ID, módulo,
solicitud, ejecución web y activación. Después de configurar se imprime el ID
disponible; antes de conocerlo se indica SIN_ID.

Las etapas distinguen reserva, inputs, negocio, preparación y entrega.
El avance 100 por sí solo no se utiliza como recibo del reporte en el contrato
legacy. En etapa_100, ENTREGA Y CIERRE CONFIRMADOS EN WEYLAND aparece únicamente
tras el recibo del reporte y la etapa final aceptada. Un error incierto conserva
el checkpoint sin afirmar éxito. No se registran cuerpos, tokens ni cabeceras.

### Matriz cualitativa de cumplimiento y adopción

| Regla | Evaluación del perfil |
|---|---|
| GET/POST genéricos y endpoints independientes | Implementado y probado |
| Sin clases de cliente ni type hints | Implementado; FiltroContexto de logging es la excepción existente |
| SQL en base_datos.py | Implementado, incluido outbox e integridad |
| ID YYYYMMDD_HHMMSS, preservación de IDs anteriores | Implementado |
| Reanudación explícita sin Automate | Implementado y probado con varios Excel |
| Reproceso con ID nuevo y origen conservado | Implementado y probado |
| Modos compuestos y rechazo de selecciones inválidas | Implementado; política funcional por proyecto abajo |
| Cierre por etapa 100 | Implementado y probado en simulación; pendiente del contrato del backend desplegado |
| No repetir reporte/cierre incierto | Implementado y probado |
| Key Vault productivo | No aplica al perfil DEV; no activado |
| Azure SQL propio | Objetivo futuro del estándar; no activado |
| Monitor mediante SP SQL | Fuera del perfil de testing acordado; pendiente de adopción si se exige el estándar íntegro |
| Panel pywebview | No aplica: opcional y no incluido |
| Prueba visual de selectores y despliegue en VM | Pendiente; no se cambiaron selectores |
| Git, publicación y configuración de tareas | Fuera de esta adaptación local; no se modificaron remotos ni tareas |
| Perfil canónico y compatibilidad de configuración | Implementado: plantilla canónica, validación previa y aliases anteriores solo en la frontera de lectura; se rechazan contradicciones |
| Importación pura de configuración en los tres bots | Implementado y probado: importar no carga .env, no lee entorno ni resuelve secretos |
| Queue por ejecución, Details por registro y rutas portables | Implementado para corridas nuevas; adopción transaccional del esquema y lector compatible con las unidades antiguas |
| Queue persistida antes de publicar ID, etapa o estado | Implementado: conserva el ID confirmado por Weyland y no repite su registro |
| Reproceso con input nuevo en lectores legacy | Revisión funcional separada: se conserva su política; esta corrección no amplía los modos de reproceso admitidos |

No corresponde afirmar cumplimiento integral o certificación productiva mientras
estas adopciones aplicables sigan pendientes. El estándar está en Propuesta:
esta matriz identifica lo implementado y las brechas sin ocultarlas como No aplica.


### Configuración y esquema: adopción local del 2026-12-02

- La carga parte del arranque explícito. Los módulos consumen los ajustes
  dinámicos a través de configuración; los valores predeterminados de funciones
  se resuelven al llamarlas. Importar configuración no lee archivos ni secretos.
- Las plantillas nuevas usan DB_SQLITE como nombre .db en la raíz y SECRET_*
  para las credenciales de desarrollo. No contienen aliases de autenticación
  ni rutas de sesión que ya tienen un valor fijo en la integración.
- Una instalación anterior que solo tenga DB_PATH conserva esa base.
  Si DB_SQLITE y DB_PATH apuntan a bases distintas, se detiene antes de abrirlas:
  nunca se cambia silenciosamente a una base vacía. El lector de aliases
  permanece para poder ejecutar instalaciones anteriores sin editar sus .env.
- RUTA_BASE se calcula desde el proyecto. Un valor anterior que apunte a otra
  raíz se rechaza; las carpetas externas se declaran por separado.
  También se rechazan booleanos ambiguos, reintentos fuera de 1..20, tiempos
  no finitos y contratos de cierre desconocidos.
- La Queue y la solicitud se persisten tras verificar la asignación y antes
  de publicar el ID, la primera etapa o el primer estado. Se mantiene el ID
  que ya confirmó Weyland: no se registra otra vez.
- ACME y Reportes Mensuales usan la base configurada para solicitudes nuevas.
  Varios Excel con encabezados compatibles se unen en un input derivado;
  los originales quedan intactos, con un manifiesto y SHA-256. Encabezados
  incompatibles detienen el negocio. La Queue y los Details del lote no se
  reparten entre nuevas bases entrada_000001/entrada_000002.
- Las bases aisladas de checkpoints anteriores siguen siendo legibles.
  Se reanudan en su ubicación original: no se trasladan, borran ni se
  reinterpretan sus POST inciertos. Las corridas nuevas tienen un manifiesto
  unidad_canonica.json; los journals anteriores no se reescriben para añadirlo.
- Las rutas internas nuevas se guardan relativas al proyecto; el lector
  las resuelve desde la raíz del código, independientemente del directorio actual.
  Las rutas absolutas anteriores se siguen leyendo.
- Queue y Details incorporan los campos mínimos de trazabilidad; las fechas
  se mantienen al insertar/cambiar estados y el reporte queda asociado a Queue.
  Las relaciones se comprueban con foreign_key_check y la adopción es repetible.

Supermercado: QUEUE_SUPERMERCADOS tiene una fila por ID;
AUX_SUPERMERCADOS_INPUTS conserva las filas/IDs de los archivos anteriores.
DETAILS_SUPERMERCADOS añade id_ejecucion con FK a la Queue, además del vínculo
al input. Los cambios de los inputs actualizan el estado agregado de su Queue
en la misma transacción. Los contadores del reporte se filtran por el ID actual,
aunque la base contenga historia de otras solicitudes. Un input antiguo sin
ID se conserva bajo LEGACY_<id_archivo>; nunca se mezcla con otro sin ID.

No se ejecutó esta adopción sobre ninguna base operativa durante la validación.
El código la aplica al inicializar la base seleccionada en una corrida futura;
las pruebas ejercitan ese mismo camino en bases temporales, incluyendo datos
del esquema anterior. El diagnóstico de lectura anterior a esa inicialización
no modifica el archivo SQLite.

AUTOMATE_CIERRE=reporte continúa siendo el perfil compatible: etapa 100 antes
del multipart, y el POST aceptado del reporte confirma el cierre. No se cambió
el contrato del backend ni se activó Azure.

Se validaron la importación sin .env, rechazos de configuración, conservación
de IDs/FKs/resultados al adoptar esquemas anteriores, varios Excel en una Queue,
rutas portables, reanudaciones existentes y los tres ejecutar.bat con una Queue
simulada y una sola subida. La red externa estuvo bloqueada.

### Validación reproducible

Las pruebas usan copias temporales, un .env de fixture y bloqueo de red externa:

    .venv\Scripts\python.exe -m unittest discover -s pruebas -v
    .venv\Scripts\python.exe -m compileall -q .
    .venv\Scripts\python.exe -m pip check

El main rechaza parámetros con salida 2; ejecutar.bat se inicia sin argumentos.
Se probaron los tres .bat con solicitudes simuladas: una reserva, un ID, un ZIP
con resultado determinista, reporte antes de 100 y cierre confirmado. No se
tomaron solicitudes reales ni se alteraron .env, backend o checkpoints operativos.


### Política funcional del esquema legacy

Este perfil no declara todavía una clave de comparación entre registros de
ejecuciones distintas. Por la regla de §7, SOLO_CAMBIOS (también con IDs)
se rechaza antes de reservar: usar TODO o una lista válida de Details.
TODO vuelve a realizar las consultas de lectura; una lista conserva sin trabajo
los Details no seleccionados mediante YA_PROCESADO. No hay escrituras de
negocio en el sitio consultado. La comparación completa por claves/hash
requiere definir la política funcional y unificar el modelo legacy antes
de habilitar SOLO_CAMBIOS; no se inventa esa semántica en el bot.


## Referencia funcional de la instalación anterior

Las instrucciones de la adaptación v1.3.2 anteriores prevalecen sobre las
referencias de reanudación, modo por defecto y cierre de versiones previas.


## ¿Qué hace este proceso?

Consulta productos, genera un reporte Excel y se conecta a Weyland Automate mediante JWT. Se ejecuta con doble clic en ejecutar.bat.

## Arquitectura

El código se organiza por responsabilidad:

```text
main.py                       Orquestación, módulos, reintentos y comandos
config/
  configuracion.py            .env, settings, flags, logs, ID y validaciones
  base_datos.py               SQLite, esquema y consultas
  correo.py                   SMTP y cola persistente de notificaciones
  formato_excel.py            Estilos del reporte
  archivos.py                 Constantes, rutas, huellas y persistencia atómica
  fallos.py                   Diagnóstico de errores por ejecución
  monitor.py                  Parámetros de la solicitud web
integraciones/
  weyland.py                  Sesión JWT, cliente HTTP, estados, checkpoints y entrega
  supermercados.py           Entradas, catálogo, Chrome y búsqueda de productos
  reportes.py                 Excel de salida y resumen del proceso
input/
procesados/
reportes/
temporales/
logs/
recursos/                     Puente de Chrome, imágenes y templates
```

`config/` no importa módulos de negocio. `main.py` conecta los servicios con la automatización y los reportes. No se incluyen módulos vacíos de Monitor ni Key Vault porque este bot no los utiliza. El catálogo, los selectores, la lectura de entradas, el controlador de Chrome y su puente CDP están integrados en `integraciones/supermercados.py`.

## Instalación

Requiere Python 3.11 o posterior, Node.js 22 o posterior y Google Chrome. Desde la raíz:

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
copy .env.example .env
```

Completar el `.env` privado. Los valores del entorno prevalecen sobre el archivo. Las rutas configurables, los límites y las credenciales mantienen sus nombres existentes.

## Flujo y módulos

1. `main.py` inicia el contexto y llama a `configuracion_inicial()`: logging mensual, ID y SQLite. Valida configuración, integridad, Node.js y Chrome antes de procesar.
2. En modo web, autentica, recupera una ejecución incompleta o toma una solicitud EN_COLA mediante `siguiente`. Verifica máquina y código de proceso y descarga el input si existe.
3. Módulo 1: correo inicial, si está habilitado. `main.py` aplica `MAX_REINTENTOS_CORREO`; si no se confirma, no inicia el negocio. En modo web se informa ERROR al backend. La cola conserva el aviso para recuperación.
4. Módulo 2: valida y carga las entradas; ejecuta las consultas. El loop de reintentos está en `main.py` y se aplica por tarea mediante `MAX_REINTENTOS`. No repite consultas ya guardadas correctamente.
5. Módulo 3: genera el reporte. El orquestador incluye el punto donde agregar otras etapas.
6. En modo web, entrega el reporte y su estado final juntos. Después notifica resultados o fallas, respetando la bandera web de correo.
7. Registra FIN. El navegador se cierra en `finally`, incluso si falla su apertura o una búsqueda.

Los POST de toma, estado y entrega no se reintentan con el loop del negocio. Una respuesta incierta se concilia con el backend para evitar duplicados. Si el trabajo ya terminó, un fallo de correo final no vuelve a ejecutar el negocio ni cambia un cierre web confirmado.

## Configuración principal

| Variables | Uso |
|---|---|
| `ID_EJECUCION`, `NOMBRE_PROCESO`, `NOMBRE_PROCESO_TEXTO` | Identificación y logs. Si Weyland devuelve el ID en la asignación, se usa ese valor. Si viene vacío, el bot genera y registra uno. |
| `BACKEND_ACTIVO` | `true`: solicita trabajo al backend con JWT; `false`: procesa solo los Excel locales de `CARPETA_INPUTS`. |
| `CARPETA_INPUTS` | Carpeta local de entrada; `input` por defecto, admite ruta absoluta o relativa a `RUTA_BASE`. |
| `MODULO_AUTOMATIZACION_SUPERMERCADOS` | Activa la automatización. Se admite `MODULO_SCRAPING` como alias anterior. |
| `MODULO_CORREO`, `MODULO_CORREO_INICIAL` | Activan notificaciones. |
| `MAX_REINTENTOS`, `MAX_REINTENTOS_CORREO` | Intentos máximos por consulta y correo inicial. |
| `RETENCION_LOGS_MESES` | Retención de los logs mensuales. |
| `DB_PATH` | Ruta SQLite; el modo web utiliza una base aislada por ejecución. |
| `MAX_ARCHIVO`, `MAX_EXPANDIDO`, `MAX_FILAS`, `MAX_COLUMNAS` | Límites de seguridad de la entrada. |
| `MAX_ADJUNTOS_BYTES` | Límite de adjuntos de correo. |

## Conexión al backend

```dotenv
BACKEND_AUTH_MODE=weyland
BACKEND_BOT_AUTH_MODE=jwt
BACKEND_CONTRATO=cola_actual
BACKEND_API_URL=https://automate.example.com/api
BACKEND_BOT_LOGIN_RUTA=/bot/sesion
BACKEND_BOT_REFRESH_RUTA=/bot/sesion/renovar
BACKEND_BOT_CERRAR_RUTA=/bot/sesion/cerrar
BACKEND_PROCESO_CODIGO=SUPERMERCADOS
BACKEND_TRABAJOS_DIR=temporales/weyland
BACKEND_REUTILIZAR_ULTIMA=false
BACKEND_REFRESH_ACTIVO=true
BACKEND_REFRESH_MARGEN_SEGUNDOS=60
```

El ID y código del ejemplo deben corresponder a registros reales. Para producción, usar HTTPS, `ENTORNO=PRODUCCION` y un directorio operativo fuera del repositorio. HTTP se admite solo en loopback con `BACKEND_PERMITIR_HTTP_LOCAL=true`.

Define una API key activa en `BACKEND_API_KEY` mediante el entorno privado del bot y conserva `BACKEND_BOT_AUTH_MODE=jwt`. `POST /api/bot/sesion` recibe `api_key` y el ID de la máquina confirmado en el perfil. El bot usa los tokens JWT devueltos para las peticiones siguientes.

La toma de la solicitud conserva su ID numérico y su checkpoint. Tras la toma y antes de preparar las entradas o publicar `EN_EJECUCION` o `EN_REPROCESO`, el bot envía `{"id_ejecucion":"20261119_093507"}` a `POST /api/bot/ejecuciones/{id}/id-ejecucion`. El valor se genera con la hora local del equipo en formato `YYYYMMDD_HHMMSS`. El checkpoint guarda el ID antes de intentar tomar trabajo. Los diagnósticos de fallos posteriores registran ese valor. Al reanudar se conserva el ID previo, incluidos los del formato anterior. Verifica ese ID en Weyland Automate antes de conciliar el checkpoint.

El contrato actual toma una solicitud por invocación. Un HTTP 204 termina sin trabajo. No se reutiliza la última solicitud ni se inventan IDs. Se admiten `input: null` y productos JSON en parámetros cuando corresponda.

## Entradas y reportes

El modo local lee todos los `.xlsx` y `.xlsm` de `input/`, sin exigir un nombre. Columna obligatoria: `producto`. Opcionales: `supermercado`, `marca`, `precio_minimo`, `precio_maximo`.

Se validan los bytes OOXML, expansión, filas, columnas y textos; no se admiten fórmulas ni contenido activo. En modo web se procesan únicamente los datos de la solicitud asignada.

El Excel incluye productos encontrados y consultas sin resultado, con una columna `error`. Los resultados correctos la dejan vacía. La entrega web es `resultado_DDMMYYYY-HHMMSS.zip` y contiene solo `datos/reportes/resultados.xlsx`; no incluye el JSON de ejecución, inputs, logs ni bases de datos.

Los estados son PENDIENTE, EN_EJECUCION, EN_REPROCESO y los cierres FINALIZADO, FINALIZADO_CON_OBSERVACIONES, CANCELADO, INTERRUMPIDO o ERROR. Se envía el código del estado. El reporte y el cierre exitoso se entregan juntos.

## Ejecución

Inicia el bot con doble clic en ejecutar.bat. El lanzador no admite argumentos.
El modo Weyland o local se determina con la configuración existente AUTOMATE.
El proceso hijo de una solicitud web recibe su contexto mediante variables internas.

## Correo y recuperación

SMTP se configura con `SMTP_SERVER`, `SMTP_PORT`, las credenciales estandarizadas `WEYLAND_SMTP_MVTESTING_USER` / `WEYLAND_SMTP_MVTESTING_PWD` y las listas de distribución. Inicio y resultados van a ambas listas; fallas a `LISTA_DISTRIBUCION_ERROR`. Se eliminan destinatarios repetidos.

La web puede deshabilitar avisos mediante `configuracion.notificar_correo=false`. La entrega web es independiente del correo. Los envíos se conservan por destinatario y no se reenvían si ya están aceptados por SMTP. Una entrega incierta requiere revisión con el proveedor:

El diagnóstico y la conciliación se consultan mediante las funciones internas de Python o directamente en SQLite.

Conservar checkpoints y evidencia de `BACKEND_TRABAJOS_DIR`: una toma o entrega sin confirmación requiere conciliación manual desde la web en modo JWT BOT; un callback interrumpido no se repite automáticamente. El backend local no permite usar el JWT BOT en `/api/ejecuciones`, sus detalles, archivos ni catálogo: son endpoints del frontend. El bot bloquea esas consultas sin intentar un login web alternativo y no reenvía automáticamente operaciones inciertas. Los checkpoints existentes conservan el mismo formato y las mismas rutas. Un rechazo 401/403 en la toma se registra como TOMA_RECHAZADA; un timeout permanece TOMA_INCIERTA.

Para agregar un módulo: declarar su flag y settings en `config/configuracion.py` y `.env`, agregar sus consultas a `base_datos.py`, implementar el negocio en `integraciones/` y llamarlo desde `main.py` con `ejecutar_modulo()`. No colocar lógica de negocio en los servicios HTTP.

## Dirección del navegador

Configurar `RPA_CHROME_URL=http://127.0.0.1:9222` en `.env`. Esta dirección corresponde al servicio local de Chrome, no al backend. Se utiliza tanto para consultar Chrome como para iniciar su puerto de automatización. Solo admite HTTP en loopback, con puerto y sin credenciales, rutas ni parámetros. Si no se define, se conserva el puerto de `RPA_CHROME_PUERTO` (9222 por defecto); cuando se define, prevalece el puerto de la URL.

## Configuración operativa en .env

La API key de Automate y las credenciales SMTP se mantienen en el entorno privado. No se incorporan contraseñas ni tokens al código, al catálogo ni a la plantilla. Los tokens JWT siguen siendo temporales y permanecen en memoria.

Las URLs de tiendas se configuran mediante `SUPERMERCADO_LIDER_URL`, `SUPERMERCADO_TOTTUS_URL` y `SUPERMERCADO_UNIMARC_URL`. Lider conserva el marcador literal `{termino}` para construir cada búsqueda. Las esperas de cada tienda usan `SUPERMERCADO_<TIENDA>_ESPERA` y, cuando corresponde, `SUPERMERCADO_<TIENDA>_ESPERA_RESULTADOS`. El catálogo JSON contiene sus nombres de variable y los selectores DOM.

| Grupo | Variables |
|---|---|
| Consultas | `MAX_PRODUCTOS_POR_BUSQUEDA`, `RPA_TIMEOUT`, `RPA_ESPERA_MAX`, `RPA_DOM_REINTENTOS`, `RPA_RESULTADOS_INTERVALO`, `RPA_ESCRITURA_PAUSA` |
| Navegador | `RPA_CHROME_URL`, `RPA_HTTP_TIMEOUT`, `RPA_CIERRE_TIMEOUT`, `RPA_SONDEO_INTERVALO`, `RPA_JS_REINTENTOS`, `RPA_JS_PAUSA`, `RPA_CAPTURA_PAUSA` |
| Archivos y reintentos | `ARCHIVO_REINTENTOS`, `ARCHIVO_REINTENTO_PAUSA`, `REINTENTOS_PAUSA`, `REINTENTOS_PAUSA_MAX` |
| Correo y BD | `SMTP_TIMEOUT`, `DB_TIMEOUT`, `CORREO_DB_TIMEOUT` |
| Límites | `BACKEND_MAX_BYTES`, `BACKEND_MAX_PAGINAS`, `MAX_EXCEL_ENTRADAS_ZIP` y los límites Excel existentes |
| Dependencias | `DEPENDENCIAS_TIMEOUT`; `CHROME_PATH` opcional para reemplazar la detección automática |

Los tiempos se expresan en segundos; los tamaños, en bytes. Se rechazan números negativos, cero, NaN e infinito en los ajustes que requieren valores positivos. Las URLs de supermercados requieren HTTPS sin credenciales. El entorno del sistema prevalece sobre `.env`; reiniciar el bot después de cambiar valores.

El puente CDP es una constante dentro de `integraciones/supermercados.py` y Node.js lo ejecuta en memoria con `-e`; no necesita un archivo `.cjs` externo ni una ruta en `.env`. `config/configuracion.py` centraliza los valores y conserva valores predeterminados compatibles para los ajustes opcionales. Los códigos HTTP, nombres de endpoints y espacios de nombres XML son detalles del contrato y permanecen en el código.

## Activar o desactivar la conexión al backend

```dotenv
BACKEND_ACTIVO=true
CARPETA_INPUTS=input
```

Con `true`, `python main.py` autentica por JWT y toma una solicitud del backend: descarga su input si existe o utiliza sus parámetros JSON. Después publica los estados y entrega el reporte. Si la web no responde o no hay solicitudes, no utiliza automáticamente archivos locales.

Con `false`, el mismo comando lee todos los Excel compatibles de `CARPETA_INPUTS`, sin exigir un nombre. No inicia sesión, consulta, descarga ni sube resultados al backend. Limita las tareas y el reporte a esos archivos; conserva el historial en SQLite sin incorporar trabajo de archivos que ya no están en la carpeta. Si no hay Excel, falla la validación de entrada. Las validaciones y el correo siguen respetando su configuración independiente.

El modo se selecciona en la configuración. Las funciones de procesamiento y diagnóstico
siguen disponibles para el coordinador interno. La terminal solo admite el arranque sin argumentos.

## Automatización unificada

`integraciones/supermercados.py` reúne el catálogo `CATALOGO_SUPERMERCADOS`, el puente `PUENTE_CHROME_JS`, la clase `ChromeRobot`, la lectura segura de Excel/JSON y las búsquedas. Cada función y método incluye su descripción mediante una docstring `"""..."""` como primera instrucción. Las URLs, esperas y límites se siguen leyendo de `.env`.

`main.py` llama a `supermercados.validar_catalogo()`, las funciones de carga y `procesar_cola_a_resultados()`. `integraciones/reportes.py` reutiliza las funciones de formato literal y clasificación de incidencias del mismo módulo. El módulo de configuración valida los servicios técnicos y no importa la automatización.

## Varios archivos de entrada en una solicitud

El bot anuncia `soporta_multiples_inputs: true` en `POST /api/bot/ejecuciones/siguiente`. Lee la lista `inputs`, valida cada `archivo_id`, nombre y ruta y descarga cada archivo mediante `GET /api/bot/ejecuciones/{id}/input` con el parámetro `archivo_id`. No envía el JWT a URLs firmadas externas.

Cada descarga tiene un nombre local independiente, aunque dos adjuntos tengan el mismo nombre original. Se conserva su tamaño y SHA-256 en el checkpoint; las descargas completas se verifican antes de volver a utilizarlas. Un lote incompleto o alterado no se entrega al negocio. Los checkpoints anteriores con un solo `input` siguen siendo admitidos.

Los archivos se procesan secuencialmente: se carga un Excel, se completan sus consultas y después se continúa con el siguiente. Los reintentos quedan limitados a las tareas del archivo actual. Al finalizar se genera un único `resultados.xlsx` con los productos y las incidencias de todos los archivos. Se sube una sola entrega con un solo estado final y un resumen consolidado; los correos de la solicitud tampoco se multiplican por archivo.

`BACKEND_MAX_INPUTS` limita la cantidad de adjuntos y `BACKEND_MAX_INPUTS_BYTES` su tamaño total descargado en bytes. Se mantienen los límites individuales `MAX_ARCHIVO`, `MAX_EXPANDIDO`, `MAX_FILAS` y `MAX_COLUMNAS`. Una comunicación o escritura incierta conserva la evidencia y mantiene las reglas de revisión del coordinador.

## Funciones y sesiones de ejecución

Las validaciones, lectores, búsquedas y reportes siguen siendo funciones. Los objetos con estado tienen un ciclo de vida propio: `autenticacion.py` administra los tokens mediante funciones y una sesión HTTP explícita, `SesionAutomatizacion` administra el navegador y las capturas, y `BaseDatosEjecucion` selecciona la base SQLite de la ejecución.

`main()` delimita la base de datos y el ID local mediante `ambito_base_datos()` y `ambito_identificacion()`. `ejecutar_local()` y `diagnosticar()` delimitan el navegador con `sesion_automatizacion()`. Los recursos se cierran y los contextos anteriores se restauran también cuando ocurre una excepción. La creación del controlador de Chrome es diferida: importar un módulo no crea una sesión de navegador.

Los `ContextVar` definidos en los módulos son claves estables de contexto; las instancias operativas y sus valores pertenecen a cada ejecución. No hay un navegador, lista de capturas, ruta SQLite o ID local mutable compartido como variable global. Para invocar directamente funciones de automatización desde otro programa, usar `with sesion_automatizacion():`; para operar con otra SQLite, usar `with ambito_base_datos(ruta):`.

## Error de integración unificado

La conexión usa una sola excepción, `ErrorWeyland`, con `tipo` (`HTTP`, `RED`, `CONTRATO`, `ASIGNACION_INCOMPATIBLE` o `SIN_PENDIENTES`), `status_code` y `ejecucion_id` cuando corresponden. El coordinador distingue las categorías para conservar checkpoints y evitar operaciones duplicadas. HTTP 204 sin trabajo sigue siendo una finalización normal.

La autenticación del frontend y la compatibilidad con API key fueron retiradas del cliente; se mantienen login, refresh y cierre JWT sobre `/api/bot/*`.

## Operación en desarrollo

El perfil de Supermercado usa SQLite. Python 3.14.7 es la versión comprobada para esta actualización. Los parámetros web vienen de Weyland Automate. `RUTA_LOGS` controla el log mensual y `RUTA_HISTORICO` indica dónde guardar los respaldos ZIP. Los fallos se registran localmente como `fallos/FALLO_<ID>_<AAAAMMDD_HHMMSS_mmm>.md`. La plantilla incrusta el favicon de Weyland como logo del cliente y de Weyland. El estado final de éxito del detalle es `LEIDO`.

## Pruebas y validación

Desde el entorno virtual, ejecuta `python -m unittest discover -s pruebas -v`, `python -m compileall -q .`, la comprobación de rechazo de argumentos (salida 2) y `python -m pip check`. En la VM de pruebas, valida el flujo visual con una cuenta de prueba y entradas controladas.

La migración SQLite renombra las tablas de archivos, tareas y resultados a QUEUE_SUPERMERCADOS, DETAILS_SUPERMERCADOS y AUX_SUPERMERCADOS_RESULTADOS. Conserva los registros y convierte los estados al esquema Weyland. La Queue pasa por `PENDIENTE`, `EN_EJECUCION`, `PROCESADO`, `FINALIZADO` o `ERROR`. Los Details registran `PENDIENTE`, `LEIDO` o `ERROR`. La confirmación de entrega cierra la Queue. Si queda correo pendiente, usa `correos-estado`, `correos-reintentar` o `correos-resolver`.

## Estándar Weyland v1.2.0

El perfil validado localmente usa SQLite. Los parámetros de trabajo vienen de Weyland Automate durante esta etapa. La integración con Weyland Monitor mediante sus procedimientos en Azure SQL y la adopción de Key Vault quedan fuera del perfil acordado. La prueba visual con cuenta de prueba y la verificación del despliegue siguen pendientes.

Los archivos de fallo guardan un diagnóstico mínimo local. El correo de error identifica la ejecución sin adjuntar el log mensual.

Si `ID_EJECUCION` apunta a una ejecución con estado `FINALIZADO` o `ERROR`, el bot registra el ID y el estado y termina con código 0 antes del correo inicial, los módulos y la toma de solicitudes. Los reintentos de una ejecución abierta usan su misma Queue. Un reproceso deliberado comienza con un ID nuevo. Deja ID_EJECUCION vacío después de reanudar y antes de volver a usar el arranque programado.

Las plantillas de configuración dejan los módulos desactivados. Para una prueba controlada, habilita MODULO_AUTOMATIZACION_SUPERMERCADOS en el entorno de pruebas.

Al reanudar una ejecución abierta, se conserva su Queue y se omite el aviso inicial. Si el reporte ya existe, el cierre reutiliza el Excel y la confirmación de correo registrados para ese ID.

El arranque web obtiene la IPv4 pública y la envía en `direccion_ip` a Weyland. Si la IP identifica una sola VM, la sesión confirma su máquina y el bot consulta su cola. El arranque por IPv4 ignora el perfil local. El bot valida la IP y el proceso de la asignación antes de ejecutar.

Si una corrida interrumpida quedó sin resultado y Weyland confirma por GET que está fuera de `EN_PROCESO`, el bot registra `CIERRE_EXTERNO` y continúa hacia la cola. La función interna verificar_conexion_api comprueba la sesión sin tomar solicitudes.


### Ejecutar con doble clic


El worker solo procesa asignaciones cuyo ID de máquina e IPv4 pública coinciden. Si detecta una discrepancia, registra `MAQUINA_NO_ASIGNADA` en el diagnóstico local sin publicar las IPv4. Si Weyland devuelve una cola vacía, el bot indica que no hay solicitudes para esta máquina. En ese caso, la asignación de una solicitud a otra máquina se revisa en el portal.

El worker comprueba la IPv4 pública antes de tomar trabajo y compara la respuesta de Weyland con esa misma IPv4. La prueba de salida usa ipify por HTTPS sin credenciales; si no se puede verificar la red, no se toma ninguna solicitud.

## Avance y fallos en Weyland

La sesión envía la IPv4 pública y el hostname del equipo como `nombre_equipo`. Conserva los tokens en memoria y calcula una sola hora de renovación. Un bloqueo simple por conexión serializa el acceso a la sesión HTTP. El archivo `worker.lock` mantiene la exclusión entre procesos para cada checkpoint.

El bot informa cuatro hitos con `POST /api/bot/ejecuciones/{id}/etapa`. Weyland muestra **Cargando entradas**, **Consultando precios**, **Generando Excel** y **Entregando reporte**. El coordinador recibe los hitos del subproceso mientras trabaja. Si Weyland no confirma un hito, el bot registra un aviso local y continúa. Los fallos confirmados se cierran con `/error` y un mensaje sanitizado. Si el cierre pierde su confirmación, el checkpoint se conserva para conciliarlo antes de otra escritura.

El ZIP del reporte de Supermercado contiene un único Excel en la raíz, con el nombre `resultados_YYYYMMDD_HHMMSS.xlsx`. La fecha y hora se toman del ID de la corrida.

## Escenarios de prueba desde el portal

Para ejercer el contrato sin automatizar el navegador, usa una cola de desarrollo con una solicitud de este proceso. Con el módulo web habilitado, ejecuta en PowerShell desde el proyecto:

~~~powershell
$env:WEYLAND_PRUEBAS = 'true'
$env:BACKEND_ACTIVO = 'true'
.\ejecutar.bat
Remove-Item Env:WEYLAND_PRUEBAS
Remove-Item Env:BACKEND_ACTIVO
~~~

En el proceso de desarrollo, permite un adjunto CSV y agrega el parámetro de texto `escenario_prueba`. Adjunta exactamente un CSV UTF-8 con encabezado `importe` y valores enteros en filas separadas. Por ejemplo, los importes `4` y `6` producen el resultado `filas,total` con valores `2,10`.

| Parámetro de texto `escenario_prueba` en Weyland | Resultado esperado |
|---|---|
| `exito` | Dos hitos y una entrega con `resultado_prueba.csv`. |
| `error` | Un hito y un cierre por `/error`, sin reporte. |
| `lento` | Espera 30 segundos en **Procesando solicitud**. Si cancelas en el portal, el checkpoint queda en `CIERRE_EXTERNO` y no se envía reporte. Si continúa abierta, entrega el CSV. |

El modo de prueba solo funciona con `ENTORNO=DESARROLLO`. Conserva la cola y los bloqueos habituales, y desactiva los correos del worker y la contingencia local. Mantén el modo activo al reanudar un checkpoint de prueba.

Si compartes la máquina con otros procesos, deja elegible solo la solicitud de este bot antes de abrir el `.bat`. En la copia local del backend, `/siguiente` reserva por máquina y el bot comprueba el código de proceso al recibir la asignación. Para probar un reproceso, créalo en el portal desde una solicitud cerrada y verifica el reporte de la nueva solicitud y que el historial original siga disponible. Weyland puede devolver el ID heredado del original.

Para comparar corridas, anota la solicitud, el `ID_EJECUCION`, el estado final y cuántos reportes aparecen en el portal. Si se corta la respuesta de la subida, compara el reporte del portal con el checkpoint `ENTREGA_INCIERTA` antes de autorizar otra corrida. Para verificar concurrencia, abre una segunda copia del bot que use el mismo directorio de checkpoints y la misma máquina mientras el primer worker esté ocupado. El segundo no debe emitir otro POST de toma.


## Operación con Weyland v1.2.6

Configura `AUTOMATE=SI` para el worker web o `AUTOMATE=NO` para el modo local.
Las instalaciones anteriores pueden seguir usando `BACKEND_ACTIVO` si `AUTOMATE` está ausente.
El perfil local admite `ENTORNO=DEV` y mantiene compatibilidad con `DESARROLLO`.
Un ID nuevo tiene formato `YYYYMMDD_HHMMSS`. Una reanudación conserva el ID persistido.

Si Weyland falla antes de obtener los inputs, el worker termina con un diagnóstico local.
Un HTTP 404 es un error de contrato. El bot conserva el checkpoint si la toma quedó incierta.
Si el worker detecta una caída al informar el avance con los inputs ya disponibles, termina
el trabajo en local e indica qué ejecución debe cerrar el operador en Weyland. Si se pierde
la confirmación del reporte, se conserva la entrega incierta para revisar antes de reenviar.

| Paso | Etapa | Avance |
| --- | --- | --- |
| 1 | INICIANDO EJECUCIÓN | 5 % |
| 2 | Cargando entradas | 25 % |
| 3 | Consultando precios | 45 % |
| 4 | Generando Excel | 75 % |
| 5 | Entregando reporte | 90 % |
| 6 | PROCESO FINALIZADO | 100 % |

El hito del 100 % se publica antes de enviar el reporte. La API local solo permite registrar etapas mientras la solicitud sigue abierta y el reporte confirma el cierre.

### Entradas locales y estados de Queue

Deja los Excel locales en `input/NO_AUTOMATE/`. Si configuraste otra carpeta raíz
de entradas, usa su subcarpeta `NO_AUTOMATE/`. Una ejecución mueve cada Excel
aceptado a `input/<id_ejecucion>/` bajo esa misma raíz. La reanudación usa la ruta
de su Queue y conserva los archivos ya asociados al ID.

La Queue distingue `PENDIENTE`, `EN_EJECUCION`, `FINALIZADO`,
`FINALIZADO_CON_ERROR` y `ERROR`. La confirmación del reporte y del correo se
gestiona con `reporte_pendiente`, separado del resultado del negocio. La
migración SQLite convierte las filas `PROCESADO` al cierre correspondiente y
conserva sus IDs y entregas pendientes. La integración web vive en `config/automate.py`.

### ID_EJECUCION de un solo uso

Cuando el arranque interpreta un ID escrito en la línea `ID_EJECUCION` de `.env`,
vacía esa línea antes de consultar la Queue y usa el valor leído durante ese
intento. Se consume aunque el ID sea inexistente, inválido o ya esté finalizado.
Si no puede reemplazar `.env` de forma atómica, el proceso se detiene antes de
cambiar la Queue. Las verificaciones de API y las consultas de correo no
consumen el ID. Para reintentar una reanudación, vuelve a escribir el ID.

### Reanudar o reprocesar con Monitor simulado

El arranque web ordinario de Supermercado funciona con `ejecutar.bat` y el
`ID_EJECUCION` vacío. Cuando no hay Monitor simulado configurado, usa el flujo
habitual de cola o retoma su checkpoint web pendiente.

Para probar la matriz de reanudación y reproceso, configura en la consola `WEYLAND_MONITOR_SIMULADO_ARCHIVO`
con la ruta local de un JSON cuyo contenido tenga la forma
`{"parametros":{"REPROCESO":"NO"}}`. Este proveedor de desarrollo requiere un
valor explícito. No se conecta a Azure ni usa una solicitud de Automate para
deducir el parámetro de arranque.

Con `NO` y el ID vacío se inicia trabajo nuevo. Con un ID, `NO` retoma la Queue
original y omite las finalizadas. Con `SI` y un ID vigente, el bot permite reiniciar todos los Details. Se conserva el mismo ID, el Excel
original y la evidencia del intento previo. Los resultados nuevos se guardan
en una subcarpeta `reproceso_*`. Si el intento se interrumpe, vuelve a escribir
el mismo ID y usa `NO` para continuar desde esa subcarpeta. Devuelve el valor de
Monitor a `NO` cuando termines. La recuperación web sigue usando sus checkpoints.


### Reproceso manual con una reserva web

Con el backend activo, el arranque web acepta `REPROCESO=SI` e `ID_EJECUCION`
para una Queue local ya existente. Crea y libera el reproceso desde la solicitud
original en el portal. Si la Queue aún no tiene `id_automate`, el parámetro
`ID_AUTOMATE_ORIGEN` debe indicar el ID numérico de la solicitud **original**
en la respuesta del Monitor. Ejemplo para el Monitor simulado:

```json
{"parametros":{"REPROCESO":"SI","ID_AUTOMATE_ORIGEN":12345}}
```

El bot envía proceso_codigo a /siguiente y comprueba reproceso_de de la respuesta
antes de modificar SQLite. El reproceso deseado debe ser el primero elegible de ese
proceso y máquina. Una respuesta de otro origen queda en ASIGNACION_INCOMPATIBLE
y requiere conciliación antes de otra reserva.

La nueva reserva registra un ID distinto al del padre en /id-ejecucion, queda
asociada a la misma Queue local y conserva los inputs web como evidencia. El trabajo usa las
entradas originales de la Queue. Después de un corte, devuelve Monitor a `NO`
y deja el ID vacío para que el arranque concilie el checkpoint web guardado.

## Configuración y avance de Weyland v1.2.6

`AUTOMATE=SI` habilita Weyland y requiere `AUTOMATE_URL`,
`AUTOMATE_TIMEOUT_SEGUNDOS` y las credenciales de la API.
`AUTOMATE=NO` procesa las entradas locales. `AUTOMATE_EXTENSIONES_INPUT`
define las extensiones admitidas en los dos modos, por ejemplo `.xlsx,.xlsm`.
Las instalaciones con `BACKEND_ACTIVO` y `BACKEND_API_URL` explícitos pueden
seguir usando ese perfil hasta adoptar la plantilla actual.

En web, el ID del checkpoint también identifica la Queue local. La reanudación
manual conserva los Details y los inputs originales cuando vincula una nueva
reserva confirmada para ese origen. Un reporte rechazado de forma definitiva
usa `/error`. Una entrega incierta conserva el checkpoint para conciliación.

| Paso | Etapa | Avance |
| --- | --- | --- |
| Inicio | INICIANDO EJECUCIÓN | 5 % |
| Entradas | MÓDULO 1: ENTRADAS | 25 % |
| Negocio | MÓDULO 2: CONSULTA DE PRECIOS | 45 % |
| Reporte | MÓDULO 3: REPORTE | 75 % |
| Entrega | ENVÍO DEL REPORTE | 90 % |
| Cierre | PROCESO FINALIZADO | 100 % |

Una etapa de entradas vacía lleva el sufijo `OMITIDO`. La etapa de 100 %
se publica antes del envío multipart porque el contrato vigente acepta etapas
mientras la solicitud sigue en proceso.

Una solicitud web con varios Excel conserva un SQLite compartido y una fila de Queue por Excel. Al reanudar
con `REPROCESO=NO`, se comprueba el checkpoint original, se conservan
los resultados confirmados y se procesa lo pendiente con el mismo ID.
Weyland recibe un único ZIP con el Excel consolidado y cualquier entrega
incierta se concilia por su huella.

El arranque conserva un `checkpoint_inputs.json` por reserva web con el ID
y las huellas de los inputs. Para continuar un lote interrumpido, indica el
ID original y usa `REPROCESO=NO`. Si la reserva sigue en proceso, el bot
continúa en esa misma reserva.

La conciliación de una subida incierta requiere `BACKEND_CONCILIACION_TOKEN`
en el entorno del proceso. Es el valor vigente de la cookie web `wa_acceso`
de una cuenta con permiso de lectura de ejecuciones en la empresa. Se usa
solo para consultar el detalle y verificar el ZIP. Si falta la sesión o
no se puede verificar el reporte, el bot conserva `ENTREGA_INCIERTA`.

## Seguimiento local de Weyland

Supermercado guarda el seguimiento en la base indicada por `DB_PATH`, que
por defecto es `temporales/scraper.db`. Puedes consultarlo aunque Weyland
esté caído.

El diagnóstico y la conciliación se consultan mediante las funciones internas de Python o directamente en SQLite.

- `WEYLAND_SOLICITUDES` registra la solicitud, ID de ejecución, máquina,
  fase, último avance local, último error observable y huella del reporte.
- `WEYLAND_INPUTS` registra cuáles entradas quedaron pendientes, omitidas
  o descargadas y la huella de cada descarga confirmada.
- La consulta interna también muestra los conteos de Details por estado cuando la
  base SQLite de la solicitud sigue disponible. El Excel y el ZIP conservan
  sus rutas operativas originales.

SQLite refleja el avance para diagnóstico. El checkpoint JSON sigue
coordinando las reservas y las entregas inciertas.

El arranque normal de Supermercado envía el valor de BACKEND_PROCESO_CODIGO como
proceso_codigo en POST /bot/ejecuciones/siguiente. Weyland reserva la primera solicitud
elegible de ese proceso para la máquina de la sesión. Una cola de otro proceso
no genera una reserva para Supermercado. Se conserva la validación de código,
máquina e IPv4 sobre la respuesta y la reanudación del checkpoint existente.

El reproceso manual usa el filtro proceso_codigo de /siguiente. Comprueba reproceso_de
en la respuesta antes de modificar la Queue original. Una asignación de otro origen
queda en ASIGNACION_INCOMPATIBLE para conciliación y detiene el trabajo.
El backend no ofrece una reserva atómica por origen, por lo que la primera solicitud
del proceso y de la máquina debe ser el reproceso deseado. El reproceso nuevo registra
un ID web distinto al del padre. El ID de la Queue local original se conserva en
reproceso_manual.id, junto con las entradas y el avance de negocio.

El main contiene un único arranque. El modo web o local depende de la configuración,
y el worker usa un contexto interno para procesar la solicitud asignada.
Los diagnósticos se clasifican con match/case conservando sus códigos y prioridades.


## Logs comunes de los tres bots

Consola y archivo mensual usan el mismo formato:

    AAAA-MM-DD HH:MM:SS [NIVEL] [PROCESO] [ID:ID_EJECUCION] [MODULO] [SOLICITUD:ID_WEB] [EJECUCION_WEB:ID_WEB] [ACTIVACION:CORRELACION] Mensaje

Después de CONFIGURACIÓN INICIAL FINALIZADA CORRECTAMENTE se imprime
ID DE EJECUCIÓN. Si todavía no hay una asignación web, aparece
SIN_ID (PENDIENTE DE ASIGNACIÓN POR WEYLAND); no se inventa un ID para ese aviso.
Al reservar se informa el ID confirmado por Weyland o el generado localmente
con confirmación pendiente. Los IDs y los checkpoints mantienen su comportamiento.

Los mensajes ETAPA permiten seguir:
conexión, sesión abierta, identidad verificada, consulta de cola, reserva,
confirmación del ID, descarga y disponibilidad de cada input, procesamiento,
reporte generado, envío y confirmación de entrega. Un refresh confirmado
registra TOKEN RENOVADO. El cierre distingue sesión cerrada en Weyland de
conexión local cerrada.

AVANCE LOCAL y AVANCE CONFIRMADO EN WEYLAND muestran las etapas y porcentajes.
El avance 100 no prueba la recepción del reporte. Solo se imprime
ETAPA: ENTREGA CONFIRMADA EN WEYLAND después de aceptar el envío o de conciliar
el reporte remoto por su huella. Una respuesta perdida deja
ETAPA: ENTREGA NO CONFIRMADA y conserva el checkpoint, sin una segunda subida.
Un cierre local o externo no se presenta como entrega confirmada.

config/configuracion.py concentra FORMATO_LOG, completar_contexto_log y
registrar_etapa_log. El contexto adicional pertenece únicamente al logging.
config/automate.py utiliza el logger del proceso para las llamadas HTTP y las
etapas; nunca registra cuerpos de inputs, API keys, tokens ni cabeceras privadas.
El log principal permanece disponible durante el negocio y la entrega.


## Correccion de conexion canonica - 2026-12-03

El coordinador ya aplica los mismos valores predeterminados del cliente:
cola_actual y weyland. No hace falta agregar BACKEND_CONTRATO ni
BACKEND_AUTH_MODE al .env de una instalacion basada en la plantilla actual.
Antes, su ausencia provocaba un error de configuracion antes de POST /bot/sesion.
Si una instalacion declara un contrato incompatible, se sigue deteniendo
antes del login; no se cambia de contrato silenciosamente.

El arranque web requiere AUTOMATE=SI (o su perfil anterior explicito),
MODULO_AUTOMATIZACION_SUPERMERCADOS habilitado y BACKEND_PROCESO_CODIGO correcto.
La API key se lee en memoria y la maquina se reconoce por IPv4 y hostname.
No configurar ni forzar un ID de maquina para evitar una guarda de asignacion.

La regresion pruebas/test_conexion_weyland.py ejecuta una copia del .bat contra
HTTP loopback y verifica login, GET diagnostico 405, reserva por proceso,
refresh tras 401 y un unico reporte. La IPv4 y las solicitudes son simuladas;
no valida la disponibilidad ni la asignacion de un despliegue real.
Conserva el cierre por reporte y no modifica .env ni checkpoints operativos.


## Arranque local sin Monitor simulado

Con AUTOMATE=NO, ejecutar.bat procesa los Excel de input/NO_AUTOMATE/ (o RUTA_INPUT_EXTERNA si esta configurada) y guarda el Excel en EXCEL_SALIDA, por defecto reportes/resultados.xlsx. Habilitar MODULO_AUTOMATIZACION_SUPERMERCADOS. No se necesita WEYLAND_MONITOR_SIMULADO_ARCHIVO: si no esta configurado, el arranque ordinario usa REPROCESO=NO tanto en modo local como web. Se conservan la matriz de ID_EJECUCION, las guardas de ejecucion cerrada, los bloqueos y la reanudacion. Un Monitor simulado configurado explicitamente sigue leyendose y validandose; no se ocultan errores de ese archivo.

La regresion de pruebas/test_conexion_weyland.py ejecuta el .bat en una copia temporal sin .env privado ni checkpoints operativos. Crea un Excel de dos productos, simula solo las consultas de supermercado y la prevalidacion del navegador, y comprueba el reporte y Queue/Details reales en SQLite. La red externa esta bloqueada; no toma solicitudes ni envia reportes web.


## Seleccion explicita del worker y conexion por identidad

Sin AUTOMATE ni BACKEND_ACTIVO el arranque ordinario consulta Weyland, usando la conexion heredada configurada. AUTOMATE=NO o BACKEND_ACTIVO=false siguen seleccionando modo local. El log MODO DE ARRANQUE muestra la rama antes de validar el ID; el worker filtra por BACKEND_PROCESO_CODIGO y resuelve la maquina por IPv4 y hostname. No se ignoran discrepancias de maquina ni se borran checkpoints para forzar una reserva.

El .bat conserva el codigo de salida y espera una tecla ante errores para que la consola del doble clic no oculte el diagnostico. AUTOMATE=NO sin AUTOMATE_EXTENSIONES_INPUT usa las extensiones Excel existentes; valores explicitos malformados siguen rechazados. Las pruebas usan copias temporales y Weyland simulado y comprueban una sola reserva/reporte, el filtro de proceso y la conservacion del buzon local en modo web. Un login real sin /siguiente verifica identidad, pero no confirma que exista trabajo elegible.


## Arranque desde doble clic con entorno limpio

No leer variables obligatorias al importar integraciones. Los limites de lectura del Excel se cargan en configuracion.cargar_configuracion despues de load_dotenv y el negocio consulta los atributos dinamicos del modulo. El diagnostico local usa el nombre de la carpeta cuando NOMBRE_PROCESO todavia no esta disponible y conserva solo nombres tecnicos permitidos para errores del validador. La consola no imprime valores privados.

La regresion del .bat incluye un entorno sin variables del bot heredadas: toda su configuracion ficticia viene de un .env temporal, que debe quedar identico despues de ejecutar. Comprueba Excel/SQLite/reporte locales, Weyland simulado y un fallo deliberado de importacion sin revelar su mensaje. No usar .env ni checkpoints operativos para estas pruebas.


## Compatibilidad SQLite del arranque local y web

DB_SQLITE recomienda un nombre .db para instalaciones nuevas, pero tambien acepta rutas .db relativas al proyecto o absolutas de perfiles anteriores. Un valor vacio conserva DB_PATH y, sin este, el default temporales/scraper.db. No mover ni renombrar bases para adaptar la configuracion; los aliases contradictorios siguen bloqueando el arranque. El cargador y el validador comparten este criterio. Las pruebas del .bat usan .env ficticios, bases y checkpoints temporales: conservan evidencia previa, generan un reporte local y comprueban que no se crea otra base.


## Selector de modo unico

AUTOMATE=SI selecciona Weyland y AUTOMATE=NO selecciona el flujo local. WEYLAND_MODO_LANZADOR es un selector retirado: no puede imponerse sobre AUTOMATE. La lectura de extensiones aplica la misma decision. BACKEND_ACTIVO conserva compatibilidad solo cuando AUTOMATE no se declara; las variables explicitas del proceso siguen teniendo prioridad sobre el archivo para permitir corridas temporales sin editar .env. Si una terminal conserva AUTOMATE de otra prueba, cerrarla y volver a abrirla antes del doble clic. Las regresiones comprueban ambos modos con selectores heredados contradictorios y .env ficticio inmutable.


## Worker con subproceso de negocio

El worker/local ordinario mantiene arranque.lock; el hijo coordinado mantiene negocio_coordinado.lock. No compartir el mismo bloqueo entre padre e hijo: el padre espera el resultado mientras conserva su lock. El hijo usa inputs confirmados de la reserva y omite el preflight del buzon NO_AUTOMATE. Propagar coordinado al negocio y al cierre SQLite.

AUTOMATE=SI permite heredar BACKEND_API_URL y los timeouts anteriores si faltan los canonicos. Extensiones web/local ausentes usan los Excel soportados; configuraciones explicitas malformadas siguen rechazadas. La regresion end-to-end activa el runner real y su subproceso contra Weyland loopback, simulando solo el navegador y precios, y verifica un unico reporte, Queue y dos Details con el mismo ID web. Una solicitud cerrada como ERROR no se reabre automaticamente: conservar su checkpoint y usar el reproceso autorizado del portal.
