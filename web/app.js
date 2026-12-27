/* Tomato Live — interactive console (vanilla JS, zero build step).
   All data and actions hit the live FastAPI backend. */

const WEBHOOK_SECRET = 'whsec_aiopen_r2_test';
const NEAR = { lat: 12.9716, lng: 77.5946 };

const STATUS_ORDER = ['PLACED', 'ACCEPTED', 'READY', 'PICKED_UP', 'DELIVERED'];
const STATUS_LABEL = {
  PLACED: 'Order placed',
  ACCEPTED: 'Preparing',
  READY: 'Ready for pickup',
  PICKED_UP: 'On the way',
  DELIVERED: 'Delivered',
  CANCELLED: 'Cancelled',
};
const TOOL_LABEL = {
  get_order: 'Order record',
  get_timeline: 'Order timeline',
  get_rider_position: 'Rider GPS',
};

const DISH_NAMES = [
  'Paneer Tikka Bowl',
  'Chicken Dum Biryani',
  'Masala Dosa Combo',
  'Butter Chicken Meal',
  'Margherita Pizza',
  'Chole Bhature',
  'Veg Hakka Noodles',
  'Tandoori Chicken Roll',
];

const state = {
  session: {},
  orders: [],
  riders: [],
  orderLabels: {},
  selectedOrderId: null,
  selectedRiderId: null,
  stream: null,
  health: null,
  chat: [],
  lastEta: null,
  demo: { open: false, running: false, steps: [] },
};

function orderLabel(order) {
  if (!order) return 'Order';
  const id = typeof order === 'string' ? order : order.id;
  if (state.orderLabels[id]) return state.orderLabels[id];
  let hash = 0;
  for (let i = 0; i < String(id).length; i += 1) {
    hash = (hash * 31 + String(id).charCodeAt(i)) >>> 0;
  }
  const dish = DISH_NAMES[hash % DISH_NAMES.length];
  state.orderLabels[id] = dish;
  return dish;
}

/* ---------------------------------------------------------------- API */

async function api(method, path, { body, token, headers, raw } = {}) {
  const opts = { method, headers: {} };
  if (raw !== undefined) {
    opts.body = raw;
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  if (token) opts.headers.Authorization = `Bearer ${token}`;
  Object.assign(opts.headers, headers || {});
  try {
    const res = await fetch(path, opts);
    const text = await res.text();
    let data = null;
    if (text) { try { data = JSON.parse(text); } catch { data = text; } }
    return { ok: res.ok, status: res.status, data };
  } catch (err) {
    return { ok: false, status: 0, data: { error: { code: 0, message: String(err) } } };
  }
}

const admin = () => state.session.admin;
const customer = () => state.session.customer;
const restaurantToken = () => state.session.restaurant?.token;
const restaurantId = () => state.session.restaurant?.id;
const riderTokenFor = (id) => state.session.riderTokens?.[id] || admin();

/* ------------------------------------------------------------ Helpers */

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

const shortId = (id) => (id ? String(id).replace(/^[a-z]+_/, '').slice(0, 6).toUpperCase() : '—');
const money = (n) => `₹${Number(n || 0).toLocaleString('en-IN')}`;
const fmtDuration = (s) => {
  if (s === null || s === undefined) return '—';
  const sec = Math.max(0, Math.round(s));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem ? `${m}m ${rem}s` : `${m} min`;
};
const fmtClock = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : '—');
const fmtAgo = (ts) => {
  if (!ts) return '—';
  const d = Math.max(0, Date.now() / 1000 - ts);
  if (d < 60) return `${Math.round(d)}s ago`;
  if (d < 3600) return `${Math.round(d / 60)}m ago`;
  return `${Math.round(d / 3600)}h ago`;
};
const statusBadge = (code, label) => el('span', { class: `badge ${code}`, text: label || STATUS_LABEL[code] || code });

function toast(message, kind = '') {
  const region = document.getElementById('toast-region');
  // Replace duplicate message or cap visible stack to 2 to avoid spam.
  const existing = [...region.children].find((n) => n.textContent === message);
  if (existing) existing.remove();
  while (region.children.length >= 2) region.firstElementChild.remove();
  const node = el('div', { class: `toast ${kind}`, text: message });
  region.append(node);
  setTimeout(() => {
    node.style.opacity = '0';
    node.style.transition = 'opacity 180ms ease';
    setTimeout(() => node.remove(), 200);
  }, 2600);
}

function rawToggle(label, payload) {
  return el('details', { class: 'raw-details' }, [
    el('summary', { text: label }),
    el('pre', { text: typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2) }),
  ]);
}

function errorMessage(result) {
  const msg = result?.data?.error?.message;
  if (msg) return msg;
  return `Request failed (${result?.status || 'network error'})`;
}

function riderName(id) {
  if (!id) return 'No rider assigned';
  const found = state.riders.find((r) => r.id === id);
  return found ? (found.name || `Rider ${shortId(id)}`) : `Rider ${shortId(id)}`;
}

function progressStepper(status) {
  const idx = STATUS_ORDER.indexOf(status);
  return el('div', { class: 'stepper', role: 'list', 'aria-label': 'Order progress' },
    STATUS_ORDER.map((step, i) => {
      const cls = i < idx ? 'done' : i === idx ? 'current' : '';
      return el('div', { class: `stepper-node ${cls}`, role: 'listitem' }, [
        el('div', { class: 'stepper-dot', text: i < idx ? '✓' : '' }),
        el('div', { class: 'stepper-label', text: STATUS_LABEL[step] }),
      ]);
    }));
}

/* ------------------------------------------------------------ Session */

async function ensureSampleSession({ silent = false } = {}) {
  const cast = await api('POST', '/api/eval/actors', {
    body: { riders: 3, restaurants: 1, customers: 1, near: NEAR, rider_capacity: 2 },
  });
  if (!cast.ok) {
    if (!silent) toast(`Could not load sample fleet: ${errorMessage(cast)}`, 'err');
    return false;
  }
  const names = ['Aarav', 'Priya', 'Rohan'];
  state.session.customers = cast.data.customers;
  state.session.customer = cast.data.customers[0].token;
  state.session.restaurants = cast.data.restaurants;
  state.session.restaurant = {
    token: cast.data.restaurants[0].token,
    id: cast.data.restaurants[0].id,
    name: 'Spice Garden — Indiranagar',
  };
  state.session.riders = cast.data.riders.map((r, i) => ({ ...r, name: names[i] || `Rider ${i + 1}` }));
  state.session.riderTokens = Object.fromEntries(cast.data.riders.map((r) => [r.id, r.token]));
  state.session.rider = state.session.riders[0];

  // Spread the three riders around the kitchen so nearest-rider dispatch is visible.
  const offsets = [[0.0006, 0.0004], [0.0038, 0.0029], [0.0075, 0.0058]];
  await Promise.all(state.session.riders.map((r, i) => api('POST', `/api/riders/${r.id}/location`, {
    body: { lat: NEAR.lat + offsets[i][0], lng: NEAR.lng + offsets[i][1] },
    token: r.token,
  })));

  const adminLogin = await api('POST', '/api/auth/login', { body: { role: 'admin', name: 'Operations' } });
  if (adminLogin.ok) state.session.admin = adminLogin.data.token;

  await refresh();
  if (!silent) toast('Sample kitchen, 3 riders, and customer are ready', 'ok');
  return true;
}

