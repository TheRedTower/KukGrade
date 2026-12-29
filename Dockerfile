# Base images are pinned by digest so a rebuild gives the same image. Dependabot
# keeps the digests (and Python and Node packages) up to date by opening pull
# requests that CI checks, so none of this is edited by hand
# (.github/dependabot.yml; docs/development.md).
# Each image is named once, in a FROM line, which is what Dependabot reads.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG KUKGRADE_BUILD_PRE_RELEASE=""
RUN npm run build -- --base=/static/

FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS python-base

FROM python-base AS python-deps
COPY --from=uv /uv /uvx /usr/local/bin/
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Everything is put together and trimmed here. The final image below is a copy
# of this stage's finished filesystem (not a layer on top of it), because
# deleting a file in a later layer only hides it: its bytes would still ship.
FROM python-base AS runtime-build
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/backend/.venv/bin:$PATH \
    KUKGRADE_IMPORT_UPLOAD_ROOT=/var/lib/kukgrade/import_uploads
WORKDIR /app/backend
COPY --from=python-deps /app/backend/.venv ./.venv
COPY backend/ ./
COPY --from=frontend-build /app/frontend/dist ./frontend_dist
COPY backend/docker/entrypoint.sh /app/entrypoint.sh
# The documents the About screens show, read from these copies so the app and
# the repository cannot say different things (about/documents.py).
COPY LICENSE CODE_OF_CONDUCT.md SECURITY.md /app/documents/
# Collect the static files, leaving out the Django admin's files (the network
# app does not serve the admin; kukgrade.urls_admin does, from a shell) and the
# REST framework's browsable-API files (production answers in JSON only). The
# built assets are then served from the collected copy, so the uncollected
# duplicate goes (index.html stays: the app reads it).
RUN DJANGO_SECRET_KEY=build-only-not-a-runtime-secret \
    python manage.py collectstatic --noinput --ignore admin --ignore rest_framework \
    && rm -rf frontend_dist/assets \
    && groupadd --system --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /var/lib/kukgrade/import_uploads /var/lib/kukgrade/tls \
    && chown -R appuser:appuser /var/lib/kukgrade \
    && chmod 700 /var/lib/kukgrade/import_uploads /var/lib/kukgrade/tls \
    && chmod 755 /app/entrypoint.sh
