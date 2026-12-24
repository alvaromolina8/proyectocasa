"""py -m unittest discover red"""

import http.client
import json
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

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
        self.acceso = servidor.Acceso("http://10.0.0.2:8080", Path(carpeta.name) / "acceso.json")
        self.web = servidor.ServidorDeCasa(("127.0.0.1", 0), partial(servidor.Peticion, red=red, acceso=self.acceso))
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

    def test_no_sirve_archivos_de_fuera_del_frontend(self):
        self.assertEqual(self.pedir("GET", "/../red/datos/acceso.json", remoto=False)[0].status, 404)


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
