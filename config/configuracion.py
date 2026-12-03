# ======================
# Import
# ======================

"""Configuración central, credenciales, trazabilidad, logs y validaciones."""

from config.archivos import crear_error_clasificado, crear_error_weyland

import ipaddress
import logging
from config.fallos import filtrar_excepcion, limpiar_archivos_antiguos, preparar_consola
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from config.archivos import ARCHIVO_ENV, fecha_id_ejecucion, RUTA_PROYECTO, EXTENSIONES_EXCEL
from config.base_datos import configurar_base_datos
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from dotenv import load_dotenv
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from uuid import uuid4


# ======================
# RED DEL EQUIPO
# ======================
def normalizar_ipv4_publica(valor):
    """Valida y devuelve una IPv4 pública en su formato canónico."""
    try:
        if not isinstance(valor, str):
            raise ValueError()
        direccion = ipaddress.IPv4Address(valor.strip())
    except ValueError:
        raise crear_error_weyland('Se requiere una IPv4 publica valida para la maquina') from None
    if not direccion.is_global or direccion.is_multicast or direccion.is_reserved:
        raise crear_error_weyland('La direccion de la maquina debe ser una IPv4 publica')
    return str(direccion)


def consultar_ipv4_publica():
    """Obtiene la IPv4 de salida del equipo por HTTPS, sin credenciales ni proxy del entorno."""
    import requests

    try:
        with requests.Session() as sesion:
            sesion.trust_env = False
            with sesion.get('https://api.ipify.org', timeout=(5, 10), allow_redirects=False) as respuesta:
                if respuesta.status_code != 200:
                    raise crear_error_weyland('No se pudo verificar la IPv4 publica del equipo')
                return normalizar_ipv4_publica(respuesta.text)
    except requests.RequestException:
        raise crear_error_weyland('No se pudo verificar la IPv4 publica del equipo') from None


CAMPOS = {
    'EMAIL_REMITENTE': ('SMTP', 'USER'),
    'EMAIL_PASSWORD': ('SMTP', 'PWD'),
    'MONITOR_USER': ('MONITOR', 'USER'),
    'MONITOR_PASSWORD': ('MONITOR', 'PWD'),
    'DB_USER': ('SQL', 'USER'),
    'DB_PASSWORD': ('SQL', 'PWD'),
}


IDENTIDAD = ('CREDENCIALES_EMPRESA', 'CREDENCIALES_VM')


# ======================
# FUNCIONES DE CREDENCIALES Y CONFIGURACIÓN
# ======================
def nombres_estandar(valores):
    """Calcula los nombres de credenciales según la empresa y la máquina configuradas."""
    empresa = str(valores.get('CREDENCIALES_EMPRESA') or '').strip().upper()
    vm = str(valores.get('CREDENCIALES_VM') or '').strip().upper()
    if not empresa and not vm:
        return {}
    if not re.fullmatch(r'[A-Z][A-Z0-9_]*', empresa) or not re.fullmatch(r'MV[A-Z0-9]+', vm):
        raise ValueError('Configurar CREDENCIALES_EMPRESA y CREDENCIALES_VM con identificadores validos')
    prefijo = 'WEYLAND' if empresa == 'WEYLAND' else 'WEYLAND_' + empresa
    return {interno: f'{prefijo}_{sistema}_{vm}_{tipo}'
            for interno, (sistema, tipo) in CAMPOS.items()}


def normalizar_credenciales(valores):
    """Acepta nombres anteriores; alias contradictorios fallan sin exponer secretos."""
    datos = {}
    for nombre, valor in valores.items():
        clave = nombre.upper()
        if clave in datos and datos[clave] != valor and clave in CAMPOS:
            raise ValueError('Nombres duplicados de credencial: ' + clave)
        datos[clave] = valor
    for interno in ('EMAIL_REMITENTE','EMAIL_PASSWORD'):
        referencia = 'SECRET_' + interno
        if referencia not in datos:
            continue
        secreto = str(datos.pop(referencia) or '')
        if secreto.startswith('valor:') and str(datos.get('ENTORNO') or 'DEV').upper() in ('DEV','DESARROLLO'):
            if datos.get(interno) not in (None, '', secreto[6:]):
                raise ValueError(referencia + ' contradice la credencial anterior')
            datos[interno] = secreto[6:]
        elif not secreto:
            datos[interno] = ''
        else:
            raise ValueError(referencia + ' requiere resolucion explicita; Azure permanece desactivado')
    for interno, nuevo in nombres_estandar(datos).items():
        if nuevo not in datos:
            continue
        anterior, actual = datos.get(interno), datos.pop(nuevo)
        if anterior not in (None, '') and actual not in (None, '') and anterior != actual:
            raise ValueError(f'Credenciales incompatibles entre {interno} y {nuevo}')
        datos[interno] = actual if actual not in (None, '') else anterior
    return datos


def combinar_configuracion(archivo, entorno):
    """La inyeccion por entorno prevalece, tambien al cambiar de nombre de variable."""
    archivo = {k.upper(): v for k, v in archivo.items()}
    entorno = {k.upper(): v for k, v in entorno.items()}
    identidad = {k: entorno.get(k, archivo.get(k)) for k in IDENTIDAD}
    return {**normalizar_credenciales({**archivo, **identidad}),
            **normalizar_credenciales({**entorno, **identidad})}


def leer_valores(archivo=None):
    """Lee los ajustes privados a demanda y da prioridad a las variables del proceso."""
    from dotenv import dotenv_values

    ruta = Path(archivo) if archivo else ARCHIVO_ENV
    return combinar_configuracion(dotenv_values(ruta), os.environ)


def leer_credencial(nombre):
    """Retorna el valor literal; los passwords nunca se recortan."""
    return normalizar_credenciales(os.environ).get(nombre.upper())


CONTEXTO_EJECUCION = ContextVar('contexto_bot', default=None)
IDENTIFICADOR_LOCAL = ContextVar('identificador_local', default=None)


