/* Payroll (kohal, 2026-10-20: "we will need a payroll tab inside manage itself... based on their
   attendance, their wages will be calculated as running sum... have 2 subtabs inside payroll: overview and
   wages payments"): two subtabs, same shape as Work plan/Announcements -
   - Overview: every employee with a wage set, and what they've earned so far (app/payroll.py computes
     this fresh each time, never stored - see its own docstring for exactly how daily-wage/contractor and
     salaried employees differ).
   - Wages & payments: its own two sub-tabs, Daily wages and Salaried (kohal: "i dont have to pick anyone...
     it should show all daily wages user and according to attendance their due pay and last paid. same for
     salaried but on month level") - each a plain list, no picking required; tapping a person opens the
     add/edit/delete payment log itself, the same WorkerPayment log that used to live on the Attendance
     sheet's own person page (app/static/js/people.js), moved here (kohal, earlier: "remove the paymant
     thing inside the attendance and move it here"); still saved through the Worker's own PATCH
     /api/workforce/<id>, nothing changed server-side except where this UI lives. */
(() => {
  'use strict';

  const { $, h, clear, api, toast, plural, confirm, money, field, showFieldErrors, selectField, dateField, closeOnBack } = window.LD;
  const view = $('#view');
  const canWrite = view.dataset.canWrite === '1';
  const isAdmin = view.dataset.isAdmin === '1';          // only the admin gives or sees salary advances

  const EMPLOYMENT_LABEL = { regular: 'Salary', daily_wages: 'Daily wages', contractor: 'Contractor' };
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const FULL_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const parseDay = (iso) => { const [y, m, d] = iso.split('-'); return new Date(+y, m - 1, +d); };
  const shortDate = (d) => `${WEEKDAYS[d.getDay()]}, ${d.getDate()} ${MONTHS[d.getMonth()]}`;
  // What is being taken back from a due, as ["advance −500", "deduction −200"] - advance parts and the admin's own deductions (app/deductions.py).
  const takenBack = (r, cur) => [r.advance_deduction ? `advance \u2212${money(r.advance_deduction, cur)}` : null,
    r.other_deduction ? `deduction \u2212${money(r.other_deduction, cur)}` : null,
    r.other_allowance ? `allowance +${money(r.other_allowance, cur)}` : null].filter(Boolean);
  const toNumber = (v) => (v === '' || v === null || v === undefined || Number.isNaN(Number(v)) ? 0 : Number(v));

  // Recent pay periods for the "which period was this for" picker below, newest first - same 1-15/16-end
  // split as app/payroll.py's own _current_month_slots, going back `count` periods from whichever one
  // today is in.
  function recentPeriods(count = 6) {
    const pad = (n) => String(n).padStart(2, '0');
    const today = new Date();
    let y = today.getFullYear();
    let m = today.getMonth() + 1;   // 1-12
    let half = today.getDate() <= 15 ? 1 : 2;
    const out = [];
    for (let i = 0; i < count; i += 1) {
      const lastDay = new Date(y, m, 0).getDate();
      const [d1, d2] = half === 1 ? [1, 15] : [16, lastDay];
      out.push({ value: `${y}-${pad(m)}-${pad(d1)}`, label: `${d1}–${d2} ${MONTHS[m - 1]} ${y}` });
      if (half === 1) { half = 2; m -= 1; if (m === 0) { m = 12; y -= 1; } } else { half = 1; }
    }
    return out;
  }

  // The months a salary payment can be for (kohal, 2026-11-08 - the payment sheet's "Paid" column reads this), newest first.
  // A salary is usually paid after its month is over, so a new payment starts on last month.
  function recentMonths(count = 6) {
    const pad = (n) => String(n).padStart(2, '0');
    const today = new Date();
    const out = [];
    for (let i = 0; i < count; i += 1) {
      const d = new Date(today.getFullYear(), today.getMonth() - i, 1);
      out.push({ value: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-01`, label: `${FULL_MONTHS[d.getMonth()]} ${d.getFullYear()}` });
    }
    return out;
  }

  function tabs(active) {
    return h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Payroll section' },
      h('a', { class: 'filter-chip', href: '#overview', 'aria-current': active === 'overview' ? 'page' : null }, 'Overview'),
      h('a', { class: 'filter-chip', href: '#payments', 'aria-current': active === 'payments' ? 'page' : null }, 'Wages & payments'),
      h('a', { class: 'filter-chip', href: '#sheet', 'aria-current': active === 'sheet' ? 'page' : null }, 'Payment sheet'));
  }

  /* ---------- Overview: computed running sum, read-only ---------- */

  async function showOverview() {
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api('/api/payroll/overview'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;
    const rows = data.employees || [];
    const state = { q: '' };
    const count = h('span', { class: 'att-week-sum' });
    const listBox = h('div', {});
    const totalOutstanding = rows.reduce((sum, e) => sum + e.outstanding, 0);
    const search = h('input', {
      type: 'search', placeholder: 'Search by name', 'aria-label': 'Search by name',
      oninput: (e) => { state.q = e.target.value; render(); },
    });

    // One row per person, not one per slot - a daily-wage/contractor employee's two current slots (see
    // app/payroll.py's own docstring) fold into a single row here, outstanding summed across both, same
    // grouping showWagesList below already does. Tapping a daily-wage/contractor row now opens the list of
    // pay-period cycles behind them, current and previous, each with its own due (kohal, 2026-10-20: "it
    // should open consolidates 15 days cycles. current and previous. along with its total dues") rather
    // than jumping straight to one slot's days; a salaried row has no such cycle (pay isn't period-sliced
    // for them), so it still goes straight to this month's days-so-far, for attendance context only.
    const byId = new Map();
    for (const e of rows) {
      if (!byId.has(e.id)) byId.set(e.id, { ...e, outstanding: 0, advance_deduction: 0, other_deduction: 0, other_allowance: 0 });
      byId.get(e.id).outstanding += e.outstanding;
      byId.get(e.id).advance_deduction += e.advance_deduction || 0;
      byId.get(e.id).other_deduction += e.other_deduction || 0;
      byId.get(e.id).other_allowance += e.other_allowance || 0;
    }
    const people = [...byId.values()];

    function employeeRow(e) {
      const isDayRate = e.employment_type !== 'regular';
      const basis = isDayRate ? null : `${plural(e.months || 0, 'month', 'months')} since they started`;
      const href = isDayRate ? `#overview/person/${e.id}/cycles` : `#overview/person/${e.id}`;
      return h('li', {}, h('a', { class: 'p-row people-row', href },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, e.name),
          h('span', { class: 'row-sub' },
            [EMPLOYMENT_LABEL[e.employment_type], money(e.wage_amount, cur), basis,
              ...takenBack(e, cur)].filter(Boolean).join(' · '))),
        h('span', { class: 'row-value' }, money(e.outstanding, cur))));
    }

    function render() {
      const q = state.q.trim().toLowerCase();
      const filtered = people.filter((e) => !q || e.name.toLowerCase().includes(q));
      count.textContent = plural(filtered.length, 'person', 'people');
      clear(listBox).append(filtered.length
        ? h('ul', { class: 'card-group' }, filtered.map(employeeRow))
        : h('p', { class: 'empty-state' }, people.length ? 'Nobody matches this search.' : 'No employee has a wage set yet - add one from Employee management.'));
    }
    render();

    clear(view).append(h('div', { class: 'project-detail' },
      tabs('overview'),
      h('div', { class: 'list-head' }, h('h2', {}, 'Everyone with a wage'), count),
      search,
      rows.length ? h('p', { class: 'wk-legend' }, `Total outstanding: ${money(totalOutstanding, cur)}`) : null,
      listBox));
  }

  /* ---------- Wages & payments: pick an employee, manage their payment log ---------- */

  const paymentLabelFor = (index) => {
    const n = index + 1;
    const suffix = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th';
    return `${n}${suffix} payment`;
  };

  // The same "1-15 Oct 2026" label recentPeriods renders, from a period_start ISO date alone - so a
  // payment tagged with one shows it in the payments list, not just in the picker that set it. A salary payment is tagged
  // with the 1st of the month it is for, and reads "October 2026".
  function periodLabelFor(iso, salaried = false) {
    const d = parseDay(iso);
    if (salaried) return `${FULL_MONTHS[d.getMonth()]} ${d.getFullYear()}`;
    const d1 = d.getDate();
    const d2 = d1 === 1 ? 15 : new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate();
    return `${d1}–${d2} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
  }

  function paymentsSection(worker, id, currency, modes, onChange) {
    let steps = (worker.payments || []).map((p) => ({ ...p }));
    const stepsLabel = h('p', { class: 'steps-label' });
    const stepsList = h('div', { class: 'card-group step-list' });
    const paidNote = h('p', { class: 'wk-legend' });

    function toPayload(arr) {
      return arr.map((s, i) => ({
        label: (s.label || '').trim() || paymentLabelFor(i),
        amount: s.amount === '' || s.amount == null ? 0 : s.amount,
        mode: s.mode || '', paid_date: s.paid_date || null, comments: (s.comments || '').trim(),
        period_start: s.period_start || null,
      }));
    }

    async function persistSteps(next) {
      const saved = await api(`/api/workforce/${id}`, { method: 'PATCH', body: { payments: toPayload(next) } });
      steps = saved.worker.payments.map((p) => ({ ...p }));
      onChange(saved.worker);
      renderStepsList();
    }

    function renderStepsList() {
      const paid = steps.reduce((sum, s) => sum + (s.paid_date ? toNumber(s.amount) : 0), 0);
      stepsLabel.textContent = `Payments · ${steps.length}`;
      paidNote.textContent = steps.length ? `Paid so far: ${money(paid, currency)}` : '';
      clear(stepsList);
      steps.forEach((s, i) => {
        const isPaid = !!s.paid_date;
        const circle = isPaid
          ? h('span', { class: 'step-circle paid', 'aria-hidden': 'true' }, '✓')
          : h('span', { class: 'step-circle', 'aria-hidden': 'true' }, String(i + 1));
        const title = (s.label || '').trim() || paymentLabelFor(i);
        const periodLabel = s.period_start ? periodLabelFor(s.period_start, worker.employment_type === 'regular') : null;
        const subParts = (isPaid ? [`Paid ${shortDate(parseDay(s.paid_date))}`, s.mode || null] : ['Not paid yet']).concat(periodLabel ? [periodLabel] : []).filter(Boolean);
        let sub = subParts.join(' · ');
        if (s.comments) sub += ' · note';
        const rowProps = canWrite ? { onclick: () => openStepSheet(i) } : {};
        stepsList.append(h('button', {
          type: 'button', class: 'step-row', disabled: !canWrite,
          'aria-label': `${title}, ${money(toNumber(s.amount), currency)}, ${isPaid ? 'paid' : 'not paid'}`,
          ...rowProps,
        },
          circle,
          h('span', { class: 'step-main' }, h('span', { class: 'step-title' }, title), h('span', { class: 'step-sub' }, sub)),
          h('span', { class: 'step-amount' }, money(toNumber(s.amount), currency))));
      });
      if (canWrite) {
        stepsList.append(h('button', { type: 'button', class: 'step-row step-add', onclick: () => openStepSheet(steps.length) },
          h('span', { class: 'step-circle dashed', 'aria-hidden': 'true' }, '+'),
          h('span', { class: 'step-main' }, h('span', { class: 'step-title' }, '+ Add payment'))));
      }
    }

    function openStepSheet(index) {
      const isNew = index === steps.length;
      const salaried = worker.employment_type === 'regular';
      const periodChoices = salaried ? recentMonths() : recentPeriods();
      // A new salary payment is for the first month with no payment yet, counting on from the earliest one paid for (kohal, 2026-12-12:
      // "admin paid oct salary, its showing unpaid and for nov its showing paid" - the form always started on last month, so October
      // paid in December was saved as November). With nothing paid for yet it starts on last month, as before.
      const paidMonths = new Set(steps.filter((s) => s.paid_date && s.period_start).map((s) => String(s.period_start).slice(0, 7)));
      let nextMonth = null;
      if (paidMonths.size) {
        let [y, m] = [...paidMonths].sort()[0].split('-').map(Number);
        while (paidMonths.has(`${y}-${String(m).padStart(2, '0')}`)) { m += 1; if (m > 12) { m = 1; y += 1; } }
        nextMonth = `${y}-${String(m).padStart(2, '0')}-01`;
      }
      const startMonth = (nextMonth && periodChoices.find((c) => c.value === nextMonth)) || periodChoices[1];
      const current = isNew
        ? { label: '', amount: '', mode: '', paid_date: null, comments: '', period_start: (salaried ? startMonth : periodChoices[0]).value }
        : steps[index];
      const trigger = document.activeElement;
      const overlay = h('div', { class: 'overlay' });
      const scroll = h('div', { class: 'drawer-scroll' });
      const foot = h('div', { class: 'drawer-foot' });
      const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });

      const finish = closeOnBack(() => {
        overlay.remove();
        drawer.remove();
        document.body.classList.remove('locked');
        if (trigger && trigger.isConnected) trigger.focus();
      });
      overlay.onclick = () => finish();
      const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
      closeX.onclick = () => finish();

      const labelInput = h('input', { type: 'text', maxlength: 120, value: current.label || '' });
      const amountInput = h('input', { type: 'number', id: 'f-amount', min: '0', step: 'any', inputmode: 'decimal', value: current.amount ?? '' });
      const chips = h('div', { class: 'step-chips' });
      if (worker.wage_amount != null) {
        chips.append(h('button', {
          type: 'button', class: 'btn small',
          onclick: () => { amountInput.value = worker.wage_amount; amountInput.dispatchEvent(new Event('input', { bubbles: true })); },
        }, `Wage/salary amount · ${money(worker.wage_amount, currency)}`));
      }

      // Which pay period this covers - only meaningful for a daily-wage/contractor employee (kohal,
      // 2026-10-20: "Daily wages should have two slots in month... And regular employees monthly salary"),
      // so a salaried employee's sheet skips it entirely; this is the only thing that lets Overview's
      // per-slot "paid" figure mean anything (app/payroll.py matches a payment back to its slot by this).
      // A salary payment says which month it is for instead (kohal, 2026-11-08), for the payment sheet's "Paid" column.
      const periodSel = selectField(
        [{ value: '', label: salaried ? 'No specific month' : 'No specific period' }, ...periodChoices], current.period_start || '',
        { title: salaried ? 'Salary for' : 'Pay period', placeholder: salaried ? 'Salary for' : 'Pay period' });
      const periodField = field('period_start', salaried ? 'Salary for' : 'Pay period', periodSel);

      const modeSel = selectField(
        [{ value: '', label: 'Account' }, ...[...modes, ...(current.mode && !modes.includes(current.mode) ? [current.mode] : [])].map((m) => ({ value: m, label: m }))],
        current.mode || '', { title: 'Account', placeholder: 'Account' });
      const paidDateInput = dateField(current.paid_date || '', { placeholder: 'Date of payment' });
      const modeField = window.LD.withBalance(field('mode', 'Account', modeSel), modeSel);
      const dateFieldEl = field('paid_date', 'Date of payment', paidDateInput);
      const paidToggleInput = h('input', { type: 'checkbox', checked: !!current.paid_date });
      const paidToggle = h('label', { class: 'switch' },
        paidToggleInput, h('span', { class: 'switch-track', 'aria-hidden': 'true' }), h('span', { class: 'switch-thumb', 'aria-hidden': 'true' }));
      function todayIso() {
        const d = new Date();
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
      }
      function refreshPaidFields() {
        const on = paidToggleInput.checked;
        modeField.hidden = !on;
        dateFieldEl.hidden = !on;
        if (on && !paidDateInput.value) paidDateInput.value = todayIso();
        if (!on) { modeSel.value = ''; paidDateInput.value = ''; }
      }
      paidToggleInput.addEventListener('change', refreshPaidFields);
      refreshPaidFields();

      const noteTextarea = h('textarea', { rows: 2 });
      noteTextarea.value = current.comments || '';
      const noteField = field('comments', 'Note', noteTextarea);
      const noteToggleBtn = h('button', { type: 'button', class: 'link-btn' }, '+ Add a note');
      const hasNote = !!(current.comments || '').trim();
      noteField.hidden = !hasNote;
      noteToggleBtn.hidden = hasNote;
      noteToggleBtn.onclick = () => { noteField.hidden = false; noteToggleBtn.hidden = true; noteTextarea.focus(); };

      const saveBtn = h('button', { class: 'btn primary', type: 'button' }, 'Save payment');
      saveBtn.onclick = async () => {
        errorBox.hidden = true;
        showFieldErrors(scroll, {});
        saveBtn.disabled = true;
        const draft = {
          label: labelInput.value, amount: amountInput.value, mode: modeSel.value,
          paid_date: paidDateInput.value || null, comments: noteTextarea.value,
          period_start: periodSel.value || null,
        };
        const next = steps.slice();
        if (isNew) next.push(draft); else next[index] = draft;
        try {
          await persistSteps(next);
          toast('Payment saved');
          finish();
        } catch (err) {
          errorBox.textContent = (err.fields && err.fields.payments) || err.message;
          errorBox.hidden = false;
          saveBtn.disabled = false;
        }
      };

      let deleteBtn = null;
      if (!isNew) {
        deleteBtn = h('button', { type: 'button', class: 'link-btn step-sheet-delete' }, 'Delete');
        deleteBtn.onclick = async () => {
          const sure = await confirm(`Remove ${(current.label || '').trim() || paymentLabelFor(index)}?`, { ok: 'Delete', danger: true, title: 'Delete payment' });
          if (!sure) return;
          deleteBtn.disabled = true;
          const next = steps.slice();
          next.splice(index, 1);
          try {
            await persistSteps(next);
            toast('Payment removed');
            finish();
          } catch (err) {
            errorBox.textContent = (err.fields && err.fields.payments) || err.message;
            errorBox.hidden = false;
            deleteBtn.disabled = false;
          }
        };
      }

      const total = isNew ? steps.length + 1 : steps.length;
      const title = (current.label || '').trim() || paymentLabelFor(index);
      scroll.append(...[
        errorBox,
        field('label', 'Label', labelInput),
        h('div', { class: 'field' },
          h('label', { for: 'f-amount' }, 'Amount'),
          h('div', { class: 'amount-input-wrap' }, h('span', { class: 'amount-prefix', 'aria-hidden': 'true' }, currency), amountInput),
          chips,
          h('p', { class: 'err', id: 'err-amount', role: 'alert' })),
        periodField,
        h('div', { class: 'toggle-row' }, h('span', {}, 'Payment made'), paidToggle),
        modeField, dateFieldEl,
        noteToggleBtn, noteField,
      ].filter(Boolean));
      foot.append(saveBtn);

      const drawer = h('div', { class: 'drawer' },
        h('div', { class: 'drawer-head' },
          h('div', { class: 'sheet-handle', 'aria-hidden': 'true' }),
          h('div', { class: 'drawer-head-row' },
            h('div', { class: 'drawer-titles' },
              h('p', { class: 'step-sheet-eyebrow' }, `Payment ${index + 1} of ${total}`),
              h('h2', {}, title)),
            deleteBtn, closeX)),
        scroll);
      drawer.append(foot);
      document.body.classList.add('locked');
      document.body.append(overlay, drawer);
      (isNew ? amountInput : labelInput).focus();
    }

    renderStepsList();
    return h('section', { class: 'p-section' }, stepsLabel, paidNote, stepsList);
  }

  function paymentsTabs(active) {
    return h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Wages & payments section' },
      h('a', { class: 'filter-chip', href: '#payments/daily', 'aria-current': active === 'daily' ? 'page' : null }, 'Daily wages'),
      h('a', { class: 'filter-chip', href: '#payments/salary', 'aria-current': active === 'salary' ? 'page' : null }, 'Salaried'));
  }

  const lastPaidText = (lastPaid, cur, salaried = false) => (lastPaid
    ? `Last paid ${money(lastPaid.amount, cur)}${lastPaid.period_start ? ` for ${periodLabelFor(lastPaid.period_start, salaried)}` : ''} · ${shortDate(parseDay(lastPaid.paid_date))}`
    : 'No payments recorded yet.');

  /* ---------- Daily wages / Salaried: everyone of that kind, due pay and last paid, no picking needed
     (kohal, 2026-10-20: "i dont have to pick anyone... it should show all daily wages user and according to
     attendance their due pay and last paid. same for salaried but on month level") ---------- */

  async function showWagesList(category) {
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api('/api/payroll/overview'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;
    const wantRegular = category === 'salary';
    // A daily-wage/contractor employee has two rows (one per slot) in the raw data - folded into one line
    // here, due pay summed across both, since "their due pay" is one figure to the person asking for it.
    const byId = new Map();
    for (const e of data.employees || []) {
      if ((e.employment_type === 'regular') !== wantRegular) continue;
      if (!byId.has(e.id)) byId.set(e.id, { ...e, outstanding: 0, advance_deduction: 0, other_deduction: 0, other_allowance: 0 });
      byId.get(e.id).outstanding += e.outstanding;
      byId.get(e.id).advance_deduction += e.advance_deduction || 0;
      byId.get(e.id).other_deduction += e.other_deduction || 0;
      byId.get(e.id).other_allowance += e.other_allowance || 0;
    }
    const people = [...byId.values()];
    const state = { q: '' };
    const listBox = h('div', {});
    const search = h('input', {
      type: 'search', placeholder: 'Search by name', 'aria-label': 'Search by name',
      oninput: (e) => { state.q = e.target.value; render(); },
    });

    function personRow(p) {
      return h('li', {}, h('a', { class: 'att-day people-row', href: `#payments/person/${p.id}` },
        h('div', { class: 'att-day-top' },
          h('span', { class: 'att-day-date' }, p.name),
          h('span', { class: 'att-day-hours' }, `Due ${money(p.outstanding, cur)}`)),
        h('span', { class: 'att-day-sub' }, lastPaidText(p.last_paid, cur, p.employment_type === 'regular')),
        takenBack(p, cur).length ? h('span', { class: 'att-day-sub' }, `Due is after ${takenBack(p, cur).join(' \u00b7 ')}`) : null));
    }

    function render() {
      const q = state.q.trim().toLowerCase();
      const filtered = people.filter((p) => !q || p.name.toLowerCase().includes(q));
      clear(listBox).append(filtered.length
        ? h('ul', { class: 'att-week-card' }, filtered.map(personRow))
        : h('p', { class: 'empty-state' }, people.length ? 'Nobody matches this search.' : 'Nobody here yet - add a wage from Employee management.'));
    }
    render();

    clear(view).append(h('div', { class: 'project-detail' },
      tabs('payments'),
      paymentsTabs(wantRegular ? 'salary' : 'daily'),
      search,
      listBox));
  }

  /* ---------- advance salary (admin only; kohal, 2026-11-06) ----------
     Give an employee money ahead of pay and pick how many months to take it back over - app/advances.py. A daily-wage / contractor
     advance is taken back per 2-week pay period instead (kohal, 2026-11-09: "need 2 week advance deduction and not one month"). */

  const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const monthName = (key) => { const [y, m] = key.split('-').map(Number); return `${MONTH_NAMES[m - 1]} ${y}`; };
  const addMonthsKey = (key, n) => { const [y, m] = key.split('-').map(Number); const i = y * 12 + (m - 1) + n; return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`; };
  // A pay period (1st-15th or 16th-end) is its first day as YYYY-MM-DD - stepped the way app/advances.py steps it.
  const pad2 = (n) => String(n).padStart(2, '0');
  const slotNext = (iso) => {
    const [y, m, d] = iso.split('-').map(Number);
    if (d === 1) return `${y}-${pad2(m)}-16`;
    const i = y * 12 + m;
    return `${Math.floor(i / 12)}-${pad2((i % 12) + 1)}-01`;
  };
  const slotAdd = (iso, n) => { let s = iso; for (let i = 0; i < n; i += 1) s = slotNext(s); return s; };
  const slotLabel = (iso) => {
    const [y, m, d] = iso.split('-').map(Number);
    const last = d === 1 ? 15 : new Date(y, m, 0).getDate();
    return `${d}\u2013${last} ${MONTHS[m - 1]} ${y}`;
  };

  function openAdvanceSheet(worker, info, onDone) {
    const cur = info.currency;
    const fortnight = info.unit === 'fortnight';
    const unitWord = fortnight ? 'pay period' : 'month';
    const amount = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'e.g. 20000' });
    const parts = fortnight
      ? selectField(Array.from({ length: info.max_periods }, (_, i) => ({ value: i + 1, label: `${plural(i + 1, 'pay period', 'pay periods')} (${plural((i + 1) * 2, 'week', 'weeks')})` })), 4, { title: 'Deduct over', placeholder: 'How many pay periods' })
      : selectField(Array.from({ length: info.max_months }, (_, i) => ({ value: i + 1, label: i === 0 ? '1 month' : `${i + 1} months` })), 3, { title: 'Deduct over', placeholder: 'How many months' });
    const first = fortnight
      ? selectField(info.periods, info.next_period, { title: 'First deduction from', placeholder: 'Pick a pay period' })
      : selectField(Array.from({ length: 12 }, (_, i) => { const k = addMonthsKey(info.current_month, i); return { value: k, label: monthName(k) }; }), info.next_month, { title: 'First deduction from', placeholder: 'Pick a month' });
    const account = selectField(info.accounts.map((a) => ({ value: a, label: a })), '', { title: 'Paid from', placeholder: 'Choose the account' });
    const note = h('input', { type: 'text', maxlength: 300, autocomplete: 'off', placeholder: 'Optional' });
    const preview = h('p', { class: 'hint adv-preview' });
    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Give advance');

    // "20,000 over 4 months = 5,000 a month, January 2027 to April 2027" - shown as the amount and parts are picked.
    const drawPreview = () => {
      const total = toNumber(amount.value);
      const n = Number(parts.value) || 0;
      if (!(total > 0) || !n) { preview.textContent = ''; return; }
      const base = Math.round((total / n) * 100) / 100;
      const last = Math.round((total - base * (n - 1)) * 100) / 100;
      let span;
      if (fortnight) span = n === 1 ? slotLabel(first.value) : `${slotLabel(first.value)} to ${slotLabel(slotAdd(first.value, n - 1))}`;
      else span = n === 1 ? monthName(first.value) : `${monthName(first.value)} to ${monthName(addMonthsKey(first.value, n - 1))}`;
      preview.textContent = `${money(base, cur)} a ${unitWord} for ${plural(n, unitWord, `${unitWord}s`)} (${span})${last !== base ? `, the last one ${money(last, cur)}` : ''}.`;
    };
    amount.addEventListener('input', drawPreview);
    parts.addEventListener('change', drawPreview);
    first.addEventListener('change', drawPreview);
    drawPreview();

    const form = h('form', { novalidate: true },
      h('p', { class: 'hint' }, `${worker.name} \u00b7 ${EMPLOYMENT_LABEL[worker.employment_type]}${worker.wage_amount != null ? ` ${money(worker.wage_amount, cur)}` : ''}`),
      field('amount', 'Advance amount', amount),
      field(fortnight ? 'periods' : 'months', fortnight ? 'Take it back over' : 'Take it back over', parts),
      field(fortnight ? 'first_period' : 'first_month', 'First deduction from', first),
      preview,
      window.LD.withBalance(field('payment_account', 'Paid from', account), account),
      field('note', 'Note', note),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    const finish = closeOnBack(() => overlay.remove());
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay', onclick: (e) => { if (e.target === overlay) finish(); } });
    cancelBtn.onclick = () => finish();
    form.onsubmit = async (e) => {
      e.preventDefault();
      saveBtn.disabled = true;
      errEl.textContent = '';
      showFieldErrors(form, {});
      const body = fortnight
        ? { worker_id: worker.id, amount: amount.value, periods: Number(parts.value), first_period: first.value, payment_account: account.value, note: note.value }
        : { worker_id: worker.id, amount: amount.value, months: Number(parts.value), first_month: first.value, payment_account: account.value, note: note.value };
      try {
        await api('/api/payroll/advances', { method: 'POST', body });
        finish();
        toast('Advance given');
        onDone();
      } catch (err) {
        if (err.fields) showFieldErrors(form, err.fields); else errEl.textContent = err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Give advance salary' },
      h('h2', {}, 'Give advance salary'), form));
    document.body.append(overlay);
  }

  function advanceRow(a, cur) {
    const fortnight = a.unit === 'fortnight';
    const unitWord = fortnight ? 'pay period' : 'month';
    return h('li', { class: 'att-day' },
      h('div', { class: 'att-day-top' },
        h('span', { class: 'att-day-date' }, `${money(a.amount, cur)} over ${plural(a.months, unitWord, `${unitWord}s`)}`),
        h('span', { class: 'att-day-hours' }, a.remaining > 0 ? `${money(a.remaining, cur)} left` : 'Cleared')),
      h('span', { class: 'att-day-sub' },
        h('span', { class: 'att-day-sub-line' }, `${money(a.part, cur)} a ${unitWord} from ${a.first_label} \u00b7 ${money(a.deducted, cur)} taken back so far`),
        h('span', { class: 'att-day-sub-line' }, [`Given ${shortDate(parseDay(a.given_date))} from ${a.payment_account}`, a.note].filter(Boolean).join(' \u00b7 '))));
  }

  async function advanceSection(box, worker, id, onChange) {
    async function draw() {
      let info;
      try { info = await api(`/api/payroll/advances?worker_id=${id}`); } catch (err) { clear(box).append(h('p', { class: 'hint' }, err.message)); return; }
      const giveBtn = h('button', { class: 'btn small', type: 'button' }, '+ Give advance');
      giveBtn.onclick = () => openAdvanceSheet(worker, info, async () => { await draw(); onChange?.(); });
      clear(box).append(h('section', { class: 'att-week' },
        h('div', { class: 'att-week-head' }, h('h3', {}, 'Advance salary'), giveBtn),
        info.advances.length
          ? h('ul', { class: 'att-week-card' }, info.advances.map((a) => advanceRow(a, info.currency)))
          : h('p', { class: 'hint' }, `No advance given. An advance is taken back from their pay, a part each ${info.unit === 'fortnight' ? '2-week pay period' : 'month'}.`)));
    }
    await draw();
  }

  /* ---------- deductions and allowances (admin only; kohal, 2026-11-09: "give deduction subtab below give advance"; 2026-11-11: "add
     allowance as well ... a note ... to specify which allowance it is") - an amount and a note put against one month (salaried) or one
     2-week pay period (daily wages); Payroll takes a deduction off what they are due and adds an allowance to it - app/deductions.py,
     app/allowances.py. The two share one sheet, one list and one section, told apart by this table. ---------- */

  const ADJUSTMENTS = {
    deduction: {
      endpoint: '/api/payroll/deductions', list: 'deductions', noteKey: 'reason', heading: 'Deductions', give: 'Give deduction',
      amountLabel: 'Deduction amount', noteLabel: 'Note', notePlaceholder: 'e.g. Damaged equipment', done: 'Deduction given', applied: 'Taken off', appliedTo: 'Taken off',
      whenSalaried: 'Take it off month', whenDaily: 'Take it off pay period', removeTitle: 'Remove deduction', removeToast: 'Deduction removed',
      removeNote: 'It will stop coming off their pay.',
      empty: (unit) => `No deduction. A deduction comes off their pay for one ${unit}, together with any advance being taken back.`,
    },
    allowance: {
      endpoint: '/api/payroll/allowances', list: 'allowances', noteKey: 'note', heading: 'Allowances', give: 'Give allowance',
      amountLabel: 'Allowance amount', noteLabel: 'Which allowance', notePlaceholder: 'e.g. Travel allowance', done: 'Allowance given', applied: 'Added', appliedTo: 'Added to',
      whenSalaried: 'Add it to month', whenDaily: 'Add it to pay period', removeTitle: 'Remove allowance', removeToast: 'Allowance removed',
      removeNote: 'It will stop being added to their pay.',
      empty: (unit) => `No allowance. An allowance is added to their pay for one ${unit} - the note says which allowance it is.`,
    },
  };

  function openAdjustmentSheet(cfg, worker, info, onDone) {
    const cur = info.currency;
    const fortnight = info.unit === 'fortnight';
    const when = fortnight ? cfg.whenDaily : cfg.whenSalaried;
    const amount = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'e.g. 500' });
    const period = selectField(info.periods, info.current_period, { title: when, placeholder: fortnight ? 'Pick a pay period' : 'Pick a month' });
    const note = h('input', { type: 'text', maxlength: 300, autocomplete: 'off', placeholder: cfg.notePlaceholder });
    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, cfg.give);
    const form = h('form', { novalidate: true },
      h('p', { class: 'hint' }, `${worker.name} \u00b7 ${EMPLOYMENT_LABEL[worker.employment_type]}${worker.wage_amount != null ? ` ${money(worker.wage_amount, cur)}` : ''}`),
      field('amount', cfg.amountLabel, amount),
      field('period', when, period),
      field(cfg.noteKey, cfg.noteLabel, note),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    const finish = closeOnBack(() => overlay.remove());
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay', onclick: (e) => { if (e.target === overlay) finish(); } });
    cancelBtn.onclick = () => finish();
    form.onsubmit = async (e) => {
      e.preventDefault();
      saveBtn.disabled = true;
      errEl.textContent = '';
      showFieldErrors(form, {});
      try {
        await api(cfg.endpoint, { method: 'POST', body: { worker_id: worker.id, amount: amount.value, period: period.value, [cfg.noteKey]: note.value } });
        finish();
        toast(cfg.done);
        onDone();
      } catch (err) {
        if (err.fields) showFieldErrors(form, err.fields); else errEl.textContent = err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': cfg.give },
      h('h2', {}, cfg.give), form));
    document.body.append(overlay);
  }

  function adjustmentRow(cfg, d, cur, onRemove) {
    const removeBtn = h('button', { type: 'button', class: 'link-btn' }, 'Remove');
    removeBtn.onclick = async () => {
      const sure = await confirm(`Remove the ${money(d.amount, cur)} ${cfg.removeTitle.toLowerCase().replace('remove ', '')} for ${d.period_label}? ${cfg.removeNote}`, { ok: 'Remove', danger: true, title: cfg.removeTitle });
      if (sure) onRemove(d);
    };
    return h('li', { class: 'att-day' },
      h('div', { class: 'att-day-top' },
        h('span', { class: 'att-day-date' }, `${money(d.amount, cur)} \u00b7 ${d.period_label}`),
        h('span', { class: 'att-day-hours' }, d.applied ? cfg.applied : 'Upcoming')),
      h('span', { class: 'att-day-sub' },
        h('span', { class: 'att-day-sub-line' }, d[cfg.noteKey]),
        // A daily-wage one belongs to one 2-week pay period, which may be last month's - say so, since "Currently due" only covers this
        // month's (kohal, 2026-11-13).
        /^\d{4}-\d{2}-\d{2}$/.test(d.period) ? h('span', { class: 'att-day-sub-line' }, `${cfg.appliedTo} ${d.period_label} pay`) : null,
        h('span', { class: 'att-day-sub-line' }, [d.created_by_name ? `By ${d.created_by_name}` : null, removeBtn].filter(Boolean))));
  }

  async function adjustmentSection(cfg, box, worker, id, onChange) {
    async function draw() {
      let info;
      try { info = await api(`${cfg.endpoint}?worker_id=${id}`); } catch (err) { clear(box).append(h('p', { class: 'hint' }, err.message)); return; }
      const giveBtn = h('button', { class: 'btn small', type: 'button' }, `+ ${cfg.give}`);
      giveBtn.onclick = () => openAdjustmentSheet(cfg, worker, info, async () => { await draw(); onChange?.(); });
      const remove = async (d) => {
        try { await api(`${cfg.endpoint}/${d.id}`, { method: 'DELETE' }); } catch (err) { toast(err.message); return; }
        toast(cfg.removeToast);
        await draw();
        onChange?.();
      };
      clear(box).append(h('section', { class: 'att-week' },
        h('div', { class: 'att-week-head' }, h('h3', {}, cfg.heading), giveBtn),
        info[cfg.list].length
          ? h('ul', { class: 'att-week-card' }, info[cfg.list].map((d) => adjustmentRow(cfg, d, info.currency, remove)))
          : h('p', { class: 'hint' }, cfg.empty(info.unit === 'fortnight' ? '2-week pay period' : 'month'))));
    }
    await draw();
  }

  /* ---------- one person: add/edit/delete their payment log ---------- */

  async function showPersonPayments(id) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data, overview;
    try {
      [data, overview] = await Promise.all([api(`/api/workforce/${id}`), api('/api/payroll/overview')]);
    } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;
    const isRegular = data.worker.employment_type === 'regular';
    LD.setAppbarBack?.(isRegular ? 'Salaried' : 'Daily wages', isRegular ? '#payments/salary' : '#payments/daily');

    const sub = [EMPLOYMENT_LABEL[data.worker.employment_type],
      data.worker.wage_amount != null ? money(data.worker.wage_amount, cur) : null].filter(Boolean).join(' · ');
    const myRows = (overview.employees || []).filter((e) => e.id === id);
    const headBox = h('div', {});
    const advanceBox = h('div', {});
    const deductionBox = h('div', {});
    const allowanceBox = h('div', {});
    const sectionBox = h('div', {});
    // The name, what is due now and when they were last paid - drawn again after an advance or deduction changes the due.
    function drawHead(rows) {
      const off = takenBack({ advance_deduction: rows.reduce((sum, r) => sum + (r.advance_deduction || 0), 0),
        other_deduction: rows.reduce((sum, r) => sum + (r.other_deduction || 0), 0),
        other_allowance: rows.reduce((sum, r) => sum + (r.other_allowance || 0), 0) }, cur);
      clear(headBox).append(...[
        h('div', { class: 'att-head' }, h('h3', {}, data.worker.name), h('span', { class: 'att-head-date' }, sub)),
        rows.length ? h('p', { class: 'wk-legend' }, `Currently due: ${money(rows.reduce((sum, r) => sum + r.outstanding, 0), cur)}${off.length ? ` (after ${off.join(' \u00b7 ')})` : ''}`) : null,
        h('p', { class: 'hint' }, lastPaidText(rows.length ? rows[0].last_paid : null, cur, data.worker.employment_type === 'regular')),
      ].filter(Boolean));
    }
    async function refreshHead() {
      try { drawHead(((await api('/api/payroll/overview')).employees || []).filter((e) => e.id === id)); } catch (err) { /* the old figure stays */ }
    }
    async function reload() {
      const fresh = await api(`/api/workforce/${id}`);
      clear(sectionBox).append(paymentsSection(fresh.worker, id, cur, fresh.payment_modes, reload));
    }
    drawHead(myRows);
    clear(sectionBox).append(paymentsSection(data.worker, id, cur, data.payment_modes, reload));

    if (isAdmin && myRows.length) {
      advanceSection(advanceBox, data.worker, id, refreshHead);
      adjustmentSection(ADJUSTMENTS.deduction, deductionBox, data.worker, id, refreshHead);
      adjustmentSection(ADJUSTMENTS.allowance, allowanceBox, data.worker, id, refreshHead);
    }
    clear(view).append(h('div', { class: 'project-detail' }, tabs('payments'), headBox, advanceBox, deductionBox, allowanceBox, sectionBox));
  }

  /* ---------- one daily-wage/contractor person's pay-period cycles, current and previous ---------- */

  async function showPersonPeriods(id) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    try { data = await api(`/api/payroll/periods?worker_id=${id}`); }
    catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    LD.setAppbarBack?.('Overview', '#overview');
    const cur = data.currency;

    function periodRow(p, isCurrent) {
      return h('li', {}, h('a', { class: 'p-row people-row', href: `#overview/person/${id}/${p.period_start}/${p.period_end}` },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, p.period_label, isCurrent ? h('span', { class: 'chip chip-today' }, 'Current') : null),
          h('span', { class: 'row-sub' }, [`${plural(p.days || 0, 'day', 'days')} paid`,
            ...takenBack(p, cur)].filter(Boolean).join(' · '))),
        h('span', { class: 'row-value' }, money(p.outstanding, cur))));
    }

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'att-head' }, h('h2', {}, data.worker.name), h('span', { class: 'att-head-date' }, EMPLOYMENT_LABEL[data.worker.employment_type])),
      h('p', { class: 'wk-legend' }, `Total due: ${money(data.total_outstanding, cur)}`),
      data.periods.length
        ? h('ul', { class: 'card-group' }, data.periods.map((p, i) => periodRow(p, i === 0)))
        : h('p', { class: 'empty-state' }, 'No pay cycles yet.')));
  }

  /* ---------- one Overview row's own days: hours logged and the pay each one carries ---------- */

  function dayRow(d, cur, isDayRate) {
    let subLabel;
    if (d.not_yet) subLabel = 'No data yet';
    else if (d.present) subLabel = d.hours != null ? `${d.hours} h logged` : 'Present (no in/out time)';
    else if (d.holiday) subLabel = 'Paid holiday';
    else if (d.sunday_off) subLabel = 'Sunday · day off';
    else subLabel = 'Absent';
    const payText = isDayRate ? money(d.pay, cur) : '';
    return h('li', { class: 'att-day' },
      h('div', { class: 'att-day-top' },
        h('span', { class: 'att-day-date' }, shortDate(parseDay(d.date))),
        h('span', { class: 'att-day-hours' }, payText)),
      h('span', { class: 'att-day-sub' }, subLabel));
  }

  async function showPersonDays(id, startIso, endIso) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let overview;
    try { overview = await api('/api/payroll/overview'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const myRows = (overview.employees || []).filter((e) => e.id === id);
    if (!myRows.length) { clear(view).append(h('p', { class: 'empty-state' }, 'Not found.')); return; }
    // Reached with an explicit period means from that person's own cycles list - back goes there, not all
    // the way out to Overview; a salaried row (never a period of its own) always came straight from Overview.
    if (startIso && endIso) LD.setAppbarBack?.('Cycles', `#overview/person/${id}/cycles`);
    else LD.setAppbarBack?.('Overview', '#overview');

    const isDayRate = myRows[0].employment_type !== 'regular';
    let start = startIso;
    let end = endIso;
    let row;
    if (start && end) {
      row = myRows.find((r) => r.period_start === start) || myRows[0];
    } else {
      // A salaried row has no period of its own - this month's days so far, for attendance context only
      // (kohal's own pick was flat, unconditional salary, never pro-rated by attendance).
      row = myRows[0];
      const today = new Date();
      const pad = (n) => String(n).padStart(2, '0');
      start = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-01`;
      end = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
    }

    let data;
    try { data = await api(`/api/payroll/days?worker_id=${id}&start=${start}&end=${end}`); }
    catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'att-head' },
        h('h2', {}, data.worker.name),
        h('span', { class: 'att-head-date' }, row.period_label || 'This month')),
      h('p', { class: 'wk-legend' }, `Total: ${money(row.earned, cur)}${takenBack(row, cur).map((t) => ` · ${t}`).join('')}`),
      isDayRate ? null : h('p', { class: 'hint' }, "Flat monthly salary, not paid per day - hours below are for attendance reference only."),
      h('ul', { class: 'att-week-card' }, data.days.map((d) => dayRow(d, cur, isDayRate)))));
  }

  /* ---------- Release salary (kohal, 2026-11-10: "in payroll sheet, have a Release salary button. once clicked, it should show the same
     payroll sheet to the employee the salary was released") - the admin releases one employee's row, or every row, and the employee gets
     it as a vertical slip. The figures are kept as they were when released; see app/slips.py. ---------- */

  const slipQuery = (kind, data) => (kind === 'salaried' ? { kind, period: data.month } : { kind, period: data.period });

  async function releaseSlips(kind, data, who, redraw) {
    const names = who ? who.name : `${data.rows.length} employees`;
    const noLogin = who ? (who.has_login ? [] : [who.name]) : data.rows.filter((r) => !r.has_login).map((r) => r.name);
    const text = `Release the ${data.label} salary slip${who ? '' : 's'} of ${names}? ${who ? 'They' : 'Each one'} will see ${who ? 'it' : 'their own'} in the app and can download it.`
      + (noLogin.length ? ` ${noLogin.join(', ')} ${noLogin.length === 1 ? 'has' : 'have'} no login in the app yet, so can't open ${noLogin.length === 1 ? 'it' : 'theirs'} - you can still download the PDF for them.` : '')
      + (data.in_progress ? ' This period is still going, so these figures can still change - release again later to update the slip.' : '');
    if (!await confirm(text, { ok: 'Release', title: 'Release salary' })) return;
    try {
      await api('/api/payroll/slips', { method: 'POST', body: { ...slipQuery(kind, data), ...(who ? { worker_id: who.id } : {}) } });
      toast(who ? 'Salary released' : 'Salaries released');
      redraw();
    } catch (err) { toast(err.message, true); }
  }

  // The sheet's last column, admin only: Release salary / Released (+ changed since, release again, withdraw) and the slip as a PDF.
  function slipCell(kind, data, r, redraw) {
    const pdf = h('a', { class: 'link-btn', download: '', href: `/api/payroll/slips/pdf?${new URLSearchParams({ ...slipQuery(kind, data), worker_id: r.id })}` }, 'PDF');
    const release = () => releaseSlips(kind, data, r, redraw);
    const withdraw = async () => {
      if (!await confirm(`Withdraw ${r.name}'s ${data.label} salary slip? They will no longer see it.`, { ok: 'Withdraw', danger: true, title: 'Withdraw slip' })) return;
      try { await api(`/api/payroll/slips/${r.slip.id}`, { method: 'DELETE' }); toast('Slip withdrawn'); redraw(); } catch (err) { toast(err.message, true); }
    };
    if (!r.slip) return h('div', { class: 'ps-slip-cell' }, h('button', { class: 'btn small', type: 'button', onclick: release }, 'Release salary'), pdf);
    return h('div', { class: 'ps-slip-cell' },
      h('span', { class: 'chip chip-role' }, 'Released'),
      r.slip.stale ? h('span', { class: 'ps-flag' }, 'Changed since release') : null,
      r.slip.stale ? h('button', { class: 'btn small', type: 'button', onclick: release }, 'Release again') : null,
      h('span', { class: 'ps-slip-links' }, h('button', { class: 'link-btn', type: 'button', onclick: withdraw }, 'Withdraw'), pdf));
  }

  const releaseAllBar = (kind, data, redraw) => (isAdmin && data.rows.length && !data.worker_id
    ? h('div', { class: 'ps-release' },
      h('button', { class: 'btn', type: 'button', onclick: () => releaseSlips(kind, data, null, redraw) }, 'Release all salaries'),
      h('span', { class: 'hint' }, 'Each employee sees their own slip.'))
    : null);

  /* ---------- Payment sheet (kohal, 2026-11-08: "this is now the payslip is suppose to look, is it possible to show in the app
     and then have excel downloadable?") - one month, a row per salaried employee, laid out like kohal's own sheet, with the same
     thing as an Excel file. Wide, so it scrolls sideways with the name kept in view. See app/payroll.py's payment_sheet. ---------- */

  const num = (v) => (v ? Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 }) : '');
  const dayMonth = (iso) => { const d = parseDay(iso); return `${String(d.getDate()).padStart(2, '0')} ${MONTHS[d.getMonth()]}`; };

  // Salaried (monthly) or Daily wages (every 15 days) - the two sheets of the Payment sheet tab (kohal, 2026-11-09).
  function sheetKinds(active) {
    return h('div', { class: 'stage-filter ps-kinds', role: 'group', 'aria-label': 'Payment sheet for' },
      h('a', { class: 'filter-chip', href: '#sheet', 'aria-current': active === 'salaried' ? 'page' : null }, 'Salaried'),
      h('a', { class: 'filter-chip', href: '#sheet/daily', 'aria-current': active === 'daily' ? 'page' : null }, 'Daily wages'));
  }

  // The same boxed table for either sheet: `cols` are [key, heading], the row's own name and From/To come first.
  function sheetTable(data, cols, strongKey, extra = null) {
    const head = h('thead', {},
      h('tr', {},
        h('th', { rowspan: 2, class: 'ps-name' }, 'Name'),
        h('th', { colspan: 2 }, 'Work days'),
        cols.map(([, label]) => h('th', { rowspan: 2 }, label)),
        extra ? h('th', { rowspan: 2 }, extra.head) : null),
      h('tr', {}, h('th', {}, 'From'), h('th', {}, 'To')));
    const body = h('tbody', {}, data.rows.map((r) => h('tr', {},
      h('th', { class: 'ps-name', scope: 'row' }, r.name,
        r.no_attendance ? h('span', { class: 'ps-flag' }, 'No attendance recorded') : null),
      h('td', {}, dayMonth(r.from)), h('td', {}, dayMonth(r.to)),
      cols.map(([key]) => h('td', { class: key === strongKey ? 'ps-strong' : null }, num(r[key]))),
      extra ? h('td', { class: 'ps-slip' }, extra.cell(r)) : null)));
    const t = data.totals;
    const foot = h('tfoot', {}, h('tr', {},
      h('th', { class: 'ps-name', scope: 'row' }, 'Total'), h('td', {}), h('td', {}),
      cols.map(([key]) => h('td', {}, key in t ? num(t[key]) : '')),
      extra ? h('td', {}) : null));
    return h('div', { class: 'ps-scroll' }, h('table', { class: 'pay-sheet' }, head, body, foot));
  }

  /* Daily wages (kohal, 2026-11-09): paid every 15 days for the days they worked - no Sunday credit, no leave. One pay period per
     sheet, with the same employee filter and Excel file as the salaried one. See app/payroll.py's payment_sheet_daily. */
  async function showDailySheet(period, workerId) {
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    const query = new URLSearchParams();
    if (period) query.set('period', period);
    if (workerId) query.set('worker_id', workerId);
    try { data = await api(`/api/payroll/sheet/daily?${query}`); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    const go = (p, w) => showDailySheet(p, w ? Number(w) : null);
    const periodSel = selectField(data.periods, data.period, { title: 'Pay period' });
    periodSel.setAttribute('aria-label', 'Pay period');
    periodSel.addEventListener('change', () => go(periodSel.value, workerId));
    const employeeSel = selectField([{ value: '', label: 'All employees' }, ...data.employees], workerId ? String(workerId) : '', { title: 'Employee' });
    employeeSel.setAttribute('aria-label', 'Employee');
    employeeSel.addEventListener('change', () => go(data.period, employeeSel.value));
    const download = h('a', { class: 'btn primary', download: '', href: `/api/payroll/sheet/daily.xlsx?period=${data.period}${workerId ? `&worker_id=${workerId}` : ''}` }, 'Download Excel');

    const cols = [
      ['wage', 'Daily wage'], ['days_in_period', 'Days in period'], ['present', 'Present days'], ['absent', 'Absent days'], ['holidays', 'Paid holidays'],
      ['earned', 'Wages earned'], ['other_allowance', 'Other allowance'], ['old_advance', 'Old adv bal'], ['advance_taken', 'Advance taken'], ['advance_total', 'Total adv due'],
      ['advance_deduction', 'Advance deduction'], ['advance_balance', 'Advance balance'], ['other_deduction', 'Other deduction'], ['net', 'Net payable'], ['paid', 'Paid'], ['due', 'Balance due'],
    ];
    const note = data.in_progress
      ? (data.counted_until
        ? `This period is still going: days are counted up to ${shortDate(parseDay(data.counted_until))}.`
        : 'No attendance recorded for this period yet.')
      : null;
    clear(view).append(h('div', {},
      tabs('sheet'),
      sheetKinds('daily'),
      h('div', { class: 'ps-bar' }, periodSel, download),
      h('div', { class: 'ps-filter' }, employeeSel),
      releaseAllBar('daily', data, () => go(data.period, workerId)),
      h('h2', { class: 'ps-title' }, `Daily wages, ${data.label}`),
      note ? h('p', { class: 'hint' }, note) : null,
      data.rows.length
        ? sheetTable(data, cols, 'net', isAdmin ? { head: 'Salary slip', cell: (r) => slipCell('daily', data, r, () => go(data.period, workerId)) } : null)
        : h('p', { class: 'empty-state' }, workerId ? 'Nothing for this employee in this period.' : 'No daily-wage employee with a wage set for this period.'),
      h('p', { class: 'hint' }, 'Paid every 15 days for the days worked only - Sundays are paid like any other day if they worked, and not otherwise - plus any holiday you picked them for. '
        + 'Net payable is wages earned plus any other allowance, less the advance taken back and any other deduction in this period; Balance due is what is left after what was paid for it.')));
  }

  async function showSheet(month, workerId) {
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading…'));
    let data;
    const query = new URLSearchParams();
    if (month) query.set('month', month);
    if (workerId) query.set('worker_id', workerId);
    try { data = await api(`/api/payroll/sheet?${query}`); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    // Month and employee (kohal, 2026-11-08: "give filter to select the employee") - both narrow the Excel file too.
    // Re-drawn in place: the picker closes by stepping back in history, which would undo a hash change made here.
    const go = (m, w) => showSheet(m, w ? Number(w) : null);
    const monthSel = selectField(data.months, data.month, { title: 'Month' });
    monthSel.setAttribute('aria-label', 'Month');
    monthSel.addEventListener('change', () => go(monthSel.value, workerId));
    const employeeSel = selectField([{ value: '', label: 'All employees' }, ...data.employees], workerId ? String(workerId) : '', { title: 'Employee' });
    employeeSel.setAttribute('aria-label', 'Employee');
    employeeSel.addEventListener('change', () => go(data.month, employeeSel.value));
    const download = h('a', { class: 'btn primary', download: '', href: `/api/payroll/sheet.xlsx?month=${data.month}${workerId ? `&worker_id=${workerId}` : ''}` }, 'Download Excel');

    // Column order and names as on kohal's sheet (Sr. No. is left to the Excel file - the name stays pinned here instead).
    const cols = [
      ['salary', 'Salary'], ['days_in_month', 'Total days of month'], ['per_day', 'Salary per day'], ['present', 'Present days'],
      ['absent', 'Absent days'], ['sick_leave', 'Sick leave'], ['casual_leave', 'Casual leave'],
      ['sick_balance', 'Sick leave balance'], ['casual_balance', 'Casual leave balance'], ['holidays', 'Holidays'], ['deduction', 'Deduction'], ['net', 'Month net salary'], ['allowance', 'House rent / petrol'], ['other_allowance', 'Other allowance'],
      ['old_advance', 'Old adv bal'], ['advance_taken', 'Advance taken'], ['advance_total', 'Total adv due'],
      ['advance_deduction', 'Advance deduction'], ['advance_balance', 'Advance balance'], ['other_deduction', 'Other deduction'], ['salary_due', 'Salary due'],
      ['gross', 'Gross salary'], ['paid', 'Paid'],
    ];
    const note = data.in_progress
      ? (data.counted_until
        ? `This month is still going: absences are counted up to ${shortDate(parseDay(data.counted_until))}.`
        : 'No attendance recorded for this month yet, so nobody is counted absent.')
      : null;

    clear(view).append(h('div', {},
      tabs('sheet'),
      sheetKinds('salaried'),
      h('div', { class: 'ps-bar' }, monthSel, download),
      h('div', { class: 'ps-filter' }, employeeSel),
      releaseAllBar('salaried', data, () => go(data.month, workerId)),
      h('h2', { class: 'ps-title' }, `Payment sheet of ${data.label}`),
      note ? h('p', { class: 'hint' }, note) : null,
      data.rows.length
        ? sheetTable(data, cols, 'gross', isAdmin ? { head: 'Salary slip', cell: (r) => slipCell('salaried', data, r, () => go(data.month, workerId)) } : null)
        : h('p', { class: 'empty-state' }, workerId ? 'Nothing for this employee in this month.' : 'No salaried employee with a salary set for this month.'),
      h('p', { class: 'hint' }, 'Salary per day is the salary divided by the days in the month. Sundays, declared holidays and approved paid leave are '
        + 'paid days; unpaid leave counts as absent. Leave balances are at the end of the month. '
        + 'Deduction is what absences took off the salary; Gross salary is the month net salary plus house rent / petrol and any other allowance, less the advance deduction and any other deduction.')));
  }

  function route() {
    const hash = window.location.hash;
    let dly = /^#sheet\/daily(?:\/(\d{4}-\d{2}-\d{2}))?(?:\/(\d+))?$/.exec(hash);
    if (dly) return showDailySheet(dly[1] || null, dly[2] ? Number(dly[2]) : null);
    let s = /^#sheet(?:\/(\d{4}-\d{2}))?(?:\/(\d+))?$/.exec(hash);
    if (s) return showSheet(s[1] || null, s[2] ? Number(s[2]) : null);
    let m = /^#overview\/person\/(\d+)\/cycles$/.exec(hash);
    if (m) return showPersonPeriods(Number(m[1]));
    m = /^#overview\/person\/(\d+)(?:\/(\d{4}-\d{2}-\d{2})\/(\d{4}-\d{2}-\d{2}))?$/.exec(hash);
    if (m) return showPersonDays(Number(m[1]), m[2] || null, m[3] || null);
    m = /^#payments\/person\/(\d+)$/.exec(hash);
    if (m) return showPersonPayments(Number(m[1]));
    m = /^#payments(?:\/(daily|salary))?$/.exec(hash);
    if (m) return showWagesList(m[1] || 'daily');
    return showOverview();
  }

  window.addEventListener('hashchange', route);
  route();
})();