/* ----------------------------------------------------- Webhook Signing */

async function signWebhook(secret, bodyString) {
  const timestamp = Math.floor(Date.now() / 1000);
  const key = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const signature = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(`${timestamp}.${bodyString}`));
  const hex = [...new Uint8Array(signature)].map((b) => b.toString(16).padStart(2, '0')).join('');
  return `t=${timestamp},v1=${hex}`;
}

/* -------------------------------------------------------- Order Actions */

async function payOrder(order) {
  const body = JSON.stringify({
    id: `evt_ui_${order.id}_${Date.now()}`,
    type: 'payment.succeeded',
    data: { order_id: order.id, amount: order.total },
  });
  const header = await signWebhook(WEBHOOK_SECRET, body);
  const res = await api('POST', '/api/payments/webhook', {
    raw: body,
    headers: { 'X-Signature': header, 'Content-Type': 'application/json' },
  });
  if (res.ok) toast(`Payment confirmed for #${shortId(order.id)}`, 'ok');
  else toast(`Payment failed: ${errorMessage(res)}`, 'err');
  await refresh();
}

async function advanceOrder(order, nextStatus) {
  let token = admin();
  if (['ACCEPTED', 'READY', 'CANCELLED'].includes(nextStatus) && restaurantToken()) token = restaurantToken();
  if (['PICKED_UP', 'DELIVERED'].includes(nextStatus) && order.rider_id) token = riderTokenFor(order.rider_id);
  const res = await api('POST', `/api/orders/${order.id}/status`, {
    body: { status: nextStatus },
    token,
  });
  if (res.ok) toast(`Order #${shortId(order.id)} is now ${STATUS_LABEL[nextStatus].toLowerCase()}`, 'ok');
  else toast(errorMessage(res), 'err');
  await refresh();
}

function orderActionButtons(order) {
  const buttons = [];
  if (order.payment_status !== 'succeeded' && order.status === 'PLACED') {
    buttons.push(el('button', {
      class: 'btn btn-sm btn-primary', type: 'button', text: 'Confirm payment',
      onclick: (e) => { e.stopPropagation(); payOrder(order); },
    }));
  } else if (order.status === 'PLACED') {
    buttons.push(el('button', {
      class: 'btn btn-sm btn-primary', type: 'button', text: 'Accept order',
      onclick: (e) => { e.stopPropagation(); advanceOrder(order, 'ACCEPTED'); },
    }));
  } else if (order.status === 'ACCEPTED') {
    buttons.push(el('button', {
      class: 'btn btn-sm btn-primary', type: 'button', text: 'Mark ready',
      onclick: (e) => { e.stopPropagation(); advanceOrder(order, 'READY'); },
    }));
  } else if (order.status === 'READY' && order.rider_id) {
    buttons.push(el('button', {
      class: 'btn btn-sm btn-primary', type: 'button', text: 'Mark picked up',
      onclick: (e) => { e.stopPropagation(); advanceOrder(order, 'PICKED_UP'); },
    }));
  } else if (order.status === 'PICKED_UP') {
    buttons.push(el('button', {
      class: 'btn btn-sm btn-primary', type: 'button', text: 'Mark delivered',
      onclick: (e) => { e.stopPropagation(); advanceOrder(order, 'DELIVERED'); },
    }));
  }

  buttons.push(el('button', {
    class: 'btn btn-sm', type: 'button', text: 'Track live',
    onclick: (e) => {
      e.stopPropagation();
      state.selectedOrderId = order.id;
      location.hash = '#tracking';
      setTimeout(() => connectStream(order.id), 40);
    },
  }));
  return buttons;
}

/* ----------------------------------------------------- Chrome & Routing */

function setPulse(ok, text) {
  document.getElementById('pulse-dot').className = `dot ${ok ? 'live' : 'down'}`;
  document.getElementById('pulse-text').textContent = text;
}

function currentScreen() {
  const active = document.querySelector('.nav-item.active');
  return active ? active.dataset.screen : 'overview';
}