# ======================
# FUNCIONES DE CONTEXTO Y TRAZABILIDAD
# ======================
def actual():
    """Recupera el contexto vigente o construye sus identificadores desde el entorno."""
    guardado = CONTEXTO_EJECUCION.get()
    if guardado is not None:
        return dict(guardado)
    valor = os.getenv('WEYLAND_SOLICITUD_ID', '').strip()
    identificador = int(valor) if valor.isdecimal() and int(valor) > 0 else None
    activacion = os.getenv('BOT_ACTIVACION_ID', '').strip()
    return {'solicitud_id': identificador, 'ejecucion_id_web': identificador,
            'activacion_id': activacion if re.fullmatch(r'[a-f0-9]{32}', activacion) else None}


@contextmanager
def contexto(datos=None, solicitud_id=None):
    """Valida y activa la trazabilidad temporal, restaura la anterior y enriquece las excepciones."""
    datos = dict(datos or actual())
    if solicitud_id is not None:
        datos.update(solicitud_id=solicitud_id, ejecucion_id_web=solicitud_id)
    datos['activacion_id'] = datos.get('activacion_id') or uuid4().hex
    if (not re.fullmatch(r'[a-f0-9]{32}', str(datos['activacion_id']))
            or any(datos.get(k) is not None and (type(datos[k]) is not int or datos[k] < 1)
                   for k in ('solicitud_id', 'ejecucion_id_web'))):
        raise ValueError('Contexto de trazabilidad invalido')
    token = CONTEXTO_EJECUCION.set(datos)
    try:
        yield datos
    except Exception as error:
        if not hasattr(error, 'contexto_trazabilidad'):
            error.contexto_trazabilidad = dict(datos)
        raise
    finally:
        CONTEXTO_EJECUCION.reset(token)


def metadatos():
    """Devuelve la trazabilidad actual junto con la fecha UTC de generación."""
    return {**actual(), 'generado_en': datetime.now(timezone.utc).isoformat()}




# ======================
# FUNCIONES DE RESOLUCIÓN DE LA RUTA BASE
# ======================
def resolver_ruta_base(valor):
    """Resuelve la raíz operativa absoluta usando la carpeta del proyecto cuando corresponde."""
    valor =(valor or "").strip()
    if not valor:
        return RUTA_PROYECTO
    ruta = Path(valor)
    if not ruta.is_absolute():
        ruta = RUTA_PROYECTO / ruta
    return ruta.resolve()


RUTA_BASE = RUTA_PROYECTO
RUTA_CONFIG = RUTA_PROYECTO / "config"
RUTA_LOGS = None
RUTA_HISTORICO = None
RUTA_LOG_ACTUAL = None
RUTA_RECURSOS = RUTA_PROYECTO / "recursos"
RUTA_IMAGENES = RUTA_RECURSOS / "imagenes"
RUTA_TEMPLATES = RUTA_RECURSOS / "templates"
RUTA_PROCESADOS = RUTA_BASE / "procesados"
RUTA_REPORTES = RUTA_BASE / "reportes"
RUTA_TEMPORALES = RUTA_BASE / "temporales"


# ======================
# FUNCIONES DE LECTURA Y VALIDACIÓN DE VARIABLES
# ======================
def obtener_variable_opcional(nombre, defecto=None):
    """Lee una variable o credencial normalizada y utiliza el valor predeterminado si está vacía."""
    valor = (leer_credencial(nombre) if nombre.upper() in CAMPOS
             else os.getenv(nombre.upper(), os.getenv(nombre)))
    if valor is None or not str(valor).strip():
        return defecto
    return str(valor).strip()


def obtener_variable_obligatoria(nombre):
    """Exige que exista un valor de configuración no vacío."""
    valor = obtener_variable_opcional(nombre)
    if valor is None:
        raise RuntimeError(f"falta variable obligatoria: {nombre}")
    return valor


def obtener_entero(nombre, defecto=None):
    """Convierte una variable a entero y explica cualquier valor inválido."""
    valor = obtener_variable_opcional(nombre)
    if valor is None:
        return defecto
    try:
        return int(valor)
    except ValueError:
        raise RuntimeError(f"Valor invalido para {nombre} : {valor}. Debe ser un numero entero")


def obtener_entero_positivo(nombre, defecto=None):
    """Exige un entero configurado mayor que cero."""
    valor = obtener_entero(nombre, defecto)
    if valor is None:
        raise RuntimeError(f"falta variable obligatoria: {nombre}")
    if valor <= 0:
        raise RuntimeError(f"Valor invalido para {nombre}, debe ser un valor positivo")
    return valor


def obtener_decimal(nombre, defecto=None):
    """Convierte una variable a decimal conservando su valor predeterminado."""
    valor = obtener_variable_opcional(nombre)
    if valor is None:
        return defecto
    try:
        return float(valor)
    except ValueError:
        raise RuntimeError(f"Valor invalido para {nombre}: {valor} debe ser un numero.")


def obtener_booleano(nombre, defecto=False):
    """Interpreta los valores booleanos admitidos y rechaza otros textos."""
    valor = obtener_variable_opcional(nombre)
    if valor is None:
        return defecto
    normalizado = valor.strip().upper()
    if normalizado in ("TRUE", "SI", "1", "YES", "Y"):
        return True
    if normalizado in ("FALSE", "NO", "0", "N"):
        return False
    raise RuntimeError(f"Valor booleano invalido para {nombre}")


def ruta_proyecto(valor, defecto):
    """Resuelve una ruta absoluta o la hace relativa a la raíz operativa."""
    ruta = valor or defecto
    ruta_path = Path(ruta)
    if ruta_path.is_absolute():
        return str(ruta_path)
    return str(RUTA_BASE / ruta_path)


RUTA_INPUT = None
def leer_automate(valores):
    """Devuelve el modo explícito. None conserva la configuración de instalaciones previas."""
    valor = valores.get('AUTOMATE')
    if valor is None:
        if 'AUTOMATE' in valores:
            raise ValueError('AUTOMATE debe ser SI o NO; no puede estar vacío')
        return None
    modo = str(valor).strip().upper()
    if modo not in ('SI', 'NO'):
        raise ValueError('AUTOMATE debe ser SI o NO')
    leer_extensiones_automate(valores)
    return modo == 'SI'


