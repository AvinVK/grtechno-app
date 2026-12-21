/* Tools & equipment (kohal, 2026-12-17): what the company owns and who has it, counted by quantity. One page, a tab each -
   Stock (where every tool is now), Purchase, Assign (store -> mistri), Removal (damaged / for repair), Movement (mistri -> mistri)
   and By mistri (who has what). A project manager's entries wait for the admin, who approves or rejects them from the "Waiting for
   approval" block shown on every tab; nothing counts until then. See app/tools.py. */
(() => {
  'use strict';

  const { $, h, clear, api, toast, confirm, money, field, showFieldErrors, selectField, searchField, searchAddField, dateField, closeOnBack } = window.LD;
  const view = $('#view');

  const TABS = [['', 'Stock'], ['purchase', 'Purchase'], ['assign', 'Assign'], ['remove', 'Removal'], ['move', 'Movement'], ['mistri', 'By mistri']];
  const KIND_URL = { purchase: 'purchases', stock: 'stock', assign: 'assignments', remove: 'removals', move: 'movements' };
  const KIND_WORD = { purchase: 'purchase', stock: 'addition to stock', assign: 'assignment', remove: 'removal', move: 'movement' };

  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const fmtDate = (iso) => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  };

  let info = null;           // the tools, mistris and who is looking
  let entries = [];

  const tabsBar = (active) => h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Tools section' },
    TABS.map(([slug, label]) => h('a', { class: 'filter-chip', href: slug ? `#${slug}` : '#', 'aria-current': active === slug ? 'page' : null }, label)));

  async function load() {
    [info, { entries }] = await Promise.all([api('/api/tools'), api('/api/tools/entries')]);
  }

  const statusChip = (s) => (s === 'pending' ? h('span', { class: 'chip chip-today' }, 'Waiting for approval')
    : s === 'rejected' ? h('span', { class: 'chip chip-off' }, 'Rejected') : null);

  // What one entry says, in a line.
  function describe(e, withoutWho = false) {
    const base = {
      stock: [e.rate != null ? `${money(e.rate, info.currency)} each` : null],
      purchase: [e.supplier ? `From ${e.supplier}` : null, e.rate != null ? `${e.qty} × ${money(e.rate, info.currency)}` : null,
        e.payment_account ? `Paid from ${e.payment_account}` : null],
      assign: [`Given to ${e.to_name}`],
      remove: [`Taken from ${e.from_name}`, e.purpose],
      move: [`${e.from_name} → ${e.to_name}`, e.purpose],
    }[e.kind];
    return [fmtDate(e.entry_date), ...base, e.remark || null, e.created_by && !withoutWho ? `By ${e.created_by}` : null].filter(Boolean).join(' · ');
  }

  function entryRow(e, withActions) {
    return h('li', { class: 'p-row' },
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${e.tool_name} × ${e.qty}`),
        h('span', { class: 'row-sub' }, describe(e)),
        statusChip(e.status),
        withActions && info.is_admin && e.status === 'pending' ? h('span', { class: 'approval-actions' },
          h('button', { class: 'btn small primary', type: 'button', onclick: () => decide(e, 'approve') }, 'Approve'),
          h('button', { class: 'btn small', type: 'button', onclick: () => decide(e, 'reject') }, 'Reject')) : null),
      e.amount != null ? h('span', { class: 'row-value' }, money(e.amount, info.currency)) : null);
  }

  async function decide(e, action) {
    if (action === 'reject' && !await confirm(`Reject this ${KIND_WORD[e.kind]} of ${e.qty} × ${e.tool_name}? Nothing will change.`,
      { ok: 'Reject', danger: true, title: 'Reject entry' })) return;
    try {
      await api(`/api/tools/entries/${e.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      const at = window.scrollY;
      await show();
      window.scrollTo(0, at);
    } catch (err) { toast(err.message, true); }
  }

  // What is waiting on the admin, shown on every tab so it is the first thing seen.
  function waitingSection() {
    const rows = entries.filter((e) => e.status === 'pending');
    if (!rows.length) return null;
    return h('section', { class: 'p-section' },
      h('h3', {}, 'Waiting for approval'),
      h('ul', { class: 'card-group' }, rows.map((e) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          // Who raised it leads the title, as on Purchase approval's own material requests.
          h('span', { class: 'row-title' }, `${e.created_by ? `${e.created_by} · ` : ''}${{ purchase: 'Purchase', stock: 'Add to stock', assign: 'Assign', remove: 'Removal', move: 'Movement' }[e.kind]} · ${e.tool_name} × ${e.qty}`),
          h('span', { class: 'row-sub' }, describe(e, true)),
          info.is_admin ? h('span', { class: 'approval-actions' },
            h('button', { class: 'btn small primary', type: 'button', onclick: () => decide(e, 'approve') }, 'Approve'),
            h('button', { class: 'btn small', type: 'button', onclick: () => decide(e, 'reject') }, 'Reject')) : null),
        e.amount != null ? h('span', { class: 'row-value' }, money(e.amount, info.currency)) : null))));
  }

  /* ---------- stock ---------- */

  function showStock() {
    const rows = info.tools;
    const added = entries.filter((e) => e.kind === 'stock' && e.status !== 'pending');
    return h('div', {}, stockList(rows), added.length ? h('section', { class: 'p-section' },
      h('h3', {}, 'Added to stock'), h('ul', { class: 'card-group' }, added.map((e) => entryRow(e, false)))) : null);
  }

  function stockList(rows) {
    return h('section', { class: 'p-section' },
      h('div', { class: 'p-section-head' }, h('h3', {}, 'Stock'),
        info.can_write ? h('button', { class: 'btn small', type: 'button', onclick: () => openSheet('stock') }, '+ Add to stock') : null),
      rows.length ? h('ul', { class: 'card-group' }, rows.map((t) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, t.name),
          t.description ? h('span', { class: 'row-sub' }, t.description) : null,
          h('span', { class: 'row-sub' }, [`In store ${t.in_store}`, `With mistris ${t.with_mistris}`, t.under_repair ? `Under repair ${t.under_repair}` : null].filter(Boolean).join(' · ')),
          // Who has it and since when - one line per mistri (the store count is 0 because they are out with these).
          ...t.holders.map((x) => h('span', { class: 'row-sub' },
            [`With ${x.name}`, `${x.qty} ${x.qty === 1 ? 'piece' : 'pieces'}`, x.since ? `${x.hand_overs > 1 ? 'last given' : 'given'} ${fmtDate(x.since)}` : null].filter(Boolean).join(' · '))),
          info.can_write ? h('span', { class: 'bill-links' }, h('button', { type: 'button', class: 'link-btn', onclick: () => openEditTool(t) }, 'Edit')) : null),
        h('span', { class: 'row-value' }, String(t.total)))))
        : h('p', { class: 'empty-state' }, 'No tools or equipment yet. Tap + Add to stock to add the first one.'));
  }

  // Fix a tool's name or description - only the words; its counts are untouched, so it needs no approval.
  function openEditTool(tool) {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const form = h('form', { class: 'amount-sheet-form', novalidate: true });
    const nameInput = h('input', { type: 'text', maxlength: 120, autocomplete: 'off', value: tool.name });
    const descInput = h('input', { type: 'text', maxlength: 300, autocomplete: 'off', value: tool.description || '', placeholder: 'Optional' });
    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Save');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    form.append(field('name', 'Tool or equipment name', nameInput), field('description', 'Description', descInput),
      errEl, h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      saveBtn.disabled = true;
      errEl.textContent = '';
      showFieldErrors(form, {});
      try {
        await api(`/api/tools/${tool.id}`, { method: 'PATCH', body: { name: nameInput.value, description: descInput.value } });
        finish();
        toast('Saved');
        await show();
      } catch (err) {
        if (err.fields) showFieldErrors(form, err.fields);
        errEl.textContent = err.fields ? '' : err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' }, h('h2', {}, 'Edit tool'), form));
    document.body.append(overlay);
    nameInput.focus();
  }

  /* ---------- the entry tabs ---------- */

  function showKind(kind) {
    const rows = entries.filter((e) => e.kind === kind && e.status !== 'pending');
    const title = { purchase: 'Purchases', assign: 'Given to mistris', remove: 'Removed (damaged or for repair)', move: 'Moved between mistris' }[kind];
    const add = { purchase: '+ Add purchase', assign: '+ Assign', remove: '+ Remove', move: '+ Move' }[kind];
    return h('section', { class: 'p-section' },
      h('div', { class: 'p-section-head' }, h('h3', {}, title),
        info.can_write ? h('button', { class: 'btn small', type: 'button', onclick: () => openSheet(kind) }, add) : null),
      rows.length ? h('ul', { class: 'card-group' }, rows.map((e) => entryRow(e, false))) : h('p', { class: 'hint' }, 'Nothing recorded yet.'));
  }

  function showByMistri(list) {
    return h('section', { class: 'p-section' },
      h('div', { class: 'p-section-head' }, h('h3', {}, 'Tools with each mistri')),
      list.length ? h('ul', { class: 'card-group' }, list.map((m) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, m.name),
          ...m.items.map((i) => h('span', { class: 'row-sub' }, `${i.tool_name} × ${i.qty}`))),
        h('span', { class: 'row-value' }, String(m.total)))))
        : h('p', { class: 'empty-state' }, 'No tool is with a mistri right now.'));
  }

  /* ---------- the forms ---------- */

  function openSheet(kind) {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const mistris = info.mistris.map((m) => ({ value: String(m.id), label: m.name }));
    const inStore = info.tools.filter((t) => t.in_store > 0).map((t) => ({ value: String(t.id), label: `${t.name} (${t.in_store} in store)` }));
    const allTools = info.tools.map((t) => ({ value: String(t.id), label: t.name }));
    const form = h('form', { class: 'amount-sheet-form', novalidate: true });
    const controls = {};
    const add = (name, label, control, opts) => { controls[name] = control; form.append(field(name, label, control, opts)); return control; };
    const text = (max, extra = {}) => h('input', { type: 'text', maxlength: max, autocomplete: 'off', ...extra });
    const qtyInput = () => h('input', { type: 'number', min: '1', step: '1', inputmode: 'numeric', value: '1' });
    const noMistris = !mistris.length && !['purchase', 'stock'].includes(kind);

    if (kind === 'stock') {
      add('name', 'Tool or equipment name', searchAddField(allTools, '', { placeholder: 'Search or add a tool' }));
      add('description', 'Description', text(300, { placeholder: 'Optional' }));
      add('qty', 'Qty', qtyInput());
      add('rate', 'Rate', h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', placeholder: 'Optional' }));
    } else if (kind === 'purchase') {
      const tools = searchAddField(allTools.map((t) => ({ value: t.value, label: t.label })), '', { placeholder: 'Search or add a tool' });
      add('name', 'Tool or equipment name', tools);
      add('description', 'Description', text(300, { placeholder: 'Optional' }));
      add('qty', 'Qty', qtyInput());
      add('rate', 'Rate', h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal' }));
      add('supplier', 'Purchased from', searchAddField(info.suppliers.map((s) => ({ value: s, label: s })), '', { placeholder: 'Search or add a supplier' }));
      if (info.is_admin) {
        const acct = selectField(info.payment_accounts, '', { title: 'Paid from', placeholder: 'Choose an account' });
        form.append(window.LD.withBalance(field('payment_account', 'Paid from', acct), acct));
        controls.payment_account = acct;
      } else {
        form.append(h('p', { class: 'hint' }, info.my_cash === null
          ? 'This comes out of your allocated cash, and no cash has been given to you yet.'
          : `Comes out of your cash (${money(info.my_cash, info.currency)} left) once the admin approves it.`));
      }
    } else if (kind === 'assign') {
      add('tool_id', 'Tool or equipment', searchField(inStore, '', { placeholder: 'Search a tool in the store' }));
      add('qty', 'Qty', qtyInput());
      add('to_worker_id', 'Given to (mistri)', selectField(mistris, '', { title: 'Given to (mistri)', placeholder: 'Choose a mistri' }));
    } else {
      add('tool_id', 'Tool or equipment', searchField(allTools, '', { placeholder: 'Search a tool' }));
      add('qty', 'Qty', qtyInput());
      add('from_worker_id', 'Taken from (mistri)', selectField(mistris, '', { title: 'Taken from (mistri)', placeholder: 'Choose a mistri' }));
      if (kind === 'move') add('to_worker_id', 'Given to (mistri)', selectField(mistris, '', { title: 'Given to (mistri)', placeholder: 'Choose a mistri' }));
      add('purpose', kind === 'remove' ? 'Purpose' : 'Reason', text(200, { placeholder: kind === 'remove' ? 'Damaged, sent for repair…' : '' }));
    }
    if (kind !== 'stock') {
      add('entry_date', 'Date', dateField(todayIso(), { placeholder: 'Date', clearable: false }));
      add('remark', 'Remark', text(500, { placeholder: 'Optional' }));
    }

    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, kind === 'purchase' ? 'Add purchase' : kind === 'stock' ? 'Add to stock' : 'Save');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    if (noMistris) form.append(h('p', { class: 'hint' }, 'There is no daily-wage employee yet - a mistri is a daily-wage employee.'));
    form.append(errEl, h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));

    // A typed-or-picked name (tool, supplier) is sent as the text in the box; everything else gives its own value.
    const valueOf = (name) => (name === 'name' || name === 'supplier' ? controls[name].querySelector('input').value.trim() : controls[name].value);
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      saveBtn.disabled = true;
      errEl.textContent = '';
      showFieldErrors(form, {});
      const body = {};
      for (const name of Object.keys(controls)) body[name] = valueOf(name);
      try {
        const res = await api(`/api/tools/${KIND_URL[kind]}`, { method: 'POST', body });
        finish();
        toast(res.entry.status === 'pending' ? 'Sent for approval' : 'Saved');
        await show();
      } catch (err) {
        if (err.fields) showFieldErrors(form, err.fields);
        errEl.textContent = err.fields ? '' : err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
      h('h2', {}, { purchase: 'Add purchase', stock: 'Add to stock', assign: 'Assign to a mistri', remove: 'Remove (damaged or for repair)', move: 'Move to another mistri' }[kind]),
      form));
    document.body.append(overlay);
  }

  /* ---------- page ---------- */

  async function show() {
    const tab = (location.hash || '#').slice(1);
    const active = TABS.some(([slug]) => slug === tab) ? tab : '';
    let body;
    try {
      await load();
      body = active === '' ? showStock()
        : active === 'mistri' ? showByMistri((await api('/api/tools/by-mistri')).mistris)
          : showKind(active);
    } catch (err) {
      clear(view).append(h('p', { class: 'empty-state' }, err.message));
      return;
    }
    const waiting = waitingSection();
    clear(view).append(tabsBar(active), ...(waiting ? [waiting] : []), body);
  }

  window.addEventListener('hashchange', show);
  show();
})();
