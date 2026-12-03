# ======================
# Import
# ======================

"""Constantes, rutas por ejecución y persistencia de archivos."""

from types import SimpleNamespace

from datetime import datetime
from zipfile import ZIP_DEFLATED, ZipFile

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import NamedTemporaryFile


# ======================
# ERRORES DE INTEGRACIÓN
# ======================
def crear_error_clasificado(mensaje, categoria, tipo=RuntimeError):
    """Crea un error estándar con una categoría para decidir la recuperación."""
    error = tipo(mensaje)
    error.categoria = categoria
    return error


def es_error(error, *categorias):
    return getattr(error, 'categoria', None) in categorias


def crear_error_weyland(mensaje=None, *, tipo="CONTRATO", status_code=None, ejecucion_id=None):
    """Conserva categoría, rechazo HTTP e ID cuando existen para decidir la recuperación."""
    if status_code is not None:
        if tipo not in ('CONTRATO', 'HTTP') and (tipo, status_code) != ('MAQUINA_NO_ENCONTRADA', 404):
            raise ValueError('Un rechazo HTTP no puede tener otra categoria')
        if type(status_code) is not int or not 100 <= status_code <= 599:
            raise ValueError('Codigo HTTP invalido')
        if tipo == 'CONTRATO':
            tipo = 'HTTP'
    if tipo not in frozenset(('CONTRATO', 'HTTP', 'RED', 'SIN_PENDIENTES',
                              'ASIGNACION_INCOMPATIBLE', 'MAQUINA_NO_ASIGNADA', 'MAQUINA_NO_ENCONTRADA')) or tipo == 'HTTP' and status_code is None:
        raise ValueError('Tipo de error Weyland incompatible')
    if ejecucion_id is not None and (type(ejecucion_id) is not int or ejecucion_id < 1):
        raise ValueError('ID de ejecucion invalido')
    mensajes = {
        'CONTRATO': 'La operacion no cumple el contrato Weyland.',
        'HTTP': f'Weyland rechazo la operacion (HTTP {status_code})',
        'RED': 'Operacion sin confirmacion por un fallo de transporte; conservar evidencia.',
        'SIN_PENDIENTES': 'No hay solicitudes pendientes.',
        'ASIGNACION_INCOMPATIBLE': 'La asignacion no coincide con el bot; revisar antes de otra toma.',
        'MAQUINA_NO_ASIGNADA': 'La ejecución está asignada a otra máquina.',
        'MAQUINA_NO_ENCONTRADA': 'Weyland no encontró la máquina virtual. Revisa la IPv4 pública y el hostname registrados.',
    }
    error = crear_error_clasificado(mensaje if mensaje is not None else mensajes[tipo], 'ErrorWeyland')
    error.tipo = tipo
    error.status_code = status_code
    error.ejecucion_id = ejecucion_id
    return error


CARPETA_DATOS = 'datos'
CARPETA_REPORTES = 'reportes'
CARPETA_INPUT = 'input'
CARPETA_PARAMETROS = 'parametros'
CARPETA_DESCARGAS = 'descargas'
CARPETA_LOGS = 'logs'
CARPETA_HISTORICO = 'historico'
CARPETA_CAPTURAS = 'capturas'
CARPETA_EJECUCIONES = 'ejecuciones'
ARCHIVO_CONTEXTO = 'contexto.json'
ARCHIVO_FINALIZACION = 'finalizacion.json'
ARCHIVO_COORDINADOR = 'coordinador.json'
ARCHIVO_ESTADO = 'estado.json'
ARCHIVO_ACTIVO = 'activo.json'
ARCHIVO_BLOQUEO = 'worker.lock'
ARCHIVO_REPORTE_EXCEL = 'resultados.xlsx'
ARCHIVO_BASE_DATOS = 'historial.db'
ARCHIVO_PRODUCTOS_JSON = 'productos.json'
ARCHIVO_LOG_PROCESO = 'proceso.log'
ARCHIVO_RESULTADO_ZIP = 'resultado.zip'
RUTA_ENTRADA_BASE = f'{CARPETA_DATOS}/{CARPETA_INPUT}/entrada'
RUTA_METADATOS_EXPORT = f'{CARPETA_REPORTES}/ejecucion.json'
FORMATO_FECHA_ARCHIVO = '%d%m%Y-%H%M%S'
FORMATO_ID_EJECUCION = '%Y%m%d_%H%M%S'
FORMATO_ID_EJECUCION_ANTERIOR = '%d%m%Y_%H%M%S'
PATRON_ID_EJECUCION = r'[0-9]{8}[-_][0-9]{6}'

