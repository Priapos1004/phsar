# syntax=docker/dockerfile:1

# ---------- Builder ----------
FROM python:3.12-slim AS builder

# UV_COMPILE_BYTECODE: the runtime's files are root's, so Python can never write a .pyc
# back, and without them every start of the app compiles its imports again (~5 s).
ENV PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# uv stays in this stage: it sits in /bin, which the runtime never copies. Held to Backend
# Tests' uv by tests/test_image_builds.py.
COPY --from=ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 /uv /bin/uv

# Every install here takes a compiled lock with its hashes required, so nothing resolves
# at build time and a file that differs from the one locked fails the build. uv.toml names
# the indexes.
# Torch has its own COPY layer, above requirements.txt, so a runtime-pin bump does not
# invalidate this one.
COPY uv.toml requirements-torch.txt ./
RUN uv pip install --require-hashes -r requirements-torch.txt

# Runtime only — requirements-dev.txt is deliberately never installed here.
# The torch lock is listed again, as requirements-torch.in says.
# pip leaves last, removing itself so its console scripts go too: nothing at runtime
# installs a package, so the image ships without it.
COPY requirements.txt ./
RUN uv pip install --require-hashes -r requirements-torch.txt -r requirements.txt \
    && pip uninstall -y pip

# Bake the sentence-transformers model into the image so production
# cold starts don't stall on a ~500 MB download. The name and revision must match
# vector_embedding_service.py's — a test reads this line.
# Owned by the runtime's phsar user (UID 1000) already here, for the runtime's COPY below.
ENV SENTENCE_TRANSFORMERS_HOME=/opt/st-cache
RUN python -c "from sentence_transformers import SentenceTransformer; \
    SentenceTransformer('intfloat/multilingual-e5-small', revision='614241f622f53c4eeff9890bdc4f31cfecc418b3')" \
    && chown -R 1000:1000 /opt/st-cache

# ---------- Runtime ----------
FROM python:3.12-slim AS runtime

ARG APP_VERSION=dev
# HF_HUB_DISABLE_PROGRESS_BARS: transformers draws a "Loading weights" bar on every
# model load, which lands in the container log at each start. The model is baked, so
# there is no download whose progress would be worth seeing.
# NUMBA_CACHE_DIR: numba caches compiled functions beside their source by default, and
# site-packages is root's, so `import umap` would fail for the phsar user. /tmp is
# writable, and losing it costs nothing: most of umap's kernels compile per process anyway.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    SENTENCE_TRANSFORMERS_HOME=/opt/st-cache \
    HF_HUB_DISABLE_PROGRESS_BARS=1 \
    APP_VERSION=${APP_VERSION} \
    BACKUP_DIR=/backups

# `upgrade` because the base image is rebuilt on its own schedule, and the security fixes
# Debian publishes in between reach this one only through it. The base's own pip goes too:
# the site-packages COPY below merges rather than replaces, so it would survive the
# builder's uninstall.
RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        postgresql-client \
        curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip uninstall -y pip \
    && groupadd --system --gid 1000 phsar \
    && useradd --system --uid 1000 --gid phsar --home /app phsar \
    && mkdir -p /backups \
    && chown phsar:phsar /backups

WORKDIR /app

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
# The whole /opt, ownership as the builder set it: a COPY into a directory it must first
# create stamps that directory with the build's time, which changes the layer's digest on
# every rebuild and has each deploy pull the model again.
COPY --from=builder /opt /opt

COPY --chown=phsar:phsar app ./app
COPY --chown=phsar:phsar alembic ./alembic
COPY --chown=phsar:phsar alembic.ini ./
COPY --chown=phsar:phsar docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

USER phsar
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; \
        sys.exit(0) if urllib.request.urlopen('http://127.0.0.1:8000/health').status == 200 else sys.exit(1)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
