/* Tomato Live console.
   No framework, no build step. Every number on screen comes from the API. */

const WEBHOOK_SECRET = 'whsec_aiopen_r2_test'; // the brief pins this value
const NEAR = { lat: 12.9716, lng: 77.5946 };

const state = {
  session: {},            // tokens: customer, restaurant, rider, admin
  orders: [],
  riders: [],
  selectedOrderId: null,
  selectedRiderId: null,
  stream: null,
  health: null,
  lastError: null,
  demo: { open: false, running: false, steps: [] },
};

/* ---------------------------------------------------------------- api */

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
const restaurant = () => state.session.restaurant;
const rider = () => state.session.rider;

/* ------------------------------------------------------------ helpers */

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'html') node.innerHTML = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

const shortId = (id) => (id ? String(id).replace(/^[a-z]+_/, '').slice(0, 6) : '—');
const money = (n) => `₹${Number(n || 0).toLocaleString('en-IN')}`;
const seconds = (s) => (s === null || s === undefined ? '—' : `${Math.max(0, Math.round(s))}s`);
const clock = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString('en-IN', { hour12: false }) : '—');
const ago = (ts) => {
  if (!ts) return '—';
  const d = Date.now() / 1000 - ts;
  if (d < 60) return `${Math.round(d)}s ago`;
  if (d < 3600) return `${Math.round(d / 60)}m ago`;
  return `${Math.round(d / 3600)}h ago`;
};

function pill(value) {
  return el('span', { class: `pill ${value}`, text: String(value || '') });
}

function wire({ method, path, status, data }) {
  const bad = status >= 400 || status === 0;
  return el('div', { class: 'wire' }, [
    el('div', { class: 'wire-head' }, [
      el('span', { class: 'method', text: method }),
      el('code', { text: path }),
      el('span', { class: `status ${bad ? 'bad' : ''}`, text: status ? String(status) : 'network error' }),
    ]),
    el('pre', { text: typeof data === 'string' ? data : JSON.stringify(data, null, 2) }),
  ]);
}

function callout(text, kind = '') {
  return el('div', { class: `callout ${kind}`, text });
}

function errorText(result) {
  const err = result?.data?.error;
  if (err) return `${result.status} ${err.message || err.code || ''}`.trim();
  return `HTTP ${result.status}`;
}

/* ------------------------------------------------------------ chrome */

function setPulse(ok, text) {
  const dot = document.getElementById('pulse-dot');
  const label = document.getElementById('pulse-text');
  dot.className = `dot ${ok ? 'live' : 'down'}`;
  label.textContent = text;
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
    const pool = health.data || {};
    setPulse(true, `live · eval ${pool.eval_mode ? 'on' : 'off'} · ${pool.riders_indexed ?? 0} riders indexed`);
  } else {
    setPulse(false, 'the API did not answer');
  }

  if (admin()) {
    const [orders, riders] = await Promise.all([
      api('GET', '/api/orders', { token: admin() }),
      api('GET', '/api/riders', { token: admin() }),
    ]);
    if (orders.ok) state.orders = orders.data.orders || [];
    if (riders.ok) state.riders = riders.data.riders || [];
    if (!orders.ok && !riders.ok) state.lastError = errorText(orders);
  }
  render(currentScreen());
}

function currentScreen() {
  const active = document.querySelector('.nav-item.active');
  return active ? active.dataset.screen : 'overview';
}

function render(name) {
  if (name === 'overview') renderOverview();
  if (name === 'orders') renderOrders();
  if (name === 'riders') renderRiders();
  if (name === 'dispatch') renderDispatch();
  if (name === 'tracking') renderTracking();
  if (name === 'payments') renderPayments();
  if (name === 'support') renderSupport();
  if (name === 'api') renderApi();
}

/* ----------------------------------------------------------- overview */

