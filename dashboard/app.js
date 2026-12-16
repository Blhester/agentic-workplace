const byId = id => document.getElementById(id);
const node = (tag, text, cls) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
};
let data = null, selected = null, lastSuccess = null, loading = false, artwork = null;
const label = value => String(value || 'unavailable').replaceAll('_', ' ');
const isCurrent = task => task.status === 'pending' || task.status === 'in_progress';
let historySelected = null, historyRequest = 0;
let currentView = 'overview', inboxSelected = null, inboxRows = [], inboxCursor = null, inboxSerial = 0, conversationSerial = 0;

function setView(view) {
  currentView = view;
  const history = view === 'history';
  byId('overview-view').hidden = view !== 'overview'; byId('history-view').hidden = !history; byId('inbox-view').hidden = view !== 'inbox'; byId('learnings-view').hidden = view !== 'learnings';
  for (const name of ['overview', 'history', 'inbox', 'learnings']) {
    const button = byId('nav-' + name), active = name === view;
    button.classList.toggle('nav-active', active);
    if (active) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current');
  }
  document.title = view === 'inbox' ? 'Workplace | Team inbox' : history ? 'Workplace | Task history' : 'Workplace | Overview';
  byId('page-breadcrumb').textContent = view === 'inbox' ? 'YOUR ORGANIZATION / TEAM INBOX' : history ? 'YOUR ORGANIZATION / TASK HISTORY' : 'YOUR ORGANIZATION / OVERVIEW';
  byId('page-title').textContent = view === 'inbox' ? 'Team inbox' : history ? 'Task history' : 'Good to see you.';
  byId('page-description').textContent = view === 'inbox' ? 'A single view of recorded team conversations.' : history ? 'Recorded notes and decisions from your team.' : 'A clear view of your team and their work.';
  if (view === 'learnings') {
    document.title = 'Workplace | Learnings'; byId('page-title').textContent = 'Learning that carries forward.';
    byId('page-breadcrumb').textContent = 'YOUR ORGANIZATION / LEARNINGS';
    byId('page-description').textContent = 'Evidence, independent review and reusable guidance.';
    loadLearnings();
  }
  if (view === 'inbox') loadInbox();
}
byId('nav-overview').onclick = () => setView('overview');
byId('nav-history').onclick = () => setView('history');
byId('nav-inbox').onclick = () => setView('inbox');
byId('nav-learnings').onclick = () => setView('learnings');

function options(id, items, defaultText) {
  const select = byId(id), value = select.value;
  select.replaceChildren(new Option(defaultText, ''));
  for (const item of items) select.add(new Option(item.name || item.id, item.id));
  select.value = value;
}

