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
  const mesVms = $("#mes-vms-liste"), suivi = $("#suivi"), autres = $("#autres"), formulaire = $("#creation");

  let relecture = 0;
  async function relireVms() {
    if (!mesVms) return;
    const numero = ++relecture;
    const r = await appeler("/fragment/mes-vms");
    if (!r.ok || numero !== relecture) return;
    const html = await r.text();
    // Ce que l'utilisateur a ouvert ou tapé est relevé au dernier moment, puis remis en place.
    const volets = new Map($$("details.volet", mesVms).map((d) => [d.id, { ouvert: d.open, detail: $("[data-detail] > .detail", d), source: $("[data-detail]", d).dataset.source, html: $("[data-detail]", d).dataset.html }]));
    const actif = document.activeElement && mesVms.contains(document.activeElement) ? document.activeElement : null;
    mesVms.innerHTML = html;
    $$("details.volet", mesVms).forEach((d) => {
      const avant = volets.get(d.id);
      if (!avant) return;
      d.open = avant.ouvert;
      d.dataset.etat = avant.ouvert ? "1" : "0";
      if (avant.detail) { const hote = $("[data-detail]", d); hote.append(avant.detail); hote.dataset.source = avant.source; hote.dataset.html = avant.html; }
    });
    if (actif && actif.isConnected) actif.focus();
    const fin = $("[data-fin-seance]");
    if (fin) {
      const n = +($("[data-allumees]", mesVms) || { dataset: {} }).dataset.allumees || 0;
      fin.hidden = !n;
    }
  }
  // Volets : ouverts ou repliés d'une fois sur l'autre (gardé par ForgeWright, le navigateur n'y suffit pas).
  if (mesVms) mesVms.addEventListener("toggle", (ev) => {
    const d = ev.target;
    if (!d.matches || !d.matches("details.volet")) return;
    const etat = d.open ? "1" : "0";
    if (d.dataset.etat === etat) return;   // simple affichage, pas un clic
    d.dataset.etat = etat;
    poster(d.dataset.volet, "ouvert=" + etat).catch(() => {});
  }, true);

  async function ouvrirPanneau(bouton) {
    const adresse = bouton.dataset.panneau, volet = bouton.closest("details.volet") || $("[data-hote]"), hote = $("[data-detail]", volet);
    if (hote.dataset.source === adresse && hote.firstChild) { fermerPanneau(hote); return; }
    const r = await appeler(adresse);
    if (!r.ok) { erreurPres(bouton, "Détails indisponibles."); return; }
    hote.innerHTML = hote.dataset.html = await r.text();
    hote.dataset.source = adresse;
    volet.open = true;
    hote.scrollIntoView({ block: "nearest", behavior: "smooth" });
    const fermer = $("[data-fermer]", hote);
    if (fermer) fermer.focus({ preventScroll: true });
  }
  function fermerPanneau(hote) { hote.replaceChildren(); delete hote.dataset.source; }
  async function relirePanneaux() {   // après une action : dates et boutons du panneau ouvert à jour
    await Promise.all($$("[data-detail]", mesVms || document).filter((h) => h.dataset.source).map(async (h) => {
      const r = await appeler(h.dataset.source);
      if (!r.ok) { fermerPanneau(h); return; }
      const html = await r.text();
      if (html === h.dataset.html) return;   // rien de neuf : un mot de passe affiché le reste
      const saisie = h.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName);
      if (!saisie) h.innerHTML = h.dataset.html = html;
    }));
  }
  async function relireSuivi() {
    if (!suivi) return;
    const r = await appeler("/fragment/suivi");
    if (!r.ok) return;
    const html = await r.text();
    if (suivi.dataset.html !== html) { suivi.innerHTML = html; suivi.dataset.html = html; }
  }
  async function relireAutres() {
    if (!autres || !autres.open) return;
    const r = await appeler("/fragment/autres");
    if (r.ok) $("#autres-contenu").innerHTML = await r.text();
  }
  if (autres) autres.addEventListener("toggle", () => relireAutres().catch(() => {}));

  async function relireTout() {
    await Promise.all([relireVms(), relireSuivi(), relireAutres(), relireListes()]);
    if (mesVms) await relirePanneaux();
    await relirePareFeu();
    if (formulaire) apercu();
  }

  // Projet choisi : ses zones dans « Réseau », son pare-feu dans « Mon PC » -------------------------------------
  const projet = $("[data-projet-choix]");
  async function relireListes() {
    if (!projet) return;
    const choisi = projet.value, reseau = $("[data-reseau]", formulaire), zone = reseau.value;
    const r = await appeler("/fragment/listes?projet=" + encodeURIComponent(choisi));
    if (!r.ok) return;
    const d = await r.json();
    if (document.activeElement !== projet) { projet.innerHTML = d.projets; projet.value = choisi; if (!projet.value) projet.value = "sans"; }
    if (document.activeElement !== reseau) { reseau.innerHTML = d.reseaux; reseau.value = zone; }
  }
  let zonesVues = "";
  function ajusterReseau() {
    // Seules les zones du projet et de l'hyperviseur choisis restent ; une zone neuve est prise d'office.
    const reseau = $("[data-reseau]", formulaire), hyperviseur = ($("input[name=hyperviseur]:checked", formulaire) || {}).value;
    const zones = [...reseau.options].filter((o) => o.dataset.projet);
    zones.forEach((o) => { o.hidden = o.disabled = o.dataset.projet !== projet.value || o.dataset.hyperviseurInfra !== hyperviseur; });
    const libres = zones.filter((o) => !o.disabled), cle = libres.map((o) => o.value).join();
    const pris = reseau.selectedOptions[0];
    if (!pris || pris.disabled) reseau.value = libres.length ? libres[0].value : "nat";
    else if (cle !== zonesVues && libres.length && !pris.dataset.projet) reseau.value = libres[0].value;
    zonesVues = cle;
  }
  async function relirePareFeu() {
    const hote = $("#pare-feu");
    if (!hote || !projet) return;
    const hyperviseur = ($("input[name=hyperviseur]:checked", formulaire) || {}).value || "";
    const r = await appeler("/fragment/pare-feu?projet=" + encodeURIComponent(projet.value) + "&hyperviseur=" + hyperviseur);
    if (!r.ok) return;
    const html = await r.text();
    if (hote.dataset.html === html) return;   // rien de neuf : les cases cochées restent
    hote.innerHTML = html;
    hote.dataset.html = html;
  }

  // Activité ----------------------------------------------------------------------------------------------
  const attendue = $("[data-tache]");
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
      if (attendue) {   // page qui attend la fin d'une tâche : elle avance avec elle, puis se recharge
        const t = d.taches.find((x) => x.id === attendue.dataset.tache);
        if (!t) { window.location.reload(); return; }
        $("[data-libelle]", attendue).textContent = (t.etapes ? "Étape " + t.etape + " sur " + t.etapes + " : " : "") + (t.libelle || "démarrage...");
        if (t.avancement !== null) $("[data-niveau] .rempli", attendue).className = "rempli l" + Math.min(100, Math.floor(t.avancement / 5) * 5);
      }
      if (d.en_cours) delai = 1500;
      const change = finies >= 0 && (d.finies !== finies || d.en_cours !== enCours);
      const fini = finies >= 0 && d.finies > finies;
      finies = d.finies; enCours = d.en_cours;
      if (change && mesVms) await relireTout();
      else if ($("[data-hote]") && (change || $("[data-suivre]"))) await relirePanneaux();
      else if (fini && ($("[data-recharger]") || $("#iso"))) window.location.reload();
      else if (d.en_cours) {
        await relireSuivi();
        if (suivi && suivi.childElementCount) await relireVms();
        if (mesVms && $("[data-suivre]", mesVms)) await relirePanneaux();
      }
    } catch (e) { /* interface arrêtée : nouvel essai */ }
    minuterie = setTimeout(activite, delai);
  }
  if (pastille) {
    activite();
    // VM éteinte de l'intérieur ou depuis l'hyperviseur : l'état affiché suit.
    setInterval(() => { if (!document.hidden && mesVms) relireVms().catch(() => {}); }, 20000);
  }

  // Temps de l'entraînement : écoulé, ou restant dans la phase en cours (à zéro, la page montre la phase suivante) ------
  const duree = (minutes) => (minutes < 60 ? minutes + " min" : Math.floor(minutes / 60) + " h " + String(minutes % 60).padStart(2, "0"));
  function chronos() {
    $$("[data-depuis]").forEach((x) => { x.textContent = duree(Math.max(0, Math.floor((Date.now() - x.dataset.depuis) / 60000))); });
    $$("[data-reste]").forEach((x) => {
      const ms = x.dataset.reste - Date.now();
      if (ms <= 0) window.location.reload(); else x.textContent = duree(Math.ceil(ms / 60000));
    });
  }
  if ($("[data-depuis],[data-reste]")) { chronos(); setInterval(chronos, 5000); }

  // Actions sans changer de page -----------------------------------------------------------------------------
  function erreurPres(element, message) {
    const hote = element.closest(".detail, .volet-corps, .modele-etat, #resume, #pare-feu, #nouveau-projet, #autres, .panneau, .carte") || element.parentElement;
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
  function fermerBloc(bloc) {
    if (!bloc) return;
    bloc.hidden = true;
    $$("[data-ouvrir='" + bloc.id + "'][aria-expanded]").forEach((b) => b.setAttribute("aria-expanded", "false"));
  }
  // Fichier de projet reçu : lu par la page, contrôlé et résumé par ForgeWright. Rien n'est créé à cette étape.
  const fichier = $("#fichier-projet");
  function viderFichier() { fichier.value = ""; $("#projet-recu").replaceChildren(); $("#fichier-nom").textContent = "Choisis un autre fichier reçu"; }
  if (fichier) fichier.addEventListener("change", async () => {
    const f = fichier.files[0], hote = $("#projet-recu");
    if (!f) return;
    hote.replaceChildren();
    $$("#ouvrir-projet .erreur-action").forEach((x) => x.remove());
    $("#fichier-nom").textContent = f.name;
    try {
      if (f.size > 20000) throw new Error("Fichier trop gros pour un projet ForgeWright.");
      hote.innerHTML = (await poster("/partage/lire", "contenu=" + encodeURIComponent(await f.text()))).html;
    } catch (e) { erreurPres(hote, texteErreur(e)); }
    fichier.value = "";   // le même fichier, corrigé, peut être choisi à nouveau
  });

  async function agir(bouton, adresse, corps) {
    occuper(bouton);
    const bulle = bouton.closest("details.suppression"), nouveau = bouton.closest("#nouveau-projet");
    try {
      const d = await poster(adresse, corps);
      if (bulle) bulle.open = false;
      if (nouveau) { nouveau.reset(); nouveau.hidden = true; $("[data-ouvrir=nouveau-projet]").setAttribute("aria-expanded", "false"); }
      if (d.aller) { window.location.assign(d.aller); return; }
      if (bouton.dataset.puis === "recharger") { window.location.assign(window.location.pathname); return; }
      if (adresse === "/partage/ouvrir") { viderFichier(); fermerBloc($("#ouvrir-projet")); }
      if (/\/(supprimer|relacher|detruire|dupliquer)$|^\/ranger$/.test(adresse)) $$("[data-detail]", mesVms || document).forEach(fermerPanneau);
      if (mesVms) await relireTout();
      else if ($("[data-hote]")) { await relirePanneaux(); liberer(bouton); }
      else if (!d.tache || $("#iso") || $("[data-recharger]")) { window.location.reload(); return; }
      activite();
      const arrive = d.projet && document.getElementById("projet-" + d.projet);
      if (arrive) arrive.scrollIntoView({ block: "nearest", behavior: "smooth" });
      if (mesVms) liberer(bouton);
    } catch (e) {
      liberer(bouton);
      erreurPres(bouton, texteErreur(e));
    }
  }
  async function motDePasse(champ) {
    const d = await poster(champ.dataset.secret, "cle=" + encodeURIComponent(champ.dataset.cle));
    if (!d.valeur) throw new Error("Ce mot de passe n'est pas dans le coffre.");
    return d.valeur;
  }
  async function voir(b) {
    const champ = b.closest(".secret-champ"), secret = $(".secret", champ);
    if (b.dataset.vu) { secret.textContent = "\u2022".repeat(8); b.textContent = "Voir"; delete b.dataset.vu; return; }
    secret.textContent = await motDePasse(champ);
    b.textContent = "Masquer";
    b.dataset.vu = "1";
  }
  async function copier(b) {
    await navigator.clipboard.writeText(await motDePasse(b.closest(".secret-champ")));
    b.textContent = "Copié";
    setTimeout(() => { b.textContent = "Copier"; }, 1800);
  }
  async function creer(bouton, onglet) {
    occuper(bouton);
    try {
      const envoi = new URLSearchParams(new FormData(formulaire));
      if (onglet) envoi.set("onglet", onglet);
      const d = await poster("/creer", envoi.toString());
      if ($("input[name=infra]", formulaire).value) { window.location.assign("/creer#mes-vms"); return; }
      if (onglet !== "parefeu") $$("[data-machine=v] input[type=text]", formulaire).forEach((x) => { x.value = ""; });
      await relireListes();
      if (projet && d.projet) { projet.value = d.projet; zonesVues = ""; }
      await relireVms();
      const volet = document.getElementById("projet-" + d.projet);
      if (volet) volet.open = true;
      await relireTout();
      activite();
      suivi.scrollIntoView({ block: "nearest", behavior: "smooth" });
      liberer(bouton);
    } catch (e) {
      liberer(bouton);
      erreurPres(bouton, texteErreur(e));
    }
  }
  function enImage(b) {   // schéma en PNG, deux fois plus fin, pour un compte rendu
    const image = new Image();
    image.onload = () => {
      const c = document.createElement("canvas");
      c.width = image.naturalWidth * 2; c.height = image.naturalHeight * 2;
      c.getContext("2d").drawImage(image, 0, 0, c.width, c.height);
      c.toBlob((blob) => {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = b.dataset.nom;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      });
    };
    image.src = b.dataset.png;
  }
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.action) { ev.preventDefault(); agir(b, b.dataset.action); return; }
    const oups = (e) => erreurPres(b, texteErreur(e));
    if (b.dataset.voir !== undefined) { voir(b).catch(oups); return; }
    if (b.dataset.copier !== undefined) { copier(b).catch(oups); return; }
    if (b.dataset.panneau) { ev.preventDefault(); ouvrirPanneau(b).catch(oups); return; }
    if (b.dataset.fermer !== undefined) { fermerPanneau(b.closest("[data-detail]")); return; }
    if (b.dataset.replier !== undefined) { $$("details.volet", mesVms).forEach((d) => { d.open = false; }); return; }
    if (b.dataset.installer !== undefined) { creer(b, "parefeu"); return; }
    if (b.dataset.png) { enImage(b); return; }
    if (b.dataset.editerZones !== undefined) {
      const ouvert = $("#zones").classList.toggle("editer");
      b.setAttribute("aria-expanded", String(ouvert));
      if (ouvert) $("#zones .adresse input").focus();
      return;
    }
    if (b.dataset.ouvrir) {
      const bloc = document.getElementById(b.dataset.ouvrir), groupe = b.closest("[data-un-seul]");
      if (groupe) $$("[data-ouvrir]", groupe).forEach((x) => { if (x !== b) fermerBloc(document.getElementById(x.dataset.ouvrir)); });
      if (!bloc.hidden) { fermerBloc(bloc); return; }
      bloc.hidden = false;
      $$("[data-ouvrir='" + bloc.id + "'][aria-expanded]").forEach((x) => x.setAttribute("aria-expanded", "true"));
      if (!bloc.hidden) { const x = $("input:not([hidden]):not(:disabled)", bloc); if (x) x.focus(); }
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
    const bouton = ev.submitter || $("button:not([type=button])", f), envoi = new URLSearchParams(new FormData(f));
    if (bouton.name) envoi.set(bouton.name, bouton.value);
    agir(bouton, f.getAttribute("action"), envoi.toString());
  });
  // Quitter : si des VM tournent encore, demander quoi en faire. Dans le doute (réponse illisible), quitter simplement.
  const quitter = $("#quitter"), bulleQuitter = $("#bulle-quitter");
  if (quitter && bulleQuitter) {
    const bouton = $("button", quitter);
    const fermerBulle = () => { bulleQuitter.hidden = true; bouton.focus(); };
    quitter.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!bulleQuitter.hidden) { fermerBulle(); return; }
      bouton.disabled = true;
      let n = 0;
      try { n = (await (await appeler("/quitter/etat")).json()).allumees || 0; } catch (e) { /* on quitte */ }
      bouton.disabled = false;
      if (!n) { quitter.submit(); return; }
      $("#quitter-texte").textContent = n > 1 ? n + " VM sont encore allumées." : "1 VM est encore allumée.";
      bulleQuitter.hidden = false;
      $("button", bulleQuitter).focus();
    });
    $("[data-rester]", bulleQuitter).addEventListener("click", fermerBulle);
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !bulleQuitter.hidden) fermerBulle(); });
  }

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
    const reseau = $("[data-reseau]", formulaire);
    if (projet) {
      ajusterReseau();
      montrer($("[data-nouveau]", formulaire), projet.value === "nouveau");
    }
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
      if (m.dataset.machine === "v") ajusterFonctions(m, s, reseau.selectedOptions[0]);
      const zone = $("[data-zone]", m);
      if (zone) {
        cochees.forEach((z) => { if (![...zone.options].some((o) => o.value === z)) zone.add(new Option(z, z)); });
        [...zone.options].forEach((o) => { o.hidden = o.value !== "" && !cochees.includes(o.value) && !o.selected; });
      }
      const choisies = $("[data-choisies]", m);
      if (choisies) {
        const noms = $$(".fonction input:checked", m).filter((x) => !x.disabled).map((x) => $("b", x.parentElement).textContent);
        choisies.textContent = noms.length ? noms.join(", ") + " - " : "";
      }
    });
    $$(".fonction, .zone", formulaire).forEach((x) => { const c = $("input[type=checkbox]", x); x.classList.toggle("prise", !!c && c.checked); });
    $$("[data-domaine]", formulaire).forEach((x) => { x.hidden = !(annuaire && onglet === "infra"); });
  }
  function ajusterFonctions(m, s, option) {
    // Onglet « Une VM » : en NAT ou en Bridge, seulement ce qui marche sans adresse fixe ; un seul annuaire par projet.
    const enZone = !!(option && option.dataset.projet), annuaire = enZone ? option.dataset.annuaire : "";
    $("[data-ip-zone]", m).hidden = !enZone;
    let visibles = 0;
    $$(".fonction", m).forEach((x) => {
      const valeur = $("input", x).value;
      let ok = x.dataset.systemes.split(" ").some((y) => s.includes(y)) && (enZone || x.dataset.zoneRequise === undefined);
      if (valeur === "ad" || valeur === "dhcp") ok = ok && !annuaire;
      if (valeur === "domaine") {
        ok = ok && !!annuaire;
        if (annuaire) $("small", x).textContent = "Rattache la machine au domaine de ce projet (" + annuaire + ").";
      }
      montrer(x, ok);
      visibles += ok;
    });
    const dns = $("[data-dns]", m), ad = $("[data-ad]", m);
    dns.checked = ad.checked && !ad.disabled;
    dns.disabled = !dns.checked;
    const mot = $("[data-sans-zone]", m), libre = s.includes("libre");
    mot.hidden = enZone && visibles > 0;
    mot.textContent = libre ? "Système installé par toi : rien n'est configuré à l'intérieur."
      : enZone ? "Rien à cocher pour ce système tant que le projet n'a pas d'Active Directory."
      : s.includes("linux") ? "Joindre un domaine, MariaDB et HTTPS demandent une zone du pare-feu : installe-le dans « Mon PC »."
      : "Active Directory, DHCP et la jonction au domaine demandent une zone du pare-feu : installe-le dans « Mon PC ».";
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
    poser("[data-defaut-projet]", d.projet); poser("[data-defaut-domaine]", d.domaine); poser("[data-defaut-netbios]", d.netbios);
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
    formulaire.addEventListener("change", (ev) => {
      if (ev.target === projet || ev.target.name === "hyperviseur") relirePareFeu().catch(() => {});
      apercu();
    });
    formulaire.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const bouton = $("#resume button.grand");
      if (bouton && !bouton.disabled) creer(bouton);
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
    // Arrivée sur « Mes VMs » : le formulaire du dessus change de hauteur en se remplissant, la page suit jusqu'au premier geste.
    const section = $("#mes-vms"), ongletVms = $("nav a[href$='#mes-vms']"), ongletCreer = $("nav a[href='/creer']");
    const surVms = () => window.location.hash === "#mes-vms";
    const viser = () => { if (surVms()) section.scrollIntoView(); };
    const marquer = () => [[ongletVms, surVms()], [ongletCreer, !surVms()]].forEach(([a, oui]) => {
      if (!a) return;
      a.classList.toggle("actif", oui);
      if (oui) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    marquer();
    window.addEventListener("hashchange", marquer);
    if (surVms()) {
      const suiviTaille = new ResizeObserver(viser);
      suiviTaille.observe(formulaire);
      const lacher = () => suiviTaille.disconnect();
      ["wheel", "pointerdown", "keydown", "touchstart"].forEach((n) => window.addEventListener(n, lacher, { once: true, passive: true }));
      setTimeout(lacher, 4000);
    }
    relirePareFeu().catch(() => {});
    relireVms().catch(() => {});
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
