"""Run on the store host.

  python store_admin.py create-admin   create or reset the distributor login
  python store_admin.py seed-demo      add a sample catalog (fictional items) to an empty store
"""
import getpass
import json
import secrets
import sys
import time

from main import ROOT, SETUP, database, encode_password


def create_admin():
    email = input('Admin email: ').strip().lower()
    password = getpass.getpass('Password (at least 10 characters): ')
    if '@' not in email or len(password) < 10:
        raise SystemExit('Valid email and at least 10 password characters required')
    with database() as con:
        existing = con.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
        if existing:
            con.execute('DELETE FROM sessions WHERE user_id=?', (existing['id'],))
            con.execute('UPDATE users SET admin=1,password=? WHERE id=?', (encode_password(password), existing['id']))
        else:
            con.execute('INSERT INTO users VALUES(?,?,?,1)', (secrets.token_hex(16), email, encode_password(password)))
    SETUP.unlink(missing_ok=True)
    print('Administrator ready. Sign in at /admin.')


def seed_demo():
    items = json.loads((ROOT / 'demo_catalog.json').read_text(encoding='utf-8'))
    with database() as con:
        if con.execute('SELECT COUNT(*) FROM products').fetchone()[0]:
            raise SystemExit('Catalog is not empty; demo items were not added.')
        for item in items:
            con.execute('INSERT INTO products(id,sku,title,category,unit,price,min_qty,active,created) VALUES(?,?,?,?,?,?,?,1,?)',
                        (secrets.token_hex(12), item['sku'], item['title'], item['category'], item['unit'], item['price'], item['min_qty'], int(time.time())))
    print(f'Added {len(items)} demo products. Replace them with your real catalog before sharing the link.')


if __name__ == '__main__':
    commands = {'create-admin': create_admin, 'seed-demo': seed_demo}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit(__doc__)
    commands[sys.argv[1]]()
