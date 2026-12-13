/* Inventory (admin only): materials bought in bulk, their stock and average cost, and the ledger of
   stock-in (purchases/receipts) and issue (used on a project) entries that move them - see app/inventory.py
   for how stock_qty/avg_rate are kept in step with that ledger, server side. This file never computes a
   balance itself; it only shows what the server already worked out. */
(() => {
  'use strict';

  const { $, h, clear, api, toast, confirm, plural, money, field, showFieldErrors, selectField, searchField, dateField, timeField, closeOnBack } = window.LD;

  const view = $('#view');
  const todayIso = () => new Date().toISOString().slice(0, 10);

  // The chevron only makes sense once you're a level deeper than the list - Inventory's own bottom tab
  // already gets you back to the list itself, same as Clients/Projects, so it stays hidden there and
  // only appears on a material, or a form, same as setAppbarBack repoints it below.
  const backLink = $('#appbar-back');
  const showBack = (visible) => { if (backLink) backLink.hidden = !visible; };

  // "+ Material" opens the same add-material form this button already sits on top of, so it's hidden
  // there (and restored everywhere else) - same idea as showBack above, just for the other appbar link.
  const addLink = $('.appbar-primary');
  const showAddLink = (visible) => { if (addLink) addLink.hidden = !visible; };

  /* ---------- which store (kohal, 2026-12-13: Nagpur / Dhanbad / Virtual local) ---------- */

  // The store Inventory is narrowed to, kept while moving between its tabs - '' is every store together. Forms start on it too.
  let storeFilter = '';
  const storeName = (stores, id) => ((stores || []).find((s) => String(s.id) === String(id)) || {}).name || '';
  const inStore = (row) => !storeFilter || String(row.store_id) === storeFilter;
  const shortStore = (name) => String(name || '').replace(/\s+store$/i, '');

  // The row of store chips under the tabs; picking one re-draws the page it sits on.
  function storeBar(stores, redraw) {
    const chip = (id, label) => h('button', {
      type: 'button', class: 'filter-chip', 'aria-pressed': String(storeFilter === String(id)),
      onclick: () => { storeFilter = String(id); redraw(); },
    }, label);
    return h('div', { class: 'stage-filter store-filter', role: 'group', 'aria-label': 'Store' },
      chip('', 'All stores'), ...stores.map((s) => chip(s.id, shortStore(s.name))));
  }

  // "Nagpur 6 · Dhanbad 4" - where a material's stock is, for the list when every store is showing.
  function whereStocked(m, stores) {
    const parts = stores.filter((s) => Number((m.store_stock || {})[s.id]) > 0).map((s) => `${shortStore(s.name)} ${m.store_stock[s.id]}`);
    return parts.length > 1 ? parts.join(' · ') : '';
  }

  /* ---------- the Materials / Material requests tab bar ---------- */

  // Three tabs at the top of Inventory, same pill shape as Projects' own section tabs (kohal, 2026-10-17:
  // "the approval request should go to a new subtab inside inventory called material requests"; restock
  // added 2026-10-21). `requestBadge`/`restockBadge` are each tab's own count, shown only while there is one.
  function inventoryTabs(active, requestBadge, restockBadge, stockInBadge) {
    const badge = (n) => (n ? h('span', { class: 'nav-badge' }, String(n)) : null);
    return h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Inventory section' },
      h('a', { class: 'filter-chip', href: '#', 'aria-current': active === 'list' ? 'page' : null }, 'Materials'),
      h('a', { class: 'filter-chip', href: '#requests', 'aria-current': active === 'requests' ? 'page' : null },
        'Material requests', badge(requestBadge)),
      h('a', { class: 'filter-chip', href: '#stockin', 'aria-current': active === 'stockin' ? 'page' : null },
        'Stock-in requests', badge(stockInBadge)),
      h('a', { class: 'filter-chip', href: '#restock', 'aria-current': active === 'restock' ? 'page' : null },
        'Restock', badge(restockBadge)));
  }

  /* ---------- list: every material, its stock and what it's worth ---------- */

  async function showList() {
    showBack(false);
    showAddLink(true);
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading inventory…'));
    let data;
    try { data = await api(`/api/inventory/materials${storeFilter ? `?store_id=${storeFilter}` : ''}`); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    const search = h('input', { type: 'search', placeholder: 'Search materials', 'aria-label': 'Search materials' });
    const count = h('p', { class: 'result-count', 'aria-live': 'polite' });
    const results = h('ul', { class: 'card-group' });

    function materialRow(m) {
      const where = storeFilter ? '' : whereStocked(m, data.stores);
      return h('li', {}, h('a', { class: 'p-row', href: `#m${m.id}` },
        h('span', { class: 'p-tile', 'data-status': m.is_active ? 'running' : 'planned', 'aria-hidden': 'true' }, (m.name[0] || '?').toUpperCase()),
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, m.name, !m.is_active ? h('span', { class: 'chip chip-off' }, 'Archived') : null),
          h('span', { class: 'row-sub' }, `${m.code} · ${m.stock_qty} ${m.unit || ''}`.trim(), ' in stock', where ? ` (${where})` : '',
            m.pending_requested_qty > 0 ? h('span', { class: 'chip chip-today' }, ` Needs ${m.pending_requested_qty} more`) : null)),
        h('span', { class: 'row-value' }, money(m.stock_value, data.currency)),
        h('span', { class: 'row-chevron', 'aria-hidden': 'true' }, '›')));
    }

    function refresh() {
      const q = search.value.trim().toLowerCase();
      const items = data.materials.filter((m) => !q || m.name.toLowerCase().includes(q));
      count.textContent = `${plural(items.length, 'material', 'materials')} · ${money(data.total_stock_value, data.currency)} in stock${storeFilter ? ` at ${storeName(data.stores, storeFilter)}` : ''}`;
      clear(results).append(...items.map(materialRow));
      if (!items.length) results.append(h('li', {}, h('p', { class: 'empty-state' }, data.materials.length
        ? 'No materials match this search.' : 'No materials yet. Add one to start tracking stock.')));
    }
    search.oninput = refresh;

    clear(view).append(h('div', {}, inventoryTabs('list', data.pending_request_count, data.restock_count, data.stock_in_request_count),
      storeBar(data.stores, showList), h('div', { class: 'filters' }, search), count, results));
    refresh();
  }

  /* ---------- Material requests: every pending issue, from any project, waiting on Inventory ---------- */

  // A transport-mode picker: the fixed list (TRANSPORT_MODES) plus "Other - specify", same escape-hatch
  // shape as unitPicker/supplierPicker above. `.value` is the chosen string either way.
  function transportModePicker(items, value) {
    const OTHER = '__other_transport__';
    const list = items.map((m) => ({ value: m, label: m }));
    const isOther = value && !items.includes(value);
    const options = [...list, { value: OTHER, label: 'Other - specify' }];
    const sel = selectField(options, isOther ? OTHER : (value || ''), { title: 'How was it transported', placeholder: 'Choose how' });
    const typed = h('input', { type: 'text', maxlength: 40, autocomplete: 'off', placeholder: 'Specify', value: isOther ? value : '' });
    typed.hidden = !isOther;
    typed.setAttribute('aria-label', 'Transport mode');
    const wrap = h('div', { class: 'category-picker' }, sel, typed);
    sel.addEventListener('change', () => {
      typed.hidden = sel.value !== OTHER;
      if (!typed.hidden) typed.focus();
    });
    Object.defineProperty(wrap, 'value', {
      get: () => (sel.value === OTHER ? typed.value.trim() : sel.value),
      configurable: true,
    });
    return wrap;
  }

  // Local-time "now", trimmed to minutes, in the shape <input type=datetime-local> and the server's own
  // fromisoformat() both read and write - no separate date+time picker needed for this one field.
  function nowForDatetimeLocal() {
    const d = new Date();
    d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    return d.toISOString().slice(0, 16);
  }

  // The approval form itself - who took the material out, how, and when (kohal, 2026-10-17: "there should
  // be a form of who took the material from inventory, how did he transport the material and at what day
  // and time"), plus the quantity actually handed over. Approving less than requested splits the shortfall
  // into a new pending request, flagged on the material from then on (see Material.pending_requested_qty).
  function approveRequestSheet(r, data, onDone) {
    const isReturn = r.kind === 'in';
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    // A return can't exceed what was claimed, but unlike an issue it's never also capped by current stock -
    // adding stock back can't go negative, so there's no second ceiling to take the min against here.
    const maxQty = isReturn ? Number(r.quantity) : Math.min(Number(r.quantity), Number(r.stock_qty));
    const qty = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: String(maxQty) });
    // Which store it is handed out of (or comes back into) - the one the project asked for, unless the material is in another.
    const storeSel = LD.storeField(data.stores, r.store_id);
    const hint = h('p', { class: 'hint' });
    const showHint = () => {
      const held = (r.store_stock || {})[storeSel.value] ?? 0;
      hint.textContent = isReturn ? `${r.quantity} ${r.unit || ''} to come back`.trim()
        : `${r.quantity} ${r.unit || ''} requested · ${held} ${r.unit || ''} in ${storeName(data.stores, storeSel.value)}`.trim();
    };
    storeSel.addEventListener('change', showHint);
    showHint();
    const givenBy = searchField(data.workers.map((w) => ({ value: w.id, label: w.name })), '',
      { placeholder: isReturn ? 'Who brought it back' : 'Who took it' });
    const transportMode = transportModePicker(data.transport_modes, '');
    // The app's own date and time pickers, not the browser's (kohal, 2026-11-08).
    const now = nowForDatetimeLocal();
    const transportedDay = dateField(now.slice(0, 10), { clearable: false });
    const transportedTime = timeField(now.slice(11, 16));

    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, isReturn ? 'Accept' : 'Approve');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      errEl.textContent = '';
      try {
        const res = await api(`/api/inventory/material-requests/${r.id}/approve`, {
          method: 'POST',
          body: {
            quantity: qty.value, store_id: Number(storeSel.value), given_by_worker_id: givenBy.value ? Number(givenBy.value) : null,
            transport_mode: transportMode.value, transported_at: `${transportedDay.value}T${transportedTime.value || '00:00'}`,
          },
        });
        finish();
        // A return never comes back with a remainder (see app/inventory.py's approve_material_request) -
        // approving less than claimed just means less actually came back, nothing still owed anyone.
        toast(res.remainder ? `Approved ${qty.value} - ${res.remainder.quantity} ${r.unit || ''} still pending`
          : (isReturn ? 'Return accepted' : 'Request approved'));
        onDone();
      } catch (err) {
        errEl.textContent = (err.fields && Object.values(err.fields)[0]) || err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
      h('h2', {}, `${isReturn ? 'Accept return' : 'Approve'} · ${r.material_name}`),
      hint,
      field('store_id', isReturn ? 'Back into store' : 'From store', storeSel),
      field('quantity', isReturn ? 'Quantity actually returned' : 'Quantity to hand over', qty),
      field('given_by_worker_id', isReturn ? 'Received by' : 'Given by', givenBy),
      field('transport_mode', 'Transport', transportMode),
      h('div', { class: 'field-row' }, field('transported_at', 'Date', transportedDay), field('transported_time', 'Time', transportedTime)),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn)));
    document.body.append(overlay);
    qty.focus();
  }

  async function rejectRequest(r, onDone) {
    const ok = await confirm("Reject this request? It never drew down stock, so there's nothing to undo.", { ok: 'Reject', danger: true, title: 'Reject request' });
    if (!ok) return;
    try {
      await api(`/api/inventory/material-requests/${r.id}/reject`, { method: 'POST' });
      toast('Request rejected');
      onDone();
    } catch (err) { toast(err.message, true); }
  }

  // A dealt-with request, same line shape as the pending ones below but Approved/Rejected instead of the
  // actions, and who decided it (kohal, 2026-10-19: "we need to show material request history as well
  // along with who approved it").
  function historyRow(r) {
    return h('li', { class: 'p-row' },
      h('span', { class: `chip ${r.status === 'approved' ? 'chip-active' : 'chip-off'}` }, r.status === 'approved' ? 'Approved' : 'Rejected'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'row-sub' },
          [fmtDate(r.entry_date),
            r.store_name,
            r.kind === 'in' ? 'Return' : null,
            `${r.quantity} ${r.unit || ''}`.trim(),
            r.project_title ? `${r.project_code} · ${r.project_title}` : null,
            r.created_by_name ? `Requested by ${r.created_by_name}` : null,
            r.approved_by_name ? `${r.status === 'approved' ? 'Approved' : 'Rejected'} by ${r.approved_by_name}` : null]
            .filter(Boolean).join(' · '))));
  }

  async function showRequests() {
    showBack(false);
    showAddLink(false);
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading requests…'));
    let data, history;
    try {
      [data, history] = await Promise.all([
        api('/api/inventory/material-requests'),
        api('/api/inventory/material-requests/history'),
      ]);
    } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    const reload = () => showRequests();
    const shown = data.requests.filter(inStore);
    const shownHistory = history.requests.filter(inStore);
    const rows = shown.map((r) => h('li', { class: 'p-row' },
      h('span', { class: 'chip chip-today' }, r.kind === 'in' ? 'Return' : 'Pending'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'row-sub' },
          [r.kind === 'in' ? `${r.quantity} ${r.unit || ''} to return`.trim() : `${r.quantity} ${r.unit || ''} requested`.trim(),
            r.store_name ? `${r.kind === 'in' ? 'Back into' : 'From'} ${r.store_name}` : null,
            r.kind === 'in' ? null : `${r.stock_qty} ${r.unit || ''} in stock`.trim(),
            r.project_title ? `${r.project_code} · ${r.project_title}` : null,
            // When it was asked for (kohal, 2026-11-08: "i wanna show date of request as well here") - a pending request's
            // entry_date is the day it was made; approving moves it to the day the material actually leaves.
            `Requested${r.created_by_name ? ` by ${r.created_by_name}` : ''} on ${fmtDate(r.entry_date)}`, r.note || null]
            .filter(Boolean).join(' · ')),
        h('span', { class: 'bill-links' },
          h('button', { type: 'button', class: 'link-btn', onclick: () => approveRequestSheet(r, data, reload) }, r.kind === 'in' ? 'Accept' : 'Approve'),
          h('button', { type: 'button', class: 'link-btn', onclick: () => rejectRequest(r, reload) }, 'Reject')))));

    clear(view).append(h('div', {},
      inventoryTabs('requests', data.requests.length, data.restock_count, data.stock_in_request_count),
      storeBar(data.stores, showRequests),
      shown.length
        ? h('ul', { class: 'card-group' }, rows)
        : h('p', { class: 'empty-state' }, 'No pending requests right now.'),
      h('div', { class: 'list-head' }, h('h2', {}, 'History')),
      shownHistory.length
        ? h('ul', { class: 'card-group' }, shownHistory.map(historyRow))
        : h('p', { class: 'empty-state' }, 'Nothing dealt with yet.')));
  }

  /* ---------- Stock-in requests: raised by anyone with Inventory access, approved by an accountant / office assistant / admin ---------- */

  async function showStockIns() {
    showBack(false);
    showAddLink(false);
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api('/api/inventory/stock-in-requests'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;
    const reload = () => showStockIns();
    const line = (r) => [fmtDate(r.entry_date), r.store_name, `${r.quantity} ${r.unit || ''}`.trim(), r.supplier_name, r.bill_no ? `Bill ${r.bill_no}` : null,
      r.created_by_name ? `Requested by ${r.created_by_name}` : null, r.note || null].filter(Boolean).join(' · ');
    const pending = data.requests.filter(inStore);
    const pendingRows = pending.map((r) => h('li', { class: 'p-row' },
      h('span', { class: 'chip chip-today' }, 'Pending'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'row-sub' }, line(r)),
        data.can_approve ? h('span', { class: 'bill-links' },
          h('button', { type: 'button', class: 'link-btn', onclick: () => approveOrRejectStockIn(r.material_id, r, true, reload) }, 'Approve'),
          h('button', { type: 'button', class: 'link-btn', onclick: () => approveOrRejectStockIn(r.material_id, r, false, reload) }, 'Reject')) : null),
      h('span', { class: 'row-value' }, money(r.total_cost, cur))));
    const historyShown = data.history.filter(inStore);
    const historyRows = historyShown.map((r) => h('li', { class: 'p-row' },
      h('span', { class: `chip ${r.status === 'approved' ? 'chip-active' : 'chip-off'}` }, r.status === 'approved' ? 'Approved' : 'Rejected'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'row-sub' }, [line(r), r.approved_by_name ? `${r.status === 'approved' ? 'Approved' : 'Rejected'} by ${r.approved_by_name}` : null].filter(Boolean).join(' · '))),
      h('span', { class: 'row-value' }, money(r.total_cost, cur))));
    clear(view).append(h('div', {},
      inventoryTabs('stockin', data.pending_request_count, data.restock_count, data.requests.length),
      storeBar(data.stores, showStockIns),
      h('div', { class: 'list-head' }, h('h2', {}, `${pending.length} waiting`)),
      data.can_approve ? null : h('p', { class: 'hint' }, 'An accountant, office assistant or the admin approves these.'),
      pending.length ? h('ul', { class: 'card-group' }, pendingRows) : h('p', { class: 'empty-state' }, 'No stock-in requests waiting.'),
      h('div', { class: 'list-head' }, h('h2', {}, 'History')),
      historyShown.length ? h('ul', { class: 'card-group' }, historyRows) : h('p', { class: 'empty-state' }, 'Nothing dealt with yet.')));
  }

  /* ---------- Restock: every material a pending request needs more of than is on hand ---------- */

  // kohal, 2026-10-21: "if the requested material quantity or the material itself is not available in the
  // inventory then in inventory (in a new subtab called restock) there should be an entry created saying
  // this material and min this much quantity needs to be restocked - required in this project". Read-only,
  // same as Material requests' own pending list - stocking it in happens from the material's own page
  // (tapping a row goes straight there), not from a form on this one.
  async function showRestock() {
    showBack(false);
    showAddLink(false);
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api('/api/inventory/restock'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    function restockRow(r) {
      const neededBy = r.projects
        .map((p) => (p.project_title ? `${p.project_code} · ${p.project_title} (${p.quantity} ${r.unit || ''})`.trim() : null))
        .filter(Boolean).join(', ');
      return h('li', {}, h('a', { class: 'p-row', href: `#m${r.material_id}` },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
          h('span', { class: 'row-sub' }, `${r.stock_qty} ${r.unit || ''} in ${r.store_name || 'stock'} · Required: ${neededBy}`.trim())),
        h('span', { class: 'row-value' }, `Restock ${r.restock_qty} ${r.unit || ''}`.trim()),
        h('span', { class: 'row-chevron', 'aria-hidden': 'true' }, '›')));
    }

    const shortRows = data.restock.filter(inStore);
    clear(view).append(h('div', {},
      inventoryTabs('restock', data.pending_request_count, data.restock.length, data.stock_in_request_count),
      storeBar(data.stores, showRestock),
      shortRows.length
        ? h('ul', { class: 'card-group' }, shortRows.map(restockRow))
        : h('p', { class: 'empty-state' }, 'Nothing short right now - every pending request fits inside current stock.')));
  }

  /* ---------- one material: stock, cost, and its movement history ---------- */

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const fmtDate = (iso) => { const [y, m, d] = iso.split('-').map(Number); return `${d} ${MONTHS[m - 1]} ${y}`; };

  async function archiveMaterial(material, toActive) {
    const verb = toActive ? 'Restore' : 'Archive';
    const ok = await confirm(`${verb} ${material.name}?`, { ok: verb });
    if (!ok) return;
    try {
      await api(`/api/inventory/materials/${material.id}`, { method: 'PATCH', body: { is_active: toActive } });
      toast(toActive ? 'Material restored' : 'Material archived');
      showDetail(material.id);
    } catch (err) { toast(err.message, true); }
  }

  // The bill (a photo or PDF of the receipt) isn't always to hand when the stock-in itself is logged, so
  // it's attached here, after the fact, from the material's own history - not part of the stock-in form.
  function billControl(materialId, mv, onChanged) {
    if (!mv.bill_url) {
      const fileInput = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp,application/pdf', hidden: true });
      fileInput.onchange = async () => {
        if (!fileInput.files.length) return;
        const body = new FormData();
        body.append('bill', fileInput.files[0]);
        try {
          const res = await fetch(`/api/inventory/materials/${materialId}/movements/${mv.id}/bill`, { method: 'POST', body, credentials: 'same-origin' });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || 'Could not upload the bill');
          toast('Bill added');
          onChanged();
        } catch (err) { toast(err.message, true); }
      };
      return h('label', { class: 'link-btn' }, 'Add bill', fileInput);
    }
    // Siblings, not wrapped in their own .bill-links span - movementRow puts the whole action row
    // (bill controls plus Edit/Delete) in one shared one below.
    return [
      h('a', { href: mv.bill_url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn' }, 'View bill'),
      h('button', {
        type: 'button', class: 'link-btn', onclick: async () => {
          const ok = await confirm('Remove this bill?', { ok: 'Remove', danger: true });
          if (!ok) return;
          try {
            await api(`/api/inventory/materials/${materialId}/movements/${mv.id}/bill`, { method: 'DELETE' });
            toast('Bill removed');
            onChanged();
          } catch (err) { toast(err.message, true); }
        },
      }, 'Remove'),
    ];
  }

  // A bulk-entry mistake can be on any field, not just quantity - this edits everything the entry was
  // ever saved with, same fields as its own add form (see movementForm below), just pre-filled and PATCHed
  // instead of POSTed. `data` is the material detail response (suppliers/workers/projects/currency) it was
  // loaded alongside.
  function editMovementSheet(materialId, mv, data, onSaved) {
    const isIn = mv.kind === 'in';
    const { currency } = data;
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const qty = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: mv.quantity });
    const rate = isIn ? h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: mv.rate }) : null;
    const supplierSel = isIn ? supplierPicker(data.suppliers.map((s) => ({ value: s.id, label: s.name })), mv.supplier_id ?? '') : null;
    const billNo = isIn ? h('input', { type: 'text', maxlength: 60, autocomplete: 'off', value: mv.bill_no || '' }) : null;
    const gstPercent = isIn ? h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: mv.gst_percent }) : null;
    const gstAmount = isIn ? h('input', { type: 'text', disabled: true, value: money(mv.gst_amount, currency) }) : null;
    const totalCost = isIn ? h('input', { type: 'text', disabled: true, value: money(mv.total_cost, currency) }) : null;
    // A project that's since been completed drops out of the "current projects" list this picker is
    // normally offered - keep this entry's own project selectable regardless, same as a lead's "previously
    // picked" enquired-by.
    const projectOptions = !isIn ? data.projects.map((p) => ({ value: p.id, label: `${p.code} · ${p.title}` })) : [];
    if (!isIn && mv.project_id && !projectOptions.some((o) => o.value === mv.project_id)) {
      projectOptions.push({ value: mv.project_id, label: mv.project_title ? `${mv.project_code} · ${mv.project_title}` : 'Previously picked' });
    }
    const project = !isIn ? searchField(projectOptions, mv.project_id ?? '', { placeholder: 'Choose a project' }) : null;
    const givenBy = !isIn ? searchField(data.workers.map((w) => ({ value: w.id, label: w.name })), mv.given_by_worker_id ?? '', { placeholder: 'Who gave it out' }) : null;
    const date = dateField(mv.entry_date, { placeholder: 'Date' });
    const note = h('input', { type: 'text', maxlength: 200, autocomplete: 'off', value: mv.note || '' });
    const storeSel = LD.storeField(data.stores, mv.store_id);

    if (isIn) {
      const recalc = () => {
        const q = Number(qty.value) || 0;
        const r = Number(rate.value) || 0;
        const g = Number(gstPercent.value) || 0;
        const amount = q * r;
        const gst = amount * g / 100;
        gstAmount.value = money(gst, currency);
        totalCost.value = money(amount + gst, currency);
      };
      [qty, rate, gstPercent].forEach((el) => el.addEventListener('input', recalc));
    }

    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, 'Save');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      errEl.textContent = '';
      if (isIn && supplierSel.newSupplierName) {
        try {
          const created = await api('/api/inventory/suppliers', { method: 'POST', body: { name: supplierSel.newSupplierName } });
          data.suppliers.push(created.supplier);
          supplierSel.setOptions(data.suppliers.map((s) => ({ value: s.id, label: s.name })));
          supplierSel.value = created.supplier.id;
        } catch (err) {
          errEl.textContent = (err.fields && err.fields.name) || err.message;
          saveBtn.disabled = false;
          return;
        }
      }
      const body = { quantity: qty.value, entry_date: date.value, note: note.value, store_id: Number(storeSel.value) };
      if (isIn) Object.assign(body, {
        rate: rate.value, supplier_id: supplierSel.value || null, bill_no: billNo.value,
        gst_percent: gstPercent.value || '0',
      });
      else Object.assign(body, { project_id: project.value ? Number(project.value) : null, given_by_worker_id: givenBy.value ? Number(givenBy.value) : null });
      try {
        await api(`/api/inventory/materials/${materialId}/movements/${mv.id}`, { method: 'PATCH', body });
        finish();
        toast('Entry updated');
        onSaved();
      } catch (err) {
        errEl.textContent = err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
      h('h2', {}, isIn ? 'Edit stock in' : 'Edit issue'),
      field('store_id', isIn ? 'Into store' : 'From store', storeSel),
      field('quantity', 'Quantity', qty),
      isIn ? field('rate', 'Purchase cost', rate) : field('project_id', 'Project', project),
      isIn ? field('supplier_id', 'Supplier name', supplierSel) : field('given_by_worker_id', 'Given by', givenBy),
      isIn ? field('bill_no', 'Bill no', billNo) : null,
      isIn ? field('gst_percent', 'GST %', gstPercent) : null,
      isIn ? field('gst_amount', 'GST amt', gstAmount) : null,
      isIn ? field('total_cost', 'Total cost', totalCost) : null,
      field('entry_date', 'Date', date),
      field('note', 'Remarks', note),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn)));
    document.body.append(overlay);
    qty.focus();
  }

  async function deleteMovement(materialId, mv, onChanged) {
    const ok = await confirm(`Delete this ${mv.kind === 'in' ? 'stock-in' : 'issue'} entry? Stock and average cost will be recalculated.`, { ok: 'Delete', danger: true });
    if (!ok) return;
    try {
      await api(`/api/inventory/materials/${materialId}/movements/${mv.id}`, { method: 'DELETE' });
      toast('Entry deleted');
      onChanged();
    } catch (err) { toast(err.message, true); }
  }

  // Pending/rejected show right next to the +Stock in / -Issued chip (approved is the common case, so it
  // gets no chip of its own - see MaterialMovement.status).
  function statusChip(mv) {
    if (mv.status === 'pending') return h('span', { class: 'chip chip-today' }, 'Pending approval');
    if (mv.status === 'rejected') return h('span', { class: 'chip chip-off' }, 'Rejected');
    return null;
  }

  async function approveOrRejectStockIn(materialId, mv, approve, onChanged) {
    const label = approve ? 'Approve' : 'Reject';
    if (!approve) {
      const sure = await confirm(`Reject this stock-in? It never counted toward stock, so there's nothing to undo.`, { ok: 'Reject', danger: true, title: 'Reject stock-in' });
      if (!sure) return;
    }
    try {
      await api(`/api/inventory/materials/${materialId}/movements/${mv.id}/${approve ? 'approve' : 'reject'}`, { method: 'POST' });
      toast(approve ? 'Stock-in approved' : 'Stock-in rejected');
      await onChanged();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function movementRow(materialId, mv, data, onChanged) {
    const isIn = mv.kind === 'in';
    const { currency } = data;
    const extra = isIn
      ? [mv.supplier_name, mv.bill_no ? `Bill ${mv.bill_no}` : null, mv.payment_mode ? (mv.payment_mode === 'credit' ? 'Credit' : 'Cash') : null, mv.payment_account || null]
      : [mv.given_by_name ? `Given by ${mv.given_by_name}` : null];
    const canApprove = isIn && mv.status === 'pending' && data.can_approve_stock_in;
    return h('li', { class: 'p-row' },
      h('span', { class: `chip ${isIn ? 'chip-active' : 'chip-off'}` }, isIn ? '+ Stock in' : '− Issued'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${mv.quantity} ${isIn ? 'at ' + money(mv.rate, currency) : ''}`.trim(), ' ', statusChip(mv)),
        h('span', { class: 'row-sub' }, [fmtDate(mv.entry_date), mv.store_name, mv.project_title ? `${mv.project_code} · ${mv.project_title}` : null, ...extra, mv.note || null, mv.created_by_name ? `by ${mv.created_by_name}` : null].filter(Boolean).join(' · ')),
        h('span', { class: 'bill-links' },
          isIn ? billControl(materialId, mv, onChanged) : null,
          h('button', { type: 'button', class: 'link-btn', onclick: () => editMovementSheet(materialId, mv, data, onChanged) }, 'Edit'),
          h('button', { type: 'button', class: 'link-btn', onclick: () => deleteMovement(materialId, mv, onChanged) }, 'Delete'),
          canApprove ? h('button', { type: 'button', class: 'link-btn', onclick: () => approveOrRejectStockIn(materialId, mv, true, onChanged) }, 'Approve') : null,
          canApprove ? h('button', { type: 'button', class: 'link-btn', onclick: () => approveOrRejectStockIn(materialId, mv, false, onChanged) }, 'Reject') : null)),
      h('span', { class: 'row-value' }, money(isIn ? mv.total_cost : mv.amount, currency)));
  }

  async function showDetail(id) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading material…'));
    let data;
    try { data = await api(`/api/inventory/materials/${id}`); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message, ' ', h('a', { href: '#' }, 'Back to inventory'))); return; }
    const m = data.material;
    showBack(true);
    showAddLink(true);
    LD.setAppbarBack?.('Inventory', '#');

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'p-head' },
        h('h2', {}, m.name, !m.is_active ? h('span', { class: 'chip chip-off' }, ' Archived') : null),
        h('a', { class: 'btn small', href: `#m${m.id}/edit` }, 'Edit')),
      h('p', { class: 'hint' }, m.code),
      m.pending_requested_qty > 0
        ? h('p', { class: 'form-error' }, `⚠ ${m.pending_requested_qty} ${m.unit || ''} still needed - stock in at least this much to clear what's waiting (see Material requests).`.trim())
        : null,
      h('div', { class: 'client-stats' },
        h('div', { class: 'stat' },
          h('span', { class: 'stat-label' }, 'Stock on hand'),
          h('span', { class: 'stat-value is-text' }, `${m.stock_qty} ${m.unit || ''}`.trim())),
        h('div', { class: 'stat' },
          h('span', { class: 'stat-label' }, 'Average cost'),
          h('span', { class: 'stat-value is-text' }, money(m.avg_rate, data.currency))),
        h('div', { class: 'stat' },
          h('span', { class: 'stat-label' }, 'Stock value'),
          h('span', { class: 'stat-value is-text' }, money(m.stock_value, data.currency)))),
      h('ul', { class: 'store-stock' }, data.stores.map((s) => h('li', {},
        h('span', {}, s.name), h('strong', {}, `${(m.store_stock || {})[s.id] || 0} ${m.unit || ''}`.trim())))),
      h('div', { class: 'form-actions' },
        h('a', { class: 'btn primary', href: `#m${m.id}/stock-in` }, '+ Stock in'),
        h('button', { class: `btn small ${m.is_active ? 'danger' : ''}`, type: 'button', onclick: () => archiveMaterial(m, !m.is_active) }, m.is_active ? 'Archive' : 'Restore')),
      h('section', { class: 'p-section' },
        h('h3', {}, 'History'),
        data.movements.length
          ? h('ul', { class: 'card-group' }, data.movements.map((mv) => movementRow(m.id, mv, data, () => showDetail(id))))
          : h('p', { class: 'hint' }, 'No stock-in or issue entries yet.'))));
  }

  /* ---------- add / edit a material ---------- */

  // `data` (suppliers + currency, from GET /api/inventory/materials) is only needed while adding - editing
  // a material that may already have its own stock-in history doesn't touch any of this; use Stock in for
  // a later purchase instead.
  function materialForm(material, data) {
    const isAdd = !material;
    const M = material || { name: '', unit: '', notes: '', frequency: '', used_in: [] };
    const controls = {
      name: nameSuggestField(M.name, (data && data.material_names) || []),
      unit: unitPicker((data && data.units) || [], M.unit || ''),
      frequency: selectField(FREQUENCY_OPTIONS, M.frequency || '', { title: 'Frequency', placeholder: 'Choose how often' }),
      used_in: usedInField(M.used_in || [], USED_IN_OPTIONS),
      notes: (() => { const t = h('textarea', { rows: 3 }); t.value = M.notes ?? ''; return t; })(),
    };

    // Supply detail - on Add, this material's first purchase (optional, leave quantity blank to add it
    // with no stock yet). On Edit, the same fields reopen for its one stock-in, when it has exactly one
    // and nothing else has happened since (the overwhelmingly common case right after a bulk entry) - once
    // there's more than one movement, which one "is" the material's purchase is ambiguous, so this stays
    // material-only fields and the entries themselves are edited from History below instead.
    const movements = (data && data.movements) || [];
    const soleMovement = !isAdd && movements.length === 1 && movements[0].kind === 'in' ? movements[0] : null;
    const showSupply = isAdd || !!soleMovement;
    const SM = soleMovement || {};
    const currency = data ? data.currency : '';
    const qty = showSupply ? h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Quantity', value: SM.quantity ?? '' }) : null;
    const rate = showSupply ? h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Cost per unit', value: SM.rate ?? '' }) : null;
    const supplierSel = showSupply ? supplierPicker((data.suppliers || []).map((s) => ({ value: s.id, label: s.name })), SM.supplier_id ?? '') : null;
    const billNo = showSupply ? h('input', { type: 'text', maxlength: 60, autocomplete: 'off', value: SM.bill_no || '' }) : null;
    const gstPercent = showSupply ? h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: '0', value: SM.gst_percent ?? '' }) : null;
    const gstAmount = showSupply ? h('input', { type: 'text', disabled: true, value: money(SM.gst_amount || 0, currency) }) : null;
    const totalCost = showSupply ? h('input', { type: 'text', disabled: true, value: money(SM.total_cost || 0, currency) }) : null;
    const remarks = showSupply ? h('input', { type: 'text', maxlength: 200, autocomplete: 'off', value: SM.note || '' }) : null;
    const storeSel = showSupply ? LD.storeField(data.stores, SM.store_id ?? storeFilter) : null;

    if (showSupply) {
      const recalc = () => {
        const q = Number(qty.value) || 0;
        const r = Number(rate.value) || 0;
        const g = Number(gstPercent.value) || 0;
        const amount = q * r;
        const gst = amount * g / 100;
        gstAmount.value = money(gst, currency);
        totalCost.value = money(amount + gst, currency);
      };
      [qty, rate, gstPercent].forEach((el) => el.addEventListener('input', recalc));
      recalc();
    }

    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, material ? 'Save material' : 'Add material');
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        // Adding a material that looks like one already in stock (kohal, 2026-11-14) - open that one, or go ahead with the new name.
        if (isAdd) {
          const typed = controls.name.value.trim();
          const similar = await LD.findSimilarMaterials(typed);
          if (similar.length) {
            const choice = await LD.similarMaterialDialog(typed, similar, { newLabel: `Add \u201c${typed}\u201d as a new material` });
            if (!choice) { saveBtn.disabled = false; return; }
            if (choice.use) { setTimeout(() => { window.location.hash = `#m${choice.use.id}`; }, 250); return; }      // after the box has closed
          }
        }
        if (showSupply && supplierSel.newSupplierName) {
          try {
            const created = await api('/api/inventory/suppliers', { method: 'POST', body: { name: supplierSel.newSupplierName } });
            data.suppliers.push(created.supplier);
            supplierSel.setOptions(data.suppliers.map((s) => ({ value: s.id, label: s.name })));
            supplierSel.value = created.supplier.id;
          } catch (err) {
            errorBox.textContent = (err.fields && err.fields.name) || err.message;
            errorBox.hidden = false;
            saveBtn.disabled = false;
            return;
          }
        }
        const supplyBody = showSupply ? {
          quantity: qty.value, rate: rate.value, supplier_id: supplierSel.value || null, bill_no: billNo.value,
          gst_percent: gstPercent.value || '0', note: remarks.value, store_id: Number(storeSel.value),
        } : null;
        const body = {};
        for (const [name, el] of Object.entries(controls)) body[name] = el.value;
        // Add material: the material and its optional first purchase are created together, in one call.
        // Edit material: the material's own fields PATCH separately from its sole movement (a different
        // row, its own endpoint) - the entry_date isn't shown here, so it's carried over unchanged.
        if (isAdd && supplyBody) Object.assign(body, supplyBody);
        try {
          const saved = material
            ? await api(`/api/inventory/materials/${material.id}`, { method: 'PATCH', body })
            : await api('/api/inventory/materials', { method: 'POST', body });
          if (!isAdd && soleMovement) {
            await api(`/api/inventory/materials/${material.id}/movements/${soleMovement.id}`,
              { method: 'PATCH', body: { ...supplyBody, entry_date: soleMovement.entry_date } });
          }
          toast(material ? 'Material saved' : 'Material added');
          window.location.hash = `#m${saved.material.id}`;
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      h('div', { class: 'form-grid' },
        (() => {
          const f = field('name', 'Material name', controls.name, { wide: true });
          // Live, while the name is typed (kohal, 2026-11-14) - only when adding; opens the material that is already there.
          if (isAdd) f.append(LD.similarMaterialHint(controls.name, { isPicked: () => false, onUse: (m) => { window.location.hash = `#m${m.id}`; } }));
          return f;
        })(),
        field('unit', 'Unit', controls.unit),
        field('frequency', 'Frequency used in material', controls.frequency),
        field('used_in', 'Used in', controls.used_in, { wide: true }),
        field('notes', 'Notes', controls.notes, { wide: true }),
        showSupply ? field('store_id', 'Into store', storeSel) : null,
        showSupply ? field('quantity', 'Quantity', qty) : null,
        showSupply ? field('rate', 'Purchase cost', rate) : null,
        showSupply ? field('supplier_id', 'Supplier name', supplierSel) : null,
        showSupply ? field('bill_no', 'Bill no', billNo) : null,
        showSupply ? field('gst_percent', 'GST %', gstPercent) : null,
        showSupply ? field('gst_amount', 'GST amt', gstAmount) : null,
        showSupply ? field('total_cost', 'Total cost', totalCost) : null,
        showSupply ? field('note', 'Remarks', remarks, { wide: true }) : null),
      h('div', { class: 'form-actions' }, saveBtn),
      isAdd ? h('p', { class: 'hint' }, 'Leave quantity blank to add the material with no stock yet - you can stock it in later.') : null,
      !isAdd && !showSupply && movements.length
        ? h('p', { class: 'hint' }, 'This material has more than one stock-in or issue entry, so edit those individually from its history.')
        : null);

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'p-head' }, h('h2', {}, material ? 'Edit material' : 'Add material')),
      form));
  }

  async function showNew() {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api('/api/inventory/materials'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    showBack(true);
    showAddLink(false);            // already on the form it opens - nothing for it to do here
    LD.setAppbarBack?.('Inventory', '#');
    materialForm(null, data);
  }

  async function showEdit(id) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    try {
      const data = await api(`/api/inventory/materials/${id}`);
      showBack(true);
      showAddLink(true);
      LD.setAppbarBack?.(data.material.name, `#m${id}`);
      materialForm(data.material, data);
    } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); }
  }

  /* ---------- stock in / issue ---------- */

  // A supplier picker: the list, plus "+ Add a new supplier…" - same shape as LD.rolePicker (see
  // common.js), just id/name instead of key/name, since nothing else needs to refer to a supplier by a
  // stable string key. `.value` is the chosen supplier's id, or '' while a new one is only typed, not
  // created yet; `.newSupplierName` is that typed name (trimmed). The stock-in form below POSTs
  // /api/inventory/suppliers with it, gets the new id back, and sets `.value` to that before saving.
  function supplierPicker(items, value, opts = {}) {
    const NEW = '__new_supplier__';
    let list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    const withExtras = () => [{ value: '', label: 'Not set' }, ...list, { value: NEW, label: '+ Add a new supplier…' }];
    const sel = selectField(withExtras(), value || '', { title: opts.title || 'Supplier', placeholder: 'Choose a supplier' });
    const typed = h('input', { type: 'text', maxlength: 160, autocomplete: 'off', placeholder: 'Name of the new supplier', hidden: true });
    typed.setAttribute('aria-label', 'New supplier name');
    const wrap = h('div', { class: 'category-picker' }, sel, typed);
    sel.addEventListener('change', () => {
      typed.hidden = sel.value !== NEW;
      if (!typed.hidden) typed.focus();
    });
    Object.defineProperty(wrap, 'value', {
      get: () => (sel.value === NEW ? '' : sel.value),
      set: (v) => { sel.value = v || ''; typed.hidden = true; },
      configurable: true,
    });
    Object.defineProperty(wrap, 'newSupplierName', {
      get: () => (sel.value === NEW ? typed.value.trim() : ''),
      configurable: true,
    });
    wrap.setOptions = (newItems) => { list = newItems.map((i) => (typeof i === 'object' ? i : { value: i, label: i })); sel.setOptions(withExtras()); };
    return wrap;
  }

  // A unit picker: the shared list (Meter, EA, LOT, JOB, PCS, KG, grown by whatever's been typed before -
  // see MaterialUnit), plus "+ Add a new unit…". Material.unit is a plain string, not an id, so unlike
  // supplierPicker there's no id to resolve after saving - `.value` already is the string to send, whether
  // picked from the list or freshly typed, and the backend remembers a new one for next time on its own.
  function unitPicker(items, value, opts = {}) {
    const NEW = '__new_unit__';
    const list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    // A material already saved with a unit that's since fallen off the shared list (or just predates it)
    // still needs to show as itself, not blank.
    const extra = value && !list.some((i) => i.value === value) ? [{ value, label: value }] : [];
    const options = [{ value: '', label: 'Not set' }, ...list, ...extra, { value: NEW, label: '+ Add a new unit…' }];
    const sel = selectField(options, value || '', { title: opts.title || 'Unit', placeholder: 'Choose a unit' });
    const typed = h('input', { type: 'text', maxlength: 20, autocomplete: 'off', placeholder: 'New unit' });
    typed.hidden = true;
    typed.setAttribute('aria-label', 'New unit');
    const wrap = h('div', { class: 'category-picker' }, sel, typed);
    sel.addEventListener('change', () => {
      typed.hidden = sel.value !== NEW;
      if (!typed.hidden) typed.focus();
    });
    Object.defineProperty(wrap, 'value', {
      get: () => (sel.value === NEW ? typed.value.trim() : sel.value),
      set: (v) => { sel.value = v || ''; typed.hidden = true; },
      configurable: true,
    });
    return wrap;
  }

  // Material name autopredict: a free-text field with a "did you mean" dropdown of its own, styled like the
  // rest of the app instead of the phone's native autofill strip (kohal, 2026-10-15 - the browser's own
  // keyboard-bar suggestion looked out of place). Narrows to materials already on file that contain what's
  // typed so far, shown right under the field; picking one fills it in, typing something new is still fine
  // either way - _material_fields' "already exists" check on save still has the final say.
  function nameSuggestField(value, names) {
    const input = h('input', { type: 'text', value: value ?? '', maxlength: 120, autocomplete: 'off' });
    const list = h('ul', { class: 'name-suggest-list', role: 'listbox' });
    list.hidden = true;
    const wrap = h('div', { class: 'name-suggest' }, input, list);

    const close = () => { list.hidden = true; clear(list); };
    const showMatches = () => {
      const q = input.value.trim().toLowerCase();
      const matches = q ? names.filter((n) => n.toLowerCase() !== q && n.toLowerCase().includes(q)).slice(0, 6) : [];
      clear(list);
      if (!matches.length) { list.hidden = true; return; }
      matches.forEach((n) => list.append(h('li', {
        class: 'name-suggest-row', role: 'option', tabindex: '-1',
        onmousedown: (e) => e.preventDefault(),      // keep focus on the field, so the click lands before blur closes the list
        onclick: () => { input.value = n; close(); input.dispatchEvent(new Event('input', { bubbles: true })); },
      }, n)));
      list.hidden = false;
    };
    input.addEventListener('input', showMatches);
    input.addEventListener('focus', showMatches);
    input.addEventListener('blur', () => { setTimeout(close, 120); });

    Object.defineProperty(wrap, 'value', {
      get: () => input.value,
      set: (v) => { input.value = v ?? ''; },
      configurable: true,
    });
    return wrap;
  }

  const FREQUENCY_OPTIONS = [
    { value: '', label: 'Not set' },
    { value: 'every_project', label: 'Every project' },
    { value: 'special_project', label: 'Special project' },
    { value: 'occasional', label: 'Occasional' },
  ];

  const USED_IN_OPTIONS = ['Hydrant', 'Pump house', 'Sprinkler', 'Fire alarm', 'Portable devices'];

  // Which fire-protection system(s) a material is used in - any number of the fixed categories, checked
  // inline (see the "Which states?" checklist pattern in users.js), plus Other with its own typed-in text.
  // `.value` is an array - any ticked fixed category, and whatever was typed for Other if its box is ticked.
  function usedInField(value, options) {
    const chosen = new Set(value || []);
    const otherExisting = (value || []).find((v) => !options.includes(v)) || '';
    const boxes = options.map((opt) => {
      const cb = h('input', { type: 'checkbox', checked: chosen.has(opt) });
      return { opt, cb, row: h('label', { class: 'check-row' }, cb, h('span', {}, opt)) };
    });
    const otherCb = h('input', { type: 'checkbox', checked: !!otherExisting });
    const otherText = h('input', { type: 'text', maxlength: 60, autocomplete: 'off', placeholder: 'Specify', value: otherExisting });
    otherText.hidden = !otherExisting;
    otherCb.addEventListener('change', () => {
      otherText.hidden = !otherCb.checked;
      if (otherCb.checked) otherText.focus(); else otherText.value = '';
    });
    const wrap = h('div', { class: 'used-in-field' },
      h('div', { class: 'check-grid' }, boxes.map((b) => b.row), h('label', { class: 'check-row' }, otherCb, h('span', {}, 'Other - specify'))),
      otherText);
    Object.defineProperty(wrap, 'value', {
      get: () => {
        const picked = boxes.filter((b) => b.cb.checked).map((b) => b.opt);
        if (otherCb.checked && otherText.value.trim()) picked.push(otherText.value.trim());
        return picked;
      },
      configurable: true,
    });
    return wrap;
  }

  // kohal, 2026-10-19: "even issue to project should have the same process as material request" - the old
  // direct-issue-from-Inventory shortcut (self-approved on the spot) is gone; stock only ever leaves via a
  // project's own request now (see projects.js's openRequestMaterial), so this form is stock-in only.
  function stockInForm(material, data) {
    const { currency } = data;
    const qty = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: `Quantity (${material.unit || 'units'})` });
    const rate = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Cost per unit' });
    const supplierSel = supplierPicker(data.suppliers.map((s) => ({ value: s.id, label: s.name })), '');
    const billNo = h('input', { type: 'text', maxlength: 60, autocomplete: 'off' });
    const gstPercent = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: '0' });
    const gstAmount = h('input', { type: 'text', disabled: true, value: money(0, currency) });
    const totalCost = h('input', { type: 'text', disabled: true, value: money(0, currency) });
    const date = dateField(todayIso(), { placeholder: 'Date' });
    const note = h('input', { type: 'text', maxlength: 200, autocomplete: 'off' });
    const storeSel = LD.storeField(data.stores, storeFilter);       // starts on the store Inventory is showing, else the first (Nagpur)

    const recalc = () => {
      const q = Number(qty.value) || 0;
      const r = Number(rate.value) || 0;
      const g = Number(gstPercent.value) || 0;
      const amount = q * r;
      const gst = amount * g / 100;
      gstAmount.value = money(gst, currency);
      totalCost.value = money(amount + gst, currency);
    };
    [qty, rate, gstPercent].forEach((el) => el.addEventListener('input', recalc));
    recalc();

    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, data.can_approve_stock_in ? 'Add stock' : 'Send request');

    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        if (supplierSel.newSupplierName) {
          try {
            const created = await api('/api/inventory/suppliers', { method: 'POST', body: { name: supplierSel.newSupplierName } });
            data.suppliers.push(created.supplier);
            supplierSel.setOptions(data.suppliers.map((s) => ({ value: s.id, label: s.name })));
            supplierSel.value = created.supplier.id;
          } catch (err) {
            errorBox.textContent = (err.fields && err.fields.name) || err.message;
            errorBox.hidden = false;
            saveBtn.disabled = false;
            return;
          }
        }
        const body = {
          quantity: qty.value, entry_date: date.value, note: note.value, store_id: Number(storeSel.value),
          rate: rate.value, supplier_id: supplierSel.value || null, bill_no: billNo.value,
          gst_percent: gstPercent.value || '0',
        };
        try {
          const res = await api(`/api/inventory/materials/${material.id}/stock-in`, { method: 'POST', body });
          if (res.movement.status === 'pending') {
            toast('Stock-in request sent for approval');
            window.location.hash = '#stockin';
          } else {
            toast('Stock added');
            window.location.hash = `#m${material.id}`;
          }
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      h('p', { class: 'hint' }, 'Credit purchase - the total is added to what you owe this supplier (see Suppliers on the Me tab). Employee cash purchases are stocked in automatically once approved. You can attach the bill later from the material history.'),
      errorBox,
      h('div', { class: 'form-grid' },
        field('store_id', 'Into store', storeSel),
        field('quantity', 'Quantity', qty),
        field('rate', 'Purchase cost', rate),
        field('supplier_id', 'Supplier name', supplierSel),
        field('bill_no', 'Bill no', billNo),
        field('gst_percent', 'GST %', gstPercent),
        field('gst_amount', 'GST amt', gstAmount),
        field('total_cost', 'Total cost', totalCost),
        field('entry_date', 'Date', date),
        field('note', 'Remarks', note, { wide: true })),
      h('div', { class: 'form-actions' }, saveBtn));

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'p-head' },
        h('h2', {}, `Stock in · ${material.name}`),
        h('p', { class: 'hint' }, `${material.code} · Currently ${material.stock_qty} ${material.unit || ''} in stock`.trim())),
      form));
  }

  async function showStockIn(id) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api(`/api/inventory/materials/${id}`); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    showBack(true);
    showAddLink(true);
    LD.setAppbarBack?.(data.material.name, `#m${id}`);
    stockInForm(data.material, data);
  }

  function route() {
    const hash = window.location.hash;
    if (hash === '#new') return showNew();
    if (hash === '#requests') return showRequests();
    if (hash === '#restock') return showRestock();
    if (hash === '#stockin') return showStockIns();
    let m = /^#m(\d+)\/edit$/.exec(hash);
    if (m) return showEdit(Number(m[1]));
    m = /^#m(\d+)\/stock-in$/.exec(hash);
    if (m) return showStockIn(Number(m[1]));
    m = /^#m(\d+)$/.exec(hash);
    if (m) return showDetail(Number(m[1]));
    return showList();
  }

  window.addEventListener('hashchange', route);
  route();
})();
