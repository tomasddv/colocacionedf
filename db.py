from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from core import OPS, validate_asset, asset_code, DEPOTS
from datetime import datetime, timezone
import hashlib
import secrets

ph=PasswordHasher()
DUMMY=ph.hash('invalid-login-placeholder')

def connect(dsn):
    c=psycopg.connect(dsn,row_factory=dict_row,connect_timeout=12)
    c.execute('SET LOCAL search_path TO edf, public')
    return c

def init(dsn, admin, password):
    with connect(dsn) as c:
        c.execute("SELECT pg_advisory_xact_lock(82334901)")
        c.execute(Path(__file__).with_name('schema.sql').read_text())
        c.execute("ALTER TABLE clients ADD COLUMN IF NOT EXISTS locality text NOT NULL DEFAULT ''")
        c.execute("ALTER TABLE assets ADD COLUMN IF NOT EXISTS material text NOT NULL DEFAULT ''")
        c.execute("CREATE TABLE IF NOT EXISTS stock_depots (asset_id text PRIMARY KEY REFERENCES assets(asset_id), depot smallint NOT NULL CHECK(depot IN (8,14)), updated_at timestamptz NOT NULL DEFAULT now())")
        if not c.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
            if len(password)<12 or password=='REEMPLAZAR_CON_CONTRASENA_SEGURA' or not admin.strip(): raise ValueError('Configurar usuario administrador y contraseña inicial de al menos 12 caracteres.')
            c.execute("INSERT INTO users(username,password_hash,role) VALUES(%s,%s,'admin')",(admin.strip().lower(),ph.hash(password)))

def login(dsn, username, password):
    with connect(dsn) as c:
        u=c.execute('SELECT * FROM users WHERE username=%s FOR UPDATE',(username.strip().lower(),)).fetchone()
        if u and u['locked_until'] and u['locked_until']>datetime.now(timezone.utc): return None
        try: ok=ph.verify(u['password_hash'] if u else DUMMY,password)
        except (VerifyMismatchError,VerificationError): ok=False
        if not u or not u['active']: return None
        if not ok:
            c.execute("UPDATE users SET failures=failures+1, locked_until=CASE WHEN failures>=4 THEN now()+interval '5 minutes' ELSE NULL END WHERE id=%s",(u['id'],)); return None
        c.execute('UPDATE users SET failures=0,locked_until=NULL WHERE id=%s',(u['id'],)); return {k:u[k] for k in ('id','username','role','version')}

def auth(c,user,admin=False,lock=False):
    u=c.execute('SELECT id,username,role,active,version FROM users WHERE id=%s'+(' FOR UPDATE' if lock else ''),(user['id'],)).fetchone()
    if not u or not u['active'] or u['version']!=user['version'] or (admin and u['role']!='admin'): raise PermissionError('Sesión no autorizada. Volvé a iniciar sesión.')
    return u


def issue_session(dsn, user):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connect(dsn) as c:
        current = auth(c, user)
        c.execute("INSERT INTO persistent_sessions(token_hash,user_id,user_version,expires_at) VALUES(%s,%s,%s,now()+interval '365 days')",
                  (token_hash, current['id'], current['version']))
    return token


def restore_session(dsn, token):
    if not token or len(token) > 200:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with connect(dsn) as c:
        row = c.execute('''SELECT u.id,u.username,u.role,u.version,u.active,s.user_version,s.expires_at
                           FROM persistent_sessions s JOIN users u ON u.id=s.user_id
                           WHERE s.token_hash=%s''', (token_hash,)).fetchone()
        if not row or not row['active'] or row['version'] != row['user_version'] or row['expires_at'] <= datetime.now(timezone.utc):
            return None
        c.execute("UPDATE persistent_sessions SET expires_at=now()+interval '365 days' WHERE token_hash=%s", (token_hash,))
        return {k: row[k] for k in ('id', 'username', 'role', 'version')}


def revoke_session(dsn, token):
    if token:
        with connect(dsn) as c:
            c.execute('DELETE FROM persistent_sessions WHERE token_hash=%s', (hashlib.sha256(token.encode()).hexdigest(),))

def audit(c,u,event,payload=None): c.execute('INSERT INTO audit(user_id,event,payload) VALUES(%s,%s,%s)',(u['id'],event,Jsonb(payload or {})))

