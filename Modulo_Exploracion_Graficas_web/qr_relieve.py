# -*- coding: utf-8 -*-
"""
LECTOR DE QR EN RELIEVE  ·  códigos impresos sin tinta negra
============================================================

Los lectores de siempre (OpenCV, zbar) pasan la imagen a gris y buscan oscuro sobre claro. En un
QR en relieve eso falla: el material del código y el de la placa pueden tener casi el mismo gris
(oliva sobre lila), y los huecos rodeados de relieve quedan en sombra.

Aquí no se buscan el brillo ni el contraste buenos: se CALCULAN con el propio código. Todo QR trae
módulos que se conocen de antemano (las tres esquinas, sus márgenes y las líneas de puntos que las
unen: 190 de los 441 de un QR pequeño). Con ellos:

  1. se busca dónde encaja ese dibujo conocido, en cualquier combinación de colores;
  2. se afina la posición de las 4 esquinas;
  3. se calcula la mezcla de rojo, verde y azul (del módulo y de sus alrededores) que mejor separa
     relieve de hueco EN ESTA IMAGEN, y se aplica a los demás módulos;
  4. se redibuja el código limpio, en negro sobre blanco, y lo lee OpenCV (que corrige errores);
  5. si no alcanza, se promedian varias imágenes de la placa quieta.

'calidad' (0 a 1) dice lo bien que se separan los módulos conocidos, aunque no se llegue a leer: es
lo que usa la búsqueda de exposición para saber si una es mejor que otra.
"""

from __future__ import annotations

import math
import time

import cv2
import numpy as np

VERSIONES = (21, 25, 29)         # módulos por lado: versiones 1, 2 y 3


def estructura(n):
    """(dibujo, conocidos): módulos oscuros del patrón fijo y cuáles se conocen."""
    d, c = np.zeros((n, n), bool), np.zeros((n, n), bool)
    for y, x in ((0, 0), (0, n - 7), (n - 7, 0)):
        d[y:y + 7, x:x + 7] = True
        d[y + 1:y + 6, x + 1:x + 6] = False
        d[y + 2:y + 5, x + 2:x + 5] = True
    c[:8, :8] = c[:8, n - 8:] = c[n - 8:, :8] = True
    for k in range(8, n - 8):
        d[6, k] = d[k, 6] = k % 2 == 0
        c[6, k] = c[k, 6] = True
    d[n - 8, 8] = c[n - 8, 8] = True
    if n > 21:                                   # cuadrito de alineación
        a = n - 7
        d[a - 2:a + 3, a - 2:a + 3] = True
        d[a - 1:a + 2, a - 1:a + 2] = False
        d[a, a] = True
        c[a - 2:a + 3, a - 2:a + 3] = True
    return d, c


