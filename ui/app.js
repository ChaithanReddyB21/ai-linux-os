'use strict';

const byId = id => document.getElementById(id);
const nav = Array.from(document.querySelectorAll('nav a'));
const view = byId('view');
const routes = {
  'command': ['Command Center', 'Local Workbench', renderCommand],
  'compact': ['Today', '', renderCompact],
  'today': ['Today', '', renderToday],
  'routines': ['Routines', 'Recurring reminders on this PC', renderRoutines],
  'usage': ['Usage', 'Local API ledger · All recorded calls', renderUsage],
  'agent-desk': ['Agent Desk', 'Guest desktop status', renderAgent],
};
const missing = 'Not reported';
let snapshot, issue, checked, loading = false;

// Status (including titles, identifiers and errors) is never interpreted as markup.
function tag(name, css, ...children) {
  const result = document.createElement(name);
  if (css) result.className = css;
  result.append(...children.filter(child => child != null));
  return result;
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const result = document.createElementNS(ns, 'svg');
  result.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(ns,'use');
  use.setAttribute('href', '#' + name);
  result.append(use);
  return result;
}
function group(title, child, info) {
  return tag('section', '', tag('div','section-title',tag('h2','',title),
    info ? tag('small','',info) : null), child);
}
function empty(title, note, symbol='warning') {
  return tag('div','panel',tag('div','empty' + (symbol === 'warning' ? ' warn' : ''),
    tag('span','badge',icon(symbol)), tag('h3','',title),tag('p','',note)));
}
function link(hash, symbol, title, status) {
  const item = tag('a','row-link',tag('span','badge',icon(symbol)),
    tag('div','text',tag('h3','',title),tag('p','',status)),icon('chevron'));
  item.href = '#' + hash;
  return item;
}
function table(rows) {
  return tag('dl','panel', ...rows.map(([name, value]) =>
    tag('div','',tag('dt','',name),tag('dd','',value))));
}
// Keep unsent drafts only in this tab, even while a fresh snapshot replaces rows.
const editors = document.importNode(byId('editors').content, true);
const taskForm = editors.querySelector('#new-task');
const routineForm = editors.querySelector('#new-routine');
let requiresRefresh = false;

function writable() {
  return !requiresRefresh && snapshot?.routines_available === true &&
    Boolean(text(snapshot.command_token, ''));
}
function feedback(message = '', error = false) {
  byId('notice').textContent = error ? '' : message;
  byId('problem').textContent = error ? message : '';
  if (error) byId('problem').focus();
}
function busy(value) {
  loading = value;
  byId('refresh').setAttribute('aria-disabled', String(value));
  view.setAttribute('aria-busy', String(value));
  for (const button of view.querySelectorAll('button')) {
    button.setAttribute('aria-disabled', String(value || requiresRefresh));
  }
  for (const form of [taskForm, routineForm]) {
    for (const field of form.elements) field.disabled = value || requiresRefresh;
  }
}
function action(label, row, id, handler) {
  if (!writable() || !Number.isSafeInteger(row.id) || row.id < 1) return null;
  const button = tag('button', '', label);
  button.type = 'button';
  button.id = id;
  button.setAttribute('aria-label', label + ': ' + row.title);
  button.addEventListener('click', () => {
    if (!loading && writable()) handler(id);
  });
  return button;
}
async function submitCommand(command, success, focusId, form) {
  if (loading || !writable()) return;
  busy(true);
  feedback('Saving locally…');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  let failure;
  try {
    const response = await fetch('/api/command', {
      method: 'POST', mode: 'same-origin', referrerPolicy: 'same-origin', cache: 'no-store', redirect: 'error',
      signal: controller.signal,
      headers: {'Content-Type': 'application/json', 'X-AIOS-CSRF': snapshot.command_token},
      body: JSON.stringify(command),
    });
    if (response.status === 403 || response.status === 409) {
      requiresRefresh = true;
      failure = response.status === 403 ? 'This session changed. Refresh, then review your change before retrying.' :
        'This schedule changed. Refresh and check the next reminder before skipping.';
    } else if (response.status >= 400 && response.status < 500) {
      const body = await response.json();
      failure = text(body?.error, 'Check the details and try again.');
    } else if (!response.ok || (await response.json())?.ok !== true) {
      throw new Error('unconfirmed');
    }
  } catch {
    // The server may have committed before the connection failed. Never replay a write.
    requiresRefresh = true;
    failure = 'Could not confirm the change. Refresh and check the list before trying again.';
  } finally {
    clearTimeout(timer);
    busy(false);
  }
  if (failure) {
    feedback(failure, true);
    return;
  }
  if (form) form.elements.namedItem('title').value = '';
  feedback(success);
  await refresh();
  if (issue) feedback(success + ' Refresh to see the updated list.', true);
  else if (document.activeElement === document.body) {
    (byId(focusId) || byId('task-title') || byId('heading')).focus();
  }
}

