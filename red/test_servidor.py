"""py -m unittest discover red"""

import http.client
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

import nube
import servidor

ROUTER, PC, MOVIL = "4c:00:00:00:00:01", "30:00:00:00:00:02", "0a:00:00:00:00:03"


class RedTest(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.archivo = Path(carpeta.name) / "red.json"
        self.red = servidor.Red(self.archivo)

    def escanear(self, vistos, hora):
        with mock.patch.multiple(
            servidor, ip_local=lambda: "10.0.0.2", puerta_de_enlace=lambda: "10.0.0.1",
            buscar_arp=lambda ips: {ip: m for ip, m in vistos.items() if ip in ips},
            buscar_ssdp=lambda ip: {}, buscar_mdns=lambda ip: {},
            comprobar_internet=lambda: 10, nombre_de_host=lambda ip: None,
        ), mock.patch.object(servidor.time, "time", lambda: hora):
            self.red.escanear()

    def clases(self):
        return [e["clase"] for e in self.red.eventos]

    def test_ciclo_de_un_dispositivo(self):
        base = {"10.0.0.1": ROUTER, "10.0.0.2": PC}
        self.escanear(base, 1000)
        self.assertEqual(self.clases(), [])
        self.escanear(base | {"10.0.0.3": MOVIL}, 1060)
        self.assertEqual(self.clases(), ["nuevo"])
        self.assertFalse(self.red.dispositivos[MOVIL]["conocido"])
        self.escanear(base, 1060 + servidor.MARGEN)  # todavía dentro del margen
        self.assertTrue(self.red.dispositivos[MOVIL]["conectado"])
        self.escanear(base, 1061 + servidor.MARGEN)
        self.assertFalse(self.red.dispositivos[MOVIL]["conectado"])
        self.escanear(base | {"10.0.0.9": MOVIL}, 2000)  # vuelve con otra IP
        self.assertEqual(self.clases(), ["conectado", "desconectado", "nuevo"])
        self.assertEqual(self.red.dispositivos[MOVIL]["ip"], "10.0.0.9")

    def test_editar_se_guarda_y_sobrevive_al_escaneo(self):
        vistos = {"10.0.0.1": ROUTER, "10.0.0.3": MOVIL}
        self.escanear(vistos, 1000)
        self.red.editar(MOVIL, {"nombre": " Móvil de Ana ", "tipo": "movil", "conocido": True})
        self.escanear(vistos, 1060)
        d = servidor.Red(self.archivo).dispositivos[MOVIL]
        self.assertEqual((d["nombre"], d["tipo"], d["conocido"]), ("Móvil de Ana", "movil", True))

    def test_validaciones(self):
        self.escanear({"10.0.0.3": MOVIL}, 1000)
        with self.assertRaises(ValueError):
            self.red.editar(MOVIL, {"nombre": "x", "tipo": "cohete", "conocido": True})
        with self.assertRaises(ValueError):
            self.red.olvidar(MOVIL)  # sigue conectado
        with self.assertRaises(KeyError):
            self.red.despertar(PC)

    def test_marca_mac_privada_y_router(self):
        self.escanear({"10.0.0.1": ROUTER, "10.0.0.3": MOVIL}, 1000)
        d = {x["mac"]: x for x in self.red.resumen()["dispositivos"]}
        self.assertTrue(d[MOVIL]["macPrivada"])
        self.assertFalse(d[ROUTER]["macPrivada"])
        self.assertTrue(d[ROUTER]["esRouter"])


class WebTest(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        red = servidor.Red(Path(carpeta.name) / "red.json")
        self.nube = nube.Nube(Path(carpeta.name) / "nube")
        self.acceso = servidor.Acceso("http://10.0.0.2:8080", Path(carpeta.name) / "acceso.json")
        self.web = servidor.ServidorDeCasa(("127.0.0.1", 0), partial(
            servidor.Peticion, red=red, acceso=self.acceso, nube=self.nube))
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)

    def pedir(self, metodo, ruta, datos=None, remoto=True, **cabeceras):
        c = http.client.HTTPConnection("127.0.0.1", self.web.server_port, timeout=5)
        cabeceras = {k.replace("_", "-"): v for k, v in cabeceras.items()}
        if datos is not None:
            cabeceras.setdefault("Content-Type", "application/json")
        with mock.patch.object(servidor.Peticion, "_es_local", lambda s: not remoto):
            c.request(metodo, ruta, json.dumps(datos) if datos is not None else None, cabeceras)
            r = c.getresponse()
            cuerpo = r.read()
        c.close()
        return r, cuerpo

    def test_desde_el_movil_hace_falta_la_clave(self):
        self.assertEqual(self.pedir("GET", "/api/red")[0].status, 401)
        self.assertEqual(self.pedir("GET", "/")[0].status, 302)
        self.assertEqual(self.pedir("GET", "/app.js")[0].status, 302)
        self.assertEqual(self.pedir("GET", "/entrar.html")[0].status, 200)
        for ruta in ("/entrar.html/../app.js", "/%61pp.js", "//app.js", "/entrar.html?/app.js", "/api/red?x=1"):
            self.assertIn(self.pedir("GET", ruta)[0].status, (302, 401), ruta)
        for ruta in ("editar", "olvidar", "despertar"):
            self.assertEqual(self.pedir("POST", f"/api/red/{ruta}", {"mac": MOVIL})[0].status, 401)
        for galleta in ("casa_sesion=", "casa_sesion=x", "otra=1"):
            self.assertEqual(self.pedir("GET", "/api/red", Cookie=galleta)[0].status, 401)
        self.assertEqual(self.pedir("POST", "/api/red/escanear", {})[0].status, 401)
        self.assertEqual(self.pedir("POST", "/api/entrar", {"clave": "mala"})[0].status, 401)

    def test_entrar_con_la_clave(self):
        r, _ = self.pedir("POST", "/api/entrar", {"clave": self.acceso.clave.upper()})
        galleta = r.getheader("Set-Cookie").split(";")[0]
        r, cuerpo = self.pedir("GET", "/api/red", Cookie=galleta)
        self.assertEqual(r.status, 200)
        self.assertNotIn("movil", json.loads(cuerpo))

    def test_en_este_ordenador_no_pide_clave_y_la_ensena(self):
        r, cuerpo = self.pedir("GET", "/api/red", remoto=False)
        self.assertEqual(json.loads(cuerpo)["movil"]["clave"], self.acceso.clave)

    def test_rechaza_otras_webs(self):
        self.assertEqual(self.pedir("GET", "/api/red", remoto=False, Host="malo.example")[0].status, 403)
        self.assertEqual(self.pedir("POST", "/api/red/escanear", {}, remoto=False, Origin="http://malo.example")[0].status, 403)
        self.assertEqual(self.pedir("POST", "/api/red/escanear", {}, remoto=False, Content_Type="text/plain")[0].status, 403)

    def test_los_archivos_piden_clave(self):
        self.nube.subir("", "secreto.txt", io.BytesIO(b"hola"), 4)
        for ruta in ("/api/archivos", "/api/archivos/contenido?ruta=secreto.txt", "/api/archivos/papelera",
                     "/api/archivos/carpetas"):
            r, cuerpo = self.pedir("GET", ruta)
            self.assertEqual(r.status, 401)
            self.assertNotIn(b"hola", cuerpo)
        self.assertEqual(self.pedir("PUT", "/api/archivos/subir?nombre=a.txt", {})[0].status, 401)
        for accion in ("carpeta", "mover", "borrar", "recuperar", "vaciar-papelera"):
            self.assertEqual(self.pedir("POST", f"/api/archivos/{accion}", {"ruta": "secreto.txt"})[0].status, 401)
        self.assertEqual([e["nombre"] for e in self.nube.listar("")["elementos"]], ["secreto.txt"])

    def test_subir_y_descargar(self):
        r, cuerpo = self.pedir("PUT", "/api/archivos/subir?nombre=a%C3%B1o.txt", "0123456", remoto=False)
        self.assertEqual((r.status, json.loads(cuerpo)["nombre"]), (200, "año.txt"))
        ruta = "/api/archivos/contenido?ruta=a%C3%B1o.txt"
        r, cuerpo = self.pedir("GET", ruta, remoto=False)
        self.assertEqual(cuerpo, b'"0123456"')
        self.assertTrue(r.getheader("Content-Disposition").startswith("attachment"))
        r, cuerpo = self.pedir("GET", ruta, remoto=False, Range="bytes=1-3")
        self.assertEqual((r.status, cuerpo, r.getheader("Content-Range")), (206, b"012", "bytes 1-3/9"))
        self.assertEqual(self.pedir("GET", ruta, remoto=False, Range="bytes=50-")[0].status, 416)
        self.assertEqual(self.pedir("PUT", "/api/archivos/subir?nombre=x", "a", remoto=False,
                                    Origin="http://malo.example")[0].status, 403)

    def test_el_html_subido_no_se_ejecuta(self):
        for nombre in ("mala.html", "mala.svg", "mala.js"):
            self.nube.subir("", nombre, io.BytesIO(b"<script>"), 8)
            r, _ = self.pedir("GET", f"/api/archivos/contenido?ruta={nombre}&ver=1", remoto=False)
            self.assertEqual(r.getheader("Content-Type"), "application/octet-stream")
            self.assertTrue(r.getheader("Content-Disposition").startswith("attachment"))

    def test_no_se_sale_de_la_carpeta(self):
        for ruta in ("..", "../papelera", "..%5C..%5Cacceso.json", "a/../../acceso.json", "/etc/passwd", "C:/Windows/win.ini",
                     "C:", "%5C%5Cservidor%5Cc", "acceso.json::$DATA", ".", "a%00b", "nul", "archivo."):
            for api in ("/api/archivos?ruta=", "/api/archivos/contenido?ruta="):
                self.assertIn(self.pedir("GET", api + ruta, remoto=False)[0].status, (400, 404), ruta)

    def test_no_sirve_archivos_de_fuera_del_frontend(self):
        self.assertEqual(self.pedir("GET", "/../red/datos/acceso.json", remoto=False)[0].status, 404)


class NubeTest(unittest.TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.base = Path(carpeta.name).resolve()
        self.nube = nube.Nube(self.base / "nube")

    def poner(self, ruta, nombre, texto=b"x"):
        return self.nube.subir(ruta, nombre, io.BytesIO(texto), len(texto))

    def nombres(self, ruta=""):
        return sorted(e["nombre"] for e in self.nube.listar(ruta)["elementos"])

    def test_subir_nunca_sustituye(self):
        self.assertEqual([self.poner("", "foto.jpg", t) for t in (b"1", b"2", b"3")],
                         ["foto.jpg", "foto (2).jpg", "foto (3).jpg"])
        self.assertEqual(self.nube.archivo("foto.jpg").read_bytes(), b"1")

    def test_una_subida_cortada_no_deja_rastro(self):
        with self.assertRaises(ConnectionError):
            self.nube.subir("", "a.bin", io.BytesIO(b"poco"), 100)
        self.assertEqual(self.nombres(), [])
        self.assertEqual(list(self.nube.temporal.iterdir()), [])

    def test_sin_espacio(self):
        with mock.patch.object(self.nube, "libre", lambda: 3), self.assertRaises(ValueError):
            self.poner("", "a.bin", b"1234")

    def test_mover_y_renombrar(self):
        self.nube.crear_carpeta("", "Viajes")
        self.nube.crear_carpeta("Viajes", "Roma")
        self.poner("", "a.txt")
        self.poner("Viajes", "a.txt", b"otro")
        with self.assertRaises(ValueError):
            self.nube.mover("a.txt", "Viajes", "a.txt")
        self.assertEqual(self.nube.archivo("Viajes/a.txt").read_bytes(), b"otro")
        self.nube.mover("a.txt", "Viajes/Roma", "b.txt")
        self.assertEqual(self.nombres("Viajes/Roma"), ["b.txt"])
        with self.assertRaises(ValueError):
            self.nube.mover("Viajes", "Viajes/Roma", "Viajes")
        self.nube.mover("Viajes", "", "viajes")  # solo cambia la mayúscula
        self.assertEqual(self.nombres(), ["viajes"])
        self.assertEqual(self.nube.carpetas(), ["", "viajes", "viajes/Roma"])

    def test_papelera(self):
        self.nube.crear_carpeta("", "Docs")
        self.poner("Docs", "a.txt", b"original")
        self.nube.borrar("Docs/a.txt")
        self.poner("Docs", "a.txt", b"nuevo")
        [borrado] = self.nube.ver_papelera()
        self.nube.recuperar(borrado["id"])
        self.assertEqual(self.nombres("Docs"), ["a (2).txt", "a.txt"])
        self.nube.borrar("Docs/a.txt")
        self.nube.borrar("Docs")
        for elemento in self.nube.ver_papelera():
            if elemento["nombre"] == "a.txt":
                self.nube.recuperar(elemento["id"])  # su carpeta ya no está: vuelve al inicio
        self.assertEqual(self.nombres(), ["a.txt"])
        self.nube.vaciar_papelera()
        self.assertEqual(self.nube.ver_papelera(), [])
        self.assertEqual(self.nombres(), ["a.txt"])
        for malo in ("..", "../archivos", "", None, "1-zz"):
            with self.assertRaises(ValueError):
                self.nube.recuperar(malo)
        for malo in ("", "..", None):
            with self.assertRaises(ValueError):
                self.nube.borrar(malo)

    @unittest.skipUnless(sys.platform == "win32", "uniones de Windows")
    def test_una_union_no_lleva_fuera(self):
        fuera = self.base / "fuera"
        fuera.mkdir()
        (fuera / "privado.txt").write_text("privado")
        union = self.nube.raiz / "atajo"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(union), str(fuera)], check=True, capture_output=True)
        self.addCleanup(lambda: union.rmdir() if union.exists() else None)
        self.assertEqual(self.nombres(), [])
        self.assertEqual(self.nube.carpetas(), [""])
        for accion in (self.nube.listar, self.nube.borrar):
            with self.assertRaises(ValueError):
                accion("atajo")
        with self.assertRaises(ValueError):
            self.nube.archivo("atajo/privado.txt")


