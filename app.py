import os
from io import BytesIO
from pathlib import Path
import streamlit.components.v1 as components
import streamlit as st
import psycopg
from core import OPS, CLIENT_FILE, ASSET_FILE, parse_masters, validate_asset, decode_qr, code, request_pdf, labels_pdf, filter_qr_rows
import db
from argon2 import PasswordHasher

qr_reader=components.declare_component('edf_qr_reader',path=str(Path(__file__).parent / 'qr_scanner'))

st.set_page_config(page_title='DDV · Gestión EDF',page_icon='🧊',layout='centered')
st.markdown('''<style>
.block-container{max-width:850px;padding-top:2rem;padding-bottom:3rem}
.stButton button,.stDownloadButton button{min-height:48px}
.edf-counts{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 8px}
.edf-count{flex:1 1 0;min-width:88px;border:1px solid rgba(127,127,127,.35);border-radius:10px;padding:8px 5px;text-align:center}
.edf-count span{display:block;font-size:.76rem;overflow-wrap:anywhere;line-height:1.25}
.edf-count strong{display:block;font-size:1.4rem;line-height:1.5}
.st-key-cart_top button{font-size:1.15rem;font-weight:700;min-height:52px}
@media(max-width:640px){.block-container{padding-left:1rem;padding-right:1rem;padding-top:3.5rem}.edf-counts{gap:6px}.edf-count{padding:6px 3px;min-width:80px}}
</style>''',unsafe_allow_html=True)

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

if 'user' not in st.session_state:
    st.title('🧊 DDV | Gestión EDF')
    st.caption('Distribuidora del Valle · Solicitudes de movimientos')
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
pages=['Nueva solicitud','Carrito','Historial']+(['Usuarios','Actualizar bases','Equipos y QR'] if admin else [])
if st.session_state.get('nav_page') not in pages:
    st.session_state.nav_page='Nueva solicitud'

def navigate(target):
    if target in pages:
        st.session_state.nav_page=target

with st.sidebar:
    st.header(user['username']); st.caption('Administrador' if admin else 'Supervisor')
    page=st.radio('Menú',pages,key='nav_page',label_visibility='collapsed')
    if st.button('Cerrar sesión',use_container_width=True): st.session_state.clear(); st.rerun()