for (const form of [taskForm, routineForm]) {
  const title = form.elements.namedItem('title');
  const firstDay = form.querySelector('[name=day]');
  form.addEventListener('input', () => {
    title.setCustomValidity('');
    firstDay?.setCustomValidity('');
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (loading || !writable()) return;
    if (!title.value.trim()) {
      title.setCustomValidity('Enter a title.');
      title.reportValidity();
      return;
    }
    if (form === taskForm) {
      submitCommand({command:'add-today', title:title.value.trim()}, 'Task added.', title.id, form);
      return;
    }
    const data = new FormData(form);
    const days = data.getAll('day').map(Number);
    if (!days.length) {
      firstDay.setCustomValidity('Choose at least one day.');
      firstDay.reportValidity();
      return;
    }
    submitCommand({command:'add-routine', title:title.value.trim(), at:data.get('at'),
      tz:data.get('tz').trim(), missed:data.get('missed'), days}, 'Routine added.', title.id, form);
  });
}

function confirmSkip(row, id) {
  const dialog = byId('confirm-skip');
  byId('skip-detail').textContent = row.title + ' · ' + dateLabel(row.next_at) +
    '. Later reminders stay scheduled.';
  dialog.returnValue = 'cancel';
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'skip') {
      submitCommand({command:'skip-routine', id:row.id, expected_next_at:row.next_at},
        'One reminder skipped.', id);
    }
  }, {once:true});
  dialog.showModal();
}
function taskRow(item) {
  const done = item.done;
  return tag('li','row task',tag('span',done ? 'finished' : 'muted',icon(done ? 'check' : 'clock')),
    tag('div',done ? 'text finished' : 'text',tag('h3','',item.title),
      tag('p','',dateLabel(item.scheduled_at) + (item.routine_id != null ?
        ' · Routine ' + number(item.routine_id) : '') + ' · Task ' + number(item.id))),
    action(done ? 'Reopen' : 'Complete', item, 'task-' + item.id, id =>
      submitCommand({command:'complete-today',id:item.id,done:!done},
        done ? 'Task reopened.' : 'Task completed.', id)));
}
function routineRow(row) {
  const toggle = action(row.paused ? 'Resume' : 'Pause', row, 'routine-' + row.id, id =>
    submitCommand({command:row.paused ? 'resume-routine' : 'pause-routine', id:row.id},
      row.paused ? 'Routine resumed.' : 'Routine paused.', id));
  const skip = !row.paused && dateLabel(row.next_at) !== missing ?
    action('Skip next', row, 'skip-' + row.id, id => confirmSkip(row,id)) : null;
  return tag('li','row routine',tag('span','badge',icon('loop')),tag('div','text',
    tag('div','row-title',tag('h3','',row.title),tag('span','state',row.paused ? 'Paused' : 'Active')),
    tag('p','',scheduleLabel(row)),tag('p','','Routine ' + number(row.id) +
      (row.paused ? '' : ' · Next: ' + dateLabel(row.next_at)) +
      (row.missed === 'latest' ? ' · Catch up once' : row.missed === 'skip' ? ' · Skip missed runs' : '')),
    toggle ? tag('div','actions',toggle,skip) : null));
}
function readOnly() {
  return tag('small','read-only','Read-only view. Refresh to check whether editing is available.');
}

