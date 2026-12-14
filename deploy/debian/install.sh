#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
APP_DIR=/opt/twijncraft
ENV_FILE=/etc/twijncraft.env
NGINX_SITE=/etc/nginx/sites-available/twijncraft
NGINX_ENABLED=/etc/nginx/sites-enabled/twijncraft
NGINX_SNIPPET=/etc/nginx/snippets/twijncraft-client.conf
TLS_DIR=/etc/ssl/twijncraft
PUBLIC_IP="${TW_PUBLIC_IP:-10.200.109.85}"

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer as root (for example: sudo ./install.sh)." >&2
    exit 1
fi

if ! python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$PUBLIC_IP"; then
    echo "TW_PUBLIC_IP must be a valid IPv4 address (got '$PUBLIC_IP')." >&2
    exit 1
fi

CURRENT_INSTALLER="$(readlink -f -- "$0")"
while IFS= read -r -d '' script; do
    if [ "$(readlink -f -- "$script")" != "$CURRENT_INSTALLER" ]; then
        sed -i 's/\r$//' "$script"
    fi
    chmod +x "$script"
done < <(find "$REPO_ROOT" \
    -type d \( -name .git -o -name build -o -name sources -o -name www -o -name node_modules \) -prune -o \
    -type f -name '*.sh' -print0)

if [ -f "$REPO_ROOT/emsdk/emsdk" ]; then
    sed -i 's/\r$//' "$REPO_ROOT/emsdk/emsdk"
fi
python3 - "$REPO_ROOT/emsdk" <<'PY'
import pathlib
import sys

emsdk_root = pathlib.Path(sys.argv[1])
if emsdk_root.is_dir():
    for path in emsdk_root.rglob("*"):
        if not path.is_file():
            continue
        with path.open("rb") as file:
            header = file.read(4)
        if header.startswith(b"#!") or header == b"\x7fELF":
            path.chmod(path.stat().st_mode | 0o111)
PY

web_bundle_is_complete() {
    python3 - "$1" <<'PY'
import pathlib
import re
import sys

web_root = pathlib.Path(sys.argv[1])
index_path = web_root / "index.html"
if not index_path.is_file():
    print(f"Generated web bundle is missing {index_path}.", file=sys.stderr)
    raise SystemExit(1)

index = index_path.read_text(encoding="utf-8")
if "function getProxyUrl()" not in index or "location.host" not in index:
    print("Generated index.html has a stale proxy URL instead of using the current origin.", file=sys.stderr)
    raise SystemExit(1)
release_ids = re.findall(r'([0-9a-f]{12})/launcher\.js', index)
if not release_ids:
    print("Generated index.html does not reference a release launcher.", file=sys.stderr)
    raise SystemExit(1)

release_root = web_root / release_ids[0]
required_files = [
    web_root / "admin.html",
    web_root / "admin.js",
    web_root / "manifest.webmanifest",
    web_root / "sw.js",
    release_root / "app.js",
    release_root / "launcher.js",
    release_root / "lockworker.js",
    release_root / "luanti.js",
    release_root / "luanti.wasm",
    release_root / "worker.js",
    release_root / "packs" / "base.pack",
    release_root / "packs" / "certs.pack",
]
missing = [str(path.relative_to(web_root)) for path in required_files if not path.is_file() or path.stat().st_size == 0]
xterm_dir = release_root / "xterm"
if not xterm_dir.is_dir() or not any(path.is_file() for path in xterm_dir.rglob("*")):
    missing.append(str(xterm_dir.relative_to(web_root)) + "/")
if missing:
    print("Generated web bundle is incomplete; missing: " + ", ".join(missing), file=sys.stderr)
    raise SystemExit(1)
PY
}

has_compiled_client_inputs() {
    [ -s "$REPO_ROOT/build/luanti/bin/luanti.js" ] \
        && [ -s "$REPO_ROOT/build/luanti/bin/luanti.wasm" ] \
        && [ -s "$REPO_ROOT/build/fsroot.tar.zst" ] \
        && [ -s "$REPO_ROOT/build/certs.tar.zst" ]
}

echo "Installing Debian server/build prerequisites."
bash "$REPO_ROOT/install_debian_prerequisites.sh"

if ! getent group twijncraft >/dev/null; then
    groupadd --system twijncraft
fi

if ! id -u twijncraft >/dev/null 2>&1; then
    useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin \
        --gid twijncraft twijncraft
else
    echo "Keeping the existing twijncraft account unchanged to avoid disrupting active SSH sessions."
