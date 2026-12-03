# ======================
# Import
# ======================

"""Conexión SQLite, esquema y consultas del proceso."""

import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
import os
from uuid import uuid4

from config.archivos import FORMATO_ID_EJECUCION, REPROCESO_CARPETA, RESERVA_REPROCESO


VERSION_ESQUEMA = 7


# Claves estables: el valor operativo pertenece al contexto de cada ejecución.
BASE_DATOS_ACTUAL = ContextVar('base_datos_actual', default=None)
ARCHIVOS_ENTRADA = ContextVar('archivos_entrada', default=None)


# ======================
# SESIÓN DE BASE DE DATOS POR EJECUCIÓN
# ======================


@contextmanager
def ambito_base_datos(ruta=None):
    """Aísla la selección de SQLite y restaura la anterior al salir, incluso ante errores."""
    token = BASE_DATOS_ACTUAL.set(None)
    try:
        if ruta is not None:
            configurar_base_datos(ruta)
        yield
    finally:
        BASE_DATOS_ACTUAL.reset(token)


def obtener_base_datos():
    """Exige una sesión SQLite configurada en el contexto actual."""
    base = BASE_DATOS_ACTUAL.get()
    if base is None:
        raise RuntimeError('La base de datos no esta configurada.')
    return base


# ======================
# FUNCIONES DE ÁMBITO DE ARCHIVOS
# ======================
@contextmanager
def ambito_archivos(rutas):
    """Limita consultas y reportes a los archivos locales seleccionados, sin borrar historia."""
    token = ARCHIVOS_ENTRADA.set(tuple(dict.fromkeys(str(Path(r).resolve()) for r in rutas)))
    try:
        yield
    finally:
        ARCHIVOS_ENTRADA.reset(token)


def filtro_archivos(alias='DETAILS_SUPERMERCADOS'):
    """Construye el filtro parametrizado que limita las consultas a los inputs del contexto actual."""
    rutas = ARCHIVOS_ENTRADA.get()
    if rutas is None:
        return '', ()
    if not rutas:
        return ' AND 0', ()
    condicion, parametros = filtro_queue_rutas(rutas)
    return f' AND {alias}.detail_id IN (SELECT id FROM AUX_SUPERMERCADOS_INPUTS WHERE {condicion})', parametros


def filtro_queue_rutas(rutas):
    """Selecciona los archivos de la ejecución indicada o su última versión."""

    from config import configuracion

    identificador = configuracion.IDENTIFICADOR_LOCAL.get()
    rutas = tuple(ruta_persistida(r) for r in rutas)
    marcadores = ','.join('?' for _ in rutas)
    condicion = f'ruta IN ({marcadores})'
    if identificador:
        return condicion + ' AND id_ejecucion=?', (*rutas, identificador)
    return condicion + ' AND id IN (SELECT MAX(id) FROM AUX_SUPERMERCADOS_INPUTS GROUP BY ruta)', rutas


# ======================
# FUNCIONES DE CONEXIÓN A LA BASE DE DATOS
# ======================
def conectar_sqlite(*args, **kwargs):
    """Abre SQLite con el tiempo límite centralizado, sin duplicar su configuración."""
    from config.configuracion import DB_TIMEOUT
    kwargs.setdefault('timeout',DB_TIMEOUT)
    con = sqlite3.connect(*args, **kwargs)
    if kwargs.get('uri') and args and 'mode=ro' in str(args[0]):
        tablas={f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'AUX_SUPERMERCADOS_INPUTS' not in tablas and 'QUEUE_SUPERMERCADOS' in tablas:
            con.execute('CREATE TEMP VIEW AUX_SUPERMERCADOS_INPUTS AS SELECT * FROM main.QUEUE_SUPERMERCADOS')
    return con


def configurar_base_datos(ruta_db):
    """Selecciona la base operativa, crea su carpeta e inicializa su estructura."""
    base = Path(ruta_db)
    base.parent.mkdir(parents=True, exist_ok=True)
    token = BASE_DATOS_ACTUAL.set(base)
    try:
        inicializar_bd()
    except Exception:
        BASE_DATOS_ACTUAL.reset(token)
        raise


def obtener_db_conexion_sql3():
    """Abre la base seleccionada y activa la verificación de claves foráneas."""
    conexion = conectar_sqlite(obtener_base_datos())
    conexion.row_factory = fila_operativa
    conexion.execute('PRAGMA foreign_keys = ON')
    conexion.execute('PRAGMA journal_mode = WAL')
    return conexion


# ======================
# FUNCIONES DE ESQUEMA Y MIGRACIONES
# ======================
def obtener_columnas(conexion, tabla):
    """Consulta los nombres de columnas de una tabla durante la validación o migración."""
    return {fila[1] for fila in conexion.execute('PRAGMA table_info(' + tabla + ')')}


def crear_tablas(conexion, prefijo='', *, estandar=False):
    """Crea las tablas de archivos, tareas y resultados con sus restricciones."""
    tabla_archivos = 'AUX_SUPERMERCADOS_INPUTS' if estandar else prefijo + 'details'
    tabla_tareas = 'DETAILS_SUPERMERCADOS' if estandar else prefijo + 'cola'
    tabla_resultados = 'AUX_SUPERMERCADOS_RESULTADOS' if estandar else prefijo + 'resultados'
    referencias_archivos = tabla_archivos if estandar else 'details'
    referencias_tareas = tabla_tareas if estandar else 'cola'

    estado_archivo = ("DEFAULT 'PENDIENTE' CHECK (estado IN "
                      "('PENDIENTE','EN_EJECUCION','FINALIZADO_CON_ERROR','FINALIZADO','ERROR'))"
                      if estandar else "DEFAULT 'pendiente' CHECK (estado IN ('pendiente','leido','error'))")
    estado_tarea = ("DEFAULT 'PENDIENTE' CHECK (estado IN ('PENDIENTE','LEIDO','ERROR'))"
                    if estandar else "DEFAULT 'pendiente' CHECK (estado IN ('pendiente','leido','error'))")
    seguimiento = ('id_ejecucion TEXT, modulo_actual TEXT, ultimo_modulo_completado TEXT, ruta_reporte TEXT, reporte_pendiente INTEGER NOT NULL DEFAULT 0,'
                   if estandar else '')

    ruta_columna = 'ruta TEXT' if estandar else 'ruta TEXT UNIQUE'
    conexion.execute(f'''
        CREATE TABLE IF NOT EXISTS {tabla_archivos} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            archivo TEXT NOT NULL,
            {ruta_columna},
            estado TEXT NOT NULL {estado_archivo},
            {seguimiento}
            error TEXT,
            fecha_creacion TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            fecha_fin TEXT
        )
    ''')
    conexion.execute(f'''
        CREATE TABLE IF NOT EXISTS {tabla_tareas} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detail_id INTEGER REFERENCES {referencias_archivos}(id),
            producto TEXT NOT NULL,
            supermercado TEXT NOT NULL,
            marca TEXT NOT NULL DEFAULT '',
            precio_minimo REAL,
            precio_maximo REAL,
            estado TEXT NOT NULL {estado_tarea},
            reintentos INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            fecha_creacion TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            fecha_fin TEXT
        )
    ''')
    conexion.execute(f'''
        CREATE TABLE IF NOT EXISTS {tabla_resultados} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cola_id INTEGER REFERENCES {referencias_tareas}(id),
            supermercado TEXT,
            producto TEXT,
            nombre TEXT,
            precio REAL,
            url TEXT,
            fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
    ''')


def migrar_estructura_anterior(conexion):
    """Respalda y convierte el esquema antiguo dentro de una transacción recuperable."""
    ruta_db = obtener_base_datos()
    copia = ruta_db.with_name(ruta_db.name + '.pre_v2_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:8] + '.bak')
    with closing(conectar_sqlite(copia)) as destino:
        conexion.backup(destino)
    conexion.execute('PRAGMA foreign_keys = OFF')
    try:
        conexion.execute('BEGIN IMMEDIATE')
        crear_tablas(conexion, '_v2_')
        archivo_id = 'cola_id' if 'cola_id' in obtener_columnas(conexion, 'details') else 'NULL'
        conexion.execute('''
            INSERT INTO _v2_details (id, archivo, estado, error, fecha_creacion, fecha_fin)
            SELECT id, archivo, CASE WHEN estado='error' THEN 'error' ELSE 'leido' END,
                error, fecha_creacion, COALESCE(fecha_fin, fecha_creacion) FROM cola
        ''')
        conexion.execute(f'''
            INSERT INTO _v2_cola (id, detail_id, producto, supermercado, estado, reintentos, error, fecha_creacion, fecha_fin)
            SELECT id, {archivo_id}, producto, supermercado,
                CASE WHEN estado='ok' THEN 'leido' ELSE estado END,
                reintentos, error, fecha_creacion, fecha_fin FROM details
        ''')
        columnas_resultados = obtener_columnas(conexion, 'resultados')
        if columnas_resultados:
            tarea_id = next((nombre for nombre in ('detail_id', 'details_id') if nombre in columnas_resultados), 'NULL')
            conexion.execute(f'''
                INSERT INTO _v2_resultados (id, cola_id, supermercado, producto, nombre, precio, url, fecha)
                SELECT id, {tarea_id}, supermercado, producto, nombre, precio, url, fecha FROM resultados
            ''')
            conexion.execute('DROP TABLE resultados')
        conexion.execute('DROP TABLE details')
        conexion.execute('DROP TABLE cola')
        for tabla in ('details', 'cola', 'resultados'):
            conexion.execute('ALTER TABLE _v2_' + tabla + ' RENAME TO ' + tabla)
        if conexion.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('La migracion encontro referencias invalidas; se conserva la estructura anterior.')
        conexion.execute('PRAGMA user_version = 2')
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.execute('PRAGMA foreign_keys = ON')


def migrar_filtros(conexion):
    """Respalda y migra las tareas para incorporar marca y rango de precios."""
    ruta_db = obtener_base_datos()
    copia = ruta_db.with_name(ruta_db.name + '.pre_v3_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:8] + '.bak')
    with closing(conectar_sqlite(copia)) as destino:
        conexion.backup(destino)
    conexion.execute('PRAGMA foreign_keys = OFF')
    try:
        conexion.execute('BEGIN IMMEDIATE')
        conexion.execute('''CREATE TABLE cola_filtros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detail_id INTEGER REFERENCES details(id),
            producto TEXT NOT NULL, supermercado TEXT NOT NULL,
            marca TEXT NOT NULL DEFAULT '', precio_minimo REAL, precio_maximo REAL,
            estado TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'leido', 'error')),
            reintentos INTEGER NOT NULL DEFAULT 0, error TEXT,
            fecha_creacion TEXT NOT NULL DEFAULT (datetime('now', 'localtime')), fecha_fin TEXT
        )''')
        columnas = 'id, detail_id, producto, supermercado, estado, reintentos, error, fecha_creacion, fecha_fin'
        conexion.execute(f'INSERT INTO cola_filtros ({columnas}) SELECT {columnas} FROM cola')
        conexion.execute('DROP TABLE cola')
        conexion.execute('ALTER TABLE cola_filtros RENAME TO cola')
        if conexion.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('La migracion de filtros encontro referencias invalidas')
        conexion.commit()
    except Exception:
        conexion.rollback()
        raise
    finally:
        conexion.execute('PRAGMA foreign_keys = ON')


def migrar_estados_operativos(conexion):
    """Migra las tablas operativas sin perder estados, tareas ni resultados."""

    grupo_v3 = ('details', 'cola', 'resultados')
    grupo_v4 = ('AUX_SUPERMERCADOS_INPUTS', 'DETAILS_SUPERMERCADOS', 'AUX_SUPERMERCADOS_RESULTADOS')
    hay_v3 = bool(obtener_columnas(conexion, grupo_v3[0]))
    columnas = obtener_columnas(conexion, grupo_v4[0])
    if hay_v3 and columnas:
        raise RuntimeError('SQLite contiene dos esquemas operativos')
    version = conexion.execute('PRAGMA user_version').fetchone()[0]
    if not (hay_v3 or columnas) or ('id_ejecucion' in columnas and version >= 6):
        return
    origen = grupo_v3 if hay_v3 else grupo_v4
    for anterior, temporal in zip(origen, ('_migracion_archivos', '_migracion_tareas', '_migracion_productos')):
        if obtener_columnas(conexion, anterior):
            conexion.execute(f'ALTER TABLE {anterior} RENAME TO {temporal}')
    crear_tablas(conexion, estandar=True)

    if 'id_ejecucion' in columnas:
        conexion.execute("""
            INSERT INTO AUX_SUPERMERCADOS_INPUTS
            (id, archivo, ruta, estado, error, fecha_creacion, fecha_fin, id_ejecucion,
             modulo_actual, ultimo_modulo_completado, ruta_reporte, reporte_pendiente)
            SELECT id, archivo, ruta, CASE estado WHEN 'PROCESADO' THEN 'FINALIZADO' ELSE estado END,
                   error, fecha_creacion, fecha_fin, id_ejecucion,
                   modulo_actual, ultimo_modulo_completado, ruta_reporte,
                   CASE WHEN estado='PROCESADO' THEN 1 ELSE 0 END FROM _migracion_archivos
        """)
    else:
        conexion.execute("""
            INSERT INTO AUX_SUPERMERCADOS_INPUTS (id, archivo, ruta, estado, error, fecha_creacion, fecha_fin, reporte_pendiente)
            SELECT id, archivo, ruta,
                CASE LOWER(estado) WHEN 'leido' THEN 'FINALIZADO' WHEN 'procesado' THEN 'FINALIZADO'
                    ELSE UPPER(estado) END,
                error, fecha_creacion, fecha_fin,
                CASE LOWER(estado) WHEN 'leido' THEN 1 WHEN 'procesado' THEN 1 ELSE 0 END FROM _migracion_archivos
        """)
    conexion.execute("""
        INSERT INTO DETAILS_SUPERMERCADOS
        (id, detail_id, producto, supermercado, marca, precio_minimo, precio_maximo,
         estado, reintentos, error, fecha_creacion, fecha_fin)
        SELECT id, detail_id, producto, supermercado, marca, precio_minimo, precio_maximo,
               UPPER(estado), reintentos, error, fecha_creacion, fecha_fin FROM _migracion_tareas
    """)
    if obtener_columnas(conexion, '_migracion_productos'):
        conexion.execute("""
            INSERT INTO AUX_SUPERMERCADOS_RESULTADOS
            (id, cola_id, supermercado, producto, nombre, precio, url, fecha)
            SELECT id, cola_id, supermercado, producto, nombre, precio, url, fecha FROM _migracion_productos
        """)
    if conexion.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración de estados encontró relaciones inválidas')
    for tabla in ('_migracion_productos', '_migracion_tareas', '_migracion_archivos'):
        conexion.execute(f'DROP TABLE IF EXISTS {tabla}')



def migrar_estados_queue(conexion, tabla, estado_final, *, supermercado=False):
    """Reconstruye el CHECK de la Queue sin cambiar sus IDs, dependencias ni índices."""
    def esquema_anterior():
        fila = conexion.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tabla,)
        ).fetchone()
        return fila[0] if fila and "'PROCESADO'" in fila[0] else None

    if not esquema_anterior():
        return
    conexion.execute("PRAGMA foreign_keys = OFF")
    try:
        with conexion:
            conexion.execute("BEGIN IMMEDIATE")
            esquema = esquema_anterior()
            if esquema is None:
                return
            auxiliares = conexion.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL",
                (tabla,),
            ).fetchall()
            temporal = "_queue_estados_v126"
            ddl = "CREATE TABLE " + temporal + esquema[esquema.index("("):]
            ddl = ddl.replace("'PROCESADO'", "'FINALIZADO_CON_ERROR'")
            columnas = [fila[1] for fila in conexion.execute(f"PRAGMA table_info({tabla})")]
            nombres = ",".join(columnas)
            expresiones = dict(estado=estado_final)
            if supermercado:
                ddl = ddl[:ddl.rfind(")")] + ", reporte_pendiente INTEGER NOT NULL DEFAULT 0)"
                nombres += ",reporte_pendiente"
            reemplazo = ",".join(expresiones.get(columna, columna) for columna in columnas)
            if supermercado:
                reemplazo += ",CASE WHEN estado='PROCESADO' THEN 1 ELSE 0 END"
            conexion.execute(ddl)
            conexion.execute(f"INSERT INTO {temporal} ({nombres}) SELECT {reemplazo} FROM {tabla}")
            if supermercado:
                secuencia = conexion.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (tabla,)).fetchone()
            conexion.execute(f"DROP TABLE {tabla}")
            conexion.execute(f"ALTER TABLE {temporal} RENAME TO {tabla}")
            if supermercado and secuencia:
                cursor = conexion.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (secuencia[0], tabla))
                if not cursor.rowcount:
                    conexion.execute("INSERT INTO sqlite_sequence VALUES(?,?)", (tabla, secuencia[0]))
            for (sql,) in auxiliares:
                conexion.execute(sql)
            if conexion.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("La migración de Queue encontró relaciones inválidas")
    finally:
        conexion.execute("PRAGMA foreign_keys = ON")


