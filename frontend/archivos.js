// Sección Archivos: la nube de casa, que guarda red/nube.py en el ordenador.

const files = { path: "", data: null, trash: null, status: "loading", showTrash: false };
const filesDialog = document.querySelector("#files-dialog");

const fileKinds = {
  carpeta: { color: "blue", path: '<path d="M3 6h7l2 3h9v10H3z" />' },
  imagen: { color: "violet", ext: "jpg jpeg png gif webp avif heic svg bmp", path: '<path d="M3 4h18v16H3zM3 17l5-5 4 4 3-3 6 5" /><circle cx="15.5" cy="8.5" r="1.5" />' },
  video: { color: "rose", ext: "mp4 m4v webm mov mkv avi", path: '<path d="M3 5h18v14H3zM10 9l5 3-5 3z" />' },
  audio: { color: "amber", ext: "mp3 m4a ogg wav flac", path: '<path d="M9 18V5l11-2v13" /><circle cx="6.5" cy="18" r="2.5" /><circle cx="17.5" cy="16" r="2.5" />' },
  documento: { color: "green", ext: "pdf txt md log csv doc docx xls xlsx ppt pptx odt ods", path: '<path d="M5 2.5h9l5 5v14H5zM14 2.5v5h5M8.5 13h7M8.5 17h7" />' },
  otro: { color: "blue", path: '<path d="M5 2.5h9l5 5v14H5zM14 2.5v5h5" />' },
};
// Lo que el servidor deja abrir en el navegador (VISIBLES en red/servidor.py).
const openable = {
  imagen: ["jpg", "jpeg", "png", "gif", "webp", "avif"],
  video: ["mp4", "m4v", "webm", "mov"],
  audio: ["mp3", "m4a", "ogg", "wav", "flac"],
  documento: ["pdf", "txt", "md", "log", "csv"],
};

const extensionOf = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");
const joinPath = (folder, name) => (folder ? `${folder}/${name}` : name);
const contentUrl = (path, view = false) => `/api/archivos/contenido?ruta=${encodeURIComponent(path)}${view ? "&ver=1" : ""}`;

function kindOf(item) {
  if (item.carpeta) return "carpeta";
  const ext = extensionOf(item.nombre);
  return Object.keys(fileKinds).find((kind) => fileKinds[kind].ext?.split(" ").includes(ext)) ?? "otro";
}

function kindIcon(item) {
  const kind = fileKinds[kindOf(item)];
  return `<span class="device-icon ${kind.color}"><svg viewBox="0 0 24 24" aria-hidden="true">${kind.path}</svg></span>`;
}

function formatSize(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  let value = bytes;
  while (value >= 1000 && index < units.length - 1) { value /= 1024; index += 1; }
  return `${new Intl.NumberFormat("es-ES", { maximumFractionDigits: index > 1 && value < 100 ? 1 : 0 }).format(value)} ${units[index]}`;
}

function fileRow(item) {
  const name = escapeHtml(item.nombre);
  const detail = item.carpeta ? "Carpeta" : `${formatSize(item.tamano)} · ${timeAgo(item.modificado)}`;
  return `
    <div class="file-row">
      <button class="file-main" type="button" data-action="${item.carpeta ? "file-enter" : "file-details"}" data-name="${name}">
        ${kindIcon(item)}<span class="net-device-copy"><strong>${name}</strong><span>${detail}</span></span>
      </button>
      ${item.carpeta ? "" : `<a class="icon-button" href="${escapeHtml(contentUrl(joinPath(files.path, item.nombre)))}" download aria-label="Descargar ${name}" title="Descargar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 20h16" /></svg></a>`}
      <button class="icon-button" type="button" data-action="file-details" data-name="${name}" aria-label="Opciones de ${name}" title="Opciones">${icons.more}</button>
    </div>`;
}

function trashView() {
  const items = files.trash ?? [];
  return `
    <section class="panel">
      <div class="panel-heading"><h2>Papelera</h2><div class="net-actions">
        <button class="net-button" type="button" data-action="file-trash">Volver a los archivos</button>
        ${items.length ? '<button class="net-button is-danger" type="button" data-action="file-empty">Vaciar papelera</button>' : ""}
      </div></div>
      <div class="file-list">${items.map((item) => `
        <div class="file-row"><div class="file-main">${kindIcon(item)}<span class="net-device-copy"><strong>${escapeHtml(item.nombre)}</strong><span>Estaba en ${escapeHtml(item.origen || "Inicio")} · ${timeAgo(item.borrado)}</span></span></div>
        <button class="net-button" type="button" data-action="file-restore" data-id="${item.id}">Recuperar</button></div>`).join("") || '<p class="net-empty">La papelera está vacía.</p>'}</div>
    </section>`;
}

