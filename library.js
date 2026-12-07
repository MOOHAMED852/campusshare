const LEVELS = ["Tronc Commun", "Licence", "Master", "Cycle Ingénieur"];
const queryParams = new URLSearchParams(window.location.search);
const studentFeed = ["1", "true"].includes((queryParams.get("studentContributions") || "").toLowerCase());
const PAGE_SIZE = 8;
const FEED_BATCH_SIZE = 100;
const filters = {
  level: document.querySelector("#library-level"),
  major: document.querySelector("#library-major"),
  category: document.querySelector("#library-category"),
  semester: document.querySelector("#library-semester"),
  module: document.querySelector("#library-module"),
  type: document.querySelector("#library-type"),
  examType: document.querySelector("#library-exam-type"),
};
const track = document.querySelector("#library-track");
const viewport = document.querySelector("#library-carousel");
const previous = document.querySelector("#library-prev");
const next = document.querySelector("#library-next");
const scrollPrevious = document.querySelector("#library-scroll-prev");
const scrollNext = document.querySelector("#library-scroll-next");
let currentPage = 0;
let total = 0;
let searchTerm = queryParams.get("search") || "";

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

async function apiJson(url) {
  const response = await fetch(url);
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || `Le serveur a répondu ${response.status}.`);
  return result;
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
  const labels = { Exam: "Examen", Course: "Cours", TD: "TD", TP: "TP", Correction: "Correction", Other: "Autre" };
  return labels[type] || type;
}

