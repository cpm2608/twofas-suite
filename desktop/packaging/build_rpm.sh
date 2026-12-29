#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-1.0.0}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="2fas-suite"
RPM_TOP="$(mktemp -d)"
TAR_NAME="${PKG_NAME}-${VERSION}.tar.gz"

trap 'rm -rf "$RPM_TOP"' EXIT

mkdir -p "$RPM_TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
mkdir -p "$RPM_TOP/src/${PKG_NAME}-${VERSION}"
cp -r "$ROOT_DIR/app.py" "$ROOT_DIR/twofas_core" "$ROOT_DIR/web" "$ROOT_DIR/packaging" "$RPM_TOP/src/${PKG_NAME}-${VERSION}/"
tar -czf "$RPM_TOP/SOURCES/$TAR_NAME" -C "$RPM_TOP/src" "${PKG_NAME}-${VERSION}"

cat > "$RPM_TOP/SPECS/${PKG_NAME}.spec" <<EOF
Name:           ${PKG_NAME}
Version:        ${VERSION}
Release:        1%{?dist}
Summary:        Autenticador 2FA con codigos en vivo y sincronizacion en Google Drive
License:        GPLv3
BuildArch:      noarch
Source0:        ${TAR_NAME}
Requires:       python3 >= 3.10

%description
Aplicacion de escritorio multiplataforma compatible con respaldos .2fas
y sincronizacion con Google Drive via OAuth 2.0 en el navegador del sistema.

%prep
%setup -q

%install
mkdir -p %{buildroot}/opt/${PKG_NAME}
mkdir -p %{buildroot}/usr/bin
mkdir -p %{buildroot}/usr/share/applications
cp -r app.py twofas_core web %{buildroot}/opt/${PKG_NAME}/
chmod +x %{buildroot}/opt/${PKG_NAME}/app.py
cat > %{buildroot}/usr/bin/${PKG_NAME} <<'SCRIPT'
#!/usr/bin/env bash
exec python3 /opt/2fas-suite/app.py "\$@"
SCRIPT
chmod +x %{buildroot}/usr/bin/${PKG_NAME}
cp packaging/2fas-suite.desktop %{buildroot}/usr/share/applications/${PKG_NAME}.desktop

%files
/opt/${PKG_NAME}
/usr/bin/${PKG_NAME}
/usr/share/applications/${PKG_NAME}.desktop
EOF

rpmbuild --define "_topdir $RPM_TOP" -bb "$RPM_TOP/SPECS/${PKG_NAME}.spec"
OUT_DIR="${2:-${ROOT_DIR}/../dist}"
mkdir -p "$OUT_DIR"
cp "$RPM_TOP/RPMS/noarch/"*.rpm "$OUT_DIR/"
echo "RPM generado en: $OUT_DIR"
