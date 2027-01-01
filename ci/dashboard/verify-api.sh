#!/usr/bin/env bash
set -euo pipefail
source_dir=$(cd "$1" && pwd)
docker run --rm -v "$source_dir:/src:ro" python:3.11-slim@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d sh -ec '
  cp -a /src /work
  cd /work
  pip install --no-cache-dir -r requirements-dev.txt
  ruff check app tests
  ruff format --check app tests
  python -m pytest -q -W error -p no:cacheprovider
'