# The database the image carries, from PostgreSQL's own package repository
# (Debian 13 stops at 17), checked with the signing key Debian ships. No
# cluster is made at install time: kukgrade/serve.py makes the database in
# /var/lib/kukgrade/postgres on first start. Its major version is the one this
# image is built with; changing it means dumping and restoring (docs/installation.md).
RUN set -e \
    && mkdir -p /etc/postgresql-common \
    && printf 'create_main_cluster = false\n' > /etc/postgresql-common/createcluster.conf \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-common \
    && . /etc/os-release \
    && printf 'deb [signed-by=%s] https://apt.postgresql.org/pub/repos/apt %s-pgdg main\n' \
         /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc "$VERSION_CODENAME" \
         > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-18 \
    && rm -rf /var/lib/apt/lists/* /etc/apt/sources.list.d/pgdg.list \
    # Left out because the app never uses them: just-in-time compilation is
    # off (it pulls in LLVM), the server's Perl and the cluster-management
    # wrappers (the app makes its own cluster), locale source data (the
    # database uses C.UTF-8), the sample "snakeoil" certificate and key made
    # at install (every copy of the image would share that key; nothing uses
    # it), and tools for replication, upgrades and benchmarks. The tools an
    # operator needs stay (linked into /usr/local/bin below).
    && rm -rf /usr/lib/x86_64-linux-gnu/libLLVM* /usr/lib/aarch64-linux-gnu/libLLVM* \
              /usr/lib/x86_64-linux-gnu/libz3* /usr/lib/aarch64-linux-gnu/libz3* \
              /usr/lib/postgresql/*/lib/llvmjit* /usr/lib/postgresql/*/lib/bitcode \
              /usr/lib/*-linux-gnu/libperl* /usr/lib/*-linux-gnu/perl /usr/share/perl \
              /usr/lib/*-linux-gnu/gconv \
              /usr/share/i18n /usr/share/locale /usr/share/postgresql-common \
              /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem \
    && find /etc/ssl/certs -xtype l -delete \
    && cd /usr/lib/postgresql/18/bin \
    && rm -f pgbench pg_test_fsync pg_test_timing pg_waldump pg_walsummary \
             pg_rewind pg_receivewal pg_recvlogical pg_basebackup pg_combinebackup \
             pg_verifybackup pg_createsubscriber pg_upgrade oid2name vacuumlo \
             pg_archivecleanup pg_amcheck clusterdb reindexdb \
    && find /usr/bin -lname '*pg_wrapper' -delete \
    && for tool in psql pg_dump pg_dumpall pg_restore pg_isready createdb; do \
         ln -s "/usr/lib/postgresql/18/bin/$tool" "/usr/local/bin/$tool"; \
       done
# Then remove what neither the app nor an emergency repair needs. Kept on
# purpose: the shell, Python, manage.py and the openssl command (an operator's
# repair tools; the app makes its own certificate with openssl). The browser's
# packages are read from the frontend stage by a read-only mount, not copied.
RUN --mount=type=bind,from=frontend-build,source=/app/frontend,target=/frontend \
    set -e \
    # Django and the REST framework ship message catalogues for every language;
    # the app answers in English only (no locale middleware). Only the
    # catalogues go: Django's locale folders also hold code.
    && find .venv -path '*/locale/*/LC_MESSAGES/*' -type f -not -path '*/locale/en*' -delete \
    && find .venv -path '*/locale/*/LC_MESSAGES' -type d -empty -delete \
    # Compiled extensions ship their C sources; only the built libraries run.
    && find .venv \( -name '*.c' -o -name '*.pyx' -o -name '*.pxd' \) -type f -delete \
    # Brotli only compresses the assets just collected; serving the .br files
    # needs no library. The virtualenv's activation scripts are for people.
    && rm -rf .venv/lib/python3.*/site-packages/_brotli*.so \
              .venv/lib/python3.*/site-packages/brotli.py \
              .venv/lib/python3.*/site-packages/brotli-*.dist-info \
              .venv/bin/activate* .venv/bin/deactivate.bat .venv/bin/pydoc.bat \
              .venv/.gitignore .venv/.lock .venv/CACHEDIR.TAG \
    # The package installer and its build tooling, the unused graphical and
    # bootstrap parts of Python, C headers, documentation and package-manager
    # data.
    && rm -rf /usr/local/lib/python3.*/site-packages/pip* \
              /usr/local/lib/python3.*/site-packages/setuptools* \
              /usr/local/lib/python3.*/site-packages/wheel* \
              /usr/local/lib/python3.*/site-packages/_distutils_hack \
              /usr/local/lib/python3.*/ensurepip \
              /usr/local/lib/python3.*/idlelib \
              /usr/local/lib/python3.*/tkinter \
              /usr/local/lib/python3.*/turtledemo \
              /usr/local/lib/python3.*/config-* \
              /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc* \
              /usr/local/bin/python*-config \
              /usr/local/include \
              /usr/share/doc /usr/share/man /usr/share/info /usr/share/lintian \
              /var/lib/apt/lists/* /var/cache/apt /var/log/* \
    # The setuid bit on system programs: the app runs unprivileged with
    # no-new-privileges, so it can only matter for harm.
    && find / -xdev -perm /6000 -type f -exec chmod a-s {} + 2>/dev/null \
    # Who the app is built on, written last so it describes what is left (the
    # Credits screen; about/credits.py). Then what only building needs goes.
    && DJANGO_SECRET_KEY=build-only-not-a-runtime-secret \
       python manage.py write_credits --frontend /frontend \
    && rm -rf pyproject.toml uv.lock schema.yml .python-version docker

FROM scratch AS production
COPY --from=runtime-build / /
ENV PATH=/app/backend/.venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KUKGRADE_IMPORT_UPLOAD_ROOT=/var/lib/kukgrade/import_uploads \
    KUKGRADE_DOCUMENTS_DIR=/app/documents \
    KUKGRADE_EMBEDDED_SOCKET=/tmp/kukgrade-pg \
    PGHOST=/tmp/kukgrade-pg \
    PGUSER=kukgrade \
    PGDATABASE=kukgrade
LABEL org.opencontainers.image.title="KukGrade" \
      org.opencontainers.image.source="https://github.com/TheRedTower/KukGrade" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
# Which build this is, for the About page; empty when not passed.
ARG KUKGRADE_BUILD_COMMIT=""
ARG KUKGRADE_BUILD_TIME=""
ARG KUKGRADE_BUILD_PRE_RELEASE=""
ENV KUKGRADE_BUILD_COMMIT=$KUKGRADE_BUILD_COMMIT \
    KUKGRADE_BUILD_TIME=$KUKGRADE_BUILD_TIME \
    KUKGRADE_BUILD_PRE_RELEASE=$KUKGRADE_BUILD_PRE_RELEASE
WORKDIR /app/backend
# Starts as root only to hand /var/lib/kukgrade to the app's user, then runs the
# database and the app as that user (kukgrade/serve.py).
EXPOSE 6942
HEALTHCHECK --interval=30s --timeout=10s --start-period=90s --retries=3 \
    CMD ["python", "-m", "kukgrade.container_health"]
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["serve"]