function displayPerson(id) {
  if (id === 'owner') return 'Owner';
  return data?.employees?.find(person => person.id === id)?.name || id || 'Unknown';
}
function stamp(value) {
  const time = new Date(value); return Number.isNaN(time.getTime()) ? (value || 'Time unavailable') : time.toLocaleString();
}
function renderInbox() {
  const list=byId('inbox-list'); list.replaceChildren();
  if (!inboxRows.length) list.append(node('div','No conversations match these filters.','placeholder'));
  for (const item of inboxRows) {
    const button=node('button',undefined,'inbox-thread'); button.type='button';
    button.setAttribute('aria-pressed',String(inboxSelected===item.root));
    button.dataset.focusKey=`inbox:${item.root}`;
    const top=node('div',undefined,'inbox-thread-top'); top.append(node('strong',item.participants.map(displayPerson).join(', ')),node('time',stamp(item.timestamp)));
    button.append(top,node('div',item.subject || 'Conversation','inbox-subject'),node('small',`${item.project} · ${item.count} message${item.count===1?'':'s'}`),node('p',item.preview,'inbox-preview'));
    button.onclick=()=>selectConversation(item.root); list.append(button);
  }
  byId('inbox-more').hidden=!inboxCursor;
}
async function loadInbox(append=false) {
  const serial=++inboxSerial, state=byId('inbox-state');
  const query=new URLSearchParams();
  for (const [key,id] of [['project','inbox-project'],['participant','inbox-participant']]) if (byId(id).value) query.set(key,byId(id).value);
  if (append && inboxCursor) query.set('before',String(inboxCursor));
  try {
    const response=await fetch('/api/inbox?'+query,{cache:'no-store'}); if (!response.ok) throw Error('unavailable');
    const result=await response.json(); if(serial!==inboxSerial) return;
    inboxRows=append ? [...inboxRows,...result.items.filter(item=>!inboxRows.some(old=>old.root===item.root))] : result.items;
    inboxCursor=result.next_before; state.textContent='Recorded messages · updated '+new Date().toLocaleTimeString(); renderInbox();
  } catch (_) { if(serial===inboxSerial) state.textContent=inboxRows.length?'Connection unavailable · showing last loaded conversations':'Inbox unavailable · retry'; }
}
async function selectConversation(root, before=null) {
  const serial=++conversationSerial, pane=byId('inbox-detail');
  if (!before) { inboxSelected=root; renderInbox(); pane.replaceChildren(node('div','Loading conversation…','placeholder')); }
  const query=new URLSearchParams({root}); if (before) query.set('before',String(before));
  try {
    const response=await fetch('/api/conversation?'+query,{cache:'no-store'}); if (!response.ok) throw Error('unavailable');
    const result=await response.json(); if(serial!==conversationSerial || inboxSelected!==root) return;
    const block=node('div',undefined,'inbox-messages');
    if (result.next_before) { const more=node('button','Load older messages','inbox-more'); more.type='button'; more.onclick=()=>selectConversation(root,result.next_before); block.append(more); }
    for (const message of result.items) {
      const article=node('article',undefined,'inbox-message');
      const head=node('div',undefined,'inbox-message-head'); head.append(node('strong',displayPerson(message.sender)),node('time',stamp(message.created_at)));
      article.append(head,node('div',message.subject,'inbox-message-subject'),node('p',message.body,'inbox-body'));
      const status=message.deliveries.map(d=>`${displayPerson(d.recipient)}: ${d.acknowledged_at?'acknowledged':d.received_at?'received':d.fetch_attempted_at?'fetch attempted':'not yet fetched'}`).join(' · ');
      article.append(node('small',status || 'No delivery records','inbox-receipts')); block.append(article);
    }
    if (before) { const prior=pane.querySelector('.inbox-messages'); if(prior) { prior.querySelector('.inbox-more')?.remove(); prior.prepend(...block.childNodes); } }
    else { pane.replaceChildren(node('div',`${result.items[0]?.project || ''} · Read-only conversation`,'inbox-conversation-label'),block); }
  } catch (_) { if(serial===conversationSerial) pane.append(node('div','Conversation unavailable. Retry by selecting it again.','inbox-error')); }
}
for (const id of ['inbox-project','inbox-participant']) byId(id).addEventListener('change',()=>{inboxSelected=null; inboxRows=[]; inboxCursor=null; ++conversationSerial; byId('inbox-detail').replaceChildren(node('div','Select a conversation to read its messages.','placeholder')); loadInbox();});
byId('inbox-refresh').onclick=()=>{loadInbox(); if(inboxSelected) selectConversation(inboxSelected);};
byId('inbox-more').onclick=()=>loadInbox(true);

function renderHistory() {
  const employee = byId('history-employee').value, project = byId('history-project').value, status = byId('history-status').value;
  const list = byId('history-list'); list.replaceChildren();
  const tasks = data.tasks.filter(task => !isCurrent(task) && (!employee || task.owner === employee) && (!project || task.project === project) && (!status || task.status === status));
  if (!tasks.length) list.append(node('div', 'No tasks match these filters.', 'placeholder'));
  for (const task of tasks) {
    const button = node('button', undefined, 'history-task'); button.type = 'button';
    button.dataset.focusKey = `history:${task.project}:${task.id}`;
    const active = historySelected?.project === task.project && historySelected?.id === task.id;
    button.setAttribute('aria-pressed', String(active));
    const employeeName = data.employees.find(item => item.id === task.owner)?.name || task.owner || 'Owner unavailable';
    button.append(node('strong', task.title || task.id), node('small', `${task.project} · ${employeeName} · ${label(task.status)}`));
    button.onclick = () => selectHistory(task); list.append(button);
  }
}
for (const id of ['history-employee', 'history-project', 'history-status']) byId(id).addEventListener('change', renderHistory);

