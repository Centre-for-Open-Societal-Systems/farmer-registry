FROM python:3.12-slim
ARG HELM_VERSION=v3.16.4
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git \
    && curl -fsSLO "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz" \
    && curl -fsSLO "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz.sha256sum" \
    && sha256sum --check "helm-${HELM_VERSION}-linux-amd64.tar.gz.sha256sum" \
    && tar -xzf "helm-${HELM_VERSION}-linux-amd64.tar.gz" linux-amd64/helm \
    && install linux-amd64/helm /usr/local/bin/helm \
    && rm -rf linux-amd64 "helm-${HELM_VERSION}-linux-amd64.tar.gz" "helm-${HELM_VERSION}-linux-amd64.tar.gz.sha256sum" \
    && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /repo
