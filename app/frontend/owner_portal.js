/* Private, same-origin owner workflow. Finding values never enter the DOM. */
(() => {
  const byId = (id) => document.getElementById(id);
  const loginButton = byId('owner-login');
  const workspace = byId('owner-workspace');
  const message = byId('owner-message');
  const findings = byId('owner-findings');
  const checkDialog = byId('provider-confirm-dialog');
  const emailDialog = byId('result-email-dialog');
  const returnStorageKey = 'codesentry.owner.return-query';
  let currentRepo = '';
  let repositories = [];
  let loadedFindings = [];
  let nextOffset = 0;
  let findingsLoading = false;
  const findingPageSize = 100;
  let activityOffset = 0;
  let activityLoading = false;
  const activityPageSize = 50;
  let emailVerified = false;
  let pendingFinding = null;
  let pendingProvider = null;
  let pendingResult = null;

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: 'same-origin',
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    });
    let data = {};
    try { data = await response.json(); } catch { /* use generic fallback */ }
    if (!response.ok) throw new Error(data.error || data.detail || `Request failed (${response.status})`);
    return data;
  }

  function setMessage(text, isError = false) {
    message.textContent = text;
    message.classList.toggle('owner-error', isError);
  }

  function textNode(tag, text, className = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  async function startLogin() {
    loginButton.disabled = true;
    try {
      if (window.location.search) sessionStorage.setItem(returnStorageKey, window.location.search);
      const result = await api('/api/v1/auth/login', {
        method: 'POST', body: JSON.stringify({ provider: 'github' }),
      });
      window.location.assign(result.authorize_url);
    } catch (error) {
      setMessage(error.message, true);
      loginButton.disabled = false;
    }
  }

  async function refreshSession() {
    let user;
    try {
      user = await api('/api/v1/auth/me');
    } catch {
      loginButton.hidden = false;
      workspace.hidden = true;
      return;
    }
    loginButton.hidden = true;
    workspace.hidden = false;
    emailVerified = Boolean(user.email_verified);
    byId('owner-identity').textContent = `Signed in as ${user.username}. Repository ownership is checked for every action.`;
    await loadAuthorizedRepositories();
    await loadOwnerActivity(true);
    const returnQuery = sessionStorage.getItem(returnStorageKey) || window.location.search;
    sessionStorage.removeItem(returnStorageKey);
    if (returnQuery) {
      const params = new URLSearchParams(returnQuery);
      const repoId = params.get('repo') || '';
      const rawFindingId = params.get('finding_id') || '';
      const findingId = /^[1-9]\d*$/.test(rawFindingId) ? Number(rawFindingId) : null;
      if (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repoId)) {
        byId('owner-repo').value = repoId;
        await openRepository(repoId, findingId);
      }
      window.history.replaceState(null, '', window.location.pathname);
    }
  }

  async function loadAuthorizedRepositories() {
    const picker = byId('owner-repo-picker');
    const selected = currentRepo || picker.value;
    try {
      repositories = await api('/api/v1/owner/repositories');
      picker.replaceChildren(new Option('Choose a repository', ''));
      let total = 0;
      let high = 0;
      for (const repository of repositories) {
        const name = repository.full_name || repository.repo_id;
        picker.append(new Option(`${name} · ${repository.finding_count} findings`, repository.repo_id));
        total += Number(repository.finding_count) || 0;
        high += Number(repository.high_findings) || 0;
      }
      byId('owner-overview-repos').textContent = String(repositories.length);
      byId('owner-overview-findings').textContent = String(total);
      byId('owner-overview-high').textContent = String(high);
      byId('owner-overview').hidden = false;
      if (repositories.some((repository) => repository.repo_id === selected)) picker.value = selected;
      if (!repositories.length) setMessage('No repositories are authorized yet. Open one of your public repositories below.');
    } catch (error) {
      setMessage(`Could not load authorized repositories: ${error.message}`, true);
    }
  }

  function renderFindings() {
    const search = byId('owner-finding-search').value.trim().toLowerCase();
    const level = byId('owner-finding-level').value;
    const status = byId('owner-finding-status').value;
    const visible = loadedFindings.filter((finding) => {
      const haystack = `${finding.path} ${finding.provider || ''} ${finding.commit_sha}`.toLowerCase();
      return (!search || haystack.includes(search))
        && (!level || finding.level === level)
        && (!status || finding.status === status);
    });
    findings.replaceChildren(...visible.map(findingCard));
    byId('owner-finding-count').textContent = `${visible.length} shown · ${loadedFindings.length} loaded`;
  }

  async function loadMoreFindings() {
    if (!currentRepo || findingsLoading) return;
    findingsLoading = true;
    const button = byId('owner-load-more');
    button.disabled = true;
    button.textContent = 'Loading…';
    try {
      const query = new URLSearchParams({ repo_id: currentRepo, limit: String(findingPageSize), offset: String(nextOffset) });
      const data = await api(`/api/v1/owner/repositories/findings?${query}`);
      loadedFindings.push(...data);
      nextOffset += data.length;
      renderFindings();
      button.hidden = data.length < findingPageSize;
      setMessage(`${loadedFindings.length} finding(s) loaded. Credential values remain masked.`);
    } catch (error) {
      setMessage(error.message, true);
    } finally {
      findingsLoading = false;
      button.disabled = false;
      button.textContent = 'Load more findings';
    }
  }

  function activityCard(event) {
    const card = document.createElement('article');
    card.className = 'owner-activity-card';
    const heading = document.createElement('div');
    heading.className = 'owner-activity-card-heading';
    heading.append(textNode('span', event.category.replaceAll('_', ' '), 'owner-activity-category'));
    const timestamp = new Date(event.occurred_at);
    heading.append(textNode('time', Number.isNaN(timestamp.valueOf())
      ? event.occurred_at
      : timestamp.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })));
    card.append(heading, textNode('p', event.summary));
    if (event.repository) card.append(textNode('p', event.repository, 'owner-activity-repository'));
    if (event.finding_id) card.append(textNode('p', `Finding #${event.finding_id}`, 'owner-help'));
    if (event.repo_id) {
      const open = textNode('button', event.finding_id ? 'Open finding' : 'Open repository');
      open.type = 'button';
      open.addEventListener('click', () => openRepository(event.repo_id, event.finding_id || null));
      card.append(open);
    }
    return card;
  }

  async function loadOwnerActivity(reset = false) {
    if (activityLoading) return;
    if (reset) {
      activityOffset = 0;
      byId('owner-activity-list').replaceChildren();
      byId('owner-activity-more').hidden = true;
    }
    activityLoading = true;
    const button = byId('owner-activity-more');
    button.disabled = true;
    const endpoint = `/api/v1/owner/activity?${new URLSearchParams({ limit: String(activityPageSize), offset: String(activityOffset) })}`;
    try {
      const events = await api(endpoint);
      const list = byId('owner-activity-list');
      list.append(...events.map(activityCard));
      activityOffset += events.length;
      button.hidden = events.length < activityPageSize;
      if (reset && !events.length) {
        list.append(textNode('p', 'Your CodeSentry activity will appear here.', 'owner-help'));
      }
    } catch (error) {
      setMessage(`Could not load activity history: ${error.message}`, true);
    } finally {
      activityLoading = false;
      button.disabled = false;
    }
  }

  function askForResultEmail(finding, attemptId, result) {
    pendingResult = { findingId: finding.finding_id, attemptId };
    byId('result-email-submit').disabled = !emailVerified;
    byId('result-email-copy').textContent = emailVerified
      ? `The ${result.provider} check returned ${result.status}. Would you like this result and the finding link emailed to your verified GitHub account address?`
      : `The ${result.provider} check returned ${result.status}. Your GitHub account has no verified email address, so the result is shown here only.`;
    if (emailVerified) emailDialog.showModal();
  }

  function resultEmailButton(finding, card) {
    if (!finding.verification_attempt_id || !finding.verification_status) return;
    const state = finding.result_email_state || 'NOT_REQUESTED';
    if (state === 'SENT') {
      card.append(textNode('p', 'Result email sent to your verified account address.', 'owner-email-state'));
      return;
    }
    if (state === 'SENDING' || state === 'UNCERTAIN') {
      card.append(textNode('p', 'Email delivery is pending or uncertain. It will not be resent automatically.', 'owner-email-state'));
      return;
    }
    const button = textNode('button', 'Email this check result');
    button.type = 'button';
    button.addEventListener('click', () => askForResultEmail(finding, finding.verification_attempt_id, {
      provider: finding.verification_provider || finding.provider || 'provider',
      status: finding.verification_status,
    }));
    card.append(button);
  }

  function findingCard(finding) {
    const card = document.createElement('article');
    card.className = 'owner-finding-card';
    card.id = `finding-${finding.finding_id}`;
    card.append(textNode('h3', `${finding.provider || 'Unclassified provider'} · ${finding.level}`));
    card.append(textNode('p', `${finding.path}:${finding.line_start}${finding.line_end === finding.line_start ? '' : `–${finding.line_end}`}`, 'owner-path'));
    card.append(textNode('p', `Commit ${finding.commit_sha.slice(0, 12)} · Finding status: ${finding.status}`));
    if (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(finding.repo_id) && /^[a-f0-9]{7,40}$/i.test(finding.commit_sha)) {
      const commitLink = document.createElement('a');
      commitLink.href = `https://github.com/${encodeURIComponent(finding.repo_id).replace('%2F', '/')}/commit/${finding.commit_sha}`;
      commitLink.target = '_blank';
      commitLink.rel = 'noopener noreferrer';
      commitLink.textContent = 'Open public commit';
      commitLink.className = 'owner-commit-link';
      card.append(commitLink);
    }
    if (finding.masked_context) card.append(textNode('pre', finding.masked_context, 'owner-masked-context'));
    if (finding.verification_status) {
      const status = `${finding.verification_status}${finding.verification_http_status ? ` (HTTP ${finding.verification_http_status})` : ''}`;
      card.append(textNode('p', `Provider check: ${status}`, 'owner-check-status'));
    }
    resultEmailButton(finding, card);
    let providerSelect = null;
    if (finding.provider_selection_required) {
      card.append(textNode('p', 'Provider not identified. Choose the provider you believe issued this key. A wrong choice may produce an inconclusive result.', 'owner-help'));
      const label = textNode('label', 'Choose provider');
      label.htmlFor = `provider-choice-${finding.finding_id}`;
      providerSelect = document.createElement('select');
      providerSelect.id = label.htmlFor;
      providerSelect.className = 'owner-provider-select';
      providerSelect.append(new Option('Select a provider', '', true, true));
      providerSelect.options[0].disabled = true;
      for (const option of finding.verification_provider_options || []) {
        const item = new Option(
          option.available ? option.provider : `${option.provider} — check unavailable`,
          option.provider,
        );
        item.disabled = !option.available;
        providerSelect.append(item);
      }
      providerSelect.disabled = !finding.verification_available;
      card.append(label, providerSelect);
    }
    const label = finding.verification_status ? 'Check this key again' : 'Check if this key is alive';
    const button = textNode('button', label);
    button.type = 'button';
    button.disabled = !finding.verification_available;
    if (providerSelect) {
      button.textContent = 'Check with selected provider';
      button.disabled = button.disabled || !providerSelect.value;
      providerSelect.addEventListener('change', () => { button.disabled = !finding.verification_available || !providerSelect.value; });
    }
    button.title = finding.verification_available ? '' : 'No approved provider check is available, or this finding lacks eligible review provenance.';
    if (!finding.verification_available) {
      card.append(textNode('p', 'A provider check is unavailable because the finding lacks eligible review provenance or no approved read-only provider check is configured.', 'owner-help'));
    }
    button.addEventListener('click', () => {
      pendingFinding = finding;
      pendingProvider = providerSelect ? providerSelect.value : finding.provider;
      byId('provider-confirm-copy').textContent = `The provider was ${finding.provider_selection_required ? 'not identified by CodeSentry; you selected' : 'identified as'} ${pendingProvider}. CodeSentry will re-fetch the candidate at ${finding.path}:${finding.line_start}, verify its private fingerprint, then send one request to ${pendingProvider}. A wrong provider choice can return an inconclusive result. By continuing you confirm you own or are authorized to test this particular credential.`;
      checkDialog.showModal();
    });
    card.append(button);
    return card;
  }

  async function loadFindings(repoId, findingId = null) {
    currentRepo = repoId;
    byId('owner-repo-picker').value = repoId;
    byId('owner-finding-tools').hidden = Boolean(findingId);
    byId('owner-load-more').hidden = true;
    loadedFindings = [];
    nextOffset = 0;
    setMessage('Loading findings…');
    findings.replaceChildren();
    try {
      const query = new URLSearchParams({ repo_id: repoId, limit: findingId ? '1' : String(findingPageSize) });
      if (findingId) query.set('finding_id', String(findingId));
      const data = await api(`/api/v1/owner/repositories/findings?${query}`);
      loadedFindings = data;
      nextOffset = findingId ? 0 : data.length;
      renderFindings();
      if (findingId && data.length) {
        const target = byId(`finding-${findingId}`);
        target.classList.add('owner-finding-focus');
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setMessage('This notice links to the specific finding. Its credential value remains masked.');
      } else if (findingId) {
        setMessage('That finding is not available for this repository or account.', true);
      } else {
        setMessage(data.length ? `${data.length} finding(s) shown. Credential values remain masked.` : 'No findings were returned for this repository.');
        byId('owner-finding-tools').hidden = false;
        byId('owner-load-more').hidden = data.length < findingPageSize;
      }
    } catch (error) {
      setMessage(error.message, true);
    }
  }

  async function authorizeRepo(event) {
    event.preventDefault();
    const repoId = byId('owner-repo').value.trim();
    await openRepository(repoId);
  }

  async function openRepository(repoId, findingId = null) {
    setMessage('Checking GitHub ownership…');
    try {
      await api('/api/v1/owner/repositories/authorize', {
        method: 'POST', body: JSON.stringify({ repo_id: repoId }),
      });
      await loadAuthorizedRepositories();
      const requested = repoId.trim().toLowerCase();
      const repository = repositories.find((item) =>
        item.repo_id.toLowerCase() === requested || item.full_name.toLowerCase() === requested);
      await loadFindings(repository?.repo_id || repoId, findingId);
    } catch (error) {
      setMessage(error.message, true);
    }
  }

  async function confirmProviderCheck() {
    if (!pendingFinding) return;
    const finding = pendingFinding;
    const button = byId('provider-confirm-submit');
    button.disabled = true;
    button.textContent = 'Checking…';
    try {
      const result = await api(`/api/v1/owner/repositories/findings/${finding.finding_id}/verify`, {
        method: 'POST',
        body: JSON.stringify({
          finding_id: finding.finding_id,
          provider: pendingProvider,
          confirm_provider_request: true,
          confirm_credential_authority: true,
        }),
      });
      checkDialog.close();
      byId('owner-check-result').replaceChildren(
        textNode('p', `Provider result: ${result.status}${result.http_status ? ` (HTTP ${result.http_status})` : ''}. ${result.explanation}`, 'owner-check-status'),
      );
      await loadFindings(currentRepo);
      askForResultEmail(finding, result.attempt_id, result);
      if (!emailVerified) setMessage('The provider result is shown above. Add and verify an email address to request a result email.');
    } catch (error) {
      setMessage(error.message, true);
    } finally {
      pendingFinding = null;
      pendingProvider = null;
      button.disabled = false;
      button.textContent = 'Check this key';
    }
  }

  async function sendResultEmail() {
    if (!pendingResult) return;
    const button = byId('result-email-submit');
    button.disabled = true;
    button.textContent = 'Sending…';
    try {
      const result = await api(
        `/api/v1/owner/verification-attempts/${pendingResult.attemptId}/email-result`,
        { method: 'POST', body: '{}' },
      );
      emailDialog.close();
      setMessage(result.explanation);
      if (currentRepo) await loadFindings(currentRepo);
    } catch (error) {
      setMessage(error.message, true);
    } finally {
      button.textContent = 'Email me the result';
      button.disabled = !emailVerified;
      pendingResult = null;
    }
  }

  loginButton.addEventListener('click', startLogin);
  byId('owner-repo-form').addEventListener('submit', authorizeRepo);
  byId('owner-repo-picker').addEventListener('change', (event) => {
    if (event.target.value) openRepository(event.target.value);
  });
  byId('owner-refresh').addEventListener('click', loadAuthorizedRepositories);
  byId('owner-activity-refresh').addEventListener('click', () => loadOwnerActivity(true));
  byId('owner-activity-more').addEventListener('click', () => loadOwnerActivity(false));
  byId('owner-load-more').addEventListener('click', loadMoreFindings);
  byId('owner-finding-search').addEventListener('input', renderFindings);
  byId('owner-finding-level').addEventListener('change', renderFindings);
  byId('owner-finding-status').addEventListener('change', renderFindings);
  byId('provider-confirm-submit').addEventListener('click', confirmProviderCheck);
  byId('result-email-submit').addEventListener('click', sendResultEmail);
  emailDialog.addEventListener('close', () => { pendingResult = null; });
  byId('owner-logout').addEventListener('click', async () => {
    try { await api('/api/v1/auth/logout', { method: 'POST', body: '{}' }); }
    finally { window.location.reload(); }
  });

  refreshSession();
})();
