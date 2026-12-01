#!/usr/bin/env bash
set -euo pipefail

# Official macOS packaging, signing, and Apple Notarization builder for A.U.R.A. 2.0
# Usage:
#   ./package_signed_mac.sh
#   DEVELOPER_ID="Developer ID Application: Your Name (TEAMID)" ./package_signed_mac.sh
#   DEVELOPER_ID="Developer ID Application: Your Name (TEAMID)" NOTARY_PROFILE="AC_NOTARY" ./package_signed_mac.sh

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MAC_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
OUT_DIR="${OUT_DIR:-$MAC_ROOT/dist}"
STAGE_DIR="$(mktemp -d /tmp/aura_release.XXXXXX)"
cleanup() { rm -rf "$STAGE_DIR"; }
trap cleanup EXIT

IDENTITY="${DEVELOPER_ID:--}"
ENTITLEMENTS="$SCRIPT_DIR/entitlements.plist"
RUNTIME_FLAGS=()
if [[ "$IDENTITY" != "-" ]]; then
  RUNTIME_FLAGS=(--options runtime --timestamp)
fi

echo "==> Staging clean release copy in $STAGE_DIR"
mkdir -p "$STAGE_DIR/AURA_Mac" "$OUT_DIR"
ditto "$MAC_ROOT/AURA.app" "$STAGE_DIR/AURA_Mac/AURA.app"
ditto "$MAC_ROOT/data" "$STAGE_DIR/AURA_Mac/data"

# Remove macOS Finder/backup metadata, Python bytecode, and test artifacts
find "$STAGE_DIR/AURA_Mac" \( -name ".DS_Store" -o -name "._*" -o -name "__pycache__" -o -name "*.pyc" \) -exec rm -rf {} + 2>/dev/null || true
xattr -cr "$STAGE_DIR/AURA_Mac" 2>/dev/null || true

# Ensure clean executable permissions
chmod +x "$STAGE_DIR/AURA_Mac/AURA.app/Contents/MacOS/AURA"
chmod +x "$STAGE_DIR/AURA_Mac/data/bin/llama-server" "$STAGE_DIR/AURA_Mac/data/bin/aura-ocr"

echo "==> Signing nested dylibs & helper binaries with identity: $IDENTITY"
for dylib in "$STAGE_DIR/AURA_Mac/data/bin/"*.dylib; do
  [[ -f "$dylib" && ! -L "$dylib" ]] || continue
  codesign --force --sign "$IDENTITY" "${RUNTIME_FLAGS[@]}" "$dylib"
done

for tool in aura-ocr llama-server; do
  bin_file="$STAGE_DIR/AURA_Mac/data/bin/$tool"
  if [[ -f "$bin_file" ]]; then
    if [[ "$IDENTITY" != "-" ]]; then
      codesign --force --sign "$IDENTITY" --options runtime --timestamp --entitlements "$ENTITLEMENTS" "$bin_file"
    else
      codesign --force --sign "-" "$bin_file"
    fi
  fi
done

if [[ -d "$STAGE_DIR/AURA_Mac/data/bin/AURASpeech.app" ]]; then
  if [[ "$IDENTITY" != "-" ]]; then
    codesign --force --deep --sign "$IDENTITY" --options runtime --timestamp --entitlements "$ENTITLEMENTS" "$STAGE_DIR/AURA_Mac/data/bin/AURASpeech.app"
  else
    codesign --force --deep --sign "-" "$STAGE_DIR/AURA_Mac/data/bin/AURASpeech.app"
  fi
fi

echo "==> Signing AURA.app bundle"
if [[ "$IDENTITY" != "-" ]]; then
  codesign --force --deep --sign "$IDENTITY" --options runtime --timestamp --entitlements "$ENTITLEMENTS" "$STAGE_DIR/AURA_Mac/AURA.app"
else
  codesign --force --deep --sign "-" "$STAGE_DIR/AURA_Mac/AURA.app"
fi

echo "==> Verifying codesign integrity"
codesign --verify --deep --strict --verbose=2 "$STAGE_DIR/AURA_Mac/AURA.app"

DMG_PATH="$OUT_DIR/AURA-2.0-macOS-arm64.dmg"
rm -f "$DMG_PATH"
echo "==> Building DMG at $DMG_PATH"
hdiutil create -volname "AURA 2.0" -srcfolder "$STAGE_DIR/AURA_Mac" -ov -format UDZO "$DMG_PATH" >/dev/null

if [[ "$IDENTITY" != "-" ]]; then
  codesign --force --sign "$IDENTITY" --timestamp "$DMG_PATH"
  if [[ -n "${NOTARY_PROFILE:-}" ]]; then
    echo "==> Submitting DMG to Apple Notary Service (profile: $NOTARY_PROFILE)"
    xcrun notarytool submit "$DMG_PATH" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG_PATH"
    spctl -a -vvv -t open --context context:primary-signature "$DMG_PATH" || true
    echo "✅ Signed, notarized, and stapled: $DMG_PATH"
  else
    echo "⚠️  Signed with Developer ID ($IDENTITY), but NOTARY_PROFILE was unset so Apple notarization/stapling was skipped."
  fi
else
  echo "⚠️  Built ad-hoc signed DMG at $DMG_PATH."
  echo "   Because no Apple 'Developer ID Application' certificate was provided, Gatekeeper on other Macs"
  echo "   will prompt once if downloaded via browser/AirDrop unless approved under Privacy & Security > Open Anyway."
fi
