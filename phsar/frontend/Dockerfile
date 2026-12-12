# syntax=docker/dockerfile:1

# Every stage's base image, held to `engines.node` by phsar/tests/test_image_builds.py.
ARG NODE_MAJOR=26

# ---------- Builder ----------
# Node runs the build, as it runs the app; bun only installs. Its tag is held to
# `packageManager` by phsar/tests/test_image_builds.py.
FROM node:${NODE_MAJOR}-slim AS builder
COPY --from=oven/bun:1.4.5-slim@sha256:b780593f3e10918cbdaec3d5a08d52224b9198069a65eb47812085c2ec007643 /usr/local/bin/bun /usr/local/bin/bun

WORKDIR /build

COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

COPY . .

RUN bun run build

# ---------- Runtime ----------
FROM node:${NODE_MAJOR}-slim AS runtime

ARG PUBLIC_APP_VERSION=dev
ENV NODE_ENV=production \
    PORT=3000 \
    PUBLIC_APP_VERSION=${PUBLIC_APP_VERSION}

# `upgrade` brings in the fixes Debian publishes between two base-image rebuilds. npm
# uninstalls itself: the app never runs it, and it bundles packages of its own.
RUN apt-get update && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && npm uninstall -g --no-update-notifier npm \
    && rm -rf /root/.npm

# The node image ships with a non-root "node" user at UID 1000 — reuse it
# rather than creating a new user.
WORKDIR /app

# No node_modules, so the app brings no package of its own. That rests on
# .claude/rules/frontend.md's "Every package is a devDependency". package.json stays for
# its `"type": "module"`, which is what lets node load the build as ESM.
COPY --from=builder --chown=node:node /build/build ./build
COPY --from=builder --chown=node:node /build/package.json ./

USER node
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD node -e "require('http').get('http://127.0.0.1:3000/health',r=>process.exit(r.statusCode===200?0:1)).on('error',()=>process.exit(1))"

CMD ["node", "build"]
