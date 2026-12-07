const levels = ["Tronc Commun", "Licence", "Master", "Cycle Ingénieur"];
const dashboard = document.querySelector("#admin-dashboard");
const publicInformation = document.querySelector("#admin-public-information");
const publicContactEmail = document.querySelector("#admin-contact-email");
const pageTitle = document.querySelector("#admin-page-title");
const resourcesPanel = document.querySelector("#admin-resources");
const studentsPanel = document.querySelector("#admin-students");
const studentActivityPanel = document.querySelector("#admin-student-activity");
const managementTools = document.querySelector("#admin-management-tools");
const uploadSection = document.querySelector("#admin-upload-section");
const resourcesSection = document.querySelector("#admin-resources-section");
const studentsSection = document.querySelector("#admin-students-section");
const visitorStatsPanel = document.querySelector("#admin-visitor-stats");
const sharingSettingsPanel = document.querySelector("#admin-sharing-settings");
const sharingToggle = document.querySelector("#admin-toggle-sharing");
const sharingDescription = document.querySelector("#admin-sharing-description");
const downloadSettingsPanel = document.querySelector("#admin-download-settings");
const downloadRequirementToggle = document.querySelector("#admin-toggle-download-requirement");
const downloadDescription = document.querySelector("#admin-download-description");
const visitorCount = document.querySelector("#admin-visitor-count");
const visitorCountMonth = document.querySelector("#admin-visitor-count-month");
const visitorCountYear = document.querySelector("#admin-visitor-count-year");
const visitorStatsNote = document.querySelector("#admin-visitor-stats-note");
const errorPanel = document.querySelector("#admin-error");
const statusMessage = document.querySelector("#admin-status");
const adminUploadForm = document.querySelector("#admin-upload-form");
const adminUploadLevel = document.querySelector("#admin-upload-level");
const adminUploadMajorOptions = document.querySelector("#admin-upload-major-options");
const adminUploadCategory = document.querySelector("#admin-upload-category");
const adminUploadYear = document.querySelector("#admin-upload-year");
const adminUploadSemester = document.querySelector("#admin-upload-semester");
const adminUploadType = document.querySelector("#admin-upload-type");
const adminUploadExamType = document.querySelector("#admin-upload-exam-type");
let activeRole = null;
let administratorStudentId = null;
let studentSharingEnabled = true;
let studentDownloadSharingRequired = true;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

async function adminRequest(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(url, { ...options, headers });
  const result = await response.json().catch(() => ({}));
  if (response.status === 401) lockDashboard();
  if (!response.ok) throw new Error(result.error || `Le serveur a répondu ${response.status}.`);
  return result;
}

function setOptions(select, placeholder, values) {
  select.replaceChildren(new Option(placeholder, ""));
  values.forEach((value) => select.add(new Option(value, value)));
  select.disabled = values.length === 0;
}

async function updateAdminUploadMajors() {
  adminUploadMajorOptions.replaceChildren();
  if (!adminUploadLevel.value) {
    adminUploadMajorOptions.innerHTML = '<p class="admin-major-placeholder">Sélectionnez d’abord un niveau académique.</p>';
    return;
  }
  const result = await adminRequest(`/api/majors?level=${encodeURIComponent(adminUploadLevel.value)}`);
  if (!result.majors.length) {
    adminUploadMajorOptions.innerHTML = '<p class="admin-major-placeholder">Aucune filière disponible.</p>';
    return;
  }
  adminUploadMajorOptions.innerHTML = result.majors.map((major) => `
    <label class="admin-major-option">
      <input type="checkbox" name="majors" value="${escapeHtml(major.name)}">
      <span>${escapeHtml(major.name)}</span>
    </label>
  `).join("");
}