def inicializar_bd():
    """Detecta migraciones pendientes y asegura el esquema, los índices y las restricciones."""
    with closing(obtener_db_conexion_sql3()) as conexion:
        adoptar_queue_por_ejecucion(conexion)
        if 'producto' in obtener_columnas(conexion, 'details') and 'archivo' in obtener_columnas(conexion, 'cola'):
            migrar_estructura_anterior(conexion)
        if obtener_columnas(conexion, 'cola') and 'marca' not in obtener_columnas(conexion, 'cola'):
            migrar_filtros(conexion)
        if conexion.execute('PRAGMA user_version').fetchone()[0] >= 6:
            migrar_estados_queue(conexion, 'AUX_SUPERMERCADOS_INPUTS',
                                "CASE estado WHEN 'PROCESADO' THEN 'FINALIZADO' ELSE estado END",
                                supermercado=True)
        with conexion:
            conexion.execute('BEGIN IMMEDIATE')
            migrar_estados_operativos(conexion)
            crear_tablas(conexion, estandar=True)
            agregar_carpeta_reproceso(conexion, 'AUX_SUPERMERCADOS_INPUTS')
            for sql in (
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_cola_filtros ON DETAILS_SUPERMERCADOS(detail_id, producto, supermercado, marca, COALESCE(precio_minimo, -1), COALESCE(precio_maximo, -1))",
                'CREATE INDEX IF NOT EXISTS idx_details_estado ON AUX_SUPERMERCADOS_INPUTS(estado)',
                'CREATE INDEX IF NOT EXISTS idx_cola_estado ON DETAILS_SUPERMERCADOS(estado)',
                'CREATE INDEX IF NOT EXISTS idx_cola_detail ON DETAILS_SUPERMERCADOS(detail_id)',
                'CREATE INDEX IF NOT EXISTS idx_resultados_busqueda ON AUX_SUPERMERCADOS_RESULTADOS(producto, supermercado, fecha)',
                'CREATE INDEX IF NOT EXISTS idx_resultados_cola ON AUX_SUPERMERCADOS_RESULTADOS(cola_id)',
            ):
                conexion.execute(sql)
            conexion.execute('CREATE INDEX IF NOT EXISTS idx_queue_ejecucion ON AUX_SUPERMERCADOS_INPUTS(id_ejecucion)')
            conexion.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_ejecucion_ruta '
                             'ON AUX_SUPERMERCADOS_INPUTS(id_ejecucion, ruta)')
            conexion.execute('CREATE INDEX IF NOT EXISTS idx_queue_ruta ON AUX_SUPERMERCADOS_INPUTS(ruta)')
            conexion.execute(f'PRAGMA user_version = {VERSION_ESQUEMA}')

    with closing(obtener_db_conexion_sql3()) as esquema:
        migrar_details_v132(esquema)
        completar_queue_canonica(esquema)
        with esquema:
            completar_columnas_canonicas(esquema)


# ======================
# FUNCIONES DE REGISTRO Y ACTUALIZACIÓN DE ESTADOS
# ======================
def id_ejecucion_operativo():
    """Resuelve el ID local o la correlación de la base web aislada."""

    from config import configuracion

    reanudacion = configuracion.IDENTIFICADOR_LOCAL.get()
    if reanudacion is not None:
        return reanudacion
    contexto = configuracion.actual()
    if contexto.get('solicitud_id') is not None:
        return os.getenv('WEYLAND_ID_EJECUCION_BOT') or contexto['activacion_id']
    activacion = configuracion.CONTEXTO_EJECUCION.get()
    if activacion is None:
        return contexto['activacion_id']
    if 'id_ejecucion_local' not in activacion:
        inicio = datetime.now()
        with closing(obtener_db_conexion_sql3()) as conexion:
            for segundos in range(86400):
                candidato = (inicio + timedelta(seconds=segundos)).strftime(FORMATO_ID_EJECUCION)
                existente = conexion.execute(
                    'SELECT 1 FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=? LIMIT 1', (candidato,),
                ).fetchone()
                if not existente:
                    activacion['id_ejecucion_local'] = candidato
                    break
            else:
                raise RuntimeError('No se pudo asignar un ID_EJECUCION nuevo')
    return activacion['id_ejecucion_local']


def registrar_archivo(ruta, fecha):
    """Registra o recupera el archivo por su ruta y reinicia su estado de lectura."""
    ruta = Path(ruta).resolve()
    from config import configuracion

    identificador = id_ejecucion_operativo()
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.execute('BEGIN IMMEDIATE')
        fila = conexion.execute(
            'SELECT id, id_ejecucion, estado FROM AUX_SUPERMERCADOS_INPUTS WHERE ruta=? AND id_ejecucion IS ?',
            (ruta_persistida(ruta), identificador),
        ).fetchone()
        if not fila:
            fila = conexion.execute(
                'SELECT id, id_ejecucion, estado FROM AUX_SUPERMERCADOS_INPUTS '
                'WHERE id_ejecucion IS NULL AND (ruta=? OR (ruta IS NULL AND archivo=?)) ORDER BY id DESC LIMIT 1',
                (ruta_persistida(ruta), ruta.name),
            ).fetchone()
        if fila:
            archivo_id, id_anterior, estado = fila
            if identificador and str(id_anterior) == str(identificador) and estado == 'FINALIZADO':
                raise RuntimeError(f"LA EJECUCIÓN {identificador} YA ESTÁ {estado}")
            conexion.execute("""
                UPDATE AUX_SUPERMERCADOS_INPUTS SET ruta=?, id_ejecucion=?, estado='PENDIENTE',
                    error=NULL, fecha_fin=NULL, modulo_actual='CARGA', reporte_pendiente=0,
                    ultimo_modulo_completado=NULL, ruta_reporte=NULL WHERE id=?
            """, (ruta_persistida(ruta), identificador, archivo_id))
        else:
            archivo_id = conexion.execute("""
                INSERT INTO AUX_SUPERMERCADOS_INPUTS
                (archivo, ruta, id_ejecucion, estado, fecha_creacion, modulo_actual, id_automate)
                VALUES (?, ?, ?, 'PENDIENTE', ?, 'CARGA', ?)
            """, (ruta.name, ruta_persistida(ruta), identificador, fecha,
                  None if configuracion.AUTOMATE_CIERRE == 'etapa_100' else RESERVA_REPROCESO.get() or (configuracion.actual().get('solicitud_id')
                      if os.getenv('WEYLAND_ID_EJECUCION_BOT') else None))).lastrowid
    return archivo_id


