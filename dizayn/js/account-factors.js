(() => {
  const byId = id => document.getElementById(id);
  const factorPath = "/api/auth/authenticator";
  const keyPath = "/api/auth/passkeys";
  const factorForm = byId("account-factor-form");
  const keyForm = byId("account-passkey-form");
  const prompt = byId("authenticator-prompt");
  const promptForm = byId("authenticator-prompt-form");
  const factorStatus = byId("account-factor-status");
  const keyStatus = byId("account-passkey-status");
  const promptStatus = byId("authenticator-prompt-status");
  const passkeySignIn = byId("passkey-sign-in");
  const codes = byId("account-backup-codes");
  const seed = byId("account-factor-seed");
  const canUseKeys = Boolean(window.PublicKeyCredential && navigator.credentials);
  let factorEnabled = false;
  let settingUp = false;

  function buttons() {
    byId("account-factor-code-label").hidden = !settingUp && !factorEnabled;
    byId("account-factor-setup").hidden = factorEnabled;
    byId("account-factor-enable").hidden = !settingUp || factorEnabled;
    byId("account-factor-rotate").hidden = byId("account-factor-disable").hidden = !factorEnabled;
  }

  function clearSecrets() {
    factorForm.reset();
    keyForm.reset();
    seed.textContent = codes.textContent = "";
    seed.hidden = codes.hidden = byId("account-backup-note").hidden = true;
    settingUp = false;
    buttons();
  }

  async function loadFactor() {
    const epoch = accountEpoch;
    const data = await api(factorPath + "/settings");
    if (epoch !== accountEpoch) return;
    byId("account-factor-settings").hidden = !data.configured && !data.enabled;
    factorEnabled = data.enabled;
    factorStatus.textContent = data.enabled ? "Autentifikator aktivdir." : "Autentifikator deaktivdir.";
    if (data.enabled) factorStatus.append(" ", String(data.backup_codes_remaining), " ",
      document.createTextNode("ehtiyat kodu qalıb."));
    buttons();
  }

  async function run(button, status, action) {
    if (button.disabled) return;
    const epoch = accountEpoch;
    button.disabled = true;
    status.textContent = "Yüklənir…";
    try {
      const result = await action();
      return epoch === accountEpoch ? result : null;
    } catch (error) {
      if (epoch === accountEpoch) status.textContent = error.message;
      return null;
    } finally {
      button.disabled = false;
    }
  }

  const factorAction = (id, suffix, mode, requireCode) => {
    const button = byId(id);
    button.onclick = async () => {
      const form = factorForm.elements;
      form.code.required = requireCode;
      form.code.pattern = "[0-9]{6}";
      if (!factorForm.reportValidity()) return;
      const input = {password: form.password.value};
      if (requireCode) input.code = form.code.value.trim();
      form.password.value = form.code.value = "";
      if (suffix === "/settings" && !confirmUi("Autentifikator və ehtiyat kodları deaktiv edilsin?")) return;
      const data = await run(button, factorStatus, () => sendJson(factorPath + suffix, input, mode));
      if (!data || !byId("account-identity").open) return;
      if (data.manual_key) {
        settingUp = true;
        seed.hidden = false;
        seed.textContent = data.manual_key;
        factorStatus.textContent = "Açarı autentifikator tətbiqinə daxil et və son kodu yaz.";
        buttons();
        form.code.focus();
        return;
      }
      clearSecrets();
      await loadFactor();
      if (data.backup_codes && byId("account-identity").open) {
        codes.textContent = data.backup_codes.join("\n");
        codes.hidden = byId("account-backup-note").hidden = false;
      }
    };
  };
  factorAction("account-factor-setup", "/setup", "POST", false);
  factorAction("account-factor-enable", "/enable", "POST", true);
  factorAction("account-factor-rotate", "/backup-codes", "POST", true);
  factorAction("account-factor-disable", "/settings", "DELETE", true);

  function decode(value) {
    return Uint8Array.from(atob(value.replaceAll("-", "+").replaceAll("_", "/")), c => c.charCodeAt(0));
  }

  function encode(bytes) {
    if (bytes === null) return null;
    const view = new Uint8Array(bytes);
    let value = "";
    for (const byte of view) value += String.fromCharCode(byte);
    return btoa(value).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
  }

  function asOptions(raw, registration) {
    const parse = registration ? PublicKeyCredential.parseCreationOptionsFromJSON :
      PublicKeyCredential.parseRequestOptionsFromJSON;
    if (parse) return parse.call(PublicKeyCredential, raw);
    const options = {...raw, challenge: decode(raw.challenge)};
    for (const key of ["excludeCredentials", "allowCredentials"]) {
      if (options[key]) options[key] = options[key].map(item => ({...item, id: decode(item.id)}));
    }
    if (registration) options.user = {...raw.user, id: decode(raw.user.id)};
    return options;
  }

  function serialize(credential, registration) {
    if (credential.toJSON) return credential.toJSON();
    const result = {clientDataJSON: encode(credential.response.clientDataJSON)};
    if (registration) {
      result.attestationObject = encode(credential.response.attestationObject);
      result.transports = credential.response.getTransports?.() || [];
    } else {
      result.authenticatorData = encode(credential.response.authenticatorData);
      result.signature = encode(credential.response.signature);
      result.userHandle = encode(credential.response.userHandle);
    }
    return {
      id: credential.id, rawId: encode(credential.rawId), type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment,
      clientExtensionResults: credential.getClientExtensionResults(), response: result,
    };
  }

  async function browserCredential(raw, registration) {
    const options = {publicKey: asOptions(raw, registration)};
    try {
      const credential = registration ? await navigator.credentials.create(options) : await navigator.credentials.get(options);
      if (credential) return serialize(credential, registration);
    } catch (error) {
      if (!["NotAllowedError", "AbortError", "InvalidStateError"].includes(error.name)) throw error;
    }
    throw Error("Giriş açarı əməliyyatı tamamlanmadı.");
  }

  async function loadKeys() {
    if (!canUseKeys) return;
    const epoch = accountEpoch;
    const capability = await api(keyPath + "/status");
    if (epoch !== accountEpoch) return;
    byId("account-passkey-settings").hidden = !capability.enabled;
    if (!capability.enabled) return;
    const rows = await api(keyPath);
    if (epoch !== accountEpoch) return;
    const list = byId("account-passkey-list");
    list.replaceChildren(...rows.map(row => {
      const entry = document.createElement("li");
      const label = document.createElement("strong");
      label.textContent = row.label;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "btn btn-ghost";
      remove.textContent = "Giriş açarını sil";
      remove.onclick = async () => {
        const input = keyForm.elements.password;
        if (!input.reportValidity()) return;
        if (!confirmUi("Bu giriş açarı silinsin?")) return;
        const password = input.value;
        input.value = "";
        const removed = await run(remove, keyStatus, () => sendJson(keyPath + "/" + encodeURIComponent(row.id), {password}, "DELETE"));
        if (removed) {
          keyStatus.textContent = "Giriş açarı silindi.";
          await loadKeys();
        }
      };
      entry.append(label, " ", remove);
      return entry;
    }));
  }

  keyForm.onsubmit = async event => {
    event.preventDefault();
    const input = {password: keyForm.elements.password.value, label: keyForm.elements.label.value.trim()};
    keyForm.elements.password.value = "";
    const result = await run(keyForm.querySelector("button"), keyStatus, async () => {
      const options = await sendJson(keyPath + "/register/options", input);
      return sendJson(keyPath + "/register/verify", {credential: await browserCredential(options, true)});
    });
    if (result) {
      keyForm.reset();
      keyStatus.textContent = "Giriş açarı əlavə edildi.";
      await loadKeys();
    }
  };

  passkeySignIn.onclick = async () => {
    const result = await run(passkeySignIn, googleNote, async () => {
      const options = await api(keyPath + "/login/options", {method: "POST"});
      return sendJson(keyPath + "/login/verify", {credential: await browserCredential(options, false)});
    });
    if (!result || !authModal.open) return;
    if (result.authenticator_required) await finishSignIn(result);
    else if (Number.isInteger(result.expires_in)) showOtpScreen(result);
    else await finishSignIn(result);
  };

  function showPrompt() {
    if (authModal.open) authModal.close();
    promptForm.reset();
    promptStatus.textContent = "";
    if (!prompt.open) prompt.showModal();
    promptForm.elements.code.focus();
  }

  promptForm.onsubmit = async event => {
    event.preventDefault();
    const code = promptForm.elements.code.value.trim();
    promptForm.elements.code.value = "";
    const user = await run(promptForm.querySelector("button"), promptStatus,
      () => sendJson(factorPath + "/verify", {code}));
    if (user && prompt.open) {
      prompt.close();
      await finishSignIn(user);
    }
  };
  byId("authenticator-prompt-close").onclick = () => {
    if (!promptForm.querySelector("button").disabled) prompt.close();
  };
  prompt.addEventListener("cancel", event => {
    if (promptForm.querySelector("button").disabled) event.preventDefault();
  });
  byId("account-identity").addEventListener("close", clearSecrets);
  window.kmAccountFactors = {
    showPrompt,
    loadSettings() {
      loadFactor().catch(error => { factorStatus.textContent = error.message; });
      loadKeys().catch(error => { keyStatus.textContent = error.message; });
    },
    reset() {
      clearSecrets();
      prompt.close();
    },
  };
  if (apiMode && canUseKeys) api(keyPath + "/status").then(data => {
    passkeySignIn.hidden = !data.enabled;
  }).catch(() => {});
})();
