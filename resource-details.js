const API_BASE = window.MABIBLIO_API_BASE || "";
const API_ENDPOINT = `${API_BASE}/api/resources`;
const errorMessage = document.querySelector("#detail-error");
const detail = document.querySelector("#resource-detail");

document.querySelector("#detail-back").addEventListener("click", () => {
  if (window.history.length > 1) {
    window.history.back();
  } else {
    window.location.href = "/library.html";
  }
});

function setMetadata(id, value) {
  document.querySelector(id).textContent = value || "Non renseigné";
}

function getSafeUrl(value) {
  if (!value) return "";
  try {
    const url = new URL(value, window.location.href);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function getDownloadUrl(resource) {
  return getSafeUrl(resource.downloadUrl || resource.fileUrl || `${API_ENDPOINT}/${encodeURIComponent(resource.id)}/download`);
}

function showDemoResource() {
  document.title = "Exemple de document — MaBiblio";
  setMetadata("#detail-category", "EXEMPLE DE PRÉSENTATION");
  setMetadata("#detail-title", "Votre document apparaîtra ici");
  setMetadata("#detail-path", "Aperçu de démonstration · Aucun document publié");
  [
    "#detail-level",
    "#detail-major",
    "#detail-year",
    "#detail-semester",
    "#detail-module",
    "#detail-document-type",
    "#detail-exam-type",
    "#detail-viewers",
    "#detail-downloads",
  ].forEach((selector) => setMetadata(selector, "—"));

  const cover = document.createElement("div");
  cover.className = "detail-document-cover detail-placeholder-cover";
  const badge = document.createElement("span");
  badge.className = "detail-placeholder-badge";
  badge.textContent = "PDF";
  const title = document.createElement("strong");
  title.textContent = "Aperçu du document";
  const note = document.createElement("span");
  note.textContent = "Téléchargement uniquement";
  cover.append(badge, title, note);
  document.querySelector("#detail-preview").append(cover);
  document.querySelector("#detail-demo-note").textContent =
    "Cette fiche montre la présentation d’un document. Les informations et statistiques réelles apparaîtront après publication.";
  document.querySelector("#detail-demo-note").hidden = false;
  document.querySelector("#detail-download").hidden = true;
  document.querySelector("#detail-demo-download").hidden = false;
  detail.hidden = false;
}

async function loadResource() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("demo") === "1") {
    showDemoResource();
    return;
  }
  const id = params.get("id");
  const studentFeed = ["1", "true"].includes((params.get("studentContributions") || "").toLowerCase());
  if (!id) {
    errorMessage.textContent = "Cette ressource est introuvable.";
    errorMessage.hidden = false;
    return;
  }

  try {
    const response = await fetch(
      `${API_ENDPOINT}/${encodeURIComponent(id)}?status=approved${studentFeed ? "&studentContributions=1" : ""}`,
      {
      headers: { Accept: "application/json" },
      }
    );
    if (!response.ok) throw new Error(response.status === 404 ? "Cette ressource est introuvable ou n’est pas approuvée." : `Le serveur a répondu ${response.status}.`);
    const payload = await response.json();
    const resource = payload.resource || payload;
    if (!(String(resource.status || "").toLowerCase() === "approved" || resource.approved === true)) {
      throw new Error("Cette ressource n’est pas approuvée.");
    }

    document.title = `${resource.title || "Ressource"} — MaBiblio`;
    const categoryLabels = { Exams: "Examens", Courses: "Cours", "TD & TP": "TD & TP", Others: "Autres" };
    setMetadata("#detail-category", categoryLabels[resource.category || resource.type] || resource.category || resource.type);
    setMetadata("#detail-title", resource.title);
    setMetadata("#detail-path", [resource.academicLevel, resource.majorNames || resource.major, resource.academicYear, resource.semester, resource.module].filter(Boolean).join(" · "));
    setMetadata("#detail-level", resource.academicLevel);
    setMetadata("#detail-major", resource.majorNames || resource.major);
    setMetadata("#detail-year", resource.academicYear);
    setMetadata("#detail-semester", resource.semester);
    setMetadata("#detail-module", resource.module);
    if (resource.submitterName) {
      setMetadata("#detail-publisher", resource.submitterName);
      document.querySelector("#detail-publisher-row").hidden = false;
    }
    const documentTypeLabels = { Exam: "Examen", Course: "Cours", TD: "TD", TP: "TP", Correction: "Correction", Other: "Autre" };
    setMetadata("#detail-document-type", documentTypeLabels[resource.documentType] || resource.documentType);
    setMetadata("#detail-exam-type", resource.examType === "Normal Session" ? "Session normale" : resource.examType === "Rattrapage" ? "Rattrapage" : resource.examType);
    setMetadata("#detail-viewers", Number.isSafeInteger(resource.viewerCount) ? resource.viewerCount.toLocaleString("fr-FR") : "—");
    setMetadata("#detail-downloads", Number.isSafeInteger(resource.downloadCount) ? resource.downloadCount.toLocaleString("fr-FR") : "—");
    if (resource.hasCorrection) {
      setMetadata("#detail-correction-downloads", Number.isSafeInteger(resource.correctionDownloadCount) ? resource.correctionDownloadCount.toLocaleString("fr-FR") : "—");
      document.querySelector("#correction-downloads-row").hidden = false;
    }

    const preview = document.querySelector("#detail-preview");
    const locked = Boolean(resource.downloadLocked);
    const requiresSignIn = Boolean(resource.requiresSignIn);
    const previewUrl = getSafeUrl(resource.previewUrl);
    if (resource.previewType === "pdf" && previewUrl) {
      const pagesUrl = getSafeUrl(resource.pagesUrl);
      const pageCount = Number(resource.pageCount);
      if (pagesUrl && Number.isSafeInteger(pageCount) && pageCount > 0) {
        preview.classList.add("resource-pdf-reader");
        const pages = document.createDocumentFragment();
        for (let pageNumber = 1; pageNumber <= pageCount; pageNumber += 1) {
          const image = document.createElement("img");
          image.className = "resource-pdf-page";
          image.src = `${pagesUrl}/${pageNumber}`;
          image.alt = `Page ${pageNumber} sur ${pageCount} de ${resource.title || "document"}`;
          image.loading = pageNumber === 1 ? "eager" : "lazy";
          image.addEventListener("error", () => {
            const message = document.createElement("p");
            message.className = "resource-preview-page-error";
            message.textContent = `La page ${pageNumber} de ce PDF est indisponible.`;
            image.replaceWith(message);
          }, { once: true });
          pages.append(image);
        }
        preview.append(pages);
      } else {
        const thumbnailUrl = getSafeUrl(resource.thumbnailUrl);
        if (thumbnailUrl) {
          const image = document.createElement("img");
          image.className = "resource-preview-image";
          image.src = thumbnailUrl;
          image.alt = `Première page de ${resource.title || "document"}`;
          image.addEventListener("error", () => {
            image.replaceWith(document.createTextNode("Aperçu PDF indisponible."));
          }, { once: true });
          preview.append(image);
        }
      }
    } else if (resource.previewType === "image" && previewUrl) {
      const image = document.createElement("img");
      image.className = "resource-detail-image";
      image.src = previewUrl;
      image.alt = `Aperçu de ${resource.title || "document"}`;
      preview.append(image);
    } else {
      const cover = document.createElement("div");
      cover.className = "detail-document-cover";
      cover.textContent = `${resource.fileType || "Document"} · Aperçu non disponible`;
      preview.append(cover);
    }
    if (requiresSignIn || locked) {
      const accessNote = document.querySelector("#detail-access-note");
      accessNote.hidden = false;
      accessNote.classList.add("detail-access-note-blue");
      document.querySelector("#detail-access-text").textContent =
        requiresSignIn
          ? "Connectez-vous avec un compte étudiant vérifié pour télécharger ce document."
          : "Pour télécharger, partagez un document afin d’activer l’accès pendant 3 jours.";
    }

    const downloadLink = document.querySelector("#detail-download");
    const lockedDownload = document.querySelector("#detail-locked-download");
    const signInLink = document.querySelector("#detail-sign-in");
    if (requiresSignIn) {
      downloadLink.hidden = true;
      lockedDownload.hidden = true;
      signInLink.hidden = false;
      signInLink.setAttribute("data-download-requires-signin", "");
    } else if (locked) {
      downloadLink.hidden = true;
      lockedDownload.hidden = false;
    } else if (studentFeed) {
      const url = getSafeUrl(resource.studentDownloadUrl || resource.downloadUrl);
      if (!url) throw new Error("Le lien de téléchargement de cette ressource est invalide.");
      downloadLink.href = url;
      downloadLink.setAttribute("download", "");
    } else {
      const url = getDownloadUrl(resource);
      if (!url) throw new Error("Le lien de téléchargement de cette ressource est invalide.");
      downloadLink.href = url;
      downloadLink.setAttribute("download", "");
    }
    const correctionUrl = studentFeed
      ? resource.studentCorrectionDownloadUrl
      : resource.correctionDownloadUrl;
    if (!locked && !requiresSignIn && resource.hasCorrection && getSafeUrl(correctionUrl)) {
      const correctionLink = document.querySelector("#detail-correction");
      correctionLink.href = getSafeUrl(correctionUrl);
      correctionLink.setAttribute("download", "");
      correctionLink.hidden = false;
    }
    detail.hidden = false;
  } catch (error) {
    errorMessage.textContent = `Impossible de charger cette ressource : ${error.message}`;
    errorMessage.hidden = false;
  }
}

loadResource();
