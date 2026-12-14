const loginPanel = document.getElementById('login-panel');
const adminPanel = document.getElementById('admin-panel');
const statusMessage = document.getElementById('status');
const releaseAdminList = document.getElementById('release-admin-list');
const loginSubmitButton = document.querySelector('#login-form button[type="submit"]');
const firstRunDialog = document.getElementById('first-run-setup');
const firstRunStatus = document.getElementById('first-run-status');
let csrfToken = '';
let content = null;
let idleTimeoutMs = 30 * 60 * 1000;
let lastActivityAt = Date.now();
let inactivityTimer = null;
let heartbeatTimer = null;
let sessionRecoveryPromise = null;
let firstRunCheckedSettings = null;
let updatePollTimer = null;
let updatePollDeadline = 0;
let updatePollWaitingForStart = false;
let lastUpdateStartedAt = '';

function showStatus(message, isError = false) {
    statusMessage.textContent = message;
    statusMessage.classList.toggle('error', isError);
}

function setInstalledVersion(version) {
    const label = document.getElementById('installed-version');
    label.textContent = typeof version === 'string' && version.trim()
        ? version.trim()
        : 'Niet vastgelegd';
}

function renderDiagnostics(results, list = document.getElementById('diagnostic-results')) {
    const fragment = document.createDocumentFragment();
    const stateLabels = {
        success: 'OK',
        warning: 'Aandacht',
        error: 'Mislukt',
        running: 'Bezig'
    };

    results.forEach(result => {
        const item = document.createElement('li');
        item.className = `diagnostic-item ${result.state}`;
        const state = document.createElement('span');
        state.className = 'diagnostic-state';
        state.textContent = stateLabels[result.state] || 'Status';
        const details = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = result.title;
        const description = document.createElement('p');
        description.textContent = result.description;
        details.append(title, description);
        item.append(state, details);
        fragment.append(item);
    });

    list.replaceChildren(fragment);
}

async function fetchDiagnosticJson(url) {
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const timeout = controller ? setTimeout(() => controller.abort(), 5000) : null;
    try {
        const response = await fetch(url, {
            cache: 'no-store',
            credentials: 'same-origin',
            ...(controller ? { signal: controller.signal } : {})
        });
        let result;
        try {
            result = await response.json();
        } catch {
            throw new Error(`De server gaf geen geldige JSON terug (HTTP ${response.status}).`);
        }
        if (!response.ok) {
            throw new Error(result.error || `HTTP ${response.status}`);
        }
        return result;
    } finally {
        if (timeout) clearTimeout(timeout);
    }
}

async function runDiagnosticCheck(title, check) {
    try {
        const result = await check();
        return { title, ...result };
    } catch (error) {
        return {
            title,
            state: 'error',
            description: error instanceof Error ? error.message : String(error)
        };
    }
}

function checkProxyWebSocket() {
    return new Promise((resolve, reject) => {
        const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const socket = new WebSocket(`${protocol}//${location.host}/proxy`);
        let settled = false;
        const timeout = setTimeout(() => finish(new Error('Geen antwoord binnen 5 seconden.')), 5000);
        const finish = error => {
            if (settled) return;
            settled = true;
            clearTimeout(timeout);
            socket.close();
            if (error) reject(error);
            else resolve();
        };

        socket.addEventListener('open', () => finish());
        socket.addEventListener('error', () => finish(new Error('WebSocket-verbinding met /proxy mislukt.')));
        socket.addEventListener('close', event => {
            if (!settled) finish(new Error(`De proxy sloot de verbinding vóór het openen (code ${event.code}).`));
        });
    });
}

async function runDiagnostics() {
    const button = document.getElementById('run-diagnostics');
    const updated = document.getElementById('diagnostic-updated');
    button.disabled = true;
    button.textContent = 'Bezig met controleren…';
    updated.textContent = 'Controles worden uitgevoerd…';
    renderDiagnostics([{
        title: 'Diagnostiek',
        state: 'running',
        description: 'De website en gameverbinding worden gecontroleerd.'
    }]);

    try {
        const results = await collectDiagnosticResults();
        renderDiagnostics(results);
        updated.textContent = `Laatste controle: ${new Intl.DateTimeFormat('nl-NL', {
            hour: '2-digit',
            minute: '2-digit'
        }).format(new Date())}.`;
    } finally {
        button.disabled = false;
        button.textContent = 'Controles opnieuw uitvoeren';
    }
}

