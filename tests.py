"""Перевірки на окремій тимчасовій базі: python -m unittest tests -v."""
import base64
import hashlib
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
import app as site


class SiteTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        site.app.config.update(TESTING=True,DATA=Path(self.temp.name))
        os.environ['OBLIK_ADMIN_PASSWORD']='TestPassword123'
        site.ATTEMPTS.clear()
        site.initialize()
        self.client=site.app.test_client()
        self.login()

    def tearDown(self):
        self.temp.cleanup()

    def post(self,url,data=None,**kwargs):
        with self.client.session_transaction() as session:
            token=session['csrf']
        return self.client.post(url,data={'csrf':token,**(data or {})},**kwargs)

    def login(self,username='admin',password='TestPassword123'):
        self.client.get('/login')
        response=self.post('/login',{'username':username,'password':password})
        self.assertEqual(response.status_code,302)

    def rows(self,table):
        with site.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM '+table)]

    def new_unit(self,code='А99991',category=1):
        response=self.post('/edit/unit?category='+str(category),{'category_id':str(category),'code':code,'city':'Тест','address':'Тестова адреса','description':''})
        self.assertEqual(response.status_code,302,response.get_data(as_text=True))
        return next(r['id'] for r in self.rows('units') if r['code']==code)

    def new_model(self,unit,name='Новий літак',category=1):
        response=self.post(f'/edit/model?unit={unit}&category={category}',{'category_id':str(category),'brand':'Тест','name':name,'type':'Транспорт','description':''})
        self.assertEqual(response.status_code,302,response.get_data(as_text=True))
        return next(r['id'] for r in self.rows('models') if r['name']==name)

    def asset(self,unit,model,number='TEST-001'):
        return dict(unit_id=str(unit),model_id=str(model),number=number,vin='VIN-'+number,year='2020',mileage='0',condition='Справна',location='У частині',destination='',notes='Тест')

    def test_01_demo_and_pages(self):
        self.assertEqual([len(self.rows(t)) for t in ['units','models','equipment']],[9,33,96])
        for url in ['/','/units','/units?category=1','/units/1?category=8','/units/1/models/33','/equipment/96','/search','/edit/unit','/edit/model?unit=9','/edit/equipment?unit=9']:
            with self.subTest(url=url):self.assertEqual(self.client.get(url).status_code,200)
        html=self.client.get('/units/1?category=8').get_data(as_text=True)
        self.assertIn('Ford Transit Mk8',html)
        self.assertNotIn('Ford Ranger Double Cab',html)
        self.assertNotIn('<script',html)

    def test_02_category_unit_model_equipment_flow(self):
        unit=self.new_unit()
        self.assertIn('А99991',self.client.get('/units?category=1').get_data(as_text=True))
        self.assertNotIn('А99991',self.client.get('/units?category=8').get_data(as_text=True))
        model=self.new_model(unit)
        self.assertIn('Новий літак',self.client.get(f'/units/{unit}?category=1').get_data(as_text=True))
        body=self.asset(unit,model)
        result=self.post(f'/edit/equipment?unit={unit}&category=1&model={model}',body)
        self.assertEqual(result.status_code,302)
        detail=self.client.get(result.location).get_data(as_text=True)
        self.assertIn('TEST-001',detail)
        self.assertIn('<dd>0</dd>',detail)
        item=next(x for x in self.rows('equipment') if x['number']=='TEST-001')
        body.update(mileage='150',condition='Пошкоджена',location='У ремонті')
        self.assertEqual(self.post('/edit/equipment/'+str(item['id']),body).status_code,302)
        self.assertEqual(len([h for h in self.rows('history') if h['equipment_id']==item['id']]),2)
        site.initialize()
        self.assertIn(unit,[u['id'] for u in self.rows('units')])

    def test_03_edit_unit_and_model(self):
        unit=self.new_unit();model=self.new_model(unit)
        response=self.post(f'/edit/unit/{unit}?category=1',dict(category_id='1',code='А99991',city='Нове місто',address='Адреса',description='Опис'))
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.post(f'/edit/model/{model}?unit={unit}&category=1',dict(category_id='1',brand='Тест',name='Змінена модель',type='Літак',description='Опис')).status_code,302)
        self.assertIn('Змінена модель',self.client.get(f'/units/{unit}').get_data(as_text=True))

    def test_04_shared_model_and_scoped_deletion(self):
        a=self.new_unit();b=self.new_unit('А99992')
        model=self.new_model(a);self.assertEqual(self.new_model(b),model)
        for i,unit in enumerate([a,b]):
            self.assertEqual(self.post(f'/edit/equipment?unit={unit}&category=1',self.asset(unit,model,'SHARED-'+str(i))).status_code,302)
        self.assertEqual(self.client.get(f'/delete/model/{model}?unit={a}').status_code,200)
        self.assertEqual(len(self.rows('equipment')),98)
        self.assertEqual(self.post(f'/delete/model/{model}?unit={a}').status_code,302)
        self.assertIn(model,[m['id'] for m in self.rows('models')])
        self.assertEqual(len([e for e in self.rows('equipment') if e['model_id']==model]),1)
        self.assertNotIn({'unit_id':a,'model_id':model},self.rows('unit_models'))

    def test_05_unit_cascade_and_other_parts(self):
        unit=self.new_unit();model=self.new_model(unit)
        self.post(f'/edit/equipment?unit={unit}',self.asset(unit,model))
        self.assertEqual(self.post('/delete/unit/'+str(unit)).status_code,302)
        self.assertEqual([len(self.rows(t)) for t in ['units','models','equipment','history']],[9,33,96,0])
        site.initialize()
        self.assertNotIn(unit,[u['id'] for u in self.rows('units')])
        with site.connect() as db:self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_06_equipment_delete_and_empty_records(self):
        unit=self.new_unit();model=self.new_model(unit)
        response=self.post(f'/edit/equipment?unit={unit}',self.asset(unit,model))
        item_id=int(response.location.rsplit('/',1)[1])
        self.assertEqual(self.post('/delete/equipment/'+str(item_id)).status_code,302)
        self.assertIn(model,[m['id'] for m in self.rows('models')])
        self.assertEqual(len(self.rows('history')),0)
        self.assertEqual(self.post(f'/delete/model/{model}?unit={unit}').status_code,302)
        self.assertEqual(self.post('/delete/unit/'+str(unit)).status_code,302)

    def test_07_validation_and_duplicate_rollback(self):
        unit=self.new_unit();model=self.new_model(unit)
        body=self.asset(unit,model)
        for key,value in [('year','1899'),('mileage','-1'),('vin',''),('location','Невідомо'),('condition','Невідомо')]:
            with self.subTest(key=key):self.assertEqual(self.post(f'/edit/equipment?unit={unit}',{**body,key:value}).status_code,400)
        self.assertEqual(self.post(f'/edit/equipment?unit={unit}',{**body,'location':'У дорозі до частини'}).status_code,400)
        self.assertEqual(self.post(f'/edit/equipment?unit={unit}&category=8',body).status_code,400)
        self.assertEqual(self.post(f'/edit/equipment?unit={unit}',body).status_code,302)
        self.assertEqual(self.post(f'/edit/equipment?unit={unit}',body).status_code,400)
        self.assertEqual(len([e for e in self.rows('equipment') if e['unit_id']==unit]),1)

    def test_08_auth_csrf_and_viewer(self):
        self.assertEqual(self.client.post('/delete/unit/1',data={'csrf':'bad'}).status_code,400)
        with site.connect() as db:
            db.execute('INSERT INTO users(username,name,password_hash,role) VALUES (?,?,?,?)',('reader','Читач',site.generate_password_hash('ReaderPass123',method='pbkdf2:sha256'),'viewer'))
        self.post('/logout');self.login('reader','ReaderPass123')
        self.assertEqual(self.client.get('/').status_code,200)
        self.assertEqual(self.client.get('/edit/unit').status_code,403)
        self.assertEqual(self.post('/delete/unit/1').status_code,403)
        self.post('/logout')
        self.assertEqual(self.client.get('/units').status_code,302)
        self.assertEqual(self.client.get('/uploads/anything.png').status_code,302)

    def test_09_photo_upload_and_preservation(self):
        unit=self.new_unit();model=self.new_model(unit)
        png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD1sAAAAASUVORK5CYII=')
        body=self.asset(unit,model)
        response=self.post(f'/edit/equipment?unit={unit}',{**body,'photo':(BytesIO(png),'picture.png')})
        self.assertEqual(response.status_code,302)
        item=next(e for e in self.rows('equipment') if e['unit_id']==unit)
        with self.client.get(item['photo']) as response:
            self.assertEqual(response.data,png)
        self.assertEqual(self.post('/edit/equipment/'+str(item['id']),body).status_code,302)
        self.assertEqual(next(e for e in self.rows('equipment') if e['id']==item['id'])['photo'],item['photo'])
        self.assertEqual(self.post(f'/edit/equipment?unit={unit}',{**self.asset(unit,model,'BAD'),'photo':(BytesIO(b'<svg/>'),'bad.svg')}).status_code,400)

    def test_10_search_and_escaping(self):
        self.assertIn('Hilux',self.client.get('/search?q=hilux').get_data(as_text=True))
        unit=self.new_unit();model=self.new_model(unit,'УнікальнийЛітак')
        self.post(f'/edit/equipment?unit={unit}',self.asset(unit,model))
        self.assertIn('TEST-001',self.client.get('/search?q=унікальнийлітак').get_data(as_text=True))
        with site.connect() as db:db.execute('UPDATE units SET description=? WHERE id=?',('<script>alert(1)</script>',unit))
        self.assertNotIn('<script>alert',self.client.get('/units/'+str(unit)).get_data(as_text=True))
        self.assertEqual(self.client.get('/equipment/999999').status_code,404)
        self.assertEqual(self.client.get('/units/1/models/22').status_code,404)

    def test_11_legacy_password_and_existing_database(self):
        salt='ab'*16
        encoded=salt+':'+hashlib.pbkdf2_hmac('sha256',b'OldPass123',salt.encode(),260000).hex()
        with site.connect() as db:db.execute("UPDATE users SET password_hash=? WHERE username='admin'",(encoded,))
        site.initialize();self.post('/logout');self.login(password='OldPass123')
        self.assertEqual(self.client.get('/').status_code,200)
        self.post('/delete/model/6')
        site.initialize()
        self.assertNotIn(6,[m['id'] for m in self.rows('models')])

    def test_12_transaction_rollback(self):
        unit=self.new_unit();model=self.new_model(unit)
        self.post(f'/edit/equipment?unit={unit}',self.asset(unit,model))
        with site.connect() as db:db.execute("CREATE TRIGGER reject_delete BEFORE DELETE ON units BEGIN SELECT RAISE(ABORT,'rollback'); END")
        self.assertEqual(self.post('/delete/unit/'+str(unit)).status_code,400)
        self.assertIn(unit,[u['id'] for u in self.rows('units')])
        self.assertEqual(len(self.rows('history')),1)
        self.assertEqual(len(self.rows('equipment')),97)


    def test_13_all_model_images(self):
        for model in self.rows('models'):
            self.assertTrue((site.ROOT/model['photo'].lstrip('/')).is_file(),model['name'])
            with self.client.get(model['photo']) as response:
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.mimetype,'image/png')
                self.assertGreater(response.content_length,1000)
        self.assertIn('logo.png',self.client.get('/').get_data(as_text=True))

if __name__=='__main__':
    unittest.main(verbosity=2)
