from config import configuracion as ajustes_bot
# ======================
# Import
# ======================

"""Envío SMTP y cola persistente de notificaciones por destinatario."""

from config.archivos import crear_error_clasificado, es_error

from types import SimpleNamespace
from html import escape
from email.message import EmailMessage

import hashlib
import json
import re
import smtplib
import sqlite3
import ssl
import time
from config import configuracion
from config.archivos import bloqueo
from config.configuracion import actual, contexto, leer_credencial, obtener_logger, obtener_variable_opcional
from contextlib import contextmanager
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.utils import formatdate, parseaddr
from pathlib import Path


# ======================
# ERRORES DE ENTREGA DE CORREOS
# ======================
def crear_error_entrega(codigo, *, incierto=False, permanente=False):
    error = crear_error_clasificado(codigo, 'ErrorEntrega')
    error.codigo, error.incierto, error.permanente = codigo, incierto, permanente
    return error


# ======================
# COLA PERSISTENTE DE CORREOS
# ======================



MAX_ADJUNTOS_BYTES = None


# ======================
# FUNCIONES DE DESTINATARIOS Y ADJUNTOS
# ======================
def normalizar_destinatarios(valor):
    """Separa direcciones y elimina duplicados sin distinguir mayúsculas."""
    salida, vistos = [], set()
    for correo in re.split(r"[,;\s]+", valor or ""):
        if correo and correo.casefold() not in vistos:
            salida.append(correo)
            vistos.add(correo.casefold())
    return salida


def destinatarios_evento(evento):
    """Selecciona las listas de distribución de inicio, resultados o fallas."""
    if evento == 'error':
        return normalizar_destinatarios(configuracion.LISTA_DISTRIBUCION_ERROR)
    if evento in ('inicio', 'resultados'):
        return normalizar_destinatarios(configuracion.LISTA_DISTRIBUCION_ERROR + ',' + configuracion.LISTA_DISTRIBUCION_CORREO)
    raise ValueError('Evento de correo desconocido: ' + str(evento))


def adjuntar(mensaje, rutas):
    """Valida los adjuntos y su tamaño total antes de incorporarlos al mensaje."""
    total = 0
    for ruta in rutas or []:
        if not ruta or not Path(ruta).is_file() or Path(ruta).is_symlink():
            raise ValueError('Falta un adjunto regular del correo; no se enviara incompleto')
        if Path(ruta).stat().st_size > configuracion.obtener_entero_positivo('MAX_ADJUNTOS_BYTES') - total:
            raise ValueError(f'Los adjuntos superan MAX_ADJUNTOS_BYTES (limite configurado)')
        with open(ruta, "rb") as archivo:
            contenido = archivo.read(configuracion.obtener_entero_positivo('MAX_ADJUNTOS_BYTES') - total + 1)
        total += len(contenido)
        if total > configuracion.obtener_entero_positivo('MAX_ADJUNTOS_BYTES'):
            raise ValueError(f'Los adjuntos superan MAX_ADJUNTOS_BYTES (limite configurado)')
        adjunto = MIMEApplication(contenido, _substype="octet-stream")
        adjunto.add_header("Content-Disposition", "attachment", filename=Path(ruta).name)
        mensaje.attach(adjunto)


# ======================
# FUNCIONES DE CONSTRUCCIÓN Y ENVÍO DE CORREOS
# ======================
def rellenar_template(ruta, valores):
    """Reemplaza las claves `{Clave}` de la plantilla sin ejecutar contenido dinámico."""

    plantilla = Path(ruta).read_text(encoding='utf-8')
    for marca, valor in valores.items():
        plantilla = plantilla.replace(marca, valor)
    return plantilla