function isValidIPv4Address(address) {
    if (typeof address !== 'string') return false;
    const parts = address.split('.');
    return parts.length === 4 && parts.every(part =>
        /^\d{1,3}$/.test(part)
        && Number(part) <= 255
        && (part === '0' || !part.startsWith('0'))
    );
}

async function collectDiagnosticResults() {
    const checks = [
        runDiagnosticCheck('Browseromgeving', async () => {
            if (!window.isSecureContext) {
                return { state: 'error', description: 'HTTPS is vereist voor de game.' };
            }
            if (!window.crossOriginIsolated) {
                return { state: 'error', description: 'Cross-origin isolation ontbreekt; controleer de COOP- en COEP-headers.' };
            }
            return { state: 'success', description: 'HTTPS en cross-origin isolation zijn actief.' };
        }),
        runDiagnosticCheck('Webserver', async () => {
            const health = await fetchDiagnosticJson('healthz');
            if (health.status !== 'ok') throw new Error('De webserver gaf geen gezonde status terug.');
            return { state: 'success', description: 'De Twijncraft-webservice reageert.' };
        }),
        runDiagnosticCheck('Website-API', async () => {
            await fetchDiagnosticJson('api/content');
            return { state: 'success', description: 'De homepage-API reageert.' };
        }),
        runDiagnosticCheck('Game-serveradres', async () => {
            const target = await fetchDiagnosticJson('api/server-target');
            if (!isValidIPv4Address(target.host) || target.port !== 30000) {
                throw new Error('Het opgeslagen IPv4-adres of de gamepoort is ongeldig. Controleer het serveradres in Website & thema.');
            }
            return { state: 'success', description: `Ingesteld doel: ${target.host}:${target.port}.` };
        }),
        runDiagnosticCheck('Proxy en Luanti', async () => {
            const status = await fetchDiagnosticJson(new URL('/status', location.origin));
            if (status.online === true) {
                const latency = Number.isFinite(status.ms) ? ` (${status.ms} ms)` : '';
                return { state: 'success', description: `De proxy bereikt de Luanti-server${latency}.` };
            }
            return { state: 'error', description: 'De proxy reageert, maar de Luanti-server is niet bereikbaar op het ingestelde adres.' };
        }),
        runDiagnosticCheck('WebSocket-proxy', async () => {
            await checkProxyWebSocket();
            return { state: 'success', description: 'De browser kan verbinden met /proxy.' };
        }),
        runDiagnosticCheck('Spelersaantal', async () => {
            const status = await fetchDiagnosticJson('api/server-status');
            if (status.online === true && Number.isInteger(status.players) && status.players >= 0) {
                return { state: 'success', description: `Recent gemeld aantal: ${status.players}.` };
            }
            return {
                state: 'warning',
                description: 'Geen recent spelersaantal. Controleer of twijncraft_status actief is en de URL en token kloppen.'
            };
        }),
        runDiagnosticCheck('PWA-installatie', async () => {
            if (!window.isSecureContext) {
                return { state: 'warning', description: 'Open de site via HTTPS met een geldig certificaat om de browser-app te installeren.' };
            }
            if (!('serviceWorker' in navigator)) {
                return { state: 'warning', description: 'Deze browser ondersteunt geen offline service worker.' };
            }
            const registration = await navigator.serviceWorker.getRegistration();
            if (!registration || !registration.active) {
                return { state: 'warning', description: 'De service worker is nog niet actief. Open de homepage en laad die opnieuw om de browser-app en offline startpagina te activeren.' };
            }
            return { state: 'success', description: 'De service worker is actief.' };
        }),
        runDiagnosticCheck('Geïnstalleerde versie', async () => {
            const version = document.getElementById('installed-version').textContent.trim();
            if (!version || version === 'Niet vastgelegd' || version === 'Not recorded') {
                return { state: 'warning', description: 'De geïnstalleerde releasetag is niet vastgelegd.' };
            }
            return { state: 'success', description: `Geïnstalleerde versie: ${version}.` };
        })
    ];

    return Promise.all(checks);
}

