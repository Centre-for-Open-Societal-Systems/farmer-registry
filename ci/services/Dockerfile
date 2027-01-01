FROM alpine/helm:3.19.0@sha256:aef9b56f64e866207d9591d0abd8f6d767b36aadd12edf68f8a719716d9d29c9 AS helm
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git openssh-client docker-cli docker-buildx awscli \
    && rm -rf /var/lib/apt/lists/*
COPY --from=helm /usr/bin/helm /usr/local/bin/helm
RUN pip install --no-cache-dir PyYAML==6.0.2
# Jenkins runs this image with its host UID. OpenSSH requires a passwd entry;
# both current Jenkins nodes run as UID 1000 (root remains available as UID 0).
RUN useradd --uid 1000 --create-home --shell /bin/bash services
ENV PYTHONDONTWRITEBYTECODE=1
