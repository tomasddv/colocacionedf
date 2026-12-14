import os
from io import BytesIO
import streamlit as st
import psycopg
from core import OPS, CLIENT_FILE, ASSET_FILE, parse_masters, validate_asset, decode_qr, code, request_pdf, labels_pdf
import db
from argon2 import PasswordHasher

st.set_page_config(page_title='DDV · Gestión EDF',page_icon='🧊',layout='centered')
st.markdown('''<style>.block-container{max-width:850px;padding-top:2rem;padding-bottom:3rem} div[data-testid="stMetric"]{border:1px solid #dce5ed;border-radius:12px;padding:12px;background:#f6f9fc} div[data-testid="stMetric"] *{color:#16416c!important} .stButton button,.stDownloadButton button{min-height:44px} </style>''',unsafe_allow_html=True)

def setting(name,default=''):
    return os.getenv(name) or st.secrets.get(name,default)
try: dsn=setting('DATABASE_URL')
except Exception: dsn=os.getenv('DATABASE_URL','')
if not dsn:
    st.error('Falta configurar DATABASE_URL en los Secrets de Streamlit.'); st.stop()

@st.cache_resource
def initialize(dsn):
    db.init(dsn,setting('ADMIN_USERNAME','admin'),setting('ADMIN_PASSWORD','')); return True
try: initialize(dsn)
except Exception:
    st.error('No se pudo inicializar Neon. Revisá la conexión, los permisos y la contraseña inicial del administrador.'); st.stop()

st.title('🧊 DDV | Gestión EDF')
st.caption('Distribuidora del Valle · Solicitudes de movimientos')
if 'user' not in st.session_state:
    with st.form('login'):
        st.subheader('Iniciar sesión')
        name=st.text_input('Usuario',max_chars=80); password=st.text_input('Contraseña',type='password',max_chars=256)
        if st.form_submit_button('Ingresar',type='primary',use_container_width=True):
            u=db.login(dsn,name,password)
            if u: st.session_state.user=u; st.rerun()
            else: st.error('Credenciales incorrectas o acceso temporalmente bloqueado.')
    st.stop()
user=st.session_state.user
try:
    with db.connect(dsn) as c: user=db.auth(c,user)
except PermissionError:
    st.session_state.clear(); st.rerun()
admin=user['role']=='admin'
with st.sidebar:
    st.header(user['username']); st.caption('Administrador' if admin else 'Supervisor')
    page=st.radio('Menú',['Nueva solicitud','Carrito','Historial']+(['Usuarios','Actualizar bases','Equipos y QR'] if admin else []),label_visibility='collapsed')
    if st.button('Cerrar sesión',use_container_width=True): st.session_state.clear(); st.rerun()

def counts(rows):
    ops=OPS if admin else OPS[:2]
    cols=st.columns(len(ops))
    for col,op in zip(cols,ops): col.metric({'Baja':'Bajas','Comodato':'Comodatos','Contracomodato':'Contracomodatos'}[op],sum(r['operation']==op for r in rows))

def cart_rows():
    with db.connect(dsn) as c:
        db.auth(c,user); return c.execute('SELECT * FROM carts WHERE user_id=%s ORDER BY created_at',(user['id'],)).fetchall()

def show_snapshot(s):
    st.markdown('**'+s['description'].replace('*','')+'**')
    st.write(f"SKU: {s['sku']} · Serie: {s['serial']} · Activo: {s['asset_id']}")
    st.caption(f"Estado ERP: {s['state']} · Cliente actual: {s.get('current_label') or 'Sin asignar'}")
    if s.get('entered_label'): st.write('Cliente informado: '+s['entered_label'])
    if s.get('reason'): st.write('Motivo: '+s['reason'])

def download(rid):
    h,rows=db.load_request(dsn,user,rid)
    st.download_button('Descargar PDF',request_pdf(h,rows),file_name=f'DDV_EDF_{rid:06d}.pdf',mime='application/pdf',type='primary',use_container_width=True,key=f'pdf_{rid}')

