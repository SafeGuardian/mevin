#!/usr/bin/env bash
# Install static_v2 as a versioned static UI for Angie:
#   install-ui-static.sh /path/to/mevin/mevin/static_v2 /opt/mevin-ui
set -euo pipefail
SRC=${1:?"usage: install-ui-static.sh STATIC_V2_DIR [DEST_ROOT]"}
DEST_ROOT=${2:-/opt/mevin-ui}
STAMP=$(date +%Y%m%d%H%M%S)
REL="$DEST_ROOT/releases/$STAMP"
mkdir -p "$REL/static"
cp -a "$SRC"/index.html "$REL"/
for f in "$SRC"/*; do
    [ "$(basename "$f")" = index.html ] || cp -a "$f" "$REL/static"/
done
python3 - "$REL" <<'PY'
import hashlib
import re
import sys
from pathlib import Path
root = Path(sys.argv[1])
index = root / "index.html"
html = index.read_text("utf-8")
def cache_url(m):
    f = root / "static" / m.group(1)
    if not f.is_file():
        return m.group(0)
    v = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
    return f"/static/{m.group(1)}?v={v}"
index.write_text(re.sub(r"/static/([\w.-]+)\?v=\w+", cache_url, html), "utf-8")
PY
ln -sfn "$REL" "$DEST_ROOT/current"
echo "$DEST_ROOT/current -> $REL"