def actualizar_ruta_entrada(archivo_id, ruta):
    """Confirma la ubicación del Excel bajo el ID que ya está en Queue."""
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.execute("UPDATE AUX_SUPERMERCADOS_INPUTS SET ruta=? WHERE id=?",
                         (ruta_persistida(ruta), archivo_id))


def actualizar_archivo(archivo_id, estado, fecha, error=None):
    """Actualiza el estado, fecha y error de un archivo de entrada."""
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.execute('UPDATE AUX_SUPERMERCADOS_INPUTS SET estado=?, fecha_fin=?, error=? WHERE id=?', (estado.upper(), fecha, error, archivo_id))


def actualizar_cola(id_tarea, estado, reintentos, fecha_fin=None, error=None):
    """Actualiza el estado y los intentos de una tarea concreta."""
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.execute('UPDATE DETAILS_SUPERMERCADOS SET estado=?, reintentos=?, fecha_fin=?, error=? WHERE id=?', (estado.upper(), reintentos, fecha_fin, error, id_tarea))


def procesar_archivo(ruta):
    """Cierra las búsquedas resueltas y registra que falta entregar el reporte."""

    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        parametros = (ruta_persistida(ruta), id_ejecucion_operativo())
        if conexion.execute("SELECT 1 FROM DETAILS_SUPERMERCADOS WHERE estado='EN_PROCESO' AND detail_id IN (SELECT id FROM AUX_SUPERMERCADOS_INPUTS WHERE ruta=? AND id_ejecucion IS ?) LIMIT 1", parametros).fetchone():
            raise RuntimeError('DETAILS EN_PROCESO AL CERRAR; NO SE CONFIRMA LA EJECUCION')
        conexion.execute("""
            UPDATE AUX_SUPERMERCADOS_INPUTS AS q SET estado='PENDIENTE'
            WHERE q.ruta=? AND q.id_ejecucion IS ? AND q.estado='EN_EJECUCION' AND EXISTS (
                SELECT 1 FROM DETAILS_SUPERMERCADOS WHERE detail_id=q.id AND estado='PENDIENTE'
            )
        """, parametros)
        cursor = conexion.execute("""
            UPDATE AUX_SUPERMERCADOS_INPUTS AS q SET
                estado=CASE WHEN EXISTS (
                    SELECT 1 FROM DETAILS_SUPERMERCADOS WHERE detail_id=q.id AND estado='ERROR'
                ) THEN 'FINALIZADO_CON_ERROR' ELSE 'FINALIZADO' END, reporte_pendiente=1,
                modulo_actual='REPORTE', ultimo_modulo_completado='CONSULTA'
            WHERE q.ruta=? AND q.id_ejecucion IS ? AND q.estado='EN_EJECUCION' AND NOT EXISTS (
                SELECT 1 FROM DETAILS_SUPERMERCADOS WHERE detail_id=q.id AND estado='PENDIENTE'
            )
        """, parametros)
        return cursor.rowcount == 1


def cerrar_archivos(rutas, reporte, confirmado):
    """Persiste el reporte y cierra solo los archivos con entrega confirmada."""

    reporte = str(Path(reporte).resolve())
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        consulta = """
            UPDATE AUX_SUPERMERCADOS_INPUTS SET reporte_pendiente=?, ruta_reporte=?, modulo_actual='CIERRE',
                ultimo_modulo_completado='REPORTE',
                fecha_fin=CASE WHEN ? THEN datetime('now', 'localtime') ELSE NULL END
            WHERE reporte_pendiente=1 AND estado IN ('FINALIZADO','FINALIZADO_CON_ERROR')
        """
        if rutas is None:  # SQLite aislado de una única solicitud web.
            conexion.execute(consulta, (int(not confirmado), reporte, confirmado))
        else:
            identificador = id_ejecucion_operativo()
            conexion.executemany(consulta + ' AND ruta=? AND id_ejecucion IS ?',
                                 [(int(not confirmado), reporte, confirmado, ruta_persistida(ruta), identificador)
                                  for ruta in rutas])


def archivos_por_ejecucion(identificador):
    """Consulta los archivos y estados previamente asociados al ID."""

    with closing(obtener_db_conexion_sql3()) as conexion:
        return conexion.execute("""
            SELECT ruta, CASE WHEN reporte_pendiente=1 THEN 'CIERRE_PENDIENTE' ELSE estado END
            FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=? ORDER BY id
        """, (identificador,)).fetchall()


def archivos_pendientes_sin_reporte(identificador):
    """Recupera las entradas ya procesadas que aún deben entrar al Excel consolidado."""
    with closing(obtener_db_conexion_sql3()) as conexion:
        return {Path(ruta) for ruta, in conexion.execute("""
            SELECT ruta FROM AUX_SUPERMERCADOS_INPUTS
            WHERE id_ejecucion=? AND reporte_pendiente=1 AND ruta_reporte IS NULL AND ruta IS NOT NULL
        """, (identificador,))}


def archivos_con_cierre_pendiente():
    """Identifica entradas que esperan confirmación y no se deben reprocesar."""

    with closing(obtener_db_conexion_sql3()) as conexion:
        return {Path(ruta) for ruta, in conexion.execute("""
            SELECT ruta FROM AUX_SUPERMERCADOS_INPUTS
            WHERE reporte_pendiente=1 AND estado IN ('FINALIZADO','FINALIZADO_CON_ERROR') AND ruta_reporte IS NOT NULL AND ruta IS NOT NULL
        """)}


def confirmar_cierre_por_correo(identificador):
    """Recupera el cierre cuando el correo pendiente ya tiene confirmación."""

    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.execute("""
            UPDATE AUX_SUPERMERCADOS_INPUTS SET reporte_pendiente=0, fecha_fin=datetime('now', 'localtime')
            WHERE id_ejecucion=? AND reporte_pendiente=1 AND ruta_reporte IS NOT NULL
        """, (identificador,))


def obtener_estado_fallo(id_ejecucion):
    """Obtiene los estados de archivos y conteos de búsquedas para el diagnóstico."""

    with closing(obtener_db_conexion_sql3()) as conexion:
        estados = conexion.execute("""
            SELECT DISTINCT estado FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=? ORDER BY estado
        """, (id_ejecucion,)).fetchall()
        detalles = conexion.execute("""
            SELECT d.estado, COUNT(*) FROM DETAILS_SUPERMERCADOS d
            JOIN AUX_SUPERMERCADOS_INPUTS q ON q.id=d.detail_id
            WHERE q.id_ejecucion=? GROUP BY d.estado
        """, (id_ejecucion,)).fetchall()
    return ', '.join(estado for estado, in estados) or 'NO_ENCONTRADA', detalles


def registrar_error_ejecucion(rutas):
    """Marca fallos críticos sin cambiar el estado de búsquedas ya confirmadas."""

    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.executemany("""
            UPDATE AUX_SUPERMERCADOS_INPUTS SET estado='ERROR', reporte_pendiente=0, error='Fallo crítico del proceso',
                fecha_fin=datetime('now', 'localtime')
            WHERE ruta=? AND id_ejecucion IS ? AND (estado='EN_EJECUCION' OR reporte_pendiente=1)
        """, [(ruta_persistida(ruta), id_ejecucion_operativo()) for ruta in rutas])


# ======================
# FUNCIONES DE RESULTADOS Y REPROCESO
# ======================
def guardar_resultados(id_tarea, supermercado, producto, resultados, reintentos, fecha):
    """Guarda los productos y marca la tarea como leída en la misma transacción."""
    if not resultados:
        raise ValueError('No hay resultados para guardar')
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        conexion.executemany(
            'INSERT INTO AUX_SUPERMERCADOS_RESULTADOS (cola_id, supermercado, producto, nombre, precio, url, fecha) VALUES (?, ?, ?, ?, ?, ?, ?)',
            [(id_tarea, supermercado, producto, dato['nombre'], dato['precio'], dato['url'], fecha) for dato in resultados],
        )
        cursor = conexion.execute("UPDATE DETAILS_SUPERMERCADOS SET estado='LEIDO', reintentos=?, fecha_fin=?, error=NULL WHERE id=?", (reintentos, fecha, id_tarea))
        if cursor.rowcount != 1:
            raise ValueError('La tarea no existe en cola: ' + str(id_tarea))


def reencolar_errores():
    """Rehabilita las tareas fallidas del ámbito actual para volver a consultarlas."""
    filtro, parametros = filtro_archivos()
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        cursor = conexion.execute("UPDATE DETAILS_SUPERMERCADOS SET estado='PENDIENTE', reintentos=0, error=NULL, fecha_fin=NULL WHERE estado='ERROR'" + filtro, parametros)
        return cursor.rowcount


# ======================
# FUNCIONES DE CARGA Y CONSULTA DE TAREAS
# ======================
def guardar_tareas_entrada(archivo_id, tareas_validadas, fecha):
    """Inserta las tareas validadas sin duplicarlas y confirma la lectura del archivo."""
    agregadas = omitidas = 0
    with closing(obtener_db_conexion_sql3()) as conexion, conexion:
        for tarea, destinos in tareas_validadas:
            for clave in destinos:
                cursor = conexion.execute(
                    "INSERT OR IGNORE INTO DETAILS_SUPERMERCADOS "
                    "(detail_id, id_ejecucion, producto, supermercado, marca, precio_minimo, precio_maximo, estado, reintentos, fecha_creacion) "
                    "VALUES (?, (SELECT id_ejecucion FROM AUX_SUPERMERCADOS_INPUTS WHERE id=?), ?, ?, ?, ?, ?, 'PENDIENTE', 0, ?)",
                    (archivo_id, archivo_id, tarea['producto'], clave, tarea.get('marca', ''),
                     tarea.get('precio_minimo'), tarea.get('precio_maximo'), fecha))
                if cursor.rowcount:
                    agregadas += 1
                else:
                    omitidas += 1
        conexion.execute("""
            UPDATE AUX_SUPERMERCADOS_INPUTS SET estado='EN_EJECUCION',
                modulo_actual='CONSULTA', ultimo_modulo_completado='CARGA', error=NULL, fecha_fin=NULL
            WHERE id=?
        """, (archivo_id,))
    return agregadas, omitidas


def tareas_pendientes():
    """Obtiene las consultas pendientes de los archivos incluidos en el ámbito actual."""
    filtro, parametros = filtro_archivos()
    with closing(obtener_db_conexion_sql3()) as conexion:
        return conexion.execute(
            "SELECT id, supermercado, producto, marca, precio_minimo, precio_maximo "
            "FROM DETAILS_SUPERMERCADOS WHERE estado='PENDIENTE'" + filtro + " ORDER BY id", parametros).fetchall()


