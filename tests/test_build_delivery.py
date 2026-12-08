import asyncio

import pytest
from fastapi import HTTPException

from app.core.build_delivery import validate_delivery
from app.core.commerce_builder import store_files


def test_transactional_interface_only_cannot_complete():
    with pytest.raises(HTTPException, match='backend'):
        validate_delivery('Build a CRM', {}, {'index.html': '<h1>Clients</h1>'}, 'serve .')


def test_store_is_structurally_checked_but_never_claimed_runtime_verified():
    result = validate_delivery('Build a store', {}, store_files(), 'python main.py')
    assert result['status'] == 'generated'
    assert result['structure_checked'] is True
    assert result['runtime_verified'] is False and result['deployed'] is False


def test_backend_without_persistence_cannot_complete():
    with pytest.raises(HTTPException, match='database'):
        validate_delivery('booking system', {}, {'main.py':'from fastapi import FastAPI\napp = FastAPI()', 'requirements.txt':'fastapi'}, 'python main.py')


def test_static_site_remains_supported():
    assert validate_delivery('A static portfolio', {}, {'index.html':'<h1>Portfolio</h1>'}, 'serve .')['requires_backend'] is False


def test_incomplete_generation_has_no_success_contract():
    with pytest.raises(HTTPException):
        validate_delivery('app', {}, {'main.py':'print(1)'}, '')


def test_deploy_without_driver_does_not_claim_success(tmp_path):
    from app.commands.builtin.deploy_cmd import deploy_handler
    from app.commands.context import CommandContext
    result = asyncio.run(deploy_handler(CommandContext(command='deploy', workspace=tmp_path, flags={'target':'render'})))
    assert not result.success
    assert result.error_code == 'DEPLOY_DRIVER_UNAVAILABLE'


def test_source_archive_excludes_runtime_data_secrets_and_links(tmp_path):
    from app.core.source_export import source_files
    (tmp_path/'.flow-commerce.json').write_text('{}')
    (tmp_path/'main.py').write_text('print(1)')
    (tmp_path/'.env.example').write_text('PUBLIC_ORIGIN=')
    (tmp_path/'.env.production').write_text('secret')
    (tmp_path/'data').mkdir()
    (tmp_path/'data'/'owner-setup.txt').write_text('private')
    (tmp_path/'data'/'store.sqlite3').write_text('customer data')
    (tmp_path/'linked.txt').symlink_to(tmp_path/'.env.production')
    assert {str(p.relative_to(tmp_path)) for p in source_files(tmp_path)} == {'.flow-commerce.json', '.env.example', 'main.py'}


def _python_business_app():
    return {
        'main.py': 'from fastapi import FastAPI as API\nimport sqlite3 as db\napp = API()\nconnection = db.connect("app.sqlite3")',
        'requirements.txt': 'fastapi\nuvicorn',
        'index.html': '<main>Customer records</main>',
    }


def test_business_backend_requires_an_interface_but_explicit_api_only_is_supported():
    files = _python_business_app()
    del files['index.html']
    with pytest.raises(HTTPException, match='interface'):
        validate_delivery('Build a CRM', {}, files, 'uvicorn main:app')
    result = validate_delivery('Build an API-only CRM backend', {}, files, 'uvicorn main:app')
    assert result['requires_backend'] and not result['requires_frontend']
    assert not result['runtime_verified']


def test_framework_and_database_names_in_comments_cannot_supply_a_backend():
    files = _python_business_app()
    files['main.py'] = '# FastAPI() sqlite3.connect("db")\nprint("FastAPI sqlite3")'
    with pytest.raises(HTTPException, match='backend'):
        validate_delivery('Build CRM', {}, files, 'python main.py')


def test_database_import_without_implementation_does_not_complete():
    files = _python_business_app()
    files['main.py'] = 'from fastapi import FastAPI\nimport sqlite3\napp = FastAPI()'
    with pytest.raises(HTTPException, match='database'):
        validate_delivery('Build CRM', {}, files, 'python main.py')


def test_backend_existing_only_in_test_files_cannot_complete():
    files = _python_business_app()
    files['tests/test_api.py'] = files.pop('main.py')
    with pytest.raises(HTTPException, match='backend'):
        validate_delivery('Build CRM', {}, files, 'python tests/test_api.py')


@pytest.mark.parametrize('command', ['python missing.py', 'uvicorn missing:app', 'node missing.js'])
def test_missing_startup_entry_is_rejected(command):
    with pytest.raises(HTTPException, match='entry file'):
        validate_delivery('Build CRM', {}, _python_business_app(), command)


def test_invalid_generated_python_is_rejected_without_executing_it():
    files = _python_business_app()
    files['main.py'] += '\nif : broken'
    with pytest.raises(HTTPException, match='Python syntax'):
        validate_delivery('Build CRM', {}, files, 'python main.py')