function updateAdminUploadCategoryFields() {
  const types = {
    Exams: ["Exam"],
    Courses: ["Course"],
    "TD & TP": ["TD", "TP", "Correction"],
  }[adminUploadCategory.value] || [];
  setOptions(adminUploadType, "Sélectionnez un type de document", types);
  const isExam = adminUploadCategory.value === "Exams";
  document.querySelector("#admin-upload-exam-wrap").hidden = !isExam;
  document.querySelector("#admin-upload-correction-wrap").hidden = !isExam;
  adminUploadExamType.required = isExam;
  adminUploadExamType.disabled = !isExam;
  if (!isExam) adminUploadExamType.value = "";
}

async function initializeAdminUploadOptions() {
  const [levelResult, yearResult] = await Promise.all([
    adminRequest("/api/levels"),
    adminRequest("/api/academic-years"),
  ]);
  setOptions(adminUploadLevel, "Sélectionnez un niveau académique", levelResult.levels);
  adminUploadMajorOptions.innerHTML = '<p class="admin-major-placeholder">Sélectionnez d’abord un niveau académique.</p>';
  setOptions(adminUploadYear, "Sélectionnez une année académique", yearResult.academicYears);
  setOptions(adminUploadSemester, "Sélectionnez un semestre", Array.from({ length: 10 }, (_, index) => `S${index + 1}`));
  updateAdminUploadCategoryFields();
}

function showError(message) {
  errorPanel.textContent = message;
  errorPanel.hidden = false;
}

function lockDashboard() {
  dashboard.hidden = true;
  publicInformation.hidden = false;
  pageTitle.textContent = "Administration du site";
  resourcesPanel.replaceChildren();
  studentsPanel.replaceChildren();
  studentActivityPanel.replaceChildren();
  studentActivityPanel.hidden = true;
  adminUploadForm.reset();
  errorPanel.hidden = true;
  statusMessage.textContent = "";
}

