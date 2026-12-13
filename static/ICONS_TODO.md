# PNG Icons TODO

The manifest references `icon-192.png` and `icon-512.png` but only `icon.svg` is checked in.
Chrome 92+ accepts the SVG icon for PWA install, so things still work — but Android's
Add-to-Home-Screen launcher icon looks crisper with real PNGs.

## Generate them

Option A — online tool (no install):
1. Open https://realfavicongenerator.net/
2. Upload `static/icon.svg`
3. Download the generated pack
4. Copy `android-chrome-192x192.png` -> `static/icon-192.png`
5. Copy `android-chrome-512x512.png` -> `static/icon-512.png`

Option B — ImageMagick (if installed):

```bash
magick static/icon.svg -resize 192x192 static/icon-192.png
magick static/icon.svg -resize 512x512 static/icon-512.png
```

Option C — Inkscape:

```bash
inkscape static/icon.svg --export-type=png --export-width=192 --export-filename=static/icon-192.png
inkscape static/icon.svg --export-type=png --export-width=512 --export-filename=static/icon-512.png
```

After generating, you can delete this file.
