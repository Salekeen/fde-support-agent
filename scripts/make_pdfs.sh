#!/usr/bin/env bash
# Render the documents with page limits to PDF (A4) and print their page counts.
# Needs pandoc and Google Chrome. Output: docs/pdf/
set -euo pipefail
cd "$(dirname "$0")/.."
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
TMP=$(mktemp -d); mkdir -p docs/pdf
cat > "$TMP/head.html" <<'CSS'
<style>
  @page { size: A4; margin: 15mm 16mm; }
  body { font: 9.6pt/1.36 -apple-system, "Helvetica Neue", Arial, sans-serif; color: #111; max-width: none; margin: 0; padding: 0; }
  h1 { font-size: 15pt; margin: 0 0 5pt; } h2 { font-size: 11pt; margin: 8pt 0 3pt; }
  p, ul, ol { margin: 3pt 0; } li { margin: 1.2pt 0; } ul, ol { padding-left: 15pt; }
  table { border-collapse: collapse; width: 100%; margin: 4pt 0; font-size: 8.8pt; }
  th, td { border: 1px solid #bbb; padding: 2.5pt 4pt; vertical-align: top; text-align: left; }
  th { background: #f0f0f0; } code { font-size: 8.6pt; }
  img { max-width: 100%; height: auto; display: block; margin: 4pt auto; }
</style>
CSS
for doc in "$@"; do
  name=$(basename "$doc" .md)
  pandoc "$doc" -f gfm -t html5 -s --metadata title=" " -H "$TMP/head.html" -o "docs/.$name.tmp.html"
  "$CHROME" --headless=new --disable-gpu --no-pdf-header-footer --virtual-time-budget=5000 \
    --print-to-pdf="docs/pdf/$name.pdf" "file://$PWD/docs/.$name.tmp.html" >/dev/null 2>&1
  rm -f "docs/.$name.tmp.html"
  pages=$(python3 -I -c "import re,sys; print(len(re.findall(rb'/Type\s*/Page[^s]', open(sys.argv[1],'rb').read())))" "docs/pdf/$name.pdf")
  echo "$name.pdf: $pages page(s)"
done
rm -rf "$TMP"
