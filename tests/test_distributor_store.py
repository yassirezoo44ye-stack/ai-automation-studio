"""Distributor order store template: guest orders from a phone reach the distributor dashboard."""
import importlib.util
import json
import shutil
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEMPLATE = Path(__file__).resolve().parents[1] / 'app' / 'templates' / 'distributor'


@pytest.fixture
def store(tmp_path, monkeypatch):
    folder = tmp_path / 'export'
    shutil.copytree(TEMPLATE, folder, ignore=shutil.ignore_patterns('__pycache__', '*.sqlite3', 'data'))
    monkeypatch.setenv('STORE_DATABASE', str(tmp_path / 'store.sqlite3'))
    monkeypatch.setenv('STORE_SETUP_FILE', str(tmp_path / 'setup.txt'))
    monkeypatch.setenv('STORE_NAME', 'Test Foodstuff')
    monkeypatch.setenv('STORE_ORDER_PREFIX', 'tf')
    for name in ('STORE_PUBLIC_ORIGIN', 'STORE_EMIRATES', 'STORE_MIN_ORDER_TOTAL'):
        monkeypatch.delenv(name, raising=False)
    name = 'distributor_store_' + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(name, folder / 'main.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    setup_token = (tmp_path / 'setup.txt').read_text()
    admin = TestClient(module.app)
    assert admin.post('/api/setup', json={'token': setup_token, 'email': 'owner@example.com', 'password': 'Owner test password'}).status_code == 201
    assert admin.post('/api/login', json={'email': 'owner@example.com', 'password': 'Owner test password'}).status_code == 200
    rice = admin.post('/api/admin/products', json={'sku': 'RC-1', 'title': 'Rice', 'category': 'Grains', 'unit': '5 kg bag', 'price': 3250, 'min_qty': 4}).json()['id']
    oil = admin.post('/api/admin/products', json={'title': 'Oil', 'unit': 'Carton 4 x 1.8 L', 'price': 6900}).json()['id']
    yield module, admin, rice, oil
    sys.modules.pop(name, None)


def order(items, **extra):
    return {'request_id': uuid.uuid4().hex, 'items': [{'product_id': p, 'quantity': q} for p, q in items],
            'customer_name': 'Ahmed', 'business_name': 'Al Noor Grocery', 'phone': '050 123 4567',
            'emirate': 'sharjah', 'area': 'Al Nahda', 'address': 'Shop 4, Street 12', **extra}


def test_guest_order_reaches_dashboard(store):
    module, admin, rice, oil = store
    phone = TestClient(module.app)
    catalog = phone.get('/api/catalog').json()
    assert catalog['store']['name'] == 'Test Foodstuff' and catalog['store']['emirates'] == ['dubai', 'sharjah']
    assert {p['title'] for p in catalog['products']} == {'Rice', 'Oil'}
    created = phone.post('/api/orders', json=order([(rice, 4), (oil, 2)], total=1))
    assert created.status_code == 201, created.text
    body = created.json()
    assert body['reference'] == 'TF-1001' and body['total'] == 4 * 3250 + 2 * 6900 and body['status'] == 'pending'
    assert 'phone' not in body and body['tracking']
    dash = admin.get('/api/admin/orders').json()
    assert dash['counts']['pending'] == 1
    saved = dash['orders'][0]
    assert saved['phone'] == '+971501234567' and saved['business_name'] == 'Al Noor Grocery' and saved['emirate'] == 'sharjah'
    assert [(i['title'], i['unit'], i['quantity']) for i in saved['items']] == [('Rice', '5 kg bag', 4), ('Oil', 'Carton 4 x 1.8 L', 2)]
    tracked = phone.get(f"/api/orders/{body['id']}", params={'t': body['tracking']})
    assert tracked.status_code == 200 and 'phone' not in tracked.json()
    assert phone.get(f"/api/orders/{body['id']}", params={'t': 'x' * 32}).status_code == 404


def test_order_is_idempotent_and_validated(store):
    module, admin, rice, oil = store
    phone = TestClient(module.app)
    payload = order([(oil, 1)])
    first = phone.post('/api/orders', json=payload).json()
    assert phone.post('/api/orders', json=payload).json()['id'] == first['id']
    assert phone.post('/api/orders', json={**payload, 'area': 'Other'}).status_code == 409
    assert len(admin.get('/api/admin/orders').json()['orders']) == 1
    assert phone.post('/api/orders', json=order([(rice, 3)])).status_code == 422  # below min_qty
    assert phone.post('/api/orders', json=order([(oil, 1)], phone='12345')).status_code == 422
    assert phone.post('/api/orders', json=order([(oil, 1)], emirate='fujairah')).status_code == 422
    assert phone.post('/api/orders', json=order([('missing', 1)])).status_code == 409
    assert phone.post('/api/orders', json=order([(oil, 1)], phone='٠٥٥٩٨٧٦٥٤٣')).status_code == 201
    assert phone.post('/api/orders', json=order([(oil, 1)], phone='+971 4 123 4567')).status_code == 201


def test_customers_cannot_reach_dashboard(store):
    module, admin, rice, oil = store
    phone = TestClient(module.app)
    assert phone.get('/api/admin/orders').status_code == 401
    assert phone.get('/api/admin/orders.csv').status_code == 401
    assert phone.post('/api/admin/products', json={'title': 'X', 'unit': 'u', 'price': 1}).status_code == 401
    assert phone.post('/api/register', json={'email': 'a@b.co', 'password': 'whatever12345'}).status_code in (404, 405)
    assert phone.post('/api/orders', content=json.dumps(order([(oil, 1)])), headers={'content-type': 'text/plain'}).status_code == 415
    assert phone.post('/api/orders', json=order([(oil, 1)]), headers={'origin': 'https://evil.example'}).status_code == 403


def test_status_flow_hidden_products_and_csv(store):
    module, admin, rice, oil = store
    phone = TestClient(module.app)
    oid = phone.post('/api/orders', json=order([(oil, 1)], notes='=HYPERLINK("x")')).json()['id']
    assert admin.patch(f'/api/admin/orders/{oid}', json={'status': 'delivered'}).status_code == 409
    for status in ('confirmed', 'out_for_delivery', 'delivered'):
        assert admin.patch(f'/api/admin/orders/{oid}', json={'status': status}).status_code == 200
    assert admin.patch(f'/api/admin/orders/{oid}', json={'status': 'cancelled'}).status_code == 409
    assert admin.get('/api/admin/orders', params={'status': 'delivered'}).json()['orders'][0]['id'] == oid
    assert admin.put(f'/api/admin/products/{oil}', json={'title': 'Oil', 'unit': 'Carton', 'price': 7000, 'active': False}).status_code == 200
    assert [p['title'] for p in phone.get('/api/catalog').json()['products']] == ['Rice']
    assert phone.post('/api/orders', json=order([(oil, 1)])).status_code == 409
    csv_text = admin.get('/api/admin/orders.csv').text
    assert 'TF-1001' in csv_text and '+971501234567' in csv_text


def test_rate_limit_and_minimum_total(store, monkeypatch):
    module, admin, rice, oil = store
    phone = TestClient(module.app)
    monkeypatch.setenv('STORE_MIN_ORDER_TOTAL', '10000')
    assert phone.post('/api/orders', json=order([(oil, 1)])).status_code == 422
    monkeypatch.setenv('STORE_MIN_ORDER_TOTAL', '0')
    for _ in range(module.ORDER_LIMIT[0]):
        assert phone.post('/api/orders', json=order([(oil, 1)])).status_code == 201
    assert phone.post('/api/orders', json=order([(oil, 1)])).status_code == 429


def test_pages_and_seed_catalog(store):
    module, admin, rice, oil = store
    client = TestClient(module.app)
    assert 'order-form' in client.get('/').text and 'login-form' in client.get('/admin').text
    for asset in ('i18n.js', 'order.js', 'admin.js', 'style.css'):
        assert client.get(f'/assets/{asset}').status_code == 200
    items = json.loads((TEMPLATE / 'demo_catalog.json').read_text(encoding='utf-8'))
    assert len(items) >= 10 and all(i['price'] > 0 and i['min_qty'] >= 1 and i['unit'] for i in items)
    assert module.normalize_phone('00971 55 111 2233') == '+971551112233'
    assert module.normalize_phone('06 555 1234') == '+97165551234'
    assert module.normalize_phone('+966501234567') is None


def test_bootstrap_admin_demo_flag_and_proxy_address(tmp_path, monkeypatch):
    monkeypatch.setenv('STORE_DATABASE', str(tmp_path / 'boot.sqlite3'))
    monkeypatch.setenv('STORE_SETUP_FILE', str(tmp_path / 'boot-setup.txt'))
    monkeypatch.setenv('STORE_ADMIN_EMAIL', 'Demo@Example.com')
    monkeypatch.setenv('STORE_ADMIN_PASSWORD', 'Demo owner password')
    monkeypatch.setenv('STORE_DEMO', '1')
    monkeypatch.setenv('STORE_TRUST_PROXY', '1')
    monkeypatch.setenv('STORE_ORDER_LIMIT', '1')
    monkeypatch.delenv('STORE_PUBLIC_ORIGIN', raising=False)
    name = 'distributor_boot_' + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(name, TEMPLATE / 'main.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    try:
        assert not (tmp_path / 'boot-setup.txt').exists()
        admin = TestClient(module.app)
        assert admin.get('/api/health').json()['setup_required'] is False
        assert admin.post('/api/login', json={'email': 'demo@example.com', 'password': 'Demo owner password'}).status_code == 200
        oil = admin.post('/api/admin/products', json={'title': 'Oil', 'unit': 'Carton', 'price': 6900}).json()['id']
        assert admin.get('/api/catalog').json()['store']['demo'] is True
        phone = TestClient(module.app)
        assert phone.post('/api/orders', json=order([(oil, 1)]), headers={'x-forwarded-for': '1.1.1.1'}).status_code == 201
        assert phone.post('/api/orders', json=order([(oil, 1)]), headers={'x-forwarded-for': '1.1.1.1'}).status_code == 429
        assert phone.post('/api/orders', json=order([(oil, 1)]), headers={'x-forwarded-for': '2.2.2.2, 10.0.0.1'}).status_code == 201
    finally:
        sys.modules.pop(name, None)
