#!/usr/bin/env bash
# Writes the Open States scrapers' API keys on the worker server (decision 0045). The deploy
# workflow pipes the production environment's secrets in on stdin, one NAME=value line each:
#   printf 'DC_API_KEY=%s\n...' ... | ssh worker 'cd /srv/kestrel && infra/worker/openstates-keys.sh'
# Keys never travel on a command line, and nothing here prints a value.
#
# The file (OPENSTATES_KEYS_FILE, default /var/lib/kestrel/openstates-keys.env) is rewritten in full,
# mode 600, with one VAR=value line per key that has a value, under the variable the pinned
# scraper reads. A secret that is missing or empty writes nothing, so its state is skipped
# (infra/openstates/scheduled-all.sh). Only the scraper container reads the file
# (infra/docker-compose.worker.yml); Kestrel's own services never load it.
#
#   GitHub secret      scraper variable   state
#   DC_API_KEY         DC_API_KEY         dc
#   INDIANA_API_KEY    INDIANA_API_KEY    in
#   NEW_YORK_API_KEY   NEW_YORK_API_KEY   ny
#   VIRGINIA_API_KEY   VA_API_KEY         va
#
# The Arizona Legislature's legservice login (decision 0540) is a user ID and a password, read
# by Kestrel's own Arizona adapter (kestrel_ingest.adapters.az_legservice), never by a scraper. A
# password may hold any character, so both are written base64-encoded, under NAME_B64:
#
#   ARIZONA_API_USER       ARIZONA_API_USER_B64
#   ARIZONA_API_PASSWORD   ARIZONA_API_PASSWORD_B64
#
# The deploy user owns /var/lib/kestrel (infra/worker/bootstrap.sh), so the file needs no root
# step. Exit 3: the file cannot be written.
set -euo pipefail
set +x
umask 077
file="${OPENSTATES_KEYS_FILE:-/var/lib/kestrel/openstates-keys.env}"

scraper_var() {
  case "$1" in
    DC_API_KEY) echo DC_API_KEY ;;
    INDIANA_API_KEY) echo INDIANA_API_KEY ;;
    NEW_YORK_API_KEY) echo NEW_YORK_API_KEY ;;
    VIRGINIA_API_KEY) echo VA_API_KEY ;;
    ARIZONA_API_USER) echo ARIZONA_API_USER_B64 ;;
    ARIZONA_API_PASSWORD) echo ARIZONA_API_PASSWORD_B64 ;;
    *) return 1 ;;
  esac
}

out="" written=""
while IFS= read -r line || [ -n "$line" ]; do
  [ -n "$line" ] || continue
  name="${line%%=*}"
  value="${line#*=}"
  if [ "$name" = "$line" ] || ! var="$(scraper_var "$name")"; then
    # Never echo the line: it may be a value.
    echo "openstates-keys: ignored a line that is not one of the secret names" >&2
    continue
  fi
  if [ -z "$value" ]; then
    echo "openstates-keys: $name is not set; $var not written"
    continue
  fi
  # A base64 variable takes any value, encoded, so the file holds plain characters only.
  if [[ "$var" == *_B64 ]]; then
    value="$(printf '%s' "$value" | base64 | tr -d '\n')"
  fi
  # Docker reads the file without quoting and expands \$ in it, so take plain key characters only.
  if ! [[ "$value" =~ ^[A-Za-z0-9._~+/=-]+$ ]]; then
    echo "openstates-keys: $name has characters a key should not have; $var not written" >&2
    continue
  fi
  out+="$var=$value"$'\n'
  written+=" $var"
done

if [ -e "$file" ] && { [ ! -f "$file" ] || [ -L "$file" ]; }; then
  echo "openstates-keys: $file is not a regular file" >&2
  exit 3
fi
if { [ -e "$file" ] && [ ! -w "$file" ]; } || { [ ! -e "$file" ] && [ ! -w "$(dirname "$file")" ]; }; then
  echo "openstates-keys: cannot write $file; its directory must belong to $(id -un)" >&2
  exit 3
fi
# Tighten the mode before any key goes in.
touch "$file"
chmod 600 "$file"
printf '%s' "$out" > "$file"
echo "openstates-keys: wrote $file with:${written:- no keys}"