async function selectHistory(task) {
  historySelected = {project: task.project, id: task.id}; const serial = ++historyRequest;
  renderHistory();
  const pane = byId('history-detail'); pane.replaceChildren(node('div', 'Loading recorded notes…', 'placeholder'));
  try {
    const query = new URLSearchParams({project: task.project, task: task.id});
    const response = await fetch('/api/history?' + query, {cache:'no-store'});
    if (!response.ok) throw new Error('unavailable');
    const record = await response.json();
    if (serial !== historyRequest) return;
    pane.replaceChildren(node('h3', task.title || task.id), node('p', `${task.project} / ${task.id} · ${label(task.status)}`, 'history-meta'));
    for (const [title, entries, describe] of [
      ['Saved checkpoints', record.checkpoints, entry => `${entry.timestamp} · session ${entry.session}`],
      ['Submission evidence', record.submissions, entry => `${entry.timestamp} · submission ${entry.id}`],
      ['Review decisions and notes', record.reviews, entry => `${entry.timestamp} · ${entry.reviewer} · ${entry.decision}`],
    ]) {
      const section = node('section', undefined, 'history-section'); section.append(node('h4', title));
      if (!entries?.length) section.append(node('p', 'No recorded notes.', 'placeholder'));
      for (const entry of entries || []) {
        const note = node('article', undefined, 'history-note'); note.append(node('small', describe(entry)), node('pre', entry.text || 'No notes recorded.')); section.append(note);
      }
      pane.append(section);
    }
  } catch (_) {
    if (serial === historyRequest) pane.replaceChildren(node('div', 'Recorded notes are unavailable. Select the task to retry.', 'placeholder'));
  }
}

function avatarFor(employee) {
  const wrapper = node('span', undefined, 'avatar');
  wrapper.setAttribute('aria-hidden', 'true');
  const path = artwork?.avatars?.[employee.id]?.idle || artwork?.fallback?.idle;
  const fallback = typeof path === 'string' && /^avatars\/[a-zA-Z0-9_.-]+\.svg$/.test(path) ? '/assets/' + path : null;
  const approved = employee.approved_avatar;
  const approvedUrl = approved && /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(approved.request || '') && /^[0-9a-f]{64}$/.test(approved.sha256 || '')
    ? `/api/avatar/${approved.request}/${approved.sha256}.svg` : null;
  if (approvedUrl || fallback) {
    const image = document.createElement('img');
    image.alt = ''; image.src = approvedUrl || fallback;
    image.onerror = () => {
      if (approvedUrl && fallback && image.getAttribute('src') !== fallback) image.src = fallback;
      else { image.remove(); wrapper.classList.add('fallback-avatar'); }
    };
    wrapper.append(image);
  } else wrapper.classList.add('fallback-avatar');
  return wrapper;
}

