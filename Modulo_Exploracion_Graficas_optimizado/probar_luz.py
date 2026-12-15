#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PROBAR LUZ  ·  pruebas del ajuste automático de luz (vision.AutoLuz) sin cámara
===============================================================================

Una cámara simulada mira la placa dibujada por simular_vision.py. Su imagen depende de
la luz de la sala y de la exposición que pide el programa, como una webcam real:

    gris ≈ 255 · (reflectancia · luz · 2^(exposición + 6))^(1/2,2)   (+ ruido, se satura en 255)

La exposición pedida se aplica 2 frames después; con "exposición -6" y luz 0 la imagen
sale como en casa con buena luz. luz +2,5 ≈ aula muy iluminada (unas 6 veces más),
-1,5 ≈ sala un poco oscura, +4 ≈ sol directo. Se comprueba que:

  · la exposición llega al valor bueno y se queda quieta (sin bombear);
  · una mano que pasa por encima no la mueve;
  · si la luz de la sala cambia, se reajusta;
  · si al alargarla la cámara pierde fps, aprende el tope y vuelve atrás;
  · si el driver ignora la exposición, lo nota, deja de tocarla y corrige solo la imagen;
  · la placa se autodetecta igual o mejor que con la exposición fija de antes (-6).

    python probar_luz.py                  (todas las pruebas; deben salir todas correctas)
    python probar_luz.py --guardar carpeta (guarda imágenes antes/después para mirarlas)
