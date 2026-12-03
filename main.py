# ======================
# Import
# ======================

# ======================
# IMPORT
# ======================

"""Orquestador: configuración, notificaciones, automatización y reporte."""

import sys

if __name__ == "__main__" and len(sys.argv) > 1:
    print("Este bot se inicia con ejecutar.bat, sin parametros.")
    raise SystemExit(2)

from config.archivos import crear_error_clasificado

from config import monitor
from config.archivos import ambito_reproceso, nueva_carpeta_reproceso, REPROCESO_NUEVO, es_error

from types import SimpleNamespace

import json
import os
import subprocess

from config.fallos import preparar_consola, registrar_fallo, registrar_fallo_no_capturado
import logging

sys.excepthook = registrar_fallo_no_capturado
import time
from config.archivos import (
    crear_error_weyland,
)
from contextlib import nullcontext
from pathlib import Path

CARGA_INVALIDA = False
try:
    from config import configuracion, correo, base_datos
    from config.archivos import bloquear_arranque_id, carpeta_no_automate, consumir_id_ejecucion, mover_entrada_local
    from config.archivos import (rutas_ejecucion, bloqueo, confinar, crear_respaldo_historico,
                                guardar_json, EXTENSIONES_EXCEL)
    from config.automate import crear_cliente_api, leer_valores, modo_pruebas_weyland
    from config.automate import crear_proceso_bot, crear_resultado_bot, correo_permitido, ejecutar_cola_configurada
    from integraciones import supermercados, reportes
except (ImportError, RuntimeError, ValueError, OSError) as error:
    registrar_fallo("IMPORT", error)
    CARGA_INVALIDA = True

CODIGOS_INTERRUMPIDOS = frozenset((-2, -9, -15, -1073741510, 3221225786))


# ======================
# ERRORES DE INICIO
# ======================
def crear_error_correo_inicial(mensaje):
    return crear_error_clasificado(mensaje, 'ErrorCorreoInicial')


# ======================
# FUNCIONES DE REINTENTOS Y PREPARACIÓN
# ======================
def ejecutar_modulo(nombre, accion, intentos, *, al_fallar=None):
    """Reintentos de una etapa concreta; nunca envuelve la toma o entrega web."""
    logger = configuracion.obtener_logger('ORQUESTADOR')
    for intento in range(intentos):
        try:
            return accion(intento)
        except Exception as error:
            final = intento + 1 == intentos
            logger.warning('%s: INTENTO %s/%s FALLIDO: %s', nombre, intento + 1, intentos, error)
            if al_fallar is not None:
                al_fallar(error, intento + 1, final)
            if final:
                raise
            time.sleep(min(configuracion.REINTENTOS_PAUSA * (intento + 1), configuracion.REINTENTOS_PAUSA_MAX))
    raise ValueError('Configurar al menos un intento para el modulo')


def preparar_proceso(*, remoto=False):
    """Inicializa logging e ID, revisa dependencias y verifica SQLite."""
    configuracion.configuracion_inicial()
    configuracion.validar_configuracion(configuracion)
    catalogo = supermercados.validar_catalogo()
    configuracion.validar_dependencias(configuracion.RUTA_PROYECTO)
    configuracion.revisar_integridad(configuracion.RUTA_DB_SQLITE)
    configuracion.revisar_base_operativa(configuracion)
    if not remoto:
        supermercados.validar_entradas(configuracion, catalogo)


# ======================
# FUNCIONES DE CORREO INICIAL
# ======================
def enviar_inicio():
    """Envía el aviso inicial habilitado y aplica sus intentos antes de iniciar el negocio."""
    if not (configuracion.MODULO_CORREO and configuracion.MODULO_CORREO_INICIAL):
        return

    def enviar(_intento):
        """Realiza un intento de correo inicial y falla si no se confirma su entrega."""
        if not correo.enviar_correo_inicial():
            raise crear_error_correo_inicial('Correo inicial pendiente; revisar la cola de correo')
        return True

    return ejecutar_modulo('Módulo 1 - Correo inicial', enviar, configuracion.MAX_REINTENTOS_CORREO)


# ======================
# FUNCIONES DE EJECUCIÓN LOCAL
# ======================
def registrar_etapa_local(ruta, paso, logger):
    """Deja al coordinador un hito del subproceso sin enviar datos del negocio."""
    if ruta:
        try:
            with Path(ruta).open('ab') as archivo:
                archivo.write(f'{paso}\n'.encode('ascii'))
        except OSError:
            logger.warning('NO SE PUDO GUARDAR EL HITO LOCAL DE WEYLAND %s', paso)


