"""Archivos compartidos entre los equipos de casa.

Todo vive dentro de una carpeta: `archivos/` es lo que se ve en el panel,
`papelera/` lo borrado y `subiendo/` lo que está a medio llegar. Nada de lo que
pida el navegador puede salir de ahí.
"""

import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from pathlib import Path

RESERVA = 1024 ** 3  # espacio que siempre se deja libre en el disco
MAX_CARPETAS = 2000
OCULTOS = {"desktop.ini", "thumbs.db", ".ds_store"}
RESERVADO_WINDOWS = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.I)
ID_PAPELERA = re.compile(r"\d+-[0-9a-f]{8}")


def nombre_valido(nombre):
    """Devuelve el nombre normalizado, o lanza ValueError si no sirve."""
    if not isinstance(nombre, str):
        raise ValueError("El nombre no es válido.")
    nombre = unicodedata.normalize("NFC", nombre)
    if (not nombre.strip(" .") or nombre != nombre.strip() or nombre.endswith(".")
            or len(nombre.encode("utf-8", "replace")) > 240
            or re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\ud800-\udfff]', nombre)
            or RESERVADO_WINDOWS.fullmatch(nombre)):
        raise ValueError("Ese nombre no se puede usar.")
    return nombre


def nombre_libre(carpeta, nombre):
    """Ruta sin usar en la carpeta: «foto.jpg», «foto (2).jpg»..."""
    destino, n = carpeta / nombre, 2
    base, extension = os.path.splitext(nombre)
    while os.path.lexists(destino):
        destino = carpeta / f"{base} ({n}){extension}"
        n += 1
    return destino