def leer_extensiones_automate(valores):
    """Normaliza las extensiones del perfil nuevo y conserva el de instalaciones previas."""
    configuradas = valores.get('AUTOMATE_EXTENSIONES_INPUT')
    modo = str(valores.get('AUTOMATE', '')).strip().upper()
    if modo in ('SI', 'NO') and not str(configuradas or '').strip():
        return EXTENSIONES_EXCEL
    if configuradas is None and valores.get('AUTOMATE') is None:
        return None
    extensiones = tuple(dict.fromkeys(
        '.' + parte.strip().lower().lstrip('.') for parte in str(configuradas or '').split(',')
        if parte.strip()
    ))
    if not extensiones or any(not re.fullmatch(r'\.[a-z0-9]+', ext) for ext in extensiones):
        raise ValueError('AUTOMATE_EXTENSIONES_INPUT requiere extensiones válidas')
    return extensiones


def filtrar_extensiones_input(rutas, extensiones=None):
    """Descarta entradas de extensiones ajenas al proceso."""
    if extensiones is None:
        extensiones = leer_extensiones_automate(os.environ)
    if extensiones is None:
        return list(rutas)
    aceptadas = []
    logger = logging.getLogger('ENTRADAS')
    for ruta in rutas:
        if ruta.suffix.lower() in extensiones:
            aceptadas.append(ruta)
        else:
            logger.warning('EXTENSIÓN NO PERMITIDA: %r', ruta.name)
    return aceptadas


def normalizar_automate(valores):
    """Traduce el perfil Weyland al contrato de transporte existente."""
    valores = dict(valores)
    if str(valores.get('AUTOMATE') or '').strip().upper() == 'NO':
        return valores
    if 'SECRET_AUTOMATE_API_KEY' in valores:
        referencia = str(valores['SECRET_AUTOMATE_API_KEY'] or '')
        entorno = str(valores.get('ENTORNO') or 'DEV').strip().upper()
        if referencia.startswith('valor:') and entorno in ('DEV', 'DESARROLLO'):
            valores['BACKEND_API_KEY'] = referencia[6:]
        elif referencia:
            raise ValueError('SECRET_AUTOMATE_API_KEY requiere resolución explícita; Azure no se activa en este perfil')
        else:
            valores['BACKEND_API_KEY'] = ''
    if valores.get('AUTOMATE_VERSION_BOT'):
        valores['BACKEND_BOT_VERSION'] = str(valores['AUTOMATE_VERSION_BOT']).strip()

    if valores.get('AUTOMATE') is None or not leer_automate(valores):
        return valores
    url = str(valores.get('AUTOMATE_URL') or valores.get('BACKEND_API_URL') or '').strip().rstrip('/')
    if not url:
        raise ValueError('Falta AUTOMATE_URL')
    from urllib.parse import urlsplit

    if not urlsplit(url).path:
        url += '/api'
    timeout = (valores.get('AUTOMATE_TIMEOUT_SEGUNDOS')
               or valores.get('BACKEND_TIMEOUT_LECTURA')
               or valores.get('BACKEND_TIMEOUT_CONEXION') or '30')
    return {**valores, 'BACKEND_API_URL': url, 'BACKEND_TIMEOUT_CONEXION': timeout,
            'BACKEND_TIMEOUT_LECTURA': timeout}


valores_automate = None
modo_automate = None
BACKEND_ACTIVO = None


def obtener_decimal_positivo(nombre, defecto):
    """Exige un número finito mayor que cero para límites y tiempos operativos."""
    valor = obtener_decimal(nombre, defecto)
    if valor is None or not math.isfinite(valor) or valor <= 0:
        raise RuntimeError(f'{nombre} debe ser un número positivo y finito')
    return valor


# Ajustes operativos: los valores efectivos proceden de .env o del entorno.
BACKEND_MAX_BYTES = 20 * 1024 * 1024
BACKEND_MAX_PAGINAS = 100
BACKEND_MAX_INPUTS = 100
BACKEND_MAX_INPUTS_BYTES = 100 * 1024 * 1024
ARCHIVO_REINTENTOS = 5
MAX_PRODUCTOS_POR_BUSQUEDA = None
RPA_JS_REINTENTOS = None
RPA_DOM_REINTENTOS = None
MAX_EXCEL_ENTRADAS_ZIP = None
SMTP_TIMEOUT = None
DB_TIMEOUT = 30
CORREO_DB_TIMEOUT = 30
RPA_HTTP_TIMEOUT = None
RPA_CIERRE_TIMEOUT = None
RPA_SONDEO_INTERVALO = None
RPA_JS_PAUSA = None
RPA_CAPTURA_PAUSA = None
RPA_RESULTADOS_INTERVALO = None
RPA_ESCRITURA_PAUSA = None
REINTENTOS_PAUSA = None
REINTENTOS_PAUSA_MAX = None
ARCHIVO_REINTENTO_PAUSA = 0.05
DEPENDENCIAS_TIMEOUT = None



NOMBRE_PROCESO = None
NOMBRE_PROCESO_TEXTO = None
ID_EJECUCION_ENV = None
ID_EJECUCION_ARRANQUE = ContextVar('id_ejecucion_arranque', default=None)


def id_manual_actual():
    """Recupera el valor consumido en esta corrida, incluso si fue vacío."""
    valor = ID_EJECUCION_ARRANQUE.get()
    return ID_EJECUCION_ENV if valor is None else valor
REINTENTOS_MAX = None
MAX_REINTENTOS = None
MAX_REINTENTOS_CORREO = None
RPA_HEADLESS = None
RPA_TIMEOUT = None
RPA_CHROME_PUERTO = None