function resourceCover(resource, eager = true) {
  const fileType = escapeHtml(String(resource.fileType || "PDF").toUpperCase());
  const previewUrl = escapeHtml(resource.thumbnailUrl || resource.previewUrl || "");
  if ((resource.previewType === "pdf" || resource.previewType === "image") && previewUrl) {
    return `<div class="resource-cover"><img class="resource-preview-image" src="${previewUrl}" alt="Aperçu de ${escapeHtml(resource.title)}" loading="${eager ? "eager" : "lazy"}"><span class="file-type">${fileType}</span></div>`;
  }
  return `<div class="resource-cover resource-file-cover"><strong>${fileType}</strong><span>Aperçu non disponible</span></div>`;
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

function resourceCard(resource, studentFeed = false) {
  const title = escapeHtml(resource.title);
  const path = [resource.academicLevel, resource.majorNames || resource.major, resource.module, resource.semester, resource.academicYear]
    .filter(Boolean).map(escapeHtml).join(" · ");
  const locked = Boolean(resource.downloadLocked);
  const requiresSignIn = Boolean(resource.requiresSignIn);
  const details = `/resource.html?id=${encodeURIComponent(resource.id)}${studentFeed ? "&studentContributions=1" : ""}`;
  const download = studentFeed
    ? escapeHtml(resource.studentDownloadUrl || resource.downloadUrl)
    : escapeHtml(resource.downloadUrl);
  const correctionLink = resource.hasCorrection && !locked && !requiresSignIn
    ? `<a class="resource-correction" href="${escapeHtml(studentFeed ? resource.studentCorrectionDownloadUrl : resource.correctionDownloadUrl)}" download>Correction</a>`
    : "";
  const downloadAction = requiresSignIn
    ? `<button class="resource-download" type="button" data-download-requires-signin aria-label="Télécharger ${title}">Télécharger</button>`
    : locked
    ? `<button class="resource-download" type="button" data-download-locked aria-label="Télécharger ${title}">Télécharger</button>`
    : `<a class="resource-download" href="${download}" download aria-label="Télécharger ${title}">Télécharger</a>`;
  return `<article class="resource-card">
    ${resourceCover(resource, !studentFeed)}
    <a class="resource-detail-link" href="${details}" aria-label="Détails de ${title}">
      <div class="resource-info"><div class="resource-label">${escapeHtml(documentTypeLabel(resource.documentType) || categoryLabel(resource.category))}</div><h3>${title}</h3><p class="resource-academic-path">${path}</p>${resource.submitterName ? `<p class="resource-module">Publié par ${escapeHtml(resource.submitterName)}</p>` : ""}${resource.examType ? `<p class="resource-module">${escapeHtml(resource.examType === "Normal Session" ? "Session normale" : "Rattrapage")}</p>` : ""}</div>
    </a>
    <div class="resource-card-footer">
      <span class="resource-stat" aria-label="${resource.viewerCount} vues"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M2 10s2.8-5 8-5 8 5 8 5-2.8 5-8 5-8-5-8-5Z"/><circle cx="10" cy="10" r="2.2"/></svg>${resource.viewerCount}</span>
      <span class="resource-stat" aria-label="${resource.downloadCount} téléchargements"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.5v10m0 0 3.5-3.5M10 12.5 6.5 9M3.5 13v3.5h13V13"/></svg>${resource.downloadCount}</span>
      ${correctionLink}${downloadAction}
    </div>
  </article>`;
}

function setPageArrows() {
  previous.disabled = currentPage <= 0;
  next.disabled = (currentPage + 1) * PAGE_SIZE >= total;
}

function updateScrollArrows() {
  scrollPrevious.disabled = viewport.scrollLeft <= 1;
  scrollNext.disabled = viewport.scrollLeft + viewport.clientWidth >= viewport.scrollWidth - 1;
}

function selectedFilters() {
  return {
    academicLevel: filters.level.value,
    major: filters.major.value,
    category: filters.category.value,
    semester: filters.semester.value,
    module: filters.module.value,
    documentType: filters.type.value,
    examType: filters.examType.value,
  };
}

async function updateFilterOptions() {
  const selected = selectedFilters();
  const scope = new URLSearchParams();
  Object.entries(selected).forEach(([key, value]) => {
    if (value) scope.set(key, value);
  });
  const data = await apiJson(`/api/filters?${scope}`);
  const availableMajors = await apiJson(`/api/majors${selected.academicLevel ? `?level=${encodeURIComponent(selected.academicLevel)}` : ""}`);
  setOptions(filters.major, "Toutes les filières", availableMajors.majors.map((major) => major.name), selected.major);
  setOptions(filters.semester, "Tous les semestres", data.semesters, selected.semester);
  setOptions(filters.module, "Tous les modules", data.modules, selected.module);
  setOptions(filters.type, "Tous les types de documents", data.documentTypes, selected.documentType, { Exam: "Examen", Course: "Cours", TD: "TD", TP: "TP", Correction: "Correction", Other: "Autre" });
  setOptions(filters.examType, "Tous les types d’examen", data.examTypes, selected.examType, { "Normal Session": "Session normale", Rattrapage: "Rattrapage" });
  document.querySelector("#library-exam-wrap").hidden = selected.category !== "Exams";
  document.querySelector("#library-type-wrap").hidden = selected.category !== "TD & TP";
}

async function loadResources() {
  setLibraryLoading(true);
  viewport.classList.toggle("student-feed-viewport", studentFeed);
  track.classList.toggle("student-feed-grid", studentFeed);
  scrollPrevious.closest(".carousel-controls").hidden = studentFeed;
  const params = new URLSearchParams();
  if (studentFeed) {
    params.set("studentContributions", "1");
  }
  Object.entries(selectedFilters()).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  if (searchTerm) params.set("search", searchTerm);
  params.set("limit", String(studentFeed ? FEED_BATCH_SIZE : PAGE_SIZE));
  params.set("offset", String(studentFeed ? 0 : currentPage * PAGE_SIZE));
  try {
    const result = await apiJson(`/api/resources?${params}`);
    total = result.total;
    const resources = [...result.resources];
    while (studentFeed && resources.length < total) {
      params.set("offset", String(resources.length));
      const nextBatch = await apiJson(`/api/resources?${params}`);
      if (!nextBatch.resources.length) {
        throw new Error("Impossible de charger tous les documents partagés.");
      }
      resources.push(...nextBatch.resources);
    }
    track.innerHTML = resources.map((resource) => resourceCard(resource, studentFeed)).join("");
    handlePreviewErrors(track);
    document.querySelector("#library-count").textContent = `${total} document${total === 1 ? "" : "s"} approuvé${total === 1 ? "" : "s"}`;
    document.querySelector("#library-empty").hidden = total > 0;
    document.querySelector("#library-page-status").textContent = total
      ? studentFeed
        ? `Affichage des ${resources.length} documents sur ${total}, classés par téléchargements et consultations`
        : `Page ${currentPage + 1} · Affichage ${currentPage * PAGE_SIZE + 1}–${Math.min(currentPage * PAGE_SIZE + resources.length, total)} sur ${total}`
      : "";
    setPageArrows();
    viewport.scrollTo({ left: 0, behavior: "smooth" });
    requestAnimationFrame(updateScrollArrows);
  } finally {
    setLibraryLoading(false);
  }
}

function setLibraryLoading(loading) {
  const indicator = document.querySelector("#library-loading");
  indicator.hidden = !loading;
  indicator.replaceChildren();
  if (loading) {
    const spinner = document.createElement("span");
    spinner.className = "loading-spinner";
    spinner.setAttribute("aria-hidden", "true");
    indicator.append(spinner, document.createTextNode(" Recherche des documents…"));
  }
  viewport.setAttribute("aria-busy", String(loading));
}

async function refresh() {
  document.querySelector("#library-error").hidden = true;
  setLibraryLoading(true);
  try {
    await updateFilterOptions();
    await loadResources();
  } catch (error) {
    document.querySelector("#library-error").textContent = `Impossible de charger la bibliothèque : ${error.message}`;
    document.querySelector("#library-error").hidden = false;
  } finally {
    setLibraryLoading(false);
  }
}

async function initialize() {
  const feedRule = document.querySelector("#library-feed-rule");
  feedRule.hidden = true;
  document.querySelector(".library-pagination").hidden = studentFeed;
  previous.textContent = `${PAGE_SIZE} précédents`;
  next.textContent = `${PAGE_SIZE} suivants`;
  setLibraryLoading(true);
  try {
    if (studentFeed) {
      const account = await apiJson("/api/student/account");
      feedRule.hidden = account.studentDownloadSharingRequired === false;
      document.querySelector("#library-description").textContent =
        "Tous les documents approuvés, classés par téléchargements puis consultations.";
    }
    const levelsData = await apiJson("/api/levels");
    setOptions(filters.level, "Tous les niveaux académiques", levelsData.levels || LEVELS, queryParams.get("academicLevel") || "");
    setOptions(filters.category, "Toutes les catégories", ["Exams", "Courses", "TD & TP", "Others"], queryParams.get("category") || "", { Exams: "Examens", Courses: "Cours", "TD & TP": "TD & TP", Others: "Autres" });
    document.querySelector("#library-search").value = searchTerm;
    for (const [parameter, key] of [["major", "major"], ["semester", "semester"], ["module", "module"], ["documentType", "type"], ["examType", "examType"]]) {
      if (queryParams.has(parameter)) filters[key].dataset.initialValue = queryParams.get(parameter);
    }
    await updateFilterOptions();
    Object.values(filters).forEach((select) => {
      if (select.dataset.initialValue) {
        select.value = select.dataset.initialValue;
        delete select.dataset.initialValue;
      }
    });
    await updateFilterOptions();
    await loadResources();
  } catch (error) {
    document.querySelector("#library-error").textContent = `Impossible de charger la bibliothèque : ${error.message}`;
    document.querySelector("#library-error").hidden = false;
  } finally {
    setLibraryLoading(false);
  }
}

document.querySelector("#library-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  searchTerm = document.querySelector("#library-search").value.trim();
  currentPage = 0;
  refresh();
});