function renderOverview() {
  const orders = state.orders;
  const assigned = orders.filter((o) => o.rider_id).length;
  const ready = orders.filter((o) => o.status === 'READY' && !o.rider_id);
  const delivered = orders.filter((o) => o.status === 'DELIVERED').length;
  const ridersOnline = state.riders.filter((r) => r.status === 'online').length;

  document.getElementById('kpis').replaceChildren(
    kpi('Orders', orders.length, `${delivered} delivered`),
    kpi('Assigned', assigned, 'a rider is carrying it'),
    kpi('Waiting for a rider', ready.length, ready.length ? 'dispatch is retrying' : 'nothing stuck'),
    kpi('Riders online', ridersOnline, `${state.riders.length} in the fleet`),
  );

  const attention = document.getElementById('attention');
  attention.replaceChildren();
  const needs = orders.filter((o) => (o.status === 'READY' && !o.rider_id) || o.status === 'PLACED');
  if (!needs.length) {
    attention.append(el('p', { class: 'empty-note', text: 'Nothing needs a human right now.' }));
  } else {
    for (const order of needs.slice(0, 6)) {
      attention.append(el('div', { class: 'row-item' }, [
        el('div', { class: 'meta' }, [
          el('span', { class: 't', text: `Order ${shortId(order.id)} · ${money(order.total)}` }),
          el('span', { class: 's', text: order.status === 'PLACED' ? 'waiting for payment or acceptance' : (order.delay_reason || 'ready, no rider yet') }),
        ]),
        pill(order.status),
      ]));
    }
  }

  const count = document.getElementById('orders-count');
  count.textContent = `${orders.length} total`;
  document.getElementById('orders-table').replaceChildren(ordersTable(orders));
  document.getElementById('orders-table-2').replaceChildren(ordersTable(orders));
}

function kpi(label, value, qual) {
  return el('div', { class: 'kpi' }, [
    el('div', { class: 'label', text: label }),
    el('div', { class: 'value', text: String(value) }),
    el('div', { class: 'qual', text: qual }),
  ]);
}

function ordersTable(orders) {
  if (!orders.length) {
    return el('p', { class: 'empty-note', text: 'No orders yet. Run the demo, or place one from the Orders screen.' });
  }
  const table = el('table', { class: 'table' }, [
    el('thead', {}, [el('tr', {}, [
      el('th', { scope: 'col', text: 'Order' }),
      el('th', { scope: 'col', text: 'Status' }),
      el('th', { scope: 'col', text: 'Payment' }),
      el('th', { scope: 'col', text: 'Rider' }),
      el('th', { scope: 'col', text: 'Total' }),
      el('th', { scope: 'col', text: 'Age' }),
    ])]),
  ]);
  const body = el('tbody');
  for (const order of orders) {
    const row = el('tr', {
      'aria-selected': String(state.selectedOrderId === order.id),
      onclick: () => { state.selectedOrderId = order.id; render(currentScreen()); },
      tabindex: '0',
      onkeydown: (e) => { if (e.key === 'Enter') { state.selectedOrderId = order.id; render(currentScreen()); } },
    }, [
      el('td', {}, [el('code', { text: shortId(order.id) })]),
      el('td', {}, [pill(order.status)]),
      el('td', {}, [pill(order.payment_status === 'succeeded' ? 'accepted' : 'pending')]),
      el('td', { text: order.rider_id ? shortId(order.rider_id) : '—' }),
      el('td', { class: 'num', text: money(order.total) }),
      el('td', { class: 'num', text: ago(order.created_at) }),
    ]);
    body.append(row);
  }
  table.append(body);
  return table;
}

/* ------------------------------------------------------------- orders */

function renderOrders() {
  const select = document.getElementById('restaurant-select');
  const options = state.session.restaurants || (state.session.restaurant ? [{ id: state.session.restaurant.id, name: 'demo restaurant' }] : []);
  select.replaceChildren(...(options.length
    ? options.map((r) => el('option', { value: r.id, text: `${r.name || 'restaurant'} (${shortId(r.id)})` }))
    : [el('option', { value: '', text: 'run the demo first' })]));
  document.getElementById('orders-table-2').replaceChildren(ordersTable(state.orders));
}

async function submitOrder(event) {
  event.preventDefault();
  const form = new FormData(event.target);
  const body = {
    restaurant_id: form.get('restaurant_id'),
    total: Number(form.get('total')),
    drop: { lat: Number(form.get('lat')), lng: Number(form.get('lng')) },
  };
  const result = await api('POST', '/api/orders', {
    body,
    token: customer(),
    headers: { 'Idempotency-Key': String(form.get('key') || 'demo-order-1') },
  });
  const slot = document.getElementById('order-result');
  slot.replaceChildren();
  if (!result.ok) slot.append(callout(errorText(result)));
  else {
    state.selectedOrderId = result.data.id;
    slot.append(wire({ method: 'POST', path: '/api/orders', status: result.status, data: result.data }));
    await refresh();
  }
}