def ejecutar_local(productos_json=None, *, preparado=False, coordinado=False,
                   entradas_reanudacion=(), destino_reanudacion=None):
    """Flujo de negocio local o subproceso de una solicitud web."""
    with supermercados.sesion_automatizacion():
        if not preparado:
            preparar_proceso(remoto=productos_json is not None)
        logger = configuracion.obtener_logger('PROCESO')
        notifica_web = coordinado or configuracion.obtener_booleano('WEYLAND_CORREO_COORDINADOR', False)
        etapas = os.getenv('WEYLAND_ETAPAS_ARCHIVO') if notifica_web else None
        archivos = []
        try:
            reanudar = configuracion.IDENTIFICADOR_LOCAL.get() if coordinado or not notifica_web else None
            if not notifica_web:
                logger = configuracion.obtener_logger('PROCESO', base_datos.id_ejecucion_operativo())
            logger.info('INICIO DEL PROCESO')
            rutas_reanudables = None
            sin_reporte = set()
            if REPROCESO_NUEVO.get():
                reanudar = base_datos.reiniciar_reproceso(reanudar)
                configuracion.IDENTIFICADOR_LOCAL.set(reanudar)
            if reanudar:
                existentes = base_datos.archivos_por_ejecucion(reanudar)
                if not existentes:
                    raise RuntimeError("ID_EJECUCION NO EXISTE EN QUEUE_SUPERMERCADOS")
                rutas_reanudables = {Path(ruta).resolve() for ruta, estado in existentes
                                     if ruta and estado not in ('FINALIZADO', 'CIERRE_PENDIENTE')}
                sin_reporte = base_datos.archivos_pendientes_sin_reporte(reanudar)
                registradas = {Path(ruta).resolve() for ruta, _ in existentes if ruta}
                rutas_reanudables.update(set(entradas_reanudacion) - registradas)
                if not rutas_reanudables and not sin_reporte and not entradas_reanudacion:
                    estados = {estado for _, estado in existentes}
                    if 'CIERRE_PENDIENTE' in estados and configuracion.MODULO_CORREO:
                        confirmados = correo.obtener_cola().cierres_confirmados()
                        if any(cierre.get('solicitud_id') is None
                               and str(cierre.get('id_ejecucion')) == str(reanudar) for cierre in confirmados):
                            base_datos.confirmar_cierre_por_correo(reanudar)
                            estados = {estado for _, estado in base_datos.archivos_por_ejecucion(reanudar)}
                    logger.info("ID DE EJECUCIÓN SIN TRABAJO REANUDABLE | ESTADOS: %s", ', '.join(sorted(estados)))
                    return {'estado': 'correo_pendiente' if 'CIERRE_PENDIENTE' in estados else 'completado'}
            # El aviso inicial pertenece a la ejecución nueva.
            if not notifica_web and not reanudar and not REPROCESO_NUEVO.get():
                enviar_inicio()

            # Módulo 2: completar un archivo antes de cargar y consultar el siguiente.
            if rutas_reanudables is not None:
                archivos = sorted(rutas_reanudables)
            elif productos_json:
                archivos = [Path(productos_json)]
            else:
                carpeta = configuracion.RUTA_INPUT if notifica_web else carpeta_no_automate(configuracion.RUTA_INPUT)
                archivos = configuracion.filtrar_extensiones_input(
                    supermercados.listar_archivos_entrada(carpeta))
            if rutas_reanudables is not None:
                archivos = [archivo for archivo in archivos if archivo.is_file() or archivo.parent.name.casefold() == 'no_automate']
                if not archivos and rutas_reanudables:
                    raise RuntimeError("EL EXCEL ORIGINAL DE ID_EJECUCION NO ESTÁ DISPONIBLE")
            if not notifica_web:
                pendientes = base_datos.archivos_con_cierre_pendiente()
                omitidos = [archivo for archivo in archivos if archivo.resolve() in pendientes]
                if omitidos:
                    logger.warning('%s ENTRADA(S) ESPERAN LA CONFIRMACIÓN DEL CORREO DE REPORTE', len(omitidos))
                    archivos = [archivo for archivo in archivos if archivo.resolve() not in pendientes]
                    if not archivos:
                        return {'estado': 'correo_pendiente'}
            else:
                omitidos = []
            if not archivos and not sin_reporte and not notifica_web:
                logger.info("SIN DATOS PARA PROCESAR")
                correo.enviar_correo_sin_datos()
            resumen = {'ok': 0, 'errores': 0, 'fallos': [], 'capturas': [], 'carga': {
                'archivos_leidos': 0, 'archivos_error': 0, 'tareas_agregadas': 0, 'tareas_existentes': 0}}
            if not notifica_web:
                for indice, archivo in enumerate(archivos):
                    if archivo.parent.name.casefold() == 'no_automate':
                        fila = base_datos.registrar_archivo(archivo, supermercados.ahora())
                        destino = mover_entrada_local(archivo, base_datos.id_ejecucion_operativo())
                        base_datos.actualizar_ruta_entrada(fila, destino)
                        archivos[indice] = destino
            hay_pendientes = False
            archivos_reporte = sorted(set(entradas_reanudacion) | set(archivos) | sin_reporte)
            with base_datos.ambito_archivos(archivos_reporte):
                for numero, archivo in enumerate(archivos, start=1):
                    logger.info('PROCESANDO ARCHIVO %s DE %s: %s', numero, len(archivos), archivo.name)
                    with base_datos.ambito_archivos([archivo]):
                        carga = (supermercados.cargar_productos_json_a_tabla_cola(archivo)
                                 if productos_json else supermercados.cargar_excel_a_tabla_cola(archivo))
                        if not carga['archivos_error']:
                            registrar_etapa_local(etapas, 2, logger)
                        parcial = (supermercados.procesar_cola_a_resultados(ejecutar_modulo)
                                   if not carga['archivos_error'] else None)
                        if not carga['archivos_error'] and not base_datos.procesar_archivo(archivo):
                            hay_pendientes = True
                    for campo in resumen['carga']:
                        resumen['carga'][campo] += carga[campo]
                    if parcial:
                        resumen['ok'] += parcial['ok']
                        resumen['errores'] += parcial['errores']
                        resumen['fallos'].extend(parcial.get('fallos', []))
                        resumen['capturas'].extend(parcial.get('capturas', []))
                resumen['capturas'] = list(dict.fromkeys(resumen['capturas']))
                observaciones = min(resumen['errores'], sum(supermercados.es_observacion_busqueda(f[2])
                                                           for f in resumen['fallos']))
                resumen['observaciones'] = observaciones
                resumen['errores_tecnicos'] = resumen['errores'] - observaciones + resumen['carga']['archivos_error']
                resumen['estado'] = ('con_errores' if resumen['errores_tecnicos'] else
                                     'completado_con_observaciones' if observaciones else 'completado')

                if hay_pendientes:
                    logger.warning('LA QUEUE CONTIENE ENTRADAS PENDIENTES. SE OMITE EL CIERRE')
                    resumen['estado'] = 'pendiente'
                    return resumen

                # Módulo 3: un único Excel consolidado para todos los archivos de la solicitud.
                registrar_etapa_local(etapas, 3, logger)
                generar = reportes.generar_resultados_excel
                salida = ejecutar_modulo('Módulo 3 - Reporte',
                    lambda _: generar(destino_reanudacion) if destino_reanudacion else generar(),
                    configuracion.MAX_REINTENTOS)
            archivos = archivos_reporte
            fuentes = {f"input/{numero}": archivo for numero, archivo in enumerate(archivos, 1)}
            salida = salida or Path(configuracion.EXCEL_SALIDA)
            fuentes["reportes"] = salida
            ejecutar_modulo("Módulo 4 - Respaldo", lambda _: crear_respaldo_historico(
                (destino_reanudacion.parent / 'historico' if destino_reanudacion else configuracion.RUTA_HISTORICO),
                configuracion.NOMBRE_PROCESO,
                base_datos.id_ejecucion_operativo(), fuentes,
                configuracion.RETENCION_HISTORICO_MESES), configuracion.MAX_REINTENTOS)
            if resumen['carga']['archivos_error']:
                if not notifica_web:
                    correo.enviar_correo_error('La ejecución contiene errores de entrada.')
            else:
                correo_confirmado = coordinado or not configuracion.MODULO_CORREO
                base_datos.cerrar_archivos(archivos, salida,
                                          correo_confirmado and (coordinado or not notifica_web))
                if archivos and not notifica_web and configuracion.MODULO_CORREO:
                    correo_confirmado = correo.enviar_correo_reporte(resumen) is True
                    if correo_confirmado:
                        base_datos.confirmar_cierre_por_correo(base_datos.id_ejecucion_operativo())
                if archivos and not notifica_web and not correo_confirmado:
                    logger.error('REPORTE PENDIENTE DE CONFIRMACIÓN SMTP')
                    resumen['estado'] = 'correo_pendiente'
            if coordinado:
                resumen['ruta_reporte'] = salida
            if omitidos and resumen['estado'] in ('completado', 'completado_con_observaciones'):
                resumen['estado'] = 'correo_pendiente'
            return resumen
        except Exception as error:
            error.id_ejecucion_local = (configuracion.IDENTIFICADOR_LOCAL.get()
                                        or configuracion.actual().get('id_ejecucion_local')
                                        or configuracion.actual()['activacion_id'])
            error.fallo_registrado = registrar_fallo("PROCESO LOCAL", error) is not None
            logger.exception('PROCESO INTERRUMPIDO')
            try:
                if not entradas_reanudacion:
                    base_datos.registrar_error_ejecucion(archivos)
            except Exception:
                logger.exception('NO SE PUDO PERSISTIR EL ESTADO ERROR')
            if not notifica_web:
                correo.enviar_correo_error('No se pudo completar el proceso; revisar el diagnóstico local.')
            raise
        finally:
            logger.info('FIN DEL PROCESO')


