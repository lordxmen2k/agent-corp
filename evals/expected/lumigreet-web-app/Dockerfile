# syntax=docker/dockerfile:1
#
# LumiGreet - image definitions.
#
# Two targets are published:
#   * `app` - the Node runtime used for `api`, `worker`, `scheduler` and the
#     one-shot `migrate` container (see compose.yaml).
#   * `web` - a tiny static container that serves the built PWA; Caddy routes
#     `/api/*` to the api container and everything else to this one.
#
# The image contains no secrets: every credential is injected through the
# environment at run time.

# --------------------------------------------------------------- build stage
FROM node:22-alpine AS build
WORKDIR /app
ENV npm_config_update_notifier=false \
    npm_config_fund=false \
    npm_config_audit=false

COPY package.json package-lock.json ./
RUN npm ci

COPY tsconfig.json tsconfig.backend.json ./
COPY backend ./backend
COPY frontend ./frontend

RUN npm run build:backend \
 && npm run build:frontend

# ---------------------------------------------------------------- app runtime
FROM node:22-alpine AS app
WORKDIR /app
ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=8080 \
    STATIC_DIR=frontend/dist \
    MIGRATIONS_DIR=backend/migrations

RUN apk add --no-cache tini \
 && addgroup -S lumigreet \
 && adduser -S -G lumigreet lumigreet

COPY package.json package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force

COPY --from=build /app/backend/dist ./backend/dist
COPY --from=build /app/backend/migrations ./backend/migrations
COPY --from=build /app/frontend/dist ./frontend/dist

USER lumigreet
EXPOSE 8080
ENTRYPOINT ["/sbin/tini", "--"]
CMD ["node", "backend/dist/server.js"]

# -------------------------------------------------------------- web (static)
FROM nginx:1.27-alpine AS web
COPY infra/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/frontend/dist /usr/share/nginx/html
EXPOSE 80