async function requestJson(url, options = {}, retryAfterSessionRefresh = true) {
    const response = await fetch(url, {
        ...options,
        credentials: 'same-origin',
        headers: {
            ...(options.headers || {}),
            'Content-Type': 'application/json'
        },
        cache: 'no-store'
    });
    const result = await response.json();
    if (!response.ok) {
        const error = new Error(result.error || `Request failed (${response.status})`);
        error.status = response.status;
        if (
            response.status === 401
            && url.startsWith('api/admin/')
            && url !== 'api/admin/login'
            && url !== 'api/admin/session'
        ) {
            let state;
            try {
                state = await refreshAdminSession();
            } catch (refreshError) {
                showStatus(`Admin-sessie controleren mislukt: ${refreshError.message}`, true);
                throw error;
            }
            if (state.authenticated) {
                showLoggedIn(true);
                startAdminTimers(state.idleTimeoutSeconds);
                if (retryAfterSessionRefresh) {
                    const headers = { ...(options.headers || {}) };
                    if (Object.prototype.hasOwnProperty.call(headers, 'X-CSRF-Token')) {
                        headers['X-CSRF-Token'] = state.csrfToken;
                    }
                    return requestJson(url, { ...options, headers }, false);
                }
                showStatus('De admin-aanvraag werd geweigerd nadat de sessie was vernieuwd. Log opnieuw in en probeer opnieuw.', true);
            } else {
                await handleSessionExpired(
                    'Je admin-sessie is verlopen. Log opnieuw in.',
                    true,
                    state
                );
            }
        }
        throw error;
    }
    if (url === 'api/admin/session') setInstalledVersion(result.appVersion);
    return result;
}

function refreshAdminSession() {
    if (!sessionRecoveryPromise) {
        sessionRecoveryPromise = requestJson('api/admin/session')
            .then(state => {
                csrfToken = state.csrfToken;
                return state;
            })
            .finally(() => {
                sessionRecoveryPromise = null;
            });
    }
    return sessionRecoveryPromise;
}

async function handleSessionExpired(
    message = 'Je admin-sessie is verlopen. Log opnieuw in.',
    isError = true,
    sessionState = null
) {
    stopAdminTimers();
    csrfToken = '';
    showLoggedIn(false);
    setLoginReady(false);
    showStatus(message, isError);
    try {
        const state = sessionState || await refreshAdminSession();
        csrfToken = state.csrfToken;
    } catch (error) {
        showStatus(`Login-token vernieuwen mislukt: ${error.message}`, true);
    } finally {
        setLoginReady(true);
    }
}

function showLoggedIn(value) {
    loginPanel.hidden = value;
    adminPanel.hidden = !value;
    if (!value) {
        clearTimeout(updatePollTimer);
        updatePollTimer = null;
        updatePollDeadline = 0;
        updatePollWaitingForStart = false;
    }
}

function setLoginReady(ready) {
    loginSubmitButton.disabled = !ready;
}

function showAdminRequestError(error) {
    if (error.status !== 401) showStatus(error.message, true);
}

function stopAdminTimers() {
    clearTimeout(inactivityTimer);
    clearInterval(heartbeatTimer);
    inactivityTimer = heartbeatTimer = null;
}

async function logOutForInactivity() {
    const token = csrfToken;
    stopAdminTimers();
    showLoggedIn(false);
    csrfToken = '';
    setLoginReady(false);
    showStatus('Automatisch uitgelogd na 30 minuten inactiviteit.');
    try {
        await requestJson('api/admin/logout', {
            method: 'POST',
            headers: { 'X-CSRF-Token': token },
            body: '{}'
        });
    } catch (error) {
        if (error.status !== 401) {
            showStatus(`Automatisch uitloggen mislukt: ${error.message}`, true);
        }
    }
    try {
        const state = await requestJson('api/admin/session');
        csrfToken = state.csrfToken;
    } catch (error) {
        showStatus(`Login-token vernieuwen mislukt: ${error.message}`, true);
    } finally {
        setLoginReady(true);
    }
}

