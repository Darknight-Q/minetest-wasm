Luanti-wasm
=============

This is an experimental port of Luanti to the web using emscripten/WebAssembly.

Touchscreen controls are enabled on mobile phones and tablets, including iPads; touchscreen laptops keep desktop controls. Supported mobile browsers request fullscreen when the player taps **Speel**. iPhone and iPad browsers that do not support the Fullscreen API need the installed home-screen app for a full-screen experience.
The WebAssembly build uses Asyncify instead of JSPI for compatibility with Safari.


System Requirements
-------------------
The build has only been tested on Ubuntu 20.04. On Debian/Ubuntu, `./build_all.sh` installs the
required build and server packages with `sudo` before building. Emscripten and the pinned source
dependencies are downloaded automatically.

Building
---------

    cd luanti-wasm
    ./build_all.sh

Installation
------------

If the build completes successfully, the www/ directory will contain the entire application. This 
includes an `.htaccess` file which sets headers that are required (by browsers) to load the app. 
If your webserver does not recognize `.htaccess` files, you may need to set the headers in
another way. See `static/htaccess_release` for details.

Opening `index.html` launches Luanti straight away. The page shows a full-window terminal
(xterm.js) with the log while the module loads and the packs are installed, and switches to the
canvas once the game draws its first frame. If that never happens, because something failed, the
page stays on the terminal so the error can be read. A `--server` run (`?server`) has no game
window and keeps the terminal for the whole run. Launch arguments come from the URL (see
`LuantiArgs.fromQueryString()` in `static/launcher.js`).

The initial language is the browser's, applied as a default: a language already in
`minetest.conf` (one picked in-game, say) is kept. `?lang=<code>` replaces it.

Persistent Storage
------------------

Where `/luanti` lives is chosen by the page, with `LuantiLauncher.setStorage()` called straight
after the launcher is created. `index.html` takes it from the `storage` URL parameter:

    ?storage=volume   OPFS, with everything inside a single file (default, see below)
    ?storage=opfs     the origin private file system (OPFS), one OPFS file per file
    ?storage=memory   nothing is kept after the page closes

If persistent storage was asked for and cannot be used, the launcher stops and says why (through
`onerror`) rather than carrying on in memory.

With either persistent mode, a data pack is only unpacked when its contents change. (The page
does not look inside persistent storage, so the pack is still fetched; it comes from the HTTP cache
when it can.)
Each pack records the URL it was installed from (`/luanti/.packs/<name>.ver`) along with the list
of files it wrote (`/luanti/.packs/<name>.files`). Since pack URLs contain the release id and are
served immutable, a new release invalidates the packs: the files the old version wrote are removed
and the new ones unpacked, leaving worlds and installed content alone.

Values passed to `setConf()` are applied as defaults, so a setting the player later changes in-game
is not overwritten on the next launch.

Just before `main()` is called, the launcher calls `navigator.storage.persist()`. The browser may still evict the saved worlds under
storage pressure. Chrome and Safari decide whether to honor this silently, Firefox asks the user.

### opfs

What is mounted is the OPFS directory `luanti`, not the OPFS root. WasmFS has no way to root a
backend at a subdirectory, so `emsdk_wasmfs_opfs_subdir.patch` makes the OPFS backend do this.
Every file operation is a round trip to the browser, which makes installing a game or starting a
world with thousands of files slow, and very slow on Firefox.

Only one window at a time may use this mode. The page takes a lock (`static/lockworker.js`, an
exclusive sync access handle on `luanti/.lockfile`) before mounting, and asks a second window to
wait or give up.

### volume

The whole tree is kept in a SQLite database stored in the OPFS file `luanti.vol` (plus
`luanti.vol-journal`), through a WasmFS backend in `src/volume_backend.cpp` of the Luanti fork.
Only SQLite page-cache misses and writes reach OPFS, so this is about as fast as memory, on Firefox
as well as Chrome.

- `static/volworker.js` is the only worker that touches the OPFS file (Firefox allows just one
  handle per file). Block reads and writes reach it through shared memory.
- Writes are committed every half second, and whenever the page is hidden or closed. A crash loses
  at most the last half second; SQLite's journal keeps the volume itself consistent.
- Modification times are not stored: they are only correct for changes made since the page
  loaded. Luanti does not use them.
