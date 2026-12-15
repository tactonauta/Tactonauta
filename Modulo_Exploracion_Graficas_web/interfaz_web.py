#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
INTERFAZ WEB ACCESIBLE DEL EXPLORADOR  ·  VoiceOver, JAWS, NVDA y Narrador
=========================================================================

La ventana de tkinter no deja que los lectores de pantalla vean sus botones. Esta interfaz
es una página web que se abre en el navegador de la computadora (Chrome, Edge, Safari o
Firefox), servida por el propio programa solo en esta computadora (127.0.0.1):

    · Los botones, el cuadro del enlace y los ajustes son controles HTML de verdad: el lector
      de pantalla los lee, los lista y los recorre con sus teclas de siempre.
    · Lo que dice el programa (avisos, guía del QR, narración de la gráfica) va a
      dos "regiones vivas" de la página (aria-live): lo dice el lector de pantalla, con su
      voz y su velocidad. Con JAWS en Windows, como antes, se le habla por su API.
    · Sin lector de pantalla, habla la voz propia del programa (pyttsx3), y al moverse entre
      los botones se dice cuál es, como en la ventana antigua.

La cámara, la mano, el QR y la selección son los de siempre (vision.py, interaccion.py).
Para escuchar la gráfica basta con dejar el dedo índice quieto sobre un elemento (o, si se
elige en Ajustes, juntar índice y medio, la pinza de antes), y se puede preguntar en voz alta
"¿qué es esto?" (ordenes_voz.py, reconocimiento sin internet).

    python explorador_graficas_gui_qr.py           (abre esta interfaz)
    python explorador_graficas_gui_qr.py --ventana (la ventana antigua de tkinter)

Piezas
------
    VozWeb        Voz (del explorador) que además puede hablar a través de la página.
    Controlador   El estado de la interfaz y lo que hace cada botón (antes, la clase App).
                  Todo se atiende en un único hilo, en orden, como hacía tkinter.
    Difusor       Envía a las páginas abiertas el estado, las frases y el foco (Server-Sent Events).
    Servidor      HTTP en 127.0.0.1: la página (carpeta web/), /eventos, /video (MJPEG),
                  /accion (lo que pulsa la persona), /qr-celular.png.

