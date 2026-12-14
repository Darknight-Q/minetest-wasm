#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
INSTALLER="$REPO_ROOT/deploy/debian/install.sh"
sed -i 's/\r$//' "$INSTALLER"
chmod +x "$INSTALLER"
exec bash "$INSTALLER" "$@"
