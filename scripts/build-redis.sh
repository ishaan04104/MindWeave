#!/usr/bin/env bash
# Build redis-server and redis-cli from the official release tarball into
# .tools/redis/bin (git-ignored). One-time setup; takes about a minute.
#
# We build only the server and CLI: the optional Redis Stack modules are not
# needed and pull extra toolchains.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${REDIS_VERSION:-8.12.2}"
BUILD_DIR="$ROOT/.tools/build"
OUT_DIR="$ROOT/.tools/redis/bin"

if [[ -x "$OUT_DIR/redis-server" ]]; then
  echo "redis-server already built at $OUT_DIR/redis-server"
  "$OUT_DIR/redis-server" --version
  exit 0
fi

mkdir -p "$BUILD_DIR"
cd "$BUILD_DIR"

echo "==> Downloading Redis $VERSION"
curl -fL --retry 2 "https://download.redis.io/releases/redis-${VERSION}.tar.gz" -o redis.tar.gz
tar xzf redis.tar.gz
cd "redis-${VERSION}"

echo "==> Building redis-server and redis-cli (this takes about a minute)"
make -C src -j"$(sysctl -n hw.ncpu)" MALLOC=libc BUILD_TLS=no redis-server redis-cli

mkdir -p "$OUT_DIR"
cp src/redis-server src/redis-cli "$OUT_DIR/"
cd "$ROOT"
rm -rf "$BUILD_DIR"

echo "==> Installed:"
"$OUT_DIR/redis-server" --version
"$OUT_DIR/redis-cli" --version