const isRecord = obj => obj !== null && typeof obj === 'object' && !Array.isArray(obj);
const text = (value, fallback=missing) => typeof value === 'string' && value.trim() ? value : fallback;
const bool = (value, yes, no) => value === true ? yes : value === false ? no : missing;
const number = n => Number.isSafeInteger(n) && n >= 0 ? n.toLocaleString('en-US') : missing;
const nameOf = state => text(state).replaceAll('_',' ').replace(/^./, c=>c.toUpperCase());
// Do not round small nonzero holds down to $0.00.
const money = micros => Number.isSafeInteger(micros) && micros >= 0 ?
  '$' + Math.floor(micros / 1000000).toLocaleString('en-US') + '.' +
  String(micros % 1000000).padStart(6,'0').replace(/(\d{2,}?)0+$/, '$1') : missing;
function dateLabel(iso) {
  if (typeof iso !== 'string' || !Number.isFinite(Date.parse(iso))) return missing;
  return new Date(iso).toLocaleString('en-GB', {month:'short', day:'numeric', hour:'2-digit',
    minute:'2-digit',timeZoneName:'short'});
}
function records(key) {
  const list = snapshot[key];
  if (snapshot.routines_available === false || !Array.isArray(list) ||
      !list.every(item => isRecord(item) && text(item.title,'') &&
        typeof item[key === 'today' ? 'done' : 'paused'] === 'boolean')) return null;
  return list;
}
function routeLink(hash, label, classes = 'command-link') {
  const item = tag('a', classes, label, icon('chevron'));
  item.href = '#' + hash;
  return item;
}
function commandHeader(mark, title, trailing) {
  return tag('div', 'command-card-head', tag('span', 'command-mark', icon(mark)),
    tag('h2', '', title), trailing);
}
function commandMetric(hash, label, value) {
  const item = tag('a','command-metric',tag('strong','',value),tag('span','',label));
  item.href = '#' + hash;
  return item;
}
function overview() {
  const items = records('today');
  const schedules = records('routines');
  const pending = items?.filter(row => !row.done);
  const remaining = schedules?.filter(row => !row.paused);
  const next = remaining?.filter(row => typeof row.next_at === 'string' && Number.isFinite(Date.parse(row.next_at)))
    .sort((a, b) => Date.parse(a.next_at) - Date.parse(b.next_at) || a.id - b.id)[0];
  const agent = snapshot.agent;
  const connected = agent?.connected === true;
  const agentLabel = connected ? nameOf(agent.state) :
    agent?.available === true ? 'No guest connected' :
    agent?.available === false ? 'Unavailable' : missing;
  const u = snapshot.usage;
  const unknown = u?.available === true ? number(u.unknown_calls) : missing;
  const showReview = unknown !== missing && u.unknown_calls > 0;
  const review = unknown === missing ? 'Ledger unavailable' :
    showReview ? unknown + (u.unknown_calls === 1 ? ' call to reconcile' : ' calls to reconcile') :
    'No unknown API outcomes';
  return {items, schedules, pending, remaining, next, connected, agentLabel, u, unknown, showReview, review};
}

function compactTask(item) {
  const complete = action('Complete', item, 'task-' + item.id, id =>
    submitCommand({command:'complete-today',id:item.id,done:true}, 'Task completed.', id));
  const detail = tag('small','',dateLabel(item.scheduled_at) + ' · Task ' + number(item.id));
  if (complete) {
    detail.id = 'task-detail-' + item.id;
    complete.setAttribute('aria-describedby',detail.id);
    complete.title = 'Mark complete';
    complete.replaceChildren(icon('open-task'), icon('check'));
  }
  return tag('li','',complete,tag('div','',tag('h3','',item.title),detail));
}
function renderCompact() {
  const {items, schedules, pending, remaining, next, agentLabel, unknown, showReview, u} = overview();
  const rows = pending?.slice(0,4) || [];
  const all = routeLink('today','All tasks');
  const tasks = tag('section','compact-tasks',
    tag('div','compact-head',tag('h2','',pending ? number(pending.length) + ' open' : 'Tasks'), all),
    items ? (writable() ? taskForm : readOnly()) : null,
    rows.length ? tag('ul','',...rows.map(compactTask)) :
      tag('p','compact-empty',items ? 'No open tasks.' : 'Task list unavailable.'),
    pending?.length > rows.length ? tag('small','', 'Showing the first ' + number(rows.length) + ' open tasks.') : null);
  const reminder = tag('a','compact-reminder',
    tag('div','compact-head',tag('h2','',icon('loop'),'Next reminder'),icon('chevron')),
    tag('h3','',next ? next.title : remaining?.length ? 'Next time unavailable' :
      schedules ? 'Nothing scheduled' : 'Schedule unavailable'),
    next ? tag('p','',dateLabel(next.next_at)) : null,
    icon('twilight'));
  reminder.href = '#routines';
  const ledger = unknown === missing ? 'Ledger unavailable' :
    showReview ? unknown + (u.unknown_calls === 1 ? ' unconfirmed call' : ' unconfirmed calls') :
    bool(u.api_enabled, 'API on', 'API off') + ' · ' + money(u.spent_micros);
  const details = tag('div','compact-details',reminder,
    link('agent-desk','desk','Agent Desk',agentLabel),
    link('usage',showReview ? 'warning' : 'chart','Usage',ledger));
  return tag('div','compact-grid',tasks,details);
}

