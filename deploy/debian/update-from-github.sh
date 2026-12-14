#!/usr/bin/env bash
set -euo pipefail

REPOSITORY="Darknight-Q/minetest-wasm"
ASSET="twijncraft-release.tar.gz"
REQUESTED_TAG="${1:-latest}"

if [ "$#" -gt 1 ]; then
    echo "Usage: $0 [latest|vX.Y.Z]" >&2
    exit 2
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this script as root (for example: sudo $0)." >&2
    exit 1
fi

for command_name in curl python3 sha256sum tar; do
    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "Required command not found: $command_name" >&2
        exit 1
    fi
done

if [ -z "${TW_PUBLIC_IP:-}" ] && [ -r /etc/twijncraft.env ]; then
    TW_PUBLIC_IP="$(sed -n 's/^TW_PUBLIC_IP=//p' /etc/twijncraft.env | head -n 1)"
fi
if [ -z "${TW_PUBLIC_IP:-}" ] && [ -r /etc/nginx/sites-available/twijncraft ]; then
    TW_PUBLIC_IP="$(
        sed -n 's/^[[:space:]]*server_name[[:space:]]\+\([0-9.]\+\);$/\1/p' \
            /etc/nginx/sites-available/twijncraft | head -n 1
    )"
fi
if [ -n "${TW_PUBLIC_IP:-}" ]; then
    if ! python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$TW_PUBLIC_IP"; then
        echo "Stored TW_PUBLIC_IP is invalid; refusing to replace the current HTTPS configuration." >&2
        exit 1
    fi
    export TW_PUBLIC_IP
fi

if [ "$REQUESTED_TAG" = "latest" ]; then
    RELEASE_API="https://api.github.com/repos/$REPOSITORY/releases/latest"
else
    if [[ ! "$REQUESTED_TAG" =~ ^v[0-9][A-Za-z0-9._-]*$ ]]; then
        echo "Release tags must start with v and contain only letters, numbers, '.', '_' or '-'." >&2
        exit 2
    fi
    RELEASE_API="https://api.github.com/repos/$REPOSITORY/releases/tags/$REQUESTED_TAG"
fi

RELEASE_JSON="$(curl --fail --silent --show-error --location \
    -H "Accept: application/vnd.github+json" "$RELEASE_API")"
RELEASE_TAG="$(python3 -c '
import json
import sys

release = json.load(sys.stdin)
tag = release.get("tag_name")
if release.get("draft") or not isinstance(tag, str):
    raise SystemExit("GitHub did not return a published release.")
print(tag)
' <<< "$RELEASE_JSON")"

if [[ ! "$RELEASE_TAG" =~ ^v[0-9][A-Za-z0-9._-]*$ ]]; then
    echo "GitHub returned an invalid release tag." >&2
    exit 1
fi
if [ "$REQUESTED_TAG" != "latest" ] && [ "$REQUESTED_TAG" != "$RELEASE_TAG" ]; then
    echo "GitHub returned a different release than the requested tag." >&2
    exit 1
fi

WORK_DIR="$(mktemp -d -t twijncraft-update.XXXXXX)"
trap 'rm -rf -- "$WORK_DIR"' EXIT
DOWNLOAD_URL="https://github.com/$REPOSITORY/releases/download/$RELEASE_TAG"

curl --fail --silent --show-error --location \
    "$DOWNLOAD_URL/$ASSET" -o "$WORK_DIR/$ASSET"
curl --fail --silent --show-error --location \
    "$DOWNLOAD_URL/SHA256SUMS" -o "$WORK_DIR/SHA256SUMS"

if ! grep -Eq '^[[:xdigit:]]{64}  twijncraft-release\.tar\.gz$' "$WORK_DIR/SHA256SUMS"; then
    echo "The release checksum file is missing the expected asset." >&2
    exit 1
fi
if ! (cd "$WORK_DIR" && sha256sum --check --status SHA256SUMS); then
    echo "The GitHub release checksum did not match; refusing to install it." >&2
    exit 1
fi

mkdir "$WORK_DIR/release"
python3 - "$WORK_DIR/$ASSET" "$WORK_DIR/release" <<'PY'
import pathlib
import sys
import tarfile

archive_path = pathlib.Path(sys.argv[1])
destination = pathlib.Path(sys.argv[2]).resolve()

with tarfile.open(archive_path, "r:gz") as archive:
    members = archive.getmembers()
    for member in members:
        path = pathlib.PurePosixPath(member.name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or not (member.isfile() or member.isdir())
        ):
            raise SystemExit("Release archive contains an unsafe entry.")
    archive.extractall(destination, members=members)
PY

for required_file in \
    webapp.py \
    requirements-server.txt \
    install.sh \
    install_debian_prerequisites.sh \
    www/index.html \
    deploy/debian/install.sh \
    deploy/debian/update-from-github.sh \
    deploy/debian/twijncraft-update-control.py \
    deploy/debian/twijncraft-update-control.sudoers \
    deploy/debian/update-twijncraft.service \
    deploy/debian/update-twijncraft.timer \
    deploy/debian/luanti-proxy.service \
    deploy/debian/twijncraft-site.nginx.conf \
    deploy/debian/twijncraft-client.nginx.conf \
    luanti-proxy/proxy.js \
    luanti-proxy/target.js \
    luanti-proxy/package.json \
    luanti-proxy/package-lock.json
do
    if [ ! -f "$WORK_DIR/release/$required_file" ]; then
        echo "Release archive is missing $required_file." >&2
        exit 1
    fi
done

echo "Installing Twijncraft release $RELEASE_TAG."
bash "$WORK_DIR/release/deploy/debian/install.sh"
printf '%s\n' "$RELEASE_TAG" > "$WORK_DIR/APP_VERSION"
install -o root -g twijncraft -m 0640 "$WORK_DIR/APP_VERSION" /opt/twijncraft/APP_VERSION
systemctl restart twijncraft
systemctl --no-pager --full status twijncraft
