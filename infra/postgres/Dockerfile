# Local and CI Postgres for Kestrel: the official PostGIS 17 image plus pgvector and pg_partman,
# built from tagged source. pg_trgm, btree_gin, btree_gist, citext, and pgcrypto ship with Postgres.
# The PostGIS image is published for linux/amd64 only; Apple silicon runs it under emulation.
FROM postgis/postgis:17-3.6

ARG PGVECTOR_VERSION=0.8.7
ARG PG_PARTMAN_VERSION=5.5.1

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential ca-certificates curl postgresql-server-dev-17; \
    mkdir -p /tmp/build; cd /tmp/build; \
    curl -fsSL "https://github.com/pgvector/pgvector/archive/refs/tags/v${PGVECTOR_VERSION}.tar.gz" | tar xz; \
    make -j"$(nproc)" -C "pgvector-${PGVECTOR_VERSION}" OPTFLAGS="" install; \
    curl -fsSL "https://github.com/pgpartman/pg_partman/archive/refs/tags/v${PG_PARTMAN_VERSION}.tar.gz" | tar xz; \
    make -j"$(nproc)" -C "pg_partman-${PG_PARTMAN_VERSION}" NO_BGW=1 install; \
    cd /; rm -rf /tmp/build; \
    apt-get purge -y --auto-remove build-essential curl postgresql-server-dev-17; \
    rm -rf /var/lib/apt/lists/*