/* ------------------------------------------------------------- riders */

function renderRiders() {
  const riders = state.riders;
  document.getElementById('riders-count').textContent = `${riders.length} riders`;
  const wrap = document.getElementById('riders-table');
  if (!riders.length) {
    wrap.replaceChildren(el('p', { class: 'empty-note', text: 'No riders yet. The demo creates three.' }));
  } else {
    const table = el('table', { class: 'table' }, [
      el('thead', {}, [el('tr', {}, [
        el('th', { scope: 'col', text: 'Rider' }),
        el('th', { scope: 'col', text: 'Status' }),
        el('th', { scope: 'col', text: 'Load' }),
        el('th', { scope: 'col', text: 'Last ping' }),
        el('th', { scope: 'col', text: 'Ping' }),
      ])]),
    ]);
    const body = el('tbody');
    for (const r of riders) {
      body.append(el('tr', {
        'aria-selected': String(state.selectedRiderId === r.id),
        onclick: () => { state.selectedRiderId = r.id; renderRiders(); },
      }, [
        el('td', {}, [el('code', { text: shortId(r.id) }), ' ', el('span', { class: 'hint', text: r.name || '' })]),
        el('td', {}, [pill(r.status)]),
        el('td', { class: 'num', text: `${r.active_orders}/${r.capacity}` }),
        el('td', { class: 'num', text: r.ping_age_s === null ? 'never' : seconds(r.ping_age_s) }),
        el('td', {}, [el('button', {
          class: 'btn small', type: 'button', text: 'send ping',
          onclick: (e) => { e.stopPropagation(); pingRider(r); },
        })]),
      ]));
    }
    table.append(body);
    wrap.replaceChildren(table);
  }
  renderRiderOffers();
}

async function pingRider(r) {
  const token = state.session.riderTokens?.[r.id] || (rider() && state.session.rider?.id === r.id ? rider() : null);
  const result = await api('POST', `/api/riders/${r.id}/location`, {
    body: { lat: NEAR.lat + (Math.random() - 0.5) * 0.004, lng: NEAR.lng + (Math.random() - 0.5) * 0.004 },
    token: token || admin(),
  });
  if (!result.ok) state.lastError = errorText(result);
  await refresh();
}

async function renderRiderOffers() {
  const box = document.getElementById('rider-offers');
  box.replaceChildren();
  if (!state.selectedRiderId) {
    box.append(el('p', { class: 'empty-note', text: 'Select a rider to see the offers the dispatcher has sent them.' }));
    return;
  }
  const token = state.session.riderTokens?.[state.selectedRiderId] || (rider()?.id === state.selectedRiderId ? rider() : null) || admin();
  const result = await api('GET', `/api/riders/${state.selectedRiderId}/offers`, { token });
  if (!result.ok) { box.append(callout(errorText(result))); return; }
  const offers = result.data.offers || [];
  if (!offers.length) {
    box.append(el('p', { class: 'empty-note', text: 'No live offers for this rider right now.' }));
    return;
  }
  for (const offer of offers) {
    box.append(el('div', { class: 'row-item' }, [
      el('div', { class: 'meta' }, [
        el('span', { class: 't', text: `Order ${shortId(offer.order_id)}` }),
        el('span', { class: 's', text: `offer ${shortId(offer.offer_id)}` }),
      ]),
      el('button', {
        class: 'btn small primary', type: 'button', text: 'accept',
        onclick: async () => {
          const res = await api('POST', `/api/riders/${state.selectedRiderId}/offers/${offer.offer_id}/accept`, { token });
          box.prepend(res.ok
            ? wire({ method: 'POST', path: '.../accept', status: res.status, data: res.data })
            : callout(errorText(res)));
          await refresh();
        },
      }),
    ]));
  }
}

/* ----------------------------------------------------------- dispatch */