"""

import argparse
import glob
import os
import sys
import time

import cv2
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import vision as vi  # noqa: E402
import simular_vision as sv  # noqa: E402

CFG = {"autoajuste_luz": True, "luz_controla_camara": True, "exposicion_min": -12, "exposicion_max": -5,
       "luz_objetivo": 120, "luz_correccion": 1.0, "luz_ganancia_max": 2.2}


class CamaraSimulada:
    """Webcam simulada: la escena (imagen "bien expuesta" a -6 con luz 0) se multiplica por
    la luz y la exposición en luz lineal, con ruido, saturación, curva sRGB y JPEG."""

    def __init__(self, escena, luz_ev=0.0, exposicion=-6.0, ignora=False, fps_bajan_desde=None,
                 latencia=2, rng=None, jpeg=85):
        self.lin = (escena.astype(np.float32) / 255.0) ** 2.2
        self.luz_ev, self.exp, self.ignora = float(luz_ev), float(exposicion), ignora
        self.fps_bajan_desde, self.latencia, self.jpeg = fps_bajan_desde, latencia, jpeg
        self.rng = rng or np.random.default_rng(1)
        self.cola, self.t, self.n = [], 0.0, 0
        self.mano = None                      # (cx, cy, rx, ry) en px: una mano encima

    def pedir_exposicion(self, valor):
        if valor is not None and not self.ignora:
            self.cola.append([self.latencia, float(valor)])

    def fps(self):
        return 15.0 if (self.fps_bajan_desde is not None and self.exp >= self.fps_bajan_desde) else 30.0

    def leer(self):
        self.t += 1.0 / self.fps()
        self.n += 1
        for p in self.cola:
            p[0] -= 1
        for p in [p for p in self.cola if p[0] <= 0]:
            self.exp = p[1]
            self.cola.remove(p)
        k = 2.0 ** (self.luz_ev + self.exp + 6.0)
        x = self.lin * k
        if self.mano is not None:             # piel (lineal ≈ 0,25-0,35) bajo la misma luz
            cx, cy, rx, ry = self.mano
            m = np.zeros(x.shape[:2], np.uint8)
            cv2.ellipse(m, (int(cx), int(cy)), (int(rx), int(ry)), 0, 0, 360, 255, -1)
            x[m > 0] = np.array([0.20, 0.27, 0.40], np.float32) * k
        x = x + self.rng.normal(0, 1, x.shape).astype(np.float32) * (0.003 + 0.012 * np.sqrt(np.clip(x, 0, 1)))
        img = (np.clip(x, 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def caja_verdadera(Hm, datos, w, h):
    W, H = datos.ancho_ref, datos.alto_ref
    p = cv2.perspectiveTransform(np.array([[[0, 0], [W, 0], [W, H], [0, H]]], np.float32), Hm)[0]
    x0, y0 = p.min(axis=0)
    x1, y1 = p.max(axis=0)
    return max(0, int(x0)), max(0, int(y0)), min(w, int(x1)), min(h, int(y1))


def correr(cam, luz, segundos, roi=None, alcance=None):
    """Hace funcionar cámara + AutoLuz 'segundos'. Devuelve (último crudo, último corregido,
    historial [(t, exposición aplicada)])."""
    hist, crudo, salida = [], None, None
    t_fin = cam.t + segundos
    while cam.t < t_fin:
        crudo = cam.leer()
        salida = luz.procesar(crudo, roi, cam.n, ahora=cam.t)
        p = luz.tomar_pedido()
        if p is not None:
            cam.pedir_exposicion(p[0])
        hist.append((cam.t, cam.exp))
        if alcance is not None:
            alcance(cam)
    return crudo, salida, hist


def exposiciones_buenas(img, ev, roi):
    """Las exposiciones (enteras, -12 a -5) con la placa sin quemar (<3 %) y con el gris más
    alto posible: la mejor y la de al lado. Si todas queman, la más corta."""
    filas = []
    for e in range(-12, -4):
        cam = CamaraSimulada(img, ev, exposicion=e, rng=np.random.default_rng(0))
        q = calidad(cam.leer(), roi)
        filas.append((e, q["quemado"], q["mediana"]))
    sin_quemar = [e for e, qu, _m in filas if qu < 0.03]
    if not sin_quemar:
        return {-12}
    mejor = max(sin_quemar)
    return {mejor, mejor - 1}


def cambios_desde(hist, t0):
    return sum(1 for (ta, a), (tb, b) in zip(hist, hist[1:]) if tb >= t0 and a != b)


def ultimo_cambio(hist):
    t = hist[0][0]
    for (ta, a), (tb, b) in zip(hist, hist[1:]):
        if a != b:
            t = tb
    return t - hist[0][0]


def calidad(img, roi):
    x0, y0, x1, y1 = roi
    z = img[y0:y1, x0:x1]
    g = cv2.cvtColor(z, cv2.COLOR_BGR2GRAY)
    return {"mediana": float(np.median(g)), "quemado": float((z.max(axis=2) >= 250).mean()),
            "negro": float((g <= 5).mean()), "detalle": float(cv2.Laplacian(g, cv2.CV_32F).std())}


def deteccion(img, datos, Hm):
    det = vi.detectar_placa(img, datos)
    if det is None:
        return None
    verdad = vi.Registro(Hm, datos.ancho_ref, datos.alto_ref, "verdad")
    return sv.error_registro(datos, verdad, det.registro(datos))[1]


def cargar_datos():
    import explorador_graficas_gui_qr as eg
    for r in sorted(glob.glob(os.path.join(AQUI, "datos_graficas", "*.csv"))):
        with open(r, encoding="utf-8-sig") as f:
            if "\ntexto,qr," in f.read():
                return eg.cargar_desde_enlace(r)
    return eg.cargar_desde_enlace(os.path.join(AQUI, "datos_graficas", "ejemplo_temperatura.csv"))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--guardar", help="carpeta donde guardar imágenes antes/después")
    a = p.parse_args()
    datos = cargar_datos()
    rng = np.random.default_rng(5)
    resultados = []

    def comprobar(nombre, ok, detalle=""):
        resultados.append(ok)
        print(f"  {'ok   ' if ok else 'FALLA'}  {nombre}" + (f"  ({detalle})" if detalle else ""))

    escenas = {}
    for placa in sv.PLACAS:
        img, Hm = sv.escena(datos, placa, "bandeja", rng, giro=1.5, despl=(8, -4), jpeg=95)
        escenas[placa] = (img, Hm, caja_verdadera(Hm, datos, img.shape[1], img.shape[0]))

    # ---- 1. Convergencia y detección de la placa, por luz de la sala ----
    print("1. Exposición que alcanza y autodetección de la placa (error máx. del registro, mm)")
    print(f"   {'placa':<9} {'luz':>5} | {'fija -6 (antes)':<34} | {'luz automática (ahora)':<46}")
    luces = (("muy oscuro", -2.5), ("casa", -1.0), ("buena", 0.0), ("clara", 1.5), ("aula", 2.5),
             ("sol", 4.0))
    mejor_o_igual, n_det = 0, 0
    for placa, (img, Hm, roi) in escenas.items():
        for nombre, ev in luces:
            cam_f = CamaraSimulada(img, ev, rng=np.random.default_rng(2))
            fija = cam_f.leer()
            cam = CamaraSimulada(img, ev, rng=np.random.default_rng(2))
            luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
            luz.iniciar(-6, ahora=0.0)
            crudo, salida, hist = correr(cam, luz, 5.0, roi)
            buenas = exposiciones_buenas(img, ev, roi)
            ideal = max(buenas)
            q0, q1 = calidad(fija, roi), calidad(salida, roi)
            e0, e1 = deteccion(fija, datos, Hm), deteccion(salida, datos, Hm)
            n_det += 1
            ok0 = e0 is not None and e0 <= 6.0
            ok1 = e1 is not None and e1 <= 6.0
            mejor_o_igual += ok1 or not ok0

            def f(q, e):
                return (f"gris {q['mediana']:3.0f} · quemado {100 * q['quemado']:4.1f}% · "
                        + ("no la encuentra" if e is None else f"{e:4.1f} mm"))
            print(f"   {placa:<9} {ev:+5.1f} | {f(q0, e0):<34} | exp {cam.exp:+3.0f} (mejor {ideal:+3.0f}) · {f(q1, e1)}")
            comprobar(f"{placa} con luz {nombre}: la exposición más clara sin quemar (o la de al lado)",
                      cam.exp in buenas, f"{cam.exp:g}; buenas {sorted(buenas)}")
            comprobar(f"{placa} con luz {nombre}: quieta al final (sin bombear)",
                      cambios_desde(hist, cam.t - 2.0) == 0 and ultimo_cambio(hist) <= 3.0,
                      f"último cambio a los {ultimo_cambio(hist):.1f} s")
            if ev >= -1.0:
                comprobar(f"{placa} con luz {nombre}: placa ni oscura ni quemada",
                          80 <= q1["mediana"] <= 185 and q1["quemado"] < 0.03,
                          f"gris {q1['mediana']:.0f}, quemado {100 * q1['quemado']:.1f}%")
            if a.guardar and placa == "morado":
                os.makedirs(a.guardar, exist_ok=True)
                cv2.imwrite(os.path.join(a.guardar, f"{placa}_{nombre}_antes.png"), fija)
                cv2.imwrite(os.path.join(a.guardar, f"{placa}_{nombre}_ahora.png"), salida)
    comprobar("autodetección igual o mejor que con la exposición fija en todas las escenas",
              mejor_o_igual == n_det, f"{mejor_o_igual} de {n_det}")

    print("   Sin saber aún dónde está la placa (se mide el centro), sobre fondo negro mate")
    for placa in sv.PLACAS:
        img_n, Hm_n = sv.escena(datos, placa, "negro", np.random.default_rng(12), giro=-2.0, jpeg=95)
        roi_n = caja_verdadera(Hm_n, datos, img_n.shape[1], img_n.shape[0])
        cam = CamaraSimulada(img_n, 2.5, rng=np.random.default_rng(13))
        luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
        luz.iniciar(-6, ahora=0.0)
        crudo, salida, hist = correr(cam, luz, 5.0, None)
        q = calidad(crudo, roi_n)
        comprobar(f"{placa} en el aula sobre negro: la placa no queda quemada", q["quemado"] < 0.03,
                  f"exposición {cam.exp:g}, quemado {100 * q['quemado']:.1f}%")

    img, Hm, roi = escenas["morado"]
    # ---- 2. Una mano que pasa no mueve la exposición ----
    print("2. Mano encima de la placa")
    cam = CamaraSimulada(img, 2.5, rng=np.random.default_rng(3))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    correr(cam, luz, 4.0, roi)
    exp0, t0 = cam.exp, cam.t
    x0, y0, x1, y1 = roi

    def mover_mano(c):
        f = (c.t - t0) / 3.0
        c.mano = (x0 + (x1 - x0) * (0.2 + 0.6 * f), (y0 + y1) / 2, 0.22 * (x1 - x0), 0.30 * (y1 - y0))
    _c, _s, hist = correr(cam, luz, 3.0, roi, alcance=mover_mano)
    cam.mano = None
    comprobar("la mano (un cuarto de la placa) no cambia la exposición", cambios_desde(hist, t0) == 0,
              f"exposición {exp0:g} → {cam.exp:g}")

    # ---- 3. La luz de la sala cambia ----
    print("3. Cambios de luz en la sala")
    cam = CamaraSimulada(img, 0.0, rng=np.random.default_rng(4))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    correr(cam, luz, 3.0, roi)
    for nombre, ev in (("se abre la cortina (+2,5)", 2.5), ("se apaga la luz (-1,5)", -1.5), ("vuelve a la normal", 0.0)):
        cam.luz_ev = ev
        _c, salida, hist = correr(cam, luz, 4.0, roi)
        buenas = exposiciones_buenas(img, ev, roi)
        comprobar(f"{nombre}: se reajusta en menos de 3 s y se queda quieta",
                  cam.exp in buenas and ultimo_cambio(hist) <= 3.0 and cambios_desde(hist, cam.t - 1.0) == 0,
                  f"exposición {cam.exp:g} (buenas {sorted(buenas)}), último cambio a los {ultimo_cambio(hist):.1f} s")

    # ---- 4. La cámara pierde fps con la exposición larga ----
    print("4. Tope de fps")
    cam = CamaraSimulada(img, -1.5, fps_bajan_desde=-5.0, rng=np.random.default_rng(6))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    _c, salida, hist = correr(cam, luz, 8.0, roi)
    comprobar("aprende que -5 baja a 15 fps y se queda en -6", cam.exp == -6.0 and luz.tope_fps == -6.0,
              f"exposición {cam.exp:g}, tope {luz.tope_fps}")
    comprobar("y no vuelve a probar (quieta los últimos 3 s)", cambios_desde(hist, cam.t - 3.0) == 0)
    q = calidad(salida, roi)
    comprobar("el brillo por software compensa lo que falta", 85 <= q["mediana"] <= 175,
              f"gris {q['mediana']:.0f}")

    # ---- 5. Driver que ignora la exposición ----
    print("5. Driver que ignora la exposición (sala clara, exposición quedada en -6)")
    cam = CamaraSimulada(img, 1.5, ignora=True, rng=np.random.default_rng(7))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    pedidos = []
    original = cam.pedir_exposicion
    cam.pedir_exposicion = lambda v: (pedidos.append(v), original(v))
    crudo, salida, hist = correr(cam, luz, 20.0, roi)
    comprobar("lo nota y deja de tocar la exposición (pocos intentos)", not luz.controla_camara and len(pedidos) <= 5,
              f"{len(pedidos)} pedidos: {pedidos}")
    q0, q1 = calidad(crudo, roi), calidad(salida, roi)
    comprobar("la corrección por software baja el gris hacia el medio y no pierde detalle",
              q1["mediana"] < q0["mediana"] - 10 and q1["detalle"] >= 0.95 * q0["detalle"],
              f"gris {q0['mediana']:.0f} → {q1['mediana']:.0f}, detalle {q0['detalle']:.1f} → {q1['detalle']:.1f}")

    print("   Driver lento (aplica la exposición 0,7 s después)")
    cam = CamaraSimulada(img, 2.5, latencia=21, rng=np.random.default_rng(11))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    _c, salida, hist = correr(cam, luz, 8.0, roi)
    buenas = exposiciones_buenas(img, 2.5, roi)
    comprobar("no lo confunde con un driver que ignora y llega a la buena", luz.controla_camara and cam.exp in buenas,
              f"exposición {cam.exp:g} (buenas {sorted(buenas)})")

    # ---- 5b. Luz extra (6.3) ----
    print("5b. Luz extra: con muy poca luz entra más, aunque baje a 15 fps")

    class CamaraLenta(CamaraSimulada):
        def fps(self):
            return 15.0

    for baja_desde, normal in ((-5, -6), (-4, -5)):            # 15 fps desde -5 o solo desde -4
        for ev in (-5.0, -4.0):
            res = {}
            for extra in (False, True):
                cam = CamaraSimulada(img, ev, fps_bajan_desde=baja_desde, rng=np.random.default_rng(21))
                luz = vi.AutoLuz(dict(CFG, luz_extra=extra), escala="log2", depurar=False)
                luz.iniciar(-6, ahora=0.0)
                crudo, _s, hist = correr(cam, luz, 14.0, roi)
                res[extra] = (cam.exp, calidad(crudo, roi)["mediana"], cambios_desde(hist, hist[0][0] + 9.0), luz.extra)
            comprobar(f"luz {ev:+.0f}, 15 fps desde {baja_desde}: sube de {normal} a -4 y se queda quieta",
                      res[True][0] == -4 and res[False][0] == normal and res[True][2] == 0 and res[True][3],
                      f"gris {res[False][1]:.0f} → {res[True][1]:.0f}; exposición {res[False][0]:g} → {res[True][0]:g}")
    cam = CamaraSimulada(img, -5.0, fps_bajan_desde=-5, rng=np.random.default_rng(22))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    correr(cam, luz, 10.0, roi)
    cam.luz_ev = -1.0                                          # encienden la lámpara
    _c, _s, hist = correr(cam, luz, 10.0, roi)
    comprobar("al volver la luz, vuelve sola a los fps normales", cam.exp <= -6 and not luz.extra and cam.fps() == 30.0
              and cambios_desde(hist, hist[0][0] + 6.0) == 0, f"exposición {cam.exp:g}")
    cam = CamaraSimulada(img, 0.0, fps_bajan_desde=-5, rng=np.random.default_rng(23))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    usada = []
    correr(cam, luz, 10.0, roi, alcance=lambda c: usada.append(luz.extra))
    comprobar("con luz normal no se usa", not any(usada))
    cam = CamaraLenta(img, -2.5, rng=np.random.default_rng(24))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    _c, _s, hist = correr(cam, luz, 12.0, roi)
    comprobar("en una cámara que siempre va a 15 fps, -4 se usa sin avisos (no cuesta fps)",
              cam.exp == -4 and not luz.extra and cambios_desde(hist, hist[0][0] + 8.0) == 0, f"exposición {cam.exp:g}")
    for ev in np.arange(-5.0, -0.9, 1.0):                        # en ninguna luz se queda saltando
        cam = CamaraSimulada(img, float(ev), fps_bajan_desde=-5, rng=np.random.default_rng(25))
        luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
        luz.iniciar(-6, ahora=0.0)
        _c, _s, hist = correr(cam, luz, 18.0, roi)
        n = cambios_desde(hist, hist[0][0] + 10.0)
        comprobar(f"luz {ev:+.1f}: sin vaivén", n == 0, f"exposición {cam.exp:g}, cambios tardíos {n}")

    # ---- 6. Avisos y otros ----
    print("6. Avisos, desactivar y costo")
    cam = CamaraSimulada(img, 7.5, rng=np.random.default_rng(8))      # sol + reflejo: ni con -12 alcanza
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    avisos = []
    correr(cam, luz, 12.0, roi, alcance=lambda c: avisos.append(luz.tomar_aviso()))
    comprobar("avisa una vez de que hay demasiada luz", [x for x in avisos if x] == ["claro"],
              f"avisos {[x for x in avisos if x]}")
    cam = CamaraSimulada(img, -6.0, rng=np.random.default_rng(9))     # casi a oscuras
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    avisos = []
    correr(cam, luz, 12.0, roi, alcance=lambda c: avisos.append(luz.tomar_aviso()))
    comprobar("avisa una vez de que deja entrar más luz y, si ni así alcanza, de que hay poca", [x for x in avisos if x] == ["extra", "oscuro"],
              f"avisos {[x for x in avisos if x]}")
    cam = CamaraSimulada(img, 0.0, rng=np.random.default_rng(10))
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    avisos = []
    correr(cam, luz, 6.0, roi, alcance=lambda c: avisos.append(luz.tomar_aviso()))
    comprobar("con buena luz no avisa nada", not any(avisos))
    luz.set_activo(False)
    f = cam.leer()
    comprobar("desactivada no toca la imagen", luz.procesar(f, roi, cam.n) is f and luz.tomar_pedido() is None)
    luz = vi.AutoLuz(CFG, escala="log2", depurar=False)
    luz.iniciar(-6, ahora=0.0)
    t0 = time.perf_counter()
    for i in range(200):
        luz.procesar(f, roi, i, ahora=i / 30)
    ms = (time.perf_counter() - t0) / 200 * 1000
    comprobar("cuesta poco por frame (640×480)", ms < 4.0, f"{ms:.2f} ms")
    grande = cv2.resize(f, (2048, 1536))
    t0 = time.perf_counter()
    for i in range(20):
        luz.procesar(grande, None, 200 + i, ahora=7 + i / 30)
    ms = (time.perf_counter() - t0) / 20 * 1000
    comprobar("y a la resolución del QR (2048×1536)", ms < 25.0, f"{ms:.1f} ms")
    lineal = vi.AutoLuz(CFG, escala="lineal", depurar=False)
    lineal.iniciar(None, ahora=0.0)
    comprobar("en Linux (V4L2) parte de 150 y respeta su tope de 1/30 s", lineal.valor == 150.0 and lineal.maximo == 330.0)

    print()
    print(f"{sum(resultados)} de {len(resultados)} pruebas correctas.")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