fi

restore_executable_modes() {
    python3 - "$1" <<'PY'
import os
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
if not root.is_dir():
    raise SystemExit(0)
for current, directories, files in os.walk(root):
    directories[:] = [name for name in directories if name != ".git"]
    for name in files:
        path = pathlib.Path(current, name)
        if path.is_symlink():
            continue
        try:
            with path.open("rb") as file:
                header = file.read(4)
        except OSError:
            continue
        if header.startswith(b"#!"):
            contents = path.read_bytes()
            normalized = contents.replace(b"\r\n", b"\n")
            if normalized != contents:
                path.write_bytes(normalized)
            path.chmod(path.stat().st_mode | 0o111)
        elif header == b"\x7fELF":
            path.chmod(path.stat().st_mode | 0o111)
PY
}

for generated_path in "$REPO_ROOT/build" "$REPO_ROOT/sources" \
    "$REPO_ROOT/emsdk" "$REPO_ROOT/www"; do
    if [ -d "$generated_path" ]; then
        chown -R twijncraft:twijncraft "$generated_path"
    fi
done
restore_executable_modes "$REPO_ROOT/emsdk"
if [ -f "$REPO_ROOT/sources/webshims/src/emsocket/wrap.py" ]; then
    sed -i 's/\r$//' "$REPO_ROOT/sources/webshims/src/emsocket/wrap.py"
    chmod +x "$REPO_ROOT/sources/webshims/src/emsocket/wrap.py"
fi

run_client_build() {
    runuser -u twijncraft -- env TW_SKIP_PREREQUISITES=1 "$@"
}

if has_compiled_client_inputs && [ -f "$REPO_ROOT/build_www.sh" ]; then
    echo "Refreshing www/ from the compiled client and current static assets."
    run_client_build "$REPO_ROOT/build_www.sh"
elif ! web_bundle_is_complete "$REPO_ROOT/www"; then
    if [ -f "$REPO_ROOT/build_all.sh" ]; then
        echo "Compiled client inputs are missing; building the complete client bundle."
        run_client_build "$REPO_ROOT/build_all.sh"
    else
        echo "This release has no complete www/ bundle or build inputs; refusing to install incomplete client assets." >&2
        exit 1
    fi
fi

if ! web_bundle_is_complete "$REPO_ROOT/www"; then
    echo "The client build finished without producing all required web assets." >&2
    exit 1
fi

if [ -f /etc/caddy/Caddyfile ]; then
    if python3 - /etc/caddy/Caddyfile <<'PY'
import pathlib
import sys

content = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
depth = 0
site_addresses = []
has_imports = False
for raw_line in content.splitlines():
    line = raw_line.split("#", 1)[0].strip()
    if not line:
        continue
    has_imports = has_imports or line.startswith("import ")
    if depth == 0 and line.endswith("{") and line != "{":
        site_addresses.append(line[:-1].strip())
    depth += line.count("{") - line.count("}")

if has_imports or len(site_addresses) != 1:
    raise SystemExit(1)
site = site_addresses[0]
if "twijncraft" not in site.lower() and not (
    "10.200.109.85" in site
    and "127.0.0.1:8081" in content
    and "127.0.0.1:9000" in content
):
    raise SystemExit(1)
PY
    then
        if systemctl is-active --quiet caddy; then
            systemctl stop caddy
        fi
        if systemctl is-enabled --quiet caddy; then
            systemctl disable caddy
        fi
        rm -f -- /etc/caddy/Caddyfile
    elif systemctl is-active --quiet caddy; then
        echo "Caddy is active with a configuration that may serve unrelated sites; stop it or migrate those sites before installing Nginx." >&2
        exit 1
    fi
fi

echo "Stopping old Twijncraft services and removing their deployment files."
units=(twijncraft.service luanti-proxy.service)
for unit_path in /etc/systemd/system/twijncraft*.service; do
    [ -e "$unit_path" ] || continue
    units+=("${unit_path##*/}")
done
for unit in "${units[@]}"; do
    if systemctl is-active --quiet "$unit"; then
        systemctl stop "$unit"
    fi
    if systemctl is-enabled --quiet "$unit"; then
        systemctl disable "$unit"
    fi
done