# ======================
# FUNCIONES DE EJECUCIÓN WEB
# ======================
def procesar_solicitud(carpeta, entrada, parametros, *, informar_avance):
    """Procesa un input, una secuencia de inputs o parámetros JSON y devuelve un único reporte."""
    rutas = rutas_ejecucion(carpeta)
    with configuracion.contexto(json.loads(rutas.contexto.read_text(encoding='utf-8'))):
        productos_json = ''
        entradas = ([Path(entrada)] if isinstance(entrada, (str, Path)) else
                    list(entrada) if entrada is not None else [])
        if entrada is not None:
            if not entradas or any(not isinstance(p, Path) or p.is_symlink()
                    or not p.resolve().is_relative_to(rutas.input.resolve()) for p in entradas):
                raise crear_error_weyland('Las entradas no pertenecen a la carpeta de la solicitud')
            disponibles = {p.resolve() for p in supermercados.listar_archivos_entrada(rutas.input)}
            if disponibles != {p.resolve() for p in entradas}:
                raise crear_error_weyland('La carpeta contiene entradas no confirmadas por la solicitud')
        if entrada is None:
            productos = parametros.get('productos', [parametros] if parametros.get('producto') else [])
            if isinstance(productos, str):
                productos = json.loads(productos)
            rutas.parametros.mkdir(parents=True, exist_ok=True)
            guardar_json(rutas.productos_json, {'productos': productos})
            supermercados.leer_productos_json(rutas.productos_json)
            productos_json = str(rutas.productos_json)
        rutas.reportes.mkdir(parents=True, exist_ok=True)
        variables = {**os.environ, 'RUTA_BASE': str(configuracion.RUTA_PROYECTO),
            'RUTA_HISTORICO': str(rutas.historico), 'RUTA_LOGS': str(rutas.logs),
            'CARPETA_INPUTS': str(rutas.input),
            'EXCEL_ENTRADA': str(entradas[0] if len(entradas) == 1 else rutas.input),
            'EXCEL_SALIDA': str(rutas.reporte_excel),
            'CARPETA_CAPTURAS': str(rutas.capturas), 'CARPETA_DESCARGAS': str(rutas.descargas),
            'DB_PATH': str(Path(configuracion.RUTA_DB_SQLITE).resolve()), 'ID_EJECUCION': '',
            'WEYLAND_SOLICITUD_ID': str(carpeta.name),
            'BOT_ACTIVACION_ID': configuracion.actual()['activacion_id'],
            'WEYLAND_CORREO_COORDINADOR': 'true', 'WEYLAND_PRODUCTOS_JSON': productos_json, 'CORREO_PENDIENTES_DIR': str(correo.ruta_cola())}
        from config.archivos import identidad_web

        identificador, _ = identidad_web.get()
        if identificador:
            variables['WEYLAND_ID_EJECUCION_BOT'] = identificador
        guardar_json(rutas.datos / 'unidad_canonica.json', {
            'db': str(Path(configuracion.RUTA_DB_SQLITE).resolve()),
            'id_ejecucion': identificador, 'entradas':[str(p) for p in entradas]})

        etapas = carpeta / 'etapas.log'
        try:
            etapas.write_bytes(b'')
        except OSError:
            configuracion.obtener_logger('WEYLAND').warning('NO SE PUDO INICIAR EL SEGUIMIENTO DE ETAPAS')
            etapas = None
        else:
            variables['WEYLAND_ETAPAS_ARCHIVO'] = str(etapas)
        with rutas.log_proceso.open('ab') as log:
            with subprocess.Popen([sys.executable, str(configuracion.RUTA_PROYECTO / 'main.py'),
                ], cwd=configuracion.RUTA_PROYECTO, env=variables,
                stdout=log, stderr=subprocess.STDOUT) as resultado:
                enviados = set()
                try:
                    while True:
                        try:
                            resultado.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            pass
                        if etapas is not None:
                            try:
                                hitos = etapas.read_bytes().splitlines()
                            except OSError:
                                configuracion.obtener_logger('WEYLAND').warning('NO SE PUDIERON LEER LOS HITOS')
                                etapas = None
                            else:
                                for paso, marca in ((2, b'2'), (3, b'3')):
                                    if paso not in enviados and marca in hitos:
                                        enviados.add(paso)
                                        informar_avance(paso)
                        if resultado.returncode is not None:
                            break
                except BaseException:
                    if resultado.poll() is None:
                        resultado.kill()
                    raise
        resumen = reportes.leer_resumen(carpeta)
        if resultado.returncode in CODIGOS_INTERRUMPIDOS:
            raise reportes.crear_error_proceso_bot('El subproceso fue interrumpido.', resumen, 'INTERRUMPIDO')
        if resultado.returncode != 0 or resumen and (resumen['errores'] or resumen['pendientes']):
            raise reportes.crear_error_proceso_bot('El proceso terminó con errores técnicos.', resumen)
        reporte = rutas.reporte_excel
        if (not reporte.is_file() or reporte.is_symlink()
                or not reporte.resolve().is_relative_to(rutas.datos.resolve())):
            raise crear_error_weyland('Falta el reporte Excel válido de la ejecución')
        return crear_resultado_bot((reporte,), resumen=resumen or {'procesados': 1, 'correctos': 1, 'errores': 0},
                            detalles={'trazabilidad': configuracion.actual()}, incluir_metadatos_export=False)