function detail(employee) {
  const pane = byId('details'); pane.replaceChildren();
  if (!employee) { pane.append(node('div', 'Select a teammate to view their assignments.', 'placeholder')); return; }
  const profile = node('div', undefined, 'profile'), icon = node('div', undefined, 'profile-icon');
  icon.append(avatarFor(employee));
  const identity = node('div');
  identity.append(node('h3', employee.name || employee.id), node('p', `${employee.role || 'Role unavailable'} · ${employee.id}`));
  profile.append(icon, identity); pane.append(profile);
  pane.append(node('div', `EMPLOYEE STATUS · ${label(employee.status).toUpperCase()}`, 'detail-label'));
  pane.append(node('div', 'ASSIGNED WORK', 'detail-label'));
  const tasks = data.tasks.filter(t => t.owner === employee.id && isCurrent(t)).sort((a,b) => (a.status === 'in_progress' ? 0 : 1) - (b.status === 'in_progress' ? 0 : 1));
  if (!tasks.length) pane.append(node('div', 'No open assignments.', 'placeholder'));
  for (const task of tasks) {
    const item = node('div', undefined, `assignment ${task.status === 'in_progress' ? 'assignment-current' : 'assignment-pending'}`);
    item.append(node('strong', task.title || task.id), node('div', `${task.project} · ${label(task.status)}`, 'status'));
    pane.append(item);
  }
  pane.append(node('div', 'RECENT SESSIONS', 'detail-label'));
  const sessions = data.sessions.filter(session => session.employee === employee.id && data.tasks.some(task => task.project === session.project && task.id === session.task && isCurrent(task))).slice(0, 3);
  if (!sessions.length) pane.append(node('div', 'No recorded sessions.', 'placeholder'));
  for (const session of sessions) {
    const execution = data.executions.find(item => item.session === session.id);
    pane.append(node('div', `${session.project} / ${session.task} · session ${label(session.status)}${execution ? ` · execution record ${label(execution.status)}` : ' · no execution record'}`, 'assignment'));
  }
}