function renderAdminResource(resource) {
  const categoryLabels = { Exams: "Examens", Courses: "Cours", "TD & TP": "TD & TP", Others: "Autres" };
  const examTypeLabels = { "Normal Session": "Session normale", Rattrapage: "Rattrapage" };
  const resourceMajors = (resource.majors || [resource.major]).filter(Boolean);
  const path = [resource.academicLevel, resource.major, categoryLabels[resource.category] || resource.category, resource.academicYear, resource.semester, resource.module, examTypeLabels[resource.examType] || resource.examType]
    .filter(Boolean).map(escapeHtml).join(" · ");
  const status = escapeHtml(resource.status);
  const fileName = escapeHtml(resource.fileName);
  const statusLabel = status === "pending" ? "en attente" : status === "approved" ? "approuvé" : status === "rejected" ? "rejeté" : status;
  const reviewButtons = resource.status === "pending"
    ? `<button class="button button-approve" type="button" data-action="approve" data-id="${resource.id}">Approuver</button><button class="button button-reject" type="button" data-action="reject" data-id="${resource.id}">Rejeter</button>`
    : "";
  const correctionForm = resource.category === "Exams"
    ? `<form class="admin-correction-form" data-id="${resource.id}"><label>Ajouter ou remplacer la correction PDF<input type="file" name="correction" accept="application/pdf,.pdf" required></label><button class="button button-secondary" type="submit">Enregistrer la correction</button></form>`
    : "";
  const correctionStatus = resource.hasCorrection ? "<span class=\"admin-correction-status\">Correction jointe</span>" : "";
  const sharingStatus = resource.status === "approved" && resource.visibility === "private"
    ? '<small>Retiré du partage public par l’étudiant</small>'
    : "";
  const submitter = resource.submittedBy ? `<small>Soumis par ${escapeHtml(resource.submittedBy)}</small>` : "";
  const metadataEditor = ["pending", "approved"].includes(resource.status) && resource.submittedBy
    ? `<button class="button button-secondary" type="button" data-action="edit-metadata" data-id="${resource.id}">Modifier les informations</button>
      <form class="admin-metadata-form" data-id="${resource.id}" hidden>
        <label>Titre<input name="title" maxlength="180" value="${escapeHtml(resource.title)}" required></label>
        <label>Niveau académique<select name="academicLevel" required>${levels.map((level) => `<option value="${escapeHtml(level)}" ${level === resource.academicLevel ? "selected" : ""}>${escapeHtml(level)}</option>`).join("")}</select></label>
        <fieldset><legend>Filières</legend><p class="admin-metadata-general-hint">Laissez toutes les filières décochées pour un document général, sans filière ni module.</p><div class="admin-metadata-major-options">${resourceMajors.map((major) => `
          <label class="admin-metadata-major-option"><input type="checkbox" name="majors" value="${escapeHtml(major)}" checked><span>${escapeHtml(major)}</span></label>
        `).join("")}</div></fieldset>
        <label>Catégorie<select name="category" required>
          <option value="Exams" ${resource.category === "Exams" ? "selected" : ""}>Examens</option>
          <option value="Courses" ${resource.category === "Courses" ? "selected" : ""}>Cours</option>
          <option value="TD &amp; TP" ${resource.category === "TD & TP" ? "selected" : ""}>TD &amp; TP</option>
          <option value="Others" ${resource.category === "Others" ? "selected" : ""}>Autres</option>
        </select></label>
        <label>Année académique<input name="academicYear" value="${escapeHtml(resource.academicYear)}" pattern="\\d{4}[–-]\\d{4}" required></label>
        <label>Semestre<select name="semester" required>${Array.from({ length: 10 }, (_, index) => `S${index + 1}`).map((semester) => `<option value="${semester}" ${semester === resource.semester ? "selected" : ""}>${semester}</option>`).join("")}</select></label>
        <label>Module (facultatif sans filière)<input name="module" maxlength="120" value="${escapeHtml(resource.module)}" ${resourceMajors.length ? "required" : ""}></label>
        <label>Type de document<select name="documentType" required>${({
          Exams: ["Exam"],
          Courses: ["Course"],
          "TD & TP": ["TD", "TP", "Correction"],
          Others: ["Other"],
        }[resource.category] || []).map((type) => `<option value="${escapeHtml(type)}" ${type === resource.documentType ? "selected" : ""}>${escapeHtml(type)}</option>`).join("")}</select></label>
        <label class="admin-metadata-exam-wrap">Type d’examen<select name="examType"><option value="">Sélectionnez un type d’examen</option><option value="Normal Session" ${resource.examType === "Normal Session" ? "selected" : ""}>Session normale</option><option value="Rattrapage" ${resource.examType === "Rattrapage" ? "selected" : ""}>Rattrapage</option></select></label>
        <div class="admin-metadata-actions"><button class="button button-primary" type="submit">Enregistrer les modifications</button></div>
      </form>`
    : "";
  const fileType = String(resource.fileType || "PDF").toUpperCase();
  const isImage = fileType === "PNG" || fileType === "JPG" || fileType === "JPEG";
  const isPdf = fileType === "PDF";
  const preview = isImage
    ? `<img src="${escapeHtml(resource.previewUrl)}" alt="Aperçu administrateur : ${escapeHtml(resource.title)}">`
    : isPdf
      ? `<img src="${escapeHtml(resource.thumbnailUrl)}" alt="Aperçu administrateur : ${escapeHtml(resource.title)}" loading="lazy">`
      : `<div class="admin-attachment-preview"><strong>${escapeHtml(fileType)}</strong><a href="${escapeHtml(resource.previewUrl)}" download="${fileName}">Télécharger pour vérifier</a></div>`;
  return `<article class="admin-resource">
    <div class="admin-resource-copy"><span class="admin-resource-state state-${status}">${statusLabel}</span><h3>${escapeHtml(resource.title)}</h3><p>${path}</p><small>${fileName} · ${resource.createdAt ? new Date(resource.createdAt).toLocaleString("fr-FR") : ""}</small>${submitter}${sharingStatus}${correctionStatus}</div>
    <div class="admin-resource-preview">${preview}</div>
    <div class="admin-resource-actions">${reviewButtons}${metadataEditor}${correctionForm}<button class="button button-delete" type="button" data-action="delete" data-id="${resource.id}">Supprimer</button></div>
  </article>`;
}