function renderCommand() {
  const {items, schedules, pending, remaining, next, connected, agentLabel, u, unknown, showReview, review} = overview();
  const now = checked || new Date();
  const date = now.toLocaleDateString(undefined,
    {weekday:'long',day:'numeric',month:'long',timeZone:'Asia/Kolkata'});
  const summary = tag('section','command-hero',
    tag('div','command-hero-copy',tag('p','command-kicker',date),
      tag('h2','','Today at a glance'),
      tag('p','','Your tasks, reminders, and Agent Desk in one place.'),
      routeLink('today','Open Today','command-cta')),
    tag('div','command-metrics',
      commandMetric('today','Open tasks',pending ? number(pending.length) : missing),
      commandMetric('routines','Active reminders',remaining ? number(remaining.length) : missing),
      commandMetric('usage','Unconfirmed API calls',unknown)));
  const first = pending?.slice(0, 4) ?? [];
  const tasks = tag('section','command-card command-tasks',
    commandHeader('calendar','Tasks',routeLink('today','See all')),
    items ? (writable() ? taskForm : readOnly()) : null,
    first.length ? tag('ul','command-task-list',...first.map(taskRow)) :
      tag('p','command-empty',items ? 'No open tasks. Add one or come back when a reminder arrives.' : 'The task list is unavailable.'),
    pending?.length > first.length ? tag('small','command-footnote',
      'Showing ' + number(first.length) + ' of ' + number(pending.length) + ' open tasks.') : null);
  const reminder = tag('section','command-card',
    commandHeader('loop','Next reminder',routeLink('routines','Manage')),
    tag('h3','command-detail',next ? next.title :
      remaining?.length ? 'Next time unavailable' : schedules ? 'Nothing scheduled' : 'Schedule unavailable'),
    tag('p','',next ? dateLabel(next.next_at) :
      remaining?.length ? 'An active reminder has no confirmed next time.' :
        schedules ? 'Add a routine to put a reminder on your schedule.' : 'The local service did not return the schedule.'));
  const session = tag('section','command-card',
    commandHeader('desk','Agent Desk',routeLink('agent-desk','Details')),
    tag('h3','command-detail',agentLabel),
    tag('p','',connected ? 'Live guest status. This view cannot send input.' :
      'No desktop control is started from this view.'));
  const ledger = tag('section','command-card',
    commandHeader(showReview ? 'warning' : 'chart','API review',routeLink('usage','Ledger')),
    tag('h3',showReview ? 'command-detail command-attention' : 'command-detail',review),
    tag('p','',u?.available === true ?
      ('Spent ' + money(u.spent_micros) + ' · ' + bool(u.api_enabled,'API enabled','API disabled')) :
      'No usage total can be verified.'));
  return tag('div','command-home',summary,
    tag('div','command-grid',tasks,tag('div','command-sidebar',reminder,session,ledger)));
}
function renderToday() {
  const items = records('today');
  const schedules = records('routines');
  const agent = snapshot.agent;
  const usage = snapshot.usage;
  const content = tag('div','stack');
  if (items) content.append(writable() ? taskForm : readOnly());
  const links = tag('div','panel',
    link('routines','loop','Routines', !schedules ? 'Unavailable' : !schedules.length ?
      'None scheduled' : schedules.filter(r=>!r.paused).length + ' active · ' +
      schedules.filter(r=>r.paused).length + ' paused'),
    link('usage','chart','Usage', usage?.available === true ?
      bool(usage.api_enabled, 'API on','API off') + ' · Spent: ' + money(usage.spent_micros) : 'Unavailable'),
    link('agent-desk','desk','Agent Desk', nameOf(agent?.state)));
  if (!items) {
    content.append(group('Agenda',empty('Agenda unavailable','The local service did not provide a valid list.')));
  } else if (!items.length) {
    content.append(group('Agenda',empty('No open tasks','Local reminders and unfinished tasks appear here.','calendar')));
  } else {
    for (const done of [false,true]) {
      const filtered = items.filter(item=>item.done === done);
      if (!filtered.length) continue;
      content.append(group(done ? 'Completed' : 'Open tasks', tag('ul','panel',...filtered.map(taskRow)),
        number(filtered.length)));
    }
  }
  const next = schedules?.filter(row => !row.paused && typeof row.next_at === 'string' &&
    Number.isFinite(Date.parse(row.next_at))).sort((a,b) => Date.parse(a.next_at) - Date.parse(b.next_at))[0];
  if (next) {
    content.append(group('Next reminder', tag('div','panel',
      link('routines','loop',next.title,dateLabel(next.next_at)))));
  }
  return tag('div','columns',content,group('On this PC',links));
}
function scheduleLabel(row) {
  const names = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  const days = row.days;
  if (!Array.isArray(days) || !days.length ||
      days.some(n=>!Number.isInteger(n) || !names[n])) return missing;
  return (new Set(days).size === 7 ? 'Daily' : days.map(n=>names[n]).join(', ')) +
    ' · ' + text(row.at) + ' ' + text(row.tz);
}
function renderRoutines() {
  const rows = records('routines');
  if (!rows) return empty('Routines unavailable','The local service did not provide a valid schedule.');
  const content = rows.length ? tag('ul','panel',...rows.map(routineRow)) :
    empty('No routines scheduled','Choose the days and time for your first reminder.','loop');
  return tag('div','schedule', writable() ? group('New routine', routineForm) : readOnly(),
    group('Schedule', content, number(rows.length)));
}
function renderUsage() {
  const u = snapshot.usage;
  if (u?.available !== true) return empty('Usage unavailable', text(u?.reason,'The service did not provide ledger data.'));
  const currencyRows = [['Budget',u.budget_micros],['Spent',u.spent_micros],
    ['On hold',u.held_micros],['Remaining',u.remaining_micros]];
  const tokenRows = [['Limit',u.token_limit],['Input',u.input_tokens],['Output',u.output_tokens],
    ['On hold',u.held_tokens],['Remaining',u.remaining_tokens]];
  if (u.overage_micros > 0) currencyRows.push(['Over budget',u.overage_micros]);
  if (u.overage_tokens > 0) tokenRows.push(['Over limit',u.overage_tokens]);
  return tag('div','balances',
    group('Cost · USD',table(currencyRows.map(([k,v])=>[k,money(v)]))),
    group('Tokens',table(tokenRows.map(([k,v])=>[k,number(v)]))),
    group('API calls',table([['Access',bool(u.api_enabled,'Enabled','Disabled')],
      ['Settled',number(u.settled_calls)],['Reserved',number(u.reserved_calls)],
      ['Unknown outcome',number(u.unknown_calls)],['Cancelled',number(u.cancelled_calls)]])),
    tag('div','note',tag('h3','','About these totals'),
      tag('p','','These are local records, not a provider invoice. Holds reduce the available budget until a call is reconciled.')));
}
function renderAgent() {
  const a = snapshot.agent;
  if (!isRecord(a)) return empty('Agent status unavailable','No guest status was returned.');
  return tag('div','stack',
    tag('div','note',tag('h2','',nameOf(a.state)),tag('p','',text(a.reason,'No further details reported.'))),
    group('Connection', table([['Available',bool(a.available,'Yes','No')],
      ['Guest connected',bool(a.connected,'Yes','No')],['Input owner',nameOf(a.owner)],
      ['Guest-only input',bool(a.guest_only,'Yes','No')],['Session epoch',number(a.epoch)]])),
    tag('p','','This view reports status only. It cannot start a session or control your desktop.'));
}
function render() {
  const key = location.hash.slice(1);
  const page = Object.hasOwn(routes,key) ? key : 'command';
  document.documentElement.dataset.route = page;
  const [title,subtitle,draw] = routes[page];
  for (const item of nav) {
    if (item.hash === '#' + page) item.setAttribute('aria-current','page');
    else item.removeAttribute('aria-current');
  }
  byId('heading').textContent = title;
  byId('subtitle').textContent = subtitle || (checked || new Date()).toLocaleDateString('en-GB',
    {weekday:'long',day:'numeric',month:'long',year:'numeric',timeZone:'Asia/Kolkata'});
  byId('scene').toggleAttribute('hidden',page !== 'today');
  document.title = page === 'compact' ? 'Today · Dusk compact' : title + ' · Dusk';
  byId('build').textContent = snapshot ? 'Version ' + text(snapshot.version, 'unknown') : 'Local Workbench';
  view.replaceChildren(issue ? empty('Local status unavailable',issue) : snapshot ? draw() :
    tag('p','','Reading local status…'));
  busy(loading);
}
async function refresh() {
  if (loading) return;
  busy(true);
  byId('signal').dataset.state = 'checking';
  byId('status').textContent = 'Checking local service…';
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(), 8000);
  try {
    const res = await fetch('/api/status',{mode:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal});
    if (!res.ok) throw new Error('http');
    const data = await res.json();
    if (!isRecord(data) || !['agent','usage','routines','today'].some(k=>Object.hasOwn(data,k)))
      throw new Error('format');
    requiresRefresh = false;
    snapshot = data;
    checked = new Date();
    issue = null;
    byId('signal').dataset.state = 'ready';
    byId('status').textContent = 'Checked ' + checked.toLocaleString('en-GB',
      {day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit'}) + ' · Local';
  } catch (error) {
    snapshot = null;
    checked = null;
    issue = location.protocol === 'file:' ? 'Open the local address printed by python -m aios instead of the HTML file.' :
      error instanceof SyntaxError || error.message === 'format' ? 'The service returned an unexpected response. Try Refresh.' :
      error.name === 'AbortError' ? 'The request timed out. Check the local service and try Refresh.' :
      location.hash === '#compact' ? 'If the session expired, reopen Command Center and check your list before retrying.' :
      'Make sure the Workbench service is running, then select Refresh.';
    byId('signal').dataset.state = 'failed';
    byId('status').textContent = 'Local status unavailable';
  } finally {
    clearTimeout(timer);
    busy(false);
  }
  render();
}
byId('theme').addEventListener('change', event=>{
  document.documentElement.dataset.theme = event.target.value;
});
byId('refresh').addEventListener('click',()=>{
  if (loading) return;
  feedback();
  refresh();
});
document.querySelector('.skip').addEventListener('click',event=>{
  event.preventDefault();
  byId('content').focus();
});
window.addEventListener('keydown',event=>{
  if (location.hash !== '#compact' || event.key !== 'Escape' || event.defaultPrevented ||
      event.isComposing || event.repeat || event.altKey || event.ctrlKey || event.metaKey ||
      event.shiftKey || loading || document.querySelector('dialog[open]')) return;
  event.preventDefault();
  // Never discard an unsent title or close a browser window.
  if (taskForm.elements.namedItem('title').value) byId('heading').focus();
  else location.hash = 'command';
});
window.addEventListener('hashchange',()=>{
  if (!loading && !requiresRefresh) feedback();
  render();
  byId('heading').focus({preventScroll:true});
  window.scrollTo(0,0);
});
render();
refresh().then(()=>{
  // On direct launch only. Do not steal focus from a control the user reached while loading.
  if (location.hash === '#compact' && document.activeElement === document.body) {
    (byId('task-title') || byId('heading')).focus({preventScroll:true});
  }
});
