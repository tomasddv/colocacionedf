import unittest
from io import BytesIO
from datetime import datetime, timezone
import pandas as pd
import qrcode
from core import parse_masters,validate_asset,decode_qr,request_pdf,labels_pdf,code

def excel(rows):
    b=BytesIO(); pd.DataFrame(rows).to_excel(b,index=False); b.seek(0); return b
class Tests(unittest.TestCase):
    def test_import(self):
        c=excel([{'Cliente':'0001','Nombre de fantasia':'Comercio','Descripcion localidad':'TRELEW'},{'Cliente':'1','Nombre de fantasia':'Comercio','Descripcion localidad':'TRELEW'}]); a={'Articulo':'2787','Numero de Serie':'1334047','Numero de Activo':'01-462076-21','Descripcion Articulo':'HELADERA','Cliente':'1','Estado':'INSTALADO'}
        ar=excel([a,a,{**a,'Estado':'DE BAJA','Cliente':''},{**a,'Numero de Activo':'01-000001-21','Estado':'EN STOCK','Cliente':''}]); cr,rows,stats=parse_masters(c,ar)
        self.assertEqual(cr,[('1','Comercio',False,'TRELEW')]); self.assertEqual(stats['activos'],2); self.assertEqual(stats['conflictos_activos'],1); self.assertEqual(rows[1][5],''); self.assertTrue(rows[1][6]); self.assertEqual(code('0005549'),'5549')
    def test_baja(self):
        self.assertIn('dado de baja',validate_asset({'available':True,'conflict':False,'state':'DE BAJA'}))
    def test_qr(self):
        b=BytesIO(); qrcode.make('EDF:01-462076-21').save(b,format='PNG'); self.assertEqual(decode_qr(b.getvalue()),'EDF:01-462076-21')
    def test_pdf(self):
        item={'asset_id':'01-462076-21','sku':'2787','serial':'1334047','description':'HELADERA','state':'INSTALADO','current_label':'1 — Comercio','entered_label':'2 — Otro','reason':'','operation':'Contracomodato'}
        self.assertTrue(request_pdf({'id':1,'created_at':datetime.now(timezone.utc),'username':'supervisor'},[item]).startswith(b'%PDF'))
        self.assertTrue(labels_pdf([item]).startswith(b'%PDF'))
if __name__=='__main__': unittest.main()
