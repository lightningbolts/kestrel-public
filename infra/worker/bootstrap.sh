#!/usr/bin/env bash
# One-time worker server setup (decision 0007), as root, on Ubuntu 24.04 or Debian 12.
# Safe to run again: each step checks before it changes anything. It never writes a secret.
#
#   sudo bash bootstrap.sh --ci-key /path/to/worker_deploy_key.pub
#
# Run it from a copy of this file (scp or curl from the repository), because /srv/kestrel does not
# exist yet. Afterwards:
#   1. Add the printed read-only key as a deploy key on the GitHub repository, then run this
#      script again so it can clone.
#   2. Fill /etc/kestrel/worker.env (it is created empty, mode 600, with the key names only).
#   3. Set the GitHub secrets WORKER_SSH_HOST, WORKER_SSH_USER=kestrel, WORKER_SSH_KEY (the
#      private half of --ci-key), and WORKER_SSH_KNOWN_HOSTS (ssh-keyscan <host>).
set -euo pipefail

REPO_SSH="git@github.com:lightningbolts/kestrel.git"
USER_NAME=kestrel
# infra/docker-compose.worker.yml runs the scraper as 10001:10001 by default.
USER_ID=10001
ci_key=""

while [ $# -gt 0 ]; do
  case "$1" in
    --ci-key) ci_key="$2"; shift 2 ;;
    --repo) REPO_SSH="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root." >&2
  exit 1
fi

say() { printf '\n== %s\n' "$*"; }

say "Packages: git, flock, Docker with Compose, Postgres 17 client tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg git util-linux sudo cron
systemctl enable --now cron >/dev/null 2>&1 || true
install -m 0755 -d /etc/apt/keyrings
docker_repo() {
  # shellcheck disable=SC1091
  . /etc/os-release
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
}
if ! command -v docker >/dev/null; then
  docker_repo
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-compose-plugin
elif ! docker compose version >/dev/null 2>&1; then
  # deploy.sh needs `docker compose`; an existing Docker may lack the plugin.
  docker_repo
  apt-get install -y -q docker-compose-plugin
fi
# pg_dump must be at least the server's major version (decision 0011): the PGDG repository.
if ! command -v pg_dump >/dev/null || ! pg_dump --version | grep -q ' 17\.'; then
  # shellcheck disable=SC1091
  . /etc/os-release
  curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    | gpg --dearmor --yes -o /etc/apt/keyrings/pgdg.gpg
  echo "deb [signed-by=/etc/apt/keyrings/pgdg.gpg] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
    > /etc/apt/sources.list.d/pgdg.list
  apt-get update -q
  apt-get install -y -q postgresql-client-17
fi

# The text jobs read a scanned PDF with Tesseract (decision 0103).
apt-get install -y -q tesseract-ocr tesseract-ocr-eng

# The map tile jobs (K-27, decision 0082): tippecanoe builds the district tiles, and the pmtiles
# program cuts the United States out of the Protomaps basemap. pmtiles is a pinned release,
# checked against its SHA-256.
apt-get install -y -q tippecanoe
PMTILES_VERSION=1.31.2
case "$(dpkg --print-architecture)" in
  amd64) pmtiles_arch=x86_64 pmtiles_sha=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f ;;
  arm64) pmtiles_arch=arm64 pmtiles_sha=f8bd47e7ea866863489cad588fbaf2f31f42e5821f7a03f009b3769f05801cb1 ;;
  *) echo "no pmtiles release for $(dpkg --print-architecture)" >&2; exit 1 ;;
esac
if ! command -v pmtiles >/dev/null || ! pmtiles version 2>/dev/null | grep -q "$PMTILES_VERSION"; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/pmtiles.tar.gz" \
    "https://github.com/protomaps/go-pmtiles/releases/download/v${PMTILES_VERSION}/go-pmtiles_${PMTILES_VERSION}_Linux_${pmtiles_arch}.tar.gz"
  echo "$pmtiles_sha  $tmp/pmtiles.tar.gz" | sha256sum -c -
  tar -xzf "$tmp/pmtiles.tar.gz" -C "$tmp" pmtiles
  install -m 0755 "$tmp/pmtiles" /usr/local/bin/pmtiles
  rm -rf "$tmp"
fi

say "User $USER_NAME ($USER_ID), in the docker group"
if ! id "$USER_NAME" >/dev/null 2>&1; then
  groupadd --gid "$USER_ID" "$USER_NAME"
  useradd --uid "$USER_ID" --gid "$USER_ID" --create-home --shell /bin/bash "$USER_NAME"
fi
usermod -aG docker "$USER_NAME"
home="$(getent passwd "$USER_NAME" | cut -d: -f6)"
as_user() { sudo -u "$USER_NAME" -H bash -lc "$1"; }