def counts(rows):
    ops=OPS if admin else OPS[:2]
    labels={'Baja':'Bajas','Comodato':'Comodatos','Contracomodato':'Contracomodatos'}
    tiles=''.join(f'<div class="edf-count"><span>{labels[op]}</span><strong>{sum(r["operation"]==op for r in rows)}</strong></div>' for op in ops)
    st.markdown(f'<div class="edf-counts">{tiles}</div>',unsafe_allow_html=True)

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
    rows=cart_rows()
    st.markdown('### 🧊 DDV | Gestión EDF')
    st.button(f'🛒 Carrito ({len(rows)})',key='cart_top',type='primary',use_container_width=True,on_click=navigate,args=('Carrito',))
    if page=='Nueva solicitud':
        counts(rows)
        if st.session_state.pop('added',False): st.success('Equipo agregado al carrito.')
        op=st.radio('Tipo de movimiento',OPS if admin else OPS[:2],horizontal=True)
        entered=''; reason=''; manual_fantasy=''; valid=True; entered_label=''
        if op in ('Comodato','Contracomodato'):
            entered=code(st.text_input('Código de cliente',max_chars=30,key=f'client_code_{op}',placeholder='Ej.: 5549'))
            valid=False
            if entered:
                with db.connect(dsn) as c:
                    db.auth(c,user)
                    try:
                        entered_label=db.client(c,entered,True)
                        st.success(entered_label); valid=True
                    except ValueError:
                        st.warning('Cliente no encontrado o sin nombre validado. Cargá el nombre de fantasía manualmente.')
            if not valid:
                if not entered: st.caption('Si el cliente no tiene código ERP, ingresá directamente su nombre de fantasía.')
                manual_fantasy=st.text_input('Nombre de fantasía (manual)',max_chars=180,key=f'manual_fantasy_{op}_{entered}',placeholder='Nombre del comercio').strip()
                if manual_fantasy:
                    valid=True
                    entered_label=f'{entered} — {manual_fantasy}' if entered else manual_fantasy
                    st.caption('Cliente informado manualmente · No modifica el maestro ERP.')
        if op=='Baja':
            reason=st.text_input('Motivo de baja',max_chars=250); valid=bool(reason.strip())
        gen=st.session_state.get('scan_gen',0)
        mode=st.radio('Identificar equipo',['Cámara QR','Ingreso manual'],horizontal=True,key='scan_mode')
        value=''
        if mode=='Cámara QR':
            result=qr_reader(gen=gen,key='live_qr_reader',default=None)
            if isinstance(result,dict) and result.get('gen')==gen:
                value=str(result.get('value',''))[:150].strip()
            if value and st.button('Escanear otro equipo',use_container_width=True,key='scan_again'):
                st.session_state.scan_gen=gen+1; st.rerun()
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
                    show_snapshot({**a,'current_label':label,'entered_label':entered_label})
                    if pending: st.warning('Este activo tiene una solicitud pendiente.')
                    already=any(r['asset_id']==a['asset_id'] for r in rows)
                    if already: st.warning('Ya está en el carrito.')
                    if st.button('Agregar al carrito',type='primary',use_container_width=True,disabled=not valid or bool(validate_asset(a)) or pending or already):
                        db.add(dsn,user,a['asset_id'],op,entered,reason,manual_fantasy); st.session_state.scan_gen=gen+1; st.session_state.added=True; st.rerun()
    elif page=='Carrito':
        st.subheader('Mi carrito'); counts(rows)
        st.button('← Seguir escaneando',key='back_to_scan',use_container_width=True,on_click=navigate,args=('Nueva solicitud',))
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
        st.subheader('Maestro de activos y etiquetas QR')
        filters=['EN STOCK','DE BAJA','INSTALADO','Todos','Inconsistencias']
        state=st.selectbox('Estado para descargar QR',filters,index=0,key='qr_state')
        query=st.text_input('Buscar activo, serie o SKU (opcional)',max_chars=100,key='qr_query').strip()
        with db.connect(dsn) as c:
            db.auth(c,user,admin=True); candidates=c.execute("""SELECT a.asset_id,a.sku,a.serial,a.description,a.state,a.conflict,a.variants,
                COALESCE(NULLIF(a.material,''),'SIN CLASIFICAR') AS material,
                COALESCE(NULLIF(c.locality,''),'SIN LOCALIDAD') AS locality
                FROM assets a LEFT JOIN clients c ON c.code=a.client_code AND c.available
                WHERE a.available AND (%s='Todos' OR (%s='Inconsistencias' AND a.conflict) OR a.state=%s)
                AND (a.asset_id ILIKE %s OR a.serial ILIKE %s OR a.sku ILIKE %s)
                ORDER BY a.asset_id""",(state,state,state,*(['%'+query+'%']*3))).fetchall()
        materials=[None]+sorted({a['material'] for a in candidates})
        material=st.selectbox('Tipo de activo',materials,format_func=lambda x:'Todos' if x is None else x,key='qr_material')
        locations=[None]+sorted({a['locality'] for a in candidates if material is None or a['material']==material})
        locality=st.selectbox('Localidad del cliente asignado',locations,format_func=lambda x:'Todas' if x is None else x,key='qr_locality')
        ar=filter_qr_rows(candidates,material,locality)
        grouped=st.checkbox('Separar páginas por tipo de activo y localidad',value=True,key='qr_grouped')
        st.caption('Sin localidad: no hay cliente asignado o no hay localidad disponible en la cartera. No indica la ubicación física del depósito.')
        if candidates and all(a['material']=='SIN CLASIFICAR' and a['locality']=='SIN LOCALIDAD' for a in candidates):
            st.info('Si acabás de instalar esta versión, actualizá ambos maestros desde Actualizar bases para cargar los nuevos campos.')
        st.caption(f'{len(ar)} equipos encontrados · {state}')
        if state=='DE BAJA': st.info('Podés imprimir sus QR. Al escanearlos, seguirán bloqueados para solicitudes.')
        st.caption('Los activos con estados contradictorios se consultan en Inconsistencias.')
        # Vincular el PDF al filtro y a los datos vigentes. Nunca reutilizar un PDF de otro filtro.
        signature=(state,query,material,locality,grouped,tuple((a['asset_id'],a['sku'],a['serial'],a['description'],a['state'],a['conflict'],a['material'],a['locality']) for a in ar))
        if st.session_state.get('label_signature')!=signature:
            st.session_state.pop('label_pdf',None)
            st.session_state.pop('label_signature',None)
        suffix={'EN STOCK':'STOCK','DE BAJA':'BAJAS','INSTALADO':'INSTALADOS','Todos':'TODOS','Inconsistencias':'INCONSISTENCIAS'}[state]
        suffix += '_' + '_'.join(''.join(ch if ch.isalnum() else '_' for ch in v)[:65] for v in (material or 'TODOS',locality or 'TODAS'))
        if ar and st.button(f'Preparar QR · {len(ar)} equipos',type='primary',use_container_width=True,key='prepare_qr'):
            with st.spinner('Preparando etiquetas QR…'):
                st.session_state.label_pdf=labels_pdf(ar,grouped=grouped)
                st.session_state.label_signature=signature
        if ar and st.session_state.get('label_signature')==signature and st.session_state.get('label_pdf'):
            st.download_button(f'Descargar QR · {len(ar)} equipos (PDF)',st.session_state.label_pdf,file_name=f'QR_EDF_{suffix}.pdf',mime='application/pdf',type='primary',use_container_width=True,key='download_filtered_qr')
        if not ar: st.info('No hay equipos para este filtro.')
        with st.expander('Ver equipos y descargar QR individual'):
            st.dataframe([{'Activo':a['asset_id'],'SKU':a['sku'],'Serie':a['serial'],'Descripción':a['description'],'Estado':a['state'],'Tipo':a['material'],'Localidad':a['locality'],'Conflicto':a['conflict']} for a in ar],use_container_width=True,hide_index=True)
            selected=st.selectbox('Detalle de activo',[None]+ar,format_func=lambda a:'Seleccionar' if a is None else a['asset_id'],key='qr_detail')
            if selected and selected['conflict']: st.warning('Registros originales en conflicto'); st.json(selected['variants'])
            if selected: st.download_button('Etiqueta QR individual',labels_pdf([selected]),file_name='QR_EDF_individual.pdf',mime='application/pdf',use_container_width=True)
except PermissionError as e: st.error(str(e))
except ValueError as e: st.warning(str(e))
except psycopg.Error: st.error('No se pudo completar la operación en Neon. Revisá la conexión o si hay una solicitud concurrente.')