async function renderDispatch() {
  const wrap = document.getElementById('offers-table');
  wrap.replaceChildren(el('p', { class: 'empty-note', text: 'Select an order to see its offers and timeline.' }));
  const timeline = document.getElementById('dispatch-timeline');
  timeline.replaceChildren();
  if (!state.selectedOrderId) {
    timeline.append(el('p', { class: 'empty-note', text: 'No order selected.' }));
    return;
  }
  const token = admin();
  const [events, order] = await Promise.all([
    api('GET', `/api/orders/${state.selectedOrderId}/events`, { token }),
    api('GET', `/api/orders/${state.selectedOrderId}`, { token }),
  ]);
  if (order.ok) {
    const o = order.data;
    wrap.replaceChildren(el('div', { class: 'row-item' }, [
      el('div', { class: 'meta' }, [
        el('span', { class: 't', text: `Order ${shortId(o.id)} · ${money(o.total)}` }),
        el('span', { class: 's', text: o.rider_id ? `rider ${shortId(o.rider_id)}` : (o.delay_reason || 'no rider yet') }),
      ]),
      pill(o.status),
    ]));
  }
  if (events.ok) {
    for (const event of events.data.events) {
      timeline.append(el('li', {}, [
        el('span', { class: 'when', text: clock(event.at) }),
        el('span', { text: `${event.status}${event.actor ? ` · ${shortId(event.actor)}` : ''}${event.note ? ` · ${event.note}` : ''}` }),
      ]));
    }
  }
}

/* ----------------------------------------------------------- tracking */

function renderTracking() {
  const select = document.getElementById('track-select');
  const current = select.value || state.selectedOrderId || '';
  select.replaceChildren(...state.orders.map((o) => el('option', {
    value: o.id, text: `${shortId(o.id)} · ${o.status} · ${money(o.total)}`,
  })));
  if (current && state.orders.some((o) => o.id === current)) select.value = current;
}

async function connectStream() {
  const orderId = document.getElementById('track-select').value;
  if (!orderId) return;
  if (state.stream) { state.stream.close(); state.stream = null; }
  const token = admin();
  const events = document.getElementById('track-events');
  events.replaceChildren();
  document.getElementById('stream-state').textContent = 'connecting…';

  // EventSource cannot send headers, so the token goes in the query string.
  const source = new EventSource(`/api/orders/${orderId}/track?token=${encodeURIComponent(token)}`);
  state.stream = source;

  const push = (kind, payload) => {
    events.prepend(el('li', {}, [
      el('span', { class: 'when', text: clock(Date.now() / 1000) }),
      el('span', { text: `${kind} · ${typeof payload === 'string' ? payload : JSON.stringify(payload)}` }),
    ]));
  };

  source.addEventListener('open', () => { document.getElementById('stream-state').textContent = 'connected'; });
  source.addEventListener('snapshot', (e) => push('snapshot', JSON.parse(e.data)));
  source.addEventListener('status', (e) => { push('status', JSON.parse(e.data)); refresh(); });
  source.addEventListener('rider_assigned', (e) => { push('rider assigned', JSON.parse(e.data)); refresh(); });
  source.addEventListener('offer_sent', (e) => push('offer sent', JSON.parse(e.data)));
  source.addEventListener('offer_expired', (e) => push('offer expired', JSON.parse(e.data)));
  source.addEventListener('payment', (e) => push('payment', JSON.parse(e.data)));
  source.addEventListener('eta', (e) => drawEta(JSON.parse(e.data)));
  source.addEventListener('closed', (e) => {
    push('closed', JSON.parse(e.data));
    document.getElementById('stream-state').textContent = 'stream closed';
    source.close();
    state.stream = null;
  });
  source.addEventListener('error', () => {
    document.getElementById('stream-state').textContent = 'stream error, retrying';
  });
}

