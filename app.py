"""Облік військової техніки: Flask, SQLite та звичайні HTML-форми."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from datetime import timedelta
from flask import Flask, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parent
app = Flask(__name__)
app.config.update(DATA=Path(os.environ.get('OBLIK_DATA', ROOT / 'data')),
                  MAX_CONTENT_LENGTH=3*1024*1024, PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
CONDITIONS = ['Справна', 'Пошкоджена']
LOCATIONS = ['У частині', 'На позиції', 'У дорозі до частини', 'У дорозі до позиції', 'У ремонті']
TABLES = {'unit':'units', 'model':'models', 'equipment':'equipment'}
LABELS = dict(code='Номер частини', city='Місто', address='Адреса', description='Опис',
              category_id='Категорія', brand='Виробник', name='Модель', type='Тип техніки',
              unit_id='Військова частина', model_id='Модель', number='Обліковий номер',
              vin='VIN / заводський номер', year='Рік випуску', mileage='Пробіг, км',
              condition='Технічний стан', location='Місце обліку', destination='Пункт призначення', notes='Примітки')
FIELDS = {'unit':['category_id','code','city','address','description'],
          'model':['category_id','brand','name','type','description'],
          'equipment':['unit_id','model_id','number','vin','year','mileage','condition','location','destination','notes']}
ATTEMPTS = {}


def connect():
    db = sqlite3.connect(Path(app.config['DATA']) / 'oblik.sqlite3', timeout=15)
    db.row_factory = sqlite3.Row
    db.create_function('casefold',1,lambda value:str(value or '').casefold(),deterministic=True)
    db.execute('PRAGMA foreign_keys=ON')
    return db


def initialize():
    directory = Path(app.config['DATA'])
    (directory / 'uploads').mkdir(parents=True, exist_ok=True)
    key = directory / 'secret.key'
    if not key.exists():
        key.write_text(secrets.token_hex(32))
    app.secret_key = key.read_text().strip()
    with connect() as db:
        db.executescript((ROOT / 'schema.sql').read_text())
        if 'active' not in [r['name'] for r in db.execute('PRAGMA table_info(users)')]:
            db.execute('ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
        if not db.execute('SELECT 1 FROM categories').fetchone():
            for table, rows in json.loads((ROOT / 'seed.json').read_text()).items():
                for row in rows:
                    db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
        if not db.execute('SELECT 1 FROM users').fetchone():
            password = os.environ.get('OBLIK_ADMIN_PASSWORD') or secrets.token_urlsafe(12)
            db.execute('INSERT INTO users(username,name,password_hash,role) VALUES (?,?,?,?)',
                       ('admin','Адміністратор',generate_password_hash(password, method='pbkdf2:sha256'),'admin'))
            print('Перший вхід: admin / '+password, flush=True)
        db.execute('INSERT OR IGNORE INTO unit_models SELECT DISTINCT unit_id,model_id FROM equipment')
        db.execute('INSERT OR IGNORE INTO unit_categories SELECT DISTINCT e.unit_id,m.category_id FROM equipment e JOIN models m ON m.id=e.model_id')


@app.before_request
def authorize():
    g.db = connect()
    g.user = g.db.execute('SELECT * FROM users WHERE id=? AND active=1', (session.get('uid'),)).fetchone()
    session.setdefault('csrf', secrets.token_urlsafe(24))
    if request.endpoint != 'static' and request.endpoint != 'login' and not g.user:
        return redirect(url_for('login'))
    if request.method == 'POST':
        if not hmac.compare_digest(request.form.get('csrf',''), session['csrf']):
            abort(400, 'Оновіть сторінку та повторіть дію.')
        if request.endpoint not in ('login','logout') and g.user['role'] != 'admin':
            abort(403, 'Редагування доступне лише адміністратору.')


@app.teardown_request
def close_db(error=None):
    if 'db' in g:
        g.db.close()


@app.context_processor
def common():
    return dict(labels=LABELS, admin=bool(g.user and g.user['role']=='admin'))


def one(table, record_id):
    row = g.db.execute('SELECT * FROM '+table+' WHERE id=?', (record_id,)).fetchone()
    if not row:
        abort(404, 'Запис не знайдено.')
    return row


def legacy_password(password, encoded):
    if encoded.count(':') == 1:
        salt, expected = encoded.split(':')
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 260000).hex()
        return hmac.compare_digest(actual, expected)
    return check_password_hash(encoded, password)


@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        now = time.monotonic()
        attempts = ATTEMPTS.setdefault(request.remote_addr, [])
        attempts[:] = [t for t in attempts if now-t<300]
        if len(attempts)>=10:
            abort(429, 'Забагато спроб. Спробуйте через 5 хвилин.')
        user = g.db.execute('SELECT * FROM users WHERE username=? AND active=1', (request.form.get('username',''),)).fetchone()
        if user and legacy_password(request.form.get('password',''), user['password_hash']):
            session.clear()
            session.update(uid=user['id'], csrf=secrets.token_urlsafe(24))
            session.permanent = True
            attempts.clear()
            return redirect(url_for('home'))
        attempts.append(now)
        flash('Неправильний логін або пароль.')
    return render_template('login.html',title='Вхід до системи',back=None)


@app.post('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.get('/')
def home():
    categories = g.db.execute('''SELECT c.*,COUNT(e.id) AS total,COUNT(DISTINCT m.id) AS models
        FROM categories c LEFT JOIN models m ON m.category_id=c.id
        LEFT JOIN equipment e ON e.model_id=m.id GROUP BY c.id''').fetchall()
    photos = ['aviation.webp','naval.jpg','tanks.avif','armored.jpg','air-defense.jpg','artillery.jpg','engineering.webp','vehicles.webp']
    return render_template('page.html', page='home', title='Облік та контроль техніки', categories=categories, photos=photos, back=None)


@app.get('/units')
def units():
    category = request.args.get('category', type=int)
    rows = g.db.execute('''SELECT u.*,COUNT(DISTINCT e.id) AS total FROM units u
        LEFT JOIN equipment e ON e.unit_id=u.id AND (? IS NULL OR e.model_id IN (SELECT id FROM models WHERE category_id=?))
        WHERE ? IS NULL OR EXISTS(SELECT 1 FROM unit_categories uc WHERE uc.unit_id=u.id AND uc.category_id=?)
        GROUP BY u.id ORDER BY u.code''', (category,category,category,category)).fetchall()
    return render_template('page.html', page='units', title=one('categories',category)['name'] if category else 'Військові частини', units=rows, category=category, back=url_for('home'))


def unit_models(unit_id, category=None):
    return g.db.execute('''SELECT m.*,COUNT(e.id) AS total FROM unit_models um JOIN models m ON m.id=um.model_id
        LEFT JOIN equipment e ON e.model_id=m.id AND e.unit_id=um.unit_id
        WHERE um.unit_id=? AND (? IS NULL OR m.category_id=?) GROUP BY m.id ORDER BY m.brand,m.name''', (unit_id,category,category)).fetchall()


@app.get('/units/<int:record_id>')
def unit(record_id):
    row = one('units',record_id)
    category = request.args.get('category',type=int)
    assigned=g.db.execute('SELECT category_id FROM unit_categories WHERE unit_id=?',(record_id,)).fetchall()
    if category is None and len(assigned)==1:
        category=assigned[0][0]
    return render_template('page.html', page='unit', title='Військова частина '+row['code'], record=row,
                           models=unit_models(record_id,category), category=category, back=url_for('units',category=category))


def equipment_rows(unit_id=None, model_id=None, filters=None):
    where, args = [], []
    for key,value in [('e.unit_id',unit_id),('e.model_id',model_id)]:
        if value:
            where.append(key+'=?');args.append(value)
    filters = filters or {}
    for key,column in [('unit','e.unit_id'),('condition','e.condition'),('location','e.location')]:
        if filters.get(key):
            where.append(column+'=?');args.append(filters[key])
    if filters.get('q'):
        where.append("instr(casefold(e.number||' '||e.vin||' '||m.brand||' '||m.name||' '||u.code),casefold(?))>0")
        args.append(filters['q'].strip())
    return g.db.execute('''SELECT e.*,m.brand,m.name AS model_name,m.photo AS model_photo,u.code AS unit_code
        FROM equipment e JOIN models m ON m.id=e.model_id JOIN units u ON u.id=e.unit_id'''+
        (' WHERE '+' AND '.join(where) if where else '')+' ORDER BY e.id DESC', args).fetchall()


@app.get('/units/<int:unit_id>/models/<int:record_id>')
def model(unit_id,record_id):
    part, row = one('units',unit_id), one('models',record_id)
    if not g.db.execute('SELECT 1 FROM unit_models WHERE unit_id=? AND model_id=?',(unit_id,record_id)).fetchone():
        abort(404, 'Ця модель не належить частині.')
    return render_template('page.html', page='model', title=row['brand']+' '+row['name'], record=row, part=part,
                           rows=equipment_rows(unit_id,record_id), back=url_for('unit',record_id=unit_id,category=row['category_id']))


@app.get('/equipment/<int:record_id>')
def equipment(record_id):
    row = one('equipment',record_id)
    history = g.db.execute('SELECT h.*,u.name FROM history h LEFT JOIN users u ON u.id=h.user_id WHERE equipment_id=? ORDER BY h.id DESC',(record_id,)).fetchall()
    return render_template('page.html', page='equipment', title='Облікова картка '+row['number'], record=row,
        part=one('units',row['unit_id']), vehicle=one('models',row['model_id']), history=history,
        back=url_for('model',unit_id=row['unit_id'],record_id=row['model_id']))


@app.get('/search')
def search():
    return render_template('page.html',page='search',title='Пошук техніки',rows=equipment_rows(filters=request.args),
                           units=g.db.execute('SELECT * FROM units ORDER BY code').fetchall(),conditions=CONDITIONS,locations=LOCATIONS,back=url_for('home'))


def integer(value, minimum=1, maximum=2147483647):
    try:
        number = int(value)
        if str(number)!=str(value).strip() or not minimum<=number<=maximum:
            raise ValueError()
        return number
    except (ValueError,TypeError):
        raise ValueError('Перевірте числові поля.')


def photo(previous=''):
    file = request.files.get('photo')
    if not file or not file.filename:
        return previous
    raw = file.read(2*1024*1024+1)
    suffix = '.png' if raw.startswith(b'\x89PNG\r\n\x1a\n') else '.jpg' if raw.startswith(b'\xff\xd8\xff') else None
    if not suffix or len(raw)>2*1024*1024:
        raise ValueError('Фото: PNG або JPEG, не більше 2 МБ.')
    name = secrets.token_hex(16)+suffix
    (Path(app.config['DATA'])/'uploads'/name).write_bytes(raw)
    return '/uploads/'+name


@app.route('/edit/<kind>', defaults={'record_id':None}, methods=['GET','POST'])
@app.route('/edit/<kind>/<int:record_id>', methods=['GET','POST'])
def edit(kind,record_id):
    if kind not in TABLES:
        abort(404)
    if g.user['role']!='admin':
        abort(403)
    old = dict(one(TABLES[kind],record_id)) if record_id else {}
    unit_id = request.args.get('unit',type=int)
    category = request.args.get('category',type=int)
    if unit_id:
        one('units',unit_id)
        assigned=g.db.execute('SELECT category_id FROM unit_categories WHERE unit_id=?',(unit_id,)).fetchall()
        if category is None and len(assigned)==1:
            category=assigned[0][0]
    values = dict(old) if request.method=='GET' else request.form.to_dict()
    assigned=g.db.execute('SELECT category_id FROM unit_categories WHERE unit_id=?',(record_id,)).fetchone() if kind=='unit' and old else None
    values.setdefault('category_id',category or (assigned[0] if assigned else 1))
    values.setdefault('unit_id',unit_id or '')
    values.setdefault('model_id',request.args.get('model',''))
    values.setdefault('year',time.localtime().tm_year)
    values.setdefault('mileage',0)
    values.setdefault('condition',CONDITIONS[0]);values.setdefault('location',LOCATIONS[0])
    models = g.db.execute('SELECT * FROM models WHERE ? IS NULL OR category_id=? ORDER BY brand,name',(category,category)).fetchall()
    choices = {'category_id':[(x['id'],x['name']) for x in g.db.execute('SELECT * FROM categories WHERE ? IS NULL OR id=?',(category,category))],
               'unit_id':[(x['id'],x['code']) for x in g.db.execute('SELECT * FROM units WHERE ? IS NULL OR id=?',(unit_id,unit_id))],
               'model_id':[(x['id'],x['brand']+' '+x['name']) for x in models],
               'condition':[(x,x) for x in CONDITIONS], 'location':[(x,x) for x in LOCATIONS]}
    back = url_for('unit',record_id=unit_id,category=category) if unit_id else url_for('units',category=category) if kind=='unit' else url_for('home')
    error, status = None, 200
    if request.method=='POST':
        try:
            fields = {key:values.get(key,'').strip() for key in FIELDS[kind]}
            for key,value in fields.items():
                if key not in ('description','notes','destination') and not value:
                    raise ValueError('Заповніть поле «'+LABELS[key]+'».')
                if len(value)>(3000 if key in ('description','notes') else 200):
                    raise ValueError('Занадто довге поле «'+LABELS[key]+'».')
                if key.endswith('_id') or key in ('year','mileage'):
                    fields[key]=integer(value,0 if key=='mileage' else 1900 if key=='year' else 1,2100 if key=='year' else 2147483647)
            if kind=='unit':
                fields['code']=fields['code'].upper().replace('A','А')
                if not re.fullmatch(r'А[0-9]{5}',fields['code']):
                    raise ValueError('Номер частини: А та п’ять цифр, наприклад А28745.')
                category_id=fields.pop('category_id')
                if category and category_id!=category:
                    raise ValueError('Оберіть поточну категорію.')
                one('categories',category_id)
            if kind=='model' and category and fields['category_id']!=category:
                raise ValueError('Модель повинна належати поточній категорії.')
            if kind=='equipment':
                vehicle=one('models',fields['model_id'])
                if (category and vehicle['category_id']!=category) or (unit_id and fields['unit_id']!=unit_id):
                    raise ValueError('Оберіть модель і частину поточної категорії.')
                if fields['condition'] not in CONDITIONS or fields['location'] not in LOCATIONS:
                    raise ValueError('Оберіть стан і місце обліку зі списку.')
                if fields['location'].startswith('У дорозі') and not fields['destination']:
                    raise ValueError('Для техніки в дорозі вкажіть пункт призначення.')
                fields['number']=fields['number'].upper();fields['vin']=fields['vin'].upper()
            existing = g.db.execute('SELECT id FROM models WHERE category_id=? AND brand=? AND name=?',
                (fields['category_id'],fields['brand'],fields['name'])).fetchone() if kind=='model' and not record_id and unit_id else None
            if existing:
                record_id=existing['id']
            else:
                if kind in ('model','equipment'):
                    fields['photo']=photo(old.get('photo',''))
                if record_id:
                    g.db.execute('UPDATE '+TABLES[kind]+' SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),record_id))
                else:
                    record_id=g.db.execute('INSERT INTO '+TABLES[kind]+' ('+','.join(fields)+') VALUES ('+','.join('?' for _ in fields)+')',tuple(fields.values())).lastrowid
            if kind=='unit':
                g.db.execute('INSERT OR IGNORE INTO unit_categories VALUES (?,?)',(record_id,category_id))
                next_url=url_for('unit',record_id=record_id,category=category_id)
            elif kind=='model':
                if unit_id:
                    g.db.execute('INSERT OR IGNORE INTO unit_models VALUES (?,?)',(unit_id,record_id))
                    g.db.execute('INSERT OR IGNORE INTO unit_categories VALUES (?,?)',(unit_id,fields['category_id']))
                next_url=url_for('model',unit_id=unit_id,record_id=record_id) if unit_id else url_for('units',category=fields['category_id'])
            else:
                g.db.execute('INSERT OR IGNORE INTO unit_models VALUES (?,?)',(fields['unit_id'],fields['model_id']))
                g.db.execute('INSERT OR IGNORE INTO unit_categories VALUES (?,?)',(fields['unit_id'],vehicle['category_id']))
                changes=[LABELS.get(k,'Фото')+': '+str(old.get(k,''))+' → '+str(v) for k,v in fields.items() if old and old.get(k)!=v]
                g.db.execute('UPDATE equipment SET updated_at=CURRENT_TIMESTAMP WHERE id=?',(record_id,))
                g.db.execute('INSERT INTO history(equipment_id,user_id,details) VALUES (?,?,?)',
                    (record_id,g.user['id'],'; '.join(changes) or ('Оновлено картку.' if old else 'Створено облікову картку.')))
                next_url=url_for('equipment',record_id=record_id)
            g.db.commit();flash('Зміни збережено.')
            return redirect(next_url)
        except (ValueError,sqlite3.IntegrityError) as exc:
            g.db.rollback()
            error=str(exc) if isinstance(exc,ValueError) else 'Такий номер, VIN або модель уже існує. Перевірте дані.'
            status=400
    return render_template('form.html',title=('Редагувати' if old else 'Додати')+': '+{'unit':'частину','model':'модель','equipment':'одиницю техніки'}[kind],
                           fields=FIELDS[kind],values=values,choices=choices,kind=kind,error=error,back=back),status


@app.get('/uploads/<path:filename>')
def uploaded(filename):
    return send_from_directory(Path(app.config['DATA'])/'uploads', filename)


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(429)
def error_page(error):
    return render_template('error.html',title='Не вдалося виконати дію',message=error.description,back=url_for('home')),error.code


def delete_records(db, kind, record_id, unit_id=None):
    table = {'unit': 'units', 'model': 'models', 'equipment': 'equipment'}.get(kind)
    if not table or not db.execute('SELECT 1 FROM '+table+' WHERE id=?', (record_id,)).fetchone():
        raise ValueError('Запис не знайдено. Оновіть сторінку.')
    if kind == 'model' and unit_id is not None:
        if not db.execute('SELECT 1 FROM units WHERE id=?', (unit_id,)).fetchone():
            raise ValueError('Частину не знайдено.')
        if not db.execute('SELECT 1 FROM unit_models WHERE unit_id=? AND model_id=? UNION SELECT 1 FROM equipment WHERE unit_id=? AND model_id=?',
                          (unit_id, record_id, unit_id, record_id)).fetchone():
            raise ValueError('Ця модель не належить вибраній частині.')
    where, args = {'unit': ('unit_id=?', [record_id]),
                   'model': ('model_id=?', [record_id]),
                   'equipment': ('id=?', [record_id])}[kind]
    if kind == 'model' and unit_id is not None:
        where += ' AND unit_id=?'
        args.append(unit_id)
    candidates = [record_id] if kind == 'model' else []
    if kind == 'unit':
        candidates = [r[0] for r in db.execute('''SELECT model_id FROM unit_models WHERE unit_id=?
                         UNION SELECT model_id FROM equipment WHERE unit_id=?''', (record_id, record_id))]
    counts = {'equipment': db.execute('SELECT COUNT(*) FROM equipment WHERE '+where, args).fetchone()[0]}
    counts['history'] = db.execute('DELETE FROM history WHERE equipment_id IN (SELECT id FROM equipment WHERE '+where+')', args).rowcount
    db.execute('DELETE FROM equipment WHERE '+where, args)
    if kind == 'unit':
        db.execute('DELETE FROM unit_models WHERE unit_id=?', (record_id,))
        db.execute('DELETE FROM unit_categories WHERE unit_id=?', (record_id,))
        db.execute('DELETE FROM units WHERE id=?', (record_id,))
    elif kind == 'model':
        sql = 'DELETE FROM unit_models WHERE model_id=?'
        db.execute(sql + (' AND unit_id=?' if unit_id is not None else ''),
                   (record_id, unit_id) if unit_id is not None else (record_id,))
    counts['models'] = 0
    for model_id in candidates:
        counts['models'] += db.execute('''DELETE FROM models WHERE id=?
            AND NOT EXISTS (SELECT 1 FROM unit_models WHERE model_id=?)
            AND NOT EXISTS (SELECT 1 FROM equipment WHERE model_id=?)''', (model_id, model_id, model_id)).rowcount
    return counts


@app.route('/delete/<kind>/<int:record_id>',methods=['GET','POST'])
def delete(kind,record_id):
    if kind not in TABLES:
        abort(404)
    if g.user['role']!='admin':
        abort(403)
    row=one(TABLES[kind],record_id)
    unit_id=request.args.get('unit',type=int) if kind=='model' else None
    if unit_id and not g.db.execute('SELECT 1 FROM unit_models WHERE unit_id=? AND model_id=?',(unit_id,record_id)).fetchone():
        abort(404,'Модель не належить цій частині.')
    rows=equipment_rows(record_id) if kind=='unit' else equipment_rows(unit_id,record_id) if kind=='model' else [row]
    back=url_for('unit',record_id=record_id) if kind=='unit' else url_for('model',unit_id=unit_id,record_id=record_id) if kind=='model' and unit_id else url_for('equipment',record_id=record_id) if kind=='equipment' else url_for('home')
    if request.method=='POST':
        try:
            delete_records(g.db,kind,record_id,unit_id)
            g.db.commit()
        except (ValueError,sqlite3.IntegrityError):
            g.db.rollback();abort(400,'Видалення не виконано. Дані збережені, оновіть сторінку.')
        flash('Запис видалено.')
        return redirect(url_for('units') if kind=='unit' else url_for('unit',record_id=unit_id,category=row['category_id']) if kind=='model' and unit_id else url_for('model',unit_id=row['unit_id'],record_id=row['model_id']) if kind=='equipment' else url_for('home'))
    label=row['code'] if kind=='unit' else row['brand']+' '+row['name'] if kind=='model' else row['number']
    return render_template('confirm.html',title='Видалити «'+label+'»?',kind=kind,count=len(rows),back=back)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description='Облік військової техніки')
    parser.add_argument('--port',type=int,default=8000)
    args=parser.parse_args()
    initialize()
    app.run(host='127.0.0.1',port=args.port,debug=False)
