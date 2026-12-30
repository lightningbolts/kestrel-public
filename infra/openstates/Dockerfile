# The Open States scraper image (K-06, docs/decisions/0014-k06-openstates-runner.md).
# openstates-scrapers is GPL-3.0 and lives only in this image (AGENTS.md rule 22). It writes
# only the os schema, as kestrel_scraper. Bump OPENSTATES_SCRAPERS_SHA deliberately, never to a
# branch name: a new commit is a new scraper.
FROM python:3.13-slim

ARG OPENSTATES_SCRAPERS_SHA=7760a72fa4c434c8e71532340252e58439bea75f

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    LANG=C.UTF-8 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_NO_CACHE=1 \
    PATH=/opt/venv/bin:$PATH

# Run-time tools some scrapers call as programs (decision 0043): mdbtools for New Mexico's
# Access database (mdb-export), poppler-utils for the PDF bills and roll calls of Florida, Iowa,
# Illinois, Kentucky, Louisiana, Massachusetts, Maryland, Missouri, Mississippi, Nevada, South
# Carolina, and West Virginia (pdftotext, pdftohtml). The build fails if one is missing.
RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      ca-certificates libpq5 mdbtools poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && command -v mdb-export pdftotext pdftohtml
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/

# The scrapers at one pinned commit, without .git.
ADD --keep-git-dir=false \
    https://github.com/openstates/openstates-scrapers.git#${OPENSTATES_SCRAPERS_SHA} \
    /opt/openstates/openstates/
WORKDIR /opt/openstates/openstates
# Upstream's lock file. Build tools only for packages that ship no wheel, removed after.
RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      build-essential libpq-dev \
    && uv sync --frozen --no-dev \
    && apt-get purge -y -qq build-essential libpq-dev \
    && apt-get autoremove -y -qq \
    && rm -rf /var/lib/apt/lists/*

# Kestrel's patches to the scrapers, inside this image only (decision 0045): each must apply
# exactly (no fuzz, never twice), or the build fails.
COPY patches/ /opt/kestrel/patches/
RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends patch \
    && for p in /opt/kestrel/patches/*.patch; do \
         patch -p1 --forward --fuzz=0 --no-backup-if-mismatch -i "$p" || exit 1; \
       done \
    && apt-get purge -y -qq patch \
    && apt-get autoremove -y -qq \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONPATH=/opt/openstates/openstates/scrapers \
    OPENSSL_CONF=/opt/openstates/openstates/openssl.cnf \
    PGOPTIONS="-c search_path=os"

# The patched Michigan vote scraper on recorded journals (K-301, decision 0376): the build fails
# when a roll call's names or counts differ from tests/mi_votes/expected.json. Never calls the
# site. The check and its fixtures leave the image after.
COPY tests/ /opt/kestrel/tests/
RUN python /opt/kestrel/tests/check_mi_votes.py && rm -rf /opt/kestrel/tests

ARG KESTREL_VERSION=0.0.0
ENV KESTREL_VERSION=$KESTREL_VERSION
COPY kestrel_os_update.py kestrel_robots.py entrypoint.sh /opt/kestrel/
RUN useradd --system --uid 10001 --home-dir /var/lib/kestrel/openstates kestrel \
    && mkdir -p /var/lib/kestrel/openstates \
    && chown kestrel /var/lib/kestrel/openstates
USER kestrel
WORKDIR /var/lib/kestrel/openstates
ENTRYPOINT ["/bin/bash", "/opt/kestrel/entrypoint.sh"]
