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

/* Telemetry indicators (UI-TELEMETRY-001). Text plus symbol first, colour is supplementary.
   Reusable by the V2 responsibility rooms through window.WorkplaceTelemetry. Null is unavailable, never zero. */
const WorkplaceTelemetry = (() => {
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const FAMILY_NAMES = {'codex': 'Codex', 'grok-bot': 'Grok Bot', 'api-runner': 'API runner', 'other': 'Other host'};
  const INPUTS = [
    {key: 'token_prediction_accuracy', name: 'Token prediction accuracy', phrase: 'token prediction accuracy', symbol: '▲', dash: '6 3'},
    {key: 'time_prediction_accuracy', name: 'Time prediction accuracy', phrase: 'time prediction accuracy', symbol: '■', dash: '2 3'},
    {key: 'completion_factor', name: 'Completion', phrase: 'completion', symbol: '●', dash: '8 3 2 3'},
    {key: 'token_efficiency', name: 'Token efficiency', phrase: 'token efficiency', symbol: '◆', dash: '1 4'}
  ];
  const MISSING = {
    'prediction': 'no prediction committed before work',
    'prediction-late': 'prediction committed after work began (late)',
    'actual-tokens': 'actual tokens not reported',
    'actual-tokens-partial': 'actual tokens only partially reported',
    'actual-seconds': 'elapsed time not available',
    'outcome': 'no review outcome recorded'
  };
  const STATUS_WORDS = {'done': 'Done', 'rework-needed': 'Rework needed', 'sent-back': 'Sent back'};
  const NOT_ENABLED = 'Usage telemetry is not enabled for this organization yet.';
  const EMPTY_SERIES = 'No scored sessions yet. Scores appear after a prediction is committed before work and the work is reviewed.';
  const numbers = new Intl.NumberFormat('en-US');
  const USAGE_META = {observed: {symbol: '●', badge: 'Observed'}, partial: {symbol: '◐', badge: 'Partial'}, unavailable: {symbol: '○', badge: 'Not reported'}};
  const state = {inputs: new Map(), hidden: new Map(), table: new Map(), inspected: new Map()};
  const isNum = value => typeof value === 'number' && Number.isFinite(value);
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = text; if (cls) e.className = cls; return e; };
  const svg = (tag, attrs) => { const e = document.createElementNS(SVG_NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, String(v)); return e; };
  const plural = (count, word) => count + ' ' + word + (count === 1 ? '' : 's');
  const familyName = family => family ? (FAMILY_NAMES[family] || 'Other host') : null;
  const fullTokens = value => isNum(value) ? numbers.format(value) : null;
  const shortTokens = value => value >= 100000 ? Math.round(value / 1000) + 'k' : numbers.format(value);
  const truncate = (text, limit = 40) => { const s = String(text); return s.length > limit ? s.slice(0, limit) + '…' : s; };
  function duration(seconds) {
    if (!isNum(seconds)) return null;
    const s = Math.max(0, Math.round(seconds));
    if (s < 60) return plural(s, 'second');
    if (s < 3600) return plural(Math.round(s / 60), 'minute');
    if (s < 172800) return plural(Math.round(s / 3600), 'hour');
    return plural(Math.round(s / 86400), 'day');
  }
  function localStamp(value) {
    const time = new Date(value);
    return value && !Number.isNaN(time.getTime()) ? time.toLocaleString(undefined, {year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'}) : 'an unknown time';
  }
  function dateText(value, short) {
    const time = new Date(value);
    if (!value || Number.isNaN(time.getTime())) return 'Date unavailable';
    return time.toLocaleDateString(undefined, short ? {month: 'short', day: 'numeric'} : {year: 'numeric', month: 'short', day: 'numeric'});
  }

  /* Normalise a snapshot. Older servers without telemetry keys read as not enabled. */
  function read(snapshot) {
    const t = snapshot && snapshot.telemetry && typeof snapshot.telemetry === 'object' ? snapshot.telemetry : null;
    const list = key => Array.isArray(snapshot && snapshot[key]) ? snapshot[key].filter(item => item && typeof item === 'object') : [];
    const byEmployee = key => new Map(list(key).filter(item => item.employee).map(item => [item.employee, item]));
    const error = t && typeof t.error === 'string' && t.error.trim() ? t.error.trim() : null;
    return {present: !!t, available: !!(t && t.available === true && !error), error,
      viewTime: (t && t.view_time) || (snapshot && snapshot.generated_at) || null,
      freshness: t && isNum(t.freshness_seconds) ? t.freshness_seconds : null,
      weights: t && t.weights && typeof t.weights === 'object' ? t.weights : null,
      presence: byEmployee('employee_presence'), usage: byEmployee('employee_usage'), metrics: byEmployee('employee_metrics'),
      sessions: list('session_telemetry')};
  }
  function notice(view) {
    if (view && view.available) return null;
    if (view && view.error) return 'Usage telemetry could not be read from the records: ' + view.error;
    return NOT_ENABLED;
  }
  function noticeElement(view) {
    const message = notice(view); if (!message) return null;
    const box = el('div', message, 'tm-notice' + (view && view.error ? ' tm-notice-error' : ''));
    box.setAttribute('role', 'note'); return box;
  }

  /* Host visibility at view time: what was reported to the records, never a liveness check. */
  function presenceInfo(presence, view) {
    if (!presence || !view || !view.available) return null;
    const hosts = Array.isArray(presence.hosts) ? presence.hosts.filter(h => h && typeof h === 'object') : [];
    const activeCount = Array.isArray(presence.active_sessions) ? presence.active_sessions.length : hosts.length;
    const extra = Math.max(activeCount, hosts.length) - 1;
    const more = extra > 0 ? ' +' + extra : '';
    const family = familyName(presence.host_family) || 'Other host';
    const age = duration(presence.signal_age_seconds);
    const hostLabel = presence.host_label ? String(presence.host_label) : null;
    let info;
    if (presence.state === 'active-host-reported') info = {symbol: '◆', text: 'Working in ' + family + more, short: family + more, secondary: (hostLabel ? truncate(hostLabel) : family) + ' · reported ' + (age || 'an unknown time') + ' ago'};
    else if (presence.state === 'active-host-unreported') info = {symbol: '◇', text: 'Working · host not reported', short: 'Host not reported', secondary: 'Claimed task; no host has reported for this session'};
    else if (presence.state === 'active-stale-unverified') info = {symbol: '◈', text: age ? 'Working · last report ' + age + ' ago' : 'Working · last report time unknown', short: 'Stale', secondary: 'Report older than ' + (duration(view.freshness) || 'the freshness window') + '; activity not verified'};
    else if (presence.state === 'no-active-claim') info = {symbol: '–', text: 'No active claim', short: 'Idle', secondary: 'No claimed task right now'};
    else return null;
    const asOf = 'As of ' + localStamp(presence.as_of || view.viewTime) + '. Based on records, not a live process check.';
    const families = new Map();
    for (const host of hosts) {
      const name = familyName(host.host_family) || 'Other host', entry = families.get(name) || {family: name, count: 0, fresh: false};
      entry.count += 1; entry.fresh = entry.fresh || host.fresh === true; families.set(name, entry);
    }
    const title = [info.text, info.secondary, hostLabel && hostLabel.length > 40 ? 'Host label: ' + hostLabel : null, asOf].filter(Boolean).join('\n');
    return Object.assign(info, {state: presence.state, asOf, hostLabel, families: [...families.values()], title, sentence: info.text + '. ' + info.secondary + '.'});
  }
  function presenceBadge(info, options) {
    const compact = !!(options && options.compact);
    const badge = el('span', undefined, 'tm-badge tm-presence tm-' + info.state + (compact ? ' tm-compact' : ''));
    const symbol = el('span', info.symbol, 'tm-symbol'); symbol.setAttribute('aria-hidden', 'true');
    badge.append(symbol, el('span', compact ? info.short : info.text, 'tm-text'));
    badge.dataset.presence = info.state; badge.title = info.title;
    return badge;
  }
  function presenceSection(presence, view) {
    const wrap = el('div', undefined, 'tm-section tm-presence-section');
    const info = presenceInfo(presence, view);
    if (!info) { wrap.append(el('p', 'No presence record for this employee.', 'placeholder')); return wrap; }
    wrap.append(presenceBadge(info), el('p', info.secondary, 'tm-secondary'));
    if (info.families.length > 1 || (info.families[0] && info.families[0].count > 1)) {
      const hosts = el('div', undefined, 'tm-host-list'); hosts.setAttribute('aria-label', 'Reported hosts for active sessions');
      for (const entry of info.families) {
        const item = el('span', undefined, 'tm-badge tm-host ' + (entry.fresh ? 'tm-active-host-reported' : 'tm-active-stale-unverified'));
        const symbol = el('span', entry.fresh ? '◆' : '◈', 'tm-symbol'); symbol.setAttribute('aria-hidden', 'true');
        item.append(symbol, el('span', entry.family + (entry.count > 1 ? ' · ' + entry.count + ' sessions' : '') + (entry.fresh ? '' : ' · stale'), 'tm-text'));
        item.title = info.asOf; hosts.append(item);
      }
      wrap.append(hosts);
    }
    wrap.append(el('p', info.asOf, 'tm-asof'));
    return wrap;
  }

  /* Token usage: observed, partial or not reported. Missing usage is never shown as 0. */
  function sourceLine(item) {
    if (!item) return null;
    if (item.source === 'api-runner') return 'From API runner records';
    if (item.source === 'host-report') return 'Reported by ' + (familyName(item.host_family) || 'a host');
    return null;
  }
  function usageInfo(item) {
    const label = item && item.tokens_label, total = item && item.actual_tokens;
    const by = item && item.source === 'api-runner' ? 'API runner records' : (item && familyName(item.host_family)) || 'a host';
    if (label === 'observed' && isNum(total)) {
      const split = isNum(item.input_tokens) && isNum(item.output_tokens) ? 'in ' + fullTokens(item.input_tokens) + ' · out ' + fullTokens(item.output_tokens) : null;
      return {label: 'observed', symbol: '●', badge: 'Observed', value: total === 0 ? '0 tokens (observed)' : shortTokens(total) + ' tokens', detail: split,
        title: 'Observed usage: ' + fullTokens(total) + ' tokens recorded by ' + by + '.', source: sourceLine(item)};
    }
    if (label === 'partial' && isNum(total)) {
      return {label: 'partial', symbol: '◐', badge: 'Partial', value: '≥ ' + shortTokens(total) + ' tokens (partial)', detail: null,
        title: 'Partial usage: at least ' + fullTokens(total) + ' tokens recorded; some counts are missing.', source: sourceLine(item)};
    }
    return {label: 'unavailable', symbol: '○', badge: 'Not reported', value: 'Usage not reported', detail: null,
      title: 'No token usage has been reported for this work. This is not zero.', source: null};
  }
  function usageBadge(info) {
    const badge = el('span', undefined, 'tm-badge tm-usage tm-usage-' + info.label);
    const symbol = el('span', info.symbol, 'tm-symbol'); symbol.setAttribute('aria-hidden', 'true');
    badge.append(symbol, el('span', info.badge, 'tm-text')); badge.title = info.title; badge.dataset.usage = info.label;
    return badge;
  }
  function usageSummary(usage) {
    const sessions = usage && isNum(usage.sessions) ? usage.sessions : 0;
    if (!sessions) return {label: 'unavailable', value: 'Usage not reported', coverage: 'No sessions recorded yet', title: 'No token usage has been reported for this work. This is not zero.'};
    const observed = usage.observed_sessions || 0, partial = usage.partial_sessions || 0, missing = usage.unavailable_sessions || 0;
    const reported = isNum(usage.reported_sessions) ? usage.reported_sessions : observed + partial;
    const coverage = ['Observed for ' + observed + ' of ' + plural(sessions, 'session')];
    if (partial) coverage.push(partial + ' partial'); if (missing) coverage.push(missing + ' not reported');
    const total = usage.total_tokens;
    if (!isNum(total) || !reported) return {label: 'unavailable', value: 'Usage not reported', coverage: coverage.join(' · '), title: 'No token usage has been reported for this work. This is not zero.'};
    if (usage.total_is_lower_bound) return {label: 'partial', value: '≥ ' + shortTokens(total) + ' tokens across ' + plural(reported, 'reported session'), coverage: coverage.join(' · '), title: 'At least ' + fullTokens(total) + ' tokens recorded. Sessions without reports are not counted as zero.'};
    return {label: 'observed', value: shortTokens(total) + ' tokens', coverage: coverage.join(' · '), title: fullTokens(total) + ' tokens recorded.'};
  }
  function predictionText(item) {
    if (!isNum(item.predicted_tokens)) return 'No prediction committed';
    const predicted = 'Predicted ' + fullTokens(item.predicted_tokens) + ' tokens' + (isNum(item.predicted_seconds) ? ' / ' + duration(item.predicted_seconds) : '');
    const tokens = item.tokens_label === 'observed' && isNum(item.actual_tokens) ? fullTokens(item.actual_tokens) + ' tokens'
      : item.tokens_label === 'partial' && isNum(item.actual_tokens) ? '≥ ' + fullTokens(item.actual_tokens) + ' tokens (partial)' : 'tokens not reported';
    const seconds = isNum(item.actual_seconds) ? duration(item.actual_seconds) : 'time not available';
    return predicted + ' · Actual ' + tokens + ' / ' + seconds;
  }
  function usageSection(employeeId, view, options) {
    const limit = (options && options.limit) || 5;
    const wrap = el('div', undefined, 'tm-section tm-usage-section');
    const summary = usageSummary(view.usage.get(employeeId));
    const total = el('div', undefined, 'tm-total');
    total.append(usageBadge(Object.assign({}, USAGE_META[summary.label], {label: summary.label, title: summary.title})), el('span', summary.value, 'tm-total-value'));
    total.title = summary.title;
    wrap.append(total, el('p', summary.coverage, 'tm-coverage'));
    const rows = view.sessions.filter(item => item.employee === employeeId);
    for (const item of rows.slice(0, limit)) {
      const info = usageInfo(item), row = el('div', undefined, 'tm-session-row');
      row.dataset.session = item.session || '';
      const head = el('div', undefined, 'tm-row-head');
      head.append(el('strong', (item.project || 'Project unavailable') + ' / ' + (item.task || 'Task unavailable')), usageBadge(info));
      const value = el('div', info.value, 'tm-usage-value'); value.title = info.title;
      row.append(head, value);
      if (info.detail) row.append(el('small', info.detail, 'tm-source'));
      if (info.source) row.append(el('small', info.source, 'tm-source'));
      const prediction = el('small', predictionText(item), 'tm-prediction');
      row.append(prediction);
      if (item.prediction_late === true) row.append(el('small', 'Late prediction: committed after work began', 'tm-late'));
      wrap.append(row);
    }
    if (rows.length > limit) wrap.append(el('p', 'Showing the ' + limit + ' most recent of ' + plural(rows.length, 'session') + '.', 'tm-coverage'));
    return wrap;
  }

  /* Performance over time: each person's own trend line. Incomplete points are gaps, never zero. */
  const complete = point => point && point.gauge === 'complete' && isNum(point.composite);
  const value2 = value => isNum(value) ? value.toFixed(2) : 'not available';
  function missingText(missing) {
    const reasons = (Array.isArray(missing) ? missing : []).map(key => MISSING[key] || String(key).replaceAll('-', ' '));
    return 'Incomplete: ' + (reasons.length ? reasons.join('; ') : 'not all inputs were recorded');
  }
  function statusWord(status) { return STATUS_WORDS[status] || 'Outcome not recorded'; }
  function pointLines(point) {
    return [(point.project || 'Project unavailable') + ' / ' + (point.task || 'Task unavailable') + ' · ' + dateText(point.at),
      complete(point) ? 'Composite ' + value2(point.composite) : missingText(point.missing),
      ...INPUTS.map(input => input.name + ' ' + value2(point[input.key])), statusWord(point.completion_status)];
  }
  function weightsText(weights) {
    if (!weights) return 'Composite weights are not reported by this snapshot.';
    const parts = INPUTS.map(input => isNum(weights[input.key]) ? Math.round(weights[input.key] * 100) + '% ' + input.phrase : null);
    if (parts.some(part => part === null)) return 'Composite weights are not fully reported by this snapshot.';
    return 'Composite = ' + parts.join(' + ');
  }
  function segments(points, key, x, y) {
    const out = []; let current = [];
    points.forEach((point, index) => {
      const value = key === 'composite' ? (complete(point) ? point.composite : null) : point[key];
      if (isNum(value)) current.push([x(index), y(value)]); else { if (current.length) out.push(current); current = []; }
    });
    if (current.length) out.push(current);
    return out;
  }
  const pathData = segment => segment.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join(' ');
  function trendChart(employeeId, series, view, options) {
    const opts = options || {};
    const mobile = opts.mobile !== undefined ? !!opts.mobile : (typeof matchMedia === 'function' && matchMedia('(max-width: 900px)').matches);
    const who = opts.name || employeeId;
    const points = Array.isArray(series) ? series.filter(point => point && typeof point === 'object') : [];
    const wrap = el('div', undefined, 'tm-trend' + (mobile ? ' tm-mobile' : '')); wrap.dataset.employee = employeeId;
    if (!points.length) { wrap.append(el('p', EMPTY_SERIES, 'placeholder tm-empty'), el('p', weightsText(view && view.weights), 'tm-footnote')); return wrap; }
    const redraw = () => {
      const focusKey = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
      const next = trendChart(employeeId, series, view, opts); wrap.replaceWith(next);
      const target = focusKey && [...next.querySelectorAll('[data-focus-key]')].find(item => item.dataset.focusKey === focusKey);
      if (target) target.focus({preventScroll: true});
    };
    const inputsOn = state.inputs.has(employeeId) ? state.inputs.get(employeeId) : !mobile;
    const hidden = state.hidden.get(employeeId) || new Set();
    const tableOn = state.table.get(employeeId) === true;
    const uid = 'tm-' + String(employeeId).replace(/[^A-Za-z0-9_-]/g, '_');
    const toggle = (text, cls, key) => { const b = el('button', text, 'tm-toggle ' + cls); b.type = 'button'; b.dataset.focusKey = key + ':' + employeeId; return b; };

    const controls = el('div', undefined, 'tm-controls');
    const legend = el('div', undefined, 'tm-legend'); legend.setAttribute('role', 'group'); legend.setAttribute('aria-label', 'Chart series');
    const compositeKey = el('span', undefined, 'tm-legend-item tm-legend-composite');
    const swatch = el('span', undefined, 'tm-swatch tm-swatch-composite'); swatch.setAttribute('aria-hidden', 'true');
    compositeKey.append(swatch, el('span', 'Composite (always shown)'));
    const incompleteKey = el('span', undefined, 'tm-legend-item tm-legend-incomplete');
    const hollow = el('span', '○', 'tm-symbol'); hollow.setAttribute('aria-hidden', 'true');
    incompleteKey.append(hollow, el('span', 'Incomplete (gap)'));
    legend.append(compositeKey, incompleteKey);
    const inputsButton = toggle('Inputs', 'tm-inputs-toggle', 'tm-inputs');
    inputsButton.setAttribute('aria-pressed', String(inputsOn));
    inputsButton.onclick = () => { state.inputs.set(employeeId, !inputsOn); redraw(); };
    legend.append(inputsButton);
    if (inputsOn) for (const input of INPUTS) {
      const shown = !hidden.has(input.key);
      const b = toggle(input.symbol + ' ' + input.name, 'tm-input-toggle', 'tm-input-' + input.key);
      b.setAttribute('aria-pressed', String(shown)); b.dataset.input = input.key;
      b.onclick = () => { const next = new Set(hidden); if (shown) next.add(input.key); else next.delete(input.key); state.hidden.set(employeeId, next); redraw(); };
      legend.append(b);
    }
    const tableButton = toggle(tableOn ? 'Hide table' : 'Show as table', 'tm-table-toggle', 'tm-table');
    tableButton.setAttribute('aria-expanded', String(tableOn)); tableButton.setAttribute('aria-controls', uid + '-table');
    tableButton.onclick = () => { state.table.set(employeeId, !tableOn); redraw(); };
    controls.append(legend, tableButton);
    wrap.append(controls);

    const width = mobile ? 300 : 360, height = mobile ? 160 : 180, left = 28, right = 14, top = 12, bottom = 26;
    const plotWidth = width - left - right, plotHeight = height - top - bottom;
    const x = index => points.length === 1 ? left + plotWidth / 2 : left + plotWidth * index / (points.length - 1);
    const y = value => top + plotHeight * (1 - Math.max(0, Math.min(1, value)));
    const completeCount = points.filter(complete).length;
    const chart = svg('svg', {viewBox: '0 0 ' + width + ' ' + height, class: 'tm-chart', role: 'group', 'aria-labelledby': uid + '-title', 'aria-describedby': uid + '-desc'});
    chart.dataset.height = String(height);
    const title = svg('title', {id: uid + '-title'}); title.textContent = 'Performance over time for ' + who;
    const desc = svg('desc', {id: uid + '-desc'});
    desc.textContent = plural(points.length, 'session') + ' in chronological order: ' + completeCount + ' with a composite, ' + (points.length - completeCount) + ' incomplete and shown as gaps. Scale 0 to 1 (0–100%). Use the table for the same data.';
    chart.append(title, desc);
    for (const tick of [0, 0.5, 1]) {
      chart.append(svg('line', {x1: left, x2: width - right, y1: y(tick), y2: y(tick), class: 'tm-grid'}));
      const label = svg('text', {x: left - 6, y: y(tick) + 3, 'text-anchor': 'end', class: 'tm-axis-label'}); label.textContent = String(tick); chart.append(label);
    }
    for (const index of [...new Set([0, Math.floor((points.length - 1) / 2), points.length - 1])]) {
      const label = svg('text', {x: x(index), y: height - 8, 'text-anchor': points.length === 1 ? 'middle' : index === 0 ? 'start' : index === points.length - 1 ? 'end' : 'middle', class: 'tm-axis-label tm-date-label'});
      label.textContent = dateText(points[index].at, true); chart.append(label);
    }
    if (inputsOn) for (const input of INPUTS) {
      if (hidden.has(input.key)) continue;
      const group = svg('g', {class: 'tm-input-series', 'data-input': input.key, 'aria-hidden': 'true'});
      for (const segment of segments(points, input.key, x, y)) {
        if (segment.length > 1) group.append(svg('path', {d: pathData(segment), class: 'tm-line-input', 'stroke-dasharray': input.dash}));
        for (const p of segment) { const mark = svg('text', {x: p[0], y: p[1] + 3, 'text-anchor': 'middle', class: 'tm-marker-input'}); mark.textContent = input.symbol; group.append(mark); }
      }
      chart.append(group);
    }
    for (const segment of segments(points, 'composite', x, y)) if (segment.length > 1) chart.append(svg('path', {d: pathData(segment), class: 'tm-line-composite', 'aria-hidden': 'true'}));
    const inspect = el('div', undefined, 'tm-inspect'); inspect.setAttribute('aria-live', 'polite');
    const show = point => { state.inspected.set(employeeId, point.session); inspect.replaceChildren(...pointLines(point).map(line => el('div', line))); };
    points.forEach((point, index) => {
      const done = complete(point), cx = x(index), cy = done ? y(point.composite) : y(0);
      const group = svg('g', {class: 'tm-point ' + (done ? 'tm-point-complete' : 'tm-point-incomplete'), tabindex: 0, role: 'button'});
      group.dataset.focusKey = 'tm-point:' + employeeId + ':' + (point.session || index);
      group.dataset.session = point.session || '';
      const lines = pointLines(point);
      group.setAttribute('aria-label', lines.join('. '));
      const tip = svg('title'); tip.textContent = lines.join('\n');
      group.append(tip, svg('circle', {cx, cy, r: 22, class: 'tm-hit'}));
      group.append(done ? svg('circle', {cx, cy, r: 4, class: 'tm-dot'}) : svg('circle', {cx, cy, r: 4.5, class: 'tm-incomplete-marker'}));
      group.onclick = () => show(point); group.onfocus = () => show(point);
      group.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); show(point); } };
      chart.append(group);
    });
    wrap.append(chart);
    const remembered = points.find(point => point.session && point.session === state.inspected.get(employeeId));
    if (remembered) inspect.replaceChildren(...pointLines(remembered).map(line => el('div', line)));
    else inspect.append(el('div', mobile ? 'Tap a point to inspect it.' : 'Select or focus a point to inspect it.'));
    wrap.append(inspect);
    if (tableOn) {
      const scroller = el('div', undefined, 'tm-table-wrap'); scroller.id = uid + '-table';
      const table = el('table', undefined, 'tm-table');
      table.append(el('caption', 'Performance over time for ' + who + ', in chronological order'));
      const head = el('thead'), headRow = el('tr');
      for (const name of ['Date', 'Task', 'Composite', ...INPUTS.map(input => input.name), 'Gauge']) { const th = el('th', name); th.scope = 'col'; headRow.append(th); }
      head.append(headRow); table.append(head);
      const body = el('tbody');
      for (const point of points) {
        const row = el('tr'); row.dataset.session = point.session || '';
        row.append(el('td', dateText(point.at)), el('td', (point.project || '') + ' / ' + (point.task || '')),
          el('td', complete(point) ? value2(point.composite) : missingText(point.missing)),
          el('td', value2(point.token_prediction_accuracy)), el('td', value2(point.time_prediction_accuracy)),
          el('td', isNum(point.completion_factor) ? value2(point.completion_factor) + ' (' + statusWord(point.completion_status) + ')' : 'not available'),
          el('td', value2(point.token_efficiency)), el('td', complete(point) ? 'Complete' : 'Incomplete'));
        body.append(row);
      }
      table.append(body); scroller.append(table); wrap.append(scroller);
    } else {
      const placeholder = el('div', undefined, 'tm-table-wrap'); placeholder.id = uid + '-table'; placeholder.hidden = true; wrap.append(placeholder);
    }
    wrap.append(el('p', weightsText(view && view.weights), 'tm-footnote'));
    return wrap;
  }
  /* A telemetry display problem must never take down the Office, History, Inbox or Learnings views. */
  function guard(action, fallback) { try { return action(); } catch (error) { if (typeof console !== 'undefined') console.warn('Telemetry display skipped:', error); return fallback; } }
  function heading(text) { return el('h4', text, 'detail-label tm-heading'); }
  /* Detail-pane content: Presence, Performance over time, Token usage. UI-ROOMS-003: the owner asked for the predictions and
     trends graph to sit near the top, above the per-session usage rows, instead of below them. */
  function detailSections(employee, view, options) {
    return guard(() => buildSections(employee, view, options), el('div', 'Usage telemetry could not be displayed for this snapshot.', 'tm-notice tm-notice-error'));
  }
  function buildSections(employee, view, options) {
    const fragment = document.createDocumentFragment();
    const box = noticeElement(view);
    if (box) { fragment.append(box); return fragment; }
    const id = employee.id, metrics = view.metrics.get(id);
    fragment.append(heading('Presence'), presenceSection(view.presence.get(id), view),
      heading('Performance over time'), trendChart(id, metrics && metrics.series, view, Object.assign({name: employee.name || id}, options || {})),
      heading('Token usage'), usageSection(id, view, options));
    return fragment;
  }
  return Object.freeze({FAMILY_NAMES, INPUTS, NOT_ENABLED, EMPTY_SERIES, read, notice, noticeElement, presenceInfo, presenceBadge, presenceSection,
    usageInfo, usageBadge, usageSummary, usageSection, predictionText, missingText, weightsText, pointLines, trendChart, detailSections,
    familyName, truncate, duration, guard});
})();
window.WorkplaceTelemetry = WorkplaceTelemetry;
/* V2 responsibility rooms (UI-ROOMS-001). Tabs come only from snapshot.rooms (room-grouping-tabs-v2), seats use
   Maya's rooms-kit-2 by manifest id, and the RPG character stats pop-up reads snapshot.character_stats (section 12).
   No department, role or room name is hard-coded here. Null is never shown as zero and nothing is ranked. */
