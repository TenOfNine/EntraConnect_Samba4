#!/bin/bash
# Sets up scheduled runs and the desktop interface on a Debian 13 host. Run as root:
#
#   deploy/install.sh --user ADMIN [--conf PATH] [--move-state] [--enable-timer] [--skip-packages]
#
#   --user ADMIN     account that uses the interface; added to the group entrasync
#   --conf PATH      configuration (default /etc/azureconf/azure.conf); must exist
#   --move-state     move the state database from /root to /var/lib/entra-sync and
#                    point dbpath there, so the interface can read it
#   --enable-timer   enable and start entra-sync.timer (runs every 30 minutes).
#                    Leave it out until the old host no longer synchronizes.
#   --skip-packages  do not install Debian packages
#
# Safe to run again; it overwrites only the files it installs.
set -euo pipefail

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONF=/etc/azureconf/azure.conf
ADMIN=${SUDO_USER:-}
MOVE_STATE=0
ENABLE_TIMER=0
PACKAGES=1
GROUP=entrasync
STATE_DIR=/var/lib/entra-sync

while [ $# -gt 0 ]; do
    case "$1" in
        --user) ADMIN=$2; shift 2 ;;
        --conf) CONF=$2; shift 2 ;;
        --move-state) MOVE_STATE=1; shift ;;
        --enable-timer) ENABLE_TIMER=1; shift ;;
        --skip-packages) PACKAGES=0; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
done

