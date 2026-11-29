'use strict';
const $ = id => document.getElementById(id);
const NEXT = { pending: ['confirmed', 'cancelled'], confirmed: ['out_for_delivery', 'cancelled'], out_for_delivery: ['delivered'], delivered: [], cancelled: [] };
let store = { currency: 'AED', name: '' };
let money = moneyFormatter('AED');
let filter = '';
let seenPending = null;
let timer = null;
let lastData = null;
let catalogProducts = [];

function notice(message) { $('notice').textContent = message || ''; }
async function safe(run) { try { await run(); } catch (e) { if (e.status === 401) return signedOut(); notice(e.message); } }
function stamp(seconds) { return new Date(seconds * 1000).toLocaleString(LANG === 'ar' ? 'ar-AE' : 'en-AE', { dateStyle: 'medium', timeStyle: 'short' }); }

function signedOut() {
  clearInterval(timer); timer = null;
  $('signin').hidden = false; $('workspace').hidden = true; $('logout').hidden = true;
}

async function signedIn() {
  $('signin').hidden = true; $('workspace').hidden = false; $('logout').hidden = false;
  $('order-link').textContent = new URL('./', location.href).href.replace(/admin\/?$/, '');
  await loadOrders();
  clearInterval(timer); timer = setInterval(() => safe(loadOrders), 30000);
}

function renderFilters(counts) {
  const box = $('filters'); box.replaceChildren();
  for (const s of ['', 'pending', 'confirmed', 'out_for_delivery', 'delivered', 'cancelled']) {
    const n = s ? counts[s] || 0 : Object.values(counts).reduce((a, b) => a + b, 0);
    const b = el('button', `${s ? t(`st_${s}`) : t('f_all')} (${n})`, s === filter ? 'chip on' : 'chip'); b.type = 'button';
    b.onclick = () => { filter = s; safe(loadOrders); };
    box.append(b);
  }
}

function whatsappLink(phone, reference) {
  const text = encodeURIComponent(`${store.name} — ${reference}`);
  return `https://wa.me/${phone.replace(/\D/g, '')}?text=${text}`;
}

function orderCard(o) {
  const card = el('article', null, `card order st-${o.status}`);
  const head = el('div', null, 'order-head');
  const title = el('h3'); title.append(el('span', o.reference, 'ref'));
  if (o.status === 'pending') title.append(el('span', t('new_badge'), 'badge'));
  head.append(title, el('span', t(`st_${o.status}`), `pill st-${o.status}`));
  card.append(head);
  card.append(el('p', stamp(o.created), 'muted'));
  const who = el('div', null, 'who');
  who.append(el('strong', o.business_name), el('span', ` · ${o.customer_name}`));
  card.append(who);
  card.append(el('p', `${t(`em_${o.emirate}`)} · ${o.area} · ${o.address}`));
  const contact = el('div', null, 'row');
  const call = el('a', `${t('call')} `, 'button ghost'); call.href = `tel:${o.phone}`; const num = el('bdi', o.phone); num.dir = 'ltr'; call.append(num);
  const wa = el('a', t('whatsapp'), 'button ghost'); wa.href = whatsappLink(o.phone, o.reference); wa.target = '_blank'; wa.rel = 'noopener noreferrer';
  contact.append(call, wa); card.append(contact);
  if (o.notes) card.append(el('p', o.notes, 'note'));
  const table = el('table', null, 'items');
  for (const i of o.items) {
    const tr = el('tr');
    tr.append(el('td', i.title), el('td', i.unit, 'muted'), el('td', `× ${i.quantity}`, 'num'), el('td', money(i.price * i.quantity), 'num'));
    table.append(tr);
  }
  card.append(table, el('p', `${t('total')} ${money(o.total)}`, 'total'));
  const actions = el('div', null, 'row');
  for (const s of NEXT[o.status] || []) {
    const b = el('button', t(`act_${s}`), s === 'cancelled' ? 'ghost danger' : 'primary'); b.type = 'button';
    b.onclick = () => safe(async () => {
      if (s === 'cancelled' && !confirm(t('confirm_cancel'))) return;
      b.disabled = true; await api(`admin/orders/${o.id}`, 'PATCH', { status: s }); await loadOrders();
    });
    actions.append(b);
  }
  if (actions.children.length) card.append(actions);
  return card;
}

