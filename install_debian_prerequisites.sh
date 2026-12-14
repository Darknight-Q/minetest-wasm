#!/bin/bash
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this prerequisite installer as root." >&2
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This project requires Debian or another apt-based distribution." >&2
    exit 1
fi

packages=(
    build-essential
    cmake
    tclsh
    wget
    git
    python3
    python3-venv
    zstd
    zip
    gettext
    nginx
    ca-certificates
    openssl
    nodejs
    npm
)
missing_packages=()

for package in "${packages[@]}"; do
    status="$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)"
    if [ "$status" != installed ]; then
        missing_packages+=("$package")
    fi
done

if [ "${#missing_packages[@]}" -eq 0 ]; then
    echo "All Debian build and server prerequisites are already installed."
    exit 0
fi

echo "Installing Debian build and server prerequisites."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing_packages[@]}"
