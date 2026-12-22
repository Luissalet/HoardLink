// Hoard Hub — the way to the yearbook (/yearbook) from the Hub's own page: the command palette, and a line at home while the
// year ends.
(() => {
  "use strict";
  const es = () => { try { return (localStorage.getItem("hub.lang") || navigator.language || "en").startsWith("es"); } catch { return false; } };
  const tr = (a, b) => (es() ? a : b), now = new Date(), year = now.getMonth() < 1 ? now.getFullYear() - 1 : now.getFullYear();
  (window.HubPaletteSources ||= []).push(() => [{
    id: "go:yearbook", mode: "both", group: tr("Ir a", "Go to"), title: tr("Anuario", "Yearbook"), detail: tr("Un año, un mes o un proyecto, con tus cosas", "A year, a month or a project, with your things"),
    keywords: "tu año resumen del año album pdf yearbook year review", icon: "arrow", run: () => { location.href = "/yearbook"; } }]);
  if (now.getMonth() !== 11 && now.getMonth() !== 0) return;
  const place = () => {
    const foot = document.querySelector(".hub-home-footer");
    if (!foot || foot.querySelector(".hub-yearbook-link")) return;
    const a = document.createElement("a");
    a.className = "hub-text-link hub-yearbook-link";
    a.href = "/yearbook";
    a.textContent = tr(`Tu anuario de ${year}`, `Your ${year} yearbook`);
    foot.prepend(a);
  };
  new MutationObserver(place).observe(document.getElementById("hub-landing") ?? document.body, { childList: true, subtree: true });
  place();
})();
