#!/bin/sh
# Builds build/Claude Sessions Dashboard.dmg: the app next to an Applications link on a drawn background.
# Runs build.sh first. Lays out the window through Finder (asks once for Automation permission).
set -e
cd "$(dirname "$0")/.."
./mac-app/build.sh
NAME="Claude Sessions Dashboard"
APP="build/$NAME.app"; DMG="build/$NAME.dmg"
TMP="$(mktemp -d)"; RW="$TMP/rw.dmg"

mkdir -p "$TMP/stage/.background"
cp -R "$APP" "$TMP/stage/"
ln -s /Applications "$TMP/stage/Applications"
swift mac-app/make-dmg-background.swift 1 "$TMP/bg.png"
swift mac-app/make-dmg-background.swift 2 "$TMP/bg@2x.png"
tiffutil -cathidpicheck "$TMP/bg.png" "$TMP/bg@2x.png" -out "$TMP/stage/.background/bg.tiff" 2>/dev/null
cp "$APP/Contents/Resources/AppIcon.icns" "$TMP/stage/.VolumeIcon.icns"

hdiutil detach "/Volumes/$NAME" -quiet 2>/dev/null || true
hdiutil create -quiet -srcfolder "$TMP/stage" -volname "$NAME" -fs HFS+ -format UDRW "$RW"
hdiutil attach -quiet -noautoopen "$RW"
SetFile -a C "/Volumes/$NAME"
SetFile -a E "/Volumes/$NAME/$NAME.app"  # hide ".app" in the label
# Icon positions must match the gauge arc in make-dmg-background.swift (660×400 content; bounds add the 28 pt title bar).
osascript <<EOF
tell application "Finder"
  tell disk "$NAME"
    open
    set w to container window
    set current view of w to icon view
    set toolbar visible of w to false
    set statusbar visible of w to false
    try
      set pathbar visible of w to false
    end try
    set bounds of w to {200, 120, 860, 548}
    set o to icon view options of w
    set arrangement of o to not arranged
    set icon size of o to 128
    set text size of o to 13
    set background picture of o to file ".background:bg.tiff"
    set position of item "$NAME.app" to {175, 245}
    set position of item "Applications" to {490, 245}
    update without registering applications
    delay 1
    close
    -- Finder forgets the window size on the first pass; reopen and set it again so .DS_Store keeps it.
    open
    set bounds of container window to {200, 120, 860, 548}
    delay 1
    close
  end tell
end tell
EOF
sync
hdiutil detach -quiet "/Volumes/$NAME"
rm -f "$DMG"
hdiutil convert -quiet "$RW" -format UDZO -imagekey zlib-level=9 -o "$DMG"
rm -rf "$TMP"
echo "Built $DMG"
