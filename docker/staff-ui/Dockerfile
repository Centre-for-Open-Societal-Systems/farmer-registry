# The registry staff UI with the farmer overlay (ui/staff-ui/overrides/) on top:
# upstream's own build (registry-platform ui/staff-ui/Dockerfile), from the
# commit of the published image it replaces, so the overlay is the only
# difference. Build from the repository root:
#   docker build -f docker/staff-ui/Dockerfile .
# BASE_IMAGE_VERSION is the org.opencontainers.image.revision label of
# openg2p/openg2p-registry-staff-ui:1.3.2.
FROM node:20-alpine AS base
WORKDIR /app

FROM base AS source
ARG BASE_IMAGE_VERSION=18c49c01f2c376c17375cbccff38b06a8e0d65cc
RUN apk add --no-cache git \
 && git init -q /src && cd /src \
 && git remote add origin https://github.com/OpenG2P/registry-platform.git \
 && git fetch -q --depth 1 --filter=blob:none origin "$BASE_IMAGE_VERSION" \
 && git sparse-checkout set ui/staff-ui \
 && git checkout -q FETCH_HEAD

FROM base AS builder
COPY --from=source /src/ui/staff-ui/package.json /src/ui/staff-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund --loglevel=error
# The library prints a multi-select's codes in table cells; see the script.
COPY ui/staff-ui/scripts/patch-registry-widgets.mjs /tmp/
RUN node /tmp/patch-registry-widgets.mjs node_modules/@openg2p/registry-widgets
COPY --from=source /src/ui/staff-ui/ ./
COPY ui/staff-ui/overrides/ ./
# The sample files of the bulk uploads (Import from file -> Download sample file,
# overrides/src/oan/intake/sampleFiles.ts), served from /import-templates/.
COPY import-templates/farmer_intake_import_template.xlsx ./public/import-templates/
RUN rm -f .gitkeep
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM base AS runner

ENV NODE_ENV=production
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
ENV NEXT_TELEMETRY_DISABLED=1

RUN addgroup --system --gid 1001 nodejs \
    && adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]
