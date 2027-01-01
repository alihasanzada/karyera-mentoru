/* =========================================================
   Yeniliklər (önizləmə)
   1. Basılan düymənin yazısı bir anlıq parlayır (toxunma ekranları üçün də)
   3. Nəticə kartı: canvas-da çəkilir, PNG/JPG/PDF endirilir, paylaşılır
   ========================================================= */
(function () {
  "use strict";

  var toast = function (msg, type) {
    if (typeof window.showToast === "function") window.showToast(msg, type);
  };
  // Seçilmiş dilə tərcümə (js/i18n.js yüklənməyibsə, mətn olduğu kimi qalır)
  var T = function (s) { return window.kmT ? window.kmT(s) : s; };

  /* ---------- 1. Basılan düymə: qısa parıltı ---------- */
  var GLOW_SELECTOR = ".btn, .tab, .link-btn, .nav-links a, .footer-links a, .chat-chips button, .km-share-btn, .km-dl-btn";
  document.addEventListener("pointerdown", function (e) {
    var el = e.target.closest(GLOW_SELECTOR);
    if (!el) return;
    el.classList.add("km-pressed");
    setTimeout(function () { el.classList.remove("km-pressed"); }, 550);
  });

  /* ---------- 3. Nəticə kartı ---------- */
  var W = 1080, H = 1350;
  var modal = document.getElementById("km-card"); // nəticənin içindəki kart bloku
  var img = document.getElementById("km-card-img");
  var linkInput = document.getElementById("km-link");
  var dlLabel = document.getElementById("km-download-label");
  var format = "png";
  var canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  var current = null; // { score, major, date, verdict, bars }

  function readResult() {
    var num = document.getElementById("result-number");
    var score = Math.round(Number(num && num.dataset.count) || 0);
    var meta = (document.getElementById("result-meta").textContent || "").split(" · ");
    // Faylın adı (ola bilər ki, şəxsi ad daşıyır) karta düşmür
    var major = meta.length >= 3 ? meta[meta.length - 2] : (meta[1] || "");
    var date = meta.length >= 2 ? meta[meta.length - 1] : "";
    var verdict = (document.getElementById("result-verdict").textContent || "").trim();
    var bars = Array.prototype.map.call(document.querySelectorAll("#result-bars li"), function (li) {
      return {
        name: (li.querySelector(".bar-label span") || {}).textContent || "",
        value: Number((li.querySelector(".bar-label strong") || {}).textContent) || 0
      };
    }).slice(0, 4);
    return { score: score, major: major, date: date, verdict: verdict, bars: bars };
  }

  function scoreColor(s) {
    if (s >= 75) return "#B9F227";
    if (s >= 50) return "#F5B83D";
    return "#FF6B6B";
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function wrapText(ctx, text, x, y, maxW, lineH, maxLines) {
    var words = text.split(/\s+/), line = "", lines = [];
    words.forEach(function (w) {
      var test = line ? line + " " + w : w;
      if (ctx.measureText(test).width > maxW && line) { lines.push(line); line = w; }
      else line = test;
    });
    if (line) lines.push(line);
    if (lines.length > maxLines) {
      lines = lines.slice(0, maxLines);
      lines[maxLines - 1] = lines[maxLines - 1].replace(/\s*\S*$/, "") + "…";
    }
    lines.forEach(function (l, i) { ctx.fillText(l, x, y + i * lineH); });
    return lines.length;
  }

  function loadLogo() {
    return new Promise(function (resolve) {
      var logo = new Image();
      logo.onload = function () { resolve(logo); };
      logo.onerror = function () { resolve(null); };
      logo.src = "assets/favicon.svg";
    });
  }

  function drawCard(data) {
    var fontsReady = document.fonts && document.fonts.load
      ? Promise.all([
          document.fonts.load("700 80px 'Space Grotesk'"),
          document.fonts.load("500 30px 'IBM Plex Sans'"),
          document.fonts.load("500 24px 'IBM Plex Mono'")
        ]).catch(function () {})
      : Promise.resolve();

    return Promise.all([fontsReady, loadLogo()]).then(function (res) {
      if (current !== data) return;
      var logo = res[1];
      var ctx = canvas.getContext("2d");
      var DISPLAY = "'Space Grotesk', 'Segoe UI', sans-serif";
      var SANS = "'IBM Plex Sans', 'Segoe UI', sans-serif";
      var MONO = "'IBM Plex Mono', Consolas, monospace";
      var color = scoreColor(data.score);

      // Fon
      ctx.fillStyle = "#090B10";
      ctx.fillRect(0, 0, W, H);
      var glow = ctx.createRadialGradient(W / 2, 470, 40, W / 2, 470, 620);
      glow.addColorStop(0, "rgba(74, 98, 255, 0.38)");
      glow.addColorStop(1, "rgba(74, 98, 255, 0)");
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, W, H);

      // İncə tor
      ctx.strokeStyle = "rgba(255,255,255,0.04)";
      ctx.lineWidth = 1;
      for (var gx = 0; gx <= W; gx += 60) { ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, H); ctx.stroke(); }
      for (var gy = 0; gy <= H; gy += 60) { ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(W, gy); ctx.stroke(); }

      // Çərçivə
      roundRect(ctx, 28, 28, W - 56, H - 56, 36);
      ctx.strokeStyle = "rgba(255,255,255,0.10)";
      ctx.lineWidth = 2;
      ctx.stroke();

      // Başlıq
      ctx.textBaseline = "alphabetic";
      ctx.fillStyle = "#9AA8FF";
      ctx.font = "500 26px " + MONO;
      ctx.fillText(T("CV ANALİZİ NƏTİCƏSİ"), 90, 130);
      if (data.date) {
        ctx.textAlign = "right";
        ctx.fillStyle = "#9097A8";
        ctx.fillText(data.date, W - 90, 130);
        ctx.textAlign = "left";
      }

      // İxtisas
      ctx.fillStyle = "#EEF0F5";
      ctx.font = "700 52px " + DISPLAY;
      wrapText(ctx, data.major || T("CV analizi"), 90, 205, W - 180, 60, 2);

      // Bal dairəsi
      var cx = W / 2, cy = 520, r = 170;
      ctx.lineCap = "round";
      ctx.lineWidth = 26;
      ctx.strokeStyle = "rgba(255,255,255,0.08)";
      ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
      ctx.strokeStyle = color;
      ctx.shadowColor = color;
      ctx.shadowBlur = 30;
      ctx.beginPath();
      ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * Math.max(0.01, data.score / 100));
      ctx.stroke();
      ctx.shadowBlur = 0;

      ctx.textAlign = "center";
      ctx.fillStyle = "#FFFFFF";
      ctx.font = "700 150px " + DISPLAY;
      ctx.fillText(String(data.score), cx, cy + 40);
      ctx.fillStyle = "#9097A8";
      ctx.font = "500 32px " + MONO;
      ctx.fillText("/ 100", cx, cy + 95);

      // Rəy
      if (data.verdict) {
        ctx.fillStyle = color;
        ctx.font = "600 34px " + SANS;
        wrapText(ctx, data.verdict, cx, 790, W - 220, 44, 2);
      }
      ctx.textAlign = "left";

      // Kateqoriyalar
      var by = 900;
      data.bars.forEach(function (b, i) {
        var y = by + i * 70;
        ctx.fillStyle = "#C9CEDA";
        ctx.font = "500 27px " + SANS;
        ctx.fillText(b.name, 90, y);
        ctx.textAlign = "right";
        ctx.fillStyle = "#FFFFFF";
        ctx.font = "600 27px " + MONO;
        ctx.fillText(String(b.value), W - 90, y);
        ctx.textAlign = "left";
        roundRect(ctx, 90, y + 14, W - 180, 12, 6);
        ctx.fillStyle = "rgba(255,255,255,0.08)";
        ctx.fill();
        roundRect(ctx, 90, y + 14, Math.max(12, (W - 180) * b.value / 100), 12, 6);
        ctx.fillStyle = b.value >= 70 ? "#B9F227" : "#F5B83D";
        ctx.fill();
      });

      // Alt hissə: Karyera Mentoru
      ctx.strokeStyle = "rgba(255,255,255,0.10)";
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(90, 1196); ctx.lineTo(W - 90, 1196); ctx.stroke();

      var brandY = 1268;
      ctx.font = "700 46px " + DISPLAY;
      var brand = "Karyera Mentoru";
      var tw = ctx.measureText(brand).width;
      var logoSize = 58, gap = 18;
      var startX = (W - (logoSize + gap + tw)) / 2;
      if (logo) ctx.drawImage(logo, startX, brandY - 46, logoSize, logoSize);
      ctx.fillStyle = "#FFFFFF";
      ctx.fillText(brand, startX + logoSize + gap, brandY);

      return canvas;
    });
  }

  function shareUrl() {
    return linkInput.value;
  }

  var sharedId = "";
  var sharePending = false;
  function resetShareIfChanged() {
    var id = document.getElementById("result").dataset.evaluationId || "";
    if (id !== sharedId || document.getElementById("result").hidden) {
      sharedId = id;
      linkInput.value = "";
    }
    return id;
  }
  async function ensureShareUrl() {
    var id = resetShareIfChanged();
    if (!id || document.getElementById("result").hidden) throw new Error("Paylaşmaq üçün saxlanmış CV analizini aç.");
    if (linkInput.value) return linkInput.value;
    if (sharePending) throw new Error("Link hazırlanır. Bir az gözlə.");
    sharePending = true;
    try {
      var response = await fetch("/api/score-share/" + encodeURIComponent(id), { method: "POST", credentials: "same-origin" });
      if (!response.ok) throw new Error("Paylaşım linki yaradıla bilmədi.");
      var data = await response.json();
      if (resetShareIfChanged() !== id || document.getElementById("result").hidden) throw new Error("Analiz dəyişdi.");
      var url = new URL("score.html", location.href);
      url.hash = data.token;
      linkInput.value = url.href;
      return linkInput.value;
    } finally { sharePending = false; }
  }

  function shareText(d) {
    var major = d.major ? " (" + T(d.major) + ")" : "";
    var lang = window.kmLang ? window.kmLang() : "az";
    if (lang === "en") return "My CV score: " + d.score + "/100" + major + ". I checked my CV with Karyera Mentoru — check yours:";
    if (lang === "ru") return "Мой балл резюме: " + d.score + "/100" + major + ". Я проверил(а) резюме в Karyera Mentoru — проверь и своё:";
    return "CV skorum: " + d.score + "/100" + major + ". Karyera Mentoru ilə CV-ni yoxladım, sən də yoxla:";
  }

  function shareFileHint(appName) {
    var lang = window.kmLang ? window.kmLang() : "az";
    if (lang === "en") return "Card downloaded and text copied. Add it to a new post on " + appName + ".";
    if (lang === "ru") return "Карточка скачана, текст скопирован. Добавьте её в новую публикацию в " + appName + ".";
    return "Kart endirildi və mətn kopyalandı. " + appName + "-da yeni paylaşıma əlavə et.";
  }

  // Nəticə göstəriləndə kart avtomatik çəkilir
  var lastKey = "";
  window.kmClearResultCard = function () {
    clearTimeout(refreshTimer);
    lastKey = "";
    current = null;
    img.removeAttribute("src");
    linkInput.value = "";
    canvas.getContext("2d").clearRect(0, 0, W, H);
  };

  function refreshCard() {
    resetShareIfChanged();
    if (document.getElementById("result").hidden) return;
    var data = readResult();
    if (!data.score && !data.bars.length) return;
    var key = JSON.stringify(data);
    if (key === lastKey) return;
    lastKey = key;
    current = data;
    drawCard(data).then(function () {
      if (current !== data) return;
      img.src = canvas.toDataURL("image/png");
      resetShareIfChanged();
    });
  }

  var refreshTimer = null;
  function scheduleRefresh() {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refreshCard, 120);
  }

  function fileBase() {
    return "karyera-mentoru-cv-" + (current ? current.score : "") ;
  }

  function downloadBlob(blob, name) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  function canvasBlob(type, quality) {
    return new Promise(function (resolve) { canvas.toBlob(resolve, type, quality); });
  }

  // Tək səhifəli PDF: JPEG şəkli birbaşa PDF-ə yerləşdirilir (kitabxanasız)
  function makePdf() {
    return canvasBlob("image/jpeg", 0.95).then(function (jpg) { return jpg.arrayBuffer(); }).then(function (buf) {
      var jpeg = new Uint8Array(buf);
      var pw = 540, ph = 675; // pt (1080×1350 piksel, 2x)
      var enc = new TextEncoder();
      var parts = [], offsets = [], length = 0;
      function push(x) { var b = typeof x === "string" ? enc.encode(x) : x; parts.push(b); length += b.length; }
      function obj(n, body) { offsets[n] = length; push(n + " 0 obj\n"); body(); push("\nendobj\n"); }
      var content = "q " + pw + " 0 0 " + ph + " 0 0 cm /Im0 Do Q";

      push("%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");
      obj(1, function () { push("<< /Type /Catalog /Pages 2 0 R >>"); });
      obj(2, function () { push("<< /Type /Pages /Kids [3 0 R] /Count 1 >>"); });
      obj(3, function () {
        push("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " + pw + " " + ph + "] " +
          "/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>");
      });
      obj(4, function () {
        push("<< /Type /XObject /Subtype /Image /Width " + W + " /Height " + H +
          " /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length " + jpeg.length + " >>\nstream\n");
        push(jpeg);
        push("\nendstream");
      });
      obj(5, function () { push("<< /Length " + content.length + " >>\nstream\n" + content + "\nendstream"); });

      var xref = length;
      var x = "xref\n0 6\n0000000000 65535 f \n";
      for (var i = 1; i <= 5; i++) x += String(offsets[i]).padStart(10, "0") + " 00000 n \n";
      push(x + "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + xref + "\n%%EOF");
      return new Blob(parts, { type: "application/pdf" });
    });
  }

  function download() {
    if (!current) return;
    var job;
    if (format === "pdf") job = makePdf().then(function (b) { downloadBlob(b, fileBase() + ".pdf"); });
    else if (format === "jpg") job = canvasBlob("image/jpeg", 0.95).then(function (b) { downloadBlob(b, fileBase() + ".jpg"); });
    else job = canvasBlob("image/png").then(function (b) { downloadBlob(b, fileBase() + ".png"); });
    job.then(function () { toast("Kart endirildi (" + format.toUpperCase() + ")."); });
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () { return fallbackCopy(text); });
    }
    return Promise.resolve(fallbackCopy(text));
  }

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    ta.remove();
    return ok;
  }

  function openWindow(url) {
    window.open(url, "_blank", "noopener,noreferrer,width=640,height=640");
  }

  // Instagram və TikTok: telefonda sistem paylaşma menyusu, kompüterdə endir + mətn kopyala
  function shareAsFile(appName, appUrl) {
    var text = shareText(current) + " " + shareUrl();
    canvasBlob("image/png").then(function (blob) {
      var file = new File([blob], fileBase() + ".png", { type: "image/png" });
      if (navigator.canShare && navigator.canShare({ files: [file] })) {
        navigator.share({ files: [file], text: text }).catch(function () {});
        return;
      }
      downloadBlob(blob, file.name);
      copyText(text).then(function () {
        toast(shareFileHint(appName));
        openWindow(appUrl);
      });
    });
  }

  function share(target) {
    if (!current) return;
    if (!shareUrl()) { toast("Əvvəlcə paylaşım linkini yarat.", "error"); return; }
    var url = encodeURIComponent(shareUrl());
    var text = encodeURIComponent(shareText(current));
    switch (target) {
      case "linkedin": openWindow("https://www.linkedin.com/sharing/share-offsite/?url=" + url); break;
      case "whatsapp": openWindow("https://wa.me/?text=" + text + "%20" + url); break;
      case "x": openWindow("https://x.com/intent/post?text=" + text + "&url=" + url); break;
      case "facebook": openWindow("https://www.facebook.com/sharer/sharer.php?u=" + url); break;
      case "instagram": shareAsFile("Instagram", "https://www.instagram.com/"); break;
      case "tiktok": shareAsFile("TikTok", "https://www.tiktok.com/upload"); break;
    }
  }

  if (modal) {
    // Nəticə bloku açılanda və ya bal/ixtisas dəyişəndə kartı yenilə
    var resultEl = document.getElementById("result");
    var observer = new MutationObserver(function () {
      resetShareIfChanged();
      if (!resultEl.hidden) scheduleRefresh();
    });
    observer.observe(resultEl, { attributes: true, attributeFilter: ["hidden", "data-evaluation-id"] });
    observer.observe(document.getElementById("result-number"), { attributes: true, attributeFilter: ["data-count"] });
    observer.observe(document.getElementById("result-meta"), { childList: true, characterData: true, subtree: true });
    observer.observe(document.getElementById("result-bars"), { childList: true });
    if (!resultEl.hidden) scheduleRefresh();

    // Dil dəyişəndə kartı yeni dildə yenidən çək
    document.addEventListener("km:lang", function () {
      lastKey = "";
      if (!resultEl.hidden) scheduleRefresh();
    });

    modal.addEventListener("click", function (e) {
      var f = e.target.closest(".km-dl-btn");
      if (f) {
        format = f.dataset.format;
        modal.querySelectorAll(".km-dl-btn").forEach(function (b) { b.setAttribute("aria-pressed", String(b === f)); });
        dlLabel.textContent = format.toUpperCase() + " kimi endir";
      }
      var s = e.target.closest("[data-share]");
      if (s) share(s.dataset.share);
    });
    document.getElementById("km-download").addEventListener("click", download);
    document.getElementById("km-copy").addEventListener("click", async function () {
      try {
        var url = await ensureShareUrl();
        var ok = await copyText(url);
        toast(ok ? "Link kopyalandı." : "Kopyalamaq alınmadı, linki əl ilə seç.", ok ? "success" : "error");
      } catch (error) { toast(error.message, "error"); }
    });
    document.getElementById("km-revoke").addEventListener("click", async function () {
      var id = resetShareIfChanged();
      if (!id || sharePending) return;
      sharePending = true;
      try {
        var response = await fetch("/api/score-share/" + encodeURIComponent(id), {method: "DELETE", credentials: "same-origin"});
        if (!response.ok) throw new Error("Link ləğv edilmədi.");
        if (resetShareIfChanged() === id) linkInput.value = "";
        toast("Paylaşım linki ləğv edildi.", "success");
      } catch (error) { toast(error.message, "error"); }
      finally { sharePending = false; }
    });
  }
})();
