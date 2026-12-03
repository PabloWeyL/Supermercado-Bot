# ======================
# Import
# ======================

"""Contrato funcional recibido desde Weyland Automate."""


_solicitud = None


# ======================
# Solicitud y parametros
# ======================

def configurar_monitor(solicitud):
    """Registra la solicitud validada que reemplaza al Monitor SQL en este bot."""

    global _solicitud
    if not isinstance(solicitud, dict):
        raise ValueError("La solicitud de Weyland Automate debe ser un objeto JSON")
    parametros = solicitud.get("parametros")
    if parametros is not None and not isinstance(parametros, dict):
        raise ValueError("Los parametros de la solicitud deben ser un objeto JSON")
    _solicitud = dict(solicitud)


def obtener_parametros_monitor():
    """Retorna una copia de los parámetros funcionales de la solicitud."""

    if _solicitud is None:
        raise RuntimeError("La solicitud todavía no fue configurada")
    return dict(_solicitud.get("parametros") or {})


def obtener_lista_distribucion():
    """Retorna destinatarios opcionales entregados por la solicitud."""

    if _solicitud is None:
        raise RuntimeError("La solicitud todavía no fue configurada")
    correos = _solicitud.get("lista_distribucion") or []
    if not isinstance(correos, list) or any(not isinstance(correo, str) for correo in correos):
        raise ValueError("lista_distribucion debe ser una lista de correos")
    return tuple(correos)

# ======================
# MONITOR DE ARRANQUE
# ======================
def leer_monitor_arranque(*, permitir_arranque_ordinario=False):
    """Lee el Monitor opcional; el arranque ordinario web o local usa REPROCESO=NO."""
    import json
    import os
    from pathlib import Path

    ruta = os.getenv('WEYLAND_MONITOR_SIMULADO_ARCHIVO')
    if not ruta:
        if permitir_arranque_ordinario:
            return {'REPROCESO': 'NO'}
        raise error_reproceso('NO SE CONFIGURÓ EL MONITOR SIMULADO')
    try:
        datos = json.loads(Path(ruta).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise error_reproceso('NO SE PUDO LEER WEYLAND MONITOR') from None
    if not isinstance(datos, dict) or not isinstance(datos.get('parametros'), dict):
        raise error_reproceso('RESPUESTA DE WEYLAND MONITOR INVÁLIDA')
    return datos['parametros']


def error_reproceso(mensaje):
    """Clasifica un error crítico de arranque para los tres orquestadores."""
    from config.archivos import crear_error_clasificado

    return crear_error_clasificado(mensaje, 'ErrorMatrizReproceso')


def decidir_reproceso(parametros, identificador, consultar, logger, *, hoy=None):
    """Aplica la matriz antes de crear, cambiar o reclamar una Queue."""
    import unicodedata
    from calendar import monthrange
    from datetime import date
    from config.archivos import fecha_id_ejecucion

    valor = parametros.get('REPROCESO')
    texto = unicodedata.normalize('NFD', str(valor).strip().upper()) if valor is not None else ''
    modo = ''.join(letra for letra in texto if not unicodedata.combining(letra))
    if not modo:
        raise error_reproceso('NO SE OBTUVO EL PARÁMETRO REPROCESO DESDE WEYLAND MONITOR')
    if modo not in ('SI', 'NO'):
        raise error_reproceso('VALOR DE REPROCESO NO VÁLIDO; SE ESPERA SI O NO')
    if modo == 'NO' and parametros.get('MODO_REPROCESO'):
        logger.warning('MODO_REPROCESO IGNORADO: SOLO APLICA CON REPROCESO=SI')
    if not identificador:
        if modo == 'SI':
            raise error_reproceso('REPROCESO=SI SIN ID_EJECUCION; CONFIGURACIÓN INCOMPLETA')
        return 'NUEVA'

    try:
        estados = consultar(identificador)
    except ValueError:
        estados = []
    except RuntimeError as error:
        if 'NO EXISTE' not in str(error).upper() and 'REQUIERE UNA BASE OPERATIVA' not in str(error).upper():
            raise
        estados = []
    if not estados:
        raise error_reproceso('ID_EJECUCION NO EXISTE EN LA QUEUE DEL PROCESO')
    if modo == 'NO' and all(estado == 'FINALIZADO' for estado in estados):
        return 'CERRADA'
    if modo == 'SI' and any(e in ('PENDIENTE', 'EN_EJECUCION') for e in estados):
        raise error_reproceso('LA EJECUCIÓN ESTÁ ABIERTA; REANUDARLA ANTES DE REPROCESARLA')
    if modo == 'SI':
        leer_modo_reproceso(parametros.get('MODO_REPROCESO'))
    if modo == 'NO':
        fecha = fecha_id_ejecucion(str(identificador))
        if fecha is None:
            logger.warning('ID LEGACY; NO SE PUDO COMPROBAR LA RETENCIÓN OPERATIVA')
        else:
            hoy = hoy or date.today()
            anio, mes = divmod(hoy.year * 12 + hoy.month - 1 - 6, 12)
            limite = date(anio, mes + 1, min(hoy.day, monthrange(anio, mes + 1)[1]))
            if fecha.date() < limite:
                raise error_reproceso('LA EJECUCIÓN SUPERA LA RETENCIÓN OPERATIVA; REVISAR EL RESPALDO HISTÓRICO')
    if modo == 'SI':
        logger.info('ESTADO ANTERIOR DE LA QUEUE: %s', ', '.join(sorted(set(estados))))
        return 'REPROCESO'
    return 'REANUDACION'


# ======================
# Modo de reproceso
# ======================

def leer_modo_reproceso(valor):
    """Normaliza TODO, SOLO_CAMBIOS y selecciones combinadas sin perder sus IDs."""
    import unicodedata
    texto = unicodedata.normalize('NFD', str(valor or '').upper())
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    elementos = [e.strip() for e in texto.replace(' ', '').split(',') if e.strip()]
    palabras = {e for e in elementos if not e.isdecimal()}
    if palabras - {'TODO', 'SOLO_CAMBIOS'} or len(palabras) > 1:
        raise error_reproceso('VALOR DE MODO_REPROCESO NO VÁLIDO')
    ids = sorted({int(e) for e in elementos if e.isdecimal()})
    if any(numero < 1 for numero in ids):
        raise error_reproceso('MODO_REPROCESO REQUIERE IDS POSITIVOS')
    base = next(iter(palabras), 'LISTA' if ids else 'SOLO_CAMBIOS')
    return texto_modo_reproceso(base, ids), ids


def texto_modo_reproceso(modo, ids):
    """Conserva el modo completo en Queue; la reanudación lo interpreta igual."""
    return ','.join(([] if modo == 'LISTA' else [modo]) + [str(i) for i in sorted(set(ids))])
