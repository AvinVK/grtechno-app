/* Helpers shared by every page: build DOM without innerHTML, call the API, show a toast.
   DOM is built with h() and text nodes only, so text from the database cannot inject markup. */
window.LD = (() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'value' || k === 'selected' || k === 'checked') el[k] = v;
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, v);
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      ...opts,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401) {
      // Back to wherever this was, hash included, once signed in again (kohal, 2026-10-21: "after login
      // and when the application is switched, the app should open to the page which was open") - the
      // session quietly expiring while the phone had this backgrounded is the common case, not someone
      // choosing to sign out, so losing their place would be jarring. A hash fragment never reaches the
      // server on its own (auth.py's own load_user has no access to it for a fresh page load), but it's
      // still sitting right here in the browser at this exact moment, before any navigation happens.
      const next = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
      window.location.href = `/login?next=${next}`;
      throw new Error('Not signed in');
    }
    const data = res.status === 204 ? {} : await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || 'Something went wrong. Try again.');
      err.fields = data.fields || {};
      throw err;
    }
    return data;
  }

  /* A short message at the bottom of the screen. The second argument is either true (an error) or options:
     { error, actionLabel, onAction, ms } - with an action (for example Undo) the toast carries a button for
     it and stays a little longer. */
  let toastTimer;
  function toast(message, opts = false) {
    const o = opts && typeof opts === 'object' ? opts : { error: !!opts };
    const el = $('#toast');
    const hide = () => el.classList.remove('show');
    clear(el).append(message);
    if (o.actionLabel && o.onAction) {
      el.append(h('button', {
        type: 'button', class: 'toast-action',
        onclick: () => { clearTimeout(toastTimer); hide(); o.onAction(); },
      }, o.actionLabel));
    }
    el.classList.toggle('error', !!o.error);
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hide, o.ms || (o.error ? 4500 : o.onAction ? 6000 : 2600));
  }

  /* Makes the phone's back gesture/button close a custom overlay (confirm box, picker, the lead drawer...)
     the same way tapping its own close control does, instead of leaving it open while the page underneath
     navigates away. Call right after the overlay is shown, with its own no-argument-aware close function;
     use the function this returns as that overlay's "I'm done" path everywhere (button clicks, outside
     click, Escape) instead of the raw one - it's safe to call more than once or from both paths at once. */
  let backSeq = 0;
  function closeOnBack(rawFinish) {
    const id = ++backSeq;
    let settled = false;
    function finish(result) {
      if (settled) return;
      settled = true;
      window.removeEventListener('popstate', onPop);
      rawFinish(result);
      if (history.state && history.state.ldOverlay === id) history.back();
    }
    function onPop() {
      // A nested overlay (a picker opened from inside this one) closing itself also fires popstate, by
      // the same history.back() below - but that one lands back on this overlay's own pushed state, not
      // past it, so this isn't the back-gesture this listener exists for. Only a popstate that actually
      // moves away from `id` means someone backed (or another finish()) out of this overlay itself.
      if (history.state && history.state.ldOverlay === id) return;
      finish(undefined);
    }
    window.addEventListener('popstate', onPop);
    history.pushState({ ldOverlay: id }, '', location.href);
    return finish;
  }

  /* An in-app "are you sure?" box, used instead of the browser's own popup. Resolves true or false.
     Cancel has the focus to begin with, so pressing Enter by mistake never confirms a delete. */
  function confirmBox(message, { ok = 'Yes', title = 'Confirm', danger = false, info = false } = {}) {      // info: just a message and an OK, no Cancel
    return new Promise((resolve) => {
      const previous = document.activeElement;
      const lockedBefore = document.body.classList.contains('locked');
      const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
      const okBtn = h('button', { class: `btn ${danger ? 'danger-solid' : 'primary'}`, type: 'button' }, ok);
      const titleEl = h('h2', { id: 'confirm-title' }, title);
      const card = h('div', { class: 'confirm-card', role: 'alertdialog', 'aria-modal': 'true', 'aria-labelledby': 'confirm-title', 'aria-describedby': 'confirm-message' },
        titleEl, h('p', { id: 'confirm-message' }, message), h('div', { class: 'confirm-actions' }, cancelBtn, okBtn));
      const overlay = h('div', { class: 'confirm-overlay' }, card);

      const finish = closeOnBack((result) => {
        window.removeEventListener('keydown', onKey, true);
        overlay.remove();
        if (!lockedBefore) document.body.classList.remove('locked');
        if (previous && previous.isConnected) previous.focus();
        resolve(result ?? false);
      });
      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); return; }
        if (e.key === 'Tab') {                                            // keep focus inside the box
          e.preventDefault();
          (document.activeElement === cancelBtn || info ? okBtn : cancelBtn).focus();
        }
      }
      cancelBtn.addEventListener('click', () => finish(false));
      okBtn.addEventListener('click', () => finish(true));
      overlay.addEventListener('click', (e) => { if (e.target === overlay) finish(false); });
      window.addEventListener('keydown', onKey, true);
      document.body.classList.add('locked');
      document.body.append(overlay);
      if (info) { cancelBtn.hidden = true; okBtn.focus(); } else cancelBtn.focus();
    });
  }

  /* Similar materials (kohal, 2026-11-14: "Nipple 25mm and 25mm nipple is same" - warn before a duplicate is created, spelling and spacing
     included). findSimilarMaterials asks the server (app/material_match.py) which materials in stock look like a typed name; similarMaterialDialog
     shows them and resolves { use: material } to take an existing one, { add: true } to go ahead with the new name, or null when dismissed. */
  // `endpoint` and the `noun` / `describe` options below let the same warning serve another list (the Tools & equipment names, kohal 2026-12-21).
  async function findSimilarMaterials(name, excludeId = null, endpoint = '/api/materials/similar') {
    const typed = (name || '').trim();
    if (typed.length < 3) return [];
    try {
      const res = await api(`${endpoint}?name=${encodeURIComponent(typed)}${excludeId ? `&exclude_id=${excludeId}` : ''}`);
      return res.matches || [];
    } catch (err) { return []; }           // never get in the way of saving because the check could not run
  }

  // The same check as one call, for a form that is saving: resolves { add: true } when nothing similar exists, otherwise what the person chose in
  // the box ({ use: material }, { add: true }) - or null when they backed out.
  async function checkSimilarMaterial(typed, { newLabel, excludeId = null, endpoint, noun, detail }) {
    const found = await findSimilarMaterials(typed, excludeId, endpoint);
    if (!found.length) return { add: true };
    return similarMaterialDialog(typed, found, { newLabel, noun, detail });
  }

  // The live version (kohal, 2026-11-14: "live hint should be implemented"): a line under a name box that appears as the name is typed, naming what is
  // already in stock that looks like it, each a button that calls onUse(material). `isPicked` says an existing item has already been chosen, so there is
  // nothing to warn about. Returns the element - put it inside the field.
  function similarMaterialHint(control, { onUse, isPicked = () => !!control.item, excludeId = null, endpoint, describe = (m) => `${m.name} (${m.code})` }) {
    const input = control.tagName === 'INPUT' ? control : control.querySelector('input');
    const box = h('div', { class: 'similar-hint', role: 'status', hidden: true });
    let timer = null;
    let ticket = 0;
    const hide = () => { box.hidden = true; clear(box); };
    const check = async () => {
      const mine = ++ticket;
      const typed = input.value.trim();
      if (typed.length < 3 || isPicked()) { hide(); return; }
      const found = (await findSimilarMaterials(typed, excludeId, endpoint)).filter((m) => m.name.trim().toLowerCase() !== typed.toLowerCase());
      if (mine !== ticket) return;                                         // the name changed while this was out
      clear(box);
      if (!found.length) { box.hidden = true; return; }
      box.append(h('span', {}, 'Already in stock: '),
        ...found.map((m) => h('button', { type: 'button', class: 'link-btn', onclick: () => { hide(); onUse(m); } }, describe(m))));
      box.hidden = false;
    };
    input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(check, 350); });
    input.addEventListener('change', () => { clearTimeout(timer); check(); });
    return box;
  }

  function similarMaterialDialog(typed, matches, { newLabel, noun = 'material', detail }) {
    return new Promise((resolve) => {
      const previous = document.activeElement;
      const lockedBefore = document.body.classList.contains('locked');
      const finish = closeOnBack((result) => {
        overlay.remove();
        if (!lockedBefore) document.body.classList.remove('locked');
        if (previous && previous.isConnected) previous.focus();
        resolve(result ?? null);
      });
      const stock = (m) => `${Number(m.stock_qty).toLocaleString('en-IN', { maximumFractionDigits: 2 })}${m.unit ? ` ${m.unit}` : ''} in stock`;
      const picks = matches.map((m) => h('button', { class: 'btn similar-pick', type: 'button', onclick: () => finish({ use: m }) },
        h('strong', {}, m.name), h('span', { class: 'hint' }, detail ? detail(m) : `${m.code} \u00b7 ${stock(m)}`)));
      const newBtn = h('button', { class: 'btn', type: 'button', onclick: () => finish({ add: true }) }, newLabel);
      const cancelBtn = h('button', { class: 'btn', type: 'button', onclick: () => finish(null) }, 'Cancel');
      const card = h('div', { class: 'confirm-card', role: 'alertdialog', 'aria-modal': 'true' },
        h('h2', {}, `Similar ${noun} found`),
        h('p', {}, `${matches.length === 1 ? `A similar ${noun} already exists` : `Similar ${noun}s already exist`} - you typed \u201c${typed}\u201d. Use ${matches.length === 1 ? 'it' : 'one of these'} instead of creating another?`),
        h('div', { class: 'similar-list' }, picks),
        h('div', { class: 'confirm-actions similar-actions' }, newBtn, cancelBtn));
      const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) finish(null); } }, card);
      document.body.classList.add('locked');
      document.body.append(overlay);
      picks[0].focus();
    });
  }

  /* An in-app list to choose one of several options, instead of the phone's own native <select> popup -
     which drops the app's own look and is awkward to scroll through on some phones. Resolves the chosen
     value, or undefined if closed without choosing. `items` is [{value, label}, ...]. */
  function pickList(items, selectedValue, { title = 'Choose an option' } = {}) {
    return new Promise((resolve) => {
      const finish = closeOnBack((result) => {
        window.removeEventListener('keydown', onKey);
        overlay.remove();
        resolve(result);
      });
      const list = h('ul', { class: 'picker-list', role: 'radiogroup', 'aria-label': title });
      items.forEach((opt) => {
        const selected = String(selectedValue ?? '') === String(opt.value);
        list.append(h('li', {
          class: `picker-row${selected ? ' selected' : ''}`, role: 'radio', 'aria-checked': String(selected), tabindex: '0',
          onclick: () => finish(opt.value),
          onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); finish(opt.value); } },
        }, h('span', {}, opt.label), h('span', { class: 'picker-dot', 'aria-hidden': 'true' })));
      });
      const card = h('div', { class: 'confirm-card picker-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': title }, list);
      const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) finish(undefined); } }, card);
      function onKey(e) { if (e.key === 'Escape') finish(undefined); }
      window.addEventListener('keydown', onKey);
      document.body.append(overlay);
      (list.querySelector('.picker-row.selected') || list.firstChild)?.focus();
    });
  }

  /* A button that looks like a form field and, in place of a real <select>, opens the picker above. Reads
     and writes like an ordinary input - `.value` gets/sets the chosen value and a real change/input event
     fires on pick - so it drops into existing form code without that code needing to know the difference.
     `items` is [{value, label}, ...] (or plain strings, taken as value === label). */
  /* A site category picker: the list, plus "+ Add a new category…", which shows a box to type the name in.
     Reads and writes like selectField - `.value` is the chosen category, or whatever was typed for a new one -
     so forms can use it without knowing about the extra box. The typed name only counts once the admin has
     approved it; the server holds it until then. `names` are plain strings; `opts.blank` is the empty choice. */
  function categoryPicker(names, value, opts = {}) {
    const NEW = '__new__';
    const current = value || '';
    const items = [{ value: '', label: opts.blank || 'Not set' }, ...names.map((n) => ({ value: n, label: n }))];
    if (current && !names.includes(current)) items.push({ value: current, label: current });
    items.push({ value: NEW, label: '+ Add a new category…' });
    const sel = selectField(items, current, { title: opts.title || 'Site category', placeholder: opts.blank || 'Not set' });
    const typed = h('input', { type: 'text', maxlength: 60, autocomplete: 'off', placeholder: 'Name of the new category', hidden: true });
    typed.setAttribute('aria-label', 'New site category name');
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
    Object.defineProperty(wrap, 'disabled', {
      get: () => sel.disabled,
      set: (d) => { sel.disabled = d; typed.disabled = d; },
      configurable: true,
    });
    return wrap;
  }

  /* A role picker: the list, plus "+ Add a new role…", which shows a box to type the name in. Unlike
     categoryPicker, a role is a key/name pair (User.role_key and Worker.role_key are a real foreign key,
     not a free-text string) - so a typed name isn't usable on its own. `.value` is the chosen role's key,
     or '' while a new one is only typed, not created yet; `.newRoleName` is that typed name (trimmed), or
     '' otherwise. The caller POSTs /api/roles with it, gets the new key back, and sets `.value` to that
     before saving the form it's part of - see employeeForm in people.js or the Add user form in users.js
     for the exact sequence. `items` is [{value: key, label: name}, ...]; `opts.blank` is the empty choice,
     left out entirely (no "Not set") when the role itself is required, as it is for a user. */
  function rolePicker(items, value, opts = {}) {
    const NEW = '__new_role__';
    const current = value || '';
    let list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    const withExtras = () => {
      const out = opts.blank ? [{ value: '', label: opts.blank }] : [];
      out.push(...list, { value: NEW, label: '+ Add a new role…' });
      return out;
    };
    const sel = selectField(withExtras(), current, { title: opts.title || 'Role', placeholder: opts.blank || 'Choose a role' });
    const typed = h('input', { type: 'text', maxlength: 60, autocomplete: 'off', placeholder: 'Name of the new role', hidden: true });
    typed.setAttribute('aria-label', 'New role name');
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
    Object.defineProperty(wrap, 'newRoleName', {
      get: () => (sel.value === NEW ? typed.value.trim() : ''),
      configurable: true,
    });
    Object.defineProperty(wrap, 'disabled', {
      get: () => sel.disabled,
      set: (d) => { sel.disabled = d; typed.disabled = d; },
      configurable: true,
    });
    wrap.setOptions = (newItems) => { list = newItems.map((i) => (typeof i === 'object' ? i : { value: i, label: i })); sel.setOptions(withExtras()); };
    return wrap;
  }

  /* The store a stock movement is in or out of (kohal, 2026-12-13: Nagpur / Dhanbad / Virtual local) - one picker for every form that
     touches material. `stores` is the server's list ([{id, name}]); `.value` is the chosen store's id (a string once picked). With no
     `value` it starts on the first store, which is the Nagpur one. */
  function storeField(stores, value, opts = {}) {
    const first = stores && stores.length ? stores[0].id : '';
    const start = value === undefined || value === null || value === '' ? first : value;
    return selectField((stores || []).map((s) => ({ value: s.id, label: s.name })), start, { title: opts.title || 'Store', placeholder: 'Choose a store' });
  }

  function selectField(items, value, opts = {}) {
    let list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    let current = value ?? '';
    const btn = h('button', { type: 'button', class: 'field-picker' });
    const relabel = () => {
      const found = list.find((i) => String(i.value) === String(current));
      btn.textContent = found ? found.label : (opts.placeholder || '');
      btn.classList.toggle('placeholder', !found);
    };
    Object.defineProperty(btn, 'value', {
      get: () => current,
      set: (v) => { current = v ?? ''; relabel(); },
      configurable: true,
    });
    relabel();
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      const chosen = await pickList(list, current, { title: opts.title || 'Choose an option' });
      if (chosen === undefined) return;
      btn.value = chosen;
      btn.dispatchEvent(new Event('input', { bubbles: true }));
      btn.dispatchEvent(new Event('change', { bubbles: true }));
    });
    btn.addOption = (val, label = val) => { list.push({ value: val, label }); };
    btn.removeOption = (val) => { list = list.filter((i) => String(i.value) !== String(val)); };
    btn.setOptions = (newItems) => {
      list = newItems.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
      relabel();
    };
    return btn;
  }

  /* Same job as selectField (pick one of `items`, `.value` is the chosen one), but search-as-you-type
     instead of a full-screen tap-to-pick list - for a long, open-ended list (every worker, every project,
     every supplier...) where scrolling to find one is slower than just typing a few letters (kohal,
     2026-10-19: "add the search feature, like in request material, everywhere" - this generalizes what was
     first built one-off as materialSearchField in projects.js). Same item shape as selectField
     ([{value,label}] or plain strings), same opts.placeholder - a drop-in swap at any selectField(...) call
     site backed by a long list. Matches anywhere in the label, case-insensitive, capped at 8; an empty
     query shows the first 8 items instead of nothing, so tapping in still offers something before typing. */
  function searchField(items, value, opts = {}) {
    const list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    let current = value != null ? String(value) : '';
    const found = () => list.find((i) => String(i.value) === current);
    // An item with an empty value ("Not set", "A new client…") means nothing is picked: the box stays empty with the placeholder
    // showing, rather than holding those words as typed text - which then filtered the list down to just themselves (kohal,
    // 2026-11-08: "it picks not set first and when backspacing the 'not set' then the employees names starts coming").
    const shownLabel = () => { const f = found(); return f && String(f.value) !== '' ? f.label : ''; };
    const input = h('input', { type: 'text', autocomplete: 'off', placeholder: opts.placeholder || 'Search…' });
    input.value = shownLabel();
    const dropdown = h('ul', { class: 'name-suggest-list', role: 'listbox' });
    dropdown.hidden = true;
    const wrap = h('div', { class: 'name-suggest' }, input, dropdown);

    const closeList = () => { dropdown.hidden = true; clear(dropdown); };
    // Picking a row sets input.value by hand (not a real keystroke, so no native 'input' event fires for
    // it) and then dispatches one itself, so anything watching the field - the surrounding form's own
    // error-clearing, say - notices the change. That synthetic event reaches this field's *own* listener
    // too, though, which would otherwise stomp the pick right back to '' a tick later - this flag tells
    // that one "already handled, don't reset".
    let justPicked = false;
    // Capped, not the full list, so a huge catalog never renders thousands of rows at once - but 8 was
    // low enough that opening an empty field to browse (not search) a list of 20-40 people routinely cut
    // most of them off (kohal, 2026-10-21: "i dont see all employees here"); the dropdown already scrolls
    // (max-height on .name-suggest-list), so a much higher cap costs nothing and covers every real list
    // in this app in practice.
    const showMatches = () => {
      // Text that is just the current pick (tapping back into a filled box) browses the whole list, not only that one name.
      const q = input.value === shownLabel() ? '' : input.value.trim().toLowerCase();
      const matches = (q ? list.filter((i) => i.label.toLowerCase().includes(q)) : list).slice(0, 50);
      clear(dropdown);
      if (!matches.length) { dropdown.hidden = true; return; }
      matches.forEach((i) => dropdown.append(h('li', {
        class: 'name-suggest-row', role: 'option', tabindex: '-1',
        onmousedown: (e) => e.preventDefault(),      // keep focus on the field, so the click lands before blur closes the list
        onclick: () => {
          current = String(i.value);
          input.value = shownLabel();
          closeList();
          justPicked = true;
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
        },
      }, i.label)));
      dropdown.hidden = false;
    };
    input.addEventListener('input', () => {
      if (justPicked) { justPicked = false; return; }
      current = '';
      showMatches();
    });
    input.addEventListener('focus', showMatches);
    input.addEventListener('blur', () => { setTimeout(closeList, 120); });

    Object.defineProperty(wrap, 'value', {
      get: () => current,
      set: (v) => { current = v != null ? String(v) : ''; input.value = shownLabel(); },
      configurable: true,
    });
    Object.defineProperty(wrap, 'disabled', {
      get: () => input.disabled,
      set: (v) => { input.disabled = v; },
      configurable: true,
    });
    wrap.focus = () => input.focus();
    return wrap;
  }

  /* searchField's twin for a list you can also add to (kohal, 2026-11-04: material and supplier dropdowns "with search
     ... and add new"): type to search the items, tap one to pick it, or - when what you typed matches none exactly - tap
     the "+ Add" row at the bottom to use it as a new entry. `.value` is the picked item's value (or the new name once
     "+ Add" is tapped) and '' while nothing is settled yet; `.unresolved` is true when there is typed text that was
     neither picked nor added, so the form can ask for one or the other; `.item` is the picked item (so a caller can read
     extra properties off it, such as a material's unit), or null for a new one. Fires 'change' when something settles. */
  function searchAddField(items, value, opts = {}) {
    const list = items.map((i) => (typeof i === 'object' ? i : { value: i, label: i }));
    const input = h('input', { type: 'text', autocomplete: 'off', maxlength: opts.maxlength || 120, placeholder: opts.placeholder || 'Search or add…' });
    const start = value ? list.find((i) => String(i.value) === String(value)) : null;
    let state = value ? (start ? 'picked' : 'added') : '';      // '' | 'picked' | 'added'
    let item = start || null;
    input.value = start ? start.label : (value || '');
    const dropdown = h('ul', { class: 'name-suggest-list', role: 'listbox' });
    dropdown.hidden = true;
    const wrap = h('div', { class: 'name-suggest' }, input, dropdown);
    const closeList = () => { dropdown.hidden = true; clear(dropdown); };
    let justSet = false;
    const settle = () => {
      closeList();
      justSet = true;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    };
    const showMatches = () => {
      const q = input.value.trim();
      const lower = q.toLowerCase();
      const matches = (q ? list.filter((i) => i.label.toLowerCase().includes(lower)) : list).slice(0, 50);
      clear(dropdown);
      matches.forEach((i) => dropdown.append(h('li', {
        class: 'name-suggest-row', role: 'option', tabindex: '-1',
        onmousedown: (e) => e.preventDefault(),
        onclick: () => { state = 'picked'; item = i; input.value = i.label; settle(); },
      }, i.label)));
      if (q && !list.some((i) => i.label.toLowerCase() === lower)) {
        dropdown.append(h('li', {
          class: 'name-suggest-row name-suggest-add', role: 'option', tabindex: '-1',
          onmousedown: (e) => e.preventDefault(),
          onclick: () => { state = 'added'; item = null; input.value = q; settle(); },
        }, `+ Add \u201c${q}\u201d`));
      }
      dropdown.hidden = !dropdown.children.length;
    };
    input.addEventListener('input', () => {
      if (justSet) { justSet = false; return; }
      state = '';
      item = null;
      showMatches();
    });
    input.addEventListener('focus', showMatches);
    input.addEventListener('blur', () => { setTimeout(closeList, 120); });
    Object.defineProperty(wrap, 'value', {
      get: () => (state === 'picked' && item ? String(item.value) : (state === 'added' ? input.value.trim() : '')),
      configurable: true,
    });
    Object.defineProperty(wrap, 'unresolved', { get: () => !state && input.value.trim() !== '', configurable: true });
    Object.defineProperty(wrap, 'item', { get: () => item, configurable: true });
    // Pick one of the listed items from code, as if it had been tapped.
    wrap.choose = (v) => {
      const it = list.find((i) => String(i.value) === String(v));
      if (!it) return;
      state = 'picked';
      item = it;
      input.value = it.label;
      settle();
    };
    // Put a just-created entry into the list (skipped if already there) - then choose() can pick it - and empty the box again.
    wrap.addItem = (it) => {
      const entry = typeof it === 'object' ? it : { value: it, label: it };
      if (!list.some((i) => String(i.value) === String(entry.value))) list.push(entry);
    };
    wrap.reset = () => { state = ''; item = null; input.value = ''; closeList(); };
    wrap.focus = () => input.focus();
    return wrap;
  }

  /* The unit picker, frequency list and "Used in" checklist of the Add material form - here so Admin purchase's quick-add sheet shares them with Inventory. */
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

  /* Add a new material / supplier from inside another form (kohal, 2026-12-13: Admin purchase - "if the material doesn't exist it should open
     the add new material form ... do the same if the supplier doesn't exist"). Each is a small sheet over the form; the person comes back to
     the form with the new one already picked. */
  function quickSheet(title, form) {
    const overlay = h('div', { class: 'confirm-overlay sheet-overlay' });
    overlay.append(h('div', { class: 'amount-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': title }, h('h2', {}, title), form));
    document.body.append(overlay);
    return overlay;
  }

  // The Add material form's own fields - name, unit, frequency, used in, notes - and nothing about a first purchase (the purchase itself is the form
  // underneath). Resolves { material } once added, { use: material } when the person chose one that already exists instead, or null when closed.
  function quickAddMaterial({ name = '', unit = '', units = [] } = {}) {
    return new Promise((resolve) => {
      const nameInput = h('input', { type: 'text', maxlength: 120, autocomplete: 'off', value: name });
      const unitSel = unitPicker(units, unit);
      const freqSel = selectField(FREQUENCY_OPTIONS, '', { title: 'Frequency', placeholder: 'Choose how often' });
      const usedIn = usedInField([], USED_IN_OPTIONS);
      const notes = h('textarea', { rows: 3, maxlength: 400 });
      const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
      const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
      const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Add material');
      let overlay = null;
      const finish = closeOnBack((result) => { if (overlay) overlay.remove(); resolve(result ?? null); });
      cancelBtn.onclick = () => finish(null);
      const nameField = field('name', 'Material name', nameInput, { wide: true });
      nameField.append(similarMaterialHint(nameInput, { isPicked: () => false, onUse: (m) => finish({ use: m }) }));
      const form = h('form', { novalidate: true, class: 'amount-sheet-form',
        onsubmit: async (ev) => {
          ev.preventDefault();
          errorBox.hidden = true;
          showFieldErrors(form, {});
          saveBtn.disabled = true;
          const typed = nameInput.value.trim();
          const similar = await findSimilarMaterials(typed);
          if (similar.length) {
            const choice = await similarMaterialDialog(typed, similar, { newLabel: `Add \u201c${typed}\u201d as a new material` });
            if (!choice) { saveBtn.disabled = false; return; }
            if (choice.use) { finish({ use: choice.use }); return; }
          }
          try {
            const saved = await api('/api/inventory/materials', { method: 'POST',
              body: { name: typed, unit: unitSel.value, frequency: freqSel.value, used_in: usedIn.value, notes: notes.value } });
            toast('Material added');
            finish({ material: saved.material });
          } catch (err) {
            errorBox.textContent = err.message;
            errorBox.hidden = false;
            (showFieldErrors(form, err.fields) || errorBox).focus?.();
            saveBtn.disabled = false;
          }
        } },
        errorBox, nameField,
        field('unit', 'Unit', unitSel, { wide: true }),
        field('frequency', 'Frequency used in material', freqSel, { wide: true }),
        field('used_in', 'Used in', usedIn, { wide: true }),
        field('notes', 'Notes', notes, { wide: true }),
        h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
      overlay = quickSheet('Add material', form);
    });
  }

  // A supplier is told apart by contact number (kohal, 2026-12-13): the same number as one already on file means it is that supplier, so it is
  // used as it is; a different number is a new supplier, added with this name and number. Resolves { supplier: {id, name}, existing } or null.
  function quickAddSupplier({ name = '' } = {}) {
    return new Promise((resolve) => {
      const nameInput = h('input', { type: 'text', maxlength: 160, autocomplete: 'off', value: name });
      const phoneInput = h('input', { type: 'tel', inputmode: 'tel', maxlength: 40, autocomplete: 'off' });
      const errorBox = h('div', { class: 'form-error', role: 'alert', tabindex: '-1', hidden: true });
      const cancelBtn = h('button', { class: 'btn', type: 'button' }, 'Cancel');
      const saveBtn = h('button', { class: 'btn primary', type: 'submit' }, 'Add supplier');
      let overlay = null;
      const finish = closeOnBack((result) => { if (overlay) overlay.remove(); resolve(result ?? null); });
      cancelBtn.onclick = () => finish(null);
      const form = h('form', { novalidate: true, class: 'amount-sheet-form',
        onsubmit: async (ev) => {
          ev.preventDefault();
          errorBox.hidden = true;
          showFieldErrors(form, {});
          const typedName = nameInput.value.trim();
          const phone = phoneInput.value.trim();
          const problems = {};
          if (!typedName) problems.name = 'Enter the supplier\u2019s name';
          if (phone.replace(/\D/g, '').length < 10) problems.phone = 'Enter the supplier\u2019s contact number (at least 10 digits)';
          if (Object.keys(problems).length) { showFieldErrors(form, problems); return; }
          saveBtn.disabled = true;
          try {
            const found = await api(`/api/inventory/suppliers/match?phone=${encodeURIComponent(phone)}`);
            if (found.supplier) { toast(`That number belongs to ${found.supplier.name} \u2013 using them`); finish({ supplier: found.supplier, existing: true }); return; }
            const created = await api('/api/inventory/suppliers', { method: 'POST', body: { name: typedName, phone } });
            toast('Supplier added');
            finish({ supplier: created.supplier, existing: false });
          } catch (err) {
            errorBox.textContent = err.message;
            errorBox.hidden = false;
            (showFieldErrors(form, err.fields) || errorBox).focus?.();
            saveBtn.disabled = false;
          }
        } },
        errorBox,
        h('p', { class: 'hint' }, 'A supplier is told apart by contact number. If this number is already on file, that supplier is used.'),
        field('name', 'Supplier name', nameInput, { wide: true }),
        field('phone', 'Contact number', phoneInput, { wide: true }),
        h('div', { class: 'confirm-actions' }, cancelBtn, saveBtn));
      overlay = quickSheet('Add supplier', form);
    });
  }

  /* An in-app month calendar, instead of the phone's own native date popup. Resolves the chosen date as an
     ISO string ('' for "cleared"), or undefined if closed without choosing. */
  function pickDate(currentIso, opts = {}) {
    return new Promise((resolve) => {
      const today = new Date();
      const base = currentIso ? new Date(`${currentIso}T00:00:00`) : today;
      let viewYear = base.getFullYear();
      let viewMonth = base.getMonth();
      const toIso = (y, m, d) => `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      const todayIso = toIso(today.getFullYear(), today.getMonth(), today.getDate());

      const finish = closeOnBack((result) => {
        window.removeEventListener('keydown', onKey);
        overlay.remove();
        resolve(result);
      });
      const grid = h('div', { class: 'cal-grid' });
      const monthLabel = h('span', { class: 'cal-month-label' });
      const prevBtn = h('button', { type: 'button', class: 'cal-nav', 'aria-label': 'Previous month' }, '‹');
      const nextBtn = h('button', { type: 'button', class: 'cal-nav', 'aria-label': 'Next month' }, '›');

      function render() {
        clear(grid);
        monthLabel.textContent = new Date(viewYear, viewMonth, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
        ['S', 'M', 'T', 'W', 'T', 'F', 'S'].forEach((d) => grid.append(h('span', { class: 'cal-weekday' }, d)));
        const firstDow = new Date(viewYear, viewMonth, 1).getDay();
        const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
        for (let i = 0; i < firstDow; i++) grid.append(h('span', { class: 'cal-cell empty' }));
        for (let d = 1; d <= daysInMonth; d++) {
          const iso = toIso(viewYear, viewMonth, d);
          grid.append(h('button', {
            type: 'button',
            class: `cal-cell${iso === currentIso ? ' selected' : ''}${iso === todayIso ? ' today' : ''}`,
            onclick: () => finish(iso),
          }, String(d)));
        }
      }
      prevBtn.onclick = () => { viewMonth -= 1; if (viewMonth < 0) { viewMonth = 11; viewYear -= 1; } render(); };
      nextBtn.onclick = () => { viewMonth += 1; if (viewMonth > 11) { viewMonth = 0; viewYear += 1; } render(); };
      render();

      const todayBtn = h('button', { type: 'button', class: 'btn small', onclick: () => finish(todayIso) }, 'Today');
      const clearBtn = opts.clearable === false ? null :
        h('button', { type: 'button', class: 'btn small', onclick: () => finish('') }, 'Clear');
      const card = h('div', { class: 'confirm-card cal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Pick a date' },
        h('div', { class: 'cal-head' }, prevBtn, monthLabel, nextBtn),
        grid,
        h('div', { class: 'cal-actions' }, todayBtn, clearBtn));
      const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) finish(undefined); } }, card);
      function onKey(e) { if (e.key === 'Escape') finish(undefined); }
      window.addEventListener('keydown', onKey);
      document.body.append(overlay);
    });
  }

  /* A button that looks like a form field and, in place of a native date input, opens the calendar above.
     Reads and writes like an ordinary input - `.value` is an ISO date string ('' when empty) and a real
     change/input event fires on pick. `opts.placeholder` shows while empty; pass `clearable: false` for a
     date that must always have a value. */
  function dateField(value, opts = {}) {
    let current = value || '';
    const btn = h('button', { type: 'button', class: 'field-picker' });
    const fmt = (iso) => {
      if (!iso) return opts.placeholder || 'Date';
      const [y, m, d] = iso.split('-').map(Number);
      return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
    };
    const relabel = () => { btn.textContent = fmt(current); btn.classList.toggle('placeholder', !current); };
    Object.defineProperty(btn, 'value', {
      get: () => current,
      set: (v) => { current = v || ''; relabel(); },
      configurable: true,
    });
    relabel();
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      const chosen = await pickDate(current, opts);
      if (chosen === undefined) return;
      btn.value = chosen;
      btn.dispatchEvent(new Event('input', { bubbles: true }));
      btn.dispatchEvent(new Event('change', { bubbles: true }));
    });
    return btn;
  }

  /* The app's own time picker (kohal, 2026-11-08: "the date picker is not in app picker, its browsers fix it and check everywhere
     in the app") - hour, minute (5-minute steps) and AM/PM in a card like the calendar's, instead of the browser's own clock.
     Resolves "HH:MM" (24-hour), or undefined if closed without picking. */
  function pickTime(current) {
    return new Promise((resolve) => {
      const [h0, m0] = (current || '09:00').split(':').map(Number);
      let hour12 = h0 % 12 || 12;
      let minute = m0;
      let pm = h0 >= 12;
      const label = h('span', { class: 'cal-month-label' });
      const hours = h('div', { class: 'time-grid' });
      const minutes = h('div', { class: 'time-grid' });
      const halves = h('div', { class: 'time-halves' });
      const value = () => `${String((hour12 % 12) + (pm ? 12 : 0)).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
      function render() {
        label.textContent = `${hour12}:${String(minute).padStart(2, '0')} ${pm ? 'PM' : 'AM'}`;
        clear(hours).append(...Array.from({ length: 12 }, (_, i) => i + 1).map((n) => h('button', {
          type: 'button', class: `cal-cell${n === hour12 ? ' selected' : ''}`, onclick: () => { hour12 = n; render(); } }, String(n))));
        clear(minutes).append(...Array.from({ length: 12 }, (_, i) => i * 5).map((n) => h('button', {
          type: 'button', class: `cal-cell${n === minute ? ' selected' : ''}`, onclick: () => { minute = n; render(); } }, String(n).padStart(2, '0'))));
        clear(halves).append(...[['AM', false], ['PM', true]].map(([t, isPm]) => h('button', {
          type: 'button', class: `cal-cell${pm === isPm ? ' selected' : ''}`, onclick: () => { pm = isPm; render(); } }, t)));
      }
      render();
      const finish = (v) => { window.removeEventListener('keydown', onKey); overlay.remove(); resolve(v); };
      const card = h('div', { class: 'confirm-card cal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Pick a time' },
        h('div', { class: 'cal-head time-head' }, label),
        h('span', { class: 'time-label' }, 'Hour'), hours,
        h('span', { class: 'time-label' }, 'Minute'), minutes,
        halves,
        h('div', { class: 'cal-actions' },
          h('button', { type: 'button', class: 'btn small', onclick: () => finish(undefined) }, 'Cancel'),
          h('button', { type: 'button', class: 'btn small primary', onclick: () => finish(value()) }, 'Done')));
      const overlay = h('div', { class: 'confirm-overlay', onclick: (e) => { if (e.target === overlay) finish(undefined); } }, card);
      function onKey(e) { if (e.key === 'Escape') finish(undefined); }
      window.addEventListener('keydown', onKey);
      document.body.append(overlay);
    });
  }

  /* Like dateField, for a time: `.value` is "HH:MM" (24-hour), shown as "7:00 AM"; a change event fires on pick. */
  function timeField(value, opts = {}) {
    let current = value || '';
    const btn = h('button', { type: 'button', class: 'field-picker' });
    const fmt = (v) => {
      if (!v) return opts.placeholder || 'Time';
      const [hh, mm] = v.split(':').map(Number);
      return `${hh % 12 || 12}:${String(mm).padStart(2, '0')} ${hh >= 12 ? 'PM' : 'AM'}`;
    };
    const relabel = () => { btn.textContent = fmt(current); btn.classList.toggle('placeholder', !current); };
    Object.defineProperty(btn, 'value', {
      get: () => current,
      set: (v) => { current = v || ''; relabel(); },
      configurable: true,
    });
    relabel();
    btn.addEventListener('click', async () => {
      if (btn.disabled) return;
      const chosen = await pickTime(current);
      if (chosen === undefined) return;
      btn.value = chosen;
      btn.dispatchEvent(new Event('input', { bubbles: true }));
      btn.dispatchEvent(new Event('change', { bubbles: true }));
    });
    return btn;
  }

  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

  /* A material purchase is priced per unit (kohal, 2026-12-07: "the quantity is not multiplied to calculate the total"), the same as a
     stock-in: the cost before GST is the unit cost times the quantity - or the cost once, when no quantity is given. purchaseBase is the
     figure for the on-screen total; purchaseAmount is what is sent, to the paisa - or what was typed, as typed, if either box doesn't hold a
     usable number, so the server's own message for that box still shows. */
  const purchaseBase = (cost, qty) => { const c = Number(cost) || 0; const q = Number(qty); return q > 0 ? c * q : c; };
  // When an Accounts / Transactions entry was entered (kohal, 2026-12-11: "timestamps like hh:mm:ss for every account transaction"):
  // "14:32:05", or "14:32:05 (entered 10 Dec)" when it was typed in on a later day than its date; '' when no time was kept.
  const entryTime = (e) => {
    if (!e || !e.time) return '';
    if (!e.entered) return e.time;
    const [y, m, d] = e.entered.split('-').map(Number);
    return `${e.time} (entered ${new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' })})`;
  };

  const purchaseAmount = (cost, qty) => {
    const c = Number(String(cost ?? '').trim());
    const q = Number(String(qty ?? '').trim());
    if (String(cost ?? '').trim() === '' || !Number.isFinite(c) || !(q > 0)) return cost;
    return (Math.round(c * q * 100) / 100).toFixed(2);
  };

  const money = (v, currency) => (v === null || v === undefined ? '' :
    currency + new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 }).format(v));

  /* Indian short form for lists and summaries: ₹1.2 Cr, ₹12.4 L, ₹85k, ₹900. Full figures elsewhere use money(). */
  function fmtShort(v, currency = '\u20b9') {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return '';
    const n = Number(v);
    const one = (x) => String(Math.round(x * 10) / 10);
    const abs = Math.abs(n);
    if (abs >= 1e7) return `${currency}${one(n / 1e7)} Cr`;
    if (abs >= 1e5) return `${currency}${one(n / 1e5)} L`;
    if (abs >= 1e3) return `${currency}${one(n / 1e3)}k`;
    return `${currency}${Math.round(n)}`;
  }

  /* A labelled form control with a slot for its error message. `name` becomes the id (f-name) and the key
     used to show a server-side error next to the right field. */
  function field(name, label, control, { wide = false, hint = null } = {}) {
    control.id = `f-${name}`;
    control.name = name;
    control.setAttribute('aria-describedby', `err-${name}`);
    return h('div', { class: `field${wide ? ' wide' : ''}` },
      h('label', { for: `f-${name}` }, label),
      control,
      hint ? h('p', { class: 'hint' }, hint) : null,
      h('p', { class: 'err', id: `err-${name}`, role: 'alert' }));
  }

  // What an account holds, under every account picker (kohal, 2026-12-11: "whenever an account is chosen for any payment throughout the app, it
  // should show the current balance of the chosen account"). The admin's alone: /api/accounts/balances is admin-only, so for anyone else the
  // note simply never appears (and is not asked for again on this page). The server is what refuses a payment that would overdraw an account.
  let balancesRefused = false;
  function withBalance(fieldEl, select) {
    const note = h('p', { class: 'hint acct-balance-note' });
    note.hidden = true;
    fieldEl.insertBefore(note, fieldEl.querySelector('.err'));
    if (balancesRefused) return fieldEl;
    let data = null;
    const show = () => {
      const value = data ? data.balances[select.value] : undefined;
      note.hidden = value === undefined;
      if (value === undefined) return;
      note.textContent = `Balance ${money(value, data.currency)}`;
      note.classList.toggle('acct-balance-empty', value <= 0);
    };
    fetch('/api/accounts/balances', { credentials: 'same-origin' })
      .then((res) => { if (!res.ok) { balancesRefused = true; return null; } return res.json(); })
      .then((d) => { data = d && d.balances ? d : null; show(); })
      .catch(() => {});
    select.addEventListener('change', show);
    return fieldEl;
  }

  function showFieldErrors(form, fields) {
    form.querySelectorAll('.err').forEach((p) => { p.textContent = ''; });
    form.querySelectorAll('[aria-invalid]').forEach((i) => i.removeAttribute('aria-invalid'));
    let first = null;
    for (const [name, message] of Object.entries(fields || {})) {
      const p = form.querySelector(`#err-${name}`);
      if (p) p.textContent = message;
      const input = form.querySelector(`#f-${name}`);
      if (input) { input.setAttribute('aria-invalid', 'true'); first = first || input; }
    }
    return first;
  }

  /* Typing a full 6-digit pincode fills state, district and city (looked up on the server). They stay
     editable if the lookup is wrong or missing. */
  function pincodeLookup(pinInput, targets, hint) {
    let seq = 0;
    pinInput.addEventListener('input', async () => {
      const pin = pinInput.value.replace(/\D/g, '').slice(0, 6);
      if (pinInput.value !== pin) pinInput.value = pin;
      const mine = ++seq;
      if (pin.length < 6) { hint.textContent = ''; return; }
      hint.textContent = 'Looking up…';
      try {
        const found = await api(`/api/pincode/${pin}`);
        if (mine !== seq) return;
        targets.state.value = found.state;
        targets.district.value = found.district;
        targets.city.value = found.city;
        hint.textContent = `${found.city}, ${found.district}, ${found.state}`;
      } catch (err) {
        if (mine === seq) hint.textContent = err.message;
      }
    });
  }

  /* Pay with an app (kohal, 2026-11-02: "choose an app to pay ... clicking on it actually opens phonepe app").
     Opens the app already filled in for the payee, using its own link scheme; the app can't tell us whether the
     payment went through, so the caller still has a "mark as paid" step. Resolves to true if the app took over the
     screen, false if nothing happened (most likely it isn't installed, or this isn't a phone). */
  const PAY_APPS = [
    { key: 'phonepe', label: 'PhonePe', scheme: 'phonepe://pay', androidPackage: 'com.phonepe.app' },
    { key: 'gpay', label: 'Google Pay', scheme: 'tez://upi/pay', androidPackage: 'com.google.android.apps.nbu.paisa.user' },
  ];

  /* The link that opens the app for this payee: on an Android browser an intent link aimed at the app's own package (what
     Chrome and Samsung Internet understand for "open exactly this app"), elsewhere the app's own scheme. mc=0000 says the
     payee is a person, not a business; tr is a reference that is new for every attempt. */
  function payLink(app, { upi, name, amount, note }) {
    const part = (v) => encodeURIComponent(v).replace(/%40/g, '@');
    const q = [['pa', upi], ['pn', name], ['am', Number(amount).toFixed(2)], ['mc', '0000'], ['tr', `GT${Date.now()}`], ['cu', 'INR'], ['tn', note]]
      .filter(([, v]) => v).map(([k, v]) => `${k}=${part(v)}`).join('&');
    if (/Android/i.test(navigator.userAgent) && app.androidPackage) return `intent://pay?${q}#Intent;scheme=upi;package=${app.androidPackage};end`;
    return `${app.scheme}?${q}`;
  }

  // Needs a UPI ID to fill the payment in - a bare "open the app" link is not something a browser can launch reliably.
  function openPayApp(appKey, payee) {
    const app = PAY_APPS.find((a) => a.key === appKey);
    if (!app || !payee.upi) return Promise.resolve(false);
    return new Promise((resolve) => {
      let left = false;
      const onHide = () => { if (document.visibilityState === 'hidden') left = true; };
      const onBlur = () => { left = true; };
      document.addEventListener('visibilitychange', onHide);
      window.addEventListener('blur', onBlur);
      const a = document.createElement('a');       // a tapped link is let through by browsers more readily than a script redirect
      a.href = payLink(app, payee);
      a.rel = 'noopener';
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => {
        document.removeEventListener('visibilitychange', onHide);
        window.removeEventListener('blur', onBlur);
        resolve(left);
      }, 1800);
    });
  }

  /* The "Pay with" part of a payout sheet (kohal, 2026-11-02): a picker (Not using an app / PhonePe / Google Pay), one line
     saying who and how much, and a single row of actions. Returns { nodes, app(), refresh } - append `nodes` to the sheet;
     app() is the chosen app's key or '' (so the caller can relabel its main button, and knows "Mark paid" is meant).
     `onChange` fires on every change, `onError` gets a message to show inside the sheet (a toast would sit underneath it).
     UPI apps often refuse a payment to a person that arrives from a link, so the copy actions are the dependable way. */
  function payAppPicker({ name, amount, payee = {}, note = '', currency, initial = '', missing = '', onChange = () => {}, onError = () => {} }) {
    const val = (v) => (typeof v === 'function' ? v() : v);
    const sel = selectField([{ value: '', label: 'Not using an app' }, ...PAY_APPS.map((a) => ({ value: a.key, label: a.label }))],
      initial, { title: 'Pay with', placeholder: 'Not using an app' });
    const to = h('p', { class: 'pay-to' });
    const openBtn = h('button', { class: 'btn small', type: 'button' }, '');
    const copyToBtn = h('button', { class: 'link-btn', type: 'button' }, '');
    const copyAmtBtn = h('button', { class: 'link-btn', type: 'button' }, 'Copy amount');
    const row = h('div', { class: 'pay-row' }, openBtn, copyToBtn, copyAmtBtn);
    const box = h('div', { class: 'pay-box' }, to, row);
    const current = () => PAY_APPS.find((a) => a.key === sel.value);
    const sync = () => {
      const app = current();
      box.hidden = !app;
      onError('');
      if (app) {
        const p = val(payee) || {};
        const sum = money(Number(val(amount)) || 0, currency);
        const dest = p.upi_id || p.phone || '';
        openBtn.textContent = `Open ${app.label}`;
        openBtn.hidden = !p.upi_id;                 // a payment can only be filled in from a UPI ID
        copyToBtn.textContent = p.upi_id ? 'Copy UPI ID' : 'Copy number';
        copyToBtn.hidden = !dest;
        copyAmtBtn.hidden = !dest;
        to.textContent = dest ? `${dest} \u00b7 ${sum}` : (missing || `No UPI ID or mobile number saved for ${val(name)} - add one in Employee management.`);
        row.hidden = !dest;
      }
      onChange(app ? app.key : '');
    };
    const copy = async (text, btn) => {
      const was = btn.textContent;
      try {
        if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
        else {
          const t = document.createElement('textarea');
          t.value = text;
          document.body.append(t);
          t.select();
          document.execCommand('copy');
          t.remove();
        }
        btn.textContent = 'Copied';
      } catch (err) { btn.textContent = 'Could not copy'; }
      setTimeout(() => { btn.textContent = was; }, 1500);
    };
    openBtn.onclick = async () => {
      const app = current();
      if (!app) return;
      const opened = await openPayApp(app.key, { upi: (val(payee) || {}).upi_id, name: val(name), amount: val(amount), note });
      onError(opened ? '' : `Couldn\u2019t open ${app.label} - copy the UPI ID and pay from inside it.`);
    };
    copyToBtn.onclick = () => { const p = val(payee) || {}; copy(p.upi_id || p.phone || '', copyToBtn); };
    copyAmtBtn.onclick = () => copy(Number(val(amount) || 0).toFixed(2), copyAmtBtn);
    sel.addEventListener('change', sync);
    sync();
    return { nodes: [field('pay_app', 'Pay with', sel), box], app: () => (current() ? current().key : ''), refresh: sync };
  }

  return {
    PAY_APPS, payLink, openPayApp, payAppPicker,
    $, h, clear, api, toast, confirm: confirmBox, plural, purchaseBase, purchaseAmount, entryTime, withBalance, money, fmtShort, field, showFieldErrors, pincodeLookup,
    findSimilarMaterials, similarMaterialDialog, checkSimilarMaterial, similarMaterialHint,
    unitPicker, usedInField, FREQUENCY_OPTIONS, USED_IN_OPTIONS, quickAddMaterial, quickAddSupplier,
    pickList, selectField, storeField, searchField, searchAddField, categoryPicker, rolePicker, pickDate, dateField, pickTime, timeField, closeOnBack,
  };
})();

