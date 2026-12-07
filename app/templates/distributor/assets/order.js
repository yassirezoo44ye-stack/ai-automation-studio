'use strict';
const $ = id => document.getElementById(id);
const KEY = { cart: 'flow.dist.cart.v1', customer: 'flow.dist.customer.v1', recent: 'flow.dist.recent.v1' };
const load = (k, fallback) => { try { return JSON.parse(localStorage.getItem(k)) ?? fallback; } catch { return fallback; } };
const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage blocked: keep in memory */ } };

let store = { currency: 'AED', emirates: ['dubai'], min_order_total: 0, name: '' };
let products = [];
let category = '';
let state = load(KEY.cart, { items: {}, request_id: null });
let money = moneyFormatter('AED');
let lastOrder = null;

function notice(message) { $('notice').textContent = message || ''; }
function byId(id) { return products.find(p => p.id === id); }
function cartEntries() { return Object.entries(state.items).filter(([id]) => byId(id)); }
function cartTotal() { return cartEntries().reduce((sum, [id, q]) => sum + byId(id).price * q, 0); }
function setQty(id, qty) {
  const p = byId(id); if (!p) return;
  if (!Number.isInteger(qty) || qty < p.min_qty) delete state.items[id]; else state.items[id] = Math.min(qty, 10000);
  state.request_id = null; save(KEY.cart, state); renderCartBar();
}

function show(view) {
  for (const id of ['catalog', 'checkout', 'done']) $(id).hidden = id !== view;
  if (view === 'checkout') renderCheckout();
  if (view === 'catalog') renderProducts();
  if (view === 'done') renderRecent();
  renderCartBar(); window.scrollTo(0, 0);
}

function stepper(p, onChange) {
  const wrap = el('div', null, 'stepper');
  const qty = state.items[p.id] || 0;
  if (!qty) {
    const add = el('button', t('add'), 'primary'); add.type = 'button';
    add.setAttribute('aria-label', `${t('add')} ${p.title}`);
    add.onclick = () => { setQty(p.id, p.min_qty); onChange(); };
    wrap.append(add); return wrap;
  }
  const minus = el('button', '−'); minus.type = 'button'; minus.setAttribute('aria-label', '−');
  const plus = el('button', '+'); plus.type = 'button'; plus.setAttribute('aria-label', '+');
  const input = el('input'); input.type = 'number'; input.inputMode = 'numeric'; input.min = String(p.min_qty); input.max = '10000'; input.value = qty;
  input.setAttribute('aria-label', `${t('qty')} ${p.title}`);
  minus.onclick = () => { setQty(p.id, qty - 1); onChange(); };
  plus.onclick = () => { setQty(p.id, qty + 1); onChange(); };
  input.onchange = () => {
    const v = Number(input.value);
    if (v > 0 && v < p.min_qty) notice(t('below_min', p.title, p.min_qty, p.unit));
    setQty(p.id, v > 0 && v < p.min_qty ? p.min_qty : v); onChange();
  };
  wrap.append(minus, input, plus); return wrap;
}

function renderCategories() {
  const cats = [...new Set(products.map(p => p.category).filter(Boolean))];
  const box = $('categories'); box.replaceChildren(); box.hidden = cats.length < 2;
  for (const c of ['', ...cats]) {
    const b = el('button', c || t('all'), c === category ? 'chip on' : 'chip'); b.type = 'button';
    b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(c === category));
    b.onclick = () => { category = c; renderCategories(); renderProducts(); };
    box.append(b);
  }
}

function renderProducts() {
  const q = $('search').value.trim().toLocaleLowerCase();
  const list = $('products'); list.replaceChildren();
  const shown = products.filter(p => (!category || p.category === category) && `${p.title} ${p.sku} ${p.unit}`.toLocaleLowerCase().includes(q));
  for (const p of shown) {
    const row = el('article', null, 'product');
    const info = el('div', null, 'info');
    info.append(el('h3', p.title), el('p', [p.unit, p.sku].filter(Boolean).join(' · '), 'muted'));
    const price = el('p', null, 'price'); price.append(el('strong', money(p.price)));
    if (p.min_qty > 1) price.append(el('span', ` · ${t('min')} ${p.min_qty}`, 'muted'));
    info.append(price);
    row.append(info, stepper(p, renderProducts));
    list.append(row);
  }
  if (!products.length) list.append(el('p', t('empty_catalog'), 'empty'));
  else if (!shown.length) list.append(el('p', t('no_match'), 'empty'));
}

function renderCartBar() {
  const entries = cartEntries();
  $('cart-bar').hidden = !entries.length || $('catalog').hidden;
  $('cart-count').textContent = t('items', entries.length);
  $('cart-total').textContent = money(cartTotal());
}