def preparar_cuerpo_html(mensaje, raiz, proceso, cliente, asunto, texto):
    """Agrega alternativas de texto y HTML con los logos disponibles por Content-ID."""

    raiz_recursos = Path(raiz) / 'recursos'
    valores = {
        '{Process}': escape(proceso),
        '{Message}': escape(asunto),
        '{Detail}': escape(texto).replace('\n', '<br>'),
        '{Client}': escape(cliente or proceso),
    }
    imagenes = []
    for clave, nombre in (('{LogoCliente}', 'logo_cliente'), ('{LogoWeyland}', 'logo_weyland')):
        valores[clave] = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='
        for extension in ('.png', '.jpg', '.jpeg', '.gif'):
            ruta = raiz_recursos / 'imagenes' / (nombre + extension)
            if ruta.is_file() and not ruta.is_symlink():
                valores[clave] = f'cid:{nombre}'
                imagenes.append((nombre, ruta, 'jpeg' if extension in ('.jpg', '.jpeg') else extension[1:]))
                break
    mensaje.set_content(texto)
    mensaje.add_alternative(rellenar_template(raiz_recursos / 'templates/email_template.html', valores), subtype='html')
    parte_html = mensaje.get_payload()[-1]
    for nombre, ruta, subtipo in imagenes:
        parte_html.add_related(ruta.read_bytes(), maintype='image', subtype=subtipo, cid=f'<{nombre}>')


def enviar_email(titulo, texto, destinatarios=None, adjuntos=None, *, evento=None):
    """Valida y encola el mensaje dentro de su contexto y procesa su entrega sin duplicarlo."""
    if not configuracion.MODULO_CORREO:
        return False
    with contexto():
        logger = obtener_logger('CORREO')
        remitente = obtener_variable_opcional("email_remitente", "")
        if destinatarios is None:
            destinatarios = destinatarios_evento("resultados")
        destinatarios = normalizar_destinatarios(','.join(destinatarios) if not isinstance(destinatarios, str) else destinatarios)
        destinatarios = [correo.casefold() for correo in destinatarios]
        if (not remitente or not destinatarios or len(destinatarios) > 200
                or any('\r' in valor or '\n' in valor for valor in (titulo, remitente))
                or any(parseaddr(correo)[1] != correo or '@' not in correo for correo in (remitente, *destinatarios))):
            raise ValueError('Remitente, destinatarios o encabezados de correo invalidos')
        datos_contexto = actual()
        if datos_contexto.get('solicitud_id') is not None:
            titulo += f' [Solicitud {datos_contexto["solicitud_id"]}]'
        mensaje = MIMEMultipart()
        mensaje["Subject"] = titulo
        mensaje["From"] = f"Weyland <{remitente}>"
        mensaje["To"] = ", ".join(destinatarios)
        cuerpo = EmailMessage()
        preparar_cuerpo_html(cuerpo, configuracion.RUTA_PROYECTO, ajustes_bot.NOMBRE_PROCESO_TEXTO,
                             obtener_variable_opcional("NOMBRE_CLIENTE", ""), titulo, texto)
        mensaje.attach(cuerpo)
        adjuntar(mensaje, adjuntos)
        componentes = {'titulo': titulo, 'texto': texto, 'remitente': remitente,
            'destinatarios': sorted(destinatarios), 'contexto': datos_contexto,
            'adjuntos': [(parte.get_filename(), hashlib.sha256(parte.get_payload(decode=True)).hexdigest())
                         for parte in mensaje.get_payload()[1:]]}
        identificador = hashlib.sha256(json.dumps(componentes, sort_keys=True).encode()).hexdigest()
        mensaje['Message-ID'] = f'<{identificador}@weyland-bot.local>'
        mensaje['Date'] = formatdate(localtime=False)
        mensaje['X-Weyland-Activacion'] = datos_contexto['activacion_id']
        if datos_contexto.get('solicitud_id') is not None:
            mensaje['X-Weyland-Solicitud'] = str(datos_contexto['solicitud_id'])
        cola = obtener_cola()
        id_ejecucion = datos_contexto['activacion_id']
        if datos_contexto.get('solicitud_id') is None:
            id_ejecucion = configuracion.IDENTIFICADOR_LOCAL.get() or id_ejecucion
        cola.registrar(identificador, remitente, destinatarios, mensaje.as_bytes(),
                       {**datos_contexto, 'evento': evento, 'id_ejecucion': id_ejecucion})
        cola.procesar(enviar_preparado, solo=identificador)
        aceptado = cola.entregado(identificador)
        if aceptado:
            logger.info('CORREO %s: ACEPTADO_SMTP', identificador)
        else:
            logger.warning('CORREO_PENDIENTE %s: mensaje y adjuntos conservados en la cola. '
                           'Revisar con correos-estado; recuperar con correos-reintentar. '
                           'No repetir el proceso ni la entrega web por este fallo.', identificador)
        return aceptado


