# Esquema compartido 2FAS Suite (compatible `.2fas` v4)

Todas las plataformas (**Android**, **Windows**, **Linux**, **Chrome**, **Firefox**) comparten exactamente el mismo archivo JSON en Google Drive:

- Nombre de archivo: `2fas-desktop-vault.2fas`
- Ubicación en Drive: `appDataFolder` (privado) o `drive.file` (visible)
- Versión de esquema: `4`

## Formato sin cifrar
```json
{
  "schemaVersion": 4,
  "appOrigin": "suite",
  "groups": [
    { "id": "uuid", "name": "Personal", "isExpanded": true }
  ],
  "services": [
    {
      "id": "uuid",
      "name": "GitHub",
      "secret": "JBSWY3DPEHPK3PXP",
      "groupId": "uuid",
      "badge": { "color": "#ED1C24" },
      "order": { "position": 0 },
      "updatedAt": 1700000000000,
      "otp": {
        "account": "usuario@correo.com",
        "issuer": "GitHub",
        "label": "usuario@correo.com",
        "digits": 6,
        "period": 30,
        "algorithm": "SHA1",
        "tokenType": "TOTP",
        "counter": 0,
        "source": "Manual"
      }
    }
  ]
}
```

## Formato cifrado con contraseña
Cuando el usuario protege el respaldo con contraseña:
- `services` se deja vacío `[]`.
- `servicesEncrypted` contiene `base64(ciphertext+tag):base64(salt):base64(iv)`.
- KDF: **PBKDF2-HMAC-SHA256**, 10,000 iteraciones, clave de 256 bits, salt de 16 bytes.
- Cifrado: **AES-256-GCM**, IV de 12 bytes.