say "uv for $USER_NAME"
if ! as_user 'command -v uv' >/dev/null 2>&1; then
  as_user 'curl -LsSf https://astral.sh/uv/install.sh | sh'
fi
# cron runs with a short PATH; make a user-local uv visible to it. A uv installed globally
# before this script is left alone.
if [ -x "$home/.local/bin/uv" ]; then
  ln -sf "$home/.local/bin/uv" /usr/local/bin/uv
fi

say "Directories"
install -d -o "$USER_NAME" -g "$USER_NAME" -m 755 /srv/kestrel /var/log/kestrel \
  /var/lib/kestrel /var/lib/kestrel/openstates /var/lib/kestrel/openstates-scrape
install -d -o root -g "$USER_NAME" -m 750 /etc/kestrel

say "/etc/kestrel/worker.env (names only, no values)"
if [ ! -e /etc/kestrel/worker.env ]; then
  cat > /etc/kestrel/worker.env <<'ENV'
# Worker server secrets (decision 0007). KEY=value lines, no quotes needed. Never commit this file.
KESTREL_ENV=production
DATABASE_URL=
KESTREL_INGEST_DATABASE_URL=
KESTREL_NORMALIZER_DATABASE_URL=
KESTREL_ML_DATABASE_URL=
KESTREL_SCRAPER_DATABASE_URL=
BACKUP_DATABASE_URL=
STAGING_DATABASE_URL=
STAGING_POSTGRES_PASSWORD=
KESTREL_BOT_DOMAIN=
SCRAPER_CONTACT_EMAIL=
R2_ACCOUNT_ID=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
R2_BUCKET=kestrel-raw
R2_BACKUP_BUCKET=kestrel-backups
R2_REPORTS_BUCKET=kestrel-reports
APP_URL=
EMAIL_DRIVER=resend
EMAIL_FROM=
RESEND_API_KEY=
ALERT_UNSUBSCRIBE_SECRET=
CACHE_PURGE_SECRET=
SLACK_DRIVER=webhook
SLACK_WEBHOOK_KEY=
SLACK_TEST_WEBHOOK_URLS=
SUMMARY_MODEL_API_KEY=
HEALTH_NTFY_URL=
HEALTH_NTFY_TOKEN=
HEALTH_DISCORD_WEBHOOK_URL=
HEALTH_ALERT_EMAIL_TO=
HEALTH_SLACK_WEBHOOK_URL=
HEALTH_ALERT_CHANNELS=
HEALTH_ALERT_DELIVERY=first
ENV
fi
chown "$USER_NAME:$USER_NAME" /etc/kestrel/worker.env
chmod 600 /etc/kestrel/worker.env

say "SSH: the CI deploy key, and a read-only key for cloning"
install -d -o "$USER_NAME" -g "$USER_NAME" -m 700 "$home/.ssh"
if [ -n "$ci_key" ]; then
  touch "$home/.ssh/authorized_keys"
  if ! grep -qxF "$(cat "$ci_key")" "$home/.ssh/authorized_keys"; then
    cat "$ci_key" >> "$home/.ssh/authorized_keys"
  fi
  chown "$USER_NAME:$USER_NAME" "$home/.ssh/authorized_keys"
  chmod 600 "$home/.ssh/authorized_keys"
fi
if [ ! -e "$home/.ssh/id_ed25519" ]; then
  as_user "ssh-keygen -t ed25519 -N '' -C 'kestrel-worker-readonly' -f ~/.ssh/id_ed25519 -q"
fi
# GitHub's published host key (https://api.github.com/meta, checked 2026-11-20), pinned rather
# than taken from ssh-keyscan, so a network attacker during setup cannot plant an impostor key.
as_user "echo 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl' >> ~/.ssh/known_hosts; sort -u -o ~/.ssh/known_hosts ~/.ssh/known_hosts"

say "Clone to /srv/kestrel"
if [ -d /srv/kestrel/.git ]; then
  echo "already cloned"
elif as_user "git ls-remote '$REPO_SSH' >/dev/null 2>&1"; then
  as_user "git clone '$REPO_SSH' /srv/kestrel"
else
  echo "GitHub refused the clone. Add this key as a read-only deploy key on the repository"
  echo "(Settings, Deploy keys), then run this script again:"
  echo
  cat "$home/.ssh/id_ed25519.pub"
  exit 0
fi

say "Done"
echo "Next: fill /etc/kestrel/worker.env, set the WORKER_SSH_* GitHub secrets, and merge to main."
echo "The deploy workflow then runs infra/worker/deploy.sh, which installs the cron table."
