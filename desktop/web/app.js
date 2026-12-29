(() => {
  "use strict";

  const SESSION_TOKEN = document.querySelector('meta[name="session-token"]')?.content || "";
  const RING_RADIUS = 16;
  const RING_CIRC = 2 * Math.PI * RING_RADIUS;

  const state = {
    services: [],
    groups: [],
    settings: {
      theme: "dark",
      hideCodesByDefault: false,
      showNextCode: true,
    },
    vaultPath: "",
    activeGroupId: "ALL",
    search: "",
    privacyOn: false,
    pendingImportJson: null,
    pendingImportEncrypted: false,
    refreshTimer: null,
  };

  const els = {};

  function $(id) {
    return document.getElementById(id);
  }

  function showToast(message) {
    const t = els.toast;
    t.textContent = message;
    t.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => t.classList.add("hidden"), 2300);
  }

  async function api(path, options = {}) {
    const headers = {
      "X-Session-Token": SESSION_TOKEN,
      ...(options.headers || {}),
    };
    if (options.body && typeof options.body === "object") {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    const res = await fetch(path, { ...options, headers });
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      throw new Error(data?.error || `Error HTTP ${res.status}`);
    }
    return data;
  }

  function applyTheme(theme) {
    const next = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    state.settings.theme = next;
  }

  function initials(name) {
    const clean = (name || "?").trim();
    const parts = clean.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return (parts[0][0] + parts[1][0]).toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function filteredServices() {
    const q = state.search.trim().toLowerCase();
    const groupMap = new Map(state.groups.map((g) => [g.id, g.name.toLowerCase()]));
    return state.services.filter((svc) => {
      if (state.activeGroupId === "NONE" && svc.groupId) return false;
      if (state.activeGroupId !== "ALL" && state.activeGroupId !== "NONE" && svc.groupId !== state.activeGroupId) {
        return false;
      }
      if (!q) return true;
      const gName = svc.groupId ? groupMap.get(svc.groupId) || "" : "";
      return (
        (svc.name || "").toLowerCase().includes(q) ||
        (svc.account || "").toLowerCase().includes(q) ||
        (svc.issuer || "").toLowerCase().includes(q) ||
        gName.includes(q)
      );
    });
  }

  function renderGroups() {
    const bar = els.groupsBar;
    bar.textContent = "";

    const makePill = (label, value, deletableId = null) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "group-pill" + (state.activeGroupId === value ? " active" : "");
      const span = document.createElement("span");
      span.textContent = label;
      btn.appendChild(span);

      btn.addEventListener("click", () => {
        state.activeGroupId = value;
        renderGroups();
        renderServices();
      });

      if (deletableId) {
        const del = document.createElement("span");
        del.className = "group-del";
        del.textContent = "×";
        del.title = "Eliminar grupo";
        del.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          if (!confirm(`¿Eliminar el grupo "${label}"? Las cuentas no se borrarán.`)) return;
          try {
            await api(`/api/groups/${encodeURIComponent(deletableId)}`, { method: "DELETE" });
            if (state.activeGroupId === deletableId) state.activeGroupId = "ALL";
            await fetchState();
            showToast("Grupo eliminado");
          } catch (err) {
            showToast(err.message);
          }
        });
        btn.appendChild(del);
      }
      return btn;
    };

    bar.appendChild(makePill(`Todos (${state.services.length})`, "ALL"));
    for (const g of state.groups) {
      const count = state.services.filter((s) => s.groupId === g.id).length;
      bar.appendChild(makePill(`${g.name} (${count})`, g.id, g.id));
    }

    const addPill = document.createElement("button");
    addPill.type = "button";
    addPill.className = "group-pill add-pill";
    addPill.textContent = "+ Grupo";
    addPill.addEventListener("click", () => openModal("groupModal"));
    bar.appendChild(addPill);

    // Sync group dropdown in add/edit service modal
    const sel = els.svcGroup;
    const prev = sel.value;
    sel.textContent = "";
    const noneOpt = document.createElement("option");
    noneOpt.value = "";
    noneOpt.textContent = "Sin grupo";
    sel.appendChild(noneOpt);
    for (const g of state.groups) {
      const opt = document.createElement("option");
      opt.value = g.id;
      opt.textContent = g.name;
      sel.appendChild(opt);
    }
    sel.value = prev;
  }

  function createCountdownRing(remaining, period) {
    const wrap = document.createElement("div");
    wrap.className = "ring-wrap";

    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 38 38");
    svg.classList.add("ring-svg");

    const bg = document.createElementNS(ns, "circle");
    bg.setAttribute("cx", "19");
    bg.setAttribute("cy", "19");
    bg.setAttribute("r", String(RING_RADIUS));
    bg.classList.add("ring-bg");

    const fg = document.createElementNS(ns, "circle");
    fg.setAttribute("cx", "19");
    fg.setAttribute("cy", "19");
    fg.setAttribute("r", String(RING_RADIUS));
    fg.classList.add("ring-fg");
    const ratio = period > 0 ? Math.max(0, Math.min(1, remaining / period)) : 0;
    fg.style.strokeDasharray = `${RING_CIRC}`;
    fg.style.strokeDashoffset = `${RING_CIRC * (1 - ratio)}`;
    if (remaining <= 5) {
      fg.classList.add("expiring");
    } else if (remaining <= 10) {
      fg.classList.add("warning");
    }

    svg.appendChild(bg);
    svg.appendChild(fg);

    const text = document.createElement("span");
    text.className = "ring-text";
    text.textContent = String(remaining);

    wrap.appendChild(svg);
    wrap.appendChild(text);
    return wrap;
  }

  async function copyCode(svc) {
    const value = svc.code;
    if (!value || value === "ERROR") return;
    let copied = false;
    try {
      await navigator.clipboard.writeText(value);
      copied = true;
    } catch {
      try {
        const res = await api("/api/clipboard", { method: "POST", body: { text: value } });
        copied = Boolean(res?.ok);
      } catch {
        copied = false;
      }
    }
    if (copied) {
      showToast(`Código de ${svc.name} copiado: ${svc.formattedCode}`);
    } else {
      showToast(`No se pudo copiar. Código: ${svc.formattedCode}`);
    }
  }

  function renderServices() {
    const list = els.servicesList;
    list.textContent = "";

    const total = state.services.length;
    els.serviceCount.textContent = `${total} ${total === 1 ? "cuenta" : "cuentas"}`;

    if (total === 0) {
      els.emptyState.classList.remove("hidden");
      return;
    }
    els.emptyState.classList.add("hidden");

    const items = filteredServices();
    if (items.length === 0) {
      const msg = document.createElement("div");
      msg.className = "empty-state";
      const p = document.createElement("p");
      p.textContent = "No hay cuentas que coincidan con tu búsqueda o filtro.";
      msg.appendChild(p);
      list.appendChild(msg);
      return;
    }

    const mask = state.privacyOn;
    const showNext = state.settings.showNextCode !== false;

    for (const svc of items) {
      const card = document.createElement("div");
      card.className = "service-card";
      card.title = "Haz clic para copiar el código";
      card.addEventListener("click", () => copyCode(svc));

      const avatar = document.createElement("div");
      avatar.className = "avatar";
      avatar.style.background = svc.color || "#ED1C24";
      avatar.textContent = initials(svc.name);

      const info = document.createElement("div");
      info.className = "service-info";

      const nameRow = document.createElement("div");
      nameRow.className = "service-name-row";

      const name = document.createElement("span");
      name.className = "service-name";
      name.textContent = svc.name;
      nameRow.appendChild(name);

      if (svc.tokenType === "HOTP") {
        const badge = document.createElement("span");
        badge.className = "service-badge";
        badge.textContent = `HOTP #${svc.counter}`;
        nameRow.appendChild(badge);
      } else if (svc.digits !== 6 || svc.algorithm !== "SHA1" || svc.period !== 30) {
        const badge = document.createElement("span");
        badge.className = "service-badge";
        badge.textContent = `${svc.digits}d · ${svc.algorithm}`;
        nameRow.appendChild(badge);
      }

      info.appendChild(nameRow);

      if (svc.account) {
        const acc = document.createElement("div");
        acc.className = "service-account";
        acc.textContent = svc.account;
        info.appendChild(acc);
      }

      const codeBlock = document.createElement("div");
      codeBlock.className = "code-block";

      const codeEl = document.createElement("div");
      codeEl.className = "totp-code";
      codeEl.textContent = svc.formattedCode;
      if (svc.tokenType === "TOTP") {
        if (svc.remaining <= 5) codeEl.classList.add("expiring");
        else if (svc.remaining <= 10) codeEl.classList.add("warning");
      }
      if (mask) codeEl.classList.add("masked");
      codeBlock.appendChild(codeEl);

      if (showNext && svc.tokenType === "TOTP" && svc.remaining <= 6 && svc.nextFormattedCode) {
        const nextEl = document.createElement("div");
        nextEl.className = "next-code";
        nextEl.textContent = `sig: ${svc.nextFormattedCode}`;
        codeBlock.appendChild(nextEl);
      }

      const timerControl =
        svc.tokenType === "HOTP"
          ? (() => {
              const btn = document.createElement("button");
              btn.type = "button";
              btn.className = "hotp-btn";
              btn.title = "Generar siguiente código HOTP";
              btn.textContent = "↻";
              btn.addEventListener("click", async (ev) => {
                ev.stopPropagation();
                try {
                  await api(`/api/services/${encodeURIComponent(svc.id)}/increment`, { method: "POST" });
                  await fetchState();
                } catch (err) {
                  showToast(err.message);
                }
              });
              return btn;
            })()
          : createCountdownRing(svc.remaining, svc.period);

      const actions = document.createElement("div");
      actions.className = "card-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "icon-btn";
      editBtn.title = "Editar";
      editBtn.textContent = "✎";
      editBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openEditService(svc);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-btn";
      delBtn.title = "Eliminar";
      delBtn.textContent = "🗑";
      delBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!confirm(`¿Eliminar la cuenta "${svc.name}"${svc.account ? ` (${svc.account})` : ""}?`)) return;
        try {
          await api(`/api/services/${encodeURIComponent(svc.id)}`, { method: "DELETE" });
          await fetchState();
          showToast("Cuenta eliminada");
        } catch (err) {
          showToast(err.message);
        }
      });

      actions.appendChild(editBtn);
      actions.appendChild(delBtn);

      card.appendChild(avatar);
      card.appendChild(info);
      card.appendChild(codeBlock);
      card.appendChild(timerControl);
      card.appendChild(actions);
      list.appendChild(card);
    }
  }

  async function fetchState() {
    try {
      const data = await api("/api/state");
      state.services = data.services || [];
      state.groups = data.groups || [];
      state.vaultPath = data.vaultPath || "";
      if (data.settings) {
        const firstLoad = !fetchState._loaded;
        state.settings = { ...state.settings, ...data.settings };
        applyTheme(state.settings.theme);
        if (firstLoad) {
          state.privacyOn = Boolean(state.settings.hideCodesByDefault);
          els.btnPrivacy.classList.toggle("active", state.privacyOn);
          fetchState._loaded = true;
        }
        els.optShowNext.checked = state.settings.showNextCode !== false;
        els.optHideCodes.checked = Boolean(state.settings.hideCodesByDefault);
      }
      els.vaultPathText.textContent = state.vaultPath;
      if (data.version && els.appVersionText) {
        els.appVersionText.textContent = `v${data.version}`;
      }
      const now = new Date();
      els.clockHint.textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      renderGroups();
      renderServices();
    } catch (err) {
      els.clockHint.textContent = "Sin conexión";
      console.error(err);
    }
  }

  function scheduleNextTick() {
    clearTimeout(state.refreshTimer);
    const msToNextSecond = 1020 - (Date.now() % 1000);
    state.refreshTimer = setTimeout(async () => {
      await fetchState();
      scheduleNextTick();
    }, msToNextSecond);
  }

  // Modals
  function openModal(id) {
    $(id).classList.remove("hidden");
  }

  function closeModal(id) {
    $(id).classList.add("hidden");
  }

  function updateTokenTypeFields() {
    const isHotp = els.svcType.value === "HOTP";
    els.periodField.classList.toggle("hidden", isHotp);
    els.counterField.classList.toggle("hidden", !isHotp);
  }

  function openAddService() {
    els.serviceModalTitle.textContent = "Agregar cuenta";
    els.svcId.value = "";
    els.svcOtpauth.value = "";
    els.otpauthRow.classList.remove("hidden");
    els.svcName.value = "";
    els.svcAccount.value = "";
    els.svcSecret.value = "";
    els.svcSecret.required = true;
    els.secretHint.textContent = "Puedes escribirla con o sin espacios.";
    els.svcType.value = "TOTP";
    els.svcDigits.value = "6";
    els.svcPeriod.value = "30";
    els.svcCounter.value = "0";
    els.svcAlgo.value = "SHA1";
    els.svcGroup.value = state.activeGroupId !== "ALL" && state.activeGroupId !== "NONE" ? state.activeGroupId : "";
    els.svcColor.value = "#ED1C24";
    updateTokenTypeFields();
    openModal("serviceModal");
    els.svcName.focus();
  }

  function openEditService(svc) {
    els.serviceModalTitle.textContent = "Editar cuenta";
    els.svcId.value = svc.id;
    els.svcOtpauth.value = "";
    els.otpauthRow.classList.add("hidden");
    els.svcName.value = svc.name || "";
    els.svcAccount.value = svc.account || "";
    els.svcSecret.value = "";
    els.svcSecret.required = false;
    els.secretHint.textContent = "Déjalo vacío para mantener la clave secreta actual.";
    els.svcType.value = svc.tokenType || "TOTP";
    els.svcDigits.value = String(svc.digits || 6);
    els.svcPeriod.value = String(svc.period || 30);
    els.svcCounter.value = String(svc.counter || 0);
    els.svcAlgo.value = svc.algorithm || "SHA1";
    els.svcGroup.value = svc.groupId || "";
    els.svcColor.value = svc.color || "#ED1C24";
    updateTokenTypeFields();
    openModal("serviceModal");
    els.svcName.focus();
  }

  // --- WebCrypto AES-256-GCM + PBKDF2-HMAC-SHA256 for .2fas encrypted backups ---
  function b64ToBytes(b64) {
    const bin = atob(b64.trim());
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  function bytesToB64(bytes) {
    let bin = "";
    const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
    return btoa(bin);
  }

  async function deriveAesKey(password, saltBytes, iterations = 10000) {
    const enc = new TextEncoder();
    const baseKey = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey(
      {
        name: "PBKDF2",
        salt: saltBytes,
        iterations,
        hash: "SHA-256",
      },
      baseKey,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"]
    );
  }

  async function decryptTwofasPayload(encryptedString, password) {
    const parts = encryptedString.split(":");
    if (parts.length !== 3) {
      throw new Error("Formato de respaldo cifrado no reconocido.");
    }
    const [dataB64, saltB64, ivB64] = parts;
    const dataBytes = b64ToBytes(dataB64);
    const saltBytes = b64ToBytes(saltB64);
    const ivBytes = b64ToBytes(ivB64);

    // 2FAS standard uses 10,000 iterations PBKDF2-HMAC-SHA256
    const key = await deriveAesKey(password, saltBytes, 10000);
    try {
      const plainBuf = await crypto.subtle.decrypt({ name: "AES-GCM", iv: ivBytes }, key, dataBytes);
      const text = new TextDecoder().decode(plainBuf);
      return JSON.parse(text);
    } catch {
      throw new Error("Contraseña incorrecta o archivo .2fas dañado.");
    }
  }

  async function encryptTwofasServices(servicesArray, password) {
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const key = await deriveAesKey(password, salt, 10000);
    const plaintext = new TextEncoder().encode(JSON.stringify(servicesArray));
    const cipherBuf = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plaintext);
    return `${bytesToB64(cipherBuf)}:${bytesToB64(salt)}:${bytesToB64(iv)}`;
  }

  function downloadFile(filename, content, mime = "application/json") {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function bindEvents() {
    document.querySelectorAll("[data-close]").forEach((el) => {
      el.addEventListener("click", () => closeModal(el.dataset.close));
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        document.querySelectorAll(".modal").forEach((m) => m.classList.add("hidden"));
      }
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        els.searchInput.focus();
      }
    });

    els.btnAdd.addEventListener("click", openAddService);
    els.emptyAddBtn.addEventListener("click", openAddService);
    els.emptyImportBtn.addEventListener("click", () => openModal("backupModal"));
    els.btnGoogle.addEventListener("click", async () => {
      openModal("googleModal");
      await refreshGoogleStatus();
    });
    els.btnBackup.addEventListener("click", () => openModal("backupModal"));
    els.btnSettings.addEventListener("click", () => openModal("settingsModal"));

    els.googleConfigForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        const status = await api("/api/google/config", {
          method: "POST",
          body: {
            clientId: els.googleClientId.value.trim(),
            clientSecret: els.googleClientSecret.value.trim(),
            scopeMode: els.googleScopeMode.value,
          },
        });
        els.googleClientSecret.value = "";
        renderGoogleStatus(status);
        showToast("Configuración de Google guardada");
      } catch (err) {
        showToast(err.message);
      }
    });

    els.btnGoogleLogin.addEventListener("click", async () => {
      try {
        const clientId = els.googleClientId.value.trim();
        if (clientId) {
          await api("/api/google/config", {
            method: "POST",
            body: {
              clientId,
              clientSecret: els.googleClientSecret.value.trim(),
              scopeMode: els.googleScopeMode.value,
            },
          });
          els.googleClientSecret.value = "";
        }
        await api("/api/google/login", { method: "POST", body: { openBrowser: true } });
        showToast("Abriendo tu navegador predeterminado para iniciar sesión en Google…");
        await refreshGoogleStatus();
        startGoogleLoginPolling();
      } catch (err) {
        showToast(err.message);
      }
    });

    els.btnGoogleLogout.addEventListener("click", async () => {
      if (!confirm("¿Cerrar sesión de Google Drive en 2FAS Desktop?")) return;
      try {
        const status = await api("/api/google/logout", { method: "POST", body: {} });
        renderGoogleStatus(status);
        showToast("Sesión de Google cerrada");
      } catch (err) {
        showToast(err.message);
      }
    });

    els.btnGooglePush.addEventListener("click", async () => {
      try {
        els.btnGooglePush.disabled = true;
        await api("/api/google/push", { method: "POST", body: {} });
        await refreshGoogleStatus();
        showToast("Respaldo subido a Google Drive");
      } catch (err) {
        showToast(err.message);
      } finally {
        els.btnGooglePush.disabled = false;
      }
    });

    els.btnGooglePull.addEventListener("click", async () => {
      try {
        els.btnGooglePull.disabled = true;
        const res = await api("/api/google/pull", { method: "POST", body: { replace: false } });
        await refreshGoogleStatus();
        await fetchState();
        showToast(`Sincronizado: ${res.added} cuentas nuevas (${res.skipped} omitidas)`);
      } catch (err) {
        showToast(err.message);
      } finally {
        els.btnGooglePull.disabled = false;
      }
    });

    els.btnPrivacy.addEventListener("click", () => {
      state.privacyOn = !state.privacyOn;
      els.btnPrivacy.classList.toggle("active", state.privacyOn);
      renderServices();
    });

    els.btnTheme.addEventListener("click", async () => {
      const next = state.settings.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      try {
        await api("/api/settings", { method: "POST", body: { theme: next } });
      } catch {
        /* ignore */
      }
    });

    els.searchInput.addEventListener("input", () => {
      state.search = els.searchInput.value;
      renderServices();
    });

    els.svcType.addEventListener("change", updateTokenTypeFields);

    els.btnParseUri.addEventListener("click", async () => {
      const uri = els.svcOtpauth.value.trim();
      if (!uri) return;
      try {
        const parsed = await api("/api/parse-otpauth", { method: "POST", body: { uri } });
        els.svcName.value = parsed.name || "";
        els.svcAccount.value = parsed.otp?.account || "";
        els.svcSecret.value = parsed.secret || "";
        els.svcType.value = parsed.otp?.tokenType || "TOTP";
        els.svcDigits.value = String(parsed.otp?.digits || 6);
        els.svcPeriod.value = String(parsed.otp?.period || 30);
        els.svcCounter.value = String(parsed.otp?.counter || 0);
        els.svcAlgo.value = parsed.otp?.algorithm || "SHA1";
        updateTokenTypeFields();
        showToast("Enlace otpauth:// leído correctamente");
      } catch (err) {
        showToast(err.message);
      }
    });

    els.serviceForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = els.svcId.value;
      const payload = {
        name: els.svcName.value.trim(),
        groupId: els.svcGroup.value || null,
        color: els.svcColor.value,
        otp: {
          account: els.svcAccount.value.trim(),
          issuer: els.svcName.value.trim(),
          tokenType: els.svcType.value,
          digits: Number(els.svcDigits.value),
          period: Number(els.svcPeriod.value || 30),
          counter: Number(els.svcCounter.value || 0),
          algorithm: els.svcAlgo.value,
        },
      };
      if (els.svcSecret.value.trim()) {
        payload.secret = els.svcSecret.value.trim();
      }
      try {
        if (id) {
          await api(`/api/services/${encodeURIComponent(id)}`, { method: "PUT", body: payload });
          showToast("Cuenta actualizada");
        } else {
          await api("/api/services", { method: "POST", body: payload });
          showToast("Cuenta agregada");
        }
        closeModal("serviceModal");
        await fetchState();
      } catch (err) {
        showToast(err.message);
      }
    });

    els.groupForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const name = els.groupName.value.trim();
      if (!name) return;
      try {
        await api("/api/groups", { method: "POST", body: { name } });
        els.groupName.value = "";
        closeModal("groupModal");
        await fetchState();
        showToast("Grupo creado");
      } catch (err) {
        showToast(err.message);
      }
    });

    // Import .2fas
    els.importFile.addEventListener("change", async () => {
      const file = els.importFile.files?.[0];
      if (!file) return;
      try {
        const text = await file.text();
        const json = JSON.parse(text);
        state.pendingImportJson = json;
        state.pendingImportEncrypted = typeof json.servicesEncrypted === "string" && json.servicesEncrypted.length > 0;
        els.importFileLabel.textContent = state.pendingImportEncrypted
          ? `🔒 ${file.name} (cifrado)`
          : `✓ ${file.name}`;
        els.importPasswordWrap.classList.toggle("hidden", !state.pendingImportEncrypted);
        els.btnDoImport.disabled = false;
      } catch {
        state.pendingImportJson = null;
        els.importFileLabel.textContent = "Archivo inválido — selecciona un .2fas o .json";
        els.btnDoImport.disabled = true;
      }
    });

    els.btnDoImport.addEventListener("click", async () => {
      if (!state.pendingImportJson) return;
      let payload = state.pendingImportJson;
      if (state.pendingImportEncrypted) {
        const pw = els.importPassword.value;
        if (!pw) {
          showToast("Introduce la contraseña del respaldo cifrado");
          return;
        }
        try {
          const decryptedServices = await decryptTwofasPayload(payload.servicesEncrypted, pw);
          payload = {
            ...payload,
            services: Array.isArray(decryptedServices) ? decryptedServices : decryptedServices.services || [],
          };
        } catch (err) {
          showToast(err.message);
          return;
        }
      }

      try {
        const stats = await api("/api/import", {
          method: "POST",
          body: { data: payload, replace: els.importReplace.checked },
        });
        closeModal("backupModal");
        els.importFile.value = "";
        els.importPassword.value = "";
        els.importFileLabel.textContent = "Seleccionar archivo .2fas";
        els.importPasswordWrap.classList.add("hidden");
        els.btnDoImport.disabled = true;
        state.pendingImportJson = null;
        await fetchState();
        showToast(`Importadas: ${stats.added} cuentas (${stats.skipped} omitidas)`);
      } catch (err) {
        showToast(err.message);
      }
    });

    // Export .2fas
    els.btnExportTwofas.addEventListener("click", async () => {
      try {
        const data = await api("/api/export");
        const pw = els.exportPassword.value;
        const stamp = new Date().toISOString().slice(0, 10);
        if (pw) {
          const encrypted = await encryptTwofasServices(data.services || [], pw);
          const out = {
            schemaVersion: data.schemaVersion || 4,
            appVersionCode: data.appVersionCode || 5000019,
            appVersionName: data.appVersionName || "5.4.0",
            appOrigin: "desktop",
            groups: data.groups || [],
            services: [],
            servicesEncrypted: encrypted,
          };
          downloadFile(`2fas-backup-encrypted-${stamp}.2fas`, JSON.stringify(out, null, 2));
          showToast("Respaldo .2fas cifrado descargado");
        } else {
          downloadFile(`2fas-backup-${stamp}.2fas`, JSON.stringify(data, null, 2));
          showToast("Respaldo .2fas descargado");
        }
      } catch (err) {
        showToast(err.message);
      }
    });

    els.btnExportUris.addEventListener("click", () => {
      if (state.services.length === 0) {
        showToast("No hay cuentas para exportar");
        return;
      }
      const lines = state.services.map((s) => s.otpauthUri).filter(Boolean).join("\n");
      const stamp = new Date().toISOString().slice(0, 10);
      downloadFile(`2fas-otpauth-${stamp}.txt`, lines, "text/plain;charset=utf-8");
      showToast("Lista otpauth:// exportada");
    });

    // Settings
    els.optShowNext.addEventListener("change", async () => {
      state.settings.showNextCode = els.optShowNext.checked;
      renderServices();
      await api("/api/settings", { method: "POST", body: { showNextCode: els.optShowNext.checked } });
    });

    els.optHideCodes.addEventListener("change", async () => {
      state.settings.hideCodesByDefault = els.optHideCodes.checked;
      state.privacyOn = els.optHideCodes.checked;
      els.btnPrivacy.classList.toggle("active", state.privacyOn);
      renderServices();
      await api("/api/settings", { method: "POST", body: { hideCodesByDefault: els.optHideCodes.checked } });
    });

    els.btnCheckUpdate.addEventListener("click", async () => {
      const box = els.updateStatusBox;
      box.classList.remove("hidden");
      box.textContent = "Comprobando última versión en GitHub...";
      try {
        const info = await api("/api/check-update");
        if (info.hasUpdate) {
          box.textContent = "";
          const msg = document.createElement("span");
          msg.textContent = `Nueva versión disponible: v${info.latestVersion} (actual: v${info.currentVersion}). `;
          const link = document.createElement("a");
          link.href = info.releaseUrl;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "Descargar desde GitHub Releases";
          link.style.color = "var(--accent)";
          box.append(msg, link);
        } else {
          box.textContent = `✓ Estás en la última versión (v${info.currentVersion}).`;
        }
      } catch (err) {
        box.textContent = err.message;
      }
    });

    els.btnClearAll.addEventListener("click", async () => {
      if (!confirm("¿Seguro que deseas eliminar TODAS las cuentas y grupos de la bóveda local?")) return;
      try {
        await api("/api/clear", { method: "POST", body: {} });
        closeModal("settingsModal");
        await fetchState();
        showToast("Bóveda vaciada");
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  function renderGoogleStatus(status) {
    if (!status) return;
    if (status.clientId && !els.googleClientId.value) {
      els.googleClientId.value = status.clientId;
    }
    if (status.scopeMode) {
      els.googleScopeMode.value = status.scopeMode;
    }
    els.btnGoogle.classList.toggle("active", Boolean(status.connected));
    els.googleConnectedBox.classList.toggle("hidden", !status.connected);
    els.googleEmailText.textContent = status.email || "Cuenta de Google conectada";
    if (status.lastSyncAt) {
      els.googleLastSyncText.textContent = `Última sincronización: ${new Date(status.lastSyncAt * 1000).toLocaleString()}`;
    } else {
      els.googleLastSyncText.textContent = "Aún sin sincronizar";
    }
    els.googleLoginProgress.classList.toggle("hidden", !status.loginInProgress);
    if (status.loginError) {
      els.googleLoginError.textContent = status.loginError;
      els.googleLoginError.classList.remove("hidden");
    } else {
      els.googleLoginError.classList.add("hidden");
    }
  }

  async function refreshGoogleStatus() {
    try {
      const status = await api("/api/google/status");
      renderGoogleStatus(status);
      return status;
    } catch {
      return null;
    }
  }

  function startGoogleLoginPolling() {
    clearInterval(startGoogleLoginPolling._timer);
    startGoogleLoginPolling._timer = setInterval(async () => {
      const status = await refreshGoogleStatus();
      if (!status || !status.loginInProgress) {
        clearInterval(startGoogleLoginPolling._timer);
        if (status?.connected) {
          showToast(`Sesión iniciada: ${status.email || "Google Drive"}`);
        }
      }
    }, 1500);
  }

  function init() {
    [
      "serviceCount",
      "btnPrivacy",
      "btnGoogle",
      "btnBackup",
      "btnTheme",
      "btnSettings",
      "btnAdd",
      "googleConnectedBox",
      "googleEmailText",
      "googleLastSyncText",
      "btnGooglePull",
      "btnGooglePush",
      "btnGoogleLogout",
      "googleLoginProgress",
      "googleLoginError",
      "googleConfigForm",
      "googleClientId",
      "googleClientSecret",
      "googleScopeMode",
      "btnGoogleLogin",
      "searchInput",
      "groupsBar",
      "emptyState",
      "emptyAddBtn",
      "emptyImportBtn",
      "servicesList",
      "clockHint",
      "serviceModalTitle",
      "serviceForm",
      "svcId",
      "otpauthRow",
      "svcOtpauth",
      "btnParseUri",
      "svcName",
      "svcAccount",
      "svcSecret",
      "secretHint",
      "svcType",
      "svcDigits",
      "periodField",
      "svcPeriod",
      "counterField",
      "svcCounter",
      "svcAlgo",
      "svcGroup",
      "svcColor",
      "importFile",
      "importFileLabel",
      "importPasswordWrap",
      "importPassword",
      "importReplace",
      "btnDoImport",
      "exportPassword",
      "btnExportTwofas",
      "btnExportUris",
      "groupForm",
      "groupName",
      "optShowNext",
      "optHideCodes",
      "vaultPathText",
      "appVersionText",
      "btnCheckUpdate",
      "updateStatusBox",
      "btnClearAll",
      "toast",
    ].forEach((id) => {
      els[id] = $(id);
    });

    bindEvents();
    fetchState().then(() => {
      refreshGoogleStatus();
      scheduleNextTick();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
