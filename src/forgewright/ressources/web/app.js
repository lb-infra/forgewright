// Interface ForgeWright : panneau d'activité (avancement des tâches) et journal en direct d'une tâche.
(function () {
  const liste = document.getElementById("activite-liste");

  function ligne(t) {
    const a = document.createElement("a");
    a.className = "tache-ligne";
    a.href = "/tache/" + t.id;
    const titre = document.createElement("span");
    titre.className = "tache-titre";
    titre.textContent = t.titre;
    const barre = document.createElement("span");
    const rempli = document.createElement("span");
    if (t.avancement === null) {
      barre.className = "barre indeterminee";
    } else {
      barre.className = "barre" + (t.fin === "réussie" ? " ok" : t.fin ? " ko" : "");
      rempli.className = "rempli l" + Math.min(100, Math.floor(t.avancement / 5) * 5);
    }
    barre.appendChild(rempli);
    const etat = document.createElement("span");
    etat.className = "tache-etat";
    etat.textContent = t.fin || ((t.etapes ? "étape " + t.etape + "/" + t.etapes + " - " : "") + t.libelle);
    a.append(titre, barre, etat);
    return a;
  }

  let enCours = -1;
  async function activite() {
    try {
      const r = await fetch("/activite", { credentials: "same-origin", cache: "no-store" });
      if (r.ok) {
        const d = await r.json();
        if (liste && d.taches.length) liste.replaceChildren(...d.taches.map(ligne));
        // Une tâche vient de finir : la page (état des VM, modèles...) est rechargée, sauf la page d'une tâche.
        const saisie = [...document.querySelectorAll("input,select,textarea")].some(
          (x) => x.type !== "hidden" && x.type !== "radio" && x.type !== "checkbox" && x.value !== x.defaultValue);
        if (enCours > d.en_cours && !document.getElementById("journal") && !saisie) window.location.reload();
        enCours = d.en_cours;
      }
    } catch (e) { /* interface arrêtée : nouvel essai */ }
    setTimeout(activite, 3000);
  }
  activite();

  const zone = document.getElementById("journal");
  if (zone && zone.dataset.fin === "0") {
    let deja = parseInt(zone.dataset.lignes || "0", 10);
    async function suivre() {
      try {
        const r = await fetch(zone.dataset.source + "?depuis=" + deja, { credentials: "same-origin", cache: "no-store" });
        if (r.ok) {
          const d = await r.json();
          const enBas = zone.scrollHeight - zone.scrollTop - zone.clientHeight < 40;
          if (d.lignes.length) {
            zone.textContent += (zone.textContent && !zone.textContent.endsWith("\n") ? "\n" : "") + d.lignes.join("\n");
            deja += d.lignes.length;
            if (enBas) zone.scrollTop = zone.scrollHeight;
          }
          if (d.fin) return window.location.reload();
        }
      } catch (e) { /* nouvel essai */ }
      setTimeout(suivre, 1500);
    }
    zone.scrollTop = zone.scrollHeight;
    setTimeout(suivre, 1200);
  }
})();