rm -rf -- "$APP_DIR" /etc/twijncraft
rm -f -- \
    /etc/systemd/system/twijncraft*.service \
    /etc/systemd/system/luanti-proxy.service \
    /etc/systemd/system/multi-user.target.wants/twijncraft.service \
    /etc/systemd/system/multi-user.target.wants/luanti-proxy.service \
    /etc/nginx/sites-enabled/twijncraft \
    /etc/nginx/sites-enabled/twijncraft.conf \
    /etc/nginx/sites-available/twijncraft \
    /etc/nginx/sites-available/twijncraft.conf \
    "$NGINX_SNIPPET" \
    /etc/caddy/sites-enabled/twijncraft \
    /etc/caddy/sites-available/twijncraft \
    /etc/caddy/conf.d/twijncraft.conf \
    /etc/caddy/Caddyfile.d/twijncraft.conf
systemctl daemon-reload

install -d -o root -g twijncraft -m 0750 "$APP_DIR" "$APP_DIR/www" \
    "$APP_DIR/luanti-proxy"
install -m 0644 "$REPO_ROOT/webapp.py" "$REPO_ROOT/requirements-server.txt" "$APP_DIR/"
cp -a "$REPO_ROOT/www/." "$APP_DIR/www/"
install -m 0644 "$REPO_ROOT/luanti-proxy/proxy.js" \
    "$REPO_ROOT/luanti-proxy/target.js" \
    "$REPO_ROOT/luanti-proxy/package.json" \
    "$REPO_ROOT/luanti-proxy/package-lock.json" "$APP_DIR/luanti-proxy/"

if ! python3 -m venv "$APP_DIR/venv"; then
    echo "Could not create the Python environment. Install python3-venv, then rerun the installer." >&2
    exit 1
fi
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements-server.txt"
(cd "$APP_DIR/luanti-proxy" && npm ci --omit=dev)
chown -R root:twijncraft "$APP_DIR"
chmod -R u+rwX,g+rX,o-rwx "$APP_DIR"

if [ ! -f "$ENV_FILE" ]; then
    SECRET_KEY="$("$APP_DIR/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(48))')"
    PLAYER_TOKEN="$("$APP_DIR/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
    if [ -t 0 ] && [ -r /dev/tty ]; then
        ADMIN_HASH="$("$APP_DIR/venv/bin/python" - <<'PY'
from getpass import getpass
from werkzeug.security import generate_password_hash

password = getpass("Choose the Twijncraft admin password: ")
confirmation = getpass("Confirm the admin password: ")
if len(password) < 12:
    raise SystemExit("Use an admin password with at least 12 characters.")
if password != confirmation:
    raise SystemExit("The passwords did not match.")
print(generate_password_hash(password, method="scrypt"))
PY
)"
    else
        ADMIN_PASSWORD_FILE=/home/twijncraft/twijncraft-admin-password
        if [ -e "$ADMIN_PASSWORD_FILE" ]; then
            echo "Refusing to overwrite the existing $ADMIN_PASSWORD_FILE." >&2
            exit 1
        fi
        ADMIN_PASSWORD="$("$APP_DIR/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(24))')"
        umask 077
        printf '%s\n' "$ADMIN_PASSWORD" > "$ADMIN_PASSWORD_FILE"
        chown twijncraft:twijncraft "$ADMIN_PASSWORD_FILE"
        chmod 0600 "$ADMIN_PASSWORD_FILE"
        ADMIN_HASH="$(printf '%s' "$ADMIN_PASSWORD" | "$APP_DIR/venv/bin/python" -c '
import sys
from werkzeug.security import generate_password_hash

print(generate_password_hash(sys.stdin.read(), method="scrypt"))
')"
        unset ADMIN_PASSWORD
        echo "Generated the admin password and saved it in $ADMIN_PASSWORD_FILE (mode 0600)."
    fi
    umask 077
    cat > "$ENV_FILE" <<EOF
TW_SECRET_KEY=$SECRET_KEY
TW_ADMIN_PASSWORD_HASH=$ADMIN_HASH
TW_PLAYER_COUNT_TOKEN=$PLAYER_TOKEN
TW_DATABASE_PATH=/var/lib/twijncraft/site.sqlite3
TW_WEB_ROOT=$APP_DIR/www
TW_PUBLIC_IP=$PUBLIC_IP
EOF
    chmod 0600 "$ENV_FILE"
    echo "Created $ENV_FILE with the password hash and player-reporting token."