async function updateMetadataMajorOptions(form) {
  const options = form.querySelector(".admin-metadata-major-options");
  const selected = new Set([...options.querySelectorAll('input[name="majors"]:checked')].map((input) => input.value));
  const level = form.elements.academicLevel.value;
  const result = await adminRequest(`/api/majors?level=${encodeURIComponent(level)}`);
  options.innerHTML = result.majors.length
    ? result.majors.map((major) => `
        <label class="admin-metadata-major-option">
          <input type="checkbox" name="majors" value="${escapeHtml(major.name)}" ${selected.has(major.name) ? "checked" : ""}>
          <span>${escapeHtml(major.name)}</span>
        </label>
      `).join("")
    : "<p>Aucune filière disponible pour ce niveau.</p>";
  updateMetadataGeneralFields(form);
}

function updateMetadataGeneralFields(form) {
  const hasSelectedMajor = Boolean(form.querySelector('input[name="majors"]:checked'));
  form.elements.module.required = hasSelectedMajor;
  if (!hasSelectedMajor) form.elements.module.value = "";
}

function updateMetadataDocumentTypes(form) {
  const types = {
    Exams: ["Exam"],
    Courses: ["Course"],
    "TD & TP": ["TD", "TP", "Correction"],
    Others: ["Other"],
  }[form.elements.category.value] || [];
  const select = form.elements.documentType;
  const previous = select.value;
  setOptions(select, "Sélectionnez un type de document", types);
  if (types.includes(previous)) select.value = previous;
  const isExam = form.elements.category.value === "Exams";
  const examWrap = form.querySelector(".admin-metadata-exam-wrap");
  examWrap.hidden = !isExam;
  form.elements.examType.required = isExam;
  form.elements.examType.disabled = !isExam;
  if (!isExam) form.elements.examType.value = "";
}

async function loadResources() {
  errorPanel.hidden = true;
  try {
    const status = document.querySelector("#admin-status-filter").value;
    const result = await adminRequest(`/api/admin/resources?status=${encodeURIComponent(status)}`);
    resourcesPanel.innerHTML = result.resources.map(renderAdminResource).join("");
    if (!result.resources.length) resourcesPanel.innerHTML = `<p class="empty-state">Aucun document avec ce statut.</p>`;
  } catch (error) {
    showError(error.message);
  }
}

function formatAdminDate(value) {
  return value ? new Date(value).toLocaleString("fr-FR") : "Jamais";
}

function formatActiveTime(seconds) {
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  if (hours) return `${hours} h ${remainingMinutes} min`;
  if (minutes) return `${minutes} min`;
  return "moins d’une minute";
}

function renderAdminStudent(student) {
  const presence = student.blocked
    ? '<span class="admin-presence is-blocked">Compte bloqué</span>'
    : student.online
      ? '<span class="admin-presence is-online">En ligne</span>'
      : '<span class="admin-presence">Hors ligne</span>';
  const verification = student.emailVerified ? "E-mail vérifié" : "E-mail non vérifié";
  const publisherControl = student.id === administratorStudentId
    ? "Administrateur principal"
    : `<button class="button button-secondary" type="button" data-action="toggle-publisher" data-student-id="${escapeHtml(student.id)}" data-enabled="${student.publisher ? "false" : "true"}">${student.publisher ? "Retirer l’accès responsable" : "Donner l’accès responsable"}</button>`;
  const blockedControl = student.id === administratorStudentId
    ? ""
    : `<button class="button button-secondary" type="button" data-action="toggle-blocked" data-student-id="${escapeHtml(student.id)}" data-blocked="${student.blocked ? "false" : "true"}">${student.blocked ? "Réactiver le compte" : "Bloquer le compte"}</button>`;
  return `<tr>
    <td><strong>${escapeHtml(student.username || "—")}</strong><small>${escapeHtml(student.email)}</small></td>
    <td>${presence}<small>${escapeHtml(verification)}</small></td>
    <td>${student.id === administratorStudentId ? publisherControl : `${student.publisher ? "Responsable" : "Étudiant"} ${publisherControl}`}</td>
    <td>${escapeHtml(formatAdminDate(student.lastSignInAt))}</td>
    <td>${escapeHtml(formatAdminDate(student.lastSeenAt))}</td>
    <td>${escapeHtml(formatActiveTime(student.activeSeconds))}</td>
    <td>${escapeHtml(student.downloadCount)}</td>
    <td>${blockedControl}<button class="button button-secondary" type="button" data-action="view-student" data-student-id="${escapeHtml(student.id)}">Voir l’activité</button></td>
  </tr>`;
}