function render() {
  if (!data) return;
  const focusKey = document.activeElement?.dataset?.focusKey;
  const openProjects = new Set([...document.querySelectorAll('.project-entry[open]')].map(item => item.dataset.project));
  byId('team-count').textContent = data.employees.length;
  byId('active-count').textContent = data.tasks.filter(task => task.status === 'in_progress').length;
  byId('pending-count').textContent = data.tasks.filter(task => task.status === 'pending').length;
  options('inbox-project', data.projects, 'All projects'); options('inbox-participant', [{id:'owner',name:'Owner'},...data.employees], 'Everyone');
  options('history-employee', data.employees, 'All employees'); options('history-project', data.projects, 'All projects'); renderHistory();
  const people = byId('people'), desks = byId('desks'); people.replaceChildren(); desks.replaceChildren();
  if (!data.employees.length) people.append(node('div', 'No registered employees.', 'placeholder'));
  if (!data.employees.some(employee => employee.id === selected)) selected = data.employees[0]?.id || null;
  const cols = Math.max(2, Math.ceil(Math.sqrt(data.employees.length * 1.5)));
  const rows = Math.max(2, Math.ceil(data.employees.length / cols));
  data.employees.forEach((employee, index) => {
    const claims = data.tasks.filter(task => task.owner === employee.id && task.status === 'in_progress');
    const claimed = claims.length > 0;
    const choose = () => { selected = employee.id; render(); };
    const person = node('button', employee.name || employee.id, `person${selected === employee.id ? ' selected' : ''}`);
    person.type = 'button'; person.onclick = choose; person.dataset.focusKey = `person:${employee.id}`;
    person.setAttribute('aria-pressed', String(selected === employee.id)); people.append(person);
    const desk = node('button', undefined, `desk${selected === employee.id ? ' selected' : ''}`);
    desk.type = 'button'; desk.onclick = choose; desk.dataset.focusKey = `desk:${employee.id}`;
    desk.setAttribute('aria-label', `Inspect ${employee.name || employee.id}${claimed ? `; claimed: ${claims[0].title || claims[0].id}${claims.length > 1 ? ` and ${claims.length - 1} more` : ''}` : '; no claimed task'}`);
    desk.setAttribute('aria-pressed', String(selected === employee.id));
    const column = index % cols, row = Math.floor(index / cols);
    desk.style.left = `${50 + (column / (cols - 1) - row / (rows - 1)) * 26}%`;
    desk.style.top = `${35 + (column / (cols - 1) + row / (rows - 1)) * 21}%`;
    const art = node('span', undefined, 'desk-art'); art.setAttribute('aria-hidden', 'true');
    art.append(node('span', undefined, 'desk-table'), node('span', undefined, 'monitor'), avatarFor(employee));
    if (claimed) {
      const text = `Claimed: ${claims[0].title || claims[0].id}${claims.length > 1 ? ` +${claims.length - 1}` : ''}`;
      const bubble = node('span', text, 'task-bubble'); bubble.title = text; bubble.setAttribute('aria-hidden', 'true'); desk.append(bubble);
    }
    desk.append(art, node('strong', employee.name || employee.id), node('small', claimed ? 'Claimed task' : 'No claimed task'));
    desks.append(desk);
  });
  detail(data.employees.find(employee => employee.id === selected));
  const timeline = byId('activity-list'); timeline.replaceChildren();
  const currentActivity = data.activity.filter(event => data.tasks.some(task => task.project === event.project && task.id === event.task && isCurrent(task)));
  if (!currentActivity.length) timeline.append(node('div','No timestamped activity recorded for current work.','placeholder activity-empty'));
  for (const event of currentActivity.slice(0, 30)) {
    const entry = node('div',undefined,'activity-row');
    const name = data.employees.find(employee => employee.id === event.employee)?.name || event.employee || 'Employee unavailable';
    const details = node('div',undefined,'activity-detail');
    details.append(node('strong',event.text),node('small',`${name} · ${event.project} / ${event.task} · ${event.source}`));
    const time = node('time',new Date(event.timestamp).toLocaleString()); time.dateTime=event.timestamp;
    entry.append(details,time); timeline.append(entry);
  }
  const projects = byId('projects'); projects.replaceChildren();
  if (!data.projects.length) projects.append(node('div', 'No projects recorded.', 'project-row'));
  for (const project of data.projects) {
    const tasks = data.tasks.filter(task => task.project === project.id && isCurrent(task)).sort((a,b) => (a.status === 'in_progress' ? 0 : 1) - (b.status === 'in_progress' ? 0 : 1));
    const entry = node('details', undefined, 'project-entry'); entry.dataset.project = project.id;
    entry.open = openProjects.has(project.id);
    const summary = node('summary', undefined, 'project-row'); summary.dataset.focusKey = `project:${project.id}`;
    const heading = node('span', undefined, 'project-heading');
    heading.append(node('strong', project.name || project.id), node('small', project.objective || project.id));
    summary.append(heading, node('span', `${tasks.length} current`, 'count'));
    entry.append(summary);
    const list = node('div', undefined, 'project-tasks');
    if (!tasks.length) list.append(node('p', 'No tasks recorded.', 'placeholder'));
    for (const task of tasks) {
      const item = node('div', undefined, `project-task ${task.status === 'in_progress' ? 'assignment-current' : 'assignment-pending'}`);
      item.append(node('span', task.title || task.id), node('small', `${task.id} · ${label(task.status)} · ${task.owner || 'Owner unavailable'}`));
      list.append(item);
    }
    entry.append(list); projects.append(entry);
  }
  if (focusKey) {
    const replacement = [...document.querySelectorAll('[data-focus-key]')].find(element => element.dataset.focusKey === focusKey);
    if (replacement) replacement.focus({preventScroll: true});
  }
}

async function refresh() {
  if (loading) return;
  loading = true;
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch('/api/snapshot', {cache: 'no-store', signal: controller.signal});
    if (!response.ok) throw new Error('unavailable');
    const snapshot = await response.json();
    if (!['employees', 'projects', 'tasks', 'sessions', 'executions', 'activity'].every(key => Array.isArray(snapshot[key]))) throw new Error('invalid snapshot');
    const generated = new Date(snapshot.generated_at);
    if (Number.isNaN(generated.getTime())) throw new Error('invalid timestamp');
    data = snapshot; lastSuccess = generated; render();
    byId('data-badge').textContent = 'SYNCED'; byId('connection').textContent = 'Connected';
    byId('connection-dot').classList.remove('offline'); byId('updated').textContent = `Updated ${lastSuccess.toLocaleString()}`;
    byId('snapshot-notice').hidden = true;
  } catch (_) {
    byId('data-badge').textContent = lastSuccess ? 'STALE' : 'UNAVAILABLE';
    byId('connection').textContent = 'Connection unavailable'; byId('connection-dot').classList.add('offline');
    byId('updated').textContent = lastSuccess ? `Last updated ${lastSuccess.toLocaleString()}` : 'No data available';
    const notice = byId('snapshot-notice'); notice.hidden = false;
    notice.textContent = lastSuccess ? 'Showing the last available snapshot. Reconnecting automatically…' : 'Organization records are unavailable. Retrying automatically…';
  } finally { clearTimeout(timer); loading = false; }
}

