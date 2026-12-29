/* Same-origin dashboard wiring. Public data is aggregate-only; local scan
   details are fetched from loopback-only routes and stay in this browser. */
(() => {
  'use strict';

  const ownerReturnKey = 'codesentry.owner.dashboard-return';
  try {
    const ownerReturn = sessionStorage.getItem(ownerReturnKey) || '';
    if (window.location.pathname === '/dashboard' && /^\/(?:owner|static\/owner\.html)(?:[?#]|$)/.test(ownerReturn)) {
      sessionStorage.removeItem(ownerReturnKey);
      window.location.replace(ownerReturn);
      return;
    }
  } catch { /* an unavailable session store must not block the public page */ }

  const byId = (id) => document.getElementById(id);
  const statsKeys = [
    ['total_repositories', 'Repositories scanned'],
    ['total_scans', 'Scan runs'],
    ['total_findings', 'Candidate findings'],
    ['recent_scans', 'Scans · last 24 hours'],
    ['recent_findings', 'Candidates · last 24 hours'],
  ];
  const endpointPaths = {
    stats: '/api/v1/public/stats',
    'findings-trend': '/api/v1/public/findings-trend',
    metrics: '/api/v1/public/metrics',
    health: '/api/v1/public/health',
  };
  const pipeline = [
    ['Search', 'Search the selected time window for configured credential-related commit-message phrases. GitHub search can return incomplete or indexed results.'],
    ['Fetch', 'Fetch matching commit details and patches. Missing, deleted, or inaccessible commit details are skipped and recorded in coverage.'],
    ['Detect', 'Extract candidate values from changed lines, apply provider patterns and generic secret checks, then filter common non-secret references and known public identifiers.'],
    ['Review', 'Versioned local rules return PASS, FAIL, UNSURE, or ERROR. The review is offline, and a PASS is not proof that a credential works.'],
    ['Protect', 'Keep raw credential material out of browser views, routine logs, reports, and disclosure messages.'],
    ['Notify', 'A current PASS must also clear provenance, published-contact, deduplication, and policy gates. Owner-authorized provider checks require separate confirmation.'],
  ];
  const snippets = [
    ['Python', 'import os\napi_key = os.environ["SERVICE_API_KEY"]'],
    ['Node.js', 'const apiKey = process.env.SERVICE_API_KEY;'],
    ['.gitignore', '.env\n.env.*\n!.env.example'],
  ];
  const checklist = [
    'Revoke exposed credentials promptly',
    'Use environment variables or a secret manager',
    'Keep local environment files out of Git',
    'Use separate credentials for development and production',
    'Review provider usage and access logs',
    'Rotate credentials after suspected exposure',
  ];

  const safeFetch = async (url) => {
    const response = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return response.json();
  };
  const format = (value) => Number(value || 0).toLocaleString();
  const coarse = (v) => (v == null ? 'Not reported' : Number(v) >= 10 ? format(Math.floor(v / 10) * 10) : '<10');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let paused = reducedMotion;
  const create = (tag, text, className) => {
    const node = document.createElement(tag);
    node.textContent = text == null ? '' : String(text);
    if (className) node.className = className;
    return node;
  };

  function renderStats(stats) {
    const target = byId('stats');
    if (!target) return;
    target.replaceChildren();
    for (const [key, label] of statsKeys) {
      const wrap = document.createElement('div');
      wrap.append(create('dt', label), create('dd', coarse(stats[key])));
      target.append(wrap);
    }
  }

  function renderTrend(trend) {
    const ordered = [...trend].sort((a, b) => String(a.day).localeCompare(String(b.day))).slice(-7);
    const peak = ordered.reduce((best, row) => Number(row.count) > Number(best?.count || 0) ? row : best, null);
    byId('i-peak').textContent = peak ? `${peak.day} · about ${format(peak.count)}` : 'No published day yet';
    byId('i-days').textContent = String(ordered.length);
    const spark = byId('spark');
    spark.replaceChildren();
    if (!ordered.length) spark.append(create('span', 'No daily count met the public display threshold.'));
    ordered.forEach((row) => {
      const bar = create('span', `${row.day}: about ${format(row.count)}`);
      bar.title = `${row.day}: about ${format(row.count)} candidates`;
      bar.style.setProperty('--bar', String(Math.max(8, Math.min(100, Number(row.count) || 8))));
      spark.append(bar);
    });
    const body = byId('table');
    body.replaceChildren();
    if (!ordered.length) {
      const tr = document.createElement('tr');
      const td = create('td', 'No published daily totals.');
      td.colSpan = 2;
      tr.append(td);
      body.append(tr);
    }
    ordered.forEach((row) => {
      const tr = document.createElement('tr');
      tr.append(create('th', row.day), create('td', `about ${format(row.count)}`));
      body.append(tr);
    });
  }

  function renderLatestScan(scan) {
    const status = byId('latest-scan-status');
    const target = byId('latest-scan-metrics');
    if (!status || !target) return;
    target.replaceChildren();
    if (!scan) { status.textContent = 'No finished commit-search scan is recorded yet.'; return; }
    const facts = [
      ['Status', scan.status], ['Started', scan.started_at ? new Date(scan.started_at).toLocaleString() : 'Unknown'],
      ['Workers', scan.workers ?? 'Not recorded'], ['Lookback', scan.lookback_hours == null ? 'Not recorded' : `${scan.lookback_hours} hours`],
      ['Repositories scanned', scan.repositories_scanned], ['Commits inspected', scan.commits_inspected],
      ['Candidate findings', scan.candidate_findings], ['Requests sent', scan.requests_sent],
      ['Search results per page', scan.results_per_page ?? 'Not recorded'],
      ['Duration', `${Math.floor((scan.duration_seconds || 0) / 60)} min ${Math.floor((scan.duration_seconds || 0) % 60)} sec`],
      ['Pages completed', scan.pages?.completed ?? 0], ['Pages incomplete', scan.pages?.incomplete ?? 0],
      ['Pages deferred', scan.pages?.deferred ?? 0], ['Pages failed', scan.pages?.failed ?? 0],
    ];
    for (const [label, value] of facts) {
      const card = document.createElement('div');
      card.append(create('b', label), create('span', typeof value === 'number' ? format(value) : value));
      target.append(card);
    }
    const finishedAt = Date.parse(scan.finished_at || '');
    let age = 'time unavailable';
    if (Number.isFinite(finishedAt)) {
      const seconds = Math.max(0, Math.floor((Date.now() - finishedAt) / 1000));
      age = seconds < 60 ? 'under a minute ago'
        : seconds < 3600 ? `${Math.floor(seconds / 60)} min ago`
          : seconds < 86400 ? `${Math.floor(seconds / 3600)} hr ago`
            : `${Math.floor(seconds / 86400)} days ago`;
    }
    status.textContent = `Finished ${scan.finished_at ? new Date(scan.finished_at).toLocaleString() : 'time unavailable'} · ${age}${scan.stop_reason ? ` · stop reason: ${scan.stop_reason}` : ''}`;
  }

  let refreshInFlight = false;
  async function refreshPublic() {
    if (refreshInFlight) return;
    refreshInFlight = true;
    const status = byId('status');
    try {
      if (!window.csData && status) status.textContent = 'Loading public totals…';
      const health = byId('i-health');
      const t0 = performance.now();
      safeFetch(endpointPaths.health)
        .then((h) => { if (health) health.textContent = h.status === 'ok' ? `Reachable, ${Math.round(performance.now() - t0)} ms` : 'Unavailable'; })
        .catch(() => { if (health) health.textContent = 'Unavailable'; });
      const [stats, trend, metrics] = await Promise.all([
        safeFetch(endpointPaths.stats), safeFetch(endpointPaths['findings-trend']),
        safeFetch(endpointPaths.metrics).catch(() => []),
      ]);
      const merged = { ...stats };
      for (const item of metrics) merged[item.name] = item.value;
      window.csData = { stats: merged, trend: [...trend].sort((a, b) => String(a.day).localeCompare(String(b.day))) };
      renderStats(stats);
      renderTrend(trend);
      renderLatestScan(stats.latest_scan);
      status.textContent = `Updated ${new Date(stats.generated_at).toLocaleString()}`;
      byId('error').hidden = true;
      document.dispatchEvent(new Event('cs-data'));
    } catch {
      if (status) status.textContent = 'Public totals unavailable';
      const error = byId('error');
      if (error) error.hidden = false;
    } finally {
      refreshInFlight = false;
    }
  }

  function bindPublicApi() {
    document.querySelectorAll('[data-api]').forEach((button) => {
      button.addEventListener('click', async () => {
        document.querySelectorAll('[data-api]').forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
        const key = button.dataset.api;
        const output = byId('api-out');
        if (!endpointPaths[key]) return;
        output.textContent = 'Loading…';
        try { output.textContent = JSON.stringify(await safeFetch(endpointPaths[key]), null, 2); }
        catch (error) { output.textContent = `Could not load endpoint: ${error.message}`; }
      });
    });
  }

  function bindThemeAndControls() {
    const motion = byId('motion');
    const showMotion = () => {
      document.body.dataset.paused = paused ? '1' : '';
      if (motion) motion.textContent = paused ? 'Play motion' : 'Pause motion';
    };
    motion?.addEventListener('click', () => { paused = !paused; showMotion(); });
    showMotion();
    const themeButton = document.createElement('button');
    themeButton.id = 'mode';
    themeButton.type = 'button';
    document.querySelector('nav')?.append(themeButton);
    const applyTheme = (mode) => {
      document.documentElement.dataset.mode = mode;
      themeButton.textContent = mode === 'light' ? 'Dark' : 'White';
      themeButton.setAttribute('aria-pressed', String(mode === 'light'));
      try { localStorage.setItem('cs-mode', mode); } catch { /* optional browser storage */ }
    };
    let saved;
    try { saved = localStorage.getItem('cs-mode'); } catch { /* optional browser storage */ }
    applyTheme((document.documentElement.dataset.mode || saved) === 'light' ? 'light' : 'dark');
    themeButton.addEventListener('click', () => {
      applyTheme(document.documentElement.dataset.mode === 'light' ? 'dark' : 'light');
      document.dispatchEvent(new Event('cs-theme'));
    });
    document.addEventListener('keydown', (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        byId('palette')?.showModal();
      }
      if (event.key === 'Escape') byId('palette')?.close();
    });
    byId('palette')?.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => byId('palette').close()));
    byId('refresh')?.addEventListener('click', refreshPublic);
    byId('palette')?.addEventListener('click', (event) => { if (event.target === byId('palette')) byId('palette').close(); });
    const host = byId('morph');
    if (host) {
      host.innerHTML = '<span class="ghost" aria-hidden="true">leaked secrets</span><span class="live">leaked secrets</span>';
      const word = host.lastChild;
      let timer;
      const morph = (to) => {
        clearInterval(timer);
        if (paused) { word.textContent = to; return; }
        let n = 0;
        timer = setInterval(() => {
          n += 1;
          word.textContent = [...to].map((c, i) => (i < n || c === ' ' ? c : '01#$%&*<>'[Math.floor(Math.random() * 9)])).join('');
          if (n >= to.length) clearInterval(timer);
        }, 35);
      };
      host.onpointerenter = host.onfocus = () => morph('credentials');
      host.onpointerleave = host.onblur = () => morph('leaked secrets');
      host.onclick = () => morph(word.textContent === 'credentials' ? 'leaked secrets' : 'credentials');
    }
    byId('csv')?.addEventListener('click', () => {
      if (!window.csData) return;
      const rows = [['day', 'coarsened_candidate_count'], ...window.csData.trend.map((row) => [row.day, row.count])];
      const content = rows.map((row) => row.map((item) => `"${String(item).replaceAll('"', '""')}"`).join(',')).join('\r\n');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
      link.download = 'codesentry-public-findings-trend.csv';
      link.click();
      URL.revokeObjectURL(link.href);
    });
  }

  function bindPipeline() {
    const buttons = byId('step-buttons');
    pipeline.forEach(([title, text], index) => {
      const button = create('button', title);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(index === 0));
      button.addEventListener('click', () => selectStep(index));
      buttons.append(button);
    });
    window.csPick = selectStep;
    function selectStep(index) {
      const selected = Math.max(0, Math.min(pipeline.length - 1, Number(index) || 0));
      [...buttons.children].forEach((button, i) => button.setAttribute('aria-pressed', String(i === selected)));
      byId('step-title').textContent = pipeline[selected][0];
      byId('step-text').textContent = pipeline[selected][1];
      document.dispatchEvent(new CustomEvent('cs-step', { detail: selected }));
    }
    selectStep(0);
  }

  function bindProtectTools() {
    const checks = byId('checks');
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem('codesentry.protect.checks') || '[]'); } catch { saved = []; }
    if (!Array.isArray(saved)) saved = [];
    checklist.forEach((label, index) => {
      const wrapper = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.checked = saved.includes(index);
      input.addEventListener('change', update);
      wrapper.append(input, create('span', label));
      checks.append(wrapper);
    });
    function update() {
      const done = [...checks.querySelectorAll('input:checked')].map((input) => [...checks.querySelectorAll('input')].indexOf(input));
      try { localStorage.setItem('codesentry.protect.checks', JSON.stringify(done)); } catch { /* optional browser storage */ }
      byId('bar').value = done.length;
      byId('score').textContent = `${done.length} of ${checklist.length} steps complete`;
    }
    update();
    let selectedSnippet = 0;
    snippets.forEach(([name], index) => {
      const button = create('button', name);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(index === 0));
      button.addEventListener('click', () => {
        selectedSnippet = index;
        [...byId('snips').children].forEach((item, i) => item.setAttribute('aria-pressed', String(i === index)));
        byId('snippet').textContent = snippets[index][1];
      });
      byId('snips').append(button);
    });
    byId('snippet').textContent = snippets[0][1];
    byId('copy')?.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(snippets[selectedSnippet][1]);
        byId('copy').textContent = 'Copied';
        setTimeout(() => { byId('copy').textContent = 'Copy'; }, 1500);
      } catch { byId('copy').textContent = 'Copy unavailable'; }
    });
  }

  function bindPatternLab() {
    const input = byId('lab-in');
    const output = byId('lab-out');
    const rules = [
      ['AWS access key ID format', /AKIA[0-9A-Z]{16}/],
      ['GitHub token format', /gh[pousr]_[A-Za-z0-9]{36}/],
      ['Private key header', /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
      ['Password inside a connection URL', /\w+:\/\/[^/\s:]+:([^@\s]+)@/],
      ['Secret-like assignment', /(?:key|secret|token|passw(?:or)?d)\w*\s*[:=]\s*["']([^"']{6,})["']/i],
    ];
    function render() {
      output.replaceChildren();
      let matched = 0;
      let placeholders = 0;
      input.value.split('\n').forEach((line, i) => {
        const rule = rules.find(([, pattern]) => pattern.test(line));
        if (!rule) return;
        matched += 1;
        const match = line.match(rule[1]);
        const value = match[1] || match[0];
        const fake = /example|fake|dummy|changeme|xxxx|your[_-]/i.test(value);
        if (fake) placeholders += 1;
        const item = create('li', '', fake ? 'soft' : '');
        item.append(create('b', `Line ${i + 1}: ${rule[0]}`), create('span', fake ? 'Looks like a placeholder' : 'Candidate for review'), create('code', `${value.slice(0, 4)}••••••`));
        output.append(item);
      });
      if (!output.children.length) {
        const item = create('li', '', 'soft');
        item.append(create('b', 'No pattern matched.'), create('span', 'That does not prove the text is safe.'));
        output.append(item);
      }
      const status = byId('lab-scanner-status');
      if (status) status.textContent = `${matched} local example line${matched === 1 ? '' : 's'} matched; ${placeholders} ${placeholders === 1 ? 'looks' : 'look'} placeholder-like. This illustration is not a production scan.`;
    }
    input.addEventListener('input', render);
    render();
  }

  function bindReferenceMotion() {
    let pointerFrame = 0;
    let latestPointer = null;
    document.addEventListener('pointermove', (event) => {
      latestPointer = { x: event.clientX, y: event.clientY, target: event.target };
      if (pointerFrame) return;
      pointerFrame = requestAnimationFrame(() => {
        pointerFrame = 0;
        const point = latestPointer;
        latestPointer = null;
        if (!point) return;
        document.body.style.setProperty('--mx', `${point.x}px`);
        document.body.style.setProperty('--my', `${point.y}px`);
        const card = point.target instanceof Element
          ? point.target.closest('.repo-card, .panel, #owner-portal, #stats > div, .insights > div, .cards > div')
          : null;
        if (!card) return;
        const bounds = card.getBoundingClientRect();
        card.style.setProperty('--px', `${point.x - bounds.left}px`);
        card.style.setProperty('--py', `${point.y - bounds.top}px`);
      });
    }, { passive: true });

    const boot = byId('boot');
    if (reducedMotion) {
      boot?.remove();
      document.body.classList.add('ready');
      return;
    }

    let started = false;
    const countUp = () => {
      document.querySelectorAll('#stats dd').forEach((value) => {
        const finalText = value.textContent.trim();
        const finalValue = Number(finalText.replace(/[^\d]/g, ''));
        if (finalText.includes('<') || !finalValue) return;
        const startTime = performance.now();
        const frame = (now) => {
          const progress = Math.min(1, (now - startTime) / 1400);
          value.textContent = progress < 1
            ? Math.round(finalValue * (1 - (1 - progress) ** 3)).toLocaleString()
            : finalText;
          if (progress < 1) requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
      });
    };
    const start = () => {
      if (started || !boot) return;
      started = true;
      boot.classList.add('out');
      setTimeout(() => {
        boot.remove();
        document.body.classList.add('ready');
        if (window.csData) countUp();
        else document.addEventListener('cs-data', countUp, { once: true });
      }, 750);
    };
    if (boot) {
      boot.addEventListener('click', start, { once: true });
      setTimeout(start, 2000);
    } else {
      document.body.classList.add('ready');
    }
  }

  function bindViewExtras() {
    document.querySelectorAll('.panel canvas:not(#galaxy)').forEach((canvas) => {
      const button = create('button', 'Expand view', 'expand');
      button.type = 'button';
      button.addEventListener('click', () => {
        button.textContent = canvas.classList.toggle('tall') ? 'Shrink view' : 'Expand view';
        dispatchEvent(new Event('resize'));
      });
      canvas.before(button);
    });
    const links = [...document.querySelectorAll('nav .links a')];
    const spy = new IntersectionObserver((entries) => entries.forEach((entry) => {
      if (entry.isIntersecting) links.forEach((a) => a.classList.toggle('here', a.hash === `#${entry.target.id}`));
    }), { rootMargin: '-30% 0px -60% 0px' });
    links.forEach((a) => { const target = document.querySelector(a.hash); if (target) spy.observe(target); });
  }

  bindViewExtras();
  bindPublicApi();
  bindThemeAndControls();
  bindPipeline();
  bindProtectTools();
  bindPatternLab();
  bindReferenceMotion();
  refreshPublic();
  setInterval(() => { if (!document.hidden) refreshPublic(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshPublic(); });
})();