Object.entries(filters).forEach(([key, select]) => {
  select.addEventListener("change", () => {
    currentPage = 0;
    const downstream = {
      level: ["major", "semester", "module", "type", "examType"],
      major: ["semester", "module", "type", "examType"],
      category: ["semester", "module", "type", "examType"],
      semester: ["module", "type", "examType"],
      module: ["type", "examType"],
    }[key] || [];
    downstream.forEach((field) => { filters[field].value = ""; });
    refresh();
  });
});

previous.addEventListener("click", () => {
  if (currentPage > 0) {
    currentPage -= 1;
    loadResources().catch((error) => {
      document.querySelector("#library-error").textContent = error.message;
      document.querySelector("#library-error").hidden = false;
    });
  }
});
next.addEventListener("click", () => {
  if ((currentPage + 1) * PAGE_SIZE < total) {
    currentPage += 1;
    loadResources().catch((error) => {
      document.querySelector("#library-error").textContent = error.message;
      document.querySelector("#library-error").hidden = false;
    });
  }
});
viewport.addEventListener("scroll", setPageArrows, { passive: true });
viewport.addEventListener("scroll", updateScrollArrows, { passive: true });
window.addEventListener("resize", updateScrollArrows);
scrollPrevious.addEventListener("click", () => viewport.scrollBy({ left: -viewport.clientWidth * 0.8, behavior: "smooth" }));
scrollNext.addEventListener("click", () => viewport.scrollBy({ left: viewport.clientWidth * 0.8, behavior: "smooth" }));

initialize();
