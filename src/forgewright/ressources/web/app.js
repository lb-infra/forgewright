// Interface ForgeWright : tout se passe sans changer de page.
// - activité : pastille en bas à droite, visible seulement quand une tâche tourne ;
// - actions (démarrer, arrêter, supprimer...) : envoyées en arrière-plan, puis « Mes VMs » est relu au serveur ;
// - création : valeurs par défaut et résumé recalculés par le serveur à chaque changement.
(function () {
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const memoire = {
    lire: (c) => { try { return sessionStorage.getItem(c); } catch (e) { return null; } },
    ecrire: (c, v) => { try { sessionStorage.setItem(c, v); } catch (e) { /* navigation privée */ } },
  };

  async function appeler(adresse, options) {
    const o = Object.assign({ credentials: "same-origin", cache: "no-store" }, options || {});
    if (o.method === "POST") o.headers = Object.assign({ "X-ForgeWright": "1", "Content-Type": "application/x-www-form-urlencoded" }, o.headers || {});
    const r = await fetch(adresse, o);
    if (r.status === 423) { window.location.reload(); throw new Error("verrouillé"); }
    return r;
  }
  async function poster(adresse, corps) {
    const r = await appeler(adresse, { method: "POST", body: corps || "" });
    const d = await r.json().catch(() => ({ erreur: "Réponse illisible de ForgeWright." }));
    if (!r.ok) throw new Error(d.erreur || "Action refusée.");
    return d;
  }
  const HORS_LIGNE = "ForgeWright ne répond plus : relance-le par son icône.";
  const texteErreur = (e) => (e instanceof TypeError ? HORS_LIGNE : e.message);

  // Morceaux de page relus au serveur ------------------------------------------------------------------
  const mesVms = $("#mes-vms"), suivi = $("#suivi"), autres = $("#autres"), formulaire = $("#creation");

  let relecture = 0;
  async function relireVms() {
    if (!mesVms) return;
    const numero = ++relecture;
    const r = await appeler("/fragment/mes-vms");
    if (!r.ok || numero !== relecture) return;
    const html = await r.text();
    // Ce que l'utilisateur a ouvert ou tapé est relevé au dernier moment, puis remis en place.
    const fermes = new Set($$("details.groupe", mesVms).filter((d) => !d.open).map((d) => d.id));
    const bulle = $("details.suppression[open] form", mesVms);
    const garde = bulle && { action: bulle.getAttribute("action"), texte: $("[name=confirmer]", bulle).value,
                             focus: bulle.contains(document.activeElement) && document.activeElement.tagName };
    mesVms.innerHTML = html;
    $$("details.groupe", mesVms).forEach((d) => { if (fermes.has(d.id)) d.open = false; });
    const f = garde && $$("details.suppression form", mesVms).find((x) => x.getAttribute("action") === garde.action);
    if (f) {
      f.closest("details").open = true;
      $("[name=confirmer]", f).value = garde.texte;
      if (garde.focus) $(garde.focus === "INPUT" ? "[name=confirmer]" : "button", f).focus();
    }
  }
  async function relireSuivi() {
    if (!suivi || !suivi.dataset.suivi) return;
    const r = await appeler("/fragment/suivi/" + suivi.dataset.suivi);
    if (r.ok) suivi.innerHTML = await r.text();
  }
  async function relireAutres() {
    if (!autres || !autres.open) return;
    const r = await appeler("/fragment/autres");
    if (r.ok) $("#autres-contenu").innerHTML = await r.text();
  }
  if (autres) autres.addEventListener("toggle", () => relireAutres().catch(() => {}));

  async function relireTout() {
    await Promise.all([relireVms(), relireSuivi(), relireAutres()]);
    if (formulaire) apercu();
  }

  // Activité ----------------------------------------------------------------------------------------------
  const pastille = $("#activite"), liste = $("#activite-liste"), titre = $("#activite-titre");
  let finies = -1, enCours = -1, masquee = memoire.lire("fw-activite-masquee") || "", minuterie = 0;

  function ligne(t) {
    const a = document.createElement("a");
    a.className = "tache-ligne";
    a.href = "/tache/" + t.id;
    const nom = document.createElement("span");
    nom.className = "tache-titre";
    nom.textContent = t.titre;
    const barre = document.createElement("span"), rempli = document.createElement("span");
    barre.className = t.avancement === null ? "barre indeterminee" : "barre";
    if (t.avancement !== null) rempli.className = "rempli l" + Math.min(100, Math.floor(t.avancement / 5) * 5);
    barre.appendChild(rempli);
    const etat = document.createElement("span");
    etat.className = "tache-etat";
    etat.textContent = (t.etapes ? "étape " + t.etape + "/" + t.etapes + " - " : "") + (t.libelle || "démarrage...");
    a.append(nom, barre, etat);
    return a;
  }
  function afficherActivite(d) {
    if (!pastille) return;
    const ids = d.taches.map((t) => t.id).join(",");
    pastille.hidden = !d.en_cours || ids === masquee;
    const texte = d.en_cours + (d.en_cours > 1 ? " tâches en cours" : " tâche en cours");
    if ($("#activite-texte").textContent !== texte) $("#activite-texte").textContent = texte;
    pastille.dataset.ids = ids;
    liste.replaceChildren(...d.taches.map(ligne));
  }
  if (pastille) {
    titre.addEventListener("click", () => {
      liste.hidden = !liste.hidden;
      titre.setAttribute("aria-expanded", String(!liste.hidden));
    });
    $("#activite-fermer").addEventListener("click", () => {
      masquee = pastille.dataset.ids || "";   // une nouvelle tâche la fera revenir
      memoire.ecrire("fw-activite-masquee", masquee);
      pastille.hidden = true;
    });
  }
  async function activite() {
    clearTimeout(minuterie);
    let delai = 5000;
    try {
      const d = await (await appeler("/activite")).json();
      afficherActivite(d);
      if (d.en_cours) delai = 1500;
      const change = finies >= 0 && (d.finies !== finies || d.en_cours !== enCours);
      const fini = finies >= 0 && d.finies > finies;
      finies = d.finies; enCours = d.en_cours;
      if (change && mesVms) await relireTout();
      else if (fini && ($("[data-recharger]") || $("#iso"))) window.location.reload();
      else if (d.en_cours) await relireSuivi();
    } catch (e) { /* interface arrêtée : nouvel essai */ }
    minuterie = setTimeout(activite, delai);
  }
  if (pastille) {
    activite();
    // VM éteinte de l'intérieur ou depuis l'hyperviseur : l'état affiché suit.
    setInterval(() => { if (!document.hidden && mesVms) relireVms().catch(() => {}); }, 20000);
  }

  // Actions sans changer de page -----------------------------------------------------------------------------
  function erreurPres(element, message) {
    const hote = element.closest(".vm, .groupe, .modele-etat, .resume, .panneau") || element.parentElement;
    $$(".erreur-action", hote).forEach((x) => x.remove());
    const p = document.createElement("p");
    p.className = "alerte erreur-action";
    p.setAttribute("role", "alert");
    p.textContent = message;
    hote.appendChild(p);
  }
  function occuper(bouton) {
    bouton.dataset.texte = bouton.textContent;
    bouton.textContent = "En cours...";
    bouton.classList.add("occupe");
    bouton.disabled = true;
  }
  function liberer(bouton) {
    if (!bouton.isConnected) return;
    bouton.textContent = bouton.dataset.texte;
    bouton.classList.remove("occupe");
    bouton.disabled = false;
  }
  async function agir(bouton, adresse, corps) {
    occuper(bouton);
    const bulle = bouton.closest("details.suppression");
    try {
      const d = await poster(adresse, corps);
      if (bulle) bulle.open = false;
      if (/\/reprendre$/.test(adresse) && d.tache && suivi) {
        suivi.dataset.suivi = d.tache;
        suivi.scrollIntoView({ block: "center" });
      }
      if (mesVms) await relireTout();
      else if (!d.tache || $("#iso")) { window.location.reload(); return; }
      activite();
      if (mesVms) liberer(bouton);
    } catch (e) {
      liberer(bouton);
      erreurPres(bouton, texteErreur(e));
    }
  }
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.action) { ev.preventDefault(); agir(b, b.dataset.action); return; }
    if (b.dataset.voir !== undefined) {
      const champ = b.closest(".secret-champ"), secret = $(".secret", champ);
      secret.hidden = !secret.hidden;
      $(".points", champ).hidden = !secret.hidden;
      b.textContent = secret.hidden ? "Voir" : "Masquer";
      return;
    }
    if (b.dataset.ouvrir) {
      const bloc = document.getElementById(b.dataset.ouvrir);
      bloc.hidden = !bloc.hidden;
      b.setAttribute("aria-expanded", String(!bloc.hidden));
      if (!bloc.hidden) $("input", bloc).focus();
      return;
    }
    if (b.dataset.retirer) {
      b.closest(b.dataset.retirer).remove();
      apercu();
    }
  });
  document.addEventListener("submit", (ev) => {
    const f = ev.target;
    if (f.dataset.formulaire === undefined) return;
    ev.preventDefault();
    agir($("button:not([type=button])", f), f.getAttribute("action"), new URLSearchParams(new FormData(f)).toString());
  });
  // Une seule bulle de suppression ouverte à la fois ; Échap la referme.
  document.addEventListener("toggle", (ev) => {
    if (ev.target.matches && ev.target.matches("details.suppression") && ev.target.open) {
      $$("details.suppression[open]").forEach((d) => { if (d !== ev.target) d.open = false; });
    }
  }, true);
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    const d = $("details.suppression[open]");
    if (d) { d.open = false; $("summary", d).focus(); }
  });

  // Formulaire « Créer mon lab » --------------------------------------------------------------------------------
  let attente = 0, demande = 0;

  function systemes(modele) {
    if (modele.startsWith("winserver")) return ["serveur-windows", "windows"];
    return [{ debian13: "linux", win11: "windows" }[modele] || "libre"];
  }
  function montrer(element, visible) {
    element.hidden = !visible;
    $$("input,select,textarea", element).forEach((x) => { if (x.dataset.dns === undefined) x.disabled = !visible; });
  }
  function ajuster() {
    if (!formulaire) return;
    const choix = $("input[name=onglet]:checked", formulaire) || $("input[name=onglet]", formulaire);
    const onglet = choix.value;
    const hyperviseur = ($("input[name=hyperviseur]:checked", formulaire) || {}).value;
    $$("[data-onglet]", formulaire).forEach((x) => { x.hidden = x.dataset.onglet !== onglet; });
    $$("[data-hyperviseur]", formulaire).forEach((x) => { x.hidden = !!hyperviseur && x.dataset.hyperviseur !== hyperviseur; });
    $$("[data-hyperviseur-infra]", formulaire).forEach((x) => { x.disabled = x.dataset.hyperviseurInfra !== hyperviseur; });
    const reseau = $("[data-reseau]", formulaire);
    if (reseau && reseau.selectedOptions[0] && reseau.selectedOptions[0].disabled) reseau.value = "nat";
    const pareFeu = $("input[name=pare_feu]", formulaire).checked;
    $$("[data-avec-parefeu]", formulaire).forEach((x) => { x.hidden = !pareFeu; });
    $$("[data-sans-parefeu]", formulaire).forEach((x) => { x.hidden = pareFeu; });
    $("#machines").classList.toggle("sans-parefeu", !pareFeu);
    const cochees = $$("input[name=zone]:checked", formulaire).map((x) => x.value)
      .concat($$("input[name=zperso_nom]", formulaire).map((x) => x.value.trim().toLowerCase()).filter(Boolean));
    let annuaire = false;
    $$("[data-machine]", formulaire).forEach((m) => {
      const s = systemes($("[data-modele]", m).value);
      $$("[data-systemes]", m).forEach((x) => montrer(x, x.dataset.systemes.split(" ").some((y) => s.includes(y))));
      const disque = $("[data-disque]", m);
      disque.readOnly = !s.includes("libre");
      disque.title = disque.readOnly ? "Fixé par le modèle" : "";
      const ad = $("[data-ad]", m), dns = $("[data-dns]", m);
      if (dns) dns.checked = ad.checked && !ad.disabled;
      if (ad && ad.checked && !ad.disabled) annuaire = true;
      const domaine = $("[data-zone-infra]", m);
      if (domaine && reseau) montrer(domaine, reseau.value.startsWith("infra:") && !s.includes("libre"));
      const zone = $("[data-zone]", m);
      if (zone) {
        cochees.forEach((z) => { if (![...zone.options].some((o) => o.value === z)) zone.add(new Option(z, z)); });
        [...zone.options].forEach((o) => { o.hidden = o.value !== "" && !cochees.includes(o.value) && !o.selected; });
      }
      const choisies = $("[data-choisies]", m);
      if (choisies) {
        choisies.textContent = $$(".cases input:checked", m).filter((x) => !x.closest("[hidden]") && x.dataset.dns === undefined)
          .map((x) => x.parentElement.textContent.replace(/\s*\(.*\)/, "")).join(", ") || "aucune cochée";
      }
    });
    $$("[data-domaine]", formulaire).forEach((x) => { x.hidden = !(annuaire && onglet === "infra"); });
  }
  function remplir(d) {
    Object.keys(d.lignes).forEach((cle) => {
      const m = $(`[data-machine="${cle}"]`, formulaire), v = d.lignes[cle];
      if (!m) return;
      $$("[data-defaut]", m).forEach((x) => { x.placeholder = v[x.dataset.defaut] || ""; });
      const zone = $("[data-zone]", m);
      if (zone) zone.options[0].textContent = v.zone + " (auto)";
      const lu = (n) => { const x = $(`[data-defaut=${n}]`, m); return x.value.trim() || x.placeholder; };
      $("[data-ressources]", m).textContent = lu("processeurs") + " CPU, " + lu("memoire") + " Go de RAM, disque " + lu("disque") + " Go";
    });
    const poser = (s, t) => { const x = $(s, formulaire); if (x && t) x.placeholder = t; };
    poser("[data-defaut-lab]", d.lab); poser("[data-defaut-domaine]", d.domaine); poser("[data-defaut-netbios]", d.netbios);
    if (d.site) $$("[data-site]", formulaire).forEach((x) => { x.textContent = d.site; });
  }
  function corps() {
    // Les champs cachés d'une ligne ne comptent pas : ils sont désactivés par montrer().
    return new URLSearchParams(new FormData(formulaire)).toString();
  }
  function apercu() {
    if (!formulaire) return;
    ajuster();
    clearTimeout(attente);
    attente = setTimeout(async () => {
      const numero = ++demande;
      try {
        const d = await poster("/creer/apercu", corps());
        if (numero !== demande) return;
        remplir(d);
        const resume = $("#resume");
        if (resume.dataset.html !== d.resume) { resume.innerHTML = d.resume; resume.dataset.html = d.resume; }
      } catch (e) {
        if (numero === demande) erreurPres($("#resume button") || formulaire, texteErreur(e));
      }
    }, 250);
  }
  if (formulaire) {
    formulaire.addEventListener("input", apercu);
    formulaire.addEventListener("change", apercu);
    formulaire.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const bouton = $("#resume button.grand");
      if (!bouton || bouton.disabled) return;
      occuper(bouton);
      try {
        const d = await poster("/creer", corps());
        window.location.assign(d.page);
      } catch (e) {
        liberer(bouton);
        erreurPres(bouton, texteErreur(e));
      }
    });
    // Entrée dans un champ : pas de création par accident, il faut cliquer sur le bouton.
    formulaire.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && ev.target.tagName === "INPUT") ev.preventDefault();
    });
    let suivant = $$("#machines [data-machine]").length + 100;
    $("#ajouter-ligne").addEventListener("click", () => {
      const cle = "m" + suivant++;
      const modele = $("#modele-ligne").innerHTML.replaceAll("__cle__", cle);
      $("#machines").insertAdjacentHTML("beforeend", modele);
      apercu();
      $(`[data-machine="${cle}"] select`).focus();
    });
    $("#ajouter-zone").addEventListener("click", () => {
      $("#zones").insertAdjacentHTML("beforeend", $("#modele-zone").innerHTML);
      apercu();
      $("#zones .perso:last-child input").focus();
    });
    const depart = $("#depart");
    if (depart) depart.addEventListener("change", () => { window.location.assign(depart.dataset.lien + encodeURIComponent(depart.value)); });
    const fige = $("[data-fige]", formulaire);
    if (fige) fige.addEventListener("click", (ev) => ev.preventDefault());   // infra en place : le pare-feu ne se retire pas
    apercu();
    if (suivi && suivi.dataset.suivi) suivi.scrollIntoView({ block: "center" });
  }

  // Journal d'une tâche, en direct ----------------------------------------------------------------------------------
  const zone = document.getElementById("journal");
  if (zone && zone.dataset.fin === "0") {
    let deja = parseInt(zone.dataset.lignes || "0", 10);
    const suivre = async () => {
      try {
        const r = await appeler(zone.dataset.source + "?depuis=" + deja);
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
    };
    zone.scrollTop = zone.scrollHeight;
    setTimeout(suivre, 1200);
  }
})();