def tareas_con_error():
    """Obtiene las incidencias de las tareas del ámbito actual."""
    filtro, parametros = filtro_archivos()
    with closing(obtener_db_conexion_sql3()) as conexion:
        return conexion.execute("SELECT producto, supermercado, error FROM DETAILS_SUPERMERCADOS WHERE estado='ERROR'" + filtro + " ORDER BY id", parametros).fetchall()


# ======================
# FUNCIONES DE REPORTES Y DIAGNÓSTICO
# ======================
def datos_reporte():
    """Reúne productos e incidencias para el reporte, respetando el ámbito de entrada."""
    filtro, parametros = filtro_archivos('c')
    with closing(obtener_db_conexion_sql3()) as conexion:
        encontrados = conexion.execute(
            "SELECT r.producto, r.nombre, r.precio, r.url, r.fecha, r.supermercado, "
            "c.marca, c.precio_minimo, c.precio_maximo "
            "FROM AUX_SUPERMERCADOS_RESULTADOS r LEFT JOIN DETAILS_SUPERMERCADOS c ON c.id=r.cola_id WHERE 1=1" + filtro + " ORDER BY r.fecha, r.id", parametros).fetchall()
        incidencias = conexion.execute(
            "SELECT c.producto, c.supermercado, c.marca, c.precio_minimo, c.precio_maximo, "
            "LOWER(c.estado), c.error, COALESCE(c.fecha_fin, c.fecha_creacion) FROM DETAILS_SUPERMERCADOS c "
            "WHERE (c.estado<>'LEIDO' OR NOT EXISTS "
            "(SELECT 1 FROM AUX_SUPERMERCADOS_RESULTADOS r WHERE r.cola_id=c.id))" + filtro + " ORDER BY c.id", parametros).fetchall()
    return encontrados, incidencias


def datos_auditoria_reporte():
    """Obtiene los archivos y el detalle operacional del ámbito del reporte."""

    filtro, parametros = filtro_archivos('d')
    rutas = ARCHIVOS_ENTRADA.get()
    condicion, parametros_queue = filtro_queue_rutas(rutas) if rutas is not None else ('1=1', ())
    with closing(obtener_db_conexion_sql3()) as conexion:
        queue = conexion.execute("""
            SELECT id_ejecucion, archivo, estado, modulo_actual, ultimo_modulo_completado,
                   fecha_creacion, fecha_fin, error FROM AUX_SUPERMERCADOS_INPUTS
        """ + ' WHERE ' + condicion + ' ORDER BY id', parametros_queue).fetchall()
        detalles = conexion.execute("""
            SELECT q.id_ejecucion, d.producto, d.supermercado, d.estado, d.reintentos,
                   d.error, d.fecha_fin FROM DETAILS_SUPERMERCADOS d
            LEFT JOIN AUX_SUPERMERCADOS_INPUTS q ON q.id=d.detail_id WHERE 1=1
        """ + filtro + ' ORDER BY d.id', parametros).fetchall()
    return queue, detalles


def resumen_ejecucion(ruta, identificador=None):
    """Lee los contadores de una base existente en modo de solo lectura."""
    ruta = Path(ruta)
    if not ruta.is_file():
        return None
    with closing(conectar_sqlite(ruta.resolve().as_uri() + '?mode=ro', uri=True)) as conexion:
        if obtener_columnas(conexion, 'DETAILS_SUPERMERCADOS'):
            archivos, tareas, resultados = ('AUX_SUPERMERCADOS_INPUTS', 'DETAILS_SUPERMERCADOS', 'AUX_SUPERMERCADOS_RESULTADOS')
        else:
            archivos, tareas, resultados = ('details', 'cola', 'resultados')
        filtro = f' WHERE detail_id IN (SELECT id FROM {archivos} WHERE id_ejecucion=?)' if identificador and archivos == 'AUX_SUPERMERCADOS_INPUTS' else ''
        parametros=(identificador,) if filtro else ()
        filtro_archivo=' AND id_ejecucion=?' if filtro else ''
        filtro_resultado=f' WHERE cola_id IN (SELECT id FROM {tareas}'+filtro+')' if filtro else ''
        return {
            'tareas': conexion.execute(f'SELECT LOWER(estado),error FROM {tareas}'+filtro,parametros).fetchall(),
            'productos': conexion.execute(f'SELECT COUNT(*) FROM {resultados}'+filtro_resultado,parametros).fetchone()[0],
            'archivos_error': conexion.execute(f"SELECT COUNT(*) FROM {archivos} WHERE UPPER(estado)='ERROR'"+filtro_archivo,parametros).fetchone()[0],
        }


def consultar_estado_cola():
    """Consulta el total por estado y una muestra de los errores recientes."""
    with closing(obtener_db_conexion_sql3()) as conexion:
        estados = conexion.execute('SELECT estado, COUNT(*) FROM DETAILS_SUPERMERCADOS GROUP BY estado').fetchall()
        errores = conexion.execute(
            "SELECT id, supermercado, producto, reintentos, error, fecha_fin "
            "FROM DETAILS_SUPERMERCADOS WHERE estado='ERROR' ORDER BY id DESC LIMIT 10").fetchall()
    return estados, errores


def supermercados_por_validar():
    """Obtiene las tiendas de tareas pendientes o fallidas del ámbito actual."""
    filtro, parametros = filtro_archivos()
    with closing(obtener_db_conexion_sql3()) as conexion:
        return conexion.execute("SELECT DISTINCT supermercado FROM DETAILS_SUPERMERCADOS WHERE estado IN ('PENDIENTE','ERROR')" + filtro, parametros).fetchall()


def estados_id_local(ruta, identificador, *, matriz=False):
    """Consulta la Queue sin inicializar SQLite ni modificar registros anteriores."""

    ruta = Path(ruta).resolve()
    if not ruta.is_file():
        raise RuntimeError("ID_EJECUCION REQUIERE UNA BASE OPERATIVA EXISTENTE")
    with closing(conectar_sqlite(ruta.as_uri() + '?mode=ro', uri=True)) as con:
        columnas = obtener_columnas(con, 'AUX_SUPERMERCADOS_INPUTS')
        if 'id_ejecucion' in columnas:
            estados = [fila[0] for fila in con.execute(
                ("SELECT DISTINCT CASE WHEN ? AND estado='FINALIZADO_CON_ERROR' THEN estado "
                 "WHEN reporte_pendiente=1 THEN 'CIERRE_PENDIENTE' ELSE estado END "
                 "FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=?")
                if 'reporte_pendiente' in columnas
                else "SELECT DISTINCT estado FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=?",
                (matriz, identificador) if 'reporte_pendiente' in columnas else (identificador,),
            )]
        else:
            estados = []
    if not estados:
        raise RuntimeError("ID_EJECUCION NO EXISTE EN AUX_SUPERMERCADOS_INPUTS")
    return ['CIERRE_PENDIENTE' if estado == 'PROCESADO' else estado for estado in estados]


def agregar_carpeta_reproceso(conexion, tabla):
    """Migración aditiva. Conserva el punto de reinicio de un intento interrumpido."""
    columnas = {fila[1] for fila in conexion.execute(f'PRAGMA table_info({tabla})')}
    if 'reproceso_carpeta' not in columnas:
        conexion.execute(f'ALTER TABLE {tabla} ADD COLUMN reproceso_carpeta TEXT')
    if 'id_automate' not in columnas:
        conexion.execute(f'ALTER TABLE {tabla} ADD COLUMN id_automate INTEGER')


def carpeta_reproceso_guardada(ruta, identificador, tablas=None):
    """Lee el ámbito del intento local sin crear ni migrar la base."""
    if not identificador or not Path(ruta).is_file():
        return None
    tablas = tablas or ('AUX_SUPERMERCADOS_INPUTS',)
    with closing(conectar_sqlite(Path(ruta).resolve().as_uri() + '?mode=ro', uri=True, timeout=30)) as con:
        for tabla in tablas:
            columnas = {fila[1] for fila in con.execute(f'PRAGMA table_info({tabla})')}
            if 'reproceso_carpeta' not in columnas:
                continue
            fila = con.execute(f'SELECT reproceso_carpeta FROM {tabla} WHERE id_ejecucion=?',
                               (identificador,)).fetchone()
            if fila and fila[0]:
                return fila[0]
    return None


def reiniciar_reproceso(identificador):
    """Crea un ID derivado, conservando todas las filas y resultados originales."""
    with closing(obtener_db_conexion_sql3()) as con, con:
        con.execute('BEGIN IMMEDIATE')
        return clonar_reproceso(con, 'AUX_SUPERMERCADOS_INPUTS', identificador)


def leer_cola_reproceso_web(ruta, identificador, tablas=None):
    """Obtiene la solicitud original sin alterar SQLite ni el checkpoint web."""
    tablas = tablas or ('AUX_SUPERMERCADOS_INPUTS',)
    with closing(conectar_sqlite(Path(ruta).resolve().as_uri() + '?mode=ro', uri=True, timeout=30)) as con:
        con.row_factory = fila_operativa_nombrada
        filas = []
        for tabla in tablas:
            if not obtener_columnas(con, tabla):
                continue
            for fila in con.execute(f'SELECT * FROM {tabla} WHERE id_ejecucion=?', (identificador,)):
                datos = dict(fila)
                datos['tabla'] = tabla
                datos['entrada'] = datos.get('ruta')
                filas.append(datos)
        return filas


def asociar_reanudacion_web(ruta, identificador, origen, reserva):
    """Vincula la nueva reserva sin reiniciar los Details de la Queue."""
    with closing(sqlite3.connect(ruta)) as con, con:
        con.execute('BEGIN IMMEDIATE')
        conflicto = con.execute('''
            SELECT 1 FROM AUX_SUPERMERCADOS_INPUTS
            WHERE id_ejecucion=? AND id_automate NOT IN (?, ?) LIMIT 1
        ''', (identificador, origen, reserva)).fetchone()
        if conflicto:
            raise RuntimeError('La Queue ya tiene otra reserva asociada')
        cursor = con.execute('''
            UPDATE AUX_SUPERMERCADOS_INPUTS SET id_automate=?
            WHERE id_ejecucion=? AND (id_automate IS NULL OR id_automate IN (?, ?))
        ''', (reserva, identificador, origen, reserva))
        if not cursor.rowcount:
            raise RuntimeError('La Queue ya tiene otra reserva asociada')


