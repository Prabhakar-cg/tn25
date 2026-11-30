#!/usr/bin/env bash
# Tn25 server install for a Raspberry Pi (Raspberry Pi OS 64-bit) or any Debian/Ubuntu machine.
#
#   git clone https://github.com/Prabhakar-cg/tn25.git && cd tn25
#   sudo ./deploy/setup.sh
#
# Safe to run again: it updates the app in place, keeps the database, secrets and backups.
# Options (environment variables):
#   TN25_HOSTNAMES   space-separated names Caddy serves (default: "<hostname>.local localhost")
#   TN25_BACKUP_DIR  where nightly backups go (default: /var/backups/tn25), e.g. a USB drive
set -euo pipefail

UV_VERSION="0.11.32"
declare -A UV_SHA256=(
  [aarch64]="4d4fa08d95b06642e5800df6a22bd71455f23f988269e18da2847971d8c0bf31"
  [x86_64]="aab924fd522efd06f1c5f3b93a243864fc453132c94b2dc49f1371b528a4b967"
)
PYTHON_VERSION="3.12"

APP_USER="tn25"
BASE="/opt/tn25"
APP_DIR="$BASE/app"
VAR_DIR="$BASE/var"
ENV_DIR="/etc/tn25"
ENV_FILE="$ENV_DIR/tn25.env"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run with sudo: sudo ./deploy/setup.sh"
[[ -f "$REPO_DIR/server/manage.py" ]] || die "run from a clone of the tn25 repository"
command -v apt-get >/dev/null || die "this script supports Debian, Raspberry Pi OS and Ubuntu"

ARCH="$(uname -m)"
[[ -n "${UV_SHA256[$ARCH]:-}" ]] || die "unsupported CPU architecture: $ARCH (need aarch64 or x86_64)"

HOST_SHORT="$(hostname -s)"
TN25_HOSTNAMES="${TN25_HOSTNAMES:-$HOST_SHORT.local localhost}"
# An explicit TN25_BACKUP_DIR wins; otherwise keep what an earlier install chose.
if [[ -z "${TN25_BACKUP_DIR:-}" && -f "$ENV_FILE" ]]; then
  TN25_BACKUP_DIR="$(sed -n 's/^TN25_BACKUP_DIR=//p' "$ENV_FILE")"
fi
TN25_BACKUP_DIR="${TN25_BACKUP_DIR:-/var/backups/tn25}"

log "Checking internet access"
if ! command -v curl >/dev/null; then
  apt-get update -qq || die "could not reach the package servers"
  apt-get install -y -qq curl ca-certificates >/dev/null || die "could not install curl"
fi
# A single small project page: the full /simple/ index is about 50 MB and times out on slow
# links (measured on a Pi: 12 MB in 15 s), while /simple/pip/ answers in well under a second.
curl -fsS --max-time 15 -o /dev/null https://pypi.org/simple/pip/ || die "no internet access (needed to download packages)"

log "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq postgresql redis-server caddy curl ca-certificates rsync openssl >/dev/null

log "Installing uv $UV_VERSION (checksum verified)"
if ! command -v uv >/dev/null || [[ "$(uv --version | awk '{print $2}')" != "$UV_VERSION" ]]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf -- "$tmp"' EXIT
  tarball="uv-$ARCH-unknown-linux-gnu.tar.gz"
  curl -fsSL -o "$tmp/$tarball" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$tarball"
  echo "${UV_SHA256[$ARCH]}  $tmp/$tarball" | sha256sum --check --quiet || die "uv download checksum mismatch"
  tar -xzf "$tmp/$tarball" -C "$tmp"
  install -m 0755 "$tmp/uv-$ARCH-unknown-linux-gnu/uv" "$tmp/uv-$ARCH-unknown-linux-gnu/uvx" /usr/local/bin/
fi

log "Creating service user and folders"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$BASE" --shell /usr/sbin/nologin "$APP_USER"
install -d -o "$APP_USER" -g "$APP_USER" -m 0750 "$BASE" "$APP_DIR" "$VAR_DIR" "$VAR_DIR/static"
install -d -o root -g "$APP_USER" -m 0750 "$ENV_DIR"
install -d -o postgres -g postgres -m 0750 "$TN25_BACKUP_DIR"
# Outside $BASE (0750, tn25 only) so the postgres user that runs backups can execute it.
install -m 0755 "$REPO_DIR/deploy/backup.sh" /usr/local/sbin/tn25-backup

log "Copying application code"
rsync -a --delete --exclude '.venv' --exclude 'var' --exclude '.env' --exclude '__pycache__' \
  "$REPO_DIR/server/" "$APP_DIR/"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

log "Installing Python $PYTHON_VERSION and dependencies"
as_app() { sudo -u "$APP_USER" -H env UV_CACHE_DIR="$BASE/.cache/uv" UV_PYTHON_INSTALL_DIR="$BASE/python" "$@"; }
as_app bash -c "cd '$APP_DIR' && uv python install '$PYTHON_VERSION' && uv sync --frozen --no-dev --extra server"

log "Preparing PostgreSQL"
systemctl enable --now postgresql redis-server >/dev/null
if [[ ! -f "$ENV_FILE" ]]; then
  db_password="$(openssl rand -hex 24)"
  secret_key="$(openssl rand -base64 48 | tr -d '\n')"
  hosts_csv="$(echo "$TN25_HOSTNAMES" | tr ' ' ',')"
  origins_csv="$(for h in $TN25_HOSTNAMES; do printf 'https://%s,' "$h"; done | sed 's/,$//')"
  umask 027
  cat >"$ENV_FILE" <<EOF