function filesView() {
  const ready = files.status === "ready";
  const heading = `
    <div class="page-heading"><div><span class="section-kicker">TU NUBE DE CASA</span><h1>Archivos</h1><p>Pásate archivos entre tus equipos. Se guardan en el ordenador de casa.</p></div>
      ${ready && !files.showTrash ? `<div class="net-actions">
        <button class="net-button" type="button" data-action="file-new-folder">Nueva carpeta</button>
        <button class="net-button is-primary" type="button" data-action="file-upload">Subir archivos</button>
      </div>` : ""}</div>`;
  if (files.status === "loading") return `${heading}<section class="panel"><p class="net-empty">Abriendo tus archivos…</p></section>`;
  if (!ready) {
    return `${heading}<section class="panel net-offline"><h2>No hay conexión con el ordenador de casa</h2><p>Comprueba que está encendido y con el panel en marcha:</p><code>py red/servidor.py --lan</code></section>`;
  }
  if (files.showTrash) return `${heading}${trashView()}`;

  const items = [...files.data.elementos].sort((a, b) => b.carpeta - a.carpeta || a.nombre.localeCompare(b.nombre, "es", { numeric: true }));
  const parts = files.path ? files.path.split("/") : [];
  const crumbs = ["Inicio", ...parts].map((label, index, all) => {
    const text = escapeHtml(label);
    return index === all.length - 1
      ? `<strong aria-current="page">${text}</strong>`
      : `<button type="button" data-action="file-goto" data-path="${escapeHtml(parts.slice(0, index).join("/"))}">${text}</button><span aria-hidden="true">/</span>`;
  }).join("");
  return `
    ${heading}
    <section class="panel file-drop">
      <div class="panel-heading"><nav class="file-crumbs" aria-label="Carpeta actual">${crumbs}</nav>
        <button class="net-button" type="button" data-action="file-trash">Papelera${files.data.enPapelera ? ` (${files.data.enPapelera})` : ""}</button></div>
      <div class="file-list">${items.map(fileRow).join("") || '<p class="file-empty">Esta carpeta está vacía.<br />Pulsa «Subir archivos» o arrástralos hasta aquí.</p>'}</div>
    </section>
    <p class="prototype-footnote">Quedan ${formatSize(files.data.libre)} libres para archivos.</p>`;
}

async function filesRequest(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("No hay conexión con el ordenador de casa.");
  }
  if (response.status === 401) location.replace("/entrar.html");
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error), { status: response.status });
  return data;
}

async function refreshFiles({ enter = false } = {}) {
  const { path, showTrash } = files;
  const before = JSON.stringify([files.status, files.data, files.trash]);
  try {
    if (showTrash) {
      const { elementos } = await filesRequest("/api/archivos/papelera");
      files.trash = elementos;
    } else {
      const data = await filesRequest(`/api/archivos?ruta=${encodeURIComponent(path)}`);
      if (path !== files.path) return; // ya se ha abierto otra carpeta
      files.data = data;
    }
    files.status = "ready";
  } catch (error) {
    if (path !== files.path) return;
    if (error.status && path) { // la carpeta se ha borrado o movido desde otro equipo
      files.path = "";
      await refreshFiles({ enter: true });
      return;
    }
    files.status = "offline";
  }
  if (state.view !== "files") return;
  if (enter) withTransition(enterView);
  else if (before !== JSON.stringify([files.status, files.data, files.trash])) {
    const focused = { ...document.activeElement?.dataset };
    render();
    if (focused.action) {
      [...dashboard.querySelectorAll(`[data-action="${focused.action}"]`)]
        .find((item) => item.dataset.name === focused.name && item.dataset.path === focused.path)?.focus({ preventScroll: true });
    }
  }
}

function openFolder(path) {
  files.path = path;
  files.showTrash = false;
  return refreshFiles({ enter: true });
}

