// Sección Red: datos reales que entrega red/servidor.py en /api/red.

const network = { data: null, status: "loading", filter: "all" };

const deviceTypes = {
  router: { label: "Router", color: "green", path: '<path d="M4 14h16v6H4zM8 17h.01M12 17h.01M16 14V9M12.5 6a5 5 0 0 1 7 0" />' },
  ordenador: { label: "Ordenador", color: "blue", path: '<path d="M4 5h16v11H4zM2 20h20" />' },
  movil: { label: "Móvil", color: "violet", path: '<path d="M7 2.5h10v19H7zM11 18.5h2" />' },
  tablet: { label: "Tablet", color: "violet", path: '<path d="M4 3h16v18H4zM11 18h2" />' },
  tv: { label: "Televisión", color: "amber", path: '<path d="M3 5h18v12H3zM8 21h8" />' },
  altavoz: { label: "Altavoz", color: "amber", path: '<path d="M6 2.5h12v19H6zM12 7h.01" /><circle cx="12" cy="14.5" r="3.5" />' },
  camara: { label: "Cámara", color: "blue", path: '<path d="M3 7h12v10H3zM15 11l6-3v8l-6-3" />' },
  impresora: { label: "Impresora", color: "blue", path: '<path d="M7 8V3h10v5M7 17H3V8h18v9h-4M7 14h10v7H7z" />' },
  enchufe: { label: "Enchufe o domótica", color: "green", path: '<path d="M12 22v-5M7 8V3M17 8V3M5 8h14v4a7 7 0 0 1-14 0V8Z" />' },
  consola: { label: "Consola", color: "rose", path: '<path d="M7 7h10a5 5 0 0 1 0 10l-2-2H9l-2 2A5 5 0 0 1 7 7ZM8 10v3M6.5 11.5h3M16 11.5h.01" />' },
  otro: { label: "Sin identificar", color: "rose", path: '<circle cx="12" cy="12" r="9" /><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .8-1 1.7M12 16.5h.01" />' },
};

// Los nombres los anuncian los propios dispositivos: nunca van al HTML sin escapar.
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);
}

function typeOf(device) {
  return deviceTypes[device.tipo] ? device.tipo : device.tipoProbable;
}

function deviceName(device) {
  if (device.nombre) return device.nombre;
  if (device.nombreRed) return [device.nombreRed, device.fabricante].filter(Boolean).join(" ");
  if (device.host) return device.host;
  if (device.esRouter) return "Router";
  return "Dispositivo sin identificar";
}

function deviceHint(device) {
  if (device.esEste) return "Este ordenador";
  if (device.modelo) return device.modelo;
  if (device.esRouter) return "Puerta de enlace";
  if (device.servicios?.some((service) => service.startsWith("_matter"))) return "Compatible con Matter (domótica)";
  if (device.macPrivada) return "Dirección privada: suele ser un móvil o tablet";
  return deviceTypes[typeOf(device)].label;
}

function timeAgo(seconds) {
  const minutes = Math.floor((Date.now() / 1000 - seconds) / 60);
  if (minutes < 1) return "Ahora mismo";
  if (minutes < 60) return `Hace ${minutes} min`;
  if (minutes < 1440) return `Hace ${Math.floor(minutes / 60)} h`;
  return new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(seconds * 1000);
}

function typeIcon(type) {
  return `<span class="device-icon ${deviceTypes[type].color}"><svg viewBox="0 0 24 24" aria-hidden="true">${deviceTypes[type].path}</svg></span>`;
}

function networkRow(device) {
  const tag = device.conocido ? "" : '<span class="net-tag">Por revisar</span>';
  return `
    <button class="net-device ${device.conectado ? "" : "is-offline"}" type="button" data-action="net-open" data-mac="${escapeHtml(device.mac)}">
      ${typeIcon(typeOf(device))}
      <span class="net-device-copy"><strong>${escapeHtml(deviceName(device))}</strong><span>${escapeHtml(deviceHint(device))}</span></span>
      ${tag}
      <span class="net-device-status"><span><i class="tiny-dot"></i>${device.conectado ? "Conectado" : timeAgo(device.ultimaVez)}</span><span>${escapeHtml(device.ip)}</span></span>
    </button>`;
}

function networkEvents(data) {
  const texts = { nuevo: "Dispositivo nuevo en la red", conectado: "Se ha conectado", desconectado: "Se ha desconectado" };
  const rows = data.eventos.slice(0, 8).map((event) => {
    const device = data.dispositivos.find((item) => item.mac === event.mac);
    if (!device) return "";
    return `<div class="net-event"><div><strong>${escapeHtml(deviceName(device))}</strong><span>${texts[event.clase]}</span></div><time>${timeAgo(event.hora)}</time></div>`;
  });
  return rows.join("") || '<p class="net-empty">Aquí verás quién entra y sale de la red a partir de ahora.</p>';
}