TN25_MODE=server
DJANGO_DEBUG=false
DJANGO_SECRET_KEY=$secret_key
DJANGO_ALLOWED_HOSTS=$hosts_csv
DJANGO_CSRF_TRUSTED_ORIGINS=$origins_csv
DATABASE_URL=postgres://tn25:$db_password@localhost:5432/tn25
REDIS_URL=redis://localhost:6379/0
TN25_DATA_DIR=$VAR_DIR
TN25_STATIC_ROOT=$VAR_DIR/static
TN25_BACKUP_DIR=$TN25_BACKUP_DIR
TN25_BACKUP_KEEP_DAYS=30
EOF
  chown root:"$APP_USER" "$ENV_FILE"
  chmod 0640 "$ENV_FILE"
else
  echo "Keeping existing settings in $ENV_FILE"
  db_password="$(sed -n 's#^DATABASE_URL=postgres://tn25:\([^@]*\)@.*#\1#p' "$ENV_FILE")"
  [[ -n "$db_password" ]] || die "could not read the database password from $ENV_FILE"
  if ! grep -Fqx "TN25_BACKUP_DIR=$TN25_BACKUP_DIR" "$ENV_FILE"; then
    sed -i "s#^TN25_BACKUP_DIR=.*#TN25_BACKUP_DIR=$TN25_BACKUP_DIR#" "$ENV_FILE"
    echo "Backups now go to $TN25_BACKUP_DIR"
  fi
fi
# Every run: make sure the role and database exist, so a half-finished install recovers.
sudo -u postgres psql -q -v ON_ERROR_STOP=1 -v pw="$db_password" <<'SQL'
SELECT 'CREATE ROLE tn25 LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tn25')\gexec
ALTER ROLE tn25 WITH LOGIN PASSWORD :'pw';
SELECT 'CREATE DATABASE tn25 OWNER tn25' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'tn25')\gexec
SQL

log "Running database migrations and collecting static files"
as_app bash -c "set -a; . '$ENV_FILE'; set +a; cd '$APP_DIR' && .venv/bin/python manage.py migrate --noinput && .venv/bin/python manage.py collectstatic --noinput -v 0"

log "Installing services"
install -m 0644 "$REPO_DIR"/deploy/systemd/tn25-*.service "$REPO_DIR"/deploy/systemd/tn25-*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now tn25-web tn25-worker tn25-beat tn25-backup.timer >/dev/null
systemctl restart tn25-web tn25-worker tn25-beat

log "Configuring Caddy (HTTPS with its own local certificate)"
{
  echo "# Managed by tn25 deploy/setup.sh"
  echo "$TN25_HOSTNAMES {"
  echo "    tls internal"
  echo "    handle_path /static/* {"
  echo "        root * $VAR_DIR/static"
  echo "        file_server"
  echo "    }"
  echo "    reverse_proxy 127.0.0.1:8000"
  echo "}"
} >/etc/caddy/Caddyfile
usermod -aG "$APP_USER" caddy
systemctl enable caddy >/dev/null
systemctl restart caddy

# Counters pin Caddy's local root certificate at pairing (plan decision 3). Publish a copy the
# app can read and tell the app where it is; restart the web service only if that changed.
CADDY_CA="/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
SERVER_CA="$ENV_DIR/server-ca.crt"
publish_ca() {
  local changed=0
  if [[ ! -f "$CADDY_CA" ]]; then
    echo "Caddy's local certificate is not there yet; counters cannot pair until it is: $CADDY_CA"
    return
  fi
  if ! cmp -s "$CADDY_CA" "$SERVER_CA"; then
    install -m 0644 -o root -g "$APP_USER" "$CADDY_CA" "$SERVER_CA"
    changed=1
  fi
  if ! grep -Fqx "TN25_SERVER_CA_FILE=$SERVER_CA" "$ENV_FILE"; then
    sed -i '/^TN25_SERVER_CA_FILE=/d' "$ENV_FILE"
    echo "TN25_SERVER_CA_FILE=$SERVER_CA" >>"$ENV_FILE"
    changed=1
  fi
  if [[ $changed -eq 1 ]]; then
    systemctl restart tn25-web
    echo "Server certificate published for counter pairing: $SERVER_CA"
  fi
  echo "Certificate fingerprint (also shown on the owner's pairing page): $(
    openssl x509 -in "$SERVER_CA" -outform DER | sha256sum | cut -c1-12 | tr '[:lower:]' '[:upper:]' | sed 's/..../&-/g; s/-$//'
  )"
}

log "Checking health"
first_host="${TN25_HOSTNAMES%% *}"
for _ in $(seq 1 30); do
  if body="$(curl -fsS --insecure --resolve "$first_host:443:127.0.0.1" "https://$first_host/healthz" 2>/dev/null)"; then
    echo "$body"
    publish_ca
    log "Tn25 server is running at https://$first_host/"
    echo "Owner pages: https://$first_host/owner/"
    manage="sudo -u $APP_USER bash -c 'set -a; . $ENV_FILE; set +a; cd $APP_DIR && .venv/bin/python manage.py \"\$@\"' tn25"
    echo "Create the first owner login with:"
    echo "  $manage createsuperuser"
    echo "Or, to try things out, a demo hotel with its own login (put the password in quotes):"
    echo "  $manage load_demo_hotel --email demo@example.com --password 'a long password'"
    exit 0
  fi
  sleep 2
done
systemctl --no-pager status tn25-web caddy || true
die "health check failed; see: journalctl -u tn25-web -u caddy"
