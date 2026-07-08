#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$ROOT_DIR/build/release"
DMG_ROOT="$BUILD_DIR/dmg-root"
APP_PATH="$ROOT_DIR/build/Build/Products/Release/Pegasus.app"
DMG_PATH="$BUILD_DIR/Pegasus.dmg"

cd "$ROOT_DIR"

xcodegen generate --spec project.yml --project App --project-root "$ROOT_DIR"
xcodebuild \
  -project App/Pegasus.xcodeproj \
  -scheme Pegasus \
  -configuration Release \
  -derivedDataPath build \
  build

mkdir -p "$APP_PATH/Contents/Resources"
cp "$ROOT_DIR/logo/01_master/pegasus_mark_white_transparent.png" "$APP_PATH/Contents/Resources/logo_mark.png"
cp "$ROOT_DIR/logo/04_mac_app/pegasus_mac_lockup_white_2048w.png" "$APP_PATH/Contents/Resources/logo_lockup_horizontal.png"
cp "$ROOT_DIR/logo/04_mac_app/pegasus_mac_lockup_stacked_white_2048w.png" "$APP_PATH/Contents/Resources/logo_lockup_stacked.png"
cp "$ROOT_DIR/logo/bg.png" "$APP_PATH/Contents/Resources/bg.png"

ICONSET_DIR="$ROOT_DIR/build/release/AppIcon.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"
cp "$ROOT_DIR/logo/04_mac_app/AppIcon_white_transparent.appiconset/"*.png "$ICONSET_DIR/"
iconutil -c icns -o "$APP_PATH/Contents/Resources/AppIcon.icns" "$ICONSET_DIR"
rm -rf "$ICONSET_DIR"

rm -rf "$DMG_ROOT" "$DMG_PATH"
mkdir -p "$DMG_ROOT"
cp -R "$APP_PATH" "$DMG_ROOT/Pegasus.app"
ln -s /Applications "$DMG_ROOT/Applications"
cat > "$DMG_ROOT/README.txt" <<'README'
Pegasus is a local macOS app for running structured multi-AI workflows using your own browser accounts.

Drag Pegasus.app into Applications.
README

hdiutil create \
  -volname "Pegasus" \
  -srcfolder "$DMG_ROOT" \
  -ov \
  -format UDZO \
  "$DMG_PATH"

echo "$DMG_PATH"