else
    sed -i 's/\r$//' "$ENV_FILE"
    for variable in TW_SECRET_KEY TW_ADMIN_PASSWORD_HASH TW_PLAYER_COUNT_TOKEN; do
        if ! grep -Eq "^${variable}=.+$" "$ENV_FILE"; then
            echo "$ENV_FILE is missing a value for $variable; repair it before installing." >&2
            exit 1
        fi
    done
    PLAYER_TOKEN="$(sed -n 's/^TW_PLAYER_COUNT_TOKEN=//p' "$ENV_FILE" | head -n 1)"
    if [ "${#PLAYER_TOKEN}" -lt 32 ]; then
        echo "TW_PLAYER_COUNT_TOKEN in $ENV_FILE must be at least 32 characters long." >&2
        exit 1
    fi
    echo "Keeping existing credentials and settings in $ENV_FILE."
fi
if grep -q '^TW_PUBLIC_IP=' "$ENV_FILE"; then
    sed -i "s/^TW_PUBLIC_IP=.*/TW_PUBLIC_IP=$PUBLIC_IP/" "$ENV_FILE"
else
    printf 'TW_PUBLIC_IP=%s\n' "$PUBLIC_IP" >> "$ENV_FILE"
fi
chown root:root "$ENV_FILE"
chmod 0600 "$ENV_FILE"

install -m 0644 "$REPO_ROOT/deploy/debian/twijncraft.service" \
    /etc/systemd/system/twijncraft.service
install -m 0644 "$REPO_ROOT/deploy/debian/luanti-proxy.service" \
    /etc/systemd/system/luanti-proxy.service
install -m 0755 "$REPO_ROOT/deploy/debian/update-from-github.sh" \
    /usr/local/sbin/twijncraft-update
install -m 0755 "$REPO_ROOT/deploy/debian/twijncraft-update-control.py" \
    /usr/local/sbin/twijncraft-update-control
install -m 0644 "$REPO_ROOT/deploy/debian/update-twijncraft.service" \
    /etc/systemd/system/update-twijncraft.service
install -m 0644 "$REPO_ROOT/deploy/debian/update-twijncraft.timer" \
    /etc/systemd/system/update-twijncraft.timer
install -m 0440 "$REPO_ROOT/deploy/debian/twijncraft-update-control.sudoers" \
    /etc/sudoers.d/twijncraft-update-control
visudo -c -f /etc/sudoers.d/twijncraft-update-control

install -d -m 0755 /etc/nginx/snippets /etc/nginx/sites-available \
    /etc/nginx/sites-enabled
install -m 0644 "$REPO_ROOT/deploy/debian/twijncraft-client.nginx.conf" "$NGINX_SNIPPET"
sed "s/@SERVER_IP@/$PUBLIC_IP/g" \
    "$REPO_ROOT/deploy/debian/twijncraft-site.nginx.conf" > "$NGINX_SITE"
chmod 0644 "$NGINX_SITE"
ln -s "$NGINX_SITE" "$NGINX_ENABLED"

install -d -o root -g root -m 0700 "$TLS_DIR"
if [ ! -s "$TLS_DIR/ca.key" ] || [ ! -s "$TLS_DIR/ca.crt" ]; then
    rm -f -- "$TLS_DIR/ca.key" "$TLS_DIR/ca.crt"
    openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
        -subj "/CN=Twijncraft LAN CA" \
        -addext "basicConstraints=critical,CA:TRUE" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -keyout "$TLS_DIR/ca.key" -out "$TLS_DIR/ca.crt"
fi
chmod 0600 "$TLS_DIR/ca.key"
chmod 0644 "$TLS_DIR/ca.crt"
install -m 0644 "$TLS_DIR/ca.crt" \
    /usr/local/share/ca-certificates/twijncraft-lan.crt
update-ca-certificates

if ! openssl verify -CAfile "$TLS_DIR/ca.crt" -verify_ip "$PUBLIC_IP" \
    "$TLS_DIR/server.crt" >/dev/null 2>&1; then
    rm -f -- "$TLS_DIR/server.key" "$TLS_DIR/server.crt" "$TLS_DIR/server.csr"
    openssl req -new -newkey rsa:2048 -nodes -sha256 \
        -subj "/CN=$PUBLIC_IP" \
        -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr"
    openssl x509 -req -sha256 -days 825 \
        -in "$TLS_DIR/server.csr" \
        -CA "$TLS_DIR/ca.crt" -CAkey "$TLS_DIR/ca.key" -CAcreateserial \
        -extfile <(printf '%s\n' \
            'basicConstraints=critical,CA:FALSE' \
            'keyUsage=critical,digitalSignature,keyEncipherment' \
            'extendedKeyUsage=serverAuth' \
            "subjectAltName=IP:$PUBLIC_IP") \
        -out "$TLS_DIR/server.crt"
    rm -f -- "$TLS_DIR/server.csr"
