#!/usr/bin/env bash
# web/index.html (D6 prototipi) -> app/src/main/assets/www/index.html
# Google Fonts yerine gomulu font, unpkg yerine yerel zxing, pano koprusu eklenir (cevrimdisi calisir).
set -euo pipefail
P="$(cd "$(dirname "$0")" && pwd)"
SRC="${1:-$P/web/index.html}"
sed -e '/fonts.googleapis.com/d' \
    -e 's#https://unpkg.com/@zxing/library@0.21.3/umd/index.min.js#zxing.min.js#g' \
    -e 's#<head>#<head>\n<script src="bridge.js"></script>#' \
    -e 's#</head>#<link rel="stylesheet" href="fonts/figtree.css">\n<meta name="theme-color" content="\#d63a24">\n</head>#' \
    "$SRC" > "$P/app/src/main/assets/www/index.html"
echo "hazir: app/src/main/assets/www/index.html ($(wc -c < "$P/app/src/main/assets/www/index.html") bayt)"