# ======================
# FUNCIONES DE CONFIGURACIÓN DE LA COLA
# ======================
def obtener_cola():
    """Construye la cola de notificaciones con la ruta y los reintentos configurados."""
    return crear_cola_correo(ruta_cola(), configuracion.obtener_entero_positivo('CORREO_MAX_INTENTOS', 5),
                      configuracion.obtener_entero_positivo('CORREO_REINTENTO_SEGUNDOS', 60))


def ruta_cola():
    """Resuelve el directorio persistente de notificaciones pendientes."""
    from config.archivos import ruta_reproceso
    return ruta_reproceso(obtener_variable_opcional('CORREO_PENDIENTES_DIR') or configuracion.RUTA_TEMPORALES / 'correos')


# ======================
# FUNCIONES DE TRANSPORTE SMTP
# ======================
def enviar_preparado(remitente, destinatarios, mime):
    """Envía el MIME por SMTP con TLS y traduce fallos de entrega a errores recuperables."""
    servidor, durante_datos = None, False
    try:
        actual_remitente = obtener_variable_opcional('email_remitente', '')
        if remitente.casefold() != actual_remitente.casefold():
            raise crear_error_entrega('REMITENTE_CAMBIO', permanente=True)
        password = leer_credencial('EMAIL_PASSWORD') or ''
        if not password:
            raise crear_error_entrega('FALTA_CREDENCIAL', permanente=True)
        servidor = smtplib.SMTP(
            obtener_variable_opcional("smtp_server", ""),
            int(obtener_variable_opcional("smtp_port", "587")),
            timeout=configuracion.SMTP_TIMEOUT,
        )
        servidor.starttls(context=ssl.create_default_context())
        servidor.login(remitente, password)
        durante_datos = True
        obtener_logger('CORREO').info('INTENTO SMTP PARA %s DESTINATARIOS', len(destinatarios))
        return servidor.sendmail(remitente, destinatarios, mime)
    except smtplib.SMTPRecipientsRefused as error:
        return error.recipients
    except smtplib.SMTPResponseException as error:
        raise crear_error_entrega(f'SMTP_{error.smtp_code}', permanente=error.smtp_code >= 500) from None
    except Exception as error:
        if es_error(error, 'ErrorEntrega'):
            raise
        raise crear_error_entrega('SMTP_SIN_CONFIRMACION' if durante_datos else 'SMTP_NO_DISPONIBLE',
                           incierto=durante_datos) from None
    finally:
        if servidor is not None:
            try:
                servidor.quit()
            except Exception:
                try:
                    servidor.close()
                except Exception:
                    pass


# ======================
# FUNCIONES DE RECUPERACIÓN DE CORREOS PENDIENTES
# ======================
def reintentar_pendientes(*, solo=None, propagar_error=False):
    """Reenvia el MIME conservado; no consulta la web ni invoca el negocio.

    solo limita envio y resumen al mensaje seleccionado. Los destinatarios
    INCIERTO requieren resolucion manual; nunca los reactiva este metodo.
    """
    if not configuracion.MODULO_CORREO:
        return {}
    try:
        return obtener_cola().procesar(enviar_preparado, solo=solo)
    except Exception:
        obtener_logger('CORREO').error('NO SE PUDO REVISAR LA COLA DE CORREOS; EL NEGOCIO NO SE REPETIRA POR ESTE FALLO')
        if propagar_error:
            raise
        return {}


