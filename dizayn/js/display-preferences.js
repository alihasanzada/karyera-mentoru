// Apply the saved theme and language before the first paint.
(function () {
  try {
    const theme = localStorage.getItem("tema");
    if (theme === "dark" || (!theme && window.matchMedia("(prefers-color-scheme: dark)").matches)) {
      document.documentElement.setAttribute("data-theme", "dark");
    }
    const language = localStorage.getItem("dil");
    if (language === "en" || language === "ru") {
      document.documentElement.lang = language;
      document.documentElement.classList.add("i18n-pending");
      setTimeout(() => document.documentElement.classList.remove("i18n-pending"), 1500);
    }
  } catch {
    // The default theme and language still work when storage is blocked.
  }
})();