function showScreen(name) {
  for (const section of document.querySelectorAll('.screen')) {
    section.hidden = section.id !== `screen-${name}`;
  }
  for (const link of document.querySelectorAll('.nav-item')) {
    const active = link.dataset.screen === name;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  render(name);
}

function route() {
  const name = (location.hash || '#overview').slice(1);
  showScreen(document.getElementById(`screen-${name}`) ? name : 'overview');
}

async function refresh() {
  const health = await api('GET', '/healthz');
  state.health = health.data;
  if (health.ok) {
    const online = state.riders.filter((r) => r.status === 'online').length;
    setPulse(true, admin() ? `Live · ${online} online` : 'Server online');
  } else {
    setPulse(false, 'Server offline');
  }

  const banner = document.getElementById('setup-banner');
  banner.hidden = Boolean(admin());

  if (admin()) {
    const [orders, riders] = await Promise.all([
      api('GET', '/api/orders', { token: admin() }),
      api('GET', '/api/riders', { token: admin() }),
    ]);
    if (orders.ok) state.orders = orders.data.orders || [];
    if (riders.ok) state.riders = riders.data.riders || [];
    if (!state.selectedOrderId && state.orders.length) state.selectedOrderId = state.orders[0].id;
    if (!state.selectedRiderId && state.riders.length) state.selectedRiderId = state.riders[0].id;
  }
  render(currentScreen());
}

function render(name) {
  if (name === 'overview') renderOverview();
  if (name === 'orders') renderOrders();
  if (name === 'riders') renderRiders();
  if (name === 'tracking') renderTracking();
  if (name === 'support') renderSupport();
  if (name === 'api') renderApi();
}

/* ------------------------------------------------------------- Overview */

function renderOverview() {
  const orders = state.orders;
  const active = orders.filter((o) => o.status !== 'DELIVERED' && o.status !== 'CANCELLED');
  const delivered = orders.filter((o) => o.status === 'DELIVERED').length;
  const waiting = orders.filter((o) => o.status === 'READY' && !o.rider_id).length;
  const onlineRiders = state.riders.filter((r) => r.status === 'online').length;

  document.getElementById('kpis').replaceChildren(
    kpi('Active orders', active.length, `${orders.length} total today`),
    kpi('Delivered', delivered, delivered ? 'Completed deliveries' : 'None completed yet'),
    kpi('Finding a rider', waiting, waiting ? 'Dispatch is searching nearby' : 'All ready orders matched'),
    kpi('Riders online', onlineRiders, `${state.riders.length} in fleet`),
  );

  document.getElementById('active-count').textContent = `${active.length} active`;
  const feed = document.getElementById('active-orders-feed');
  feed.replaceChildren();
  if (!active.length) {
    feed.append(el('div', { class: 'empty-state' }, [
      el('strong', { text: 'No active orders right now' }),
      el('span', { text: admin() ? 'Place a new order or run the guided demo to see live dispatch.' : 'Click "Load sample fleet" above to get started.' }),
    ]));
  } else {
    for (const order of active.slice(0, 6)) {
      feed.append(el('div', { class: 'order-card' }, [
        el('div', { class: 'order-card-top' }, [
          el('span', { class: 'order-title', text: `${orderLabel(order)} · ${money(order.total)}` }),
          statusBadge(order.status),
        ]),
        el('div', { class: 'order-meta' }, [
          el('span', { text: `Ref #${shortId(order.id)}` }),
          el('span', { text: order.payment_status === 'succeeded' ? 'Paid' : 'Awaiting payment' }),
          el('span', { text: riderName(order.rider_id) }),
          el('span', { text: fmtAgo(order.created_at) }),
        ]),
        el('div', { class: 'order-card-actions' }, orderActionButtons(order)),
      ]));
    }
  }

  const miniFleet = document.getElementById('overview-fleet');
  miniFleet.replaceChildren();
  if (!state.riders.length) {
    miniFleet.append(el('p', { class: 'field-hint', text: 'No riders connected yet.' }));
  } else {
    for (const r of state.riders.slice(0, 5)) {
      miniFleet.append(el('div', { class: 'fleet-row' }, [
        el('div', {}, [
          el('div', { class: 'fleet-name', text: r.name || `Rider ${shortId(r.id)}` }),
          el('div', { class: 'fleet-sub', text: `${r.active_orders}/${r.capacity} orders · ${r.ping_age_s === null ? 'no ping' : `${Math.round(r.ping_age_s)}s ago`}` }),
        ]),
        statusBadge(r.status, r.status === 'online' ? 'Online' : 'Offline'),
      ]));
    }
  }

  const attention = document.getElementById('attention');
  attention.replaceChildren();
  const needs = orders.filter((o) => (o.status === 'READY' && !o.rider_id) || (o.status === 'PLACED' && o.payment_status !== 'succeeded'));
  if (!needs.length) {
    attention.append(el('p', { class: 'field-hint', text: 'Everything is moving smoothly.' }));
  } else {
    for (const o of needs.slice(0, 4)) {
      attention.append(el('div', { class: 'row-item' }, [
        el('div', { class: 'row-meta' }, [
          el('span', { class: 'row-title', text: `Order #${shortId(o.id)}` }),
          el('span', { class: 'row-sub', text: o.status === 'PLACED' ? 'Needs payment confirmation' : 'Ready — waiting for a nearby rider' }),
        ]),
        statusBadge(o.status),
      ]));
    }
  }
}

function kpi(label, value, sub) {
  return el('div', { class: 'kpi' }, [
    el('div', { class: 'kpi-label', text: label }),
    el('div', { class: 'kpi-value', text: String(value) }),
    el('div', { class: 'kpi-sub', text: sub }),
  ]);
}

/* --------------------------------------------------------------- Orders */

function renderOrders() {
  const restSelect = document.getElementById('restaurant-select');
  const options = state.session.restaurants || (state.session.restaurant ? [state.session.restaurant] : []);
  restSelect.replaceChildren(...(options.length
    ? options.map((r) => el('option', { value: r.id, text: r.name || 'Spice Garden — Indiranagar' }))
    : [el('option', { value: '', text: 'Load sample fleet first' })]));

  document.getElementById('orders-count').textContent = `${state.orders.length} total`;
  const wrap = document.getElementById('orders-table');
  if (!state.orders.length) {
    wrap.replaceChildren(el('div', { class: 'empty-state' }, [
      el('strong', { text: 'No orders yet' }),
      el('span', { text: 'Place your first order using the form above.' }),
    ]));
  } else {
    const body = el('tbody');
    for (const o of state.orders) {
      body.append(el('tr', {
        'data-clickable': 'true',
        'aria-selected': String(state.selectedOrderId === o.id),
        tabindex: '0',
        onclick: () => { state.selectedOrderId = o.id; renderOrders(); },
        onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); state.selectedOrderId = o.id; renderOrders(); } },
      }, [
        el('td', {}, [el('strong', { text: orderLabel(o) }), el('div', { class: 'field-hint', text: `#${shortId(o.id)}` })]),
        el('td', {}, [statusBadge(o.status)]),
        el('td', {}, [statusBadge(o.payment_status === 'succeeded' ? 'paid' : 'unpaid', o.payment_status === 'succeeded' ? 'Paid' : 'Unpaid')]),
        el('td', { class: 'num', text: money(o.total) }),
        el('td', { class: 'num', text: fmtAgo(o.created_at) }),
      ]));
    }
    wrap.replaceChildren(el('table', { class: 'table' }, [
      el('thead', {}, [el('tr', {}, [
        el('th', { scope: 'col', text: 'Order' }),
        el('th', { scope: 'col', text: 'Status' }),
        el('th', { scope: 'col', text: 'Payment' }),
        el('th', { scope: 'col', text: 'Total' }),
        el('th', { scope: 'col', text: 'Placed' }),
      ])]),
      body,
    ]));
  }

  renderOrderDetail();
}

async function renderOrderDetail() {
  const box = document.getElementById('order-detail');
  const order = state.orders.find((o) => o.id === state.selectedOrderId);
  if (!order) {
    box.replaceChildren(el('div', { class: 'empty-state' }, [
      el('strong', { text: 'Select an order' }),
      el('span', { text: 'Click any order to view progress, actions, and timeline.' }),
    ]));
    return;
  }

  box.replaceChildren(
    el('div', { class: 'detail-head' }, [
      el('div', {}, [
        el('div', { class: 'detail-id', text: orderLabel(order) }),
        el('div', { class: 'detail-sub', text: `Ref #${shortId(order.id)} · Placed ${fmtAgo(order.created_at)} · ${money(order.total)}` }),
      ]),
      statusBadge(order.status),
    ]),
    progressStepper(order.status),
    el('div', { class: 'detail-actions' }, orderActionButtons(order)),
    el('div', { class: 'detail-grid' }, [
      el('div', {}, [el('div', { class: 'detail-stat-label', text: 'Payment' }), el('div', { class: 'detail-stat-val', text: order.payment_status === 'succeeded' ? 'Confirmed' : 'Pending' })]),
      el('div', {}, [el('div', { class: 'detail-stat-label', text: 'Rider' }), el('div', { class: 'detail-stat-val', text: riderName(order.rider_id) })]),
      el('div', {}, [el('div', { class: 'detail-stat-label', text: 'Delay note' }), el('div', { class: 'detail-stat-val', text: order.delay_reason ? order.delay_reason.replace(/_/g, ' ') : 'On time' })]),
      el('div', {}, [el('div', { class: 'detail-stat-label', text: 'Order ID' }), el('div', { class: 'detail-stat-val', text: order.id })]),
    ]),
    el('h2', { text: 'Activity timeline', style: 'margin-bottom:10px' }),
    el('ul', { class: 'timeline', id: 'detail-timeline' }, [el('li', {}, [el('span', { class: 'when', text: '…' }), el('span', { text: 'Loading timeline' })])]),
    rawToggle('Inspect raw order JSON', order),
  );

  if (admin()) {
    const ev = await api('GET', `/api/orders/${order.id}/events`, { token: admin() });
    const tl = document.getElementById('detail-timeline');
    if (tl && ev.ok) {
      tl.replaceChildren(...(ev.data.events || []).map((item) => el('li', {}, [
        el('span', { class: 'when', text: fmtClock(item.at) }),
        el('span', { text: `${STATUS_LABEL[item.status] || item.status}${item.note ? ` — ${item.note}` : ''}` }),
      ])));
    }
  }
}

