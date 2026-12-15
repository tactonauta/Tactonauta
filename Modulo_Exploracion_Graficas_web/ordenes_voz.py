#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ÓRDENES DE VOZ  ·  Explorador de gráficas impresas con textura
==============================================================

Escucha el micrófono y reconoce unas pocas órdenes en español, SIN INTERNET: el audio no
sale del equipo. Usa Vosk (Kaldi) con su modelo pequeño de español (unos 40 MB), que se
descarga solo la primera vez a la carpeta "modelos", como el modelo de la mano.

    "¿Qué es esto?" / "¿Qué hay aquí?"   lee lo que está bajo el dedo índice, ahora
    "Repite"                              repite la descripción de la gráfica
    "Otra lámina"                         cambiar de lámina (buscar otro código QR)
    "Silencio"                            calla lo que se está diciendo
    "Ayuda"                               dice qué se puede pedir
    "Empieza"                             en el inicio, como pulsar una tecla

Cómo se evitan las órdenes falsas (medido con voces sintéticas de macOS: 30 órdenes y 16
frases de la propia narración, ver probar_ordenes_voz.py):
    · Gramática cerrada: el reconocedor solo puede elegir entre las órdenes, una lista de
      palabras frecuentes de la narración ("señuelos") y [unk]. Sin los señuelos, frases como
      "el eje horizontal muestra los meses" se tomaban por "otra lámina".
    · Una orden se reconoce por sus palabras clave seguidas ("es esto", "hay aquí", "otra
      lámina"...), cada una con confianza >= "ordenes_voz_confianza".
    · Eco: si los altavoces dicen una frase que contiene la orden (por ejemplo la ayuda,
      que nombra todas), esa orden se ignora mientras dura la frase y un margen.
Con auriculares no hay eco. Si falta vosk o sounddevice, el programa funciona igual, sin
órdenes de voz (se avisa en la consola).
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from collections import deque

from vision import CARPETA_MODELOS

URL_MODELO_VOZ = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
NOMBRE_MODELO_VOZ = "vosk-model-small-es-0.42"
MAX_BYTES_ZIP = 120_000_000

# orden → frases que se dicen (entran en la gramática) y palabras clave que la identifican
ORDENES = {
    "que_es":   {"frases": ("qué es esto", "qué hay aquí"), "claves": (("es", "esto"), ("hay", "aqui"))},
    "repetir":  {"frases": ("repite",), "claves": (("repite",),)},
    "otra":     {"frases": ("otra lámina",), "claves": (("otra", "lamina"),)},
    "silencio": {"frases": ("silencio",), "claves": (("silencio",),)},
    "ayuda":    {"frases": ("ayuda",), "claves": (("ayuda",),)},
    "empezar":  {"frases": ("empieza",), "claves": (("empieza",),)},
}
# Palabras frecuentes de la narración: absorben lo que no es una orden.
SENUELOS = ("el la los las de del en y a con un una por para que se es eje punto serie línea barra "
            "tramo grados mes meses año valor vertical horizontal lámina tecla gráfica cámara mano "
            "dedo placa leyenda cruce subiendo bajando sobre hay no repetir empezar cambiar descripción "
            "toca pulsa cualquier código buscando esta este "
            "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince "
            "veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa cien mil coma por ciento "
            "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre").split()

AYUDA_ORDENES = ("Puedes decir: qué es esto, con el dedo sobre la lámina; repite, para oír otra vez la "
                 "descripción; otra lámina, para cambiarla; y silencio, para que me calle.")

DEFECTO = {
    "ordenes_voz": True,               # escuchar órdenes de voz (sin internet)
    "ordenes_voz_confianza": 0.85,     # confianza mínima de cada palabra clave (0 a 1)
    "modelo_voz": "",                  # carpeta de otro modelo de Vosk; vacío = el pequeño de español
    "microfono": "",                   # parte del nombre del micrófono; vacío = el predeterminado
}


def normalizar(s):
    s = unicodedata.normalize("NFKD", str(s).lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def gramatica():
    frases = [f for o in ORDENES.values() for f in o["frases"]]
    return list(dict.fromkeys(frases + SENUELOS)) + ["[unk]"]      # sin repetidas, en orden


def interpretar(resultado, umbral=DEFECTO["ordenes_voz_confianza"], ignorar=()):
    """Un resultado de Vosk (dict con 'result': [{'word', 'conf'}...]) → nombre de la orden o None.
    'ignorar': órdenes que no se aceptan ahora (eco)."""
    palabras = [(normalizar(w.get("word", "")), float(w.get("conf", 0.0)))
                for w in resultado.get("result", []) or []]
    for orden, d in ORDENES.items():
        if orden in ignorar:
            continue
        for clave in d["claves"]:
            n = len(clave)
            for i in range(len(palabras) - n + 1):
                trozo = palabras[i:i + n]
                if tuple(p for p, _c in trozo) == clave and min(c for _p, c in trozo) >= umbral:
                    return orden
    return None


# ============================================================
# MODELO
# ============================================================
_CANDADO = threading.Lock()


def ruta_modelo_voz(cfg):
    ruta = str(cfg.get("modelo_voz") or "").strip().strip("\"'")
    return os.path.expanduser(ruta) if ruta else os.path.join(CARPETA_MODELOS, NOMBRE_MODELO_VOZ)


def modelo_valido(ruta):
    return os.path.isfile(os.path.join(ruta, "am", "final.mdl")) and os.path.isdir(os.path.join(ruta, "conf"))


def asegurar_modelo_voz(cfg, avisar=None):
    """Ruta del modelo de Vosk; lo descarga y descomprime la primera vez. Lanza OSError si no se puede."""
    ruta = ruta_modelo_voz(cfg)
    with _CANDADO:
        if modelo_valido(ruta):
            return ruta
        if cfg.get("modelo_voz"):
            raise OSError(f"No encuentro el modelo de voz indicado en la configuración: {ruta}")
        if avisar:
            avisar("Descargando el reconocimiento de órdenes de voz. Solo se hace la primera vez.")
        os.makedirs(CARPETA_MODELOS, exist_ok=True)
        parcial = os.path.join(CARPETA_MODELOS, NOMBRE_MODELO_VOZ + ".zip.parcial")
        try:
            req = urllib.request.Request(URL_MODELO_VOZ, headers={"User-Agent": "Mozilla/5.0 (ExploradorGraficas)"})
            with urllib.request.urlopen(req, timeout=60) as r, open(parcial, "wb") as f:
                recibidos = 0
                while True:
                    trozo = r.read(256 * 1024)
                    if not trozo:
                        break
                    recibidos += len(trozo)
                    if recibidos > MAX_BYTES_ZIP:
                        raise OSError("el archivo del modelo de voz es demasiado grande")
                    f.write(trozo)
            with zipfile.ZipFile(parcial) as z:
                base = os.path.realpath(CARPETA_MODELOS)
                for nombre in z.namelist():                  # nada fuera de la carpeta modelos
                    destino = os.path.realpath(os.path.join(base, nombre))
                    if not destino.startswith(base + os.sep):
                        raise OSError(f"ruta no permitida en el zip: {nombre}")
                z.extractall(base)
        except (urllib.error.URLError, zipfile.BadZipFile) as e:
            raise OSError(f"no se pudo descargar el modelo de voz ({e})") from e
        finally:
            if os.path.exists(parcial):
                try:
                    os.remove(parcial)
                except OSError:
                    pass
        if not modelo_valido(ruta):
            raise OSError("el modelo de voz descargado está incompleto")
        print("Modelo de voz guardado en:", ruta)
        return ruta


# ============================================================
# ESCUCHA
# ============================================================
class OrdenesVoz:
    """Hilo que escucha el micrófono y llama a al_oir(orden) con cada orden reconocida.

    estado: "apagado" | "preparando" | "escuchando" | "sin_paquetes" | "sin_microfono" | "error"
    oido(texto) se llama con cada frase que dice el programa (para no tomar su eco por una orden)."""

    PALABRAS_POR_SEGUNDO = 2.2     # estimación prudente de lo que tarda en decirse una frase
    MARGEN_ECO_S = 2.0

    def __init__(self, cfg, al_oir, al_cambiar=None, avisar=None):
        self.cfg = cfg
        self.al_oir = al_oir
        self.al_cambiar = al_cambiar
        self.avisar = avisar
        self.estado = "apagado"
        self.detalle = ""
        self._parar = threading.Event()
        self._hilo = None
        self._modelo = None                      # se carga una vez y se reutiliza al reactivar
        self._recientes = deque(maxlen=20)       # (t_fin, texto normalizado)
        self._candado = threading.Lock()

    # ---- eco ----
    def oido(self, texto):
        n = normalizar(texto)
        dura = len(n.split()) / self.PALABRAS_POR_SEGUNDO + self.MARGEN_ECO_S
        with self._candado:
            self._recientes.append((time.monotonic() + dura, n))

    def en_eco(self, ahora=None):
        """Órdenes que ahora mismo podrían ser eco de lo que dicen los altavoces."""
        ahora = time.monotonic() if ahora is None else ahora
        with self._candado:
            textos = [t for fin, t in self._recientes if fin >= ahora]
        res = set()
        for orden, d in ORDENES.items():
            for clave in d["claves"]:
                if any(" ".join(clave) in t for t in textos):
                    res.add(orden)
        return res

    # ---- hilo ----
    def iniciar(self):
        if self._hilo is not None and self._hilo.is_alive():
            if not self._parar.is_set():
                return                           # ya está escuchando
            self._hilo.join(timeout=3.0)         # se estaba apagando: se espera y se vuelve a abrir
        self._parar.clear()
        self._hilo = threading.Thread(target=self._correr, name="ordenes_voz", daemon=True)
        self._hilo.start()

    def parar(self):
        self._parar.set()
        self._fijar("apagado")

    def _fijar(self, estado, detalle=""):
        if (estado, detalle) != (self.estado, self.detalle):
            self.estado, self.detalle = estado, detalle
            if self.al_cambiar is not None:
                self.al_cambiar()

    def _correr(self):
        self._fijar("preparando")
        try:
            import vosk
            import sounddevice as sd
        except Exception as e:                       # ImportError, o PortAudio que falta en Linux
            print("Órdenes de voz desactivadas: falta vosk o sounddevice (pip install vosk sounddevice).", repr(e))
            self._fijar("sin_paquetes")
            return
        try:
            if self._modelo is None:
                ruta = asegurar_modelo_voz(self.cfg, self.avisar)
                vosk.SetLogLevel(-1)
                self._modelo = vosk.Model(ruta)
        except Exception as e:
            print("Órdenes de voz desactivadas:", e)
            self._fijar("error", str(e))
            return
        while not self._parar.is_set():
            try:
                self._escuchar(sd, vosk, self._modelo)
            except Exception as e:
                if self._parar.is_set():
                    break
                print("Órdenes de voz: no puedo usar el micrófono:", repr(e))
                self._fijar("sin_microfono", str(e))
                if self._parar.wait(5.0):            # se reintenta: puede que lo conecten
                    break

    def _dispositivo(self, sd):
        nombre = normalizar(self.cfg.get("microfono") or "").strip()
        if not nombre:
            return None
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0 and nombre in normalizar(d.get("name", "")):
                return i
        print("Órdenes de voz: no encuentro el micrófono", repr(nombre), "; uso el predeterminado.")
        return None

    def _escuchar(self, sd, vosk, modelo):
        disp = self._dispositivo(sd)
        info = sd.query_devices(disp, "input")
        tasa = int(info["default_samplerate"])
        rec = vosk.KaldiRecognizer(modelo, tasa, json.dumps(gramatica(), ensure_ascii=False))
        rec.SetWords(True)
        cola = queue.Queue(maxsize=100)

        def llega(datos, _frames, _t, _estado):
            try:
                cola.put_nowait(bytes(datos))
            except queue.Full:
                pass

        with sd.RawInputStream(samplerate=tasa, blocksize=tasa // 5, device=disp, dtype="int16",
                               channels=1, callback=llega):
            print(f"Órdenes de voz: escuchando ({info.get('name', 'micrófono')}, {tasa} Hz).")
            self._fijar("escuchando")
            while not self._parar.is_set():
                try:
                    datos = cola.get(timeout=0.5)
                except queue.Empty:
                    continue
                if rec.AcceptWaveform(datos):
                    self.procesar(json.loads(rec.Result()))

    def procesar(self, resultado):
        """Un resultado de Vosk → al_oir(orden) si es una orden (y no parece eco). Devuelve la orden."""
        eco = self.en_eco()
        orden = interpretar(resultado, float(self.cfg.get("ordenes_voz_confianza",
                                                          DEFECTO["ordenes_voz_confianza"])), eco)
        texto = resultado.get("text", "")
        if texto and texto != "[unk]" and self.cfg.get("depurar_voz", True):
            print(f"[oído] {texto!r} → {orden or 'nada'}" + (f" (eco: {', '.join(sorted(eco))})" if eco else ""))
        if orden is not None:
            self.al_oir(orden)
        return orden