- When free space makes up a quarter of the file (and at least 32 MiB), the file is shrunk in the
  background, 16 MiB at a time.
- The device worker's handles on the volume's files are exclusive, so a second window cannot
  open the volume, and the launcher stops with an error there.

The CA certificate bundle installs to `/etc/ssl/certs`, outside of OPFS, so are unpacked (from
certs.pack) on every run.

Network Play
------------

For this deployment, the default proxy server is `twijncraft.leervisie.nl` (in
`static/launcher.js`). This is necessary for ContentDB and network play, since websites cannot open
normal TCP/UDP sockets. Other regional proxies may perform better depending on your location.

North America (Dallas)    - na.dustlabs.io
South America (Sao Paulo) - sa.dustlabs.io
Europe (Frankfurt)        - eu.dustlabs.io
Asia (Singapore)          - as.dustlabs.io
Australia (Melbourne)     - oc.dustlabs.io

In all cases, port 7777 is wss (secure websocket) and port 7770 is webtransport.
If you wish to run your own proxy, the experimental Rust proxy is available at:

https://github.com/paradust7/lwproxy

This is a security-critical, internet-facing service, so use at your own risk.

Custom Emscripten
-----------------
The Emscripten SDK (emsdk) will be downloaded and installed the first time you build. To provide
your own instead, set $EMSDK before building (e.g. using `emsdk_env.sh`). An external Emscripten
may need to be patched by running this exactly once:

    ./apply_patches.sh /path/to/emsdk

Homepage, Admin, and Installable App
------------------------------------
The public homepage shows an announcement, gameplay instructions, rules, and a dated release log.
The unlinked `/admin` page requires a server-side password and lets the administrator edit this
content. Changes are stored in SQLite, so they persist across deployments. There is no password or
write credential in the browser code. Admins can change the password, choose and preview one of
six homepage themes (Twilight, Forest, Sunset, Ocean, Lavender, and Ember); the admin interface
adopts the selected theme as well. They can also change the homepage title and disable the
website's **Speel** button. Admin
sessions expire after 30
minutes without activity. Disabling **Speel** only blocks new game launches through the website;
it does not reject direct connections to the Luanti server or disconnect players already online.
Admins can also change the Luanti server's IPv4 address; the game and proxy status check use the
saved address, while the port remains `30000`. The admin diagnostics panel checks the website API,
browser isolation, proxy/WebSocket connectivity, game-server reachability, player-count reporter,
and installed release.
Press and hold the Twijncraft title for two seconds to open admin login. Game loading shows a
percentage. After a temporary connection failure, the client retries with increasing delays up to
30 seconds until the player cancels; the password is kept only in the current tab's session storage
between page reloads, not in local storage.
The client waits for the base game files to finish unpacking before starting Luanti and reports an
error if that installation fails.

The site also has an installable PWA shell for phones, tablets, and supported desktop browsers. It
needs HTTPS; the game itself still needs a network connection and cannot be played offline. On
desktop browsers that support installation, use the homepage install button or the browser's
install option. Browsers require a user action before showing their confirmation prompt. On iPad,
use Safari's **Share → Add to Home Screen**.

### Debian deployment with Nginx

The production layout serves the app at `https://twijncraft.leervisie.nl/client/`, the WebSocket
game proxy at `/proxy`, and its health endpoint at `/status` on the same origin. The app uses
relative asset and API URLs, so the `/client` prefix is preserved for the homepage, admin, API, and
PWA. The proxy URL follows the page's current hostname, so the app also works when opened directly
through the server's IP address.

Build the complete web bundle first; `./build_all.sh` installs the required Debian packages with
`sudo` before building. The deployment installer requires `www/index.html` and will stop if the
Luanti WebAssembly build has not created it:

    ./build_all.sh
    sudo bash deploy/debian/install.sh

For later homepage-only changes, `bash build_www.sh` refreshes `www/` from the existing
`build/luanti/bin/` WebAssembly files and current `static/` sources. This script replaces the
generated `www/` directory, so ensure the required build files are present before running it.

The deployment installer reuses the prerequisite installer (and installs any packages still
missing), then creates the `twijncraft` service account, installs the app under `/opt/twijncraft`,
creates `/etc/twijncraft.env` if needed, prompts for an admin password, and starts the systemd
service. Keep the environment file root-readable only. It also adds the Nginx snippet without
changing your existing site config.

