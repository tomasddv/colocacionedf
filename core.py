"""Normalización de maestros, validaciones y documentos EDF."""
from collections import defaultdict
from io import BytesIO
from xml.sax.saxutils import escape
import re
import pandas as pd

OPS = ('Comodato', 'Contracomodato', 'Baja')
STATES = {'INSTALADO', 'EN STOCK', 'DE BAJA'}
CLIENT_FILE = '1VrxE5Tu1T_ruYkKf4eW3uiGoKlJcpCA6'
# El antiguo maestro total fue reemplazado por el listado de stock Trelew.
ASSET_FILE = '174Tp-Q9YuDCkyYO8A-k1sVoyiFM3yj5j'
STOCK_TRELEW_FILE = '1FyKg0XHnVT3jhk3Kf6LMJZE3DY2aidXu'
STOCK_MADRYN_FILE = '1ujVQHyGFgYKhaZWdXkXj-ZyvK1l902_u'
DEPOTS = {8: 'TRELEW', 14: 'PUERTO MADRYN'}

def clean(v):
    if pd.isna(v): return ''
    s = str(v).strip()
    return re.sub(r'^(\d+)\.0+$', r'\1', s)

def code(v):
    s = clean(v)
    return s.lstrip('0') or '0' if s.isdigit() else s.upper()

def asset_code(v):
    return clean(v).upper()

def unique_metadata(values, conflict_label):
    return next(iter(values)) if len(values)==1 else conflict_label if values else ''

def filter_qr_rows(rows, material=None, locality=None):
    return [r for r in rows if (material is None or r['material']==material) and (locality is None or r['locality']==locality)]

def parse_stock_depots(trelew_file, madryn_file):
    """Read both complete stock lists, without modifying the ERP master."""
    by_asset = defaultdict(set)
    signatures = defaultdict(set)
    stats = {'filas_trelew': 0, 'filas_madryn': 0, 'filas_sin_activo': 0}
    for depot, source, label in ((8, trelew_file, 'trelew'), (14, madryn_file, 'madryn')):
        frame = pd.read_excel(source, dtype=str, keep_default_na=False)
        frame.columns = frame.columns.str.strip()
        required = {'Numero de Activo', 'Estado'}
        if not required.issubset(frame.columns):
            raise ValueError(f'{DEPOTS[depot]}: faltan columnas {sorted(required-set(frame.columns))}')
        if frame.empty:
            raise ValueError(f'El archivo de {DEPOTS[depot]} está vacío. No se reemplazó la asignación anterior.')
        stats['filas_'+label] = len(frame)
        for r in frame.to_dict('records'):
            if clean(r['Estado']).upper() != 'EN STOCK':
                raise ValueError(f'{DEPOTS[depot]}: hay registros que no están EN STOCK. Revisá el archivo.')
            asset = asset_code(r['Numero de Activo'])
            if not asset or not re.sub(r'[^A-Z1-9]', '', asset):
                stats['filas_sin_activo'] += 1
                continue
            by_asset[asset].add(depot)
            signatures[asset].add(tuple(clean(r.get(k,'')) for k in ('Articulo','Numero de Serie','Descripcion Articulo','Tipo de Material')))
    conflicts = sorted(a for a, depots in by_asset.items() if len(depots)!=1 or len(signatures[a])!=1)
    mapping = [(a,next(iter(depots))) for a,depots in sorted(by_asset.items()) if a not in conflicts]
    if not mapping:
        raise ValueError('No hay activos identificables para asignar a depósitos.')
    return mapping, {**stats, 'conflictos_en_archivos': conflicts, 'activos_candidatos': len(mapping)}

def parse_masters(client_file, asset_file):
    c = pd.read_excel(client_file, dtype=str, keep_default_na=False)
    a = pd.read_excel(asset_file, dtype=str, keep_default_na=False)
    c.columns = c.columns.str.strip(); a.columns = a.columns.str.strip()
    req_c = {'Cliente','Nombre de fantasia','Descripcion localidad'}
    req_a = {'Articulo','Numero de Serie','Numero de Activo','Descripcion Articulo','Cliente','Estado'}
    if not req_c.issubset(c.columns) or not req_a.issubset(a.columns):
        raise ValueError(f'Columnas faltantes: clientes {sorted(req_c-set(c.columns))}; activos {sorted(req_a-set(a.columns))}')
    if not {'INSTALADO','DE BAJA','EN STOCK'}.issubset({clean(v).upper() for v in a['Estado']}):
        raise ValueError('La sincronización general requiere el maestro TOTAL (instalados, bajas y stock). Usá Actualizar depósitos para los listados parciales.')
    clients = defaultdict(set); localities = defaultdict(set)
    for r in c.to_dict('records'):
        k = code(r['Cliente']); n = clean(r['Nombre de fantasia'])
        if k:
            clients[k].add(n)
            loc=clean(r['Descripcion localidad']).upper()
            if loc: localities[k].add(loc)
    client_rows = [(k, next(iter(v)) if len(v)==1 else '', len(v)!=1 or not any(v), unique_metadata(localities[k], 'LOCALIDAD INCONSISTENTE')) for k,v in sorted(clients.items())]
    assets = defaultdict(set); materials = defaultdict(set); skipped = 0
    for r in a.to_dict('records'):
        k = asset_code(r['Numero de Activo'])
        if not k: skipped += 1; continue
        material=clean(r.get('Tipo de Material', '')).upper()
        if material: materials[k].add(material)
        assets[k].add((clean(r['Articulo']), clean(r['Numero de Serie']), clean(r['Descripcion Articulo']), code(r['Cliente']), clean(r['Estado']).upper()))
    asset_rows=[]
    for k, variants in sorted(assets.items()):
        records = sorted(variants)
        sku, serial, desc, client, state = records[0]
        conflict = len(records)>1 or state not in STATES or not sku or not serial or not desc or (state=='INSTALADO' and not client)
        if len(records)>1:
            # No seleccionar arbitrariamente un estado o cliente en conflicto.
            sku,serial,desc,client,state = [next(iter(v)) if len(v)==1 else '' for v in (set(x[i] for x in records) for i in range(5))]
        asset_rows.append((k,sku,serial,desc,client,state,conflict,[list(v) for v in records],unique_metadata(materials[k], 'TIPO INCONSISTENTE')))
    if not client_rows or not asset_rows: raise ValueError('Los archivos no pueden estar vacíos.')
    return client_rows, asset_rows, {'filas_clientes':len(c),'filas_activos':len(a),'clientes':len(client_rows),'activos':len(asset_rows),'conflictos_clientes':sum(x[2] for x in client_rows),'conflictos_activos':sum(x[6] for x in asset_rows),'sin_activo':skipped}

