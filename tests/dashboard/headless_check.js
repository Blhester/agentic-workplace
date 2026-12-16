// Dependency-free Chrome DevTools Protocol checks against a synthetic fixture.
const fs = require('fs');
const [port, url, output] = process.argv.slice(2);
const assert = (ok, message) => { if (!ok) throw new Error(message); };
async function main() {
  const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method: 'PUT'})).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let sequence = 0; const pending = new Map();
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const entry = pending.get(message.id); pending.delete(message.id);
    message.error ? entry.reject(new Error(message.error.message)) : entry.resolve(message.result);
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++sequence; pending.set(id, {resolve, reject}); socket.send(JSON.stringify({id, method, params}));
  });
  const evaluate = async expression => {
    const result = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  };
  try {
    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await send('Page.navigate',{url});
    let ready = false;
    for (let i = 0; i < 100; i++) {
      ready = await evaluate("document.readyState === 'complete' && document.getElementById('connection')?.textContent === 'Connected' && document.querySelectorAll('.desks .avatar img').length === 4");
      if (ready) break;
      await new Promise(resolve => setTimeout(resolve,100));
    }
    assert(ready,'snapshot or avatar manifest did not load');
    assert(await evaluate("document.querySelectorAll('.person').length === 4"),'employee count');
    assert(await evaluate("document.querySelector('.scene svg') !== null"),'isometric scene');
    assert(await evaluate("document.querySelectorAll('.desk[aria-label][aria-pressed]').length === 4 && document.querySelector('.scene-footer').textContent.includes('Claimed does not mean executing')"),'accessible labels or execution disclaimer');
    const focus = await evaluate(`(async()=>{const b=document.querySelectorAll('.person')[1];b.focus();b.click();await refresh();return [document.activeElement.dataset.focusKey,document.querySelectorAll('.person')[1].getAttribute('aria-pressed')];})()`);
    assert(focus[0] === 'person:emp-8002' && focus[1] === 'true','focus or selection lost on refresh');
    assert(await evaluate(`(()=>{const a=[...document.querySelectorAll('#details .assignment')];return a[0].textContent.includes('Fixture task') && a[0].classList.contains('assignment-current') && a[1].textContent.includes('Pending task') && a[1].classList.contains('assignment-pending') && !document.querySelector('#details').textContent.includes('Finished task') && !document.querySelector('#details').textContent.includes('Dismissed task') && [...document.querySelectorAll('.task-bubble')].some(x=>x.textContent.includes('Fixture task'));})()`),'current ordering, colours, bubble or overview filtering');
    const project = await evaluate(`(async()=>{const x=document.querySelector('.project-entry');x.open=true;x.querySelector('summary').focus();await refresh();return [document.querySelector('.project-entry').open,document.activeElement.dataset.focusKey];})()`);
    assert(project[0] && project[1] === 'project:p1','project expansion/focus lost on refresh');
    assert(await evaluate("!document.querySelector('#projects').textContent.includes('Finished task') && !document.querySelector('#projects').textContent.includes('Dismissed task')"),'history leaked into projects overview');
    const history = await evaluate(`(async()=>{document.getElementById('nav-history').click();const b=[...document.querySelectorAll('.history-task')].find(x=>x.textContent.includes('Finished task'));if(!b)return [];b.click();for(let i=0;i<100;i++){if(document.getElementById('history-detail').textContent.includes('Saved evidence'))break;await new Promise(r=>setTimeout(r,50));}return [document.getElementById('overview-view').hidden,document.getElementById('history-detail').textContent,document.getElementById('history-list').textContent];})()`);
    assert(history[0] && history[1].includes('Saved checkpoint') && history[1].includes('Saved evidence') && history[1].includes('Review note') && history[2].includes('Dismissed task'),'history navigation or evidence');
    assert(await evaluate("document.getElementById('page-breadcrumb').textContent.includes('TASK HISTORY') && document.getElementById('page-title').textContent === 'Task history'"),'history page breadcrumb or heading');
    const inbox=await evaluate(`(async()=>{document.getElementById('nav-inbox').click();for(let i=0;i<100 && !document.querySelector('.inbox-thread');i++)await new Promise(r=>setTimeout(r,50));const t=document.querySelector('.inbox-thread');if(!t)return [];t.click();for(let i=0;i<100&&!document.getElementById('inbox-detail').textContent.includes('Hello from Oliver');i++)await new Promise(r=>setTimeout(r,50));return [document.getElementById('inbox-view').hidden,document.getElementById('inbox-detail').textContent,document.querySelector('#inbox-detail img')===null,document.getElementById('page-title').textContent];})()`);
    assert(!inbox[0] && inbox[1].includes('Hello from Oliver') && inbox[1].includes('fetch attempted') && inbox[2] && inbox[3]==='Team inbox','inbox thread, receipt or safe rendering');
    // Synthetic catalog: exercise learning navigation and privacy without a live organization.
    await evaluate(`(()=>{window.__originalFetch=window.fetch; const fixture={state:'complete',observed_at:'2026-01-01T00:00:00Z',coverage:[{source:'SQLite index',state:'complete'}],events:[],retrieval:null,assessments:[{id:'assessment-1',outcome:'none',author:'emp-8002',session:'fixture-session'}],proposals:[{id:'proposal-1',proposal:'proposal-1',title:'Fixture proposal',author:'emp-8002',decision:null}],library:[{id:'library-1',title:'Fixture guidance',author:'emp-8002',scope:'company',status:'validated',recallable:true,indexed:true,replacements:[],issues:[],body:'Synthetic guidance',path:'company/knowledge/fixture.md'},{id:'library-2',title:'Private fixture',author:'emp-8002',scope:'personal',status:'validated',recallable:true,indexed:false,replacements:[],issues:[],body:null,visibility:'Personal content redacted',path:'employees/fixture/private.md'}]};window.fetch=(...args)=>args[0]==='/api/learnings'?Promise.resolve(new Response(JSON.stringify(fixture),{status:200,headers:{'Content-Type':'application/json'}})):window.__originalFetch(...args);})()`);
    const lessons=await evaluate(`(async()=>{document.getElementById('nav-learnings').click();for(let i=0;i<100&&!document.querySelector('#learn-list button');i++)await new Promise(r=>setTimeout(r,20));const first=document.querySelector('#learn-list button');if(!first)return [];first.click();const shown=document.getElementById('learn-detail').textContent;document.getElementById('learn-search').value='no-such-fixture';document.getElementById('learn-search').dispatchEvent(new Event('input'));const empty=document.getElementById('learn-list').textContent;document.getElementById('learn-reset').click();document.getElementById('learn-scope').value='personal';document.getElementById('learn-scope').dispatchEvent(new Event('change'));document.querySelector('#learn-list button').click();const redacted=document.getElementById('learn-detail').textContent;document.querySelector('[data-learn-tab="pending"]').click();const pending=document.getElementById('learn-list').textContent;window.fetch=(...a)=>a[0]==='/api/learnings'?Promise.resolve(new Response('',{status:503})):window.__originalFetch(...a);await loadLearnings();const unavailable=document.getElementById('learn-state').textContent;window.fetch=window.__originalFetch;return [shown,empty,redacted,pending,unavailable];})()`);
    assert(lessons[0].includes('Synthetic guidance') && lessons[1].includes('No records match') && lessons[2].includes('redacted') && lessons[3].includes('Fixture proposal') && lessons[4].includes('unavailable'),'learning navigation, filtering, redaction, pending review or failure');
    await evaluate("document.getElementById('nav-overview').click()");
    assert(await evaluate("document.getElementById('page-breadcrumb').textContent.includes('OVERVIEW') && document.getElementById('page-title').textContent.includes('Good to see you')"),'overview page breadcrumb or heading');
    const reconnect = await evaluate(`(async()=>{const old=window.fetch;window.fetch=(...a)=>a[0]==='/api/snapshot'?Promise.resolve(new Response('',{status:503})):old(...a);await refresh();const stale=document.getElementById('data-badge').textContent;window.fetch=old;await refresh();return [stale,document.getElementById('data-badge').textContent];})()`);
    assert(reconnect[0] === 'STALE' && reconnect[1] === 'SYNCED','disconnect/reconnect');
    const empty = await evaluate(`(async()=>{const old=window.fetch;window.fetch=(...a)=>a[0]==='/api/snapshot'?Promise.resolve(new Response(JSON.stringify({generated_at:new Date().toISOString(),employees:[],projects:[],tasks:[],sessions:[],executions:[],activity:[]}),{status:200,headers:{'Content-Type':'application/json'}})):old(...a);await refresh();const result=[document.getElementById('people').textContent,document.getElementById('projects').textContent,document.getElementById('activity-list').textContent];window.fetch=old;await refresh();return result;})()`);
    assert(empty[0].includes('No registered employees') && empty[1].includes('No projects recorded') && empty[2].includes('No timestamped activity'),'empty snapshot');
    await evaluate('window.__reloadSentinel=true'); await send('Page.reload');
    let reloaded = false;
    for (let i=0; i<100; i++) { reloaded=await evaluate("window.__reloadSentinel !== true && document.getElementById('connection')?.textContent === 'Connected' && document.querySelectorAll('.person').length === 4"); if(reloaded) break; await new Promise(resolve=>setTimeout(resolve,100)); }
    assert(reloaded,'reload did not reconstruct the snapshot');
    if (output) fs.writeFileSync(output + '-desktop.png', Buffer.from((await send('Page.captureScreenshot',{format:'png'})).data,'base64'));
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    const mobile = await evaluate("[document.documentElement.scrollWidth,document.documentElement.clientWidth,document.querySelector('.scene-wrap').scrollWidth,document.querySelector('.scene-wrap').clientWidth,document.querySelector('.scene-wrap').tabIndex,document.querySelector('.scene-hint').textContent]");
    assert(mobile[0] <= mobile[1] && mobile[2] > mobile[3] && mobile[4] === 0 && mobile[5].includes('Scroll sideways'),'mobile overflow or scroll access');
    await evaluate("document.getElementById('nav-inbox').click()");
    assert(await evaluate('document.documentElement.scrollWidth <= document.documentElement.clientWidth'),'mobile inbox overflow');
    if (output) fs.writeFileSync(output + '-mobile.png', Buffer.from((await send('Page.captureScreenshot',{format:'png'})).data,'base64'));
    console.log('Headless desktop, mobile, focus, selection, art and reconnect checks passed.');
  } finally { socket.close(); }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