async function loadStudents() {
  try {
    const result = await adminRequest("/api/admin/students");
    studentsPanel.innerHTML = result.students.length
      ? `<div class="admin-students-table-wrap"><table class="admin-students-table">
          <thead><tr><th>Compte</th><th>Statut</th><th>Accès documents officiels</th><th>Dernière connexion</th><th>Dernière activité</th><th>Temps actif estimé</th><th>Téléchargements (180 j.)</th><th>Gestion du compte</th></tr></thead>
          <tbody>${result.students.map(renderAdminStudent).join("")}</tbody>
        </table></div>`
      : '<p class="empty-state">Aucun compte étudiant.</p>';
  } catch (error) {
    showError(error.message);
  }
}

function renderSharingSettings() {
  sharingToggle.textContent = studentSharingEnabled
    ? "Suspendre le partage étudiant"
    : "Autoriser le partage étudiant";
  sharingDescription.textContent = studentSharingEnabled
    ? "Les documents étudiants déjà approuvés restent visibles quand le partage est suspendu."
    : "Le partage étudiant est suspendu. Les documents déjà approuvés restent visibles.";
}

async function loadSharingSettings() {
  const result = await adminRequest("/api/admin/settings");
  studentSharingEnabled = result.studentSharingEnabled;
  studentDownloadSharingRequired = result.studentDownloadSharingRequired;
  renderSharingSettings();
  renderDownloadSettings();
}

function renderDownloadSettings() {
  downloadRequirementToggle.textContent = studentDownloadSharingRequired
    ? "Autoriser les téléchargements sans contribution"
    : "Exiger une contribution pour télécharger";
  downloadDescription.textContent = studentDownloadSharingRequired
    ? "Le partage d’un document donne aux étudiants 3 jours d’accès à tous les téléchargements. Une connexion vérifiée reste nécessaire."
    : "Les étudiants connectés et vérifiés peuvent télécharger les documents sans contribuer.";
}

async function loadVisitorStats() {
  try {
    const result = await adminRequest("/api/admin/visitor-stats");
    const formatCount = (value) => new Intl.NumberFormat("fr-FR").format(value);
    visitorCount.textContent = formatCount(result.uniqueVisitorsToday);
    visitorCountMonth.textContent = formatCount(result.uniqueVisitorsThisMonth);
    visitorCountYear.textContent = formatCount(result.uniqueVisitorsThisYear);
    visitorStatsNote.textContent = result.yearToDateIsPartial
      ? "Visiteurs uniques en UTC, dédupliqués par période. Le total annuel est partiel : les données de plus de 180 jours ont expiré."
      : "Visiteurs uniques en UTC, dédupliqués par période. Le total annuel n’est pas limité par la rétention de 180 jours.";
  } catch (error) {
    showError(error.message);
  }
}

