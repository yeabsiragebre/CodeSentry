/* Owner workspace. Uses only the authenticated V8 APIs; credential values are
   never placed in browser state or markup. */
(() => {
  'use strict';

  const app = document.getElementById('app');
  const nav = document.getElementById('bar');
  const dialog = document.getElementById('dlg');
  const RETURN_KEY = 'codesentry.owner.dashboard-return';
  const FINDING_PAGE_SIZE = 100;
  const ACTIVITY_PAGE_SIZE = 50;
  let user = null;
  let repositories = [];
  let findings = [];
  let activity = [];
  let activeRepo = '';
  let findingOffset = 0;
  let activityOffset = 0;
  let findingsHaveMore = false;
  let activityHasMore = false;
  let findingBusy = false;
  let activityBusy = false;
  let emailVerified = false;
  let pendingResult = null;
  let header = null;
  let flash = null;
  let lastPage = '';
  let enteredAt = 0;
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

  const countUp = (element) => {
    const end = Number(element.textContent);
    if (calm || !end) return;
    const t0 = performance.now();
    const frame = (now) => {
      const k = Math.min(1, (now - t0) / 1400);
      element.textContent = Math.round(end * (1 - (1 - k) ** 3)).toLocaleString();
      if (k < 1) requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  };

  const node = (tag, value = '', className = '') => {
    const item = document.createElement(tag);
    item.textContent = value == null ? '' : String(value);
    if (className) item.className = className;
    return item;
  };
  const button = (label, action, className = '') => {
    const item = node('button', label, className);
    item.type = 'button';
    item.addEventListener('click', action);
    return item;
  };
  const api = async (path, options = {}) => {
    const response = await fetch(path, {
      credentials: 'same-origin',
      ...options,
      headers: { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.headers || {}) },
    });
    let payload = {};
    try { payload = await response.json(); } catch { /* use a safe status fallback */ }
    if (!response.ok) throw Object.assign(new Error(payload.error || payload.detail || `Request failed (${response.status})`), { status: response.status });
    return payload;
  };
  const timeLabel = (value) => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? String(value) : date.toLocaleString();
  };
  const setMessage = (message, isError = false) => {
    flash = [message, isError];
    const area = document.getElementById('owner-message');
    if (!area) return;
    area.textContent = message;
    area.classList.toggle('owner-error', isError);
  };

  function renderGate(title, description, canRetry = false) {
    nav.replaceChildren();
    const brand = node('a', 'CodeSentry', 'brand');
    brand.href = '/';
    nav.append(brand);
    const section = node('section', '', 'panel gate');
    section.append(node('h1', title), node('p', description));
    const controls = node('div', '', 'row');
    controls.append(button(canRetry ? 'Try again' : 'Sign in with GitHub', canRetry ? boot : startLogin, 'primary'));
    controls.append(button('Public dashboard', () => { window.location.assign('/'); }));
    section.append(controls);
    app.replaceChildren(section);
    app.setAttribute('aria-busy', 'false');
  }

  async function startLogin() {
    try {
      sessionStorage.setItem(RETURN_KEY, `${window.location.pathname}${window.location.search}${window.location.hash}`);
      const response = await api('/api/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ provider: 'github' }),
      });
      window.location.assign(response.authorize_url);
    } catch (error) {
      renderGate('Sign-in unavailable', error.message, true);
    }
  }

  function renderShell() {
    const brand = node('a', 'CodeSentry', 'brand');
    brand.href = '/';
    const links = node('div', '', 'links owner-nav-links');
    [['overview', 'Overview'], ['findings', 'Findings'], ['history', 'Activity history']].forEach(([key, label]) => {
      const anchor = node('a', label);
      anchor.href = `#${key}`;
      anchor.dataset.ownerNav = key;
      links.append(anchor);
    });
    const account = node('div', '', 'owner-account');
    account.append(node('span', `Signed in as ${user.username}`));
    const themeMode = document.documentElement.dataset.mode === 'light' ? 'light' : 'dark';
    const themeButton = button(themeMode === 'light' ? 'Dark mode' : 'Light mode', () => {
      const next = document.documentElement.dataset.mode === 'light' ? 'dark' : 'light';
      applyTheme(next);
      themeButton.textContent = next === 'light' ? 'Dark mode' : 'Light mode';
    });
    account.append(themeButton);
    account.append(button('Sign out', signOut));
    nav.replaceChildren(brand, links, account);
    app.replaceChildren();
    const heading = node('header', '', 'owner-header');
    header = heading;
    heading.append(node('h1', 'Your security workspace'), node('p', 'Review findings in repositories you own. Values stay masked; provider checks require your explicit confirmation for each finding.'));
    const message = node('p', '', 'owner-message');
    message.id = 'owner-message';
    message.setAttribute('role', 'status');
    message.setAttribute('aria-live', 'polite');
    app.append(heading, message);
    app.setAttribute('aria-busy', 'false');
    renderRoute();
  }

  function summaryCard(label, value) {
    const card = node('article', '', 'owner-summary-card');
    card.append(node('span', String(value)), node('small', label));
    return card;
  }

  function renderOverview() {
    const title = node('h2', 'Overview');
    const totalFindings = repositories.reduce((sum, repo) => sum + (Number(repo.finding_count) || 0), 0);
    const highFindings = repositories.reduce((sum, repo) => sum + (Number(repo.high_findings) || 0), 0);
    const cards = node('div', '', 'owner-overview');
    const authorizedCount = repositories.filter((repo) => repo.authorized).length;
    cards.append(summaryCard('Scanned repositories', repositories.length));
    cards.append(summaryCard('Authorized repositories', authorizedCount));
    cards.append(summaryCard('Potential findings', totalFindings));
    cards.append(summaryCard('High severity', highFindings));
    const repoSection = node('section', '', 'panel');
    repoSection.append(node('h3', 'Your repositories'), node('p', 'Scanned public repositories matching your signed-in GitHub account. Authorize a repository before opening its findings.'));
    if (!repositories.length) repoSection.append(node('p', 'No scanned repositories matching this GitHub account were found yet. You can add a repository you own below.'));
    const repoList = node('div', '', 'owner-repository-list');
    repositories.forEach((repo) => {
      const row = node('article', '', 'owner-repository-card');
      row.append(node('h4', repo.full_name || repo.repo_id));
      row.append(node('p', `${repo.finding_count} potential findings · ${repo.high_findings} high severity`));
      row.append(node('p', repo.authorized ? 'Authorized for this account' : 'Found by CodeSentry; authorization required'));
      row.append(button(repo.authorized ? 'Open findings' : 'Authorize and open', () => openRepository(repo.repo_id)));
      repoList.append(row);
    });
    repoSection.append(repoList);
    const addForm = document.createElement('form');
    addForm.className = 'owner-add-repository';
    const label = node('label', 'Authorize another personal repository');
    label.htmlFor = 'owner-add-repo';
    const input = document.createElement('input');
    input.id = 'owner-add-repo';
    input.name = 'repo_id';
    input.placeholder = 'your-username/repository';
    input.autocomplete = 'off';
    input.maxLength = 80;
    input.required = true;
    const submit = node('button', 'Open repository', 'primary');
    submit.type = 'submit';
    addForm.append(label, input, submit, node('p', 'CodeSentry verifies that the signed-in GitHub account owns the personal repository.'));
    addForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      try {
        const result = await api('/api/v1/owner/repositories/authorize', {
          method: 'POST', body: JSON.stringify({ repo_id: input.value.trim() }),
        });
        await loadRepositories();
        setMessage(result.message || 'Repository authorized.');
        openRepository(input.value.trim());
      } catch (error) { setMessage(error.message, true); }
      finally { submit.disabled = false; }
    });
    repoSection.append(addForm);

    const recent = node('section', '', 'panel');
    recent.append(node('h3', 'Recent activity'));
    if (!activity.length) recent.append(node('p', 'Your CodeSentry activity will appear here.'));
    else recent.append(...activity.slice(0, 5).map(activityCard));
    recent.append(button('Open full activity history', () => navigate('history')));
    app.append(title, cards, repoSection, recent);
  }

  function renderFindings() {
    const section = node('section', '', 'owner-page-section');
    section.append(node('h2', 'Findings'));
    const toolbar = node('div', '', 'owner-finding-tools');
    const repoLabel = node('label', 'Repository');
    const picker = document.createElement('select');
    picker.setAttribute('aria-label', 'Choose authorized repository');
    picker.append(new Option('Choose repository', ''));
    repositories.forEach((repo) => picker.append(new Option(repo.full_name || repo.repo_id, repo.repo_id)));
    picker.value = activeRepo;
    picker.addEventListener('change', () => openRepository(picker.value));
    repoLabel.append(picker);
    const searchLabel = node('label', 'Search loaded findings');
    const search = document.createElement('input');
    search.type = 'search';
    search.placeholder = 'File path, provider, or commit';
    search.addEventListener('input', () => renderFindingCards(section, search.value, level.value, status.value));
    searchLabel.append(search);
    const levelLabel = node('label', 'Severity');
    const level = document.createElement('select');
    [['', 'All severities'], ['HIGH', 'High'], ['MEDIUM', 'Medium'], ['LOW', 'Low']].forEach(([value, text]) => level.append(new Option(text, value)));
    level.addEventListener('change', () => renderFindingCards(section, search.value, level.value, status.value));
    levelLabel.append(level);
    const statusLabel = node('label', 'Finding status');
    const status = document.createElement('select');
    [['', 'All statuses'], ['new', 'New'], ['likely_true_positive', 'Likely true positive'], ['false_positive', 'False positive'], ['resolved', 'Resolved'], ['reopened', 'Reopened']].forEach(([value, text]) => status.append(new Option(text, value)));
    status.addEventListener('change', () => renderFindingCards(section, search.value, level.value, status.value));
    statusLabel.append(status);
    toolbar.append(repoLabel, searchLabel, levelLabel, statusLabel);
    section.append(toolbar);
    const output = node('div', '', 'owner-findings');
    output.id = 'owner-finding-results';
    section.append(output);
    const more = button('Load more findings', loadMoreFindings, 'owner-load-more');
    more.id = 'owner-load-more';
    more.hidden = !findingsHaveMore;
    section.append(more);
    app.append(section);
    renderFindingCards(section, '', '', '');
  }

  function findingCard(finding) {
    const card = node('article', '', 'owner-finding-card');
    card.dataset.findingId = finding.finding_id;
    card.append(node('h3', `${finding.provider || 'Provider not identified'} · ${finding.level}`));
    card.append(node('p', `${finding.path}:${finding.line_start}${finding.line_end === finding.line_start ? '' : `–${finding.line_end}`}`, 'owner-path'));
    card.append(node('p', `Finding #${finding.finding_id} · ${finding.status} · score ${finding.score}`));
    if (finding.masked_context) card.append(node('pre', finding.masked_context, 'owner-masked-context'));
    const commit = document.createElement('a');
    commit.className = 'owner-commit-link';
    commit.href = `https://github.com/${encodeURIComponent(finding.repo_id).replace('%2F', '/')}/commit/${finding.commit_sha}`;
    commit.target = '_blank';
    commit.rel = 'noopener noreferrer';
    commit.textContent = `Open commit ${finding.commit_sha.slice(0, 12)}`;
    card.append(commit);
    if (finding.verification_status) {
      card.append(node('p', `Latest provider response: ${finding.verification_status}${finding.verification_http_status ? ` · HTTP ${finding.verification_http_status}` : ''}`, 'owner-check-status'));
    }
    if (finding.result_email_state) card.append(node('p', `Result email: ${finding.result_email_state}`, 'owner-email-state'));
    if (finding.verification_available || finding.provider_selection_required) {
      card.append(button('Check provider response', () => confirmProviderCheck(finding), 'primary'));
    } else {
      card.append(node('p', 'Provider check unavailable for this finding. Review the commit and replace any exposed credential directly with its provider.'));
    }
    return card;
  }

  function renderFindingCards(section, query, level, status) {
    const output = section.querySelector('#owner-finding-results');
    const needle = query.trim().toLowerCase();
    const visible = findings.filter((finding) => {
      const text = `${finding.path} ${finding.provider || ''} ${finding.commit_sha} ${finding.status}`.toLowerCase();
      return (!needle || text.includes(needle)) && (!level || finding.level === level) && (!status || finding.status === status);
    });
    output.replaceChildren();
    if (!activeRepo) output.append(node('p', 'Choose one of your authorized repositories to load its findings.'));
    else if (!visible.length) output.append(node('p', findings.length ? 'No loaded findings match those filters.' : 'No findings are available for this repository.'));
    else output.append(...visible.map(findingCard));
    const count = node('p', `${visible.length} shown · ${findings.length} loaded`);
    count.className = 'owner-help';
    output.append(count);
  }

  function activityCard(event) {
    const card = node('article', '', 'owner-activity-card');
    const heading = node('div', '', 'owner-activity-card-heading');
    heading.append(node('span', String(event.category || 'activity').replaceAll('_', ' ')));
    const time = node('time', timeLabel(event.occurred_at));
    if (event.occurred_at) time.dateTime = event.occurred_at;
    heading.append(time);
    card.append(heading, node('p', event.summary || 'CodeSentry activity'));
    if (event.repository) card.append(node('p', event.repository, 'owner-activity-repository'));
    if (event.finding_id) card.append(node('p', `Finding #${event.finding_id}`));
    if (event.repo_id) card.append(button('Open repository findings', () => openRepository(event.repo_id, event.finding_id)));
    return card;
  }

  function renderHistory() {
    app.append(node('h2', 'Your activity history'));
    app.append(node('p', 'Sign-ins, repository access, provider checks, consent changes, and result-email requests. Recipient addresses and credential values are not shown.'));
    const list = node('div', '', 'owner-activity-list');
    list.id = 'owner-activity-list';
    list.append(...activity.map(activityCard));
    if (!activity.length) list.append(node('p', 'No account activity is recorded yet.'));
    app.append(list);
    const more = button('Load older activity', loadMoreActivity, 'owner-load-more');
    more.id = 'owner-activity-more';
    more.hidden = !activityHasMore;
    app.append(more);
  }

  async function renderRoute() {
    if (!user) return;
    const page = window.location.hash.slice(1).split('?')[0] || 'overview';
    nav.querySelectorAll('[data-owner-nav]').forEach((link) => {
      const active = link.dataset.ownerNav === page;
      link.classList.toggle('here', active);
      if (active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    if (page !== lastPage) {
      if (lastPage) flash = null;
      lastPage = page;
      enteredAt = performance.now();
    }
    const entering = performance.now() - enteredAt < 100;
    app.classList.toggle('enter', entering);
    const message = node('p', '', 'owner-message');
    message.id = 'owner-message';
    message.setAttribute('role', 'status');
    message.setAttribute('aria-live', 'polite');
    if (flash) {
      message.textContent = flash[0];
      message.classList.toggle('owner-error', flash[1]);
    }
    app.replaceChildren(...[header, message].filter(Boolean));
    if (page === 'findings') renderFindings();
    else if (page === 'history') renderHistory();
    else renderOverview();
    if (entering) app.querySelectorAll('.owner-overview span').forEach(countUp);
  }

  function navigate(page) {
    window.location.hash = page;
    if (window.location.hash === `#${page}`) renderRoute();
  }

  async function loadRepositories() {
    repositories = await api('/api/v1/owner/repositories');
  }

  async function loadActivity(reset = false) {
    if (activityBusy) return;
    if (reset) { activity = []; activityOffset = 0; activityHasMore = false; }
    activityBusy = true;
    try {
      const query = new URLSearchParams({ limit: String(ACTIVITY_PAGE_SIZE), offset: String(activityOffset) });
      const events = await api(`/api/v1/owner/activity?${query}`);
      activity.push(...events);
      activityOffset += events.length;
      activityHasMore = events.length === ACTIVITY_PAGE_SIZE;
      if (window.location.hash.startsWith('#history')) renderRoute();
    } catch (error) { setMessage(`Could not load history: ${error.message}`, true); }
    finally { activityBusy = false; }
  }

  async function loadFindings(reset = false, focusId = null) {
    if (!activeRepo || findingBusy) return;
    if (reset) { findings = []; findingOffset = 0; findingsHaveMore = false; }
    findingBusy = true;
    const more = document.getElementById('owner-load-more');
    if (more) { more.disabled = true; more.textContent = 'Loading…'; }
    try {
      const query = new URLSearchParams({ repo_id: activeRepo, limit: String(FINDING_PAGE_SIZE), offset: String(findingOffset) });
      const page = await api(`/api/v1/owner/repositories/findings?${query}`);
      findings.push(...page);
      findingOffset += page.length;
      findingsHaveMore = page.length === FINDING_PAGE_SIZE;
      if (more) { more.hidden = !findingsHaveMore; more.textContent = 'Load more findings'; }
      renderRoute();
      if (focusId) {
        const target = document.querySelector(`[data-finding-id="${CSS.escape(String(focusId))}"]`);
        target?.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    } catch (error) { setMessage(`Could not load findings: ${error.message}`, true); }
    finally { findingBusy = false; if (more) more.disabled = false; }
  }

  async function openRepository(repoId, focusId = null) {
    if (!repoId) return;
    activeRepo = repoId;
    window.location.hash = 'findings';
    try {
      await api('/api/v1/owner/repositories/authorize', {
        method: 'POST', body: JSON.stringify({ repo_id: repoId }),
      });
      await loadRepositories();
      await loadFindings(true, focusId);
    } catch (error) { setMessage(`Could not open repository: ${error.message}`, true); }
  }

  async function loadMoreFindings() { await loadFindings(false); }
  async function loadMoreActivity() {
    const more = document.getElementById('owner-activity-more');
    if (more) { more.disabled = true; more.textContent = 'Loading…'; }
    await loadActivity(false);
    if (more && more.isConnected) { more.disabled = false; more.textContent = 'Load older activity'; more.hidden = !activityHasMore; }
  }

  function addDialogContent(title, copy, options) {
    dialog.replaceChildren();
    const form = document.createElement('form');
    form.method = 'dialog';
    form.className = 'owner-dialog';
    form.append(node('h2', title));
    if (copy) form.append(node('p', copy));
    options?.(form);
    const controls = node('div', '', 'owner-dialog-actions');
    const cancel = node('button', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => dialog.close());
    controls.append(cancel);
    form.append(controls);
    dialog.append(form);
    dialog.showModal();
    return { form, controls };
  }

  async function confirmProviderCheck(finding) {
    const options = finding.verification_provider_options || [];
    const supported = options.filter((option) => option.available);
    const known = finding.provider && !finding.provider_selection_required;
    const { form, controls } = addDialogContent(
      'Check this key with its provider?',
      `${finding.repo_id} · finding #${finding.finding_id}. CodeSentry will re-fetch the exact public commit and verify its fingerprint before making one approved provider request.`,
      (target) => {
        if (!known) {
          target.append(node('p', supported.length ? 'Provider not identified. Choose the provider you believe issued this credential.' : 'Provider not identified, and no approved provider check is available.'));
          const label = node('label', 'Provider');
          const select = document.createElement('select');
          select.name = 'provider';
          select.required = supported.length > 0;
          select.append(new Option(supported.length ? 'Choose provider' : 'No approved provider checks', ''));
          options.forEach((option) => {
            const item = new Option(option.provider + (option.available ? '' : ' · unavailable'), option.provider);
            item.disabled = !option.available;
            select.append(item);
          });
          label.append(select);
          target.append(label);
        } else target.append(node('p', `Provider: ${finding.provider}`));
        const authority = document.createElement('label');
        const own = document.createElement('input');
        own.type = 'checkbox'; own.name = 'authority'; own.required = true;
        authority.append(own, document.createTextNode(' I own or am authorized to test this specific credential.'));
        target.append(authority);
        const consent = document.createElement('label');
        const send = document.createElement('input');
        send.type = 'checkbox'; send.name = 'send'; send.required = true;
        consent.append(send, document.createTextNode(' I want CodeSentry to send one request to this provider.'));
        target.append(consent);
        target.append(node('p', 'The credential is used transiently for this check and is never shown or emailed. A provider response is not definitive proof that a credential is active or belongs to this repository owner.', 'owner-warning'));
      },
    );
    const submit = node('button', 'Check this key', 'primary');
    submit.type = 'submit';
    submit.disabled = !known && supported.length === 0;
    controls.append(submit);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      submit.disabled = true;
      try {
        const provider = new FormData(form).get('provider');
        const result = await api(`/api/v1/owner/repositories/findings/${finding.finding_id}/verify`, {
          method: 'POST',
          body: JSON.stringify({
            finding_id: finding.finding_id,
            ...(provider ? { provider } : {}),
            confirm_provider_request: true,
            confirm_credential_authority: true,
          }),
        });
        dialog.close();
        setMessage(`Provider result: ${result.status}${result.http_status ? ` (HTTP ${result.http_status})` : ''}. ${result.explanation}`);
        await loadFindings(true);
        if (emailVerified) offerResultEmail(result);
        else setMessage(`Provider result: ${result.status}. Add and verify a GitHub email to request a result email.`);
      } catch (error) {
        const errorLine = node('p', error.message, 'owner-error');
        form.insertBefore(errorLine, controls);
        submit.disabled = false;
      }
    });
  }

  function offerResultEmail(result) {
    pendingResult = result;
    const { form, controls } = addDialogContent(
      'Email this provider check result?',
      `The ${result.provider} check returned ${result.status}. CodeSentry can email the result and a safe finding link to your verified GitHub email. The credential value is never included.`,
    );
    const submit = node('button', 'Email me the result', 'primary');
    submit.type = 'button';
    controls.append(submit);
    submit.addEventListener('click', async () => {
      if (!pendingResult) return;
      submit.disabled = true;
      try {
        const response = await api(`/api/v1/owner/verification-attempts/${pendingResult.attempt_id}/email-result`, { method: 'POST', body: '{}' });
        dialog.close();
        setMessage(response.explanation || `Result email status: ${response.status}`);
        pendingResult = null;
        await loadActivity(true);
      } catch (error) {
        form.insertBefore(node('p', error.message, 'owner-error'), controls);
        submit.disabled = false;
      }
    });
  }

  async function signOut() {
    try { await api('/api/v1/auth/logout', { method: 'POST', body: '{}' }); }
    finally { window.location.assign('/'); }
  }

  function applyTheme(mode) {
    document.documentElement.dataset.mode = mode;
    try { localStorage.setItem('cs-mode', mode); } catch { /* optional preference */ }
  }

  async function boot() {
    try { document.documentElement.dataset.mode = localStorage.getItem('cs-mode') || 'dark'; } catch { document.documentElement.dataset.mode = 'dark'; }
    app.setAttribute('aria-busy', 'true');
    try {
      user = await api('/api/v1/auth/me');
    } catch (error) {
      if (error.status === 401) renderGate('Private owner dashboard', 'Sign in with the GitHub account that owns the repository. An email link alone does not grant access.');
      else renderGate('Owner dashboard unavailable', error.message, true);
      return;
    }
    emailVerified = Boolean(user.email_verified);
    try {
      await Promise.all([loadRepositories(), loadActivity(true)]);
    } catch (error) { setMessage(`Some account data could not load: ${error.message}`, true); }
    renderShell();

    const search = new URLSearchParams(window.location.search);
    const repo = search.get('repo');
    const findingId = /^[1-9]\d*$/.test(search.get('finding_id') || '') ? Number(search.get('finding_id')) : null;
    if (repo && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo)) await openRepository(repo, findingId);
  }

  document.getElementById('owner-load-more')?.addEventListener('click', loadMoreFindings);
  document.addEventListener('click', (event) => {
    if (event.target.closest('[data-owner-nav]')) window.setTimeout(renderRoute, 0);
  });
  window.addEventListener('hashchange', () => { dialog.close(); renderRoute(); });
  document.addEventListener('pointermove', (event) => {
    document.body.style.setProperty('--mx', `${event.clientX}px`);
    document.body.style.setProperty('--my', `${event.clientY}px`);
    const card = event.target.closest?.('.panel, article');
    if (!card) return;
    const bounds = card.getBoundingClientRect();
    card.style.setProperty('--px', `${event.clientX - bounds.left}px`);
    card.style.setProperty('--py', `${event.clientY - bounds.top}px`);
  });
  boot();
})();
