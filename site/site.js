// Boutons « Copier » des commandes d'installation.
document.querySelectorAll(".copier").forEach(function (bouton) {
  bouton.addEventListener("click", async function () {
    const texte = document.getElementById(bouton.dataset.cible).textContent;
    try {
      await navigator.clipboard.writeText(texte);
      bouton.textContent = "COPIÉ";
      bouton.classList.add("fait");
      setTimeout(function () { bouton.textContent = "COPIER"; bouton.classList.remove("fait"); }, 2000);
    } catch (e) {
      const choix = document.createRange();
      choix.selectNodeContents(document.getElementById(bouton.dataset.cible));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(choix);
    }
  });
});