fi
chmod 0600 "$TLS_DIR/server.key"
chmod 0644 "$TLS_DIR/server.crt"
openssl verify -CAfile "$TLS_DIR/ca.crt" -verify_ip "$PUBLIC_IP" \
    "$TLS_DIR/server.crt"

systemctl daemon-reload
systemctl enable --now twijncraft.service luanti-proxy.service
nginx -t
systemctl enable nginx
if systemctl is-active --quiet nginx; then
    systemctl reload nginx
else
    systemctl start nginx
fi

for port in 8081 9000; do
    ready=0
    for attempt in $(seq 1 30); do
        if python3 -c 'import socket,sys; s=socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=1); s.close()' "$port"; then
            ready=1
            break
        fi
        sleep 1
    done
    if [ "$ready" -ne 1 ]; then
        echo "Port $port did not start listening; inspect its systemd service." >&2
        systemctl --no-pager --full status \
            "$([ "$port" = 8081 ] && echo twijncraft.service || echo luanti-proxy.service)" || true
        exit 1
    fi
done

for unit in twijncraft.service luanti-proxy.service; do
    if ! systemctl is-active --quiet "$unit"; then
        echo "$unit is not active after startup." >&2
        systemctl --no-pager --full status "$unit" || true
        exit 1
    fi
done

python3 - "$PUBLIC_IP" <<'PY'
import json
import http.client
import socket
import ssl
import sys
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8081/healthz", timeout=5) as response:
    if response.status != 200:
        raise SystemExit(f"Unexpected web app health response: HTTP {response.status}")
with urllib.request.urlopen("http://127.0.0.1:9000/status", timeout=5) as response:
    proxy_status = json.load(response)
if response.status != 200 or not {"online", "ms"} <= proxy_status.keys():
    raise SystemExit(f"Unexpected proxy status response: {proxy_status!r}")

server_ip = sys.argv[1]
context = ssl.create_default_context()

def https_get(path):
    with socket.create_connection(("127.0.0.1", 443), timeout=5) as raw_socket:
        with context.wrap_socket(raw_socket, server_hostname=server_ip) as connection:
            connection.settimeout(5)
            connection.sendall(
                f"GET {path} HTTP/1.1\r\nHost: {server_ip}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            response = http.client.HTTPResponse(connection)
            response.begin()
            body = response.read()
            return response.status, response.headers, body

status_code, _, body = https_get("/status")
status = json.loads(body)
if status_code != 200 or not {"online", "ms"} <= status.keys():
    raise SystemExit(f"Unexpected /status response: {status!r}")
client_code, client_headers, _ = https_get("/client/")
if client_code != 200:
    raise SystemExit(f"Unexpected client response: HTTP {client_code}")
expected_headers = {
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Embedder-Policy": "require-corp",
    "Cross-Origin-Resource-Policy": "same-origin",
}
for header, expected in expected_headers.items():
    if client_headers.get(header) != expected:
        raise SystemExit(f"The client response has an invalid {header} header.")
with socket.create_connection(("127.0.0.1", 443), timeout=5) as raw_socket:
    with context.wrap_socket(raw_socket, server_hostname=sys.argv[1]) as connection:
        connection.settimeout(5)
        connection.sendall(
            (
                "GET /proxy HTTP/1.1\r\n"
                f"Host: {sys.argv[1]}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        handshake = b""
        while b"\r\n\r\n" not in handshake:
            chunk = connection.recv(4096)
            if not chunk:
                break
            handshake += chunk
        if not handshake.startswith(b"HTTP/1.1 101 "):
            raise SystemExit(f"/proxy did not upgrade to WebSocket: {handshake!r}")
PY
nginx -t
systemctl is-active --quiet nginx

echo
echo "Twijncraft installation verified."
echo "Client: https://$PUBLIC_IP/client/"
echo "Admin:  https://$PUBLIC_IP/client/admin (password only; use the password set during install)"
echo "HTTPS trust certificate: https://$PUBLIC_IP/twijncraft-ca.crt (install and trust on each client device)."
echo "Admin password hash and player token: $ENV_FILE (root-only; existing credentials are preserved)."
echo "Services: twijncraft.service (127.0.0.1:8081), luanti-proxy.service (127.0.0.1:9000)."
