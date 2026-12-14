const releaseList = document.getElementById('release-list');
const announcement = document.getElementById('announcement');
const howToPlayList = document.getElementById('how-to-play-list');
const rulesText = document.getElementById('rules-text');
const installCard = document.getElementById('install-card');
const installInstructions = document.getElementById('install-instructions');
const installButton = document.getElementById('install-app');
const firstRunGuide = document.getElementById('first-run-guide');

function formatReleaseDate(value) {
    const date = new Date(`${value}T00:00:00`);
    return new Intl.DateTimeFormat('nl-NL', {
        day: 'numeric',
        month: 'long',
        year: 'numeric'
    }).format(date);
}

function renderContent(content) {
    const siteTitle = typeof content.site_title === 'string' && content.site_title.trim()
        ? content.site_title.trim()
        : 'TWIJNCRAFT';
    const homepageTitle = document.getElementById('home-title');
    if (homepageTitle) homepageTitle.textContent = siteTitle;
    document.title = siteTitle === 'TWIJNCRAFT' ? 'Twijncraft' : `${siteTitle} · Twijncraft`;

    if (typeof window.setTwijncraftServerTarget === 'function') {
        window.setTwijncraftServerTarget(content.server_host, content.server_port);
    }

    if (typeof window.applyTwijncraftTheme === 'function') {
        window.applyTwijncraftTheme(content.theme);
    }
    if (typeof window.setJoinGate === 'function') {
        window.setJoinGate(content.join_blocked === true);
    }
    if (firstRunGuide) {
        firstRunGuide.hidden = content.show_first_run_guide !== true;
    }
    const joinNotice = document.getElementById('join-notice');
    if (joinNotice && content.join_blocked === true) {
        joinNotice.textContent = 'Nieuwe verbindingen zijn tijdelijk geblokkeerd door beheer.';
    }

    if (content.homepage_info) {
        howToPlayList.replaceChildren();
        content.homepage_info.how_to_play
            .split(/\r?\n/)
            .map(line => line.trim())
            .filter(Boolean)
            .forEach(line => {
                const item = document.createElement('li');
                item.textContent = line;
                howToPlayList.append(item);
            });
        rulesText.textContent = content.homepage_info.rules;
    }

    const notice = content.announcement;
    if (notice && notice.enabled) {
        document.getElementById('announcement-title').textContent = notice.title;
        document.getElementById('announcement-body').textContent = notice.body;
        announcement.hidden = false;
    }

    releaseList.replaceChildren();
    if (!Array.isArray(content.releases) || content.releases.length === 0) {
        releaseList.textContent = 'Er zijn nog geen updates.';
        return;
    }

    content.releases.forEach(release => {
        const article = document.createElement('article');
        article.className = 'release-entry';
        const meta = document.createElement('div');
        meta.className = 'release-meta';
        const version = document.createElement('span');
        version.className = 'release-version';
        version.textContent = release.version;
        const date = document.createElement('time');
        date.dateTime = release.date;
        date.textContent = formatReleaseDate(release.date);
        const title = document.createElement('h3');
        title.textContent = release.title;
        const notes = document.createElement('p');
        notes.textContent = release.notes;
        meta.append(version, date);
        article.append(meta, title, notes);
        releaseList.append(article);
    });
}

fetch('api/content', { cache: 'no-store' })
    .then(response => {
        if (!response.ok) throw new Error(`Content request failed (${response.status})`);
        return response.json();
    })
    .then(renderContent)
    .catch(error => {
        releaseList.textContent = 'Updates zijn tijdelijk niet beschikbaar.';
        console.error('Could not load homepage content:', error);
    });

let installPrompt = null;
const standalone = window.matchMedia('(display-mode: standalone)').matches
    || navigator.standalone === true;
const isAppleMobile = isIPad || /iPhone|iPod/i.test(navigator.userAgent);

if (!standalone) {
    installCard.hidden = false;
    if (!window.isSecureContext) {
        installInstructions.textContent = 'Installeren werkt alleen via een beveiligde HTTPS-verbinding.';
    } else if (isAppleMobile) {
        installInstructions.textContent = "Tik op Deel en kies 'Zet op beginscherm' om Twijncraft als app te installeren.";
    } else if (touchDevice) {
        installInstructions.textContent = 'Je kunt Twijncraft via het installatiemenu van je browser toevoegen aan je startscherm.';
    } else {
        installInstructions.textContent = 'Gebruik het app-installatie-icoon in de adresbalk of het browsermenu. In ondersteunde browsers verschijnt hier ook een knop om het installatievenster te openen.';
    }
}

window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installPrompt = event;
    installCard.hidden = false;
    installInstructions.textContent = 'Je browser kan Twijncraft installeren. Klik op de knop om het installatievenster te openen.';
    installButton.style.display = 'inline-flex';
});

installButton.addEventListener('click', async () => {
    if (!installPrompt) return;
    const prompt = installPrompt;
    installPrompt = null;
    installButton.style.display = 'none';
    await prompt.prompt();
    const choice = await prompt.userChoice;
    if (choice.outcome === 'dismissed') {
        installInstructions.textContent = 'Je kunt Twijncraft later via het installatiemenu van je browser toevoegen.';
    }
});

window.addEventListener('appinstalled', () => {
    installCard.hidden = true;
});

if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('sw.js')
        .catch(error => console.error('Could not register the app worker:', error));
}
