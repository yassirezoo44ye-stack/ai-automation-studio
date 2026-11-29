"""Order store for a food distributor: public catalog, guest order link, distributor dashboard.

Prices are integer minor units (100 = 1 AED). Payment is collected outside the app
(cash or credit terms agreed with the distributor); an order is a request, not a payment.
"""
import csv
import hashlib
import hmac
import io
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv('STORE_DATABASE', str(ROOT / 'data' / 'store.sqlite3')))
SETUP = Path(os.getenv('STORE_SETUP_FILE', str(ROOT / 'data' / 'owner-setup.txt')))
EMIRATES = ('dubai', 'sharjah', 'ajman', 'abu_dhabi', 'umm_al_quwain', 'ras_al_khaimah', 'fujairah')
ORDER_LIMIT = (int(os.getenv('STORE_ORDER_LIMIT', '10')), 600)  # orders per client address per 10 minutes
TRANSITIONS = {
    'pending': {'confirmed', 'cancelled'},
    'confirmed': {'out_for_delivery', 'cancelled'},
    'out_for_delivery': {'delivered'},
    'delivered': set(),
    'cancelled': set(),
}

app = FastAPI(title='Flow Distributor Orders')
app.mount('/assets', StaticFiles(directory=ROOT / 'assets'), name='assets')


def setting(name, default):
    return os.getenv(name, default)


def store_info():
    emirates = [e for e in setting('STORE_EMIRATES', 'dubai,sharjah').split(',') if e in EMIRATES] or ['dubai']
    return {
        'name': setting('STORE_NAME', 'Flow Distributor'),
        'currency': setting('STORE_CURRENCY', 'AED'),
        'emirates': emirates,
        'min_order_total': int(setting('STORE_MIN_ORDER_TOTAL', '0') or 0),
        'order_prefix': re.sub(r'[^A-Z0-9]', '', setting('STORE_ORDER_PREFIX', 'ORD').upper())[:6] or 'ORD',
        'payment': 'on_delivery_or_terms',
        'demo': setting('STORE_DEMO', '0') == '1',
    }


