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

The Debian installer serves the app over HTTPS at `https://10.200.109.85/client/`, the WebSocket
game proxy at `/proxy`, and its health endpoint at `/status` on the same origin. Set `TW_PUBLIC_IP`
when installing on another IPv4 address. The app uses relative asset and API URLs, so the `/client`
prefix is preserved for the homepage, admin, API, and PWA.

Build the complete web bundle first for a faster install:

    ./build_all.sh
    sudo ./install.sh

The installer refreshes `www/` from available compiled WebAssembly and current `static/` sources.
If those compiled inputs are missing and the generated bundle is incomplete, it runs the full build
automatically. `build_www.sh` replaces the generated `www/` directory.

The deployment installer reuses the prerequisite installer, removes prior Twijncraft app files,
units, and named Nginx/Caddy site files, then provisions the app, the `luanti-proxy` service, and an
Nginx HTTPS site. It preserves `/etc/twijncraft.env`, the admin database in `/var/lib/twijncraft`,
and the local TLS CA across reinstalls. The environment file is root-only; an interactive first
install prompts for the admin password. A non-interactive first install generates a password saved
in `/home/twijncraft/twijncraft-admin-password` with mode `0600`; later installs retain the existing
password.

Run the installer from the repository root. If an uploaded ZIP stripped execute permissions, use
Bash for the first run; the installer normalizes line endings and restores execute permissions on
the project's shell scripts:

    sudo bash install.sh

The default LAN address is `10.200.109.85`; set `TW_PUBLIC_IP` before invoking the installer to use
a different IPv4 address. It creates a certificate for that IP and an Nginx `server` block that
redirects HTTP to HTTPS, routes `/client/` to port 8081, and routes `/proxy` and `/status` to the
proxy on port 9000. The installer validates Nginx, starts both application services, and checks both
local ports before reporting success.

The certificate is signed by a private local CA. Install and trust
`https://10.200.109.85/twijncraft-ca.crt` on each browser device; the installer also adds it to the
Debian server's system trust store. Transfer only this public certificate, never `ca.key`. Until
the CA is trusted on a client device, browsers show a certificate warning and may block service
workers/PWA features. After trust is installed, open `https://10.200.109.85/client/`; the admin page
is `https://10.200.109.85/client/admin`. Admin authentication is password-only. On an interactive
first install, choose the password at the prompt. For a non-interactive first install, retrieve the
generated password from `/home/twijncraft/twijncraft-admin-password`; keep that file private.
Subsequent installs retain the existing password; the password itself is not recoverable from the
hash in `/etc/twijncraft.env`.

The proxy reads its target from the app's local `/api/server-target` endpoint and only forwards UDP
traffic to that configured game-server IP and port. Set the game-server address in the admin panel;
when the game server is on this same machine, use `127.0.0.1`. The homepage shows “spelers onbekend”
until the Luanti server reports a heartbeat.

#### GitHub release install and updates

Pushing a version tag such as `v1.0.0` runs the GitHub Actions build and publishes a release
containing the generated website bundle and server app. The release includes a SHA-256 checksum.
Create tags only after the intended changes have been committed and pushed:

    git tag v1.0.0
    git push origin v1.0.0

After the first release is published, bootstrap a clean Debian install or update an existing one
from the latest release by downloading and reviewing the updater, then running it as root:

    curl -fsSLo /tmp/twijncraft-update.sh \
      https://raw.githubusercontent.com/Darknight-Q/minetest-wasm/main/deploy/debian/update-from-github.sh
    sed -n '1,240p' /tmp/twijncraft-update.sh
    sudo bash /tmp/twijncraft-update.sh

The updater verifies the release checksum and runs the same installer. It preserves
`/etc/twijncraft.env`, the admin database in `/var/lib/twijncraft`, the local TLS CA, and existing
Luanti worlds and server configuration. It replaces the Twijncraft app, proxy service, and named
Twijncraft Nginx site while leaving other named Nginx sites intact. A clean install creates app
credentials only when `/etc/twijncraft.env` does not already exist. Once installed, update to the
latest release with:

    sudo twijncraft-update

To select a specific published version, pass its tag, for example `sudo twijncraft-update v1.0.0`.
The updater does not replace the Luanti engine, game-server mod, or server configuration.
The admin panel shows the installed release tag after an update has been applied.
The admin panel also offers a manual latest-release update with live journal progress and an
off-by-default weekly auto-update timer. These controls can only run the fixed checksum-verifying
Twijncraft updater; they cannot execute arbitrary commands. Updating restarts the website and proxy,
not Debian or the Luanti game server. The updater service runs as root, while the webapp can request
only the limited actions in its dedicated `sudoers` rule.

On a clean install, open the admin page after the installer starts the service and sign in with the
admin password chosen during installation. A one-time browser wizard configures the homepage title,
Luanti server address, and theme, then checks HTTPS/cross-origin headers, the website API, the
configured game target, proxy-to-Luanti status, browser WebSocket access, player reporting, and PWA
readiness. It explains failed checks and lets the admin correct settings and rescan, or explicitly
finish despite warnings/errors. A player-count report and PWA service worker can be optional for
basic online play. The wizard does not install or configure operating-system packages, systemd,
HTTPS, Nginx, the Luanti server, or the WebSocket proxy; those still need to be ready as described
above. Existing installations are not shown the wizard after updating.
The wizard also explains how the website, proxy, and game server fit together, provides optional
manual and weekly app/proxy updates, and points the administrator to the public homepage for a
player-side test. The homepage shows its first-time player guide only until the initial setup is
completed; after that, it stays out of the way.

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

### Optional Caddy alternative

The automated Debian installer uses Nginx. `deploy/debian/Caddyfile` is an alternative reverse
proxy configuration for a manual setup at `10.200.109.85`; do not run Caddy and Nginx as competing
listeners on ports 80/443. Caddy's `tls internal` certificate authority must also be explicitly
trusted on every client device before the LAN site is treated as a secure context.
