#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    cat <<EOF
Usage: $(basename "$0") [no arguments]
Builds the claude-usage .deb package and writes it to dist/.
EOF
    exit 0
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(grep '^Version:' "$REPO_DIR/packaging/control" | awk '{print $2}')"
DEB_NAME="claude-usage_${VERSION}_all.deb"
BUILD_DIR="$(mktemp -d)"

trap 'rm -rf "$BUILD_DIR"' EXIT

echo "Building $DEB_NAME..."

PKG="$BUILD_DIR/claude-usage"

# Directory structure
mkdir -p \
    "$PKG/DEBIAN" \
    "$PKG/usr/share/gnome-shell/extensions/claude-usage@indri.studio" \
    "$PKG/usr/share/plasma/plasmoids/org.indri.claude-usage" \
    "$PKG/usr/share/claude-usage" \
    "$PKG/usr/share/applications" \
    "$PKG/usr/share/pixmaps" \
    "$PKG/usr/share/icons/hicolor/64x64/apps" \
    "$PKG/usr/lib/systemd/user" \
    "$PKG/usr/bin"

# JS-1 (pass-18, post-pass-21): regenerate _defaults.js from the gschema XML
# before copying so the .deb always ships a current artifact (CI's
# lint-js-defaults catches drift in the checked-in copy too).
python3 "$REPO_DIR/scripts/gen-js-defaults.py"
# GNOME extension. PKG-1 (pass-29): rsync with --exclude=test/ so the dev-only
# format.test.js fixture doesn't ship in the release artifact — the chrome copy
# below already does this; the old `cp -r` shipped it. Mirrors install.sh, which
# copies the GNOME files individually and omits test/.
rsync -a \
    --exclude='test/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.DS_Store' \
    "$REPO_DIR/desktop/gnome/" \
    "$PKG/usr/share/gnome-shell/extensions/claude-usage@indri.studio/"
# KDE plasmoid
rsync -a "$REPO_DIR/desktop/kde/" \
    "$PKG/usr/share/plasma/plasmoids/org.indri.claude-usage/"

# Python server. schema_defaults.py parses the gschema XML at import time to
# expose every <default>/<range> as a Python constant — it needs the schema
# file to be discoverable from /usr/share/claude-usage, so we copy it to a
# `schemas/` sibling. The same XML is already installed under
# /usr/share/gnome-shell/extensions/<uuid>/schemas/ for the GNOME extension;
# the schemas/ sibling here is the Python-side lookup path.
cp "$REPO_DIR/server/usage-server.py" \
   "$REPO_DIR/server/generate-icon.py" \
   "$REPO_DIR/server/tooltip.py" \
   "$REPO_DIR/server/schema_defaults.py" \
   "$REPO_DIR/server/usage_core.py" \
   "$REPO_DIR/server/usage_health.py" \
   "$REPO_DIR/server/usage_notify.py" \
   "$PKG/usr/share/claude-usage/"
mkdir -p "$PKG/usr/share/claude-usage/schemas"
cp "$REPO_DIR/desktop/gnome/schemas/org.indri.claude-usage.gschema.xml" \
   "$PKG/usr/share/claude-usage/schemas/"

# Chrome extension (for load-unpacked until CWS listing is live).
# Drop test/ — dev-only fixture, irrelevant once installed. P-1 (pass-17):
# `cp -r` + `rm -rf test` created a window where test/ existed at the
# destination; rsync --exclude does it in one transactional op.
mkdir -p "$PKG/usr/share/claude-usage/chrome-extension"
rsync -a \
    --exclude='test/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.DS_Store' \
    "$REPO_DIR/chrome-extension/" \
    "$PKG/usr/share/claude-usage/chrome-extension/"

# Systemd user unit — rewrite path from %h/.local/share to /usr/share
sed 's|%h/.local/share/claude-usage|/usr/share/claude-usage|g' \
    "$REPO_DIR/systemd/claude-usage-fetch.service" \
    > "$PKG/usr/lib/systemd/user/claude-usage-fetch.service"

sed 's|%h/.local/bin/|/usr/bin/|g' "$REPO_DIR/systemd/claude-usage-homeboard.service" \
    > "$PKG/usr/lib/systemd/user/claude-usage-homeboard.service"
install -m 755 "$REPO_DIR/scripts/claude-usage-homeboard.py" "$PKG/usr/bin/claude-usage-homeboard"

cp "$REPO_DIR/desktop/launcher/claude-usage-homeboard.desktop" "$PKG/usr/share/applications/"

# System .desktop (static icon — setup script installs user-level dynamic one)
cat > "$PKG/usr/share/applications/claude-usage.desktop" <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Claude Usage
Comment=Claude.ai weekly usage meter
Exec=xdg-open https://claude.ai/settings/usage
Icon=claude-usage
StartupWMClass=claude-usage
Categories=Utility;
NoDisplay=false
EOF

# System icon — bake the rounded-rect + orange + star placeholder (no rings)
# so the dock looks consistent before any usage data has been fetched.
# Falls back to the raw star PNG if cairo/PIL aren't on the build host.
BAKED_ICON="$BUILD_DIR/claude-usage-baseline.png"
if XDG_DATA_HOME="$PKG/usr/share" python3 -B "$PKG/usr/share/claude-usage/generate-icon.py" --baseline "$BAKED_ICON" 2>/dev/null \
   && [[ -s "$BAKED_ICON" ]]; then
    cp "$BAKED_ICON" "$PKG/usr/share/pixmaps/claude-usage.png"
    cp "$BAKED_ICON" "$PKG/usr/share/icons/hicolor/64x64/apps/claude-usage.png"
else
    echo "  ⚠  Baseline icon bake failed; shipping raw star PNG" >&2
    cp "$REPO_DIR/desktop/gnome/icons/claude-64.png" \
        "$PKG/usr/share/pixmaps/claude-usage.png"
    cp "$REPO_DIR/desktop/gnome/icons/claude-64.png" \
        "$PKG/usr/share/icons/hicolor/64x64/apps/claude-usage.png"
fi

# User setup script + diagnostics script
cp "$REPO_DIR/packaging/claude-usage-setup" "$PKG/usr/bin/"
install -m 755 "$REPO_DIR/scripts/claude-usage-status.py" "$PKG/usr/bin/claude-usage-status"

# DEBIAN control files
cp "$REPO_DIR/packaging/control"  "$PKG/DEBIAN/"
cp "$REPO_DIR/packaging/postinst" "$PKG/DEBIAN/"
cp "$REPO_DIR/packaging/postrm"   "$PKG/DEBIAN/"

# Permissions
find "$PKG/usr" -type f              -exec chmod 644 {} \;
find "$PKG/usr/bin"                  -exec chmod 755 {} \;
# Only the two entry-point scripts get executable; tooltip.py is a library
# (imported, never run directly) and stays 644 — matches install.sh behaviour.
chmod 755 "$PKG/usr/share/claude-usage/usage-server.py" \
          "$PKG/usr/share/claude-usage/generate-icon.py"
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/postrm"

# Build
mkdir -p "$REPO_DIR/dist"
dpkg-deb --root-owner-group --build "$PKG" "$REPO_DIR/dist/$DEB_NAME"
echo "Built: dist/$DEB_NAME"
echo ""
echo "Install with:"
echo "  sudo dpkg -i dist/$DEB_NAME"
echo "  sudo apt-get install -f   # if deps are missing"