def drive_file(file_id):
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload
    info=dict(st.secrets['gcp_service_account'])
    creds=Credentials.from_service_account_info(info,scopes=['https://www.googleapis.com/auth/drive.readonly'])
    service=build('drive','v3',credentials=creds,cache_discovery=False)
    request=service.files().get_media(fileId=file_id,supportsAllDrives=True)
    f=BytesIO(); downloader=MediaIoBaseDownload(f,request)
    done=False
    while not done: _,done=downloader.next_chunk()
    f.seek(0); return f

try:
    if page=='Nueva solicitud':
        rows=cart_rows(); counts(rows); st.caption(f'Total en carrito: {len(rows)}')
        if st.session_state.pop('added',False): st.success('Equipo agregado al carrito.')
        op=st.radio('Tipo de movimiento',OPS if admin else OPS[:2],horizontal=True)
        entered=''; reason=''; valid=True
        if op=='Contracomodato':
            entered=code(st.text_input('Código de cliente',max_chars=30))
            valid=False
            if entered:
                with db.connect(dsn) as c:
                    try: st.success(db.client(c,entered,True)); valid=True
                    except ValueError as e: st.warning(str(e))
        if op=='Baja':
            reason=st.text_input('Motivo de baja',max_chars=250); valid=bool(reason.strip())
        gen=st.session_state.get('scan_gen',0)
        mode=st.radio('Identificar equipo',['Cámara QR','Ingreso manual'],horizontal=True,key=f'mode_{gen}')
        value=''
        if mode=='Cámara QR':
            photo=st.camera_input('Enfocá el QR y capturá la imagen',key=f'camera_{gen}')
            if photo:
                value=decode_qr(photo.getvalue())
                if not value: st.warning('No se pudo leer el QR. Probá de nuevo o usá el ingreso manual.')
        else: value=st.text_input('Número de activo, serie o contenido QR',key=f'manual_{gen}',max_chars=150)
        if value:
            with db.connect(dsn) as c:
                db.auth(c,user); a=db.lookup(c,value)
                if a:
                    label=db.client(c,a['client_code']); pending=bool(c.execute('SELECT 1 FROM request_items WHERE asset_id=%s AND pending',(a['asset_id'],)).fetchone())
                else: label=''; pending=False
            if not a: st.warning('Equipo no encontrado.')
            else:
                with st.container(border=True):
                    if a['conflict']: st.warning('Inconsistencia en el maestro. Consultar al administrador.')
                    elif a['state']=='DE BAJA': st.error('Equipo dado de baja.')
                    elif a['state']=='EN STOCK': st.success('Equipo en stock.')
                    elif a['state']=='INSTALADO': st.info('Equipo colocado.')
                    show_snapshot({**a,'current_label':label})
                    if pending: st.warning('Este activo tiene una solicitud pendiente.')
                    already=any(r['asset_id']==a['asset_id'] for r in rows)
                    if already: st.warning('Ya está en el carrito.')
                    if st.button('Agregar al carrito',type='primary',use_container_width=True,disabled=not valid or bool(validate_asset(a)) or pending or already):
                        db.add(dsn,user,a['asset_id'],op,entered,reason); st.session_state.scan_gen=gen+1; st.session_state.added=True; st.rerun()
    elif page=='Carrito':
        st.subheader('Mi carrito'); rows=cart_rows(); counts(rows)
        if not rows: st.info('No hay equipos cargados.')
        for op in OPS:
            group=[r for r in rows if r['operation']==op]
            if not group: continue
            st.markdown('### '+op)
            for r in group:
                with st.container(border=True):
                    show_snapshot(r['snapshot'])
                    if st.button('Quitar',key='remove_'+r['asset_id']):
                        with db.connect(dsn) as c:
                            db.auth(c,user,lock=True); c.execute('DELETE FROM carts WHERE user_id=%s AND asset_id=%s',(user['id'],r['asset_id']))
                        st.rerun()
        if rows and st.button('Confirmar solicitud y generar PDF',type='primary',use_container_width=True):
            st.session_state.last_request=db.confirm(dsn,user); st.rerun()
        if st.session_state.get('last_request'):
            rid=st.session_state.last_request; st.success(f'Solicitud N.º {rid:06d} guardada.'); download(rid)
    elif page=='Historial':
        st.subheader('Historial general' if admin else 'Mis solicitudes')
        with db.connect(dsn) as c:
            db.auth(c,user); hs=c.execute('SELECT r.*, (SELECT count(*) FROM request_items i WHERE i.request_id=r.id) AS items FROM requests r WHERE user_id=%s OR %s ORDER BY id DESC LIMIT 300',(user['id'],admin)).fetchall()
        if not hs: st.info('Todavía no hay solicitudes.')
        else:
            selected=st.selectbox('Solicitud',hs,format_func=lambda h:f"#{h['id']:06d} · {h['username']} · {h['status']} · {h['items']} equipos")
            h,items=db.load_request(dsn,user,selected['id']); counts(items)
            for s in items:
                with st.container(border=True): st.caption(s['operation']); show_snapshot(s)
            download(h['id'])
            if admin and h['status']=='Pendiente':
                status=st.selectbox('Cerrar solicitud como',['Procesada','Cancelada'])
                if st.checkbox('Confirmo que revisé el estado de la solicitud',key=f"close_{h['id']}") and st.button('Cerrar solicitud'):
                    with db.connect(dsn) as c:
                        u=db.auth(c,user,admin=True); changed=c.execute("UPDATE requests SET status=%s WHERE id=%s AND status='Pendiente'",(status,h['id'])).rowcount
                        if changed: c.execute('UPDATE request_items SET pending=false WHERE request_id=%s',(h['id'],)); db.audit(c,u,'solicitud_cerrada',{'id':h['id'],'estado':status})
                    st.rerun()
    elif page=='Usuarios' and admin:
        st.subheader('Supervisores')
        with st.form('new_user'):
            name=st.text_input('Usuario nuevo',max_chars=80).strip().lower(); pw=st.text_input('Contraseña inicial',type='password',max_chars=256)
            if st.form_submit_button('Crear supervisor',type='primary'):
                if not name or len(pw)<12: st.warning('Usuario requerido y contraseña de al menos 12 caracteres.')
                else:
                    with db.connect(dsn) as c:
                        u=db.auth(c,user,admin=True); cur=c.execute("INSERT INTO users(username,password_hash,role) VALUES(%s,%s,'supervisor') ON CONFLICT DO NOTHING",(name,db.ph.hash(pw)))
                        if cur.rowcount: db.audit(c,u,'usuario_creado',{'usuario':name}); st.success('Supervisor creado.')
                        else: st.warning('Ese usuario ya existe.')
        with db.connect(dsn) as c:
            db.auth(c,user,admin=True); us=c.execute("SELECT id,username,active FROM users WHERE role='supervisor' ORDER BY username").fetchall()
        for u in us:
            with st.expander(u['username']+' · '+('Activo' if u['active'] else 'Inactivo')):
                if st.button('Desactivar' if u['active'] else 'Activar',key=f"toggle_{u['id']}"):
                    with db.connect(dsn) as c:
                        au=db.auth(c,user,admin=True); c.execute("UPDATE users SET active=NOT active,version=version+1 WHERE id=%s AND role='supervisor'",(u['id'],)); db.audit(c,au,'usuario_estado',{'usuario':u['username']})
                    st.rerun()
                with st.form(f"reset_{u['id']}"):
                    new=st.text_input('Nueva contraseña',type='password',max_chars=256)
                    if st.form_submit_button('Restablecer contraseña'):
                        if len(new)<12: st.warning('Mínimo 12 caracteres.')
                        else:
                            with db.connect(dsn) as c:
                                au=db.auth(c,user,admin=True); c.execute("UPDATE users SET password_hash=%s,version=version+1,failures=0,locked_until=NULL WHERE id=%s AND role='supervisor'",(db.ph.hash(new),u['id'])); db.audit(c,au,'usuario_reset',{'usuario':u['username']})
                            st.success('Contraseña actualizada.')
    elif page=='Actualizar bases' and admin:
        st.subheader('Maestros ERP'); st.caption('Se reemplaza el maestro vigente; las solicitudes históricas conservan sus datos originales.')
        source=st.radio('Origen',['Google Drive','Cargar Excel manualmente'])
        if source=='Google Drive':
            st.write('reporte de clientes.xlsx · HELADERAS.xlsx')
            ready=True
        else:
            cf=st.file_uploader('Reporte de clientes',type=['xlsx'],key='clients'); af=st.file_uploader('HELADERAS',type=['xlsx'],key='assets'); ready=bool(cf and af)
        if st.button('Analizar y actualizar bases',type='primary',disabled=not ready):
            try:
                with st.spinner('Leyendo y validando los maestros…'):
                    if source=='Google Drive': cf=drive_file(setting('DRIVE_CLIENT_FILE_ID',CLIENT_FILE)); af=drive_file(setting('DRIVE_ASSET_FILE_ID',ASSET_FILE))
                    cr,ar,stats=parse_masters(cf,af); st.session_state.sync_preview=(cr,ar,stats)
            except Exception as e:
                st.session_state.pop('sync_preview',None); st.error('No se pudieron leer los maestros. Revisá permisos de Drive, los IDs y las columnas de los Excel.')
                if isinstance(e,ValueError): st.caption(str(e))
        if 'sync_preview' in st.session_state:
            cr,ar,stats=st.session_state.sync_preview; st.json(stats)
            if st.button('Confirmar sincronización',type='primary'):
                result=db.sync(dsn,user,cr,ar,stats); st.session_state.pop('sync_preview'); st.success('Bases actualizadas.'); st.json(result)
    elif page=='Equipos y QR' and admin:
        st.subheader('Maestro de activos y etiquetas')
        state=st.selectbox('Estado',['Todos','EN STOCK','INSTALADO','DE BAJA','Inconsistencias'])
        query=st.text_input('Buscar activo, serie o SKU',max_chars=100).strip()
        with db.connect(dsn) as c:
            db.auth(c,user,admin=True); ar=c.execute("SELECT asset_id,sku,serial,description,state,conflict,variants FROM assets WHERE available AND (%s='Todos' OR (%s='Inconsistencias' AND conflict) OR state=%s) AND (asset_id ILIKE %s OR serial ILIKE %s OR sku ILIKE %s) ORDER BY asset_id",(state,state,state,*(['%'+query+'%']*3))).fetchall()
        st.caption(f'{len(ar)} equipos encontrados')
        st.dataframe([{k:v for k,v in a.items() if k!='variants'} for a in ar],use_container_width=True,hide_index=True)
        selected=st.selectbox('Detalle de activo',[None]+ar,format_func=lambda a:'Seleccionar' if a is None else a['asset_id'])
        if selected and selected['conflict']: st.warning('Registros originales en conflicto'); st.json(selected['variants'])
        if selected: st.download_button('Etiqueta QR individual',labels_pdf([selected]),file_name='QR_EDF.pdf',mime='application/pdf')
        if ar and st.button('Preparar etiquetas de todos los resultados'):
            st.session_state.label_pdf=labels_pdf(ar)
        if st.session_state.get('label_pdf'): st.download_button('Descargar etiquetas PDF',st.session_state.label_pdf,file_name='Etiquetas_EDF.pdf',mime='application/pdf')
except PermissionError as e: st.error(str(e))
except ValueError as e: st.warning(str(e))
except psycopg.Error: st.error('No se pudo completar la operación en Neon. Revisá la conexión o si hay una solicitud concurrente.')
