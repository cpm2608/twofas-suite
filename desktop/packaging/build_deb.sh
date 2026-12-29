#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.0}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="2fas-suite"
BUILD_DIR="$(mktemp -d)"
STAGE="${BUILD_DIR}/${PKG_NAME}_${VERSION}_all"

trap 'rm -rf "$BUILD_DIR"' EXIT

mkdir -p "$STAGE/DEBIAN"
mkdir -p "$STAGE/opt/$PKG_NAME"
mkdir -p "$STAGE/usr/bin"
mkdir -p "$STAGE/usr/share/applications"

cp -r "$ROOT_DIR/app.py" "$ROOT_DIR/twofas_core" "$ROOT_DIR/web" "$STAGE/opt/$PKG_NAME/"
chmod +x "$STAGE/opt/$PKG_NAME/app.py"

cat > "$STAGE/usr/bin/$PKG_NAME" <<'EOF'
#!/usr/bin/env bash
exec python3 /opt/2fas-suite/app.py "$@"
EOF
chmod +x "$STAGE/usr/bin/$PKG_NAME"

cp "$ROOT_DIR/packaging/2fas-suite.desktop" "$STAGE/usr/share/applications/2fas-suite.desktop"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.10)
Maintainer: 2FAS Suite <noreply@github.com>
Description: Autenticador 2FA con codigos en vivo y sincronizacion en Google Drive
 Aplicacion de escritorio multiplataforma compatible con respaldos .2fas.
EOF

OUT_ARG="${2:-${ROOT_DIR}/../dist}"
if [[ "$OUT_ARG" == *.deb ]]; then
  OUT_FILE="$OUT_ARG"
  mkdir -p "$(dirname "$OUT_FILE")"
else
  mkdir -p "$OUT_ARG"
  OUT_FILE="${OUT_ARG%/}/${PKG_NAME}_${VERSION}_all.deb"
fi
dpkg-deb --build "$STAGE" "$OUT_FILE"
echo "Generado: $OUT_FILE"
