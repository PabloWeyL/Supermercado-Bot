# AGENTS.md

## Propósito y perfil
Supermercado: Consulta productos y precios de los supermercados configurados.
DESARROLLO/DEV y SQLite. Referencia ESTANDAR_WEYLAND_v1.3.2.md (Propuesta).
README contiene la matriz cualitativa, las adopciones pendientes y el perfil
de compatibilidad. No afirmar cumplimiento integral mientras existan esas brechas.

## Restricciones
No mostrar ni modificar .env privados. No activar Azure Key Vault, Azure SQL
ni Monitor SQL en este perfil. No tomar solicitudes reales en pruebas locales.
No cambiar selectores sin validación en la VM. No enviar correos reales desde tests.
Conservar Queue, Details, IDs, archivos y checkpoints operativos.

## Entrada y responsabilidades
Doble clic en ejecutar.bat sin argumentos; main.py contiene la orquestación.
config/configuracion.py valida ajustes, prepara logs y mantiene el contexto técnico.
config/automate.py contiene las funciones independientes de HTTP y endpoints.
config/base_datos.py concentra todo SQL propio, outbox e integridad.
config/correo.py conserva la API pública de notificaciones y template HTML.
config/archivos.py mantiene locks, hashes, snapshots y respaldos.
integraciones/ contiene el negocio y los adaptadores existentes. No agregar
capas ni archivos Python sin una responsabilidad real. No introducir type hints
ni clases de cliente; la excepción existente es FiltroContexto de logging.

## Conexión y cierre
API key abre sesión; IPv4 pública y hostname real identifican la máquina.
Filtrar /siguiente por BACKEND_PROCESO_CODIGO. GET/POST/PUT/PATCH comparten
solicitar/enviar_http y una requests.Session; los consumidores no pasan sesión.
Los endpoints públicos usan configuracion.CLIENTE_AUTOMATE cuando no se inyecta cliente.
AUTOMATE_CIERRE=reporte conserva el backend local actual.
AUTOMATE_CIERRE=etapa_100 implementa v1.3.2: reporte primero, 100 después.
Un recibo de reporte no es cierre. Un CIERRE_INCIERTO nunca repite el POST.
El backend del repositorio todavía cierra con reporte: no activar el nuevo
contrato en un despliegue sin verificar su adopción. No modificar el backend.

## Persistencia, reanudación y reproceso
ID_EJECUCION se consume solo una vez; tests con .env temporales.
Reanudar trabaja localmente con el ID y los inputs guardados, sin llamadas a
Automate aunque existan id_automate o journals antiguos. Conservar evidencia
de cualquier entrega incierta para conciliación manual.
Un reproceso crea otro ID y conserva inmutable el origen; nunca borrar
resultados ni reiniciar Details originales. Leer en README los modos que
admite la política funcional de este proyecto y validar antes de reservar.
No ampliar listas ambiguas entre SQLite aisladas. Las migraciones son
aditivas y se validan con copias; no abrir bases operativas para probar código.

## Logs
Mismo FORMATO_LOG en consola y archivo mensual. Imprimir ID al terminar
la configuración; SIN_ID hasta conocerlo. CONTEXTO_LOG solo afecta logs.
Los handlers weyland_principal se conservan durante procesamiento y entrega.
No mostrar secretos, cuerpos de inputs ni cabeceras privadas. Distinguir
avance local, avance publicado, reporte recibido y cierre confirmado.

## Validación y documentación
Unittest discover, compileall, pip check y rechazo de argumentos con salida 2.
Pruebas de .bat con simulaciones y red externa bloqueada; una sola reserva,
un reporte y orden reporte/100 correcto. Casos de esquema de otro negocio
pueden marcarse No aplica con una razón explícita.
Actualizar README/AGENTS y CHANGELOG bajo Sin publicar ante cambios relevantes.
No commitear secretos, SQLite, logs, fallos, .venv ni archivos operativos.
Panel pywebview opcional no incluido; no agregar ApiPanel ni sus dependencias.

## Adopción de configuración y esquema v1.3.2
Importar configuracion no lee .env ni entorno. Cargar explícitamente al iniciar.
Usar atributos del módulo para los ajustes dinámicos, sin copiar sus valores
en from-import ni como defaults evaluados durante la importación.
La plantilla nueva es canónica; conservar el lector de perfiles anteriores
y rechazar aliases contradictorios antes de abrir SQLite.
Solicitudes nuevas: SQLite configurada, Queue única por ID y Details por ítem.
Los inputs son evidencia auxiliar; los manifiestos nuevos no sustituyen
journals ni bases aisladas anteriores. Mantener su lector de reanudación.
Persistir Queue/solicitud antes del POST de ID/etapa/estado. Usar el ID
confirmado por Weyland. Cierre compatible por reporte, sin duplicar entregas.
Adoptar esquemas con transacciones, IDs/FKs conservados, foreign_key_check
y pruebas con bases temporales. No ejecutar migraciones sobre bases operativas
como validación. Guardar rutas internas relativas y resolverlas desde el código.
La política funcional de reproceso de los lectores legacy no se amplía
en esta corrección de configuración/esquema.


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