async function loadStudentActivity(studentId) {
  try {
    const result = await adminRequest(`/api/admin/students/${encodeURIComponent(studentId)}/activity`);
    const eventLabels = {
      sign_in: "Connexion",
      sign_out: "Déconnexion",
      download: "Téléchargement d’un document",
      correction_download: "Téléchargement d’une correction",
    };
    const events = result.events.length
      ? `<ol class="admin-activity-events">${result.events.map((event) => `
          <li><strong>${escapeHtml(eventLabels[event.eventType] || event.eventType)}</strong>
            ${event.resourceTitle ? `<span>${escapeHtml(event.resourceTitle)}</span>` : ""}
            <time datetime="${escapeHtml(event.createdAt)}">${escapeHtml(formatAdminDate(event.createdAt))}</time>
          </li>`).join("")}</ol>`
      : '<p class="empty-state">Aucune activité enregistrée.</p>';
    studentActivityPanel.innerHTML = `
      <div class="admin-list-heading">
        <h3>${escapeHtml(result.student.username || result.student.email)}</h3>
        <button class="button button-secondary" type="button" id="admin-close-student-activity">Fermer</button>
      </div>
      <p>${escapeHtml(result.student.email)} · ${result.student.emailVerified ? "E-mail vérifié" : "E-mail non vérifié"}</p>
      <p>Compte créé le ${escapeHtml(formatAdminDate(result.student.createdAt))} · Temps actif estimé : ${escapeHtml(formatActiveTime(result.student.activeSeconds))}</p>
      <h4>Activité récente</h4>
      ${events}`;
    studentActivityPanel.hidden = false;
    studentActivityPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    showError(error.message);
  }
}

async function unlockDashboard(role) {
  await initializeAdminUploadOptions();
  publicInformation.hidden = true;
  dashboard.hidden = false;
  activeRole = role;
  const isAdministrator = role === "administrator";
  sharingSettingsPanel.hidden = !isAdministrator;
  downloadSettingsPanel.hidden = !isAdministrator;
  visitorStatsPanel.hidden = !isAdministrator;
  pageTitle.textContent = isAdministrator ? "Gestion des documents" : "Dépôt des documents administratifs";
  managementTools.hidden = !isAdministrator;
  resourcesSection.hidden = !isAdministrator;
  studentsSection.hidden = !isAdministrator;
  uploadSection.hidden = false;
  errorPanel.hidden = true;
  if (isAdministrator) {
    await Promise.all([loadResources(), loadStudents(), loadSharingSettings(), loadVisitorStats()]);
  }
}

document.querySelector("#admin-logout").addEventListener("click", async () => {
  try {
    await adminRequest("/api/admin/session", { method: "DELETE" });
  } catch (error) {
    showError(error.message);
    return;
  }
  lockDashboard();
  statusMessage.textContent = "Tableau de bord verrouillé.";
});