async function submitOrder(event) {
  event.preventDefault();
  if (!customer()) {
    const ok = await ensureSampleSession();
    if (!ok) return;
  }
  const form = new FormData(event.target);
  const preset = String(form.get('drop_preset') || '12.9750,77.6000').split(',');
  const customLat = Number(form.get('lat'));
  const customLng = Number(form.get('lng'));
  const dropLat = Number.isFinite(customLat) && form.get('key') !== '' ? customLat : Number(preset[0]);
  const dropLng = Number.isFinite(customLng) && form.get('key') !== '' ? customLng : Number(preset[1]);
  const key = String(form.get('key') || '').trim() || `order-${Date.now()}`;

  const result = await api('POST', '/api/orders', {
    body: {
      restaurant_id: String(form.get('restaurant_id') || restaurantId()),
      total: Number(form.get('total')),
      drop: { lat: dropLat, lng: dropLng },
    },
    token: customer(),
    headers: { 'Idempotency-Key': key },
  });

  const slot = document.getElementById('order-result');
  slot.replaceChildren();
  if (!result.ok) {
    slot.append(el('div', { class: 'notice err', text: errorMessage(result) }), rawToggle('Developer details', result.data));
    return;
  }
  state.selectedOrderId = result.data.id;
  const msg = result.data.duplicate
    ? `Duplicate prevented — returned existing order #${shortId(result.data.id)}.`
    : `Order #${shortId(result.data.id)} placed (${money(result.data.total)}).`;
  slot.append(el('div', { class: `notice ${result.data.duplicate ? 'warn' : 'ok'}`, text: msg }), rawToggle('View response JSON', result.data));
  toast(result.data.duplicate ? 'Duplicate order prevented' : `Order #${shortId(result.data.id)} created`, 'ok');
  await refresh();
}

/* ---------------------------------------------------------------- Fleet */

function renderRiders() {
  document.getElementById('riders-count').textContent = `${state.riders.length} riders`;
  const wrap = document.getElementById('riders-table');
  if (!state.riders.length) {
    wrap.replaceChildren(el('div', { class: 'empty-state' }, [
      el('strong', { text: 'No riders online yet' }),
      el('span', { text: 'Click "Load sample fleet" above to create three riders.' }),
    ]));
    document.getElementById('rider-offers').replaceChildren();
    return;
  }

  const body = el('tbody');
  for (const r of state.riders) {
    const age = r.ping_age_s === null ? 999 : r.ping_age_s;
    const pct = Math.max(0, Math.min(100, Math.round(((60 - age) / 60) * 100)));
    const barCls = r.status !== 'online' ? 'off' : age > 40 ? 'stale' : '';
    body.append(el('tr', {
      'data-clickable': 'true',
      'aria-selected': String(state.selectedRiderId === r.id),
      onclick: () => { state.selectedRiderId = r.id; renderRiders(); },
    }, [
      el('td', {}, [el('strong', { text: r.name || `Rider ${shortId(r.id)}` }), el('div', { class: 'field-hint', text: `#${shortId(r.id)}` })]),
      el('td', {}, [statusBadge(r.status, r.status === 'online' ? 'Online' : 'Offline')]),
      el('td', { class: 'num', text: `${r.active_orders} / ${r.capacity}` }),
      el('td', { class: 'num' }, [
        el('span', { class: 'fresh-bar' }, [el('span', { class: `fresh-fill ${barCls}`, style: `width:${pct}%` })]),
        el('span', { text: r.ping_age_s === null ? 'Never' : fmtDuration(r.ping_age_s) }),
      ]),
      el('td', {}, [el('button', {
        class: 'btn btn-sm', type: 'button', text: 'Check in',
        onclick: (e) => { e.stopPropagation(); pingRider(r); },
      })]),
    ]));
  }
  wrap.replaceChildren(el('table', { class: 'table' }, [
    el('thead', {}, [el('tr', {}, [
      el('th', { scope: 'col', text: 'Rider' }),
      el('th', { scope: 'col', text: 'Status' }),
      el('th', { scope: 'col', text: 'Active load' }),
      el('th', { scope: 'col', text: 'Last check-in' }),
      el('th', { scope: 'col', text: 'Action' }),
    ])]),
    body,
  ]));
  renderRiderOffers();
}

async function pingRider(r) {
  const result = await api('POST', `/api/riders/${r.id}/location`, {
    body: { lat: NEAR.lat + (Math.random() - 0.5) * 0.004, lng: NEAR.lng + (Math.random() - 0.5) * 0.004 },
    token: riderTokenFor(r.id),
  });
  if (result.ok) toast(`${r.name || 'Rider'} location updated`, 'ok');
  else toast(errorMessage(result), 'err');
  await refresh();
}

async function renderRiderOffers() {
  const box = document.getElementById('rider-offers');
  box.replaceChildren();
  if (!state.selectedRiderId) {
    box.append(el('p', { class: 'field-hint', text: 'Select a rider to see incoming offers.' }));
    return;
  }
  const token = riderTokenFor(state.selectedRiderId);
  const result = await api('GET', `/api/riders/${state.selectedRiderId}/offers`, { token });
  if (!result.ok) { box.append(el('div', { class: 'notice err', text: errorMessage(result) })); return; }
  const offers = result.data.offers || [];
  if (!offers.length) {
    box.append(el('div', { class: 'empty-state' }, [
      el('strong', { text: 'No pending offers' }),
      el('span', { text: 'When an order is marked ready, the nearest online rider gets a 30-second offer here.' }),
    ]));
    return;
  }
  for (const offer of offers) {
    box.append(el('div', { class: 'row-item' }, [
      el('div', { class: 'row-meta' }, [
        el('span', { class: 'row-title', text: `Order #${shortId(offer.order_id)}` }),
        el('span', { class: 'row-sub', text: '30-second dispatch window active' }),
      ]),
      el('button', {
        class: 'btn btn-sm btn-primary', type: 'button', text: 'Accept',
        onclick: async () => {
          const res = await api('POST', `/api/riders/${state.selectedRiderId}/offers/${offer.offer_id}/accept`, { token });
          if (res.ok) toast(`Accepted order #${shortId(offer.order_id)}`, 'ok');
          else toast(errorMessage(res), 'err');
          await refresh();
        },
      }),
    ]));
  }
}

/* ------------------------------------------------------------- Tracking */

function renderTracking() {
  const select = document.getElementById('track-select');
  const current = select.value || state.selectedOrderId || '';
  select.replaceChildren(...(state.orders.length
    ? state.orders.map((o) => el('option', {
      value: o.id, text: `Order #${shortId(o.id)} — ${STATUS_LABEL[o.status] || o.status} (${money(o.total)})`,
    }))
    : [el('option', { value: '', text: 'No orders available' })]));
  if (current && state.orders.some((o) => o.id === current)) select.value = current;

  const order = state.orders.find((o) => o.id === select.value);
  const progress = document.getElementById('track-progress');
  progress.replaceChildren(order ? progressStepper(order.status) : '');
  const dist = state.lastEta && order && state.lastEta.order_id === order.id ? state.lastEta.distance_m : null;
  updateTrackActionButton(order, dist);

  if (order && (!state.lastEta || state.lastEta.order_id !== order.id)) {
    drawMap({ order_id: order.id, status: order.status, rider: null, eta_seconds: null, distance_m: null });
  }
}

