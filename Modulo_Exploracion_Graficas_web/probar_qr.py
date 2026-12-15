#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PROBAR QR  ·  lector de códigos en relieve y búsqueda de exposición, sin cámara
===============================================================================

Usa el código REAL de la placa de acrílico (lámina 64862620C8), recortado de dos capturas de la
aplicación del 15-dic-2026 en las que no se leía (datos_prueba/). Lo coloca en una placa dibujada
y la mira con la cámara simulada de probar_luz.py, con más o menos luz, resolución, giro y ruido.

    python probar_qr.py            (todas deben salir correctas)
No sustituye la prueba con la cámara: el enfoque y los reflejos reales no se simulan.
"""

import os
import queue
import sys
import time

import cv2
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import probar_luz as pl  # noqa: E402
import qr_relieve as qr  # noqa: E402
import vision as vi  # noqa: E402

CODIGO = "64862620C8"
CAPTURAS = ("qr_acrilico_sin_ajuste.png", "qr_acrilico_con_ajuste.png")
resultados = []


def comprobar(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"  {'ok    ' if ok else 'FALLA '} {nombre}" + (f"  ({detalle})" if detalle else ""))


def captura(nombre):
    return cv2.imread(os.path.join(AQUI, "datos_prueba", nombre))


def intentar(img, veces=8, ruido=4.0, rng=None, **kw):
    rng = rng or np.random.default_rng(0)
    L, t0 = qr.LectorRelieve(), time.time()
    for i in range(veces):
        x = np.clip(img.astype(np.float32) + rng.normal(0, ruido, img.shape), 0, 255).astype(np.uint8)
        texto, _ = L.leer(x, presupuesto_ms=600, **kw)
        if texto:
            return texto, i + 1, time.time() - t0, L
    return None, veces, time.time() - t0, L


def placa_con_codigo(w=640, h=480, giro=0.0, despl=(0, 0), escala=1.75, relieve=1.0, rng=None):
    """Placa clara de 220 mm con el código real en su sitio (de 10 a 40 mm), vista desde arriba."""
    cap = captura(CAPTURAS[0])
    L = qr.LectorRelieve()
    for _ in range(3):
        if L.leer(cap, presupuesto_ms=3000)[0]:
            break
    k = 6                                                   # px por mm del lienzo
    base = np.median(cap[300:400, 5:40].reshape(-1, 3), 0)
    lienzo = np.empty((220 * k, 220 * k, 3), np.float32)
    lienzo[:] = base
    dst = np.float32([[10, 10], [40, 10], [40, 40], [10, 40]]) * k
    H = cv2.getPerspectiveTransform(np.float32(L.esquinas), dst)
    parche = cv2.warpPerspective(cap, H, (50 * k, 50 * k), borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    m = np.zeros((50 * k, 50 * k), np.float32)
    m[8 * k:42 * k, 8 * k:42 * k] = 1
    m = cv2.GaussianBlur(m, (0, 0), 0.7 * k)[..., None]
    lienzo[:50 * k, :50 * k] = lienzo[:50 * k, :50 * k] * (1 - m) + (base + (parche - base) * relieve) * m
    for y in range(70, 150, 15):
        cv2.line(lienzo, (42 * k, y * k), (190 * k, (y + 5) * k), (base * 0.85).tolist(), 2 * k)
    masc = np.full(lienzo.shape[:2], 255, np.uint8)
    cv2.fillPoly(masc, [np.int32([[210 * k, 0], [220 * k, 0], [220 * k, 10 * k]])], 0)     # esquina recortada
    s = escala * w / 640
    a = np.radians(giro)
    R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) * s
    t = np.array([w / 2 + despl[0], h / 2 + despl[1]]) - R @ [110, 110]
    M = np.hstack([R / k, t[:, None]])
    f = np.full((h, w, 3), 22, np.float32)
    chico = cv2.GaussianBlur(lienzo, (0, 0), max(0.1, 0.45 * k / s))
    im = cv2.warpAffine(chico, M, (w, h), flags=cv2.INTER_LINEAR)
    mm = cv2.warpAffine(masc, M, (w, h)).astype(np.float32)[..., None] / 255
    return np.clip(f * (1 - mm) + im * mm, 0, 255).astype(np.uint8)


class Voz:
    def __init__(self):
        import threading
        self.dichos, self.hablando = [], threading.Event()

    def decir(self, t, interrumpir=False, esencial=False):
        self.dichos.append(t)


class CapturaFalsa:
    """Lo que MotorVision usa de Captura."""
    def __init__(self, cam):
        self.cam, self.n, self.formato = cam, 0, "MJPG"

    def pedir_exposicion(self, v):
        self.cam.pedir_exposicion(v)

    def pedir_resolucion(self, *_a):
        pass


def motor_qr(img, luz_ev=0.0, segundos=25.0, exp0=-6, **cfg):
    """MotorVision en modo QR con la cámara simulada, en tiempo real. (texto, segundos, cámara, motor, voz)"""
    h, w = img.shape[:2]
    cam = pl.CamaraSimulada(img, luz_ev, exposicion=exp0, rng=np.random.default_rng(5))
    cola, voz = queue.Queue(), Voz()
    c = dict(hoja=[100, 30, 380, 380], resolucion=[w, h], resolucion_qr="normal", exposicion=exp0,
             qr_presupuesto_ms=200, depurar_vision=False, **cfg)
    m = vi.MotorVision(cola, voz, c)
    m.captura, m._res_normal = CapturaFalsa(cam), (w, h)
    m.luz = vi.AutoLuz(c, escala="log2", depurar=False)
    m._iniciar_luz(None)
    m.set_modo("qr")
    t0, texto = time.time(), None
    while time.time() - t0 < segundos and texto is None:
        t1 = time.time()
        f = cam.leer()
        m.captura.n += 1
        m._paso_qr(m._ajustar_luz(f))
        while not cola.empty():
            e = cola.get()
            if e[0] == "qr":
                texto = e[1]
        time.sleep(max(0, 1 / 15 - (time.time() - t1)))
    t = time.time() - t0
    m._parar.set()
    return texto, t, cam, m, voz


def main():
    rng = np.random.default_rng(1)
    print("1. El código real de las capturas")
    for nom in CAPTURAS:
        im = captura(nom)
        viejo = vi.LectorQR()
        antes = [viejo.leer(cv2.resize(im, (s, s), interpolation=cv2.INTER_AREA))[0] for s in (420, 300, 200)]
        texto, n, t, _ = intentar(im, rng=rng)
        comprobar(f"{nom}: se lee (los lectores de antes: {'sí' if any(antes) else 'no'})", texto == CODIGO,
                  f"intento {n}, {t:.1f} s")
    im = captura(CAPTURAS[0])
    f = im.astype(np.float32)
    casos = {"4 veces más oscuro": f / 4, "muy claro y quemado": np.clip(f * 1.6, 0, 255),
             "contraste a la cuarta parte": (f - 160) * .25 + 160, "en negativo": 255 - f,
             "con otros colores": f[..., [1, 2, 0]],
             "luz desigual": f * np.linspace(.4, 1.2, f.shape[1])[None, :, None],
             "desenfocado": cv2.GaussianBlur(f, (0, 0), 4)}
    for nom, x in casos.items():
        texto, n, t, _ = intentar(x, rng=rng)
        comprobar(nom, texto == CODIGO, f"intento {n}, {t:.1f} s")
    chica = cv2.resize(im, (100, 100), interpolation=cv2.INTER_AREA)
    texto, n, t, _ = intentar(chica, rng=rng)
    comprobar("a 2,9 px por módulo", texto == CODIGO, f"intento {n}")

    print("2. No inventa códigos")
    falsas, cal = 0, 0.0
    for i in range(30):
        x = np.clip(rng.normal(128, 30, (40, 40, 3)), 0, 255).astype(np.uint8)
        x = cv2.resize(x, (300, 300), interpolation=cv2.INTER_NEAREST if i % 2 else cv2.INTER_CUBIC)
        L = qr.LectorRelieve()
        falsas += L.leer(x, presupuesto_ms=400)[0] is not None
        cal = max(cal, L.calidad)
    comprobar("30 texturas sin código", falsas == 0 and cal < 0.5, f"calidad máxima {cal:.2f}")

    print("3. En la bandeja, con la cámara simulada (ZoomQR)")
    for w, h in ((640, 480), (1280, 960)):
        for giro in (-3.0, 0.0, 4.0):
            for d in ((0, 0), (-25, -18)):
                img = placa_con_codigo(w, h, giro, (d[0] * w / 640, d[1] * w / 640))
                cam = pl.CamaraSimulada(img, 0.0, rng=np.random.default_rng(7))
                z, t0, texto, n = vi.ZoomQR({}), time.time(), None, 0
                while texto is None and n < 16:
                    n += 1
                    texto, _p = z.leer(cam.leer(), "ninguno", 200)
                comprobar(f"{w}×{h}, giro {giro:+.0f}°, corrida {d}", texto == CODIGO, f"intento {n}, {time.time() - t0:.1f} s")
    img = cv2.rotate(placa_con_codigo(), cv2.ROTATE_180)
    z, texto, n = vi.ZoomQR({}), None, 0
    while texto is None and n < 16:
        n += 1
        texto, _p = z.leer(img, "180", 200)
    comprobar("cámara montada del revés: se lee y se sabe el giro", texto == CODIGO and z.lector.orientacion == "180",
              str(z.lector.orientacion))

    print("4. Motor completo, en tiempo real")
    img = placa_con_codigo(960, 720)
    for ev in (-5.0, -3.0, 0.0, 3.0):
        texto, t, cam, m, voz = motor_qr(img, ev)
        comprobar(f"luz {ev:+.0f}: se lee", texto == CODIGO, f"{t:.1f} s, exposición {cam.exp:g}")

    print("5. Búsqueda de exposición")
    for mejor in (-11, -8, -6, -4):
        for inicial in (-9, -6, -5):
            b = vi.BuscadorExposicion(inicial, -12, -4)
            t = 0.0
            b.empezar(t)
            pruebas = 0
            while not b.terminada and pruebas < 60:
                t += 1.0
                pruebas += 1
                b.anotar(t, max(0.0, 1 - 0.15 * abs(b.actual - mejor)), t)
            comprobar(f"de {inicial} a la mejor ({mejor})", b.terminada and b.centro == mejor, f"probó {len(b.notas)} de 9")
    plano = placa_con_codigo(640, 480, relieve=0.0)           # placa sin código legible: busca, avisa y vuelve
    texto, t, cam, m, voz = motor_qr(plano, 0.0, segundos=14.0)
    comprobar("si no se lee, prueba otras exposiciones y lo dice", m._buscador is not None
              and any("más y con menos luz" in x for x in voz.dichos), f"notas {m._buscador.notas if m._buscador else None}")
    m._parar.clear()
    m.set_modo("explorar")
    m._ajustar_luz(cam.leer())
    comprobar("al salir del modo QR vuelve el ajuste normal", m._buscador is None and not m.luz.forzada)

    print()
    print(f"{sum(resultados)} de {len(resultados)} pruebas correctas.")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