class AuxiliaresTest(unittest.TestCase):
    def test_ip_neigh(self):
        texto = ("192.168.1.1 dev eth0 lladdr 4C:AB:f8:39:d2:70 REACHABLE\n"
                 "192.168.1.7 dev eth0  FAILED\n"
                 "192.168.1.8 dev eth0 lladdr aa:bb:cc:dd:ee:ff STALE\n")
        self.assertEqual(servidor.leer_ip_neigh(texto), {"192.168.1.1": "4c:ab:f8:39:d2:70"})

    def test_solo_admite_la_red_de_casa(self):
        def pasa(cliente, mi_ip="192.168.1.35"):
            return servidor.es_de_casa(cliente, mi_ip, "192.168.1.1")
        self.assertTrue(pasa("192.168.1.42"))
        self.assertTrue(pasa("127.0.0.1", "127.0.0.1"))
        for cliente in ("8.8.8.8", "192.168.1.1", "192.168.2.5", "10.0.0.4", "100.64.0.9"):
            self.assertFalse(pasa(cliente), cliente)
        self.assertFalse(pasa("8.8.8.9", "8.8.8.8"))  # equipo conectado directamente a Internet

    def test_host_permitido(self):
        for host in ("localhost:8080", "192.168.1.35:8080", "127.0.0.1"):
            self.assertTrue(servidor.host_permitido(host))
        for host in ("malo.example:8080", ""):
            self.assertFalse(servidor.host_permitido(host))


if __name__ == "__main__":
    unittest.main()
