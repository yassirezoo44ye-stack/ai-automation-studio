# Flow Distributor Orders

An order store for a food distributor: a public catalog with an order link that
customers open on their phone (no account needed), and a private dashboard where the
distributor sees each order saved with the shop's details. Arabic and English.

Stack: HTML/CSS/JS, FastAPI, SQLite. No AI key or external service is needed to run it.

## Run

    python -m pip install -r requirements.txt
    python main.py                    # http://localhost:8000  (dashboard: /admin)
    python store_admin.py seed-demo   # optional: 12 sample items with fictional names

On first start the host writes a one-time setup code to `data/owner-setup.txt` (0600).
Open `/admin`, paste the code and choose the distributor's email and password, or run
`python store_admin.py create-admin` on the host.

## What the customer does

Browse by category, add items (each item's minimum order is enforced), enter name,
shop name, UAE phone, emirate, area and address, and send. They get an order number
and can refresh its status later from the same phone. Retrying after a network error
never creates a duplicate order.

## What the distributor does

See new orders first with a count badge (auto-refresh every 30 s), call or open
WhatsApp to the customer, move the order through confirmed → out for delivery →
delivered (or cancel), manage items (unit, minimum, category, price, visibility),
and export all orders as CSV for Excel.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| STORE_NAME | Flow Distributor | Name shown to customers |
| STORE_CURRENCY | AED | Prices are integer minor units (100 = 1 AED) |
| STORE_EMIRATES | dubai,sharjah | Emirates accepted for delivery |
| STORE_ORDER_PREFIX | ORD | Order numbers look like ORD-1001 |
| STORE_MIN_ORDER_TOTAL | 0 | Minimum order value in minor units |
| STORE_PUBLIC_ORIGIN | request origin | Exact HTTPS origin in production |
| STORE_SECURE_COOKIES | 0 | Set to 1 behind HTTPS |
| STORE_TRUST_PROXY | 0 | Set to 1 behind a trusted proxy so rate limits use X-Forwarded-For |
| STORE_ORDER_LIMIT | 10 | Orders per client address per 10 minutes |
| STORE_ADMIN_EMAIL / STORE_ADMIN_PASSWORD | unset | Create the distributor login at start on hosts without shell access |
| STORE_DEMO | 0 | Set to 1 to show a "demo store, fictional data" banner |

## Limits, stated plainly

An order is a request, not a payment; prices and delivery are confirmed by the
distributor. There are no card payments, SMS, email or WhatsApp sending (the WhatsApp
button only opens a chat). Orders are limited per client address (STORE_ORDER_LIMIT); behind a reverse proxy set
STORE_TRUST_PROXY=1 only if the proxy overwrites X-Forwarded-For. SQLite needs a persistent volume and backups; run one instance.
Run `python -m pytest tests` (with requirements-dev.txt) before accepting real orders.