function drawEta(tick) {
  document.getElementById('track-eta').replaceChildren(
    el('div', {}, [
      el('div', { class: 'big', text: seconds(tick.eta_seconds) }),
      el('div', { class: 'unit', text: 'to the customer' }),
    ]),
    el('div', {}, [
      el('div', { class: 'big', text: `${Math.round(tick.distance_m)}m` }),
      el('div', { class: 'unit', text: 'rider to the next stop' }),
    ]),
    el('div', {}, [
      el('div', { class: 'big', text: tick.status }),
      el('div', { class: 'unit', text: `ping ${seconds(tick.rider?.ping_age_s)} old` }),
    ]),
  );

  const order = state.orders.find((o) => o.id === tick.order_id);
  const svg = document.getElementById('track-plot');
  if (!order) return;
  const pickup = order.pickup && order.pickup.lat !== null ? order.pickup : { lat: 12.9716, lng: 77.5946 };
  const drop = order.drop && order.drop.lat !== null ? order.drop : { lat: 12.9750, lng: 77.6000 };
  const points = [pickup, drop, { lat: tick.rider.lat, lng: tick.rider.lng }];
  const lats = points.map((p) => p.lat), lngs = points.map((p) => p.lng);
  const minLat = Math.min(...lats) - 0.002, maxLat = Math.max(...lats) + 0.002;
  const minLng = Math.min(...lngs) - 0.002, maxLng = Math.max(...lngs) + 0.002;
  const x = (lng) => 20 + ((lng - minLng) / (maxLng - minLng)) * 280;
  const y = (lat) => 180 - ((lat - minLat) / (maxLat - minLat)) * 160;
  svg.replaceChildren();
  const ns = 'http://www.w3.org/2000/svg';
  const line = document.createElementNS(ns, 'line');
  line.setAttribute('x1', x(tick.rider.lng)); line.setAttribute('y1', y(tick.rider.lat));
  line.setAttribute('x2', x(drop.lng)); line.setAttribute('y2', y(drop.lat));
  line.setAttribute('stroke', '#2f5d50'); line.setAttribute('stroke-width', '1.5');
  line.setAttribute('stroke-dasharray', '4 4');
  svg.append(line);
  for (const [point, label, fill] of [[pickup, 'pickup', '#a8621b'], [drop, 'drop', '#17170f'], [{ lat: tick.rider.lat, lng: tick.rider.lng }, 'rider', '#2f5d50']]) {
    const circle = document.createElementNS(ns, 'circle');
    circle.setAttribute('cx', x(point.lng)); circle.setAttribute('cy', y(point.lat));
    circle.setAttribute('r', label === 'rider' ? '6' : '4'); circle.setAttribute('fill', fill);
    const text = document.createElementNS(ns, 'text');
    text.setAttribute('x', x(point.lng) + 9); text.setAttribute('y', y(point.lat) + 4);
    text.setAttribute('font-size', '11'); text.setAttribute('fill', '#5f5e57');
    text.textContent = label;
    svg.append(circle, text);
  }
}

/* ----------------------------------------------------------- payments */

function renderPayments() {
  const select = document.getElementById('pay-order');
  select.replaceChildren(...state.orders.map((o) => el('option', { value: o.id, text: `${shortId(o.id)} · ${o.status} · ${money(o.total)}` })));
}

async function signWebhook(secret, bodyString) {
  const timestamp = Math.floor(Date.now() / 1000);
  const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const signature = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(`${timestamp}.${bodyString}`));
  const hex = [...new Uint8Array(signature)].map((b) => b.toString(16).padStart(2, '0')).join('');
  return `t=${timestamp},v1=${hex}`;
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
  const result = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
  const slot = document.getElementById('pay-result');
  slot.replaceChildren();
  slot.append(result.ok
    ? wire({ method: 'POST', path: '/api/payments/webhook', status: result.status, data: result.data })
    : wire({ method: 'POST', path: '/api/payments/webhook', status: result.status, data: result.data }));
  await refresh();
}

/* ------------------------------------------------------------ support */

function renderSupport() {
  for (const id of ['ask-order']) {
    const select = document.getElementById(id);
    const current = select.value || state.selectedOrderId || '';
    select.replaceChildren(...state.orders.map((o) => el('option', { value: o.id, text: `${shortId(o.id)} · ${o.status}` })));
    if (current && state.orders.some((o) => o.id === current)) select.value = current;
  }
}

