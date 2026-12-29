(() => {
  "use strict";

  const isAndroidBridge = typeof window.AndroidBridge !== "undefined";
  const extApi = typeof browser !== "undefined" ? browser : (typeof chrome !== "undefined" ? chrome : null);
  const BACKUP_FILENAME = "2fas-desktop-vault.2fas";
  const DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.appdata";
  const B32_ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const APP_VERSION = "1.0.1";
  const RELEASES_API = "https://api.github.com/repos/cpm2608/twofas-suite/releases/latest";

  function parseSemver(tag) {
    return (tag || "").replace(/^[vV]/, "").split(".").slice(0, 3).map((n) => parseInt(n, 10) || 0);
  }

  function isNewerVersion(latest, current) {
    const a = parseSemver(latest);
    const b = parseSemver(current);
    for (let i = 0; i < 3; i++) {
      if ((a[i] || 0) > (b[i] || 0)) return true;
      if ((a[i] || 0) < (b[i] || 0)) return false;
    }
    return false;
  }

  const $ = (id) => document.getElementById(id);
  let services = [];
  let groups = [];
  let pendingImport = null;
  let pendingEncrypted = false;
  let googleState = { clientId: "", accessToken: "" };

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.add("hidden"), 2000);
  }

  function storageGet(keys) {
    if (extApi && extApi.storage && extApi.storage.local) {
      return new Promise((resolve) => extApi.storage.local.get(keys, resolve));
    }
    const out = {};
    for (const k of keys) {
      try {
        out[k] = JSON.parse(localStorage.getItem(`2fas_${k}`) || "null");
      } catch {
        out[k] = null;
      }
    }
    return Promise.resolve(out);
  }
  function storageSet(obj) {
    if (extApi && extApi.storage && extApi.storage.local) {
      return new Promise((resolve) => extApi.storage.local.set(obj, resolve));
    }
    for (const [k, v] of Object.entries(obj)) {
      localStorage.setItem(`2fas_${k}`, JSON.stringify(v));
    }
    return Promise.resolve();
  }

  function base32ToBytes(input) {
    const clean = (input || "").toUpperCase().replace(/[^A-Z2-7]/g, "");
    let bits = 0;
    let value = 0;
    const out = [];
    for (let i = 0; i < clean.length; i++) {
      const idx = B32_ALPHA.indexOf(clean[i]);
      if (idx === -1) continue;
      value = (value << 5) | idx;
      bits += 5;
      if (bits >= 8) {
        out.push((value >>> (bits - 8)) & 255);
        bits -= 8;
      }
    }
    return new Uint8Array(out);
  }

  function algoToWebCrypto(algo) {
    const a = (algo || "SHA1").toUpperCase().replace("-", "");
    if (a === "SHA256") return "SHA-256";
    if (a === "SHA512") return "SHA-512";
    return "SHA-1";
  }

  async function generateTotp(secret, period = 30, digits = 6, algo = "SHA1") {
    const keyBytes = base32ToBytes(secret);
    const key = await crypto.subtle.importKey(
      "raw",
      keyBytes,
      { name: "HMAC", hash: algoToWebCrypto(algo) },
      false,
      ["sign"]
    );
    const now = Math.floor(Date.now() / 1000);
    const counter = Math.floor(now / period);
    const remaining = period - (now % period);
    const buf = new ArrayBuffer(8);
    const view = new DataView(buf);
    view.setUint32(0, Math.floor(counter / 0x100000000), false);
    view.setUint32(4, counter >>> 0, false);
    const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, buf));
    const offset = sig[sig.length - 1] & 0x0f;
    const num =
      ((sig[offset] & 0x7f) << 24) |
      ((sig[offset + 1] & 0xff) << 16) |
      ((sig[offset + 2] & 0xff) << 8) |
      (sig[offset + 3] & 0xff);
    const code = String(num % 10 ** digits).padStart(digits, "0");
    const formatted =
      digits === 6
        ? `${code.slice(0, 3)} ${code.slice(3)}`
        : digits === 8
        ? `${code.slice(0, 4)} ${code.slice(4)}`
        : code;
    return { code, formatted, remaining };
  }

  function b64ToBytes(b64) {
    const bin = atob(b64.trim());
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function bytesToB64(bytes) {
    let s = "";
    const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    for (let i = 0; i < arr.length; i++) s += String.fromCharCode(arr[i]);
    return btoa(s);
  }

  async function deriveKey(password, salt) {
    const raw = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey(
      { name: "PBKDF2", salt, iterations: 10000, hash: "SHA-256" },
      raw,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"]
    );
  }

  async function decryptServices(encStr, password) {
    const [dataB64, saltB64, ivB64] = encStr.split(":");
    const key = await deriveKey(password, b64ToBytes(saltB64));
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64ToBytes(ivB64) }, key, b64ToBytes(dataB64));
    return JSON.parse(new TextDecoder().decode(plain));
  }

  async function encryptServices(arr, password) {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const key = await deriveKey(password, salt);
    const cipher = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv },
      key,
      new TextEncoder().encode(JSON.stringify(arr))
    );
    return `${bytesToB64(cipher)}:${bytesToB64(salt)}:${bytesToB64(iv)}`;
  }

  async function loadAll() {
    const data = await storageGet(["services", "groups", "googleState"]);
    services = Array.isArray(data.services) ? data.services : [];
    groups = Array.isArray(data.groups) ? data.groups : [];
    if (data.googleState) googleState = data.googleState;
    $("gClientId").value = googleState.clientId || "";
    $("gStatus").textContent = googleState.accessToken ? "Conectado a Google Drive" : "No conectado";
  }

  async function saveVault() {
    await storageSet({ services, groups });
  }

  async function render() {
    const list = $("list");
    list.textContent = "";
    const q = $("search").value.trim().toLowerCase();
    $("count").textContent = `${services.length} ${services.length === 1 ? "cuenta" : "cuentas"}`;

    const shown = services.filter((s) => {
      if (!q) return true;
      const acct = s.otp?.account || "";
      return (s.name || "").toLowerCase().includes(q) || acct.toLowerCase().includes(q);
    });

    if (shown.length === 0) {
      const div = document.createElement("div");
      div.className = "empty";
      div.textContent = services.length
        ? "No hay coincidencias."
        : "Sin cuentas todavía. Pulsa + para agregar o ⇵ para importar tu .2fas.";
      list.appendChild(div);
      return;
    }

    for (const s of shown) {
      const otp = s.otp || {};
      const period = Number(otp.period || 30);
      const digits = Number(otp.digits || 6);
      const algo = otp.algorithm || "SHA1";
      let res = { code: "------", formatted: "--- ---", remaining: period };
      try {
        res = await generateTotp(s.secret, period, digits, algo);
      } catch {
        res = { code: "ERROR", formatted: "ERROR", remaining: 0 };
      }

      const card = document.createElement("div");
      card.className = "card";
      card.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(res.code);
          toast(`Copiado: ${res.formatted}`);
        } catch {
          toast(res.formatted);
        }
      });

      const info = document.createElement("div");
      info.className = "info";
      const nm = document.createElement("div");
      nm.className = "name";
      nm.textContent = s.name || "Servicio";
      info.appendChild(nm);
      if (otp.account) {
        const ac = document.createElement("div");
        ac.className = "acct";
        ac.textContent = otp.account;
        info.appendChild(ac);
      }

      const code = document.createElement("div");
      code.className = "code" + (res.remaining <= 5 ? " exp" : res.remaining <= 10 ? " warn" : "");
      code.textContent = res.formatted;

      const timer = document.createElement("div");
      timer.className = "timer" + (res.remaining <= 5 ? " exp" : res.remaining <= 10 ? " warn" : "");
      timer.textContent = String(res.remaining);

      const del = document.createElement("button");
      del.className = "btn-icon";
      del.textContent = "×";
      del.title = "Eliminar";
      del.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        services = services.filter((x) => x.id !== s.id);
        await saveVault();
        render();
      });

      card.append(info, code, timer, del);
      list.appendChild(card);
    }
  }

  async function googleLogin() {
    const clientId = $("gClientId").value.trim();
    if (!clientId) {
      toast("Introduce tu Google OAuth Client ID");
      return;
    }
    const redirectUri = isAndroidBridge
      ? "com.twofassuite.app://oauth/callback"
      : extApi.identity.getRedirectURL("oauth2");
    const authUrl =
      "https://accounts.google.com/o/oauth2/v2/auth?" +
      new URLSearchParams({
        client_id: clientId,
        redirect_uri: redirectUri,
        response_type: "token",
        scope: DRIVE_SCOPE,
      }).toString();

    if (isAndroidBridge) {
      window.onOAuthRedirect = async (redirected) => {
        try {
          const hash = (redirected.split("#")[1] || "");
          const token = new URLSearchParams(hash).get("access_token");
          if (!token) return toast("No se obtuvo el token");
          googleState = { clientId, accessToken: token };
          await storageSet({ googleState });
          $("gStatus").textContent = "Conectado a Google Drive";
          toast("Conectado a Google Drive");
        } catch {
          toast("Error al procesar OAuth");
        }
      };
      window.AndroidBridge.openSystemBrowser(authUrl);
      return;
    }

    extApi.identity.launchWebAuthFlow({ url: authUrl, interactive: true }, async (redirected) => {
      if (!redirected) {
        toast("Inicio de sesión cancelado");
        return;
      }
      const hash = new URL(redirected).hash.slice(1);
      const token = new URLSearchParams(hash).get("access_token");
      if (!token) {
        toast("No se obtuvo el token");
        return;
      }
      googleState = { clientId, accessToken: token };
      await storageSet({ googleState });
      $("gStatus").textContent = "Conectado a Google Drive";
      toast("Conectado a Google Drive");
    });
  }

  async function findDriveFile(token) {
    const q = encodeURIComponent(`name = '${BACKUP_FILENAME}' and trashed = false`);
    const url = `https://www.googleapis.com/drive/v3/files?spaces=appDataFolder&q=${q}&fields=files(id,name,modifiedTime)`;
    const r = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
    if (!r.ok) throw new Error(`Drive HTTP ${r.status}`);
    const data = await r.json();
    return data.files?.[0] || null;
  }

  async function drivePull() {
    if (!googleState.accessToken) return toast("Conecta Google primero");
    try {
      const f = await findDriveFile(googleState.accessToken);
      if (!f) return toast("No hay respaldo aún en Drive");
      const r = await fetch(`https://www.googleapis.com/drive/v3/files/${f.id}?alt=media`, {
        headers: { Authorization: `Bearer ${googleState.accessToken}` },
      });
      const json = await r.json();
      if (Array.isArray(json.services)) {
        services = json.services;
        groups = Array.isArray(json.groups) ? json.groups : [];
        await saveVault();
        render();
        toast(`Descargadas ${services.length} cuentas`);
      }
    } catch (err) {
      toast(err.message);
    }
  }

  async function drivePush() {
    if (!googleState.accessToken) return toast("Conecta Google primero");
    try {
      const existing = await findDriveFile(googleState.accessToken);
      const payload = JSON.stringify({ schemaVersion: 4, appOrigin: "extension", groups, services }, null, 2);
      const boundary = "2fas_ext_" + Math.random().toString(16).slice(2);
      const meta = existing ? { name: BACKUP_FILENAME } : { name: BACKUP_FILENAME, parents: ["appDataFolder"] };
      const body =
        `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${JSON.stringify(meta)}\r\n` +
        `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${payload}\r\n--${boundary}--`;
      const url = existing
        ? `https://www.googleapis.com/upload/drive/v3/files/${existing.id}?uploadType=multipart`
        : "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart";
      const r = await fetch(url, {
        method: existing ? "PATCH" : "POST",
        headers: {
          Authorization: `Bearer ${googleState.accessToken}`,
          "Content-Type": `multipart/related; boundary=${boundary}`,
        },
        body,
      });
      if (!r.ok) throw new Error(`Drive HTTP ${r.status}`);
      toast("Subido a Google Drive");
    } catch (err) {
      toast(err.message);
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    await loadAll();
    render();
    setInterval(render, 1000);

    document.querySelectorAll("[data-close]").forEach((b) =>
      b.addEventListener("click", () => $(b.dataset.close).classList.add("hidden"))
    );
    $("search").addEventListener("input", render);
    $("btnAdd").addEventListener("click", () => $("addPanel").classList.remove("hidden"));
    $("btnImport").addEventListener("click", () => $("backupPanel").classList.remove("hidden"));
    $("btnSync").addEventListener("click", () => $("syncPanel").classList.remove("hidden"));

    $("addForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      services.push({
        id: crypto.randomUUID(),
        name: $("fName").value.trim(),
        secret: $("fSecret").value.trim().toUpperCase().replace(/[^A-Z2-7]/g, ""),
        otp: {
          account: $("fAccount").value.trim(),
          digits: Number($("fDigits").value),
          period: Number($("fPeriod").value || 30),
          algorithm: $("fAlgo").value,
          tokenType: "TOTP",
        },
      });
      await saveVault();
      $("addForm").reset();
      $("addPanel").classList.add("hidden");
      render();
      toast("Cuenta guardada");
    });

    $("importFile").addEventListener("change", async () => {
      const f = $("importFile").files?.[0];
      if (!f) return;
      try {
        pendingImport = JSON.parse(await f.text());
        pendingEncrypted = Boolean(pendingImport.servicesEncrypted);
        $("importPass").classList.toggle("hidden", !pendingEncrypted);
        $("btnDoImport").disabled = false;
      } catch {
        toast("Archivo inválido");
      }
    });

    $("btnDoImport").addEventListener("click", async () => {
      if (!pendingImport) return;
      try {
        const list = pendingEncrypted
          ? await decryptServices(pendingImport.servicesEncrypted, $("importPass").value)
          : pendingImport.services || [];
        let added = 0;
        for (const item of list) {
          if (!item.secret) continue;
          if (!services.some((x) => x.secret === item.secret && x.name === item.name)) {
            services.push({ ...item, id: item.id || crypto.randomUUID() });
            added++;
          }
        }
        await saveVault();
        $("backupPanel").classList.add("hidden");
        render();
        toast(`Importadas ${added} cuentas`);
      } catch {
        toast("Contraseña incorrecta o archivo inválido");
      }
    });

    $("btnExport").addEventListener("click", async () => {
      const pw = $("exportPass").value;
      const out = pw
        ? {
            schemaVersion: 4,
            appOrigin: "extension",
            groups,
            services: [],
            servicesEncrypted: await encryptServices(services, pw),
          }
        : { schemaVersion: 4, appOrigin: "extension", groups, services };
      const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "2fas-suite-backup.2fas";
      a.click();
    });

    $("btnGLogin").addEventListener("click", googleLogin);
    $("btnGPull").addEventListener("click", drivePull);
    $("btnGPush").addEventListener("click", drivePush);
    $("btnCheckUpdate").addEventListener("click", async () => {
      const st = $("updateStatus");
      st.textContent = "Comprobando en GitHub...";
      try {
        const r = await fetch(RELEASES_API, { headers: { Accept: "application/vnd.github+json" } });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const data = await r.json();
        const tag = data.tag_name || "";
        if (isNewerVersion(tag, APP_VERSION)) {
          const url = data.html_url || "https://github.com/cpm2608/twofas-suite/releases";
          st.textContent = "";
          const link = document.createElement("a");
          link.href = url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.style.color = "#ED1C24";
          link.textContent = `Nueva versión ${tag} disponible — descargar`;
          link.addEventListener("click", (ev) => {
            if (isAndroidBridge) {
              ev.preventDefault();
              window.AndroidBridge.openSystemBrowser(url);
            }
          });
          st.appendChild(link);
        } else {
          st.textContent = `✓ Estás en la última versión (v${APP_VERSION})`;
        }
      } catch (err) {
        st.textContent = `Error: ${err.message}`;
      }
    });
  });
})();