function recordAdminActivity() {
    if (adminPanel.hidden) return;
    lastActivityAt = Date.now();
    clearTimeout(inactivityTimer);
    inactivityTimer = setTimeout(logOutForInactivity, idleTimeoutMs);
}

function startAdminTimers(timeoutSeconds = 1800) {
    stopAdminTimers();
    idleTimeoutMs = Math.max(60, Number(timeoutSeconds) || 1800) * 1000;
    lastActivityAt = Date.now();
    inactivityTimer = setTimeout(logOutForInactivity, idleTimeoutMs);
    heartbeatTimer = setInterval(async () => {
        if (adminPanel.hidden || Date.now() - lastActivityAt > 120000) return;
        try {
            await requestJson('api/admin/heartbeat', {
                method: 'POST',
                headers: { 'X-CSRF-Token': csrfToken },
                body: '{}'
            });
        } catch (error) {
            if (error.status === 401) showAdminRequestError(error);
            else showStatus(`Sessie vernieuwen mislukt: ${error.message}`, true);
        }
    }, 60000);
}

['pointerdown', 'keydown', 'touchstart', 'scroll'].forEach(eventName => {
    document.addEventListener(eventName, recordAdminActivity, { passive: true });
});

function collectAnnouncement() {
    return {
        enabled: document.getElementById('announcement-enabled').checked,
        title: document.getElementById('announcement-title').value,
        body: document.getElementById('announcement-body').value
    };
}

function collectHomepageInfo() {
    return {
        how_to_play: document.getElementById('homepage-how-to-play').value,
        rules: document.getElementById('homepage-rules').value
    };
}

function renderReleases() {
    releaseAdminList.replaceChildren();
    if (content.releases.length === 0) {
        const empty = document.createElement('p');
        empty.textContent = 'Er staan nog geen updates in het versielog.';
        releaseAdminList.append(empty);
        return;
    }

    content.releases.forEach((release, index) => {
        const item = document.createElement('article');
        item.className = 'release';
        const heading = document.createElement('h3');
        heading.textContent = `${release.version} · ${release.title}`;
        const date = document.createElement('small');
        date.textContent = release.date;
        const notes = document.createElement('p');
        notes.textContent = release.notes;
        const remove = document.createElement('button');
        remove.className = 'danger';
        remove.type = 'button';
        remove.textContent = 'Verwijderen';
        remove.addEventListener('click', () => {
            content.releases.splice(index, 1);
            renderReleases();
            showStatus('Verwijdering klaar. Klik op “Alle wijzigingen opslaan” om te publiceren.');
        });
        item.append(heading, date, notes, remove);
        releaseAdminList.append(item);
    });
}

function fillEditor(value) {
    content = value;
    document.getElementById('announcement-enabled').checked = value.announcement.enabled;
    document.getElementById('announcement-title').value = value.announcement.title;
    document.getElementById('announcement-body').value = value.announcement.body;
    document.getElementById('homepage-how-to-play').value = value.homepage_info.how_to_play;
    document.getElementById('homepage-rules').value = value.homepage_info.rules;
    document.getElementById('join-blocked').checked = value.join_blocked === true;
    document.getElementById('theme-select').value = value.theme || 'twilight';
    document.getElementById('homepage-title').value = value.site_title || 'TWIJNCRAFT';
    document.getElementById('server-host').value = value.server_host || '127.0.0.1';
    updateThemePreview();
    renderReleases();
}

async function showFirstRunWizard() {
    const setup = await requestJson('api/admin/setup');
    if (setup.completed) {
        if (firstRunDialog.open) firstRunDialog.close();
        return;
    }

    document.getElementById('first-run-title-input').value = content.site_title || 'TWIJNCRAFT';
    document.getElementById('first-run-host-input').value = content.server_host || '127.0.0.1';
    document.getElementById('first-run-theme').value = content.theme || 'twilight';
    firstRunStatus.textContent = '';
    firstRunStatus.classList.remove('success');
    firstRunCheckedSettings = null;
    document.getElementById('first-run-results').hidden = true;
    document.getElementById('setup-continue').hidden = true;
    document.getElementById('setup-check').textContent = 'Instellingen opslaan en controleren';
    if (!firstRunDialog.open) firstRunDialog.showModal();
    document.getElementById('first-run-title-input').focus();
}

