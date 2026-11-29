"""Deterministic, runnable commerce scaffold; never substitutes for an approved different stack."""
import json
import re
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / 'templates' / 'commerce'
CONTRACT = 'flow-commerce-cod-v1'
DISTRIBUTOR_TEMPLATE = Path(__file__).resolve().parents[1] / 'templates' / 'distributor'
DISTRIBUTOR_CONTRACT = 'flow-distributor-orders-v1'
CONTRACTS = (CONTRACT, DISTRIBUTOR_CONTRACT)
_TEMPLATES = {CONTRACT: TEMPLATE, DISTRIBUTOR_CONTRACT: DISTRIBUTOR_TEMPLATE}


def is_store_request(prompt: str) -> bool:
    text = prompt.lower()
    return bool(re.search(r'متجر|متجراً|متجرا|تجاره الكترونيه|تجارة إلكترونية|e[- ]?commerce|online (?:store|shop)|(?:build|design|create) (?:an? )?(?:store|shop)|web ?shop', text))


def is_distributor_request(prompt: str) -> bool:
    text = prompt.lower()
    trade = re.search(r'موز[ّ]?ع|الجمل[ةه]|جمل[ةه]|distributor|wholesale|foodstuff|b2b', text)
    ordering = re.search(r'متجر|طلب|كتالوج|order|catalog|store|shop|portal', text)
    return bool(trade and ordering)


def store_contract(prompt: str, plan: dict | None = None) -> str | None:
    """Which deterministic store scaffold a request maps to, or None for a free-form build."""
    approved = (plan or {}).get('delivery_contract')
    if approved in CONTRACTS:
        return approved
    if is_distributor_request(prompt):
        return DISTRIBUTOR_CONTRACT
    if is_store_request(prompt):
        return CONTRACT
    return None


def distributor_plan():
    return {
        'name': 'متجر طلبات لموزّع أغذية',
        'description': 'رابط طلب يفتحه العميل من هاتفه دون حساب، وكتالوج بوحدات الجملة والحد الأدنى، ولوحة للموزّع تحفظ كل طلب ببيانات المحل. الطلب ليس دفعًا. لا يشمل دفعًا إلكترونيًا أو إرسال واتساب أو رسائل.',
        'tech_stack': {'frontend': 'HTML/CSS/JavaScript — Arabic/English', 'backend': 'Python / FastAPI', 'database': 'SQLite (persistent volume required)'},
        'pages': ['Order link: catalog, quantities and checkout (no account)', 'Order received and status', 'Distributor dashboard: orders, items, CSV export'],
        'database_tables': ['users', 'sessions', 'products', 'orders', 'order_items'],
        'api_routes': ['/api/catalog', '/api/orders', '/api/orders/{id}', '/api/admin/orders', '/api/admin/products', '/api/admin/orders.csv'],
        'agents': [], 'workflows': ['Guest order → server prices and minimums → saved order', 'Pending → confirmed → out for delivery → delivered'],
        'integrations': [], 'estimated_files': len(store_files(DISTRIBUTOR_CONTRACT)), 'complexity': 'moderate',
        'delivery_contract': DISTRIBUTOR_CONTRACT,
    }


def plan_for(contract: str) -> dict:
    return distributor_plan() if contract == DISTRIBUTOR_CONTRACT else store_plan()


def store_plan():
    return {
        'name': 'متجر إلكتروني قابل للتشغيل',
        'description': 'واجهة وخلفية وقاعدة بيانات: منتجات وحسابات وسلة وطلبات وإدارة، بالدفع عند الاستلام. لا يشمل بوابة بطاقات أو بريدًا فعليًا.',
        'tech_stack': {'frontend': 'HTML/CSS/JavaScript — Arabic RTL', 'backend': 'Python / FastAPI', 'database': 'SQLite (persistent volume required)'},
        'pages': ['Products', 'Cart and cash-on-delivery checkout', 'Account', 'My orders', 'Admin products and orders'],
        'database_tables': ['users', 'sessions', 'products', 'orders', 'order_items'],
        'api_routes': ['/api/products', '/api/register', '/api/login', '/api/orders', '/api/admin/products', '/api/admin/orders'],
        'agents': [], 'workflows': ['Checkout → validate server prices/stock → durable order', 'Cancel before shipping → restore stock once'],
        'integrations': [], 'estimated_files': len(store_files()), 'complexity': 'moderate',
        'delivery_contract': CONTRACT,
    }


def store_files(contract: str = CONTRACT):
    root = _TEMPLATES[contract]
    return {str(path.relative_to(root)): path.read_text(encoding='utf-8') for path in sorted(root.rglob('*')) if path.is_file() and '__pycache__' not in path.parts and 'data' not in path.relative_to(root).parts and not path.name.endswith('.pyc') and path.suffix != '.sqlite3'}


async def store_chunks(contract: str = CONTRACT):
    for path, content in store_files(contract).items():
        yield {'type': 'delta', 'text': f'<<<FILE: {path}>>>\n{content}\n<<<ENDFILE>>>\n'}
    yield {'type': 'delta', 'text': '<<<META>>>\n' + json.dumps({'description': plan_for(contract)['description'], 'run_command': 'python main.py', 'language': 'python'}, ensure_ascii=False) + '\n<<<ENDMETA>>>\n'}


def validate_store_workspace(ws, contract: str = CONTRACT):
    from fastapi import HTTPException
    expected = store_files(contract)
    for name in ('package.json', 'app.py', 'server.py', 'main.py'):
        path = ws / name
        if path.exists() and (name not in expected or path.read_text(encoding='utf-8') != expected[name]):
            raise HTTPException(409, 'Use a new project; existing application files are never replaced silently.')