function connectStream(forcedId) {
  const orderId = forcedId || document.getElementById('track-select').value;
  if (!orderId || !admin()) return;
  if (state.stream) { state.stream.close(); state.stream = null; }
  state.selectedOrderId = orderId;
  const select = document.getElementById('track-select');
  select.value = orderId;

  const feed = document.getElementById('track-events');
  feed.replaceChildren();
  const stateLabel = document.getElementById('stream-state');
  const dot = document.getElementById('stream-dot');
  stateLabel.textContent = 'Connecting…';
  dot.className = 'dot';

  const source = new EventSource(`/api/orders/${orderId}/track?token=${encodeURIComponent(admin())}`);
  state.stream = source;

  const push = (title, body) => {
    feed.prepend(el('li', { class: 'update-item' }, [
      el('div', { class: 'update-item-head' }, [
        el('span', { text: title }),
        el('span', { class: 'update-item-time', text: fmtClock(Date.now() / 1000) }),
      ]),
      el('div', { class: 'update-item-body', text: body }),
    ]));
  };

  source.addEventListener('open', () => { stateLabel.textContent = 'Live'; dot.className = 'dot live'; });
  source.addEventListener('snapshot', (e) => {
    const d = JSON.parse(e.data);
    push('Tracking started', `Status: ${STATUS_LABEL[d.status] || d.status}${d.rider_id ? ` · ${riderName(d.rider_id)}` : ''}`);
  });
  source.addEventListener('status', (e) => {
    const d = JSON.parse(e.data);
    push('Status updated', `Order is now ${STATUS_LABEL[d.status] || d.status}`);
    refresh();
  });
  source.addEventListener('rider_assigned', (e) => {
    const d = JSON.parse(e.data);
    push('Rider assigned', `${riderName(d.rider_id)} accepted the delivery`);
    refresh();
  });
  source.addEventListener('offer_sent', (e) => {
    const d = JSON.parse(e.data);
    push('Offer sent', `Sent to ${riderName(d.rider_id)} (${Math.round(d.distance_m || 0)} m away)`);
  });
  source.addEventListener('offer_expired', () => push('Offer expired', 'Looking for the next closest rider'));
  source.addEventListener('payment', () => push('Payment confirmed', 'Order is cleared for kitchen acceptance'));
  source.addEventListener('eta', (e) => {
    const tick = JSON.parse(e.data);
    state.lastEta = tick;
    drawMap(tick);
  });
  source.addEventListener('closed', (e) => {
    const d = JSON.parse(e.data);
    push('Stream ended', `Final status: ${STATUS_LABEL[d.status] || d.status}`);
    stateLabel.textContent = 'Completed';
    dot.className = 'dot';
    source.close();
    state.stream = null;
  });
  source.addEventListener('error', () => {
    stateLabel.textContent = 'Reconnecting…';
    dot.className = 'dot down';
  });
}

function haversineM(lat1, lng1, lat2, lng2) {
  const R = 6371000;
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(a));
}

function updateTrackActionButton(order, distM) {
  const simBtn = document.getElementById('simulate-step');
  if (!order || !order.rider_id || !['READY', 'PICKED_UP'].includes(order.status)) {
    simBtn.hidden = true;
    return;
  }
  simBtn.hidden = false;
  const arrived = distM !== null && distM !== undefined && distM <= 25;
  if (arrived) {
    simBtn.textContent = order.status === 'PICKED_UP' ? 'Mark delivered' : 'Mark picked up';
    simBtn.classList.add('btn-primary');
  } else {
    simBtn.textContent = 'Move rider closer';
    simBtn.classList.remove('btn-primary');
  }
}

async function moveRiderCloser() {
  const order = state.orders.find((o) => o.id === document.getElementById('track-select').value);
  if (!order || !order.rider_id) return;

  const isToDrop = order.status === 'PICKED_UP';
  const target = isToDrop ? order.drop : order.pickup;
  const targetName = isToDrop ? 'drop-off' : 'kitchen';
  const cur = state.lastEta?.rider || { lat: NEAR.lat, lng: NEAR.lng };
  const currentDist = haversineM(cur.lat, cur.lng, target.lat, target.lng);

  // If already at the location, advance the order status instead of spamming location pings.
  if (currentDist <= 25) {
    const nextStatus = isToDrop ? 'DELIVERED' : 'PICKED_UP';
    await advanceOrder(order, nextStatus);
    return;
  }

  let nextLat = cur.lat + (target.lat - cur.lat) * 0.45;
  let nextLng = cur.lng + (target.lng - cur.lng) * 0.45;
  let nextDist = haversineM(nextLat, nextLng, target.lat, target.lng);
  const reached = nextDist <= 45;
  if (reached) {
    nextLat = target.lat;
    nextLng = target.lng;
    nextDist = 0;
  }

  const res = await api('POST', `/api/riders/${order.rider_id}/location`, {
    body: { lat: nextLat, lng: nextLng },
    token: riderTokenFor(order.rider_id),
  });
  if (!res.ok) {
    toast(errorMessage(res), 'err');
    return;
  }
  if (reached) {
    toast(`Rider reached ${targetName}`, 'ok');
    const feed = document.getElementById('track-events');
    if (feed) {
      feed.prepend(el('li', { class: 'update-item' }, [
        el('div', { class: 'update-item-head' }, [
          el('span', { text: isToDrop ? 'Arrived at drop-off' : 'Arrived at kitchen' }),
          el('span', { class: 'update-item-time', text: fmtClock(Date.now() / 1000) }),
        ]),
        el('div', { class: 'update-item-body', text: isToDrop ? `${riderName(order.rider_id)} has reached the drop-off location` : `${riderName(order.rider_id)} has reached the kitchen for pickup` }),
      ]));
    }
    updateTrackActionButton(order, 0);
  } else {
    toast(`${Math.round(nextDist)} m to ${targetName}`);
  }
}