def lookup(c,value):
    v=asset_code(value)
    if v.startswith('EDF:'): v=v[4:]
    exact=c.execute('SELECT * FROM assets WHERE asset_id=%s AND available',(v,)).fetchone()
    if exact: return exact
    found=c.execute('SELECT * FROM assets WHERE serial=%s AND available LIMIT 2',(v,)).fetchall()
    if len(found)>1: raise ValueError('Número de serie no único. Escaneá el QR de activo.')
    return found[0] if found else None


def search_assets(c, value):
    term = asset_code(value)
    if term.startswith('EDF:'):
        term = term[4:]
    if len(term) < 3:
        return []
    return c.execute('''SELECT * FROM assets WHERE available
                        AND (strpos(upper(asset_id),%s)>0 OR strpos(upper(serial),%s)>0 OR strpos(upper(sku),%s)>0)
                        ORDER BY CASE WHEN asset_id=%s THEN 0 WHEN serial=%s THEN 1 ELSE 2 END, asset_id''',
                     (term,term,term,term,term)).fetchall()

def client(c,code,required=False):
    if not code and not required: return ''
    r=c.execute('SELECT * FROM clients WHERE code=%s AND available',(code,)).fetchone()
    if not r or r['conflict'] or not r['fantasy']:
        if required: raise ValueError('Cliente inexistente o con datos inconsistentes.')
        return f'{code} — Sin nombre validado'
    return f"{code} — {r['fantasy']}"

def informed_client(c, op, entered, manual_fantasy=''):
    if op not in ('Comodato','Contracomodato'): return ''
    entered=entered.strip()
    manual_fantasy=manual_fantasy.strip()
    if len(entered)>30 or len(manual_fantasy)>180:
        raise ValueError('El código o nombre de fantasía supera el máximo permitido.')
    if entered:
        try:
            label=client(c,entered,True)
        except ValueError:
            pass
        else:
            if manual_fantasy:
                raise ValueError('El cliente existe en el maestro. Usá su nombre de fantasía registrado.')
            return label
    if not manual_fantasy:
        raise ValueError('Ingresá un cliente válido o el nombre de fantasía manual.')
    return f'{entered} — {manual_fantasy}' if entered else manual_fantasy

def snapshot(c,a,op,entered,reason,manual_fantasy=''):
    if err:=validate_asset(a): raise ValueError(err)
    if op=='Contracomodato' and not a['client_code']:
        raise ValueError('El activo no tiene cliente asignado en el maestro ERP.')
    assigned=client(c,a['client_code'])
    entered_label=assigned if op=='Contracomodato' else informed_client(c,op,entered,manual_fantasy)
    s={**{k:a[k] for k in ('asset_id','sku','serial','description','state','client_code')},'current_label':assigned,'entered_label':entered_label, 'operation':op,'reason':reason if op=='Baja' else ''}
    if manual_fantasy and op=='Comodato':
        s['manual_fantasy']=manual_fantasy.strip()
    return s

def movement_conflict(op, existing_ops):
    """One pending/cart line per operation; Baja is exclusive."""
    existing = set(existing_ops)
    if op in existing:
        return f'Ya existe un {op.lower()} para este activo.'
    if existing and (op == 'Baja' or 'Baja' in existing):
        return 'Una baja no puede combinarse con otro movimiento del mismo activo.'
    return None


def pending_operations(c, asset):
    return [r['operation'] for r in c.execute(
        'SELECT operation FROM request_items WHERE asset_id=%s AND pending', (asset,)
    ).fetchall()]