function renderCheckout() {
  const lines = $('lines'); lines.replaceChildren();
  for (const [id, qty] of cartEntries()) {
    const p = byId(id); const row = el('article', null, 'product');
    const info = el('div', null, 'info');
    info.append(el('h3', p.title), el('p', `${p.unit} · ${money(p.price)}`, 'muted'), el('p', money(p.price * qty), 'price'));
    row.append(info, stepper(p, renderCheckout)); lines.append(row);
  }
  if (!cartEntries().length) lines.append(el('p', t('empty_cart'), 'empty'));
  $('checkout-total').textContent = money(cartTotal());
  $('order-form').hidden = !cartEntries().length;
}

function fillCustomer() {
  const saved = load(KEY.customer, {}); const form = $('order-form');
  for (const name of ['customer_name', 'business_name', 'phone', 'emirate', 'area', 'address']) if (saved[name] && form.elements[name]) form.elements[name].value = saved[name];
}

function renderEmirates() {
  const select = $('emirate'); const current = select.value; select.replaceChildren();
  for (const e of store.emirates) { const o = el('option', t(`em_${e}`)); o.value = e; select.append(o); }
  if (store.emirates.includes(current)) select.value = current;
}

function renderDone(order) {
  $('done-ref').textContent = order.reference;
  $('done-status').textContent = t(`st_${order.status}`);
  $('done-total').textContent = money(order.total);
  const lines = $('done-lines'); lines.replaceChildren();
  for (const i of order.items) lines.append(el('p', `${i.title} — ${i.quantity} × ${i.unit}`));
}

function renderRecent() {
  const box = $('recent'); box.replaceChildren();
  for (const r of load(KEY.recent, []).slice(0, 5)) {
    const row = el('button', `${r.reference} · ${money(r.total)} · ${new Date(r.created * 1000).toLocaleDateString(LANG === 'ar' ? 'ar-AE' : 'en-AE')}`, 'recent'); row.type = 'button';
    row.onclick = () => track(r).catch(e => notice(e.message));
    box.append(row);
  }
}

async function track(r) {
  const order = await api(`orders/${encodeURIComponent(r.id)}?t=${encodeURIComponent(r.tracking)}`);
  lastOrder = { ...r, ...order }; renderDone(order); show('done');
}

$('order-form').onsubmit = async event => {
  event.preventDefault(); notice('');
  const form = event.target;
  if (!form.checkValidity()) { form.reportValidity(); notice(t('fix_fields')); return; }
  const values = Object.fromEntries(new FormData(form));
  if (!/^(?:\+971|00971|971|0)?(?:5\d{8}|[2-9]\d{7})$/.test(values.phone.replace(/[\s\-().]/g, '').replace(/[٠-٩]/g, d => '٠١٢٣٤٥٦٧٨٩'.indexOf(d)))) { notice(t('bad_phone')); form.elements.phone.focus(); return; }
  const button = $('submit'); button.disabled = true; button.textContent = t('sending');
  try {
    state.request_id ||= (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, '');
    save(KEY.cart, state);
    const order = await api('orders', 'POST', { ...values, request_id: state.request_id, items: cartEntries().map(([product_id, quantity]) => ({ product_id, quantity })) });
    const { address: _a, notes: _n, ...remember } = values; save(KEY.customer, { ...remember, address: values.address });
    const recent = load(KEY.recent, []).filter(r => r.id !== order.id);
    recent.unshift({ id: order.id, reference: order.reference, tracking: order.tracking, total: order.total, created: order.created });
    save(KEY.recent, recent.slice(0, 20));
    lastOrder = { ...order };
    state = { items: {}, request_id: null }; save(KEY.cart, state);
    form.elements.notes.value = '';
    renderDone(order); show('done');
  } catch (e) {
    if (e.status === 409) await refreshCatalog();
    notice(e.status === 422 && /phone/i.test(e.message) ? t('bad_phone') : e.message);
  } finally { button.disabled = false; button.textContent = t('send_order'); }
};

$('refresh-status').onclick = () => lastOrder && track(lastOrder).catch(e => notice(e.message));
document.querySelectorAll('[data-go]').forEach(b => { b.onclick = () => { notice(''); show(b.dataset.go); }; });
$('search').oninput = renderProducts;
$('lang').onclick = () => { setLang(LANG === 'ar' ? 'en' : 'ar'); money = moneyFormatter(store.currency); renderEmirates(); renderCategories(); show(['catalog', 'checkout', 'done'].find(id => !$(id).hidden)); if (lastOrder && !$('done').hidden) renderDone(lastOrder); };

async function refreshCatalog() {
  const data = await api('catalog');
  store = data.store; products = data.products; money = moneyFormatter(store.currency);
  for (const id of Object.keys(state.items)) { const p = byId(id); if (!p) delete state.items[id]; else if (state.items[id] < p.min_qty) state.items[id] = p.min_qty; }
  save(KEY.cart, state);
  document.title = store.name; $('store-name').textContent = store.name; $('demo-banner').hidden = !store.demo;
  renderEmirates(); renderCategories(); renderProducts(); renderCartBar();
}

applyLang(); fillCustomer();
refreshCatalog().then(fillCustomer).catch(e => notice(e.message));
