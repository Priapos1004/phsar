# syntax=docker/dockerfile:1

# The production database: PostgreSQL with pgvector, on the official image, which upstream
# rebuilds on its own schedule. A pgvector/pgvector image is built once per pgvector
# release and never again, so its system packages age from that day. The stage is
# `runtime`, the name build-images.yml rebuilds on every release.
#
# The tag's major and Debian release are bound to the data on production's volume: a new
# major takes a dump and restore, a new Debian release a REINDEX and a collation refresh,
# as glibc's sort order moves with it.
FROM postgres:17-trixie AS runtime

# PGDG's build of the extension. Pinned, so a rebuild cannot move it under a running
# database; app/core/db_extensions.py brings the extension's SQL objects up to it at every
# migration run.
ARG PGVECTOR_VERSION=1.0.0-1.pgdg13+1

# PGDG's main repository, which the base image installs PostgreSQL from, serves only a
# package's last few builds, so its archive repository keeps the pin installable. The
# archive answers over HTTPS only, which takes the CA certificates the base leaves out.
# `upgrade` brings in the fixes Debian and PGDG publish between two base-image rebuilds.
# `confold` keeps a configuration file the base image edited when an upgrade ships a new
# one: dpkg would otherwise ask, and the build has no one to answer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && . /etc/os-release \
    && echo "deb [ signed-by=/usr/local/share/keyrings/postgres.gpg.asc ] https://apt-archive.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg-archive main" \
        > /etc/apt/sources.list.d/pgdg-archive.list \
    && apt-get update \
    && apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade -y \
    && apt-get install -y --no-install-recommends \
        "postgresql-${PG_MAJOR}-pgvector=${PGVECTOR_VERSION}" \
    && rm -rf /var/lib/apt/lists/*
