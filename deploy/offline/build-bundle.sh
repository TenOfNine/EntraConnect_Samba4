#!/bin/bash
# Builds the offline installation bundle for Debian 13 (amd64).
# Needs: mmdebstrap, dpkg-dev, git, network access to deb.debian.org, root.
#
#   deploy/offline/build-bundle.sh OUTPUT_DIR [KEYRING]
#
# KEYRING is a Debian archive keyring that contains the Debian 13 keys
# (default /usr/share/keyrings/debian-archive-keyring.gpg). It must be
# readable by the user _apt.
set -euo pipefail

OUT="${1:?usage: build-bundle.sh OUTPUT_DIR [KEYRING]}"
[ "$(id -u)" -eq 0 ] || { echo "Run as root." >&2; exit 1; }
for tool in mmdebstrap dpkg-scanpackages git; do
    command -v "$tool" >/dev/null || { echo "$tool is missing: apt install mmdebstrap dpkg-dev git" >&2; exit 1; }
done
KEYRING="${2:-/usr/share/keyrings/debian-archive-keyring.gpg}"
[ -r "$KEYRING" ] || { echo "Keyring $KEYRING not found: apt install debian-archive-keyring" >&2; exit 1; }
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
REQUIRED="python3-samba python3-ldb python3-peewee python3-passlib python3-xmltodict
python3-requests python3-msal python3-cryptography python3-jwt pkexec logrotate
python3-pyside6.qtcore python3-pyside6.qtgui python3-pyside6.qtwidgets"

COMMIT=$(git -C "$PROJECT_DIR" rev-parse --short HEAD)
NAME="samba-sync-manager-offline-$(date +%Y%m%d)-$COMMIT"
WORK=$(mktemp -d /var/tmp/ssm-bundle.XXXXXX)
chmod 755 "$WORK"
trap 'rm -rf "$WORK"' EXIT
DIR="$WORK/$NAME"
mkdir -p "$DIR/packages"

# Complete dependency closure, starting from an empty system: a target whose
# base packages are older than the ones here gets them updated from the bundle.
mmdebstrap --mode=root --variant=apt --keyring="$KEYRING" \
    --aptopt='APT::Install-Recommends "false"' \
    --include="$(echo $REQUIRED | tr ' ' ,)" \
    --skip=download/empty \
    --customize-hook="sync-out /var/cache/apt/archives $DIR/packages" \
    trixie "$WORK/root.tar" \
    "deb [signed-by=$KEYRING] http://deb.debian.org/debian trixie main" \
    "deb [signed-by=$KEYRING] http://deb.debian.org/debian trixie-updates main" \
    "deb [signed-by=$KEYRING] http://deb.debian.org/debian-security trixie-security main"
rm -rf "$DIR/packages/partial" "$DIR/packages/lock" "$WORK/root.tar"
(cd "$DIR/packages" && dpkg-scanpackages --multiversion . /dev/null > Packages 2>/dev/null)
echo $REQUIRED | tr ' ' '\n' > "$DIR/packages/REQUIRED"

# Program files with submodules, without git metadata.
git -C "$PROJECT_DIR" submodule update --init --recursive
mkdir "$DIR/sync-azure"
git -C "$PROJECT_DIR" ls-files -z --recurse-submodules | \
    (cd "$PROJECT_DIR" && xargs -0 cp --parents -t "$DIR/sync-azure")
git -C "$PROJECT_DIR" log -1 --format='%H %cI' > "$DIR/sync-azure/VERSION"

cp "$PROJECT_DIR/deploy/offline/install-offline.sh" "$DIR/"
chmod 755 "$DIR/install-offline.sh"
(cd "$DIR" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)

mkdir -p "$OUT"
tar -C "$WORK" -czf "$OUT/$NAME.tar.gz" "$NAME"
(cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
echo "$OUT/$NAME.tar.gz"
