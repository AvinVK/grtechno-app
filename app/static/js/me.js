/* The avatar button in the top bar: a small menu anchored under it (View profile / Sign out), not a
   full-screen picker - there are only two options, and this reads at a glance as "the account menu"
   instead of looking like a list of equal choices to pick from. View profile shows the read-only
   name/userid/designation and the one thing a person can change about themselves here - their own phone
   number, so it's on hand for teammates without an admin having to set it up front. */
(() => {
  'use strict';

  const btn = document.getElementById('profile-btn');
  if (!btn) return;
  const { h, api, toast, closeOnBack, field, showFieldErrors } = window.LD;
  const menu = document.getElementById('profile-menu');

  async function openProfile() {
    let me;
    try {
      me = await api('/api/me');
    } catch (err) {
      toast(err.message, true);
      return;
    }

    const phoneInput = h('input', { type: 'tel', autocomplete: 'tel', value: me.phone || '' });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Save');
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const row = (label, value) => h('p', { class: 'profile-row' }, h('span', {}, label), h('span', {}, value || '—'));
    const form = h('form', { class: 'confirm-card profile-card', 'aria-label': 'Profile' },
      h('h2', {}, 'Profile'),
      row('Name', me.name),
      row('User ID', me.userid),
      row('Designation', me.designation),
      field('phone', 'Phone', phoneInput),
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) overlay.remove(); } }, form);

    cancelBtn.addEventListener('click', () => overlay.remove());
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      saveBtn.disabled = true;
      try {
        const updated = await api('/api/me', { method: 'PATCH', body: { phone: phoneInput.value.trim() } });
        phoneInput.value = updated.phone;
        toast('Profile updated');
        overlay.remove();
      } catch (err) {
        showFieldErrors(form, err.fields);
        toast(err.message, true);
      } finally {
        saveBtn.disabled = false;
      }
    });

    document.body.append(overlay);
    phoneInput.focus();
  }

  // position:fixed (not CSS-anchored absolute), computed fresh on each open, so the menu is never clipped
  // by an ancestor's overflow:hidden and follows the button if the layout shifted since last time.
  let finishMenu = null;
  function openMenu() {
    const rect = btn.getBoundingClientRect();
    menu.style.top = `${rect.bottom + 8}px`;
    menu.style.right = `${window.innerWidth - rect.right}px`;
    menu.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    finishMenu = closeOnBack(() => {
      menu.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
    });
  }
  function closeMenu() {
    if (menu.hidden || !finishMenu) return;
    finishMenu();
    finishMenu = null;
  }

  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (menu.hidden) openMenu(); else closeMenu();
  });
  btn.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openMenu(); }
  });
  document.getElementById('profile-menu-view-btn').addEventListener('click', () => { closeMenu(); openProfile(); });
  document.getElementById('profile-menu-signout-btn').addEventListener('click', () => {
    closeMenu();
    document.getElementById('signout-form').requestSubmit();
  });
  document.addEventListener('click', (e) => {
    if (!menu.hidden && !menu.contains(e.target) && e.target !== btn) closeMenu();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenu(); });
})();

/* Stock-ins waiting specifically on the signed-in person - an accountant, an office assistant, or the admin
   (kohal, 2026-10-16: "i want to see the requests in me tab"). Issue requests moved to their own Material
   requests tab inside Inventory (kohal, 2026-10-17) - this section only ever sees a stock-in now (see
   app/me.py's material_approvals, which drops issue-type rows entirely). Not gated on module access, same
   as the approve route itself isn't. Hidden when nothing's waiting. */
