/* Bills on a project (kohal, 2026-12-20): the "Bills" part of a project's Bills & payment tab. Visible to the admin and the accountant only.
   "+ Add bill" opens a bottom drawer for a new bill; each bill below shows what was billed, then every receipt against it, then what is left
   to receive. The admin records a receipt (TDS, bank account, date, mode) from the bill's own "Payment received" button. Loaded before
   projects.js, which calls ProjectBills.render(container, project, currency). */
(() => {
  'use strict';

  const { h, clear, api, toast, field, showFieldErrors, selectField, dateField, closeOnBack, confirm } = window.LD;

  const rupees = (v, cur) => `${cur}${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 }).format(Number(v) || 0)}`;
  const round2 = (n) => Math.round((n + Number.EPSILON) * 100) / 100;
  const num = (v) => (v === '' || v === null || v === undefined || Number.isNaN(Number(v)) ? 0 : Number(v));
  const pct = (v) => `${Number(Number(v).toFixed(3))}%`;
  const fmtDate = (iso) => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  };
  const todayIso = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const STATUS = { open: ['Open', 'hold'], part: ['Part paid', 'sent'], paid: ['Paid', 'done'] };

  const FILE_TYPES = 'image/jpeg,image/png,image/webp,application/pdf';

  async function uploadFile(projectId, billId, file) {
    const body = new FormData();
    body.append('bill', file);
    const res = await fetch(`/api/projects/${projectId}/bills/${billId}/file`, { method: 'POST', body, credentials: 'same-origin' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || 'Could not upload the bill');
  }

  const readOnly = (value = '') => h('input', { type: 'text', readonly: true, tabindex: '-1', value });

  /* The bottom drawer both forms sit in - the same pieces as a payment step's sheet (see projects.js). Returns finish(). */
  function openDrawer({ eyebrow, title, body, foot, focus }) {
    const trigger = document.activeElement;
    const overlay = h('div', { class: 'overlay' });
    const scroll = h('div', { class: 'drawer-scroll' }, body);
    const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
    const drawer = h('div', { class: 'drawer' },
      h('div', { class: 'drawer-head' },
        h('div', { class: 'sheet-handle', 'aria-hidden': 'true' }),
        h('div', { class: 'drawer-head-row' },
          h('div', { class: 'drawer-titles' }, eyebrow ? h('p', { class: 'step-sheet-eyebrow' }, eyebrow) : null, h('h2', {}, title)),
          closeX)),
      scroll, h('div', { class: 'drawer-foot' }, foot));
    const onKey = (e) => { if (e.key === 'Escape') { e.preventDefault(); finish(); } };
    const finish = closeOnBack(() => {
      window.removeEventListener('keydown', onKey, true);
      overlay.remove();
      drawer.remove();
      document.body.classList.remove('locked');
      if (trigger && trigger.isConnected) trigger.focus();
    });
    overlay.onclick = () => finish();
    closeX.onclick = () => finish();
    document.body.classList.add('locked');
    window.addEventListener('keydown', onKey, true);
    document.body.append(overlay, drawer);
    if (focus) focus.focus();
    return { finish, scroll };
  }

  /* ---------- Add bill / Edit bill ---------- */

  // `bill` is given to correct one that is already there (kohal, 2026-12-22: "give edit option in add bill"): the same form, filled in. It is only
  // offered while no payment is received against the bill (kohal: "edit and delete should only be available before payment received").
  function openBillForm(P, data, cur, reload, bill = null) {
    const editing = !!bill;
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const text = (attrs = {}) => h('input', { type: 'text', autocomplete: 'off', ...attrs });
    const numberIn = (attrs = {}) => h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', ...attrs });

    const billNo = text({ maxlength: 60, value: editing ? bill.bill_no : '' });
    const billDate = dateField(editing ? bill.bill_date : todayIso(), { placeholder: 'Bill date', clearable: false });
    const typeSel = selectField(data.bill_types, editing ? bill.bill_type : 'ra', { title: 'Bill type', placeholder: 'Choose' });
    const poNo = text({ maxlength: 60, value: editing ? bill.po_no : '' });
    const poDate = dateField(editing ? bill.po_date || '' : '', { placeholder: 'PO date' });
    const party = text({ maxlength: 160, value: editing ? bill.party_name : data.client.party_name });
    const address = h('textarea', { rows: 3, maxlength: 600 });
    address.value = editing ? bill.address : data.client.address || '';
    const gstNo = text({ maxlength: 20, value: editing ? bill.gst_no : data.client.gst_no || '', autocapitalize: 'characters' });
    const particulars = text({ maxlength: 300, value: editing ? bill.particulars : '' });
    const uom = text({ maxlength: 20, placeholder: 'e.g. Nos, Mtr, LS', value: editing ? bill.uom : '' });
    const qty = numberIn({ placeholder: '0', value: editing ? String(bill.qty) : '' });
    const amount = numberIn({ placeholder: '0', value: editing ? String(bill.amount) : '' });
    const gstPct = numberIn({ placeholder: '0', value: editing ? String(bill.gst_percent) : '18', max: '100' });
    const gstAmt = readOnly();
    const total = readOnly();
    const billFile = editing ? null : h('input', { type: 'file', accept: FILE_TYPES });      // a bill that is there already has its own file buttons
    const recalc = () => {
      const base = num(amount.value);
      const gst = round2(base * num(gstPct.value) / 100);
      gstAmt.value = base ? rupees(gst, cur) : '';
      total.value = base ? rupees(round2(base + gst), cur) : '';
    };
    [amount, gstPct].forEach((el) => el.addEventListener('input', recalc));
    recalc();

    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, editing ? 'Save changes' : 'Save bill');
    const body = h('div', { class: 'bill-form' }, errorBox,
      h('div', { class: 'field-row' }, field('bill_no', 'Bill no.', billNo), field('bill_date', 'Bill date', billDate)),
      field('bill_type', 'Bill type', typeSel),
      h('div', { class: 'field-row' }, field('po_no', 'PO no.', poNo), field('po_date', 'PO date', poDate)),
      field('party_name', 'Client / party name', party),
      field('address', 'Address', address),
      field('gst_no', 'GST no.', gstNo),
      field('particulars', 'Particulars', particulars),
      h('div', { class: 'field-row' }, field('uom', 'UOM', uom), field('qty', 'Qty', qty)),
      h('div', { class: 'field-row' }, field('amount', `Amount (${cur})`, amount), field('gst_percent', 'GST %', gstPct)),
      h('div', { class: 'field-row' }, field('gst_amount', 'GST amt', gstAmt), field('total_amount', 'Total amt', total)),
      billFile ? field('bill_file', 'Bill copy (PDF or photo, optional)', billFile) : null);
    const { finish, scroll } = openDrawer({ eyebrow: editing ? `${P.code} \u00b7 ${bill.type_label} ${bill.bill_no}` : P.code, title: editing ? 'Edit bill' : 'Add bill', body, foot: saveBtn, focus: billNo });

    saveBtn.onclick = async () => {
      errorBox.hidden = true;
      showFieldErrors(scroll, {});
      saveBtn.disabled = true;
      try {
        const fields = {
          bill_no: billNo.value, bill_date: billDate.value, bill_type: typeSel.value, po_no: poNo.value, po_date: poDate.value || null,
          party_name: party.value, address: address.value, gst_no: gstNo.value, particulars: particulars.value, uom: uom.value,
          qty: qty.value, amount: amount.value, gst_percent: gstPct.value };
        if (editing) {
          await api(`/api/projects/${P.id}/bills/${bill.id}`, { method: 'PATCH', body: fields });
          toast('Bill saved');
        } else {
          const added = await api(`/api/projects/${P.id}/bills`, { method: 'POST', body: fields });
          // The bill is saved by now; its file goes up second, so a file that won't upload never costs the typed-in bill.
          let fileError = null;
          if (billFile.files.length) {
            try { await uploadFile(P.id, added.added_id, billFile.files[0]); } catch (err) { fileError = err.message; }
          }
          if (fileError) toast(`Bill added, but its file didn't upload: ${fileError}. Add it from the bill.`, true);
          else toast('Bill added');
        }
        finish();
        reload();
      } catch (err) {
        saveBtn.disabled = false;
        const fields = err.fields || {};
        const some = Object.keys(fields).length > 0;
        if (some) (showFieldErrors(scroll, fields) || errorBox).focus?.();
        errorBox.textContent = some ? '' : err.message;
        errorBox.hidden = some;
      }
    };
  }

  /* ---------- Payment received (admin) ---------- */

  // `payment` is given to correct one already recorded (kohal, 2026-12-22): the same form, filled in, and what it paid counts as free again.
  function openReceive(P, bill, data, cur, reload, payment = null) {
    const editing = !!payment;
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const baseLeft = bill.base_left + (editing ? payment.base_amount : 0);
    const leftPct = bill.amount ? Math.round(baseLeft * 100000 / bill.amount) / 1000 : 0;
    const numberIn = (attrs = {}) => h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', ...attrs });

    const basePct = numberIn({ value: String(editing ? payment.base_percent : leftPct), max: '100' });
    const baseAmt = readOnly();
    const gstPct = readOnly(`${pct(bill.gst_percent)}`);
    const gstAmt = readOnly();
    const tdsPct = numberIn({ placeholder: '0', max: '100', value: editing && payment.tds_percent ? String(payment.tds_percent) : '' });
    const tdsAmt = readOnly();
    const received = readOnly();
    received.classList.add('bill-received');
    const accountSel = selectField(data.accounts, editing ? payment.payment_account : '', { title: 'Bank account', placeholder: 'Choose an account' });
    const dateIn = dateField(editing ? payment.paid_date : todayIso(), { placeholder: 'Date received', clearable: false });
    const modeSel = selectField(data.modes, editing ? payment.mode : '', { title: 'Mode', placeholder: 'Choose' });

    const recalc = () => {
      const base = round2(bill.amount * num(basePct.value) / 100);
      const gst = round2(base * bill.gst_percent / 100);
      const tds = round2(base * num(tdsPct.value) / 100);
      baseAmt.value = rupees(base, cur);
      gstAmt.value = rupees(gst, cur);
      tdsAmt.value = rupees(tds, cur);
      received.value = rupees(round2(base + gst - tds), cur);
    };
    [basePct, tdsPct].forEach((el) => el.addEventListener('input', recalc));
    recalc();

    const allBtn = h('button', { type: 'button', class: 'btn small', onclick: () => { basePct.value = String(leftPct); recalc(); } }, `All that's left · ${pct(leftPct)}`);
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, editing ? 'Save changes' : 'Save payment');
    const body = h('div', { class: 'bill-form' }, errorBox,
      h('div', { class: 'pay-overview' },
        h('p', { class: 'pay-overview-title' }, `${bill.type_label} ${bill.bill_no}`),
        h('dl', { class: 'pay-overview-grid' },
          h('dt', {}, 'Particulars'), h('dd', {}, bill.particulars),
          h('dt', {}, 'Bill amount'), h('dd', {}, rupees(bill.amount, cur)),
          h('dt', {}, `GST ${pct(bill.gst_percent)}`), h('dd', {}, rupees(bill.gst_amount, cur)),
          h('dt', {}, 'Bill total'), h('dd', {}, rupees(bill.total_amount, cur)),
          h('dt', {}, editing ? 'Received, without this payment' : 'Received so far'), h('dd', {}, rupees(bill.received - (editing ? payment.amount_received : 0), cur)),
          h('dt', { class: 'is-total' }, editing ? 'Left, without this payment' : 'Left to receive'),
          h('dd', { class: 'is-total' }, rupees(editing ? bill.total_amount - (bill.received - payment.amount_received) - bill.tds_total + payment.tds_amount : bill.remaining, cur)))),
      editing || bill.payments.length ? null : h('p', { class: 'hint' }, 'Once a payment is saved, this bill can no longer be edited or deleted.'),
      h('div', { class: 'field-row' }, field('base_percent', 'Base amt %', basePct), field('base_amount', 'Base amt', baseAmt)),
      h('div', { class: 'step-chips' }, allBtn),
      h('div', { class: 'field-row' }, field('gst_percent', 'GST % of bill amt', gstPct), field('gst_amount', 'GST amt', gstAmt)),
      h('div', { class: 'field-row' }, field('tds_percent', 'TDS %', tdsPct), field('tds_amount', 'TDS amt', tdsAmt)),
      field('amount_received', 'Amt recd', received),
      field('payment_account', 'Bank account', accountSel),
      h('div', { class: 'field-row' }, field('paid_date', 'Date', dateIn), field('mode', 'Mode', modeSel)));
    const { finish, scroll } = openDrawer({ eyebrow: `${P.code} · ${bill.type_label} ${bill.bill_no}`, title: editing ? 'Edit payment received' : 'Payment received', body, foot: saveBtn, focus: basePct });

    saveBtn.onclick = async () => {
      errorBox.hidden = true;
      showFieldErrors(scroll, {});
      saveBtn.disabled = true;
      try {
        const fields = { base_percent: basePct.value, tds_percent: tdsPct.value, payment_account: accountSel.value, paid_date: dateIn.value, mode: modeSel.value };
        if (editing) await api(`/api/projects/${P.id}/bills/${bill.id}/payments/${payment.id}`, { method: 'PATCH', body: fields });
        else await api(`/api/projects/${P.id}/bills/${bill.id}/payments`, { method: 'POST', body: fields });
        toast(editing ? 'Payment saved' : 'Payment recorded');
        finish();
        reload();
      } catch (err) {
        saveBtn.disabled = false;
        const fields = err.fields || {};
        const some = Object.keys(fields).length > 0;
        if (some) (showFieldErrors(scroll, fields) || errorBox).focus?.();
        errorBox.textContent = some ? '' : err.message;
        errorBox.hidden = some;
      }
    };
  }

  /* ---------- Credit note (admin) ---------- */

  // What a client paid over the amount billed (kohal, 2026-12-22): kept as a credit note against the bill, with its file. Only once the bill is fully
  // received - before that, what came in is not more than what was billed, and the person is told so.
  async function openCreditNote(P, bill, data, cur, reload) {
    if (bill.status !== 'paid') {
      await confirm('Payment received is not more than the billed amount, so a credit note can\u2019t be uploaded.', { ok: 'OK', title: 'Credit note', info: true });
      return;
    }
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const text = (attrs = {}) => h('input', { type: 'text', ...attrs });
    const noIn = text({ maxlength: 60 });
    const dateIn = dateField(todayIso(), { placeholder: 'Credit note date', clearable: false });
    const amountIn = h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', placeholder: '0' });
    const accountSel = selectField(data.accounts, '', { title: 'Bank account', placeholder: 'Choose an account' });
    const modeSel = selectField(data.modes, '', { title: 'Mode', placeholder: 'Choose' });
    const fileIn = h('input', { type: 'file', accept: FILE_TYPES });
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, 'Save credit note');
    const body = h('div', { class: 'bill-form' }, errorBox,
      h('p', { class: 'hint' }, `${bill.type_label} ${bill.bill_no} has been received in full. Add the credit note for what was paid over the billed amount.`),
      h('div', { class: 'field-row' }, field('credit_note_no', 'Credit note no.', noIn), field('credit_note_date', 'Date', dateIn)),
      field('amount', `Extra amount received (${cur})`, amountIn),
      field('payment_account', 'Bank account', accountSel),
      field('mode', 'Mode', modeSel),
      field('credit_note_file', 'Credit note (PDF or photo)', fileIn));
    const { finish, scroll } = openDrawer({ eyebrow: `${P.code} \u00b7 ${bill.type_label} ${bill.bill_no}`, title: 'Add credit note', body, foot: saveBtn, focus: noIn });

    saveBtn.onclick = async () => {
      errorBox.hidden = true;
      showFieldErrors(scroll, {});
      saveBtn.disabled = true;
      try {
        const form = new FormData();
        form.append('credit_note_no', noIn.value);
        form.append('credit_note_date', dateIn.value);
        form.append('amount', amountIn.value);
        form.append('payment_account', accountSel.value);
        form.append('mode', modeSel.value);
        if (fileIn.files.length) form.append('credit_note_file', fileIn.files[0]);
        const res = await fetch(`/api/projects/${P.id}/bills/${bill.id}/credit-notes`, { method: 'POST', body: form, credentials: 'same-origin' });
        const out = await res.json().catch(() => ({}));
        if (!res.ok) throw Object.assign(new Error(out.error || 'Could not save the credit note'), { fields: out.fields });
        toast('Credit note saved');
        finish();
        reload();
      } catch (err) {
        saveBtn.disabled = false;
        const fields = err.fields || {};
        const some = Object.keys(fields).length > 0;
        if (some) (showFieldErrors(scroll, fields) || errorBox).focus?.();
        errorBox.textContent = some ? '' : err.message;
        errorBox.hidden = some;
      }
    };
  }

  /* ---------- The list ---------- */

  function billCard(bill, P, data, cur, reload) {
    const [statusLabel, tone] = STATUS[bill.status];
    const step = (cls, label, detail, amount, edit = null) => h('li', { class: `bill-step ${cls}` },
      h('span', { class: 'bill-step-main' }, h('span', { class: 'bill-step-label' }, label), detail ? h('span', { class: 'bill-step-detail' }, detail) : null,
        edit ? h('button', { type: 'button', class: 'link-btn bill-step-edit', onclick: edit }, 'Edit') : null),
      h('span', { class: 'bill-step-amount' }, amount));
    const timeline = h('ul', { class: 'bill-timeline' },
      step('raised', 'Bill raised', fmtDate(bill.bill_date), rupees(bill.total_amount, cur)),
      ...bill.payments.map((p) => step('received', 'Received',
        [fmtDate(p.paid_date), p.payment_account, p.mode, `${pct(p.base_percent)} of the amount`, p.tds_amount ? `TDS ${rupees(p.tds_amount, cur)}` : null].filter(Boolean).join(' · '),
        rupees(p.amount_received, cur), data.can_record && !bill.credit_notes.length ? () => openReceive(P, bill, data, cur, reload, p) : null)),
      step(bill.status === 'paid' ? 'settled' : 'left', bill.status === 'paid' ? 'Nothing left to receive' : 'Left to receive', null, rupees(bill.remaining, cur)),
      ...bill.credit_notes.map((n) => {
        const li = step('received', 'Credit note',
          [fmtDate(n.credit_note_date), `CN ${n.credit_note_no}`, n.payment_account, n.mode].filter(Boolean).join(' \u00b7 '), rupees(n.amount, cur));
        if (n.file_url) li.querySelector('.bill-step-main').append(h('a', { href: n.file_url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn bill-step-edit' }, 'View'));
        return li;
      }));

    const poLine = [bill.po_no ? `PO ${bill.po_no}${bill.po_date ? ` (${fmtDate(bill.po_date)})` : ''}` : null, `Bill date ${fmtDate(bill.bill_date)}`].filter(Boolean).join(' · ');
    const details = h('details', { class: 'bill-details' }, h('summary', {}, 'Bill details'),
      h('dl', { class: 'pay-overview-grid' },
        h('dt', {}, 'Party'), h('dd', {}, bill.party_name),
        bill.address ? [h('dt', {}, 'Address'), h('dd', { class: 'bill-address' }, bill.address)] : null,
        bill.gst_no ? [h('dt', {}, 'GST no.'), h('dd', {}, bill.gst_no)] : null,
        h('dt', {}, 'Particulars'), h('dd', {}, bill.particulars),
        h('dt', {}, 'Qty'), h('dd', {}, `${Number(bill.qty)} ${bill.uom}`),
        h('dt', {}, 'Amount'), h('dd', {}, rupees(bill.amount, cur)),
        h('dt', {}, `GST ${pct(bill.gst_percent)}`), h('dd', {}, rupees(bill.gst_amount, cur)),
        h('dt', {}, 'Total'), h('dd', {}, rupees(bill.total_amount, cur)),
        bill.created_by ? [h('dt', {}, 'Raised by'), h('dd', {}, bill.created_by)] : null));
    // The bill itself: view it, or attach it now if it wasn't to hand when the bill was raised (a new file replaces the old one).
    const picker = (label) => {
      const input = h('input', { type: 'file', accept: FILE_TYPES, hidden: true });
      input.onchange = async () => {
        if (!input.files.length) return;
        try { await uploadFile(P.id, bill.id, input.files[0]); toast('Bill file saved'); reload(); } catch (err) { toast(err.message, true); }
      };
      return h('label', { class: 'link-btn' }, label, input);
    };
    const fileRow = h('div', { class: 'bill-links' },
      bill.payments.length ? null : h('button', { type: 'button', class: 'link-btn', onclick: () => openBillForm(P, data, cur, reload, bill) }, 'Edit bill'),
      bill.file_url ? h('a', { href: bill.file_url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn' }, 'View bill') : null,
      picker(bill.file_url ? 'Replace' : 'Upload bill'),
      data.can_record ? h('button', { type: 'button', class: 'link-btn', onclick: () => openCreditNote(P, bill, data, cur, reload) }, 'Add credit note details') : null,
      bill.payments.length ? null : h('button', { type: 'button', class: 'link-btn link-danger', onclick: async () => {
        if (!await confirm(`Delete ${bill.type_label} ${bill.bill_no}? This removes the bill and can't be undone.`, { ok: 'Delete bill', danger: true })) return;
        try { await api(`/api/projects/${P.id}/bills/${bill.id}`, { method: 'DELETE' }); toast('Bill deleted'); reload(); } catch (err) { toast(err.message, true); }
      } }, 'Delete bill'),
      bill.file_url ? h('button', { type: 'button', class: 'link-btn', onclick: async () => {
        if (!await confirm('Remove the file from this bill? The bill itself stays.', { ok: 'Remove', danger: true })) return;
        try { await api(`/api/projects/${P.id}/bills/${bill.id}/file`, { method: 'DELETE' }); toast('Bill file removed'); reload(); } catch (err) { toast(err.message, true); }
      } }, 'Remove') : null);
    return h('li', { class: 'bill-card' },
      h('div', { class: 'bill-card-head' },
        h('span', { class: 'bill-card-title' }, `${bill.type_label} · ${bill.bill_no}`),
        h('span', { class: `chip chip-p-${tone}` }, statusLabel)),
      h('p', { class: 'bill-card-meta' }, poLine),
      h('p', { class: 'bill-card-meta' }, bill.particulars),
      timeline, details, fileRow,
      data.can_record && bill.status !== 'paid'
        ? h('button', { class: 'btn small', type: 'button', onclick: () => openReceive(P, bill, data, cur, reload) }, 'Payment received') : null);
  }

  /* The three totals (Billed / Received / Left to receive) sit in the project's own overview card at the top of the tab (kohal, 2026-12-20:
     "club these timelines"). With two or more bills each total is tappable and opens a per-bill split. `open` is which totals are expanded -
     kept by the caller so a reload after saving a bill doesn't fold them shut. */
  function totalsBlock(data, cur, open, redraw) {
    const many = data.bills.length > 1;
    const rows = [
      ['billed', 'Billed', data.totals.billed, (b) => b.total_amount],
      ['received', 'Received', data.totals.received, (b) => b.received],
      ['left', 'Left to receive', data.totals.remaining, (b) => b.remaining],
    ];
    return rows.map(([key, label, total, per]) => {
      if (!many) return h('div', { class: 'sum-row' }, h('span', { class: 'sum-label' }, label), h('span', { class: 'sum-amount' }, rupees(total, cur)));
      const isOpen = open.has(key);
      const btn = h('button', { class: 'sum-row sum-toggle', type: 'button', 'aria-expanded': String(isOpen), onclick: () => { if (open.has(key)) open.delete(key); else open.add(key); redraw(); } },
        h('span', { class: 'sum-label' }, label, h('span', { class: 'sum-chevron', 'aria-hidden': 'true' }, '›')),
        h('span', { class: 'sum-amount' }, rupees(total, cur)));
      const split = h('ul', { class: 'sum-split', hidden: !isOpen },
        data.bills.map((b) => h('li', {}, h('span', {}, `${b.type_label} · ${b.bill_no}`), h('span', { class: 'sum-amount' }, rupees(per(b), cur)))));
      return h('div', { class: 'sum-group' }, btn, split);
    });
  }

  function render(container, P, cur, overview) {
    const addBtn = h('button', { class: 'btn small primary', type: 'button' }, '+ Add bill');
    const list = h('ul', { class: 'bill-list' });
    const note = h('p', { class: 'hint' }, 'Loading bills…');
    const totals = h('div', { class: 'bills-sum', hidden: true });
    const open = new Set();
    let data = null;

    const drawTotals = () => {
      totals.hidden = !data.bills.length;
      clear(totals).append(...totalsBlock(data, cur, open, drawTotals));
    };

    async function load() {
      try {
        data = await api(`/api/projects/${P.id}/bills`);
      } catch (err) {
        note.textContent = err.message;
        return;
      }
      note.hidden = !!data.bills.length;
      note.textContent = 'No bills yet. Add an RA or final bill when you send one to the client.';
      drawTotals();
      clear(list).append(...data.bills.slice().reverse().map((b) => billCard(b, P, data, cur, load)));
    }
    addBtn.onclick = () => { if (data) openBillForm(P, data, cur, load); };

    overview.append(totals);
    container.append(
      h('div', { class: 'bills-head' }, h('h3', {}, 'Bills'), addBtn),
      note, list);
    load();
  }

  window.ProjectBills = { render };
})();