function networkMobile(movil) {
  if (!movil) return "";
  const body = movil.url
    ? `<p>Conéctalo a la wifi de casa, abre esta dirección y escribe la clave una sola vez.</p>
       <dl class="net-facts"><div><dt>Dirección</dt><dd>${escapeHtml(movil.url)}</dd></div><div><dt>Clave</dt><dd><code>${escapeHtml(movil.clave)}</code></dd></div></dl>`
    : "<p>Ahora el panel solo se abre en este ordenador. Para verlo en el móvil, arráncalo con <code>py red/servidor.py --lan</code>.</p>";
  return `<section class="panel net-mobile"><h2>Verlo desde el móvil</h2>${body}</section>`;
}

function networkView() {
  const heading = (extra = "") => `
    <div class="page-heading"><div><span class="section-kicker">TU RED DE CASA</span><h1>Red</h1><p>Quién está conectado a tu wifi y a tu router.</p></div>${extra}</div>`;

  if (network.status === "loading") return `${heading()}<section class="panel"><p class="net-empty">Buscando dispositivos en la red…</p></section>`;
  if (network.status === "offline") {
    return `${heading()}<section class="panel net-offline"><h2>No hay conexión con el servidor de la red</h2>
      <p>Esta sección necesita que el panel se abra con su propio servidor. En la carpeta del proyecto, ejecuta:</p><code>py red/servidor.py</code>
      <p>Después entra en <a href="http://localhost:8080">http://localhost:8080</a>.</p></section>`;
  }

  const { data } = network;
  const devices = [...data.dispositivos].sort((a, b) =>
    b.conectado - a.conectado || b.esRouter - a.esRouter || a.conocido - b.conocido || deviceName(a).localeCompare(deviceName(b), "es"));
  const online = devices.filter((device) => device.conectado).length;
  const unknown = devices.filter((device) => !device.conocido).length;
  const filters = { all: ["Todos", () => true], online: ["Conectados", (d) => d.conectado], review: ["Por revisar", (d) => !d.conocido] };
  const visible = devices.filter(filters[network.filter][1]);
  const { internetMs: latency, router, hora } = data.info;

  return `
    ${heading(`<button class="net-button" type="button" data-action="net-scan" ${data.escaneando ? "disabled" : ""}>${data.escaneando ? "Buscando…" : "Buscar ahora"}</button>`)}
    ${data.error ? `<p class="net-warning" role="alert">El último escaneo ha fallado: ${escapeHtml(data.error)}</p>` : ""}
    <div class="net-summary">
      <article class="panel"><p>Conectados</p><strong>${online}</strong><span>${devices.length} vistos en total</span></article>
      <article class="panel ${unknown ? "needs-review" : ""}"><p>Por revisar</p><strong>${unknown}</strong><span>${unknown ? "Ponles nombre si son tuyos" : "Todos identificados"}</span></article>
      <article class="panel"><p>Internet</p><strong>${latency == null ? "Sin conexión" : `${latency} ms`}</strong><span>${hora ? `Comprobado: ${timeAgo(hora).toLowerCase()}` : "Comprobando…"}</span></article>
    </div>
    <div class="net-layout">
      <section class="panel">
        <div class="panel-heading"><h2>Dispositivos</h2><div class="net-filters" role="group" aria-label="Filtrar dispositivos">${Object.entries(filters).map(([id, [label]]) =>
          `<button type="button" data-action="net-filter" data-filter="${id}" aria-pressed="${network.filter === id}">${label}</button>`).join("")}</div></div>
        <div class="net-list">${visible.map(networkRow).join("") || `<p class="net-empty">${devices.length ? "No hay ninguno en este filtro." : "Buscando dispositivos en la red…"}</p>`}</div>
      </section>
      <div class="net-side">
        <section class="panel"><h2>Entradas y salidas</h2>${networkEvents(data)}</section>
        ${networkMobile(data.movil)}
        ${router ? `<section class="panel"><h2>Router</h2><p>Para cambiar la wifi o bloquear un equipo, entra en la configuración del router.</p><a class="net-button" href="http://${escapeHtml(router)}/" target="_blank" rel="noreferrer">Abrir el router</a></section>` : ""}
      </div>
    </div>`;
}

const deviceDialog = document.querySelector("#device-dialog");