(() => {
  'use strict';

  const section = document.getElementById('me-material-approvals');
  if (!section) return;
  const list = document.getElementById('me-material-approvals-list');
  const { h, clear, api, toast, confirm } = window.LD;

  async function load() {
    let data;
    try {
      data = await api('/api/me/material-approvals');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.approvals.length === 0;
    clear(list);
    data.approvals.forEach((r) => list.append(approvalRow(r)));
  }

  async function act(r, action) {
    if (action === 'reject') {
      const sure = await confirm("Reject this request? It never drew down stock, so there's nothing to undo.", { ok: 'Reject', danger: true, title: 'Reject request' });
      if (!sure) return;
    }
    try {
      await api(`/api/inventory/materials/${r.material_id}/movements/${r.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      load();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function approvalRow(r) {
    return h('div', { class: 'card me-row approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'hint' }, `Stock in ${r.quantity} ${r.unit || ''}${r.store_name ? ` into ${r.store_name}` : ''}`.trim()),
        h('span', { class: 'hint' }, [r.requested_by ? `Requested by ${r.requested_by}` : null, r.note || null].filter(Boolean).join(' · '))),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act(r, 'approve') }, 'Approve'),
        h('button', { class: 'btn small', type: 'button', onclick: () => act(r, 'reject') }, 'Reject')));
  }

  load();
})();

/* Attendance waiting specifically on the signed-in person - same approvers as the material section above
   (kohal, 2026-10-16: "Attendance should be approved by project manager or site supervisor who is checked
   in on tha project"), see auth.can_approve_attendance. Hidden when nothing's waiting. */
(() => {
  'use strict';

  const section = document.getElementById('me-attendance-approvals');
  if (!section) return;
  const list = document.getElementById('me-attendance-approvals-list');
  const { h, clear, api, toast, confirm } = window.LD;

  function fmtTime(iso) {
    return iso ? new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' }) : '';
  }

  async function load() {
    let data;
    try {
      data = await api('/api/attendance/approvals');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.approvals.length === 0;
    clear(list);
    data.approvals.forEach((r) => list.append(approvalRow(r)));
  }

  async function act(r, action) {
    if (action === 'reject') {
      const sure = await confirm('Reject this attendance record? This cannot be undone.', { ok: 'Reject', danger: true, title: 'Reject record' });
      if (!sure) return;
    }
    try {
      await api(`/api/attendance/${r.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      load();
    } catch (err) {
      toast(err.message, true);
    }
  }

  // Why this one needs a stricter approver than usual (see auth.attendance_restriction) - only shown when
  // it applies, since the common case (on time, one session) has nothing special to say.
  function restrictionNote(r) {
    if (r.restriction === 'late') return 'Checked in late - admin only';
    if (r.restriction === 'multi_project') return 'Different project than an earlier session today - project manager only';
    return null;
  }

  function approvalRow(r) {
    const times = r.check_out_at ? `${fmtTime(r.check_in_at)} – ${fmtTime(r.check_out_at)}` : `${fmtTime(r.check_in_at)} – still checked in`;
    const note = restrictionNote(r);
    return h('div', { class: 'card me-row approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, r.user_name),
        h('span', { class: 'hint' }, [r.work_label, times].filter(Boolean).join(' · ')),
        r.notes ? h('span', { class: 'hint' }, r.notes) : null,
        note ? h('span', { class: 'hint att-restriction-note' }, note) : null),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act(r, 'approve') }, 'Approve'),
        h('button', { class: 'btn small', type: 'button', onclick: () => act(r, 'reject') }, 'Reject')));
  }

  load();
})();

/* A daily-wage worker's advance notice that they won't be in on a future day (kohal, 2026-10-19: "Absent
   should be inform 1 day before ... alert should be given to admin and project manager") - the admin or a
   project manager, see auth.PROJECT_MANAGER_ROLE_KEYS and app/attendance.py's _can_see_absences. Not tied
   to a project, so there's no approver narrowing here the way a late check-in or a different-project
   session has. Hidden when nothing's waiting. */