def add(dsn,user,asset,op,entered,reason,manual_fantasy=''):
    if op not in OPS: raise ValueError('Movimiento inválido.')
    entered=entered.strip() if op in ('Comodato','Contracomodato') else ''
    manual_fantasy=manual_fantasy.strip() if op in ('Comodato','Contracomodato') else ''
    with connect(dsn) as c:
        u=auth(c,user,admin=op=='Baja',lock=True)
        a=c.execute('SELECT * FROM assets WHERE asset_id=%s FOR SHARE',(asset,)).fetchone()
        if op=='Contracomodato' and a:
            entered=a['client_code']
            manual_fantasy=''
        if op=='Baja' and not reason.strip(): raise ValueError('Ingresá un motivo.')
        pending = pending_operations(c,asset)
        if err := movement_conflict(op,pending): raise ValueError('Solicitud pendiente: '+err)
        in_cart = [r['operation'] for r in c.execute('SELECT operation FROM carts WHERE user_id=%s AND asset_id=%s',(u['id'],asset)).fetchall()]
        if err := movement_conflict(op,in_cart): raise ValueError('Carrito: '+err)
        s=snapshot(c,a,op,entered,reason,manual_fantasy)
        cur=c.execute('INSERT INTO carts(user_id,asset_id,operation,entered_code,reason,snapshot) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(u['id'],asset,op,entered,reason if op=='Baja' else '',Jsonb(s)))
        if not cur.rowcount: raise ValueError('Este movimiento del activo ya está en tu carrito.')

def confirm(dsn,user):
    with connect(dsn) as c:
        u=auth(c,user,lock=True)
        rows=c.execute('SELECT * FROM carts WHERE user_id=%s ORDER BY asset_id, operation FOR UPDATE',(u['id'],)).fetchall()
        if not rows: raise ValueError('Carrito vacío.')
        for r in rows:
            if err := movement_conflict(r['operation'],[x['operation'] for x in rows if x['asset_id']==r['asset_id'] and x['operation']!=r['operation']]): raise ValueError('Carrito: '+err)
            if r['operation']=='Baja' and u['role']!='admin': raise PermissionError('Baja reservada al administrador.')
            a=c.execute('SELECT * FROM assets WHERE asset_id=%s FOR UPDATE',(r['asset_id'],)).fetchone()
            if r['operation'] in ('Comodato','Contracomodato') and not r['snapshot'].get('entered_label'):
                raise ValueError(f"Falta el cliente informado de {r['asset_id']}. Quitalo del carrito y volvé a cargarlo.")
            s=snapshot(c,a,r['operation'],r['entered_code'],r['reason'],r['snapshot'].get('manual_fantasy',''))
            if s!=r['snapshot']: raise ValueError(f"Cambió la información de {r['asset_id']}. Quitalo y volvé a escanearlo.")
            if err := movement_conflict(r['operation'],pending_operations(c,r['asset_id'])): raise ValueError(f"{r['asset_id']}: solicitud pendiente. {err}")
        h=c.execute('INSERT INTO requests(user_id,username) VALUES(%s,%s) RETURNING *',(u['id'],u['username'])).fetchone()
        for r in rows: c.execute('INSERT INTO request_items(request_id,asset_id,operation,snapshot) VALUES(%s,%s,%s,%s)',(h['id'],r['asset_id'],r['operation'],Jsonb(r['snapshot'])))
        c.execute('DELETE FROM carts WHERE user_id=%s',(u['id'],)); audit(c,u,'solicitud_creada',{'id':h['id'],'cantidad':len(rows)})
        return h['id']

def load_request(dsn,user,rid):
    with connect(dsn) as c:
        u=auth(c,user); h=c.execute('SELECT * FROM requests WHERE id=%s AND (user_id=%s OR %s)',(rid,u['id'],u['role']=='admin')).fetchone()
        if not h: raise PermissionError('Solicitud no disponible.')
        rows=c.execute('SELECT snapshot FROM request_items WHERE request_id=%s ORDER BY asset_id, operation',(rid,)).fetchall(); return h,[r['snapshot'] for r in rows]

def source_hash(dsn, name):
    with connect(dsn) as c:
        row = c.execute('SELECT fingerprint FROM sync_sources WHERE name=%s', (name,)).fetchone()
    return row['fingerprint'] if row else None


def sync(dsn,user,clients,assets,stats,fingerprint=None):
    if not {'INSTALADO','DE BAJA','EN STOCK'}.issubset({a[5] for a in assets}):
        raise ValueError('El maestro no contiene los tres estados. No se modificó la base general.')
    with connect(dsn) as c:
        u=auth(c,user,admin=True) if user else c.execute("SELECT id,username,role,version FROM users WHERE role='admin' AND active ORDER BY id LIMIT 1").fetchone()
        if not u: raise PermissionError('No hay administrador activo para registrar la sincronización.')
        c.execute('SELECT pg_advisory_xact_lock(82334902)')
        if fingerprint:
            previous = c.execute("SELECT fingerprint FROM sync_sources WHERE name='masters'").fetchone()
            if previous and previous['fingerprint'] == fingerprint:
                return {'sin_cambios': True}
        old={r['asset_id']:r['state'] for r in c.execute('SELECT asset_id,state FROM assets WHERE available').fetchall()}
        c.execute('UPDATE clients SET available=false'); c.execute('UPDATE assets SET available=false')
        with c.cursor() as cur:
            cur.executemany('INSERT INTO clients(code,fantasy,conflict,locality) VALUES(%s,%s,%s,%s) ON CONFLICT(code) DO UPDATE SET fantasy=excluded.fantasy,conflict=excluded.conflict,locality=excluded.locality,available=true',clients)
            cur.executemany('INSERT INTO assets(asset_id,sku,serial,description,client_code,state,conflict,variants,material) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(asset_id) DO UPDATE SET sku=excluded.sku,serial=excluded.serial,description=excluded.description,client_code=excluded.client_code,state=excluded.state,conflict=excluded.conflict,variants=excluded.variants,material=excluded.material,available=true',[(*a[:7],Jsonb(a[7]),a[8]) for a in assets])
        result={**stats,'nuevos':sum(a[0] not in old for a in assets),'cambio_estado':sum(a[0] in old and old[a[0]]!=a[5] for a in assets),'ausentes':len(set(old)-{a[0] for a in assets})}
        if fingerprint:
            c.execute("INSERT INTO sync_sources(name,fingerprint) VALUES('masters',%s) ON CONFLICT(name) DO UPDATE SET fingerprint=excluded.fingerprint,updated_at=now()", (fingerprint,))
        audit(c,u,'sincronizacion',result)
        return result


def check_stock_depots(c, mapping, stats):
    valid=[]; rejected=[]
    existing={a['asset_id']:a for a in c.execute('SELECT asset_id,state,conflict,available FROM assets WHERE asset_id=ANY(%s)',([a for a,_ in mapping],)).fetchall()}
    for asset,depot in mapping:
        a=existing.get(asset)
        if depot not in DEPOTS:
            raise ValueError('Depósito desconocido.')
        if not a or not a['available'] or a['state']!='EN STOCK' or a['conflict']:
            rejected.append({'Activo':asset,'Depósito':DEPOTS[depot],'Motivo':'No figura como stock válido en el maestro'})
        else:
            valid.append((asset,depot))
    summary={**stats,'asignables_trelew':sum(d==8 for _,d in valid),'asignables_madryn':sum(d==14 for _,d in valid),'excluidos_por_maestro':len(rejected)}
    return valid,summary,rejected


def preview_stock_depots(dsn,user,mapping,stats):
    with connect(dsn) as c:
        auth(c,user,admin=True)
        _,summary,rejected=check_stock_depots(c,mapping,stats)
        return summary,rejected


def sync_stock_depots(dsn,user,mapping,stats,fingerprint=None,force=False):
    with connect(dsn) as c:
        u=auth(c,user,admin=True) if user else c.execute("SELECT id,username,role,version FROM users WHERE role='admin' AND active ORDER BY id LIMIT 1").fetchone()
        if not u: raise PermissionError('No hay administrador activo para registrar la sincronización.')
        c.execute('SELECT pg_advisory_xact_lock(82334902)')
        if fingerprint and not force:
            previous = c.execute("SELECT fingerprint FROM sync_sources WHERE name='depots'").fetchone()
            if previous and previous['fingerprint'] == fingerprint:
                return {'sin_cambios': True}, []
        valid,summary,rejected=check_stock_depots(c,mapping,stats)
        if not valid:
            raise ValueError('Ningún activo coincide con el stock vigente. No se modificó la asignación anterior.')
        # Replace ONLY warehouse mapping. Never mark an asset unavailable or change its ERP state.
        c.execute('DELETE FROM stock_depots')
        with c.cursor() as cur:
            cur.executemany('INSERT INTO stock_depots(asset_id,depot) VALUES(%s,%s)',valid)
        if fingerprint:
            c.execute("INSERT INTO sync_sources(name,fingerprint) VALUES('depots',%s) ON CONFLICT(name) DO UPDATE SET fingerprint=excluded.fingerprint,updated_at=now()", (fingerprint,))
        audit(c,u,'sincronizacion_depositos',summary)
        return summary,rejected