def test_npm_startup_script_must_exist():
    files = {'index.html': '<main>Portfolio</main>', 'package.json':'{"scripts":{"build":"vite build"}}'}
    with pytest.raises(HTTPException, match='npm startup script'):
        validate_delivery('Static portfolio', {}, files, 'npm run dev')
    files['package.json'] = '{"scripts":{"dev":"vite"}}'
    assert validate_delivery('Static portfolio', {}, files, 'npm run dev')['structure_checked']


def test_approved_api_only_scope_is_preserved():
    files = _python_business_app()
    del files['index.html']
    result = validate_delivery('CRM API', {'tech_stack':{'frontend':'none','backend':'FastAPI'},'pages':[]}, files, 'uvicorn main:app')
    assert not result['requires_frontend']


def test_npm_run_without_a_script_does_not_start_an_application():
    files = {'index.html':'<main>App</main>', 'package.json':'{"scripts":{"start":"vite"}}'}
    with pytest.raises(HTTPException, match='name a script'):
        validate_delivery('Static site', {}, files, 'npm run')


_COUNTER_PROMPT = (
    'اختبار Flow: عداد المهام. أنشئ تطبيقًا تجريبيًا عربيًا باتجاه RTL في ملف index.html واحد '
    '(HTML وCSS وJavaScript فقط)، عنوانه «عداد المهام». يبدأ من 0، زر «أضف مهمة» يزيد العدد '
    'واحدًا وزر «تصفير» يعيده إلى 0. صفحة واحدة للجوال والكمبيوتر، بلا خادم أو قاعدة بيانات '
    'أو تسجيل دخول أو اتصالات خارجية. هذا اختبار تشغيل ومعاينة وليس للنشر.'
)


@pytest.mark.parametrize('backend,database', [
    ('بدون خادم', 'بدون قاعدة بيانات'),
    ('  بِدُون   خادِم  ', 'دون قاعدة بيانات'),
    ('none', 'none'),
    ('no backend', 'no database'),
])
def test_browser_only_counter_plan_accepts_localized_absent_stack(backend, database):
    plan = {
        'tech_stack': {'frontend': 'HTML5 + CSS3 + Vanilla JavaScript', 'backend': backend, 'database': database},
        'pages': ['عداد المهام'], 'database_tables': [], 'api_routes': [],
    }
    result = validate_delivery(_COUNTER_PROMPT, plan, {'index.html': '<main>عداد المهام</main>'}, 'serve .')
    assert result['status'] == 'generated' and not result['requires_backend']
    assert not result['runtime_verified'] and not result['deployed']


@pytest.mark.parametrize('extra', [
    {'database_tables': ['tasks']},
    {'api_routes': ['/api/tasks']},
    {'tech_stack': {'backend': 'بدون خادم', 'database': 'PostgreSQL'}},
    {'tech_stack': {'backend': 'بدون خادم دائم؛ FastAPI', 'database': 'none'}},
])
def test_absence_labels_do_not_override_real_server_scope(extra):
    plan = {'tech_stack': {'backend': 'بدون خادم', 'database': 'بدون قاعدة بيانات'}, **extra}
    with pytest.raises(HTTPException, match='requires a backend'):
        validate_delivery('Task app', plan, {'index.html': '<main>Tasks</main>'}, 'serve .')


def test_store_prompt_cannot_complete_with_an_interface_even_if_plan_claims_no_backend():
    plan = {'tech_stack': {'backend': 'بدون خادم', 'database': 'بدون قاعدة بيانات'}}
    with pytest.raises(HTTPException, match='requires a backend'):
        validate_delivery('أريد متجر إلكتروني', plan, {'index.html': '<main>متجر</main>'}, 'serve .')


def test_plan_normalizes_absent_roles_without_modifying_the_original():
    from app.core.build_delivery import normalize_plan_stack
    plan = {'tech_stack': {'backend': 'بدون خادم', 'database': 'No database', 'frontend': 'Vanilla JS'}}
    assert normalize_plan_stack(plan)['tech_stack'] == {'backend': 'none', 'database': 'none', 'frontend': 'Vanilla JS'}
    assert plan['tech_stack']['backend'] == 'بدون خادم'


@pytest.mark.parametrize('frontend', ['', None])
def test_blank_frontend_field_does_not_approve_api_only_delivery(frontend):
    from app.core.build_delivery import normalize_plan_stack
    files = _python_business_app()
    del files['index.html']
    plan = normalize_plan_stack({'tech_stack': {'frontend': frontend, 'backend': 'FastAPI'}, 'pages': []})
    with pytest.raises(HTTPException, match='interface'):
        validate_delivery('Build CRM', plan, files, 'uvicorn main:app')