async function loadArtwork() {
  try {
    const response = await fetch('/assets/manifest.json', {cache: 'no-store'});
    if (response.ok) { const manifest = await response.json(); if (manifest.version === 1) { artwork = manifest; render(); } }
  } catch (_) { /* The original placeholder remains available without artwork. */ }
}
loadArtwork(); refresh(); setInterval(refresh, 5000);
setInterval(()=>{ if(currentView==='inbox' && inboxRows.length<=20) loadInbox(); },5000);
let learnData=null, learnTab='library', learnSelected=null, learnSerial=0;
const learnFields=['search','employee','project','scope','status'];
function learnReset(){ for(const f of learnFields) byId('learn-'+f).value=''; learnSelected=null; renderLearnings(); }
for(const f of learnFields) byId('learn-'+f).addEventListener(f==='search'?'input':'change',renderLearnings);
byId('learn-reset').onclick=learnReset;
byId('learn-refresh').onclick=loadLearnings;
for(const b of document.querySelectorAll('[data-learn-tab]')) b.onclick=()=>{learnTab=b.dataset.learnTab; learnReset();};
async function loadLearnings(){
  const serial=++learnSerial; byId('learn-state').textContent='Loading learning records…';
  try {
    const response=await fetch('/api/learnings',{cache:'no-store'}); if(!response.ok) throw Error();
    const result=await response.json(); if(serial!==learnSerial) return; learnData=result;
    const a=result.assessments, p=result.proposals, lib=result.library;
    byId('learn-assessed').textContent=`${a.length} observed assessment records`;
    byId('learn-outcomes').textContent=`${a.filter(x=>x.outcome==='none').length} no new lesson · ${a.filter(x=>x.outcome==='candidate').length} candidates. No new lesson is valid.`;
    byId('learn-reviewed').textContent=`${p.filter(x=>x.decision==='accept').length} accept · ${p.filter(x=>x.decision==='reject').length} reject · ${p.filter(x=>!x.decision).length} awaiting review`;
    byId('learn-published').textContent=`${lib.length} observed records · ${result.coverage.some(c=>c.source==='SQLite index' && c.state==='complete')?lib.filter(x=>x.indexed===true).length:'unknown'} present in index`;
    byId('learn-state').textContent=`${result.state==='complete'?'Available source coverage':'Partial source coverage — inspect limits'} · observed ${stamp(result.observed_at)}`;
    const rows=[...lib,...p,...a,...result.events];
    for(const [field,title] of [['employee','All employees'],['project','All projects']]){
      const key=field==='employee'?'author':'project'; const values=[...new Set(rows.map(x=>x[key]||x[field]).filter(Boolean))].sort();
      options('learn-'+field,values.map(id=>({id,name:field==='employee'?displayPerson(id):id})),title);
    }
    const coverage=byId('learn-coverage'); coverage.replaceChildren();
    for(const c of result.coverage) coverage.append(node('p',`${c.source}: ${c.state}${c.records===undefined?'':` · ${c.records} records`}${c.unreadable?` · ${c.unreadable} unreadable`:''}`));
    renderLearnings();
  } catch(_){ if(serial!==learnSerial) return; learnData=null; learnSelected=null;
    byId('learn-state').textContent='Learning records unavailable. Refresh / retry to reconnect.';
    for(const id of ['assessed','reviewed','published']) byId('learn-'+id).textContent='Unavailable';
    byId('learn-outcomes').textContent='Assessment coverage unavailable.';
    byId('learn-coverage').replaceChildren(node('p','Current source coverage unavailable. Refresh / retry to reconnect.'));
    byId('learn-list').replaceChildren(); byId('learn-detail').textContent='Records unavailable.'; byId('learn-count').textContent=''; byId('learn-retrieval').hidden=true;
  }
}
function renderLearnings(){
  if(!learnData) return;
  for(const b of document.querySelectorAll('[data-learn-tab]')) b.setAttribute('aria-pressed',String(b.dataset.learnTab===learnTab));
  const filter=Object.fromEntries(learnFields.map(f=>[f,byId('learn-'+f).value]));
  let rows=learnTab==='library'?learnData.library:learnTab==='pending'?learnData.proposals.filter(x=>!x.decision):learnTab==='proposals'?learnData.proposals:learnTab==='assessments'?learnData.assessments:learnData.events;
  const total=rows.length;
  rows=rows.filter(x=>(!filter.employee || (x.author||x.employee)===filter.employee)&&(!filter.project||x.project===filter.project)&&(!filter.scope||x.scope===filter.scope)&&
    (!filter.status ? (learnTab!=='library'||x.recallable) : filter.status==='all'||(x.status||x.outcome)===filter.status)&&
    (!filter.search || [x.title,x.task,x.id,x.proposal,x.session,...(x.paths||[])].filter(Boolean).join(' ').toLowerCase().includes(filter.search.toLowerCase())));
  byId('learn-count').textContent=`${rows.length} matching records · ${total} in this view · process totals above describe available organization records.`;
  const metrics=byId('learn-retrieval'); metrics.hidden=learnTab!=='retrieval'; metrics.replaceChildren();
  if(learnTab==='retrieval'){
    const m=learnData.retrieval;
    metrics.append(node('p',m?`${m.builds} context builds / ${m.sessions} unique sessions; ${m.builds_with_paths} valid builds / ${m.sessions_with_paths} sessions with paths; ${m.distinct_paths} distinct selected paths / ${m.path_appearances} repeated path appearances. ${m.malformed_builds} malformed build lists. Historical event window: ${stamp(m.window_start)} — ${stamp(m.window_end)}.`:'Context telemetry unavailable.'));
    metrics.append(node('p','Counts cover all selected memory paths, including project decisions. Inclusion does not prove model delivery, reading, influence, competence or application. Application to work: not tracked. Filters change events below, not these organization totals.'));
  }
  const list=byId('learn-list'); list.replaceChildren();
  if(!rows.some(x=>String(x.id)===learnSelected)){learnSelected=null; byId('learn-detail').textContent='Select a record to inspect its lineage.';}
  if(!rows.length) list.append(node('p',total?'No records match these filters. Reset to broaden the view.':'No records available in this view. Check source coverage.','placeholder'));
  for(const x of rows){
    const b=node('button',undefined,'history-task'); b.type='button'; b.setAttribute('aria-pressed',String(String(x.id)===learnSelected));
    b.append(node('strong',x.title|| (x.outcome?`Assessment: ${x.outcome==='none'?'No new lesson':x.outcome}`:`Context build ${x.id}`)),node('small',`${displayPerson(x.author||x.employee)} · ${x.project||'Project unavailable'} · ${x.task||'Task unavailable'}`),node('small',`${x.scope||'Recorded evidence'} · ${x.status||x.outcome||stamp(x.created_at)}${x.issues?.length?' · Evidence needs attention':''}`));
    b.onclick=()=>{learnSelected=String(x.id);renderLearnings();showLearning(x);byId('learn-detail').focus({preventScroll:true});if(innerWidth<=900)byId('learn-detail').scrollIntoView({behavior:'smooth',block:'start'});};list.append(b);
  }
  if(learnSelected){const chosen=rows.find(x=>String(x.id)===learnSelected);if(chosen)showLearning(chosen);}
}
function showLearning(x){
  const pane=byId('learn-detail');pane.replaceChildren(node('h3',x.title||x.outcome||`Context build ${x.id}`));
  const para=(title,value)=>{pane.append(node('h4',title),node('pre',value===null||value===undefined?'Unavailable':Array.isArray(value)?value.join('\n'):String(value)));};
  para('Visibility',x.visibility||'Recorded metadata; no private source bodies');
  para('Source identity',`${x.id}\nAuthor: ${x.author||x.employee||'unavailable'}\nProject/task: ${x.project||'unavailable'} / ${x.task||'unavailable'}`);
  if(x.outcome){para('Assessment',`${x.outcome}\nAssessment date: unavailable\nSession: ${x.session}\nSession join: ${x.session_present?'present':'unavailable'}\nProposal: ${x.proposal||'none'}\nProposal hash: ${x.proposal_sha256||'unavailable'}`);}
  if('body'in x || 'guidance'in x){para('Guidance',x.body||x.guidance||'Content redacted or unavailable');para('Limitations',x.limitations||'Redacted or unavailable');}
  para('Integrity observations',x.issues?.length?x.issues:'No discrepancy detected in available checks');
  if('indexed'in x)para('Publication and index',`Status: ${x.status}\nRecall eligible: ${x.recallable}\nIndex path present: ${x.indexed===null?'unknown':x.indexed}\nReplacement: ${x.replacements.join(', ')||'none recorded'}`);
  const lineage=x.lineage||x;
  if(lineage.proposal){para('Proposal → independent review → publication',`Proposal: ${lineage.proposal}\nReference: ${lineage.id}\nSHA256: ${lineage.sha256||'unavailable'}\nRequested scope: ${lineage.scope||'unavailable'}\nReviewer: ${lineage.reviewer||'unavailable'}\nDecision: ${lineage.decision||'pending'}\nReviewed: ${lineage.reviewed_at||'unavailable'}\nReview path: ${lineage.review_path||'unavailable'}\nPublications: ${(lineage.publications||[]).join(', ')||'none located'}\nSupersedes: ${lineage.supersedes||'none recorded'}`);para('Evidence references',(lineage.sources||[]).map(s=>`${s.path}\nSHA256 ${s.sha256||'unavailable'}`).join('\n')||'Private evidence redacted / unavailable');}
  const navigate=(title,tab,id)=>{const b=node('button',title,'inbox-action');b.type='button';b.onclick=()=>{learnTab=tab;for(const f of learnFields)byId('learn-'+f).value='';learnSelected=String(id);renderLearnings();pane.focus({preventScroll:true});};pane.append(b);};
  if(x.outcome && x.proposal){const proposal=learnData.proposals.find(p=>p.proposal===x.proposal && p.author===x.author);if(proposal)navigate('Open exact candidate proposal','proposals',proposal.id);}
  if(x.proposal && x.lineage)navigate('Open proposal and review','proposals',x.proposal);
  for(const id of lineage.publications||[])navigate('Open published record','library',id);
  const related=learnData.proposals.filter(p=>p.id!==lineage.id && p.title===x.title && p.author===x.author);
  if(related.length){para('Related catalog records','Exact title and author match only. Separate proposals retain their own decisions; this does not establish supersession.');for(const p of related)navigate(`${p.proposal} · ${p.status}`,'proposals',p.id);}
  if(lineage.reuse)para('Exact learning reused',`Marker: ${lineage.reuse.marker}\nExisting publication: ${lineage.reuse.memory}\nMemory SHA256: ${lineage.reuse.memory_sha256}\nThe original publication keeps its own author and review provenance.`);
  for(const reused of x.reused_by||[])navigate(`Reused by ${reused.proposal} · ${reused.status}`,'proposals',reused.id);
  if(x.paths)para('Selected paths',x.paths);
  if(x.created_at)para('Inclusion event',`${x.created_at}\nSession: ${x.session}`);
  if(learnTab==='library'){
    const events=learnData.events.filter(e=>e.paths.includes(x.path));para('Recorded context inclusion',events.length?`${events.length} builds mention this path. Latest recorded event: ${events.map(e=>e.created_at).sort().at(-1)}. Application to work: not tracked.`:'No inclusion found in available context records. Application to work: not tracked.');
  }
}
setInterval(()=>{if(currentView==='learnings')loadLearnings();},30000);
