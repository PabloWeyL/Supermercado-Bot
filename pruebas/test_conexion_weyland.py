"""Conexion real HTTP sobre loopback; .bat aislado y cero solicitudes reales."""
import io
import ipaddress
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from socket import gethostname
from unittest.mock import patch
from zipfile import ZipFile
RAIZ=Path(__file__).resolve().parents[1]
CONECTAR=socket.socket.connect
def solo_loopback(sock,direccion):
    host=direccion[0]
    if host!='localhost' and not ipaddress.ip_address(host).is_loopback:
        raise AssertionError('Red externa bloqueada')
    return CONECTAR(sock,direccion)
class BackendSimulado(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self):
        super().__init__(('127.0.0.1',0),Handler)
        self.eventos=[]
        self.logins=[]
        self.siguiente=[]
        self.etapas=[]
        self.reportes=[]
        self.renovaciones=0
        self.refresco_401=False
        self.rechazo_401=False
        self.login_404=False
        self.identificador='20261203_090000'
        self.correlacion=None
        self.db=None
        self.inputs={11:b'importe\n100\n200\n',12:b'importe\n300\n'}
        self.extension_input='.csv'
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def responder(self,codigo=200,datos=None,contenido=None,tipo='application/json'):
        cuerpo=contenido if contenido is not None else json.dumps(datos or {}).encode()
        self.send_response(codigo)
        self.send_header('Content-Type',tipo)
        self.send_header('Content-Length',str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_POST(self):
        servidor=self.server
        ruta=self.path.split('?')[0]
        cuerpo=self.rfile.read(int(self.headers.get('Content-Length','0')))
        servidor.eventos.append(('POST',ruta))
        datos=json.loads(cuerpo) if 'application/json' in self.headers.get('Content-Type','') else {}
        if ruta=='/api/bot/sesion':
            servidor.logins.append(datos)
            if servidor.login_404:
                return self.responder(404,{'error':{'codigo':'NO_ENCONTRADO','mensaje':'M\u00e1quina virtual no encontrada con esa IP y hostname'}})
            return self.responder(datos={'access_token':'access-1','refresh_token':'refresh-1',
                'token_type':'bearer','expires_in':3600,'sesion_id':1,
                'maquina':{'id':7,'direccion_ip':'8.8.8.8','hostname':gethostname()}})
        if ruta=='/api/bot/sesion/renovar':
            servidor.renovaciones+=1
            n=servidor.renovaciones+1
            return self.responder(datos={'access_token':'access-'+str(n),'refresh_token':'refresh-'+str(n),
                'token_type':'bearer','expires_in':3600,'sesion_id':1,
                'maquina':{'id':7,'direccion_ip':'8.8.8.8','hostname':gethostname()}})
        if ruta=='/api/bot/sesion/cerrar':
            return self.responder(204,contenido=b'')
        if ruta=='/api/bot/ejecuciones/siguiente':
            servidor.siguiente.append(datos)
            servidor.correlacion=datos['id_externo']
            salida={'ejecucion_id':42,'id_externo':datos['id_externo'],
                'maquina':{'id':7,'direccion_ip':'8.8.8.8'},
                'proceso':{'codigo':'PRUEBA_KIT'},
                'parametros':{'escenario_prueba':'exito'},
                'configuracion':{'notificar_correo':False},
                'inputs':[{'archivo_id':i,'nombre':str(i)+servidor.extension_input,
                    'descarga':'/api/bot/ejecuciones/42/input?archivo_id='+str(i)} for i in servidor.inputs]}
            salida['id_ejecucion_bot']=servidor.identificador
            return self.responder(datos=salida)
        if ruta.endswith('/etapa'):
            if servidor.refresco_401 and not servidor.rechazo_401:
                servidor.rechazo_401=True
                return self.responder(401,{'error':'Token rechazado antes de aplicar la etapa'})
            servidor.etapas.append(datos)
            return self.responder(datos={'ejecucion_id':42,**datos})
        if ruta.endswith('/estado'):
            sistema={'PENDIENTE':'EN_PROCESO','EN_EJECUCION':'EN_PROCESO','EN_REPROCESO':'EN_PROCESO','CANCELADO':'CANCELADA','INTERRUMPIDO':'ERROR'}[datos['estado']]
            return self.responder(datos={'ejecucion_id':42,'estado':sistema,'estado_bot':datos['estado']})
        if ruta.endswith('/error'):
            return self.responder(datos={'ejecucion_id':42,'estado':'ERROR','estado_bot':'ERROR'})
        if ruta.endswith('/reporte'):
            mensaje=BytesParser(policy=policy.default).parsebytes(
                ('Content-Type: '+self.headers['Content-Type']+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+cuerpo)
            partes=list(mensaje.iter_parts())
            archivo=next(p for p in partes if p.get_param('name',header='content-disposition')=='archivo')
            servidor.reportes.append(archivo.get_payload(decode=True))
            return self.responder(datos={'ejecucion_id':42,'estado':'COMPLETADA','estado_bot':'FINALIZADO'})
        self.responder(404,{'error':'Ruta POST no simulada'})

    def do_GET(self):
        servidor=self.server
        ruta=self.path.split('?')[0]
        servidor.eventos.append(('GET',self.path))
        if ruta=='/api/bot/ejecuciones/siguiente':
            return self.responder(405,{'error':{'codigo':'METODO_NO_PERMITIDO','mensaje':'Usar POST para reservar'}})
        if ruta=='/api/bot/ejecuciones/42/input':
            archivo_id=int(self.path.split('archivo_id=')[-1]) if 'archivo_id=' in self.path else 11
            return self.responder(contenido=servidor.inputs[archivo_id],tipo='text/csv')
        self.responder(404,{'error':'Ruta GET no simulada'})



class PruebasConexionWeyland(unittest.TestCase):
    def setUp(self):
        self.red=patch('socket.socket.connect',solo_loopback)
        self.red.start()
        self.addCleanup(self.red.stop)
        self.servidor=BackendSimulado()
        self.servidor.inputs={11:b'importe\n100\n200\n'}
        self.hilo=threading.Thread(target=self.servidor.serve_forever,daemon=True)
        self.hilo.start()
        self.addCleanup(self.cerrar_servidor)
        self.temporal=tempfile.TemporaryDirectory(prefix='super-conexion-')
        self.addCleanup(self.temporal.cleanup)
        self.copia=Path(self.temporal.name)
        for archivo in ('main.py','ejecutar.bat','.env.example','requirements.txt'):
            shutil.copy2(RAIZ/archivo,self.copia/archivo)
        for carpeta in ('config','integraciones','recursos'):
            shutil.copytree(RAIZ/carpeta,self.copia/carpeta,ignore=shutil.ignore_patterns('__pycache__','*.db','.env'))
        self.servidor.db=self.copia/'prueba.db'

    def cerrar_servidor(self):
        self.servidor.shutdown()
        self.servidor.server_close()
        self.hilo.join(timeout=5)

    def ejecutar_bat(self,extra=None,*,simular_supermercado=False,perfil_en_archivo=False):
        from dotenv import dotenv_values
        python=self.copia/'.venv/Scripts/python.exe'
        python.parent.mkdir(parents=True)
        shutil.copy2(sys.executable,python)
        shutil.copy2(Path(sys.prefix)/'pyvenv.cfg',self.copia/'.venv/pyvenv.cfg')
        simulacion_local=(
            "from integraciones import supermercados\n"
            "configuracion.validar_dependencias=lambda raiz:None\n"
            "supermercados.abrir_navegador=lambda:None\n"
            "def buscar(datos,termino,**opciones):\n"
            " return [{'nombre':termino+' de prueba','precio':1250,'url':'https://example.invalid/producto'}]\n"
            "supermercados.buscar_producto=buscar\n"
        ) if simular_supermercado else ''
        (self.copia/'sitecustomize.py').write_text(
            "import socket,ipaddress\n"
            "original=socket.socket.connect\n"
            "def conectar(sock,direccion):\n"
            " if direccion[0]!='localhost' and not ipaddress.ip_address(direccion[0]).is_loopback: raise AssertionError('Red externa bloqueada')\n"
            " return original(sock,direccion)\n"
            "socket.socket.connect=conectar\n"
            "from config import configuracion,automate\n"
            "configuracion.consultar_ipv4_publica=lambda:'8.8.8.8'\n"
            "automate.consultar_ipv4_publica=lambda:'8.8.8.8'\n"+simulacion_local,encoding='utf-8')
        permitidas={'PATH','SYSTEMROOT','WINDIR','SYSTEMDRIVE','COMSPEC','TEMP','TMP','USERPROFILE',
            'APPDATA','LOCALAPPDATA','PROGRAMDATA','USERNAME','PATHEXT','NUMBER_OF_PROCESSORS','COMPUTERNAME'}
        env={k:v for k,v in os.environ.items() if k.upper() in permitidas}
        env.update({k:v for k,v in dotenv_values(self.copia/'.env.example').items() if v is not None})
        env.update(ENTORNO='DEV',MOTOR_BD='sqlite',AUTOMATE='SI',
            AUTOMATE_URL='http://127.0.0.1:'+str(self.servidor.server_port)+'/api',
            SECRET_AUTOMATE_API_KEY='valor:'+'wak_'+'0'*12+'_'+'x'*43,
            AUTOMATE_TIMEOUT_SEGUNDOS='2',AUTOMATE_VERSION_BOT='1.3.2',
            AUTOMATE_CIERRE='reporte',AUTOMATE_EXTENSIONES_INPUT='.csv,.xlsx',
            BACKEND_PROCESO_CODIGO='PRUEBA_KIT',BACKEND_PERMITIR_HTTP_LOCAL='true',
            BACKEND_REFRESH_ACTIVO='true',BACKEND_REFRESH_MARGEN_SEGUNDOS='60',
            DB_SQLITE='prueba.db',ID_EJECUCION='',WEYLAND_PRUEBAS='true',
            MODULO_AUTOMATIZACION_SUPERMERCADOS='true',MODULO_CORREO='false',MODULO_CORREO_INICIAL='false',
            PYTHONPATH=os.pathsep.join((str(self.copia),str(Path(sys.prefix)/'Lib/site-packages'))),
            PYTHONUTF8='1',PYTHON_DOTENV_DISABLED='1',PYTHONNOUSERSITE='1')
        # These obsolete fields are deliberately absent in the canonical profile.
        for nombre in ('BACKEND_CONTRATO','BACKEND_AUTH_MODE','BACKEND_BOT_AUTH_MODE','BACKEND_MAQUINA_ID'):
            env.pop(nombre,None)
        for nombre,valor in (extra or {}).items():
            if valor is None:
                env.pop(nombre,None)
            else:
                env[nombre]=valor
        contenido_env=None
        if perfil_en_archivo:
            contenido_env='\n'.join(
                nombre+'='+json.dumps(valor,ensure_ascii=True)
                for nombre,valor in env.items()
                if nombre.upper() not in permitidas and not nombre.startswith('PYTHON')
            )+'\n'
            (self.copia/'.env').write_text(contenido_env,encoding='utf-8')
            env={nombre:valor for nombre,valor in env.items()
                 if nombre.upper() in permitidas or nombre in ('PYTHONPATH','PYTHONUTF8','PYTHONNOUSERSITE')}
        salida=subprocess.run([env['COMSPEC'],'/d','/c','call',str(self.copia/'ejecutar.bat')],
            cwd=self.copia,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
            input='\n',encoding='utf-8',errors='replace',timeout=45)
        if perfil_en_archivo:
            self.assertEqual((self.copia/'.env').read_text(encoding='utf-8'),contenido_env)
        else:
            self.assertFalse((self.copia/'.env').exists())
        return salida

    def test_bat_canonico_autentica_ipv4_hostname_y_entrega_una_sola_vez(self):
        self.servidor.refresco_401=True
        salida=self.ejecutar_bat()
        if salida.returncode:
            fallos=[]
            for p in self.copia.rglob('FALLO_*.md'):
                fallos.append(p.read_text(encoding='utf-8'))
            self.fail(salida.stdout[-3000:]+'\n'+'\n'.join(fallos)[-5000:])
        self.assertEqual(len(self.servidor.logins),1)
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)
        self.assertEqual(self.servidor.renovaciones,1)
        login=self.servidor.logins[0]
        self.assertEqual(login['direccion_ip'],'8.8.8.8')
        self.assertEqual(login['nombre_equipo'],gethostname())
        self.assertIn('api_key',login)
        self.assertEqual(login['version_bot'],'1.3.2')
        self.assertNotIn('username',login)
        self.assertNotIn('maquina_id',login)
        self.assertEqual(self.servidor.siguiente[0]['proceso_codigo'],'PRUEBA_KIT')
        self.assertEqual(self.servidor.eventos.count(('POST','/api/bot/ejecuciones/42/id-ejecucion')),0)
        with ZipFile(io.BytesIO(self.servidor.reportes[0])) as paquete:
            self.assertEqual(len(paquete.namelist()),1)
            self.assertEqual(paquete.read(paquete.namelist()[0]).decode().splitlines(),['filas,total','2,300'])
        journal=next((self.copia/'temporales/weyland').rglob('coordinador.json'))
        estado=json.loads(journal.read_text(encoding='utf-8'))
        self.assertEqual((estado['fase'],estado['ejecucion_id'],estado['id_ejecucion_bot']),
                         ('COMPLETADA',42,'20261203_090000'))
        etapas=[p['paso'] for p in self.servidor.etapas]
        self.assertEqual(etapas.count(100),1)
        reporte=self.servidor.eventos.index(('POST','/api/bot/ejecuciones/42/reporte'))
        ultima_etapa=max(i for i,e in enumerate(self.servidor.eventos) if e==('POST','/api/bot/ejecuciones/42/etapa'))
        self.assertLess(ultima_etapa,reporte)
        with closing(sqlite3.connect(self.servidor.db)) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM QUEUE_SUPERMERCADOS').fetchone()[0],1)
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_perfil_antiguo_explicito_incompatible_se_rechaza_sin_login(self):
        salida=self.ejecutar_bat({'BACKEND_CONTRATO':'por_id'})
        self.assertNotEqual(salida.returncode,0)
        self.assertEqual(self.servidor.logins,[])
        self.assertEqual(self.servidor.siguiente,[])

    def test_maquina_no_encontrada_no_reserva_ni_toca_input_local(self):
        self.servidor.login_404=True
        entrada=self.copia/'input/NO_AUTOMATE/no_tocar.xlsx'
        entrada.parent.mkdir(parents=True)
        entrada.write_bytes(b'fixture')
        salida=self.ejecutar_bat()
        self.assertNotEqual(salida.returncode,0)
        self.assertEqual(self.servidor.siguiente,[])
        self.assertEqual(self.servidor.reportes,[])
        self.assertTrue(entrada.is_file())



    def comprobar_excel_local(self,ajustes=None,*,perfil_en_archivo=False):
        from openpyxl import Workbook,load_workbook
        entrada=self.copia/'input/NO_AUTOMATE/prueba_local.xlsx'
        entrada.parent.mkdir(parents=True)
        libro=Workbook()
        libro.active.append(['producto','supermercado'])
        libro.active.append(['leche','lider'])
        libro.active.append(['arroz','lider'])
        libro.save(entrada)
        libro.close()
        salida=self.ejecutar_bat({
            'AUTOMATE':'NO','WEYLAND_PRUEBAS':'false',
            'EXCEL_SALIDA':'reportes/resultado_local.xlsx',
            'WEYLAND_MONITOR_SIMULADO_ARCHIVO':'',**(ajustes or {})
        },simular_supermercado=True,perfil_en_archivo=perfil_en_archivo)
        self.assertEqual(salida.returncode,0,salida.stdout[-8000:])
        self.assertEqual(self.servidor.eventos,[])
        reportes=list((self.copia/'reportes').rglob('*.xlsx'))
        self.assertEqual([p.name for p in reportes],['resultado_local.xlsx'])
        libro=load_workbook(reportes[0],read_only=True,data_only=True)
        try:
            filas=list(libro['resultados'].values)
            self.assertEqual(len(filas),3)
            self.assertEqual({fila[0] for fila in filas[1:]},{'leche','arroz'})
            self.assertEqual([fila[2] for fila in filas[1:]],[1250,1250])
        finally:
            libro.close()
        with closing(sqlite3.connect(self.servidor.db)) as con:
            queues=con.execute('SELECT id_ejecucion,estado FROM QUEUE_SUPERMERCADOS').fetchall()
            self.assertEqual(len(queues),1)
            self.assertEqual(queues[0][1],'FINALIZADO')
            detalles=con.execute('SELECT id_ejecucion,estado FROM DETAILS_SUPERMERCADOS').fetchall()
            self.assertEqual(detalles,[(queues[0][0],'LEIDO')]*2)
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertFalse((self.copia/'temporales/weyland').exists())

    def test_monitor_explicito_invalido_no_se_ignora_en_local(self):
        archivo=self.copia/'monitor_invalido.json'
        archivo.write_text('{"parametros":[]}',encoding='utf-8')
        salida=self.ejecutar_bat({
            'AUTOMATE':'NO','WEYLAND_MONITOR_SIMULADO_ARCHIVO':str(archivo)
        })
        self.assertNotEqual(salida.returncode,0)
        self.assertEqual(self.servidor.eventos,[])
        self.assertFalse(self.servidor.db.exists())


    def test_bat_local_sin_monitor_procesa_excel_y_genera_un_reporte(self):
        self.comprobar_excel_local()

    def test_bat_local_sin_extensiones_web_genera_un_reporte(self):
        self.comprobar_excel_local({'AUTOMATE_EXTENSIONES_INPUT':None})

    def test_bat_local_con_extensiones_vacias_genera_un_reporte(self):
        self.comprobar_excel_local({'AUTOMATE_EXTENSIONES_INPUT':''})

    def test_extensiones_explicitas_invalidas_no_se_ignoran(self):
        salida=self.ejecutar_bat({'AUTOMATE':'NO','AUTOMATE_EXTENSIONES_INPUT':'../xlsx'})
        self.assertNotEqual(salida.returncode,0)
        self.assertEqual(self.servidor.eventos,[])
        self.assertFalse(self.servidor.db.exists())

    def test_perfil_heredado_sin_bandera_consulta_weyland(self):
        salida=self.ejecutar_bat({
            'AUTOMATE':None,'BACKEND_ACTIVO':None,
            'BACKEND_API_URL':'http://127.0.0.1:'+str(self.servidor.server_port)+'/api',
            'BACKEND_TIMEOUT_CONEXION':'2','BACKEND_TIMEOUT_LECTURA':'2'
        })
        self.assertEqual(salida.returncode,0,salida.stdout[-7000:])
        self.assertIn('MODO DE ARRANQUE: WEYLAND AUTOMATE',salida.stdout)
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)
        self.assertEqual(self.servidor.logins[0]['nombre_equipo'],gethostname())
        self.assertEqual(self.servidor.siguiente[0]['proceso_codigo'],'PRUEBA_KIT')

    def test_modo_web_explicito_no_procesa_excel_del_buzon_local(self):
        entrada=self.copia/'input/NO_AUTOMATE/no_tocar.xlsx'
        entrada.parent.mkdir(parents=True)
        evidencia=b'excel-local-no-usado-por-worker'
        entrada.write_bytes(evidencia)
        salida=self.ejecutar_bat()
        self.assertEqual(salida.returncode,0,salida.stdout[-7000:])
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)
        self.assertEqual(entrada.read_bytes(),evidencia)

    def test_doble_clic_local_carga_env_temporal_antes_de_usar_limites_excel(self):
        self.comprobar_excel_local(perfil_en_archivo=True)

    def test_doble_clic_web_carga_env_temporal_sin_heredar_variables(self):
        salida=self.ejecutar_bat(perfil_en_archivo=True)
        self.assertEqual(salida.returncode,0,salida.stdout[-7000:])
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)

    def test_fallo_de_importacion_siempre_deja_diagnostico_sanitizado(self):
        archivo=self.copia/'integraciones/reportes.py'
        archivo.write_text("raise ImportError('MARCADOR_PRIVADO_DE_PRUEBA')\n"+archivo.read_text(encoding='utf-8'),encoding='utf-8')
        salida=self.ejecutar_bat()
        self.assertEqual(salida.returncode,2,salida.stdout)
        fallos=list(self.copia.rglob('FALLO_*.md'))
        self.assertEqual(len(fallos),1,salida.stdout)
        texto=fallos[0].read_text(encoding='utf-8')
        self.assertIn('ImportError',texto)
        self.assertIn('integraciones/reportes.py',texto)
        self.assertNotIn('MARCADOR_PRIVADO_DE_PRUEBA',texto)
        self.assertNotIn('NO SE PUDO ESCRIBIR',salida.stdout)
        self.assertEqual(self.servidor.eventos,[])

    def comprobar_base_local_configurada(self,ajustes,relativa):
        self.servidor.db=self.copia/relativa
        self.servidor.db.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.servidor.db)) as con,con:
            con.execute('CREATE TABLE EVIDENCIA_PREVIA (dato TEXT)')
            con.execute("INSERT INTO EVIDENCIA_PREVIA VALUES ('conservar')")
        checkpoint=self.copia/'temporales/checkpoint_prueba.json'
        checkpoint.parent.mkdir(parents=True,exist_ok=True)
        original=b'{"id":"anterior","fase":"COMPLETADA"}'
        checkpoint.write_bytes(original)
        self.comprobar_excel_local(ajustes,perfil_en_archivo=True)
        with closing(sqlite3.connect(self.servidor.db)) as con:
            self.assertEqual(con.execute('SELECT dato FROM EVIDENCIA_PREVIA').fetchall(),[('conservar',)])
        self.assertEqual(checkpoint.read_bytes(),original)
        self.assertFalse((self.copia/'prueba.db').exists())
        self.assertFalse((self.copia/'scraper.db').exists())

    def test_db_sqlite_local_con_ruta_relativa_conserva_base_y_checkpoint(self):
        self.comprobar_base_local_configurada({
            'DB_SQLITE':'temporales/base_prueba.db',
            'DB_PATH':'temporales/base_prueba.db'
        },'temporales/base_prueba.db')

    def test_db_sqlite_local_con_ruta_absoluta_conserva_base_y_checkpoint(self):
        self.comprobar_base_local_configurada({
            'DB_SQLITE':str(self.copia/'temporales/base_prueba.db')
        },'temporales/base_prueba.db')

    def test_db_sqlite_local_vacio_conserva_db_path(self):
        self.comprobar_base_local_configurada({
            'DB_SQLITE':'','DB_PATH':'temporales/base_prueba.db'
        },'temporales/base_prueba.db')

    def test_db_sqlite_local_vacio_sin_alias_conserva_default(self):
        self.comprobar_base_local_configurada({
            'DB_SQLITE':'','DB_PATH':None
        },'temporales/scraper.db')

    def test_db_sqlite_con_alias_contradictorio_sigue_rechazado(self):
        salida=self.ejecutar_bat({'DB_SQLITE':'primera.db','DB_PATH':'segunda.db'})
        self.assertEqual(salida.returncode,2)
        self.assertIn('DB_SQLITE y DB_PATH',salida.stdout)
        self.assertEqual(self.servidor.eventos,[])
        self.assertFalse(self.servidor.db.exists())

    def test_db_sqlite_con_extension_incorrecta_sigue_rechazado(self):
        salida=self.ejecutar_bat({'DB_SQLITE':'temporales/no_publicar.txt'})
        self.assertEqual(salida.returncode,2)
        self.assertIn('DB_SQLITE debe identificar un archivo .db',salida.stdout)
        self.assertNotIn('no_publicar',salida.stdout)
        self.assertEqual(self.servidor.eventos,[])
        self.assertFalse(self.servidor.db.exists())

    def test_automate_si_no_puede_ser_forzado_a_local_por_selector_heredado(self):
        entrada=self.copia/'input/NO_AUTOMATE/no_tocar.xlsx'
        entrada.parent.mkdir(parents=True)
        original=b'entrada-local-intacta'
        entrada.write_bytes(original)
        salida=self.ejecutar_bat({
            'AUTOMATE':'SI','WEYLAND_MODO_LANZADOR':'NO'
        },perfil_en_archivo=True)
        self.assertEqual(salida.returncode,0,salida.stdout[-7000:])
        self.assertIn('MODO DE ARRANQUE: WEYLAND AUTOMATE',salida.stdout)
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)
        self.assertEqual(entrada.read_bytes(),original)

    def test_automate_no_no_puede_ser_forzado_a_web_por_selector_heredado(self):
        self.comprobar_excel_local({
            'AUTOMATE':'NO','WEYLAND_MODO_LANZADOR':'SI',
            'AUTOMATE_EXTENSIONES_INPUT':None
        },perfil_en_archivo=True)

    def test_worker_web_real_con_subproceso_no_repite_bloqueo_ni_queue(self):
        from openpyxl import Workbook,load_workbook
        libro=Workbook()
        libro.active.append(['producto','supermercado'])
        libro.active.append(['leche','lider'])
        libro.active.append(['arroz','lider'])
        contenido=io.BytesIO()
        libro.save(contenido)
        libro.close()
        self.servidor.inputs={11:contenido.getvalue()}
        self.servidor.extension_input='.xlsx'
        salida=self.ejecutar_bat({
            'AUTOMATE':'SI','WEYLAND_PRUEBAS':'false',
            'AUTOMATE_URL':None,'AUTOMATE_TIMEOUT_SEGUNDOS':None,
            'AUTOMATE_EXTENSIONES_INPUT':None,
            'BACKEND_API_URL':'http://127.0.0.1:'+str(self.servidor.server_port)+'/api',
            'BACKEND_TIMEOUT_LECTURA':'2'
        },simular_supermercado=True,perfil_en_archivo=True)
        if salida.returncode:
            detalles=salida.stdout[-4000:]
            for archivo in self.copia.rglob('proceso.log'):
                detalles+='\n'+archivo.read_text(encoding='utf-8',errors='replace')[-5000:]
            self.fail(detalles)
        self.assertEqual(len(self.servidor.siguiente),1)
        self.assertEqual(len(self.servidor.reportes),1)
        self.assertEqual(self.servidor.eventos.count(('POST','/api/bot/ejecuciones/42/error')),0)
        with ZipFile(io.BytesIO(self.servidor.reportes[0])) as paquete:
            self.assertEqual(len(paquete.namelist()),1)
            libro=load_workbook(io.BytesIO(paquete.read(paquete.namelist()[0])),read_only=True,data_only=True)
            try:
                filas=list(libro['resultados'].values)
                self.assertEqual(len(filas),3)
            finally:
                libro.close()
        journal=next((self.copia/'temporales/weyland').rglob('coordinador.json'))
        estado=json.loads(journal.read_text(encoding='utf-8'))
        self.assertEqual((estado['fase'],estado['ejecucion_id']),('COMPLETADA',42))
        with closing(sqlite3.connect(self.servidor.db)) as con:
            self.assertEqual(con.execute('SELECT id_ejecucion FROM QUEUE_SUPERMERCADOS').fetchall(),
                             [(self.servidor.identificador,)])
            self.assertEqual(con.execute('SELECT COUNT(*) FROM DETAILS_SUPERMERCADOS').fetchone()[0],2)
            self.assertEqual(con.execute('PRAGMA foreign_key_check').fetchall(),[])

if __name__=='__main__':
    unittest.main()
