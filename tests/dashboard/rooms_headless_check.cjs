// UI-ROOMS-001 browser checks: dependency-free Chrome DevTools Protocol against a disposable fixture.
// Same mechanism as headless_check.js: a local server, a headless browser, no desktop window.
const fs = require('fs');
const path = require('path');
const [port, url, mode, output] = process.argv.slice(2);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
let failures = 0, passed = 0;

async function main() {
  const target = await (await fetch('http://127.0.0.1:' + port + '/json/new?about:blank', {method: 'PUT'})).json();
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let sequence = 0; const pending = new Map();
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (!message.id || !pending.has(message.id)) return;
    const entry = pending.get(message.id); pending.delete(message.id);
    message.error ? entry.reject(new Error(message.error.message)) : entry.resolve(message.result);
  };
  const send = (method, params) => new Promise((resolve, reject) => { const id = ++sequence; pending.set(id, {resolve, reject}); socket.send(JSON.stringify({id, method, params: params || {}})); });
  const evaluate = async expression => {
    const result = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (result.exceptionDetails) throw new Error((result.exceptionDetails.exception && result.exceptionDetails.exception.description) || result.exceptionDetails.text);
    return result.result.value;
  };
  const run = (fn, ...args) => evaluate('(' + fn.toString() + ')(' + args.map(a => JSON.stringify(a)).join(',') + ')');
  const check = async (name, fn, ...args) => {
    let value;
    try { value = await run(fn, ...args); } catch (error) { value = 'error: ' + error.message; }
    if (value === true) { passed += 1; console.log('ok - ' + name); }
    else { failures += 1; console.log('not ok - ' + name + ' :: ' + JSON.stringify(value).slice(0, 600)); }
  };
  const key = async (keyName, code, vk, shift) => {
    const base = {key: keyName, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers: shift ? 8 : 0};
    const text = keyName === 'Enter' ? {type: 'keyDown', text: '\r', unmodifiedText: '\r'} : {type: 'rawKeyDown'};
    await send('Input.dispatchKeyEvent', Object.assign(text, base));
    await send('Input.dispatchKeyEvent', Object.assign({type: 'keyUp'}, base));
    await sleep(30);
  };
  const tap = async (x, y) => {
    for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1});
    await sleep(60);
  };
  const shot = async name => {
    if (!output) return;
    await sleep(250);
    const image = await send('Page.captureScreenshot', {format: 'png', captureBeyondViewport: false});
    fs.writeFileSync(path.join(output, name + '.png'), Buffer.from(image.data, 'base64'));
    console.log('screenshot ' + name);
  };
  const viewport = (width, height, mobile) => send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: !!mobile});
  const waitFor = async (fn, ...args) => { for (let i = 0; i < 150; i += 1) { try { if (await run(fn, ...args) === true) return true; } catch (_) {} await sleep(100); } return false; };
  const ready = () => document.readyState === 'complete' && document.getElementById('connection').textContent === 'Connected' && document.querySelectorAll('#room-tabs [role="tab"]').length > 0
    && [...document.querySelectorAll('#desks img')].every(image => image.complete);
  try {
    await send('Page.enable'); await send('Runtime.enable');
    await viewport(1440, 900, false);
    await send('Page.navigate', {url});
    if (!await waitFor(ready)) throw new Error('dashboard did not load rooms');
    if (mode === 'cloned') await cloned(check, run, waitFor);
    else await workplace({check, run, evaluate, send, key, tap, shot, viewport, waitFor, ready});
  } finally { socket.close(); }
  console.log(passed + ' passed, ' + failures + ' failed');
  if (failures) process.exitCode = 1; else console.log('Rooms browser checks passed.');
}

async function cloned(check, run, waitFor) {
  await check('cloned organization: tabs derived from records only', () => {
    const labels = [...document.querySelectorAll('#room-tabs [role="tab"]')].map(tab => tab.querySelector('.rm-tab-label').textContent);
    const wanted = ['Operations', 'Sales', 'Support', 'Web Design', 'Website Designer', 'Unassigned'];
    return JSON.stringify(labels) === JSON.stringify(wanted) || labels;
  });
  await check('cloned organization: inactive department gets no tab, counts in names', () => {
    const tabs = [...document.querySelectorAll('#room-tabs [role="tab"]')];
    const support = document.getElementById('room-tab-support');
    return !tabs.some(tab => /Customer Success/.test(tab.textContent)) && support.getAttribute('aria-label') === 'Support, 2 people, 1 claimed'
      && document.getElementById('room-tab-web-design').getAttribute('aria-label') === 'Web Design, 2 people, 1 awaiting review' || tabs.map(t => t.getAttribute('aria-label'));
  });
  await check('cloned organization: unassigned room seats the person with no department or role', async () => {
    document.getElementById('room-tab-unassigned').click();
    await new Promise(r => setTimeout(r, 50));
    const names = [...document.querySelectorAll('#desks .rm-seat[data-employee] .rm-name')].map(n => n.textContent);
    return location.hash === '#office/room=unassigned' && JSON.stringify(names) === '["Tao"]' && document.querySelectorAll('#desks .rm-vacant').length === 3 || [location.hash, names];
  });
  await check('cloned organization: no approved sprite means the neutral kit placeholder at the desk', () => {
    const image = document.querySelector('#desks .rm-seat[data-employee] .rm-character');
    return !!image && image.getAttribute('src') === '/assets/rooms/characters/placeholder.png' && image.naturalWidth === 96 || (image && image.getAttribute('src'));
  });
}