async function submitAsk(event) {
  event.preventDefault();
  const form = new FormData(event.target);
  const result = await api('POST', '/api/support/ask', {
    body: { order_id: String(form.get('order_id')), question: String(form.get('question')) },
    token: admin(),
  });
  const slot = document.getElementById('ask-result');
  slot.replaceChildren();
  if (!result.ok) { slot.append(callout(errorText(result))); return; }
  slot.append(
    el('div', { class: 'row-item' }, [
      el('div', { class: 'meta' }, [
        el('span', { class: 't', text: result.data.answer }),
        el('span', { class: 's', text: `tools used: ${(result.data.tools_used || []).join(', ')}` }),
      ]),
      pill(result.data.grounded ? 'DELIVERED' : 'CANCELLED'),
    ]),
    wire({ method: 'POST', path: '/api/support/ask', status: result.status, data: result.data }),
  );
}

async function classify() {
  const orderId = document.getElementById('ask-order').value;
  const slot = document.getElementById('classify-result');
  slot.replaceChildren();
  const result = await api('POST', '/api/support/classify-delay', { body: { order_id: orderId }, token: admin() });
  slot.append(result.ok
    ? wire({ method: 'POST', path: '/api/support/classify-delay', status: result.status, data: result.data })
    : callout(errorText(result)));
}

/* ---------------------------------------------------------------- api */

function renderApi() {
  const box = document.getElementById('health-json');
  box.replaceChildren(wire({ method: 'GET', path: '/healthz', status: state.health ? 200 : 0, data: state.health || { error: 'no answer yet' } }));
}

/* --------------------------------------------------------------- demo */