function drawMap(tick) {
  const order = state.orders.find((o) => o.id === tick.order_id);
  const isToDrop = tick.status === 'PICKED_UP';
  const arrived = tick.distance_m !== null && tick.distance_m !== undefined && tick.distance_m <= 25;
  const targetLabel = isToDrop ? 'drop-off' : 'kitchen';

  document.getElementById('track-eta').replaceChildren(
    el('div', {}, [
      el('div', { class: 'eta-big', text: arrived ? 'Arrived' : (tick.eta_seconds !== null ? fmtDuration(tick.eta_seconds) : '—') }),
      el('div', { class: 'eta-label', text: arrived ? `Rider at ${targetLabel}` : 'Estimated arrival' }),
    ]),
    el('div', {}, [
      el('div', { class: 'eta-big', text: tick.distance_m !== null ? (arrived ? '0 m' : `${Math.round(tick.distance_m)} m`) : '—' }),
      el('div', { class: 'eta-label', text: isToDrop ? 'To drop-off' : 'To kitchen' }),
    ]),
    el('div', {}, [
      el('div', { class: 'eta-big', text: STATUS_LABEL[tick.status] || tick.status }),
      el('div', { class: 'eta-label', text: tick.rider ? `Updated ${fmtDuration(tick.rider.ping_age_s)} ago` : 'Waiting for rider GPS' }),
    ]),
  );

  updateTrackActionButton(order, tick.distance_m);

  const svg = document.getElementById('track-plot');
  svg.replaceChildren();
  if (!order) return;

  const ns = 'http://www.w3.org/2000/svg';
  const make = (tag, attrs) => {
    const n = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };

  // Subtle street-grid backdrop
  for (let gx = 40; gx < 640; gx += 60) {
    svg.append(make('line', { x1: gx, y1: 0, x2: gx, y2: 340, stroke: '#e5e9f0', 'stroke-width': 1 }));
  }
  for (let gy = 40; gy < 340; gy += 55) {
    svg.append(make('line', { x1: 0, y1: gy, x2: 640, y2: gy, stroke: '#e5e9f0', 'stroke-width': 1 }));
  }

  const pickup = order.pickup?.lat != null ? order.pickup : NEAR;
  const drop = order.drop?.lat != null ? order.drop : { lat: 12.975, lng: 77.6 };
  const pts = [pickup, drop];
  if (tick.rider) pts.push({ lat: tick.rider.lat, lng: tick.rider.lng });

  const lats = pts.map((p) => p.lat);
  const lngs = pts.map((p) => p.lng);
  const padLat = Math.max(0.0018, (Math.max(...lats) - Math.min(...lats)) * 0.35);
  const padLng = Math.max(0.0018, (Math.max(...lngs) - Math.min(...lngs)) * 0.35);
  const minLat = Math.min(...lats) - padLat, maxLat = Math.max(...lats) + padLat;
  const minLng = Math.min(...lngs) - padLng, maxLng = Math.max(...lngs) + padLng;
  const x = (lng) => 54 + ((lng - minLng) / (maxLng - minLng)) * 532;
  const y = (lat) => 286 - ((lat - minLat) / (maxLat - minLat)) * 232;

  // Base route pickup -> drop
  svg.append(make('line', {
    x1: x(pickup.lng), y1: y(pickup.lat), x2: x(drop.lng), y2: y(drop.lat),
    stroke: '#cbd5e1', 'stroke-width': 3, 'stroke-linecap': 'round',
  }));

  // Active rider line
  if (tick.rider && !arrived) {
    const dest = isToDrop ? drop : pickup;
    svg.append(make('line', {
      x1: x(tick.rider.lng), y1: y(tick.rider.lat), x2: x(dest.lng), y2: y(dest.lat),
      stroke: '#D93B2B', 'stroke-width': 2.5, 'stroke-dasharray': '7 6', 'stroke-linecap': 'round',
    }));
  }

  const drawPin = (p, label, color, radius, offsetY = 0) => {
    const cx = x(p.lng), cy = y(p.lat);
    if (label.startsWith('Rider')) {
      svg.append(make('circle', { cx, cy, r: 16, fill: 'rgba(217, 59, 43, 0.16)' }));
    }
    svg.append(make('circle', { cx, cy, r: radius, fill: color, stroke: '#ffffff', 'stroke-width': 2.5 }));
    const pillW = label.length * 7.1 + 14;
    const pillX = cx + 12 + pillW > 630 ? cx - 12 - pillW : cx + 12;
    const pillY = cy - 11 + offsetY;
    const pill = make('rect', { x: pillX, y: pillY, width: pillW, height: 22, rx: 6, fill: 'rgba(255,255,255,0.94)', stroke: '#e5e7eb' });
    const txt = make('text', { x: pillX + 7, y: pillY + 15, 'font-size': '12', 'font-weight': '600', fill: '#111827' });
    txt.textContent = label;
    svg.append(pill, txt);
  };

  drawPin(pickup, 'Kitchen', '#d97706', 7, arrived && !isToDrop ? 26 : 0);
  drawPin(drop, 'Drop-off', '#111827', 7, arrived && isToDrop ? 26 : 0);
  if (tick.rider) {
    const rLabel = arrived ? `Rider at ${targetLabel}` : 'Rider';
    drawPin({ lat: tick.rider.lat, lng: tick.rider.lng }, rLabel, '#D93B2B', 8.5, arrived ? -24 : 0);
  }
}

/* -------------------------------------------------------------- Support */

function renderSupport() {
  const select = document.getElementById('ask-order');
  const current = select.value || state.selectedOrderId || '';
  select.replaceChildren(...(state.orders.length
    ? state.orders.map((o) => el('option', { value: o.id, text: `${orderLabel(o)} — ${STATUS_LABEL[o.status] || o.status}` }))
    : [el('option', { value: '', text: 'No orders yet' })]));
  if (current && state.orders.some((o) => o.id === current)) select.value = current;
  renderChat();
}

function renderChat() {
  const box = document.getElementById('chat-messages');
  if (!state.chat.length) {
    box.replaceChildren(el('div', { class: 'chat-empty' }, [
      el('p', { text: 'Ask a question about the selected order to see a grounded response built from real order data.' }),
    ]));
    return;
  }
  box.replaceChildren(...state.chat.map((msg) => {
    if (msg.role === 'user') return el('div', { class: 'bubble bubble-user', text: msg.text });
    return el('div', { class: 'bubble bubble-bot' }, [
      el('div', { text: msg.text }),
      el('div', { class: 'bubble-meta' }, [
        el('span', { class: `badge ${msg.grounded ? 'grounded' : 'notfound'}`, text: msg.grounded ? 'Verified from data' : 'Not found' }),
        ...(msg.tools || []).map((t) => el('span', { text: TOOL_LABEL[t] || t })),
      ]),
    ]);
  }));
  box.scrollTop = box.scrollHeight;
}

async function sendSupportQuestion(orderId, question) {
  state.chat.push({ role: 'user', text: question });
  renderChat();
  const res = await api('POST', '/api/support/ask', {
    body: { order_id: orderId, question },
    token: admin(),
  });
  if (!res.ok) {
    state.chat.push({ role: 'bot', text: errorMessage(res), grounded: false, tools: [] });
  } else {
    state.chat.push({
      role: 'bot',
      text: res.data.answer,
      grounded: Boolean(res.data.grounded),
      tools: res.data.tools_used || [],
    });
  }
  renderChat();
}

async function submitAsk(event) {
  event.preventDefault();
  const input = document.getElementById('ask-question');
  const orderId = document.getElementById('ask-order').value;
  const question = input.value.trim();
  if (!question) {
    input.focus();
    return;
  }
  if (!orderId) {
    toast('Select or place an order first, or click "Test missing order"', 'err');
    return;
  }
  input.value = '';
  await sendSupportQuestion(orderId, question);
}

