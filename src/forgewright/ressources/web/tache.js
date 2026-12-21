// Suivi en direct d'une tâche : ajoute les nouvelles lignes du journal sans recharger la page.
// Sans JavaScript, la page se recharge toute seule (balise noscript).
(function () {
  const zone = document.getElementById("journal");
  if (!zone) return;
  const source = zone.dataset.source;
  let deja = parseInt(zone.dataset.lignes || "0", 10);
  async function suivre() {
    try {
      const reponse = await fetch(source + "?depuis=" + deja, { credentials: "same-origin", cache: "no-store" });
      if (!reponse.ok) return setTimeout(suivre, 4000);
      const donnees = await reponse.json();
      const enBas = zone.scrollHeight - zone.scrollTop - zone.clientHeight < 40;
      if (donnees.lignes.length) {
        zone.textContent += (zone.textContent && !zone.textContent.endsWith("\n") ? "\n" : "") + donnees.lignes.join("\n");
        deja += donnees.lignes.length;
        if (enBas) zone.scrollTop = zone.scrollHeight;
      }
      if (donnees.fin) return window.location.reload();
    } catch (e) { /* interface arrêtée ou coupure : nouvel essai */ }
    setTimeout(suivre, 2000);
  }
  zone.scrollTop = zone.scrollHeight;
  setTimeout(suivre, 1500);
})();
