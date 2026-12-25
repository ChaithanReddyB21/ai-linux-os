'use strict';

const byId = id => document.getElementById(id);
const nav = Array.from(document.querySelectorAll('nav a'));
const view = byId('view');
const routes = {
  'today': ['Today', '', renderToday],
  'week': ['Week', 'The next seven days · Times in Asia/Kolkata', renderWeek],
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
      method: 'POST', mode: 'same-origin', cache: 'no-store', redirect: 'error',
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
  else if (document.activeElement === document.body) byId(focusId)?.focus();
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
// RoutineStore.today() uses the Asia/Kolkata civil day regardless of the browser timezone.
const agendaZone = 'Asia/Kolkata';
const agendaDay = new Intl.DateTimeFormat('en-CA', {timeZone:agendaZone,
  year:'numeric',month:'2-digit',day:'2-digit'});
const agendaTime = new Intl.DateTimeFormat('en-GB', {timeZone:agendaZone,
  hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
const agendaDateTime = new Intl.DateTimeFormat('en-GB', {timeZone:agendaZone,
  month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZoneName:'short'});
function epoch(value) {
  // Service fields are timezone-aware ISO timestamps; never interpret an ambiguous local time.
  return typeof value === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(value) ? Date.parse(value) : NaN;
}
function brief(items, schedules, asOf) {
  const day = agendaDay.format(asOf);
  const body = tag('div','panel brief');
  if (items) {
    const open = items.filter(row => !row.done);
    const older = open.filter(row => {
      const created = epoch(row.created_at);
      return Number.isFinite(created) && created < asOf && agendaDay.format(created) !== day;
    }).length;
    const done = items.length - open.length;
    body.append(tag('p','brief-lead', open.length ? number(open.length) +
      (open.length === 1 ? ' open task' : ' open tasks') : 'No open tasks',
      older ? ' · ' + number(older) + ' carried over' : '', ' · ' + number(done) + ' completed.'));
  } else {
    body.append(tag('p','brief-lead','Task totals unavailable.'));
  }
  if (!schedules) {
    body.append(tag('p','','Reminder schedule unavailable.'));
    return group('Daily brief', body);
  }
  const active = schedules.filter(row => !row.paused);
  const known = active.map(row => ({row, when:epoch(row.next_at)}))
    .filter(x => Number.isFinite(x.when)).sort((a,b) => a.when - b.when);
  const todays = known.filter(x => agendaDay.format(x.when) === day);
  if (todays.length) {
    const list = tag('ol','brief-list');
    for (const {row,when} of todays) {
      const time = tag('time','brief-time',agendaTime.format(when));
      time.dateTime = row.next_at;
      list.append(tag('li','',time,tag('div','',tag('span','brief-title',row.title),
        when <= asOf ? tag('small','','Due at last refresh; not yet posted') : null)));
    }
    body.append(tag('h3','brief-label','Today’s scheduled reminders'),list);
  } else {
    body.append(tag('p','',known.length === active.length ?
      'No next reminders scheduled for today.' : 'No reminders with a reported time today.'));
  }
  const future = known.find(x => x.when > asOf && agendaDay.format(x.when) !== day);
  if (future) body.append(tag('p','', 'Next after today: ',
    future.row.title + ' · ' + agendaDateTime.format(future.when)));
  const earlier = known.filter(x => x.when < asOf && agendaDay.format(x.when) !== day).length;
  if (earlier) body.append(tag('p','',number(earlier) + (earlier === 1 ? ' earlier reminder is' :
    ' earlier reminders are') + ' still due at last refresh.'));
  if (active.length !== known.length) body.append(tag('p','','Some reminder times are unavailable.'));
  const manage = tag('a','brief-manage','Manage routines');
  manage.href = '#routines';
  body.append(manage);
  return group('Daily brief',body,'Times in Asia/Kolkata');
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
function renderToday() {
  const items = records('today');
  const schedules = records('routines');
  const agent = snapshot.agent;
  const usage = snapshot.usage;
  const content = tag('div','stack');
  content.append(brief(items,schedules,(checked || new Date()).getTime()));
  if (items) content.append(writable() ? taskForm : readOnly());
  const links = tag('div','panel',
    link('week','calendar','Week','Preview the next seven days'),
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
// A Week snapshot is deliberately fetched only when the user opens Week.
let weekState = null;
async function fetchWeek(state) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const res = await fetch('/api/week', {mode:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal});
    if (!res.ok) throw new Error();
    const w = await res.json();
    if (!isRecord(w) || w.zone !== agendaZone || !Number.isFinite(epoch(w.as_of)) ||
        !Array.isArray(w.days) || w.days.length !== 7 || new Set(w.days).size !== 7 ||
        !w.days.every(d => /^\d{4}-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d))) ||
        !Array.isArray(w.events) || !w.events.every(e => isRecord(e) && Number.isSafeInteger(e.id) &&
          e.id > 0 && text(e.title,'') && w.days.includes(e.day) && Number.isFinite(epoch(e.utc)) &&
          /^\d\d:\d\d$/.test(e.clock) && text(e.source_zone,'') && text(e.source_clock,'')) ||
        ![w.pending,w.unknown,w.omitted].every(n => Number.isSafeInteger(n) && n >= 0) ||
        typeof w.more_schedules !== 'boolean') throw new Error();
    state.value = w;
  } catch { state.error = true; }
  finally {
    clearTimeout(timeout);
    if (state === weekState && location.hash === '#week') render();
  }
}
function weekFile(w) {
  const utc = value => new Date(value).toISOString().replace(/[-:]/g,'').replace(/\.\d{3}Z$/,'Z');
  const escape = s => s.replace(/\\/g,'\\\\').replace(/[\r\n]+/g,'\\n').replace(/([,;])/g,'\\$1');
  // Fold at octet boundaries, never in the middle of a Unicode code point.
  const encoder = new TextEncoder();
  function fold(line) {
    let result='', used=0;
    for (const ch of line) {
      const size=encoder.encode(ch).length;
      if (used+size > 75) { result += '\r\n '; used=1; }
      result+=ch; used+=size;
    }
    return result;
  }
  const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Dusk//Week Agenda//EN','CALSCALE:GREGORIAN'];
  for (const event of w.events) {
    const when=utc(event.utc);
    lines.push('BEGIN:VEVENT','UID:r'+event.id+'-'+when+'@dusk.local','DTSTAMP:'+utc(w.as_of),
      'DTSTART:'+when,'SUMMARY:'+escape(event.title),'TRANSP:TRANSPARENT','END:VEVENT');
  }
  return [...lines,'END:VCALENDAR'].map(fold).join('\r\n')+'\r\n';
}
function reviewWeekExport(w) {
  const dialog=tag('dialog',''), heading=tag('h2','','Save this week?');
  heading.id='week-file-title'; dialog.setAttribute('aria-labelledby',heading.id);
  const cancel=tag('button','','Cancel'), save=tag('button','primary','Download calendar file');
  cancel.autofocus=true;
  cancel.addEventListener('click',()=>dialog.close());
  save.addEventListener('click',()=>{
    const url=URL.createObjectURL(new Blob([weekFile(w)],{type:'text/calendar;charset=utf-8'}));
    const a=tag('a',''); a.href=url; a.download='Dusk-Week-'+w.days[0]+'.ics'; a.hidden=true;
    document.body.append(a); a.click(); a.remove();
    setTimeout(()=>URL.revokeObjectURL(url), 1000);
    dialog.close();
    feedback('Calendar download requested. No calendar was connected or changed.');
  });
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  dialog.append(heading,tag('p','',number(w.events.length)+' scheduled times, with reminder titles, will be included in an .ics file. Nothing is synced or sent.'),tag('div','actions',cancel,save));
  document.body.append(dialog); dialog.showModal();
}
function renderWeek() {
  if (!weekState) {
    const current={};
    weekState=current;
    fetchWeek(current);
  }
  if (weekState.error) return empty('Week unavailable','Refresh to retry. No reminders were changed.');
  const w=weekState.value;
  if (!w) { const status=tag('p','','Reading the schedule…'); status.setAttribute('role','status'); return status; }
  const partial=w.unknown>0 || w.more_schedules || w.omitted>0;
  const body=tag('div','agenda-week');
  const intro=tag('div','',tag('h2','','Upcoming reminders'),tag('p','','From now through the next six days. Scheduled times are not proof of delivery.'));
  const toolbar=tag('div','agenda-toolbar',intro);
  if (w.events.length && !partial) {
    const exportButton=tag('button','','Export week…');
    exportButton.addEventListener('click',()=>{ if (!loading && weekState?.value===w) reviewWeekExport(w); });
    toolbar.append(exportButton);
  }
  body.append(toolbar);
  if (w.pending) body.append(tag('p','note',number(w.pending)+' overdue '+(w.pending===1?'schedule has':'schedules have')+
    ' a pending occurrence. Past times are not included in this preview.'));
  if (partial) body.append(tag('p','note','Partial schedule. '+[
    w.unknown ? number(w.unknown)+' unreadable rule(s).' : '',
    w.more_schedules ? 'More than 1,024 active schedules.' : '',
    w.omitted ? number(w.omitted)+' additional times not shown.' : '',
    'Calendar export is unavailable until the preview is complete.'
  ].filter(Boolean).join(' ')));
  const dayFmt=new Intl.DateTimeFormat('en-GB',{weekday:'long',day:'numeric',month:'short',timeZone:'UTC'});
  for (const [i,day] of w.days.entries()) {
    const items=w.events.filter(e=>e.day===day), list=tag('ol','');
    for (const event of items) {
      const t=tag('time','',event.clock); t.dateTime=event.utc;
      list.append(tag('li','',t,tag('div','',tag('strong','',event.title),
        event.source_zone===w.zone?null:tag('small','','Scheduled at '+event.source_clock+' '+event.source_zone))));
    }
    const h=tag('h2','',(i===0?'Today · ':'')+dayFmt.format(new Date(day+'T12:00:00Z')));
    h.id='agenda-day-'+i;
    const section=tag('section','panel agenda-day',h,items.length ? list : tag('p','',partial?'No reminders shown.':'No upcoming reminders.'));
    section.setAttribute('aria-labelledby',h.id); body.append(section);
  }
  return body;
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
  const page = Object.hasOwn(routes,key) ? key : 'today';
  const [title,subtitle,draw] = routes[page];
  for (const item of nav) {
    if (item.hash === '#' + page) item.setAttribute('aria-current','page');
    else item.removeAttribute('aria-current');
  }
  byId('heading').textContent = title;
  byId('subtitle').textContent = subtitle || (checked || new Date()).toLocaleDateString('en-GB',
    {weekday:'long',day:'numeric',month:'long',year:'numeric',timeZone:agendaZone});
  byId('scene').toggleAttribute('hidden',page !== 'today');
  document.title = title + ' · Workbench';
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
    weekState = null; // discard old projection, never mix refreshes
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
window.addEventListener('hashchange',()=>{
  if (!loading && !requiresRefresh) feedback();
  render();
  byId('heading').focus({preventScroll:true});
  window.scrollTo(0,0);
});
render();
refresh();