(() => {
  'use strict';

  const section = document.getElementById('me-absence-requests');
  if (!section) return;
  const list = document.getElementById('me-absence-requests-list');
  const { h, clear, api, toast, confirm } = window.LD;

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  }

  async function load() {
    let data;
    try {
      data = await api('/api/attendance/absences');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.absences.length === 0;
    clear(list);
    data.absences.forEach((r) => list.append(absenceRow(r)));
  }

  async function act(r, action) {
    if (action === 'reject') {
      const sure = await confirm('Reject this absence notice?', { ok: 'Reject', danger: true, title: 'Reject notice' });
      if (!sure) return;
    }
    try {
      await api(`/api/attendance/absences/${r.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Noted' : 'Rejected');
      load();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function absenceRow(r) {
    return h('div', { class: 'card me-row approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, r.user_name),
        h('span', { class: 'hint' }, fmtDate(r.for_date)),
        r.reason ? h('span', { class: 'hint' }, r.reason) : null),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act(r, 'approve') }, 'Acknowledge'),
        h('button', { class: 'btn small', type: 'button', onclick: () => act(r, 'reject') }, 'Reject')));
  }

  load();
})();

/* The signed-in person's own next scheduled piece of work, once approved (kohal, 2026-10-19: "Next day
   work scheduling... alert to each user home screen") - see app/me.py's my_work_assignment. Hidden once
   there's nothing upcoming. */
(() => {
  'use strict';

  const section = document.getElementById('me-work-assignment');
  if (!section) return;
  const card = document.getElementById('me-work-assignment-card');
  const { h, clear, api } = window.LD;

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const target = new Date(y, m - 1, d);
    if (+target === +today) return 'Today';
    if (+target === today.getTime() + 86400000) return 'Tomorrow';
    return target.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
  }

  async function load() {
    let data;
    try {
      data = await api('/api/me/work-assignment');
    } catch (err) {
      section.hidden = true;
      return;
    }
    const a = data.assignment;
    section.hidden = !a;
    if (!a) return;
    const where = a.kind === 'field' ? a.project_title : a.location;
    clear(card).append(h('div', { class: 'card approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, `${fmtDate(a.for_date)} · ${where || ''}`),
        h('span', { class: 'hint' }, a.task),
        a.created_by_name ? h('span', { class: 'hint' }, `Assigned by ${a.created_by_name}`) : null)));
  }

  load();
})();

/* A drafted day's work waiting on the admin specifically to approve (kohal: "This allotment should
   approved by Admin") - see app/workplan.py. Hidden for anyone but the admin (the fetch itself 403s). */
(() => {
  'use strict';

  const section = document.getElementById('me-workplan-approvals');
  if (!section) return;
  const list = document.getElementById('me-workplan-approvals-list');
  const { h, clear, api, toast, confirm } = window.LD;

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  }

  async function load() {
    let data;
    try {
      data = await api('/api/work-assignments/pending');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.assignments.length === 0;
    clear(list);
    data.assignments.forEach((r) => list.append(row(r)));
  }

  async function act(r, action) {
    if (action === 'reject') {
      const sure = await confirm('Reject this work assignment?', { ok: 'Reject', danger: true, title: 'Reject assignment' });
      if (!sure) return;
    }
    try {
      await api(`/api/work-assignments/${r.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      load();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function row(r) {
    const where = r.kind === 'field' ? r.project_title : r.location;
    return h('div', { class: 'card me-row approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, r.worker_name),
        h('span', { class: 'hint' }, [fmtDate(r.for_date), where].filter(Boolean).join(' · ')),
        h('span', { class: 'hint' }, r.task)),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act(r, 'approve') }, 'Approve'),
        h('button', { class: 'btn small', type: 'button', onclick: () => act(r, 'reject') }, 'Reject')));
  }

  load();
})();

/* The signed-in person's own cash-purchase block (kohal, 2026-10-21: "need this in me tab as cash purchase
   block of employees"; then: "add cash request for employees so that admin sees the request and then
   alocates... also have a block for emplyees in me tab named cash purchase whcih will have 2 subtabs,
   request cash and log purchase") - hidden entirely for anyone with no Worker record at all (see
   app/cash_purchases.py's my_cash_purchases), but visible to any worker from day one now, not just once
   the admin has given them cash - Request cash is exactly how that first ask happens. Two subtabs:
   - Request cash: ask the admin for money (amount + an optional note on what it's for), one unanswered
     request at a time; past ones show whether they were fulfilled or turned down.
   - Log purchase: the existing balance + "what did I buy with it" log, same as before this split - empty
     until cash has actually been given.
   Logging a purchase is a two-step affair, same as a material's own stock-in: the entry first (date, what,
   how much, cost, supplier, note), the bill (optional) attached after the fact from the entry's own row,
   not part of this form. */
(() => {
  'use strict';

  const section = document.getElementById('me-cash-purchases');
  if (!section) return;
  const body = document.getElementById('me-cash-purchases-body');
  const { h, clear, api, toast, field, dateField, selectField, searchAddField, showFieldErrors, money, closeOnBack } = window.LD;

  let activeTab = null; // 'request' | 'log' - chosen on first load, see load() below

  function todayIso() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  }

  const STATUS_LABEL = { pending: 'Pending', approved: 'Approved', rejected: 'Rejected' };
  const STATUS_CLASS = { pending: 'chip-today', approved: 'chip-active', rejected: 'chip-off' };

  // Same "attached after the fact" pattern as a material stock-in's own bill (app/static/js/inventory.js's
  // billControl) - the file goes up the moment it's picked, no separate save step.
  function billControl(entry, onChanged) {
    if (!entry.bill_url) {
      const fileInput = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp,application/pdf', hidden: true });
      fileInput.onchange = async () => {
        if (!fileInput.files.length) return;
        const fd = new FormData();
        fd.append('bill', fileInput.files[0]);
        try {
          const res = await fetch(`/api/cash-purchases/${entry.id}/bill`, { method: 'POST', body: fd, credentials: 'same-origin' });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || 'Could not upload the bill');
          toast('Bill added');
          onChanged();
        } catch (err) { toast(err.message, true); }
      };
      return h('label', { class: 'link-btn' }, 'Add bill', fileInput);
    }
    return h('a', { href: entry.bill_url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn' }, 'View bill');
  }

  function entryRow(e, cur, onChanged) {
    const sub = [fmtDate(e.entry_date), e.quantity != null ? `${e.quantity} ${e.unit || ''}`.trim() : null,
      e.gst_percent ? `incl. ${e.gst_percent}% GST` : null, e.supplier || null, e.note || null].filter(Boolean).join(' · ');
    const kind = e.project_code ? `Project expense · ${e.project_code}`
      : e.category === 'tools' || String(e.material_name).startsWith('Tool \u00b7 ') ? 'Tools & equipment'
      : e.category === 'material' ? (e.stocked ? 'Material \u00b7 in stock' : 'Material') : 'Other expenses';
    return h('li', { class: 'p-row' },
      h('span', { class: `chip ${STATUS_CLASS[e.status]}` }, STATUS_LABEL[e.status]),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, e.material_name),
        h('span', { class: 'row-sub' }, [kind, e.store_name, sub].filter(Boolean).join(' \u00b7 ')),
        // A tool purchase waiting in Tools & equipment has no bill to attach here.
        e.kind === 'tool' ? null : h('span', { class: 'bill-links' }, billControl(e, onChanged))),
      h('span', { class: 'row-value' }, money(e.amount, cur)));
  }

  // A bottom sheet, not a centred dialog (kohal, 2026-10-21: "the user is able to fill the form of add
  // expsnse but dont see the send for approval or cancel button... can u have clean the form, its taking
  // tooo much space anyways") - a centred confirm-card has no cap on its own height, so on a short screen
  // or with the keyboard up its own buttons can land off-screen with nothing to scroll them into view.
  // Same amount-sheet/sheet-overlay pattern as the admin's own Give cash sheet (app/static/js/
  // purchase_approvals.js's openGiveSheet) - scrolls internally, capped at 90vh, buttons always reachable.
  function openLogSheet(info) {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const dateInput = dateField(todayIso());
    // Material or other expenses - mandatory (kohal, 2026-11-04). A material purchase is stocked into
    // Inventory once approved, so it also needs a quantity and unit and suggests the names already there.
    const categorySel = selectField([{ value: 'material', label: 'Material' }, { value: 'other', label: 'Other expenses' },
      ...(info.tools ? [{ value: 'tools', label: 'Tools & equipment' }] : [])], '',
      { title: 'Category', placeholder: 'Choose a category' });
    // Material: search the catalog or add a new one (a new name becomes a material once the purchase is approved);
    // Other expenses: just say what it was. Supplier works the same search-or-add way for both.
    const materialPick = searchAddField((info.materials || []).map((m) => ({ value: m.name, label: m.name, unit: m.unit })), '',
      { placeholder: 'Search or add a material' });
    // Tools & equipment: the same search-or-add over the tools already on the list (a new name becomes a tool once approved).
    const toolPick = searchAddField((info.tools || []).map((t) => ({ value: t.name, label: t.name })), '',
      { placeholder: 'Search or add a tool' });
    const nameInput = h('input', { type: 'text', maxlength: 120, autocomplete: 'off' });
    const supplierPick = searchAddField(info.suppliers || [], '', { placeholder: 'Search or add a supplier' });
    const qtyInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off' });
    const unitInput = h('input', { type: 'text', maxlength: 20, autocomplete: 'off', placeholder: 'e.g. bags, litres', list: 'log-units' });
    const unitList = h('datalist', { id: 'log-units' }, (info.units || []).map((n) => h('option', { value: n })));
    const amountInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off' });
    const gstInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: '0' });
    const totalInput = h('input', { type: 'text', disabled: true, value: money(0, info.currency) });
    // The cost is before GST; the total shown is what comes off the balance. For a material it is per unit, times the quantity (kohal,
    // 2026-12-07) - with no quantity it counts once. Other expenses have no quantity, so their cost is the whole cost.
    const recalc = () => {
      const base = LD.purchaseBase(amountInput.value, isCounted() ? qtyInput.value : '');
      totalInput.value = money(base + base * (Number(gstInput.value) || 0) / 100, info.currency);
    };
    [amountInput, gstInput, qtyInput].forEach((el) => el.addEventListener('input', recalc));
    const noteInput = h('textarea', { rows: 2, maxlength: 500 });
    // A material purchase is stocked into one of the stores once approved (kohal, 2026-12-13).
    const storeSel = LD.storeField(info.stores || [], '', { title: 'Into store' });
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Log purchase');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (ev) => { if (ev.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();

    const isMaterial = () => categorySel.value === 'material';
    const isTools = () => categorySel.value === 'tools';
    const isCounted = () => isMaterial() || isTools();       // bought by the piece/unit: cost is per one, times the quantity
    const toolField = field('tool_pick', 'What did you buy', toolPick, { wide: true });
    const materialField = field('material_pick', 'Material', materialPick, { wide: true });
    // Live hint (kohal, 2026-11-14): a name typed in that looks like something already in stock.
    materialField.append(LD.similarMaterialHint(materialPick, { onUse: (m) => materialPick.choose(m.name) }));
    const plainField = field('material_name', 'What did you buy', nameInput, { wide: true });
    // GST is for material purchases only (kohal, 2026-11-04) - Other expenses keep the plain cost.
    const costField = field('amount', 'Cost', amountInput);
    const gstField = field('gst_percent', 'GST %', gstInput);
    const totalField = field('total', 'Total', totalInput);
    const gstRow = h('div', { class: 'field-row' }, gstField, totalField);
    const supplierPickField = field('supplier_pick', 'Supplier', supplierPick, { wide: true });
    const unitField = field('unit', 'Unit', unitInput);
    const qtyField = field('quantity', 'Quantity', qtyInput);
    const qtyRow = h('div', { class: 'field-row' }, qtyField, unitField);
    // A tool is counted in pieces with no GST or unit, so quantity, cost per piece and total sit side by side in one row.
    const toolRow = h('div', { class: 'field-row' });
    const dateRow = h('div', { class: 'field-row' }, costField, field('entry_date', 'Date', dateInput));
    const storeField = field('store_id', 'Into store', storeSel, { wide: true });
    const stockHint = h('p', { class: 'hint' });
    const syncCategory = () => {
      storeField.hidden = !isMaterial();
      supplierPickField.hidden = !isCounted();
      qtyRow.hidden = !isCounted() || isTools();
      toolRow.hidden = !isTools();
      unitField.hidden = isTools();                  // tools are counted in pieces
      stockHint.hidden = !isCounted();
      stockHint.textContent = isTools() ? 'A tool purchase waits for the admin in Tools & equipment, and is added to its stock once approved.'
        : 'A material purchase is added to Inventory stock once it is approved.';
      materialField.hidden = !isMaterial();
      toolField.hidden = !isTools();
      plainField.hidden = isCounted();
      gstRow.hidden = !isCounted() || isTools();
      gstField.hidden = !isMaterial();               // GST is for material only
      // Move quantity, cost and total into the tools row, or back to where a material / other purchase has them.
      if (isTools()) toolRow.append(qtyField, costField, totalField);
      else { qtyRow.prepend(qtyField); dateRow.prepend(costField); gstRow.append(totalField); }
      costField.querySelector('label').textContent = isMaterial() ? 'Cost per unit (before GST)' : (isTools() ? 'Cost per piece' : 'Cost');
      if (!isMaterial()) gstInput.value = '';
      recalc();
    };
    categorySel.addEventListener('change', syncCategory);
    // Picking an existing material fills in the unit it is counted in.
    materialPick.addEventListener('change', () => { const it = materialPick.item; if (it && it.unit) unitInput.value = it.unit; });
    syncCategory();

    const form = h('form', { novalidate: true, class: 'amount-sheet-form',
      onsubmit: async (ev) => {
        ev.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        const pending = {};
        if (isMaterial() && materialPick.unresolved) pending.material_pick = 'Pick a material from the list, or tap + Add';
        if (isTools() && toolPick.unresolved) pending.tool_pick = 'Pick a tool from the list, or tap + Add';
        if (isCounted() && supplierPick.unresolved) pending.supplier_pick = 'Pick a supplier from the list, or tap + Add';
        if (Object.keys(pending).length) { (showFieldErrors(form, pending) || errorBox).focus?.(); return; }
        // A new name that looks like something in stock - use that one, or go ahead with the new name.
        if (isMaterial() && materialPick.value && !materialPick.item) {
          const typed = materialPick.value;
          const choice = await LD.checkSimilarMaterial(typed, { newLabel: `Log \u201c${typed}\u201d as a new material` });
          if (!choice) return;
          if (choice.use) materialPick.choose(choice.use.name);
        }
        saveBtn.disabled = true;
        try {
          // A tool purchase is kept in Tools & equipment, waiting for the admin there; the cash only comes off once approved.
          if (isTools()) {
            await api('/api/tools/purchases', {
              method: 'POST', body: { name: toolPick.value, qty: qtyInput.value, rate: amountInput.value, supplier: supplierPick.value,
                entry_date: dateInput.value, remark: noteInput.value },
            });
            toast('Sent to the admin for approval');
            finish();
            load();
            return;
          }
          await api('/api/cash-purchases/me', {
            method: 'POST', body: {
              category: categorySel.value, entry_date: dateInput.value, material_name: isMaterial() ? materialPick.value : nameInput.value,
              quantity: isMaterial() ? (qtyInput.value || null) : null, unit: isMaterial() ? unitInput.value : '', amount: isMaterial() ? LD.purchaseAmount(amountInput.value, qtyInput.value) : amountInput.value, gst_percent: isMaterial() ? (gstInput.value || '0') : '0', supplier: isMaterial() ? supplierPick.value : '', note: noteInput.value,
              store_id: isMaterial() ? Number(storeSel.value) : null,
            },
          });
          toast('Purchase logged');
          finish();
          load();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          const fields = { ...(err.fields || {}) };
          if (isMaterial() && fields.material_name) { fields.material_pick = fields.material_name; delete fields.material_name; }
          if (isTools()) {                                       // the tools form names its fields differently
            const rename = { name: 'tool_pick', qty: 'quantity', rate: 'amount', supplier: 'supplier_pick', remark: 'note' };
            Object.keys(rename).forEach((k) => { if (fields[k]) { fields[rename[k]] = fields[k]; delete fields[k]; } });
          }
          (showFieldErrors(form, fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      h('p', { class: 'hint' }, info.tools ? 'Choose Material for materials, or Tools & equipment for tools.' : 'If it is a material purchase, choose Material as the category.'),
      errorBox,
      field('category', 'Category', categorySel, { wide: true }),
      materialField, toolField, plainField,
      unitList,
      storeField,
      qtyRow,
      toolRow,
      dateRow,
      gstRow,
      supplierPickField,
      field('note', 'Note', noteInput, { wide: true }),
      stockHint,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Log purchase' },
      h('h2', {}, 'Log purchase'), form));
    document.body.append(overlay);
  }

  // A bottom sheet too, same reasoning and same amount-sheet pattern as openLogSheet above.
  function openRequestSheet() {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const amountInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off' });
    const noteInput = h('textarea', { rows: 2, maxlength: 500 });
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Request cash');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (ev) => { if (ev.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();

    const form = h('form', { novalidate: true, class: 'amount-sheet-form',
      onsubmit: async (ev) => {
        ev.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        try {
          await api('/api/cash-purchases/requests', { method: 'POST', body: { amount: amountInput.value, note: noteInput.value } });
          toast('Request sent');
          finish();
          load();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      field('amount', 'How much do you need', amountInput, { wide: true }),
      field('note', 'What for (optional)', noteInput, { wide: true }),
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Request cash' },
      h('h2', {}, 'Request cash'), form));
    document.body.append(overlay);
    amountInput.focus?.();
  }

  const REQ_STATUS_LABEL = { pending: 'Awaiting approval', fulfilled: 'Fulfilled', rejected: 'Rejected' };
  const REQ_STATUS_CLASS = { pending: 'chip-today', fulfilled: 'chip-active', rejected: 'chip-off' };

  function requestRow(r, cur) {
    return h('li', { class: 'p-row' },
      h('span', { class: `chip ${REQ_STATUS_CLASS[r.status]}` }, REQ_STATUS_LABEL[r.status]),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, money(r.amount, cur)),
        h('span', { class: 'row-sub' }, [fmtDate(r.created_at.slice(0, 10)), r.note || null].filter(Boolean).join(' · '))));
  }

  function pillTabs(active, data) {
    return h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Cash purchase section' },
      h('button', { type: 'button', class: 'filter-chip', 'aria-pressed': String(active === 'request'),
        onclick: () => { activeTab = 'request'; load(); } }, 'Request cash'),
      h('button', { type: 'button', class: 'filter-chip', 'aria-pressed': String(active === 'log'),
        onclick: () => { activeTab = 'log'; load(); } }, 'Log purchase'),
      // Whoever may add a project's expenses gets a third tab for them (kohal, 2026-12-19).
      data.projects ? h('button', { type: 'button', class: 'filter-chip', 'aria-pressed': String(active === 'expense'),
        onclick: () => { activeTab = 'expense'; load(); } }, 'Log project expense') : null);
  }

  // Log project expense: which running project, what kind of expense, the cost and a note. It waits for the admin (Projects > Expense
  // approval) and only then comes off this person's cash and lands on the project - the same route as "+ Add expense" inside a project.
  function openExpenseSheet(info) {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const projectSel = selectField((info.projects || []).map((p) => ({ value: String(p.id), label: `${p.code} \u00b7 ${p.title}` })), '',
      { title: 'Project', placeholder: info.projects.length ? 'Choose a project' : 'No running projects' });
    const categorySel = selectField((info.expense_categories || []).map((c) => ({ value: c, label: c })), '',
      { title: 'Category', placeholder: 'Choose a category' });
    const amountInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off' });
    const noteInput = h('textarea', { rows: 2, maxlength: 300 });
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Send for approval');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (ev) => { if (ev.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();

    const form = h('form', { novalidate: true, class: 'amount-sheet-form',
      onsubmit: async (ev) => {
        ev.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        if (!projectSel.value) { (showFieldErrors(form, { project: 'Choose the project this expense is for' }) || errorBox).focus?.(); return; }
        saveBtn.disabled = true;
        try {
          await api(`/api/projects/${projectSel.value}/tally-expenses`, {
            method: 'POST', body: { category: categorySel.value, amount: amountInput.value, note: noteInput.value },
          });
          toast('Sent for approval');
          finish();
          load();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields || {}) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      field('project', 'Project', projectSel, { wide: true }),
      field('category', 'Category', categorySel, { wide: true }),
      field('amount', 'Cost', amountInput, { wide: true }),
      field('note', 'Note', noteInput, { wide: true, hint: 'Needed for Misc expenses.' }),
      h('p', { class: 'hint' }, 'It waits for the admin, and comes off your cash once approved.'),
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Log project expense' },
      h('h2', {}, 'Log project expense'), form));
    document.body.append(overlay);
  }

  function renderExpenseTab(data, cur) {
    const a = data.account;
    if (!a) return h('p', { class: 'hint' }, 'No cash has been given to you yet.');
    const rows = data.entries.filter((e) => e.project_code);
    return h('div', {},
      h('div', { class: 'p-section-head' },
        h('p', { class: 'wk-legend' }, `Given ${money(a.given_total, cur)} \u00b7 Spent ${money(a.spent_total, cur)} \u00b7 Remaining ${money(a.remaining, cur)}`),
        h('button', { class: 'btn small', type: 'button', onclick: () => openExpenseSheet(data) }, '+ Log expense')),
      rows.length
        ? h('ul', { class: 'card-group' }, rows.map((e) => entryRow(e, cur, load)))
        : h('p', { class: 'hint' }, 'No project expenses logged yet.'));
  }

  function renderRequestTab(data, cur) {
    const pendingReq = data.requests.find((r) => r.status === 'pending');
    const past = data.requests.filter((r) => r.status !== 'pending');
    // A pending request gets the same card the resolved ones below get, not a line of plain text (kohal,
    // 2026-10-21: "this waiting for approval should not just be text, it should be a block like fulfilled,
    // but it should say awaiting approval") - reuses requestRow, same as history.
    const head = pendingReq
      ? h('ul', { class: 'card-group' }, [requestRow(pendingReq, cur)])
      : h('div', { class: 'p-section-head' },
          h('p', { class: 'hint' }, 'Need cash for something? Ask the admin.'),
          h('button', { class: 'btn small', type: 'button', onclick: openRequestSheet }, '+ Request cash'));
    return h('div', {},
      head,
      past.length
        ? h('ul', { class: 'card-group' }, past.map((r) => requestRow(r, cur)))
        : (pendingReq ? null : h('p', { class: 'hint' }, 'No past requests.')));
  }

  function renderLogTab(data, cur) {
    const a = data.account;
    if (!a) {
      return h('p', { class: 'hint' }, data.can_request
        ? 'No cash has been given to you yet - use Request cash to ask the admin.'
        : 'No cash has been given to you yet.');
    }
    return h('div', {},
      h('div', { class: 'p-section-head' },
        h('p', { class: 'wk-legend' }, `Given ${money(a.given_total, cur)} · Spent ${money(a.spent_total, cur)} · Remaining ${money(a.remaining, cur)}`),
        h('button', { class: 'btn small', type: 'button', onclick: () => openLogSheet(data) }, '+ Log purchase')),
      data.entries.length
        ? h('ul', { class: 'card-group' }, data.entries.map((e) => entryRow(e, cur, load)))
        : h('p', { class: 'hint' }, 'Nothing logged yet.'));
  }

  async function load() {
    let data;
    try { data = await api('/api/cash-purchases/me'); }
    catch (err) { section.hidden = true; return; }
    section.hidden = false;
    // Daily-wage pay settles day by day already - no Request cash tab to switch to at all (kohal,
    // 2026-10-21: "daily wages employee should not be able to request for cash"), straight to Log
    // purchase, the only thing left for them to do here.
    if (!data.can_request) activeTab = 'log';
    else if (activeTab === null) activeTab = data.account ? 'log' : 'request';
    const cur = data.currency;
    // .append() itself (unlike h()) stringifies a bare null into the literal text "null" instead of
    // skipping it - h('div', ...) here filters it the same way every other null child in this app does.
    clear(body).append(h('div', {},
      data.can_request ? pillTabs(activeTab, data) : null,
      activeTab === 'request' ? renderRequestTab(data, cur)
        : activeTab === 'expense' && data.projects ? renderExpenseTab(data, cur) : renderLogTab(data, cur)));
  }

  load();
})();

/* Admin only: site categories people typed in that aren't on the list yet. Each waits here until the
   admin approves it (it joins the list) or points it at an existing category (every survey and client
   using the typed name moves over). Hidden when nothing is waiting. */
(() => {
  'use strict';

  const section = document.getElementById('me-approvals');
  if (!section) return;
  const list = document.getElementById('me-approvals-list');
  const { h, clear, api, toast, selectField } = window.LD;

  async function load() {
    let data;
    try {
      data = await api('/api/site-categories/requests');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.requests.length === 0;
    clear(list);
    data.requests.forEach((r) => list.append(requestRow(r, data.categories)));
  }

  function requestRow(r, categories) {
    const target = selectField(
      categories.map((c) => ({ value: c, label: c })),
      categories[0] || '', { title: `Point "${r.name}" at`, placeholder: 'Choose a category' });
    target.setAttribute('aria-label', `Existing category for ${r.name}`);

    const act = async (path, body) => {
      try {
        await api(`/api/site-categories/requests/${r.id}/${path}`, { method: 'POST', body });
        toast(path === 'approve' ? `"${r.name}" added to the list` : `"${r.name}" pointed at ${body.target}`);
        load();
      } catch (err) {
        toast(err.message, true);
      }
    };

    const uses = r.uses ? `used on ${r.uses} ${r.uses === 1 ? 'record' : 'records'}` : 'not used yet';
    return h('div', { class: 'card me-row approval-row' },
      h('div', { class: 'approval-main' },
        h('strong', {}, r.name),
        h('span', { class: 'hint' }, `Typed by ${r.requested_by || 'someone'} · ${uses}`)),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act('approve', {}) }, 'Approve'),
        target,
        h('button', { class: 'btn small', type: 'button', onclick: () => {
          if (!target.value) { toast('Choose a category first', true); return; }
          act('redirect', { target: target.value });
        } }, 'Redirect')));
  }

  load();
})();

