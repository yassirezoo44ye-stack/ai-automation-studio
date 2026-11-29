"""Run before accepting live orders: python -m pytest tests. Uses temporary data, never the live database."""
import importlib
import uuid

from fastapi.testclient import TestClient


def test_guest_order_appears_in_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv('STORE_DATABASE', str(tmp_path / 'test.sqlite3'))
    monkeypatch.setenv('STORE_SETUP_FILE', str(tmp_path / 'setup.txt'))
    import main
    store = importlib.reload(main)
    admin = TestClient(store.app)
    token = (tmp_path / 'setup.txt').read_text()
    assert admin.post('/api/setup', json={'token': token, 'email': 'owner@example.com', 'password': 'Owner test password'}).status_code == 201
    assert admin.post('/api/login', json={'email': 'owner@example.com', 'password': 'Owner test password'}).status_code == 200
    pid = admin.post('/api/admin/products', json={'title': 'Rice', 'unit': '5 kg bag', 'price': 3250, 'min_qty': 2}).json()['id']
    phone = TestClient(store.app)
    payload = {'request_id': uuid.uuid4().hex, 'items': [{'product_id': pid, 'quantity': 2}], 'customer_name': 'Ahmed',
               'business_name': 'Grocery', 'phone': '0501234567', 'emirate': 'dubai', 'area': 'Al Quoz', 'address': 'Warehouse 7'}
    created = phone.post('/api/orders', json=payload)
    assert created.status_code == 201 and created.json()['total'] == 6500
    assert phone.get('/api/admin/orders').status_code == 401
    assert admin.get('/api/admin/orders').json()['orders'][0]['phone'] == '+971501234567'
