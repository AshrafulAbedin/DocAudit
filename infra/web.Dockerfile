# syntax=docker/dockerfile:1
# DocAudit frontend (Next.js standalone server). Build context: frontend/
#
# API_URL is where the Next.js server proxies /api and /healthz (next.config.ts rewrites).
# Rewrites are fixed at build time, so it is a build argument.

ARG NODE_IMAGE=node:22-alpine

FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

FROM ${NODE_IMAGE} AS build
WORKDIR /app
ARG API_URL=http://api:8000
ENV API_URL=${API_URL} \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM ${NODE_IMAGE} AS web
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S -g 10002 docaudit && adduser -S -u 10002 -G docaudit docaudit
# Standalone output: server.js plus only the node_modules it needs.
COPY --from=build --chown=docaudit:docaudit /app/public ./public
COPY --from=build --chown=docaudit:docaudit /app/.next/standalone ./
COPY --from=build --chown=docaudit:docaudit /app/.next/static ./.next/static
USER docaudit
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1
CMD ["node", "server.js"]