async function workplace(t) {
  const {check, run, key, tap, shot, viewport, waitFor, ready} = t;
  const frame = async () => { await viewport(1440, 1080, false); await run(() => { const top = document.querySelector('.office-panel').getBoundingClientRect().top + scrollY; window.scrollTo(0, Math.max(0, top - 16)); WorkplaceRooms.place(); }); await new Promise(r => setTimeout(r, 200)); };
  await check('every seat sprite and kit layer loaded with native 96px art', () => {
    const images = [...document.querySelectorAll('#desks .rm-art img')];
    return images.length > 0 && images.every(image => image.complete && image.naturalWidth === 96 && image.naturalHeight === 96) || images.filter(i => i.naturalWidth !== 96).map(i => i.src);
  });
  await check('tabs are exactly the runtime snapshot rooms, in order, with counts', async () => {
    const snap = await (await fetch('/api/snapshot', {cache: 'no-store'})).json();
    const tabs = [...document.querySelectorAll('#room-tabs [role="tab"]')];
    const got = tabs.map(tab => [tab.id, tab.querySelector('.rm-tab-label').textContent, tab.querySelector('.rm-tab-count').textContent]);
    const want = snap.rooms.map(room => ['room-tab-' + room.id, room.label, String(room.counts.people)]);
    return JSON.stringify(got) === JSON.stringify(want) || [got, want];
  });
  await check('tablist semantics: role, label, roving tabindex, aria-controls', () => {
    const list = document.getElementById('room-tabs'), tabs = [...list.querySelectorAll('[role="tab"]')];
    const selected = tabs.filter(tab => tab.getAttribute('aria-selected') === 'true');
    const panel = document.getElementById('room-panel');
    return list.getAttribute('role') === 'tablist' && list.getAttribute('aria-label') === 'Office rooms' && selected.length === 1 && selected[0].tabIndex === 0
      && tabs.filter(tab => tab.tabIndex === -1).length === tabs.length - 1 && tabs.every(tab => tab.tagName === 'BUTTON' && tab.getAttribute('aria-controls') === 'room-panel')
      && panel.getAttribute('role') === 'tabpanel' && panel.getAttribute('aria-labelledby') === selected[0].id && panel.tabIndex === -1;
  });
  await check('first load selects the first room and records it in the URL', () => location.hash === '#office/room=animation' && document.getElementById('room-tab-animation').getAttribute('aria-selected') === 'true' || location.hash);
  await check('tab accessible names include people, claimed and awaiting review counts; sub line text', () => {
    const tab = document.getElementById('room-tab-engineering');
    return tab.getAttribute('aria-label') === 'Engineering, 3 people, 2 claimed, 1 awaiting review' && tab.querySelector('.rm-tab-sub').textContent === '2 claimed · 1 review' && tab.title === 'Engineering'
      && document.getElementById('room-tab-audio').querySelector('.rm-tab-sub') === null || tab.getAttribute('aria-label');
  });
  await check('clicking a tab switches the room and pushes a history entry', async () => {
    const before = history.length;
    document.getElementById('room-tab-engineering').click();
    await new Promise(r => setTimeout(r, 50));
    const panel = document.getElementById('room-panel');
    return location.hash === '#office/room=engineering' && history.length === before + 1 && panel.getAttribute('aria-labelledby') === 'room-tab-engineering'
      && document.getElementById('room-head').textContent.startsWith('Engineering') || [location.hash, history.length, before];
  });
  await check('room shows complete 4-desk module with people in id order and one vacant seat', () => {
    const seats = [...document.querySelectorAll('#desks .rm-seat')];
    const people = seats.filter(seat => seat.dataset.employee).map(seat => seat.querySelector('.rm-name').textContent);
    const vacant = seats.filter(seat => seat.classList.contains('rm-vacant'));
    return seats.length === 4 && JSON.stringify(people) === '["Alex","Jordan","Sam"]' && vacant.length === 1 && vacant[0].tagName === 'DIV' && vacant[0].textContent === 'Vacant'
      && !vacant[0].querySelector('.rm-character') && vacant[0].querySelector('img').getAttribute('src') === '/assets/rooms/environment/workstation-vacant.png' && document.querySelectorAll('#desks .rm-module').length === 1 || [seats.length, people];
  });
  await check('seats stack workstation-back, workstation-desk and the approved generated character at 192px, pixelated', () => {
    const desk = document.querySelector('#desks .rm-seat[data-employee="emp-0002"]');
    const images = [...desk.querySelectorAll('.rm-art img')];
    const sources = images.map(image => image.getAttribute('src'));
    const rect = images[2].getBoundingClientRect();
    return sources[0] === '/assets/rooms/environment/workstation-back.png' && sources[1] === '/assets/rooms/environment/workstation-desk.png' && /^\/api\/room-sprite\/emp-0002\/desk\/[0-9a-f]{64}\.png$/.test(sources[2])
      && rect.width === 192 && rect.height === 192 && getComputedStyle(images[2]).imageRendering === 'pixelated' && getComputedStyle(document.getElementById('room-stage')).imageRendering === 'pixelated' || sources;
  });
  await check('statuses are text plus kit symbol; both claimed and review shown; no claim never says idle', () => {
    const lines = id => [...document.querySelector('#desks .rm-seat[data-employee="' + id + '"]').querySelectorAll('.rm-st')].map(line => [line.querySelector('img') ? line.querySelector('img').getAttribute('src') : line.querySelector('.rm-sym').textContent, line.textContent]);
    const alex = lines('emp-0002'), sam = lines('emp-0007');
    const text = document.getElementById('desks').textContent;
    return alex.length === 1 && alex[0][0] === '/assets/rooms/status/claimed.png' && alex[0][1] === 'Claimed: Implement V2 dynamic tabbed rooms in the Office view'
      && sam.length === 2 && sam[0][0] === '/assets/rooms/status/awaiting-review.png' && sam[0][1] === 'Awaiting review' && sam[1][0] === '/assets/rooms/status/no-claim.png' && sam[1][1] === 'No claim'
      && !/\bidle\b/i.test(text) || [alex, sam];
  });
  await check('desk is a dialog-opening button with a full accessible name and presence sentence', () => {
    const desk = document.querySelector('#desks .rm-seat[data-employee="emp-0002"]');
    return desk.tagName === 'BUTTON' && desk.getAttribute('aria-haspopup') === 'dialog' && desk.getAttribute('aria-controls') === 'pop' && desk.getAttribute('aria-expanded') === 'false'
      && desk.getAttribute('aria-label').startsWith('Alex, Software Engineer. Claimed: Implement V2 dynamic tabbed rooms in the Office view. Working in Grok Bot.') && desk.getAttribute('aria-label').endsWith('Opens character stats.') || desk.getAttribute('aria-label');
  });
  await check('no stat, score or token count on desks or tabs', () => {
    const text = document.getElementById('desks').textContent + ' ' + document.getElementById('room-tabs').textContent;
    return !/%|Composite|accuracy|tokens|\d{1,3},\d{3}|\b0\.\d\d\b/i.test(text) || text;
  });
  await run(() => document.getElementById('room-tab-engineering').focus());
  const historyBefore = await run(() => history.length);
  await key('ArrowRight', 'ArrowRight', 39);
  await check('ArrowRight selects and focuses the next tab', () => location.hash === '#office/room=game-design' && document.activeElement.id === 'room-tab-game-design' && document.activeElement.getAttribute('aria-selected') === 'true' && document.activeElement.tabIndex === 0 || [location.hash, document.activeElement.id]);
  await key('End', 'End', 35);
  await check('End goes to the last tab', () => document.activeElement.id === 'room-tab-quality' && location.hash === '#office/room=quality' || document.activeElement.id);
  await key('ArrowRight', 'ArrowRight', 39);
  await check('ArrowRight wraps to the first tab', () => document.activeElement.id === 'room-tab-animation' || document.activeElement.id);
  await key('ArrowLeft', 'ArrowLeft', 37);
  await check('ArrowLeft wraps to the last tab', () => document.activeElement.id === 'room-tab-quality' || document.activeElement.id);
  await key('Home', 'Home', 36);
  await check('Home goes to the first tab and arrows did not flood history', (before) => document.activeElement.id === 'room-tab-animation' && history.length === before || [document.activeElement.id, history.length, before], historyBefore);
  await run(() => document.getElementById('room-tab-engineering').focus());
  await key('Enter', 'Enter', 13);
  await check('Enter activates the focused tab', () => location.hash === '#office/room=engineering' && document.getElementById('room-tab-engineering').getAttribute('aria-selected') === 'true');
  await key('Tab', 'Tab', 9);
  await check('Tab leaves the tablist into the panel desks in reading order', () => document.activeElement.dataset.focusKey === 'desk:emp-0002' || document.activeElement.outerHTML.slice(0, 120));
  await check('Back moves to the previously chosen room', async () => {
    history.back(); await new Promise(r => setTimeout(r, 300));
    const back = location.hash;
    history.forward(); await new Promise(r => setTimeout(r, 300));
    return back !== '#office/room=engineering' && location.hash === '#office/room=engineering' && document.getElementById('room-tab-engineering').getAttribute('aria-selected') === 'true' || [back, location.hash];
  });

  // Character stats pop-up with telemetry present.
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').click());
  await check('desk click opens the non-modal stats dialog beside the seat and the existing details', () => {
    const pop = document.getElementById('pop'), desk = document.querySelector('#desks .rm-seat[data-employee="emp-0002"]');
    const p = pop.getBoundingClientRect(), a = desk.querySelector('.rm-art').getBoundingClientRect();
    return !pop.hidden && pop.getAttribute('role') === 'dialog' && pop.getAttribute('aria-modal') === 'false' && document.getElementById(pop.getAttribute('aria-labelledby')).textContent === 'Alex'
      && document.getElementById(pop.getAttribute('aria-describedby')).textContent.startsWith('As of ') && desk.getAttribute('aria-expanded') === 'true'
      && document.activeElement === pop.querySelector('.rm-x') && pop.dataset.side === 'right' && p.left >= a.right && p.left - a.right <= 16 && p.right <= innerWidth - 7 && p.top >= 7 && p.bottom <= innerHeight - 7
      && document.querySelector('#details h3').textContent === 'Alex' || [pop.hidden, pop.dataset.side, p.left, a.right, p.right, p.top, p.bottom, document.activeElement.className];
  });
  await check('pop-up shows predicted vs elapsed, current-task vs total tokens and the total accuracy score', () => {
    const pop = document.getElementById('pop');
    const tiles = [...pop.querySelectorAll('.rm-tile')].map(tile => tile.querySelector('.rm-k').textContent + '=' + tile.querySelector('.rm-v').textContent);
    const text = pop.textContent;
    return tiles[0] === 'Predicted=2h 30m' && /^Elapsed=1h 1\dm$/.test(tiles[1]) && tiles[2] === 'Current task=21,370' && tiles[3] === 'Total=≥ 166,370'
      && /UI-ROOMS-001 · Implement V2 dynamic tabbed rooms/.test(text) && /\d+% of prediction used · 1h \d\dm left/.test(text) && text.includes('committed before work') && text.includes('since claim at ')
      && text.includes('● observed · 18,240 in · 3,130 out') && text.includes('observed 3 of 4 sessions') && /\b9[0-9]%/.test(pop.querySelector('.rm-big').textContent)
      && text.includes('average of 2 scored tasks') && /Composite 0\.\d\d · latest 0\.\d\d · 1 incomplete not counted/.test(text) && pop.querySelectorAll('.rm-meter b').length === 10
      && pop.querySelector('.rm-chip-room').textContent === 'Engineering' && pop.textContent.includes('Working in Grok Bot') && text.includes('records, not live process checks') || [tiles, text.slice(0, 500)];
  });
  await check('pop-up portrait is the approved generated 48px portrait at 2x', async () => {
    const image = document.querySelector('#pop .rm-frame img');
    for (let i = 0; i < 40 && !(image.complete && image.naturalWidth); i += 1) await new Promise(r => setTimeout(r, 50));
    const rect = image.getBoundingClientRect();
    return /^\/api\/room-sprite\/emp-0002\/portrait\/[0-9a-f]{64}\.png$/.test(image.getAttribute('src')) && image.naturalWidth === 48 && rect.width === 96 && rect.height === 96 || image.getAttribute('src');
  });
  await check('breakdown lists four input means with weights read from telemetry.weights', async () => {
    const summary = document.querySelector('#pop .rm-breakdown summary'); summary.click(); await new Promise(r => setTimeout(r, 50));
    const snap = await (await fetch('/api/snapshot', {cache: 'no-store'})).json();
    const rows = [...document.querySelectorAll('#pop .rm-breakdown tr')].map(row => row.textContent);
    const w = snap.telemetry.weights;
    return rows.length === 4 && rows[0].endsWith('weight ' + w.token_prediction_accuracy.toFixed(2)) && rows[2].startsWith('Completion') && rows[2].endsWith('weight ' + w.completion_factor.toFixed(2)) || rows;
  });
  await check('pop-up stays open and updates in place across a refresh, keeping the breakdown open', async () => {
    await refresh();
    const pop = document.getElementById('pop');
    return !pop.hidden && pop.querySelector('.rm-breakdown').open && document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').getAttribute('aria-expanded') === 'true';
  });
  await run(() => { const d = document.querySelector('#pop .rm-breakdown'); d.open = false; document.querySelector('#pop .rm-x').focus(); });
  await key('Tab', 'Tab', 9);
  await check('Tab cycles to Breakdown', () => document.activeElement.dataset.popKey === 'breakdown' || document.activeElement.outerHTML.slice(0, 80));
  await key('Tab', 'Tab', 9);
  await check('Tab cycles to Full telemetry', () => document.activeElement.dataset.popKey === 'full');
  await key('Tab', 'Tab', 9);
  await check('Tab wraps back to close', () => document.activeElement.dataset.popKey === 'close');
  await key('Tab', 'Tab', 9, true);
  await check('Shift+Tab wraps backwards', () => document.activeElement.dataset.popKey === 'full');
  await key('Escape', 'Escape', 27);
  await check('Escape closes and returns focus to the same desk', () => document.getElementById('pop').hidden && document.activeElement.dataset.focusKey === 'desk:emp-0002' && document.activeElement.getAttribute('aria-expanded') === 'false' || [document.getElementById('pop').hidden, document.activeElement.className]);
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0006"]').click());
  await check('partial current-task usage shows a lower bound, never a false exact value', () => {
    const text = document.getElementById('pop').textContent;
    return text.includes('≥ 41,800') && text.includes('◐ partial (lower bound)') && text.includes('▲') && text.includes('over prediction') || text.slice(0, 600);
  });
  await frame(); await run(() => { WorkplaceRooms.place(); document.activeElement.blur(); });
  await shot('rooms-desktop-engineering-stats');
  await viewport(1440, 900, false); await run(() => WorkplaceRooms.place());
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0006"]').click());
  await check('second activation closes the pop-up', () => document.getElementById('pop').hidden);
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0007"]').click());
  await check('no active task: both time tiles say so, no zeros', () => {
    const tiles = [...document.querySelectorAll('#pop .rm-tile')].map(tile => tile.querySelector('.rm-v').textContent);
    return tiles[0] === 'No active task' && tiles[1] === 'No active task' && tiles[2] === 'No active task' && !/\b0 tokens|\b0m\b|\b0s\b/.test(document.getElementById('pop').textContent) || tiles;
  });
  const outside = await run(() => { const r = document.querySelector('header h1').getBoundingClientRect(); return [r.left + 5, r.top + 5]; });
  await tap(outside[0], outside[1]);
  await check('an outside click closes the pop-up', () => document.getElementById('pop').hidden);
  await run(() => document.getElementById('room-tab-quality').click());
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0004"]').click());
  await check('claimed task without a prediction says No prediction (no bar)', () => {
    const pop = document.getElementById('pop');
    return pop.querySelector('.rm-tile .rm-v').textContent === 'No prediction' && !pop.querySelector('.rm-bar') && pop.textContent.includes('Usage not reported') || pop.textContent.slice(0, 400);
  });
  await run(() => document.getElementById('room-tab-design').click());
  await check('changing the room tab closes the pop-up', () => document.getElementById('pop').hidden);
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0012"]').click());
  await check('late prediction is labelled', () => document.getElementById('pop').textContent.includes('late: committed after work began'));
  await run(() => document.getElementById('room-tab-planning').click());
  await run(() => document.querySelector('#desks .rm-seat[data-employee="emp-0001"]').click());
  await check('no scored tasks: accuracy says Pending, never a number', () => {
    const pop = document.getElementById('pop');
    return pop.querySelector('.rm-big').textContent === 'Pending' && pop.textContent.includes('No scored tasks yet.') && !pop.querySelector('.rm-meter') || pop.querySelector('.rm-acc').textContent;
  });
  await run(() => WorkplaceRooms.closePop(false));

  // Telemetry absent (older server or telemetry not enabled).
  await check('telemetry absent: pop-up shows unavailable states and no zeros', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      for (const k of ['telemetry', 'employee_presence', 'session_telemetry', 'employee_usage', 'employee_metrics', 'character_stats']) delete snap[k];
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh();
      document.getElementById('room-tab-engineering').click();
      document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').click();
      const pop = document.getElementById('pop'), text = pop.textContent;
      const values = [...pop.querySelectorAll('.rm-tile .rm-v')].map(v => v.textContent);
      return !pop.hidden && values.every(v => v === 'Unavailable') && text.includes('Usage telemetry is not enabled for this organization yet.') && pop.querySelector('.rm-big').textContent === 'Unavailable'
        && !/\b0 tokens|\b0m\b|%/.test(text) && document.querySelectorAll('#desks .tm-desk-host').length === 0 || [values, text.slice(0, 300)];
    } finally { window.fetch = original; WorkplaceRooms.closePop(false); await refresh(); }
  });

  // Rooms appearing and disappearing.
  await check('a removed selected room falls back to the first room and is announced', async () => {
    const original = window.fetch;
    document.getElementById('room-tab-engineering').click();
    document.getElementById('room-tab-engineering').focus();
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      snap.rooms = snap.rooms.filter(room => room.id !== 'engineering');
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh();
      const ok = location.hash === '#office/room=animation' && !document.getElementById('room-tab-engineering') && document.getElementById('room-tab-animation').getAttribute('aria-selected') === 'true'
        && document.activeElement.id === 'room-tab-animation' && document.getElementById('room-live').textContent === 'Engineering no longer has active members. Showing Animation.';
      return ok || [location.hash, document.activeElement.id, document.getElementById('room-live').textContent];
    } finally { window.fetch = original; }
  });
  await check('a room appearing again adds its tab in order without moving the selection', async () => {
    await refresh();
    const ids = [...document.querySelectorAll('#room-tabs [role="tab"]')].map(tab => tab.id.replace('room-tab-', ''));
    return ids.join(',') === 'animation,art,audio,design,engineering,game-design,planning,quality' && location.hash === '#office/room=animation' || ids;
  });
  await check('an unknown room in the URL selects the first room and rewrites the hash', async () => {
    location.hash = '#office/room=no-such-room'; await new Promise(r => setTimeout(r, 200));
    return location.hash === '#office/room=animation' && document.getElementById('room-tab-animation').getAttribute('aria-selected') === 'true' || location.hash;
  });
  await run(() => { history.replaceState(null, '', '#office/room=art'); window.__beforeReload = true; });
  await t.send('Page.reload');
  await waitFor(() => window.__beforeReload !== true && document.getElementById('connection').textContent === 'Connected' && document.querySelectorAll('#room-tabs [role="tab"]').length === 8);
  await check('refresh restores the selected room from the URL', () => location.hash === '#office/room=art' && document.getElementById('room-tab-art').getAttribute('aria-selected') === 'true' && document.querySelectorAll('#desks .rm-seat[data-employee]').length === 3 || location.hash);
  await waitFor(ready);
  await check('second room shows its own occupancy and seats', () => {
    const names = [...document.querySelectorAll('#desks .rm-seat[data-employee] .rm-name')].map(n => n.textContent);
    return JSON.stringify(names) === '["Maya","Rowan","Sienna"]' && document.querySelectorAll('#desks .rm-vacant').length === 1 && document.getElementById('room-head').textContent.includes('1 claimed') || names;
  });
  await frame(); await shot('rooms-desktop-art-tab'); await viewport(1440, 900, false);

  // Freshness states.
  await check('stale snapshot keeps the room and labels it', async () => {
    const original = window.fetch;
    window.fetch = (...args) => args[0] === '/api/snapshot' ? Promise.reject(new Error('offline')) : original(...args);
    try {
      await refresh();
      const notice = document.getElementById('room-notice');
      return !notice.hidden && /^Showing the snapshot from .+\. Live updates are unavailable\.$/.test(notice.textContent) && notice.querySelector('img').getAttribute('src') === '/assets/rooms/status/stale.png'
        && document.getElementById('data-badge').textContent === 'STALE' && document.querySelectorAll('#room-tabs [role="tab"]').length === 8 || notice.textContent;
    } finally { window.fetch = original; await refresh(); }
  });
  await check('live again hides the stale notice', () => document.getElementById('room-notice').hidden);
  await check('empty organization shows the empty state and no tablist', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json(); snap.rooms = []; snap.employees = [];
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try { await refresh(); return document.getElementById('room-strip').hidden && document.getElementById('room-empty').textContent === 'No active employees are registered yet.' && !document.getElementById('room-panel').getAttribute('role'); }
    finally { window.fetch = original; await refresh(); }
  });
  await check('missing generated sprite falls back to the neutral placeholder; legacy avatar fills the portrait frame', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      const maya = snap.employees.find(e => e.id === 'emp-0003');
      maya.room_avatar = Object.assign({}, maya.room_avatar, {desk_sha256: 'f'.repeat(64), portrait: 'legacy', portrait_sha256: null});
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh(); await new Promise(r => setTimeout(r, 400));
      const image = document.querySelector('#desks .rm-seat[data-employee="emp-0003"] .rm-character');
      document.querySelector('#desks .rm-seat[data-employee="emp-0003"]').click();
      const portrait = document.querySelector('#pop .rm-frame img');
      return image.getAttribute('src') === '/assets/rooms/characters/placeholder.png' && /^\/api\/avatar\/.+\.svg$/.test(portrait.getAttribute('src')) && portrait.classList.contains('rm-legacy') || [image.getAttribute('src'), portrait.getAttribute('src')];
    } finally { window.fetch = original; WorkplaceRooms.closePop(false); await refresh(); }
  });
  await check('many rooms: the tab strip scrolls with previous/next controls and End reveals the last tab', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      const extra = Array.from({length: 14}, (_, i) => ({id: 'zz-extra-room-' + i, label: 'Extra room with a long label ' + i, source: 'department', members: [], counts: {people: 0, claimed: 0, awaiting_review: 0}, seats: [{seat_id: 'zz-extra-room-' + i + ':1-1', employee_id: null}]}));
      snap.rooms = snap.rooms.concat(extra);
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh();
      const tabs = document.getElementById('room-tabs');
      const overflow = tabs.scrollWidth > tabs.clientWidth && !document.getElementById('room-next').hidden && document.documentElement.scrollWidth <= document.documentElement.clientWidth;
      document.getElementById('room-tab-animation').focus();
      document.getElementById('room-tab-animation').dispatchEvent(new KeyboardEvent('keydown', {key: 'End', bubbles: true}));
      const last = document.getElementById('room-tab-zz-extra-room-13').getBoundingClientRect(), box = tabs.getBoundingClientRect();
      const truncated = getComputedStyle(document.querySelector('#room-tab-zz-extra-room-13 .rm-tab-label')).textOverflow === 'ellipsis';
      return overflow && last.right <= box.right + 1 && last.left >= box.left - 1 && !document.getElementById('room-prev').hidden && truncated || [overflow, last.right, box.right];
    } finally { window.fetch = original; history.replaceState(null, '', '#office/room=engineering'); await refresh(); }
  });
  await check('tab strip hides the native scrollbar (0 px), keeps two-line tabs unclipped and the previous/next buttons scroll', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      const extra = Array.from({length: 14}, (_, i) => ({id: 'zz-extra-room-' + i, label: 'Extra room with a long label ' + i, source: 'department', members: [], counts: {people: 1, claimed: 0, awaiting_review: 1}, seats: [{seat_id: 'zz-extra-room-' + i + ':1-1', employee_id: null}]}));
      snap.rooms = snap.rooms.concat(extra);
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh();
      const tabs = document.getElementById('room-tabs');
      const style = getComputedStyle(tabs);
      const overflowing = tabs.scrollWidth > tabs.clientWidth;
      const noBar = tabs.offsetHeight - tabs.clientHeight === (parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth)) && style.scrollbarWidth === 'none';
      const box = tabs.getBoundingClientRect();
      const subs = [...tabs.querySelectorAll('.rm-tab-sub')];
      const unclipped = subs.length > 0 && subs.every(s => { const r = s.getBoundingClientRect(); return r.height > 0 && r.bottom <= box.bottom + 0.5 && s.closest('.rm-tab').getBoundingClientRect().bottom <= box.bottom + 0.5; });
      tabs.style.scrollBehavior = 'auto';
      tabs.scrollLeft = 0;
      document.getElementById('room-next').click();
      await new Promise(r => setTimeout(r, 400));
      const afterNext = tabs.scrollLeft;
      document.getElementById('room-prev').click();
      await new Promise(r => setTimeout(r, 400));
      const afterPrev = tabs.scrollLeft;
      tabs.style.scrollBehavior = '';
      return overflowing && noBar && unclipped && afterNext > 0 && afterPrev < afterNext || [overflowing, tabs.offsetHeight, tabs.clientHeight, style.scrollbarWidth, unclipped, afterNext, afterPrev];
    } finally { window.fetch = original; history.replaceState(null, '', '#office/room=engineering'); await refresh(); }
  });
  // UI-ROOMS-003: Team Directory linked to the Office rooms, performance graph first, V2 portraits.
  await check('team directory: choosing a person switches the Office to their room tab, outlines their seat and pushes one history entry', async () => {
    WorkplaceRooms.closePop(false);
    history.replaceState(null, '', '#office/room=animation'); await refresh();
    const snap = await (await fetch('/api/snapshot', {cache: 'no-store'})).json();
    const room = snap.rooms.find(r => r.seats.some(s => s && s.employee_id === 'emp-0002'));
    const person = () => [...document.querySelectorAll('#people .person')].find(b => b.dataset.focusKey === 'person:emp-0002');
    const before = history.length;
    person().click(); await new Promise(r => setTimeout(r, 150));
    const tab = document.getElementById('room-tab-' + room.id), desk = document.querySelector('#desks .rm-seat[data-employee="emp-0002"]');
    const first = room.id !== 'animation' && location.hash === '#office/room=' + room.id && tab.getAttribute('aria-selected') === 'true' && tab.tabIndex === 0
      && !!desk && desk.classList.contains('selected') && getComputedStyle(desk.querySelector('.rm-art')).outlineStyle === 'solid'
      && document.querySelector('#details h3').textContent === 'Alex' && person().getAttribute('aria-pressed') === 'true' && history.length === before + 1;
    person().click(); await new Promise(r => setTimeout(r, 100));
    return first && history.length === before + 1 && location.hash === '#office/room=' + room.id || [first, location.hash, room.id, history.length - before];
  });
  await check('team directory: choosing someone in another room moves the tab again and closes an open pop-up', async () => {
    const snap = await (await fetch('/api/snapshot', {cache: 'no-store'})).json();
    const home = snap.rooms.find(r => r.seats.some(s => s && s.employee_id === 'emp-0002'));
    const other = snap.rooms.find(r => r.id !== home.id && r.seats.some(s => s && s.employee_id));
    const id = other.seats.find(s => s && s.employee_id).employee_id;
    document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').click(); await new Promise(r => setTimeout(r, 100));
    const opened = !document.getElementById('pop').hidden;
    [...document.querySelectorAll('#people .person')].find(b => b.dataset.focusKey === 'person:' + id).click(); await new Promise(r => setTimeout(r, 150));
    return opened && document.getElementById('pop').hidden && location.hash === '#office/room=' + other.id && document.getElementById('room-tab-' + other.id).getAttribute('aria-selected') === 'true'
      && document.querySelector('#desks .rm-seat.selected').dataset.employee === id || [opened, location.hash, other.id, id];
  });
  await check('team directory: Performance over time sits right under presence, above token usage, its session rows and recent sessions', async () => {
    [...document.querySelectorAll('#people .person')].find(b => b.dataset.focusKey === 'person:emp-0002').click(); await new Promise(r => setTimeout(r, 150));
    const labels = [...document.querySelectorAll('#details .detail-label')].map(x => x.textContent.toUpperCase());
    const i = k => labels.findIndex(x => x.startsWith(k));
    const perf = [...document.querySelectorAll('#details .tm-heading')].find(h => /performance over time/i.test(h.textContent));
    const rows = [...document.querySelectorAll('#details .tm-session-row')];
    const above = rows.every(row => (perf.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING) && perf.getBoundingClientRect().top < row.getBoundingClientRect().top);
    return i('PRESENCE') === i('EMPLOYEE STATUS') + 1 && i('PERFORMANCE OVER TIME') === i('PRESENCE') + 1 && i('PERFORMANCE OVER TIME') < i('TOKEN USAGE') && i('TOKEN USAGE') < i('ASSIGNED WORK')
      && i('ASSIGNED WORK') < i('RECENT SESSIONS') && rows.length > 0 && above || [labels.join('|'), rows.length, above];
  });
  await check('team directory portrait is the approved V2 48px pixel portrait, never the v1 SVG', async () => {
    const image = document.querySelector('#details .profile-icon img');
    for (let i = 0; i < 40 && !(image.complete && image.naturalWidth); i += 1) await new Promise(r => setTimeout(r, 50));
    const rect = image.getBoundingClientRect();
    return /^\/api\/room-sprite\/emp-0002\/portrait\/[0-9a-f]{64}\.png$/.test(image.getAttribute('src')) && image.naturalWidth === 48 && image.naturalHeight === 48
      && rect.width === 48 && rect.height === 48 && getComputedStyle(image).imageRendering === 'pixelated' && image.closest('.avatar').dataset.portrait === 'generated'
      && !document.querySelector('#details img[src$=".svg"]') || [image.getAttribute('src'), image.naturalWidth, rect.width];
  });
  await check('team directory portrait without an approved V2 portrait is the V2 kit neutral portrait, even when a v1 avatar is approved', async () => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] !== '/api/snapshot') return original(...args);
      const snap = await (await original(...args)).json();
      const maya = snap.employees.find(e => e.id === 'emp-0003');
      maya.room_avatar = Object.assign({}, maya.room_avatar, {portrait: 'legacy', portrait_sha256: null});
      return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
    };
    try {
      await refresh();
      [...document.querySelectorAll('#people .person')].find(b => b.dataset.focusKey === 'person:emp-0003').click(); await new Promise(r => setTimeout(r, 200));
      const image = document.querySelector('#details .profile-icon img');
      for (let i = 0; i < 40 && !(image.complete && image.naturalWidth); i += 1) await new Promise(r => setTimeout(r, 50));
      const maya = (await (await fetch('/api/snapshot')).json()).employees.find(e => e.id === 'emp-0003');
      return !!maya.approved_avatar && image.getAttribute('src') === '/assets/rooms/characters/placeholder-portrait.png' && image.naturalWidth === 48
        && image.closest('.avatar').dataset.portrait === 'placeholder' && !document.querySelector('#details img[src$=".svg"]') || [image.getAttribute('src'), !!maya.approved_avatar];
    } finally { window.fetch = original; history.replaceState(null, '', '#office/room=engineering'); await refresh(); }
  });
  await check('existing History, Inbox and Learnings views still switch and the Office rooms return', async () => {
    for (const view of ['history', 'inbox', 'learnings']) { document.getElementById('nav-' + view).click(); await new Promise(r => setTimeout(r, 100)); if (!document.getElementById('overview-view').hidden) return view; }
    document.getElementById('nav-overview').click();
    return !document.getElementById('overview-view').hidden && document.getElementById('history-view').hidden && document.querySelectorAll('#room-tabs [role="tab"]').length === 8 && document.querySelectorAll('.person').length === 14;
  });
  await check('desktop: room and detail panels side by side without page overflow', () => {
    const office = document.querySelector('.office-panel').getBoundingClientRect(), detail = document.querySelector('.panel.detail').getBoundingClientRect();
    return detail.left >= office.right - 1 && document.documentElement.scrollWidth <= document.documentElement.clientWidth;
  });

  // Mobile.
  await viewport(390, 844, true);
  await run(() => { document.getElementById('room-tab-engineering').click(); });
  await new Promise(r => setTimeout(r, 200));
  await check('mobile 390: no page-level horizontal overflow, seats keep 192px art, tabs scroll', () => {
    const tabs = document.getElementById('room-tabs'), art = document.querySelector('#desks .rm-art').getBoundingClientRect();
    const seats = [...document.querySelectorAll('#desks .rm-seat')].map(s => s.getBoundingClientRect());
    const overlap = seats.some((a, i) => seats.some((b, j) => i !== j && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1));
    return document.documentElement.scrollWidth <= document.documentElement.clientWidth && art.width === 192 && tabs.scrollWidth > tabs.clientWidth && !overlap
      && [...document.querySelectorAll('#room-tabs [role="tab"]')].every(tab => tab.getBoundingClientRect().height >= 44) || [document.documentElement.scrollWidth, art.width, overlap];
  });
  await run(() => window.scrollTo(0, document.getElementById('room-strip').getBoundingClientRect().top + scrollY - 8));
  await shot('check-mobile-room');
  await run(() => { document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').scrollIntoView({block: 'center'}); document.querySelector('#desks .rm-seat[data-employee="emp-0002"]').click(); });
  await new Promise(r => setTimeout(r, 200));
  await check('mobile: the pop-up is a full-width bottom sheet that scrolls internally', () => {
    const pop = document.getElementById('pop'), rect = pop.getBoundingClientRect();
    return pop.classList.contains('rm-sheet') && Math.round(rect.left) === 0 && Math.round(rect.right) === innerWidth && Math.abs(rect.bottom - innerHeight) <= 1 && rect.height <= innerHeight * 0.78 + 1
      && document.documentElement.scrollWidth <= document.documentElement.clientWidth || [rect.left, rect.right, rect.bottom, rect.height];
  });
  await shot('rooms-mobile-stats-sheet');
  await run(() => WorkplaceRooms.closePop(false));
  await viewport(320, 700, true);
  await new Promise(r => setTimeout(r, 200));
  await check('mobile 320: still no page-level horizontal overflow', () => document.documentElement.scrollWidth <= document.documentElement.clientWidth || document.documentElement.scrollWidth);
  // FIX-COPILOT-PR2-001: Copilot review findings C5 and C6 on PR 2.
  await viewport(1440, 900, false);
  await new Promise(r => setTimeout(r, 200));
  await check('C5: a refresh keeps the tab-strip scroll position when the user scrolled the selected tab out of view', async () => {
    const withExtraRooms = () => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        if (args[0] !== '/api/snapshot') return original(...args);
        const snap = await (await original(...args)).json();
        const extra = Array.from({length: 14}, (_, i) => ({id: 'zz-extra-room-' + i, label: 'Extra room with a long label ' + i, source: 'department', members: [], counts: {people: 1, claimed: 0, awaiting_review: 1}, seats: [{seat_id: 'zz-extra-room-' + i + ':1-1', employee_id: null}]}));
        snap.rooms = snap.rooms.concat(extra);
        return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
      };
    };
    const original = withExtraRooms();
    try {
      history.replaceState(null, '', '#office/room=engineering'); await refresh();
      const tabs = document.getElementById('room-tabs');
      tabs.style.scrollBehavior = 'auto';
      const selected = document.querySelector('#room-tabs [aria-selected="true"]');
      const max = tabs.scrollWidth - tabs.clientWidth;
      tabs.scrollLeft = max;
      await new Promise(r => setTimeout(r, 100));
      const before = tabs.scrollLeft;
      const box = tabs.getBoundingClientRect(), sel = selected.getBoundingClientRect();
      const selectedOutOfView = sel.right < box.left || sel.left > box.right;
      await refresh();
      await new Promise(r => setTimeout(r, 150));
      const after = tabs.scrollLeft;
      tabs.style.scrollBehavior = '';
      return max > 50 && before > 50 && selectedOutOfView && Math.abs(after - before) <= 2 || [max, before, after, selectedOutOfView, selected && selected.id];
    } finally { window.fetch = original; history.replaceState(null, '', '#office/room=engineering'); await refresh(); }
  });
  await check('C5: choosing another room still reveals its tab in the strip', async () => {
    const withExtraRooms = () => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        if (args[0] !== '/api/snapshot') return original(...args);
        const snap = await (await original(...args)).json();
        const extra = Array.from({length: 14}, (_, i) => ({id: 'zz-extra-room-' + i, label: 'Extra room with a long label ' + i, source: 'department', members: [], counts: {people: 1, claimed: 0, awaiting_review: 1}, seats: [{seat_id: 'zz-extra-room-' + i + ':1-1', employee_id: null}]}));
        snap.rooms = snap.rooms.concat(extra);
        return new Response(JSON.stringify(snap), {status: 200, headers: {'Content-Type': 'application/json'}});
      };
    };
    const original = withExtraRooms();
    try {
      history.replaceState(null, '', '#office/room=engineering'); await refresh();
      const tabs = document.getElementById('room-tabs');
      tabs.style.scrollBehavior = 'auto';
      document.getElementById('room-tab-zz-extra-room-13').click();
      await new Promise(r => setTimeout(r, 150));
      const box = tabs.getBoundingClientRect(), tab = document.getElementById('room-tab-zz-extra-room-13').getBoundingClientRect();
      tabs.style.scrollBehavior = '';
      return location.hash === '#office/room=zz-extra-room-13' && tab.left >= box.left - 1 && tab.right <= box.right + 1 || [location.hash, tab.left, tab.right, box.left, box.right];
    } finally { window.fetch = original; history.replaceState(null, '', '#office/room=engineering'); await refresh(); }
  });
  await viewport(1024, 320, false);
  await new Promise(r => setTimeout(r, 250));
  await check('C6: desktop pop-up on a short viewport fits the viewport and scrolls internally to Full telemetry', async () => {
    WorkplaceRooms.closePop(false);
    const engineering = document.getElementById('room-tab-engineering'); if (engineering) engineering.click();
    await new Promise(r => setTimeout(r, 150));
    const desk = document.querySelector('#desks .rm-seat[data-employee]');
    if (!desk) return [location.hash, document.querySelectorAll('#desks .rm-seat').length, document.getElementById('room-panel').hidden];
    desk.click();
    await new Promise(r => setTimeout(r, 250));
    const pop = document.getElementById('pop'), body = pop.querySelector('.rm-pop-body');
    const rect = pop.getBoundingClientRect();
    const fits = !pop.hidden && !pop.classList.contains('rm-sheet') && rect.top >= 0 && rect.bottom <= innerHeight + 0.5;
    const scrollable = !!body && body.scrollHeight > body.clientHeight + 1;
    if (body) body.scrollTop = body.scrollHeight;
    await new Promise(r => setTimeout(r, 50));
    const full = pop.querySelector('.rm-full'), f = full && full.getBoundingClientRect();
    const reachable = !!f && f.bottom <= rect.bottom + 0.5 && f.top >= rect.top - 0.5;
    const result = fits && scrollable && reachable || [pop.hidden, pop.classList.contains('rm-sheet'), rect.top, rect.bottom, innerHeight, body && body.scrollHeight, body && body.clientHeight, f && f.top, f && f.bottom];
    WorkplaceRooms.closePop(false);
    return result;
  });
  await viewport(1440, 900, false);
  await new Promise(r => setTimeout(r, 250));
  await check('C6: a closed pop-up stays hidden and a tall desktop viewport shows the whole pop-up without scrolling', async () => {
    const pop = document.getElementById('pop');
    const hiddenWhenClosed = pop.hidden && getComputedStyle(pop).display === 'none';
    const engineering = document.getElementById('room-tab-engineering'); if (engineering) engineering.click();
    await new Promise(r => setTimeout(r, 150));
    const desk = document.querySelector('#desks .rm-seat[data-employee]');
    if (!desk) return [location.hash, document.querySelectorAll('#desks .rm-seat').length, document.getElementById('room-panel').hidden];
    desk.click();
    await new Promise(r => setTimeout(r, 250));
    const rect = pop.getBoundingClientRect(), body = pop.querySelector('.rm-pop-body');
    const unscrolled = !!body && body.scrollHeight <= body.clientHeight + 1;
    const side = pop.dataset.side, shown = !pop.hidden;
    WorkplaceRooms.closePop(false);
    return hiddenWhenClosed && shown && rect.bottom <= innerHeight && unscrolled && ['right', 'left', 'below'].includes(side) || [hiddenWhenClosed, shown, rect.bottom, innerHeight, unscrolled, side];
  });
  await viewport(768, 1000, false);
  await new Promise(r => setTimeout(r, 200));
  await check('tablet 768: one module per row, no page overflow', () => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
}

main().catch(error => { console.error(error.stack || error.message); process.exitCode = 1; });