def notificar_solicitud(evento, estado, carpeta):
    """Envía el aviso de una solicitud usando su contexto y el resultado confirmado por la web."""
    with configuracion.contexto({'solicitud_id': estado['ejecucion_id'],
            'ejecucion_id_web': estado['ejecucion_id'], 'activacion_id': estado['id_externo']}):
        if evento == 'inicio':
            return enviar_inicio()
        final = estado.get('estado_bot_publicado', 'ERROR')
        enviar = correo_permitido(estado) and configuracion.MODULO_CORREO
        if evento == 'resultados':
            rutas = rutas_ejecucion(carpeta)
            confirmado = not enviar
            if enviar:
                entrega = confinar(carpeta, estado['entrega']['ruta'])
                confirmado = correo.enviar_correo_reporte(
                    mensaje=f'Estado del proceso: {final}. Confirmado por Weyland Automate.' + correo.referencia_web(),
                    adjuntos=[entrega]) is True
            if rutas.base_datos.is_file():
                with base_datos.ambito_base_datos(rutas.base_datos):
                    base_datos.cerrar_archivos(None, rutas.reporte_excel, confirmado)
            return confirmado
        if enviar:
            return correo.enviar_correo_error(f'Estado del proceso confirmado por Weyland Automate: {final}')
        return False


