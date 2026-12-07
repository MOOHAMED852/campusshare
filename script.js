const LEVELS = ["Tronc Commun", "Licence", "Master", "Cycle Ingénieur"];
const CATEGORIES = ["Exams", "Courses", "TD & TP", "Others"];
const DOCUMENT_TYPES = {
  Exams: ["Exam"],
  Courses: ["Course"],
  "TD & TP": ["TD", "TP", "Correction"],
  Others: ["Other"],
};

const levelGrid = document.querySelector("#level-grid");
const universityStep = document.querySelector("#university-step");
const levelStep = document.querySelector("#level-step");
const majorGrid = document.querySelector("#major-grid");
const majorStep = document.querySelector("#major-step");
const categoryStep = document.querySelector("#category-step");
const browserStep = document.querySelector("#browser-step");
const wizardSteps = [universityStep, levelStep, majorStep, categoryStep, browserStep];
const wizardSummaries = [
  { row: document.querySelector("#university-summary"), value: document.querySelector("#summary-university") },
  { row: document.querySelector("#level-summary"), value: document.querySelector("#summary-level") },
  { row: document.querySelector("#major-summary"), value: document.querySelector("#summary-major") },
  { row: document.querySelector("#category-summary"), value: document.querySelector("#summary-category") },
];
const browseResources = document.querySelector("#browse-resources");
const academicError = document.querySelector("#academic-error");
const homeResourceError = document.querySelector("#home-resource-error");
const uploadForm = document.querySelector("#upload-form");
const uploadStatus = document.querySelector("#upload-status");
const uploadTitleInput = document.querySelector("#upload-title-input");
const uploadFileInput = document.querySelector("#upload-file-input");
const uploadCameraPages = document.querySelector("#upload-camera-pages");
const uploadCameraPagesGallery = document.querySelector("#upload-camera-pages-gallery");
const uploadCameraSelection = document.querySelector("#upload-camera-selection");
const uploadCorrectionFile = document.querySelector("#upload-correction-file");
const uploadCorrectionSingleWrap = document.querySelector("#correction-single-wrap");
const uploadCorrectionBatchWrap = document.querySelector("#correction-batch-wrap");
const uploadLevel = document.querySelector("#upload-level");
const uploadMajorOptions = document.querySelector("#upload-major-options");
const uploadMajorList = document.querySelector("#upload-major-list");
const uploadGeneralDocument = document.querySelector("#upload-general-document");
const uploadYear = document.querySelector("#upload-year");
const uploadCategory = document.querySelector("#upload-category");
const uploadModule = document.querySelector("#upload-module");
const uploadNewModule = document.querySelector("#upload-new-module");
const uploadNewModuleWrap = document.querySelector("#upload-new-module-wrap");
const uploadType = document.querySelector("#upload-type");
const uploadExamType = document.querySelector("#upload-exam-type");
const studentAuthView = document.querySelector("#student-auth-view");
const studentAccountView = document.querySelector("#student-account-view");
const studentAuthStatus = document.querySelector("#student-auth-status");
const studentOwnedDocumentsList = document.querySelector("#student-owned-documents-list");
const headerAccount = document.querySelector("#header-account");
const menuToggle = document.querySelector(".menu-toggle");
const mainNav = document.querySelector(".main-nav");

const academicState = { university: "", level: "", major: "", category: "" };
let academicYears = [];
let currentWizardStep = 0;
let uploadMajorRequest = 0;
let uploadModuleRequest = 0;
let studentSharingEnabled = true;
const MAX_BATCH_UPLOAD_BYTES = 40 * 1024 * 1024;
const MAX_CAMERA_PAGES = 10;
const MAX_CAMERA_PAGES_BYTES = 20 * 1024 * 1024;
let cameraPageFiles = [];
const VIDEO_FILE_EXTENSIONS = new Set([
  "3g2", "3gp", "asf", "avi", "flv", "m2v", "m2ts", "m4v", "mkv", "mov",
  "mp4", "mpeg", "mpg", "mts", "ogv", "rmvb", "ts", "vob", "webm", "wmv",
]);

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

function renderAcademicWizard() {
  const selections = [
    academicState.university,
    academicState.level,
    academicState.major,
    categoryLabel(academicState.category),
  ];
  wizardSteps.forEach((step, index) => {
    step.hidden = index !== currentWizardStep;
  });
  wizardSummaries.forEach(({ row, value }, index) => {
    value.textContent = selections[index];
    row.hidden = index >= currentWizardStep || !selections[index];
  });
}

function showAcademicStep(index) {
  currentWizardStep = index;
  renderAcademicWizard();
}

function formatCount(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString("fr-FR") : "—";
}

async function apiJson(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `Le serveur a répondu ${response.status}.`);
  return payload;
}

function showStudentAuthMessage(message, isError = false) {
  studentAuthStatus.textContent = message;
  studentAuthStatus.dataset.state = isError ? "error" : "success";
}

function renderStudentAccount(account) {
  const authenticated = Boolean(account.authenticated);
  studentAuthView.hidden = authenticated;
  studentAccountView.hidden = !authenticated;
  if (typeof account.studentDownloadSharingRequired === "boolean") {
    document.querySelector("#download-rule-banner").hidden =
      !account.studentDownloadSharingRequired;
  }
  studentSharingEnabled = account.studentSharingEnabled !== false;
  uploadForm.hidden = !authenticated || !studentSharingEnabled;
  const sharingNotice = document.querySelector("#student-sharing-notice");
  sharingNotice.hidden = !authenticated || studentSharingEnabled;
  headerAccount.textContent = authenticated ? "Mon compte" : "Inscription / Connexion";
  if (!authenticated) {
    studentOwnedDocumentsList.replaceChildren();
    if (account.blocked) showStudentAuthMessage("Ce compte a été bloqué par l’administration.", true);
    return;
  }

  document.querySelector("#student-account-username").textContent = account.username || "Étudiant";
  document.querySelector("#student-account-email").textContent = account.email;
  const accessMessage = document.querySelector("#student-access-message");
  if (!account.studentDownloadSharingRequired) {
    accessMessage.textContent = "L’administration autorise les téléchargements étudiants sans contribution. Une connexion vérifiée reste nécessaire.";
  } else if (!studentSharingEnabled) {
    accessMessage.textContent = "Le partage de documents est temporairement désactivé par l’administration.";
  } else if (account.canDownloadStudentContributions) {
    const expires = new Date(account.accessUntil).toLocaleString("fr-FR");
    accessMessage.textContent = `Téléchargements étudiants débloqués jusqu’au ${expires}.`;
  } else if (account.nextAccessStartsAt) {
    const starts = new Date(account.nextAccessStartsAt).toLocaleString("fr-FR");
    accessMessage.textContent = `Prochain accès de 3 jours prévu à partir du ${starts}.`;
  } else {
    accessMessage.textContent = "Partagez un document pour accéder à tous les téléchargements étudiants pendant 3 jours.";
  }
  loadStudentResources();
}