say()  { printf '\n== %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; WARNINGS=$((WARNINGS + 1)); }
WARNINGS=0
OTHER_SCHEDULER=0

[ "$(id -u)" -eq 0 ] || { echo "Run as root." >&2; exit 1; }
[ -n "$ADMIN" ] || { echo "Give the account that uses the interface with --user." >&2; exit 64; }
id "$ADMIN" >/dev/null 2>&1 || { echo "No such user: $ADMIN" >&2; exit 1; }
[ -f "$CONF" ] || { echo "$CONF does not exist. Copy your azure.conf there first (see README)." >&2; exit 1; }

PY=/usr/bin/python3
if [ -x "$PROJECT_DIR/.venv/bin/python3" ]; then PY="$PROJECT_DIR/.venv/bin/python3"; fi
conf_get() {  # conf_get logfile|dbpath|lockfile
    PYTHONPATH="$PROJECT_DIR" "$PY" -c 'import sys
from ui.core import config
print(config.paths_from_config(config.ConfigDocument.load(sys.argv[1]))[sys.argv[2]])' "$CONF" "$1"
}

if [ "$PACKAGES" -eq 1 ]; then
    say "Installing Debian packages"
    apt-get install -y python3-samba python3-ldb python3-peewee python3-passlib python3-xmltodict \
        python3-requests python3-msal python3-cryptography python3-jwt pkexec logrotate
    if ! apt-get install -y python3-pyside6.qtcore python3-pyside6.qtgui python3-pyside6.qtwidgets; then
        warn "PySide6 is not available as a Debian package here. Install it into the virtual environment:
  python3 -m venv --system-site-packages $PROJECT_DIR/.venv
  $PROJECT_DIR/.venv/bin/python -m pip install PySide6-Essentials"
    fi
fi

if [ ! -f "$PROJECT_DIR/AADInternals_python/AADInternals.py" ] || \
   [ ! -d "$PROJECT_DIR/AADInternals_python/python_wcfbin/wcf" ]; then
    warn "Submodules are missing. Run: git -C $PROJECT_DIR submodule update --init --recursive"
fi

say "Group $GROUP and user $ADMIN"
getent group "$GROUP" >/dev/null || groupadd --system "$GROUP"
usermod -aG "$GROUP" "$ADMIN"

say "Permissions of the configuration"
chgrp "$GROUP" "$(dirname "$CONF")" "$CONF"
chmod 750 "$(dirname "$CONF")"
chmod 640 "$CONF"

DBPATH=$(conf_get dbpath)
if [ "$MOVE_STATE" -eq 1 ] && [ "$(dirname "$DBPATH")" != "$STATE_DIR" ]; then
    say "Moving the state database to $STATE_DIR"
    if [ -f "$(conf_get lockfile)" ] && ! flock -n "$(conf_get lockfile)" true; then
        echo "A synchronization is running. Try again when it has finished." >&2; exit 1
    fi
    install -d -o root -g "$GROUP" -m 2750 "$STATE_DIR"
    NEW_DB="$STATE_DIR/$(basename "$DBPATH")"
    if [ -f "$DBPATH" ]; then mv "$DBPATH" "$NEW_DB"; fi
    rm -f "$DBPATH.lock"
    PYTHONPATH="$PROJECT_DIR" "$PY" -c 'import sys
from ui.core import config
doc = config.ConfigDocument.load(sys.argv[1])
doc.set("dbpath", sys.argv[2])
if doc.has("lockfile"):
    doc.unset("lockfile")
print("backup:", doc.save())' "$CONF" "$NEW_DB"
    DBPATH=$NEW_DB
fi
if [ "$(dirname "$DBPATH")" = "$STATE_DIR" ]; then
    install -d -o root -g "$GROUP" -m 2750 "$STATE_DIR"
    if [ -f "$DBPATH" ]; then chgrp "$GROUP" "$DBPATH"; chmod 640 "$DBPATH"; fi
fi

LOGFILE=$(conf_get logfile)
say "Log file $LOGFILE"
touch "$LOGFILE"
chgrp "$GROUP" "$LOGFILE"
chmod 640 "$LOGFILE"
sed "s|@LOGFILE@|$LOGFILE|" "$PROJECT_DIR/deploy/logrotate" > /etc/logrotate.d/entra-sync

say "systemd units, polkit rule and menu entry"
for unit in entra-sync@.service entra-sync.timer; do
    sed "s|@PROJECT_DIR@|$PROJECT_DIR|g" "$PROJECT_DIR/deploy/$unit" > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
install -d -m 755 /etc/polkit-1/rules.d
install -m 644 "$PROJECT_DIR/deploy/50-entra-sync.rules" /etc/polkit-1/rules.d/50-entra-sync.rules
sed "s|@PROJECT_DIR@|$PROJECT_DIR|g" "$PROJECT_DIR/deploy/samba-sync-manager.desktop" \
    > /usr/share/applications/samba-sync-manager.desktop
chmod +x "$PROJECT_DIR/run_sync.sh" "$PROJECT_DIR/run_ui.sh" "$PROJECT_DIR/deploy/run_unit.sh"

if grep -rqs "run_sync" /etc/crontab /etc/cron.d /var/spool/cron/crontabs 2>/dev/null; then
    OTHER_SCHEDULER=1
    warn "A cron job still starts run_sync. Remove it, or runs are started twice:
$(grep -rls "run_sync" /etc/crontab /etc/cron.d /var/spool/cron/crontabs)"
fi
for unit_file in $(grep -ls "run_sync" /etc/systemd/system/*.service /lib/systemd/system/*.service 2>/dev/null || true); do
    case "$(basename "$unit_file")" in entra-sync@.service) continue ;; esac
    OTHER_SCHEDULER=1
    warn "$unit_file also starts run_sync. Disable it: systemctl disable --now $(basename "$unit_file")"
done

say "Checking what $ADMIN can read"
for f in "$CONF" "$LOGFILE" "$DBPATH"; do
    if [ ! -e "$f" ]; then
        echo "  $f: does not exist yet (created by the first run)"
    elif runuser -u "$ADMIN" -- test -r "$f"; then
        echo "  $f: readable"
    else
        warn "$ADMIN cannot read $f.$( [ "$f" = "$DBPATH" ] && echo " Run again with --move-state.")"
    fi
done

if [ "$ENABLE_TIMER" -eq 1 ] && [ "$OTHER_SCHEDULER" -eq 1 ]; then
    say "Scheduled runs are NOT enabled: something else still starts run_sync (see above)."
    echo "  Remove it, then: systemctl enable --now entra-sync.timer"
elif [ "$ENABLE_TIMER" -eq 1 ]; then
    say "Enabling scheduled runs"
    systemctl enable --now entra-sync.timer
    systemctl list-timers entra-sync.timer --no-pager
elif systemctl is-enabled --quiet entra-sync.timer 2>/dev/null; then
    say "Scheduled runs stay enabled (entra-sync.timer)."
else
    say "Scheduled runs are not enabled yet. When the old host no longer synchronizes:"
    echo "  systemctl enable --now entra-sync.timer"
fi

say "Done with $WARNINGS warning(s)"
echo "$ADMIN must log out and in again for the group $GROUP to take effect."
echo "Start the interface from the menu (Samba Sync Manager) or with $PROJECT_DIR/run_ui.sh"