function renderOrders(data) {
  renderFilters(data.counts);
  const pending = data.counts.pending || 0;
  $('pending-badge').hidden = !pending; $('pending-badge').textContent = pending;
  if (seenPending !== null && pending > seenPending) notice(t('new_orders_arrived', pending - seenPending));
  seenPending = pending;
  document.title = pending ? `(${pending}) ${store.name}` : store.name;
  $('refreshed').textContent = new Date().toLocaleTimeString(LANG === 'ar' ? 'ar-AE' : 'en-AE');
  const box = $('orders'); box.replaceChildren();
  for (const o of data.orders) box.append(orderCard(o));
  if (!data.orders.length) box.append(el('p', t('no_orders'), 'empty'));
}

async function loadOrders() {
  lastData = await api(`admin/orders${filter ? `?status=${filter}` : ''}`);
  renderOrders(lastData);
}

async function loadProducts() {
  catalogProducts = await api('admin/products');
  const list = $('product-list'); list.replaceChildren();
  const cats = new Set();
  for (const p of catalogProducts) {
    if (p.category) cats.add(p.category);
    const row = el('article', null, 'product');
    const info = el('div', null, 'info');
    info.append(el('h3', p.title), el('p', [p.unit, p.sku, p.category].filter(Boolean).join(' · '), 'muted'));
    const price = el('p', null, 'price'); price.append(el('strong', money(p.price)), el('span', ` · ${t('min')} ${p.min_qty}`, 'muted'));
    if (!p.active) price.append(el('span', ` · ${t('hidden')}`, 'pill st-cancelled'));
    info.append(price);
    const edit = el('button', t('edit'), 'ghost'); edit.type = 'button';
    edit.onclick = () => { const f = $('product-form'); for (const k of ['id', 'sku', 'title', 'category', 'unit', 'min_qty']) f.elements[k].value = p[k]; f.elements.price.value = (p.price / 100).toFixed(2); f.elements.active.checked = !!p.active; f.scrollIntoView({ behavior: 'smooth' }); };
    row.append(info, edit); list.append(row);
  }
  const dl = $('category-list'); dl.replaceChildren(); for (const c of cats) { const o = el('option'); o.value = c; dl.append(o); }
}

function tab(name) {
  document.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  $('orders-view').hidden = name !== 'orders'; $('products-view').hidden = name !== 'products';
  if (name === 'products') safe(loadProducts); else safe(loadOrders);
}

$('login-form').onsubmit = e => safe(async () => {
  e.preventDefault(); await api('login', 'POST', Object.fromEntries(new FormData(e.target))); e.target.reset(); notice(''); await signedIn();
});
$('setup-form').onsubmit = e => safe(async () => {
  e.preventDefault(); const body = Object.fromEntries(new FormData(e.target)); await api('setup', 'POST', body);
  await api('login', 'POST', { email: body.email, password: body.password }); e.target.reset(); $('setup-panel').hidden = true; await signedIn();
});
$('logout').onclick = () => safe(async () => { await api('logout', 'POST', {}); signedOut(); });
$('product-form').onsubmit = e => safe(async () => {
  e.preventDefault(); const f = e.target; const v = Object.fromEntries(new FormData(f));
  const body = { sku: v.sku, title: v.title, category: v.category, unit: v.unit, price: Math.round(Number(v.price) * 100), min_qty: Number(v.min_qty), active: f.elements.active.checked };
  await api(`admin/products${v.id ? `/${v.id}` : ''}`, v.id ? 'PUT' : 'POST', body);
  f.reset(); f.elements.id.value = ''; notice(t('saved')); await loadProducts();
});
$('product-form').onreset = () => { $('product-form').elements.id.value = ''; };
document.querySelectorAll('[data-tab]').forEach(b => { b.onclick = () => tab(b.dataset.tab); });
$('copy-link').onclick = () => safe(async () => { await navigator.clipboard.writeText($('order-link').textContent); notice(t('copied')); });
$('lang').onclick = () => { setLang(LANG === 'ar' ? 'en' : 'ar'); money = moneyFormatter(store.currency); if (lastData) renderOrders(lastData); if (!$('products-view').hidden) safe(loadProducts); };

applyLang();
safe(async () => {
  const [health, catalog] = await Promise.all([api('health'), api('catalog')]);
  store = catalog.store; money = moneyFormatter(store.currency);
  $('store-name').textContent = store.name; document.title = store.name; $('demo-banner').hidden = !store.demo;
  $('setup-panel').hidden = !health.setup_required; if (health.setup_required) $('setup-panel').open = true;
  try { await api('me'); await signedIn(); } catch { signedOut(); }
});