def validate_asset(a):
    if not a or not a['available']: return 'Equipo no encontrado en el maestro vigente.'
    if a['conflict']: return 'Inconsistencia en el maestro. Consultar al administrador.'
    if a['state']=='DE BAJA': return 'Equipo dado de baja. No puede agregarse al carrito.'
    if a['state'] not in ('INSTALADO','EN STOCK'): return 'Estado no reconocido.'
    return None

def decode_qr(data):
    import cv2, numpy as np
    img=cv2.imdecode(np.frombuffer(data,np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None: return ''
    detector=cv2.QRCodeDetector()
    value,_,_=detector.detectAndDecode(img)
    if not value:
        value,_,_=detector.detectAndDecode(cv2.copyMakeBorder(img,20,20,20,20,cv2.BORDER_CONSTANT,value=255))
    return value.strip()

def request_pdf(header, rows):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.pagesizes import A4, landscape
    from zoneinfo import ZoneInfo
    b=BytesIO(); styles=getSampleStyleSheet()
    navy=colors.HexColor('#16416c'); small=ParagraphStyle('small',parent=styles['Normal'],fontSize=8,leading=10,wordWrap='CJK')
    def p(v): return Paragraph(escape(str(v or '—')),small)
    doc=SimpleDocTemplate(b,pagesize=landscape(A4),rightMargin=30,leftMargin=30,topMargin=35,bottomMargin=35)
    ts=header['created_at'].astimezone(ZoneInfo('America/Argentina/Catamarca')).strftime('%d/%m/%Y %H:%M')
    story=[Paragraph('DDV | Solicitud de movimientos EDF',styles['Title']),Paragraph(f"Solicitud N.º {header['id']:06d} · {ts} · {escape(header['username'])}",styles['Normal']),Spacer(1,12)]
    story.append(Paragraph(' · '.join(f'{op}: {sum(r["operation"]==op for r in rows)}' for op in OPS)+f' · Total: {len(rows)}',styles['Heading3']))
    for op in OPS:
        group=[r for r in rows if r['operation']==op]
        if not group: continue
        story.append(Paragraph(f'{op.upper()} — {len(group)}',styles['Heading2']))
        data=[[p(v) for v in ('SKU','Descripción','N.º serie','N.º activo','Estado ERP','Cliente informado')]]
        for r in group:
            data.append([p(r.get(k)) for k in ('sku','description','serial','asset_id','state','entered_label')])
        t=Table(data,colWidths=[58,216,90,112,85,204],repeatRows=1,hAlign='LEFT')
        t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e1eaf2')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#c8d0da')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#f5f7fa')]),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)])); story += [t,Spacer(1,12)]
    story.append(Paragraph('Solicitud administrativa. No acredita ejecución del movimiento en el ERP.',styles['Italic']))
    def footer(canvas,doc):
        canvas.setFont('Helvetica',8); canvas.setFillColor(navy); canvas.drawRightString(810,19,f'Página {doc.page}')
    doc.build(story,onFirstPage=footer,onLaterPages=footer); return b.getvalue()

def labels_pdf(rows, grouped=False):
    import qrcode
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.lib.units import mm
    b=BytesIO(); pdf=canvas.Canvas(b,pagesize=A4)
    if grouped:
        from itertools import groupby
        key=lambda r:(r.get('material') or 'SIN CLASIFICAR',r.get('locality') or 'SIN LOCALIDAD')
        groups=[(k,list(v)) for k,v in groupby(sorted(rows,key=lambda r:(*key(r),r['asset_id'])),key=key)]
    else: groups=[(None,rows)]
    first_page=True
    for group,items in groups:
        for i,r in enumerate(items):
            if i%18==0:
                if not first_page: pdf.showPage()
                first_page=False
                if group:
                    pdf.setFont('Helvetica-Bold',9)
                    pdf.drawString(8*mm,290*mm,f'{group[0]} | {group[1]}'[:100])
            j=i%18; x=(8+(j%3)*65)*mm; y=(285-(j//3)*45)*mm
            pdf.roundRect(x,y-41*mm,62*mm,41*mm,3*mm)
            img=qrcode.make('EDF:'+r['asset_id']).convert('RGB'); pdf.drawImage(ImageReader(img),x+2*mm,y-30*mm,28*mm,28*mm)
            pdf.setFont('Helvetica-Bold',10); pdf.drawString(x+30*mm,y-8*mm,'DDV | EDF')
            pdf.setFont('Helvetica',7); pdf.drawString(x+30*mm,y-15*mm,'SKU: '+r['sku'][:15]); pdf.drawString(x+30*mm,y-21*mm,'SERIE: '+r['serial'][:16]); pdf.setFont('Helvetica-Bold',9); pdf.drawCentredString(x+31*mm,y-36*mm,r['asset_id'])
    pdf.save(); return b.getvalue()