async function loadAuthenticatedAdmin(state) {
    csrfToken = state.csrfToken;
    fillEditor(await requestJson('api/admin/content'));
    showLoggedIn(true);
    startAdminTimers(state.idleTimeoutSeconds);
    refreshUpdateStatus();
    await showFirstRunWizard();
}

async function loadEditor() {
    const state = await requestJson('api/admin/session');
    csrfToken = state.csrfToken;
    if (!state.authenticated) {
        stopAdminTimers();
        const publicContent = await requestJson('api/content');
        document.getElementById('theme-select').value = publicContent.theme || 'twilight';
        document.getElementById('homepage-title').value = publicContent.site_title || 'TWIJNCRAFT';
        document.getElementById('server-host').value = publicContent.server_host || '127.0.0.1';
        updateThemePreview();
        showLoggedIn(false);
        setLoginReady(true);
        return;
    }
    await loadAuthenticatedAdmin(state);
}

document.getElementById('login-form').addEventListener('submit', async event => {
    event.preventDefault();
    setLoginReady(false);
    showStatus('Inloggen…');
    try {
        const password = document.getElementById('admin-password').value;
        if (!csrfToken) {
            const state = await requestJson('api/admin/session');
            csrfToken = state.csrfToken;
            if (state.authenticated) {
                await loadAuthenticatedAdmin(state);
                showStatus('Je bent ingelogd.');
                return;
            }
        }
        let result;
        try {
            result = await requestJson('api/admin/login', {
                method: 'POST',
                headers: { 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ password })
            });
        } catch (error) {
            if (error.status !== 403) throw error;
            const state = await requestJson('api/admin/session');
            csrfToken = state.csrfToken;
            if (state.authenticated) {
                await loadAuthenticatedAdmin(state);
                showStatus('Je bent ingelogd.');
                return;
            }
            result = await requestJson('api/admin/login', {
                method: 'POST',
                headers: { 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ password })
            });
        }
        document.getElementById('admin-password').value = '';
        await loadAuthenticatedAdmin(result);
        showStatus('Je bent ingelogd.');
    } catch (error) {
        showStatus(error.message, true);
    } finally {
        setLoginReady(true);
    }
});

document.getElementById('announcement-form').addEventListener('submit', async event => {
    event.preventDefault();
    await saveContent();
});

document.getElementById('homepage-info-form').addEventListener('submit', async event => {
    event.preventDefault();
    await saveContent();
});

document.getElementById('release-form').addEventListener('submit', event => {
    event.preventDefault();
    content.releases.unshift({
        version: document.getElementById('release-version').value.trim(),
        date: document.getElementById('release-date').value,
        title: document.getElementById('release-title').value.trim(),
        notes: document.getElementById('release-notes').value.trim()
    });
    renderReleases();
    event.currentTarget.reset();
    showStatus('Update toegevoegd. Klik op “Alle wijzigingen opslaan” om te publiceren.');
});

async function saveContent() {
    content.announcement = collectAnnouncement();
    content.homepage_info = collectHomepageInfo();
    showStatus('Wijzigingen opslaan…');
    try {
        content = await requestJson('api/admin/content', {
            method: 'PUT',
            headers: { 'X-CSRF-Token': csrfToken },
            body: JSON.stringify(content)
        });
        fillEditor(content);
        showStatus('Opgeslagen. De homepage is bijgewerkt.');
    } catch (error) {
        showAdminRequestError(error);
    }
}

document.getElementById('save-all').addEventListener('click', saveContent);
document.getElementById('run-diagnostics').addEventListener('click', runDiagnostics);

function scheduleUpdateStatusPoll() {
    clearTimeout(updatePollTimer);
    updatePollTimer = setTimeout(refreshUpdateStatus, 2000);
}