function openDevice(mac) {
  const device = network.data.dispositivos.find((item) => item.mac === mac);
  const facts = [
    ["Estado", device.conectado ? "Conectado" : `Visto por última vez: ${timeAgo(device.ultimaVez).toLowerCase()}`],
    ["IP", device.ip],
    ["MAC", device.mac.toUpperCase()],
    ["Se anuncia como", [device.nombreRed || device.host, device.fabricante, device.modelo].filter(Boolean).join(" · ")],
    ["Visto desde", new Intl.DateTimeFormat("es-ES", { dateStyle: "medium", timeStyle: "short" }).format(device.primeraVez * 1000)],
  ].filter(([, value]) => value);
  const type = typeOf(device);
  deviceDialog.dataset.mac = mac;
  deviceDialog.innerHTML = `
    <form method="dialog">
      <div class="net-dialog-heading">${typeIcon(type)}<h2 id="device-dialog-title">${escapeHtml(deviceName(device))}</h2><button class="icon-button" type="button" data-action="net-close" aria-label="Cerrar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg></button></div>
      <label>Nombre<input name="nombre" maxlength="60" value="${escapeHtml(device.nombre)}" placeholder="Por ejemplo, Móvil de Álvaro" autocomplete="off" /></label>
      <label>Tipo<select name="tipo">${Object.entries(deviceTypes).map(([id, item]) => `<option value="${id}" ${id === type ? "selected" : ""}>${item.label}</option>`).join("")}</select></label>
      <label class="net-check"><input name="conocido" type="checkbox" ${device.conocido ? "checked" : ""} />Lo reconozco, es de casa</label>
      <dl class="net-facts">${facts.map(([key, value]) => `<div><dt>${key}</dt><dd>${escapeHtml(value)}</dd></div>`).join("")}</dl>
      <div class="net-dialog-actions">
        ${device.conectado ? "" : '<button class="net-button" type="button" data-action="net-wake">Encender por red</button><button class="net-button is-danger" type="button" data-action="net-forget">Olvidar</button>'}
        <button class="net-button is-primary" type="submit">Guardar</button>
      </div>
    </form>`;
  deviceDialog.showModal();
}

async function networkPost(action, body, message) {
  try {
    const response = await fetch(`/api/red/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error((await response.json()).error);
    showToast(message);
    await refreshNetwork();
    return true;
  } catch (error) {
    showToast(error instanceof TypeError ? "No hay conexión con el servidor." : error.message);
    return false;
  }
}

deviceDialog.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target.elements;
  const saved = await networkPost("editar", {
    mac: deviceDialog.dataset.mac,
    nombre: form.nombre.value,
    tipo: form.tipo.value,
    conocido: form.conocido.checked,
  }, "Cambios guardados.");
  if (saved) deviceDialog.close();
});

async function handleNetworkAction(button) {
  const mac = deviceDialog.dataset.mac;
  switch (button.dataset.action) {
    case "net-scan":
      await networkPost("escanear", {}, "Buscando dispositivos…");
      break;
    case "net-filter":
      network.filter = button.dataset.filter;
      render();
      break;
    case "net-open":
      openDevice(button.dataset.mac);
      break;
    case "net-close":
      deviceDialog.close();
      break;
    case "net-wake":
      await networkPost("despertar", { mac }, "Señal de encendido enviada. Solo funciona si el equipo lo tiene activado.");
      break;
    case "net-forget":
      if (await networkPost("olvidar", { mac }, "Dispositivo olvidado.")) deviceDialog.close();
      break;
    default:
      break;
  }
}

async function refreshNetwork() {
  const before = JSON.stringify([network.status, network.data]);
  try {
    const response = await fetch("/api/red");
    if (response.status === 401) return location.replace("/entrar.html");
    if (!response.ok) throw new Error(response.statusText);
    network.data = await response.json();
    network.status = "ready";
  } catch {
    network.status = "offline";
  }
  // Repintar quita el foco del teclado: solo se hace si algo ha cambiado.
  const changed = before !== JSON.stringify([network.status, network.data]);
  if (state.view === "network" && changed) {
    const focused = document.activeElement?.dataset ?? {};
    const { action, mac, filter } = focused;
    render();
    if (action) {
      [...dashboard.querySelectorAll(`[data-action="${action}"]`)]
        .find((item) => item.dataset.mac === mac && item.dataset.filter === filter)?.focus({ preventScroll: true });
    }
  }
}

window.addEventListener("load", () => {
  refreshNetwork();
  window.setInterval(() => { if (!document.hidden) refreshNetwork(); }, 5000);
});