Seguridad: el servidor solo escucha en 127.0.0.1, rechaza otros nombres de equipo en la
cabecera Host (así otra página web no puede usarlo con un DNS falso) y cada pedido lleva una
clave al azar que se inserta en la página al abrirla.
"""

from __future__ import annotations

import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import explorador_graficas_gui_qr as eg
import ordenes_voz as ov
from explorador_graficas_gui_qr import (
    ARCHIVO_CONFIG, CARPETA, CARPETA_DATOS, ESQUINAS_HABLADAS, ORIENTACIONES,
    ErrorDatos, Interaccion, LectorJAWS, MotorVision, Voz,
    cargar_config, cargar_desde_enlace, crear_ejemplo, fmt_num, guardar_config,
    ordenar_esquinas, preparar_modelo_en_segundo_plano, ruta_modelo_mano, texto_bordes,
)

CARPETA_WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PUERTO_WEB = 47914                       # el primero libre de 47914 a 47919
PUERTOS_WEB = range(PUERTO_WEB, PUERTO_WEB + 6)
FIRMA = b"explorador-graficas"           # respuesta de /hola: "aqui ya hay un explorador"
VISTA_WEB = (1280, 960)                  # tamaño máximo del video que se envía (no se agranda)
SIN_PAGINA_APAGAR_CAMARA_S = 20          # sin ninguna página abierta: se apaga la cámara...
SIN_PAGINA_CERRAR_S = 15 * 60            # ...y al rato se cierra el programa

ES_WINDOWS = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
TECLA_PEGAR = "Comando V" if ES_MAC else "Control V"

# Uso con una sola tecla (cualquiera): pensado para que nadie tenga que buscar Enter, las
# flechas ni ninguna tecla concreta. Tocar = lo siguiente que tiene sentido; mantener pulsada
# ("tecla_larga_s", 1,5 s) = cambiar de lámina. Lo demás queda en "Más opciones".
INSTRUCCIONES_WEB = (
    "Explorador de gráficas. Pon la lámina frente a la cámara, con su código QR en la esquina de arriba "
    "a la izquierda, y pulsa cualquier tecla para empezar. No hace falta buscar ninguna tecla en especial.")

# Cómo se pide la lectura (interaccion.py, "modo_gesto"): dedo quieto (por defecto) o pinza.
GESTO = {
    "permanencia": "Recorre la lámina con el dedo índice y déjalo quieto un momento sobre lo que quieras "
                   "escuchar.",
    "pinza": "Junta las puntas del índice y del dedo medio sobre la lámina para escuchar lo que tocas; "
             "sepáralas para silenciar.",
}
TECLAS_CAMARA = ("Toca cualquier tecla para repetir la descripción; mantenla pulsada para cambiar de lámina.")
PREGUNTA_VOZ = "También puedes preguntar en voz alta: qué es esto."

GUIA_QR = ("Estoy buscando el código QR de la lámina. Ponla frente a la cámara, con el código en la esquina de "
           "arriba a la izquierda, y no lo tapes con la mano. Te aviso cuando lo lea.")



# ============================================================
# ¿HAY UN LECTOR DE PANTALLA ABIERTO?
# ============================================================
def lector_de_pantalla_activo():
    """Nombre del lector de pantalla en marcha, o "" si no hay ninguno."""
    try:
        if ES_WINDOWS:
            if LectorJAWS.activo():
                return "JAWS"
            import ctypes
            activo = ctypes.c_int(0)
            SPI_GETSCREENREADER = 0x0046        # lo activan NVDA, Narrador y los demás lectores
            if ctypes.windll.user32.SystemParametersInfoW(SPI_GETSCREENREADER, 0, ctypes.byref(activo), 0) \
                    and activo.value:
                return "tu lector de pantalla"
            return ""
        nombre, proceso = ("VoiceOver", "VoiceOver") if ES_MAC else ("Orca", "orca")
        r = subprocess.run(["pgrep", "-x", proceso], capture_output=True, timeout=3)
        return nombre if r.returncode == 0 else ""
    except Exception:
        return ""


# ============================================================
# VOZ: lector de pantalla (por la página o por JAWS) o voz propia
# ============================================================
class VozWeb(Voz):
    """La Voz del explorador con una salida más: la página. Preferencia ("lector_pantalla"):

        auto    JAWS abierto → por su API (como siempre) · otro lector (VoiceOver, NVDA,
                Narrador, Orca) → por la página · ninguno → voz propia.
        pagina  siempre por la página (también con JAWS; sirve para compararlo).
        jaws    siempre por la API de JAWS (Windows).
        propia  siempre la voz propia del programa.

    'hablando' se estima igual que con JAWS: por la longitud de la frase y las palabras por
    minuto del lector ("lector_palabras_minuto"), para que la guía no pise sus frases."""

    PREFERENCIAS = ("auto", "pagina", "jaws", "propia")

    def __init__(self, enviar, cfg, al_cambiar=None):
        self.escucha = None                    # OrdenesVoz: se le cuenta lo que se dice (eco)
        self._enviar = enviar                  # función(dict) → a las páginas abiertas
        self._al_cambiar = al_cambiar          # avisa a la interfaz si cambia la salida
        self.lector_visto = lector_de_pantalla_activo()
        self.preferencia = "auto"
        self._fijar_preferencia(cfg.get("lector_pantalla", "auto"))
        ppm = cfg.get("lector_palabras_minuto") or cfg.get("jaws_palabras_minuto", 260)
        super().__init__(cfg["velocidad_voz"], cfg.get("depurar_voz", True), cfg.get("voz", ""),
                         self._lector_base(), ppm)
        self._ultima_salida = self.salida()
        threading.Thread(target=self._vigilar_lector, daemon=True).start()

    # ---- preferencia ----
    def _fijar_preferencia(self, valor):
        valor = str(valor or "auto").strip().lower()
        self.preferencia = valor if valor in self.PREFERENCIAS else "auto"

    def _lector_base(self):
        """Lo que la Voz original entiende: solo sabe de JAWS."""
        return {"auto": "auto", "jaws": "jaws"}.get(self.preferencia, "propia")

    def cambiar_preferencia(self, valor):
        self.detener()
        self._fijar_preferencia(valor)
        self.lector = self._lector_base()
        self._t_mirar_lector = -1e9            # que la Voz original vuelva a mirar si hay JAWS
        self._avisar_si_cambia()

    # ---- a dónde va cada frase ----
    def salida(self):
        """"pagina", "jaws" o "propia"."""
        p = self.preferencia
        if p == "propia":
            return "propia"
        if p == "pagina":
            return "pagina"
        if Voz.usa_lector(self):               # JAWS abierto y su API responde (solo Windows)
            return "jaws"
        if p == "auto" and self.lector_visto:
            return "pagina"
        return "propia"

    def usa_lector(self):
        return self.salida() != "propia"

    def decir(self, texto, interrumpir=False, esencial=False):
        if texto and self.escucha is not None and (esencial or self.interfaz_activa):
            self.escucha.oido(texto)           # lo que suena por los altavoces no es una orden
        super().decir(texto, interrumpir, esencial)

    def _al_lector(self, texto, interrumpir):
        if self.salida() == "pagina":
            self._enviar({"t": "decir", "texto": texto, "interrumpir": bool(interrumpir)})
        else:
            super()._al_lector(texto, interrumpir)

    def detener(self):
        super().detener()
        with self._cerrojo:
            self._fin_lector = 0.0
        if self.salida() == "pagina":
            self._enviar({"t": "callar"})

    # ---- vigilar si se abre o se cierra un lector ----
    def _vigilar_lector(self):
        while True:
            time.sleep(3.0)
            visto = lector_de_pantalla_activo()
            if visto != self.lector_visto:
                print(f"Voz: {'se abrió ' + visto if visto else 'se cerró el lector de pantalla'}.")
                self.lector_visto = visto
            self._avisar_si_cambia()

    def _avisar_si_cambia(self):
        s = self.salida()
        if s != self._ultima_salida:
            self._ultima_salida = s
            print("Voz: ahora hablo", {"pagina": "a través de la página (lector de pantalla)",
                                       "jaws": "a través de JAWS", "propia": "con la voz propia"}[s])
            if self._al_cambiar is not None:
                self._al_cambiar()


# ============================================================
# PÁGINAS ABIERTAS (Server-Sent Events)
# ============================================================
class Difusor:
    """Cada página abierta tiene su cola; difundir() pone el mensaje en todas."""

    def __init__(self):
        self._colas = set()
        self._cerrojo = threading.Lock()
        self.t_sin_paginas = time.monotonic()
        self.al_conectar = None

    def nueva(self):
        q = queue.Queue(maxsize=1000)
        with self._cerrojo:
            self._colas.add(q)
        if self.al_conectar is not None:
            self.al_conectar()
        return q

    def quitar(self, q):
        with self._cerrojo:
            self._colas.discard(q)
            if not self._colas:
                self.t_sin_paginas = time.monotonic()

    def cuantas(self):
        with self._cerrojo:
            return len(self._colas)

    def difundir(self, msg):
        texto = json.dumps(msg, ensure_ascii=False)
        with self._cerrojo:
            colas = list(self._colas)
        for q in colas:
            try:
                q.put_nowait(texto)
            except queue.Full:
                pass


def imagen_qr_png(texto, lado_px=280):
    """QR de la dirección para el celular, en PNG (para mostrarlo en la página)."""
    import cv2
    cod = cv2.QRCodeEncoder.create().encode(texto)
    cod = cv2.copyMakeBorder(cod, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
    k = max(1, lado_px // cod.shape[0])
    img = cv2.resize(cod, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes() if ok else b""


def leer_portapapeles():
    """Texto del portapapeles de la computadora ("" si está vacío o no se puede leer)."""
    try:
        if ES_WINDOWS:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                               capture_output=True, timeout=8, creationflags=0x08000000)  # sin ventana
            return r.stdout.decode("utf-8", "replace").strip()
        if ES_MAC:
            r = subprocess.run(["pbpaste"], capture_output=True, timeout=5)
            return r.stdout.decode("utf-8", "replace").strip()
        for cmd in (["wl-paste", "-n"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-ob"]):
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=5)
                if r.returncode == 0:
                    return r.stdout.decode("utf-8", "replace").strip()
            except FileNotFoundError:
                continue
    except Exception as e:
        print("Aviso: no pude leer el portapapeles:", e)
    return ""


# ============================================================
# CONTROLADOR (lo que antes hacía la ventana App)
# ============================================================
class Controlador:
    """Estado de la interfaz y respuesta a cada botón.

    Todo lo que cambia el estado pasa por self.cola y lo atiende un único hilo (_bucle), en
    orden: los botones de la página, los eventos de la cámara (MotorVision), las descargas y
    los temporizadores. Después de cada uno se envía el estado a la página y, a continuación,
    las frases y los cambios de foco que se produjeron: así la página ya muestra el botón
    cuando llega la orden de ponerle el foco."""

    ESQUINAS_CLIC = ("arriba a la izquierda", "arriba a la derecha", "abajo a la derecha", "abajo a la izquierda")

    def __init__(self, difusor=None, cfg=None, preparar=True):
        self.difusor = difusor or Difusor()
        self.cfg = cfg if cfg is not None else cargar_config()
        self.cola = queue.Queue()
        self._hilo_id = None
        self._pendientes = []                  # mensajes a la página generados en el hilo del bucle
        self._ultimo_estado = None
        self.voz = VozWeb(self._a_la_pagina, self.cfg,
                          al_cambiar=lambda: self.cola.put(("llamar", self._nada)))
        self.voz.interfaz_activa = bool(self.cfg.get("voz_interfaz", True))
        for clave, valor in ov.DEFECTO.items():
            self.cfg.setdefault(clave, valor)
        self.ordenes = ov.OrdenesVoz(
            self.cfg, al_oir=lambda orden: self.cola.put(("llamar", self._orden_voz, orden)),
            al_cambiar=lambda: self.cola.put(("llamar", self._nada)),
            avisar=lambda texto: self.cola.put(("llamar", self._mensaje, texto)))
        self.voz.escucha = self.ordenes
        self.motor = None
        self.datos = None
        self.pantalla = "inicio"               # inicio | camara
        self.fase = "inicio"                   # inicio | qr | qr_cargando | qr_listo | explorando | celular...
        self.calibrando, self._clics = False, []
        self._motor_celular = False
        # Opción 1: enlace
        self.panel_enlace = False
        self.enlace, self._n_enlace = "", 0    # el texto solo se envía a la página si lo cambia el programa
        self._enlace_en_carga = None
        self._enlace_validado = None
        self.empezar_enlace = False
        # Opción 3: celular
        self.panel_celular = False
        self.servidor_celular = None
        self._i_dir_cel = 0
        self._vigia_cel = None
        self.celular = {}
        self.qr_celular_png = b""
        # Cámara
        self.comenzar = False
        self.elemento = ""
        self.video_listo = False
        self._dim_frame = (1, 1)
        self._frame, self._n_frame = None, 0
        self.sesion_video = 0                  # sube cada vez que se apaga la cámara
        self.frame_nuevo = threading.Condition()
        # Mensajes
        self.mensaje = {"texto": "", "tipo": "info", "n": 0}
        self._t_cerrar = 0.0                   # primer clic en "Cerrar el programa"
        self._foco_timer = None
        self._bienvenida_dicha = False
        self.cerrado = threading.Event()
        self.al_cerrar = None                  # lo pone main(): apagar el servidor web

        if preparar:
            crear_ejemplo()
            guardar_config(self.cfg)                   # deja el archivo creado desde el primer arranque
            preparar_modelo_en_segundo_plano(self.cfg)  # modelo de la mano listo antes de explorar
            print("Configuración:", ARCHIVO_CONFIG)
            print("Datos descargados:", CARPETA_DATOS)
            print("Modelo de la mano:", ruta_modelo_mano(self.cfg))
            if self.cfg.get("ordenes_voz", True):
                self.ordenes.iniciar()             # micrófono: solo en este equipo, sin internet
        self.difusor.al_conectar = lambda: self.cola.put(("llamar", self._pagina_conectada))

    # ---------- hilos ----------
    def iniciar(self):
        threading.Thread(target=self._bucle, name="interfaz", daemon=True).start()
        threading.Thread(target=self._bombear_video, name="video", daemon=True).start()
        threading.Thread(target=self._vigilar_paginas, name="paginas", daemon=True).start()

    def _bucle(self):
        self._hilo_id = threading.get_ident()
        while not self.cerrado.is_set():
            try:
                ev = self.cola.get(timeout=0.5)
            except queue.Empty:
                continue
            self.atender(ev)

    def atender(self, ev):
        """Atiende un evento y publica el resultado (lo usa _bucle; las pruebas lo llaman directo)."""
        try:
            tipo = ev[0]
            if tipo == "accion":
                self._accion(ev[1], ev[2] if len(ev) > 2 else {})
            elif tipo == "llamar":
                ev[1](*ev[2:])
            else:
                self._evento(ev)
        except Exception:
            traceback.print_exc()
        self._publicar()

    def _publicar(self):
        estado = self.estado()
        if estado != self._ultimo_estado:
            self._ultimo_estado = estado
            self.difusor.difundir({"t": "estado", "estado": estado})
        pendientes, self._pendientes = self._pendientes, []
        for m in pendientes:
            self.difusor.difundir(m)

    def _a_la_pagina(self, msg):
        if threading.get_ident() == self._hilo_id:
            self._pendientes.append(msg)       # sale después del estado (ver la clase)
        else:
            self.difusor.difundir(msg)         # narración desde el hilo de la cámara: ya

    def _despues(self, segundos, funcion, *args):
        t = threading.Timer(segundos, lambda: self.cola.put(("llamar", funcion) + args))
        t.daemon = True
        t.start()
        return t

    def _nada(self):
        pass

    def _bombear_video(self):
        """Pasa la última imagen de la cámara al video de la página (MJPEG)."""
        avisado = None
        while not self.cerrado.is_set():
            motor = self.motor
            if motor is None:
                time.sleep(0.05)
                continue
            try:
                datos, dim, _escala, formato = motor.cola_frames.get(timeout=0.3)
            except queue.Empty:
                continue
            if formato != "jpeg":
                continue
            with self.frame_nuevo:
                self._frame, self._dim_frame = datos, dim
                self._n_frame += 1
                self.frame_nuevo.notify_all()
            if motor is not avisado:                  # primera imagen de esta cámara
                avisado = motor
                self.cola.put(("llamar", self._video_empezo, motor))

    def _video_empezo(self, motor):
        if motor is self.motor:
            self.video_listo = True

    def frame_actual(self, visto, sesion, espera=1.0):
        """(n, jpeg) de una imagen posterior a la número 'visto', o (visto, None) si no llega.
        Si la cámara se apagó desde que empezó este video (otra 'sesion'), (None, None): se corta,
        y la página pide un video nuevo al volver a encenderla."""
        with self.frame_nuevo:
            if sesion != self.sesion_video or self.cerrado.is_set():
                return None, None
            if self._n_frame == visto:
                self.frame_nuevo.wait(espera)
            if sesion != self.sesion_video or self.cerrado.is_set():
                return None, None
            if self._n_frame == visto or self._frame is None:
                return visto, None
            return self._n_frame, self._frame

    def _vigilar_paginas(self):
        """Sin ninguna página abierta (se cerró la pestaña), se apaga la cámara; al rato, el programa."""
        while not self.cerrado.is_set():
            time.sleep(2.0)
            if self.difusor.cuantas():
                continue
            sin = time.monotonic() - self.difusor.t_sin_paginas
            if sin > SIN_PAGINA_CERRAR_S:
                print("Ninguna página abierta desde hace rato: cierro el programa.")
                self.cola.put(("llamar", self._cerrar))
                return
            if sin > SIN_PAGINA_APAGAR_CAMARA_S and self.motor is not None:
                self.cola.put(("llamar", self._sin_pagina))

    def _sin_pagina(self):
        if self.motor is not None and not self.difusor.cuantas():
            print("Se cerró la página: apago la cámara.")
            self.pantalla = "inicio"
            self._detener_camara()

    # ---------- estado para la página ----------
    def estado(self):
        cel = dict(self.celular) if self.panel_celular and self.servidor_celular is not None else None
        salida = self.voz.salida()
        return {
            "pantalla": self.pantalla,
            "fase": self.fase,
            "titulo_camara": ("Buscar el código QR" if self.fase in ("qr", "qr_cargando") else
                              "Gráfica cargada" if self.fase == "qr_listo" else "Exploración"),
            "mensaje": dict(self.mensaje),
            "grafica": self.datos.resumen_corto() if self.datos is not None else "",
            "panel_enlace": self.panel_enlace,
            "enlace": {"texto": self.enlace, "n": self._n_enlace},
            "enlace_validado": self._enlace_validado if self.empezar_enlace else None,
            "panel_celular": cel is not None,
            "celular": cel,
            "comenzar": self.comenzar,
            "calibrando": self.calibrando,
            "luz": bool(self.cfg.get("autoajuste_luz", True)),
            "elemento": self.elemento,
            "video": self.motor is not None,
            "video_listo": self.video_listo,
            "vista_fraccion": float(self.cfg.get("vista_fraccion", 1.0)),
            "voz": {"interfaz": self.voz.interfaz_activa, "preferencia": self.voz.preferencia,
                    "salida": salida, "lector": self.voz.lector_visto},
            "rutas": {"config": ARCHIVO_CONFIG, "datos": CARPETA_DATOS},
            "windows": ES_WINDOWS,
            "confirmar_cierre": bool(self._t_cerrar and time.time() - self._t_cerrar < 8),
            "zona": self._textos_zona(),
            "ordenes_voz": {"activo": bool(self.cfg.get("ordenes_voz", True)), "estado": self.ordenes.estado},
            "modo_gesto": self._modo_gesto(),
            "tecla_larga_ms": int(1000 * float(self.cfg.get("tecla_larga_s", 1.5) or 1.5)),
        }

    def _textos_zona(self):
        """Lo que se ve (en grande) y lo que hace una tecla en cada momento."""
        titulo = self.datos.titulo if self.datos is not None else ""
        if self.pantalla == "inicio":
            return {"titulo": "Pulsa cualquier tecla para empezar",
                    "ayuda": "Pon la lámina frente a la cámara, con su código QR en la esquina de arriba a la izquierda."}
        if self.fase == "qr":
            return {"titulo": "Buscando el código de la lámina",
                    "ayuda": "Toca una tecla para repetir la indicación."}
        if self.fase in ("qr_cargando", "qr_listo"):
            return {"titulo": "Cargando la gráfica…", "ayuda": "Un momento."}
        if self.calibrando:
            return {"titulo": "Calibrando la placa",
                    "ayuda": "Una persona vidente marca las cuatro esquinas sobre el video."}
        gesto = ("Deja el dedo quieto sobre la lámina para escuchar. " if self._modo_gesto() == "permanencia"
                 else "Junta índice y medio para escuchar. ")
        return {"titulo": f"Explorando: {titulo}" if titulo else "Explorando",
                "ayuda": gesto + "Toca una tecla: repetir la descripción. Mantenla pulsada: cambiar de lámina."
                + (" Pregunta en voz alta: «¿qué es esto?»." if self._escucha_ordenes() else "")}

    # ---------- gesto y órdenes de voz ----------
    def _modo_gesto(self):
        m = str(self.cfg.get("modo_gesto") or "").strip().lower()
        return m if m in GESTO else "permanencia"

    def _escucha_ordenes(self):
        return bool(self.cfg.get("ordenes_voz", True)) and self.ordenes.estado in ("escuchando", "preparando")

    def _texto_inicio_exploracion(self):
        return ("Ya puedes explorar. " + GESTO[self._modo_gesto()] + " " + TECLAS_CAMARA
                + (" " + PREGUNTA_VOZ if self._escucha_ordenes() else ""))

    def _ayuda_camara(self):
        return (GESTO[self._modo_gesto()] + " " + TECLAS_CAMARA
                + (" " + ov.AYUDA_ORDENES if self._escucha_ordenes() else ""))

    def _orden_voz(self, orden):
        """Una orden dicha en voz alta (ordenes_voz.py). Hace lo mismo que la tecla, salvo
        "¿qué es esto?", que lee lo que hay bajo el dedo ahora mismo."""
        if self._t_cerrar:
            self._t_cerrar = 0.0
        if orden == "silencio":
            self.voz.detener()
        elif orden == "ayuda":
            self.voz.decir(ov.AYUDA_ORDENES, interrumpir=True, esencial=True)
        elif orden == "otra":
            self._tecla_larga()
        elif self.pantalla == "inicio":
            if orden == "empezar":
                self._tecla()
            else:
                self.voz.decir(INSTRUCCIONES_WEB + " También puedes decir: empieza.", interrumpir=True,
                               esencial=True)
        elif orden == "que_es" and self.fase == "explorando" and not self.calibrando:
            it = getattr(self.motor, "interaccion", None)
            texto = it.que_hay_aqui()[0] if it is not None else "Un momento: la cámara se está preparando."
            self.voz.decir(texto, interrumpir=True, esencial=True)
        else:
            self._tecla()                  # repite, empieza, o "qué es esto" antes de explorar

    def _fijar_ordenes_voz(self, valor):
        activo = bool(valor)
        self.cfg["ordenes_voz"] = activo
        guardar_config(self.cfg)
        if activo:
            self.ordenes.iniciar()
            self.voz.decir("Órdenes de voz activadas. " + ov.AYUDA_ORDENES, interrumpir=True, esencial=True)
        else:
            self.ordenes.parar()
            self.voz.decir("Órdenes de voz desactivadas. El micrófono queda apagado.", interrumpir=True,
                           esencial=True)

    def _fijar_modo_gesto(self, valor):
        valor = str(valor or "").strip().lower()
        if valor not in GESTO:
            return
        self.cfg["modo_gesto"] = valor
        guardar_config(self.cfg)
        it = getattr(self.motor, "interaccion", None)
        if it is not None:
            it.reiniciar()                 # lee cfg en cada frame: el cambio vale ya
        self.voz.decir(("Modo dedo quieto. " if valor == "permanencia" else "Modo pinza. ") + GESTO[valor],
                       interrumpir=True, esencial=True)

    # ---------- mensajes ----------
    def _mensaje(self, texto, tipo="info", hablar=True, interrumpir=True):
        self.mensaje = {"texto": texto, "tipo": tipo, "n": self.mensaje["n"] + 1}
        if hablar:
            self.voz.decir(texto, interrumpir=interrumpir)

    def _dar_foco(self, id_elemento):
        self._a_la_pagina({"t": "foco", "id": id_elemento})

    def _pagina_conectada(self):
        """Primera página abierta: con la voz propia se dan las instrucciones (sin lector de
        pantalla no hay otra forma de saber que se abrió). Con lector, él lee la página."""
        if self._bienvenida_dicha:
            return
        self._bienvenida_dicha = True
        if self.voz.salida() == "propia":
            self.voz.decir(INSTRUCCIONES_WEB, interrumpir=True, esencial=True)
            self._despues(0.4, self._comprobar_voz, 0)

    def _comprobar_voz(self, intentos):
        """Si la voz propia no encuentra una voz en español, lo dice (como la ventana antigua)."""
        if not self.voz.voz_lista.is_set():
            if intentos < 40:
                self._despues(0.25, self._comprobar_voz, intentos + 1)
            return
        if self.voz.usa_lector():
            return
        if not self.voz.disponible:
            self._mensaje("No se pudo iniciar la voz del sistema. Revisa que pyttsx3 esté instalado, "
                          "o abre un lector de pantalla.", "error", hablar=False)
        elif self.voz.voz_en_espanol is False:
            texto = (f"No encontré una voz en español en este equipo; uso la voz {self.voz.nombre_voz}. "
                     "Para instalarla: Configuración, Hora e idioma, Voz, Agregar voces, y elige Español. "
                     "Después vuelve a abrir el programa.")
            self._mensaje(texto, "error", hablar=False)
            self.voz.decir(texto + " No Spanish voice is installed: open Settings, Time and language, "
                           "Speech, Add voices, and add Spanish.", esencial=True)

    # ---------- acciones de la página ----------
    def _accion(self, nombre, p):
        if self._t_cerrar and nombre not in ("cerrar_programa", "foco"):
            self._t_cerrar = 0.0
        acciones = {
            "tecla": self._tecla,
            "tecla_larga": self._tecla_larga,
            "opcion_enlace": self._opcion_enlace,
            "verificar": lambda: self._verificar_enlace(p.get("texto", "")),
            "empezar_enlace": lambda: self._empezar_desde_enlace(p.get("texto")),
            "pegar": self._pegar_portapapeles,
            "opcion_qr": self._opcion_qr,
            "opcion_celular": self._opcion_celular,
            "otra_direccion": self._otra_direccion_celular,
            "permitir_firewall": self._permitir_firewall,
            "empezar_celular": lambda: self._empezar_desde_enlace(None),
            "comenzar": self._comenzar_exploracion,
            "repetir": self._repetir_descripcion,
            "autodetectar": self._autodetectar,
            "calibrar": self._alternar_calibracion,
            "orientacion": self._siguiente_orientacion,
            "luz": self._alternar_luz,
            "video_mas": lambda: self._cambiar_tamano_video(+0.1),
            "video_menos": lambda: self._cambiar_tamano_video(-0.1),
            "volver": self._volver_inicio,
            "clic": lambda: self._clic_video(p.get("fx"), p.get("fy")),
            "escape": self._escape,
            "instrucciones": self._leer_instrucciones,
            "voz_interfaz": lambda: self._fijar_voz_interfaz(p.get("valor")),
            "preferencia_voz": lambda: self._cambiar_preferencia_voz(p.get("valor")),
            "ordenes_voz": lambda: self._fijar_ordenes_voz(p.get("valor")),
            "modo_gesto": lambda: self._fijar_modo_gesto(p.get("valor")),
            "abrir_config": self._abrir_carpeta_config,
            "cerrar_programa": self._pedir_cierre,
            "foco": lambda: self._anunciar_foco(p.get("aviso", ""), p.get("disponible", True)),
            "no_disponible": lambda: self._no_disponible(p.get("nombre", "")),
        }
        f = acciones.get(nombre)
        if f is None:
            print("Aviso: acción desconocida desde la página:", nombre)
            return
        f()

    def _tecla(self):
        """Cualquier tecla, tocada: lo siguiente que tiene sentido en cada momento."""
        if self.pantalla == "inicio":
            self._abrir_camara("qr")                  # empezar = buscar el código de la lámina
        elif self.fase == "qr":
            self.voz.decir(GUIA_QR, interrumpir=True, esencial=True)
        elif self.fase in ("qr_cargando", "qr_listo"):
            self.voz.decir("Ya leí el código; estoy cargando la gráfica. Un momento.", interrumpir=True, esencial=True)
        elif self.calibrando:
            self.voz.decir(self.mensaje["texto"] or "Calibrando la placa.", interrumpir=True, esencial=True)
        else:
            self._repetir_descripcion()

    def _tecla_larga(self):
        """Cualquier tecla, mantenida: cambiar de lámina (volver a buscar un código QR)."""
        if self.pantalla == "inicio":
            self._abrir_camara("qr")
        elif self.fase == "qr":
            self.voz.decir("Ya estoy buscando el código de una lámina. " + GUIA_QR, interrumpir=True, esencial=True)
        else:
            self._abrir_camara("qr", aviso="Cambiar de lámina.")

    def _anunciar_foco(self, aviso, disponible):
        """Solo con la voz propia: la persona movió el foco con Tab y no hay lector que lo diga."""
        if self.voz.salida() != "propia" or not aviso:
            return
        texto = str(aviso)[:300] + ("" if disponible else ". No disponible por ahora.")
        if self._foco_timer is not None:
            self._foco_timer.cancel()          # si pulsa Tab varias veces seguidas, solo el último
        self._foco_timer = self._despues(0.15, lambda: self.voz.decir(texto, interrumpir=True, esencial=True))

    def _no_disponible(self, nombre):
        nombre = str(nombre or "Este botón")[:120]
        ayuda = {"Empezar": " Primero verifica el enlace de la gráfica.",
                 "Empezar exploración": " Primero tiene que cargarse la gráfica."}.get(nombre, "")
        self.voz.decir(f"{nombre}: no está disponible todavía.{ayuda}", interrumpir=True, esencial=True)

    def _leer_instrucciones(self):
        texto = self._ayuda_camara() if self.pantalla == "camara" else INSTRUCCIONES_WEB
        self.voz.decir(texto, interrumpir=True, esencial=True)

    def _fijar_voz_interfaz(self, valor):
        self.voz.interfaz_activa = bool(valor)
        self.cfg["voz_interfaz"] = self.voz.interfaz_activa
        guardar_config(self.cfg)
        estado = "activados" if self.voz.interfaz_activa else "desactivados"
        self.voz.decir(f"Avisos de la interfaz {estado}.", interrumpir=True, esencial=True)

    def _cambiar_preferencia_voz(self, valor):
        self.voz.cambiar_preferencia(valor)
        self.cfg["lector_pantalla"] = self.voz.preferencia
        guardar_config(self.cfg)
        s = self.voz.salida()
        texto = {"pagina": "Ahora el programa habla a través de tu lector de pantalla.",
                 "jaws": "Ahora el programa habla a través de JAWS.",
                 "propia": "Ahora habla la voz propia del programa."}[s]
        self.voz.decir(texto, interrumpir=True, esencial=True)

    def _abrir_carpeta_config(self):
        try:
            if ES_WINDOWS:
                os.startfile(CARPETA)
            elif ES_MAC:
                subprocess.Popen(["open", CARPETA])
            else:
                subprocess.Popen(["xdg-open", CARPETA])
            self._mensaje("Abrí la carpeta que contiene el archivo config_exploracion.json.")
        except Exception:
            self._mensaje(f"No pude abrir la carpeta. El archivo está en: {ARCHIVO_CONFIG}", "error")

    def _pedir_cierre(self):
        if self._t_cerrar and time.time() - self._t_cerrar < 8:
            self._cerrar()
            return
        self._t_cerrar = time.time()
        self._mensaje("¿Quieres cerrar el programa? Pulsa otra vez el botón Cerrar el programa para "
                      "confirmarlo. Cualquier otro botón lo cancela.")
        self._despues(8.2, self._nada)         # para que el botón vuelva a su texto

    def _escape(self):
        """Escape = retroceder un nivel: calibración → inicio; en el inicio cierra el panel abierto."""
        if self.pantalla == "camara":
            if self.calibrando:
                self._alternar_calibracion()
            else:
                self._volver_inicio()
            return
        if self.panel_celular:
            self._cerrar_celular()
            self._dar_foco("btn-celular")
            self._mensaje("Escaneo con el celular cerrado. Estás en la pantalla de bienvenida.")
        elif self.panel_enlace:
            self.panel_enlace = False
            self._dar_foco("btn-enlace")
            self._mensaje("Panel del enlace cerrado. Estás en la pantalla de bienvenida.")

    # ---------- opción 1: enlace ----------
    def _opcion_enlace(self):
        if self.pantalla != "inicio":
            return
        self.panel_enlace = True
        self._dar_foco("enlace")
        self.voz.decir(f"Escribe o pega el enlace de la gráfica, o su código. Pega con {TECLA_PEGAR} y "
                       "pulsa Enter para verificarlo. Escape cierra este panel.", interrumpir=True)

    def _pegar_portapapeles(self):
        def trabajo():
            self.cola.put(("llamar", self._pegado, leer_portapapeles()))
        threading.Thread(target=trabajo, daemon=True).start()

    def _pegado(self, texto):
        if not texto:
            self._mensaje("El portapapeles está vacío. Copia primero el enlace.", "error")
            return
        self.panel_enlace = True
        self.enlace, self._n_enlace = texto, self._n_enlace + 1
        self._verificar_enlace(texto)

    def _verificar_enlace(self, texto):
        entrada = str(texto or "").strip()
        self.enlace = entrada
        if not entrada:
            self._mensaje("Todavía no hay ningún enlace. Escríbelo o pégalo en el cuadro de texto.", "error")
            self._dar_foco("enlace")
            return
        self.empezar_enlace = False
        self._enlace_en_carga = entrada
        self._mensaje("Verificando y descargando el enlace. Un momento.")
        self._lanzar_carga(entrada, "enlace")

    def _lanzar_carga(self, entrada, origen):
        def trabajo():
            try:
                self.cola.put(("datos_ok", cargar_desde_enlace(entrada), origen, entrada))
            except ErrorDatos as e:
                self.cola.put(("datos_error", str(e), origen, entrada))
            except Exception as e:
                traceback.print_exc()
                self.cola.put(("datos_error", f"Ocurrió un error inesperado: {e}", origen, entrada))
        threading.Thread(target=trabajo, daemon=True).start()

    def _empezar_desde_enlace(self, texto):
        if self.datos is None:
            self._no_disponible("Empezar")
            return
        if texto is not None and str(texto).strip() != self._enlace_validado:
            self.empezar_enlace = False
            self._mensaje("El enlace cambió desde que lo verifiqué. Pulsa Enter en el cuadro para verificarlo "
                          "otra vez.", "error")
            self._dar_foco("enlace")
            return
        self._abrir_camara("explorar")

    # ---------- opción 2: QR ----------
    def _opcion_qr(self):
        if self.pantalla == "inicio":
            self._abrir_camara("qr")

    # ---------- opción 3: celular ----------
    def _opcion_celular(self):
        """Página temporal en la red local: el celular fotografía el QR y la envía.
        La cámara del módulo no se enciende hasta empezar la exploración."""
        if self.pantalla != "inicio":
            return
        try:
            from qr_celular import ServidorCelular, direccion_hablada
        except ImportError:
            self._mensaje("Falta el archivo qr_celular.py junto al programa.", "error")
            return
        nuevo = self.servidor_celular is None or not self.servidor_celular.activo
        if nuevo:
            self.servidor_celular = ServidorCelular(self.cfg, lambda t: self.cola.put(("qr_celular", t)))
            try:
                self.servidor_celular.iniciar()
            except OSError as e:
                self.servidor_celular = None
                self._mensaje(f"No pude abrir la página para el celular: {e}", "error")
                return
            self._i_dir_cel = 0
            self.celular = {"empezar": False, "firewall": "Permitir en el firewall"}
            self._mostrar_direccion_celular()
            threading.Thread(target=self._revisar_firewall, daemon=True).start()
            if self._vigia_cel is not None:
                self._vigia_cel.cancel()
            self._vigia_cel = self._despues(60, self._vigilar_celular)
        url = self.servidor_celular.url_de(self._i_dir_cel)
        self.fase = "celular"
        multiples = len(self.servidor_celular.direcciones) > 1
        self.celular.update({"empezar": False, "multiples": multiples})
        self.panel_celular = True
        self._dar_foco("btn-celular")
        self._mensaje("Escaneo con el celular. Conecta el celular a la misma red wifi que la computadora y abre "
                      "en su navegador esta dirección: " + direccion_hablada(url) + ". "
                      "También puedes apuntar la cámara del celular a la pantalla de la computadora: muestra un "
                      "código con la dirección. En la página, toca Tomar foto del código, y fotografía la esquina "
                      "superior izquierda de la placa a unos 15 centímetros. Escape cancela."
                      + (" Si la página no carga, prueba el botón Otra dirección." if multiples else ""))

    def _mostrar_direccion_celular(self):
        srv = self.servidor_celular
        i = self._i_dir_cel % len(srv.direcciones)
        url = srv.url_de(self._i_dir_cel)
        red = {"wifi": "red wifi", "cable": "red por cable", "hotspot": "zona con cobertura de esta computadora",
               "otra": "red"}[srv.direcciones[i]["tipo"]]
        self.qr_celular_png = imagen_qr_png(url)
        otras = [srv.url_de(j).replace("http://", "") for j in range(len(srv.direcciones)) if j != i]
        self.celular.update({"url": url.replace("http://", ""), "red": red, "otras": otras,
                             "v": self.celular.get("v", 0) + 1})
        return url, red

    def _otra_direccion_celular(self):
        from qr_celular import direccion_hablada
        if self.servidor_celular is None:
            return
        self._i_dir_cel += 1
        url, red = self._mostrar_direccion_celular()
        self._mensaje(f"Dirección de la {red}: {direccion_hablada(url)}. El celular debe estar conectado a esa red.")

    def _revisar_firewall(self):
        try:
            from qr_celular import estado_firewall
            est = estado_firewall()
        except Exception:
            traceback.print_exc()
            return
        if est is not None:
            print("Firewall:", "regla para el celular presente" if est["regla"] else "SIN regla para el celular",
                  "· tipo de red:", ", ".join(est["perfiles"]) or "?")
            self.cola.put(("firewall", est))

    def _permitir_firewall(self):
        from qr_celular import permitir_firewall
        if permitir_firewall():
            self._mensaje("Windows va a pedir permiso de administrador para dejar que el celular se conecte. "
                          "Acepta el aviso. Después vuelve a abrir la página en el celular.")
            threading.Timer(8.0, lambda: threading.Thread(target=self._revisar_firewall, daemon=True).start()).start()
        else:
            self._mensaje("No pude pedir el permiso del firewall. Un administrador puede permitir los puertos "
                          "8765 a 8770 en el Firewall de Windows.", "error")

    def _vigilar_celular(self):
        self._vigia_cel = None
        srv = self.servidor_celular
        if srv is None or self.fase != "celular" or srv.visitas:
            return
        self._mensaje("El celular todavía no ha abierto la página. Revisa tres cosas. Uno: pulsa el botón "
                      "Permitir en el firewall y acepta el aviso de Windows. Dos: muchas redes de universidad "
                      "no dejan que los equipos se vean entre sí; en ese caso activa la zona con cobertura del "
                      "celular, conecta la computadora a ella y vuelve a elegir esta opción. Tres: también puedes "
                      "leer el código con la cámara del celular y escribir en la opción uno, pegar enlace, el "
                      "código que aparece al final del enlace, por ejemplo cinco cuatro D siete.", "error")

    def _cerrar_celular(self):
        if self._vigia_cel is not None:
            self._vigia_cel.cancel()
            self._vigia_cel = None
        if self.servidor_celular is not None:
            self.servidor_celular.detener()
            self.servidor_celular = None
        self.panel_celular = False
        if self.fase in ("celular", "celular_cargando"):
            self.fase = "inicio"

    def _qr_celular(self, texto):
        if self.fase != "celular":
            return
        self.fase = "celular_cargando"
        self._mensaje("El celular leyó el código. Verificando el enlace y descargando.")
        self._lanzar_carga(texto, "celular")

    # ---------- cámara ----------
    def _abrir_camara(self, modo, aviso=None):
        """'aviso': lo que se dice antes (p. ej. "Gráfica cargada: ...")."""
        self._detener_camara()
        if self.servidor_celular is not None:
            self._cerrar_celular()
        cfg = self.cfg
        self._motor_celular = bool(modo == "qr" and str(self.cfg.get("camara_qr") or "").strip())
        if self._motor_celular:
            # Celular como webcam, solo para leer el QR (ver la ventana antigua).
            cfg = dict(self.cfg)
            cfg.update({"nombre_camara": self.cfg["camara_qr"], "indice_camara": None,
                        "resolucion": self.cfg.get("camara_qr_resolucion") or [1280, 720],
                        "resolucion_qr": "normal", "qr_zoom": False, "exposicion": None,
                        "luz_controla_camara": False, "voltear": "ninguno"})
        self.motor = MotorVision(self.cola, self.voz, cfg, crear_interaccion=self._crear_interaccion)
        self.motor.formato = "jpeg"
        self.motor.set_modo(modo)
        self.motor.set_vista(*VISTA_WEB)
        if self.datos is not None:
            self.motor.set_datos(self.datos)
        self.motor.start()
        self.video_listo = False
        self.pantalla = "camara"
        self.fase = "qr" if modo == "qr" else "explorando"
        self.comenzar = False
        self.elemento = ""
        self._dar_foco("zona")
        if modo == "qr":
            self._mensaje(((aviso + " ") if aviso else "") + "Cámara encendida. " + GUIA_QR)
        else:
            self._anunciar_inicio_exploracion(aviso)

    def _crear_interaccion(self, detector, avisar):
        return Interaccion(self.voz, self.cfg, avisar)

    def _anunciar_inicio_exploracion(self, aviso=None):
        self._dar_foco("zona")
        self._mensaje(((aviso + " ") if aviso else "") + self._texto_inicio_exploracion(), "ok" if aviso else "info")
        if self.datos is not None:                  # se dice a continuación, sin cortar lo anterior
            self.voz.decir(self.datos.resumen(), esencial=True)

    def _detener_camara(self):
        if self.motor is not None:
            m, self.motor = self.motor, None
            m.parar()
            m.join(timeout=1.5)
        self.voz.detener()
        self.video_listo = False
        with self.frame_nuevo:
            self._frame = None
            self.sesion_video += 1
            self.frame_nuevo.notify_all()
        self.fase = "inicio"
        self.calibrando, self._clics = False, []
        self.comenzar = False

    def _volver_inicio(self):
        if self.pantalla == "inicio":
            return
        self.pantalla = "inicio"
        self._detener_camara()
        self.elemento = ""
        self._dar_foco("zona")
        self._mensaje("Has vuelto al inicio. La cámara está apagada. Pulsa cualquier tecla para empezar.")

    def _comenzar_exploracion(self, aviso=None):
        if self.motor is None or self.datos is None or not self.comenzar:
            self._no_disponible("Empezar exploración")
            return
        if self._motor_celular:                     # el QR se leyó con el celular como webcam
            self._abrir_camara("explorar", aviso)
            return
        self.motor.set_datos(self.datos)
        self.motor.set_modo("explorar")
        self.fase = "explorando"
        self.comenzar = False
        self._anunciar_inicio_exploracion(aviso)

    def _repetir_descripcion(self):
        if self.datos is not None:
            self.voz.decir(self.datos.resumen(), interrumpir=True, esencial=True)
        else:
            self.voz.decir("Todavía no hay una gráfica cargada.", interrumpir=True)

    def _siguiente_orientacion(self):
        if self.motor is None:
            self._mensaje("La orientación se cambia con la cámara encendida.", "error")
            return
        orden = list(ORIENTACIONES)
        pendiente = self.motor._orient_pedida
        actual = pendiente[0] if pendiente else self.motor.orientacion
        actual = actual if actual in orden else "ninguno"
        self.motor.set_orientacion(orden[(orden.index(actual) + 1) % len(orden)])

    def _alternar_luz(self):
        activo = not bool(self.cfg.get("autoajuste_luz", True))
        self.cfg["autoajuste_luz"] = activo
        guardar_config(self.cfg)
        if self.motor is not None:
            self.motor.set_autoajuste_luz(activo)
        self._mensaje("Ajuste automático de luz activado." if activo else
                      "Ajuste automático de luz desactivado. La cámara vuelve a su exposición de siempre.")

    def _cambiar_tamano_video(self, delta):
        f = round(min(1.0, max(0.3, float(self.cfg.get("vista_fraccion", 1.0)) + delta)), 2)
        if f == self.cfg.get("vista_fraccion"):
            self.voz.decir("El video ya está en su tamaño límite.", interrumpir=True)
            return
        self.cfg["vista_fraccion"] = f
        guardar_config(self.cfg)
        self._mensaje(f"Video al {int(round(f * 100))} por ciento del ancho.")

    def _autodetectar(self):
        if self.motor is None or self.fase != "explorando":
            self._mensaje("La autodetección funciona durante la exploración.", "error")
            return
        self._mensaje("Buscando la placa en la imagen.")
        self.motor.pedir_autodetectar()

    def _alternar_calibracion(self):
        if self.motor is None or self.fase != "explorando":
            self._mensaje("La calibración funciona durante la exploración.", "error")
            return
        self.calibrando = not self.calibrando
        self._clics = []
        self.motor.set_clics([])
        if self.calibrando:
            self._mensaje("Calibración de la placa. Una persona vidente debe hacer clic en el video sobre las "
                          "cuatro esquinas de la placa, en este orden: arriba a la izquierda, arriba a la derecha, "
                          "abajo a la derecha y abajo a la izquierda. En la esquina recortada, haz clic donde se "
                          "juntarían los dos bordes.")
        else:
            self._mensaje("Calibración cancelada.")

    def _clic_video(self, fx, fy):
        """Clic en el video, en fracción del ancho y del alto → píxeles de la imagen de la cámara."""
        if not self.calibrando or self.motor is None:
            return
        try:
            fx, fy = min(1.0, max(0.0, float(fx))), min(1.0, max(0.0, float(fy)))
        except (TypeError, ValueError):
            return
        w, h = self._dim_frame
        self._clics.append((fx * w, fy * h))
        self.motor.set_clics(self._clics)
        n = len(self._clics)
        if n < 4:
            self.voz.decir(f"Esquina {n} marcada. Ahora, {self.ESQUINAS_CLIC[n]}.", interrumpir=True)
            return
        esq, self.calibrando, self._clics = list(self._clics), False, []
        self.motor.set_clics([])
        area = 0.5 * abs(sum(esq[i][0] * esq[(i + 1) % 4][1] - esq[(i + 1) % 4][0] * esq[i][1] for i in range(4)))
        if area < 400:
            self._mensaje("La zona marcada es demasiado pequeña. Inténtalo de nuevo con Calibrar.", "error")
            return
        self.motor.set_esquinas(ordenar_esquinas(esq).tolist(), "clics")   # responde con un evento "placa"

    # ---------- eventos de la cámara y de las descargas ----------
    def _evento(self, ev):
        tipo = ev[0]
        if tipo == "datos_ok":
            self._datos_ok(ev[1], ev[2], ev[3] if len(ev) > 3 else None)
        elif tipo == "datos_error":
            self._datos_error(ev[1], ev[2], ev[3] if len(ev) > 3 else None)
        elif tipo == "firewall":
            est = ev[1]
            if est.get("regla"):
                self.celular["firewall"] = "Firewall: permitido"
            elif self.fase == "celular":
                publica = any(p.lower().startswith("public") for p in est.get("perfiles", []))
                self.celular["firewall"] = "Permitir en el firewall"
                self._mensaje("Aviso: el Firewall de Windows puede estar bloqueando al celular"
                              + (", porque esta red wifi está marcada como pública" if publica else "")
                              + ". Si la página no carga, pulsa el botón Permitir en el firewall.",
                              interrumpir=False)
        elif tipo == "qr_celular":
            self._qr_celular(ev[1])
        elif self.motor is None:
            return                                   # eventos tardíos de una cámara ya cerrada
        elif tipo == "qr":
            self._qr_leido(ev[1])
        elif tipo == "estado":
            self._mensaje(ev[1], hablar=ev[2], interrumpir=False)
        elif tipo == "error_camara":
            self._mensaje(ev[1], "error")
        elif tipo == "elemento":
            self.elemento = ev[1] or ""
        elif tipo == "orientacion":
            modo, origen, camara, hoja, _cambia = ev[1:6]
            esquinas = ev[6] if len(ev) > 6 else None
            self.cfg.setdefault("orientaciones", {})[camara] = modo
            self.cfg["hoja"] = [int(v) for v in hoja]
            if esquinas is not None:
                self.cfg["esquinas_placa_px"] = esquinas
            guardar_config(self.cfg)
            if origen == "qr":
                self._mensaje(f"Enderecé la imagen de la cámara usando el código QR. Corrección: "
                              f"{ORIENTACIONES[modo]}. Queda guardada para esta cámara.", "ok", interrumpir=False)
            else:
                self._mensaje(f"Orientación de la cámara: {ORIENTACIONES[modo]}. Guardada para esta cámara. "
                              "Pulsa Orientación otra vez para probar la siguiente.")
        elif tipo == "placa":
            self._evento_placa(ev[1])
        elif tipo == "borde":
            self._mensaje(texto_bordes(ev[1]), "error", interrumpir=False)
        elif tipo == "modo_qr":
            self.cfg.setdefault("modos_qr", {})[ev[1]] = ev[2]
            guardar_config(self.cfg)

    def _guardar_registro(self, info):
        if info.get("esquinas") is not None:
            self.cfg["esquinas_placa_px"] = info["esquinas"]
        self.cfg["hoja"] = [int(v) for v in info["hoja"]]
        self.cfg["registro_origen"] = info["origen"] if info["origen"] in ("clics", "qr") else "autodeteccion"
        err = info.get("error_mm")
        self.cfg["registro_error_mm"] = None if err is None else round(float(err), 2)
        self.cfg["registro_camara"], self.cfg["registro_resolucion"] = info["camara"], info["resolucion"]
        guardar_config(self.cfg)

    def _evento_placa(self, info):
        """Resultado de la autodetección, de la comprobación al empezar, del seguimiento de la
        placa, de la calibración con clics o de la corrección con el QR (igual que la ventana)."""
        origen = info["origen"]
        if not info["ok"]:
            if origen == "autodeteccion" and info.get("dudosa"):
                self._mensaje("La placa se confunde con algo claro o un reflejo que llega al borde de la imagen; "
                              "sigo con la calibración anterior. Aleja la placa de ese borde o tapa el reflejo con "
                              "algo oscuro y vuelve a autodetectar, o calibra con ayuda.", "error")
            elif origen == "autodeteccion":
                self._mensaje("No pude detectar la placa. Comprueba que se vea entera y sin la mano encima, "
                              "mejora la iluminación, o usa calibrar con ayuda.", "error")
            elif origen == "inicio" and info.get("guardada_otra_camara"):
                self._mensaje("No pude comprobar dónde está la placa, y la calibración guardada es de otra cámara "
                              "o de otra resolución. Pulsa Autodetectar placa, o Calibrar con ayuda.",
                              "error", interrumpir=False)
            elif origen == "inicio":
                self._mensaje("No pude comprobar dónde está la placa; uso la última calibración. Si lo que oyes "
                              "no coincide con lo que tocas, pulsa Autodetectar placa.", interrumpir=False)
            return
        self._guardar_registro(info)
        partes, tipo_msg = [], "ok"
        esperada, vista = info.get("esquina_esperada"), info.get("esquina_vista")
        aviso_esquina = ""
        if esperada and vista and info.get("giro"):
            aviso_esquina = (f"Atención: la esquina recortada parece estar {ESQUINAS_HABLADAS[vista]}, pero debe ir "
                             f"{ESQUINAS_HABLADAS[esperada]}. Gira la placa y pulsa Autodetectar otra vez. Si la "
                             "placa ya está bien colocada, la cámara muestra la imagen girada: pulsa Orientación "
                             "hasta que la esquina quede en su sitio.")
        d = info.get("desplazamiento_mm")
        if origen == "clics":
            partes.append("Placa calibrada con sus cuatro esquinas y guardada.")
        elif origen == "autodeteccion":
            pct = info.get("pct")
            partes.append("Placa detectada" + (f"; ocupa el {pct:.0f} por ciento de la imagen." if pct else "."))
            if aviso_esquina:
                partes.append(aviso_esquina)
            elif esperada and vista:
                partes.append(f"La esquina recortada se ve {ESQUINAS_HABLADAS[vista]}, como debe ser.")
            elif esperada:
                partes.append(f"No distingo la esquina recortada; comprueba que vaya {ESQUINAS_HABLADAS[esperada]}.")
            partes.append("Si puedes, pide a una persona vidente que lo confirme; si no es correcto, usa calibrar.")
        elif origen == "inicio":
            if d is not None and d >= 5:
                partes.append(f"La placa no está donde se calibró la última vez (se movió unos {fmt_num(round(d))} "
                              "milímetros); ajusté su posición.")
            if aviso_esquina:
                partes.append(aviso_esquina)
        elif origen == "seguimiento":
            partes.append("La placa se movió; ajusté su posición.")
        elif origen == "qr":
            partes.append("No distingo bien el borde de la placa; ajusté su posición con el código QR"
                          + (f" (se había movido unos {fmt_num(round(d))} milímetros)." if d else "."))
        if info.get("bordes"):
            partes.append(texto_bordes(info["bordes"]))
            tipo_msg = "error"
        if aviso_esquina:
            tipo_msg = "error"
        if partes:
            self._mensaje(" ".join(partes), tipo_msg, interrumpir=origen in ("autodeteccion", "clics"))

    def _qr_leido(self, texto):
        if self.fase != "qr":
            return
        self.fase = "qr_cargando"
        self.motor.set_modo("vista")
        self._mensaje("Código QR detectado. Verificando el enlace y descargando.")
        self._lanzar_carga(texto, "qr")

    def _datos_ok(self, datos, origen, entrada=None):
        if origen == "qr" and self.fase != "qr_cargando":
            return
        if origen == "celular" and self.fase != "celular_cargando":
            return
        if origen == "enlace" and (self.pantalla != "inicio" or entrada != self._enlace_en_carga):
            return                                   # llegó tarde: ya se pidió otro enlace
        self.datos = datos
        aviso = " Sin conexión: usé la última copia guardada." if datos.origen == "copia local" else ""
        resumen = f"{datos.resumen_corto()}.{aviso}"
        # Se empieza a explorar solo: nadie tiene que buscar Enter ni un botón "Empezar".
        if origen == "celular":
            if self.servidor_celular is not None:     # ya no hace falta: se apaga la página del celular
                self.servidor_celular.detener()
                self.servidor_celular = None
            self._abrir_camara("explorar", f"Gráfica cargada: {resumen}")
            return
        if origen == "enlace":
            self._enlace_validado = entrada
            self.empezar_enlace = True
            self._abrir_camara("explorar", f"Enlace válido. Gráfica cargada: {resumen}")
        else:
            self.fase = "qr_listo"
            self.comenzar = True
            self._comenzar_exploracion(f"Gráfica cargada: {resumen}")

    def _datos_error(self, msg, origen, entrada=None):
        if origen == "enlace" and entrada is not None and entrada != self._enlace_en_carga:
            return                                   # error de un enlace anterior: ya no importa
        if origen == "celular":
            if self.fase == "celular_cargando":
                self.fase = "celular"
                self._mensaje(f"{msg} Toma otra foto desde el celular.", "error")
            return
        if origen == "qr":
            if self.fase != "qr_cargando":
                return
            self.fase = "qr"
            if self.motor is not None:
                self.motor.set_modo("qr")
            self._mensaje(f"{msg} Sigo buscando un código QR válido.", "error")
        else:
            self.empezar_enlace = False
            self._mensaje(f"El enlace no es válido. {msg}", "error")
            self._dar_foco("enlace")

    # ---------- cierre ----------
    def _cerrar(self):
        if self.cerrado.is_set():
            return
        if self.servidor_celular is not None:
            self.servidor_celular.detener()
            self.servidor_celular = None
        self._detener_camara()
        self.ordenes.parar()
        self.voz.cerrar()
        self.difusor.difundir({"t": "cerrado"})
        self.cerrado.set()
        with self.frame_nuevo:
            self.frame_nuevo.notify_all()
        if self.al_cerrar is not None:
            threading.Thread(target=self.al_cerrar, daemon=True).start()


# ============================================================
# SERVIDOR HTTP (solo en esta computadora)
# ============================================================
ARCHIVOS_WEB = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/estilo.css": ("estilo.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not ES_WINDOWS       # en Windows permitiría dos programas en el mismo puerto

    def __init__(self, direccion, controlador, clave):
        self.controlador, self.clave = controlador, clave
        super().__init__(direccion, Manejador)

    def server_bind(self):
        if ES_WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Manejador(BaseHTTPRequestHandler):
    server_version = "ExploradorGraficas"

    def log_message(self, *a):
        pass

    # ---- utilidades ----
    def _host_valido(self):
        host = (self.headers.get("Host") or "").strip().lower()
        puerto = self.server.server_address[1]
        return host in (f"127.0.0.1:{puerto}", f"localhost:{puerto}")

    def _clave_valida(self, consulta=None):
        clave = self.headers.get("X-Explorador")
        if clave is None and consulta is not None:
            clave = (consulta.get("clave") or [""])[0]
        return bool(clave) and secrets.compare_digest(str(clave), self.server.clave)

    def _responder(self, codigo, cuerpo=b"", tipo="text/plain; charset=utf-8", extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(cuerpo)

    # ---- GET ----
    def do_GET(self):
        url = urlparse(self.path)
        consulta = parse_qs(url.query)
        if url.path == "/hola":
            self._responder(200, FIRMA)
            return
        if not self._host_valido():
            self._responder(403, b"Solo desde esta computadora.")
            return
        if url.path in ARCHIVOS_WEB:
            nombre, tipo = ARCHIVOS_WEB[url.path]
            try:
                with open(os.path.join(CARPETA_WEB, nombre), "rb") as f:
                    cuerpo = f.read()
            except OSError:
                self._responder(404, b"Falta la carpeta web junto al programa.")
                return
            if nombre == "index.html":
                cuerpo = cuerpo.replace(b"__CLAVE__", self.server.clave.encode())
            self._responder(200, cuerpo, tipo, {
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                                           "style-src 'self' https://fonts.googleapis.com; "
                                           "font-src https://fonts.gstatic.com; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer"})
            return
        if not self._clave_valida(consulta):
            self._responder(403, b"Clave incorrecta.")
            return
        if url.path == "/eventos":
            self._eventos()
        elif url.path == "/video":
            self._video()
        elif url.path == "/qr-celular.png":
            png = self.server.controlador.qr_celular_png
            self._responder(200 if png else 404, png, "image/png")
        else:
            self._responder(404, b"No existe.")

    def _eventos(self):
        """Server-Sent Events: estado, frases, foco. Un comentario cada 15 s mantiene viva la conexión."""
        ctl = self.server.controlador
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        q = ctl.difusor.nueva()
        try:
            inicial = json.dumps({"t": "estado", "estado": ctl.estado()}, ensure_ascii=False)
            self.wfile.write(f"retry: 1500\ndata: {inicial}\n\n".encode("utf-8"))
            self.wfile.flush()
            while not ctl.cerrado.is_set():
                try:
                    texto = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": sigo aqui\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(f"data: {texto}\n\n".encode("utf-8"))
                self.wfile.flush()
            while True:                              # lo último (p. ej. "cerrado") antes de salir
                try:
                    self.wfile.write(f"data: {q.get_nowait()}\n\n".encode("utf-8"))
                except queue.Empty:
                    break
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            ctl.difusor.quitar(q)

    def _video(self):
        """Video de la cámara como MJPEG (un <img> lo muestra sin programar nada)."""
        ctl = self.server.controlador
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=cuadro")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        visto, sesion = -1, ctl.sesion_video
        try:
            while True:
                visto, jpeg = ctl.frame_actual(visto, sesion)
                if visto is None:
                    break                            # cámara apagada o programa cerrado
                if jpeg is None:
                    continue
                self.wfile.write(b"--cuadro\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg))
                self.wfile.write(jpeg)
                self.wfile.write(b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    # ---- POST ----
    def do_POST(self):
        url = urlparse(self.path)
        if not self._host_valido() or not self._clave_valida():
            self._responder(403, b"No permitido.")
            return
        if url.path != "/accion":
            self._responder(404, b"No existe.")
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            datos = json.loads(self.rfile.read(min(n, 64_000)).decode("utf-8")) if n else {}
            nombre = str(datos.pop("accion"))
        except (ValueError, KeyError, AttributeError, TypeError):
            self._responder(400, b"Pedido mal formado.")
            return
        self.server.controlador.cola.put(("accion", nombre, datos))
        self._responder(204)


# ============================================================
# ARRANQUE
# ============================================================
def explorador_ya_abierto(puerto):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/hola", timeout=1.0) as r:
            return r.read(64).startswith(FIRMA)
    except Exception:
        return False


def abrir_navegador(url):
    try:
        if not webbrowser.open(url, new=1):
            raise RuntimeError("el sistema no abrió el navegador")
        print("Abrí el navegador en", url)
    except Exception as e:
        print("Aviso: no pude abrir el navegador:", e)
        try:
            import aviso_sistema
            aviso_sistema.mensaje("Explorador de gráficas",
                                  f"No pude abrir el navegador. Ábrelo y escribe esta dirección: {url}")
        except Exception:
            pass


def crear_servidor(controlador, clave, puertos=PUERTOS_WEB):
    """Servidor en el primer puerto libre. Si en uno ya hay un explorador, devuelve (None, puerto)."""
    for puerto in puertos:
        try:
            return Servidor(("127.0.0.1", puerto), controlador, clave), puerto
        except OSError:
            if explorador_ya_abierto(puerto):
                return None, puerto
    raise OSError(f"Los puertos {puertos[0]} a {puertos[-1]} están ocupados por otros programas.")


def main(abrir=True):
    try:
        import aviso_sistema
    except ImportError:
        aviso_sistema = None
    if aviso_sistema is not None:
        ruta = aviso_sistema.preparar_registro(CARPETA)
        if ruta:
            print("Registro de este arranque:", ruta)
    # ¿Ya hay uno abierto? Se abre otra pestaña con él en vez de un segundo programa.
    for puerto in PUERTOS_WEB:
        if explorador_ya_abierto(puerto):
            print("Ya había un explorador abierto: abro su página.")
            abrir_navegador(f"http://127.0.0.1:{puerto}/")
            return
    try:
        clave = secrets.token_urlsafe(24)
        controlador = Controlador()
        servidor, puerto = crear_servidor(controlador, clave)
        if servidor is None:
            controlador.voz.cerrar()
            abrir_navegador(f"http://127.0.0.1:{puerto}/")
            return
        controlador.al_cerrar = servidor.shutdown
        controlador.iniciar()
        url = f"http://127.0.0.1:{puerto}/"
        print("Interfaz del explorador en", url)
        if abrir:
            threading.Timer(0.3, abrir_navegador, args=(url,)).start()
        try:
            servidor.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            print("Cerrando (Control+C).")
            controlador.cola.put(("llamar", controlador._cerrar))
            controlador.cerrado.wait(5)
        finally:
            servidor.server_close()
    except Exception as e:
        traceback.print_exc()
        if aviso_sistema is not None:
            aviso_sistema.mensaje("Explorador de gráficas",
                                  f"El explorador se cerró por un error: {e}. Los detalles quedaron en el "
                                  "archivo registro_explorador.txt de su carpeta.", error=True)
        raise


if __name__ == "__main__":
    main(abrir="--sin-navegador" not in sys.argv)
