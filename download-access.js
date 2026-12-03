const downloadAccessDialog = document.querySelector("#download-access-dialog");

document.addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-download-locked], [data-download-requires-signin]");
  if (trigger && downloadAccessDialog) {
    const needsSignIn = trigger.hasAttribute("data-download-requires-signin");
    const title = document.querySelector("#download-access-title");
    const message = document.querySelector("#download-access-message");
    const action = document.querySelector("#download-access-action");
    if (needsSignIn) {
      title.textContent = "Inscription / Connexion nécessaire";
      message.textContent =
        "Inscrivez-vous ou connectez-vous pour continuer. Ensuite, partagez un document pour activer les téléchargements pendant 3 jours.";
      action.textContent = "Inscription / Connexion";
    } else {
      title.textContent = "Partagez un document pour télécharger";
      message.textContent =
        "Partagez un document pour activer les téléchargements pendant 3 jours.";
      action.textContent = "Partager un document";
    }
    downloadAccessDialog.showModal();
  }

  if (event.target.closest(".download-access-close") && downloadAccessDialog?.open) {
    downloadAccessDialog.close();
  }
});

downloadAccessDialog?.addEventListener("click", (event) => {
  if (event.target === downloadAccessDialog) {
    downloadAccessDialog.close();
  }
});