def fecha_id_ejecucion(identificador):
    """Interpreta los IDs estándar y los dos formatos que ya están persistidos."""
    if not isinstance(identificador, str) or not re.fullmatch(PATRON_ID_EJECUCION, identificador):
        return None
    for formato in (FORMATO_ID_EJECUCION, '%Y%m%d-%H%M%S', FORMATO_ID_EJECUCION_ANTERIOR):
        try:
            fecha = datetime.strptime(identificador, formato)
        except ValueError:
            continue
        if fecha.strftime(formato) == identificador:
            return fecha
    return None
EXTENSIONES_INPUT_POR_DEFECTO = ('.xlsx',)
EXTENSIONES_EXCEL = (*EXTENSIONES_INPUT_POR_DEFECTO, '.xlsm')
EXTENSIONES_TABULARES = (*EXTENSIONES_EXCEL, '.csv')
EXTENSIONES_EXPORTABLES = (*EXTENSIONES_TABULARES, '.json', '.txt')
RUTA_BOT_SESION = '/bot/sesion'
RUTA_BOT_RENOVAR = '/bot/sesion/renovar'
RUTA_BOT_CERRAR = '/bot/sesion/cerrar'
PREFIJO_API_BOT = '/bot/'
RUTA_EJECUCIONES = '/ejecuciones'
RUTA_CATALOGO_ESTADOS = f'{RUTA_EJECUCIONES}/estados'
RUTA_SIGUIENTE = '/bot/ejecuciones/siguiente'
RUTA_BOT_EJECUCION = '/bot/ejecuciones/{identificador}'
RUTA_BOT_INPUT = RUTA_BOT_EJECUCION + '/input'
RUTA_BOT_ID_EJECUCION = RUTA_BOT_EJECUCION + '/id-ejecucion'
RUTA_BOT_INPUT_API = '/api' + RUTA_BOT_INPUT
RUTA_BOT_REPORTE = RUTA_BOT_EJECUCION + '/reporte'
RUTA_BOT_ESTADO = RUTA_BOT_EJECUCION + '/estado'
RUTA_BOT_ETAPA = RUTA_BOT_EJECUCION + '/etapa'
RUTA_BOT_ERROR = RUTA_BOT_EJECUCION + '/error'
RUTA_DETALLE_EJECUCION = RUTA_EJECUCIONES + '/{identificador}'
RUTA_ARCHIVO_EJECUCION = RUTA_DETALLE_EJECUCION + '/archivos/{archivo_id}'
RUTA_PROYECTO = Path(__file__).resolve().parents[1]
ARCHIVO_ENV = RUTA_PROYECTO / '.env'

# ======================
# RUTAS DE CADA EJECUCIÓN
# ======================
def rutas_ejecucion(raiz):
    """Calcula las rutas sin crear archivos ni directorios."""

    raiz = Path(raiz)
    datos = raiz / CARPETA_DATOS
    reportes = datos / CARPETA_REPORTES
    input = datos / CARPETA_INPUT
    parametros = datos / CARPETA_PARAMETROS
    descargas = datos / CARPETA_DESCARGAS
    logs = raiz / CARPETA_LOGS
    historico = raiz / CARPETA_HISTORICO
    capturas = raiz / CARPETA_CAPTURAS
    reporte_excel = reportes / ARCHIVO_REPORTE_EXCEL
    base_datos = datos / ARCHIVO_BASE_DATOS
    productos_json = parametros / ARCHIVO_PRODUCTOS_JSON
    log_proceso = raiz / ARCHIVO_LOG_PROCESO
    contexto = raiz / ARCHIVO_CONTEXTO
    return SimpleNamespace(
        raiz=raiz,
        datos=datos,
        reportes=reportes,
        input=input,
        parametros=parametros,
        descargas=descargas,
        logs=logs,
        historico=historico,
        capturas=capturas,
        reporte_excel=reporte_excel,
        base_datos=base_datos,
        productos_json=productos_json,
        log_proceso=log_proceso,
        contexto=contexto,
    )


# ======================
# FUNCIONES DE ESCRITURA ATÓMICA
# ======================
def reemplazar_atomico(parcial, destino):
    """Tolera bloqueos transitorios de Windows sin repetir HTTP ni el negocio."""
    from config.configuracion import ARCHIVO_REINTENTOS, ARCHIVO_REINTENTO_PAUSA
    for intento in range(ARCHIVO_REINTENTOS):
        try:
            parcial.replace(destino)
            return
        except OSError as error:
            if getattr(error, 'winerror', None) not in (5, 32, 33) or intento + 1 == ARCHIVO_REINTENTOS:
                raise
            time.sleep(ARCHIVO_REINTENTO_PAUSA * (2 ** intento))