# ======================
# FUNCIONES DE VALIDACIÓN DE CHROME
# ======================
def validar_url_chrome(valor):
    """Acepta una dirección HTTP local sin credenciales, rutas ni parámetros."""
    try:
        url = urlsplit(valor)
        host = url.hostname
        local = host == 'localhost' or bool(host and ipaddress.ip_address(host).is_loopback)
        if (url.scheme != 'http' or not local or url.username is not None
                or url.password is not None or url.path not in ('', '/')
                or url.query or url.fragment or url.port is None or not 1 <= url.port <= 65535):
            raise ValueError
        return url.geturl().rstrip('/'), host, url.port
    except ValueError:
        raise RuntimeError('RPA_CHROME_URL debe ser una URL HTTP local con puerto, sin credenciales ni rutas') from None


RPA_CHROME_URL = None
RPA_CHROME_HOST = None
RPA_CHROME_PUERTO = None


RPA_ESPERA_MAX = None
nombre_sqlite = None
RUTA_DB_SQLITE = None
EXCEL_ENTRADA = None
LISTA_DISTRIBUCION_CORREO = None
LISTA_DISTRIBUCION_ERROR = None
EXCEL_SALIDA = None
CARPETA_CAPTURAS = None
RETENCIONES_LOGS_MESES = None
RETENCION_HISTORICO_MESES = None


# ======================
# FUNCIONES DE LOGGING Y RETENCIÓN
# ======================
class FiltroContexto(logging.Filter):
    def filter(self, record):
        """Añade al registro de log los identificadores y el módulo de la ejecución actual."""
        completar_contexto_log(record)
        if not hasattr(record, "id_ejecucion"):
            record.id_ejecucion = "SIN_ID"
        if not hasattr(record, "modulo"):
            record.modulo = "CONFIGURACIÓN"
        record.modulo = str(record.modulo).replace("_", " ").upper()
        return filtrar_excepcion(record)


def configurar_logging():
    """Configura el log mensual, su formato de trazabilidad y la retención de archivos antiguos."""
    global RUTA_LOG_ACTUAL
    RUTA_LOGS.mkdir(parents=True, exist_ok=True)

    nombre_log = NOMBRE_PROCESO.lower().replace(" ", "_")
    ruta_log = RUTA_LOGS / f"{nombre_log}_{datetime.now():%Y_%m}.log"

    RUTA_LOG_ACTUAL = ruta_log
    logger = logging.getLogger(NOMBRE_PROCESO)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    formato = logging.Formatter(FORMATO_LOG, datefmt='%Y-%m-%d %H:%M:%S')

    filtro_contexto = FiltroContexto()

    consola = logging.StreamHandler()
    consola.setFormatter(formato)
    consola.addFilter(filtro_contexto)

    archivo = logging.FileHandler(ruta_log, mode="a", encoding="utf-8")
    archivo.setFormatter(formato)
    archivo.addFilter(filtro_contexto)

    logger.addHandler(consola)
    logger.addHandler(archivo)

    obtener_logger("CONFIGURACIÓN").info('LOG MENSUAL CONFIGURADO.')

    limpiar_logs_antiguos(logger, ruta_log)
    limpiar_archivos_antiguos(RUTA_PROYECTO / "fallos", "FALLO_*.md", RETENCIONES_LOGS_MESES)


def limpiar_logs_antiguos(logger, ruta_log_actual):
    """Elimina únicamente los logs del proceso que superan la retención configurada."""
    nombre_log = NOMBRE_PROCESO.lower().replace(" ", "_")
    indice_mes_actual = datetime.now().year * 12 + datetime.now().month

    for ruta_log in RUTA_LOGS.glob(f"{nombre_log}_????_??.log"):
        if ruta_log.resolve() == ruta_log_actual.resolve():
            continue

        try:
            partes = ruta_log.stem.rsplit("_", 2)
            anio = int(partes[-2])
            mes = int(partes[-1])

            indice_mes_log = anio * 12 + mes
            antiguedad_meses = indice_mes_actual - indice_mes_log

            if antiguedad_meses >= RETENCIONES_LOGS_MESES:
                ruta_log.unlink()
                logger.info(f'ARCHIVO DE LOG ANTIGUO ELIMINADO: {ruta_log.name}')

        except (ValueError, IndexError):
            logger.warning(f'NO SE PUDO DETERMINAR LA FECHA DEL ARCHIVO DE LOG: {ruta_log.name}')

        except Exception:
            logger.exception(f'NO SE PUDO ELIMINAR EL ARCHIVO DE LOG ANTIGUO: {ruta_log.name}')


def obtener_logger(modulo, id_ejecucion_logger=None):
    """Obtiene el logger del módulo incorporando la identificación local y el contexto."""
    if id_ejecucion_logger is None:
        id_ejecucion_logger = IDENTIFICADOR_LOCAL.get() or actual().get('id_ejecucion_local')
        if id_ejecucion_logger is None:
            id_ejecucion_logger = "SIN_ID"

    logger = logging.getLogger(NOMBRE_PROCESO)
    preparar_consola(logger)
    return logging.LoggerAdapter(
        logger,
        {
            "id_ejecucion": id_ejecucion_logger,
            "modulo": str(modulo).replace("_", " ").upper()
        }
    )


