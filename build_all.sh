#!/bin/bash -eux
set -euo pipefail

source common.sh

if [ "${TW_SKIP_PREREQUISITES:-0}" != 1 ]; then
  if [ "$(id -u)" -eq 0 ]; then
    bash "$BASE_DIR/install_debian_prerequisites.sh"
  else
    if ! command -v sudo >/dev/null 2>&1; then
      echo "Install the prerequisites with sudo or run this script as root." >&2
      exit 1
    fi
    sudo bash "$BASE_DIR/install_debian_prerequisites.sh"
  fi
fi

rm -rf "$BUILD_DIR"
rm -rf "$WWW_DIR"

# Emscripten comes with ports for most of these, but they don't compile
# with pthread support. Wipe the cache and build them ourselves.
emcc --clear-cache --clear-ports

./fetch_sources.sh

# Dependencies
./build_zstd.sh
./build_libarchive.sh # uses zstd
./build_webshims.sh
./build_openssl.sh
./build_curl.sh      # uses webshims, openssl, zlib
./build_libzip.sh

# Luanti
./build_luanti.sh

# Virtual file system
./build_fsroot.sh

# Finished product
./build_www.sh