const WorkplaceRooms = (() => {
  const T = WorkplaceTelemetry;
  const HASH = /^#office\/room=([A-Za-z0-9-]{1,160})$/;
  const KIT_FILE = /^[a-z0-9_-]+\/[a-z0-9_.-]+\.png$/;
  const SHA = /^[0-9a-f]{64}$/, SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/;
  const STATUS = {claimed: {icon: 'status-claimed', symbol: '▶'}, review: {icon: 'status-awaiting-review', symbol: '◆'}, 'no-claim': {icon: 'status-no-claim', symbol: '○'}};
  const INPUT_ROWS = [['token_prediction_accuracy', 'Token prediction accuracy', ['token_prediction_accuracy']],
    ['time_prediction_accuracy', 'Time prediction accuracy', ['time_prediction_accuracy']],
    ['completion', 'Completion', ['completion', 'completion_factor']],
    ['token_efficiency', 'Token efficiency', ['token_efficiency']]];
  const numbers = new Intl.NumberFormat('en-US');
  const state = {kit: null, selected: null, rooms: [], popFor: null, lastDesk: null, stale: false, breakdown: false, announced: ''};
  const isNum = value => typeof value === 'number' && Number.isFinite(value);
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = text; if (cls) e.className = cls; return e; };
  const plural = (count, word) => count + ' ' + word + (count === 1 ? '' : 's');
  const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
  const kitUrl = id => state.kit && state.kit.files[id] ? state.kit.files[id] : null;

  function dur(seconds) {
    if (!isNum(seconds)) return null;
    const s = Math.max(0, Math.round(seconds));
    if (s < 60) return s + 's';
    const m = Math.round(s / 60);
    return m < 60 ? m + 'm' : Math.floor(m / 60) + 'h ' + String(m % 60).padStart(2, '0') + 'm';
  }
  function clock(value) {
    const time = new Date(value);
    return value && !Number.isNaN(time.getTime()) ? time.toLocaleTimeString(undefined, {hour: 'numeric', minute: '2-digit', timeZoneName: 'short'}) : null;
  }
  function stamp(value) {
    const time = new Date(value);
    return value && !Number.isNaN(time.getTime()) ? time.toLocaleString(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit', timeZoneName: 'short'}) : 'an unknown time';
  }
  function tokens(value) {
    if (!isNum(value)) return null;
    return value >= 1000000 ? (Math.round(value / 100000) / 10) + 'M' : numbers.format(value);
  }

  async function loadKit() {
    const files = {}; let box = [24, 0, 48, 48];
    try {
      const response = await fetch('/assets/rooms/manifest.json', {cache: 'no-store'});
      if (!response.ok) throw new Error('kit unavailable');
      const manifest = await response.json();
      for (const entry of Array.isArray(manifest.files) ? manifest.files : []) {
        if (entry && typeof entry.id === 'string' && typeof entry.file === 'string' && KIT_FILE.test(entry.file)) files[entry.id] = '/assets/rooms/' + entry.file;
      }
      const portrait = manifest.character && manifest.character.portrait_box;
      if (Array.isArray(portrait) && portrait.length === 4 && portrait.every(isNum)) box = portrait;
    } catch (_) { /* Seats fall back to plain shapes; text and statuses stay complete. */ }
    state.kit = {files, portraitBox: box};
    applyKit(); renderRooms();
    if (typeof state.onKit === 'function') state.onKit();
  }
  function applyKit() {
    const stage = document.getElementById('room-stage'); if (!stage) return;
    for (const [name, id] of [['--rm-shell', 'room-shell'], ['--rm-wall', 'wall-tile'], ['--rm-floor', 'floor-tile']]) {
      const url = kitUrl(id); if (url) stage.style.setProperty(name, 'url("' + url + '")'); else stage.style.removeProperty(name);
    }
    stage.classList.toggle('rm-no-kit', !kitUrl('room-shell'));
  }

  function roomList() {
    if (!data || !Array.isArray(data.rooms)) return null;
    return data.rooms.filter(room => room && typeof room.id === 'string' && /^[A-Za-z0-9-]{1,160}$/.test(room.id) && Array.isArray(room.seats));
  }
  function hashRoom() { const match = location.hash.match(HASH); return match ? match[1] : null; }
  function setHash(id, push) {
    const target = '#office/room=' + id;
    if (location.hash === target) return;
    try { history[push ? 'pushState' : 'replaceState'](null, '', target); } catch (_) { /* file or sandboxed origins */ }
  }
  function announce(text) {
    const live = document.getElementById('room-live');
    if (live && text && text !== state.announced) { state.announced = text; live.textContent = text; }
  }
  function employeeOf(id) { return data && Array.isArray(data.employees) ? data.employees.find(employee => employee.id === id) : null; }
  function statusOf(id) {
    const own = (data.tasks || []).filter(task => task.owner === id);
    const claims = own.filter(task => task.status === 'in_progress'), reviews = own.filter(task => task.status === 'in_review');
    const lines = [];
    if (claims.length) lines.push({kind: 'claimed', text: 'Claimed: ' + (claims[0].title || claims[0].id) + (claims.length > 1 ? ' +' + (claims.length - 1) : '')});
    if (reviews.length) lines.push({kind: 'review', text: 'Awaiting review' + (reviews.length > 1 ? ' +' + (reviews.length - 1) : '')});
    if (!claims.length) lines.push({kind: 'no-claim', text: 'No claim'});
    return lines;
  }
  function deskFor(id) { return [...document.querySelectorAll('#desks .rm-seat[data-employee]')].find(desk => desk.dataset.employee === id) || null; }
  function art(id, alt, onFail) {
    const url = kitUrl(id); if (!url) return null;
    const image = el('img'); image.alt = alt || ''; image.src = url; image.decoding = 'async';
    image.onerror = () => { image.remove(); if (onFail) onFail(); };
    return image;
  }
  function deskSprite(employee) {
    const room = employee && employee.room_avatar;
    if (room && room.desk === 'generated' && SHA.test(room.desk_sha256 || '') && SAFE_ID.test(employee.id)) return '/api/room-sprite/' + employee.id + '/desk/' + room.desk_sha256 + '.png';
    return null;
  }
  function portraitSource(employee) {
    const room = employee && employee.room_avatar, approved = employee && employee.approved_avatar;
    if (room && room.portrait === 'generated' && SHA.test(room.portrait_sha256 || '') && SAFE_ID.test(employee.id)) return {url: '/api/room-sprite/' + employee.id + '/portrait/' + room.portrait_sha256 + '.png', legacy: false};
    if (approved && SAFE_ID.test(approved.request || '') && SHA.test(approved.sha256 || '')) return {url: '/api/avatar/' + approved.request + '/' + approved.sha256 + '.svg', legacy: true};
    return {url: kitUrl('character-placeholder-portrait'), legacy: false};
  }

  /* UI-ROOMS-003: Team Directory link. The room that seats an employee comes only from snapshot.rooms. */
  function roomOf(id) {
    const list = roomList() || [];
    return list.find(room => room.seats.some(seat => seat && seat.employee_id === id)) || list.find(room => Array.isArray(room.members) && room.members.includes(id)) || null;
  }
  function locate(id) {
    const room = roomOf(id); if (!room) return null;
    if (state.popFor && state.popFor !== id) closePop(false);
    if (room.id !== state.selected) setHash(room.id, true);
    return room.id;
  }
  function revealDesk(id) {
    const desk = deskFor(id), stage = document.getElementById('room-stage'); if (!desk || !stage) return;
    const d = desk.getBoundingClientRect(), s = stage.getBoundingClientRect();
    if (d.left < s.left) stage.scrollLeft -= s.left - d.left + 8; else if (d.right > s.right) stage.scrollLeft += d.right - s.right + 8;
  }
  /* Team Directory portrait: the approved V2 48px portrait, else the V2 kit neutral portrait. Never the v1 SVG. */
  function directoryPortrait(employee) {
    const room = employee && employee.room_avatar, placeholder = kitUrl('character-placeholder-portrait');
    if (room && room.portrait === 'generated' && SHA.test(room.portrait_sha256 || '') && SAFE_ID.test(employee.id)) return {url: '/api/room-sprite/' + employee.id + '/portrait/' + room.portrait_sha256 + '.png', generated: true, fallback: placeholder};
    return {url: placeholder, generated: false, fallback: null};
  }

  function renderRooms() {
    const strip = document.getElementById('room-strip'), tabs = document.getElementById('room-tabs'), panel = document.getElementById('room-panel');
    const stage = document.getElementById('room-stage'), head = document.getElementById('room-head'), empty = document.getElementById('room-empty'), desks = document.getElementById('desks');
    if (!strip || !panel) return;
    renderNotice();
    const showEmpty = text => {
      state.rooms = []; tabs.replaceChildren(); desks.replaceChildren(); strip.hidden = true; stage.hidden = true; head.hidden = true;
      panel.removeAttribute('role'); panel.removeAttribute('aria-labelledby'); empty.hidden = false; empty.textContent = text; closePop(false);
    };
    if (!data) { showEmpty('Workplace data is unavailable. Retrying.'); return; }
    const list = roomList();
    if (!list) { showEmpty('Room data is not available from this dashboard server.'); return; }
    if (!list.length) { showEmpty('No active employees are registered yet.'); return; }
    const active = document.activeElement, tabFocused = !!(active && tabs.contains(active));
    const previous = state.selected, wanted = hashRoom();
    let target = list.some(room => room.id === wanted) ? wanted : null;
    if (!target) {
      target = list[0].id;
      const removed = previous && previous !== target && !list.some(room => room.id === previous) ? state.rooms.find(room => room.id === previous) : null;
      if (removed && wanted === previous) announce((removed.label || removed.id) + ' no longer has active members. Showing ' + (list[0].label || list[0].id) + '.');
      setHash(target, false);
    }
    if (target !== previous && state.popFor) closePop(false);
    state.selected = target; state.rooms = list;
    const fragment = document.createDocumentFragment();
    for (const room of list) {
      const chosen = room.id === target, counts = room.counts || {};
      const people = isNum(counts.people) ? counts.people : room.members ? room.members.length : 0;
      const claimed = isNum(counts.claimed) ? counts.claimed : 0, review = isNum(counts.awaiting_review) ? counts.awaiting_review : 0;
      const label = String(room.label || room.id);
      const tab = el('button', undefined, 'rm-tab');
      tab.type = 'button'; tab.id = 'room-tab-' + room.id; tab.dataset.room = room.id; tab.dataset.focusKey = 'room-tab:' + room.id;
      tab.setAttribute('role', 'tab'); tab.setAttribute('aria-controls', 'room-panel'); tab.setAttribute('aria-selected', String(chosen)); tab.tabIndex = chosen ? 0 : -1;
      tab.setAttribute('aria-label', label + ', ' + people + ' ' + (people === 1 ? 'person' : 'people') + (claimed ? ', ' + claimed + ' claimed' : '') + (review ? ', ' + review + ' awaiting review' : ''));
      tab.title = label;
      const top = el('span', undefined, 'rm-tab-top'), count = el('span', String(people), 'rm-tab-count');
      count.setAttribute('aria-hidden', 'true'); top.append(el('span', label, 'rm-tab-label'), count); tab.append(top);
      const extra = [claimed ? claimed + ' claimed' : null, review ? review + ' review' : null].filter(Boolean);
      if (extra.length) tab.append(el('span', extra.join(' · '), 'rm-tab-sub'));
      tab.onclick = () => choose(room.id, true, true);
      tab.onkeydown = keydown;
      fragment.append(tab);
    }
    const keptScroll = tabs.scrollLeft;
    tabs.replaceChildren(fragment);
    tabs.scrollLeft = keptScroll;  // rebuilding the tabs must not move a strip the user scrolled
    strip.hidden = false; stage.hidden = false; head.hidden = false; empty.hidden = true;
    panel.setAttribute('role', 'tabpanel'); panel.setAttribute('aria-labelledby', 'room-tab-' + target);
    const room = list.find(item => item.id === target), counts = room.counts || {};
    head.replaceChildren(el('strong', String(room.label || room.id)));
    const people = isNum(counts.people) ? counts.people : room.members.length;
    for (const part of [plural(people, 'person').replace(/persons$/, 'people'), counts.claimed ? counts.claimed + ' claimed' : null, counts.awaiting_review ? counts.awaiting_review + ' awaiting review' : null,
      plural(room.seats.filter(seat => !seat || !seat.employee_id).length, 'vacant seat')].filter(Boolean)) head.append(el('span', '· ' + part, 'rm-roomhead-part'));
    renderSeats(room, desks);
    if (tabFocused && !tabs.contains(document.activeElement)) { const tab = document.getElementById('room-tab-' + target); if (tab) tab.focus({preventScroll: true}); }
    // Only reveal the selected tab when the selection changes; a 5-second poll must keep the user's scroll position.
    if (target !== previous) reveal(document.getElementById('room-tab-' + target));
    updateScroll();
    if (state.popFor) {
      const desk = deskFor(state.popFor);
      if (!desk || !employeeOf(state.popFor)) closePop(false); else buildPop(state.popFor, room, false);
    }
  }

  function renderSeats(room, desks) {
    const view = T.guard(() => T.read(data), T.read(null));
    const fragment = document.createDocumentFragment();
    for (let start = 0; start < room.seats.length; start += 4) {
      const module = el('div', undefined, 'rm-module');
      module.setAttribute('role', 'group'); module.setAttribute('aria-label', 'Workstation module ' + (start / 4 + 1));
      for (const seat of room.seats.slice(start, start + 4)) module.append(seatElement(seat, room, view));
      fragment.append(module);
    }
    desks.replaceChildren(fragment);
  }
  function seatElement(seat, room, view) {
    const employee = seat && seat.employee_id ? employeeOf(seat.employee_id) : null;
    const frame = el('span', undefined, 'rm-art'); frame.setAttribute('aria-hidden', 'true');
    const noArt = () => frame.classList.add('rm-no-art');
    if (!employee) {
      const vacant = el('div', undefined, 'rm-seat rm-vacant'); vacant.dataset.seat = seat && seat.seat_id || '';
      const image = art('workstation-vacant', '', noArt); if (image) frame.append(image); else noArt();
      const plaque = el('span', undefined, 'rm-plaque'); plaque.append(el('span', 'Vacant', 'rm-name'));
      vacant.append(frame, plaque); return vacant;
    }
    const id = employee.id, name = employee.name || id, lines = statusOf(id);
    const desk = el('button', undefined, 'desk rm-seat' + (selected === id ? ' selected' : ''));
    desk.type = 'button'; desk.dataset.employee = id; desk.dataset.seat = seat.seat_id || ''; desk.dataset.focusKey = 'desk:' + id;
    desk.setAttribute('aria-haspopup', 'dialog'); desk.setAttribute('aria-controls', 'pop'); desk.setAttribute('aria-expanded', String(state.popFor === id));
    for (const layer of ['workstation-back', 'workstation-desk']) { const image = art(layer, ''); if (image) frame.append(image); }
    const fallback = kitUrl('character-placeholder'), sprite = deskSprite(employee) || fallback;
    if (sprite) {
      const character = el('img', undefined, 'rm-character'); character.alt = ''; character.src = sprite; character.decoding = 'async';
      character.onerror = () => { if (fallback && character.getAttribute('src') !== fallback) character.src = fallback; else { character.remove(); noArt(); } };
      frame.append(character);
    } else noArt();
    const plaque = el('span', undefined, 'rm-plaque'); plaque.append(el('span', name, 'rm-name'));
    for (const line of lines) {
      const row = el('span', undefined, 'rm-st rm-st-' + line.kind), meta = STATUS[line.kind];
      const symbol = el('span', meta.symbol, 'rm-sym'); symbol.setAttribute('aria-hidden', 'true');
      const icon = art(meta.icon, '', () => row.prepend(symbol));
      row.append(icon || symbol, el('span', line.text)); row.title = line.text; plaque.append(row);
    }
    const presence = T.guard(() => T.presenceInfo(view.presence.get(id), view), null);
    if (presence && presence.state !== 'no-active-claim') {
      const host = T.presenceBadge(presence, {compact: true}); host.classList.add('tm-desk-host'); host.setAttribute('aria-hidden', 'true'); plaque.append(host);
    }
    desk.setAttribute('aria-label', name + ', ' + (employee.role || 'role unavailable') + '. ' + lines.map(line => line.text).join('. ') + '. ' + (presence ? presence.sentence + ' ' : '') + 'Opens character stats.');
    desk.onclick = () => toggle(id);
    desk.append(frame, plaque);
    return desk;
  }

  function keydown(event) {
    const tabs = [...document.querySelectorAll('#room-tabs [role="tab"]')], index = tabs.indexOf(event.currentTarget);
    let next = null;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    else if (event.key === 'Escape' && state.popFor) { event.preventDefault(); closePop(true); return; }
    if (next === null || index < 0) return;
    event.preventDefault(); choose(tabs[next].dataset.room, false, true);
  }
  function choose(id, push, focusTab) {
    if (id !== state.selected) closePop(false);
    setHash(id, push); renderRooms();
    const tab = document.getElementById('room-tab-' + id);
    if (focusTab && tab) { tab.focus({preventScroll: true}); reveal(tab); }
  }
  function reveal(tab) {
    const tabs = document.getElementById('room-tabs'); if (!tab || !tabs) return;
    if (tab.offsetLeft < tabs.scrollLeft) tabs.scrollLeft = Math.max(0, tab.offsetLeft - 8);
    else if (tab.offsetLeft + tab.offsetWidth > tabs.scrollLeft + tabs.clientWidth) tabs.scrollLeft = tab.offsetLeft + tab.offsetWidth - tabs.clientWidth + 8;
  }
  function updateScroll() {
    const tabs = document.getElementById('room-tabs'); if (!tabs) return;
    const max = tabs.scrollWidth - tabs.clientWidth;
    document.getElementById('room-prev').hidden = !(tabs.scrollLeft > 2);
    document.getElementById('room-next').hidden = !(max > 2 && tabs.scrollLeft < max - 2);
  }
  function renderNotice() {
    const notice = document.getElementById('room-notice'); if (!notice) return;
    if (state.stale && data && lastSuccess) {
      notice.replaceChildren();
      const icon = art('status-stale', ''); if (icon) notice.append(icon); else { const s = el('span', '◈'); s.setAttribute('aria-hidden', 'true'); notice.append(s); }
      notice.append(el('span', 'Showing the snapshot from ' + stamp(lastSuccess) + '. Live updates are unavailable.'));
      notice.hidden = false;
    } else notice.hidden = true;
  }
  function setStale(stale) {
    const changed = stale !== state.stale; state.stale = stale;
    if (changed && stale) announce(data ? 'Live updates are unavailable. Showing the last snapshot.' : 'Workplace data is unavailable. Retrying.');
    if (changed && !stale) state.announced = '';
    renderNotice(); if (!data) renderRooms();
  }

  function toggle(id) {
    if (state.popFor === id) { closePop(true); return; }
    state.popFor = id; state.lastDesk = id; state.breakdown = false;
    selected = id; render();
    const pop = document.getElementById('pop'), close = pop.querySelector('.rm-x');
    if (close) close.focus({preventScroll: true});
  }
  function closePop(restore) {
    const pop = document.getElementById('pop'); if (!pop) return;
    const wasOpen = !pop.hidden;
    pop.hidden = true; pop.replaceChildren(); pop.classList.remove('rm-sheet'); state.popFor = null;
    for (const desk of document.querySelectorAll('#desks .rm-seat[aria-expanded="true"]')) desk.setAttribute('aria-expanded', 'false');
    if (restore && wasOpen && state.lastDesk) { const desk = deskFor(state.lastDesk); if (desk) desk.focus({preventScroll: true}); }
  }
  function tile(key, value, empty, note) {
    const box = el('div', undefined, 'rm-tile' + (value === null ? ' rm-na' : ''));
    box.append(el('span', key, 'rm-k'), el('span', value === null ? empty : value, 'rm-v'));
    for (const line of [].concat(note || [])) if (line) box.append(el('span', line, 'rm-n'));
    return box;
  }
  function section(label, title, aside) {
    const box = el('section', undefined, 'rm-sec'); box.setAttribute('aria-label', label);
    const heading = el('h3', title); if (aside) { const span = el('span', aside); span.title = aside; heading.append(span); }
    box.append(heading); return box;
  }
  function buildPop(id, room, focus) {
    const pop = document.getElementById('pop'), employee = employeeOf(id); if (!pop || !employee) return;
    const focusKey = pop.contains(document.activeElement) && document.activeElement.dataset ? document.activeElement.dataset.popKey : null;
    const openBreakdown = pop.querySelector('details.rm-breakdown');
    if (openBreakdown) state.breakdown = openBreakdown.open;
    const view = T.guard(() => T.read(data), T.read(null));
    const stats = view.available && Array.isArray(data.character_stats) ? data.character_stats.find(item => item && item.employee === id) || null : null;
    const name = employee.name || id;
    pop.replaceChildren();
    pop.setAttribute('aria-labelledby', 'pop-name'); pop.setAttribute('aria-describedby', 'pop-asof'); pop.dataset.employee = id;
    const grab = el('span', undefined, 'rm-grab'); grab.setAttribute('aria-hidden', 'true'); pop.append(grab);
    const header = el('div', undefined, 'rm-pop-hd'), frame = el('div', undefined, 'rm-frame');
    const portrait = portraitSource(employee);
    if (portrait.url) {
      const image = el('img', undefined, portrait.legacy ? 'rm-legacy' : ''); image.alt = ''; image.src = portrait.url;
      const fallback = kitUrl('character-placeholder-portrait');
      image.onerror = () => { if (fallback && image.getAttribute('src') !== fallback) { image.className = ''; image.src = fallback; } else image.remove(); };
      image.onload = place;
      frame.append(image);
    }
    frame.setAttribute('aria-hidden', 'true');
    const info = el('div'), title = el('h2', name); title.id = 'pop-name';
    info.append(title, el('p', employee.role || 'Role unavailable', 'rm-role'));
    const chips = el('div', undefined, 'rm-chips'), roomChip = el('span', String(room.label || room.id), 'rm-chip rm-chip-room');
    roomChip.title = 'Room: ' + (room.label || room.id); chips.append(roomChip);
    const presence = T.guard(() => T.presenceInfo(view.presence.get(id), view), null);
    const chip = el('span', presence ? presence.symbol + ' ' + presence.text : '– Presence not reported', 'rm-chip' + (!presence || presence.state === 'no-active-claim' ? ' rm-chip-dim' : ''));
    chip.title = presence ? presence.title : 'No presence record. Based on records, not a live process check.'; chips.append(chip);
    if (employee.room_avatar && employee.room_avatar.pending) chips.append(el('span', 'New avatar awaiting approval', 'rm-chip rm-chip-dim'));
    info.append(chips);
    const close = el('button', '×', 'rm-x'); close.type = 'button'; close.dataset.popKey = 'close'; close.setAttribute('aria-label', 'Close character stats for ' + name);
    close.onclick = () => closePop(true);
    header.append(frame, info, close); pop.append(header);
    if (!view.available) pop.append(el('p', T.notice(view) + ' Stats show as unavailable, never as zero.', 'rm-pop-note'));
    pop.append(timeSection(stats, view), tokenSection(stats, view), accuracySection(stats, view));
    const foot = el('div', undefined, 'rm-foot'), asOf = el('p', 'As of ' + stamp(view.viewTime || data.generated_at) + ' · records, not live process checks');
    asOf.id = 'pop-asof';
    const full = el('button', 'Full telemetry →', 'rm-full'); full.type = 'button'; full.dataset.popKey = 'full';
    full.onclick = () => { closePop(false); const pane = document.getElementById('details'); if (pane) { pane.tabIndex = -1; pane.scrollIntoView({block: 'start'}); pane.focus({preventScroll: true}); } };
    foot.append(asOf, full); pop.append(foot);
    // Desktop pop-ups taller than the viewport scroll inside this wrapper, so the decorative pointer is not clipped.
    const body = el('div', undefined, 'rm-pop-body');
    while (pop.firstChild) body.append(pop.firstChild);
    pop.append(body);
    pop.scrollTop = 0; body.scrollTop = 0;
    pop.hidden = false;
    const desk = deskFor(id); if (desk) desk.setAttribute('aria-expanded', 'true');
    place();
    if (focusKey) { const again = pop.querySelector('[data-pop-key="' + focusKey + '"]'); if (again) again.focus({preventScroll: true}); }
  }
  function timeSection(stats, view) {
    const current = stats ? stats.current_task : null;
    const task = current && Array.isArray(data.tasks) ? data.tasks.find(item => item.project === current.project && item.id === current.task) : null;
    const box = section('Current task time', 'Current task', current ? current.task + (task && task.title ? ' · ' + task.title : '') : null);
    const pair = el('div', undefined, 'rm-pair');
    if (!view.available || !stats) { pair.append(tile('Predicted', null, 'Unavailable', 'telemetry not available'), tile('Elapsed', null, 'Unavailable', 'telemetry not available')); box.append(pair); return box; }
    if (!current) { pair.append(tile('Predicted', null, 'No active task'), tile('Elapsed', null, 'No active task')); box.append(pair); return box; }
    const predicted = isNum(current.predicted_seconds) ? current.predicted_seconds : null, elapsed = isNum(current.elapsed_seconds) ? current.elapsed_seconds : null;
    const predictedNote = predicted === null ? 'not committed before work' : current.prediction_source === 'earlier-session' ? 'from earlier session' + (current.prediction_late ? ' (late)' : '')
      : current.prediction_late ? 'late: committed after work began' : 'committed before work';
    const since = clock(current.started_at), earlier = [];
    if (current.earlier_sessions > 0) earlier.push(isNum(current.earlier_sessions_seconds) ? '+ ' + (current.earlier_sessions_is_lower_bound ? '≥ ' : '') + dur(current.earlier_sessions_seconds) + ' in ' + plural(current.earlier_sessions, 'earlier session') : '+ ' + plural(current.earlier_sessions, 'earlier session') + ' (time unavailable)');
    pair.append(tile('Predicted', dur(predicted), 'No prediction', predictedNote), tile('Elapsed', dur(elapsed), 'Unavailable', [since ? 'since claim at ' + since : 'start time unavailable'].concat(earlier)));
    box.append(pair);
    if (predicted && elapsed !== null) {
      const ratio = elapsed / predicted, over = ratio > 1, bar = el('div', undefined, 'rm-bar' + (over ? ' rm-over' : '')), fill = el('i');
      fill.style.width = Math.min(100, Math.round(ratio * 100)) + '%'; bar.append(fill); bar.setAttribute('aria-hidden', 'true'); box.append(bar);
      box.append(el('p', over ? '▲ ' + dur(elapsed - predicted) + ' over prediction (' + Math.round(ratio * 100) + '%)' : Math.round(ratio * 100) + '% of prediction used · ' + dur(predicted - elapsed) + ' left', 'rm-meta'));
    }
    if (current.more_active_tasks > 0) box.append(el('p', '+' + plural(current.more_active_tasks, 'more active task'), 'rm-meta'));
    return box;
  }
  function tokenSection(stats, view) {
    const box = section('Token usage', 'Tokens'), pair = el('div', undefined, 'rm-pair');
    if (!view.available || !stats) { pair.append(tile('Current task', null, 'Unavailable', 'telemetry not available'), tile('Total', null, 'Unavailable', 'telemetry not available')); box.append(pair); return box; }
    const current = stats.current_task, used = current ? current.tokens : null;
    let currentTile;
    if (!current) currentTile = tile('Current task', null, 'No active task');
    else if (!used || !isNum(used.total_tokens)) currentTile = tile('Current task', null, 'Usage not reported', '○ not reported, never shown as 0');
    else {
      const split = isNum(used.input_tokens) && isNum(used.output_tokens) ? ' · ' + numbers.format(used.input_tokens) + ' in · ' + numbers.format(used.output_tokens) + ' out' : '';
      currentTile = tile('Current task', (used.is_lower_bound ? '≥ ' : '') + tokens(used.total_tokens), '', used.is_lower_bound ? '◐ partial (lower bound)' : '● observed' + split);
      currentTile.title = numbers.format(used.total_tokens) + ' tokens';
    }
    const total = stats.usage_total;
    let totalTile;
    if (!total || !isNum(total.total_tokens)) totalTile = tile('Total', null, 'Usage not reported', total && total.sessions ? 'observed 0 of ' + plural(total.sessions, 'session') : 'no reported sessions yet');
    else {
      const sessions = isNum(total.sessions) ? total.sessions : 0, observed = isNum(total.observed_sessions) ? total.observed_sessions : 0;
      totalTile = tile('Total', (total.total_is_lower_bound ? '≥ ' : '') + tokens(total.total_tokens), '', total.total_is_lower_bound ? 'observed ' + observed + ' of ' + plural(sessions, 'session') : (sessions === 1 ? 'the 1 session observed' : 'all ' + sessions + ' sessions observed'));
      totalTile.title = numbers.format(total.total_tokens) + ' tokens';
    }
    pair.append(currentTile, totalTile); box.append(pair); return box;
  }
  function accuracySection(stats, view) {
    const accuracy = stats && view.available ? stats.accuracy : null;
    const scored = accuracy && isNum(accuracy.scored_points) ? accuracy.scored_points : 0, incomplete = accuracy && isNum(accuracy.incomplete_points) ? accuracy.incomplete_points : 0;
    const box = section('Total accuracy score', 'Total accuracy', scored ? 'average of ' + plural(scored, 'scored task') : null);
    const card = el('div', undefined, 'rm-acc');
    if (!accuracy || !isNum(accuracy.score)) {
      card.classList.add('rm-na');
      const detail = !view.available || !stats ? 'Unavailable: telemetry is not available for this snapshot.' : incomplete
        ? plural(incomplete, 'task') + ' incomplete (missing prediction or usage). Scores appear once a prediction is committed before work and the work is reviewed.' : 'No scored tasks yet.';
      card.append(el('span', !view.available || !stats ? 'Unavailable' : 'Pending', 'rm-big'), el('span', detail, 'rm-meta'));
      box.append(card); return box;
    }
    const percent = Math.round(accuracy.score * 100), meter = el('span', undefined, 'rm-meter'), lit = Math.round(clamp(accuracy.score, 0, 1) * 10);
    meter.setAttribute('aria-hidden', 'true');
    for (let index = 0; index < 10; index += 1) meter.append(el('b', undefined, index < lit ? 'rm-on' : ''));
    const text = el('span'), parts = ['Composite ' + accuracy.score.toFixed(2)];
    if (isNum(accuracy.latest_score)) parts.push('latest ' + accuracy.latest_score.toFixed(2));
    if (incomplete) parts.push(incomplete + ' incomplete not counted');
    text.append(meter, el('span', parts.join(' · '), 'rm-meta'));
    card.append(el('span', percent + '%', 'rm-big'), text); box.append(card);
    const details = el('details', undefined, 'rm-breakdown'); details.open = state.breakdown;
    const summary = el('summary', 'Breakdown (four inputs)'); summary.dataset.popKey = 'breakdown'; details.append(summary);
    details.ontoggle = () => { state.breakdown = details.open; place(); };
    const table = el('table'), weights = view.weights || null;
    for (const [key, label, weightKeys] of INPUT_ROWS) {
      const value = accuracy.inputs && isNum(accuracy.inputs[key]) ? accuracy.inputs[key].toFixed(2) : '—';
      const weightKey = weights ? weightKeys.find(name => isNum(weights[name])) : null;
      const row = el('tr'); row.append(el('td', label), el('td', value), el('td', weightKey ? 'weight ' + weights[weightKey].toFixed(2) : 'weight unavailable'));
      table.append(row);
    }
    details.append(table); box.append(details); return box;
  }
  function place() {
    const pop = document.getElementById('pop'); if (!pop || pop.hidden || !state.popFor) return;
    const desk = deskFor(state.popFor); if (!desk) return;
    const anchor = desk.querySelector('.rm-art') || desk, rect = anchor.getBoundingClientRect();
    const width = document.documentElement.clientWidth, height = window.innerHeight, margin = 8, gap = 14;
    if (width < 600) { pop.classList.add('rm-sheet'); pop.dataset.side = 'sheet'; pop.style.left = ''; pop.style.top = ''; return; }
    pop.classList.remove('rm-sheet');
    const w = pop.offsetWidth, h = pop.offsetHeight, aim = rect.top + Math.min(rect.height * 0.35, 72);
    let side = 'right', left = rect.right + gap, top = aim - 40;
    if (left + w > width - margin) { side = 'left'; left = rect.left - gap - w; }
    if (left < margin) { side = 'below'; left = rect.left; top = rect.bottom + gap; }
    left = clamp(left, margin, width - w - margin); top = clamp(top, margin, height - h - margin);
    pop.style.left = Math.floor(left) + 'px'; pop.style.top = Math.floor(top) + 'px'; pop.dataset.side = side;
    pop.style.setProperty('--rm-ay', Math.round(clamp(aim - top, 20, h - 20)) + 'px');
  }

  document.addEventListener('keydown', event => {
    const pop = document.getElementById('pop'); if (!pop || pop.hidden) return;
    if (event.key === 'Escape') { event.preventDefault(); closePop(true); return; }
    if (event.key === 'Tab' && pop.contains(document.activeElement)) {
      const items = [...pop.querySelectorAll('button, summary, a[href]')].filter(item => item.offsetParent !== null);
      if (!items.length) return;
      const index = items.indexOf(document.activeElement);
      const next = event.shiftKey ? (index <= 0 ? items.length - 1 : index - 1) : (index === items.length - 1 ? 0 : index + 1);
      event.preventDefault(); items[next].focus();
    }
  });
  document.addEventListener('pointerdown', event => {
    const pop = document.getElementById('pop'); if (!pop || pop.hidden) return;
    const target = event.target;
    if (pop.contains(target) || (target.closest && target.closest('#desks .rm-seat[data-employee]'))) return;
    closePop(!(target.closest && target.closest('button, a, input, select, textarea, summary, [tabindex]')));
  });
  window.addEventListener('resize', () => { place(); updateScroll(); });
  window.addEventListener('scroll', place, {passive: true, capture: true});
  window.addEventListener('hashchange', () => { if (HASH.test(location.hash)) renderRooms(); });
  window.addEventListener('popstate', () => renderRooms());
  const tabs = document.getElementById('room-tabs');
  if (tabs) {
    tabs.addEventListener('scroll', updateScroll, {passive: true});
    document.getElementById('room-prev').onclick = () => tabs.scrollBy({left: -Math.max(120, tabs.clientWidth * 0.8)});
    document.getElementById('room-next').onclick = () => tabs.scrollBy({left: Math.max(120, tabs.clientWidth * 0.8)});
  }
  return Object.freeze({loadKit, render: renderRooms, setStale, closePop, place, dur, state, roomOf, locate, revealDesk, directoryPortrait});
})();
window.WorkplaceRooms = WorkplaceRooms;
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