function renderStudentResources(resources) {
  const statusLabels = { pending: "En attente de validation", approved: "Approuvé", rejected: "Refusé" };
  const categoryLabels = { Exams: "Examens", Courses: "Cours", "TD & TP": "TD & TP", Others: "Autres" };
  if (!resources.length) {
    studentOwnedDocumentsList.innerHTML = '<p class="empty-state">Vous n’avez pas encore partagé de document.</p>';
    return;
  }
  studentOwnedDocumentsList.innerHTML = resources.map((resource) => {
    const metadata = [
      resource.academicLevel,
      resource.majorNames,
      categoryLabels[resource.category] || resource.category,
      resource.module,
      statusLabels[resource.status] || resource.status,
      resource.status === "approved"
        ? resource.visibility === "public" ? "Visible par tous" : "Retiré du partage"
        : "",
    ].filter(Boolean).map(escapeHtml).join(" · ");
    const visibilityButton = resource.status === "approved"
      ? resource.visibility === "public"
        ? `<button class="button button-secondary" type="button" data-action="change-visibility" data-id="${escapeHtml(resource.id)}" data-visibility="private">Retirer du partage</button>`
        : studentSharingEnabled
          ? `<button class="button button-secondary" type="button" data-action="change-visibility" data-id="${escapeHtml(resource.id)}" data-visibility="public">Partager à nouveau</button>`
          : '<span>Partage suspendu par l’administration</span>'
      : "";
    const correctionLink = resource.correctionDownloadUrl
      ? `<a class="button button-secondary" href="${escapeHtml(resource.correctionDownloadUrl)}">Correction</a>`
      : "";
    return `<article class="student-owned-document">
      <div class="student-owned-document-copy"><strong>${escapeHtml(resource.title)}</strong><small>${metadata}</small></div>
      <div class="student-owned-document-actions">
        <a class="button button-secondary" href="${escapeHtml(resource.previewUrl)}" target="_blank" rel="noopener">Voir</a>
        <a class="button button-secondary" href="${escapeHtml(resource.downloadUrl)}">Télécharger</a>
        ${correctionLink}${visibilityButton}
      </div>
    </article>`;
  }).join("");
}

async function loadStudentResources() {
  try {
    const result = await apiJson("/api/student/resources");
    renderStudentResources(result.resources);
  } catch (error) {
    studentOwnedDocumentsList.innerHTML = `<p class="resource-error">Impossible de charger vos documents : ${escapeHtml(error.message)}</p>`;
  }
}

async function refreshStudentAccount() {
  try {
    const account = await apiJson("/api/student/account");
    renderStudentAccount(account);
    return account;
  } catch (error) {
    showStudentAuthMessage(`Impossible de vérifier le compte : ${error.message}`, true);
    return null;
  }
}

function setStudentAuthMode(mode) {
  const register = mode === "register";
  const forgot = mode === "forgot";
  const reset = mode === "reset";
  document.querySelector("#student-register-form").hidden = !register;
  document.querySelector("#student-login-form").hidden = register || forgot || reset;
  document.querySelector("#student-forgot-form").hidden = !forgot;
  document.querySelector("#student-reset-form").hidden = !reset;
  document.querySelector("#student-register-tab").classList.toggle("active", register);
  document.querySelector("#student-login-tab").classList.toggle("active", !register && !forgot && !reset);
  document.querySelector("#student-register-tab").setAttribute("aria-pressed", String(register));
  document.querySelector("#student-login-tab").setAttribute("aria-pressed", String(!register && !forgot && !reset));
  showStudentAuthMessage("");
}