# ======================
# SEGUIMIENTO DE SOLICITUDES WEYLAND EN LA BASE CENTRAL
# ======================
def registrar_seguimiento_weyland(ruta_db, journal, estado, *, error=None):
    """Refleja el checkpoint del worker y sus entradas en una sola transacción."""
    from config.archivos import confinar, rutas_ejecucion

    trabajo = estado.get('trabajo') or {}
    esperados = trabajo.get('inputs')
    if esperados is None:
        esperados = [trabajo['input']] if trabajo.get('input') else []
    confirmados = estado.get('inputs_descargados')
    if confirmados is None:
        confirmados = ([{'ruta': estado['entrada'], 'archivo_id': None, **estado['snapshot_input']}]
                      if estado.get('entrada') and estado.get('snapshot_input') else [])
    por_archivo = {a.get('archivo_id'): a for a in confirmados}
    indices = estado.get('indices_input')
    solicitud = estado.get('ejecucion_id')
    ruta_negocio = None
    if type(solicitud) is int and solicitud > 0:
        manual = estado.get('reproceso_manual') or {}
        origen = manual.get('origen', solicitud)
        carpeta = confinar(journal.parent, f'ejecuciones/{origen}')
        ruta_negocio = rutas_ejecucion(carpeta).base_datos
        unidad = carpeta / 'datos/unidad_canonica.json'
        if unidad.is_file():
            import json
            ruta_negocio = Path(json.loads(unidad.read_text(encoding='utf-8'))['db'])
        if manual and not ruta_negocio.is_file():
            ruta_negocio = Path(ruta_db)

    entrega = estado.get('entrega') or {}
    resumen = (estado.get('resultado') or {}).get('resumen') or estado.get('resumen_error') or {}
    codigos = estado.get('codigos') or []
    datos = {
        'correlacion': estado['id_externo'], 'solicitud_id': solicitud,
        'id_ejecucion': estado.get('id_ejecucion_bot'), 'maquina_id': estado.get('maquina_id'),
        'proceso': trabajo.get('proceso_codigo') or (codigos[0] if len(codigos) == 1 else None),
        'fase': estado['fase'], 'etapa_local': estado.get('etapa_local'), 'avance_local': estado.get('avance_local'),
        'estado_publicado': estado.get('estado_bot_publicado'),
        'resultado_local': estado.get('resultado_local'),
        'cierre_pendiente': int(bool(estado.get('cierre_automate_pendiente'))),
        'reporte': entrega.get('ruta'), 'reporte_sha256': entrega.get('sha256'),
        'procesados': resumen.get('procesados'), 'correctos': resumen.get('correctos'),
        'errores': resumen.get('errores'), 'ruta_base_negocio': str(ruta_negocio) if ruta_negocio else None,
        'tipo_error': getattr(error, 'tipo', type(error).__name__) if error else None,
        'http_error': getattr(error, 'status_code', None),
    }

    ruta_db = Path(ruta_db)
    ruta_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(conectar_sqlite(ruta_db)) as con, con:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('BEGIN IMMEDIATE')
        con.execute("""
            CREATE TABLE IF NOT EXISTS WEYLAND_SOLICITUDES (
                correlacion TEXT PRIMARY KEY, solicitud_id INTEGER, id_ejecucion TEXT, maquina_id INTEGER,
                proceso TEXT, fase TEXT NOT NULL, etapa_local TEXT, avance_local INTEGER,
                estado_publicado TEXT, resultado_local TEXT, cierre_pendiente INTEGER NOT NULL,
                reporte TEXT, reporte_sha256 TEXT, procesados INTEGER, correctos INTEGER, errores INTEGER,
                ruta_base_negocio TEXT, tipo_error TEXT, http_error INTEGER,
                actualizado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS WEYLAND_INPUTS (
                correlacion TEXT NOT NULL REFERENCES WEYLAND_SOLICITUDES(correlacion),
                posicion INTEGER NOT NULL, archivo_id INTEGER, nombre TEXT, estado TEXT NOT NULL,
                ruta_local TEXT, bytes INTEGER, sha256 TEXT,
                PRIMARY KEY (correlacion, posicion)
            )
        """)
        con.execute('CREATE INDEX IF NOT EXISTS idx_weyland_solicitud ON WEYLAND_SOLICITUDES(solicitud_id)')
        columnas = ', '.join(datos)
        marcadores = ', '.join(':' + campo for campo in datos)
        actualizaciones = ', '.join(f'{c}=excluded.{c}' for c in datos
                                  if c not in ('correlacion', 'tipo_error', 'http_error'))
        con.execute(f"""
            INSERT INTO WEYLAND_SOLICITUDES ({columnas}) VALUES ({marcadores})
            ON CONFLICT(correlacion) DO UPDATE SET {actualizaciones},
                tipo_error=COALESCE(excluded.tipo_error, WEYLAND_SOLICITUDES.tipo_error),
                http_error=CASE WHEN excluded.tipo_error IS NOT NULL THEN excluded.http_error
                                ELSE WEYLAND_SOLICITUDES.http_error END,
                actualizado_en=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
        """, datos)
        for posicion, entrada in enumerate(esperados):
            archivo_id = entrada.get('archivo_id')
            copia = por_archivo.get(archivo_id, {})
            estado_input = ('DESCARGADO' if copia else
                            'OMITIDO' if indices is not None and posicion not in indices else 'PENDIENTE')
            con.execute("""
                INSERT INTO WEYLAND_INPUTS
                    (correlacion, posicion, archivo_id, nombre, estado, ruta_local, bytes, sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(correlacion, posicion) DO UPDATE SET archivo_id=excluded.archivo_id,
                    nombre=excluded.nombre, estado=excluded.estado, ruta_local=excluded.ruta_local,
                    bytes=excluded.bytes, sha256=excluded.sha256
            """, (datos['correlacion'], posicion + 1, archivo_id, entrada.get('nombre'), estado_input,
                  copia.get('ruta'), copia.get('size_bytes'), copia.get('sha256')))


def consultar_seguimiento_weyland(ruta_db, solicitud=None):
    """Consulta el registro central y, si existe, el avance de los Details aislados."""
    ruta_db = Path(ruta_db).resolve()
    if not ruta_db.is_file():
        return []
    with closing(conectar_sqlite(ruta_db.as_uri() + '?mode=ro', uri=True)) as con:
        con.row_factory = fila_operativa_nombrada
        if not obtener_columnas(con, 'WEYLAND_SOLICITUDES'):
            return []
        filas = con.execute("""
            SELECT * FROM WEYLAND_SOLICITUDES
            WHERE (? IS NULL OR solicitud_id=?) ORDER BY actualizado_en DESC LIMIT 30
        """, (solicitud, solicitud)).fetchall()
        resultados = []
        for fila in filas:
            registro = dict(fila)
            registro['inputs'] = [dict(a) for a in con.execute("""
                SELECT posicion, archivo_id, nombre, estado, ruta_local, bytes, sha256
                FROM WEYLAND_INPUTS WHERE correlacion=? ORDER BY posicion
            """, (fila['correlacion'],))]
            ruta = fila['ruta_base_negocio']
            if ruta and Path(ruta).is_file():
                try:
                    with closing(conectar_sqlite(Path(ruta).resolve().as_uri() + '?mode=ro', uri=True)) as negocio:
                        registro['details_por_estado'] = dict(negocio.execute("""
                            SELECT d.estado, COUNT(*) FROM DETAILS_SUPERMERCADOS d
                            JOIN AUX_SUPERMERCADOS_INPUTS q ON q.id=d.detail_id
                            WHERE q.id_automate=? GROUP BY d.estado
                        """, (fila['solicitud_id'],)))
                except sqlite3.Error:
                    registro['details_por_estado'] = None
            resultados.append(registro)
        return resultados


# ======================
# Reproceso con origen inmutable
# ======================

def clonar_reproceso(con, tabla, origen, identidad=None, reserva=None):
    """Crea otra ejecución; nunca borra ni reinicia los registros del origen."""
    from config import configuracion, monitor
    from datetime import datetime, timedelta
    import shutil
    tablas = {
        'QUEUE_RPA_ACME': ('DETAILS_RPA_ACME', 'AUX_RPA_ACME_WORK_ITEMS'),
        'QUEUE_RPA_ACME_MENSUAL': ('DETAILS_RPA_ACME_MENSUAL', None),
        'AUX_SUPERMERCADOS_INPUTS': ('DETAILS_SUPERMERCADOS', None),
    }
    if tabla == 'QUEUE_SUPERMERCADOS':
        tabla = 'AUX_SUPERMERCADOS_INPUTS'
    if tabla not in tablas:
        raise ValueError('Tabla de reproceso no permitida')
    con.row_factory = fila_operativa_nombrada
    filas = con.execute(f'SELECT * FROM {tabla} WHERE id_ejecucion=?', (origen,)).fetchall()
    if not filas or any(f['estado'] in ('PENDIENTE','EN_EJECUCION') for f in filas):
        raise RuntimeError('LA EJECUCIÓN ESTÁ ABIERTA O NO EXISTE; NO SE REPROCESA')
    modo, ids = monitor.leer_modo_reproceso(getattr(configuracion, 'MODO_REPROCESO_ACTUAL', 'TODO'))
    if modo.startswith('SOLO_CAMBIOS'):
        raise RuntimeError('ESTE PROCESO AÚN NO DECLARA COMPARACIÓN DE REGISTROS; USAR TODO O IDS DE DETAILS')
    detail, items = tablas[tabla]
    if tabla == 'AUX_SUPERMERCADOS_INPUTS':
        detalles = con.execute('SELECT * FROM DETAILS_SUPERMERCADOS WHERE detail_id IN (SELECT id FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=?)',(origen,)).fetchall()
    else:
        detalles = con.execute(f'SELECT * FROM {detail} WHERE id_ejecucion=?',(origen,)).fetchall()
    if not set(ids).issubset({f['id'] for f in detalles}):
        raise RuntimeError('MODO_REPROCESO: LOS DETAILS NO EXISTEN EN EL ORIGEN')
    nuevo = identidad
    if nuevo is None:
        for segundos in range(60):
            candidato = (datetime.now()+timedelta(seconds=segundos)).strftime('%Y%m%d_%H%M%S')
            if not con.execute(f'SELECT 1 FROM {tabla} WHERE id_ejecucion=?',(candidato,)).fetchone():
                nuevo = candidato
                break
    if not nuevo or nuevo == origen:
        raise RuntimeError('EL REPROCESO REQUIERE UN ID NUEVO')
    if con.execute(f'SELECT 1 FROM {tabla} WHERE id_ejecucion=?',(nuevo,)).fetchone():
        return nuevo
    for columna in ('id_origen','modo_reproceso'):
        if columna not in {f[1] for f in con.execute(f'PRAGMA table_info({tabla})')}:
            con.execute(f'ALTER TABLE {tabla} ADD COLUMN {columna} TEXT')
    fecha = datetime.now().astimezone().isoformat(timespec='seconds')
    padres = {}
    for fila in filas:
        datos = dict(fila)
        datos.update(id_ejecucion=nuevo,estado='PENDIENTE',id_origen=origen,modo_reproceso=modo)
        for nombre, valor in (('modulo_actual','PREPARACION'),('ultimo_modulo_completado',None),
            ('fecha_inicio',fecha),('fecha_creacion',fecha),('fecha_modificacion',fecha),
            ('fecha_fin',None),('ruta_reporte',None),('reporte_pendiente',1),
            ('reproceso_carpeta',None),('comentario',None),('error',None),
            ('leidos',0),('errores',0),('id_automate',reserva)):
            if nombre in datos: datos[nombre]=valor
        if 'id' in datos: datos.pop('id')
        ruta = datos.get('ruta') or datos.get('archivo')
        if ruta and Path(ruta).is_file():
            destino = Path(con.execute('PRAGMA database_list').fetchone()[2]).parent/'input'/nuevo/Path(ruta).name
            destino.parent.mkdir(parents=True,exist_ok=True)
            if not destino.exists(): shutil.copy2(ruta,destino)
            campo = 'ruta' if 'ruta' in datos else 'archivo'
            datos[campo]=ruta_persistida(destino)
        columnas=list(datos)
        cursor=con.execute(f"INSERT INTO {tabla} ({','.join(columnas)}) VALUES ({','.join('?' for _ in columnas)})",list(datos.values()))
        if 'id' in fila.keys(): padres[fila['id']]=cursor.lastrowid
    mapa = {}
    for fila in detalles:
        datos = dict(fila); previo=datos.pop('id')
        if 'id_ejecucion' in datos: datos['id_ejecucion']=nuevo
        if 'detail_id' in datos: datos['detail_id']=padres[datos['detail_id']]
        # TODO y selección son lecturas repetibles. Los IDs se validaron antes del INSERT.
        # La selección de archivos se aplica al negocio; no se replica ningún resultado.
        datos['estado']='YA_PROCESADO' if ids and not modo.startswith('TODO') and previo not in ids else 'PENDIENTE'
        omitido = datos['estado']=='YA_PROCESADO'
        for nombre in ('comentario','error','captura','fecha_fin','fecha_procesamiento'):
            if nombre in datos: datos[nombre]=None
        if omitido:
            if 'comentario' in datos: datos['comentario']='NO SELECCIONADO EN MODO_REPROCESO'
            if 'error' in datos: datos['error']='NO SELECCIONADO EN MODO_REPROCESO'
        for nombre in ('intentos','reintentos'):
            if nombre in datos: datos[nombre]=0
        if 'archivo' in datos and 'ruta' not in datos and tabla.endswith('MENSUAL'):
            datos['archivo']=None
        if 'ruta' in datos and Path(datos['ruta']).is_file():
            destino=Path(con.execute('PRAGMA database_list').fetchone()[2]).parent/'input'/nuevo/Path(datos['ruta']).name
            destino.parent.mkdir(parents=True,exist_ok=True)
            if not destino.exists(): shutil.copy2(datos['ruta'],destino)
            datos['ruta']=ruta_persistida(destino)
        columnas=list(datos)
        mapa[previo]=con.execute(f"INSERT INTO {detail} ({','.join(columnas)}) VALUES ({','.join('?' for _ in columnas)})",list(datos.values())).lastrowid
    if items:
        for fila in con.execute('SELECT * FROM AUX_RPA_ACME_WORK_ITEMS WHERE id_ejecucion=?',(origen,)).fetchall():
            datos=dict(fila);datos.pop('id')
            omitido = bool(ids) and not modo.startswith('TODO') and fila['archivo_id'] not in ids
            datos.update(id_ejecucion=nuevo,estado='YA_PROCESADO' if omitido else 'PENDIENTE')
            if 'archivo_id' in datos: datos['archivo_id']=mapa.get(datos['archivo_id'],datos['archivo_id'])
            for nombre in ('comentario','captura','fecha_fin'):
                if nombre in datos: datos[nombre]=None
            if omitido: datos['comentario']='NO SELECCIONADO EN MODO_REPROCESO'
            if 'intentos' in datos: datos['intentos']=0
            columnas=list(datos)
            con.execute(f"INSERT INTO AUX_RPA_ACME_WORK_ITEMS ({','.join(columnas)}) VALUES ({','.join('?' for _ in columnas)})",list(datos.values()))
    return nuevo