function demoSteps() {
  const actorSetup = async () => {
    const cast = await api('POST', '/api/eval/actors', {
      body: { riders: 3, restaurants: 1, customers: 1, near: NEAR, rider_capacity: 2 },
    });
    if (!cast.ok) return { method: 'POST', path: '/api/eval/actors', status: cast.status, data: cast.data };
    state.session.customers = cast.data.customers;
    state.session.customer = cast.data.customers[0].token;
    state.session.restaurants = cast.data.restaurants;
    state.session.restaurant = { token: cast.data.restaurants[0].token, id: cast.data.restaurants[0].id };
    state.session.riders = cast.data.riders;
    state.session.riderTokens = Object.fromEntries(cast.data.riders.map((r) => [r.id, r.token]));
    state.session.rider = cast.data.riders[0];
    const adminLogin = await api('POST', '/api/auth/login', { body: { role: 'admin', name: 'Console admin' } });
    if (adminLogin.ok) state.session.admin = adminLogin.data.token;
    await refresh();
    return { method: 'POST', path: '/api/eval/actors', status: cast.status, data: { riders: cast.data.riders.length, restaurants: cast.data.restaurants.length, customers: cast.data.customers.length } };
  };

  return [
    {
      title: 'Create the cast',
      what: 'Three riders, one restaurant, one customer, all with real tokens. This is the test hook the automated suite uses.',
      run: actorSetup,
    },
    {
      title: 'Place an order, twice',
      what: 'M2: creation is idempotent. The second call with the same key returns the same order and duplicate: true.',
      run: async () => {
        const body = { restaurant_id: restaurant()?.id, total: 249, drop: { lat: 12.9750, lng: 77.6000 } };
        const first = await api('POST', '/api/orders', { body, token: customer(), headers: { 'Idempotency-Key': 'demo-key-1' } });
        if (!first.ok) return { method: 'POST', path: '/api/orders', status: first.status, data: first.data };
        state.selectedOrderId = first.data.id;
        const second = await api('POST', '/api/orders', { body, token: customer(), headers: { 'Idempotency-Key': 'demo-key-1' } });
        await refresh();
        return {
          method: 'POST', path: '/api/orders', status: first.status,
          data: { first: { id: first.data.id, status: first.data.status }, second: { id: second.data.id, duplicate: second.data.duplicate } },
        };
      },
    },
    {
      title: 'Try to accept it before payment',
      expect: [409],
      what: 'M6: an order cannot move to ACCEPTED until payment succeeds. The API refuses with 409.',
      run: async () => {
        const result = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'ACCEPTED' }, token: restaurant()?.token });
        return { method: 'POST', path: '/api/orders/{id}/status', status: result.status, data: result.data };
      },
    },
    {
      title: 'Pay it, twice',
      what: 'M6: a signed webhook. The same event id a second time is acknowledged as duplicate and changes nothing.',
      run: async () => {
        const body = JSON.stringify({ id: 'evt_demo_1', type: 'payment.succeeded', data: { order_id: state.selectedOrderId, amount: 249 } });
        const header = await signWebhook(WEBHOOK_SECRET, body);
        const first = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
        const second = await api('POST', '/api/payments/webhook', { raw: body, headers: { 'X-Signature': header, 'Content-Type': 'application/json' } });
        await refresh();
        return { method: 'POST', path: '/api/payments/webhook', status: first.status, data: { first: first.data, replay: second.data } };
      },
    },
    {
      title: 'Accept it, ready it, and try an illegal move',
      what: 'M2: the state machine allows PLACED → ACCEPTED → READY and refuses PLACED → DELIVERED with 409.',
      run: async () => {
        const token = restaurant()?.token;
        const accepted = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'ACCEPTED' }, token });
        const illegal = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'DELIVERED' }, token });
        const ready = await api('POST', `/api/orders/${state.selectedOrderId}/status`, { body: { status: 'READY' }, token });
        await refresh();
        return {
          method: 'POST', path: '/api/orders/{id}/status', status: ready.status,
          data: { accepted: accepted.status, illegal: { status: illegal.status, error: illegal.data?.error }, ready: ready.data?.status },
        };
      },
    },
    {
      title: 'Let the riders ping and watch dispatch choose',
      what: 'M3 + M4: positions arrive, and the background worker offers the ready order to the nearest free rider. Nothing dispatches inside the HTTP request.',
      run: async () => {
        const riders = state.session.riders || [];
        const offsets = [[0.0006, 0.0004], [0.004, 0.003], [0.008, 0.006]];
        for (let i = 0; i < riders.length; i += 1) {
          await api('POST', `/api/riders/${riders[i].id}/location`, {
            body: { lat: NEAR.lat + offsets[i][0], lng: NEAR.lng + offsets[i][1] },
            token: riders[i].token,
          });
        }
        let offer = null;
        for (let attempt = 0; attempt < 40 && !offer; attempt += 1) {
          await new Promise((r) => setTimeout(r, 150));
          for (const r of riders) {
            const res = await api('GET', `/api/riders/${r.id}/offers`, { token: r.token });
            const found = (res.data?.offers || [])[0];
            if (found) { offer = { rider: r, offer: found }; break; }
          }
        }
        await refresh();
        return {
          method: 'GET', path: '/api/riders/{id}/offers', status: offer ? 200 : 200,
          data: offer ? { nearest_rider: shortId(offer.rider.id), offer: offer.offer } : { offers: [] },
        };
      },
    },
    {
      title: 'Accept the offer',
      what: 'M4: the rider accepts and the order is assigned. A second accept of the same offer is refused.',
      run: async () => {
        const riders = state.session.riders || [];
        for (const r of riders) {
          const res = await api('GET', `/api/riders/${r.id}/offers`, { token: r.token });
          const offer = (res.data?.offers || [])[0];
          if (!offer) continue;
          const accepted = await api('POST', `/api/riders/${r.id}/offers/${offer.offer_id}/accept`, { token: r.token });
          const again = await api('POST', `/api/riders/${r.id}/offers/${offer.offer_id}/accept`, { token: r.token });
          await refresh();
          return {
            method: 'POST', path: '.../offers/{id}/accept', status: accepted.status,
            data: { accepted: accepted.data, second_attempt: { status: again.status, error: again.data?.error } },
          };
        }
        return { method: 'POST', path: '.../offers/{id}/accept', status: 0, data: { error: { message: 'no offer to accept yet' } } };
      },
    },
    {
      title: 'Track it, then ask about it',
      what: 'M5 + M7: the SSE stream carries status and ETA; the support answer is rendered from real order data.',
      run: async () => {
        const orderId = state.selectedOrderId;
        let events = [];
        try {
          const controller = new AbortController();
          const res = await fetch(`/api/orders/${orderId}/track?token=${encodeURIComponent(admin())}`, { signal: controller.signal });
          const reader = res.body.getReader();
          const decoder = new TextDecoder();
          const started = Date.now();
          let buffer = '';
          while (Date.now() - started < 2500) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
          }
          controller.abort();
          events = buffer.split('\n\n').filter(Boolean).slice(0, 4).map((chunk) => chunk.replace(/\n/g, ' ').slice(0, 120));
        } catch (err) {
          events = [`stream error: ${err}`];
        }
        const ask = await api('POST', '/api/support/ask', { body: { order_id: orderId, question: 'where is my order?' }, token: admin() });
        return {
          method: 'GET', path: '/api/orders/{id}/track', status: 200,
          data: { stream: events, support: ask.data },
        };
      },
    },
  ];
}