async function filesPost(action, body, message) {
  try {
    await filesRequest(`/api/archivos/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (error) {
    showToast(error.message);
    return false;
  }
  showToast(message);
  if (filesDialog.open) filesDialog.close();
  await refreshFiles();
  return true;
}

// --- Subidas: una detrás de otra, con su progreso ---

const uploads = { queue: [], done: 0, failed: [], current: null };
const uploadBox = document.querySelector("#upload-box");

function drawUploads(fraction = 0) {
  const total = uploads.done + uploads.failed.length + uploads.queue.length + (uploads.current ? 1 : 0);
  uploadBox.hidden = !total;
  if (!total) return;
  if (uploads.current) {
    uploadBox.innerHTML = `<div class="upload-text"><strong>Subiendo ${uploads.done + uploads.failed.length + 1} de ${total}</strong><span>${escapeHtml(uploads.current.file.name)}</span></div>
      <button class="net-button" type="button" data-action="file-cancel">Cancelar</button>
      <progress max="1" value="${fraction}" aria-label="Progreso de la subida"></progress>`;
  } else {
    const failed = uploads.failed.map(({ name, reason }) => `<span>${escapeHtml(name)}: ${escapeHtml(reason)}</span>`).join("");
    uploadBox.innerHTML = `<div class="upload-text"><strong>${uploads.done === 1 ? "1 archivo subido" : `${uploads.done} archivos subidos`}${uploads.failed.length ? `, ${uploads.failed.length} sin subir` : ""}</strong>${failed}</div>
      <button class="net-button" type="button" data-action="file-upload-close">Cerrar</button>`;
  }
}

function sendFile({ file, path }) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    uploads.current.request = request;
    request.open("PUT", `/api/archivos/subir?ruta=${encodeURIComponent(path)}&nombre=${encodeURIComponent(file.name)}`);
    request.upload.onprogress = (event) => {
      const bar = uploadBox.querySelector("progress");
      if (bar && event.lengthComputable) bar.value = event.loaded / event.total;
    };
    request.onload = () => {
      if (request.status === 200) return resolve();
      let message = "no se ha podido guardar.";
      try { message = JSON.parse(request.responseText).error; } catch { /* respuesta sin detalle */ }
      return reject(new Error(message));
    };
    request.onerror = () => reject(new Error("se ha cortado la conexión."));
    request.onabort = () => reject(new Error("cancelado."));
    request.send(file);
  });
}

async function addUploads(list) {
  const { path } = files;
  uploads.queue.push(...[...list].map((file) => ({ file, path })));
  if (uploads.current || !uploads.queue.length) return;
  uploads.done = 0;
  uploads.failed = [];
  while ((uploads.current = uploads.queue.shift())) {
    drawUploads();
    const { file } = uploads.current;
    try {
      await sendFile(uploads.current);
      uploads.done += 1;
    } catch (error) {
      uploads.failed.push({ name: file.name, reason: error.message });
    }
    if (state.view === "files") await refreshFiles();
  }
  uploads.current = null;
  drawUploads();
}

window.addEventListener("beforeunload", (event) => { if (uploads.current) event.preventDefault(); });

const filePicker = document.querySelector("#file-picker");
filePicker.addEventListener("change", () => {
  addUploads(filePicker.files);
  filePicker.value = "";
});

const draggingFiles = (event) => event.dataTransfer?.types.includes("Files");
const canDrop = () => state.view === "files" && files.status === "ready" && !files.showTrash;
document.addEventListener("dragover", (event) => {
  if (!draggingFiles(event)) return;
  event.preventDefault(); // sin esto, soltar fuera abriría el archivo y cerraría el panel
  event.dataTransfer.dropEffect = canDrop() ? "copy" : "none";
  dashboard.querySelector(".file-drop")?.classList.add("is-over");
});
document.addEventListener("dragleave", (event) => {
  if (!event.relatedTarget) dashboard.querySelector(".file-drop")?.classList.remove("is-over");
});
document.addEventListener("drop", (event) => {
  if (!draggingFiles(event)) return;
  event.preventDefault();
  dashboard.querySelector(".file-drop")?.classList.remove("is-over");
  if (!canDrop()) return;
  const entries = [...event.dataTransfer.items].map((item) => [item.webkitGetAsEntry?.(), item.getAsFile()]);
  if (entries.some(([entry]) => entry?.isDirectory)) showToast("Las carpetas enteras no se pueden arrastrar: crea la carpeta y sube sus archivos.");
  addUploads(entries.filter(([entry, file]) => file && !entry?.isDirectory).map(([, file]) => file));
});

// --- Ventana de detalles, nueva carpeta y confirmaciones ---

const closeButton = '<button class="icon-button" type="button" data-action="file-close" aria-label="Cerrar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg></button>';

function showFilesDialog(action, data, content) {
  filesDialog.dataset.submit = action;
  Object.assign(filesDialog.dataset, data);
  filesDialog.innerHTML = `<form method="dialog">${content}</form>`;
  if (!filesDialog.open) filesDialog.showModal();
}

function filePreview(item, path) {
  const kind = kindOf(item);
  if (!openable[kind]?.includes(extensionOf(item.nombre))) return "";
  const url = escapeHtml(contentUrl(path, true));
  if (kind === "imagen") return `<a href="${url}" target="_blank"><img class="file-preview" src="${url}" alt="Vista previa de ${escapeHtml(item.nombre)}" /></a>`;
  if (kind === "video") return `<video class="file-preview" src="${url}" controls preload="metadata"></video>`;
  if (kind === "audio") return `<audio src="${url}" controls preload="metadata"></audio>`;
  return `<a class="net-button" href="${url}" target="_blank">Abrir en otra pestaña</a>`;
}

async function openFileDetails(name) {
  const item = files.data.elementos.find((element) => element.nombre === name);
  const folder = files.path;
  const path = joinPath(folder, name);
  let folders = [folder];
  try {
    folders = (await filesRequest("/api/archivos/carpetas")).carpetas;
  } catch (error) {
    showToast(error.message);
    return;
  }
  // Una carpeta no puede ir dentro de sí misma.
  if (item.carpeta) folders = folders.filter((option) => option !== path && !option.startsWith(`${path}/`));
  showFilesDialog("mover", { path }, `
    <div class="net-dialog-heading">${kindIcon(item)}<h2 id="files-dialog-title">${escapeHtml(name)}</h2>${closeButton}</div>
    ${item.carpeta ? "" : filePreview(item, path)}
    <label>Nombre<input name="nombre" value="${escapeHtml(name)}" maxlength="200" autocomplete="off" required /></label>
    <label>Carpeta<select name="carpeta">${folders.map((option) => `<option value="${escapeHtml(option)}" ${option === folder ? "selected" : ""}>${escapeHtml(option || "Inicio")}</option>`).join("")}</select></label>
    <div class="net-dialog-actions">
      <button class="net-button is-danger" type="button" data-action="file-delete">Borrar</button>
      ${item.carpeta ? "" : `<a class="net-button" href="${escapeHtml(contentUrl(path))}" download>Descargar</a>`}
      <button class="net-button is-primary" type="submit">Guardar cambios</button>
    </div>`);
}

filesDialog.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target.elements;
  const { submit, path } = filesDialog.dataset;
  if (submit === "mover") await filesPost("mover", { ruta: path, carpeta: form.carpeta.value, nombre: form.nombre.value.trim() }, "Cambios guardados.");
  else if (submit === "carpeta") await filesPost("carpeta", { ruta: path, nombre: form.nombre.value.trim() }, "Carpeta creada.");
  else await filesPost("vaciar-papelera", {}, "Papelera vacía.");
});
// Al cerrar se quita el contenido para que no siga sonando un vídeo.
filesDialog.addEventListener("close", () => filesDialog.querySelectorAll("video, audio").forEach((media) => media.pause()));

async function handleFilesAction(button) {
  switch (button.dataset.action) {
    case "file-upload":
      filePicker.click();
      break;
    case "file-cancel":
      uploads.queue = [];
      uploads.current?.request?.abort();
      break;
    case "file-upload-close":
      uploads.done = 0;
      uploads.failed = [];
      drawUploads();
      break;
    case "file-enter":
      await openFolder(joinPath(files.path, button.dataset.name));
      break;
    case "file-goto":
      await openFolder(button.dataset.path);
      break;
    case "file-details":
      await openFileDetails(button.dataset.name);
      break;
    case "file-close":
      filesDialog.close();
      break;
    case "file-new-folder":
      showFilesDialog("carpeta", { path: files.path }, `
        <div class="net-dialog-heading">${kindIcon({ carpeta: true })}<h2 id="files-dialog-title">Nueva carpeta</h2>${closeButton}</div>
        <label>Nombre<input name="nombre" maxlength="200" autocomplete="off" required autofocus /></label>
        <div class="net-dialog-actions"><button class="net-button is-primary" type="submit">Crear carpeta</button></div>`);
      break;
    case "file-delete":
      await filesPost("borrar", { ruta: filesDialog.dataset.path }, "Movido a la papelera.");
      break;
    case "file-trash":
      files.showTrash = !files.showTrash;
      await refreshFiles({ enter: true });
      break;
    case "file-restore":
      await filesPost("recuperar", { id: button.dataset.id }, "Recuperado.");
      break;
    case "file-empty":
      showFilesDialog("vaciar", {}, `
        <div class="net-dialog-heading"><h2 id="files-dialog-title">¿Vaciar la papelera?</h2>${closeButton}</div>
        <p>Se borrarán para siempre ${files.trash.length === 1 ? "1 elemento" : `${files.trash.length} elementos`}. No se pueden recuperar después.</p>
        <div class="net-dialog-actions"><button class="net-button is-danger" type="submit">Vaciar papelera</button></div>`);
      break;
    default:
      break;
  }
}

window.setInterval(() => {
  if (!document.hidden && state.view === "files" && !filesDialog.open) refreshFiles();
}, 5000);
