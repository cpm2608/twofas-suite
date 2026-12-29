<p align="center">
  <img src="extension/icons/icon.svg" width="96" height="96" alt="2FAS Suite Logo" />
</p>

<h1 align="center">2FAS Suite</h1>

<p align="center">
  <strong>Android (.apk) · Windows (.exe) · Linux (.deb / .rpm) · Chrome (.crx) · Firefox (.xpi)</strong>
</p>

Suite 2FA propia, **100% código abierto**, diseñada para que puedas **ver todas tus numeraciones 2FA en vivo** en todas tus plataformas y sincronizar tu bóveda usando **tu propio proyecto de Google Cloud (Google Drive `appDataFolder`)**.

> **Aviso:** Este proyecto es una **implementación independiente** inspirada en [2FAS](https://github.com/twofas) y compatible con su formato de respaldo `.2fas` (v4). No es un producto oficial de 2FAS ni un fork directo de su código fuente; fue creado desde cero para ofrecer códigos en vivo en escritorio, navegador y Android compartiendo tu propio Google Drive.

## Plataformas incluidas

| Plataforma | Carpeta | Salida en Releases |
| --- | --- | --- |
| **Linux (`.deb` / `.rpm`)** | `desktop/` | `2fas-suite_1.0.1_all.deb`, `2fas-suite-1.0.1-1.noarch.rpm` |
| **Windows (`.exe`)** | `desktop/` | `2FAS-Suite.exe` |
| **Chrome** | `extension/` | `2fas-suite-chrome.crx` *(opcional: agrega el secreto `CHROME_EXT_PRIVATE_KEY` en GitHub para conservar el mismo ID)* |
| **Firefox** | `extension/` | `2fas-suite-firefox.xpi` |
| **Android (`.apk`)** | `android/` | `2fas-suite-android.apk` |

Todas las apps incluyen el botón **Buscar actualizaciones**, que consulta automáticamente la última release de `cpm2608/twofas-suite` en GitHub Releases.

Todas usan el mismo esquema [shared/schema.md](shared/schema.md) (compatible con archivos `.2fas` v4 sin cifrar y cifrados con **PBKDF2-HMAC-SHA256 + AES-256-GCM**).

## Inicio de sesión con Google (sin navegador integrado)

- **Desktop (Linux/Windows):** OAuth 2.0 + PKCE (RFC 8252) abriendo el **navegador predeterminado del sistema**.
- **Android:** `CustomTabsIntent` / `ACTION_VIEW` en el navegador del sistema con callback `com.twofassuite.app://oauth/callback`.
- **Chrome / Firefox:** `identity.launchWebAuthFlow` nativo del navegador.

### Configuración única en Google Cloud Console
1. Habilita **Google Drive API**.
2. Crea credenciales **OAuth 2.0 Client ID** para tus clientes:
   - Desktop app (Linux/Windows)
   - Android (con el package `com.twofassuite.app`)
   - Web / Extension (con la redirect URL de la extensión)
3. Todos los clientes dentro del **mismo proyecto de Google Cloud** comparten exactamente el mismo `appDataFolder` oculto en Google Drive.

## Cómo subirlo a GitHub y compilar todo automáticamente

```bash
cd twofas-suite
git init
git add .
git commit -m "Initial commit: 2FAS Suite (Desktop, Extension, Android + CI)"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/twofas-suite.git
git push -u origin main
```

Para generar una **Release** con el `.apk`, `.exe`, `.deb`, `.rpm`, `.crx` y `.xpi`:
```bash
git tag v1.0.0
git push origin v1.0.0
```
GitHub Actions ejecutará `.github/workflows/build-all.yml` y publicará todos los instaladores en la pestaña **Releases**.

## Página de inicio, Privacidad y Términos (GitHub Pages)

- **Inicio:** `https://cpm2608.github.io/twofas-suite/` ([docs/index.html](docs/index.html))
- **Política de Privacidad:** `https://cpm2608.github.io/twofas-suite/privacy.html` ([docs/privacy.html](docs/privacy.html))
- **Términos de Servicio:** `https://cpm2608.github.io/twofas-suite/terms.html` ([docs/terms.html](docs/terms.html))

Para activarla en GitHub: **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `/docs`**.
