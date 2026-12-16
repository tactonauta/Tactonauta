#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PROBAR LA INTERFAZ WEB  ·  sin cámara, sin navegador y sin voz
===============================================================

    py probar_interfaz_web.py        (deben salir todas correctas)

Levanta el servidor de interfaz_web.py en un puerto de prueba, con una cámara simulada
(CamaraFalsa) y sin guardar nada en config_exploracion.json, y comprueba:

  · Seguridad: solo responde a 127.0.0.1/localhost, y sin la clave no deja hacer nada.
  · La página trae su clave; estilo y JavaScript se sirven.
  · Cualquier tecla: al abrir busca el QR; leído, explora sola; tocar repite la descripción;
    mantener pulsada cambia de lámina.
  · Enlace (más opciones): abrir el panel, verificar (archivo local de ejemplo) y la
    exploración empieza sola.
  · El estado llega a la página ANTES que la orden de foco (si no, el botón aún estaría oculto).
  · Cámara: video MJPEG, calibración con 4 clics, volver al inicio corta el video.
  · Voz: con "lector de pantalla" las frases van a la página; con la voz propia no, y entonces
    el foco que mueve la persona se dice en voz alta.
  · Cerrar el programa pide confirmación y avisa a la página.
"""

import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import explorador_graficas_gui_qr as eg  # noqa: E402
import interfaz_web as iw  # noqa: E402

# Nada de escribir la configuración real durante las pruebas.
eg.guardar_config = iw.guardar_config = lambda cfg: None

resultados = []
EJEMPLO = os.path.join(eg.CARPETA_DATOS, "ejemplo_temperatura.csv")


def comprobar(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"  {'ok   ' if ok else 'FALLA'}  {nombre}" + (f"  ({detalle})" if detalle else ""))


def esperar(cond, segundos=5.0):
    fin = time.time() + segundos
    while time.time() < fin:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# ------------------------------------------------------------------ cámara simulada
class CamaraFalsa(threading.Thread):
    """Lo que el Controlador usa de vision.MotorVision, con imágenes dibujadas."""
    creadas = []

    def __init__(self, cola, voz, cfg, crear_interaccion=None):
        super().__init__(daemon=True)
        self.cola, self.voz, self.cfg = cola, voz, cfg
        self.cola_frames = queue.Queue(maxsize=1)
        self.formato = "ppm"
        self.modo, self.datos, self.vista = None, None, None
        self.orientacion, self._orient_pedida = "ninguno", None
        self.clics, self.esquinas, self.autodetectar, self.luz = [], None, 0, None
        self._parar = threading.Event()
        CamaraFalsa.creadas.append(self)

    def set_modo(self, m): self.modo = m
    def set_vista(self, w, h): self.vista = (w, h)
    def set_datos(self, d): self.datos = d
    def set_clics(self, c): self.clics = list(c)
    def set_esquinas(self, e, origen): self.esquinas = (e, origen)
    def pedir_autodetectar(self): self.autodetectar += 1
    def set_autoajuste_luz(self, a): self.luz = a
    def set_orientacion(self, o): self.orientacion = o
    def parar(self): self._parar.set()

    def run(self):
        img = np.full((480, 640, 3), 40, np.uint8)
        cv2.rectangle(img, (140, 40), (500, 400), (235, 235, 235), -1)
        while not self._parar.is_set():
            if self.formato == "jpeg":
                ok, buf = cv2.imencode(".jpg", img)
                try:
                    self.cola_frames.put_nowait((buf.tobytes(), (640, 480), 1.0, "jpeg"))
                except queue.Full:
                    pass
            time.sleep(0.05)


iw.MotorVision = CamaraFalsa


# ------------------------------------------------------------------ cliente de prueba
class Pagina:
    """Una "página" que escucha /eventos y anota todo lo que llega."""

    def __init__(self, base, clave):
        self.base, self.clave = base, clave
        self.mensajes = []
        self.estado = None
        self._r = urllib.request.urlopen(f"{base}/eventos?clave={clave}", timeout=30)
        threading.Thread(target=self._leer, daemon=True).start()
        esperar(lambda: self.estado is not None)

    def _leer(self):
        try:
            for linea in self._r:
                linea = linea.decode("utf-8").strip()
                if linea.startswith("data:"):
                    d = json.loads(linea[5:])
                    self.mensajes.append(d)
                    if d["t"] == "estado":
                        self.estado = d["estado"]
        except Exception:
            pass

    def cerrar(self):
        try:
            self._r.close()
        except Exception:
            pass

    def accion(self, nombre, **datos):
        pedido = urllib.request.Request(f"{self.base}/accion", method="POST",
                                        data=json.dumps({"accion": nombre, **datos}).encode(),
                                        headers={"X-Explorador": self.clave, "Content-Type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=5) as r:
            return r.status

    def desde(self, n):
        return self.mensajes[n:]

    def de_tipo(self, t, desde=0):
        return [m for m in self.mensajes[desde:] if m["t"] == t]


def codigo_http(url, headers=None, metodo="GET", datos=None):
    try:
        req = urllib.request.Request(url, headers=headers or {}, method=metodo, data=datos)
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


# ------------------------------------------------------------------ pruebas
def main():
    print("Interfaz web (sin cámara ni navegador):")
    cfg = eg.cargar_config()
    cfg["lector_pantalla"] = "pagina"
    cfg["depurar_voz"] = False
    ctl = iw.Controlador(cfg=cfg, preparar=False)
    dichas_propia = []
    ctl.voz._decir_propia = lambda t, i=False: dichas_propia.append(t)   # nunca suena de verdad
    clave = "clave-de-prueba"
    servidor, puerto = iw.crear_servidor(ctl, clave, puertos=range(47950, 47960))
    ctl.al_cerrar = servidor.shutdown
    ctl.iniciar()
    hilo = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    hilo.start()
    base = f"http://127.0.0.1:{puerto}"

    # --- seguridad
    comprobar("responde a /hola", codigo_http(base + "/hola")[1].startswith(iw.FIRMA))
    cod, html = codigo_http(base + "/")
    comprobar("la página se sirve y trae su clave", cod == 200 and b"clave-de-prueba" in html)
    comprobar("estilo y JavaScript", codigo_http(base + "/estilo.css")[0] == 200 and codigo_http(base + "/app.js")[0] == 200)
    comprobar("otro nombre de equipo (Host) se rechaza", codigo_http(base + "/", {"Host": "malo.com"})[0] == 403)
    comprobar("eventos sin clave se rechazan", codigo_http(base + "/eventos")[0] == 403)
    comprobar("acción sin clave se rechaza",
              codigo_http(base + "/accion", metodo="POST", datos=b'{"accion":"opcion_qr"}')[0] == 403)
    comprobar("no sirve archivos fuera de la carpeta web", codigo_http(base + "/../interfaz_web.py")[0] in (403, 404))

    pag = Pagina(base, clave)
    comprobar("al conectarse, la página recibe el estado", pag.estado and pag.estado["pantalla"] == "inicio")
    comprobar("una segunda copia del programa lo reconocería", iw.explorador_ya_abierto(puerto))

    # --- opción 1: enlace
    n = len(pag.mensajes)
    pag.accion("opcion_enlace")
    comprobar("abrir el panel del enlace", esperar(lambda: pag.estado["panel_enlace"]))
    esperar(lambda: pag.de_tipo("foco", n))
    tipos = [m["t"] for m in pag.desde(n)]
    comprobar("el estado llega antes que el foco", "estado" in tipos and "foco" in tipos
              and tipos.index("estado") < tipos.index("foco"), str(tipos))
    comprobar("el foco va al cuadro del enlace", [m["id"] for m in pag.de_tipo("foco", n)] == ["enlace"])

    # --- enlace verificado: la cámara se abre sola (sin Enter ni botón "Empezar")
    n = len(pag.mensajes)
    pag.accion("verificar", texto=EJEMPLO)
    comprobar("enlace verificado → la exploración empieza sola",
              esperar(lambda: pag.estado["pantalla"] == "camara" and pag.estado["fase"] == "explorando", 10),
              pag.estado["mensaje"]["texto"][:80])
    comprobar("el foco va a la zona de teclado", esperar(lambda: any(m["id"] == "zona" for m in pag.de_tipo("foco", n))))
    comprobar("con lector de pantalla, lo dicho va a la página",
              any("Enlace válido" in m["texto"] for m in pag.de_tipo("decir", n)))
    comprobar("y no suena la voz propia", not dichas_propia, str(dichas_propia[:2]))

    # --- cámara
    motor = CamaraFalsa.creadas[-1]
    comprobar("la cámara envía JPEG para el navegador", motor.formato == "jpeg" and motor.datos is not None)
    comprobar("aviso de que el video ya llega", esperar(lambda: pag.estado["video_listo"]))

    video = urllib.request.urlopen(f"{base}/video?clave={clave}", timeout=5)
    cabeza = video.read(200)
    comprobar("video MJPEG", cabeza.startswith(b"--cuadro") and b"\xff\xd8" in cabeza)

    pag.accion("calibrar")
    comprobar("calibrar", esperar(lambda: pag.estado["calibrando"]))
    for fx, fy in ((0.22, 0.08), (0.78, 0.08), (0.78, 0.83), (0.22, 0.83)):
        pag.accion("clic", fx=fx, fy=fy)
    comprobar("4 clics → esquinas de la placa en píxeles",
              esperar(lambda: motor.esquinas is not None and not pag.estado["calibrando"])
              and motor.esquinas[1] == "clics" and abs(motor.esquinas[0][0][0] - 0.22 * 640) < 1,
              str(motor.esquinas))
    pag.accion("luz")
    comprobar("luz automática sí/no", esperar(lambda: motor.luz is not None))
    pag.accion("autodetectar")
    comprobar("autodetectar", esperar(lambda: motor.autodetectar == 1))

    n = len(pag.mensajes)
    pag.accion("volver")
    comprobar("volver al inicio apaga la cámara", esperar(lambda: pag.estado["pantalla"] == "inicio"
                                                          and not pag.estado["video"]) and motor._parar.is_set())
    resto = video.read()          # el servidor corta el video: read() termina
    video.close()
    comprobar("y corta el video", resto is not None)
    comprobar("al volver, una tecla vuelve a empezar", pag.estado["zona"]["titulo"].startswith("Pulsa cualquier tecla"))

    # --- CUALQUIER TECLA: el uso principal, sin buscar ninguna tecla en especial
    n = len(pag.mensajes)
    pag.accion("tecla")
    comprobar("tecla al abrir → la cámara busca el código QR",
              esperar(lambda: pag.estado["pantalla"] == "camara" and pag.estado["fase"] == "qr"))
    comprobar("la zona dice qué está pasando", pag.estado["zona"]["titulo"] == "Buscando el código de la lámina")
    motor = CamaraFalsa.creadas[-1]
    comprobar("busca el QR con la cámara", motor.modo == "qr")
    n = len(pag.mensajes)
    pag.accion("tecla")
    comprobar("tecla mientras busca → repite la indicación",
              esperar(lambda: any("buscando el código QR" in m["texto"] for m in pag.de_tipo("decir", n))))
    n = len(pag.mensajes)
    ctl.cola.put(("qr", EJEMPLO))
    comprobar("QR leído → explora solo, sin pulsar nada",
              esperar(lambda: pag.estado["fase"] == "explorando" and motor.modo == "explorar", 10))
    comprobar("y lo dice: gráfica cargada y cómo explorar",
              esperar(lambda: any("Gráfica cargada" in m["texto"] and "cualquier tecla" in m["texto"]
                                  for m in pag.de_tipo("decir", n))))
    comprobar("la zona muestra el título de la gráfica", pag.estado["zona"]["titulo"].startswith("Explorando"))
    ctl.cola.put(("elemento", "Temperatura media. Enero: 11 grados."))
    comprobar("lo que hay bajo los dedos se ve en la página", esperar(lambda: "Enero" in pag.estado["elemento"]))
    n = len(pag.mensajes)
    ctl.voz.decir("Temperatura media. Enero: 11 grados.", interrumpir=True, esencial=True)  # como interaccion.py
    comprobar("la narración (desde el hilo de la cámara) llega a la página",
              esperar(lambda: any("Enero" in m["texto"] for m in pag.de_tipo("decir", n))))
    n = len(pag.mensajes)
    pag.accion("tecla")
    resumen = ctl.datos.resumen()[:40]
    comprobar("tecla explorando → repite la descripción de la gráfica",
              esperar(lambda: any(m["texto"].startswith(resumen) for m in pag.de_tipo("decir", n))))
    n = len(pag.mensajes)
    pag.accion("tecla_larga")
    comprobar("tecla mantenida → cambiar de lámina (busca otro QR)",
              esperar(lambda: pag.estado["fase"] == "qr" and CamaraFalsa.creadas[-1] is not motor
                      and CamaraFalsa.creadas[-1].modo == "qr")
              and motor._parar.is_set())
    comprobar("y lo dice", esperar(lambda: any("Cambiar de lámina" in m["texto"] for m in pag.de_tipo("decir", n))))
    pag.accion("volver")
    esperar(lambda: pag.estado["pantalla"] == "inicio")

    # --- DEDO QUIETO Y ÓRDENES DE VOZ (sin micrófono: se simula lo que reconoce ordenes_voz.py)
    comprobar("por defecto se lee con el dedo quieto", pag.estado["modo_gesto"] == "permanencia")
    comprobar("las órdenes de voz se ofrecen activadas", pag.estado["ordenes_voz"]["activo"] is True)
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("repetir")
    comprobar("«repite» en el inicio → las instrucciones, y cómo empezar con la voz",
              esperar(lambda: any("empieza" in m["texto"] and "cualquier tecla" in m["texto"]
                                  for m in pag.de_tipo("decir", n))) and pag.estado["pantalla"] == "inicio")
    ctl.ordenes.al_oir("empezar")
    comprobar("«empieza» → la cámara busca el código QR",
              esperar(lambda: pag.estado["pantalla"] == "camara" and pag.estado["fase"] == "qr"))
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("que_es")
    comprobar("«¿qué es esto?» buscando el QR → repite la indicación",
              esperar(lambda: any("buscando el código QR" in m["texto"] for m in pag.de_tipo("decir", n))))
    n = len(pag.mensajes)
    ctl.cola.put(("qr", EJEMPLO))
    comprobar("al explorar, explica el gesto del dedo quieto",
              esperar(lambda: any("déjalo quieto" in m["texto"] for m in pag.de_tipo("decir", n)), 10)
              and not any("Junta" in m["texto"] for m in pag.de_tipo("decir", n)))
    comprobar("y la zona también", esperar(lambda: "quieto" in pag.estado["zona"]["ayuda"]))
    motor = CamaraFalsa.creadas[-1]
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("que_es")
    comprobar("«¿qué es esto?» sin interacción todavía → espera a la cámara",
              esperar(lambda: any("preparando" in m["texto"] for m in pag.de_tipo("decir", n))))
    from vision import MuestraMano, Registro
    it = iw.Interaccion(ctl.voz, ctl.cfg)
    it.configurar(ctl.datos, Registro.desde_rect((0, 0, 330, 330), ctl.datos.ancho_ref, ctl.datos.alto_ref,
                                                 ctl.datos.estirar))
    motor.interaccion = it
    p = next(e for e in ctl.datos.elementos if e["tipo"] == "punto")
    for k in range(3):                                   # 0,2 s: todavía no habla por sí sola
        it.actualizar(MuestraMano(k / 15, (p["x1"], p["y1"]), (p["x1"] + 40, p["y1"]), 90.0, True))
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("que_es")
    comprobar("«¿qué es esto?» con el dedo en un punto → lo lee al momento",
              esperar(lambda: any(m["texto"] == p["texto"] for m in pag.de_tipo("decir", n))))
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("silencio")
    comprobar("«silencio» → calla al lector", esperar(lambda: pag.de_tipo("callar", n)))
    n = len(pag.mensajes)
    ctl.ordenes.al_oir("ayuda")
    comprobar("«ayuda» → dice qué se puede pedir",
              esperar(lambda: any(m["texto"] == iw.ov.AYUDA_ORDENES for m in pag.de_tipo("decir", n))))
    comprobar("lo que dicen los altavoces no se toma por una orden (eco)",
              {"repetir", "otra", "que_es"} <= ctl.ordenes.en_eco())
    n = len(pag.mensajes)
    pag.accion("modo_gesto", valor="pinza")
    comprobar("en Ajustes se puede volver a la pinza",
              esperar(lambda: pag.estado["modo_gesto"] == "pinza" and "Junta" in pag.estado["zona"]["ayuda"])
              and it.modo == "pinza" and esperar(lambda: any("Modo pinza" in m["texto"] for m in pag.de_tipo("decir", n))))
    pag.accion("modo_gesto", valor="cualquier cosa")
    time.sleep(0.2)
    comprobar("un modo desconocido no cambia nada", pag.estado["modo_gesto"] == "pinza")
    pag.accion("modo_gesto", valor="permanencia")
    esperar(lambda: pag.estado["modo_gesto"] == "permanencia")
    ctl.ordenes.al_oir("otra")
    comprobar("«otra lámina» → busca otro código QR",
              esperar(lambda: pag.estado["fase"] == "qr" and CamaraFalsa.creadas[-1] is not motor))
    encendido = []
    ctl.ordenes.iniciar = lambda: encendido.append(True)  # sin micrófono de verdad
    pag.accion("ordenes_voz", valor=False)
    comprobar("se pueden apagar las órdenes de voz",
              esperar(lambda: pag.estado["ordenes_voz"]["activo"] is False) and ctl.ordenes.estado == "apagado")
    pag.accion("ordenes_voz", valor=True)
    comprobar("y volver a encender", esperar(lambda: pag.estado["ordenes_voz"]["activo"] is True) and encendido)
    pag.accion("volver")
    esperar(lambda: pag.estado["pantalla"] == "inicio")

    # --- voz propia: nada a la página; se dice el foco
    pag.accion("preferencia_voz", valor="propia")
    comprobar("cambiar a la voz propia", esperar(lambda: pag.estado["voz"]["salida"] == "propia"))
    n = len(pag.mensajes)
    dichas_propia.clear()
    pag.accion("foco", aviso="Botón repetir la descripción.", disponible=False)
    comprobar("sin lector, el foco se dice con la voz propia",
              esperar(lambda: any("repetir" in t for t in dichas_propia)) and "No disponible" in " ".join(dichas_propia))
    comprobar("y no se manda a la página", not pag.de_tipo("decir", n))
    pag.accion("preferencia_voz", valor="pagina")
    esperar(lambda: pag.estado["voz"]["salida"] == "pagina")
    dichas_propia.clear()
    pag.accion("foco", aviso="Botón repetir la descripción.", disponible=True)
    time.sleep(0.4)
    comprobar("con lector, el foco no se repite (ya lo dice el lector)", not dichas_propia)

    # --- otra página abierta a la vez
    otra = Pagina(base, clave)
    comprobar("una segunda pestaña recibe el mismo estado", otra.estado == pag.estado)
    otra.cerrar()

    # --- cerrar
    pag.accion("cerrar_programa")
    comprobar("cerrar pide confirmación", esperar(lambda: pag.estado["confirmar_cierre"]) and not ctl.cerrado.is_set())
    pag.accion("cerrar_programa")
    comprobar("al confirmar, la página sabe que se cerró", esperar(lambda: pag.de_tipo("cerrado")))
    comprobar("y el servidor se apaga", esperar(lambda: not hilo.is_alive(), 5))
    servidor.server_close()

    total, bien = len(resultados), sum(resultados)
    print(f"\n{bien} de {total} pruebas correctas.")
    return 0 if bien == total else 1


if __name__ == "__main__":
    sys.exit(main())