def reprocesar_cola_manual(carpeta, manual, reserva):
    """Reutiliza la Queue de Supermercado y publica solo el reporte del intento."""
    from config.archivos import ambito_reproceso_web
    from config.automate import localizar_lote_reanudacion, resultado_reproceso_manual

    db = configuracion.RUTA_DB_SQLITE
    entradas = ()
    reanudacion = manual.get('modo') == 'REANUDACION'
    if reanudacion:
        db, entradas = localizar_lote_reanudacion(db, manual['id'], configuracion.RUTA_PROYECTO)
    filas = base_datos.leer_cola_reproceso_web(db, manual['id'])
    if not filas:
        raise crear_error_weyland('La Queue original ya no está disponible')
    ya_iniciado = all(fila.get('id_automate') == reserva and
                      fila.get('reproceso_carpeta') == manual['carpeta'] for fila in filas)
    registradas = {Path(fila['entrada']).resolve() for fila in filas if fila.get('entrada')}
    if entradas and not registradas.issubset(entradas):
        raise crear_error_weyland('La Queue contiene Excel ajenos al checkpoint')
    if not ya_iniciado and any(fila.get('id_automate') not in (None, manual['origen']) for fila in filas):
        raise crear_error_weyland('La Queue original tiene otra reserva asociada')
    lista = {fila.get('ruta_reporte') for fila in filas}
    if (ya_iniciado and not (set(entradas) - registradas)
            and all(fila['estado'] in ('FINALIZADO', 'FINALIZADO_CON_ERROR') for fila in filas)
            and len(lista) == 1 and None not in lista and Path(next(iter(lista))).is_file()):
        return resultado_reproceso_manual(carpeta, next(iter(lista)), {})
    token = configuracion.IDENTIFICADOR_LOCAL.set(configuracion.interpretar_id_ejecucion(manual['id']))
    try:
        with base_datos.ambito_base_datos(db), ambito_reproceso(manual['carpeta'], nuevo=not ya_iniciado and not reanudacion), ambito_reproceso_web(manual, reserva):
            if reanudacion and not ya_iniciado:
                base_datos.asociar_reanudacion_web(db, manual['id'],
                                                  manual['origen'], reserva)
                configuracion.obtener_logger('WEYLAND', manual['id']).info(
                    'QUEUE REANUDADA: RESERVA %s -> %s', manual['origen'], reserva)
            ajustes = {}
            if entradas:
                destino = confinar(carpeta, f"reanudacion/resultados_{manual['id']}.xlsx")
                ajustes = {'entradas_reanudacion': entradas, 'destino_reanudacion': destino}
            resumen = ejecutar_local(preparado=True, coordinado=True, **ajustes)
    finally:
        configuracion.IDENTIFICADOR_LOCAL.reset(token)
    if not resumen.get('ruta_reporte') or resumen['estado'] not in (
            'completado', 'completado_con_observaciones', 'con_errores'):
        raise crear_error_weyland('El reproceso no produjo un reporte entregable')
    return resultado_reproceso_manual(carpeta, resumen['ruta_reporte'], resumen)


def ejecutar_web():
    """Registra el adaptador del proceso y coordina una solicitud cuando el backend está habilitado."""
    if not configuracion.BACKEND_ACTIVO:
        raise ValueError('BACKEND_ACTIVO=false: conexión al backend desactivada')
    valores = leer_valores()
    codigo = str(valores.get('BACKEND_PROCESO_CODIGO') or '').strip()
    if not codigo:
        raise ValueError('Configurar BACKEND_PROCESO_CODIGO registrado en la web')
    proceso = crear_proceso_bot(procesar_solicitud, requiere_input=None,
                         extensiones=EXTENSIONES_EXCEL, informar_estados=True, informar_avance=True,
                         reprocesar_manual=reprocesar_cola_manual)
    resultado = ejecutar_cola_configurada(lambda: crear_cliente_api(valores=valores),
                                          valores, configuracion.RUTA_PROYECTO,
                                          {codigo: proceso}, notificar=notificar_solicitud,
                                          ruta_seguimiento=configuracion.RUTA_DB_SQLITE)
    diagnostico = diagnosticar_resultado(resultado)
    logger = configuracion.obtener_logger('WEYLAND', resultado.get('id_ejecucion_bot'))
    logger.info('WEYLAND AUTOMATE: %s', resultado['fase'])
    logger.log(logging.INFO if diagnostico.codigo == 0 else logging.ERROR, diagnostico.texto.upper())
    return diagnostico.codigo


# ======================
# ARRANQUE ÚNICO
# ======================
def verificar_id_configurado(web):
    """Omite un ID cerrado y exige reanudar la Queue local antes de otra toma web."""
    valor = configuracion.id_manual_actual()
    if not valor:
        return False
    identificador = configuracion.interpretar_id_ejecucion(valor)
    configuracion.configurar_logging()
    logger = configuracion.obtener_logger("INICIO", identificador)
    estados = base_datos.estados_id_local(configuracion.RUTA_DB_SQLITE, identificador)
    if not REPROCESO_NUEVO.get() and all(estado == "FINALIZADO" for estado in estados):
        for estado in estados:
            logger.warning("LA EJECUCIÓN %s YA ESTÁ %s", identificador, estado)
        return True
    if web:
        raise RuntimeError("REANUDAR LA QUEUE LOCAL ANTES DE TOMAR OTRA SOLICITUD WEB")
    return False