document.querySelector("#admin-status-filter").addEventListener("change", loadResources);
document.querySelector("#admin-refresh-students").addEventListener("click", loadStudents);
sharingToggle.addEventListener("click", async () => {
  sharingToggle.disabled = true;
  try {
    const enabled = !studentSharingEnabled;
    const result = await adminRequest("/api/admin/settings/student-sharing", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    });
    studentSharingEnabled = result.studentSharingEnabled;
    renderSharingSettings();
    statusMessage.textContent = studentSharingEnabled
      ? "Le partage de documents étudiants est autorisé."
      : "Le partage de documents étudiants est suspendu. Les documents approuvés restent visibles.";
  } catch (error) {
    showError(error.message);
  } finally {
    sharingToggle.disabled = false;
  }
});
downloadRequirementToggle.addEventListener("click", async () => {
  downloadRequirementToggle.disabled = true;
  try {
    const required = !studentDownloadSharingRequired;
    const result = await adminRequest("/api/admin/settings/download-contribution-required", {
      method: "PUT",
      body: JSON.stringify({ required }),
    });
    studentDownloadSharingRequired = result.studentDownloadSharingRequired;
    renderDownloadSettings();
    statusMessage.textContent = studentDownloadSharingRequired
      ? "Une contribution est de nouveau requise pour télécharger les documents étudiants."
      : "Les étudiants connectés et vérifiés peuvent télécharger les documents sans contribution.";
  } catch (error) {
    showError(error.message);
  } finally {
    downloadRequirementToggle.disabled = false;
  }
});
studentsPanel.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action='view-student']");
  if (button) loadStudentActivity(button.dataset.studentId);
  const publisherButton = event.target.closest("[data-action='toggle-publisher']");
  if (publisherButton) {
    adminRequest(`/api/admin/students/${encodeURIComponent(publisherButton.dataset.studentId)}/publisher-role`, {
      method: "PUT",
      body: JSON.stringify({ enabled: publisherButton.dataset.enabled === "true" }),
    }).then(() => {
      statusMessage.textContent = publisherButton.dataset.enabled === "true"
        ? "Accès responsable accordé. L’utilisateur devra se reconnecter pour ouvrir le dépôt."
        : "Accès responsable retiré.";
      return loadStudents();
    }).catch((error) => showError(error.message));
  }
  const blockedButton = event.target.closest("[data-action='toggle-blocked']");
  if (blockedButton) {
    const blocked = blockedButton.dataset.blocked === "true";
    if (blocked && !window.confirm("Bloquer ce compte ? Ses documents déjà approuvés resteront visibles par tous.")) return;
    adminRequest(`/api/admin/students/${encodeURIComponent(blockedButton.dataset.studentId)}/blocked`, {
      method: "PUT",
      body: JSON.stringify({ blocked }),
    }).then(() => {
      statusMessage.textContent = blocked
        ? "Compte bloqué. Les documents déjà approuvés restent visibles."
        : "Compte réactivé.";
      return loadStudents();
    }).catch((error) => showError(error.message));
  }
});
studentActivityPanel.addEventListener("click", (event) => {
  if (event.target.closest("#admin-close-student-activity")) {
    studentActivityPanel.hidden = true;
    studentActivityPanel.replaceChildren();
  }
});
adminUploadLevel.addEventListener("change", () => {
  updateAdminUploadMajors().catch((error) => showError(error.message));
});
adminUploadCategory.addEventListener("change", updateAdminUploadCategoryFields);

adminUploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = adminUploadForm.querySelector("button[type='submit']");
  const status = document.querySelector("#admin-upload-status");
  const selectedMajors = adminUploadForm.querySelectorAll('input[name="majors"]:checked');
  const files = adminUploadForm.querySelector('input[name="files"]').files;
  if (!selectedMajors.length) {
    showError("Sélectionnez au moins une filière.");
    return;
  }
  if (!files.length) {
    showError("Sélectionnez au moins un document.");
    return;
  }
  button.disabled = true;
  status.textContent = `Publication de ${files.length} document(s)…`;
  try {
    const result = await adminRequest("/api/admin/resources", {
      method: "POST",
      body: new FormData(adminUploadForm),
    });
    status.textContent = `${result.count} document(s) publié(s) immédiatement dans ${result.majorCount} filière(s).`;
    adminUploadForm.reset();
    await updateAdminUploadMajors();
    updateAdminUploadCategoryFields();
    if (activeRole === "administrator") {
      document.querySelector("#admin-status-filter").value = "approved";
      await loadResources();
    }
  } catch (error) {
    status.textContent = "";
    showError(error.message);
  } finally {
    button.disabled = false;
  }
});
document.querySelector("#admin-level").replaceChildren(
  new Option("Sélectionnez un niveau académique", ""),
  ...levels.map((level) => new Option(level, level)),
);

document.querySelector("#major-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const values = Object.fromEntries(new FormData(form));
    await adminRequest("/api/admin/majors", { method: "POST", body: JSON.stringify(values) });
    form.reset();
    statusMessage.textContent = "Filière ajoutée.";
    await loadResources();
  } catch (error) {
    showError(error.message);
  }
});

document.querySelector("#year-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const values = Object.fromEntries(new FormData(form));
    await adminRequest("/api/admin/academic-years", { method: "POST", body: JSON.stringify(values) });
    form.reset();
    statusMessage.textContent = "Année académique ajoutée.";
  } catch (error) {
    showError(error.message);
  }
});

