#!/usr/bin/env bash
set -euo pipefail
source_dir=$(cd "$1" && pwd)
docker run --rm -v "$source_dir:/src:ro" node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 sh -ec '
  cp -a /src /work
  cd /work
  npm ci --no-audit --no-fund
  npm run lint
  npm run typecheck
  npm test
'
