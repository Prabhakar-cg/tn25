#!/usr/bin/env bash
# Update a Tn25 server to the latest code of a branch, after a database backup.
#
#   sudo ./deploy/update.sh            # the branch already checked out
#   sudo ./deploy/update.sh develop    # switch to (and update) another branch
#
# Steps: back up PostgreSQL, fetch and fast-forward the clone, then re-run setup.sh, which
# migrates, restarts the services and checks /healthz. Settings and data are kept.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="/etc/tn25/tn25.env"

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run with sudo: sudo ./deploy/update.sh [branch]"
[[ -d "$REPO_DIR/.git" ]] || die "run from a git clone of the tn25 repository"

# git runs as the person who owns the clone, so root never writes into it.
owner="$(stat -c %U "$REPO_DIR")"
as_owner_git() { sudo -u "$owner" -H git -C "$REPO_DIR" "$@"; }

current="$(as_owner_git rev-parse --abbrev-ref HEAD)"
branch="${1:-$current}"
[[ "$branch" != "HEAD" ]] || die "the clone is not on a branch; name one: sudo ./deploy/update.sh develop"
git check-ref-format --branch "$branch" >/dev/null || die "not a valid branch name: $branch"

if [[ -n "$(as_owner_git status --porcelain --untracked-files=no)" ]]; then
  die "the clone has local changes; commit or undo them first (git status)"
fi

if [[ -f "$ENV_FILE" ]]; then
  # An installed server always gets a backup first; if that is not possible, stop here.
  log "Backing up the database before the update"
  systemctl is-active --quiet postgresql || systemctl start postgresql \
    || die "PostgreSQL is not running and would not start; not updating without a backup"
  backup_dir="$(sed -n 's/^TN25_BACKUP_DIR=//p' "$ENV_FILE")"
  sudo -u postgres env TN25_BACKUP_DIR="${backup_dir:-/var/backups/tn25}" /usr/local/sbin/tn25-backup \
    || die "the backup failed; not updating"
else
  echo "No installed server found yet (no $ENV_FILE); skipping the backup."
fi

log "Fetching $branch"
before="$(as_owner_git rev-parse --short HEAD)"
as_owner_git fetch --prune origin "$branch"
if [[ "$branch" != "$current" ]]; then
  as_owner_git checkout "$branch" 2>/dev/null || as_owner_git checkout -b "$branch" --track "origin/$branch"
fi
as_owner_git merge --ff-only "origin/$branch" || die "local $branch has commits that are not on GitHub; not updating"
after="$(as_owner_git rev-parse --short HEAD)"
echo "Code: $before -> $after ($branch)"

log "Installing the new version"
exec "$REPO_DIR/deploy/setup.sh"
