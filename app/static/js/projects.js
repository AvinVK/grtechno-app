/* Projects: a list, and one screen per project - a dashboard (how long it has been running, who brought it,
   who has worked on it, and Close project for the admin), with the work order, amounts, terms and payment
   schedule one tap further, behind Edit details. */
(() => {
  'use strict';

  const { $, h, clear, api, toast, plural, money, fmtShort, field, showFieldErrors, selectField, searchField, searchAddField, dateField, confirm, closeOnBack } = window.LD;

  const STATUS = {
    planned: ['Planned', 'planned'],
    running: ['Running', 'running'],
    on_hold: ['On hold', 'hold'],
    final_estimate_sent: ['Final estimate sent', 'sent'],
    completed: ['Completed', 'done'],
    // Adhoc projects (kohal, 2026-10-31): Unbilled until the stock for the order is issued, then Billed and closed.
    unbilled: ['Unbilled', 'hold'],
    billed: ['Billed', 'done'],
  };
  const view = $('#view');
  const canOpenClients = view.dataset.clients === '1';
  const filter = { q: '', status: '', kind: 'normal' };

  const statusChip = (s) => {
    const [label, tone] = STATUS[s] || [s, 'planned'];
    return h('span', { class: `chip chip-p-${tone}` }, label);
  };

  // One project's tabs (dashboard, payments, details, attendance) all lead back to the same nearer place:
  // its client if this role can open Clients & Projects, otherwise the project list itself.
  function setProjectAppbarBack(c) {
    // An adhoc customer is not on the Clients list, so an adhoc project goes back to Projects.
    const toClient = canOpenClients && !c.is_adhoc;
    LD.setAppbarBack?.(toClient ? c.name : 'Projects', toClient ? `/clients#c${c.id}` : '#');
  }

  // The sections of one project - a horizontally-scrolling chip row, same pattern as the stage filters
  // elsewhere, so it never depends on a fixed item count fitting a phone's width. Progress is admin-only
  // here (kohal, 2026-10-22: "visible only to admin and client role") - a client's own read-only view of
  // it is a completely separate page (app/client_portal.py), not reached through this tab bar at all.
  const PROJECT_TABS = [['', 'Overview'], ['payments', 'Bills & payment'], ['materials', 'Materials'], ['expense', 'Expense'], ['details', 'More details'], ['attendance', 'Attendance'], ['progress', 'Progress']];
  // An adhoc order (a supply or refill of extinguishers, see app/adhoc.js) has no tabs - it is one page of four
  // stages (renderAdhocPage).
  let adhocProject = false;
  const projectTabs = (id, active, showProgress) => h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Project section' },
    PROJECT_TABS.filter(([slug]) => slug !== 'progress' || showProgress).map(([slug, label]) => h('a', {
      class: 'filter-chip', href: slug ? `#p${id}/${slug}` : `#p${id}`,
      'aria-current': active === slug ? 'page' : null,
    }, label)));

  const toNumber = (v) => (v === '' || v === null || v === undefined || Number.isNaN(Number(v)) ? 0 : Number(v));
  const todayIsoLocal = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };

  function fmtDate(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  }

  /* ---------- list ---------- */

  async function showList() {
    LD.resetAppbarBack?.();
    clear(view).append(h('p', { class: 'loading' }, 'Loading projects…'));
    let data;
    try { data = await api('/api/projects'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }
    const cur = data.currency;
    // "Running today" (kohal, 2026-11-06): the projects somebody's attendance is recorded against today - for the admin, project
    // managers and the accountant only.
    let running = null;
    if (data.can_see_running) {
      try { running = await api('/api/projects/running-today'); } catch (err) { running = null; }
    }
    if (filter.kind === 'running' && !running) filter.kind = 'normal';
    // "Expense approval" (kohal, 2026-12-16), a chip beside All: the projects with an expense waiting on the admin, who alone sees it.
    let approvals = null;
    if (data.can_approve_expenses) {
      try { approvals = await api('/api/projects/expense-approvals'); } catch (err) { approvals = null; }
    }
    if (filter.status === 'approvals' && !approvals) filter.status = '';

    const wrap = h('div', {});
    const kindTabs = h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Kind of project' });
    const chips = h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Filter by status' });
    // Normal projects and adhoc projects are two lists (kohal, 2026-10-30: "adhoc projects should also be under
    // adhoc projects subtab"), the status chips below counting whichever one is showing.
    const ofKind = () => data.projects.filter((p) => !!p.is_adhoc === (filter.kind === 'adhoc'));
    const isRunning = () => filter.kind === 'running';
    // Adhoc projects are Unbilled or Billed (any older adhoc project left in another status still gets its chip).
    const statusList = () => (filter.kind === 'adhoc'
      ? ['unbilled', 'billed', ...data.statuses.filter((s) => ofKind().some((p) => p.status === s))]
      : data.statuses);
    function renderKindTabs() {
      clear(kindTabs);
      [['normal', 'Projects'], ['adhoc', 'Adhoc projects'], ...(running ? [['running', 'Running today']] : [])].forEach(([key, label]) => kindTabs.append(h('button', {
        class: 'filter-chip', type: 'button', 'aria-pressed': String((filter.kind || 'normal') === key),
        onclick: () => { filter.kind = key; filter.status = ''; renderKindTabs(); renderChips(); refresh(); },
      }, label, h('span', { class: 'n' }, key === 'running' ? running.projects.length : data.projects.filter((p) => !!p.is_adhoc === (key === 'adhoc')).length))));
    }
    const count = h('p', { class: 'result-count', 'aria-live': 'polite' });
    const results = h('div', {});
    const search = h('input', {
      type: 'search', placeholder: 'Search project, client, work order', 'aria-label': 'Search projects',
      value: filter.q, oninput: (e) => { filter.q = e.target.value; refresh(); },
    });

    const toApprove = () => approvals.projects.filter((p) => !!p.is_adhoc === (filter.kind === 'adhoc'));
    const matches = (p, q) => !q || [p.title, p.client_name, p.code, p.work_category].some((v) => (v || '').toLowerCase().includes(q));

    function renderChips() {
      clear(chips);
      chips.hidden = isRunning();
      search.hidden = isRunning();
      const options = [['', 'All', ofKind().length],
        ...(approvals ? [['approvals', 'Expense approval', toApprove().reduce((n, p) => n + p.waiting, 0)]] : []),
        ...statusList().map((s) => [s, STATUS[s][0], ofKind().filter((p) => p.status === s).length])];
      for (const [value, label, n] of options) {
        chips.append(h('button', {
          class: 'filter-chip', type: 'button', 'aria-pressed': String(filter.status === value),
          onclick: () => { filter.status = value; renderChips(); refresh(); },
        }, label, h('span', { class: 'n' }, n)));
      }
    }

    // Tiled by status, then a chevron - or, when the project has a progress value, a small bar instead.
    function projectRow(p, extra = null, href = `#p${p.id}`) {
      const side = p.progress != null
        ? h('span', { class: 'p-side' },
            h('span', { class: 'p-progress-pct' }, `${Math.round(p.progress)}%`),
            h('span', { class: 'p-progress-bar' }, h('i', { style: `width:${Math.max(0, Math.min(100, p.progress))}%` })))
        : h('span', { class: 'row-chevron', 'aria-hidden': 'true' }, '›');
      return h('li', {}, h('a', { class: 'p-row', href },
        h('span', { class: 'p-tile', 'data-status': p.status, 'aria-hidden': 'true' }, (p.title[0] || '?').toUpperCase()),
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, p.title),
          h('span', { class: 'row-sub' }, [p.client_name, STATUS[p.status][0]].filter(Boolean).join(' · ')),
          h('span', { class: 'p-foot' }, h('span', { class: 'p-code' }, p.code),
            fmtShort(p.net_amount, cur) ? h('span', {}, fmtShort(p.net_amount, cur)) : null,
            p.manager_name ? h('span', { class: 'p-manager' }, `PM: ${p.manager_name}`) : h('span', { class: 'p-manager none' }, 'No manager yet')),
          extra),
        side));
    }

    // Who is on site today, under the project: "3 on site: Ravi, Sita, Mohan" (a check-in still waiting for approval says so).
    const onSite = (p) => {
      const waiting = p.on_site.filter((x) => x.pending).length;
      const names = p.on_site.map((x) => x.name);
      const shown = names.length > 4 ? [...names.slice(0, 4), `+${names.length - 4} more`] : names;
      return h('span', { class: 'row-sub on-site' }, `${p.on_site.length} on site: ${shown.join(', ')}${waiting ? ` \u00b7 ${waiting} awaiting approval` : ''}`);
    };

    function showRunning() {
      const day = fmtDate(running.date);
      count.textContent = `${plural(running.projects.length, 'project', 'projects')} running today, ${day}`;
      clear(results);
      if (!running.projects.length) {
        results.append(h('p', { class: 'empty-state' }, 'No project has attendance today yet. A project shows here once someone checks in to it or is marked present on it.'));
        return;
      }
      results.append(h('ul', { class: 'card-group rows' }, running.projects.map((p) => projectRow(p, onSite(p)))));
    }

    function showApprovals() {
      const items = toApprove().filter((p) => matches(p, filter.q.trim().toLowerCase()));
      count.textContent = `${plural(items.length, 'project', 'projects')} waiting for your approval`;
      clear(results);
      if (!items.length) {
        results.append(h('p', { class: 'empty-state' }, toApprove().length ? 'No projects match this search.' : 'No project expense is waiting for approval.'));
        return;
      }
      results.append(h('ul', { class: 'card-group rows' }, items.map((p) => projectRow(p,
        h('span', { class: 'row-sub on-site' }, h('b', { class: 'chip chip-today' }, plural(p.waiting, 'approval', 'approvals')),
          ` needed \u00b7 ${money(p.waiting_total, cur)}`), `#p${p.id}/expense`))));
    }

    function refresh() {
      if (isRunning()) { showRunning(); return; }
      if (filter.status === 'approvals') { showApprovals(); return; }
      const q = filter.q.trim().toLowerCase();
      const items = ofKind().filter((p) => {
        if (filter.status && p.status !== filter.status) return false;
        return matches(p, q);
      });
      count.textContent = plural(items.length, 'project', 'projects');
      clear(results);
      if (!items.length) {
        results.append(h('p', { class: 'empty-state' }, ofKind().length
          ? 'No projects match this search.'
          : (filter.kind === 'adhoc'
            ? 'No adhoc projects yet. Tap + Project, then Adhoc project.'
            : 'No projects yet. Tap Add project, or win a lead and tap Create project on it.')));
        return;
      }
      // Grouped by status, in the pipeline's own order, each under a sticky header - same pattern as
      // the Leads list's follow-up groups.
      const groups = statusList().map((s) => ({ key: s, label: STATUS[s][0] === 'Completed' ? 'Done' : STATUS[s][0],
        items: items.filter((p) => p.status === s) }));
      groups.filter((g) => g.items.length).forEach((g) => results.append(h('section', { class: 'p-group lead-group' },
        h('h3', { class: 'group-head' }, g.label, h('span', { class: 'group-count' }, g.items.length)),
        h('ul', { class: 'card-group rows' }, g.items.map((p) => projectRow(p))))));
    }

    wrap.append(
      kindTabs, h('div', { class: 'filters' }, search, chips), count, results);
    clear(view).append(wrap);
    renderKindTabs();
    renderChips();
    refresh();
  }

  /* ---------- add a project that did not come from a lead ---------- */

  // Normal project or adhoc project (kohal, 2026-10-31: "same form but in add projects") - two chips at the top of
  // either form; the other one is a link to its own form.
  const kindChips = (current) => h('div', { class: 'stage-filter', role: 'group', 'aria-label': 'Kind of project' },
    [['normal', 'Normal project', '#new'], ['adhoc', 'Adhoc project', '#adhoc']].map(([key, label, hash]) => h('button', {
      class: 'filter-chip', type: 'button', 'aria-pressed': String(key === current),
      onclick: () => { if (key !== current) window.location.hash = hash; },
    }, label)));

  async function showNew(presetClientId = null) {
    LD.setAppbarBack?.(presetClientId ? 'Client' : 'Clients', presetClientId ? `/clients#c${presetClientId}` : '/clients');
    clear(view).append(h('p', { class: 'loading' }, 'Loading\u2026'));
    let data;
    try { data = await api('/api/projects'); } catch (err) { clear(view).append(h('p', { class: 'empty-state' }, err.message)); return; }

    // A label with the red asterisk the lead form puts on mandatory fields.
    const req = (text) => [text, h('span', { class: 'req-mark', 'aria-hidden': 'true' }, ' *')];

    const clientSel = searchField(
      [{ value: '', label: 'A new client\u2026' }, ...data.clients.map((c) => ({ value: c.id, label: c.name }))],
      presetClientId ? String(presetClientId) : '', { placeholder: 'A new client\u2026' });
    // Opened from a client's own page: that client is already the one, so there's nothing to pick.
    if (presetClientId) clientSel.disabled = true;
    const newName = h('input', { type: 'text', maxlength: 160, autocomplete: 'off', placeholder: 'Client name' });
    const newNameField = field('new_client_name', req('New client name'), newName);
    const newContact = h('input', { type: 'text', maxlength: 120, autocomplete: 'off' });
    const newContactField = field('new_contact_name', req('Contact person'), newContact);
    const newPhone = h('input', { type: 'tel', maxlength: 40, autocomplete: 'off' });
    const newPhoneField = field('new_phone', req('Phone'), newPhone);
    const siteNameInput = h('input', { type: 'text', maxlength: 160, autocomplete: 'off', placeholder: 'For example: Tower B, 4th floor' });
    const statusSel = selectField(
      data.statuses.map((s) => ({ value: s, label: STATUS[s][0] })), 'running', { title: 'Status' });

    // Same services checklist as the lead form - which services the project covers.
    const serviceBoxes = data.services.map((name) => {
      const cb = h('input', { type: 'checkbox', value: name });
      return { name, box: h('label', { class: 'check-row' }, cb, h('span', {}, name)) };
    });
    const serviceField = h('div', { class: 'field wide' },
      h('label', {}, ...req('Services')),
      h('div', { class: 'check-grid' }, serviceBoxes.map((s) => s.box)),
      h('p', { class: 'err', id: 'err-services', role: 'alert' }));

    const estimateInput = h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', autocomplete: 'off' });
    const woNo = h('input', { type: 'text', maxlength: 60, autocomplete: 'off' });
    const woDate = dateField('', { placeholder: 'Work order date' });
    const advanceInput = h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', autocomplete: 'off' });
    const advanceDate = dateField('', { placeholder: 'Date of payment' });
    const advanceMode = selectField(
      [{ value: '', label: 'Choose an account' }, ...data.payment_modes.map((m) => ({ value: m, label: m }))],
      '', { title: 'Account', placeholder: 'Choose an account' });
    const advanceComments = h('textarea', { rows: 2 });

    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Add project');

    const syncClient = () => {
      const newOne = clientSel.value === '';
      newNameField.hidden = !newOne;
      newContactField.hidden = !newOne;
      newPhoneField.hidden = !newOne;
    };
    clientSel.addEventListener('change', syncClient);
    syncClient();

    const val = (el) => (el.value === '' ? null : el.value);
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        const services = serviceBoxes.filter((s) => s.box.querySelector('input').checked).map((s) => s.name);
        // Same mandatory fields as the lead form's stages: client, site name, services, estimate, work order.
        const missing = {};
        const need = (name, value) => { if (!String(value ?? '').trim()) missing[name] = 'This field is required'; };
        if (!clientSel.value) { need('new_client_name', newName.value); need('new_contact_name', newContact.value); need('new_phone', newPhone.value); }
        need('site_name', siteNameInput.value);
        need('estimated_amount', estimateInput.value);
        need('work_order_no', woNo.value);
        need('work_order_date', woDate.value);
        if (!services.length) missing.services = 'Choose at least one service';
        if (Object.keys(missing).length) {
          errorBox.textContent = 'Check the highlighted fields';
          errorBox.hidden = false;
          (showFieldErrors(form, missing) || errorBox).focus?.();
          return;
        }
        saveBtn.disabled = true;
        try {
          const saved = await api('/api/projects', { method: 'POST', body: {
            client_id: clientSel.value || null, new_client_name: newName.value, new_contact_name: newContact.value,
            new_phone: newPhone.value, site_name: siteNameInput.value,
            status: statusSel.value, services,
            estimated_amount: val(estimateInput), work_order_no: woNo.value, work_order_date: val(woDate),
            advance_amount: val(advanceInput), advance_date: val(advanceDate), advance_mode: val(advanceMode),
            advance_comments: advanceComments.value,
          } });
          toast('Project added');
          window.location.hash = `#p${saved.project.id}/details`;       // straight on to the work order details
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      h('div', { class: 'form-grid' },
        field('client_id', req('Client'), clientSel, { wide: true }),
        newNameField,
        newContactField,
        newPhoneField,
        field('site_name', req('Site name'), siteNameInput, { wide: true }),
        serviceField,
        field('status', 'Status', statusSel),
        field('estimated_amount', req(`Estimated amount (${data.currency})`), estimateInput)),
      h('section', { class: 'p-section' },
        h('h3', {}, 'Work order'),
        h('div', { class: 'form-grid' },
          field('work_order_no', req('Work order number'), woNo),
          field('work_order_date', req('Work order date'), woDate))),
      h('section', { class: 'p-section' },
        h('h3', {}, 'Advance received'),
        h('p', { class: 'hint' }, 'Leave blank if nothing has been received yet.'),
        h('div', { class: 'form-grid' },
          field('advance_amount', 'Advance amount', advanceInput),
          field('advance_date', 'Date of payment', advanceDate),
          window.LD.withBalance(field('advance_mode', 'Account', advanceMode), advanceMode),
          field('advance_comments', 'Comments', advanceComments, { wide: true }))),
      h('div', { class: 'form-actions' }, saveBtn));

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'p-head' }, h('h2', {}, 'Add project')),
      presetClientId ? null : kindChips('normal'),
      form));
  }

  /* ---------- one project: dashboard ---------- */

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const parseDay = (iso) => { const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
  const longDate = (d) => `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
  const shortDate = (d) => `${WEEKDAYS[d.getDay()]}, ${d.getDate()} ${MONTHS[d.getMonth()]}`;
  const startOfToday = () => { const n = new Date(); return new Date(n.getFullYear(), n.getMonth(), n.getDate()); };

  /* "2 yrs 3 mos", "5 months", "12 days" - the time from `from` to `to`, in the largest units that read well. */
  function duration(from, to) {
    let months = (to.getFullYear() - from.getFullYear()) * 12 + (to.getMonth() - from.getMonth());
    if (to.getDate() < from.getDate()) months -= 1;
    if (months < 1) {
      const days = Math.max(0, Math.round((to - from) / 86400000));
      return days === 0 ? 'Under a day' : plural(days, 'day', 'days');
    }
    if (months < 12) return plural(months, 'month', 'months');
    const years = Math.floor(months / 12);
    const rest = months % 12;
    return rest ? `${plural(years, 'yr', 'yrs')} ${plural(rest, 'mo', 'mos')}` : plural(years, 'year', 'years');
  }

  /* The first box: how long it has been running - or how long it ran, once closed; or, before it starts,
     when it will. Counts from the start date when there is one, else from when the project was added. */
  function timeTile(P, D) {
    const today = startOfToday();
    const started = parseDay(D.started);
    const from = D.start_date_set ? `Since ${longDate(started)}` : `Since ${longDate(started)}, when it was added`;
    let label;
    let value;
    let note;
    if (P.status === 'completed') {
      const closed = D.completed_at ? new Date(D.completed_at) : today;
      label = 'Ran for';
      value = duration(started, closed);
      note = D.completed_at ? `${longDate(started)} – ${longDate(closed)}` : from;
    } else if (started > today) {
      label = 'Starts in';
      value = duration(today, started);
      note = `On ${longDate(started)}`;
    } else if (P.status === 'planned') {
      label = 'Waiting to start';
      value = duration(started, today);
      note = from;
    } else {
      label = P.status === 'on_hold' ? 'Running for (on hold)' : 'Running for';
      value = duration(started, today);
      note = from;
    }
    return h('div', { class: 'stat' },
      h('span', { class: 'stat-label' }, label),
      h('span', { class: 'stat-value is-text' }, value),
      h('span', { class: 'stat-note' }, note));
  }

  // Who has checked in against this project - app users and manpower/staff alike. Used on the Attendance
  // on this site tab.
  const teamList = (D) => (D.team.length
    ? h('ul', { class: 'att-week-card' }, D.team.map((m) => h('li', { class: 'att-day' },
      h('div', { class: 'att-day-top' },
        h('span', { class: 'att-day-date' }, m.name),
        h('span', { class: 'dash-days' }, h('span', { class: 'att-num' }, m.days), m.days === 1 ? ' day' : ' days')),
      h('span', { class: 'att-day-sub' }, `${m.kind} · last on ${shortDate(parseDay(m.last_day))}`))))
    : h('p', { class: 'hint' }, 'No attendance has been recorded against this project yet.'));

  // Closing a project needs the final on-site measurement on file (it can land above or below what was
  // negotiated) and that figure fully paid - the same slide-up-panel pattern the lead drawer uses
  // elsewhere, rather than a single yes/no confirm box that can't hold a form. Once the amount is
  // recorded it's locked - a real measurement isn't something to second-guess from here - so a repeat
  // visit to this sheet only ever shows it read-only, with just Close project left to do.
  // The three documents that must be on file before a project can close, once the final measurement is in
  // (kohal, 2026-10-21: "need to mandatorily upload these 3 things once measure done = true. final
  // estimate, work completion certi, final invoice mandatory upload") - same "goes up the moment it's
  // picked" pattern as a cash purchase's own bill (app/static/js/me.js's billControl).
  function documentRow(P, docType, label, onChanged) {
    const doc = P.documents && P.documents[docType];
    const fileInput = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp,application/pdf', hidden: true });
    fileInput.onchange = async () => {
      if (!fileInput.files.length) return;
      const fd = new FormData();
      fd.append('file', fileInput.files[0]);
      try {
        const res = await fetch(`/api/projects/${P.id}/documents/${docType}`, { method: 'POST', body: fd, credentials: 'same-origin' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || 'Could not upload this document');
        toast(doc ? 'Document replaced' : 'Document added');
        onChanged(data);
      } catch (err) { toast(err.message, true); }
    };
    const uploadBtn = h('label', { class: 'link-btn' }, doc ? 'Replace' : 'Upload', fileInput);
    return h('div', { class: 'doc-row' },
      h('span', { class: `doc-check ${doc ? 'is-done' : ''}`, 'aria-hidden': 'true' }, doc ? '✓' : ''),
      h('span', { class: 'doc-label' }, label),
      doc ? h('a', { href: doc.url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn' }, 'View') : null,
      uploadBtn);
  }

  function openCloseSheet(P, cur, docTypes, onClosed) {
    const overlay = h('div', { class: 'overlay' });
    const finish = closeOnBack(() => { overlay.remove(); drawer.remove(); });
    const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
    closeX.onclick = () => finish();
    overlay.onclick = () => finish();
    const scroll = h('div', { class: 'drawer-scroll' });
    const foot = h('div', { class: 'drawer-foot' });

    // Called once up front and again, in place (no re-opening the sheet - that would mean a second
    // closeOnBack push racing the first's history.back()), once the amount is recorded or a document
    // is uploaded/replaced.
    function renderContent() {
      const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
      let body, footer;
      if (P.final_amount != null) {
      const remaining = P.final_amount - (P.paid_amount || 0);
      const missingDocs = docTypes.filter(([key]) => !(P.documents && P.documents[key]));
      const canClose = remaining <= 0 && missingDocs.length === 0;
      const closeBtn = h('button', { class: 'btn danger primary', type: 'button', disabled: !canClose }, 'Close project');
      closeBtn.onclick = async () => {
        closeBtn.disabled = true;
        try {
          const closed = await api(`/api/projects/${P.id}/close`, { method: 'POST' });
          toast('Project closed');
          finish();
          onClosed(closed);
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          closeBtn.disabled = false;
        }
      };
      body = [
        errorBox,
        h('div', { class: 'field' },
          h('label', {}, 'Final amount after measurement'),
          h('p', { class: 'stat-value is-text' }, money(P.final_amount, cur))),
        h('p', { class: 'hint' }, remaining > 0
          ? `${money(remaining, cur)} still to be paid before this project can close.`
          : 'Fully paid.'),
        h('div', { class: 'field' },
          h('label', {}, 'Closing documents'),
          h('div', { class: 'doc-list' }, docTypes.map(([key, label]) => documentRow(P, key, label, (saved) => {
            P.documents = saved.project.documents;
            renderContent();
          })))),
      ];
      footer = [closeBtn];
    } else {
      const amountInput = h('input', {
        type: 'number', min: '0', step: 'any', inputmode: 'decimal', id: 'f-final_amount',
      });
      let measured = false;
      const yesBtn = h('button', { type: 'button', class: 'btn small' }, 'Yes');
      const noBtn = h('button', { type: 'button', class: 'btn small' }, 'No');
      const amountField = h('div', { class: 'field' },
        h('label', { for: 'f-final_amount' }, `Final amount after measurement (${cur})`),
        amountInput,
        h('p', { class: 'err', id: 'err-final_amount', role: 'alert' }));
      const statusText = h('p', { class: 'hint' });
      const recordBtn = h('button', { class: 'btn danger primary', type: 'button' }, 'Record final amount');

      function refresh() {
        yesBtn.classList.toggle('primary', measured);
        noBtn.classList.toggle('primary', !measured);
        amountField.hidden = !measured;
        if (!measured) {
          statusText.textContent = 'Complete the final measurement before this project can close.';
          recordBtn.disabled = true;
        } else {
          statusText.textContent = '';
          recordBtn.disabled = amountInput.value === '';
        }
      }
      yesBtn.onclick = () => { measured = true; refresh(); amountInput.focus(); };
      noBtn.onclick = () => { measured = false; refresh(); };
      amountInput.addEventListener('input', refresh);
      recordBtn.onclick = async () => {
        errorBox.hidden = true;
        showFieldErrors(scroll, {});
        recordBtn.disabled = true;
        try {
          const saved = await api(`/api/projects/${P.id}`, { method: 'PATCH', body: { final_amount: amountInput.value } });
          P.final_amount = saved.project.final_amount;
          P.paid_amount = saved.project.paid_amount;
          toast('Final amount recorded');
          renderContent();                      // swap to the read-only view, Close project now on offer
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          showFieldErrors(scroll, err.fields);
          recordBtn.disabled = false;
        }
      };
      body = [
        errorBox,
        h('div', { class: 'field' },
          h('label', {}, 'Was the final measurement done?'),
          h('div', { class: 'yes-no-row' }, yesBtn, noBtn)),
        amountField,
        statusText,
      ];
      footer = [recordBtn];
      refresh();
    }
    clear(scroll).append(...body);
    clear(foot).append(...footer);
    }

    const drawer = h('div', { class: 'drawer' },
      h('div', { class: 'drawer-head' },
        h('div', { class: 'sheet-handle', 'aria-hidden': 'true' }),
        h('div', { class: 'drawer-head-row' },
          h('div', { class: 'drawer-titles' }, h('h2', {}, 'Close project'), h('p', { class: 'drawer-sub' }, `${P.code} · ${P.title}`)),
          closeX)),
      scroll);
    drawer.append(foot);
    document.body.append(overlay, drawer);
    renderContent();
  }

  function renderDashboard(data) {
    const P = data.project;
    const D = data.dashboard;
    setProjectAppbarBack(data.client);
    const c = data.client;
    const cur = data.currency;

    const valueNote = P.final_amount != null ? 'Final amount, after measurement'
      : P.estimated_amount == null ? 'No estimate yet'
        : P.discount_amount ? `${money(P.estimated_amount, cur)} less ${money(P.discount_amount, cur)} discount`
          : 'Estimated amount';

    const info = (label, value, sub) => h('div', { class: 'dash-info-row' },
      h('span', { class: 'stat-label' }, label),
      h('span', { class: 'dash-info-value' }, value),
      sub ? h('span', { class: 'dash-info-sub' }, sub) : null);

    let closeArea = null;
    if (P.is_adhoc) {
      closeArea = null;                    // nothing to measure or hand over - its status is set in More details
    } else if (P.status === 'completed') {
      closeArea = h('p', { class: 'hint' }, D.completed_at ? `Closed on ${longDate(new Date(D.completed_at))}.` : 'This project is closed.');
    } else if (D.can_close) {
      const closeBtn = h('button', { class: 'btn danger dash-close', type: 'button' }, 'Close project');
      closeBtn.onclick = () => openCloseSheet(P, cur, data.document_types, (saved) => renderDashboard(saved));
      closeArea = closeBtn;
    }

    // TEMPORARY - for backfilling old work; goes away with the delete route in projects.py.
    let deleteBtn = null;
    if (D.can_delete) {
      deleteBtn = h('button', { class: 'btn danger dash-close', type: 'button' }, 'Delete project');
      deleteBtn.onclick = async () => {
        const sure = await confirm(`Delete ${P.code}? Its details and payment timeline will be removed. This cannot be undone.`, { ok: 'Delete', danger: true, title: 'Delete project' });
        if (!sure) return;
        deleteBtn.disabled = true;
        try {
          await api(`/api/projects/${P.id}`, { method: 'DELETE' });
          toast('Project deleted');
          location.hash = '';
        } catch (err) {
          toast(err.message, true);
          deleteBtn.disabled = false;
        }
      };
    }

    clear(view).append(h('div', { class: 'project-detail' },
      h('div', { class: 'p-head' }, h('h2', {}, P.code), statusChip(P.status)),
      h('p', { class: 'hint' }, P.title),
      projectTabs(P.id, '', data.dashboard.can_see_progress),
      h('div', { class: 'client-stats' },
        timeTile(P, D),
        h('div', { class: 'stat' },
          h('span', { class: 'stat-label' }, 'Value'),
          h('span', { class: 'stat-value' }, P.net_amount != null ? money(P.net_amount, cur) : '—'),
          h('span', { class: 'stat-note' }, valueNote))),
      h('div', { class: 'dash-info' },
        P.is_adhoc ? null : info('Brought by', D.brought_by ? D.brought_by.name : 'Not recorded', D.brought_by ? D.brought_by.how : null),
        info('Project manager', P.manager_name || 'Not assigned'),
        info('Client',
          canOpenClients && !c.is_adhoc ? h('a', { href: `/clients#c${c.id}` }, c.name) : c.name,
          [c.contact_name, c.phone].filter(Boolean).join(' · ') || null)),
      closeArea,
      deleteBtn));
    window.scrollTo(0, 0);
  }

  /* An adhoc order is one page, the form it was started in (kohal, 2026-10-31: "all should be in this form only, no
     separate project tab should be configured for adhoc projects"): stage 1 the details, stage 2 request material (if
     it is not in stock the stage pauses and the request goes to inventory, same flow as any project), stage 3
     payment details, stage 4 mark as billed - and it stays Unbilled until then. Where each stage stands comes from
     the server (stage_info in app/adhoc.py); the buttons below are the only things that move an order along. */
  function renderAdhocPage(data) {
    const P = data.project;
    const A = data.adhoc;
    const c = data.client;
    const cur = data.currency;
    const billed = P.status === 'billed';
    const reload = () => showDetail(P.id, '');
    const current = billed ? null : (A.stages.find((s) => !s.done) || {}).key;
    const stageNo = billed ? 3 : A.stages.findIndex((s) => !s.done) + 1;
    const qty = (n) => String(Number(n.toFixed(2)));
    LD.setAppbarBack?.('Projects', '#');

    // ----- stage 1: the details
    const editor = window.ADHOC.itemsEditor(data.adhoc_kind, P.adhoc_items, cur, data.adhoc_stock, undefined, data.adhoc_charges, data.adhoc_locked);
    const detailsErr = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    // Stage 1's button saves the details and goes straight on to asking for the material (kohal, 2026-10-31: "instead
    // of save changes button after stage 1, show request materials"); once everything is issued or requested it is just Save.
    const allIssued = A.materials.length > 0 && A.materials.every((m) => m.to_request <= 0);
    const saveBtn = h('button', { class: 'btn primary', type: 'submit', disabled: billed }, allIssued ? 'Save changes' : 'Request material');
    const detailsForm = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        detailsErr.hidden = true;
        editor.showErrors({});
        if (!(await editor.resolveSimilar())) return;                  // an item that looks like one in stock - asked about before it is saved
        saveBtn.disabled = true;
        try {
          await api(`/api/adhoc/projects/${P.id}/items`, { method: 'PUT', body: { items: editor.getItems(), ...editor.getCharges() } });
          toast('Details saved');
          if (allIssued) { reload(); return; }
          const [fresh, stock] = await Promise.all([api(`/api/projects/${P.id}`), api(`/api/projects/${P.id}/material-requests`)]);
          const todo = fresh.adhoc.materials.filter((m) => m.to_request > 0).map((m) => ({ fe_type: m.name, qty: m.to_request }));
          if (!todo.length) { reload(); return; }
          materialStores = stock.stores || materialStores;
          openRequestOrderMaterial(P.id, stock.materials, reload, todo);
          saveBtn.disabled = false;
        } catch (err) {
          detailsErr.textContent = err.message;
          detailsErr.hidden = false;
          (editor.showErrors(err.fields) || detailsErr).scrollIntoView?.({ block: 'center' });
          saveBtn.disabled = false;
        }
      } },
      detailsErr,
      h('div', { class: 'form-grid' },
        h('div', { class: 'field' }, h('label', {}, 'Client name'), h('input', { type: 'text', value: c.name, disabled: true })),
        h('div', { class: 'field' }, h('label', {}, 'Contact no'), h('input', { type: 'text', value: c.phone || '', disabled: true })),
        h('div', { class: 'field wide' }, h('label', {}, 'Address'), h('textarea', { rows: 2, disabled: true }, P.site_address || ''))),
      h('h3', {}, window.ADHOC.KIND_LABEL[data.adhoc_kind] || ''),
      editor.node,
      billed ? null : h('div', { class: 'form-actions' }, saveBtn));
    if (billed) detailsForm.querySelectorAll('input, textarea, button').forEach((el) => { el.disabled = true; });

    // Where each item's material stands - shown under the details, in the same first stage.
    const materialBody = [
      h('ul', { class: 'card-group adhoc-list' }, A.materials.map((m) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, m.name),
          h('span', { class: 'row-sub' }, `Need ${qty(m.needed)} \u00b7 issued ${qty(m.issued)} \u00b7 waiting ${qty(m.pending)} \u00b7 in stock ${qty(m.in_stock)}`)),
        h('span', { class: 'chip ' + (m.done ? 'chip-role' : 'chip-off') }, m.done ? 'Issued' : (m.pending ? 'Requested' : 'To request'))))),
      A.waiting_on_stock ? h('p', { class: 'hint' }, 'Paused here: the request is with inventory. What is short shows on its Restock list, and the order moves on once the stock is issued.') : null,
    ];

    // ----- stage 3: payment
    const owed = Math.max(0, (A.total || 0) - A.paid);
    const amountIn = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: owed ? String(owed) : '' });
    const accountSel = selectField(data.payment_modes.map((m) => ({ value: m, label: m })), '', { title: 'Account', placeholder: 'Choose an account' });
    const dateIn = dateField(todayIsoLocal(), { placeholder: 'Date' });
    const payErr = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const payForm = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        payErr.hidden = true;
        showFieldErrors(payForm, {});
        try {
          await api(`/api/adhoc/projects/${P.id}/payments`, { method: 'POST', body: { amount: amountIn.value, mode: accountSel.value, paid_date: dateIn.value } });
          toast('Payment recorded');
          reload();
        } catch (err) {
          payErr.textContent = err.message;
          payErr.hidden = false;
          showFieldErrors(payForm, err.fields);
        }
      } },
      payErr,
      h('div', { class: 'form-grid' },
        field('amount', `Amount received (${cur})`, amountIn),
        window.LD.withBalance(field('mode', 'Account', accountSel), accountSel),
        field('paid_date', 'Date', dateIn)),
      h('div', { class: 'form-actions' }, h('button', { class: 'btn small primary', type: 'submit' }, 'Add payment')));
    const removePayment = async (id) => {
      try { await api(`/api/adhoc/projects/${P.id}/payments/${id}`, { method: 'DELETE' }); reload(); } catch (err) { toast(err.message); }
    };
    const paymentBody = [
      h('p', { class: 'hint' }, `Received ${money(A.paid, cur)} of ${money(A.total || 0, cur)}`),
      A.payments.length ? h('ul', { class: 'card-group adhoc-list' }, A.payments.map((p) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, money(p.amount, cur)),
          h('span', { class: 'row-sub' }, `${p.mode} \u00b7 ${fmtDate(p.paid_date)}`)),
        billed ? null : h('button', { class: 'btn small', type: 'button', onclick: () => removePayment(p.id) }, 'Remove')))) : null,
      billed || !owed ? null : payForm,
    ];

    // ----- stage 4: billed
    const markBilled = async () => {
      if (!(await confirm('Mark this order as billed? It will be closed.', { ok: 'Mark as billed', title: 'Mark as billed' }))) return;
      try {
        await api(`/api/adhoc/projects/${P.id}/bill`, { method: 'POST', body: {} });
        toast('Marked as billed');
        reload();
      } catch (err) { toast(err.message); }
    };
    const billedBody = [
      billed ? h('p', { class: 'hint' }, 'This order is billed and closed.')
        : h('p', { class: 'hint' }, A.can_bill ? 'Everything is in place.' : 'Available once the material is issued and the payment is fully received.'),
      billed ? null : h('button', { class: 'btn primary', type: 'button', disabled: !A.can_bill, onclick: markBilled }, 'Mark as billed'),
    ];

    let deleteBtn = null;
    if (data.dashboard.can_delete) {
      deleteBtn = h('button', { class: 'btn danger dash-close', type: 'button' }, 'Delete order');
      deleteBtn.onclick = async () => {
        if (!(await confirm(`Delete ${P.code}? This cannot be undone.`, { ok: 'Delete', danger: true, title: 'Delete order' }))) return;
        try { await api(`/api/projects/${P.id}`, { method: 'DELETE' }); toast('Order deleted'); location.hash = ''; } catch (err) { toast(err.message, true); }
      };
    }

    const stage = (i, label, content) => h('section', { class: `p-section adhoc-stage${A.stages[i].key === current ? ' is-current' : ''}${A.stages[i].done ? ' is-done' : ''}` },
      h('div', { class: 'adhoc-stage-head' },
        h('span', { class: 'adhoc-stage-n' }, A.stages[i].done ? '\u2713' : String(i + 1)),
        h('h3', {}, label)),
      h('div', { class: 'adhoc-stage-body' }, content));

    clear(view).append(h('div', { class: 'project-detail' },
      h('a', { class: 'back-link adhoc-back', href: '#' }, '\u2190 Back to projects'),
      h('div', { class: 'p-head' }, h('h2', {}, P.code), statusChip(P.status)),
      h('p', { class: 'hint' }, billed ? 'Billed and closed' : `Stage ${stageNo} of 3 \u00b7 ${A.stages[stageNo - 1].label}`),
      stage(0, 'Fill details and request material', (() => {
        const body = [detailsForm, A.materials.some((m) => m.issued || m.pending) ? materialBody : null];
        // Once this stage is done the items fold away (kohal, 2026-10-31); tap to open them again.
        return A.stages[0].done
          ? h('details', { class: 'stage-section' },
            h('summary', { class: 'stage-section-title' }, `${plural(P.adhoc_items.length, 'item', 'items')} · ${money(P.estimated_amount || 0, cur)}`),
            h('div', { class: 'stage-section-body' }, body))
          : body;
      })()),
      stage(1, 'Payment details', paymentBody),
      stage(2, 'Mark as billed', billedBody),
      deleteBtn));
    window.scrollTo(0, 0);
  }

  /* ---------- one project: the other three tabs ---------- */

  async function showDetail(id, section) {
    clear(view).append(h('p', { class: 'loading' }, 'Loading project…'));
    let data;
    try { data = await api(`/api/projects/${id}`); }
    catch (err) {
      clear(view).append(h('p', { class: 'empty-state' }, err.message, ' ', h('a', { href: '#' }, 'Back to projects')));
      return;
    }
    adhocProject = !!data.project.is_adhoc;
    if (adhocProject) renderAdhocPage(data);
    else if (section === 'payments') renderPayments(data);
    else if (section === 'materials') { renderMaterials(data); loadMaterialRequests(id); }
    else if (section === 'expense') renderExpense(data);
    else if (section === 'details') renderDetails(data);
    else if (section === 'attendance') renderAttendance(data);
    else if (section === 'progress') renderProgress(data);
    else renderDashboard(data);
  }

  // The header, identical on all three of the tabs below (dashboard has its own, near-identical version -
  // see renderDashboard); the back link itself goes in the appbar (setProjectAppbarBack), not in here.
  function projectHead(P, c) {
    setProjectAppbarBack(c);
    return [
      h('div', { class: 'p-head' }, h('h2', {}, P.code), statusChip(P.status)),
      h('p', { class: 'hint' }, P.title),
    ];
  }

  function renderPayments(data) {
    const P = data.project;
    const c = data.client;
    const cur = data.currency;

    // The amount is settled by the time a lead is won (see the figure below) - not something to hand-edit
    // here anymore. Once the closing measurement sets a final amount, that's this figure instead - it can
    // land above or below what was negotiated, see Project.net_amount.
    const netValue = P.net_amount;

    const ovNegotiated = h('dd', {}, '—');
    const ovAdvance = h('dd', {}, '—');
    const ovRemaining = h('dd', {}, '—');
    // Projects that didn't come from a lead have no negotiated amount to start from - offer to fill one in
    // rather than leaving Remaining stuck on a dash. Once there is one, it stays editable (not just
    // fillable) - a wrong figure typed in, here or carried over from the lead, needs a way to be corrected.
    // Only while there's no final amount yet though - once that's set, it's what actually governs Remaining
    // (see net_amount), so editing the negotiated amount under it wouldn't change anything.
    const fillBtn = h('button', { class: 'link-btn fill-amount-btn', type: 'button', hidden: P.final_amount != null }, netValue === null ? 'Fill amount' : 'Edit');
    fillBtn.onclick = () => {
      const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
      const input = h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', id: 'f-negotiated_amount', value: P.estimated_amount ?? '' });
      const errEl = h('p', { class: 'err', role: 'alert' });
      const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
      const saveBtn = h('button', { class: 'btn primary', type: 'button' }, 'Save');
      const finish = closeOnBack(() => overlay.remove());
      overlay.onclick = (e) => { if (e.target === overlay) finish(); };
      cancelBtn.onclick = () => finish();
      saveBtn.onclick = async () => {
        if (input.value === '') { errEl.textContent = 'Enter the negotiated amount'; return; }
        saveBtn.disabled = true;
        try {
          await api(`/api/projects/${P.id}`, { method: 'PATCH', body: { estimated_amount: input.value } });
          finish();
          toast('Negotiated amount saved');
          renderPayments(await api(`/api/projects/${P.id}`));
        } catch (err) {
          errEl.textContent = err.message;
          saveBtn.disabled = false;
        }
      };
      overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
        h('h2', {}, 'Negotiated amount'),
        field('negotiated_amount', `Amount (${cur})`, input),
        errEl,
        h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn)));
      document.body.append(overlay);
      input.focus();
    };
    const payOverview = h('div', { class: 'pay-overview' },
      h('p', { class: 'pay-overview-title' }, `${P.code} · ${P.title}`),
      h('dl', { class: 'pay-overview-grid' },
        h('dt', {}, P.final_amount != null ? 'Final amount' : 'Negotiated amount', fillBtn), ovNegotiated,
        h('dt', {}, 'Advance payment'), ovAdvance,
        h('dt', {}, 'Remaining'), ovRemaining));

    // A quick read of how each step was actually paid - mode, date, any note - as it stands saved on the
    // server, separate from the edit fields below (which only reflect the server once Save is pressed).
    const paidSteps = P.payments.filter((p) => p.mode || p.paid_date || p.comments);
    const payReceipts = paidSteps.length ? h('div', { class: 'pay-receipts' },
      paidSteps.map((p) => h('div', { class: 'pay-receipt' },
        h('p', { class: 'pay-receipt-head' },
          h('span', {}, p.label), h('span', {}, money(p.amount, cur))),
        h('p', { class: 'pay-receipt-meta' },
          [p.mode, p.paid_date ? fmtDate(p.paid_date) : null].filter(Boolean).join(' · ')),
        p.comments ? h('p', { class: 'pay-receipt-comments' }, p.comments) : null))) : null;

    const paySummary = h('p', { class: 'pay-summary', 'aria-live': 'polite' });
    const stepsLabel = h('p', { class: 'steps-label' });
    const stepsList = h('div', { class: 'card-group step-list' });

    // Step names are positional, not something the admin types - the first is always the advance, then
    // "2nd payment", "3rd payment" and so on, so they shift on their own as steps are added or removed.
    function labelFor(index) {
      if (index === 0) return 'Advance';
      const n = index + 1;
      const suffix = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th';
      return `${n}${suffix} payment`;
    }

    // In-memory working copy - each row's own sheet edits this, then PATCHes the whole array straight
    // away (there's no separate "save the timeline" step anymore, see openStepSheet).
    let steps = (P.payments.length ? P.payments : []).map((p) => ({ ...p }));

    // What actually goes to the server: the position tag is always there as a fallback, the milestone
    // (if any) is the admin's own description of what the step is tied to.
    function toPayload(arr) {
      return arr.map((s, i) => ({
        label: (s.label || '').trim() || labelFor(i),
        amount: s.amount === '' || s.amount == null ? 0 : s.amount,
        mode: s.mode || '',
        paid_date: s.paid_date || null,
        comments: (s.comments || '').trim(),
      }));
    }

    function recalc() {
      const rows = toPayload(steps);
      const scheduled = rows.reduce((sum, p) => sum + toNumber(p.amount), 0);
      // What's actually been paid, not just scheduled - a future step can sit there unpaid.
      const paidSoFar = rows.reduce((sum, p) => sum + (p.paid_date ? toNumber(p.amount) : 0), 0);
      // The advance is always the first step, by position - not by matching what its milestone says.
      const advanceAmt = rows.length ? toNumber(rows[0].amount) : 0;
      ovNegotiated.textContent = netValue === null ? '—' : money(netValue, cur);
      ovAdvance.textContent = rows.length ? money(advanceAmt, cur) : '—';
      ovRemaining.textContent = netValue === null ? '—' : money(netValue - paidSoFar, cur);

      paySummary.className = 'pay-summary';
      if (!rows.length) paySummary.textContent = '';
      else if (netValue === null) paySummary.textContent = `Scheduled: ${money(scheduled, cur)}`;
      else if (scheduled > netValue) { paySummary.textContent = `Scheduled ${money(scheduled, cur)} is more than the net amount ${money(netValue, cur)}`; paySummary.classList.add('bad'); }
      else if (scheduled === netValue) { paySummary.textContent = `All ${money(netValue, cur)} is scheduled`; paySummary.classList.add('good'); }
      else paySummary.textContent = `Scheduled ${money(scheduled, cur)} of ${money(netValue, cur)}. ${money(netValue - scheduled, cur)} is not scheduled yet.`;
    }

    // PATCHes the whole array (the schedule has always been saved as one list, not per-step rows on the
    // server) and reconciles the in-memory copy with whatever the server actually stored.
    async function persistSteps(next) {
      const saved = await api(`/api/projects/${P.id}`, { method: 'PATCH', body: { payments: toPayload(next) } });
      steps = saved.project.payments.map((p) => ({ ...p }));
      renderStepsList();
      recalc();
    }

    function renderStepsList() {
      stepsLabel.textContent = `Payments · ${steps.length}`;
      clear(stepsList);
      steps.forEach((s, i) => {
        const paid = !!s.paid_date;
        const circle = paid
          ? h('span', { class: 'step-circle paid', 'aria-hidden': 'true' }, '✓')
          : h('span', { class: 'step-circle', 'aria-hidden': 'true' }, String(i + 1));
        const title = (s.label || '').trim() || labelFor(i);
        const subParts = paid
          ? [`Paid ${fmtDate(s.paid_date)}`, s.mode || null].filter(Boolean)
          : ['Not paid yet'];
        let sub = subParts.join(' · ');
        if (s.comments) sub += ' · note';
        stepsList.append(h('button', {
          type: 'button', class: 'step-row', 'aria-label': `${title}, ${money(toNumber(s.amount), cur)}, ${paid ? 'paid' : 'not paid'}`,
          onclick: () => openStepSheet(i),
        },
          circle,
          h('span', { class: 'step-main' }, h('span', { class: 'step-title' }, title), h('span', { class: 'step-sub' }, sub)),
          h('span', { class: 'step-amount' }, money(toNumber(s.amount), cur))));
      });
      stepsList.append(h('button', {
        type: 'button', class: 'step-row step-add',
        onclick: () => openStepSheet(steps.length),
      },
        h('span', { class: 'step-circle dashed', 'aria-hidden': 'true' }, '+'),
        h('span', { class: 'step-main' }, h('span', { class: 'step-title' }, '+ Add payment'))));
    }

    // One step's own sheet - add (index === steps.length) or edit. Saves and deletes both PATCH the
    // whole array immediately; there's nothing left to do from the list screen itself.
    function openStepSheet(index) {
      const isNew = index === steps.length;
      const current = isNew ? { label: '', amount: '', mode: '', paid_date: null, comments: '' } : steps[index];
      const trigger = document.activeElement;

      const overlay = h('div', { class: 'overlay' });
      const scroll = h('div', { class: 'drawer-scroll' });
      const foot = h('div', { class: 'drawer-foot' });
      const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });

      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); finish(); return; }
        if (e.key !== 'Tab') return;
        const focusables = [...drawer.querySelectorAll('button, input, select, textarea')].filter((el) => !el.disabled && el.offsetParent !== null);
        if (!focusables.length) return;
        const first = focusables[0], last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
      const finish = closeOnBack(() => {
        window.removeEventListener('keydown', onKey, true);
        overlay.remove();
        drawer.remove();
        document.body.classList.remove('locked');
        if (trigger && trigger.isConnected) trigger.focus();
      });
      overlay.onclick = () => finish();
      const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
      closeX.onclick = () => finish();

      const milestoneInput = h('input', { type: 'text', maxlength: 120, value: current.label || '' });
      const amountInput = h('input', {
        type: 'number', id: 'f-amount', min: '0', step: 'any', inputmode: 'decimal', value: current.amount ?? '',
        'aria-describedby': 'err-amount',
      });
      const chips = h('div', { class: 'step-chips' });
      function renderChips() {
        clear(chips);
        if (netValue === null) return;
        const quarter = Math.round(netValue * 0.25 * 100) / 100;
        chips.append(h('button', {
          type: 'button', class: 'btn small',
          onclick: () => { amountInput.value = quarter; amountInput.dispatchEvent(new Event('input', { bubbles: true })); },
        }, '25% of net'));
        const otherTotal = steps.reduce((sum, s, i) => (i === index ? sum : sum + toNumber(s.amount)), 0);
        const rest = netValue - otherTotal;
        if (rest > 0) {
          chips.append(h('button', {
            type: 'button', class: 'btn small',
            onclick: () => { amountInput.value = rest; amountInput.dispatchEvent(new Event('input', { bubbles: true })); },
          }, `Rest · ${money(rest, cur)}`));
        }
      }
      renderChips();

      const modeSel = selectField(
        [{ value: '', label: 'Account' }, ...[...data.payment_modes, ...(current.mode && !data.payment_modes.includes(current.mode) ? [current.mode] : [])].map((m) => ({ value: m, label: m }))],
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
          label: milestoneInput.value, amount: amountInput.value, mode: modeSel.value,
          paid_date: paidDateInput.value || null, comments: noteTextarea.value,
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
          const sure = await confirm(`Remove ${(current.label || '').trim() || labelFor(index)}?`, { ok: 'Delete', danger: true, title: 'Delete payment' });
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
      const title = (current.label || '').trim() || labelFor(index);
      scroll.append(
        errorBox,
        field('label', 'Milestone', milestoneInput),
        h('div', { class: 'field' },
          h('label', { for: 'f-amount' }, 'Amount'),
          h('div', { class: 'amount-input-wrap' }, h('span', { class: 'amount-prefix', 'aria-hidden': 'true' }, cur), amountInput),
          chips,
          h('p', { class: 'err', id: 'err-amount', role: 'alert' })),
        h('div', { class: 'toggle-row' }, h('span', {}, 'Payment received'), paidToggle),
        modeField, dateFieldEl,
        noteToggleBtn, noteField);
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
      window.addEventListener('keydown', onKey, true);
      document.body.append(overlay, drawer);
      (isNew ? amountInput : milestoneInput).focus();
    }

    renderStepsList();

    // Bills raised on the client (kohal, 2026-12-20) - only the admin and the accountant get this part (see static/js/bills.js).
    const billsSection = data.dashboard.can_see_bills ? h('section', { class: 'p-section bills-section' }) : null;

    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'payments', data.dashboard.can_see_progress),
      h('section', { class: 'p-section' },
        h('h3', {}, 'Payment timeline'),
        payOverview,
        payReceipts,
        h('p', { class: 'hint' }, 'Split the net amount into payments, each tied to its own site milestone.'),
        stepsLabel,
        stepsList,
        paySummary),
      billsSection));
    recalc();
    if (billsSection) window.ProjectBills.render(billsSection, P, cur, payOverview);
    window.scrollTo(0, 0);
  }

  /* ---------- Expense: expenses entered by hand, daily wages and fooding (computed) + Commission - kohal, 2026-10-20: "we go
     to calculating the worker expense for each project... this should show on the expense subtab in
     projects. it should also have commission part which we implemented there. u can remove the commission
     from payment and move that to expense tab". */

  function renderExpense(data) {
    const P = data.project;
    const c = data.client;
    const cur = data.currency;
    const wages = data.wage_expenses || [];
    const fooding = data.fooding_expenses || [];
    const reload = async () => renderExpense(await api(`/api/projects/${P.id}`));

    // kohal, 2026-10-21: "in expense tab of project, there should be total material cost, total daily
    // wages cost should be shown" - same quick-glance summary the Payment tab opens with.
    const expOverview = h('div', { class: 'pay-overview' },
      h('dl', { class: 'pay-overview-grid' },
        h('dt', {}, 'Total material cost'), h('dd', {}, money(data.total_material_cost, cur)),
        h('dt', {}, 'Total daily wages'), h('dd', {}, money(data.total_wage_expense, cur)),
        h('dt', {}, 'Total fooding'), h('dd', {}, money(data.total_fooding_expense, cur)),
        h('dt', {}, 'Total other expenses'), h('dd', {}, money(data.total_tally_expense, cur)),
        h('dt', {}, 'Total commission'), h('dd', {}, money(data.total_commission, cur)),
        h('dt', { class: 'is-total' }, 'Total expense cost'), h('dd', { class: 'is-total' }, money(data.total_cost, cur))));

    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'expense', data.dashboard.can_see_progress),
      expOverview,
      ...[waitingSection(data, reload)].filter(Boolean),
      tallySection(data, reload),
      h('section', { class: 'p-section' },
        h('div', { class: 'p-section-head' },
          h('h3', {}, 'Daily wages'),
          wages.length ? h('span', { class: 'p-code' }, money(data.total_wage_expense, cur)) : null),
        wages.length
          ? h('ul', { class: 'card-group' }, wages.map((w) => h('li', { class: 'p-row' },
              h('span', { class: 'p-main' },
                h('span', { class: 'row-title' }, w.worker_name),
                h('span', { class: 'row-sub' }, `${plural(w.days, 'day', 'days')} checked in × ${money(w.wage_amount, cur)}`)),
              h('span', { class: 'row-value' }, money(w.amount, cur)))))
          : h('p', { class: 'hint' }, 'No daily-wage worker has checked in here yet.')),
      // Fooding by attendance (kohal, 2026-12-16): a day's food goes to one project, the first checked into that day.
      h('section', { class: 'p-section' },
        h('div', { class: 'p-section-head' },
          h('h3', {}, 'Fooding'),
          fooding.length ? h('span', { class: 'p-code' }, money(data.total_fooding_expense, cur)) : null),
        fooding.length
          ? h('ul', { class: 'card-group' }, fooding.map((f) => h('li', { class: 'p-row' },
              h('span', { class: 'p-main' },
                h('span', { class: 'row-title' }, f.worker_name),
                h('span', { class: 'row-sub' }, `${plural(f.days, 'day', 'days')} × ${money(f.daily_amount, cur)}`)),
              h('span', { class: 'row-value' }, money(f.amount, cur)))))
          : h('p', { class: 'hint' }, 'No fooding counted here yet.')),
      commissionSection(data, reload)));
    window.scrollTo(0, 0);
  }

  /* ---------- Commission: a cut of the negotiated amount, paid to the Project manager Chandrapur role
     (kohal, 2026-10-18: "the person assigned to this role gets commission on the negotiated amount of the
     project... what percentage of commission was given to whom and that should go towards project expense").
     Lives on the Expense tab (see renderExpense above), alongside Daily wages - site food is meant to join
     it later too (see ProjectExpense's own docstring), while daily wages stays computed, not entered here.
     The rupee amount shown is whatever the server computed and stored at save time (see
     app/projects.py's add_expense/update_expense) - this UI is read-only about that math. */

  // Where money came from: a bank account, or the allocated cash of whoever paid it (app/project_cash.py).
  const paidFrom = (part) => (part.cash_from ? `from ${part.cash_from}\u2019s cash` : `from ${part.payment_account}`);

  // For anyone but the admin, in place of the account box (kohal, 2026-12-16).
  function cashHint(data) {
    return h('p', { class: 'hint' }, data.my_cash === null || data.my_cash === undefined
      ? 'This comes out of your allocated cash, and no cash has been given to you yet.'
      : `Comes out of your cash (${money(data.my_cash, data.currency)} left) once the admin approves it.`);
  }

  // What is waiting on the admin for this project - nothing below counts it until approved.
  async function decideExpense(entry, action, cur, reload) {
    if (action === 'reject' && !await confirm(`Reject this ${money(entry.amount, cur)} expense? Nothing has come off ${entry.worker_name}\u2019s cash, and it will not be added to the project.`,
      { ok: 'Reject', danger: true, title: 'Reject expense' })) return;
    try {
      await api(`/api/cash-purchases/${entry.id}/${action}`, { method: 'POST' });
      toast(action === 'approve' ? 'Approved' : 'Rejected');
      const at = window.scrollY;
      await reload();
      window.scrollTo(0, at);          // stay at the list, to do the next one
    } catch (err) { toast(err.message, true); }
  }

  function waitingSection(data, reload) {
    const rows = data.waiting_expenses || [];
    if (!rows.length) return null;
    return h('section', { class: 'p-section' },
      h('h3', {}, 'Waiting for approval'),
      h('ul', { class: 'card-group' }, rows.map((w) => h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, w.material_name),
          h('span', { class: 'row-sub' }, [fmtDate(w.entry_date), `${w.worker_name}\u2019s cash`, w.paid_to ? `Paid to ${w.paid_to}` : null, w.note || null].filter(Boolean).join(' \u00b7 ')),
          data.is_admin ? h('span', { class: 'approval-actions' },
            h('button', { class: 'btn small primary', type: 'button', onclick: () => decideExpense(w, 'approve', data.currency, reload) }, 'Approve'),
            h('button', { class: 'btn small', type: 'button', onclick: () => decideExpense(w, 'reject', data.currency, reload) }, 'Reject')) : null),
        h('span', { class: 'row-value' }, money(w.amount, data.currency))))));
  }

  function commissionSection(data, reload) {
    const P = data.project;
    const cur = data.currency;
    const rows = (data.expenses || []).filter((e) => e.kind === 'commission');

    // A commission is the total agreed, paid out in parts (kohal, 2026-11-08: "commission can be paid in parts to one person"):
    // each part shows under it with its date and account, and what is still owed.
    function partLine(e, p) {
      return h('span', { class: 'row-sub comm-part' },
        `${money(p.amount, cur)} paid ${fmtDate(p.paid_date)} · ${p.cash_from ? `${p.cash_from}\u2019s cash` : p.payment_account}${p.note ? ` · ${p.note}` : ''} `,
        data.is_admin ? h('button', { type: 'button', class: 'link-btn', onclick: () => deletePart(P.id, e.id, p, reload, cur) }, 'Remove') : null);
    }

    function expenseRow(e) {
      const status = e.remaining <= 0 ? 'Fully paid' : e.paid ? `Paid ${money(e.paid, cur)} · ${money(e.remaining, cur)} left` : 'Not paid yet';
      return h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, e.worker_name || 'Removed person'),
          h('span', { class: 'row-sub' }, [status, e.waiting ? `${money(e.waiting, cur)} waiting for approval` : null, fmtDate(e.entry_date), e.note || null].filter(Boolean).join(' · ')),
          ...(e.payments || []).map((p) => partLine(e, p)),
          h('span', { class: 'bill-links' },
            e.remaining - (data.is_admin ? 0 : e.waiting) > 0 ? h('button', { type: 'button', class: 'link-btn', onclick: () => openPartSheet(data, e, reload) }, 'Pay a part') : null,
            h('button', { type: 'button', class: 'link-btn', onclick: () => openExpenseSheet(data, e, reload) }, 'Edit'),
            e.payments && e.payments.length ? null : h('button', { type: 'button', class: 'link-btn', onclick: () => deleteExpense(P.id, e.id, reload) }, 'Delete'))),
        h('span', { class: 'row-value' }, money(e.amount, cur)));
    }

    return h('section', { class: 'p-section' },
      h('div', { class: 'p-section-head' },
        h('h3', {}, 'Commission'),
        h('button', { class: 'btn small', type: 'button', onclick: () => openExpenseSheet(data, null, reload) }, '+ Add commission')),
      rows.length
        ? h('ul', { class: 'card-group' }, rows.map(expenseRow))
        : h('p', { class: 'hint' }, 'No commission recorded yet.'),
      rows.length ? h('p', { class: 'pay-summary' }, `Total commission: ${money(data.total_commission, cur)}`) : null);
  }

  /* ---------- Expenses entered by hand (kohal, 2026-11-14, on every project since 2026-12-16): which kind (transportation, travelling,
     core cutting, misc), what it was for, who it was paid to, how much, the day, and - when picked - the account it came from, which makes it
     a debit there in Accounts. app/projects.py add_tally_expense. */

  function tallySection(data, reload) {
    const P = data.project;
    const cur = data.currency;
    const rows = (data.expenses || []).filter((e) => e.kind === 'expense');
    const canAdd = !!data.can_add_expenses;               // the admin, the accountant and a project manager

    function tallyRow(e) {
      const part = (e.payments || [])[0];
      return h('li', { class: 'p-row' },
        h('span', { class: 'p-main' },
          h('span', { class: 'row-title' }, e.category || e.note),
          h('span', { class: 'row-sub' }, [e.category ? e.note || null : null, e.person_name ? `Paid to ${e.person_name}` : null, fmtDate(e.entry_date), e.cash_from ? `from ${e.cash_from}\u2019s cash` : part ? paidFrom(part) : 'Not from an account'].filter(Boolean).join(' · ')),
          data.is_admin ? h('span', { class: 'bill-links' },
            h('button', { type: 'button', class: 'link-btn', onclick: () => openTallySheet(data, e, reload) }, 'Edit'),
            h('button', { type: 'button', class: 'link-btn', onclick: () => deleteTally(P.id, e, reload, cur) }, 'Delete')) : null),
        h('span', { class: 'row-value' }, money(e.amount, cur)));
    }

    return h('section', { class: 'p-section' },
      h('div', { class: 'p-section-head' },
        h('h3', {}, 'Expenses'),
        canAdd ? h('button', { class: 'btn small', type: 'button', onclick: () => openTallySheet(data, null, reload) }, '+ Add expense') : null),
      rows.length
        ? h('ul', { class: 'card-group' }, rows.map(tallyRow))
        : h('p', { class: 'hint' }, 'No expenses added yet.'),
      rows.length ? h('p', { class: 'pay-summary' }, `Total expenses: ${money(data.total_tally_expense, cur)}`) : null);
  }

  function openTallySheet(data, expense, reload) {
    const projectId = data.project.id;
    const categories = data.expense_categories || [];
    const accounts = data.payment_accounts || [];
    const isNew = !expense;
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const categorySel = selectField(categories.map((c) => ({ value: c, label: c })), expense ? expense.category : '', { title: 'Category', placeholder: 'Choose a category' });
    const noteInput = h('input', { type: 'text', maxlength: 300, autocomplete: 'off', placeholder: 'e.g. Cores for the hydrant line', value: expense ? expense.note : '' });
    const paidTo = h('input', { type: 'text', maxlength: 120, autocomplete: 'off', placeholder: 'Optional', value: expense ? expense.person_name : '' });
    const amountInput = h('input', { type: 'number', min: '1', step: 'any', inputmode: 'decimal', value: expense ? expense.amount : '' });
    const dateInput = dateField(expense ? expense.entry_date : todayIsoLocal(), { placeholder: 'Date', clearable: false });
    const part = expense && (expense.payments || [])[0];
    const accountSel = selectField([{ value: '', label: 'Not from an account' }, ...accounts.map((a) => ({ value: a, label: a }))],
      part ? part.payment_account : '', { title: 'Paid from', placeholder: 'Not from an account' });

    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, isNew ? 'Add expense' : 'Save');
    const form = h('form', { novalidate: true },
      field('category', 'Category', categorySel),
      field('note', 'What was it for', noteInput, { hint: 'Needed for Misc expenses.' }),
      field('amount', 'Amount', amountInput),
      field('person_name', 'Paid to', paidTo),
      field('entry_date', 'Date', dateInput),
      !data.is_admin ? cashHint(data)
        : expense && expense.cash_from ? h('p', { class: 'hint' }, `Paid from ${expense.cash_from}\u2019s cash; a change to the amount changes their balance too.`)
        : window.LD.withBalance(field('payment_account', 'Paid from', accountSel, { hint: 'Pick an account and it comes off that account in Accounts. Leave it if you only want it on this tally.' }), accountSel),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    form.onsubmit = async (e) => {
      e.preventDefault();
      saveBtn.disabled = true;
      errEl.textContent = '';
      showFieldErrors(form, {});
      const body = { category: categorySel.value, note: noteInput.value, person_name: paidTo.value, amount: amountInput.value, entry_date: dateInput.value, payment_account: data.is_admin ? accountSel.value : '' };
      try {
        if (isNew) await api(`/api/projects/${projectId}/tally-expenses`, { method: 'POST', body });
        else await api(`/api/projects/${projectId}/tally-expenses/${expense.id}`, { method: 'PATCH', body });
        finish();
        toast(!data.is_admin ? 'Sent for approval' : isNew ? 'Expense added' : 'Expense updated');
        await reload();
      } catch (err) {
        if (err.fields) showFieldErrors(form, err.fields); else errEl.textContent = err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': isNew ? 'Add expense' : 'Edit expense' },
      h('h2', {}, isNew ? 'Add expense' : 'Edit expense'), form));
    document.body.append(overlay);
  }

  async function deleteTally(projectId, expense, reload, cur) {
    const part = (expense.payments || [])[0];
    const back = expense.cash_from ? ` The money goes back to ${expense.cash_from}\u2019s cash.` : part ? ` The money goes back to ${part.payment_account} in Accounts.` : '';
    const ok = await confirm(`Remove the ${money(expense.amount, cur)} expense "${expense.category || expense.note}"?${back}`,
      { ok: 'Delete', danger: true, title: 'Delete expense' });
    if (!ok) return;
    try {
      await api(`/api/projects/${projectId}/tally-expenses/${expense.id}`, { method: 'DELETE' });
      toast('Expense removed');
      await reload();
    } catch (err) { toast(err.message, true); }
  }

  function openExpenseSheet(data, expense, reload) {
    const projectId = data.project.id;
    const cur = data.currency;
    const workers = data.commission_workers || [];
    const accounts = data.payment_accounts || [];
    const isNew = !expense;
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    // A name, typed in (kohal, 2026-11-09: "the person should be a text name and not a drop down. commission can be any person outside
    // org as well") - employees are suggested while typing; picking one keeps it on their own commission total.
    const people = workers.map((w) => ({ value: String(w.id), label: w.name }));
    const givenTo = searchAddField(people, expense ? (expense.worker_id ? String(expense.worker_id) : expense.person_name) : '',
      { placeholder: 'Type a name', maxlength: 120 });
    const typedName = () => givenTo.querySelector('input').value.trim();
    // A rupee amount (kohal, 2026-11-08: "for Commission, have amount instead of percentage field") - the total agreed.
    const amountInput = h('input', { type: 'number', min: '1', step: 'any', inputmode: 'decimal', value: expense ? expense.amount : '' });
    const dateInput = dateField(expense ? expense.entry_date : todayIsoLocal(), { placeholder: 'Date' });
    const noteInput = h('input', { type: 'text', maxlength: 2000, autocomplete: 'off', value: expense ? (expense.note || '') : '' });
    // Part of it paid right away, and the account it comes from (kohal, 2026-11-11: "add the account selection field back") - new
    // commissions only; later parts go through "Pay a part". Paid on the date above.
    const paidNowInput = h('input', { type: 'number', min: '0', step: 'any', inputmode: 'decimal', placeholder: 'Optional' });
    const accountSel = selectField(accounts, '', { title: 'Paid from', placeholder: 'Choose an account' });

    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, isNew ? 'Add' : 'Save');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      errEl.textContent = '';
      const body = {
        worker_id: givenTo.item && givenTo.item.label === typedName() ? Number(givenTo.item.value) : null,
        person_name: typedName(), amount: amountInput.value,
        entry_date: dateInput.value, note: noteInput.value,
      };
      if (isNew) Object.assign(body, { paid_now: paidNowInput.value, payment_account: data.is_admin ? accountSel.value : '' });
      try {
        if (isNew) await api(`/api/projects/${projectId}/expenses`, { method: 'POST', body });
        else await api(`/api/projects/${projectId}/expenses/${expense.id}`, { method: 'PATCH', body });
        finish();
        toast(isNew ? 'Commission added' : 'Commission updated');
        await reload();
      } catch (err) {
        errEl.textContent = (err.fields && Object.values(err.fields)[0]) || err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
      h('h2', {}, isNew ? 'Add commission' : 'Edit commission'),
      field('person_name', 'Given to', givenTo),
      field('amount', 'Commission amount', amountInput),
      expense && expense.paid ? h('p', { class: 'hint' }, `${money(expense.paid, cur)} of it has been paid already.`) : null,
      field('entry_date', 'Date', dateInput),
      isNew ? field('paid_now', 'Paid now', paidNowInput, { hint: data.is_admin ? 'If part of it is paid today, say how much and from which account - it comes off that account in Accounts.' : 'If you paid part of it today, say how much.' }) : null,
      isNew ? (data.is_admin ? window.LD.withBalance(field('payment_account', 'Paid from', accountSel), accountSel) : cashHint(data)) : null,
      field('note', 'Note', noteInput),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn)));
    document.body.append(overlay);
    amountInput.focus();
  }

  // One part of a commission paid out, and the account it came from (shows as a debit there in Accounts).
  function openPartSheet(data, expense, reload) {
    const projectId = data.project.id;
    const cur = data.currency;
    const accounts = data.payment_accounts || [];
    const owed = data.is_admin ? expense.remaining : expense.remaining - expense.waiting;
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    const amountInput = h('input', { type: 'number', min: '1', step: 'any', inputmode: 'decimal', value: owed });
    const accountSel = selectField(accounts, '', { title: 'Paid from', placeholder: 'Choose an account' });
    const dateInput = dateField(todayIsoLocal(), { placeholder: 'Date', clearable: false });
    const noteInput = h('input', { type: 'text', maxlength: 300, autocomplete: 'off', placeholder: 'Optional' });
    const errEl = h('p', { class: 'err', role: 'alert' });
    const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
    const saveBtn = h('button', { class: 'btn primary', type: 'button' }, 'Save payment');
    const finish = closeOnBack(() => overlay.remove());
    overlay.onclick = (e) => { if (e.target === overlay) finish(); };
    cancelBtn.onclick = () => finish();
    saveBtn.onclick = async () => {
      saveBtn.disabled = true;
      errEl.textContent = '';
      try {
        await api(`/api/projects/${projectId}/expenses/${expense.id}/payments`, { method: 'POST', body: {
          amount: amountInput.value, payment_account: data.is_admin ? accountSel.value : '', paid_date: dateInput.value, note: noteInput.value } });
        finish();
        toast(data.is_admin ? 'Commission payment saved' : 'Sent for approval');
        await reload();
      } catch (err) {
        errEl.textContent = (err.fields && Object.values(err.fields)[0]) || err.message;
        saveBtn.disabled = false;
      }
    };
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true' },
      h('h2', {}, `Pay ${expense.worker_name || 'commission'}`),
      h('p', { class: 'hint sheet-lead' }, `${money(expense.remaining, cur)} still owed of ${money(expense.amount, cur)}.`),
      field('amount', 'Amount paid', amountInput),
      data.is_admin ? window.LD.withBalance(field('payment_account', 'Paid from', accountSel), accountSel) : cashHint(data),
      field('paid_date', 'Date', dateInput),
      field('note', 'Note', noteInput),
      errEl,
      h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn)));
    document.body.append(overlay);
    amountInput.focus();
  }

  async function deletePart(projectId, expenseId, part, reload, cur) {
    const back = part.cash_from ? `The money goes back to ${part.cash_from}\u2019s cash.` : `It also comes off ${part.payment_account} in Accounts.`;
    if (!await confirm(`Remove the ${money(part.amount, cur)} payment of ${fmtDate(part.paid_date)}? ${back}`,
      { ok: 'Remove', danger: true, title: 'Remove payment' })) return;
    try {
      await api(`/api/projects/${projectId}/expenses/${expenseId}/payments/${part.id}`, { method: 'DELETE' });
      toast('Payment removed');
      await reload();
    } catch (err) { toast(err.message, true); }
  }

  async function deleteExpense(projectId, expenseId, reload) {
    const ok = await confirm('Remove this commission entry?', { ok: 'Delete', danger: true, title: 'Delete commission' });
    if (!ok) return;
    try {
      await api(`/api/projects/${projectId}/expenses/${expenseId}`, { method: 'DELETE' });
      toast('Commission removed');
      await reload();
    } catch (err) { toast(err.message, true); }
  }

  function renderDetails(data) {
    const P = data.project;
    const c = data.client;
    const text = (type, value, extra = {}) => h('input', { type, value: value ?? '', ...extra });

    const siteName = text('text', P.site_name || P.title, { maxlength: 160, autocomplete: 'off' });
    const statusSel = selectField(
      data.statuses.map((s) => ({ value: s, label: STATUS[s][0] })), P.status, { title: 'Status' });
    const woNo = text('text', P.work_order_no, { maxlength: 60, autocomplete: 'off' });
    const woDate = dateField(P.work_order_date);
    const startDate = dateField(P.start_date);
    const days = text('number', P.completion_days, { min: '0', step: '1', inputmode: 'numeric' });
    const managerSel = data.can_assign_manager
      ? selectField(
        [{ value: '', label: 'Not assigned' }, ...data.managers.map((m) => ({ value: m.code, label: m.name }))],
        P.manager_code || '', { title: 'Manager', placeholder: 'Not assigned' })
      : null;

    // A project another team runs and the admin only pays for (kohal, 2026-11-14): material requests and returns go off, and the Expense tab
    // takes plain expenses. Admin only, and not for an adhoc order, which is built on requesting material.
    const othersInput = h('input', { type: 'checkbox', checked: !!P.managed_by_others });
    const othersSwitch = h('label', { class: 'switch' },
      othersInput, h('span', { class: 'switch-track', 'aria-hidden': 'true' }), h('span', { class: 'switch-thumb', 'aria-hidden': 'true' }));
    const canSetOthers = data.dashboard.can_close && !P.is_adhoc;

    const finish = h('p', { class: 'hint', 'aria-live': 'polite' });
    function recalcFinish() {
      if (startDate.value && days.value !== '') {
        const [y, m, d] = startDate.value.split('-').map(Number);
        const end = new Date(Date.UTC(y, m - 1, d + toNumber(days.value)));
        finish.textContent = `Expected completion: ${fmtDate(end.toISOString().slice(0, 10))}`;
      } else finish.textContent = 'Add a start date and completion period to see the expected completion date.';
    }

    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Save details');
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        const body = {
          site_name: siteName.value, status: statusSel.value, work_order_no: woNo.value, work_order_date: woDate.value,
          start_date: startDate.value, completion_days: days.value,
        };
        if (managerSel) body.manager_code = managerSel.value;
        if (canSetOthers) body.managed_by_others = othersInput.checked;
        try {
          await api(`/api/projects/${P.id}`, { method: 'PATCH', body });
          toast('Project details saved');
          window.location.hash = `#p${P.id}`;
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          const first = showFieldErrors(form, err.fields);
          (first || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      h('section', { class: 'p-section' },
        h('h3', {}, 'Project'),
        h('div', { class: 'form-grid' },
          field('site_name', 'Site name', siteName, { wide: true }),
          field('status', 'Status', statusSel),
          managerSel ? field('manager_code', 'Project manager', managerSel) : null),
        canSetOthers ? h('div', { class: 'toggle-row' }, h('span', {}, 'Run by another team?'), othersSwitch) : null,
        canSetOthers ? h('p', { class: 'hint' }, 'Switch on for a project another team looks after and you only pay for. Material requests and returns are turned off.') : null),
      h('section', { class: 'p-section' },
        h('h3', {}, 'Work order'),
        h('div', { class: 'form-grid' },
          field('work_order_no', 'Work order number', woNo),
          field('work_order_date', 'Work order date', woDate),
          field('start_date', 'Approx. start date', startDate),
          field('completion_days', 'Completion period (days)', days)),
        finish),
      h('div', { class: 'form-actions' }, saveBtn));

    form.addEventListener('input', recalcFinish);

    // The work order (BOQ) and purchase order (kohal, 2026-10-26: "work order (BOQ) and purchase order
    // upload option for existing projects") - each goes up the moment a file is picked, so they sit outside
    // the Save details form and rebuild only their own rows afterwards, not the fields being edited above.
    const paperList = h('div', { class: 'doc-list' });
    function renderPapers() {
      clear(paperList).append(...data.attachment_types.map(([key, label]) => documentRow(P, key, label, (saved) => {
        P.documents = saved.project.documents;
        renderPapers();
      })));
    }
    renderPapers();
    const papers = h('section', { class: 'p-section' }, h('h3', {}, 'Work order & purchase order'), paperList);

    const site = [P.site_address, P.site_city, P.site_district, P.site_state].filter(Boolean).join(', ');
    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'details', data.dashboard.can_see_progress),
      h('section', { class: 'p-client' },
        h('div', {},
          h('span', { class: 'p-label' }, 'Client'),
          canOpenClients ? h('a', { class: 'p-client-name', href: `/clients#c${c.id}` }, c.name) : h('span', { class: 'p-client-name' }, c.name)),
        c.phone ? h('a', { class: 'btn small', href: `tel:${c.phone.replace(/[^\d+]/g, '')}` }, 'Call') : null,
        // The client's own GST number (kohal, 2026-12-22), set on the client; without one, a way to go and add it.
        c.gst_no ? h('p', { class: 'hint' }, `Client GST no.: ${c.gst_no}`)
          : h('p', { class: 'hint' }, 'Client GST no. not added yet. ', canOpenClients ? h('a', { href: `/clients#c${c.id}/edit` }, 'Add it') : null),
        site ? h('p', { class: 'hint' }, `Site: ${site}${P.site_pincode ? ` - ${P.site_pincode}` : ''}`) : null),
      form, papers));
    recalcFinish();
    window.scrollTo(0, 0);
  }

  function renderAttendance(data) {
    const P = data.project;
    const D = data.dashboard;
    const c = data.client;
    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'attendance', D.can_see_progress),
      h('section', { class: 'p-section' },
        h('div', { class: 'p-section-head' },
          h('h3', {}, 'Attendance on this site'),
          D.team.length ? h('span', { class: 'p-code' }, plural(D.team.length, 'person', 'people')) : null),
        teamList(D))));
    window.scrollTo(0, 0);
  }

  // Admin-only here (kohal, 2026-10-22: "a new subtab in projects called progress... visible only to
  // admin and client role") - a client's own read-only mirror of this is entirely separate, see
  // app/client_portal.py/app/static/js/client_portal.js, not reached through this tab bar at all.
  //
  // The fixed installation checklist (app/constants.py's PROJECT_STAGES, merged per-project server-side
  // by Project.stage_rows) - one stage worked on at a time, same wizard shape as a lead's own stage steps
  // (app.js's finishedStepRow/currentStepCard/upcomingStepRow/leadProgress, reusing the same CSS classes
  // here) - "only when mark done of current stage then only goto next stage" (kohal, 2026-10-22). Admin
  // sets the planned day count, pauses with a reason when work stalls, adds photos, and marks it done -
  // all only on the one stage currently in progress (data.current_stage_key); a finished stage collapses
  // to a tap-to-expand summary, an upcoming one is a locked placeholder. Every write comes back with the
  // full project detail payload, same "re-render from what the server sent back" pattern as the rest of
  // this page.

  function openPauseSheet(P, stage, reasons, onPaused) {
    const overlay = h('div', { class: 'overlay' });
    const finish = closeOnBack(() => { overlay.remove(); drawer.remove(); });
    const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
    closeX.onclick = () => finish();
    overlay.onclick = () => finish();

    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    let chosen = '';
    const noteInput = h('textarea', { rows: 2, placeholder: 'What happened?' });
    const noteField = h('div', { class: 'field', hidden: true }, h('label', {}, 'Details'), noteInput);
    const options = h('div', { class: 'quick-dates' });
    reasons.forEach(([key, label]) => {
      const btn = h('button', { type: 'button', class: 'btn small' }, label);
      btn.onclick = () => {
        chosen = key;
        [...options.children].forEach((b) => b.classList.remove('primary'));
        btn.classList.add('primary');
        noteField.hidden = key !== 'other';
      };
      options.append(btn);
    });
    const pauseBtn = h('button', { class: 'btn danger primary', type: 'button' }, 'Pause stage');
    pauseBtn.onclick = async () => {
      errorBox.hidden = true;
      if (!chosen) { errorBox.textContent = 'Choose a reason'; errorBox.hidden = false; return; }
      pauseBtn.disabled = true;
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}/pause`,
          { method: 'POST', body: { reason: chosen, note: noteInput.value } });
        finish();
        onPaused(updated);
      } catch (err) {
        errorBox.textContent = err.message;
        errorBox.hidden = false;
        pauseBtn.disabled = false;
      }
    };

    const drawer = h('div', { class: 'drawer' },
      h('div', { class: 'drawer-head' },
        h('div', { class: 'sheet-handle', 'aria-hidden': 'true' }),
        h('div', { class: 'drawer-head-row' },
          h('div', { class: 'drawer-titles' }, h('h2', {}, 'Pause stage'), h('p', { class: 'drawer-sub' }, stage.label)),
          closeX)),
      h('div', { class: 'drawer-scroll' },
        errorBox,
        h('div', { class: 'field' }, h('label', {}, 'Reason'), options),
        noteField),
      h('div', { class: 'drawer-foot' }, pauseBtn));
    document.body.append(overlay, drawer);
  }

  // The tap-to-expand sheet for an already-finished stage - read-only (days, when it was done, its
  // photos), same idea as a lead's own finishedStepRow.
  function openFinishedStageSheet(stage) {
    const overlay = h('div', { class: 'overlay' });
    const finish = closeOnBack(() => { overlay.remove(); drawer.remove(); });
    const closeX = h('button', { class: 'icon-x', type: 'button', 'aria-label': 'Close' }, '×');
    closeX.onclick = () => finish();
    overlay.onclick = () => finish();
    const photoGrid = stage.photos.length
      ? h('div', { class: 'photo-grid' }, stage.photos.map((p) => h('div', { class: 'photo-thumb' },
          h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, h('img', { src: p.url, alt: 'Progress photo' })))))
      : h('p', { class: 'hint' }, 'No photos were added.');
    const drawer = h('div', { class: 'drawer' },
      h('div', { class: 'drawer-head' },
        h('div', { class: 'sheet-handle', 'aria-hidden': 'true' }),
        h('div', { class: 'drawer-head-row' },
          h('div', { class: 'drawer-titles' }, h('h2', {}, stage.label),
            h('p', { class: 'drawer-sub' }, `Done ${longDate(new Date(stage.completed_at))}`)),
          closeX)),
      h('div', { class: 'drawer-scroll' },
        stage.days != null ? h('p', { class: 'hint' }, `Planned: ${stage.days} day${stage.days === 1 ? '' : 's'}`) : null,
        stage.remarks ? h('p', { class: 'hint' }, stage.remarks) : null,
        photoGrid));
    document.body.append(overlay, drawer);
  }

  function finishedStageRow(stage) {
    return h('button', { type: 'button', class: 'step-row', onclick: () => openFinishedStageSheet(stage) },
      h('span', { class: 'step-circle paid', 'aria-hidden': 'true' }, '✓'),
      h('span', { class: 'step-main' }, h('span', { class: 'step-title' }, stage.label)),
      h('span', { class: 'step-amount' }, shortDate(new Date(stage.completed_at))));
  }

  function upcomingStageRow(stage, idx) {
    return h('div', { class: 'upcoming-row' },
      h('span', { class: 'step-circle', 'aria-hidden': 'true' }, String(idx + 1)),
      h('span', { class: 'step-main' },
        h('span', { class: 'step-title' }, stage.label),
        stage.note ? h('span', { class: 'step-sub' }, stage.note) : null));
  }

  function currentStageCard(P, stage, idx, reasons, currency, onChanged) {
    const daysInput = h('input', {
      type: 'number', inputmode: 'numeric', min: 0, max: 365, class: 'stage-days-input',
      value: stage.days ?? '', placeholder: 'Days', 'aria-label': `Planned days for ${stage.label}`,
    });
    daysInput.onchange = async () => {
      const raw = daysInput.value.trim();
      if (raw !== '' && (!/^\d+$/.test(raw) || Number(raw) > 365)) { daysInput.value = stage.days ?? ''; return; }
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { days: raw === '' ? null : Number(raw) } });
        onChanged(updated);
      } catch (err) { toast(err.message, true); daysInput.value = stage.days ?? ''; }
    };

    const doneBlocked = stage.paused || (stage.payment_required && !stage.payment_received);
    const doneBtn = h('button', { class: 'btn small primary', type: 'button', disabled: doneBlocked }, 'Mark done');
    doneBtn.onclick = async () => {
      doneBtn.disabled = true;
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { done: true } });
        onChanged(updated);
      } catch (err) { toast(err.message, true); doneBtn.disabled = doneBlocked; }
    };

    const pauseBtn = h('button', { class: 'btn small', type: 'button' }, 'Pause');
    pauseBtn.onclick = () => openPauseSheet(P, stage, reasons, onChanged);
    const resumeBtn = h('button', { class: 'btn small', type: 'button' }, 'Resume');
    resumeBtn.onclick = async () => {
      resumeBtn.disabled = true;
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}/resume`, { method: 'POST' });
        onChanged(updated);
      } catch (err) { toast(err.message, true); resumeBtn.disabled = false; }
    };

    const photoGrid = h('div', { class: 'photo-grid' });
    stage.photos.forEach((p) => photoGrid.append(h('div', { class: 'photo-thumb' },
      h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, h('img', { src: p.url, alt: 'Progress photo' })),
      h('button', {
        class: 'icon-x', type: 'button', 'aria-label': 'Remove photo',
        onclick: async () => {
          try {
            const updated = await api(`/api/projects/${P.id}/stages/${stage.key}/photos/${p.id}`, { method: 'DELETE' });
            onChanged(updated);
          } catch (err) { toast(err.message, true); }
        },
      }, '×'))));

    const fileInput = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp', multiple: true, hidden: true });
    fileInput.onchange = async () => {
      if (!fileInput.files.length) return;
      const fd = new FormData();
      for (const f of fileInput.files) fd.append('photos', f);
      try {
        const res = await fetch(`/api/projects/${P.id}/stages/${stage.key}/photos`, { method: 'POST', body: fd, credentials: 'same-origin' });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body.error || 'Could not upload photo');
        onChanged(body);
      } catch (err) { toast(err.message, true); }
    };
    const addPhotoBtn = h('label', { class: 'link-btn' }, 'Add photos', fileInput);

    // A free note on this stage (kohal, 2026-10-22: "add note at each step") - saved on blur, same
    // "edit in place, save straight away" pattern as the days input just above.
    const remarksInput = h('textarea', { rows: 2, class: 'stage-remarks-input', placeholder: 'Add a note…', 'aria-label': `Note for ${stage.label}` });
    remarksInput.value = stage.remarks || '';
    remarksInput.onchange = async () => {
      const value = remarksInput.value.trim();
      if (value === (stage.remarks || '')) return;
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { remarks: value } });
        onChanged(updated);
      } catch (err) { toast(err.message, true); remarksInput.value = stage.remarks || ''; }
    };

    // An optional "pay before this stage can move on" gate (kohal, 2026-10-22: "give an option of adding
    // 'add sheduled payment' checkbox after every step. and only when that payment is marked as recived
    // it should move to next step, until then it should show please pay for the project to move to next
    // step"). Checking the box turns the gate on straight away (amount/due date can follow); unchecking
    // clears it and whatever's been set, same "edit in place, save straight away" pattern as everything
    // else on this card.
    const paymentCheckbox = h('input', { type: 'checkbox', id: `stage-payment-${idx}`, checked: stage.payment_required });
    paymentCheckbox.onchange = async () => {
      paymentCheckbox.disabled = true;
      try {
        const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { payment_required: paymentCheckbox.checked } });
        onChanged(updated);
      } catch (err) { toast(err.message, true); paymentCheckbox.checked = stage.payment_required; paymentCheckbox.disabled = false; }
    };
    const paymentToggle = h('label', { class: 'stage-payment-toggle' }, paymentCheckbox, 'Add scheduled payment');

    let paymentDetail = null;
    if (stage.payment_required) {
      const amountInput = h('input', {
        type: 'number', min: '0', step: 'any', inputmode: 'decimal', class: 'stage-payment-amount-input',
        value: stage.payment_amount ?? '', placeholder: `Amount (${currency})`, disabled: stage.payment_received,
        'aria-label': `Payment amount for ${stage.label}`,
      });
      amountInput.onchange = async () => {
        try {
          const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`,
            { method: 'PATCH', body: { payment_amount: amountInput.value === '' ? null : amountInput.value } });
          onChanged(updated);
        } catch (err) { toast(err.message, true); amountInput.value = stage.payment_amount ?? ''; }
      };
      const dueInput = dateField(stage.payment_due_date || '', { placeholder: 'Due date' });
      dueInput.disabled = stage.payment_received;
      dueInput.setAttribute('aria-label', `Payment due date for ${stage.label}`);
      dueInput.onchange = async () => {
        try {
          const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { payment_due_date: dueInput.value || null } });
          onChanged(updated);
        } catch (err) { toast(err.message, true); dueInput.value = stage.payment_due_date || ''; }
      };
      const receivedBtn = h('button', { class: 'btn small primary', type: 'button' }, 'Mark payment received');
      receivedBtn.onclick = async () => {
        receivedBtn.disabled = true;
        try {
          const updated = await api(`/api/projects/${P.id}/stages/${stage.key}`, { method: 'PATCH', body: { payment_received: true } });
          onChanged(updated);
        } catch (err) { toast(err.message, true); receivedBtn.disabled = false; }
      };
      paymentDetail = h('div', { class: 'stage-payment-detail' },
        h('div', { class: 'stage-row-controls' },
          h('label', { class: 'stage-days-field' }, 'Amount', amountInput),
          h('label', { class: 'stage-days-field' }, 'Due', dueInput)),
        stage.payment_received
          ? h('p', { class: 'stage-payment-received' }, `Payment received ${longDate(new Date(stage.payment_received_at))}`)
          : [h('p', { class: 'stage-paused-note' }, 'Please pay for the project to move to the next step.'), receivedBtn]);
    }

    const pauseLabel = stage.pause_reason ? (reasons.find(([k]) => k === stage.pause_reason) || [, stage.pause_reason])[1] : '';
    return h('div', { class: 'current-card', id: `stage-current-${idx}` },
      h('div', { class: 'current-card-head' },
        h('span', { class: 'step-circle', 'aria-hidden': 'true' }, String(idx + 1)),
        h('h3', {}, stage.label)),
      stage.note ? h('p', { class: 'hint' }, stage.note) : null,
      stage.paused ? h('p', { class: 'stage-paused-note' },
        `Paused · ${pauseLabel}`, stage.pause_note ? ` — ${stage.pause_note}` : '') : null,
      h('div', { class: 'stage-row-controls' },
        h('label', { class: 'stage-days-field' }, 'Planned days', daysInput),
        addPhotoBtn),
      h('div', { class: 'field stage-remarks-field' }, h('label', {}, 'Note'), remarksInput),
      photoGrid,
      h('div', { class: 'stage-payment-field' }, paymentToggle, paymentDetail),
      h('div', { class: 'current-card-actions' }, stage.paused ? resumeBtn : pauseBtn, doneBtn));
  }

  function renderProgress(data) {
    const P = data.project;
    const c = data.client;
    if (!data.dashboard.can_see_progress) { window.location.hash = `#p${P.id}`; return; }
    const onChanged = (updated) => renderProgress(updated);
    const stages = data.stages;
    const currentIdx = stages.findIndex((s) => s.key === data.current_stage_key);

    const bar = h('div', { class: 'lead-progress' },
      stages.map((s, i) => h('i', { class: s.done ? 'done' : (i === currentIdx ? 'current' : null) })));
    const stepText = currentIdx === -1 ? 'All stages complete' : `Step ${currentIdx + 1} of ${stages.length} · ${stages[currentIdx].label}`;

    const body = stages.map((stage, idx) => {
      if (stage.done) return finishedStageRow(stage);
      if (idx === currentIdx) return currentStageCard(P, stage, idx, data.pause_reasons, data.currency, onChanged);
      return upcomingStageRow(stage, idx);
    });

    // The work order number and the two papers behind it sit above the stages (kohal, 2026-10-26: "at the
    // top before commencement, we should show work order, purchase order and work order number") - view
    // only here ("not upload, just view option... if not uploaded, it should show not uploaded yet"); adding
    // or replacing a file happens in More details.
    const papers = h('section', { class: 'progress-papers' },
      h('div', { class: 'doc-list' },
        h('div', { class: 'doc-row' },
          h('span', { class: `doc-check ${P.work_order_no ? 'is-done' : ''}`, 'aria-hidden': 'true' }, P.work_order_no ? '✓' : ''),
          h('span', { class: 'doc-label' }, 'Work order no.'),
          h('span', { class: 'doc-value' }, P.work_order_no || 'Not added yet')),
        ...data.attachment_types.map(([key, label]) => {
          const doc = P.documents && P.documents[key];
          return h('div', { class: 'doc-row' },
            h('span', { class: `doc-check ${doc ? 'is-done' : ''}`, 'aria-hidden': 'true' }, doc ? '✓' : ''),
            h('span', { class: 'doc-label' }, label),
            doc ? h('a', { href: doc.url, target: '_blank', rel: 'noopener noreferrer', class: 'link-btn' }, 'View')
              : h('span', { class: 'doc-value' }, 'Not uploaded yet'));
        })));

    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'progress', data.dashboard.can_see_progress),
      papers,
      bar, h('p', { class: 'lead-step-text' }, stepText),
      ...body));
    window.scrollTo(0, 0);
  }

  // What's been issued to this project from Inventory (see app/inventory.py's stock-out ledger) - the
  // material leg of the project's own running cost, same rate Inventory shows (what the stock actually
  // cost at the time, not a guess). Read-only here; a correction happens from the material's own history
  // in Inventory, same as everywhere else that ledger is shown. Only an *approved* issue ever lands here -
  // a pending or rejected request never drew down stock, so it's not a real cost yet (see
  // loadMaterialRequests, right above this list, for those - kohal, 2026-10-16).
  function renderMaterials(data) {
    const P = data.project;
    const c = data.client;
    const cur = data.currency;
    const materials = data.materials || [];
    clear(view).append(h('div', { class: 'project-detail' },
      ...projectHead(P, c),
      projectTabs(P.id, 'materials', data.dashboard.can_see_progress),
      h('section', { class: 'p-section', id: 'material-requests-box' }, h('p', { class: 'loading' }, 'Loading requests…')),
      h('section', { class: 'p-section' },
        h('div', { class: 'p-section-head' },
          h('h3', {}, 'Materials used'),
          materials.length ? h('span', { class: 'p-code' }, money(data.total_material_cost, cur)) : null),
        materials.length
          ? h('ul', { class: 'card-group' }, materials.map((m) => h('li', { class: 'p-row' },
              m.kind === 'in' ? h('span', { class: 'chip chip-off' }, 'Returned') : null,
              h('span', { class: 'p-main' },
                h('span', { class: 'row-title' }, `${m.material_code} · ${m.material_name}`),
                h('span', { class: 'row-sub' },
                  [fmtDate(m.entry_date), `${m.quantity} ${m.unit || ''}`.trim(),
                    m.given_by_name ? (m.kind === 'in' ? `Received by ${m.given_by_name}` : `Given by ${m.given_by_name}`) : null,
                    m.note || null]
                    .filter(Boolean).join(' · '))),
              h('span', { class: 'row-value' }, money(m.amount, cur)))))
          : h('p', { class: 'hint' }, 'No material has been issued to this project yet - see Inventory.'))));
    window.scrollTo(0, 0);
  }

  /* Material requests for this project (kohal, 2026-10-16: "to assign material to the project, there
     should be an approval needed from either the site supervisor who has currently checked in on that site
     or project manager"). A separate call from the project's own detail fetch, since it needs its own
     reload after requesting/approving/rejecting without re-fetching the whole project. */
  // The stores material can come from (or go back to) - Nagpur, Dhanbad, Virtual local (kohal, 2026-12-13) - as the server last sent them
  // with a project's material requests; every form below that asks for or returns material picks one.
  let materialStores = [];

  async function loadMaterialRequests(projectId) {
    const box = $('#material-requests-box');
    if (!box) return;                      // navigated away already
    let data;
    try { data = await api(`/api/projects/${projectId}/material-requests`); }
    catch (err) { clear(box).append(h('p', { class: 'hint' }, err.message)); return; }
    materialStores = data.stores || materialStores;
    renderMaterialRequestsBox(projectId, data);
  }

  function renderMaterialRequestsBox(projectId, data) {
    const box = $('#material-requests-box');
    if (!box) return;
    const pending = data.requests || [];
    // Refreshes the whole tab, not just this box - a newly-sent request can land already approved (the
    // requester was themselves eligible to approve it), which moves it straight into "Materials used"
    // below, not into this pending list at all (kohal, 2026-10-16: reported seeing neither after
    // requesting, because this used to only reload the pending list).
    const reload = () => showDetail(projectId, 'materials');
    // Approving/rejecting moved to Inventory's own Material requests tab (kohal, 2026-10-17) - anyone with
    // Inventory access handles it from there now, not from the project itself, since approving also means
    // recording who physically took the material out and how. This box is read-only: what's still waiting.
    const rows = pending.map((r) => h('li', { class: 'p-row' },
      h('span', { class: 'chip chip-today' }, r.kind === 'in' ? 'Return' : 'Pending'),
      h('span', { class: 'p-main' },
        h('span', { class: 'row-title' }, `${r.material_code} · ${r.material_name}`),
        h('span', { class: 'row-sub' },
          [`${r.quantity} ${r.unit || ''}`.trim(), r.store_name ? `${r.kind === 'in' ? 'Back into' : 'From'} ${r.store_name}` : null, r.note || null, r.created_by_name ? `Requested by ${r.created_by_name}` : null]
            .filter(Boolean).join(' · ')))));
    const returnable = data.returnable_materials || [];
    clear(box).append(
      h('div', { class: 'p-section-head' },
        h('h3', {}, 'Material requests'),
        data.can_request === false ? null : h('div', { class: 'btn-pair' },
          returnable.length
            ? h('button', { class: 'btn small', type: 'button', onclick: () => openReturnMaterial(projectId, returnable, reload) }, '+ Return material')
            : null,
          h('button', { class: 'btn small', type: 'button', onclick: () => openRequestMaterial(projectId, data.materials, reload, data.adhoc_items || []) }, '+ Request material'))),
      data.managed_by_others ? h('p', { class: 'hint' }, 'This project is run by another team, so material requests and returns are off. Add what you pay for under the Expense tab.')
        : data.can_request === false ? h('p', { class: 'hint' }, 'Only a project manager, the accountant or the admin can request material for an adhoc project.') : null,
      pending.length
        ? h('ul', { class: 'card-group' }, rows)
        : h('p', { class: 'hint' }, 'No pending requests.'));
  }

  // Search-as-you-type over the material list, same shared field every other long picker in the app uses
  // now (LD.searchField, kohal, 2026-10-19: "add the search feature, like in request material, everywhere"
  // - this was the one it got generalized from) - matches anywhere in the label (name, code, or stock all
  // show in it), not just the start.
  function materialSearchField(materials, value) {
    const items = materials.map((m) => ({ value: m.id, label: `${m.code} · ${m.name} (${m.stock_qty} ${m.unit || ''} in stock)`.trim() }));
    return searchField(items, value, { placeholder: 'Search materials…' });
  }

  // Same picker, but over `returnable_materials` - only what this project actually still has some of (kohal,
  // 2026-10-20: "the quantity and material source will be whatever is present in the project"), each
  // labelled with how much of it could still come back rather than how much is in the main store.
  function returnableMaterialSearchField(materials, value) {
    const items = materials.map((m) => ({ value: m.id, label: `${m.code} · ${m.name} (${m.returnable_qty} ${m.unit || ''} returnable)`.trim() }));
    return searchField(items, value, { placeholder: 'Search materials…' });
  }

  // A small form to ask for material - whoever can already approve it (the project's manager, or a site
  // supervisor currently checked in there) has it go through immediately; anyone else's goes in as pending.
  // Typing a name that isn't in the catalog yet is fine too (kohal, 2026-10-21: "if the requested material
  // is not present in inventory, its showing this error, it shouldnt. if not in inventory, it should go to
  // inventory restock") - material_name rides along as a fallback for whatever's typed but never picked
  // from the dropdown, and the server adds it to the catalog on the spot rather than refusing the request
  // (see app/projects.py's request_material).
  function openRequestMaterial(projectId, materials, reload, orderItems = []) {
    if (orderItems.length) return openRequestOrderMaterial(projectId, materials, reload, orderItems);
    const materialSel = materialSearchField(materials, '');
    const qtyInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Quantity' });
    const noteInput = h('input', { type: 'text', maxlength: 200, autocomplete: 'off' });
    // Which store it should come from (kohal, 2026-12-13) - and what that store holds of the material picked.
    const storeSel = LD.storeField(materialStores, '', { title: 'Request from store' });
    const stockHint = h('p', { class: 'hint' });
    const showStock = () => {
      const m = materials.find((x) => String(x.id) === String(materialSel.value));
      const held = m ? ((m.store_stock || {})[storeSel.value] || 0) : null;
      const store = (materialStores.find((s) => String(s.id) === String(storeSel.value)) || {}).name || 'this store';
      stockHint.textContent = m ? `${held} ${m.unit || ''} in ${store}`.trim() : '';
    };
    storeSel.addEventListener('change', showStock);
    materialSel.addEventListener('input', showStock);
    materialSel.addEventListener('change', showStock);
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Send request');
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        try {
          // A name typed in that is not on the list but looks like something that is (kohal, 2026-11-14) - use that one, or go ahead as new.
          let materialId = materialSel.value;
          const typed = materialSel.querySelector('input').value.trim();
          if (!materialId && typed) {
            const similar = await LD.findSimilarMaterials(typed);
            if (similar.length) {
              const choice = await LD.similarMaterialDialog(typed, similar, { newLabel: `Request \u201c${typed}\u201d as a new item` });
              if (!choice) { saveBtn.disabled = false; return; }
              if (choice.use) materialId = String(choice.use.id);
            }
          }
          const res = await api(`/api/projects/${projectId}/material-requests`, {
            method: 'POST', body: {
              material_id: materialId, material_name: materialId ? '' : typed,
              quantity: qtyInput.value, note: noteInput.value, store_id: Number(storeSel.value),
            },
          });
          toast(res.request.status === 'approved' ? 'Material issued' : 'Request sent for approval');
          overlay.remove();
          reload();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      (() => {
        const f = field('material_id', 'Material', materialSel, { wide: true,
          hint: "Not listed? Type the name anyway - it'll be added and flagged for restock." });
        f.append(LD.similarMaterialHint(materialSel, { isPicked: () => !!materialSel.value, onUse: (m) => { materialSel.value = String(m.id); } }));
        return f;
      })(),
      field('store_id', 'Store', storeSel, { wide: true }),
      stockHint,
      field('quantity', 'Quantity', qtyInput),
      field('note', 'Note', noteInput, { wide: true }),
      h('div', { class: 'confirm-actions' },
        h('button', { class: 'btn', type: 'button', onclick: () => overlay.remove() }, 'Cancel'),
        saveBtn));
    const card = h('div', { class: 'confirm-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Request material' },
      h('h2', {}, 'Request material'), form);
    const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) overlay.remove(); } }, card);
    document.body.append(overlay);
    materialSel.focus?.();
  }

  /* An adhoc project's request (kohal, 2026-10-30: "material should be already filled and should not be able to
     change here"): one row per item on the order, its material fixed and its quantity filled in from the order -
     the quantity can be lowered, the material cannot be changed. A material that is stocked in inventory is sent
     by id; one that isn't goes in by name and lands on Restock like any other shortfall. Tick the items to ask
     for; one request is sent for each. */
  function openRequestOrderMaterial(projectId, materials, reload, orderItems) {
    const rows = orderItems.map((i) => {
      const stocked = materials.find((m) => m.name.trim().toLowerCase() === (i.fe_type || '').trim().toLowerCase());
      const tick = h('input', { type: 'checkbox', checked: true, 'aria-label': `Request ${i.fe_type}` });
      const qty = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: String(i.qty), 'aria-label': `Quantity of ${i.fe_type}` });
      const err = h('p', { class: 'err', role: 'alert' });
      const stockText = h('span', { class: 'hint' });
      const node = h('div', { class: 'order-material-row' },
        h('label', { class: 'check-row order-material-name' }, tick, h('span', {}, i.fe_type), stockText),
        h('div', { class: 'field' }, h('label', {}, 'Quantity'), qty, err));
      return { item: i, stocked, tick, qty, err, node, stockText };
    });
    // The store the order's material comes from (kohal, 2026-12-13) - each item shows what that store holds.
    const storeSel = LD.storeField(materialStores, '', { title: 'Request from store' });
    const showStock = () => rows.forEach((r) => {
      const held = r.stocked ? ((r.stocked.store_stock || {})[storeSel.value] || 0) : 0;
      r.stockText.textContent = r.stocked && held > 0 ? `${held} ${r.stocked.unit || ''} in stock`.trim() : 'Not in stock';
    });
    storeSel.addEventListener('change', showStock);
    showStock();
    const noteInput = h('input', { type: 'text', maxlength: 200, autocomplete: 'off' });
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Send request');
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        rows.forEach((r) => { r.err.textContent = ''; });
        const chosen = rows.filter((r) => r.tick.checked);
        if (!chosen.length) { errorBox.textContent = 'Tick at least one item'; errorBox.hidden = false; return; }
        saveBtn.disabled = true;
        let sent = 0;
        try {
          for (const r of chosen) {
            try {
              await api(`/api/projects/${projectId}/material-requests`, {
                method: 'POST', body: {
                  ...(r.stocked ? { material_id: r.stocked.id } : { material_name: r.item.fe_type }),
                  quantity: r.qty.value, note: noteInput.value, store_id: Number(storeSel.value),
                },
              });
              sent += 1;
              r.tick.checked = false;
            } catch (err) {
              // The banner says what went wrong for this item, not the server's generic "Check the highlighted fields".
              const why = (err.fields && Object.values(err.fields)[0]) || err.message;
              r.err.textContent = why;
              err.message = `${r.item.fe_type}: ${why}`;
              throw err;
            }
          }
          toast(sent === 1 ? 'Request sent for approval' : `${sent} requests sent for approval`);
          overlay.remove();
          reload();
        } catch (err) {
          errorBox.textContent = sent ? `${sent} sent. ${err.message}` : err.message;
          errorBox.hidden = false;
          saveBtn.disabled = false;
          if (sent) reload();
        }
      } },
      errorBox,
      field('store_id', 'Store', storeSel, { wide: true }),
      h('p', { class: 'hint' }, 'The items on this order. Untick any you do not need.'),
      ...rows.map((r) => r.node),
      field('note', 'Note', noteInput, { wide: true }),
      h('div', { class: 'confirm-actions' },
        h('button', { class: 'btn', type: 'button', onclick: () => overlay.remove() }, 'Cancel'),
        saveBtn));
    const card = h('div', { class: 'confirm-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Request material' },
      h('h2', {}, 'Request material'), form);
    const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) overlay.remove(); } }, card);
    document.body.append(overlay);
  }

  // The mirror of openRequestMaterial above, for sending material back (kohal, 2026-10-20: "whatever is
  // requested by the site supervisor, some of them are not used in the project... there should be a return
  // to inventory request as well"). Only materials this project could still be holding are offered, each
  // capped at how much - same `kind: "in"` request Inventory's own Material requests tab then has to accept.
  function openReturnMaterial(projectId, returnable, reload) {
    const materialSel = returnableMaterialSearchField(returnable, '');
    const storeSel = LD.storeField(materialStores, '', { title: 'Return to store' });          // which store it goes back into (kohal, 2026-12-13)
    const qtyInput = h('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Quantity' });
    const noteInput = h('input', { type: 'text', maxlength: 200, autocomplete: 'off' });
    const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
    const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Send return');
    const form = h('form', { novalidate: true, class: 'project-form',
      onsubmit: async (e) => {
        e.preventDefault();
        errorBox.hidden = true;
        showFieldErrors(form, {});
        saveBtn.disabled = true;
        try {
          const res = await api(`/api/projects/${projectId}/material-requests`, {
            method: 'POST', body: { material_id: materialSel.value, quantity: qtyInput.value, note: noteInput.value, kind: 'in', store_id: Number(storeSel.value) },
          });
          toast(res.request.status === 'approved' ? 'Material returned to stock' : 'Return sent for approval');
          overlay.remove();
          reload();
        } catch (err) {
          errorBox.textContent = err.message;
          errorBox.hidden = false;
          (showFieldErrors(form, err.fields) || errorBox).focus?.();
          saveBtn.disabled = false;
        }
      } },
      errorBox,
      field('material_id', 'Material', materialSel, { wide: true }),
      field('store_id', 'Return to store', storeSel, { wide: true }),
      field('quantity', 'Quantity', qtyInput),
      field('note', 'Note', noteInput, { wide: true }),
      h('div', { class: 'confirm-actions' },
        h('button', { class: 'btn', type: 'button', onclick: () => overlay.remove() }, 'Cancel'),
        saveBtn));
    const card = h('div', { class: 'confirm-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Return material' },
      h('h2', {}, 'Return material'), form);
    const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) overlay.remove(); } }, card);
    document.body.append(overlay);
    materialSel.focus?.();
  }

  function route() {
    const m = /^#p(\d+)(\/(payments|materials|expense|details|attendance|progress|items))?$/.exec(window.location.hash);
    if (m) return showDetail(Number(m[1]), m[3] || '');
    if (window.location.hash === '#adhoc') return window.ADHOC.showOrder(view, { kindChips: () => kindChips('adhoc'), onSaved: (id) => { window.location.hash = `#p${id}`; } });
    const add = /^#new(?:\/c(\d+))?$/.exec(window.location.hash);
    if (add) return showNew(add[1] ? Number(add[1]) : null);
    return showList();
  }

  window.addEventListener('hashchange', route);
  route();
})();
