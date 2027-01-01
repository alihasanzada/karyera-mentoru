(async () => {
  const status = document.getElementById("share-status");
  const score = document.getElementById("shared-score");
  const token = location.hash.slice(1);
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
    status.textContent = "Paylaşım linki etibarsızdır.";
    return;
  }
  try {
    const response = await fetch("/api/score-share/" + encodeURIComponent(token), {cache:"no-store", credentials:"omit"});
    if (!response.ok) throw new Error("Paylaşım mövcud deyil və ya müddəti bitib.");
    const data = await response.json();
    if (!Number.isInteger(data.score) || data.score < 0 || data.score > 100) throw new Error("Skor etibarsızdır.");
    score.textContent = data.score + "/100";
    score.hidden = false;
    status.textContent = "Karyera Mentoru tərəfindən hesablanan CV skoru";
  } catch (error) {
    status.textContent = error.message;
  }
})();