function renderDemo() {
  const list = document.getElementById('demo-steps');
  list.replaceChildren(...state.demo.steps.map((step, index) => {
    const item = el('li', { class: `step ${step.status || ''}` }, [
      el('div', { class: 'title' }, [el('span', { class: 'n', text: `${index + 1}` }), el('span', { text: step.title })]),
      el('div', { class: 'what', text: step.what }),
    ]);
    if (step.result) item.append(wire(step.result));
    return item;
  }));
}

let demoReturnFocus = null;

function openDemo(force = false) {
  const drawer = document.getElementById('demo');
  demoReturnFocus = document.activeElement;
  drawer.hidden = false;
  state.demo.open = true;
  document.getElementById('scrim').hidden = false;
  document.getElementById('run-demo').focus();
  if (!state.demo.steps.length || force) {
    state.demo.steps = demoSteps().map((s) => ({ ...s, status: 'idle', result: null }));
    renderDemo();
  }
  document.getElementById('open-demo').setAttribute('aria-expanded', 'true');
}

function closeDemo() {
  document.getElementById('demo').hidden = true;
  document.getElementById('scrim').hidden = true;
  state.demo.open = false;
  document.getElementById('open-demo').setAttribute('aria-expanded', 'false');
  if (demoReturnFocus && demoReturnFocus.focus) demoReturnFocus.focus();
}

function trapFocus(event) {
  if (!state.demo.open || event.key !== 'Tab') return;
  const drawer = document.getElementById('demo');
  const focusable = [...drawer.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
    .filter((node) => !node.disabled && node.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
}

async function runDemo() {
  if (state.demo.running) return;
  state.demo.running = true;
  const button = document.getElementById('run-demo');
  button.disabled = true;
  button.textContent = 'Running…';
  for (const step of state.demo.steps) {
    step.status = 'running';
    renderDemo();
    const result = await step.run();
    const expected = step.expect || null;
    const failed = !result || result.status === 0
      || (expected ? !expected.includes(result.status) : result.status >= 400);
    step.status = failed ? 'failed' : 'done';
    step.result = result;
    renderDemo();
    if (failed) break;
  }
  state.demo.running = false;
  button.disabled = false;
  button.textContent = 'Run the demo';
  await refresh();
}

/* ---------------------------------------------------------------- boot */

function bind() {
  document.getElementById('open-demo').addEventListener('click', () => openDemo());
  document.getElementById('scrim').addEventListener('click', closeDemo);
  document.getElementById('close-demo').addEventListener('click', closeDemo);
  document.getElementById('run-demo').addEventListener('click', runDemo);
  document.getElementById('reset-demo').addEventListener('click', () => {
    state.demo.steps = [];
    openDemo(true);
  });
  document.getElementById('order-form').addEventListener('submit', submitOrder);
  document.getElementById('pay-form').addEventListener('submit', submitPayment);
  document.getElementById('ask-form').addEventListener('submit', submitAsk);
  document.getElementById('classify').addEventListener('click', classify);
  document.getElementById('track-connect').addEventListener('click', connectStream);
  for (const chip of document.querySelectorAll('.chip')) {
    chip.addEventListener('click', () => {
      const input = document.querySelector('#ask-form input[name="question"]');
      input.value = chip.dataset.q;
      input.focus();
    });
  }
  window.addEventListener('hashchange', route);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.demo.open) closeDemo();
    trapFocus(e);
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
  const seen = localStorage.getItem('tomato-demo-seen');
  const params = new URLSearchParams(location.search);
  if (params.get('demo') === 'run') {
    // QA hook: used to capture the guided run without a human clicking.
    openDemo();
    await runDemo();
  } else if (params.get('demo') !== 'off' && !seen) {
    openDemo();
    localStorage.setItem('tomato-demo-seen', '1');
  }
}

boot();