@contextmanager
def database():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def initialize():
    with database() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,admin INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS setup(token TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS secrets(name TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS login_attempts(identity TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS order_attempts(client TEXT NOT NULL,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,sku TEXT NOT NULL DEFAULT '',title TEXT NOT NULL,category TEXT NOT NULL DEFAULT '',unit TEXT NOT NULL,price INTEGER NOT NULL CHECK(price>=0),min_qty INTEGER NOT NULL DEFAULT 1 CHECK(min_qty>=1),active INTEGER NOT NULL DEFAULT 1,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,number INTEGER UNIQUE NOT NULL,customer_name TEXT NOT NULL,business_name TEXT NOT NULL,phone TEXT NOT NULL,emirate TEXT NOT NULL,area TEXT NOT NULL,address TEXT NOT NULL,notes TEXT NOT NULL DEFAULT '',total INTEGER NOT NULL,currency TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',request_id TEXT UNIQUE NOT NULL,fingerprint TEXT NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS order_items(order_id TEXT NOT NULL REFERENCES orders(id),product_id TEXT NOT NULL,sku TEXT NOT NULL,title TEXT NOT NULL,unit TEXT NOT NULL,price INTEGER NOT NULL,quantity INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS orders_created ON orders(created DESC);
        ''')
        if con.execute("SELECT 1 FROM secrets WHERE name='tracking'").fetchone() is None:
            con.execute("INSERT INTO secrets VALUES('tracking',?)", (secrets.token_hex(32),))
        bootstrap = (os.getenv('STORE_ADMIN_EMAIL', '').strip().lower(), os.getenv('STORE_ADMIN_PASSWORD', ''))
        if con.execute('SELECT COUNT(*) FROM users WHERE admin=1').fetchone()[0] == 0 and '@' in bootstrap[0] and len(bootstrap[1]) >= 10:
            # Hosts without shell access (e.g. a demo on a managed platform) create the owner from secrets.
            con.execute('INSERT OR IGNORE INTO users VALUES(?,?,?,1)', (secrets.token_hex(16), bootstrap[0], encode_password(bootstrap[1])))
            con.execute('DELETE FROM setup')
        if con.execute('SELECT COUNT(*) FROM users WHERE admin=1').fetchone()[0] == 0:
            token = secrets.token_urlsafe(32)
            con.execute('DELETE FROM setup')
            con.execute('INSERT INTO setup VALUES(?)', (hashlib.sha256(token.encode()).hexdigest(),))
            SETUP.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(SETUP, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            if hasattr(os, 'fchmod'):
                os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, 'w') as secret_file:
                secret_file.write(token)
            print('Owner setup is ready. Open data/owner-setup.txt on the private host or use Flow store setup.', flush=True)


def encode_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 310000).hex()
    return f'{salt}${digest}'


def valid_password(password, stored):
    salt, digest = stored.split('$')
    return hmac.compare_digest(digest, hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 310000).hex())


def tracking_token(con, order_id):
    key = con.execute("SELECT value FROM secrets WHERE name='tracking'").fetchone()['value']
    return hmac.new(key.encode(), order_id.encode(), hashlib.sha256).hexdigest()[:32]


ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')


def normalize_phone(raw):
    """Return a UAE number as +971XXXXXXXXX, or None. Accepts 05x, +9715x, 009715x, 04/06 landlines."""
    digits = re.sub(r'[\s\-().]', '', raw.translate(ARABIC_DIGITS))
    match = re.fullmatch(r'(?:\+971|00971|971|0)?(5\d{8}|[2-9]\d{7})', digits)
    return f'+971{match.group(1)}' if match else None


def client_address(request: Request):
    # Behind a trusted reverse proxy every request shares the proxy's address; use the forwarded client.
    if os.getenv('STORE_TRUST_PROXY', '0') == '1' and request.headers.get('x-forwarded-for'):
        return request.headers['x-forwarded-for'].split(',')[0].strip()
    return request.client.host if request.client else ''


@app.middleware('http')
async def security(request: Request, call_next):
    # Browser writes must originate from the served store; JSON prevents form CSRF.
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        origin = request.headers.get('origin')
        expected = os.getenv('STORE_PUBLIC_ORIGIN', str(request.base_url).rstrip('/'))
        if request.client and request.client.host in ('127.0.0.1', '::1') and request.headers.get('x-flow-preview-origin'):
            expected = request.headers['x-flow-preview-origin']
        if origin and origin.rstrip('/') != expected.rstrip('/'):
            return Response('Origin rejected', status_code=403)
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            return Response('JSON required', status_code=415)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api/') else 'no-cache'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'self'"
    return response


def identity(request: Request):
    token = request.cookies.get('flow_store_session', '')
    with database() as con:
        row = con.execute('SELECT u.id,u.email,u.admin FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token=? AND s.expires>?', (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
    if row is None:
        raise HTTPException(401, 'Sign in first')
    return dict(row)


def administrator(user=Depends(identity)):
    if not user['admin']:
        raise HTTPException(403, 'Administrator required')
    return user


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)


class SetupInput(Credentials):
    token: str = Field(min_length=32, max_length=200)


class ProductInput(BaseModel):
    sku: str = Field(default='', max_length=40)
    title: str = Field(min_length=1, max_length=160)
    category: str = Field(default='', max_length=60)
    unit: str = Field(min_length=1, max_length=60)
    price: int = Field(ge=0, le=100000000, strict=True)
    min_qty: int = Field(default=1, ge=1, le=10000, strict=True)
    active: bool = True

    @field_validator('sku', 'title', 'category', 'unit')
    @classmethod
    def strip(cls, value):
        return value.strip()


class Item(BaseModel):
    product_id: str = Field(min_length=1, max_length=64)
    quantity: int = Field(ge=1, le=10000, strict=True)


class OrderInput(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=100)
    customer_name: str = Field(min_length=2, max_length=120)
    business_name: str = Field(min_length=2, max_length=160)
    phone: str = Field(min_length=7, max_length=40)
    emirate: str = Field(max_length=30)
    area: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=1000)
    notes: str = Field(default='', max_length=1000)
    request_id: str = Field(min_length=16, max_length=100, pattern=r'^[A-Za-z0-9_-]+$')

    @field_validator('customer_name', 'business_name', 'area', 'address', 'notes')
    @classmethod
    def strip(cls, value):
        return value.strip()


class StatusInput(BaseModel):
    status: str = Field(pattern='^(confirmed|out_for_delivery|delivered|cancelled)$')


def order_view(con, row, with_contact=True):
    info = store_info()
    data = {
        'id': row['id'], 'number': row['number'], 'reference': f"{info['order_prefix']}-{row['number']}",
        'status': row['status'], 'total': row['total'], 'currency': row['currency'],
        'created': row['created'], 'updated': row['updated'],
        'items': [dict(i) for i in con.execute('SELECT product_id,sku,title,unit,price,quantity FROM order_items WHERE order_id=? ORDER BY rowid', (row['id'],))],
    }
    if with_contact:
        data |= {k: row[k] for k in ('customer_name', 'business_name', 'phone', 'emirate', 'area', 'address', 'notes')}
    else:
        data['business_name'] = row['business_name']
    return data


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.get('/')
def order_page():
    return FileResponse(ROOT / 'index.html')


@app.get('/admin')
def admin_page():
    return FileResponse(ROOT / 'admin.html')


@app.get('/api/health')
def health():
    with database() as con:
        con.execute('SELECT 1')
        return {'status': 'ready', 'checkout': 'order_request', 'currency': store_info()['currency'], 'setup_required': con.execute('SELECT COUNT(*) FROM users WHERE admin=1').fetchone()[0] == 0}


# ── Public catalog and guest orders ───────────────────────────────────────────

@app.get('/api/catalog')
def catalog():
    with database() as con:
        rows = con.execute('SELECT id,sku,title,category,unit,price,min_qty FROM products WHERE active=1 ORDER BY category,title').fetchall()
    return {'store': store_info(), 'products': [dict(r) for r in rows]}


@app.post('/api/orders', status_code=201)
def place_order(body: OrderInput, request: Request):
    info = store_info()
    phone = normalize_phone(body.phone)
    if phone is None:
        raise HTTPException(422, 'Enter a UAE phone number, for example 050 123 4567')
    if body.emirate not in info['emirates']:
        raise HTTPException(422, 'We do not deliver to this emirate yet')
    quantities = {}
    for item in body.items:
        quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity
    if any(q > 10000 for q in quantities.values()):
        raise HTTPException(422, 'At most 10000 of each product')
    fields = (body.customer_name, body.business_name, phone, body.emirate, body.area, body.address, body.notes)
    fingerprint = hashlib.sha256(repr((sorted(quantities.items()), fields)).encode()).hexdigest()
    client = hashlib.sha256(client_address(request).encode()).hexdigest()
    now = int(time.time())
    with database() as con:
        con.execute('BEGIN IMMEDIATE')
        previous = con.execute('SELECT * FROM orders WHERE request_id=?', (body.request_id,)).fetchone()
        if previous:
            if previous['fingerprint'] != fingerprint:
                raise HTTPException(409, 'Request ID already used for a different order')
            return order_view(con, previous, with_contact=False) | {'tracking': tracking_token(con, previous['id'])}
        con.execute('DELETE FROM order_attempts WHERE created<?', (now - ORDER_LIMIT[1],))
        if con.execute('SELECT COUNT(*) FROM order_attempts WHERE client=?', (client,)).fetchone()[0] >= ORDER_LIMIT[0]:
            raise HTTPException(429, 'Too many orders from this device; please call the distributor')
        selected = []
        for pid, quantity in quantities.items():
            row = con.execute('SELECT * FROM products WHERE id=? AND active=1', (pid,)).fetchone()
            if row is None:
                raise HTTPException(409, 'A product in your order is no longer available; refresh the catalog')
            if quantity < row['min_qty']:
                raise HTTPException(422, f"Minimum order for {row['title']} is {row['min_qty']} {row['unit']}")
            selected.append((row, quantity))
        total = sum(row['price'] * quantity for row, quantity in selected)
        if total < info['min_order_total']:
            raise HTTPException(422, f"Minimum order total is {info['min_order_total'] / 100:.2f} {info['currency']}")
        oid = secrets.token_hex(16)
        number = (con.execute('SELECT MAX(number) FROM orders').fetchone()[0] or 1000) + 1
        con.execute('INSERT INTO orders(id,number,customer_name,business_name,phone,emirate,area,address,notes,total,currency,request_id,fingerprint,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (oid, number, *fields, total, info['currency'], body.request_id, fingerprint, now, now))
        for row, quantity in selected:
            con.execute('INSERT INTO order_items VALUES(?,?,?,?,?,?,?)', (oid, row['id'], row['sku'], row['title'], row['unit'], row['price'], quantity))
        con.execute('INSERT INTO order_attempts VALUES(?,?)', (client, now))
        created = con.execute('SELECT * FROM orders WHERE id=?', (oid,)).fetchone()
        return order_view(con, created, with_contact=False) | {'tracking': tracking_token(con, oid)}


@app.get('/api/orders/{oid}')
def track_order(oid: str, t: str = ''):
    with database() as con:
        row = con.execute('SELECT * FROM orders WHERE id=?', (oid[:64],)).fetchone()
        if row is None or not hmac.compare_digest(tracking_token(con, row['id']), t[:64]):
            raise HTTPException(404, 'Order not found')
        return order_view(con, row, with_contact=False)


# ── Distributor sign-in ───────────────────────────────────────────────────────

@app.post('/api/setup', status_code=201)
def setup_store(body: SetupInput):
    email = body.email.strip().lower()
    if '@' not in email or '.' not in email.split('@')[-1]:
        raise HTTPException(422, 'Valid email required')
    with database() as con:
        con.execute('BEGIN IMMEDIATE')
        if con.execute('SELECT COUNT(*) FROM users WHERE admin=1').fetchone()[0]:
            raise HTTPException(409, 'Store owner already configured')
        row = con.execute('SELECT token FROM setup').fetchone()
        if not row or not hmac.compare_digest(row['token'], hashlib.sha256(body.token.encode()).hexdigest()):
            raise HTTPException(403, 'Private host setup token required')
        con.execute('INSERT INTO users VALUES(?,?,?,1)', (secrets.token_hex(16), email, encode_password(body.password)))
        con.execute('DELETE FROM setup')
    SETUP.unlink(missing_ok=True)
    return {'configured': True}


@app.get('/api/me')
def me(user=Depends(identity)):
    return user


@app.post('/api/login')
def login(body: Credentials, response: Response, request: Request):
    bucket = hashlib.sha256((body.email.strip().lower() + ':' + (request.client.host if request.client else '')).encode()).hexdigest()
    with database() as con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('DELETE FROM login_attempts WHERE created<?', (int(time.time()) - 900,))
        if con.execute('SELECT COUNT(*) FROM login_attempts WHERE identity=?', (bucket,)).fetchone()[0] >= 5:
            raise HTTPException(429, 'Too many login attempts; retry in 15 minutes')
        row = con.execute('SELECT * FROM users WHERE email=?', (body.email.strip().lower(),)).fetchone()
        stored = row['password'] if row else '0' * 32 + '$' + '0' * 64
        if not valid_password(body.password, stored) or row is None:
            con.execute('INSERT INTO login_attempts VALUES(?,?)', (bucket, int(time.time())))
            con.commit()
            raise HTTPException(401, 'Invalid credentials')
        con.execute('DELETE FROM login_attempts WHERE identity=?', (bucket,))
        token = secrets.token_urlsafe(32)
        con.execute('DELETE FROM sessions WHERE expires<=?', (int(time.time()),))
        con.execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), row['id'], int(time.time()) + 86400 * 7))
    response.set_cookie('flow_store_session', token, httponly=True, samesite='lax', secure=os.getenv('STORE_SECURE_COOKIES', '0') == '1', max_age=86400 * 7)
    return {'email': row['email'], 'admin': bool(row['admin'])}


@app.post('/api/logout')
def logout(request: Request, response: Response):
    token = request.cookies.get('flow_store_session', '')
    with database() as con:
        con.execute('DELETE FROM sessions WHERE token=?', (hashlib.sha256(token.encode()).hexdigest(),))
    response.delete_cookie('flow_store_session')
    return {'signed_out': True}


# ── Distributor dashboard ─────────────────────────────────────────────────────

@app.get('/api/admin/products')
def admin_products(user=Depends(administrator)):
    with database() as con:
        return [dict(r) for r in con.execute('SELECT * FROM products ORDER BY category,title')]


@app.post('/api/admin/products', status_code=201)
def create_product(body: ProductInput, user=Depends(administrator)):
    pid = secrets.token_hex(12)
    with database() as con:
        con.execute('INSERT INTO products(id,sku,title,category,unit,price,min_qty,active,created) VALUES(?,?,?,?,?,?,?,?,?)',
                    (pid, body.sku, body.title, body.category, body.unit, body.price, body.min_qty, int(body.active), int(time.time())))
    return {'id': pid}


@app.put('/api/admin/products/{pid}')
def update_product(pid: str, body: ProductInput, user=Depends(administrator)):
    with database() as con:
        changed = con.execute('UPDATE products SET sku=?,title=?,category=?,unit=?,price=?,min_qty=?,active=? WHERE id=?',
                              (body.sku, body.title, body.category, body.unit, body.price, body.min_qty, int(body.active), pid)).rowcount
    if not changed:
        raise HTTPException(404, 'Product not found')
    return {'id': pid}


@app.get('/api/admin/orders')
def admin_orders(status: str = '', user=Depends(administrator)):
    with database() as con:
        counts = {s: 0 for s in TRANSITIONS} | {r['status']: r['n'] for r in con.execute('SELECT status,COUNT(*) n FROM orders GROUP BY status')}
        if status in TRANSITIONS:
            rows = con.execute('SELECT * FROM orders WHERE status=? ORDER BY created DESC, number DESC LIMIT 500', (status,)).fetchall()
        else:
            rows = con.execute("SELECT * FROM orders ORDER BY status!='pending', created DESC, number DESC LIMIT 500").fetchall()
        return {'counts': counts, 'orders': [order_view(con, r) for r in rows]}


@app.patch('/api/admin/orders/{oid}')
def order_status(oid: str, body: StatusInput, user=Depends(administrator)):
    with database() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT status FROM orders WHERE id=?', (oid,)).fetchone()
        if row is None:
            raise HTTPException(404, 'Order not found')
        if row['status'] == body.status:
            return {'status': body.status}
        if body.status not in TRANSITIONS[row['status']]:
            raise HTTPException(409, 'Invalid order transition')
        con.execute('UPDATE orders SET status=?,updated=? WHERE id=?', (body.status, int(time.time()), oid))
    return {'status': body.status}


def _cell(value):
    text = str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


@app.get('/api/admin/orders.csv')
def export_orders(user=Depends(administrator)):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['reference', 'created_utc', 'status', 'business', 'customer', 'phone', 'emirate', 'area', 'address', 'sku', 'product', 'unit', 'quantity', 'unit_price', 'line_total', 'currency'])
    prefix = store_info()['order_prefix']
    with database() as con:
        for o in con.execute('SELECT * FROM orders ORDER BY number'):
            created = time.strftime('%Y-%m-%d %H:%M', time.gmtime(o['created']))
            for i in con.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY rowid', (o['id'],)):
                writer.writerow([_cell(v) for v in (f"{prefix}-{o['number']}", created, o['status'], o['business_name'], o['customer_name'], o['phone'], o['emirate'], o['area'], o['address'], i['sku'], i['title'], i['unit'], i['quantity'], f"{i['price'] / 100:.2f}", f"{i['price'] * i['quantity'] / 100:.2f}", o['currency'])])
    return Response('﻿' + out.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename="orders.csv"'})


initialize()

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=int(os.getenv('PORT', '8000')))
