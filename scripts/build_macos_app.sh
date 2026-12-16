#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="HOMEGUARD.app"
OUT_DIR="${ROOT_DIR}/dist"
APP_BUNDLE="${OUT_DIR}/${APP_NAME}"
MACOS_BIN="${APP_BUNDLE}/Contents/MacOS/HOMEGUARD"
INFO_PLIST="${APP_BUNDLE}/Contents/Info.plist"

echo "[1/3] Building compiled React/TypeScript frontend for standalone backend/app serving..."
npm --prefix "${ROOT_DIR}/frontend" run build

echo "[2/3] Creating macOS bundle layout at ${APP_BUNDLE}..."
rm -rf "${APP_BUNDLE}"
mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources"

echo "[3/3] Compiling native Cocoa + WKWebView launcher (arm64-apple-macosx14.0)..."
mkdir -p /tmp/clang-cache
CLANG_MODULE_CACHE_PATH=/tmp/clang-cache swiftc \
  -O \
  -target arm64-apple-macosx14.0 \
  -Xcc -fmodules-cache-path=/tmp/clang-cache \
  -module-cache-path /tmp/clang-cache \
  -framework Cocoa \
  -framework WebKit \
  "${ROOT_DIR}/native/macos_app/main.swift" \
  -o "${MACOS_BIN}"

cat > "${INFO_PLIST}" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>HOMEGUARD</string>
  <key>CFBundleIdentifier</key>
  <string>ai.homeguard.desktop</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>HOMEGUARD AI</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>HomeguardRepoRoot</key>
  <string>${ROOT_DIR}</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
PLIST

chmod +x "${MACOS_BIN}"
echo "Built native macOS bundle cleanly: ${APP_BUNDLE}"
