(() => {
  const byId = id => document.getElementById(id);
  const signup = byId("signup-verification");
  const signupForm = byId("signup-verification-form");
  const signupStatus = byId("signup-verification-status");
  const signupResend = byId("signup-resend");
  const panel = byId("account-identity");
  const status = byId("account-identity-status");
  const emailRequest = byId("account-email-request");
  const emailVerify = byId("account-email-verify");
  const avatarForm = byId("account-avatar-form");
  const avatarRemove = byId("account-avatar-remove");
  const avatarPreview = byId("account-avatar-preview");
  const erase = byId("account-delete-form");
  const googleForm = byId("account-google-form");
  const base = "/api/account";
  let pendingSignup = "";
  let proposedEmail = "";
  let signupBusy = false;
  let busy = false;
  let cooldown;
  let avatarUrl = "";
  let avatarKey = "";
  let avatarRequest = 0;
  let google = null;

  async function googleStatus() {
    google = await api("/api/auth/google/status");
    byId("google-label").textContent = google.enabled ? "Google ilə daxil ol (TEMPORARY)" : "Google ilə davam et · Tezliklə";
    byId("account-google-settings").hidden = !google.enabled && !google.linked;
    byId("account-google-submit").textContent = google.linked ? "Google bağlantısını sil" : "Google hesabını bağla";
    return google;
  }

  async function googleSignIn() {
    const button = byId("google-btn");
    if (button.disabled) return;
    button.disabled = true;
    try {
      const options = await googleStatus();
      if (!options.enabled) {
        googleNote.textContent = "Google ilə giriş hazırda aktiv deyil.";
        return;
      }
      location.assign((await api("/api/auth/google/start", {method: "POST"})).url);
    } catch (error) {
      googleNote.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  async function googleCallback() {
    const hash = location.hash;
    if (hash === "#authenticator-verify") {
      history.replaceState(null, "", location.pathname + location.search);
      pendingCabinet = true;
      window.kmAccountFactors?.showPrompt();
      return;
    }
    if (!hash.startsWith("#google-")) return;
    history.replaceState(null, "", location.pathname + location.search);
    if (hash === "#google-linked" && apiUser) {
      goToCabinet();
      showToast("Google hesabı bağlandı.", "success");
      return;
    }
    pendingCabinet = true;
    openAuth("tab-login");
    if (hash === "#google-verify") {
      try {
        showOtpScreen(await api("/api/auth/google/otp"));
        return;
      } catch (error) {
        googleNote.textContent = error.message;
        return;
      }
    }
    googleNote.textContent = hash === "#google-link-required"
      ? "Əvvəlcə e-poçtla daxil ol və Google hesabını hesab ayarlarında bağla."
      : "Google hesabını təsdiqləmək mümkün olmadı.";
  }

  function applyAvatar() {
    const holder = byId("user-avatar");
    if (avatarUrl && apiUser) {
      const picture = document.createElement("img");
      picture.alt = "";
      picture.src = avatarUrl;
      holder.replaceChildren(picture);
      avatarPreview.src = avatarUrl;
    } else {
      if (apiUser) holder.textContent = userLabel(apiUser).charAt(0).toUpperCase();
      avatarPreview.removeAttribute("src");
    }
    avatarPreview.hidden = avatarRemove.hidden = !avatarUrl;
  }

  async function avatar(force = false) {
    if (!apiUser) return;
    const key = String(accountEpoch) + ":" + apiUser.id;
    if (!force && avatarKey === key) {
      applyAvatar();
      return;
    }
    avatarKey = key;
    const request = ++avatarRequest;
    const epoch = accountEpoch;
    try {
      const response = await fetch(base + "/avatar", {credentials: "same-origin", cache: "no-store"});
      const image = response.ok && response.status !== 204 ? await response.blob() : null;
      if (request !== avatarRequest || epoch !== accountEpoch) return;
      if (!response.ok) avatarKey = "";
      if (avatarUrl) URL.revokeObjectURL(avatarUrl);
      avatarUrl = image ? URL.createObjectURL(image) : "";
      applyAvatar();
    } catch {
      if (request === avatarRequest) avatarKey = "";
    }
  }

  function lockResend(seconds) {
    clearTimeout(cooldown);
    signupResend.disabled = true;
    cooldown = setTimeout(() => { signupResend.disabled = false; }, Math.max(1, seconds) * 1000);
  }

  function verifySignup(email, data) {
    pendingSignup = email;
    registerForm.reset();
    if (authModal.open) authModal.close();
    signupForm.reset();
    byId("signup-destination").textContent = email;
    signupStatus.textContent = "";
    lockResend(data.resend_after || 60);
    if (!signup.open) signup.showModal();
    signupForm.elements.code.focus();
  }

  signupForm.onsubmit = async event => {
    event.preventDefault();
    if (!pendingSignup || signupBusy) return;
    const email = pendingSignup;
    const submit = signupForm.querySelector('button[type="submit"]');
    signupBusy = submit.disabled = true;
    signupStatus.textContent = "Yüklənir…";
    try {
      await sendJson("/api/auth/signup/verify", {email, code: signupForm.elements.code.value.trim()});
      if (signup.open && pendingSignup === email) {
        signup.close();
        finishSignup(email);
      }
    } catch (error) {
      if (signup.open) signupStatus.textContent = error.message;
    } finally {
      signupBusy = submit.disabled = false;
    }
  };
  signupResend.onclick = async () => {
    if (!pendingSignup || signupBusy) return;
    signupBusy = signupResend.disabled = true;
    try {
      const data = await sendJson("/api/auth/signup/resend", {email: pendingSignup});
      if (signup.open) {
        signupStatus.textContent = "Yeni kod göndərildi.";
        lockResend(data.resend_after || 60);
      }
    } catch (error) {
      if (signup.open) {
        signupStatus.textContent = error.message;
        if (error.retryAfter) lockResend(error.retryAfter);
        else signupResend.disabled = false;
      }
    } finally {
      signupBusy = false;
    }
  };
  byId("signup-verification-close").onclick = () => signup.close();
  signup.addEventListener("close", () => {
    if (signup.open) return;
    pendingSignup = "";
    signupForm.reset();
    byId("signup-destination").textContent = "";
    clearTimeout(cooldown);
  });

  function resetPanel() {
    for (const form of [emailRequest, emailVerify, avatarForm, erase, googleForm]) form.reset();
    emailVerify.hidden = true;
    proposedEmail = "";
    status.textContent = "";
  }

  async function mutate(action, done, button) {
    if (!apiUser || !panel.open || busy) return;
    const epoch = accountEpoch;
    const active = () => panel.open && epoch === accountEpoch;
    busy = button.disabled = true;
    status.textContent = "Yüklənir…";
    try {
      const result = await action();
      if (active()) done(result);
    } catch (error) {
      if (active()) status.textContent = error.message;
    } finally {
      busy = button.disabled = false;
    }
  }

  byId("account-identity-open").onclick = () => {
    if (!apiUser || panel.open) return;
    resetPanel();
    panel.showModal();
    avatar();
    googleStatus().catch(() => {});
    window.kmAccountFactors?.loadSettings();
  };
  byId("account-identity-close").onclick = () => { if (!busy) panel.close(); };
  panel.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  panel.addEventListener("close", () => { if (!panel.open) resetPanel(); });

  emailRequest.onsubmit = event => {
    event.preventDefault();
    const email = emailRequest.elements.email.value.trim();
    const password = emailRequest.elements.password.value;
    emailRequest.elements.password.value = "";
    mutate(() => sendJson(base + "/email/request", {email, password}), () => {
      proposedEmail = email;
      emailVerify.hidden = false;
      emailVerify.elements.code.focus();
      status.textContent = "Yeni ünvana təsdiq kodu göndərildi.";
    }, emailRequest.querySelector('button[type="submit"]'));
  };
  emailVerify.onsubmit = event => {
    event.preventDefault();
    const email = proposedEmail;
    if (!email) return;
    mutate(() => sendJson(base + "/email/verify", {email, code: emailVerify.elements.code.value.trim()}), () => {
      clearAccountState();
      renderUser();
      updateView();
      openAuth("tab-login");
      byId("login-email").value = email;
      byId("login-notice").textContent = "E-poçt dəyişdirildi. Yeni ünvanla daxil ol.";
    }, emailVerify.querySelector('button[type="submit"]'));
  };
  avatarForm.onsubmit = event => {
    event.preventDefault();
    const file = avatarForm.elements.photo.files[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      status.textContent = "Profil şəkli maksimum 2 MB ola bilər.";
      return;
    }
    const body = new FormData();
    body.set("file", file);
    mutate(() => api(base + "/avatar", {method: "PUT", body}), () => {
      avatarForm.reset();
      status.textContent = "Profil şəkli saxlanıldı.";
      avatar(true);
    }, avatarForm.querySelector('button[type="submit"]'));
  };
  avatarRemove.onclick = () => mutate(() => api(base + "/avatar", {method: "DELETE"}), () => {
    status.textContent = "Profil şəkli silindi.";
    avatar(true);
  }, avatarRemove);
  googleForm.onsubmit = event => {
    event.preventDefault();
    if (!google) return;
    const linked = google.linked;
    const password = googleForm.elements.password.value;
    googleForm.reset();
    mutate(() => sendJson("/api/auth/google/link", {password}, linked ? "DELETE" : "POST"), data => {
      if (linked) {
        status.textContent = "Google bağlantısı silindi.";
        googleStatus().catch(() => {});
      } else location.assign(data.url);
    }, byId("account-google-submit"));
  };
  erase.onsubmit = event => {
    event.preventDefault();
    if (!confirmUi("Hesab və saxlanmış məlumatlar birdəfəlik silinsin?")) return;
    const data = {confirm_email: erase.elements.email.value.trim(), password: erase.elements.password.value};
    erase.elements.password.value = "";
    mutate(() => sendJson(base, data, "DELETE"), () => {
      clearAccountState();
      renderUser();
      updateView();
      showToast("Hesab silindi.", "success");
    }, erase.querySelector('button[type="submit"]'));
  };

  window.kmAccountIdentity = {
    verifySignup, avatar, googleSignIn, googleCallback,
    reset() {
      avatarRequest++;
      avatarKey = "";
      if (avatarUrl) URL.revokeObjectURL(avatarUrl);
      avatarUrl = "";
      avatarPreview.removeAttribute("src");
      window.kmAccountFactors?.reset();
      if (panel.open) panel.close();
      if (signup.open) signup.close();
    },
  };
  if (apiMode) googleStatus().catch(() => {});
})();