Inside the HTTPS `server` block for `twijncraft.leervisie.nl`, add:

    include snippets/twijncraft-client.conf;

The snippet routes `/client` to the website and `/proxy` plus `/status` to the local game proxy on
port 9000. Existing Nginx snippet files are not overwritten automatically; update
`/etc/nginx/snippets/twijncraft-client.conf` manually on an existing server. Ensure DNS for
`twijncraft.leervisie.nl` points to this server and its HTTPS certificate covers that name. Then
validate and reload Nginx:

    sudo nginx -t
    sudo systemctl reload nginx
    sudo systemctl status twijncraft

The proxy reads its status-check target from the app's local `/api/server-target` endpoint and
refreshes it automatically. By default it expects the app at `http://127.0.0.1:8081`; if the app
uses a different local address, set `TW_SERVER_TARGET_URL` in the proxy service environment to that
address plus `/api/server-target` (for example,
`http://127.0.0.1:8081/api/server-target`) and restart the proxy service. The homepage reloads the
saved Luanti server address immediately before each game launch. When the Luanti server and proxy run
on the same machine, configure the game-server address as `127.0.0.1` to avoid dependence on a
changing LAN IP. For a separate game server, use its reachable IPv4 address; private `10.x.x.x`
addresses work only when the proxy host can route to that network.

Open `https://twijncraft.leervisie.nl/client/`. The hidden admin page is
`https://twijncraft.leervisie.nl/client/admin`. The homepage shows “spelers onbekend” until the Luanti
server reports a heartbeat.

#### GitHub release install and updates

Pushing a version tag such as `v1.0.0` runs the GitHub Actions build and publishes a release
containing the generated website bundle and server app. The release includes a SHA-256 checksum.
Create tags only after the intended changes have been committed and pushed:

    git tag v1.0.0
    git push origin v1.0.0

After the first release is published, bootstrap a clean Debian install or update an existing one
from the latest release by downloading and reviewing the installer, then running it as root:

    curl -fsSLo /tmp/twijncraft-update.sh \
      https://raw.githubusercontent.com/Darknight-Q/minetest-wasm/main/deploy/debian/update-from-github.sh
    sed -n '1,240p' /tmp/twijncraft-update.sh
    sudo bash /tmp/twijncraft-update.sh

The installer verifies the release checksum and installs the app. It preserves
`/etc/twijncraft.env`, the admin database in `/var/lib/twijncraft`, and existing Luanti worlds,
server configuration, Nginx configuration, and proxy services. A clean install creates new app
credentials only when `/etc/twijncraft.env` does not already exist. Once installed, update to the
latest release with:

    sudo twijncraft-update

To select a specific published version, pass its tag, for example `sudo twijncraft-update v1.0.0`.
This updater manages only the Twijncraft website/admin app; it does not replace the Luanti engine,
game-server mod, WebSocket proxy, or Nginx site configuration.
The admin panel shows the installed release tag after an update has been applied.

On a clean install, open the admin page after the installer starts the service and sign in with the
admin password chosen during installation. A one-time browser wizard configures the homepage title,
Luanti server address, and theme, then checks HTTPS/cross-origin headers, the website API, the
configured game target, proxy-to-Luanti status, browser WebSocket access, player reporting, and PWA
readiness. It explains failed checks and lets the admin correct settings and rescan, or explicitly
finish despite warnings/errors. A player-count report and PWA service worker can be optional for
basic online play. The wizard does not install or configure operating-system packages, systemd,
HTTPS, Nginx, the Luanti server, or the WebSocket proxy; those still need to be ready as described
above. Existing installations are not shown the wizard after updating.

#### Enable live player count

The player count is an aggregate only; no player names are sent to the website. The installer
generates `TW_PLAYER_COUNT_TOKEN` in `/etc/twijncraft.env`. On the Luanti server, copy
`server-mods/twijncraft_status/` into the active world's `worldmods/twijncraft_status/` directory.
The WebSocket proxy under `luanti-proxy/` is a separate service; it is not a Luanti mod and should
not be copied into `worldmods/`. Only `server-mods/twijncraft_status/` reports the player count.
Add these settings to the server's `minetest.conf` (append the mod name to any existing
`secure.http_mods` list instead of replacing its other entries):

    secure.http_mods = twijncraft_status
    twijncraft_status_url = https://twijncraft.leervisie.nl/client/api/player-count
    twijncraft_status_token = <the matching TW_PLAYER_COUNT_TOKEN>