class LectorRelieve:
    """leer(img, modulo_px, presupuesto_ms) → (texto | None, esquinas 4×2 px | None).
    'modulo_px': tamaño aproximado de un módulo en la imagen, o (mínimo, máximo)."""

    PX = 2.0                       # px por módulo en la búsqueda
    CALIDAD_MIN = 0.30             # con menos, lo encontrado no es un QR

    def __init__(self):
        self.calidad = 0.0
        self.esquinas = None       # dónde está el código (orden del código), aunque no se lea
        self.n = None
        self._cv = cv2.QRCodeDetector()
        self._est = {n: estructura(n) for n in VERSIONES}
        self._plantillas = {}
        self._suma, self._cuantas = None, 0
        self._ultimo = None        # (esquinas, n): por dónde empezar la próxima vez
        self._cursor = 0
        self._fallos = 0           # intentos seguidos sin leer en el mismo sitio

    def olvidar(self):
        self._ultimo, self._suma, self._cuantas = None, None, 0
        self.calidad, self.esquinas = 0.0, None

    # ---- 1. dónde encaja el dibujo conocido ----
    def _plantilla(self, n, px, ang):
        clave = (n, round(px, 2), round(ang, 1))
        if clave not in self._plantillas:
            d, c = self._est[n]
            # Con un módulo de margen: alrededor del código no hay relieve.
            D = np.zeros((n + 2, n + 2), np.float32)
            C = np.ones((n + 2, n + 2), np.float32)
            D[1:-1, 1:-1], C[1:-1, 1:-1] = d, c
            lado = int(math.ceil((n + 2) * px * (abs(math.cos(math.radians(ang))) + abs(math.sin(math.radians(ang)))))) | 1
            a = math.radians(ang)
            R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) * px
            t = np.array([lado / 2.0] * 2) - R @ np.array([(n + 2) / 2.0] * 2)
            ss = 4
            G = np.kron(np.stack([D, C], 2), np.ones((ss, ss, 1), np.float32))
            M = np.hstack([R / ss, t[:, None]]).astype(np.float32)
            W = cv2.warpAffine(G, M, (lado, lado), flags=cv2.INTER_LINEAR)
            mask = (W[..., 1] > 0.6).astype(np.float32)
            T = W[..., 0] * mask
            N = float(mask.sum())
            T = (T - T.sum() / N) * mask
            T /= math.sqrt(float((T * T).sum()) + 1e-9)
            self._plantillas[clave] = (T, mask, N)
            if len(self._plantillas) > 400:
                self._plantillas.pop(next(iter(self._plantillas)))
        return self._plantillas[clave]

    @staticmethod
    def _blanquear(img):
        """Los 3 colores, sin las diferencias lentas de luz y sin correlación entre ellos."""
        x = img.astype(np.float32)
        x = x - cv2.GaussianBlur(x, (0, 0), max(6.0, 0.22 * max(x.shape[:2])))
        v = x.reshape(-1, 3)
        cov = np.cov(v.T) + np.eye(3) * 2.0
        val, vec = np.linalg.eigh(cov)
        return cv2.transform(x, (vec / np.sqrt(val)).T.astype(np.float32))

    def _buscar(self, img, modulos, versiones, angulos, limite):
        """Mejores sitios: [(puntos, n, esquinas)]. Puntos = suma de correlaciones² de los 3 colores."""
        h, w = img.shape[:2]
        res = []
        combos = [(n, m) for m in modulos for n in versiones]
        k0 = self._cursor % max(1, len(combos))
        for i in range(len(combos)):
            if i and time.perf_counter() > limite:
                break
            n, m = combos[(k0 + i) % len(combos)]
            self._cursor += 1
            f = self.PX / m
            if (n + 2) * m > 1.05 * min(h, w) or min(h, w) * f < 24:
                continue
            peq = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
            b = self._blanquear(peq)
            b2 = b * b
            for ang in angulos:
                T, mask, N = self._plantilla(n, self.PX, ang)
                if T.shape[0] > min(b.shape[:2]):
                    continue
                num = [cv2.matchTemplate(b[..., c], T, cv2.TM_CCORR) for c in range(3)]
                med = [cv2.matchTemplate(b[..., c], mask, cv2.TM_CCORR) / N for c in range(3)]
                cua = [cv2.matchTemplate(b2[..., c], mask, cv2.TM_CCORR) for c in range(3)]
                s = sum(q * q / np.maximum(u - N * g * g, 1e-3) for q, g, u in zip(num, med, cua))
                _mn, v, _p, (px, py) = cv2.minMaxLoc(s)
                cx, cy = (px + T.shape[1] / 2.0) / f, (py + T.shape[0] / 2.0) / f
                a = math.radians(ang)
                R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) * m * n / 2.0
                q = (R @ np.array([[-1, 1, 1, -1], [-1, -1, 1, 1]], float)).T + [cx, cy]
                res.append((float(v), n, q))
                if v > 0.62:                     # encaja de sobra: no hace falta seguir buscando
                    res.sort(key=lambda r: -r[0])
                    return res
        res.sort(key=lambda r: -r[0])
        return res

    # ---- 2 y 3. posición fina y mezcla de colores ----
    @staticmethod
    def _rejilla(n, q, sub=((0.0, 0.0),), borde=0):
        g = np.arange(-borde, n + borde) + 0.5
        X, Y = np.meshgrid(g, g)
        H = cv2.getPerspectiveTransform(np.float32([[0, 0], [n, 0], [n, n], [0, n]]), np.float32(q)).astype(float)
        mapas = []
        for dx, dy in sub:
            x, y = X + dx, Y + dy
            z = H[2, 0] * x + H[2, 1] * y + H[2, 2]
            mapas.append((((H[0, 0] * x + H[0, 1] * y + H[0, 2]) / z).astype(np.float32),
                          ((H[1, 0] * x + H[1, 1] * y + H[1, 2]) / z).astype(np.float32)))
        return mapas

    def _rasgos(self, suave, n, q):
        """Colores de cada módulo y de sus alrededores: n×n×rasgos (para encajar la posición)."""
        b = 3
        mx, my = self._rejilla(n, q, borde=b)[0]
        z = cv2.remap(suave, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return self._con_posicion([z, cv2.blur(z, (3, 3)), cv2.blur(z, (7, 7))], b)

    @staticmethod
    def _con_posicion(capas, b):
        F = np.concatenate(capas, 2)[b:-b, b:-b]
        g = np.linspace(-1, 1, len(F), dtype=np.float32)
        X, Y = np.meshgrid(g, g)
        return np.concatenate([F, X[..., None], Y[..., None]], 2)

    def _rasgos_lectura(self, img, n, q):
        """Dos juegos de rasgos más completos, para leer. Además del color cuentan cuánto se APARTA
        del color del relieve: en gris un hueco puede ser más claro (abierto) o más oscuro (en
        sombra) que el relieve, y ninguna mezcla simple de colores separa las dos cosas a la vez."""
        d, c = self._est[n]
        b, res = 3, []
        for base in (cv2.cvtColor(img, cv2.COLOR_BGR2Lab), img):
            z = 0
            for mx, my in self._rejilla(n, q, ((-.2, -.2), (.2, -.2), (-.2, .2), (.2, .2)), b):
                z = z + cv2.remap(base, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
            z = z / 4.0
            D = z[b:-b, b:-b]
            e = ((z - D[c & d].mean(0)) / (D[c].std(0) + 1.0)).astype(np.float32)
            e2 = e * e
            res.append(self._con_posicion([e, cv2.blur(e, (3, 3)), cv2.blur(e, (7, 7)), e2, cv2.blur(e2, (3, 3))], b))
        return res

    @staticmethod
    def _ajuste(F, d, c, ridge):
        """Regresión con los módulos conocidos. (R², pesos, media, escala)."""
        X, y = F[c], np.where(d[c], 1.0, -1.0)
        mu, sd = X.mean(0), X.std(0) + 1e-3
        Xn = (X - mu) / sd
        ym = y.mean()
        A = Xn.T @ Xn + ridge * len(y) * np.eye(X.shape[1])
        w = np.linalg.solve(A, Xn.T @ (y - ym))
        r = y - ym - Xn @ w
        return 1.0 - float(r @ r) / float(((y - ym) ** 2).sum()), w, mu, sd

    def _afinar(self, suave, n, q, limite, vueltas=3):
        d, c = self._est[n]
        paso = 0.7 * float(np.hypot(*(q[1] - q[0]))) / n

        mod = paso / 0.7

        def nota(p):
            # La esquina de abajo a la derecha no tiene dibujo conocido: que no se aleje mucho de
            # donde la ponen las otras tres (un código visto desde arriba es casi un cuadrado).
            dv = (p[0] - p[1] + p[2] - p[3]) / mod
            return self._ajuste(self._rasgos(suave, n, p), d, c, 0.02)[0] - 0.004 * float(dv @ dv)
        q, mejor = q.astype(float).copy(), None
        mejor = nota(q)
        # Movimientos del conjunto (correr, girar, escalar) y luego de cada esquina.
        for _ in range(vueltas):
            for nivel in (1.0, 0.5, 0.25, 0.12):
                p = paso * nivel
                cen = q.mean(0)
                rel = q - cen
                perp = rel[:, ::-1] * [-1, 1]
                esc = p / float(np.hypot(*rel[0]))
                dirs = [np.tile([1.0, 0.0], (4, 1)) * p, np.tile([0.0, 1.0], (4, 1)) * p, perp * esc, rel * esc]
                for k in range(4):
                    for e in ([1.0, 0.0], [0.0, 1.0]):
                        m = np.zeros((4, 2))
                        m[k] = np.array(e) * p * 1.5
                        dirs.append(m)
                        m = np.zeros((4, 2))            # un lado entero: perspectiva e inclinación
                        m[k] = m[(k + 1) % 4] = np.array(e) * p
                        dirs.append(m)
                for dd in dirs:
                    for s in (1, -1):
                        v = nota(q + s * dd)
                        while v > mejor + 1e-4:
                            mejor, q = v, q + s * dd
                            v = nota(q + s * dd)
                if time.perf_counter() > limite:
                    return mejor, q
        return mejor, q

    # ---- 4. leer ----
    def _decodificar(self, P):
        """P: n×n, positivo = relieve. Devuelve el texto o None."""
        B = P > 0
        k = 6
        lado = (len(B) + 8) * k
        im = np.full((lado, lado), 255, np.uint8)
        im[4 * k:-4 * k, 4 * k:-4 * k] = np.where(np.kron(B, np.ones((k, k), bool)), 0, 255)
        n = len(B) * k
        pts = np.float32([[[4 * k, 4 * k], [4 * k + n, 4 * k], [4 * k + n, 4 * k + n], [4 * k, 4 * k + n]]])
        nivel = cv2.utils.logging.getLogLevel()
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_SILENT)   # un código mal leído no es un error
        try:
            t = self._cv.decode(im, pts)[0]
        except cv2.error:
            return None
        finally:
            cv2.utils.logging.setLogLevel(nivel)
        t = (t or "").strip()
        return t if len(t) >= 4 and t.isascii() and t.isprintable() else None

    def _puntuar(self, img, suave, n, q):
        """(texto | None, puntuación de cada módulo)."""
        d, c = self._est[n]
        total, k = 0, 0
        for F in self._rasgos_lectura(img, n, q):
            for ridge in (0.003, 0.02, 0.1):
                _r2, w, mu, sd = self._ajuste(F, d, c, ridge)
                P = ((F - mu) / sd) @ w
                corte = 0.5 * (P[c & d].mean() + P[c & ~d].mean())
                P = np.where(c, np.where(d, 1.0, -1.0), np.clip((P - corte) * 2.0, -1.5, 1.5))
                t = self._decodificar(P)
                if t:
                    return t, P
                total, k = total + P, k + 1
        P = total / k
        return self._decodificar(P), P

    def _leer_en(self, img, suave, n, q):
        """Lee en esa posición y, si no, moviendo un poco la esquina sin dibujo conocido."""
        texto, P = self._puntuar(img, suave, n, q)
        if texto is None and self.calidad >= 0.6:
            m = float(np.hypot(*(q[1] - q[0]))) / n
            u, v = (q[1] - q[0]) / n, (q[3] - q[0]) / n
            for r in (0.6, 1.2):
                for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                    q2 = q.copy()
                    q2[2] = q[2] + r * (a * u + b * v)
                    texto, P2 = self._puntuar(img, suave, n, q2)
                    if texto:
                        return texto, P2, q2
        return texto, P, q

    def leer(self, img, modulo_px=None, presupuesto_ms=None, giros=(0,)):
        """'giros': cuartos de vuelta en que puede venir el código."""
        t0 = time.perf_counter()
        limite = t0 + (presupuesto_ms or 600) / 1000.0
        self.calidad, self.esquinas = 0.0, None
        if img is None or img.ndim != 3 or min(img.shape[:2]) < 40:
            return None, None
        lado = min(img.shape[:2])
        if modulo_px is None:
            modulo_px = (lado / 62.0, lado / 24.0)
        a, b = modulo_px if isinstance(modulo_px, (tuple, list)) else (0.85 * modulo_px, 1.2 * modulo_px)
        a, b = max(1.6, float(a)), max(1.8, float(b))
        cand = []
        self._fallos += 1
        if self._fallos % 4 == 0:                       # cuatro intentos ahí sin leer: quizá encajó mal
            self._ultimo, self._suma = None, None
        if self._ultimo is not None:                    # la placa suele seguir donde estaba
            cand = [(9.0, self._ultimo[1], self._ultimo[0])]
        intentos = 0
        for ronda in range(2):
            for _v, n, q in cand[:3]:
                m = float(np.hypot(*(q[1] - q[0]))) / n
                suave = cv2.GaussianBlur(img, (0, 0), max(0.3, 0.22 * m)).astype(np.float32)
                cal, q = self._afinar(suave, n, q, limite if intentos else limite + 0.15, 1 if ronda == 0 else 3)
                intentos += 1
                if cal > self.calidad:
                    self.calidad, self.esquinas, self.n = cal, q, n
                if cal < self.CALIDAD_MIN:
                    continue
                texto, P, q = self._leer_en(img, suave, n, q)
                if texto is None:                       # 5. promedio de varias imágenes
                    if self._suma is not None and self._suma.shape == P.shape and self._ultimo is not None:
                        self._suma, self._cuantas = 0.85 * self._suma + P, self._cuantas + 1
                        texto = self._decodificar(self._suma)
                    else:
                        self._suma, self._cuantas = P.copy(), 1
                if cal >= 0.45:
                    self._ultimo = (q, n)
                if texto:
                    self._ultimo, self._fallos = (q, n), 0
                    self.calidad, self.esquinas, self.n = cal, q, n
                    return texto, q
            if ronda or (self._ultimo is not None and self.calidad >= 0.6):
                break
            if cand:                                    # ya no está donde estaba
                self._ultimo, self._suma = None, None
            pasos = max(1, int(math.ceil(math.log(b / a) / math.log(1.09)))) if b > a else 1
            modulos = [a * (b / a) ** (i / pasos) for i in range(pasos + 1)]
            orden = sorted(range(len(modulos)), key=lambda i: (i % 3, i))      # de salto en salto: cubre antes
            angulos = [90 * g + d for g in giros for d in (0, -4, 4, -8, 8)]
            cand = self._buscar(img, [modulos[i] for i in orden], VERSIONES, angulos, limite)
            if not cand:
                break
        if self.calidad < self.CALIDAD_MIN:
            self.esquinas = None
        return None, self.esquinas