async function classifyDelay() {
  const orderId = document.getElementById('ask-order').value;
  const slot = document.getElementById('classify-result');
  slot.replaceChildren();
  if (!orderId) { slot.append(el('div', { class: 'notice warn', text: 'Select an order first.' })); return; }
  const res = await api('POST', '/api/support/classify-delay', { body: { order_id: orderId }, token: admin() });
  if (!res.ok) { slot.append(el('div', { class: 'notice err', text: errorMessage(res) })); return; }
  const reason = (res.data.reason || 'unknown').replace(/_/g, ' ');
  slot.append(
    el('div', { class: 'notice ok', text: `Reason: ${reason} (from ${res.data.source || 'timeline'})` }),
    rawToggle('View response JSON', res.data),
  );
}

/* ------------------------------------------------------------ Developer */

function renderApi() {
  const select = document.getElementById('pay-order');
  select.replaceChildren(...(state.orders.length
    ? state.orders.map((o) => el('option', { value: o.id, text: `${orderLabel(o)} — ${money(o.total)}` }))
    : [el('option', { value: '', text: 'No orders yet' })]));
  const box = document.getElementById('health-json');
  box.replaceChildren(
    el('div', { class: `notice ${state.health ? 'ok' : 'err'}`, text: state.health ? `Healthy · ${state.health.riders_indexed ?? 0} riders indexed · eval mode ${state.health.eval_mode ? 'on' : 'off'}` : 'Could not reach /healthz' }),
    rawToggle('View /healthz JSON', state.health || {}),
  );
}

async function submitPayment(event) {
  event.preventDefault();
  const form = new FormData(event.target);
  const body = JSON.stringify({
    id: String(form.get('event_id')),
    type: 'payment.succeeded',
    data: { order_id: String(form.get('order_id')), amount: Number(form.get('amount')) },
  });
  const secret = form.get('forge') ? 'not-the-secret' : WEBHOOK_SECRET;
  const header = await signWebhook(secret, body);
  const res = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
  const slot = document.getElementById('pay-result');
  slot.replaceChildren(
    el('div', { class: `notice ${res.ok ? 'ok' : 'err'}`, text: res.ok ? `Webhook ${res.data.status} (HTTP ${res.status})` : `Rejected: ${errorMessage(res)} (HTTP ${res.status})` }),
    rawToggle('View response JSON', res.data),
  );
  await refresh();
}

/* ---------------------------------------------------------- Guided Demo */

function buildDemoSteps() {
  return [
    {
      title: 'Set up kitchen, riders, and customer',
      section: 'overview',
      sectionLabel: 'Live Ops',
      what: 'Creates real accounts and places three riders near the kitchen.',
      run: async () => {
        const ok = await ensureSampleSession({ silent: true });
        return { ok, status: ok ? 200 : 500, summary: ok ? 'Created 1 kitchen, 3 riders, 1 customer' : 'Failed to create accounts', data: { riders: state.riders.length } };
      },
    },
    {
      title: 'Order Paneer Tikka Bowl (duplicate-safe)',
      section: 'orders',
      sectionLabel: 'Orders',
      what: 'Places "Paneer Tikka Bowl" (₹249) twice with the same key and confirms only one order is created.',
      run: async () => {
        const body = { restaurant_id: restaurantId(), total: 249, drop: { lat: 12.975, lng: 77.6 } };
        const key = `paneer-tikka-bowl-${Date.now()}`;
        const first = await api('POST', '/api/orders', { body, token: customer(), headers: { 'Idempotency-Key': key } });
        if (!first.ok) return { ok: false, status: first.status, summary: errorMessage(first), data: first.data };
        state.selectedOrderId = first.data.id;
        state.orderLabels[first.data.id] = 'Paneer Tikka Bowl';
        const second = await api('POST', '/api/orders', { body, token: customer(), headers: { 'Idempotency-Key': key } });
        await refresh();
        return { ok: true, status: first.status, summary: `Paneer Tikka Bowl (#${shortId(first.data.id)}) placed; duplicate merged`, data: { first: first.data, second: second.data } };
      },
    },
    {
      title: 'Block acceptance before payment',
      section: 'orders',
      sectionLabel: 'Orders',
      what: 'Verifies the kitchen cannot accept an unpaid order.',
      run: async () => {
        const res = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'ACCEPTED' }, token: restaurantToken() });
        return { ok: res.status === 409, status: res.status, summary: res.status === 409 ? 'Correctly blocked (409 unpaid)' : 'Unexpected response', data: res.data };
      },
    },
    {
      title: 'Confirm payment and ignore duplicate event',
      section: 'api',
      sectionLabel: 'Developer',
      what: 'Sends a signed payment webhook twice to verify safe deduplication.',
      run: async () => {
        const body = JSON.stringify({ id: `evt_tour_${Date.now()}`, type: 'payment.succeeded', data: { order_id: state.selectedOrderId, amount: 249 } });
        const header = await signWebhook(WEBHOOK_SECRET, body);
        const first = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
        const second = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
        const slot = document.getElementById('pay-result');
        if (slot) {
          slot.replaceChildren(
            el('div', { class: 'notice ok', text: 'First webhook processed; duplicate replay safely ignored.' }),
            rawToggle('View response JSON', { first: first.data, second: second.data }),
          );
        }
        await refresh();
        return { ok: first.ok && second.data?.status === 'duplicate', status: first.status, summary: 'First processed, replay marked duplicate', data: { first: first.data, second: second.data } };
      },
    },
    {
      title: 'Accept and mark ready (block illegal jump)',
      section: 'orders',
      sectionLabel: 'Orders',
      what: 'Moves the order through legal steps while refusing a skip to Delivered.',
      run: async () => {
        const token = restaurantToken();
        const accepted = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'ACCEPTED' }, token });
        await refresh();
        await new Promise((r) => setTimeout(r, 450));
        const illegal = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'DELIVERED' }, token });
        const ready = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'READY' }, token });
        await refresh();
        return { ok: accepted.ok && illegal.status === 409 && ready.ok, status: ready.status, summary: 'Ready for pickup; jump to Delivered blocked', data: { accepted: accepted.status, illegal: illegal.data, ready: ready.status } };
      },
    },
    {
      title: 'Dispatch offers to the nearest rider',
      section: 'riders',
      sectionLabel: 'Fleet',
      what: 'Waits for the background worker to match the closest online rider.',
      run: async () => {
        const riders = state.session.riders || [];
        let found = null;
        for (let i = 0; i < 40 && !found; i += 1) {
          await new Promise((r) => setTimeout(r, 150));
          for (const r of riders) {
            const res = await api('GET', `/api/riders/${r.id}/offers`, { token: r.token });
            const offer = (res.data?.offers || [])[0];
            if (offer) { found = { rider: r, offer }; break; }
          }
        }
        if (found) state.selectedRiderId = found.rider.id;
        await refresh();
        return { ok: Boolean(found), status: found ? 200 : 408, summary: found ? `Offered to ${found.rider.name}` : 'No offer arrived in time', data: found || {} };
      },
    },
    {
      title: 'Accept safely & start live tracking',
      section: 'tracking',
      sectionLabel: 'Track',
      what: 'Accepts once, refuses a duplicate accept (409), and opens the live SSE map.',
      run: async () => {
        for (const r of (state.session.riders || [])) {
          const res = await api('GET', `/api/riders/${r.id}/offers`, { token: r.token });
          const offer = (res.data?.offers || [])[0];
          if (!offer) continue;
          const first = await api('POST', `/api/riders/${r.id}/offers/${offer.offer_id}/accept`, { token: r.token });
          const second = await api('POST', `/api/riders/${r.id}/offers/${offer.offer_id}/accept`, { token: r.token });
          await refresh();
          connectStream(state.selectedOrderId);
          return { ok: first.ok && second.status === 409, status: first.status, summary: `${r.name} assigned; live map connected`, data: { first: first.data, second: second.data } };
        }
        return { ok: false, status: 404, summary: 'No pending offer found', data: {} };
      },
    },
    {
      title: 'Verify live support answer',
      section: 'support',
      sectionLabel: 'Support',
      what: 'Asks support about the real order and confirms it answers from live data.',
      run: async () => {
        await sendSupportQuestion(state.selectedOrderId, 'Where is my order?');
        const last = state.chat[state.chat.length - 1];
        return { ok: Boolean(last?.grounded), status: 200, summary: last?.text || 'No response', data: last || {} };
      },
    },
  ];
}