def ejecutar_configurado(*, coordinado=False, productos_json=None):
    """Ejecuta el flujo completo según la configuración o el contexto del worker."""
    web = configuracion.BACKEND_ACTIVO and not coordinado
    local_input = not web and not coordinado and productos_json is None
    raiz_lock = configuracion.RUTA_BASE / '.runtime'
    raiz_lock.mkdir(parents=True, exist_ok=True)
    from config.archivos import REPROCESO_WEB

    nombre_bloqueo = 'negocio_coordinado.lock' if coordinado else 'arranque.lock'
    with configuracion.contexto(), bloqueo(raiz_lock / nombre_bloqueo):
        if not (web and REPROCESO_WEB.get()) and verificar_id_configurado(web):
            return 0
        if not configuracion.MODULO_AUTOMATIZACION_SUPERMERCADOS:
            configuracion.obtener_logger('INICIO').info('MÓDULO SUPERMERCADOS DESACTIVADO POR CONFIGURACIÓN')
            return 0
        ambito = (base_datos.ambito_archivos(supermercados.listar_archivos_entrada(
            carpeta_no_automate(configuracion.RUTA_INPUT))) if local_input else nullcontext())
        with ambito:
            if web and modo_pruebas_weyland(leer_valores()):
                configuracion.configuracion_inicial()
            else:
                preparar_proceso(remoto=web or coordinado or productos_json is not None)
            if web:
                return ejecutar_web()
            resumen = ejecutar_local(productos_json, preparado=True, coordinado=coordinado)
            return 0 if resumen['estado'] in ('completado', 'completado_con_observaciones', 'pendiente') else 1


def main():
    """Selecciona el modo, valida el arranque, impide ejecuciones simultáneas y devuelve el código de salida."""
    if not CARGA_INVALIDA:
        try:
            configuracion.cargar_configuracion()
        except Exception as error:
            registrar_fallo("CONFIGURACIÓN", error)
            logger = logging.getLogger("SUPERMERCADOS")
            preparar_consola(logger)
            reglas = getattr(error, 'reglas_configuracion', ())
            logger.error('CONFIGURACION TECNICA INVALIDA: %s', ' | '.join(reglas)) if reglas else logger.error(
                'CONFIGURACIÓN INVÁLIDA. REVISAR EL FALLO LOCAL')
            return 2
    coordinado = configuracion.obtener_booleano('WEYLAND_CORREO_COORDINADOR', False) if not CARGA_INVALIDA else False
    productos = os.getenv('WEYLAND_PRODUCTOS_JSON') if coordinado else None
    productos_json = Path(productos) if productos else None
    if CARGA_INVALIDA:
        logger = logging.getLogger('SUPERMERCADOS')
        preparar_consola(logger)
        logger.error('CONFIGURACIÓN INVÁLIDA. REVISAR .ENV Y DEPENDENCIAS')
        return 2
    try:
        with base_datos.ambito_base_datos(), configuracion.ambito_identificacion():
            consumir = not coordinado
            control = bloquear_arranque_id(configuracion.ARCHIVO_ENV) if consumir else nullcontext(True)
            with control as disponible:
                if not disponible:
                    configuracion.obtener_logger('INICIO').warning('YA HAY UNA EJECUCIÓN ACTIVA')
                    return 0
                valor = None
                if consumir:
                    configuracion.configurar_logging()
                    arranque_web = configuracion.BACKEND_ACTIVO
                    configuracion.obtener_logger('INICIO').info(
                        'MODO DE ARRANQUE: %s',
                        'WEYLAND AUTOMATE' if arranque_web else
                        'LOCAL. NO SE CONSULTARA LA COLA DE WEYLAND; AUTOMATE=SI HABILITA EL MODO WEB')
                    parametros = monitor.leer_monitor_arranque(permitir_arranque_ordinario=True)
                    valor = consumir_id_ejecucion(configuracion.ARCHIVO_ENV, configuracion.obtener_logger('INICIO'),
                                                  validar=configuracion.validar_perfil_sqlite)
                token_id = configuracion.ID_EJECUCION_ARRANQUE.set(valor)
                try:
                    if not consumir:
                        return ejecutar_configurado(coordinado=coordinado, productos_json=productos_json)
                    texto_id = configuracion.id_manual_actual()
                    logger = configuracion.obtener_logger('INICIO')
                    db_arranque = configuracion.RUTA_DB_SQLITE
                    entradas_web = ()
                    if texto_id and arranque_web:
                        from config.automate import localizar_lote_reanudacion

                        db_arranque, entradas_web = localizar_lote_reanudacion(
                            db_arranque, texto_id, configuracion.RUTA_PROYECTO)

                    def estados_arranque(ident):
                        ident = configuracion.interpretar_id_ejecucion(ident)
                        estados = base_datos.estados_id_local(db_arranque, ident, matriz=True)
                        if entradas_web:
                            filas = base_datos.leer_cola_reproceso_web(db_arranque, ident)
                            registradas = {Path(fila['entrada']).resolve() for fila in filas if fila.get('entrada')}
                            if not registradas.issubset(entradas_web):
                                raise RuntimeError('La Queue contiene Excel ajenos al checkpoint')
                            if set(entradas_web) - registradas:
                                estados.append('PENDIENTE')
                        return estados

                    decision = monitor.decidir_reproceso(parametros, texto_id, estados_arranque, logger)
                    if decision == 'CERRADA' and entradas_web:
                        logger.warning('LA EJECUCIÓN %s YA ESTÁ FINALIZADO', texto_id)
                        return 0
                    configuracion.MODO_REPROCESO_ACTUAL = parametros.get('MODO_REPROCESO')
                    if decision == 'REPROCESO':
                        base_datos.validar_reproceso_sin_comparacion(
                            db_arranque,texto_id,parametros.get('MODO_REPROCESO'),'QUEUE_SUPERMERCADOS')
                        logger.info('REPROCESO DE EJECUCIÓN %s', texto_id)
                    carpeta = (nueva_carpeta_reproceso() if decision == 'REPROCESO' else
                               base_datos.carpeta_reproceso_guardada(db_arranque, texto_id)
                               if decision == 'REANUDACION' else None)
                    from config.archivos import ambito_reproceso_web
                    if decision == 'REANUDACION':
                        return reanudar_local_sin_automate(db_arranque, texto_id, entradas_web)
                    manual = None
                    if decision in ('REPROCESO', 'REANUDACION') and configuracion.BACKEND_ACTIVO:
                        from config.automate import preparar_reproceso_manual
                        manual = preparar_reproceso_manual(db_arranque, texto_id,
                            carpeta, parametros, 'procesar', modo=decision)
                    with ambito_reproceso(carpeta, nuevo=decision == 'REPROCESO' and not manual), ambito_reproceso_web(manual):
                        return ejecutar_configurado(coordinado=coordinado, productos_json=productos_json)
                finally:
                    configuracion.ID_EJECUCION_ARRANQUE.reset(token_id)
    except Exception as error:
        if es_error(error, 'ErrorMatrizReproceso'):
            registrar_fallo('ARRANQUE REPROCESO', error)
            configuracion.obtener_logger('INICIO').error('%s', error)
            return 1
        if es_error(error, 'ErrorCorreoInicial'):
            diagnostico = crear_diagnostico(1, 'CORREO_INICIAL_FALLIDO', 'No se confirmó el correo inicial; el negocio no se inició.')
        else:
            diagnostico = diagnosticar_error(error)
        if not getattr(error, "fallo_registrado", False):
            registrar_fallo("ORQUESTADOR", error)
        with configuracion.contexto(getattr(error, 'contexto_trazabilidad', None)):
            configuracion.obtener_logger('ORQUESTADOR', getattr(error, 'id_ejecucion_local', None)).exception(diagnostico.texto)
        return diagnostico.codigo