async function refreshUpdateStatus() {
    const statuses = document.querySelectorAll('[data-update-status]');
    const logs = document.querySelectorAll('[data-update-log]');
    const automaticToggles = document.querySelectorAll('[data-update-automatic]');
    clearTimeout(updatePollTimer);
    updatePollTimer = null;
    try {
        const result = await requestJson('api/admin/update');
        automaticToggles.forEach(toggle => { toggle.checked = result.automatic === true; });
        const updateStarted = result.startedAt && result.startedAt !== lastUpdateStartedAt;
        lastUpdateStartedAt = result.startedAt || '';
        let message;
        if (result.running) {
            message = 'Een Twijncraft-update wordt uitgevoerd…';
        } else if (result.state === 'success') {
            message = `De laatste update is geslaagd${result.startedAt ? ` (${result.startedAt})` : ''}.`;
        } else if (result.state === 'failed') {
            message = 'De laatste update is mislukt. Bekijk de logregels hieronder.';
        } else {
            message = 'Er is nog geen update uitgevoerd.';
        }
        if (result.automatic) {
            message += result.nextRun
                ? ` Automatische updates staan aan; volgende controle: ${result.nextRun}.`
                : ' Wekelijkse automatische updates staan aan.';
        } else {
            message += ' Automatische updates staan uit.';
        }
        statuses.forEach(element => { element.textContent = message; });
        logs.forEach(element => {
            element.textContent = result.logs || 'Er zijn nog geen update-logregels.';
        });
        if (result.running) {
            updatePollWaitingForStart = false;
            scheduleUpdateStatusPoll();
        } else if (
            updatePollWaitingForStart
            && !updateStarted
            && Date.now() < updatePollDeadline
        ) {
            scheduleUpdateStatusPoll();
        } else {
            updatePollDeadline = 0;
            updatePollWaitingForStart = false;
        }
    } catch (error) {
        statuses.forEach(element => {
            element.textContent = `Update-status niet beschikbaar: ${error.message}`;
        });
        logs.forEach(element => {
            element.textContent = 'Controleer of de serverupdatefunctie door de installer is geïnstalleerd.';
        });
    }
}

document.querySelectorAll('[data-update-refresh]').forEach(button => {
    button.addEventListener('click', refreshUpdateStatus);
});

document.querySelectorAll('[data-update-run]').forEach(button => {
    button.addEventListener('click', async () => {
        if (!window.confirm('De website en proxy worden bijgewerkt en kort opnieuw gestart. Doorgaan?')) {
            return;
        }
        const updateButtons = document.querySelectorAll('[data-update-run]');
        updateButtons.forEach(updateButton => { updateButton.disabled = true; });
        showStatus('Twijncraft-update starten…');
        try {
            await requestJson('api/admin/update/run', {
                method: 'POST',
                headers: { 'X-CSRF-Token': csrfToken },
                body: '{}'
            });
            updatePollDeadline = Date.now() + 60_000;
            updatePollWaitingForStart = true;
            showStatus('Update gestart. De voortgang verschijnt hieronder.');
            await refreshUpdateStatus();
        } catch (error) {
            showAdminRequestError(error);
            await refreshUpdateStatus();
        } finally {
            updateButtons.forEach(updateButton => { updateButton.disabled = false; });
        }
    });
});

document.querySelectorAll('[data-update-automatic]').forEach(toggle => {
    toggle.addEventListener('change', async event => {
        const changedToggle = event.currentTarget;
        const enabled = changedToggle.checked;
        const toggles = document.querySelectorAll('[data-update-automatic]');
        toggles.forEach(updateToggle => { updateToggle.disabled = true; });
        try {
            await requestJson('api/admin/update/automatic', {
                method: 'PUT',
                headers: { 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ enabled })
            });
            showStatus(enabled
                ? 'Wekelijkse automatische Twijncraft-updates ingeschakeld.'
                : 'Automatische Twijncraft-updates uitgeschakeld.');
            await refreshUpdateStatus();
        } catch (error) {
            changedToggle.checked = !enabled;
            showAdminRequestError(error);
            await refreshUpdateStatus();
        } finally {
            toggles.forEach(updateToggle => { updateToggle.disabled = false; });
        }
    });
});