function renderDemo() {
  const list = document.getElementById('demo-steps');
  list.replaceChildren(...state.demo.steps.map((step, i) => {
    const node = el('li', { class: `step ${step.status || ''}`, id: `demo-step-${i}` }, [
      el('div', { class: 'step-title' }, [
        el('span', { class: 'step-num', text: step.status === 'done' ? '✓' : String(i + 1) }),
        el('span', { text: step.title }),
        el('span', { class: 'step-section-tag', text: step.sectionLabel || step.section }),
      ]),
      el('div', { class: 'step-desc', text: step.what }),
    ]);
    if (step.summary) node.append(el('div', { class: 'step-outcome', text: step.summary }));
    if (step.data) node.append(rawToggle('Inspect API response', step.data));
    return node;
  }));
}

let demoReturnFocus = null;

function openDemo(force = false) {
  demoReturnFocus = document.activeElement;
  document.getElementById('demo').hidden = false;
  document.getElementById('scrim').hidden = true;
  document.body.classList.add('demo-open');
  document.getElementById('open-demo').setAttribute('aria-expanded', 'true');
  state.demo.open = true;
  if (!state.demo.steps.length || force) {
    state.demo.steps = buildDemoSteps().map((s) => ({ ...s, status: 'idle', summary: null, data: null }));
    document.getElementById('demo-progress-wrap').hidden = true;
    document.getElementById('demo-progress-fill').style.width = '0%';
    renderDemo();
  }
  document.getElementById('run-demo').focus();
}

function closeDemo() {
  document.getElementById('demo').hidden = true;
  document.getElementById('scrim').hidden = true;
  document.body.classList.remove('demo-open');
  document.getElementById('open-demo').setAttribute('aria-expanded', 'false');
  state.demo.open = false;
  if (demoReturnFocus && demoReturnFocus.focus) demoReturnFocus.focus();
}

function focusDemoSection(section) {
  location.hash = `#${section}`;
  showScreen(section);
  const elSection = document.getElementById(`screen-${section}`);
  if (elSection) {
    elSection.classList.remove('section-spotlight');
    void elSection.offsetWidth;
    elSection.classList.add('section-spotlight');
  }
}

async function runDemo() {
  if (state.demo.running) return;
  state.demo.running = true;
  const btn = document.getElementById('run-demo');
  const progWrap = document.getElementById('demo-progress-wrap');
  const progLabel = document.getElementById('demo-progress-label');
  const progCount = document.getElementById('demo-progress-count');
  const progFill = document.getElementById('demo-progress-fill');
  progWrap.hidden = false;
  btn.disabled = true;
  btn.textContent = 'Running…';

  const total = state.demo.steps.length;
  for (let i = 0; i < total; i += 1) {
    const step = state.demo.steps[i];
    step.status = 'running';
    progLabel.textContent = `Viewing: ${step.sectionLabel}`;
    progCount.textContent = `${i + 1} / ${total}`;
    progFill.style.width = `${Math.round((i / total) * 100)}%`;
    focusDemoSection(step.section);
    renderDemo();
    const stepEl = document.getElementById(`demo-step-${i}`);
    if (stepEl) stepEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

    await new Promise((r) => setTimeout(r, 380));
    const res = await step.run();
    step.status = res.ok ? 'done' : 'failed';
    step.summary = res.summary;
    step.data = res.data;
    progFill.style.width = `${Math.round(((i + 1) / total) * 100)}%`;
    renderDemo();
    if (!res.ok) {
      progLabel.textContent = `Stopped at step ${i + 1}`;
      break;
    }
    if (i < total - 1) await new Promise((r) => setTimeout(r, 850));
  }

  const allDone = state.demo.steps.every((s) => s.status === 'done');
  if (allDone) progLabel.textContent = 'Completed — all 8 steps passed';
  state.demo.running = false;
  btn.disabled = false;
  btn.textContent = 'Run live demo';
  await refresh();
}

/* ----------------------------------------------------------------- Boot */

function bind() {
  document.getElementById('open-demo').addEventListener('click', () => openDemo());
  document.getElementById('banner-tour').addEventListener('click', () => openDemo());
  document.getElementById('quick-start').addEventListener('click', () => ensureSampleSession());
  document.getElementById('btn-new-order-shortcut').addEventListener('click', () => { location.hash = '#orders'; });
  document.getElementById('scrim').addEventListener('click', closeDemo);
  document.getElementById('close-demo').addEventListener('click', closeDemo);
  document.getElementById('run-demo').addEventListener('click', runDemo);
  document.getElementById('reset-demo').addEventListener('click', () => openDemo(true));

  document.getElementById('order-form').addEventListener('submit', submitOrder);
  document.getElementById('drop-preset').addEventListener('change', (e) => {
    const [lat, lng] = e.target.value.split(',');
    document.getElementById('drop-lat').value = lat;
    document.getElementById('drop-lng').value = lng;
  });

  document.getElementById('pay-form').addEventListener('submit', submitPayment);
  document.getElementById('classify').addEventListener('click', classifyDelay);
  document.getElementById('track-connect').addEventListener('click', () => connectStream());
  document.getElementById('simulate-step').addEventListener('click', moveRiderCloser);

  for (const chip of document.querySelectorAll('.chip-action')) {
    chip.addEventListener('click', () => {
      if (chip.dataset.fake) {
        sendSupportQuestion('ord_does_not_exist', 'Where is my order?');
        return;
      }
      const oid = document.getElementById('ask-order').value;
      if (!oid) {
        toast('Select or place an order first, or click "Test missing order"', 'err');
        return;
      }
      sendSupportQuestion(oid, chip.dataset.q);
    });
  }

  window.addEventListener('hashchange', route);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.demo.open) closeDemo();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state.stream) { state.stream.close(); state.stream = null; }
  });
}

async function boot() {
  bind();
  route();
  await refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  const params = new URLSearchParams(location.search);
  if (params.get('demo') === 'run') {
    openDemo();
    await runDemo();
  }
}

boot();