resourcesPanel.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const resourceId = button.dataset.id;
  const action = button.dataset.action;
  if (action === "edit-metadata") {
    const form = button.closest(".admin-resource").querySelector(".admin-metadata-form");
    form.hidden = !form.hidden;
    if (!form.hidden) {
      try {
        await updateMetadataMajorOptions(form);
        updateMetadataGeneralFields(form);
        updateMetadataDocumentTypes(form);
      } catch (error) {
        showError(error.message);
      }
    }
    return;
  }
  if (action === "delete" && !window.confirm("Supprimer définitivement ce document et sa correction ?")) return;
  try {
    if (action === "approve" || action === "reject") {
      await adminRequest(`/api/admin/resources/${resourceId}/review`, {
        method: "POST",
        body: JSON.stringify({ status: action === "approve" ? "approved" : "rejected" }),
      });
      statusMessage.textContent = action === "approve" ? "Document approuvé et désormais visible dans la bibliothèque." : "Document rejeté.";
    } else if (action === "delete") {
      await adminRequest(`/api/admin/resources/${resourceId}`, { method: "DELETE" });
      statusMessage.textContent = "Document supprimé.";
    }
    await loadResources();
  } catch (error) {
    showError(error.message);
  }
});

resourcesPanel.addEventListener("submit", async (event) => {
  const metadataForm = event.target.closest(".admin-metadata-form");
  if (metadataForm) {
    event.preventDefault();
    const button = metadataForm.querySelector("button[type='submit']");
    const payload = Object.fromEntries(new FormData(metadataForm));
    payload.majors = [...metadataForm.querySelectorAll('input[name="majors"]:checked')]
      .map((input) => input.value);
    payload.generalDocument = payload.majors.length === 0;
    button.disabled = true;
    try {
      await adminRequest(`/api/admin/resources/${metadataForm.dataset.id}/metadata`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      statusMessage.textContent = "Les informations de la soumission ont été mises à jour.";
      await loadResources();
    } catch (error) {
      showError(error.message);
    } finally {
      button.disabled = false;
    }
    return;
  }

  const form = event.target.closest(".admin-correction-form");
  if (!form) return;
  event.preventDefault();
  try {
    await adminRequest(`/api/admin/resources/${form.dataset.id}/correction`, {
      method: "POST",
      body: new FormData(form),
    });
    statusMessage.textContent = "Correction PDF enregistrée.";
    await loadResources();
  } catch (error) {
    showError(error.message);
  }
});

resourcesPanel.addEventListener("change", async (event) => {
  const form = event.target.closest(".admin-metadata-form");
  if (!form) return;
  try {
    if (event.target.name === "academicLevel") await updateMetadataMajorOptions(form);
    if (event.target.name === "majors") updateMetadataGeneralFields(form);
    if (event.target.name === "category") updateMetadataDocumentTypes(form);
  } catch (error) {
    showError(error.message);
  }
});

async function initializeAdministrationPage() {
  try {
    const publicInfoResponse = await fetch("/api/admin/public-info");
    const publicInfo = await publicInfoResponse.json();
    if (publicInfo.contactEmail) {
      publicContactEmail.textContent = publicInfo.contactEmail;
      publicContactEmail.href = `mailto:${encodeURIComponent(publicInfo.contactEmail)}`;
    }
  } catch (error) {
    showError("Impossible de charger les informations publiques.");
  }

  await refreshAdminAuthorization();
}

let authorizationCheckInProgress = false;

async function refreshAdminAuthorization() {
  if (authorizationCheckInProgress) return;
  authorizationCheckInProgress = true;
  if (!dashboard.hidden) lockDashboard();
  try {
    const status = await adminRequest("/api/admin/session", { cache: "no-store" });
    if (status.authenticated && ["administrator", "publisher"].includes(status.role)) {
      administratorStudentId = status.role === "administrator" ? status.studentId : null;
      await unlockDashboard(status.role);
    }
  } catch (error) {
    lockDashboard();
    showError(error.message);
  } finally {
    authorizationCheckInProgress = false;
  }
}

window.addEventListener("focus", refreshAdminAuthorization);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshAdminAuthorization();
});

initializeAdministrationPage();
