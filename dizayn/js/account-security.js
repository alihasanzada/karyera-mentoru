(() => {
  const byId = id => document.getElementById(id);
  const modal = byId("security-modal");
  const form = byId("security-form");
  const email = byId("recovery-email");
  const code = byId("recovery-code");
  const submit = byId("security-submit");
  const resend = byId("recovery-resend");
  const error = byId("security-error");
  let mode, timer, pending = false;

  function screen(next) {
    mode = next;
    const change = mode === "change";
    const request = mode === "request";
    const visible = {
      "recovery-email": !change, "recovery-code": mode === "reset",
      "current-password": change, "new-password": !request, "repeat-password": !request
    };
    for (const [id, show] of Object.entries(visible)) {
      byId(id + "-field").hidden = byId(id).disabled = !show;
    }
    email.readOnly = !request;
    byId("security-title").textContent = change ? "Şifrə və təhlükəsizlik" : "Şifrənin bərpası";
    byId("security-hint").textContent = change
      ? "Şifrəni dəyişəndə bütün cihazlardan çıxış ediləcək."
      : request ? "Hesabını açdığın e-poçt ünvanını yaz."
        : "Bu ünvanda hesab varsa, bərpa kodu göndəriləcək. Kod 5 dəqiqə qüvvədədir. Şifrəni yeniləyəndə bütün cihazlardan çıxış ediləcək.";
    submit.textContent = request ? "Kod göndər" : "Şifrəni yenilə";
    byId("logout-all").hidden = !change;
    byId("back-to-login").hidden = change;
    resend.hidden = mode !== "reset";
    error.textContent = "";
  }

  function openSecurity(next) {
    form.reset();
    screen(next);
    if (next === "request") {
      email.value = byId("login-email").value;
      byId("login-pass").value = "";
      authModal.close();
    }
    modal.showModal();
    (next === "request" ? email : byId("current-password")).focus();
  }

  function returnToLogin(message) {
    const address = email.value || getCurrentUser()?.email || "";
    modal.close();
    if (getCurrentUser()) {
      clearAccountState();
      renderUser();
      location.hash = "";
      updateView();
    }
    openAuth("tab-login");
    byId("login-email").value = address;
    byId("login-pass").value = "";
    byId("login-notice").textContent = message;
  }

  function countdown(seconds) {
    clearInterval(timer);
    const until = Date.now() + seconds * 1000;
    function tick() {
      const left = Math.ceil((until - Date.now()) / 1000);
      resend.disabled = left > 0 || pending;
      resend.textContent = "Kodu yenidən göndər" + (left > 0 ? " (" + left + " s)" : "");
      if (left <= 0 && !pending) clearInterval(timer);
    }
    tick();
    timer = setInterval(tick, 1000);
  }

  async function perform(action) {
    if (pending) return;
    error.textContent = "";
    const password = byId("new-password").value;
    if ((action === "reset" || action === "change") && password !== byId("repeat-password").value) {
      error.textContent = "Şifrələr uyğun gəlmir.";
      return;
    }
    pending = true;
    submit.disabled = true;
    const caption = submit.textContent;
    submit.textContent = "Gözlə…";
    try {
      if (action === "request") {
        const challenge = await sendJson("/api/auth/password/request", { email: email.value.trim() });
        screen("reset");
        countdown(challenge.resend_after);
        code.value = "";
        code.focus();
      } else if (action === "logout") {
        await sendJson("/api/auth/logout-all", {});
        returnToLogin("Bütün cihazlardan çıxış edildi.");
      } else {
        const proof = action === "reset" ? { email: email.value.trim(), code: code.value }
          : { current_password: byId("current-password").value };
        await sendJson("/api/auth/password/" + action, { ...proof, new_password: password });
        returnToLogin("Şifrə yeniləndi. Yeni şifrənlə daxil ol.");
      }
    } catch (err) {
      error.textContent = err.message;
    } finally {
      pending = false;
      submit.disabled = false;
      if (submit.textContent === "Gözlə…") submit.textContent = caption;
    }
  }

  byId("forgot-password").onclick = () => { if (!passwordPending) openSecurity("request"); };
  byId("account-security").onclick = () => openSecurity("change");
  byId("account-export").onclick = async event => {
    const button = event.currentTarget;
    const epoch = accountEpoch;
    if (!getCurrentUser() || button.disabled) return;
    button.disabled = true;
    try {
      const data = await api("/api/account/export");
      if (epoch !== accountEpoch) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
      const link = document.createElement("a");
      link.href = url;
      link.download = "karyera-mentoru-data.json";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (err) {
      if (epoch === accountEpoch) showToast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  };
  byId("clear-mentor-history").onclick = async event => {
    if (chatBusy) return showToast("Mentorun cavabını gözlə.", "error");
    if (!confirmUi("Bütün AI Mentor yazışmaları silinsin? Bu əməliyyatı geri qaytarmaq olmur.")) return;
    const button = event.currentTarget;
    const version = chatVersion;
    button.disabled = chatBusy = true;
    try {
      await api("/api/mentor/history", { method: "DELETE" });
      if (version !== chatVersion) return;
      resetChat();
      showToast("AI Mentor tarixçəsi silindi.", "success");
    } catch (err) {
      if (version === chatVersion) showToast(err.message, "error");
    } finally {
      if (version === chatVersion) chatBusy = false;
      button.disabled = false;
    }
  };
  byId("security-close").onclick = () => { if (!pending) modal.close(); };
  byId("back-to-login").onclick = () => { if (!pending) returnToLogin(""); };
  byId("logout-all").onclick = () => {
    if (!pending && confirmUi("Bu cihaz daxil olmaqla bütün cihazlardan çıxılsın?")) perform("logout");
  };
  resend.onclick = () => perform("request");
  form.onsubmit = event => {
    event.preventDefault();
    return perform(mode);
  };
  modal.addEventListener("cancel", event => { if (pending) event.preventDefault(); });
  modal.addEventListener("close", () => {
    clearInterval(timer);
    form.reset();
  });
})();
