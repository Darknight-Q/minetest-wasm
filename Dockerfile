FROM node:24-bookworm AS nodejs

FROM ubuntu:22.04

# install deps
RUN \
	   apt-get update \
	&& DEBIAN_FRONTEND=noninteractive TZ=Etc/UTC apt-get install -y \
		wget \
		python3 \
		git \
		build-essential \
		cmake \
		tclsh \
		zip \
		zstd \
		gettext

COPY --from=nodejs /usr/local/bin/node /usr/local/bin/node

COPY . /luanti-wasm

# Build luanti-wasm
RUN \
	   cd /luanti-wasm \
	&& ls -la \
        && ./install_emsdk.sh \
	&& ./build_all.sh
