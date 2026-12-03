from config import configuracion as ajustes_bot
# ======================
# Import
# ======================

"""Reportes y resumen público de resultados del proceso."""

from config.archivos import rutas_ejecucion, guardar_json, reemplazar_atomico
from config.archivos import crear_error_weyland
from config.base_datos import datos_auditoria_reporte, datos_reporte, id_ejecucion_operativo, resumen_ejecucion
from config.configuracion import RUTA_REPORTES, contexto, metadatos, obtener_logger
from config.formato_excel import aplicar_formato_salida_excel
from integraciones.supermercados import (
    agregar_fila_literal,
    describir_error_busqueda,
    es_observacion_busqueda,
)
from openpyxl import Workbook
from openpyxl.styles import Alignment
from pathlib import Path
from textwrap import wrap
from uuid import uuid4


# ======================
# FUNCIONES DE GENERACIÓN DEL REPORTE EXCEL
# ======================
def generar_resultados_excel(destino=None):
    """Genera el Excel de resultados e incidencias y su trazabilidad dentro del contexto de ejecución."""
    with contexto():
        encontrados, incidencias = datos_reporte()
        filas = [fila[:6] + ('',) + fila[6:] for fila in encontrados]
        for producto, supermercado, marca, minimo, maximo, estado, error, fecha in incidencias:
            filas.append((producto, None, None, None, fecha, supermercado,
                          describir_error_busqueda(error, estado), marca, minimo, maximo))

        if destino is None:
            RUTA_REPORTES.mkdir(parents=True, exist_ok=True)
        libro = Workbook()
        hoja = libro.active
        hoja.title = "resultados"
        agregar_fila_literal(hoja, ["producto", "nombre", "precio", "url", "fecha", "supermercado",
                                 "error", "marca_solicitada", "precio_minimo", "precio_maximo"])
        for fila in filas:
            agregar_fila_literal(hoja, fila)
        aplicar_formato_salida_excel(hoja)
        hoja.column_dimensions['G'].width = 80
        for celda in hoja['G'][1:]:
            celda.alignment = Alignment(vertical='top', wrap_text=True)
            if celda.value:
                hoja.row_dimensions[celda.row].height = 15 * max(1, len(wrap(str(celda.value), width=75)))
        datos = metadatos()
        datos['filas_resultado'] = len(filas)
        datos['productos_encontrados'] = len(encontrados)
        datos['consultas_con_incidencias'] = len(incidencias)
        auditoria = libro.create_sheet('ejecucion')
        agregar_fila_literal(auditoria, ['campo', 'valor'])
        for campo, valor in datos.items():
            agregar_fila_literal(auditoria, [campo, valor])
        aplicar_formato_salida_excel(auditoria)
        queue, detalles = datos_auditoria_reporte()
        for nombre, encabezados, registros in (
            ('Queue', ('ID EJECUCIÓN', 'ARCHIVO', 'ESTADO', 'MÓDULO ACTUAL', 'ÚLTIMO MÓDULO',
                       'FECHA CREACIÓN', 'FECHA FIN', 'COMENTARIO'), queue),
            ('Details', ('ID EJECUCIÓN', 'PRODUCTO', 'SUPERMERCADO', 'ESTADO', 'INTENTOS',
                         'COMENTARIO', 'FECHA FIN'), detalles),
            ('Aux', ('PRODUCTO', 'NOMBRE', 'PRECIO', 'URL', 'FECHA', 'SUPERMERCADO', 'MARCA',
                     'PRECIO MÍNIMO', 'PRECIO MÁXIMO'), encontrados),
        ):
            vista = libro.create_sheet(nombre)
            agregar_fila_literal(vista, encabezados)
            for registro in registros:
                agregar_fila_literal(vista, registro)
            aplicar_formato_salida_excel(vista)
        from config.archivos import REPROCESO_CARPETA, ruta_reproceso
        original = Path(ajustes_bot.EXCEL_SALIDA)
        salida = (Path(destino) if destino is not None else
                  ruta_reproceso(original.parent / str(id_ejecucion_operativo())) / original.name
                  if REPROCESO_CARPETA.get() else original)
        temporal = salida.with_name(f'.{salida.stem}_{uuid4().hex}.xlsx')
        try:
            salida.parent.mkdir(parents=True, exist_ok=True)
            libro.save(temporal)
            reemplazar_atomico(temporal, salida)
        finally:
            libro.close()
            temporal.unlink(missing_ok=True)
        nombre = 'trazabilidad_' + str(datos.get('activacion_id') or 'sin_activacion') + '.json'
        guardar_json(salida.parent / nombre, datos)
        obtener_logger("REPORTE").info("EXCEL DE SALIDA GENERADO CON %s FILAS", len(filas))
        return salida


# ======================
# ERRORES DEL PROCESO
# ======================
def crear_error_proceso_bot(mensaje, resumen=None, estado_bot='ERROR'):
    """Conserva el resumen y el estado final que se pueden publicar en Weyland."""
    error = crear_error_weyland(mensaje)
    error.resumen_publico = resumen
    error.estado_bot = estado_bot
    return error


# ======================
# FUNCIONES DE RESUMEN DE RESULTADOS Y OBSERVACIONES
# ======================
def leer_resumen(carpeta):
    """Calcula resultados, observaciones, errores y pendientes desde la base aislada de la ejecución."""
    import json
    unidad = Path(carpeta) / 'datos/unidad_canonica.json'
    if unidad.is_file():
        contexto = json.loads(unidad.read_text(encoding='utf-8'))
        datos = resumen_ejecucion(Path(contexto['db']), contexto['id_ejecucion'])
    else:
        datos = resumen_ejecucion(rutas_ejecucion(carpeta).base_datos)
    if datos is None:
        return None
    tareas = datos['tareas']
    correctos = sum(e == 'leido' for e, _ in tareas)
    observaciones = sum(e == 'error' and es_observacion_busqueda(m) for e, m in tareas)
    fallos = sum(e == 'error' for e, _ in tareas) - observaciones
    pendientes = sum(e == 'pendiente' for e, _ in tareas)
    return {'procesados': correctos + fallos + observaciones, 'correctos': correctos,
            'errores': fallos + datos['archivos_error'], 'observaciones': observaciones,
            'pendientes': pendientes, 'productos_encontrados': datos['productos']}