def guardar_json(ruta, datos):
    """Escribe JSON con fsync y sustitución atómica, limpiando cualquier temporal sobrante."""
    parcial = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=ruta.parent,
                                prefix='estado_', suffix='.tmp', delete=False) as archivo:
            parcial = Path(archivo.name)
            json.dump(datos, archivo, ensure_ascii=False, indent=2)
            archivo.flush()
            os.fsync(archivo.fileno())
        reemplazar_atomico(parcial, ruta)
    finally:
        if parcial is not None:
            parcial.unlink(missing_ok=True)


# ======================
# FUNCIONES DE INTEGRIDAD Y RUTAS SEGURAS
# ======================
def sha256(ruta):
    """Calcula la huella SHA-256 de un archivo para comprobar su integridad."""
    with Path(ruta).open('rb') as archivo:
        return hashlib.file_digest(archivo, 'sha256').hexdigest()


def confinar(raiz, ruta):
    """Valida que una ruta relativa permanezca dentro del directorio operativo autorizado."""
    raiz = Path(raiz).resolve()
    ruta = Path(ruta)
    if ruta.is_absolute() or '..' in ruta.parts:
        raise crear_error_weyland('Ruta de artefacto invalida')
    destino = (raiz / ruta).resolve()
    if destino == raiz or not destino.is_relative_to(raiz):
        raise crear_error_weyland('Artefacto fuera del directorio operativo')
    return destino


def buscar_carpeta_ejecucion_web(base: Path, solicitud: int) -> Path | None:
    """Localiza los artefactos existentes por ID de solicitud, sin abrir sesión web."""
    if type(solicitud) is not int or solicitud < 1:
        raise ValueError('ID de solicitud invalido')
    base = Path(base).resolve()
    carpetas = [
        ruta for ruta in base.glob(f'cola_actual/maquina_*/ejecuciones/{solicitud}')
        if ruta.is_dir() and ruta.parent.parent.name.removeprefix('maquina_').isdecimal()
    ]
    if len(carpetas) > 1:
        raise ValueError('La solicitud tiene evidencia en varias maquinas locales; requiere revision')
    if not carpetas:
        return None
    return confinar(base, carpetas[0].relative_to(base))


