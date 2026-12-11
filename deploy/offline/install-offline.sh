#!/bin/bash
# Installs Samba Sync Manager from the offline bundle on Debian 13 (amd64)
# without network access. Run as root from the unpacked bundle:
#
#   ./install-offline.sh --user ADMIN [--target DIR] [--conf PATH] [--move-state] [--enable-timer]
#
#   --user ADMIN     account that may use the desktop interface (required)
#   --target DIR     installation directory (default /opt/sync-azure)
#   --conf, --move-state, --enable-timer
#                    passed on to deploy/install.sh, see there
#
# An existing installation directory is moved aside to DIR.bak-YYYYmmdd-HHMMSS.
# Configuration, certificates, state database and log live outside of it.
set -euo pipefail

BUNDLE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TARGET=/opt/sync-azure
PASS=()
USER_GIVEN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --target) TARGET="${2:?--target needs a directory}"; shift 2 ;;
        --user) PASS+=("$1" "${2:?--user needs an account}"); USER_GIVEN=1; shift 2 ;;
        --conf) PASS+=("$1" "${2:?--conf needs a path}"); shift 2 ;;
        --move-state|--enable-timer) PASS+=("$1"); shift ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 64 ;;
    esac
done

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root."
[ "$USER_GIVEN" -eq 1 ] || die "--user ADMIN is required."
. /etc/os-release
[ "${ID:-}" = debian ] && [ "${VERSION_ID:-}" = 13 ] || die "This bundle is built for Debian 13 (found: ${PRETTY_NAME:-unknown})."
[ "$(dpkg --print-architecture)" = amd64 ] || die "This bundle is built for amd64."
[ -f "$BUNDLE/packages/Packages" ] && [ -d "$BUNDLE/sync-azure" ] || die "Bundle is incomplete. Unpack the whole archive."

if [ -f "$BUNDLE/SHA256SUMS" ]; then
    say "Checking bundle integrity"
    (cd "$BUNDLE" && sha256sum --quiet -c SHA256SUMS) || die "Checksum mismatch. Download the bundle again."
fi

say "Installing Debian packages from the bundle"
APTDIR=$(mktemp -d)
trap 'rm -rf "$APTDIR"' EXIT
mkdir -p "$APTDIR/lists/partial"
echo "deb [trusted=yes] file:$BUNDLE/packages ./" > "$APTDIR/offline.list"
APT=(-o "Dir::Etc::SourceList=$APTDIR/offline.list" -o "Dir::Etc::SourceParts=$APTDIR/none"
     -o "Dir::State::Lists=$APTDIR/lists" -o "Dir::Cache::pkgcache=" -o "Dir::Cache::srcpkgcache="
     -o "APT::Sandbox::User=root")
apt-get "${APT[@]}" update
DEBIAN_FRONTEND=noninteractive apt-get "${APT[@]}" install -y --no-install-recommends $(cat "$BUNDLE/packages/REQUIRED")

say "Copying program files to $TARGET"
if [ -e "$TARGET" ]; then
    BACKUP="$TARGET.bak-$(date +%Y%m%d-%H%M%S)"
    mv "$TARGET" "$BACKUP"
    echo "Previous installation moved to $BACKUP"
fi
cp -a "$BUNDLE/sync-azure" "$TARGET"
chown -R root:root "$TARGET"
chmod -R go-w "$TARGET"

say "Running the setup"
"$TARGET/deploy/install.sh" --skip-packages "${PASS[@]}"
