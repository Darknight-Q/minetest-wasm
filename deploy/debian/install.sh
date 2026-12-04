#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
APP_DIR=/opt/twijncraft
ENV_FILE=/etc/twijncraft.env
NGINX_SNIPPET=/etc/nginx/snippets/twijncraft-client.conf

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer as root (for example: sudo bash deploy/debian/install.sh)." >&2
    exit 1
fi

if [ ! -f "$REPO_ROOT/www/index.html" ]; then
    echo "The generated www/ site is missing. Build the game first, then rerun this installer." >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Install Python 3 and python3-venv before running this installer." >&2
    exit 1
fi
if ! command -v nginx >/dev/null 2>&1; then
    echo "Install Nginx before running this installer." >&2
    exit 1
fi

if ! getent group twijncraft >/dev/null; then
    groupadd --system twijncraft
fi

if ! id -u twijncraft >/dev/null 2>&1; then
    useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin \
        --gid twijncraft twijncraft
fi

install -d -o root -g twijncraft -m 0750 "$APP_DIR" "$APP_DIR/www"
install -m 0644 "$REPO_ROOT/webapp.py" "$REPO_ROOT/requirements-server.txt" "$APP_DIR/"
cp -a "$REPO_ROOT/www/." "$APP_DIR/www/"
if ! python3 -m venv "$APP_DIR/venv"; then
    echo "Could not create the Python environment. Install python3-venv, then rerun the installer." >&2
    exit 1
fi
"$APP_DIR/venv/bin/pip" install -r "$APP_DIR/requirements-server.txt"
chown -R root:twijncraft "$APP_DIR"
chmod -R u+rwX,g+rX,o-rwx "$APP_DIR"

if [ ! -f "$ENV_FILE" ]; then
    SECRET_KEY="$("$APP_DIR/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(48))')"
    PLAYER_TOKEN="$("$APP_DIR/venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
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
    umask 077
    cat > "$ENV_FILE" <<EOF
TW_SECRET_KEY=$SECRET_KEY
TW_ADMIN_PASSWORD_HASH=$ADMIN_HASH
TW_PLAYER_COUNT_TOKEN=$PLAYER_TOKEN
TW_DATABASE_PATH=/var/lib/twijncraft/site.sqlite3
TW_WEB_ROOT=$APP_DIR/www
EOF
    chmod 0600 "$ENV_FILE"
    echo "Created $ENV_FILE with a new admin password hash and player-reporting token."
    echo "Read TW_PLAYER_COUNT_TOKEN from that root-only file for the Luanti server configuration."
else
    for variable in TW_SECRET_KEY TW_ADMIN_PASSWORD_HASH TW_PLAYER_COUNT_TOKEN; do
        if ! grep -q "^${variable}=." "$ENV_FILE"; then
            echo "$ENV_FILE is missing a value for $variable; add it before installing." >&2
            exit 1
        fi
    done
    PLAYER_TOKEN="$(sed -n 's/^TW_PLAYER_COUNT_TOKEN=//p' "$ENV_FILE" | head -n 1)"
    if [ "${#PLAYER_TOKEN}" -lt 32 ]; then
        echo "TW_PLAYER_COUNT_TOKEN in $ENV_FILE must be at least 32 characters long." >&2
        exit 1
    fi
fi
chown root:root "$ENV_FILE"
chmod 0600 "$ENV_FILE"

install -m 0644 "$REPO_ROOT/deploy/debian/twijncraft.service" \
    /etc/systemd/system/twijncraft.service
install -m 0755 "$REPO_ROOT/deploy/debian/update-from-github.sh" \
    /usr/local/sbin/twijncraft-update

install -d -m 0755 /etc/nginx/snippets
if [ ! -e "$NGINX_SNIPPET" ]; then
    install -m 0644 "$REPO_ROOT/deploy/debian/twijncraft-client.nginx.conf" "$NGINX_SNIPPET"
elif ! cmp -s "$REPO_ROOT/deploy/debian/twijncraft-client.nginx.conf" "$NGINX_SNIPPET"; then
    echo "Keeping existing $NGINX_SNIPPET unchanged; compare it with the repository snippet manually."
fi

systemctl daemon-reload
systemctl enable --now twijncraft

echo "Twijncraft is installed. Add 'include snippets/twijncraft-client.conf;' inside the HTTPS"
echo "server block for luanti.leervisie.nl, keep its existing /proxy WebSocket location, then run:"
echo "  nginx -t && systemctl reload nginx"