/* The large app bar (Leads views, Me) shrinks into a compact sticky bar once its sentinel - pinned to the
   document at the bar's own (expanded) height - scrolls up past the fold. One observer, no scroll
   listener; every page with the large bar gets this for free since common.js loads on every signed-in
   page. The sentinel is positioned in JS, not CSS, because collapsing shrinks the bar's own layout
   height - anchoring the sentinel to that height (as a normal sibling right after it) would drag the
   sentinel up with it the moment it collapses, and it would never see itself scroll back into view. */
(() => {
  'use strict';
  const bar = document.getElementById('appbar');
  const sentinel = document.querySelector('.appbar-sentinel');
  if (!bar || !sentinel || !('IntersectionObserver' in window)) return;
  sentinel.style.top = `${bar.offsetHeight}px`;
  new IntersectionObserver(([entry]) => {
    bar.classList.toggle('is-collapsed', !entry.isIntersecting);
  }, { rootMargin: '-48px 0px 0px 0px' }).observe(sentinel);
})();

/* Announcements: a message from the admin, waiting on every page until dismissed (kohal, 2026-10-19: "the
   selected users should get a pop up as soon as they open the app and a cut option to remove the popup") -
   checked once per load here, not on any one page's own script, since common.js already runs on every
   signed-in page (see base.html). More than one waiting shows one at a time, oldest first. */