def migrar_details_v132(con):
    """Amplía CHECK de estados de forma transaccional; conserva IDs, índices y FKs."""
    import re
    for nombre, columnas in (
        ('QUEUE_RPA_ACME', ('id_origen','modo_reproceso','solicitud_json')),
        ('QUEUE_RPA_ACME_MENSUAL', ('id_origen','modo_reproceso','solicitud_json')),
        ('AUX_SUPERMERCADOS_INPUTS', ('id_origen','modo_reproceso','solicitud_json','comentario')),
        ('DETAILS_RPA_ACME', ('clave_negocio','hash_registro','tipo_registro','modulo_actual','ultimo_modulo_completado','fecha_procesamiento','fecha_modificacion')),
        ('DETAILS_RPA_ACME_MENSUAL', ('clave_negocio','hash_registro','tipo_registro','modulo_actual','ultimo_modulo_completado','fecha_procesamiento','fecha_modificacion')),
        ('DETAILS_SUPERMERCADOS', ('clave_negocio','hash_registro','tipo_registro','modulo_actual','ultimo_modulo_completado','fecha_procesamiento','fecha_modificacion','comentario')),
    ):
        existentes={f[1] for f in con.execute(f'PRAGMA table_info({nombre})')}
        if existentes:
            for columna in columnas:
                if columna not in existentes:
                    con.execute(f'ALTER TABLE {nombre} ADD COLUMN {columna} TEXT')
    con.commit()
    tablas = ('DETAILS_RPA_ACME','DETAILS_RPA_ACME_MENSUAL','AUX_RPA_ACME_WORK_ITEMS','DETAILS_SUPERMERCADOS')
    for tabla in tablas:
        fila=con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(tabla,)).fetchone()
        if fila is None or "'YA_PROCESADO'" in fila[0] or not re.search(r'CHECK\s*\(\s*estado\s+IN',fila[0],re.I):
            continue
        original=fila[0]
        nuevo,cambios=re.subn(r'(CHECK\s*\(\s*estado\s+IN\s*\()([^)]*)(\))',
            lambda m:m[1]+m[2]+",'YA_PROCESADO','EN_PROCESO','SIN_CONFIRMAR'"+m[3],original,flags=re.I)
        if cambios!=1: raise RuntimeError('CHECK de estados no reconocido; conservar la base y revisar')
        temporal='migracion_v132_'+tabla.lower()
        nuevo=nuevo.replace(tabla,temporal,1)
        indices=[f[0] for f in con.execute("SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL",(tabla,))]
        con.commit()
        con.execute('PRAGMA foreign_keys=OFF')
        try:
            con.execute('BEGIN IMMEDIATE')
            con.execute(nuevo)
            columnas=','.join(f[1] for f in con.execute(f'PRAGMA table_info({tabla})'))
            con.execute(f'INSERT INTO {temporal} ({columnas}) SELECT {columnas} FROM {tabla}')
            con.execute(f'DROP TABLE {tabla}')
            con.execute(f'ALTER TABLE {temporal} RENAME TO {tabla}')
            for indice in indices: con.execute(indice)
            if con.execute('PRAGMA foreign_key_check').fetchall():
                raise RuntimeError('La ampliación de estados no conserva las relaciones')
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.execute('PRAGMA foreign_keys=ON')


# ======================
# Persistencia de notificaciones
# ======================

def crear_cola_correo(carpeta, max_intentos=5, espera=60):
    """Prepara la base de notificaciones y valida los límites de recuperación por destinatario."""

    from config.correo import crear_error_entrega
    from config.archivos import bloqueo, es_error
    from contextlib import contextmanager
    from types import SimpleNamespace
    import hashlib
    import json
    import time
    from config import configuracion
    from config.configuracion import contexto
    cola = SimpleNamespace()

    @contextmanager
    def conexion():
        """Abre una conexión transaccional a la cola SMTP y la cierra siempre."""
        con = sqlite3.connect(cola.ruta, timeout=configuracion.CORREO_DB_TIMEOUT)
        con.row_factory = fila_operativa_nombrada
        con.execute('PRAGMA foreign_keys=ON')
        try:
            with con:
                yield con
        finally:
            con.close()

    def registrar(identificador, remitente, destinatarios, mime, datos_contexto):
        """Conserva un mensaje y sus destinatarios sin duplicar su identificador de envío."""
        if not 0 < len(mime) <= 30 * 1024 * 1024:
            raise ValueError('El correo vacio o mayor que 30 MiB no puede encolarse')
        with cola.conexion() as con:
            con.execute('INSERT OR IGNORE INTO mensajes VALUES (?,?,?,?,?,?)',
                (identificador, time.time(), remitente, json.dumps(datos_contexto), mime, hashlib.sha256(mime).hexdigest()))
            con.executemany("INSERT OR IGNORE INTO destinatarios(mensaje_id,correo,estado) VALUES (?,?,'PENDIENTE')",
                            [(identificador, correo) for correo in destinatarios])
        return identificador

    def entregado(identificador):
        """Indica si todos los destinatarios registrados ya fueron aceptados por SMTP."""
        with cola.conexion() as con:
            filas = con.execute('SELECT estado FROM destinatarios WHERE mensaje_id=?', (identificador,)).fetchall()
        return bool(filas) and all(f['estado'] == 'ENVIADO' for f in filas)

    def cierres_confirmados():
        """Devuelve los cierres de reporte con aceptación de todos los destinatarios."""

        with cola.conexion() as con:
            filas = con.execute("""
                SELECT m.contexto FROM mensajes m
                JOIN destinatarios d ON d.mensaje_id=m.id
                WHERE json_extract(m.contexto, '$.evento')='resultados'
                GROUP BY m.id HAVING COUNT(*)=COUNT(CASE WHEN d.estado='ENVIADO' THEN 1 END)
            """)
            return [json.loads(fila[0]) for fila in filas]

    def procesar(enviar, *, solo=None, ahora=None):
        """Procesa destinatarios pendientes bajo bloqueo y conserva rechazos e intentos inciertos."""
        ahora = time.time() if ahora is None else ahora
        with bloqueo(cola.carpeta / 'envio.lock'):
            with cola.conexion() as con:
                # No hay otro emisor activo bajo este lock. ENVIANDO es una caida previa.
                con.execute("UPDATE destinatarios SET estado='INCIERTO',codigo='INTERRUPCION' WHERE estado='ENVIANDO'")
                sql = "SELECT DISTINCT mensaje_id FROM destinatarios WHERE estado='PENDIENTE' AND proximo<=?"
                args = [ahora]
                if solo is not None:
                    sql += ' AND mensaje_id=?'
                    args.append(solo)
                ids = [f[0] for f in con.execute(sql + ' ORDER BY mensaje_id LIMIT 20', args)]
            for identificador in ids:
                with cola.conexion() as con:
                    mensaje = dict(con.execute('SELECT * FROM mensajes WHERE id=?', (identificador,)).fetchone())
                    filas = con.execute("SELECT correo,intentos FROM destinatarios WHERE mensaje_id=? AND estado='PENDIENTE' AND proximo<=?",
                                        (identificador, ahora)).fetchall()
                    destinatarios = [f['correo'] for f in filas]
                    con.executemany("UPDATE destinatarios SET estado='ENVIANDO',intentos=intentos+1 WHERE mensaje_id=? AND correo=?",
                                    [(identificador, correo) for correo in destinatarios])
                try:
                    if hashlib.sha256(mensaje['mime']).hexdigest() != mensaje['sha256']:
                        raise crear_error_entrega('CONTENIDO_ALTERADO', permanente=True)
                    with contexto(json.loads(mensaje['contexto'])):
                        rechazados = enviar(mensaje['remitente'], destinatarios, mensaje['mime'])
                    if not isinstance(rechazados, dict) or not set(rechazados) <= set(destinatarios):
                        raise crear_error_entrega('RESPUESTA_SMTP_INCOMPATIBLE', incierto=True)
                    estados = {}
                    for fila in filas:
                        correo = fila['correo']
                        if correo not in rechazados:
                            estados[correo] = ('ENVIADO', 0, 'ACEPTADO_SMTP')
                        else:
                            codigo = int(rechazados[correo][0])
                            agotado = codigo >= 500 or fila['intentos'] + 1 >= cola.max_intentos
                            estados[correo] = ('AGOTADO' if agotado else 'PENDIENTE',
                                ahora + min(86400, cola.espera * (2 ** fila['intentos'])), f'SMTP_{codigo}')
                except Exception as error:
                    if not es_error(error, 'ErrorEntrega'):
                        error = crear_error_entrega('RESULTADO_DESCONOCIDO', incierto=True)
                    estados = {}
                    for fila in filas:
                        agotado = error.permanente or fila['intentos'] + 1 >= cola.max_intentos
                        estado = 'INCIERTO' if error.incierto else ('AGOTADO' if agotado else 'PENDIENTE')
                        estados[fila['correo']] = (estado, ahora + min(86400, cola.espera * (2 ** fila['intentos'])), error.codigo)
                with cola.conexion() as con:
                    con.executemany('UPDATE destinatarios SET estado=?,proximo=?,codigo=? WHERE mensaje_id=? AND correo=?',
                        [(estado, proximo, codigo, identificador, correo)
                         for correo, (estado, proximo, codigo) in estados.items()])
        return cola.resumen(solo=solo)

    def resumen(*, solo=None):
        """Cuenta los destinatarios por estado, opcionalmente para un mensaje concreto."""
        with cola.conexion() as con:
            sql = 'SELECT estado,COUNT(*) AS cantidad FROM destinatarios'
            args = ()
            if solo is not None:
                sql += ' WHERE mensaje_id=?'
                args = (solo,)
            return {f['estado']: f['cantidad'] for f in con.execute(sql + ' GROUP BY estado', args)}

    def listar():
        """Devuelve los destinatarios registrados y sus datos operativos de recuperación."""
        with cola.conexion() as con:
            return [dict(f) for f in con.execute('''SELECT mensaje_id,correo,estado,intentos,proximo,codigo
                FROM destinatarios ORDER BY mensaje_id,correo''')]

    def reactivar(identificador):
        """Habilita de nuevo destinatarios agotados sin reenviar los ya entregados o inciertos."""
        with bloqueo(cola.carpeta / 'envio.lock'), cola.conexion() as con:
            con.execute("UPDATE destinatarios SET estado='PENDIENTE',intentos=0,proximo=0 WHERE mensaje_id=? AND estado='AGOTADO'", (identificador,))

    def resolver_incierto(identificador, entregado, destinatario=None):
        """Registra la resolución manual de una entrega incierta por mensaje o destinatario."""
        with bloqueo(cola.carpeta / 'envio.lock'), cola.conexion() as con:
            sql = "UPDATE destinatarios SET estado=?,intentos=0,proximo=0,codigo='RESUELTO_OPERADOR' WHERE mensaje_id=? AND estado='INCIERTO'"
            args = ['ENVIADO' if entregado else 'PENDIENTE', identificador]
            if destinatario is not None:
                sql += ' AND correo=?'
                args.append(destinatario.casefold())
            return con.execute(sql, args).rowcount

    cola.conexion = conexion
    cola.registrar = registrar
    cola.entregado = entregado
    cola.cierres_confirmados = cierres_confirmados
    cola.procesar = procesar
    cola.resumen = resumen
    cola.listar = listar
    cola.reactivar = reactivar
    cola.resolver_incierto = resolver_incierto

    cola.carpeta = Path(carpeta).resolve()
    cola.carpeta.mkdir(parents=True, exist_ok=True)
    cola.ruta = cola.carpeta / 'correos.db'
    cola.max_intentos, cola.espera = max_intentos, espera
    if not 1 <= max_intentos <= 20 or not 1 <= espera <= 86400:
        raise ValueError('Limites de reintento de correo invalidos')
    with cola.conexion() as con:
        con.executescript('''
            CREATE TABLE IF NOT EXISTS mensajes (
                id TEXT PRIMARY KEY, creado REAL NOT NULL, remitente TEXT NOT NULL,
                contexto TEXT NOT NULL, mime BLOB NOT NULL, sha256 TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS destinatarios (
                mensaje_id TEXT NOT NULL REFERENCES mensajes(id), correo TEXT NOT NULL,
                estado TEXT NOT NULL CHECK(estado IN ('PENDIENTE','ENVIANDO','ENVIADO','INCIERTO','AGOTADO')),
                intentos INTEGER NOT NULL DEFAULT 0, proximo REAL NOT NULL DEFAULT 0, codigo TEXT,
                PRIMARY KEY(mensaje_id, correo));
            CREATE INDEX IF NOT EXISTS idx_correo_pendiente ON destinatarios(estado, proximo);
        ''')
    return cola