# ======================
# DIAGNÓSTICOS DE EJECUCIÓN
# ======================
def crear_diagnostico(codigo, nombre, mensaje):
    """Prepara el diagnóstico y su texto de salida."""

    return SimpleNamespace(
        codigo=codigo, nombre=nombre, mensaje=mensaje,
        texto=f"[{nombre}] {mensaje} (salida {codigo})",
    )


def diagnosticar_resultado(estado):
    """Traduce la fase final del coordinador a un diagnóstico operativo."""
    fase = estado.get('fase')
    if fase == 'CIERRE_LOCAL':
        codigo = 0 if estado.get('resultado_local') == 'COMPLETADA' else 1
        return crear_diagnostico(codigo, 'CIERRE_LOCAL', 'Resultado local. REVISAR EN WEYLAND AUTOMATE.')
    if fase == 'SIN_TRABAJO':
        return crear_diagnostico(0, 'SIN_SOLICITUDES', 'No hay solicitudes en cola para esta máquina. Revisa la asignación en Weyland si esperabas una ejecución.')
    if fase == 'COMPLETADA':
        mensaje = ('Proceso finalizado con observaciones; reporte confirmado por el backend.'
                   if estado.get('estado_bot_publicado') == 'FINALIZADO_CON_OBSERVACIONES'
                   else 'Proceso terminado y resultado confirmado por el backend.')
        return crear_diagnostico(0, 'COMPLETADA', mensaje)
    if fase == 'CANCELADO':
        return crear_diagnostico(1, 'CANCELADO', 'Cancelacion confirmada por el backend; no se repetira el trabajo.')
    if fase == 'INTERRUMPIDO':
        return crear_diagnostico(1, 'INTERRUMPIDO', 'Interrupcion confirmada por el backend; requiere un reproceso autorizado.')
    if fase == 'CIERRE_EXTERNO':
        return crear_diagnostico(1, 'CIERRE_EXTERNO', 'Weyland cerró la solicitud durante el proceso.')
    if estado.get('etapa_error') == 'input':
        return crear_diagnostico(6, 'INPUT_INVALIDO', 'La entrada no es compatible o no pudo obtenerse. El fallo fue notificado al backend.')
    return crear_diagnostico(1, 'PROCESAMIENTO_FALLIDO', 'El procesamiento fallo. El fallo fue notificado al backend; revisar la evidencia privada.')