function portraitFor(employee) {
  const wrapper = node('span', undefined, 'avatar avatar-v2');
  wrapper.setAttribute('aria-hidden', 'true');
  const source = WorkplaceRooms.directoryPortrait(employee);
  if (!source.url) { wrapper.classList.add('fallback-avatar'); wrapper.dataset.portrait = 'unavailable'; return wrapper; }
  const image = document.createElement('img');
  image.alt = ''; image.width = 48; image.height = 48; image.decoding = 'async'; image.src = source.url;
  wrapper.dataset.portrait = source.generated ? 'generated' : 'placeholder';
  image.onerror = () => {
    if (source.fallback && image.getAttribute('src') !== source.fallback) { image.src = source.fallback; wrapper.dataset.portrait = 'placeholder'; }
    else { image.remove(); wrapper.classList.add('fallback-avatar'); wrapper.dataset.portrait = 'unavailable'; }
  };
  wrapper.append(image);
  return wrapper;
}

function detail(employee) {
  const pane = byId('details'); pane.replaceChildren();
  if (!employee) { pane.append(node('div', 'Select a teammate to view their assignments.', 'placeholder')); return; }
  const profile = node('div', undefined, 'profile'), icon = node('div', undefined, 'profile-icon profile-icon-v2');
  icon.append(portraitFor(employee));
  const identity = node('div');
  identity.append(node('h3', employee.name || employee.id), node('p', `${employee.role || 'Role unavailable'} · ${employee.id}`));
  profile.append(icon, identity); pane.append(profile);
  pane.append(node('div', `EMPLOYEE STATUS · ${label(employee.status).toUpperCase()}`, 'detail-label'));
  pane.append(WorkplaceTelemetry.detailSections(employee, WorkplaceTelemetry.guard(() => WorkplaceTelemetry.read(data), WorkplaceTelemetry.read(null))));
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

/* The V2 kit loads asynchronously; redraw the directory portrait once its placeholder URL is known. */
WorkplaceRooms.state.onKit = () => { if (data) detail(data.employees.find(employee => employee.id === selected)); };

function render() {
  if (!data) return;
  const focusKey = document.activeElement?.dataset?.focusKey;
  const openProjects = new Set([...document.querySelectorAll('.project-entry[open]')].map(item => item.dataset.project));
  byId('team-count').textContent = data.employees.length;
  byId('active-count').textContent = data.tasks.filter(task => task.status === 'in_progress').length;
  byId('pending-count').textContent = data.tasks.filter(task => task.status === 'pending').length;
  options('inbox-project', data.projects, 'All projects'); options('inbox-participant', [{id:'owner',name:'Owner'},...data.employees], 'Everyone');
  options('history-employee', data.employees, 'All employees'); options('history-project', data.projects, 'All projects'); renderHistory();
  const people = byId('people'); people.replaceChildren();
  if (!data.employees.length) people.append(node('div', 'No registered employees.', 'placeholder'));
  if (!data.employees.some(employee => employee.id === selected)) selected = data.employees[0]?.id || null;
  const telemetryView = WorkplaceTelemetry.guard(() => WorkplaceTelemetry.read(data), WorkplaceTelemetry.read(null));
  const presenceKey = byId('presence-key'); if (presenceKey) presenceKey.hidden = !telemetryView.available;
  data.employees.forEach((employee, index) => {
    const presence = WorkplaceTelemetry.guard(() => WorkplaceTelemetry.presenceInfo(telemetryView.presence.get(employee.id), telemetryView), null);
    const choose = () => { selected = employee.id; WorkplaceRooms.locate(employee.id); render(); WorkplaceRooms.revealDesk(employee.id); };
    const person = node('button', employee.name || employee.id, `person${selected === employee.id ? ' selected' : ''}`);
    person.type = 'button'; person.onclick = choose; person.dataset.focusKey = `person:${employee.id}`;
    person.setAttribute('aria-pressed', String(selected === employee.id));
    if (presence) {
      const mark = node('span', presence.symbol, `tm-symbol tm-person-symbol tm-${presence.state}`); mark.setAttribute('aria-hidden', 'true'); person.prepend(mark);
      person.title = `${employee.name || employee.id}: ${presence.text}\n${presence.asOf}`; person.setAttribute('aria-label', `${employee.name || employee.id}. ${presence.sentence}`);
    }
    people.append(person);
  });
  detail(data.employees.find(employee => employee.id === selected));
  WorkplaceRooms.render();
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
    WorkplaceRooms.setStale(false);
  } catch (_) {
    byId('data-badge').textContent = lastSuccess ? 'STALE' : 'UNAVAILABLE';
    byId('connection').textContent = 'Connection unavailable'; byId('connection-dot').classList.add('offline');
    byId('updated').textContent = lastSuccess ? `Last updated ${lastSuccess.toLocaleString()}` : 'No data available';
    const notice = byId('snapshot-notice'); notice.hidden = false;
    notice.textContent = lastSuccess ? 'Showing the last available snapshot. Reconnecting automatically…' : 'Organization records are unavailable. Retrying automatically…';
    WorkplaceRooms.setStale(true);
  } finally { clearTimeout(timer); loading = false; }
}

async function loadArtwork() {
  try {
    const response = await fetch('/assets/manifest.json', {cache: 'no-store'});
    if (response.ok) { const manifest = await response.json(); if (manifest.version === 1) { artwork = manifest; render(); } }
  } catch (_) { /* The original placeholder remains available without artwork. */ }
}
loadArtwork(); WorkplaceRooms.loadKit(); refresh(); setInterval(refresh, 5000);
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