async function submitStudentAuth(event, endpoint) {
  event.preventDefault();
  const form = event.currentTarget;
  const register = endpoint.endsWith("/register");
  const forgot = endpoint.endsWith("/password/forgot");
  const reset = endpoint.endsWith("/password/reset");
  const button = form.querySelector("button[type='submit']");
  button.disabled = true;
  showStudentAuthMessage(register ? "Création du compte…" : forgot ? "Envoi du lien…" : reset ? "Réinitialisation…" : "Connexion…");
  try {
    const values = Object.fromEntries(new FormData(form));
    const result = await apiJson(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(values),
    });
    form.reset();
    if (register) {
      setStudentAuthMode("login");
      showStudentAuthMessage(result.message);
    } else if (forgot) {
      setStudentAuthMode("login");
      showStudentAuthMessage(result.message);
    } else if (reset) {
      setStudentAuthMode("login");
      showStudentAuthMessage(result.message);
    } else {
      showStudentAuthMessage("");
      renderStudentAccount(result);
      window.mabiblioStudentActivity.start();
      await loadHomeDocuments();
    }
  } catch (error) {
    showStudentAuthMessage(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function setOptions(select, placeholder, values, selected = "", labelMap = null) {
  const unique = [...new Set(values.filter(Boolean).map(String))];
  select.replaceChildren(new Option(placeholder, ""));
  unique.forEach((value) => select.add(new Option(labelMap && labelMap[value] ? labelMap[value] : value, value)));
  select.value = unique.includes(selected) ? selected : "";
  select.disabled = unique.length === 0;
  return select.value;
}

function categoryLabel(category) {
  return category === "Exams" ? "Examens" : category === "Courses" ? "Cours" : category === "TD & TP" ? "TD & TP" : category === "Others" ? "Autres" : category;
}

function documentTypeLabel(type) {
  const labels = {
    Exam: "Examen",
    Course: "Cours",
    TD: "TD",
    TP: "TP",
    Correction: "Correction",
    Other: "Autre",
  };
  return labels[type] || type;
}

function resourceCover(resource, eager = true, badge = "") {
  const fileType = escapeHtml(String(resource.fileType || "PDF").toUpperCase());
  const previewUrl = escapeHtml(resource.thumbnailUrl || resource.previewUrl || "");
  const badgeMarkup = badge
    ? `<span class="resource-badge resource-badge-${badge === "Nouveau" ? "new" : "popular"}">${escapeHtml(badge)}</span>`
    : "";
  if ((resource.previewType === "pdf" || resource.previewType === "image") && previewUrl) {
    return `<div class="resource-cover"><img class="resource-preview-image" src="${previewUrl}" alt="Aperçu de ${escapeHtml(resource.title)}" loading="${eager ? "eager" : "lazy"}"><span class="file-type">${fileType}</span>${badgeMarkup}</div>`;
  }
  return `<div class="resource-cover resource-file-cover"><strong>${fileType}</strong><span>Aperçu non disponible</span>${badgeMarkup}</div>`;
}

function handlePreviewErrors(container) {
  container.querySelectorAll(".resource-preview-image").forEach((image) => {
    image.addEventListener("error", () => {
      const cover = image.closest(".resource-cover");
      image.remove();
      const message = document.createElement("span");
      message.textContent = "Aperçu indisponible";
      cover.classList.add("resource-file-cover");
      cover.append(message);
    }, { once: true });
  });
}

function documentCard(resource, studentFeed = false, badge = "") {
  const title = escapeHtml(resource.title);
  const path = [resource.academicLevel, resource.majorNames || resource.major, resource.module, resource.semester, resource.academicYear]
    .filter(Boolean).map(escapeHtml).join(" · ");
  const details = `/resource.html?id=${encodeURIComponent(resource.id)}${studentFeed ? "&studentContributions=1" : ""}`;
  const locked = Boolean(resource.downloadLocked);
  const requiresSignIn = Boolean(resource.requiresSignIn);
  const download = escapeHtml(resource.downloadUrl || "");
  const correctionUrl = studentFeed ? resource.studentCorrectionDownloadUrl : resource.correctionDownloadUrl;
  const correctionLink = resource.hasCorrection && !locked && !requiresSignIn
    ? `<a class="resource-correction" href="${escapeHtml(correctionUrl)}" download>Correction</a>`
    : "";
  const downloadAction = requiresSignIn
    ? `<button class="resource-download" type="button" data-download-requires-signin aria-label="Télécharger ${title}">Télécharger</button>`
    : locked
    ? `<button class="resource-download" type="button" data-download-locked aria-label="Télécharger ${title}">Télécharger</button>`
    : `<a class="resource-download" href="${studentFeed ? escapeHtml(resource.studentDownloadUrl || download) : download}" download aria-label="Télécharger ${title}">Télécharger</a>`;
  return `<article class="resource-card">
    <a class="resource-detail-link" href="${details}" aria-label="Détails de ${title}">
      ${resourceCover(resource, true, badge)}
      <div class="resource-info">
        <div class="resource-label">${escapeHtml(documentTypeLabel(resource.documentType) || categoryLabel(resource.category))}</div>
        <h3>${title}</h3>
        <p class="resource-academic-path">${path}</p>
        ${resource.submitterName ? `<p class="resource-module">Publié par ${escapeHtml(resource.submitterName)}</p>` : ""}
        ${resource.examType ? `<p class="resource-module">${escapeHtml(resource.examType === "Normal Session" ? "Session normale" : "Rattrapage")}</p>` : ""}
      </div>
    </a>
    <div class="resource-card-footer">
      <span class="resource-stat" aria-label="${formatCount(resource.viewerCount)} ${resource.viewerCount === 1 ? "vue" : "vues"}"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M2 10s2.8-5 8-5 8 5 8 5-2.8 5-8 5-8-5-8-5Z"/><circle cx="10" cy="10" r="2.2"/></svg>${formatCount(resource.viewerCount)}</span>
      <span class="resource-stat" aria-label="${formatCount(resource.downloadCount)} ${resource.downloadCount === 1 ? "téléchargement" : "téléchargements"}"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.5v10m0 0 3.5-3.5M10 12.5 6.5 9M3.5 13v3.5h13V13"/></svg>${formatCount(resource.downloadCount)}</span>
      <a class="resource-view" href="${details}" aria-label="Détails du document ${title}">Détails</a>
      ${correctionLink}${downloadAction}
    </div>
  </article>`;
}

function emptyDocumentCard(index) {
  return `<article class="resource-card resource-card-placeholder" aria-label="Emplacement de démonstration ${index}, aucun document publié">
    <div class="resource-cover placeholder-cover" aria-hidden="true">
      <svg viewBox="0 0 48 48"><path d="M14 6h13l9 9v27H14z"/><path d="M27 6v10h9M19 25h12M19 31h12M19 37h7"/></svg>
      <span>Aperçu du document</span>
    </div>
    <div class="resource-info" aria-hidden="true">
      <div class="placeholder-line placeholder-label"></div>
      <div class="placeholder-line placeholder-title"></div>
      <div class="placeholder-line placeholder-title-short"></div>
      <div class="placeholder-line placeholder-details"></div>
    </div>
    <div class="resource-card-footer" aria-hidden="true">
      <span class="resource-stat"><svg viewBox="0 0 20 20"><path d="M2 10s2.8-5 8-5 8 5 8 5-2.8 5-8 5-8-5-8-5Z"/><circle cx="10" cy="10" r="2.2"/></svg>—</span>
      <span class="resource-stat"><svg viewBox="0 0 20 20"><path d="M10 2.5v10m0 0 3.5-3.5M10 12.5 6.5 9M3.5 13v3.5h13V13"/></svg>—</span>
      <a class="resource-view" href="/resource.html?demo=1" aria-label="Voir un exemple de page de document">Voir</a>
      <button class="resource-download" type="button" disabled>Télécharger</button>
    </div>
  </article>`;
}

function wireCarousel(viewport, previous, next) {
  const update = () => {
    previous.disabled = viewport.scrollLeft <= 1;
    next.disabled = viewport.scrollLeft + viewport.clientWidth >= viewport.scrollWidth - 1;
  };
  if (viewport.dataset.carouselReady) {
    update();
    return;
  }
  viewport.dataset.carouselReady = "true";
  previous.addEventListener("click", () => viewport.scrollBy({ left: -viewport.clientWidth * 0.8, behavior: "smooth" }));
  next.addEventListener("click", () => viewport.scrollBy({ left: viewport.clientWidth * 0.8, behavior: "smooth" }));
  viewport.addEventListener("scroll", update, { passive: true });
  window.addEventListener("resize", update);
  viewport.updateCarouselArrows = update;
  update();
}

async function loadHomeDocuments() {
  const track = document.querySelector("#home-resource-track");
  const empty = document.querySelector("#empty-home-resources");
  try {
    const [latestData, popularData] = await Promise.all([
      apiJson("/api/resources?limit=5&studentContributions=1&prioritizeExams=1"),
      apiJson("/api/resources?limit=8&studentContributions=1"),
    ]);
    const latestIds = new Set(latestData.resources.map((resource) => resource.id));
    const popularResources = popularData.resources
      .filter((resource) => !latestIds.has(resource.id))
      .slice(0, 3);
    const homeResources = [
      ...latestData.resources.map((resource) => ({ resource, badge: "Nouveau" })),
      ...popularResources.map((resource) => ({ resource, badge: "Populaire" })),
    ];
    const latestPublisher = latestData.resources.find((resource) => resource.submitterName);
    const publisherNote = document.querySelector("#latest-publisher-note");
    publisherNote.hidden = !latestPublisher;
    if (latestPublisher) {
      document.querySelector("#latest-publisher-avatar").textContent =
        latestPublisher.submitterName.trim().charAt(0).toUpperCase();
      document.querySelector("#latest-publisher-name").textContent =
        `Publié par ${latestPublisher.submitterName}`;
      document.querySelector("#latest-publisher-document").textContent =
        latestPublisher.title;
    }
    track.innerHTML = homeResources.length
      ? homeResources.map(({ resource, badge }) => documentCard(resource, true, badge)).join("")
      : Array.from({ length: 4 }, (_, index) => emptyDocumentCard(index + 1)).join("");
    handlePreviewErrors(track);
    empty.textContent = homeResources.length
      ? ""
      : "Exemple d’affichage : ces emplacements seront remplacés par des documents approuvés.";
    empty.hidden = homeResources.length > 0;
    document.querySelector("#home-gallery-count").textContent = `${latestData.total} document${latestData.total === 1 ? "" : "s"} approuvé${latestData.total === 1 ? "" : "s"}`;
  } catch (error) {
    homeResourceError.textContent = `Impossible de charger les documents approuvés : ${error.message}`;
    homeResourceError.hidden = false;
  }
}

function showAcademicError(error) {
  academicError.textContent = error.message || String(error);
  academicError.hidden = false;
}

function clearAcademicError() {
  academicError.hidden = true;
  academicError.textContent = "";
}

async function loadLevels() {
  try {
    const data = await apiJson("/api/levels");
    const levels = data.levels.length ? data.levels : LEVELS;
    levelGrid.innerHTML = levels.map((level, index) =>
      `<button class="level-card" type="button" data-level="${escapeHtml(level)}"><span class="level-card-index">0${index + 1}</span><strong>${escapeHtml(level)}</strong><span>Parcourir les ressources <b aria-hidden="true">→</b></span></button>`
    ).join("");
  } catch (error) {
    showAcademicError(error);
    levelGrid.innerHTML = LEVELS.map((level, index) =>
      `<button class="level-card" type="button" data-level="${escapeHtml(level)}"><span class="level-card-index">0${index + 1}</span><strong>${escapeHtml(level)}</strong><span>Parcourir les ressources <b aria-hidden="true">→</b></span></button>`
    ).join("");
  }
}

async function selectLevel(level) {
  if (!academicState.university) {
    showAcademicStep(0);
    document.querySelector("#academic-path").scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  academicState.level = level;
  academicState.major = "";
  academicState.category = "";
  showAcademicStep(2);
  document.querySelector("#selected-level").textContent = `${academicState.university} · ${level}`;
  document.querySelector("#selected-major").textContent = "";
  document.querySelector("#empty-majors").hidden = true;
  majorGrid.replaceChildren();
  clearAcademicError();
  try {
    const data = await apiJson(`/api/majors?level=${encodeURIComponent(level)}`);
    majorGrid.innerHTML = data.majors.map((major) =>
      `<button class="major-card" type="button" data-major="${escapeHtml(major.name)}"><span>${escapeHtml(level)}</span><strong>${escapeHtml(major.name)}</strong><span>Choisir la filière <b aria-hidden="true">→</b></span></button>`
    ).join("");
    document.querySelector("#empty-majors").hidden = data.majors.length > 0;
  } catch (error) {
    showAcademicError(error);
  }
  majorStep.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function selectUniversity(university) {
  academicState.university = university;
  academicState.level = "";
  academicState.major = "";
  academicState.category = "";
  document.querySelector("#selected-university").textContent = university;
  showAcademicStep(1);
  levelStep.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function selectMajor(major) {
  if (!academicState.university || !academicState.level) {
    showAcademicStep(academicState.university ? 1 : 0);
    wizardSteps[currentWizardStep].scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }
  academicState.major = major;
  academicState.category = "";
  document.querySelector("#selected-major").textContent = `${academicState.university} · ${academicState.level} · ${major}`;
  showAcademicStep(3);
  categoryStep.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function selectedBrowseFilters() {
  const query = new URLSearchParams({
    academicLevel: academicState.level,
    major: academicState.major,
    category: academicState.category,
  });
  const values = {
    semester: document.querySelector("#browse-semester").value,
    module: document.querySelector("#browse-module").value,
    documentType: document.querySelector("#browse-type").value,
    examType: document.querySelector("#browse-exam-type").value,
  };
  Object.entries(values).forEach(([key, value]) => {
    if (value) query.set(key, value);
  });
  return { query, values };
}

async function refreshBrowse() {
  if (!academicState.university || !academicState.level || !academicState.major || !academicState.category) {
    browserStep.hidden = true;
    return;
  }
  const { query, values } = selectedBrowseFilters();
  try {
    const filters = await apiJson(`/api/filters?${query}`);
    const semesterSelect = document.querySelector("#browse-semester");
    const moduleSelect = document.querySelector("#browse-module");
    const typeSelect = document.querySelector("#browse-type");
    const examSelect = document.querySelector("#browse-exam-type");
    const semester = setOptions(semesterSelect, "Choisir un semestre", filters.semesters, values.semester);
    setOptions(moduleSelect, "Choisir un module", filters.modules, values.module);
    setOptions(typeSelect, "Tous les types de documents", filters.documentTypes, values.documentType, { Exam: "Examen", Course: "Cours", TD: "TD", TP: "TP", Correction: "Correction" });
    setOptions(examSelect, "Choisir un type d’examen", filters.examTypes, values.examType, { "Normal Session": "Session normale", Rattrapage: "Rattrapage" });
    document.querySelector("#type-filter-wrap").hidden = academicState.category !== "TD & TP";
    document.querySelector("#exam-filter-wrap").hidden = academicState.category !== "Exams";
    document.querySelector("#browser-title").textContent = categoryLabel(academicState.category);

    const requiredSelections = academicState.category === "Exams" ? semester : true;
    if (!requiredSelections) {
      browseResources.replaceChildren();
      document.querySelector("#browse-gallery-count").textContent = "";
      document.querySelector("#browse-view-all").href = "/library.html";
      document.querySelector("#empty-browse").textContent =
        "Choisissez un semestre pour voir tous les examens de cette filière.";
      document.querySelector("#empty-browse").hidden = false;
      return;
    }

    const { query: resourceQuery } = selectedBrowseFilters();
    resourceQuery.set("limit", "8");
    const data = await apiJson(`/api/resources?${resourceQuery}`);
    browseResources.innerHTML = data.resources.map((resource) => documentCard(resource)).join("");
    handlePreviewErrors(browseResources);
    const browseViewport = document.querySelector("#browse-carousel");
    browseViewport.scrollLeft = 0;
    wireCarousel(browseViewport, document.querySelector("#browse-prev"), document.querySelector("#browse-next"));
    browseViewport.updateCarouselArrows();
    document.querySelector("#browse-gallery-count").textContent = `${data.total} document${data.total === 1 ? "" : "s"} approuvé${data.total === 1 ? "" : "s"}`;
    document.querySelector("#browse-view-all").href = `/library.html?${resourceQuery.toString()}`;
    document.querySelector("#empty-browse").textContent = "Aucun document approuvé ne correspond à ces critères.";
    document.querySelector("#empty-browse").hidden = data.resources.length > 0;
  } catch (error) {
    showAcademicError(error);
  }
}

async function selectCategory(category) {
  if (!academicState.university || !academicState.level || !academicState.major) {
    showAcademicStep(!academicState.university ? 0 : !academicState.level ? 1 : 2);
    wizardSteps[currentWizardStep].scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }
  academicState.category = category;
  showAcademicStep(4);
  ["browse-semester", "browse-module", "browse-type", "browse-exam-type"].forEach((id) => {
    document.querySelector(`#${id}`).value = "";
  });
  document.querySelector("#browse-breadcrumb").textContent = `${academicState.university} · ${academicState.level} · ${academicState.major} · ${categoryLabel(category)}`;
  document.querySelector("#type-filter-wrap").hidden = category !== "TD & TP";
  document.querySelector("#exam-filter-wrap").hidden = category !== "Exams";
  const { query } = selectedBrowseFilters();
  try {
    const data = await apiJson(`/api/filters?${query}`);
    setOptions(document.querySelector("#browse-semester"), "Choisir un semestre", data.semesters);
    setOptions(document.querySelector("#browse-module"), "Choisir un module", data.modules);
    setOptions(document.querySelector("#browse-type"), "Tous les types de documents", data.documentTypes, "", { Exam: "Examen", Course: "Cours", TD: "TD", TP: "TP", Correction: "Correction" });
    setOptions(document.querySelector("#browse-exam-type"), "Choisir un type d’examen", data.examTypes, "", { "Normal Session": "Session normale", Rattrapage: "Rattrapage" });
    document.querySelector("#empty-browse").textContent = category === "Exams"
      ? "Choisissez un semestre pour voir tous les examens de cette filière."
      : "Aucun document approuvé ne correspond à ces critères.";
    document.querySelector("#empty-browse").hidden = false;
    browseResources.replaceChildren();
    if (category !== "Exams") await refreshBrowse();
  } catch (error) {
    showAcademicError(error);
  }
  browserStep.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function loadAcademicOptions() {
  try {
    const [levelsData, yearsData] = await Promise.all([apiJson("/api/levels"), apiJson("/api/academic-years")]);
    academicYears = yearsData.academicYears;
    setOptions(uploadLevel, "Sélectionnez un niveau académique", levelsData.levels);
    setOptions(uploadYear, "Sélectionnez une année académique", academicYears);
    const semesterSelect = uploadForm.elements.semester;
    setOptions(semesterSelect, "Sélectionnez un semestre", Array.from({ length: 10 }, (_, index) => `S${index + 1}`));
  } catch (error) {
    uploadStatus.textContent = `Impossible de charger les options de téléversement : ${error.message}`;
  }
}

async function updateUploadMajors() {
  const requestId = ++uploadMajorRequest;
  const level = uploadLevel.value;
  if (uploadGeneralDocument.checked) {
    uploadMajorList.disabled = true;
    uploadMajorOptions.innerHTML = '<p class="upload-major-placeholder">Document général : aucune filière sélectionnée.</p>';
    await updateUploadModules();
    return;
  }
  uploadMajorList.disabled = false;
  uploadMajorOptions.innerHTML = '<p class="upload-major-placeholder">Chargement des filières…</p>';
  if (!level) {
    uploadMajorOptions.innerHTML = '<p class="upload-major-placeholder">Sélectionnez d’abord un niveau académique.</p>';
    await updateUploadModules();
    return;
  }
  try {
    const data = await apiJson(`/api/majors?level=${encodeURIComponent(level)}`);
    if (requestId !== uploadMajorRequest) return;
    uploadMajorOptions.innerHTML = data.majors.length
      ? data.majors.map((major) => `
          <label class="upload-major-option">
            <input type="checkbox" name="majors" value="${escapeHtml(major.name)}">
            <span>${escapeHtml(major.name)}</span>
          </label>
        `).join("")
      : '<p class="upload-major-placeholder">Aucune filière disponible.</p>';
    await updateUploadModules();
  } catch (error) {
    if (requestId !== uploadMajorRequest) return;
    uploadStatus.textContent = error.message;
  }
}

async function updateUploadModules() {
  const requestId = ++uploadModuleRequest;
  if (uploadGeneralDocument.checked) {
    uploadNewModuleWrap.hidden = true;
    uploadNewModule.required = false;
    uploadNewModule.value = "";
    uploadModule.required = false;
    uploadModule.replaceChildren(new Option("Aucun module pour un document général", ""));
    uploadModule.disabled = true;
    return;
  }
  const selectedMajors = [...uploadMajorOptions.querySelectorAll('input[name="majors"]:checked')]
    .map((input) => input.value);
  uploadNewModuleWrap.hidden = true;
  uploadNewModule.required = false;
  uploadNewModule.value = "";
  uploadModule.required = true;

  if (!uploadLevel.value || !selectedMajors.length) {
    uploadModule.replaceChildren(new Option("Sélectionnez d’abord une ou plusieurs filières", ""));
    uploadModule.disabled = true;
    return;
  }

  try {
    const moduleResults = await Promise.all(selectedMajors.map((major) =>
      apiJson(`/api/filters?academicLevel=${encodeURIComponent(uploadLevel.value)}&major=${encodeURIComponent(major)}`),
    ));
    if (requestId !== uploadModuleRequest) return;
    const modules = [...new Set(moduleResults.flatMap((result) => result.modules))];
    uploadModule.replaceChildren(new Option("Sélectionnez un module", ""));
    modules.sort((left, right) => left.localeCompare(right, "fr"));
    modules.forEach((module) => uploadModule.add(new Option(module, module)));
    if (modules.length) {
      uploadModule.disabled = false;
      return;
    }

    uploadModule.replaceChildren(new Option("Ajouter le premier module", "__new__"));
    uploadModule.value = "__new__";
    uploadModule.disabled = false;
    uploadNewModuleWrap.hidden = false;
    uploadNewModule.required = true;
  } catch (error) {
    if (requestId !== uploadModuleRequest) return;
    uploadModule.replaceChildren(new Option("Impossible de charger les modules", ""));
    uploadModule.disabled = true;
    uploadStatus.textContent = error.message;
  }
}

function updateUploadCategoryFields() {
  const category = uploadCategory.value;
  const types = DOCUMENT_TYPES[category] || [];
  setOptions(uploadType, "Sélectionnez un type de document", types, category === "Others" ? "Other" : "", {
    Exam: "Examen",
    Course: "Cours",
    TD: "TD",
    TP: "TP",
    Correction: "Correction",
  });
  document.querySelector("#upload-exam-wrap").hidden = category !== "Exams";
  updateUploadCorrectionInputs();
  uploadExamType.required = category === "Exams";
  uploadExamType.disabled = category !== "Exams";
  if (category !== "Exams") uploadExamType.value = "";
}

async function submitUpload(event) {
  event.preventDefault();
  const submitButton = uploadForm.querySelector("button[type='submit']");
  const documentFiles = [...uploadFileInput.files];
  const cameraFiles = [...cameraPageFiles];
  const correctionFiles = [
    ...(uploadCorrectionFile.files[0] ? [uploadCorrectionFile.files[0]] : []),
    ...[...uploadCorrectionBatchWrap.querySelectorAll('input[type="file"]')]
      .flatMap((input) => [...input.files]),
  ];
  if (documentFiles.some(isVideoFile)) {
    uploadStatus.textContent = "Les fichiers vidéo ne sont pas acceptés. Choisissez un document ou une image.";
    return;
  }
  if (documentFiles.length && cameraFiles.length) {
    uploadStatus.textContent = "Choisissez des fichiers ou des photos pour créer un PDF, pas les deux en même temps.";
    return;
  }
  if (cameraFiles.length > MAX_CAMERA_PAGES) {
    uploadStatus.textContent = "Vous pouvez ajouter jusqu’à 10 photos par document.";
    return;
  }
  if (cameraFiles.reduce((total, file) => total + file.size, 0) > MAX_CAMERA_PAGES_BYTES) {
    uploadStatus.textContent = "Les photos combinées ne doivent pas dépasser 20 Mo.";
    return;
  }
  const selectedFiles = cameraFiles.length ? cameraFiles : documentFiles;
  const selectedBytes = selectedFiles.reduce((total, file) => total + file.size, 0)
    + correctionFiles.reduce((total, file) => total + file.size, 0);
  if (selectedBytes > MAX_BATCH_UPLOAD_BYTES) {
    uploadStatus.textContent = "La taille totale des fichiers ne doit pas dépasser 40 Mo.";
    return;
  }
  if (!uploadGeneralDocument.checked && !uploadForm.querySelector('input[name="majors"]:checked')) {
    uploadStatus.textContent = "Sélectionnez au moins une filière.";
    return;
  }
  if (!uploadGeneralDocument.checked && uploadModule.value === "__new__" && !uploadNewModule.value.trim()) {
    uploadStatus.textContent = "Saisissez le nom du premier module de cette filière.";
    return;
  }
  uploadStatus.textContent = documentFiles.length > 1
    ? `Téléversement de ${documentFiles.length} documents…`
    : "Téléversement du document…";
  submitButton.disabled = true;
  try {
    const formData = new FormData(uploadForm);
    if (documentFiles.length > 1) formData.set("title", "");
    if (cameraFiles.length) {
      formData.delete("files");
      formData.delete("cameraPages");
      cameraFiles.forEach((file) => formData.append("cameraPages", file, file.name));
    }
    if (uploadModule.value === "__new__") formData.set("module", uploadNewModule.value.trim());
    const response = await fetch("/api/resources", { method: "POST", body: formData });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `Le serveur a répondu ${response.status}.`);
    uploadStatus.textContent = payload.message || "Document reçu. Vos téléchargements sont débloqués immédiatement, mais le document reste privé jusqu’à son approbation.";
    uploadForm.reset();
    cameraPageFiles = [];
    renderCameraPageSelection();
    updateUploadFileRequirement();
    await updateUploadMajors();
    updateUploadCategoryFields();
    await refreshStudentAccount();
  } catch (error) {
    uploadStatus.textContent = `Échec du téléversement : ${error.message}`;
  } finally {
    submitButton.disabled = false;
  }
}

function isVideoFile(file) {
  const extension = file.name.split(".").pop().toLowerCase();
  return file.type.toLowerCase().startsWith("video/") || VIDEO_FILE_EXTENSIONS.has(extension);
}

function isCameraPageImage(file) {
  const extension = file.name.split(".").pop().toLowerCase();
  return ["png", "jpg", "jpeg"].includes(extension)
    && (!file.type || ["image/png", "image/jpeg"].includes(file.type.toLowerCase()));
}

function renderCameraPageSelection() {
  uploadCameraSelection.hidden = cameraPageFiles.length === 0;
  if (!cameraPageFiles.length) {
    uploadCameraSelection.replaceChildren();
    return;
  }
  uploadCameraSelection.innerHTML = `
    <strong>${cameraPageFiles.length} photo${cameraPageFiles.length > 1 ? "s" : ""} prête${cameraPageFiles.length > 1 ? "s" : ""} pour le PDF</strong>
    <ul>${cameraPageFiles.map((file, index) => `
      <li><span>${escapeHtml(file.name)}</span><button type="button" data-remove-camera-page="${index}" aria-label="Retirer ${escapeHtml(file.name)}">Retirer</button></li>
    `).join("")}</ul>
  `;
}

function addCameraPageFiles(files) {
  if (!files.length) return;
  if (cameraPageFiles.length + files.length > MAX_CAMERA_PAGES) {
    uploadStatus.textContent = "Vous pouvez ajouter jusqu’à 10 photos par document.";
    return;
  }
  if (files.some((file) => !isCameraPageImage(file))) {
    uploadStatus.textContent = "Choisissez uniquement des images PNG ou JPG.";
    return;
  }
  const totalBytes = [...cameraPageFiles, ...files]
    .reduce((total, file) => total + file.size, 0);
  if (totalBytes > MAX_CAMERA_PAGES_BYTES) {
    uploadStatus.textContent = "Les photos combinées ne doivent pas dépasser 20 Mo.";
    return;
  }

  cameraPageFiles.push(...files);
  uploadFileInput.value = "";
  uploadCameraPages.value = "";
  uploadCameraPagesGallery.value = "";
  uploadStatus.textContent = "Photo ajoutée. Vous pouvez en prendre une autre avant de partager.";
  renderCameraPageSelection();
  updateUploadFileRequirement();
  updateUploadCorrectionInputs();
}

function updateUploadFileRequirement() {
  uploadFileInput.required = cameraPageFiles.length === 0;
  uploadTitleInput.required = uploadFileInput.files.length < 2;
}

function updateUploadCorrectionInputs() {
  const isExam = uploadCategory.value === "Exams";
  const batch = uploadFileInput.files.length > 1;
  uploadCorrectionSingleWrap.hidden = !isExam || batch;
  uploadCorrectionBatchWrap.hidden = !isExam || !batch;

  if (!isExam || !batch) {
    uploadCorrectionBatchWrap.replaceChildren();
    return;
  }

  uploadCorrectionFile.value = "";
  uploadCorrectionBatchWrap.innerHTML = `
    <p>Corrections PDF facultatives, une par document d’examen :</p>
    ${[...uploadFileInput.files].map((file, index) => `
      <label class="upload-file-label">
        Correction pour ${escapeHtml(file.name)}
        <input type="file" name="correction_${index}" accept="application/pdf,.pdf">
      </label>
    `).join("")}
  `;
}

uploadFileInput.addEventListener("change", () => {
  const files = [...uploadFileInput.files];
  if (files.some(isVideoFile)) {
    uploadFileInput.value = "";
    uploadStatus.textContent = "Les fichiers vidéo ne sont pas acceptés. Choisissez un document ou une image.";
  } else if (files.length) {
    cameraPageFiles = [];
    uploadCameraPages.value = "";
    uploadCameraPagesGallery.value = "";
    renderCameraPageSelection();
    uploadStatus.textContent = files.length > 1
      ? "Les détails académiques s’appliqueront à tous les fichiers ; chaque nom de fichier sera son titre."
      : "";
  }
  updateUploadFileRequirement();
  updateUploadCorrectionInputs();
});

uploadCameraPages.addEventListener("change", () => {
  addCameraPageFiles([...uploadCameraPages.files]);
});

uploadCameraPagesGallery.addEventListener("change", () => {
  addCameraPageFiles([...uploadCameraPagesGallery.files]);
});

uploadCameraSelection.addEventListener("click", (event) => {
  const button = event.target.closest("[data-remove-camera-page]");
  if (!button) return;
  cameraPageFiles.splice(Number(button.dataset.removeCameraPage), 1);
  renderCameraPageSelection();
  updateUploadFileRequirement();
});
document.addEventListener("click", (event) => {
  const universityButton = event.target.closest("[data-university]");
  const levelButton = event.target.closest("[data-level]");
  const majorButton = event.target.closest("[data-major]");
  const categoryButton = event.target.closest("#category-grid [data-category]");
  if (universityButton) selectUniversity(universityButton.dataset.university);
  else if (levelButton) selectLevel(levelButton.dataset.level);
  else if (majorButton) selectMajor(majorButton.dataset.major);
  else if (categoryButton) selectCategory(categoryButton.dataset.category);
});

document.querySelectorAll("[data-edit-step]").forEach((button) => {
  button.addEventListener("click", () => {
    const step = Number(button.dataset.editStep);
    showAcademicStep(step);
    wizardSteps[step].scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
});

["browse-semester", "browse-module", "browse-type", "browse-exam-type"].forEach((id) => {
  document.querySelector(`#${id}`).addEventListener("change", refreshBrowse);
});

document.querySelector("#search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const query = document.querySelector("#resource-search").value.trim();
  const button = event.currentTarget.querySelector(".search-button");
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.querySelector(".search-button-label").textContent = "Recherche…";
  button.querySelector(".loading-spinner").hidden = false;
  window.location.href = `/library.html${query ? `?search=${encodeURIComponent(query)}` : ""}`;
});
document.querySelectorAll("[data-search]").forEach((button) => {
  button.addEventListener("click", () => {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.innerHTML = '<span class="loading-spinner" aria-hidden="true"></span> Recherche…';
    window.location.href = `/library.html?search=${encodeURIComponent(button.dataset.search)}`;
  });
});

uploadLevel.addEventListener("change", updateUploadMajors);
uploadGeneralDocument.addEventListener("change", updateUploadMajors);
uploadMajorOptions.addEventListener("change", updateUploadModules);
uploadCategory.addEventListener("change", updateUploadCategoryFields);
uploadForm.addEventListener("submit", submitUpload);
document.querySelector("#student-login-form").addEventListener("submit", (event) => {
  submitStudentAuth(event, "/api/student/session");
});
document.querySelector("#student-register-form").addEventListener("submit", (event) => {
  submitStudentAuth(event, "/api/student/register");
});
document.querySelector("#student-forgot-form").addEventListener("submit", (event) => {
  submitStudentAuth(event, "/api/student/password/forgot");
});
document.querySelector("#student-reset-form").addEventListener("submit", (event) => {
  submitStudentAuth(event, "/api/student/password/reset");
});
document.querySelector("#student-login-tab").addEventListener("click", () => setStudentAuthMode("login"));
document.querySelector("#student-register-tab").addEventListener("click", () => setStudentAuthMode("register"));
document.querySelector("#student-forgot-password").addEventListener("click", () => setStudentAuthMode("forgot"));
document.querySelector("#student-back-to-login").addEventListener("click", () => setStudentAuthMode("login"));
const passwordResetParams = new URLSearchParams(window.location.search);
if (passwordResetParams.get("passwordReset") === "1") {
  const resetToken = passwordResetParams.get("token");
  if (resetToken) {
    document.querySelector("#student-reset-form input[name='token']").value = resetToken;
    setStudentAuthMode("reset");
  }
} else if (passwordResetParams.get("passwordReset") === "0") {
  setStudentAuthMode("login");
  showStudentAuthMessage("Le lien de réinitialisation est invalide ou expiré.", true);
}
headerAccount.addEventListener("click", () => {
  if (!studentAccountView.hidden) return;
  setStudentAuthMode("register");
});
document.querySelector("#student-refresh-account").addEventListener("click", refreshStudentAccount);
studentOwnedDocumentsList.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-action='change-visibility']");
  if (!button) return;
  button.disabled = true;
  try {
    const visibility = button.dataset.visibility;
    await apiJson(`/api/student/resources/${encodeURIComponent(button.dataset.id)}/visibility`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ visibility }),
    });
    showStudentAuthMessage(
      visibility === "private"
        ? "Le document a été retiré du partage public. Vous et l’administration pouvez toujours y accéder."
        : "Le document est de nouveau visible par tous.",
    );
    await refreshStudentAccount();
  } catch (error) {
    button.disabled = false;
    showStudentAuthMessage(error.message, true);
  }
});
document.querySelector("#student-logout").addEventListener("click", async () => {
  try {
    await apiJson("/api/student/session", { method: "DELETE" });
    window.mabiblioStudentActivity.stop();
    renderStudentAccount({ authenticated: false });
    await loadHomeDocuments();
    showStudentAuthMessage("Vous êtes déconnecté.");
  } catch (error) {
    showStudentAuthMessage(error.message, true);
  }
});
menuToggle.addEventListener("click", () => {
  const isOpen = menuToggle.getAttribute("aria-expanded") === "true";
  menuToggle.setAttribute("aria-expanded", String(!isOpen));
  menuToggle.setAttribute("aria-label", isOpen ? "Ouvrir la navigation" : "Fermer la navigation");
  mainNav.classList.toggle("open", !isOpen);
});
mainNav.querySelectorAll("a").forEach((link) => {
  link.addEventListener("click", () => {
    menuToggle.setAttribute("aria-expanded", "false");
    menuToggle.setAttribute("aria-label", "Ouvrir la navigation");
    mainNav.classList.remove("open");
  });
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".home-site-header")) {
    menuToggle.setAttribute("aria-expanded", "false");
    menuToggle.setAttribute("aria-label", "Ouvrir la navigation");
    mainNav.classList.remove("open");
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && menuToggle.getAttribute("aria-expanded") === "true") {
    menuToggle.setAttribute("aria-expanded", "false");
    menuToggle.setAttribute("aria-label", "Ouvrir la navigation");
    mainNav.classList.remove("open");
    menuToggle.focus();
  }
});

loadHomeDocuments();
loadAcademicOptions();
loadLevels();
refreshStudentAccount();
const emailVerified = new URLSearchParams(window.location.search).get("emailVerified");
if (emailVerified === "1") {
  showStudentAuthMessage("Adresse e-mail vérifiée. Vous pouvez maintenant vous connecter.");
} else if (emailVerified === "0") {
  showStudentAuthMessage("Le lien de vérification est invalide ou a expiré. Créez un nouveau lien en vous inscrivant de nouveau.", true);
}
renderAcademicWizard();
wireCarousel(
  document.querySelector("#browse-carousel"),
  document.querySelector("#browse-prev"),
  document.querySelector("#browse-next"),
);
