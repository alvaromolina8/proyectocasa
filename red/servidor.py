"""Servidor local del panel: sirve frontend/, vigila la red y guarda archivos.

Solo usa la biblioteca estándar de Python 3.12+.

    py red/servidor.py            solo accesible desde este ordenador
    py red/servidor.py --lan      accesible también desde el móvil (pide clave)
"""

import argparse
import concurrent.futures
import ctypes
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from nube import Nube

RAIZ = Path(__file__).resolve().parent.parent
FRONTEND = RAIZ / "frontend"
CARPETA_DATOS = Path(__file__).resolve().parent / "datos"
DATOS = CARPETA_DATOS / "red.json"
ACCESO = CARPETA_DATOS / "acceso.json"

INTERVALO = 60  # segundos entre escaneos
# Los móviles duermen la Wi-Fi y dejan de contestar un rato: no se dan por
# desconectados hasta que pasa este tiempo sin noticias suyas.
MARGEN = 5 * 60
MAX_EVENTOS = 200
TIPOS = {"router", "ordenador", "movil", "tablet", "tv", "altavoz", "camara",
         "impresora", "enchufe", "consola", "otro"}
MAC_VALIDA = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


# --- Descubrimiento -------------------------------------------------------

def ip_local():
    """IP de la interfaz por la que se sale a Internet (no envía nada)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("1.1.1.1", 53))
        return s.getsockname()[0]


def puerta_de_enlace():
    if sys.platform == "win32":
        salida = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True).stdout
        m = re.search(rb"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", salida)
    else:
        salida = subprocess.run(["ip", "route", "show", "default"], capture_output=True).stdout
        m = re.search(rb"via (\d+\.\d+\.\d+\.\d+)", salida)
    return m[1].decode() if m else None


class _FilaVecino(ctypes.Structure):  # MIB_IPNET_ROW2
    _fields_ = [
        ("direccion", ctypes.c_ubyte * 28), ("interfaz", ctypes.c_uint32),
        ("luid", ctypes.c_uint64), ("mac", ctypes.c_ubyte * 32),
        ("largo_mac", ctypes.c_uint32), ("estado", ctypes.c_int32),
        ("marcas", ctypes.c_ubyte), ("alcanzable", ctypes.c_uint32),
    ]


def _arp_windows(ip, interfaz):
    # ResolveIpNetEntry2 descarta la entrada en caché y pregunta de nuevo, así
    # que no da por conectados a dispositivos que ya se han ido.
    fila = _FilaVecino(interfaz=interfaz)
    ctypes.memmove(fila.direccion, struct.pack("<HH4s", socket.AF_INET, 0, socket.inet_aton(ip)), 8)
    if ctypes.windll.iphlpapi.ResolveIpNetEntry2(ctypes.byref(fila), None) or fila.largo_mac != 6:
        return None
    return bytes(fila.mac[:6]).hex(":")


def leer_ip_neigh(texto):
    """Interpreta `ip neigh` y devuelve {ip: mac} de los vecinos confirmados."""
    return {m[1]: m[2].lower() for m in re.finditer(
        r"^(\S+) dev \S+ lladdr (\S+).* (?:REACHABLE|DELAY|PROBE)\s*$", texto, re.M)}


def buscar_arp(ips):
    """Pregunta por ARP a cada IP y devuelve {ip: mac} de las que responden."""
    if sys.platform == "win32":
        interfaz = ctypes.c_ulong()
        ctypes.windll.iphlpapi.GetBestInterface(
            struct.unpack("<I", socket.inet_aton(ips[0]))[0], ctypes.byref(interfaz))
        with concurrent.futures.ThreadPoolExecutor(128) as grupo:
            macs = grupo.map(lambda ip: _arp_windows(ip, interfaz.value), ips)
            return {ip: mac for ip, mac in zip(ips, macs) if mac}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for ip in ips:  # un datagrama cualquiera obliga al sistema a hacer ARP
            try:
                s.sendto(b"", (ip, 9))
            except OSError:
                pass
    time.sleep(4)
    return leer_ip_neigh(subprocess.run(["ip", "-4", "neigh"], capture_output=True, text=True).stdout)


def _descripcion_upnp(ip, ubicacion):
    """Nombre y modelo que anuncia un dispositivo UPnP. Son datos no fiables."""
    url = urlsplit(ubicacion)
    if url.scheme != "http" or url.hostname != ip:
        return {}
    conexion = http.client.HTTPConnection(ip, url.port or 80, timeout=3)
    try:
        conexion.request("GET", url.path or "/")
        xml = conexion.getresponse().read(65536).decode("utf-8", "replace")
    finally:
        conexion.close()
    campos = {"nombre": "friendlyName", "fabricante": "manufacturer", "modelo": "modelName"}
    datos = {}
    for clave, etiqueta in campos.items():
        m = re.search(rf"<{etiqueta}>([^<]{{1,200}})</{etiqueta}>", xml)
        if m:
            datos[clave] = m[1].strip()[:80]
    return datos


def buscar_ssdp(mi_ip):
    """Busca televisores, altavoces, etc. que se anuncian por UPnP."""
    ubicaciones = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind((mi_ip, 0))
        s.sendto(b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
                 b'MAN: "ssdp:discover"\r\nMX: 2\r\nST: ssdp:all\r\n\r\n', ("239.255.255.250", 1900))
        fin = time.monotonic() + 3.5
        while (resto := fin - time.monotonic()) > 0:
            s.settimeout(resto)
            try:
                datos, (ip, _) = s.recvfrom(4096)
            except OSError:
                break
            m = re.search(rb"(?im)^location:\s*(\S+)", datos)
            if m:
                ubicaciones.setdefault(ip, m[1].decode("latin-1"))
    resultado = {}
    for ip, ubicacion in ubicaciones.items():
        try:
            resultado[ip] = _descripcion_upnp(ip, ubicacion)
        except (OSError, ValueError, http.client.HTTPException):
            resultado[ip] = {}
    return resultado


def buscar_mdns(mi_ip):
    """Servicios que anuncia cada equipo por mDNS: {ip: {"_googlecast", ...}}."""
    nombre = b"".join(bytes([len(p)]) + p for p in (b"_services", b"_dns-sd", b"_udp", b"local")) + b"\0"
    consulta = struct.pack(">6H", 0, 0, 1, 0, 0, 0) + nombre + struct.pack(">HH", 12, 0x8001)
    encontrados = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind((mi_ip, 0))
        s.sendto(consulta, ("224.0.0.251", 5353))
        fin = time.monotonic() + 3
        while (resto := fin - time.monotonic()) > 0:
            s.settimeout(resto)
            try:
                datos, (ip, _) = s.recvfrom(9000)
            except OSError:
                break
            servicios = {x.decode() for x in re.findall(rb"_[a-z][a-z0-9-]{2,20}", datos)}
            encontrados.setdefault(ip, set()).update(servicios - {"_services", "_dns-sd", "_udp", "_tcp", "_sub"})
    return encontrados


def nombre_de_host(ip):
    try:
        return socket.gethostbyaddr(ip)[0][:80]
    except OSError:
        return None


def comprobar_internet():
    """Milisegundos que tarda en abrirse una conexión con Internet, o None."""
    for destino in ("1.1.1.1", "8.8.8.8"):
        inicio = time.monotonic()
        try:
            socket.create_connection((destino, 443), timeout=3).close()
            return round((time.monotonic() - inicio) * 1000)
        except OSError:
            pass
    return None


def tipo_probable(dispositivo, servicios):
    texto = f"{dispositivo.get('nombreRed', '')} {dispositivo.get('modelo', '')}".lower()
    if "_androidtvremote2" in servicios or re.search(r"\btv\b|mitv|bravia|chromecast", texto):
        return "tv"
    if servicios & {"_ipp", "_ipps", "_printer", "_pdl-datastream"}:
        return "impresora"
    if servicios & {"_sonos", "_raop"}:
        return "altavoz"
    if re.search(r"desktop-|laptop-|macbook|portatil", texto):
        return "ordenador"
    if re.search(r"iphone|android|galaxy|pixel", texto):
        return "movil"
    return "otro"


# --- Estado ---------------------------------------------------------------

class Red:
    def __init__(self, archivo=DATOS):
        self.archivo = archivo
        self.cerrojo = threading.Lock()
        self.pedido = threading.Event()
        self.escaneando = False
        self.error = None
        self.info = {}
        self.sin_nombre = set()  # ya se les buscó nombre de host sin éxito
        self.dispositivos = {}
        self.eventos = []
        if archivo.exists():
            guardado = json.loads(archivo.read_text("utf-8"))
            self.dispositivos = guardado["dispositivos"]
            self.eventos = guardado["eventos"]

    def _guardar(self):
        self.archivo.parent.mkdir(parents=True, exist_ok=True)
        temporal = self.archivo.with_suffix(".tmp")
        temporal.write_text(json.dumps(
            {"dispositivos": self.dispositivos, "eventos": self.eventos},
            ensure_ascii=False, indent=1), "utf-8")
        temporal.replace(self.archivo)

    def _evento(self, clase, mac, ahora):
        self.eventos.insert(0, {"clase": clase, "mac": mac, "hora": ahora})
        del self.eventos[MAX_EVENTOS:]

    def escanear(self):
        mi_ip = ip_local()
        router = puerta_de_enlace()
        # Las redes domésticas son /24; con eso el barrido dura unos segundos.
        red = ipaddress.ip_network(f"{mi_ip}/24", strict=False)
        ips = [str(ip) for ip in red.hosts()]
        with concurrent.futures.ThreadPoolExecutor(4) as grupo:
            t_arp = grupo.submit(buscar_arp, ips)
            t_ssdp = grupo.submit(buscar_ssdp, mi_ip)
            t_mdns = grupo.submit(buscar_mdns, mi_ip)
            t_net = grupo.submit(comprobar_internet)
            vistos, ssdp, mdns, ms = t_arp.result(), t_ssdp.result(), t_mdns.result(), t_net.result()

        with self.cerrojo:
            conocidas = {d["ip"] for d in self.dispositivos.values()}
        # Segunda oportunidad para los que ya conocemos o han hablado por otra vía.
        pendientes = [ip for ip in (conocidas | set(ssdp) | set(mdns)) - set(vistos) if ip in ips]
        if pendientes:
            vistos.update(buscar_arp(pendientes))

        with self.cerrojo:
            buscar = [ip for ip, mac in vistos.items() if mac not in self.sin_nombre
                      and not self.dispositivos.get(mac, {}).get("host")]
        with concurrent.futures.ThreadPoolExecutor(16) as grupo:
            hosts = dict(zip(buscar, grupo.map(nombre_de_host, buscar)))

        ahora = int(time.time())
        with self.cerrojo:
            primera_vez = not self.dispositivos
            for ip, mac in vistos.items():
                d = self.dispositivos.get(mac)
                if d is None:
                    # Lo que ya estaba al estrenar el panel no es una novedad.
                    d = self.dispositivos[mac] = {
                        "nombre": "", "tipo": "", "conocido": ip in (mi_ip, router),
                        "primeraVez": ahora, "conectado": True}
                    if not primera_vez:
                        self._evento("nuevo", mac, ahora)
                elif not d["conectado"]:
                    self._evento("conectado", mac, ahora)
                d.update(ip=ip, ultimaVez=ahora, conectado=True)
                if hosts.get(ip):
                    d["host"] = hosts[ip]
                elif ip in hosts:
                    self.sin_nombre.add(mac)
                upnp = ssdp.get(ip, {})
                if upnp.get("nombre"):
                    d["nombreRed"] = upnp["nombre"]
                for campo in ("fabricante", "modelo"):
                    if upnp.get(campo):
                        d[campo] = upnp[campo]
                if mdns.get(ip):
                    d["servicios"] = sorted(set(d.get("servicios", [])) | mdns[ip])
                if ip == router:
                    d["tipoProbable"] = "router"
                elif ip == mi_ip:
                    d["tipoProbable"] = "ordenador"
                else:
                    d["tipoProbable"] = tipo_probable(
                        {"nombreRed": d.get("nombreRed") or d.get("host") or "", "modelo": d.get("modelo", "")},
                        set(d.get("servicios", [])))
            for mac, d in self.dispositivos.items():
                if d["conectado"] and ahora - d["ultimaVez"] > MARGEN:
                    d["conectado"] = False
                    self._evento("desconectado", mac, d["ultimaVez"])
            self.info = {"ip": mi_ip, "router": router, "internetMs": ms, "hora": ahora}
            self._guardar()

    def bucle(self):
        while True:
            self.pedido.clear()
            self.escaneando = True
            try:
                self.escanear()
                self.error = None
            except Exception as e:  # sin red, etc.: se reintenta en la siguiente vuelta
                self.error = str(e)
                print("Fallo al escanear:", e, file=sys.stderr)
            self.escaneando = False
            self.pedido.wait(INTERVALO)

    def resumen(self):
        with self.cerrojo:
            lista = []
            for mac, d in self.dispositivos.items():
                lista.append({
                    **d, "mac": mac,
                    # Bit "administrada localmente": MAC inventada por el equipo.
                    "macPrivada": bool(int(mac[:2], 16) & 2),
                    "esRouter": d["ip"] == self.info.get("router"),
                    "esEste": d["ip"] == self.info.get("ip"),
                })
            return {"dispositivos": lista, "eventos": self.eventos[:30], "info": self.info,
                    "escaneando": self.escaneando, "error": self.error}

    def editar(self, mac, cambios):
        nombre, tipo, conocido = cambios.get("nombre"), cambios.get("tipo"), cambios.get("conocido")
        if not isinstance(nombre, str) or len(nombre) > 60:
            raise ValueError("El nombre no es válido.")
        if tipo not in TIPOS or not isinstance(conocido, bool):
            raise ValueError("Los datos no son válidos.")
        with self.cerrojo:
            self.dispositivos[mac].update(nombre=nombre.strip(), tipo=tipo, conocido=conocido)
            self._guardar()

    def olvidar(self, mac):
        with self.cerrojo:
            if self.dispositivos[mac]["conectado"]:
                raise ValueError("Solo se pueden olvidar dispositivos desconectados.")
            del self.dispositivos[mac]
            self.eventos = [e for e in self.eventos if e["mac"] != mac]
            self._guardar()

    def despertar(self, mac):
        with self.cerrojo:
            self.dispositivos[mac]  # solo equipos ya vistos en la red
        paquete = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
        mi_ip = ip_local()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((mi_ip, 0))
            s.sendto(paquete, (mi_ip.rsplit(".", 1)[0] + ".255", 9))


# --- Web ------------------------------------------------------------------

def host_permitido(host):
    """Acepta IPs, localhost y el nombre de este equipo.

    Evita que una web ajena apunte su dominio a esta máquina (DNS rebinding).
    """
    nombre = urlsplit(f"//{host}").hostname or ""
    try:
        ipaddress.ip_address(nombre)
        return True
    except ValueError:
        propio = socket.gethostname().lower()
        return nombre in ("localhost", propio, f"{propio}.local")


class Acceso:
    """Clave que se pide a los demás equipos de la red (el móvil, por ejemplo)."""

    # Sin caracteres que se confundan al copiarlos: 0/o, 1/l/i.
    LETRAS = "abcdefghjkmnpqrstuvwxyz23456789"

    def __init__(self, url=None, archivo=ACCESO):
        self.url = url  # dirección para el móvil; None si no se ha abierto a la red
        self.cerrojo = threading.Lock()
        if archivo.exists():
            datos = json.loads(archivo.read_text("utf-8"))
        else:
            datos = {"clave": "".join(secrets.choice(self.LETRAS) for _ in range(10)),
                     "sesion": secrets.token_urlsafe(32)}
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_text(json.dumps(datos), "utf-8")
        self.clave, self.sesion = datos["clave"], datos["sesion"]

    def comprobar(self, clave):
        correcta = isinstance(clave, str) and secrets.compare_digest(
            clave.strip().lower().encode(), self.clave.encode())
        if not correcta:
            with self.cerrojo:  # un intento fallido por segundo entre todos los equipos
                time.sleep(1)
        return correcta

    def cookie_valida(self, cabecera):
        m = re.search(r"(?:^|;\s*)casa_sesion=([^;]+)", cabecera or "")
        return bool(m) and secrets.compare_digest(m[1].encode(), self.sesion.encode())


# Lo que el navegador puede abrir sin riesgo. El resto (HTML, SVG...) podría
# llevar código que actuara en nombre del panel, así que solo se descarga.
VISIBLES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".avif": "image/avif", ".mp4": "video/mp4", ".m4v": "video/mp4",
    ".webm": "video/webm", ".mov": "video/quicktime", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
    ".ogg": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac", ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8", ".csv": "text/plain; charset=utf-8",
}


def leer_rango(cabecera, total):
    """Primer y último byte de «Range: bytes=...», o None si se pide entero."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", cabecera or "")
    if not m or not (m[1] or m[2]):
        return None
    if m[1]:
        inicio, fin = int(m[1]), min(int(m[2]) if m[2] else total - 1, total - 1)
    else:
        inicio, fin = max(0, total - int(m[2])), total - 1
    if inicio > fin:
        raise ValueError
    return inicio, fin