(() => {
  'use strict';
  const { h, api } = window.LD;
  const CLOSE_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';

  function showNext(queue) {
    if (!queue.length) return;
    const a = queue.shift();
    const closeBtn = h('button', { type: 'button', class: 'icon-btn announcement-close', 'aria-label': 'Dismiss' });
    closeBtn.innerHTML = CLOSE_SVG;
    const card = h('div', {
      class: 'confirm-card announcement-card', role: 'alertdialog', 'aria-modal': 'true', 'aria-labelledby': 'announce-title',
    },
      closeBtn,
      h('h2', { id: 'announce-title' }, a.created_by_name ? `From ${a.created_by_name}` : 'Announcement'),
      h('p', {}, a.message));
    const overlay = h('div', { class: 'confirm-overlay' }, card);
    document.body.append(overlay);

    closeBtn.onclick = async () => {
      overlay.remove();
      try { await api(`/api/me/announcements/${a.recipient_id}/dismiss`, { method: 'POST' }); } catch (err) { /* already gone either way - nothing to show the person for this */ }
      showNext(queue);
    };
  }

  (async () => {
    try {
      const data = await api('/api/me/announcements');
      if (data.announcements && data.announcements.length) showNext(data.announcements);
    } catch (err) { /* nothing waiting, or not actually signed in on this load - quietly skip either way */ }
  })();
})();