# ======================
# FUNCIONES DE NOTIFICACIONES DEL PROCESO
# ======================
def notificar(titulo, texto, adjuntos=None, evento="resultados"):
    """Aplica los flags y destinatarios del evento y registra un fallo de envío sin ocultarlo."""
    if not configuracion.MODULO_CORREO:
        return False
    try:
        destinatarios = destinatarios_evento(evento)
        if not destinatarios:
            obtener_logger("CORREO").warning('CORREO %s OMITIDO: LISTA DE DESTINATARIOS VACIA', evento)
            return False
        return enviar_email(titulo, texto, destinatarios, adjuntos, evento=evento)
    except Exception:
        obtener_logger("CORREO").exception('FALLO DE CORREO %s; EL PROCESAMIENTO CONTINUA', evento)
        return False


def enviar_correo_inicial():
    """Construye el aviso inicial con la referencia de ejecución cuando está habilitado."""
    if not configuracion.MODULO_CORREO_INICIAL or not configuracion.MODULO_CORREO:
        return False
    logger = obtener_logger("CORREO")
    logger.info('ENVIANDO CORREO INICIAL')
    return notificar(f"Inicio del proceso: {ajustes_bot.NOMBRE_PROCESO_TEXTO}", "El proceso " + ajustes_bot.NOMBRE_PROCESO_TEXTO + " ha iniciado." + referencia_web(), evento="inicio")


def referencia_web():
    """Genera la referencia de solicitud web o de activación local para la notificación."""
    identificador = actual().get('solicitud_id')
    if identificador is not None:
        return f'\nSolicitud: {identificador}. Ejecucion web: {identificador}.'
    return f'\nActivacion local: {actual().get("activacion_id") or "SIN_ACTIVACION"}.'


def enviar_correo_error(mensaje, adjuntos=None):
    """Construye el aviso de fallo y sus adjuntos para la lista de errores."""
    logger = obtener_logger("CORREO")
    logger.info('ENVIANDO CORREO POR ERROR')
    return notificar(f"Error del proceso: {ajustes_bot.NOMBRE_PROCESO_TEXTO}",
                     f"El proceso ha fallado:\n\n{mensaje}{referencia_web()}", adjuntos, evento="error")


def enviar_correo_reporte(resumen=None, mensaje=None, adjuntos=None):
    """Resume búsquedas e incidencias y adjunta el Excel y las capturas disponibles."""
    titulo = f"Fin del proceso: {ajustes_bot.NOMBRE_PROCESO_TEXTO}"
    if resumen is None:
        return notificar(titulo, mensaje, adjuntos, evento="resultados")
    texto = "Scraping terminado. OK " + str(resumen["ok"]) + " | Errores: " + str(resumen["errores"]) + referencia_web()
    if mensaje:
        texto = str(mensaje) + "\n\n" + texto
    carga = resumen.get("carga", {})
    if carga.get("archivos_error"):
        texto += "\nArchivos de entrada con error: " + str(carga["archivos_error"])
    fallos = resumen.get("fallos") or []
    if fallos:
        texto += "\n\nProductos no encontrados / con error:"
        for producto, supermercado, error in fallos:
            texto += "\n- " + str(producto) + " (" + str(supermercado) + "): " + str(error)
    from config.archivos import REPROCESO_CARPETA, ruta_reproceso
    original = Path(ajustes_bot.EXCEL_SALIDA)
    if REPROCESO_CARPETA.get():
        from config.base_datos import id_ejecucion_operativo
        original = ruta_reproceso(original.parent / str(id_ejecucion_operativo())) / original.name
    adjuntos = [original]
    capturas = resumen.get("capturas") or []
    adjuntos.extend(capturas)
    if capturas:
        texto += "\n\nCapturas de error adjuntas: " + str(len(capturas))
    return notificar(titulo, texto, adjuntos, evento="resultados")

def enviar_correo_sin_datos():
    """Avisa que no hay productos de entrada para procesar."""

    return notificar(f"Sin datos para procesar: {ajustes_bot.NOMBRE_PROCESO_TEXTO}",
                     "No se encontraron archivos de entrada." + referencia_web(), evento="resultados")


# SQL del outbox centralizado; se conserva el contrato público de correo.
from config.base_datos import crear_cola_correo