class Nube:
    def __init__(self, carpeta):
        carpeta = Path(carpeta)
        for nombre in ("archivos", "papelera", "subiendo"):
            (carpeta / nombre).mkdir(parents=True, exist_ok=True)
        carpeta = carpeta.resolve()
        self.raiz, self.papelera, self.temporal = (carpeta / n for n in ("archivos", "papelera", "subiendo"))
        self.cerrojo = threading.Lock()
        for resto in self.temporal.iterdir():  # subidas cortadas al apagar
            resto.unlink()

    # Toda ruta que llega de fuera pasa por aquí.
    def _ruta(self, relativa, existe=True):
        if not isinstance(relativa, str):
            raise ValueError("La ruta no es válida.")
        ruta = self.raiz.joinpath(*(nombre_valido(p) for p in relativa.split("/"))) if relativa else self.raiz
        # resolve() sigue accesos directos y uniones: si llevan fuera, no valen.
        if not ruta.resolve().is_relative_to(self.raiz):
            raise ValueError("La ruta no es válida.")
        if existe and not ruta.exists():
            raise FileNotFoundError
        return ruta

    def _elemento(self, relativa):
        ruta = self._ruta(relativa)
        if ruta == self.raiz:
            raise ValueError("Elige un archivo o una carpeta.")
        return ruta

    def _carpeta(self, relativa):
        ruta = self._ruta(relativa)
        if not ruta.is_dir():
            raise ValueError("Eso no es una carpeta.")
        return ruta

    @staticmethod
    def _visible(entrada):
        return not (entrada.is_symlink() or entrada.is_junction() or entrada.name.lower() in OCULTOS)

    def listar(self, relativa):
        elementos = []
        with os.scandir(self._carpeta(relativa)) as entradas:
            for e in entradas:
                try:
                    if self._visible(e):
                        datos = e.stat()
                        elementos.append({"nombre": e.name, "carpeta": e.is_dir(),
                                          "tamano": 0 if e.is_dir() else datos.st_size,
                                          "modificado": int(datos.st_mtime)})
                except OSError:
                    pass  # desapareció mientras se leía
        return {"ruta": relativa, "elementos": elementos, "libre": self.libre(),
                "enPapelera": sum(1 for _ in self.papelera.iterdir())}

    def libre(self):
        return max(0, shutil.disk_usage(self.raiz).free - RESERVA)

    def carpetas(self):
        lista = [""]
        for actual, subcarpetas, _ in os.walk(self.raiz):
            subcarpetas[:] = sorted(
                n for n in subcarpetas
                if not (os.path.islink(r := os.path.join(actual, n)) or os.path.isjunction(r)))
            lista += [(Path(actual) / n).relative_to(self.raiz).as_posix() for n in subcarpetas]
            if len(lista) >= MAX_CARPETAS:
                break
        return sorted(lista[:MAX_CARPETAS], key=str.casefold)

    def archivo(self, relativa):
        ruta = self._ruta(relativa)
        if not ruta.is_file():
            raise ValueError("Eso no es un archivo.")
        return ruta

    def subir(self, relativa, nombre, origen, largo):
        """Guarda `largo` bytes de `origen`. Nunca sustituye un archivo que ya existe."""
        carpeta, nombre = self._carpeta(relativa), nombre_valido(nombre)
        if largo > self.libre():
            raise ValueError("No queda espacio suficiente en el disco.")
        temporal = self.temporal / secrets.token_hex(8)
        try:
            with open(temporal, "wb") as f:
                while largo:
                    trozo = origen.read(min(largo, 1024 * 1024))
                    if not trozo:
                        raise ConnectionError("La subida se ha cortado.")
                    f.write(trozo)
                    largo -= len(trozo)
            with self.cerrojo:
                destino = nombre_libre(carpeta, nombre)
                temporal.rename(destino)
            return destino.name
        finally:
            temporal.unlink(missing_ok=True)

    def crear_carpeta(self, relativa, nombre):
        carpeta, nombre = self._carpeta(relativa), nombre_valido(nombre)
        try:
            (carpeta / nombre).mkdir()
        except FileExistsError:
            raise ValueError("Ya existe algo con ese nombre.") from None

    def mover(self, relativa, carpeta, nombre):
        """Cambia de carpeta, de nombre o ambas cosas."""
        with self.cerrojo:
            origen, destino = self._elemento(relativa), self._carpeta(carpeta) / nombre_valido(nombre)
            if str(destino) == str(origen):  # Path no distingue mayúsculas en Windows
                return
            if destino.is_relative_to(origen) and origen.is_dir() and destino.parent != origen.parent:
                raise ValueError("Una carpeta no se puede mover dentro de sí misma.")
            # En Windows «Foto» y «foto» son el mismo archivo: eso sí es un cambio válido.
            if os.path.lexists(destino) and not os.path.samefile(origen, destino):
                raise ValueError("Ya existe algo con ese nombre.")
            origen.rename(destino)

    def borrar(self, relativa):
        with self.cerrojo:
            origen = self._elemento(relativa)
            sitio = self.papelera / f"{int(time.time())}-{secrets.token_hex(4)}"
            (sitio / "dato").mkdir(parents=True)
            padre = origen.parent.relative_to(self.raiz).as_posix()
            (sitio / "origen.txt").write_text("" if padre == "." else padre, "utf-8")
            try:
                origen.rename(sitio / "dato" / origen.name)
            except OSError:
                shutil.rmtree(sitio)
                raise

    def _borrado(self, sitio):
        return next((sitio / "dato").iterdir())

    def ver_papelera(self):
        lista = []
        for sitio in self.papelera.iterdir():
            try:
                dato = self._borrado(sitio)
                lista.append({"id": sitio.name, "nombre": dato.name, "carpeta": dato.is_dir(),
                              "tamano": 0 if dato.is_dir() else dato.stat().st_size,
                              "origen": (sitio / "origen.txt").read_text("utf-8"),
                              "borrado": int(sitio.name.split("-")[0])})
            except (OSError, StopIteration, ValueError):
                pass
        return sorted(lista, key=lambda e: -e["borrado"])

    def recuperar(self, identificador):
        if not isinstance(identificador, str) or not ID_PAPELERA.fullmatch(identificador):
            raise ValueError("Ese elemento no está en la papelera.")
        with self.cerrojo:
            sitio = self.papelera / identificador
            if not sitio.is_dir():
                raise FileNotFoundError
            dato = self._borrado(sitio)
            try:
                carpeta = self._carpeta((sitio / "origen.txt").read_text("utf-8"))
            except (OSError, ValueError):  # su carpeta ya no existe
                carpeta = self.raiz
            dato.rename(nombre_libre(carpeta, dato.name))
            shutil.rmtree(sitio)

    def vaciar_papelera(self):
        with self.cerrojo:
            for sitio in self.papelera.iterdir():
                shutil.rmtree(sitio)