# ======================
# FUNCIONES DE BLOQUEO DE EJECUCIÓN
# ======================
@contextmanager
def bloqueo(ruta):
    """Mantiene un bloqueo exclusivo de archivo y lo libera incluso si ocurre un error."""
    with ruta.open('a+b') as archivo:
        if archivo.tell() == 0:
            archivo.write(b'0')
            archivo.flush()
        archivo.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(archivo.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(archivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise crear_error_weyland('Ya hay un worker local activo') from None
        try:
            yield
        finally:
            archivo.seek(0)
            if os.name == 'nt':
                msvcrt.locking(archivo.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(archivo.fileno(), fcntl.LOCK_UN)

# ======================
# RESPALDOS HISTÓRICOS
# ======================

def crear_respaldo_historico(carpeta, proceso, ejecucion, fuentes, retencion_meses=18):
    """Crea atómicamente el ZIP histórico de una ejecución confirmada."""

    carpeta = Path(carpeta).resolve()
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"respaldo_{proceso}_{ejecucion}.zip"
    destino = carpeta / nombre
    temporal = carpeta / ("." + nombre + ".tmp")
    agregados = 0
    intento = REPROCESO_CARPETA.get()
    try:
        with ZipFile(temporal, "w", ZIP_DEFLATED) as paquete:
            if intento and destino.is_file():
                from shutil import copyfileobj

                with ZipFile(destino) as anterior:
                    for miembro in anterior.infolist():
                        if intento not in Path(miembro.filename).parts:
                            with anterior.open(miembro) as fuente, paquete.open(miembro, 'w') as salida:
                                copyfileobj(fuente, salida)
            for categoria, origen in fuentes.items():
                if intento:
                    categoria = f'{categoria}/{intento}'
                origen = Path(origen)
                rutas = [origen] if origen.is_file() else sorted(origen.rglob("*")) if origen.is_dir() else []
                for ruta in rutas:
                    if (ruta.is_symlink() or not ruta.is_file()
                            or ruta.name.startswith(".env")
                            or ruta.suffix.lower() in (".db", ".sqlite", ".sqlite3", ".log", ".key", ".pem")):
                        continue
                    relativo = ruta.name if origen.is_file() else ruta.relative_to(origen).as_posix()
                    paquete.write(ruta, f"{categoria}/{relativo}")
                    agregados += 1
        if agregados == 0:
            raise ValueError("El respaldo histórico no contiene archivos permitidos")
        temporal.replace(destino)
    finally:
        temporal.unlink(missing_ok=True)
    limpiar_respaldos_antiguos(carpeta, retencion_meses)
    return destino


def limpiar_respaldos_antiguos(carpeta, meses):
    """Elimina únicamente respaldos ZIP que superan la retención configurada."""

    ahora = datetime.now()
    indice = ahora.year * 12 + ahora.month - 1 - meses
    anio, mes_cero = divmod(indice, 12)
    limite = datetime(anio, mes_cero + 1, 1).timestamp()
    for ruta in Path(carpeta).glob("respaldo_*.zip"):
        if ruta.is_file() and not ruta.is_symlink() and ruta.stat().st_mtime < limite:
            ruta.unlink()


# ======================
# FUNCIONES DE ESCRITURA ATÓMICA
# ======================


# ======================
# ENTRADAS LOCALES
# ======================
def carpeta_no_automate(raiz):
    """Resuelve el buzón local, incluso si CARPETA_INPUTS ya lo apunta."""
    raiz = Path(raiz)
    externa = os.getenv('RUTA_INPUT_EXTERNA', '').strip()
    if externa:
        ruta = Path(externa).expanduser()
        if not ruta.is_absolute():
            raise ValueError('RUTA_INPUT_EXTERNA debe ser una ruta absoluta externa')
        if ruta.resolve().is_relative_to(RUTA_PROYECTO.resolve()):
            raise ValueError('RUTA_INPUT_EXTERNA debe estar fuera del proyecto')
        return ruta
    return raiz if raiz.name.casefold() == 'no_automate' else raiz / 'NO_AUTOMATE'


def mover_entrada_local(origen, id_ejecucion):
    """Asocia un Excel nuevo al ID. Puede recuperar un movimiento ya aplicado."""
    origen = Path(origen)
    externa = os.getenv('RUTA_INPUT_EXTERNA', '').strip()
    desde_externa = bool(externa) and origen.parent.resolve() == Path(externa).resolve()
    if origen.parent.name.casefold() != 'no_automate' and not desde_externa:
        return origen
    identificador = str(id_ejecucion)
    if not identificador or not all(c.isascii() and (c.isalnum() or c in '_-') for c in identificador):
        raise ValueError('ID de ejecución incompatible con la carpeta de entradas')
    carpeta = (RUTA_PROYECTO / 'input' if desde_externa else origen.parent.parent) / identificador
    destino = carpeta / origen.name
    if origen.is_symlink() or carpeta.is_symlink() or destino.is_symlink():
        raise ValueError('No se permiten enlaces en las entradas locales')
    if destino.is_file() and origen.exists():
        raise FileExistsError('Ya existe una entrada con el mismo nombre para este ID')
    if not destino.is_file():
        carpeta.mkdir(parents=True, exist_ok=True)
        import shutil
        shutil.move(str(origen), str(destino))
    return destino


# ======================
# ID DE EJECUCIÓN DE UN SOLO USO
# ======================
@contextmanager
def bloquear_arranque_id(ruta_env):
    """Serializa los arranques que comparten el archivo de configuración."""
    from contextlib import ExitStack

    bloqueo_id = Path(ruta_env).parent / '.runtime' / 'id_ejecucion.lock'
    bloqueo_id.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as recursos:
        try:
            recursos.enter_context(bloqueo(bloqueo_id))
        except RuntimeError as error:
            if not es_error(error, 'ErrorWeyland'):
                raise
            yield False
            return
        yield True


def consumir_id_ejecucion(ruta_env, logger, *, validar=None):
    """Toma el valor del .env y lo vacía atómicamente. None indica que no está declarado."""
    from io import StringIO
    from shutil import copymode

    from dotenv.parser import parse_stream

    ruta = Path(ruta_env)
    try:
        original = ruta.read_bytes()
    except FileNotFoundError:
        return None

    texto = original.decode('utf-8')
    bom = '\ufeff' if texto.startswith('\ufeff') else ''
    variables = list(parse_stream(StringIO(texto.removeprefix(bom), newline='')))
    if any(variable.error and re.match(r"\s*(?:export[ \t]+)?(?:ID_EJECUCION|'ID_EJECUCION')\s*=",
                                       variable.original.string) for variable in variables):
        raise ValueError('Asignación inválida de ID_EJECUCION en .env')
    candidatos = [variable for variable in variables if variable.key == 'ID_EJECUCION']
    if not candidatos:
        return None
    if len(candidatos) != 1:
        raise ValueError('ID_EJECUCION debe aparecer una sola vez en .env')
    variable, = candidatos
    valor = (variable.value or '').strip()
    if not valor:
        return ''

    if validar is not None:
        validar()
    if ruta.is_symlink():
        raise ValueError('El .env de la ejecución debe ser un archivo local')
    asignacion = re.fullmatch(
        r"(?P<clave>\s*?(?:export[ \t]+)?(?:ID_EJECUCION|'ID_EJECUCION')[ \t]*=)"
        r"[ \t]*(?P<valor>[^\r\n]*)(?P<salto>\r\n|\r|\n|$)", variable.original.string)
    if asignacion is None:
        raise ValueError('ID_EJECUCION debe estar definido en una sola línea de .env')
    contenido = asignacion['valor']
    if contenido.startswith(('"', "'")):
        comilla = contenido[0]
        fin = re.match(r"(?:\\.|[^\\" + re.escape(comilla) + r"])*" + re.escape(comilla), contenido[1:])
        resto = contenido[1 + fin.end():] if fin else ''
    else:
        comentario = re.search(r'[ \t]+#.*$', contenido)
        resto = comentario.group() if comentario else ''
    nueva_linea = asignacion['clave'] + resto + asignacion['salto']
    nuevo = bom + ''.join(nueva_linea if item is variable else item.original.string for item in variables)

    temporal = None
    try:
        with NamedTemporaryFile(dir=ruta.parent, prefix='.env.', suffix='.tmp', delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(nuevo.encode('utf-8'))
            archivo.flush()
            os.fsync(archivo.fileno())
        copymode(ruta, temporal)
        if ruta.read_bytes() != original:
            raise RuntimeError('.env cambió durante el consumo de ID_EJECUCION')
        os.replace(temporal, ruta)
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)
    id_publicable = valor if (re.fullmatch(PATRON_ID_EJECUCION, valor)
                              or re.fullmatch(r'[0-9]{1,18}|[0-9a-f]{32}', valor)) else 'NO_PUBLICABLE'
    logger.info('ID_EJECUCION %s CONSUMIDO; .ENV RESTABLECIDO', id_publicable)
    return valor

# ======================
# DIRECTORIOS DE REPROCESO
# ======================
REPROCESO_CARPETA = ContextVar('reproceso_carpeta', default=None)
REPROCESO_NUEVO = ContextVar('reproceso_nuevo', default=False)


@contextmanager
def ambito_reproceso(carpeta=None, *, nuevo=False):
    """Conserva la subcarpeta del intento sin modificar variables de entorno."""
    if carpeta is not None and not re.fullmatch(r'reproceso_[0-9]{8}_[0-9]{6}_[0-9]{6}', carpeta):
        raise ValueError('Subcarpeta de reproceso inválida')
    token = REPROCESO_CARPETA.set(carpeta)
    reiniciar = REPROCESO_NUEVO.set(nuevo)
    try:
        yield
    finally:
        REPROCESO_NUEVO.reset(reiniciar)
        REPROCESO_CARPETA.reset(token)


def nueva_carpeta_reproceso():
    """Genera el nombre del intento dentro de la ejecución original."""
    return datetime.now().strftime('reproceso_%Y%m%d_%H%M%S_%f')


def ruta_reproceso(ruta):
    """Devuelve la ruta de un artefacto dentro del intento, si corresponde."""
    ruta = Path(ruta)
    carpeta = REPROCESO_CARPETA.get()
    return ruta / carpeta if carpeta else ruta

# ======================
# REPROCESO MANUAL RESERVADO EN AUTOMATE
# ======================
REPROCESO_WEB = ContextVar('reproceso_web', default=None)
RESERVA_REPROCESO = ContextVar('reserva_reproceso', default=None)


@contextmanager
def ambito_reproceso_web(manual=None, reserva=None):
    """Propaga el pedido y la reserva validada dentro de un solo arranque."""
    pedido = REPROCESO_WEB.set(manual)
    tomada = RESERVA_REPROCESO.set(reserva)
    try:
        yield
    finally:
        RESERVA_REPROCESO.reset(tomada)
        REPROCESO_WEB.reset(pedido)


# Correlación del negocio con la reserva del worker durante esta llamada.
identidad_web = ContextVar('identidad_web', default=(None, None))