Use the app's actual URL prefix in `twijncraft_status_url`: keep `/client` when the homepage is
opened at `/client/`, but use `/api/player-count` when the homepage is opened at the domain root.
The URL must point to the same installation that serves the homepage.

The `secure.http_mods` permission is required for `core.request_http_api()`; the mod uses Luanti's
[asynchronous HTTP API](https://api.luanti.org/#http-requests) and requires a server build with
cURL support. It sends a form-encoded `players` value for compatibility with Luanti 5.10, and the
website also accepts JSON reports. Restart the game server after installing the mod and settings.
It reports every 15 seconds; the website marks the count stale after 45 seconds. The reporter
machine must be able to make an outbound HTTPS request to the website. Keep the token only in
server configuration and `/etc/twijncraft.env`; do not commit or share it.

Check the Luanti server log for `[twijncraft_status]`. A startup error means the mod or its
configuration is not active. `HTTP 401` means the configured token does not match; `HTTP 404`
usually means the URL prefix/path is wrong. If `HTTP 400` still reports an invalid player count,
install the updated `init.lua` in the active world's mod directory and restart Luanti. If there is
no HTTP response, check outbound HTTPS, certificate trust, and cURL support. Never paste the
reporting token into a support message.

Check the public status response with:

    curl -fsS https://twijncraft.leervisie.nl/client/api/server-status

It will report `online: false` until the first mod heartbeat arrives. Use the same URL prefix as
the homepage (for a root install, request `/api/server-status`). If it stays false, the game-server
administrator should check the startup log for `[twijncraft_status]`, confirm the mod is in the
active world's `worldmods/` directory, and verify that the URL and token match the website's
server-side settings. Never send or publish the token.

### Debian LAN setup

Build the static game files before starting the service:

    ./build_www.sh

Copy the repository and generated `www/` directory to `/opt/twijncraft` on the Debian server.
Install Python 3, `python3-venv`, Caddy, and Avahi, then create a dedicated service account and
install the Python dependencies. The source copy in `/opt/twijncraft` can remain root-owned; the
service only needs read access to it:

    sudo useradd --system --home-dir /opt/twijncraft --shell /usr/sbin/nologin twijncraft
    cd /opt/twijncraft
    sudo python3 -m venv venv
    sudo venv/bin/pip install -r requirements-server.txt

Generate a signing secret, a player-reporting token, and a password hash on the server. The
password prompt does not echo the password:

    venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))'
    venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))'
    venv/bin/python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass(), method="scrypt"))'

Create `/etc/twijncraft.env` with mode `0600` and set `TW_SECRET_KEY`, `TW_ADMIN_PASSWORD_HASH`,
`TW_PLAYER_COUNT_TOKEN`, `TW_DATABASE_PATH=/var/lib/twijncraft/site.sqlite3`, and
`TW_WEB_ROOT=/opt/twijncraft/www`. Keep the generated hash and token in this server-only file; do
not put them in the repository or send them in chat.

Install `deploy/debian/twijncraft.service` as
`/etc/systemd/system/twijncraft.service`. Install `deploy/debian/Caddyfile` as Caddy's
`/etc/caddy/Caddyfile`. It also sets the cross-origin isolation headers required by the game. The
example uses `twijncraft.local`; set the Debian hostname to `twijncraft` and enable Avahi so phones
and tablets can resolve it on the LAN. Then start the services:

    sudo systemctl daemon-reload
    sudo systemctl enable --now avahi-daemon twijncraft caddy

Caddy creates a private LAN certificate authority. Its public certificate is normally at
`/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt` (the exact data directory can
vary). Install `root.crt` on each device and explicitly trust it before opening
`https://twijncraft.local`. On iPad, install the downloaded profile in Settings, then enable full
trust under **General → About → Certificate Trust Settings**. On Android, install it as a CA
certificate in the device security settings. Transfer only `root.crt`; never copy the CA private
key. This one-time trust step is required for HTTPS, PWA installation, and secure admin cookies.

Open `https://twijncraft.local/admin` to edit the homepage title and notice, gameplay instructions,
rules, theme, and release log. Put each gameplay step on its own line. Supported Android browsers
offer an install prompt as well.