def es_de_casa(cliente, mi_ip, router):
    """Solo admite equipos de la misma red local.

    Si alguien abriera el puerto en el router, las visitas de Internet llegarían
    con una IP pública o con la del propio router: se rechazan las dos.
    """
    if cliente == "127.0.0.1":
        return True
    red = ipaddress.ip_network(f"{mi_ip}/24", strict=False)
    return red.is_private and ipaddress.ip_address(cliente) in red and cliente != router


class ServidorDeCasa(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, router=None, **kwargs):
        self.router = router
        super().__init__(*args, **kwargs)

    def verify_request(self, peticion, cliente):
        return es_de_casa(cliente[0], peticion.getsockname()[0], self.router)

    def handle_error(self, peticion, cliente):
        # Cancelar una descarga o cerrar la pestaña no es un fallo del servidor.
        if not isinstance(sys.exception(), (ConnectionError, TimeoutError)):
            super().handle_error(peticion, cliente)


class Peticion(SimpleHTTPRequestHandler):
    timeout = 15  # corta las conexiones que se quedan abiertas sin decir nada
    PUBLICOS = {"/entrar.html", "/entrar.js", "/manifest.webmanifest", "/icono.svg"}

    def __init__(self, *args, red, acceso, nube, **kwargs):
        self.red = red
        self.nube = nube
        self.acceso = acceso
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"))
        super().end_headers()

    def _es_local(self):
        return self.client_address[0] == "127.0.0.1"

    def _autorizado(self):
        return self._es_local() or self.acceso.cookie_valida(self.headers.get("Cookie"))

    def _json(self, datos, estado=200, cookie=None):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode()
        self.send_response(estado)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        if not host_permitido(self.headers.get("Host", "")):
            return self._json({"error": "Host no permitido."}, 403)
        if not self._autorizado() and self.path not in self.PUBLICOS:
            if self.path.startswith("/api/"):
                return self._json({"error": "Hace falta la clave."}, 401)
            self.send_response(302)
            self.send_header("Location", "/entrar.html")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if self.path == "/api/red":
            resumen = self.red.resumen()
            if self._es_local():  # la clave solo se enseña en este ordenador
                resumen["movil"] = {"url": self.acceso.url, "clave": self.acceso.clave}
            return self._json(resumen)
        url = urlsplit(self.path)
        if url.path.startswith("/api/archivos"):
            return self._leer_archivos(url)
        super().do_GET()

    def _leer_archivos(self, url):
        datos = {clave: valores[0] for clave, valores in parse_qs(url.query).items()}
        ruta = datos.get("ruta", "")
        try:
            if url.path == "/api/archivos":
                self._json(self.nube.listar(ruta))
            elif url.path == "/api/archivos/carpetas":
                self._json({"carpetas": self.nube.carpetas()})
            elif url.path == "/api/archivos/papelera":
                self._json({"elementos": self.nube.ver_papelera()})
            elif url.path == "/api/archivos/contenido":
                self._enviar_archivo(self.nube.archivo(ruta), "ver" in datos)
            else:
                self._json({"error": "No existe."}, 404)
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except FileNotFoundError:
            self._json({"error": "Ya no existe."}, 404)
        except PermissionError:
            self._json({"error": "Otro programa está usando ese archivo."}, 409)

    def _enviar_archivo(self, ruta, ver):
        tipo = VISIBLES.get(ruta.suffix.lower()) if ver else None
        with open(ruta, "rb") as f:
            total = os.fstat(f.fileno()).st_size
            try:
                rango = leer_rango(self.headers.get("Range"), total)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            inicio, fin = rango or (0, total - 1)
            self.send_response(206 if rango else 200)
            self.send_header("Content-Type", tipo or "application/octet-stream")
            self.send_header("Content-Disposition",
                             f"{'inline' if tipo else 'attachment'}; filename*=UTF-8''{quote(ruta.name, safe='')}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(fin - inicio + 1))
            if rango:
                self.send_header("Content-Range", f"bytes {inicio}-{fin}/{total}")
            self.end_headers()
            f.seek(inicio)
            falta = fin - inicio + 1
            while falta > 0 and (trozo := f.read(min(falta, 256 * 1024))):
                self.wfile.write(trozo)
                falta -= len(trozo)

    def do_HEAD(self):
        self.send_error(405)

    def _viene_del_panel(self):
        """Una página abierta en otra pestaña no puede dar órdenes al panel."""
        host, origen = self.headers.get("Host", ""), self.headers.get("Origin")
        return host_permitido(host) and (not origen or urlsplit(origen).netloc == host)

    def do_PUT(self):
        """Subida de un archivo: el cuerpo de la petición es el propio archivo."""
        if not self._viene_del_panel():
            return self._json({"error": "Petición no permitida."}, 403)
        if not self._autorizado():
            return self._json({"error": "Hace falta la clave."}, 401)
        url = urlsplit(self.path)
        if url.path != "/api/archivos/subir":
            return self._json({"error": "No existe."}, 404)
        datos = {clave: valores[0] for clave, valores in parse_qs(url.query).items()}
        try:
            largo = self.headers.get("Content-Length", "")
            if not largo.isdecimal():
                raise ValueError("Falta el tamaño del archivo.")
            nombre = self.nube.subir(datos.get("ruta", ""), datos.get("nombre", ""), self.rfile, int(largo))
            self._json({"ok": True, "nombre": nombre})
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except FileNotFoundError:
            self._json({"error": "Esa carpeta ya no existe."}, 404)
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # el otro equipo se ha ido: no hay a quién contestar
        except OSError as e:
            self._json({"error": f"No se ha podido guardar: {e.strerror}"}, 500)

    def _ordenar_archivos(self, datos):
        accion, ruta = self.path.removeprefix("/api/archivos/"), datos.get("ruta", "")
        try:
            if accion == "carpeta":
                self.nube.crear_carpeta(ruta, datos.get("nombre"))
            elif accion == "mover":
                self.nube.mover(ruta, datos.get("carpeta"), datos.get("nombre"))
            elif accion == "borrar":
                self.nube.borrar(ruta)
            elif accion == "recuperar":
                self.nube.recuperar(datos.get("id"))
            elif accion == "vaciar-papelera":
                self.nube.vaciar_papelera()
            else:
                return self._json({"error": "No existe."}, 404)
            self._json({"ok": True})
        except FileNotFoundError:
            self._json({"error": "Ya no existe."}, 404)
        except PermissionError:
            self._json({"error": "Otro programa está usando ese archivo."}, 409)

    def do_POST(self):
        if not self._viene_del_panel() or self.headers.get("Content-Type") != "application/json":
            return self._json({"error": "Petición no permitida."}, 403)
        try:
            largo = int(self.headers.get("Content-Length", 0))
            if not 0 < largo <= 4096:
                raise ValueError("Petición demasiado grande o vacía.")
            datos = json.loads(self.rfile.read(largo))
            if not isinstance(datos, dict):
                raise ValueError("Los datos no son válidos.")
            if self.path == "/api/entrar":
                if not self.acceso.comprobar(datos.get("clave")):
                    return self._json({"error": "La clave no es correcta."}, 401)
                return self._json({"ok": True}, cookie=(
                    f"casa_sesion={self.acceso.sesion}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"))
            if not self._autorizado():
                return self._json({"error": "Hace falta la clave."}, 401)
            if self.path == "/api/red/escanear":
                self.red.pedido.set()
                return self._json({"ok": True})
            if self.path.startswith("/api/archivos/"):
                return self._ordenar_archivos(datos)
            mac = datos.get("mac")
            if not isinstance(mac, str) or not MAC_VALIDA.match(mac):
                raise ValueError("La dirección MAC no es válida.")
            if self.path == "/api/red/editar":
                self.red.editar(mac, datos)
            elif self.path == "/api/red/olvidar":
                self.red.olvidar(mac)
            elif self.path == "/api/red/despertar":
                self.red.despertar(mac)
            else:
                return self._json({"error": "No existe."}, 404)
            self._json({"ok": True})
        except KeyError:
            self._json({"error": "Ese dispositivo no está en la lista."}, 404)
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except OSError as e:
            self._json({"error": f"No se ha podido completar: {e}"}, 500)


def main():
    opciones = argparse.ArgumentParser(description="Panel de casa con vista de la red.")
    opciones.add_argument("--lan", action="store_true", help="permitir el acceso desde otros equipos de la red")
    opciones.add_argument("--puerto", type=int, default=8080)
    opciones.add_argument("--nube", type=Path, default=RAIZ / "nube", metavar="CARPETA",
                          help="dónde se guardan los archivos compartidos")
    args = opciones.parse_args()

    acceso = Acceso(f"http://{ip_local()}:{args.puerto}" if args.lan else None)
    red = Red()
    servidor = ServidorDeCasa(("0.0.0.0" if args.lan else "127.0.0.1", args.puerto),
                              partial(Peticion, red=red, acceso=acceso, nube=Nube(args.nube)), router=puerta_de_enlace())
    threading.Thread(target=red.bucle, daemon=True).start()
    print(f"Panel en http://localhost:{args.puerto}", flush=True)
    if args.lan:
        print(f"Desde el móvil: {acceso.url}  (clave: {acceso.clave})", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
