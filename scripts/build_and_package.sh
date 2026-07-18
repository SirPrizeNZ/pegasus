#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT_DIR/build/release"
APP_NAME="Pegasus"
EXECUTABLE_NAME="Pegasus"
BUNDLE_ID="com.local.Pegasus"
RELEASE_VERSION="1.1"
APP_DIR="$BUILD_DIR/$APP_NAME.app"
DMG_ROOT="$BUILD_DIR/dmg-root"
DMG_PATH="$BUILD_DIR/Pegasus-v$RELEASE_VERSION.dmg"

if [ -z "${PYTHON_BIN:-}" ]; then
  PYTHON_BIN="$(command -v python3.12 || command -v python3 || true)"
fi

echo "=== Cleaning previous builds ==="
rm -rf "$BUILD_DIR"
mkdir -p "$BUILD_DIR"
mkdir -p "$APP_DIR/Contents/MacOS"
mkdir -p "$APP_DIR/Contents/Resources/Automation"

echo "=== Compiling Swift Application ==="
# Find all swift source files
SWIFT_FILES=()
while IFS= read -r line; do
  SWIFT_FILES+=("$line")
done < <(find "$ROOT_DIR/App/Pegasus" -name "*.swift")

swiftc -o "$APP_DIR/Contents/MacOS/$EXECUTABLE_NAME" "${SWIFT_FILES[@]}"

echo "=== Generating Info.plist ==="
cat > "$APP_DIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>$EXECUTABLE_NAME</string>
    <key>CFBundleIdentifier</key>
    <string>$BUNDLE_ID</string>
    <key>CFBundleName</key>
    <string>$APP_NAME</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$RELEASE_VERSION</string>
    <key>CFBundleVersion</key>
    <string>2</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
EOF

echo "=== Generating PkgInfo ==="
echo -n "APPL????" > "$APP_DIR/Contents/PkgInfo"

echo "=== Freezing Automation Worker (PyInstaller) ==="
# Always rebuild the frozen binary so it includes the latest Python changes
cd "$ROOT_DIR"
if [ -n "${PYINSTALLER_BIN:-}" ]; then
  "$PYINSTALLER_BIN" council-automation-worker.spec --noconfirm --distpath dist 2>&1
elif "$PYTHON_BIN" -m PyInstaller --version >/dev/null 2>&1; then
  "$PYTHON_BIN" -m PyInstaller council-automation-worker.spec --noconfirm --distpath dist 2>&1
else
  echo "Error: pyinstaller not found in PATH and python3 -m PyInstaller is unavailable"
  exit 1
fi
if [ ! -d "$ROOT_DIR/dist/council-automation-worker" ]; then
  echo "Error: PyInstaller failed to produce dist/council-automation-worker"
  exit 1
fi

FROZEN_WORKER="$ROOT_DIR/dist/council-automation-worker/council-automation-worker"
PACKAGED_RULES="$ROOT_DIR/dist/provider-rules"
rm -rf "$PACKAGED_RULES"
mkdir -p "$PACKAGED_RULES"
cp "$ROOT_DIR"/automation/providers/*.rule.json "$PACKAGED_RULES/"
"$PYTHON_BIN" "$ROOT_DIR/automation/build_manifest.py" \
  --source "$ROOT_DIR/automation/nodriver_worker.py" \
  --worker "$FROZEN_WORKER" \
  --rules "$PACKAGED_RULES" \
  --output "$PACKAGED_RULES/build-manifest.json"
if ! "$FROZEN_WORKER" --health >/dev/null; then
  echo "Error: frozen automation worker failed its health check"
  exit 1
fi

echo "=== Bundling Frozen Automation Worker ==="
cp -R "$ROOT_DIR/dist/council-automation-worker" "$APP_DIR/Contents/Resources/Automation/council-automation-worker"

echo "=== Bundling Provider Rules ==="
mkdir -p "$APP_DIR/Contents/Resources/Automation/provider-rules"
cp "$PACKAGED_RULES"/* "$APP_DIR/Contents/Resources/Automation/provider-rules/"

echo "=== Bundling Logo Resources ==="
cp "$ROOT_DIR/logo/01_master/pegasus_mark_white_transparent.png" "$APP_DIR/Contents/Resources/logo_mark.png"
cp "$ROOT_DIR/logo/04_mac_app/pegasus_mac_lockup_white_2048w.png" "$APP_DIR/Contents/Resources/logo_lockup_horizontal.png"
cp "$ROOT_DIR/logo/04_mac_app/pegasus_mac_lockup_stacked_white_2048w.png" "$APP_DIR/Contents/Resources/logo_lockup_stacked.png"

echo "=== Generating App Icon ==="
ICONSET_DIR="$BUILD_DIR/AppIcon.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"
cp "$ROOT_DIR/logo/04_mac_app/AppIcon_white_transparent.appiconset/"*.png "$ICONSET_DIR/"
iconutil -c icns -o "$APP_DIR/Contents/Resources/AppIcon.icns" "$ICONSET_DIR"
rm -rf "$ICONSET_DIR"

echo "=== Creating DMG root structure ==="
rm -rf "$DMG_ROOT"
mkdir -p "$DMG_ROOT"
cp -R "$APP_DIR" "$DMG_ROOT/$APP_NAME.app"
ln -s /Applications "$DMG_ROOT/Applications"

cat > "$DMG_ROOT/README.txt" <<'README'
Pegasus is a local macOS app for running structured multi-AI workflows using your own browser accounts.

Drag Pegasus.app into Applications.
README

echo "=== Packaging DMG ==="
hdiutil create \
  -volname "Pegasus v$RELEASE_VERSION" \
  -srcfolder "$DMG_ROOT" \
  -ov \
  -format UDZO \
  "$DMG_PATH"

echo "=== DMG created successfully at: $DMG_PATH ==="

echo "=== Installing to Applications ==="
rm -rf "/Applications/Pegasus.app"
cp -R "$APP_DIR" "/Applications/"
echo "=== Installed successfully to /Applications/Pegasus.app ==="

echo "=== Generating Release Manifest ==="
"$PYTHON_BIN" "$ROOT_DIR/automation/build_manifest.py" \
  --dmg "$DMG_PATH" \
  --packaged-app "$APP_DIR" \
  --installed-app "/Applications/Pegasus.app" \
  --release-output "$BUILD_DIR/release-manifest.json"
echo "=== Release manifest created at: $BUILD_DIR/release-manifest.json ==="