function updateThemePreview() {
    const theme = document.getElementById('theme-select').value || 'twilight';
    document.getElementById('theme-preview').dataset.theme = theme;
    document.body.dataset.theme = theme;
    document.getElementById('theme-preview-title').textContent =
        document.getElementById('homepage-title').value.trim() || 'TWIJNCRAFT';
}

document.getElementById('theme-select').addEventListener('change', updateThemePreview);
document.getElementById('homepage-title').addEventListener('input', updateThemePreview);
document.getElementById('site-settings-form').addEventListener('submit', async event => {
    event.preventDefault();
    const settings = {
        join_blocked: document.getElementById('join-blocked').checked,
        theme: document.getElementById('theme-select').value,
        site_title: document.getElementById('homepage-title').value,
        server_host: document.getElementById('server-host').value
    };
    showStatus('Website-instellingen opslaan…');
    try {
        const saved = await requestJson('api/admin/site-settings', {
            method: 'PUT',
            headers: { 'X-CSRF-Token': csrfToken },
            body: JSON.stringify(settings)
        });
        content.join_blocked = saved.join_blocked;
        content.theme = saved.theme;
        content.site_title = saved.site_title;
        content.server_host = saved.server_host;
        showStatus('Website-instellingen opgeslagen en gepubliceerd.');
    } catch (error) {
        showAdminRequestError(error);
    }
});

document.getElementById('setup-later').addEventListener('click', () => {
    firstRunDialog.close();
    showStatus('De eerste installatie is nog niet afgerond. De wizard verschijnt opnieuw bij je volgende admin-login.');
});

firstRunDialog.addEventListener('cancel', event => {
    event.preventDefault();
    firstRunDialog.close();
    showStatus('De eerste installatie is nog niet afgerond. De wizard verschijnt opnieuw bij je volgende admin-login.');
});

function currentFirstRunSettings() {
    return JSON.stringify({
        site_title: document.getElementById('first-run-title-input').value,
        server_host: document.getElementById('first-run-host-input').value,
        theme: document.getElementById('first-run-theme').value
    });
}

function invalidateFirstRunChecks() {
    if (firstRunCheckedSettings === null) return;
    firstRunCheckedSettings = null;
    document.getElementById('first-run-results').hidden = true;
    document.getElementById('setup-continue').hidden = true;
    document.getElementById('setup-check').textContent = 'Instellingen opslaan en controleren';
    firstRunStatus.classList.remove('success');
    firstRunStatus.textContent = 'Instellingen gewijzigd. Sla op en voer de controles opnieuw uit voordat je afrondt.';
}

['first-run-title-input', 'first-run-host-input', 'first-run-theme'].forEach(id => {
    const field = document.getElementById(id);
    field.addEventListener('input', invalidateFirstRunChecks);
    field.addEventListener('change', invalidateFirstRunChecks);
});