/* A rejected check-in, popped up the same way an announcement is (kohal, 2026-10-20: "a popup as soon as
   attendance was rejected so that user knows") - the session itself stays open with no other sign of this
   (see the Attendance page's own banner for that), so this is the only thing that actively tells them,
   wherever in the app they happen to be when they next load a page. */
(() => {
  'use strict';
  const { h, api } = window.LD;
  const CLOSE_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  const fmtDate = (iso) => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  };

  function showNext(queue) {
    if (!queue.length) return;
    const a = queue.shift();
    const closeBtn = h('button', { type: 'button', class: 'icon-btn announcement-close', 'aria-label': 'Dismiss' });
    closeBtn.innerHTML = CLOSE_SVG;
    const card = h('div', {
      class: 'confirm-card announcement-card', role: 'alertdialog', 'aria-modal': 'true', 'aria-labelledby': 'rejection-title',
    },
      closeBtn,
      h('h2', { id: 'rejection-title' }, 'Attendance rejected'),
      h('p', {}, `Your check-in on ${fmtDate(a.work_date)}${a.work_label ? ` (${a.work_label})` : ''} was rejected${a.approved_by_name ? ` by ${a.approved_by_name}` : ''}. It won't count toward your attendance.`));
    const overlay = h('div', { class: 'confirm-overlay' }, card);
    document.body.append(overlay);

    closeBtn.onclick = async () => {
      overlay.remove();
      try { await api(`/api/attendance/${a.id}/dismiss-rejection`, { method: 'POST' }); } catch (err) { /* already gone either way */ }
      showNext(queue);
    };
  }

  (async () => {
    try {
      const data = await api('/api/attendance/rejections');
      if (data.rejections && data.rejections.length) showNext(data.rejections);
    } catch (err) { /* nothing waiting, or not actually signed in on this load - quietly skip either way */ }
  })();
})();

/* Pushed screens' "‹" appbar back link (the label is spoken, not shown - see app.css), for a page whose
   own client-side routing goes deeper than one level (a person's detail under Manpower & staff, say) -
   the nearer place (LD.setAppbarBack) is more useful there than jumping straight back to Me, which is
   already one tap further via the link it replaces. LD.resetAppbarBack puts it back once that page
   returns to its own top-level view. */
(() => {
  'use strict';
  const link = document.getElementById('appbar-back');
  if (!link) return;
  const original = { label: link.getAttribute('aria-label'), href: link.getAttribute('href') };
  window.LD.setAppbarBack = (label, href) => {
    link.setAttribute('aria-label', `Back to ${label}`);
    link.setAttribute('href', href);
  };
  window.LD.resetAppbarBack = () => {
    link.setAttribute('aria-label', original.label);
    link.setAttribute('href', original.href);
  };
})();