/* Odometer photos and readings waiting for a decision (kohal, 2026-10-27: "both checkin and checkout odo pics
   should be approved by admin or project manager") - one approval per check-in/out pair, by the admin or that
   session's project manager (app/petrol.py's can_approve_petrol). The amount only counts once approved.
   Hidden when nothing's waiting. */
(() => {
  'use strict';

  const section = document.getElementById('me-petrol-approvals');
  if (!section) return;
  const list = document.getElementById('me-petrol-approvals-list');
  const { h, clear, api, toast, confirm, money } = window.LD;

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  }

  async function load() {
    let data;
    try {
      data = await api('/api/petrol/approvals');
    } catch (err) {
      section.hidden = true;
      return;
    }
    section.hidden = data.approvals.length === 0;
    clear(list);
    data.approvals.forEach((r) => list.append(approvalRow(r, data.currency)));
  }

  async function act(r, action) {
    if (action === 'reject') {
      const sure = await confirm('Reject this petrol claim? This cannot be undone.', { ok: 'Reject', danger: true, title: 'Reject petrol' });
      if (!sure) return;
    }
    try {
      await api(`/api/petrol/${r.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      load();
    } catch (err) {
      toast(err.message, true);
    }
  }

  const photoLink = (url, label) => (url
    ? h('a', { class: 'petrol-photo', href: url, target: '_blank', rel: 'noopener noreferrer' },
      h('img', { src: url, alt: `${label} odometer photo`, loading: 'lazy' }), h('span', { class: 'hint' }, label))
    : null);

  function approvalRow(r, cur) {
    return h('div', { class: 'card me-row approval-row petrol-approval' },
      h('div', { class: 'approval-main' },
        h('strong', {}, r.user_name),
        h('span', { class: 'hint' }, [fmtDate(r.work_date), r.project_title].filter(Boolean).join(' · ')),
        h('span', { class: 'hint' }, `${r.in_reading} → ${r.out_reading} · ${r.km} km · ${money(r.amount, cur)}`),
        h('div', { class: 'petrol-photos' }, photoLink(r.in_photo_url, 'Check-in'), photoLink(r.out_photo_url, 'Check-out'))),
      h('div', { class: 'approval-actions' },
        h('button', { class: 'btn small primary', type: 'button', onclick: () => act(r, 'approve') }, 'Approve'),
        h('button', { class: 'btn small', type: 'button', onclick: () => act(r, 'reject') }, 'Reject')));
  }

  load();
})();

/* Today's plan as a popup (kohal, 2026-11-16: "show meetings as popup of that day when admin opens me tab") - the admin's meetings, calls and open tasks
   for today in the order set on the Plan tab, shown once a day on the first time Me is opened on this phone (remembered in the browser, "on the phone is
   fine"). Nothing planned, nothing shown - and not counted as shown, so something added later the same day still pops up. Only the admin has a Planner
   tile, which is how this knows to run. */
(() => {
  'use strict';

  if (!document.querySelector('a.me-tile[href="/planner"]')) return;
  const { h, api, closeOnBack } = window.LD;
  const today = new Date().toLocaleDateString('en-CA');
  const KEY = 'planner-popup-day';
  try { if (window.localStorage.getItem(KEY) === today) return; } catch (err) { /* private window: it just shows every time */ }

  const TAG = { client_meeting: 'Meeting', call: 'Call', site_visit: 'Site visit', work: 'Work' };
  const clock = (hhmm) => {
    const [hh, mm] = hhmm.split(':').map(Number);
    return `${hh % 12 || 12}:${String(mm).padStart(2, '0')} ${hh >= 12 ? 'PM' : 'AM'}`;
  };

  async function show() {
    let d;
    try { d = await api(`/api/planner/day?date=${today}`); } catch (err) { return; }
    const meetings = new Map(d.meetings.map((m) => [m.id, m]));
    const tasks = new Map(d.tasks.map((t) => [t.id, t]));
    const rows = [];
    d.order.forEach(([kind, id]) => {
      if (kind === 'meeting') {
        const m = meetings.get(id);
        if (m.status !== 'planned') return;
        rows.push(h('li', { class: 'p-row' },
          h('span', { class: 'p-main' }, h('span', { class: 'row-title' }, m.client_name),
            h('span', { class: 'row-sub' }, [m.meeting_time ? clock(m.meeting_time) : '', m.purpose, m.kind === 'call' ? m.contact_no : m.place].filter(Boolean).join(' · '))),
          h('span', { class: 'chip chip-role' }, TAG[m.kind])));
      } else {
        const t = tasks.get(id);
        if (t.done) return;
        rows.push(h('li', { class: 'p-row' },
          h('span', { class: 'p-main' }, h('span', { class: 'row-title' }, t.title), t.task_time ? h('span', { class: 'row-sub' }, clock(t.task_time)) : null),
          h('span', { class: 'chip chip-role' }, TAG[t.kind])));
      }
    });
    if (!rows.length) return;
    try { window.localStorage.setItem(KEY, today); } catch (err) { /* see above */ }

    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    const dayName = new Date().toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': "Today's plan" },
      h('h2', {}, "Today's plan"),
      h('p', { class: 'hint' }, dayName),
      h('ul', { class: 'card-group plan-today-list' }, rows),
      h('div', { class: 'confirm-actions' },
        h('button', { class: 'btn', type: 'button', onclick: () => finish() }, 'Close'),
        h('a', { class: 'btn primary', href: '/planner' }, 'Open plan'))));
    document.body.append(overlay);
  }

  show();
})();
