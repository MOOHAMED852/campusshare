const downloadAccessDialog = document.querySelector("#download-access-dialog");

document.addEventListener("click", (event) => {
  const trigger = event.target.closest("[data-download-locked]");
  if (trigger && downloadAccessDialog) {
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