document.getElementById('first-run-form').addEventListener('submit', async event => {
    event.preventDefault();
    const checkButton = document.getElementById('setup-check');
    const continueButton = document.getElementById('setup-continue');
    const resultsList = document.getElementById('first-run-results');
    const fields = event.currentTarget.querySelectorAll('input, select');
    firstRunCheckedSettings = null;
    continueButton.hidden = true;
    const serverHost = document.getElementById('first-run-host-input').value.trim();
    if (!isValidIPv4Address(serverHost)) {
        resultsList.hidden = true;
        firstRunStatus.classList.remove('success');
        firstRunStatus.textContent = 'Vul een geldig IPv4-adres in, bijvoorbeeld 127.0.0.1. Gebruik het adres dat de gameproxy kan bereiken.';
        return;
    }
    resultsList.hidden = false;
    renderDiagnostics([{
        title: 'Installatiecontrole',
        state: 'running',
        description: 'Instellingen opslaan en verbindingen controleren…'
    }], resultsList);
    firstRunStatus.classList.remove('success');
    firstRunStatus.textContent = 'Instellingen opslaan en controles uitvoeren…';
    checkButton.disabled = true;
    fields.forEach(field => { field.disabled = true; });
    try {
        const settings = await requestJson('api/admin/site-settings', {
            method: 'PUT',
            headers: { 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({
                join_blocked: content.join_blocked === true,
                theme: document.getElementById('first-run-theme').value,
                site_title: document.getElementById('first-run-title-input').value,
                server_host: serverHost
            })
        });
        content = { ...content, ...settings };
        fillEditor(content);
        const results = await collectDiagnosticResults();
        renderDiagnostics(results, resultsList);
        const errors = results.filter(result => result.state === 'error').length;
        const warnings = results.filter(result => result.state === 'warning').length;
        firstRunCheckedSettings = currentFirstRunSettings();
        if (errors || warnings) {
            firstRunStatus.textContent = `Controle klaar: ${errors} fout(en), ${warnings} aandachtspunt(en). Lees de uitleg hieronder. Je kunt instellingen aanpassen en opnieuw controleren, of doorgaan ondanks de meldingen.`;
            firstRunStatus.classList.remove('success');
            continueButton.textContent = 'Doorgaan ondanks meldingen';
        } else {
            firstRunStatus.textContent = 'Alle uitgevoerde controles zijn geslaagd. Je kunt de setup afronden.';
            firstRunStatus.classList.add('success');
            continueButton.textContent = 'Setup afronden';
        }
        resultsList.hidden = false;
        continueButton.hidden = false;
        checkButton.textContent = 'Instellingen opslaan en opnieuw controleren';
    } catch (error) {
        firstRunStatus.textContent = error.message;
        firstRunStatus.classList.remove('success');
    } finally {
        checkButton.disabled = false;
        fields.forEach(field => { field.disabled = false; });
    }
});

document.getElementById('setup-continue').addEventListener('click', async event => {
    const button = event.currentTarget;
    if (firstRunCheckedSettings === null || firstRunCheckedSettings !== currentFirstRunSettings()) {
        invalidateFirstRunChecks();
        return;
    }
    button.disabled = true;
    firstRunStatus.textContent = 'Setup afronden…';
    try {
        await requestJson('api/admin/setup', {
            method: 'PUT',
            headers: { 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({ completed: true })
        });
        firstRunDialog.close();
        showStatus('Eerste setup afgerond. De instellingen en controles zijn opgeslagen.');
    } catch (error) {
        firstRunStatus.textContent = error.message;
    } finally {
        button.disabled = false;
    }
});

document.getElementById('password-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const currentPassword = document.getElementById('current-password').value;
    const newPassword = document.getElementById('new-password').value;
    const confirmPassword = document.getElementById('confirm-password').value;
    showStatus('Wachtwoord wijzigen…');
    try {
        const result = await requestJson('api/admin/password', {
            method: 'PUT',
            headers: { 'X-CSRF-Token': csrfToken },
            body: JSON.stringify({
                current_password: currentPassword,
                new_password: newPassword,
                confirm_password: confirmPassword
            })
        });
        csrfToken = result.csrfToken;
        form.reset();
        showStatus('Wachtwoord gewijzigd. Andere admin-sessies zijn afgemeld.');
    } catch (error) {
        showAdminRequestError(error);
    }
});

document.getElementById('logout').addEventListener('click', async () => {
    try {
        await requestJson('api/admin/logout', {
            method: 'POST',
            headers: { 'X-CSRF-Token': csrfToken },
            body: '{}'
        });
        stopAdminTimers();
        showLoggedIn(false);
        csrfToken = '';
        setLoginReady(false);
        const state = await requestJson('api/admin/session');
        csrfToken = state.csrfToken;
        setLoginReady(true);
        showStatus('Je bent uitgelogd.');
    } catch (error) {
        showAdminRequestError(error);
        setLoginReady(true);
    }
});

loadEditor().catch(error => {
    setLoginReady(true);
    if (error.status !== 401) {
        showStatus(`Beheersessie laden mislukt: ${error.message}. Probeer opnieuw in te loggen.`, true);
    }
});
