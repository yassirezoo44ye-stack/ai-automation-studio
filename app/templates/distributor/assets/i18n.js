'use strict';
/* Arabic and English interface strings. Product names come from the distributor's own catalog. */
const STRINGS = {
  ar: {
    tagline: 'اطلب بضاعتك من هاتفك، ويصلك تأكيد الموزّع',
    demo_banner: 'متجر تجريبي للعرض فقط: الأصناف والأسعار وهمية، ولن يُسلَّم أي طلب.',
    search: 'ابحث عن صنف أو رمز', all: 'الكل', min: 'الحد الأدنى', add: 'أضف', back_to_catalog: '→ العودة إلى الأصناف',
    your_order: 'طلبك', total: 'الإجمالي:', customer_name: 'اسمك', business_name: 'اسم المحل أو المطعم', phone: 'رقم الهاتف (واتساب إن أمكن)',
    emirate: 'الإمارة', area: 'المنطقة', area_hint: 'مثال: القوز، النهدة، الصناعية 6', address: 'العنوان أو أقرب معلم', address_hint: 'رقم المستودع أو المحل، الشارع',
    notes: 'ملاحظات للموزّع (اختياري)', notes_hint: 'وقت التسليم المفضّل، تعليمات أخرى',
    payment_note: 'هذا طلب وليس دفعًا. يؤكد الموزّع الأسعار والتسليم معك، والدفع عند الاستلام أو حسب الاتفاق.',
    send_order: 'إرسال الطلب', sending: 'جارٍ الإرسال…', order_received: 'تم استلام طلبك', order_number: 'رقم الطلب:', status: 'الحالة:',
    next_steps: 'سيتواصل معك الموزّع لتأكيد الطلب وموعد التسليم. احتفظ برقم الطلب.', refresh_status: 'تحديث الحالة', new_order: 'طلب جديد',
    recent_orders: 'طلباتك الأخيرة على هذا الهاتف', review_order: 'مراجعة الطلب', items: n => `${n} صنف`, remove: 'حذف',
    empty_catalog: 'لا توجد أصناف بعد. يضيفها الموزّع من لوحته.', empty_cart: 'لم تضف أي صنف بعد.', no_match: 'لا توجد نتائج.',
    below_min: (t, m, u) => `الحد الأدنى من «${t}» هو ${m} (${u}).`, fix_fields: 'أكمل الحقول المطلوبة.', bad_phone: 'أدخل رقمًا إماراتيًا، مثل 050 123 4567.',
    network: 'تعذّر الاتصال. تحقق من الإنترنت وحاول مرة أخرى؛ لن يتكرر طلبك.', qty: 'الكمية',
    st_pending: 'بانتظار تأكيد الموزّع', st_confirmed: 'تم التأكيد', st_out_for_delivery: 'في الطريق إليك', st_delivered: 'تم التسليم', st_cancelled: 'ملغي',
    em_dubai: 'دبي', em_sharjah: 'الشارقة', em_ajman: 'عجمان', em_abu_dhabi: 'أبوظبي', em_umm_al_quwain: 'أم القيوين', em_ras_al_khaimah: 'رأس الخيمة', em_fujairah: 'الفجيرة',
    dashboard: 'لوحة الموزّع', sign_in: 'تسجيل الدخول', sign_out: 'تسجيل الخروج', email: 'البريد الإلكتروني', password: 'كلمة المرور',
    setup_title: 'تهيئة حساب الموزّع (مرة واحدة)', setup_hint: 'انسخ رمز التهيئة من زر إعداد المتجر في Flow أو من الملف data/owner-setup.txt على الخادم.', setup_token: 'رمز التهيئة', setup_btn: 'إنشاء حساب الموزّع',
    tab_orders: 'الطلبات', tab_products: 'الأصناف', export: 'تصدير CSV', new_badge: 'جديد', refreshed: 'آخر تحديث', new_orders_arrived: n => `وصل ${n} طلب جديد`,
    f_all: 'الكل', no_orders: 'لا توجد طلبات في هذه القائمة.', call: 'اتصال', whatsapp: 'واتساب', act_confirmed: 'تأكيد', act_out_for_delivery: 'خرج للتوصيل', act_delivered: 'تم التسليم', act_cancelled: 'إلغاء',
    confirm_cancel: 'إلغاء هذا الطلب؟', product_form: 'إضافة أو تعديل صنف', sku: 'الرمز (اختياري)', title: 'اسم الصنف', category: 'الفئة', unit: 'وحدة البيع', unit_hint: 'مثال: كرتون 12 × 1 لتر',
    price: 'سعر الوحدة', min_qty: 'الحد الأدنى للطلب', active: 'متاح للطلب', save: 'حفظ', clear: 'صنف جديد', edit: 'تعديل', hidden: 'مخفي', saved: 'تم الحفظ', order_link: 'رابط الطلب لعملائك:', copy: 'نسخ', copied: 'تم النسخ',
  },
  en: {
    tagline: 'Order stock from your phone and get the distributor’s confirmation',
    demo_banner: 'Demo store only: items and prices are fictional and no order will be delivered.',
    search: 'Search item or code', all: 'All', min: 'Min.', add: 'Add', back_to_catalog: '← Back to items',
    your_order: 'Your order', total: 'Total:', customer_name: 'Your name', business_name: 'Shop or restaurant name', phone: 'Phone (WhatsApp if possible)',
    emirate: 'Emirate', area: 'Area', area_hint: 'e.g. Al Quoz, Al Nahda, Industrial Area 6', address: 'Address or landmark', address_hint: 'Warehouse or shop no., street',
    notes: 'Notes for the distributor (optional)', notes_hint: 'Preferred delivery time, other instructions',
    payment_note: 'This is an order request, not a payment. The distributor confirms prices and delivery with you; pay on delivery or on agreed terms.',
    send_order: 'Send order', sending: 'Sending…', order_received: 'Order received', order_number: 'Order number:', status: 'Status:',
    next_steps: 'The distributor will contact you to confirm the order and delivery time. Keep your order number.', refresh_status: 'Refresh status', new_order: 'New order',
    recent_orders: 'Your recent orders on this phone', review_order: 'Review order', items: n => `${n} item${n === 1 ? '' : 's'}`, remove: 'Remove',
    empty_catalog: 'No items yet. The distributor adds them from the dashboard.', empty_cart: 'You have not added any items yet.', no_match: 'No results.',
    below_min: (t, m, u) => `Minimum for “${t}” is ${m} (${u}).`, fix_fields: 'Please complete the required fields.', bad_phone: 'Enter a UAE number, e.g. 050 123 4567.',
    network: 'Connection failed. Check your internet and try again; your order will not be duplicated.', qty: 'Quantity',
    st_pending: 'Waiting for distributor', st_confirmed: 'Confirmed', st_out_for_delivery: 'Out for delivery', st_delivered: 'Delivered', st_cancelled: 'Cancelled',
    em_dubai: 'Dubai', em_sharjah: 'Sharjah', em_ajman: 'Ajman', em_abu_dhabi: 'Abu Dhabi', em_umm_al_quwain: 'Umm Al Quwain', em_ras_al_khaimah: 'Ras Al Khaimah', em_fujairah: 'Fujairah',
    dashboard: 'Distributor dashboard', sign_in: 'Sign in', sign_out: 'Sign out', email: 'Email', password: 'Password',
    setup_title: 'Set up the distributor account (once)', setup_hint: 'Copy the setup code from Store setup in Flow, or from data/owner-setup.txt on the server.', setup_token: 'Setup code', setup_btn: 'Create distributor account',
    tab_orders: 'Orders', tab_products: 'Items', export: 'Export CSV', new_badge: 'New', refreshed: 'Updated', new_orders_arrived: n => `${n} new order${n === 1 ? '' : 's'}`,
    f_all: 'All', no_orders: 'No orders in this list.', call: 'Call', whatsapp: 'WhatsApp', act_confirmed: 'Confirm', act_out_for_delivery: 'Out for delivery', act_delivered: 'Delivered', act_cancelled: 'Cancel',
    confirm_cancel: 'Cancel this order?', product_form: 'Add or edit an item', sku: 'Code (optional)', title: 'Item name', category: 'Category', unit: 'Selling unit', unit_hint: 'e.g. Carton 12 × 1 L',
    price: 'Unit price', min_qty: 'Minimum order', active: 'Available to order', save: 'Save', clear: 'New item', edit: 'Edit', hidden: 'Hidden', saved: 'Saved', order_link: 'Order link for your customers:', copy: 'Copy', copied: 'Copied',
  },
};
let LANG = 'ar';
try { const stored = localStorage.getItem('flow.lang'); if (stored === 'ar' || stored === 'en') LANG = stored; } catch { /* private mode: Arabic default */ }
function t(key, ...args) { const v = (STRINGS[LANG] || STRINGS.ar)[key] ?? STRINGS.ar[key] ?? key; return typeof v === 'function' ? v(...args) : v; }
function applyLang() {
  document.documentElement.lang = LANG; document.documentElement.dir = LANG === 'ar' ? 'rtl' : 'ltr';
  document.querySelectorAll('[data-i18n]').forEach(n => { n.textContent = t(n.dataset.i18n); });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(n => { n.placeholder = t(n.dataset.i18nPlaceholder); });
  const toggle = document.getElementById('lang'); if (toggle) toggle.textContent = LANG === 'ar' ? 'EN' : 'ع';
}
function setLang(lang) { LANG = lang; try { localStorage.setItem('flow.lang', lang); } catch { /* private mode */ } applyLang(); }
function moneyFormatter(currency) { const f = new Intl.NumberFormat(LANG === 'ar' ? 'ar-AE' : 'en-AE', { style: 'currency', currency }); return minor => f.format(minor / 100); }
function el(tag, text, className) { const n = document.createElement(tag); if (text !== undefined && text !== null) n.textContent = text; if (className) n.className = className; return n; }
async function api(path, method = 'GET', body) {
  let response;
  try { response = await fetch(`api/${path}`, { method, credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}) }); }
  catch { const e = new Error(t('network')); e.network = true; throw e; }
  let data; try { data = await response.json(); } catch { const e = new Error(t('network')); e.network = true; throw e; }
  if (!response.ok) { const e = new Error(typeof data.detail === 'string' ? data.detail : t('fix_fields')); e.status = response.status; throw e; }
  return data;
}