def diagnosticar_error(error):
    """Clasifica el fallo y conserva las restricciones de recuperación ante operaciones inciertas."""
    fase = getattr(error, 'fase_weyland', None)
    status = getattr(error, 'status_code', None)
    tipo = getattr(error, 'tipo', None) if es_error(error, 'ErrorWeyland') else None
    match (tipo, status, fase):
        case ('MAQUINA_NO_ENCONTRADA', _, _):
            return crear_diagnostico(5, 'MAQUINA_NO_ENCONTRADA', str(error))
        case ('MAQUINA_NO_ASIGNADA', _, _):
            mensaje = 'La ejecución está asignada a otra máquina. Ejecútala desde la máquina asignada.'
            if fase == 'ASIGNACION_INCOMPATIBLE':
                mensaje += ' Se conserva el checkpoint. Revisa el estado en Weyland antes de reintentar.'
            return crear_diagnostico(5, 'MAQUINA_NO_ASIGNADA', mensaje)
        case ('SIN_PENDIENTES', _, _):
            return crear_diagnostico(1, 'SIN_SOLICITUDES', 'WEYLAND AUTOMATE SIN EJECUCIÓN DISPONIBLE')
        case (_, 401 | 403, _):
            mensaje = ('El backend rechazo la autenticacion. Revisar BACKEND_API_KEY y la sesion BOT.' if status == 401
                       else 'El backend rechazo los permisos de la operacion. Revisar la autorizacion del bot.')
            if fase in ('TOMA_INCIERTA', 'ENTREGA_INCIERTA', 'ERROR_INCIERTO'):
                mensaje += ' Se conserva el checkpoint; revisar la web antes de reenviar.'
            return crear_diagnostico(3, 'AUTENTICACION_RECHAZADA' if status == 401 else 'PERMISOS_RECHAZADOS', mensaje)
        case (_, _, 'ENTREGA_INCIERTA' | 'ERROR_INCIERTO'):
            return crear_diagnostico(7, 'ENTREGA_SIN_CONFIRMAR', 'El backend no confirmo la entrega del resultado o del fallo. Se conserva el checkpoint; verificar antes de reenviar.')
        case (_, _, 'TOMA_INCIERTA'):
            return crear_diagnostico(4, 'ASIGNACION_SIN_CONFIRMAR', 'No se confirmo la toma de trabajo. Conservar el checkpoint y verificar la web antes de otra asignacion.')
        case (_, _, 'ASIGNACION_INCOMPATIBLE'):
            return crear_diagnostico(5, 'PROCESO_INCOMPATIBLE', 'La asignacion no coincide con la maquina, proceso o contrato. Puede estar tomada en la web; requiere revision.')
        case (_, _, 'DESCARGANDO'):
            return crear_diagnostico(6, 'DESCARGA_FALLIDA', 'No se completo la descarga del input. Se conserva la solicitud para recuperacion; no se procesara un archivo parcial.')
        case (_, _, 'EJECUTANDO'):
            return crear_diagnostico(8, 'PROCESO_INTERRUMPIDO', 'Existe un procesamiento interrumpido. Se conserva la evidencia y no se repite automaticamente.')
        case (_, _, 'EXPORT_PENDIENTE' | 'ENTREGA_LISTA'):
            return crear_diagnostico(7, 'EXPORT_PENDIENTE', 'El resultado no pudo prepararse o validarse para entrega. Se conserva el trabajo; no se repite el procesamiento.')
        case ('RED', _, _):
            return crear_diagnostico(4, 'BACKEND_NO_DISPONIBLE', 'No se pudo comunicar con el backend. Revisar conectividad; no repetir operaciones inciertas.')
        case ('HTTP', _, _) | (_, int(), _):
            return crear_diagnostico(4, 'BACKEND_RECHAZO', 'El backend rechazo la peticion. Revisar disponibilidad y contrato de la API.')
        case _ if tipo is not None:
            return crear_diagnostico(5, 'CONTRATO_O_CHECKPOINT_INVALIDO', 'La respuesta o el checkpoint no cumplen el contrato. Conservar los archivos y revisar antes de continuar.')
        case _ if isinstance(error, (ValueError, ImportError)) or es_error(error, 'ErrorArranque'):
            return crear_diagnostico(2, 'CONFIGURACION_INVALIDA', 'Revisar .env, dependencias y validaciones de arranque. No se completara el flujo hasta corregir la configuracion.')
        case _:
            return crear_diagnostico(1, 'FALLO_OPERATIVO', 'El proceso no pudo completarse. Revisar configuracion y evidencia privada antes de reejecutar.')


# ======================
# Reanudar la Queue local sin Automate
# ======================

def reanudar_local_sin_automate(db, identificador, entradas=()):
    """Ignora la reserva antigua y continúa únicamente los ítems de su Queue local."""
    configuracion.AUTOMATE_EJECUCION_ID = None
    configuracion.obtener_logger('REANUDACIÓN', identificador).warning(
        'REANUDACIÓN LOCAL; REVISAR EL CIERRE ANTERIOR EN WEYLAND AUTOMATE')
    token = configuracion.IDENTIFICADOR_LOCAL.set(identificador)
    try:
        with base_datos.ambito_base_datos(db):
            base_datos.inicializar_bd()
            resumen = ejecutar_local(preparado=True, entradas_reanudacion=entradas,
                                     destino_reanudacion=Path(db).parent)
        return 0 if resumen['estado'] in ('completado','completado_con_observaciones','pendiente') else 1
    finally:
        configuracion.IDENTIFICADOR_LOCAL.reset(token)

if __name__ == "__main__":
    raise SystemExit(main())