# ======================
# FUNCIONES DE FECHA Y REGISTRO
# ======================
def ahora():
    """Devuelve la fecha y hora local en el formato utilizado por la base de datos."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def slug(texto):
    """Normaliza un texto para utilizarlo en nombres de evidencia."""
    return re.sub(r"[^0-9-a-zA-Z]+", "_", str(texto)).strip("_")[:40] or "tarea"


def registrar(mensaje, modulo="GENERAL"):
    """Registra un mensaje con el logger y el módulo indicados."""
    obtener_logger(modulo).info(mensaje)


@contextmanager
def ambito_identificacion():
    """Aísla el ID local de una invocación y restaura el contexto al terminar."""
    token = IDENTIFICADOR_LOCAL.set(None)
    try:
        yield
    except Exception as error:
        if not hasattr(error, 'id_ejecucion_local'):
            error.id_ejecucion_local = IDENTIFICADOR_LOCAL.get() or actual().get('id_ejecucion_local')
        raise
    finally:
        IDENTIFICADOR_LOCAL.reset(token)


# ======================
# FUNCIONES DE CONFIGURACIÓN INICIAL
# ======================
def interpretar_id_ejecucion(valor):
    """Admite el ID fechado y los identificadores guardados por versiones anteriores."""

    if not valor:
        return None
    if valor.isdecimal() and int(valor) > 0:
        return int(valor)
    if re.fullmatch(r"[a-f0-9]{32}", valor):
        return valor
    if fecha_id_ejecucion(valor) is None:
        raise ValueError("ID_EJECUCION no corresponde a una fecha y hora válidas")
    return valor


def validar_perfil_sqlite():
    """Comprueba entorno y SQLite en solo lectura antes de interpretar el ID."""
    if obtener_variable_opcional("ENTORNO", "DESARROLLO").upper() not in ("DEV", "DESARROLLO"):
        raise ValueError("ENTORNO debe ser DESARROLLO mientras se usa SQLite")
    if obtener_variable_opcional("MOTOR_BD", "sqlite").lower() != "sqlite":
        raise ValueError("MOTOR_BD debe ser sqlite en DESARROLLO")
    revisar_integridad(RUTA_DB_SQLITE)


def configuracion_inicial():
    """Inicia logging, verifica SQLite e inicializa la base y la identificación del proceso."""
    cargar_configuracion()
    global AUTOMATE_CIERRE
    AUTOMATE_CIERRE = validar_ajustes_tecnicos(leer_valores(), RUTA_PROYECTO)
    CONTEXTO_LOG.set(None)
    id_ejecucion = None
    configurar_logging()
    validar_perfil_sqlite()
    configurar_base_datos(RUTA_DB_SQLITE)
    logger = obtener_logger("CONFIGURACIÓN")
    logger.info("INICIANDO CONFIGURACIÓN INICIAL")

    id_ejecucion = interpretar_id_ejecucion(id_manual_actual())
    IDENTIFICADOR_LOCAL.set(id_ejecucion)
    logger = obtener_logger("CONFIGURACIÓN", id_ejecucion)
    logger.info("CONFIGURACIÓN INICIAL FINALIZADA CORRECTAMENTE")
    logger.info("ID DE EJECUCIÓN: %s", id_ejecucion or "SIN_ID (PENDIENTE DE ASIGNACIÓN POR WEYLAND)")
    return id_ejecucion


MODULO_CORREO = None
MODULO_CORREO_INICIAL = None
MODULO_AUTOMATIZACION_SUPERMERCADOS = None
MODULO_SCRAPING = None

# ======================
# ERRORES Y VALIDACIONES DE ARRANQUE
# ======================
def crear_error_arranque(mensaje):
    return crear_error_clasificado(mensaje, 'ErrorArranque')


def probar_directorio(ruta):
    """Comprueba que un directorio operativo pueda crearse y recibir archivos temporales."""
    ruta = Path(ruta)
    ruta.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=ruta, prefix='verificacion_', suffix='.tmp'):
        pass


def validar_configuracion(config):
    """Valida los ajustes, flags, carpetas y requisitos de correo antes del negocio."""
    for nombre in ('RPA_TIMEOUT', 'RPA_ESPERA_MAX', 'MAX_REINTENTOS', 'MAX_REINTENTOS_CORREO', 'RETENCIONES_LOGS_MESES'):
        valor = getattr(config, nombre)
        if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor) or valor <= 0:
            raise crear_error_arranque(f'{nombre} debe ser un numero positivo y finito')
    if config.REINTENTOS_MAX < 0:
        raise crear_error_arranque('REINTENTOS_MAX no puede ser negativo')
    interpretar_id_ejecucion(config.id_manual_actual())
    for nombre in ('MODULO_AUTOMATIZACION_SUPERMERCADOS', 'MODULO_SCRAPING', 'MODULO_CORREO', 'MODULO_CORREO_INICIAL', 'RPA_HEADLESS'):
        valor = os.getenv(nombre)
        if valor is not None and valor.strip() and valor.strip().upper() not in (
                'TRUE', 'SI', '1', 'YES', 'Y', 'FALSE', 'NO', '0', 'N'):
            raise crear_error_arranque(f'{nombre} contiene un booleano invalido')
    for ruta in (config.RUTA_LOGS, config.RUTA_REPORTES, config.RUTA_TEMPORALES,
                 Path(config.RUTA_DB_SQLITE).parent, Path(config.EXCEL_SALIDA).parent,
                 Path(config.CARPETA_CAPTURAS)):
        probar_directorio(ruta)
    if config.MODULO_CORREO:
        for nombre in ('smtp_server', 'email_remitente', 'email_password'):
            if not config.obtener_variable_opcional(nombre):
                raise crear_error_arranque(f'Correo habilitado pero falta {nombre}; configurar o desactivar MODULO_CORREO')
        try:
            puerto = int(config.obtener_variable_opcional('smtp_port', '587'))
        except ValueError:
            raise crear_error_arranque('smtp_port debe ser un entero') from None
        if not 1 <= puerto <= 65535 or not config.LISTA_DISTRIBUCION_ERROR.strip():
            raise crear_error_arranque('Revisar smtp_port y LISTA_DISTRIBUCION_ERROR del correo habilitado')



def validar_dependencias(raiz):
    """Comprueba las versiones de Python y Node.js y localiza un ejecutable de Chrome."""
    if sys.version_info < (3, 11):
        raise crear_error_arranque('Se requiere Python 3.11 o posterior')
    nodo = shutil.which('node')
    if not nodo:
        raise crear_error_arranque('Falta Node.js 22 o posterior en PATH')
    resultado = subprocess.run([nodo, '--version'], capture_output=True, text=True, timeout=DEPENDENCIAS_TIMEOUT, check=True)
    if int(resultado.stdout.strip().lstrip('v').split('.')[0]) < 22:
        raise crear_error_arranque('Se requiere Node.js 22 o posterior')
    candidatos = [os.getenv('CHROME_PATH'),
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        str(Path(os.getenv('LOCALAPPDATA', '')) / 'Google/Chrome/Application/chrome.exe'),
        shutil.which('google-chrome'), shutil.which('chromium')]
    chrome = next((p for p in candidatos if p and Path(p).is_file()), None)
    if not chrome:
        raise crear_error_arranque('No se encontro Chrome; configurar CHROME_PATH')
    return str(Path(chrome).resolve())






# ======================
# LOGS COMUNES Y ETAPAS DE WEYLAND
# ======================

CONTEXTO_LOG = ContextVar('contexto_log_weyland', default=None)
FORMATO_LOG = '%(asctime)s [%(levelname)s] [%(name)s] [ID:%(id_ejecucion)s] [%(modulo)s] [SOLICITUD:%(solicitud_id)s] [EJECUCION_WEB:%(ejecucion_web_id)s] [ACTIVACION:%(activacion_id)s] %(message)s'


def completar_contexto_log(record):
    """Completa trazabilidad sin alterar Queue, IDs de negocio ni checkpoints."""
    actual_web = actual()
    guardado = CONTEXTO_LOG.get() or {}
    if getattr(record, 'id_ejecucion', 'SIN_ID') in (None, '', 'SIN_ID'):
        record.id_ejecucion = guardado.get('id_ejecucion') or 'SIN_ID'
    for campo, origen, defecto in (
        ('solicitud_id', 'solicitud_id', 'SIN_SOLICITUD'),
        ('ejecucion_web_id', 'ejecucion_id_web', 'SIN_SOLICITUD'),
        ('activacion_id', 'activacion_id', 'SIN_ACTIVACION'),
    ):
        if getattr(record, campo, defecto) in (None, '', defecto):
            setattr(record, campo, actual_web.get(origen) or guardado.get(campo) or defecto)
    return True


def registrar_etapa_log(etapa, estado=None, *, detalle='', nivel=logging.INFO):
    """Registra solo etapa e identificadores; nunca payloads, credenciales ni tokens."""
    if estado:
        anterior = CONTEXTO_LOG.get() or {}
        datos = {
            'id_ejecucion': estado.get('id_ejecucion_bot') or anterior.get('id_ejecucion') or 'SIN_ID',
            'solicitud_id': estado.get('ejecucion_id') or anterior.get('solicitud_id') or 'SIN_SOLICITUD',
            'ejecucion_web_id': estado.get('ejecucion_id') or anterior.get('ejecucion_web_id') or 'SIN_SOLICITUD',
            'activacion_id': estado.get('id_externo') or anterior.get('activacion_id') or 'SIN_ACTIVACION',
        }
        CONTEXTO_LOG.set(datos)
    else:
        datos = dict(CONTEXTO_LOG.get() or {})
    logger = obtener_logger('AUTOMATE', datos.get('id_ejecucion'))
    # LoggerAdapter conserva sus propios extra; crear uno completo evita perder correlación.
    contexto = dict(logger.extra)
    contexto.update(datos)
    logging.LoggerAdapter(logger.logger, contexto).log(
        nivel, 'ETAPA: %s%s', etapa, (' | ' + detalle) if detalle else '')


# Conexión de infraestructura; las funciones públicas de Automate usan este contexto.
CLIENTE_AUTOMATE = None
AUTOMATE_EJECUCION_ID = None

MODO_REPROCESO_ACTUAL = None

USA_INPUTS = True
INPUTS_OBLIGATORIOS = True

from config.base_datos import comprobar_integridad_sqlite as revisar_integridad, revisar_base_operativa

AUTOMATE_CIERRE = "reporte"


MAX_ARCHIVO = None
MAX_EXPANDIDO = None
MAX_FILAS = None
MAX_COLUMNAS = None


def cargar_configuracion():
    """Carga el perfil técnico al iniciar; importar el módulo no lee .env."""
    global ARCHIVO_REINTENTOS, ARCHIVO_REINTENTO_PAUSA, BACKEND_ACTIVO, BACKEND_MAX_BYTES, BACKEND_MAX_INPUTS, BACKEND_MAX_INPUTS_BYTES, BACKEND_MAX_PAGINAS, CARPETA_CAPTURAS, CORREO_DB_TIMEOUT, DB_TIMEOUT, DEPENDENCIAS_TIMEOUT, EXCEL_ENTRADA, EXCEL_SALIDA, ID_EJECUCION_ENV, LISTA_DISTRIBUCION_CORREO, LISTA_DISTRIBUCION_ERROR, MAX_EXCEL_ENTRADAS_ZIP, MAX_PRODUCTOS_POR_BUSQUEDA, MAX_REINTENTOS, MAX_REINTENTOS_CORREO, MODULO_AUTOMATIZACION_SUPERMERCADOS, MODULO_CORREO, MODULO_CORREO_INICIAL, MODULO_SCRAPING, NOMBRE_PROCESO, NOMBRE_PROCESO_TEXTO, REINTENTOS_MAX, REINTENTOS_PAUSA, REINTENTOS_PAUSA_MAX, RETENCIONES_LOGS_MESES, RETENCION_HISTORICO_MESES, RPA_CAPTURA_PAUSA, RPA_CHROME_HOST, RPA_CHROME_PUERTO, RPA_CHROME_URL, RPA_CIERRE_TIMEOUT, RPA_DOM_REINTENTOS, RPA_ESCRITURA_PAUSA, RPA_ESPERA_MAX, RPA_HEADLESS, RPA_HTTP_TIMEOUT, RPA_JS_PAUSA, RPA_JS_REINTENTOS, RPA_RESULTADOS_INTERVALO, RPA_SONDEO_INTERVALO, RPA_TIMEOUT, RUTA_DB_SQLITE, RUTA_HISTORICO, RUTA_INPUT, RUTA_LOGS, SMTP_TIMEOUT, modo_automate, nombre_sqlite, valores_automate
    global MAX_ARCHIVO, MAX_EXPANDIDO, MAX_FILAS, MAX_COLUMNAS
    load_dotenv(ARCHIVO_ENV)
    validar_ajustes_tecnicos(leer_valores(), RUTA_PROYECTO)
    MAX_ARCHIVO = obtener_entero_positivo('MAX_ARCHIVO', 20971520)
    MAX_EXPANDIDO = obtener_entero_positivo('MAX_EXPANDIDO', 104857600)
    MAX_FILAS = obtener_entero_positivo('MAX_FILAS', 50000)
    MAX_COLUMNAS = obtener_entero_positivo('MAX_COLUMNAS', 100)
    RUTA_LOGS = (RUTA_BASE / os.getenv("RUTA_LOGS", "logs")).resolve()
    RUTA_HISTORICO = (RUTA_BASE / os.getenv("RUTA_HISTORICO", "historico")).resolve()
    RUTA_INPUT = Path(ruta_proyecto(obtener_variable_opcional('CARPETA_INPUTS'), 'input'))
    valores_automate = normalizar_automate(leer_valores())
    modo_automate = leer_automate(valores_automate)
    if modo_automate is None and 'BACKEND_ACTIVO' not in valores_automate:
        modo_automate = True
    BACKEND_ACTIVO = (obtener_booleano('BACKEND_ACTIVO')
                      if modo_automate is None else modo_automate)
    BACKEND_MAX_BYTES = obtener_entero_positivo('BACKEND_MAX_BYTES', 20971520)
    BACKEND_MAX_PAGINAS = obtener_entero_positivo('BACKEND_MAX_PAGINAS', 100)
    BACKEND_MAX_INPUTS = obtener_entero_positivo('BACKEND_MAX_INPUTS', 100)
    BACKEND_MAX_INPUTS_BYTES = obtener_entero_positivo('BACKEND_MAX_INPUTS_BYTES', 104857600)
    ARCHIVO_REINTENTOS = obtener_entero_positivo('ARCHIVO_REINTENTOS', 5)
    MAX_PRODUCTOS_POR_BUSQUEDA = obtener_entero_positivo('MAX_PRODUCTOS_POR_BUSQUEDA', 5)
    RPA_JS_REINTENTOS = obtener_entero_positivo('RPA_JS_REINTENTOS', 3)
    RPA_DOM_REINTENTOS = obtener_entero_positivo('RPA_DOM_REINTENTOS', 2)
    MAX_EXCEL_ENTRADAS_ZIP = obtener_entero_positivo('MAX_EXCEL_ENTRADAS_ZIP', 2000)
    SMTP_TIMEOUT = obtener_decimal_positivo('SMTP_TIMEOUT', 30)
    DB_TIMEOUT = obtener_decimal_positivo('DB_TIMEOUT', 30)
    CORREO_DB_TIMEOUT = obtener_decimal_positivo('CORREO_DB_TIMEOUT', 30)
    RPA_HTTP_TIMEOUT = obtener_decimal_positivo('RPA_HTTP_TIMEOUT', 2)
    RPA_CIERRE_TIMEOUT = obtener_decimal_positivo('RPA_CIERRE_TIMEOUT', 3)
    RPA_SONDEO_INTERVALO = obtener_decimal_positivo('RPA_SONDEO_INTERVALO', 0.2)
    RPA_JS_PAUSA = obtener_decimal_positivo('RPA_JS_PAUSA', 1)
    RPA_CAPTURA_PAUSA = obtener_decimal_positivo('RPA_CAPTURA_PAUSA', 3)
    RPA_RESULTADOS_INTERVALO = obtener_decimal_positivo('RPA_RESULTADOS_INTERVALO', 1.5)
    RPA_ESCRITURA_PAUSA = obtener_decimal_positivo('RPA_ESCRITURA_PAUSA', 0.5)
    REINTENTOS_PAUSA = obtener_decimal_positivo('REINTENTOS_PAUSA', 2)
    REINTENTOS_PAUSA_MAX = obtener_decimal_positivo('REINTENTOS_PAUSA_MAX', 5)
    ARCHIVO_REINTENTO_PAUSA = obtener_decimal_positivo('ARCHIVO_REINTENTO_PAUSA', 0.05)
    DEPENDENCIAS_TIMEOUT = obtener_decimal_positivo('DEPENDENCIAS_TIMEOUT', 10)
    NOMBRE_PROCESO = obtener_variable_opcional("NOMBRE_PROCESO", "SCRAPER_PRECIOS").upper()
    NOMBRE_PROCESO_TEXTO = obtener_variable_opcional("NOMBRE_PROCESO_TEXTO", "Robot que saca los precios de los supermercados")
    ID_EJECUCION_ENV = obtener_variable_opcional("ID_EJECUCION", "")
    REINTENTOS_MAX = obtener_entero("REINTENTOS_MAX", 2)
    MAX_REINTENTOS = obtener_entero_positivo("MAX_REINTENTOS", REINTENTOS_MAX + 1)
    MAX_REINTENTOS_CORREO = obtener_entero_positivo("MAX_REINTENTOS_CORREO",3)
    RPA_HEADLESS = obtener_booleano("RPA_HEADLESS", False)
    RPA_TIMEOUT = obtener_entero("RPA_TIMEOUT",20)
    RPA_CHROME_PUERTO = obtener_entero("RPA_CHROME_PUERTO", 9222)
    if not 1 <= RPA_CHROME_PUERTO <= 65535:
        raise RuntimeError("RPA_CHROME_PUERTO debe estar entre 1 y 65535")
    RPA_CHROME_URL, RPA_CHROME_HOST, RPA_CHROME_PUERTO = validar_url_chrome(
        obtener_variable_opcional('RPA_CHROME_URL', f'http://127.0.0.1:{RPA_CHROME_PUERTO}'))
    RPA_ESPERA_MAX = obtener_decimal("RPA_ESPERA_MAX", 30)
    nombre_sqlite = obtener_variable_opcional("DB_SQLITE")
    RUTA_DB_SQLITE = ruta_proyecto(nombre_sqlite or obtener_variable_opcional("DB_PATH"), "temporales/scraper.db")
    EXCEL_ENTRADA = ruta_proyecto(obtener_variable_opcional("EXCEL_ENTRADA"), "input/productos.xlsx")
    LISTA_DISTRIBUCION_CORREO = os.getenv("LISTA_DISTRIBUCION_CORREO", "")
    LISTA_DISTRIBUCION_ERROR = os.getenv("LISTA_DISTRIBUCION_ERROR", "")
    EXCEL_SALIDA = ruta_proyecto(obtener_variable_opcional("EXCEL_SALIDA"),"reportes/resultados.xlsx")
    CARPETA_CAPTURAS = ruta_proyecto(obtener_variable_opcional("CARPETA_CAPTURAS"), "procesados/capturas")
    RETENCIONES_LOGS_MESES = obtener_entero_positivo("RETENCION_LOGS_MESES", 6)
    RETENCION_HISTORICO_MESES = obtener_entero_positivo("RETENCION_HISTORICO_MESES", 18)
    MODULO_CORREO = obtener_booleano("MODULO_CORREO", True)
    MODULO_CORREO_INICIAL = obtener_booleano("MODULO_CORREO_INICIAL", True)
    MODULO_AUTOMATIZACION_SUPERMERCADOS = obtener_booleano(
        "MODULO_AUTOMATIZACION_SUPERMERCADOS", obtener_booleano("MODULO_SCRAPING", True))
    MODULO_SCRAPING = MODULO_AUTOMATIZACION_SUPERMERCADOS
    return sys.modules[__name__]


def validar_ajustes_tecnicos(valores, raiz):
    """Valida el perfil completo antes de abrir SQLite; no lee ni modifica .env."""
    import math
    from urllib.parse import urlsplit

    errores = []
    raiz = Path(raiz).resolve()
    booleanos = ('MODULO_ACME','MODULO_SCRAPING','MODULO_AUTOMATIZACION_SUPERMERCADOS',
        'MODULO_REPORTE','MODULO_CORREO','MODULO_CORREO_INICIAL','ACME_HEADLESS',
        'RPA_HEADLESS','BACKEND_ACTIVO','BACKEND_REFRESH_ACTIVO','BACKEND_PERMITIR_HTTP_LOCAL')
    for nombre in booleanos:
        if nombre in valores and str(valores[nombre]).strip().upper() not in ('TRUE','FALSE','SI','NO','1','0','N','YES','Y'):
            errores.append(nombre + ' debe ser un booleano explicito')
    for nombre in ('MAX_REINTENTOS','MAX_REINTENTOS_CORREO','ACME_MAX_INTENTOS'):
        if nombre not in valores:
            continue
        try:
            n = int(str(valores[nombre]))
            if not 1 <= n <= 20:
                raise ValueError()
        except (ValueError, TypeError):
            errores.append(nombre + ' debe estar entre 1 y 20')
    for nombre in ('ACME_TIMEOUT','RPA_TIMEOUT','RPA_ESPERA_MAX','AUTOMATE_TIMEOUT_SEGUNDOS',
                   'BACKEND_TIMEOUT_CONEXION','BACKEND_TIMEOUT_LECTURA','DB_TIMEOUT','CORREO_DB_TIMEOUT'):
        if nombre in valores:
            try:
                n = float(valores[nombre])
                if not math.isfinite(n) or n <= 0:
                    raise ValueError()
            except (ValueError, TypeError):
                errores.append(nombre + ' debe ser positivo y finito')
    cierre = str(valores.get('AUTOMATE_CIERRE','reporte')).strip().lower()
    if cierre not in ('reporte','etapa_100'):
        errores.append('AUTOMATE_CIERRE debe ser reporte o etapa_100')
    if cierre == 'etapa_100' and not str(valores.get('AUTOMATE_VERSION_BOT') or '').strip():
        errores.append('Falta AUTOMATE_VERSION_BOT para etapa_100')
    if 'AUTOMATE' in valores and str(valores['AUTOMATE']).strip().upper() not in ('SI','NO'):
        errores.append('AUTOMATE debe ser SI o NO')
    base = str(valores.get('RUTA_BASE') or '').strip()
    if base and (raiz / base).resolve() != raiz:
        errores.append('RUTA_BASE se calcula desde el proyecto; configurar carpetas externas por separado')
    db = str(valores.get('DB_SQLITE') or '').strip()
    # El perfil nuevo usa un basename. Las instalaciones heredadas conservan
    # sus rutas .db; un campo opcional vacío mantiene DB_PATH o el default.
    if db and (Path(db).suffix.lower() != '.db'
               or '\x00' in db or '://' in db
               or (Path(db).drive and not Path(db).is_absolute())):
        errores.append('DB_SQLITE debe identificar un archivo .db mediante nombre o ruta')
    for alias in ('DB_PATH','ACME_DB'):
        anterior = str(valores.get(alias) or '').strip()
        if db and anterior and (raiz / anterior).resolve() != (raiz / db).resolve():
            errores.append('DB_SQLITE y ' + alias + ' apuntan a bases diferentes; no se cambia de base en silencio')
    for canonico, alias in (('MAX_REINTENTOS','ACME_MAX_INTENTOS'),
        ('EXCEL_ENTRADA','ACME_FILTROS'),('EXCEL_REPORTES_MENSUALES','ACME_REPORTES_INPUT'),
        ('CARPETA_DESCARGAS','ACME_DESCARGAS'),('MODULO_CORREO','ACME_CORREO_ACTIVO')):
        a,b = valores.get(canonico),valores.get(alias)
        if a not in (None,'') and b not in (None,'') and str(a).strip().lower()!=str(b).strip().lower():
            errores.append(canonico + ' contradice ' + alias)
    modo = str(valores.get('AUTOMATE') or '').strip().upper()
    activo = modo == 'SI' or (not modo and str(valores.get('BACKEND_ACTIVO','true')).strip().lower() in ('true','si','1','yes','y'))
    if activo:
        url = str(valores.get('AUTOMATE_URL') or valores.get('BACKEND_API_URL') or '').strip()
        partes = urlsplit(url)
        if not url or partes.scheme not in ('http','https') or not partes.hostname or partes.username or partes.password or partes.query or partes.fragment:
            errores.append('AUTOMATE_URL debe ser una URL HTTP(S) sin secretos, query ni fragmento')
    if errores:
        error = ValueError('CONFIGURACION TECNICA INVALIDA: ' + ' | '.join(errores))
        error.reglas_configuracion = tuple(errores)
        raise error
    return cierre