def revisar_base_operativa(config):
    """Valida las tablas y relaciones necesarias de la base ya inicializada."""
    from config import base_datos as bd
    from config.configuracion import crear_error_arranque
    comprobar_integridad_sqlite(config.RUTA_DB_SQLITE)
    requeridas = {
        'AUX_SUPERMERCADOS_INPUTS': {'id', 'archivo', 'ruta', 'estado', 'error', 'fecha_creacion', 'fecha_fin'},
        'DETAILS_SUPERMERCADOS': {'id', 'detail_id', 'producto', 'supermercado', 'marca', 'precio_minimo',
                 'precio_maximo', 'estado', 'reintentos', 'error', 'fecha_creacion', 'fecha_fin'},
        'AUX_SUPERMERCADOS_RESULTADOS': {'id', 'cola_id', 'supermercado', 'producto', 'nombre', 'precio', 'url', 'fecha'},
    }
    with closing(bd.obtener_db_conexion_sql3()) as conexion:
        if conexion.execute('PRAGMA user_version').fetchone()[0] != bd.VERSION_ESQUEMA:
            raise crear_error_arranque('Version de esquema SQLite incompatible')
        for tabla, columnas in requeridas.items():
            presentes = {fila[1] for fila in conexion.execute('PRAGMA table_info(' + tabla + ')')}
            if not columnas <= presentes:
                raise crear_error_arranque(f'La tabla {tabla} no tiene todas sus columnas requeridas')
        indices = {fila[0] for fila in conexion.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        if not {'idx_cola_filtros', 'idx_details_estado', 'idx_cola_estado', 'idx_cola_detail',
                'idx_resultados_busqueda', 'idx_resultados_cola'} <= indices:
            raise crear_error_arranque('Faltan indices de la base operativa')
        # Comprobar bloqueo de escritura sin insertar, borrar ni cambiar tareas.
        conexion.execute('BEGIN IMMEDIATE')
        conexion.rollback()

# ======================
# Integridad y preflight de SQLite
# ======================

def comprobar_integridad_sqlite(ruta):
    """Consulta una SQLite existente sin crearla ni migrarla."""
    from config.archivos import crear_error_clasificado
    ruta=Path(ruta)
    if not ruta.is_file():
        return
    with closing(sqlite3.connect(ruta.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as con:
        if con.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
            raise crear_error_clasificado('SQLite no supera quick_check; revisar antes de ejecutar','ErrorArranque')
        if con.execute('PRAGMA foreign_key_check').fetchall():
            raise crear_error_clasificado('SQLite contiene referencias inválidas','ErrorArranque')


def consultar_ejecucion_abierta(ruta):
    """Lee una Queue abierta sin modificar la ejecución ni su checkpoint."""
    ruta=Path(ruta)
    if not ruta.is_file():
        return None
    with closing(sqlite3.connect(ruta.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as con:
        con.row_factory=fila_operativa_nombrada
        fila=con.execute("SELECT id_ejecucion,estado FROM QUEUE_RPA_REPORTES_MENSUALES WHERE estado IN ('PENDIENTE','EN_EJECUCION') LIMIT 1").fetchone()
        return dict(fila) if fila is not None else None


def validar_reproceso_sin_comparacion(ruta, identificador, modo, tabla):
    """Valida selección y origen antes de reservar: este negocio declara TODO o lista."""
    from config import monitor
    tablas={'QUEUE_RPA_ACME':'DETAILS_RPA_ACME','QUEUE_RPA_ACME_MENSUAL':'DETAILS_RPA_ACME_MENSUAL','AUX_SUPERMERCADOS_INPUTS':'DETAILS_SUPERMERCADOS'}
    if tabla == 'QUEUE_SUPERMERCADOS':
        tabla = 'AUX_SUPERMERCADOS_INPUTS'
    if tabla not in tablas:
        raise ValueError('Tabla de reproceso no permitida')
    normalizado,ids=monitor.leer_modo_reproceso(modo)
    if normalizado.startswith('SOLO_CAMBIOS'):
        raise monitor.error_reproceso('SIN CLAVE DE COMPARACIÓN DECLARADA: USAR MODO_REPROCESO=TODO O IDS DE DETAILS')
    with closing(conectar_sqlite(Path(ruta).resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as con:
        estados=[f[0] for f in con.execute(f'SELECT estado FROM {tabla} WHERE id_ejecucion=?',(identificador,))]
        if not estados or any(e in ('PENDIENTE','EN_EJECUCION') for e in estados):
            raise monitor.error_reproceso('EL ORIGEN NO EXISTE O ESTÁ ABIERTO')
        if tabla=='AUX_SUPERMERCADOS_INPUTS':
            disponibles={f[0] for f in con.execute('SELECT id FROM DETAILS_SUPERMERCADOS WHERE detail_id IN (SELECT id FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion=?)',(identificador,))}
        else:
            disponibles={f[0] for f in con.execute(f'SELECT id FROM {tablas[tabla]} WHERE id_ejecucion=?',(identificador,))}
        if not set(ids).issubset(disponibles):
            raise monitor.error_reproceso('MODO_REPROCESO: LOS DETAILS NO EXISTEN EN EL ORIGEN')
    return normalizado

def adoptar_queue_por_ejecucion(con):
    """Separa metadatos de inputs; conserva sus IDs para los FKs de Details."""
    columnas = {f[1] for f in con.execute('PRAGMA table_info(QUEUE_SUPERMERCADOS)')}
    if 'archivo' not in columnas:
        return
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='AUX_SUPERMERCADOS_INPUTS'").fetchone():
        raise RuntimeError('ESQUEMA SUPERMERCADOS AMBIGUO; NO SE MODIFICA')
    con.commit()
    try:
        con.execute('BEGIN IMMEDIATE')
        con.execute('ALTER TABLE QUEUE_SUPERMERCADOS RENAME TO AUX_SUPERMERCADOS_INPUTS')
        if con.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('LA ADOPCION DE QUEUE NO CONSERVA LAS RELACIONES')
        con.commit()
    except Exception:
        con.rollback()
        raise


def completar_queue_canonica(con):
    """Una Queue por ID; los inputs conservan el tercer nivel y sincronizan su cierre."""
    con.commit()
    con.execute('BEGIN IMMEDIATE')
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS QUEUE_SUPERMERCADOS (
            id_ejecucion TEXT PRIMARY KEY,
            estado TEXT NOT NULL CHECK(estado IN ('PENDIENTE','EN_EJECUCION','FINALIZADO','FINALIZADO_CON_ERROR','ERROR')),
            modulo_actual TEXT, ultimo_modulo_completado TEXT, ruta_reporte TEXT, comentario TEXT,
            id_origen TEXT, modo_reproceso TEXT, solicitud_json TEXT,
            fecha_creacion TEXT, fecha_inicio TEXT, fecha_fin TEXT, fecha_modificacion TEXT
        )""")
        columnas = {f[1] for f in con.execute('PRAGMA table_info(DETAILS_SUPERMERCADOS)')}
        if 'id_ejecucion' not in columnas:
            con.execute('ALTER TABLE DETAILS_SUPERMERCADOS ADD COLUMN id_ejecucion TEXT REFERENCES QUEUE_SUPERMERCADOS(id_ejecucion)')
        # Legacy rows without an ID are explicitly named, never dropped or silently merged.
        con.execute("UPDATE AUX_SUPERMERCADOS_INPUTS SET id_ejecucion='LEGACY_' || id WHERE id_ejecucion IS NULL")
        proyeccion = """
            INSERT INTO QUEUE_SUPERMERCADOS
                (id_ejecucion,estado,modulo_actual,ultimo_modulo_completado,ruta_reporte,comentario,
                 id_origen,modo_reproceso,solicitud_json,fecha_creacion,fecha_inicio,fecha_fin,fecha_modificacion)
            SELECT id_ejecucion,
                CASE WHEN SUM(estado='ERROR')>0 THEN 'ERROR'
                     WHEN SUM(estado='EN_EJECUCION')>0 THEN 'EN_EJECUCION'
                     WHEN SUM(estado='PENDIENTE')>0 THEN 'PENDIENTE'
                     WHEN SUM(estado='FINALIZADO_CON_ERROR')>0 THEN 'FINALIZADO_CON_ERROR'
                     ELSE 'FINALIZADO' END,
                MAX(modulo_actual), MAX(ultimo_modulo_completado), MAX(ruta_reporte),
                MAX(COALESCE(comentario,error)), MAX(id_origen), MAX(modo_reproceso),
                MAX(solicitud_json), MIN(fecha_creacion),MIN(fecha_creacion),MAX(fecha_fin),
                datetime('now','localtime')
            FROM AUX_SUPERMERCADOS_INPUTS WHERE id_ejecucion IS NOT NULL {filtro}
            GROUP BY id_ejecucion
            ON CONFLICT(id_ejecucion) DO UPDATE SET
                estado=excluded.estado,modulo_actual=excluded.modulo_actual,
                ultimo_modulo_completado=excluded.ultimo_modulo_completado,
                ruta_reporte=excluded.ruta_reporte,comentario=excluded.comentario,
                id_origen=excluded.id_origen,modo_reproceso=excluded.modo_reproceso,
                fecha_fin=excluded.fecha_fin,fecha_modificacion=excluded.fecha_modificacion
            WHERE QUEUE_SUPERMERCADOS.estado IS NOT excluded.estado
               OR QUEUE_SUPERMERCADOS.modulo_actual IS NOT excluded.modulo_actual
               OR QUEUE_SUPERMERCADOS.ultimo_modulo_completado IS NOT excluded.ultimo_modulo_completado
               OR QUEUE_SUPERMERCADOS.ruta_reporte IS NOT excluded.ruta_reporte
               OR QUEUE_SUPERMERCADOS.comentario IS NOT excluded.comentario
               OR QUEUE_SUPERMERCADOS.id_origen IS NOT excluded.id_origen
               OR QUEUE_SUPERMERCADOS.modo_reproceso IS NOT excluded.modo_reproceso
               OR QUEUE_SUPERMERCADOS.fecha_fin IS NOT excluded.fecha_fin;
        """
        con.execute(proyeccion.format(filtro=''))
        con.execute("""UPDATE DETAILS_SUPERMERCADOS SET id_ejecucion=(
            SELECT id_ejecucion FROM AUX_SUPERMERCADOS_INPUTS WHERE id=detail_id)
            WHERE id_ejecucion IS NULL""")
        for evento in ('INSERT','UPDATE'):
            nombre='sync_queue_super_'+evento.lower()
            con.execute('DROP TRIGGER IF EXISTS '+nombre)
            con.execute('CREATE TRIGGER '+nombre+' AFTER '+evento+' ON AUX_SUPERMERCADOS_INPUTS BEGIN '+
                        proyeccion.format(filtro='AND id_ejecucion=NEW.id_ejecucion')+' END')
        con.execute("""CREATE TRIGGER IF NOT EXISTS completar_fk_detail_super AFTER INSERT ON DETAILS_SUPERMERCADOS
            WHEN NEW.id_ejecucion IS NULL BEGIN
            UPDATE DETAILS_SUPERMERCADOS SET id_ejecucion=(SELECT id_ejecucion FROM AUX_SUPERMERCADOS_INPUTS WHERE id=NEW.detail_id)
            WHERE id=NEW.id; END""")
        con.execute('CREATE INDEX IF NOT EXISTS idx_details_ejecucion ON DETAILS_SUPERMERCADOS(id_ejecucion)')
        con.execute('CREATE INDEX IF NOT EXISTS idx_details_clave ON DETAILS_SUPERMERCADOS(clave_negocio)')
        if con.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('ESQUEMA CANONICO NO CONSERVA LAS RELACIONES')
        con.commit()
    except Exception:
        con.rollback()
        raise


def completar_columnas_canonicas(con):
    """Agrega metadatos, preservando registros y los CHECK ya migrados."""
    tablas = [f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'QUEUE_%' OR name LIKE 'DETAILS_%')")]
    for tabla in tablas:
        existentes = {f[1] for f in con.execute('PRAGMA table_info('+tabla+')')}
        comunes = ('modulo_actual','ultimo_modulo_completado','comentario','fecha_creacion','fecha_modificacion')
        extras = ('ruta_reporte','id_origen','modo_reproceso','solicitud_json','fecha_inicio','fecha_fin') if tabla.startswith('QUEUE_') else ('clave_negocio','hash_registro','tipo_registro','fecha_procesamiento')
        for nombre in comunes + extras:
            if nombre not in existentes:
                con.execute('ALTER TABLE '+tabla+' ADD COLUMN '+nombre+' TEXT')
        if tabla.startswith('DETAILS_'):
            con.execute('CREATE INDEX IF NOT EXISTS idx_'+tabla.lower()+'_clave ON '+tabla+'(clave_negocio)')
        con.execute('UPDATE '+tabla+" SET fecha_creacion=COALESCE(fecha_creacion,datetime('now','localtime')),fecha_modificacion=COALESCE(fecha_modificacion,fecha_creacion,datetime('now','localtime')) WHERE fecha_creacion IS NULL OR fecha_modificacion IS NULL")
        nombre=tabla.lower()
        con.execute('CREATE TRIGGER IF NOT EXISTS meta_insert_'+nombre+' AFTER INSERT ON '+tabla+
            " BEGIN UPDATE "+tabla+" SET fecha_creacion=COALESCE(fecha_creacion,datetime('now','localtime')),fecha_modificacion=COALESCE(fecha_modificacion,datetime('now','localtime')) WHERE rowid=NEW.rowid; END")
        con.execute('CREATE TRIGGER IF NOT EXISTS meta_update_'+nombre+' AFTER UPDATE OF estado,modulo_actual,comentario ON '+tabla+
            " BEGIN UPDATE "+tabla+" SET fecha_modificacion=strftime('%Y-%m-%d %H:%M:%f','now','localtime') WHERE rowid=NEW.rowid; END")
        if tabla.startswith('DETAILS_'):
            con.execute('CREATE TRIGGER IF NOT EXISTS meta_procesado_'+nombre+' AFTER UPDATE OF estado ON '+tabla+
                " WHEN NEW.estado IN ('LEIDO','DESCARGADO','SIN_REPORTE','YA_PROCESADO','ERROR','SIN_CONFIRMAR') BEGIN UPDATE "+tabla+
                " SET fecha_procesamiento=COALESCE(fecha_procesamiento,strftime('%Y-%m-%d %H:%M:%f','now','localtime')) WHERE rowid=NEW.rowid; END")



def registrar_queue_web(ruta, estado):
    """Persiste ID y solicitud confirmados antes de publicar ID, etapa o estado."""
    import json
    identificador = estado.get('id_ejecucion_bot')
    trabajo = estado.get('trabajo')
    if not identificador or not isinstance(trabajo,dict) or not estado.get('ejecucion_id'):
        return
    ruta = Path(ruta)
    with ambito_base_datos(ruta):
        pass
    with closing(sqlite3.connect(ruta,timeout=30)) as con, con:
        con.row_factory = fila_operativa_nombrada
        con.execute('PRAGMA foreign_keys=ON')
        fila = con.execute("SELECT solicitud_json FROM QUEUE_SUPERMERCADOS WHERE id_ejecucion=?",(identificador,)).fetchone()
        solicitud = json.dumps({'parametros':trabajo.get('parametros') or {},
            'inputs':trabajo.get('inputs') or ([trabajo['input']] if trabajo.get('input') else []),
            'proceso_codigo':trabajo.get('proceso_codigo')},ensure_ascii=False,sort_keys=True)
        if fila is None:
            con.execute("INSERT INTO QUEUE_SUPERMERCADOS (id_ejecucion,estado,modulo_actual,fecha_inicio,fecha_creacion,fecha_modificacion,solicitud_json ) VALUES (?,'PENDIENTE','PREPARACION',datetime('now','localtime'),datetime('now','localtime'),datetime('now','localtime'),? )",(identificador,solicitud))
        elif not fila['solicitud_json']:
            con.execute("UPDATE QUEUE_SUPERMERCADOS SET solicitud_json=? WHERE id_ejecucion=?",(solicitud,identificador))

def cerrar_queue_web(ruta, estado):
    """Cierra una preparacion sin negocio o registra un fallo confirmado de entrega."""
    fase = estado.get('fase')
    if fase not in ('COMPLETADA','ERROR','CANCELADO','INTERRUMPIDO'):
        return
    with closing(sqlite3.connect(ruta,timeout=30)) as con, con:
        tablas={f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        tabla=estado.get('tabla_queue_web') or 'QUEUE_SUPERMERCADOS'
        if tabla not in ('QUEUE_SUPERMERCADOS',) or tabla not in tablas:
            return
        nuevo='FINALIZADO' if fase=='COMPLETADA' else 'ERROR'
        if nuevo=='FINALIZADO':
            con.execute("UPDATE "+tabla+" SET estado=?,fecha_fin=datetime('now','localtime'),fecha_modificacion=datetime('now','localtime') WHERE id_ejecucion=? AND estado='PENDIENTE' AND modulo_actual='PREPARACION'",
                (nuevo,estado.get('id_ejecucion_bot')))
        else:
            con.execute("UPDATE "+tabla+" SET estado=?,fecha_fin=datetime('now','localtime'),fecha_modificacion=datetime('now','localtime') WHERE id_ejecucion=? AND estado IN ('PENDIENTE','EN_EJECUCION')",
                (nuevo,estado.get('id_ejecucion_bot')))


RUTA_ESQUEMA = Path(__file__).resolve().parents[1]


def ruta_persistida(valor):
    """Dentro del proyecto guarda una ruta relativa; fuera, conserva la absoluta."""
    ruta=Path(valor).resolve()
    return ruta.relative_to(RUTA_ESQUEMA).as_posix() if ruta.is_relative_to(RUTA_ESQUEMA) else str(ruta)


def fila_operativa(cursor, valores):
    """Expone las rutas persistidas resueltas sin depender del directorio de trabajo."""
    datos=list(valores)
    for i,columna in enumerate(cursor.description):
        if columna[0] in ('ruta','ruta_reporte','captura','archivo') and isinstance(datos[i],str):
            valor=datos[i]
            if valor and not Path(valor).is_absolute() and ('/' in valor or '\\' in valor):
                datos[i]=str(RUTA_ESQUEMA/valor)
    return tuple(datos)


def fila_operativa_nombrada(cursor, valores):
    """Variante con acceso por nombre para las consultas estructuradas."""
    return sqlite3.Row(cursor,fila_operativa(cursor,valores))
