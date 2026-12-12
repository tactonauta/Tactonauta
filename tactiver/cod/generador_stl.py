"""Generador de placas táctiles STL para la Fase 1.

Este módulo reemplaza a la implementación anterior del generador STL y
convierte el Bloque 3 en la fuente de verdad del proyecto, manteniendo la
compatibilidad con la API y con el flujo de segmentación existente.

Geometría: numpy + numpy-stl, sin kernel CAD.
-----------------------------------------------
Hasta esta versión, la geometría se construía con `cadquery` (un kernel CAD
paramétrico completo sobre OpenCascade/OCCT), pensado para modelado con
booleanos topológicos reales, fillets, cortes, etc. Acá nunca se usó nada de
eso: todo lo que se dibuja son cajas, cilindros y esferas simples que se
tocan o se superponen levemente entre sí y con la placa base — que es todo
lo que necesita un slicer de impresión 3D para fusionarlas al cortar por
capas; no hace falta que el STL sea un único sólido topológicamente cerrado.

Usar un kernel CAD completo para esto resultó ser, medido en producción, la
causa de que Render matara el contenedor por falta de memoria (evento "Out
of Memory" confirmado) al generar una placa con títulos y varias series:
picos de ~1.3-1.7GB de RAM y hasta 100s. El mismo modelo construido a mano
como arreglos de triángulos (numpy) y escrito con `numpy-stl` midió <50MB de
pico y ~2s — la sobrecarga era enteramente del kernel CAD, no de la
geometría en sí.

Higiene de la malla
-------------------
Aunque el STL no necesite ser un único sólido, Bambu Studio sí revisa cada
pieza al importarlo: si encuentra cáscaras abiertas, triángulos de área
cero o caras/aristas exactamente coincidentes entre piezas, corre su
reparación automática, que con miles de piezas superpuestas puede deformar
el modelo (la placa se veía "pandeada" antes de laminar). Por eso:
  - cada primitiva es una malla cerrada y sin triángulos degenerados (las
    esferas tenían los dos polos abiertos);
  - en una línea continua, la unión entre dos tramos lleva UNA sola tapa
    redonda (antes había dos cilindros idénticos superpuestos), y lo mismo
    en la esquina donde se juntan los dos ejes;
  - los módulos vecinos del QR se superponen apenas en vez de compartir
    caras exactas;
  - los vértices de los cilindros no caen justo sobre las esquinas de la
    caja del tramo (aristas coincidentes en tramos horizontales/verticales);
  - al guardar se descarta cualquier triángulo de área cero que quede.
"""
import qrcode
from qrcode.constants import ERROR_CORRECT_H
import copy
import math
import re
from math import atan2, degrees, hypot

import numpy as np
from stl import mesh

# Tabla y medidas Braille: una sola fuente para todo el proyecto (braille.py,
# el módulo "braille2" adaptado). Incluye el signo de mayúscula, las letras
# propias del español (á, é, í, ó, ú, ü, ñ) y el reemplazo de etiquetas
# largas por identificadores (A, B, C...) explicados en la leyenda.
from braille import (BRAILLE, CELDA_PITCH, DIAM_PUNTO_BRAILLE, ESPACIADO_BRAILLE,
                     Abreviador, ancho_braille, partir_en_renglones, texto_a_celdas)

# =============================================================================
# CONSTANTES
# =============================================================================
BASE_THICKNESS = 1.5
CLEARANCE_BRAILLE = 9.5
RELIEVE_EJE = 1.0
RELIEVE_LINEA = 1.1
DIAM_LINEA = 2.0
# QR en relieve (esquina superior izquierda): identifica la lámina con el
# CÓDIGO de sus datos ("54D7E01D5C"), no con el enlace completo: el modo
# exploración de Puntito y Hand_Tracking (Modulo_Exploracion_Graficas_
# optimizado, "qr_url_base") lo completan solos con la dirección del servidor
# (api.py, /q/<código>). Con el enlace (~45 caracteres) el QR tenía 25x25
# módulos de 1 mm: desde la altura de la bandeja la cámara del módulo veía
# menos de 2,5 px por módulo y casi nunca lo leía (métricas del 8 nov: 0 %,
# 24 % y 0 %). El código entra en la versión 1 del QR (21x21) aun con la
# corrección de errores máxima (H, 30 %: aguanta manchas o módulos mal
# impresos), y a QR_LADO = 30 mm cada módulo mide 1,43 mm.
# Prueba simulada a 40 cm (webcam de 70°): con la cámara de 1280 px que el
# módulo usa para el QR da 3,3 px por módulo y se lee siempre si los módulos
# tienen contraste (pintados); el relieve blanco sobre blanco no se lee a
# ningún tamaño. Con 640 px no alcanza: ver el código grande de atrás.
QR_LADO = 30.0
QR_ALTURA = 1.6
# Módulos de borde dentro del QR. Es 0 porque la "zona de silencio" que
# exige el estándar ya la da la placa lisa alrededor (MARGEN_PLACA hacia los
# bordes y CLEARANCE_BRAILLE hacia la leyenda y el gráfico, ambos más que
# 4 módulos): dibujarla adentro solo agrandaría el QR.
QR_MARGEN = 0
QR_ERROR_CORRECTION = ERROR_CORRECT_H
# Cada módulo del QR se agranda esto (mm) en la malla, así dos módulos
# vecinos se superponen apenas en vez de compartir caras exactas
# (geometría no-manifold que Bambu Studio intenta "reparar"). No cambia la
# lectura del código: es una centésima de milímetro.
QR_SOLAPE_LATERAL = 0.02
# Una fila de texto Braille ocupa esto de alto (dos filas de puntos + su
# diámetro), y la separación de BANA entre elementos Braille no relacionados
# es CLEARANCE_BRAILLE. Se usan para reservar espacio para títulos.
ALTURA_FILA_BRAILLE = ESPACIADO_BRAILLE * 2 + DIAM_PUNTO_BRAILLE
# Distancia entre renglones seguidos de un mismo bloque de texto (títulos
# apilados, renglones de la leyenda): el interlineado Braille habitual.
INTERLINEA_BRAILLE = 10.0

# Patrón "rayado" (serie 2): largo del tramo dibujado y del hueco, en mm.
RAYA_LARGO = 6.0
RAYA_HUECO = 3.5

# Patrón "punteado" (serie 3): separación mínima entre bultos, en mm, para
# que no se junten hasta parecer una línea continua otra vez.
PUNTEADO_ESPACIADO = 5.0

# Patrón "celdas" (curva principal): una cadena CONTINUA de celdas largas,
# anchas y altas, unidas por un cuello corto, angosto y más bajo. Al tacto
# es una sola línea que no se corta, pero con un ritmo (celda-muesca-celda)
# que la distingue de los ejes, que son lisos y más bajos.
CELDA_LARGO = 5.0            # mm de cada celda
CUELLO_LARGO = 2.0           # mm del cuello que queda a la vista entre dos celdas
CUELLO_DIAMETRO = 1.0        # mm (la celda usa el diámetro del estilo)
CUELLO_ALTURA = 1.0          # mm sobre la placa (la celda usa la altura del estilo)

# Resolución de las mallas generadas a mano (nº de caras). Antes esto lo
# decidía automáticamente el teselado de OCCT; acá se elige directamente, sin
# depender de una "tolerancia" indirecta. 8x12 y 16 lados ya son más finos de
# lo que una impresora FDM de escritorio puede resolver físicamente.
ESFERA_LAT = 8
ESFERA_LON = 12
CILINDRO_LADOS = 16

# Cuánto se hunde cada pieza en relieve dentro de la placa/pieza vecina (mm).
# Sin un kernel CAD que suelde topológicamente las piezas, dos superficies
# que solo se TOCAN (sin superponerse) dependen de que el slicer las una
# bien al cortar por capas — la mayoría lo hace, pero garantizar una pequeña
# superposición real elimina cualquier duda, sin cambiar el relieve visible
# (se resta del punto de partida y se suma a la altura, así que lo que
# sobresale por encima de la superficie mide exactamente lo mismo).
SOLAPE = 0.15

# ============================================================
# GENERADORES DE MALLA (numpy puro, sin kernel CAD)
# ============================================================
# Cada función devuelve un arreglo numpy (n_triángulos, 3, 3): n triángulos,
# 3 vértices por triángulo, 3 coordenadas (x, y, z) por vértice. Los
# devanados (orden de los vértices) están verificados a mano para que la
# normal de cada cara apunte hacia afuera de la pieza.

def _malla_caja(ancho, profundidad, altura, cx=0.0, cy=0.0, z0=0.0):
    """Una caja rectangular como 12 triángulos.

    Equivale a lo que antes hacía
    `cq.Workplane("XY").workplane(offset=z0).center(cx, cy)
       .box(ancho, profundidad, altura, centered=(True, True, False))`.
    """
    x0, x1 = cx - ancho / 2.0, cx + ancho / 2.0
    y0, y1 = cy - profundidad / 2.0, cy + profundidad / 2.0
    z1 = z0 + altura
    v = np.array([
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),  # 0-3: abajo
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),  # 4-7: arriba
    ])
    caras = (
        (0, 2, 1), (0, 3, 2),  # abajo    (normal -Z)
        (4, 5, 6), (4, 6, 7),  # arriba   (normal +Z)
        (0, 1, 5), (0, 5, 4),  # frente   (normal -Y)
        (1, 2, 6), (1, 6, 5),  # derecha  (normal +X)
        (2, 3, 7), (2, 7, 6),  # atrás    (normal +Y)
        (3, 0, 4), (3, 4, 7),  # izquierda(normal -X)
    )
    return v[np.array(caras)]


def lado_qr(contenido, lado=QR_LADO):
    """Lado (mm) del QR en relieve: siempre QR_LADO (el módulo se ajusta)."""
    return float(lado) if _crear_matriz_qr(contenido) else 0.0


def agregar_qr(piezas, url, x0, y0, lado=QR_LADO, altura=QR_ALTURA):
    """Agrega un QR cuadrado en relieve a la lista de primitivas.

    x0, y0 corresponden a la esquina inferior izquierda del QR, y cada
    módulo mide `modulo` mm de lado (ver lado_qr).
    El QR se genera como una matriz de pequeños cuadrados en relieve.
    """
    matriz = _crear_matriz_qr(url)

    n = len(matriz)

    if n == 0:
        return None

    modulo = lado / n

    for fila, fila_qr in enumerate(matriz):
        for columna, activo in enumerate(fila_qr):
            if not activo:
                continue

            cx = x0 + (columna + 0.5) * modulo
            cy = y0 + (n - fila - 0.5) * modulo

            piezas.append({
                "t": "q",
                "x": float(cx),
                "y": float(cy),
                "d": float(modulo),
                "h": float(altura),
            })

    return {
        "x": float(x0),
        "y": float(y0),
        "lado": float(lado),
        "modulo": float(modulo),
        "filas": n,
        "url": url,
    }


def _crear_matriz_qr(url):
    """Genera la matriz binaria del QR.

    El QR contiene únicamente el enlace corto a los datos de la lámina
    (api.py, /q/<token>), no los datos mismos: no entrarían en un QR que se
    pueda imprimir en relieve.
    """
    qr = qrcode.QRCode(
        version=None,
        error_correction=QR_ERROR_CORRECTION,
        box_size=1,
        border=QR_MARGEN,
    )

    qr.add_data(url)
    qr.make(fit=True)

    return qr.get_matrix()


def _malla_prisma(poligono, altura, z0=0.0):
    """Un polígono CONVEXO (vértices en sentido antihorario, en mm) extruido
    `altura` mm hacia arriba desde z0: la placa base con una esquina
    recortada. Tapas en abanico y una pared por lado, con el mismo sentido
    de vértices que `_malla_caja` (normales hacia afuera)."""
    z1 = z0 + altura
    abajo = [(x, y, z0) for x, y in poligono]
    arriba = [(x, y, z1) for x, y in poligono]
    tris = []
    for i in range(1, len(poligono) - 1):
        tris.append((arriba[0], arriba[i], arriba[i + 1]))      # tapa de arriba (+Z)
        tris.append((abajo[0], abajo[i + 1], abajo[i]))         # tapa de abajo (-Z)
    for i in range(len(poligono)):
        j = (i + 1) % len(poligono)
        tris.append((abajo[i], abajo[j], arriba[j]))            # pared
        tris.append((abajo[i], arriba[j], arriba[i]))
    return np.array(tris, dtype=float)


def contorno_placa(ancho, alto, chaflan, radio=0.0):
    """Contorno de la placa (antihorario): un rectángulo al que le falta un
    triángulo de `chaflan` mm de lado en la esquina SUPERIOR DERECHA. Esa
    esquina cortada permite orientar la lámina al tacto (saber cuál es el
    "arriba") antes de empezar a leerla.

    `radio` (mm): cada esquina, también las dos del recorte, se redondea
    hacia adentro con ese radio. La placa sigue midiendo `ancho` x `alto`."""
    if chaflan <= 0:
        vertices = [(0.0, 0.0), (ancho, 0.0), (ancho, alto), (0.0, alto)]
    else:
        vertices = [(0.0, 0.0), (ancho, 0.0), (ancho, alto - chaflan), (ancho - chaflan, alto), (0.0, alto)]
    return _redondear_esquinas(vertices, radio)


# Lados de arco por cada 90° de giro de una esquina redondeada.
ESQUINA_LADOS_90 = 8


def _redondear_esquinas(vertices, radio):
    """Cambia cada vértice de un polígono CONVEXO antihorario por un arco de
    `radio` mm tangente a sus dos lados. El arco queda dentro del polígono
    original (no lo agranda) y el resultado sigue siendo convexo, como lo
    necesita `_malla_prisma`."""
    if radio <= 0:
        return list(vertices)
    n = len(vertices)
    contorno = []
    for i in range(n):
        p = np.array(vertices[i], dtype=float)
        hacia_a = np.array(vertices[i - 1], dtype=float) - p
        hacia_b = np.array(vertices[(i + 1) % n], dtype=float) - p
        la, lb = np.linalg.norm(hacia_a), np.linalg.norm(hacia_b)
        u, v = hacia_a / la, hacia_b / lb
        angulo = math.acos(float(np.clip(np.dot(u, v), -1.0, 1.0)))   # ángulo interior
        # distancia del vértice a los puntos de tangencia; sin pasar de la
        # mitad de cada lado (un lado corto achica el radio de esa esquina)
        t = min(radio / math.tan(angulo / 2), la / 2, lb / 2)
        r = t * math.tan(angulo / 2)
        bisectriz = (u + v) / np.linalg.norm(u + v)
        centro = p + bisectriz * (r / math.sin(angulo / 2))
        a1 = math.atan2(*(p + u * t - centro)[::-1])
        a2 = math.atan2(*(p + v * t - centro)[::-1])
        giro = (a2 - a1) % (2 * math.pi)          # antihorario, como el polígono
        lados = max(2, math.ceil(ESQUINA_LADOS_90 * giro / (math.pi / 2)))
        for k in range(lados + 1):
            a = a1 + giro * k / lados
            contorno.append((float(centro[0] + r * math.cos(a)), float(centro[1] + r * math.sin(a))))
    return contorno


def _malla_cilindro(radio, altura, cx=0.0, cy=0.0, z0=0.0, lados=CILINDRO_LADOS):
    """Un cilindro (círculo extruido) aproximado por un prisma de `lados`
    caras, con sus dos tapas.

    Equivale a lo que antes hacía
    `cq.Workplane("XY").workplane(offset=z0).center(cx, cy)
       .circle(radio).extrude(altura)`.

    Los vértices arrancan medio paso girados (no en 0°, 90°, 180°...): si no,
    en un tramo horizontal o vertical (los ejes, las muestras de la leyenda)
    dos vértices del cilindro caen exactamente sobre las esquinas de la caja
    del tramo y comparten con ella una arista vertical entera.
    """
    angulos = np.linspace(0, 2 * np.pi, lados, endpoint=False) + np.pi / lados
    anillo_x = cx + radio * np.cos(angulos)
    anillo_y = cy + radio * np.sin(angulos)
    z1 = z0 + altura

    tris = []
    for i in range(lados):
        j = (i + 1) % lados
        p0b, p1b = (anillo_x[i], anillo_y[i], z0), (anillo_x[j], anillo_y[j], z0)
        p0t, p1t = (anillo_x[i], anillo_y[i], z1), (anillo_x[j], anillo_y[j], z1)
        tris.append(((cx, cy, z0), p1b, p0b))   # tapa de abajo (-Z)
        tris.append(((cx, cy, z1), p0t, p1t))   # tapa de arriba (+Z)
        tris.append((p0b, p1b, p1t))            # pared (normal radial saliente)
        tris.append((p0b, p1t, p0t))
    return np.array(tris)


def _malla_esfera(radio, cx=0.0, cy=0.0, cz=0.0, lat=ESFERA_LAT, lon=ESFERA_LON):
    """Una esfera aproximada por una grilla latitud/longitud (malla UV
    estándar).

    Equivale a lo que antes hacía
    `cq.Workplane("XY").workplane(offset=cz).center(cx, cy).sphere(radio)`
    (acá `cz` ya es la coordenada Z absoluta del centro).

    En las filas de los polos cada cuadrilátero de la grilla se reduce a un
    triángulo, porque sus dos vértices del polo son el mismo punto:
      - fila del polo norte (i == 0): p00 == p01, vale (p00, p10, p11);
      - fila del polo sur (i == lat-1): p10 == p11, vale (p00, p11, p01).
    (Antes estas dos condiciones estaban al revés: se descartaba justo el
    triángulo válido y se guardaba el de área cero, así que cada punto
    Braille quedaba con un agujero arriba y otro abajo.)

    Los vértices se calculan UNA vez y se reutilizan: los polos son puntos
    exactos y la costura (φ = 360°) toma los mismos vértices que φ = 0°.
    Calcularlos de nuevo con sin/cos no sirve, porque sin(π) y sin(2π) no
    dan 0 exacto en coma flotante y quedan rendijas de ~1e-16 mm que el
    chequeo exacto de Bambu Studio cuenta como aristas abiertas.
    """
    norte = (cx, cy, cz + radio)
    sur = (cx, cy, cz - radio)
    anillos = []   # anillos intermedios i = 1 .. lat-1
    for i in range(1, lat):
        theta = math.pi * i / lat
        s, c = math.sin(theta), math.cos(theta)
        anillos.append([
            (cx + radio * s * math.cos(2 * math.pi * j / lon),
             cy + radio * s * math.sin(2 * math.pi * j / lon),
             cz + radio * c)
            for j in range(lon)
        ])

    def punto(i, j):
        if i == 0:
            return norte
        if i == lat:
            return sur
        return anillos[i - 1][j % lon]

    tris = []
    for i in range(lat):
        for j in range(lon):
            p00, p01 = punto(i, j), punto(i, j + 1)
            p10, p11 = punto(i + 1, j), punto(i + 1, j + 1)
            if i != lat - 1:
                tris.append((p00, p10, p11))
            if i != 0:
                tris.append((p00, p11, p01))
    return np.array(tris)


def _rotar_z(triangulos, angulo_grados):
    """Rota una malla alrededor del eje Z que pasa por el origen."""
    if triangulos.size == 0:
        return triangulos
    ang = math.radians(angulo_grados)
    c, s = math.cos(ang), math.sin(ang)
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    forma = triangulos.shape
    return (triangulos.reshape(-1, 3) @ rot.T).reshape(forma)


def _trasladar(triangulos, dx, dy, dz):
    """Traslada una malla."""
    if triangulos.size == 0:
        return triangulos
    return triangulos + np.array([dx, dy, dz])


def _quitar_degenerados(triangulos):
    """Descarta los triángulos de área cero (medida ya en float32, que es la
    precisión con que se escribe el STL). No aportan nada a la forma, dejan
    una normal NaN en el archivo y Bambu Studio los cuenta como errores."""
    v = np.asarray(triangulos, dtype=np.float32).astype(np.float64)
    areas = np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
    validos = areas > 1e-12
    descartados = int((~validos).sum())
    if descartados:
        print(f"[STL] Se descartaron {descartados} triángulos de área cero.", flush=True)
    return np.asarray(triangulos)[validos]


def _guardar_stl(triangulos, archivo_salida):
    """Escribe una malla (arreglo N×3×3) a un archivo STL binario."""
    triangulos = _quitar_degenerados(triangulos)
    m = mesh.Mesh(np.zeros(triangulos.shape[0], dtype=mesh.Mesh.dtype))
    m.vectors[:] = triangulos
    m.update_normals()
    m.save(archivo_salida)
    return m


def agregar_punto_braille(piezas, cx, cy):
    """Agrega un punto Braille (una esfera en relieve) a la lista `piezas`.

    No se combina con nada todavía: las piezas se acumulan y se concatenan
    con la placa base de una sola vez al final (ver `_ensamblar`). La esfera
    nace centrada exactamente en la superficie de la placa (mitad adentro,
    mitad afuera), así que ya queda bien anclada sin necesitar ningún
    boolean.

    Lo que se agrega es la descripción de la pieza (una "primitiva"), no su
    malla: la malla se arma recién al exportar (`_malla_de`). Así la misma
    distribución sirve para la vista previa de la lámina sin el costo de
    triangular todo.
    """
    piezas.append({"t": "p", "x": float(cx), "y": float(cy)})


def agregar_caracter_braille(piezas, caracter, cx, cy):
    posiciones = {
        1: (-ESPACIADO_BRAILLE / 2, ESPACIADO_BRAILLE),
        2: (-ESPACIADO_BRAILLE / 2, 0),
        3: (-ESPACIADO_BRAILLE / 2, -ESPACIADO_BRAILLE),
        4: (ESPACIADO_BRAILLE / 2, ESPACIADO_BRAILLE),
        5: (ESPACIADO_BRAILLE / 2, 0),
        6: (ESPACIADO_BRAILLE / 2, -ESPACIADO_BRAILLE),
    }
    for p in BRAILLE.get(str(caracter).lower(), []):
        dx, dy = posiciones[p]
        agregar_punto_braille(piezas, cx + dx, cy + dy)


def _decimales_necesarios(valores, max_decimales=3):
    """Cuántos decimales hacen falta para que los valores de un eje (sus
    marcas/ticks) se distingan entre sí al redondear, sin pasarse de
    `max_decimales`.

    Reemplaza el `round()` a entero que antes se aplicaba siempre: con un eje
    0.0-1.0 (accuracy, loss, probabilidad — habitual en papers) cinco marcas
    equiespaciadas redondeaban a "0, 0, 0, 1, 1", es decir, dos valores
    Braille repetidos para cinco marcas físicas distintas.
    """
    if len(valores) < 2:
        return 0
    for nd in range(max_decimales + 1):
        redondeados = {round(v, nd) for v in valores}
        if len(redondeados) == len(valores):
            return nd
    return max_decimales


def _formatear_valor_braille(valor, decimales):
    """(es_negativo, dígitos_enteros, dígitos_decimales) para dibujar `valor`
    redondeado a `decimales` cifras decimales."""
    valor_r = round(float(valor), decimales)
    es_negativo = valor_r < 0
    valor_abs = abs(valor_r)
    if decimales <= 0:
        return es_negativo, str(int(round(valor_abs))), ""
    texto = f"{valor_abs:.{decimales}f}"
    entero, _, frac = texto.partition(".")
    return es_negativo, entero, frac


def _valores_reales_eje(etiquetas, minimo, valor_min, valor_max, tolerancia=0.15):
    """Valores de eje realmente leídos por OCR (los que el segmentador
    reporta en "textos.etiquetas_eje_x/y"), en vez de inventar marcas
    equiespaciadas. Descarta duplicados y cualquier lectura muy fuera del
    dominio calibrado [valor_min, valor_max]: esas son justo las que
    ajustar_lineal_robusto() del segmentador ya identificó como probable
    error de OCR y excluyó de la calibración, así que tampoco deberían
    terminar impresas en la placa.

    Devuelve una lista ordenada y sin duplicados, o [] si hay menos de
    `minimo` valores utilizables (el llamador debe usar un respaldo).
    """
    margen = tolerancia * ((valor_max - valor_min) or 1.0)
    vistos = set()
    valores = []
    for e in etiquetas or []:
        valor = e.get("valor")
        if valor is None or not math.isfinite(valor):
            continue
        if valor < valor_min - margen or valor > valor_max + margen:
            continue
        clave = round(float(valor), 6)
        if clave in vistos:
            continue
        vistos.add(clave)
        valores.append(float(valor))
    if len(valores) < minimo:
        return []
    valores.sort()
    return valores


def agregar_segmento_relieve(piezas, p0, p1, diametro, altura, tapa_inicio=True):
    """Agrega un tramo recto en relieve, con extremos redondeados, a la
    lista `piezas`.

    Arrancan `SOLAPE` mm por debajo de la superficie de la placa (en vez de
    justo en el borde) para garantizar una superposición real: sin un
    kernel CAD que suelde topológicamente las piezas, dos superficies que
    solo se tocan dependen de que el slicer las una bien al cortar por
    capas. La altura visible por encima de la superficie no cambia.

    `tapa_inicio=False`: el tramo continúa a otro que ya terminó en `p0` con
    su tapa redonda (mismo diámetro y altura); repetirla sería un cilindro
    idéntico encima del otro, con todas sus caras coincidentes.

    Devuelve True si el tramo se agregó (False si era de largo cero).
    """
    x0 = float(p0[0])
    y0 = float(p0[1])
    x1 = float(p1[0])
    y1 = float(p1[1])

    dx = x1 - x0
    dy = y1 - y0

    largo = hypot(dx, dy)

    if largo < 1e-6:
        return False

    piezas.append({"t": "s", "a": (x0, y0), "b": (x1, y1),
                   "d": float(diametro), "h": float(altura), "c0": bool(tapa_inicio)})
    return True


def _malla_segmento(p0, p1, diametro, altura, tapa_inicio=True):
    """Malla de un tramo en relieve: el cuerpo, la tapa redonda del final y
    (salvo que otro tramo ya la ponga) la del principio."""
    x0, y0 = p0
    x1, y1 = p1
    largo = hypot(x1 - x0, y1 - y0)
    angulo = degrees(atan2(y1 - y0, x1 - x0))

    mx = (x0 + x1) / 2
    my = (y0 + y1) / 2

    z0 = BASE_THICKNESS - SOLAPE
    altura_real = float(altura) + SOLAPE
    radio = float(diametro) / 2

    cuerpo_local = _malla_caja(largo, float(diametro), altura_real, cx=0.0, cy=0.0, z0=0.0)
    partes = [_trasladar(_rotar_z(cuerpo_local, angulo), mx, my, z0),
              _malla_cilindro(radio, altura_real, cx=x1, cy=y1, z0=z0)]
    if tapa_inicio:
        partes.append(_malla_cilindro(radio, altura_real, cx=x0, cy=y0, z0=z0))
    return np.concatenate(partes, axis=0)


def _agregar_cadena(piezas, tramos, diametro, altura, tapa_inicio=True):
    """Agrega tramos rectos [(p0, p1), ...] del mismo diámetro y altura. Un
    tramo que empieza donde terminó el anterior no repite la tapa redonda
    de la unión (ver `agregar_segmento_relieve`); uno que empieza en otro
    lado (después del hueco de una raya) sí la lleva. `tapa_inicio` vale
    para el primer tramo de todos."""
    ultimo = None
    for a, b in tramos:
        if ultimo is None:
            tapa = tapa_inicio
        else:
            tapa = hypot(a[0] - ultimo[0], a[1] - ultimo[1]) > 1e-6
        if agregar_segmento_relieve(piezas, a, b, diametro, altura, tapa_inicio=tapa):
            ultimo = b


def agregar_barra(piezas, x0, y0, x1, y1, estilo):
    """Una barra en relieve entre (x0, y0) y (x1, y1), mm, con la textura de
    su serie (ver _ESTILOS_BARRA): 0 rellena, 1 solo el contorno, 2 con
    puntos sobre una base baja."""
    x0, x1 = sorted((float(x0), float(x1)))
    y0, y1 = sorted((float(y0), float(y1)))
    if x1 - x0 < 0.2 or y1 - y0 < 0.2:
        return
    estilo = estilo % len(_ESTILOS_BARRA)
    if estilo == 1 and x1 - x0 > 3 * BARRA_PARED and y1 - y0 > 3 * BARRA_PARED:
        p = BARRA_PARED
        for a in ((x0, y0, x1, y0 + p), (x0, y1 - p, x1, y1), (x0, y0 + p, x0 + p, y1 - p),
                  (x1 - p, y0 + p, x1, y1 - p)):
            piezas.append({"t": "r", "x0": a[0], "y0": a[1], "x1": a[2], "y1": a[3], "h": BARRA_RELIEVE})
        return
    if estilo == 2:
        piezas.append({"t": "r", "x0": x0, "y0": y0, "x1": x1, "y1": y1, "h": BARRA_BASE_PUNTOS})
        margen = BARRA_PUNTO_DIAM / 2 + 0.4
        nx = max(1, int((x1 - x0 - 2 * margen) // BARRA_PUNTO_PASO) + 1)
        ny = max(1, int((y1 - y0 - 2 * margen) // BARRA_PUNTO_PASO) + 1)
        ox = (x0 + x1) / 2 - (nx - 1) * BARRA_PUNTO_PASO / 2
        oy = (y0 + y1) / 2 - (ny - 1) * BARRA_PUNTO_PASO / 2
        if y1 - y0 >= BARRA_PUNTO_DIAM:
            for i in range(nx):
                for j in range(ny):
                    agregar_punto_relieve(piezas, (ox + i * BARRA_PUNTO_PASO, oy + j * BARRA_PUNTO_PASO),
                                          BARRA_PUNTO_DIAM, BARRA_RELIEVE)
        return
    piezas.append({"t": "r", "x0": x0, "y0": y0, "x1": x1, "y1": y1, "h": BARRA_RELIEVE})


def _marcas_redondas(lo, hi, n=5):
    """Marcas "redondas" (0, 5, 10...) entre lo y hi, para un eje sin números leídos."""
    if hi <= lo:
        return [lo]
    paso = (hi - lo) / max(1, n - 1)
    potencia = 10 ** math.floor(math.log10(paso))
    paso = min((m * potencia for m in (1, 2, 2.5, 5, 10) if m * potencia >= paso), default=paso)
    inicio = math.ceil(lo / paso) * paso
    return [round(inicio + k * paso, 10) for k in range(int((hi - inicio) / paso + 1e-9) + 1)]


def agregar_punto_relieve(piezas, punto, diametro, altura):
    """Un bulto redondo aislado en el punto dado (usado por el patrón
    "punteado" para distinguir una tercera serie al tacto). Ver `SOLAPE`
    en `agregar_segmento_relieve`."""
    x, y = float(punto[0]), float(punto[1])
    piezas.append({"t": "b", "x": x, "y": y, "d": float(diametro), "h": float(altura)})


def _malla_de(pieza):
    """Malla de una primitiva (ver agregar_punto_braille); una malla ya
    armada pasa tal cual."""
    if not isinstance(pieza, dict):
        return pieza

    if pieza["t"] == "p":
        return _malla_esfera(
            DIAM_PUNTO_BRAILLE / 2,
            cx=pieza["x"],
            cy=pieza["y"],
            cz=BASE_THICKNESS + 0.8 - DIAM_PUNTO_BRAILLE / 2
        )

    if pieza["t"] == "s":
        return _malla_segmento(
            pieza["a"],
            pieza["b"],
            pieza["d"],
            pieza["h"],
            pieza.get("c0", True)
        )

    if pieza["t"] == "r":
        return _malla_caja(
            pieza["x1"] - pieza["x0"],
            pieza["y1"] - pieza["y0"],
            pieza["h"] + SOLAPE,
            cx=(pieza["x0"] + pieza["x1"]) / 2,
            cy=(pieza["y0"] + pieza["y1"]) / 2,
            z0=BASE_THICKNESS - SOLAPE
        )

    if pieza["t"] == "q":
        return _malla_caja(
            pieza["d"] + QR_SOLAPE_LATERAL,
            pieza["d"] + QR_SOLAPE_LATERAL,
            pieza["h"] + SOLAPE,
            cx=pieza["x"],
            cy=pieza["y"],
            z0=BASE_THICKNESS - SOLAPE
        )

    return _malla_cilindro(
        pieza["d"] / 2,
        pieza["h"] + SOLAPE,
        cx=pieza["x"],
        cy=pieza["y"],
        z0=BASE_THICKNESS - SOLAPE
    )


def _primitiva_json(pieza):
    """Primitiva para la vista previa del navegador (mm, 2 decimales)."""
    r = lambda v: round(float(v), 2)

    if pieza["t"] == "s":
        return {
            "t": "s",
            "a": [r(pieza["a"][0]), r(pieza["a"][1])],
            "b": [r(pieza["b"][0]), r(pieza["b"][1])],
            "d": r(pieza["d"])
        }

    if pieza["t"] == "b":
        return {
            "t": "b",
            "x": r(pieza["x"]),
            "y": r(pieza["y"]),
            "d": r(pieza["d"])
        }

    if pieza["t"] == "r":
        return {"t": "r", "x0": r(pieza["x0"]), "y0": r(pieza["y0"]),
                "x1": r(pieza["x1"]), "y1": r(pieza["y1"]), "h": r(pieza["h"])}

    if pieza["t"] == "q":
        return {
            "t": "q",
            "x": r(pieza["x"]),
            "y": r(pieza["y"]),
            "d": r(pieza["d"]),
            "h": r(pieza["h"])
        }

    return {
        "t": "p",
        "x": r(pieza["x"]),
        "y": r(pieza["y"])
    }


def _puntos_espaciados(puntos, distancia_min):
    """Filtra una polilínea para que sus puntos queden separados al menos
    `distancia_min` mm entre sí. Sin esto, un patrón "punteado" con muchos
    puntos cercanos vuelve a parecer una línea continua."""
    if not puntos:
        return []
    filtrados = [puntos[0]]
    for p in puntos[1:]:
        if hypot(p[0] - filtrados[-1][0], p[1] - filtrados[-1][1]) >= distancia_min:
            filtrados.append(p)
    if filtrados[-1] != puntos[-1]:
        filtrados.append(puntos[-1])
    return filtrados


def _dividir_en_rayas(p0, p1, largo_raya=RAYA_LARGO, largo_hueco=RAYA_HUECO):
    """Divide un segmento recto en tramos alternos "encendido"/"apagado"
    para simular una línea discontinua (patrón "rayado", segunda serie).

    El patrón reinicia en cada segmento de la polilínea ya simplificada (no
    se arrastra el hueco pendiente del segmento anterior); es una
    aproximación suficiente para distinguir series al tacto, no una réplica
    exacta de un patrón de líneas discontinuas de un editor CAD.
    """
    x0, y0 = p0
    x1, y1 = p1
    largo = hypot(x1 - x0, y1 - y0)
    if largo < 1e-9:
        return []
    ux, uy = (x1 - x0) / largo, (y1 - y0) / largo
    ciclo = largo_raya + largo_hueco
    tramos = []
    pos = 0.0
    while pos < largo - 1e-9:
        fin = min(pos + largo_raya, largo)
        a = (x0 + ux * pos, y0 + uy * pos)
        b = (x0 + ux * fin, y0 + uy * fin)
        tramos.append((a, b))
        pos += ciclo
    return tramos


def _dividir_en_celdas(puntos, largo_celda=CELDA_LARGO, largo_cuello=CUELLO_LARGO):
    """Recorre TODA la polilínea (sin reiniciar en cada vértice, así el
    ritmo es parejo aunque la curva tenga muchos quiebres) y la corta en
    tramos alternos celda / cuello. Devuelve [(es_celda, [p0, ..., pn])];
    cada tramo empieza donde terminó el anterior, así la línea no se corta."""
    tramos = []
    es_celda = True
    restante = largo_celda
    actual = [tuple(puntos[0])]
    for a, b in zip(puntos[:-1], puntos[1:]):
        largo = hypot(b[0] - a[0], b[1] - a[1])
        if largo < 1e-9:
            continue
        pos = 0.0
        while largo - pos > 1e-9:
            paso = min(restante, largo - pos)
            pos += paso
            punto = (a[0] + (b[0] - a[0]) * pos / largo, a[1] + (b[1] - a[1]) * pos / largo)
            actual.append(punto)
            restante -= paso
            if restante <= 1e-9:
                tramos.append((es_celda, actual))
                es_celda = not es_celda
                restante = largo_celda if es_celda else largo_cuello
                actual = [punto]
    if len(actual) >= 2:
        tramos.append((es_celda, actual))
    return tramos


def simplificar_polilinea(puntos, tolerancia=1.0, max_puntos=80):
    """
    Simplifica una polilínea conservando su forma aproximada.

    Primero utiliza una simplificación tipo Ramer-Douglas-Peucker.
    Después, si todavía quedan demasiados puntos, aplica un muestreo
    uniforme para mantener el coste geométrico bajo.

    tolerancia:
        Distancia máxima aproximada que puede separarse la curva
        simplificada de la original, en mm físicos.

    max_puntos:
        Número máximo de puntos que se utilizarán para fabricar el STL.
    """

    if len(puntos) <= 2:
        return puntos[:]

    def distancia_punto_segmento(p, a, b):
        px, py = p
        ax, ay = a
        bx, by = b

        dx = bx - ax
        dy = by - ay

        if dx == 0 and dy == 0:
            return hypot(px - ax, py - ay)

        t = (
            (px - ax) * dx +
            (py - ay) * dy
        ) / (dx * dx + dy * dy)

        t = max(0.0, min(1.0, t))

        cx = ax + t * dx
        cy = ay + t * dy

        return hypot(px - cx, py - cy)

    def rdp(lista, eps):
        if len(lista) <= 2:
            return lista[:]

        inicio = lista[0]
        fin = lista[-1]

        max_distancia = -1.0
        indice = -1

        for i in range(1, len(lista) - 1):
            d = distancia_punto_segmento(
                lista[i],
                inicio,
                fin
            )

            if d > max_distancia:
                max_distancia = d
                indice = i

        if max_distancia > eps:
            izquierda = rdp(
                lista[:indice + 1],
                eps
            )

            derecha = rdp(
                lista[indice:],
                eps
            )

            return izquierda[:-1] + derecha

        return [inicio, fin]

    simplificados = rdp(puntos, tolerancia)

    if len(simplificados) <= max_puntos:
        return simplificados

    # Si todavía hay demasiados puntos, conservarlos
    # distribuidos uniformemente.
    resultado = []

    paso = (len(simplificados) - 1) / (max_puntos - 1)

    for i in range(max_puntos):
        indice = round(i * paso)
        resultado.append(simplificados[indice])

    return resultado


_ESTILOS_SERIE = [
    # Curva principal: cadena continua de celdas (ver CELDA_LARGO).
    {"nombre": "en celdas", "patron": "celdas", "diametro": DIAM_LINEA * 1.25, "altura": RELIEVE_LINEA},
    {"nombre": "rayada", "patron": "rayado", "diametro": DIAM_LINEA * 0.85, "altura": RELIEVE_LINEA + 0.4},
    {"nombre": "punteada", "patron": "punteado", "diametro": DIAM_LINEA * 1.3, "altura": RELIEVE_LINEA - 0.3},
]

# Los dos ejes son líneas CONTINUAS, más bajas que las curvas de datos
# (RELIEVE_EJE < RELIEVE_LINEA): se sienten como guía, no como dato. Antes
# el eje X era rayado y el Y punteado para distinguirlos entre sí, pero en
# las pruebas con estudiantes esos cortes desorientaban al seguir el eje.
EJE_X_ESTILO = {
    "patron": "solido", "diametro": 2.0, "altura": RELIEVE_EJE,
    "raya_largo": RAYA_LARGO, "raya_hueco": RAYA_HUECO, "punteado_espaciado": PUNTEADO_ESPACIADO,
}
EJE_Y_ESTILO = dict(EJE_X_ESTILO)


# Leyenda, en la parte de ABAJO de la placa. Dos clases de entradas, en
# este orden:
#  - qué es cada eje: "X- título del eje X", "Y- título del eje Y" (en el
#    gráfico los ejes llevan solo su letra);
#  - con 2+ series, una muestra corta de la textura de cada serie +
#    "Leyenda 1", "Leyenda 2"... (el nombre de cada curva va en el QR).
# Lo que en la placa va con una letra (categorías, números que no entran)
# NO se explica acá: su significado ("A es España") va solo en el QR, para
# Hand_Tracking y el modo exploración.
# Un texto largo sigue en el renglón de abajo (con sangría), nunca se recorta.
LEYENDA_MUESTRA = 16.0   # largo de la muestra de textura (mm)

# Gráficos de BARRAS. Medidas del estudio con lectores ciegos de He, McCracken,
# Hajas, Creem-Regehr y Lex (IEEE VIS 2025, "Using Tactile Charts to Support
# Comprehension and Learning of Complex Visualizations for Blind and
# Low-Vision Individuals", https://vdl.sci.utah.edu/tactile-charts/): barras de
# 10 mm de ancho, 3-6 mm entre elementos y entre un rótulo y lo que rotula,
# y el valor escrito directamente junto a cada barra.
BARRA_ANCHO_MAX = 10.0
BARRA_ANCHO_MIN = 4.0          # más angostas no se distinguen bien al tacto
BARRA_HUECO_MIN = 3.0
BARRA_HUECO_MAX = 6.0
BARRA_ENTRE_SERIES = 1.0       # entre barras pegadas de un mismo grupo
BARRA_RELIEVE = 1.4
BARRA_PARED = 1.2              # grosor del borde en la textura "contorno"
BARRA_PUNTO_PASO = 3.0         # separación de los puntos en la textura "con puntos"
BARRA_PUNTO_DIAM = 1.6
BARRA_BASE_PUNTOS = 0.5        # relieve bajo los puntos
BARRA_VALOR_SEPARACION = 3.0   # del extremo de la barra a su valor en Braille
BARRA_ESPACIO_VALOR = 0.12     # parte del alto que se reserva arriba para los valores
MAX_CATEGORIAS_BARRAS = 24
# Cada serie, su textura (rellena / solo el contorno / con puntos): como los
# círculos llenos y vacíos del estudio, se distinguen sin buscar la leyenda.
_ESTILOS_BARRA = [{"nombre": "lisa"}, {"nombre": "contorno"}, {"nombre": "con puntos"}]
LEYENDA_HUECO = 4.0      # de la muestra al texto
# Entre dos entradas del mismo renglón: más que un espacio entre palabras
# (8,5 mm de borde a borde), así no se lee como una sola frase; con 11 mm
# entran 4 valores de eje ("a 2012") por renglón.
LEYENDA_ENTRE = 11.0

# El área del gráfico conserva la proporción alto/ancho del original (una
# pendiente se siente igual que se ve), pero nunca más chata que esto.
PROPORCION_MIN = 0.5
# Alto mínimo del área del gráfico: si la leyenda no deja tanto, se acorta
# la leyenda (y se avisa), no el gráfico.
ALTO_PLOT_MIN = 60.0

# Un número de eje que no entra va con una letra MAYÚSCULA (A, B...: signo
# de mayúscula + letra, 2 celdas, ver braille.Abreviador). En el eje Y se
# usan solo si algún número tiene al menos CELDAS_NUMERO_LARGO celdas
# (10000, 1500,5...): ahí el gráfico gana ancho (una letra ocupa el mismo
# alto que un número). Las categorías del eje X van SIEMPRE con letra.
CELDAS_LETRA = 2
CELDAS_NUMERO_LARGO = 6

# El título de arriba ("Figura 4. Deuda pública") ocupa hasta estos
# renglones; si no entra ni así, se escribe solo "Figura 4" y el título
# completo va en el QR.
TITULO_RENGLONES_MAX = 2
# Del extremo derecho del eje X a su letra "X" (mm, de la punta del eje al
# borde del Braille).
SEPARACION_LETRA_EJE = 4.0


# Margen libre en los cuatro bordes de la placa. El conjunto (números del
# eje Y + gráfico + filas de títulos) se reparte dentro de ese marco con el
# mismo margen a cada lado: queda centrado en la placa.
MARGEN_PLACA = 10.0

# Del borde izquierdo de un texto Braille al centro de su primera celda.
BORDE_A_CELDA = (ESPACIADO_BRAILLE + DIAM_PUNTO_BRAILLE) / 2


def _dibujar_celdas(piezas, celdas, x_primera, y):
    """Dibuja celdas Braille ya armadas (ver _celdas_braille_mixto);
    `x_primera` es el centro de la primera celda."""
    for k, celda in enumerate(celdas):
        agregar_caracter_braille(piezas, celda, x_primera + k * CELDA_PITCH, y)


def _celdas_numero(valor, decimales=0):
    """Celdas Braille de un número: [menos] numeral dígitos [punto dígitos]."""
    es_negativo, entero, frac = _formatear_valor_braille(valor, decimales)
    celdas = (["menos"] if es_negativo else []) + ["numeral"] + list(entero)
    if frac:
        celdas += ["punto"] + list(frac)
    return celdas


def _ancho_celdas(n):
    """Ancho real (mm) de n celdas Braille, de borde a borde de los puntos."""
    return max(0, n - 1) * CELDA_PITCH + ESPACIADO_BRAILLE + DIAM_PUNTO_BRAILLE if n else 0.0


def _indices_legibles(posiciones, tamanos, separacion_min):
    """Qué números de un eje escribir para que no se toquen: uno de cada k,
    con el menor k posible (quedan equiespaciados: 10, 30, 50... en vez de
    un amontonamiento ilegible al tacto). Las marcas en relieve se dibujan
    todas igual; solo se ralean los números."""
    n = len(posiciones)
    for k in range(1, n + 1):
        idx = list(range(0, n, k))
        if all(abs(posiciones[b] - posiciones[a]) - (tamanos[a] + tamanos[b]) / 2 >= separacion_min
               for a, b in zip(idx, idx[1:])):
            return idx
    return [0] if n else []


def _decimales_de(valor, maximo=2):
    """Decimales con que se escribió un valor (12 -> 0, 12.5 -> 1)."""
    texto = f"{float(valor):.{maximo}f}".rstrip("0").rstrip(".")
    return len(texto.split(".")[1]) if "." in texto else 0


def _distancia_rect_polilinea(rect, puntos, paso=1.0):
    """Distancia mínima (mm) entre un rectángulo (x0, y0, x1, y1) y una
    polilínea, muestreando la polilínea cada `paso` mm."""
    x0, y0, x1, y1 = rect
    mejor = float("inf")
    for (ax, ay), (bx, by) in zip(puntos[:-1], puntos[1:]):
        n = max(1, int(hypot(bx - ax, by - ay) / paso))
        for i in range(n + 1):
            px, py = ax + (bx - ax) * i / n, ay + (by - ay) * i / n
            dx = max(x0 - px, 0.0, px - x1)
            dy = max(y0 - py, 0.0, py - y1)
            mejor = min(mejor, hypot(dx, dy))
    return mejor


def nombre_de_serie(nombre, indice):
    """Nombre a mostrar de la serie `indice` (0, 1, ...): el leído de la
    leyenda o, si no hay, "Serie A", "Serie B"... (letras y no números: en
    Braille un dígito suelto dentro de un texto se confunde con una letra)."""
    nombre = (nombre or "").strip()
    return nombre or f"Serie {chr(ord('A') + indice % 26)}"


def _celdas_braille_mixto(texto):
    """Celdas Braille de un texto con letras y números (braille.texto_a_celdas:
    signo numeral delante de cada número, signo de mayúscula, letras con
    tilde del español). Lo que no está en la tabla se omite."""
    return texto_a_celdas(texto)


def _texto_diseno(tipo, rotulo, recuadro):
    """Entrada de diseno["textos"]: un texto escrito en la placa."""
    return {
        "tipo": tipo,
        "texto": rotulo["texto_stl"],              # lo que dice el Braille
        "texto_completo": rotulo["texto_original"],
        "identificador": rotulo["identificador"],  # None si está completo
        "recuadro": list(recuadro),
    }


def _rotulo_simple(texto):
    """Un texto escrito completo (sin letra de la leyenda), como los que
    devuelve braille.Abreviador.procesar."""
    return {"texto_stl": texto, "texto_original": texto, "identificador": None}


def _texto_numero(valor, decimales):
    """Cómo se lee en tinta un número tal como queda en Braille ("-1,5")."""
    es_negativo, entero, frac = _formatear_valor_braille(valor, decimales)
    return ("-" if es_negativo else "") + entero + ("," + frac if frac else "")


# Ajustes del supervisor sobre la lámina (vista previa, antes del STL):
#   {"textos":  {id: texto nuevo},   títulos, categorías, nombres de serie,
#                                    valores anotados
#    "ocultar": [id, ...],            lo que no se imprime
#    "mover":   {id: [dx, dy] mm}}    textos corridos de su lugar
# Los id son los de diseno["elementos"]: "titulo", "titulo_eje_x",
# "titulo_eje_y", "num_x_3", "num_y_0", "cat_2", "dato_1", "serie_0",
# "leyenda_serie_1"... (el número es la posición en el JSON del segmentador,
# así no cambia aunque se oculte otra cosa).
_RE_AJUSTE = re.compile(r"(titulo|titulo_eje_x|titulo_eje_y|(?:num_x|num_y|cat|dato|serie|leyenda_serie|nota)_\d+"
                        r"|(?:barra|valor)_\d+_\d+|ubicacion)")

# Notas del supervisor: textos que agrega en cualquier lugar de la gráfica
# (en la pizarra), por ejemplo en un punto de intersección. Van en
# ajustes["notas"] = [{"id": "nota_3", "texto": "...", "px": 410, "py": 220}],
# con px/py en píxeles de la imagen original, como las etiquetas de dato:
# así quedan sobre el mismo punto del gráfico aunque cambie la distribución.
# En la placa: un anillo en relieve marca el punto y el texto va al lado.
NOTA_ANILLO_RADIO = 2.2         # mm
NOTA_ANILLO_LINEA = 1.0         # mm, grosor del trazo del anillo
NOTA_ANILLO_LADOS = 12
NOTA_RENGLONES_MAX = 3


def aplicar_ajustes(datos, ajustes):
    """Copia de la entrada del generador con los textos cambiados y sin las
    series ocultas. Devuelve (datos, ocultas): `ocultas` describe las series
    que se sacaron, para poder mostrarlas y restaurarlas.

    Los cambios de texto van acá (y no en el generador) para que la
    narración diga lo mismo que la lámina."""
    if not ajustes or not isinstance(datos, dict):
        return datos, []
    datos = copy.deepcopy(datos)
    textos = datos["textos"] = dict(datos.get("textos") or {})
    series = datos.get("series") or []
    cambios = ajustes.get("textos") or {}
    for clave, valor in cambios.items():
        valor = str(valor).strip()
        m_barra = re.fullmatch(r"barra_(\d+)_(\d+)", clave)
        if m_barra:
            # valor de una barra corregido por el supervisor: serie s, categoría i
            s_, i_ = int(m_barra.group(1)), int(m_barra.group(2))
            try:
                numero = float(valor.replace(",", "."))
            except ValueError:
                continue
            if s_ < len(series) and math.isfinite(numero):
                puntos = [dict(p) for p in series[s_].get("puntos") or []]
                for p in puntos:
                    if round(float(p.get("valor_x", -1))) == i_:
                        p["valor_y"] = numero
                series[s_] = {**series[s_], "puntos": puntos}
            continue
        if clave in ("titulo", "titulo_eje_x", "titulo_eje_y"):
            textos[clave] = valor
            continue
        m = re.fullmatch(r"(cat|dato|serie)_(\d+)", clave)
        if not m:
            continue
        tipo, i = m.group(1), int(m.group(2))
        if tipo == "cat" and i < len(textos.get("categorias_x") or []) and valor:
            cats = list(textos["categorias_x"])
            cats[i] = valor
            textos["categorias_x"] = cats
        elif tipo == "dato" and i < len(textos.get("etiquetas_dato") or []):
            try:
                numero = float(valor.replace(",", "."))
            except ValueError:
                continue
            if math.isfinite(numero):
                etiquetas = [dict(e) for e in textos["etiquetas_dato"]]
                etiquetas[i]["valor"] = numero
                textos["etiquetas_dato"] = etiquetas
        elif tipo == "serie" and i < len(series):
            series[i] = {**series[i], "nombre": valor}

    ocultar = set(ajustes.get("ocultar") or [])
    ocultas = []
    if series:
        visibles = []
        for i, s in enumerate(series):
            s = {**s, "_id": i}
            if f"serie_{i}" in ocultar:
                ocultas.append({"id": f"serie_{i}", "clase": "serie",
                                "texto": nombre_de_serie(s.get("nombre"), i)})
            else:
                visibles.append(s)
        if not any(len(s.get("puntos") or []) >= 2 for s in visibles):
            # no se puede quitar TODAS las curvas: queda la lámina vacía
            visibles, ocultas = [{**s, "_id": i} for i, s in enumerate(series)], []
        datos["series"] = visibles
    return datos, ocultas


def _ordenar_abreviaturas(leyenda):
    """Letras de la placa (lo que va en el QR) en orden de lectura: los
    textos (categorías...) y después los valores del eje Y y del eje X, cada
    eje junto."""
    def grupo(a):
        donde = a.get("donde") or ""
        return 2 if donde == "número del eje X" else 1 if donde == "número del eje Y" else 0
    return sorted(leyenda, key=grupo)


def _armar_leyenda(series, abreviaturas, ancho):
    """Reparte la leyenda en renglones de `ancho` mm.

    `series`: [(índice, texto)] -> muestra de textura + texto ("Leyenda 1").
    `abreviaturas`: [{"celdas_identificador", "celdas_texto"}] -> "X- texto".
    Van primero las abreviaturas (los ejes) y después las series.

    Las entradas que entran en un renglón lo comparten (en orden, separadas
    por LEYENDA_ENTRE); una que no entra ni en un renglón entero sigue en
    los de abajo, con sangría. Devuelve una lista de renglones; cada renglón
    es una lista de piezas {"dx" (desde el borde izquierdo de la zona),
    "serie" (índice si lleva muestra, si no None), "prefijo" (celdas del
    identificador o None), "sangria" (mm del inicio a la primera celda de
    texto), "celdas", "entrada" (posición en series + abreviaturas)}."""
    entradas = [("abreviatura", None, (len(a["celdas_identificador"]) + 1) * CELDA_PITCH,
                 a["celdas_identificador"], a["celdas_texto"]) for a in abreviaturas]
    entradas += [("serie", i, LEYENDA_MUESTRA + LEYENDA_HUECO, None, _celdas_braille_mixto(nombre))
                 for i, nombre in series]
    renglones, ocupado = [], None
    for k, (tipo, serie, sangria, prefijo, celdas) in enumerate(entradas):
        max_celdas = int((ancho - sangria - ESPACIADO_BRAILLE - DIAM_PUNTO_BRAILLE) // CELDA_PITCH) + 1
        partes = partir_en_renglones(celdas, max_celdas) or [[]]
        ancho_primera = sangria + ancho_braille(partes[0])
        primera = {"dx": 0.0, "serie": serie, "prefijo": prefijo, "sangria": sangria,
                   "celdas": partes[0], "entrada": k}
        if (len(partes) == 1 and renglones and ocupado is not None
                and ocupado + LEYENDA_ENTRE + ancho_primera <= ancho):
            primera["dx"] = ocupado + LEYENDA_ENTRE
            renglones[-1].append(primera)
            ocupado += LEYENDA_ENTRE + ancho_primera
            continue
        renglones.append([primera])
        ocupado = ancho_primera
        for parte in partes[1:]:
            renglones.append([{"dx": sangria, "serie": None, "prefijo": None, "sangria": 0.0,
                               "celdas": parte, "entrada": k}])
            ocupado = None   # tras un texto partido no se comparte el renglón
    return renglones


def _linea_recta(p0, p1, paso):
    """Puntos equiespaciados a lo largo de un segmento recto, cada `paso` mm
    aprox. Un eje solo tiene 2 puntos (sus extremos); el patrón "punteado"
    necesita varios puntos intermedios para poner una fila de bultos a lo
    largo, no solo uno en cada punta."""
    x0, y0 = p0
    x1, y1 = p1
    largo = hypot(x1 - x0, y1 - y0)
    if largo < 1e-9:
        return [p0, p1]
    n = max(2, int(round(largo / paso)) + 1)
    return [(x0 + (x1 - x0) * (i / (n - 1)), y0 + (y1 - y0) * (i / (n - 1))) for i in range(n)]


def agregar_funcion(
    piezas,
    puntos,
    diametro=DIAM_LINEA,
    altura=RELIEVE_LINEA,
    patron="solido",
    raya_largo=RAYA_LARGO,
    raya_hueco=RAYA_HUECO,
    punteado_espaciado=PUNTEADO_ESPACIADO,
    tapa_inicio=True,
):
    """
    Agrega una polilínea en relieve a la lista `piezas`.

    Los puntos deben estar ya convertidos a coordenadas físicas.

    `patron` distingue táctilmente varios elementos superpuestos en la
    misma placa (series de datos entre sí, y cada eje de la curva):
      - "solido"   -> línea continua.
      - "rayado"   -> tramos discontinuos (largo/hueco configurables).
      - "punteado" -> bultos redondos aislados, sin línea (espaciado
        configurable). Con solo 2 puntos (un tramo recto, como un eje) hay
        que densificarlo primero — ver `_linea_recta` — porque si no el
        patrón solo pondría un bulto en cada punta.
      - "celdas"   -> línea continua hecha de celdas largas (diámetro y
        altura del estilo) unidas por cuellos angostos y bajos.

    `tapa_inicio=False`: el primer punto ya tiene una tapa redonda igual
    puesta por otra línea (la esquina donde se juntan los dos ejes).
    """

    if not puntos or len(puntos) < 2:
        return

    if patron == "celdas":
        # Cada tramo recto termina en una tapa redonda que sobresale medio
        # diámetro: la celda se acorta eso en cada punta (y el cuello se
        # alarga lo mismo) para que las tapas no tapen el cuello y la muesca
        # entre celdas mida de verdad CUELLO_LARGO.
        largo_celda = max(CELDA_LARGO - diametro, 0.5)
        for k, (es_celda, tramo) in enumerate(
                _dividir_en_celdas(puntos, largo_celda, CUELLO_LARGO + diametro)):
            d = diametro if es_celda else CUELLO_DIAMETRO
            h = altura if es_celda else CUELLO_ALTURA
            # dentro de un tramo, las uniones llevan una sola tapa; entre una
            # celda y un cuello las tapas son de distinto tamaño y van las dos
            _agregar_cadena(piezas, list(zip(tramo[:-1], tramo[1:])), d, h,
                            tapa_inicio=tapa_inicio or k > 0)
        return

    if patron == "punteado":
        if len(puntos) == 2:
            puntos = _linea_recta(puntos[0], puntos[1], punteado_espaciado)
        for p in _puntos_espaciados(puntos, punteado_espaciado):
            agregar_punto_relieve(piezas, p, diametro, altura)
        return

    if patron == "rayado":
        tramos = [t for p0, p1 in zip(puntos[:-1], puntos[1:])
                  for t in _dividir_en_rayas(p0, p1, raya_largo, raya_hueco)]
    else:
        tramos = list(zip(puntos[:-1], puntos[1:]))
    _agregar_cadena(piezas, tramos, diametro, altura, tapa_inicio=tapa_inicio)


def _agregar_eje(piezas, p0, p1, estilo, tapa_inicio=True):
    """Dibuja un eje (tramo recto de p0 a p1) con su textura propia
    (ver EJE_X_ESTILO / EJE_Y_ESTILO)."""
    agregar_funcion(
        piezas, [p0, p1],
        diametro=estilo["diametro"], altura=estilo["altura"], patron=estilo["patron"],
        raya_largo=estilo["raya_largo"], raya_hueco=estilo["raya_hueco"],
        punteado_espaciado=estilo["punteado_espaciado"],
        tapa_inicio=tapa_inicio,
    )


def _ensamblar(base, piezas):
    """Combina la placa base con TODAS las piezas en relieve en un solo
    arreglo de triángulos, con una simple concatenación de numpy — nada de
    boolean/CSG (ver la nota al principio del archivo sobre por qué no hace
    falta)."""
    trozos = [base] + [m for m in (_malla_de(p) for p in piezas if p is not None)
                       if m is not None and len(m)]
    return np.concatenate(trozos, axis=0)


def _ancho_numero(valor, decimales=0):
    """Ancho horizontal (mm) que ocupará un número en Braille para este
    valor: se calcula con el mismo formateo que usa el dibujo, así que
    coincide celda por celda (antes no contaba la celda del signo menos en
    valores negativos, y el número podía quedar más pegado al vecino de lo
    estimado)."""
    es_negativo, entero, frac = _formatear_valor_braille(valor, decimales)
    celdas = 1 + len(entero)                  # numeral + dígitos enteros
    celdas += 1 if es_negativo else 0         # signo menos
    celdas += (1 + len(frac)) if frac else 0  # punto decimal + dígitos
    return CELDA_PITCH * celdas


# Formato de la lámina, FIJO: placa cuadrada de 22 x 22 cm con la esquina
# superior derecha recortada (orientación al tacto). El gráfico va ARRIBA
# (con sus títulos, números y rótulos) y lo que sobra abajo es para la
# leyenda. Las esquinas van redondeadas (PLACA_RADIO_ESQUINA), sin cambiar
# el tamaño total. Para otro formato, cambiar solo estas constantes.
PLACA_ANCHO = 220.0
PLACA_ALTO = 220.0
PLACA_CHAFLAN = 10.0
PLACA_RADIO_ESQUINA = 3.0


def generar_modelo_desde_recta(
    datos_segmentador,
    archivo_salida="grafica_tactil.stl",
    incluir_etiquetas=False,
    incluir_leyenda=True,
    diseno=None,
    ajustes=None,
    url_qr=None,
    figura=None,
    esquina=None,
):
    """
    Genera una placa táctil a partir del resultado completo de
    segmentador.procesar_imagen().

    Puede recibir:

    1) El resultado completo del nuevo segmentador:
        {
            "series": [...],
            "puntos_curva": [...],
            "resumen": {...},
            ...
        }

    2) Una lista antigua de puntos:
        [
            {
                "px": ...,
                "py": ...,
                "valor_x": ...,
                "valor_y": ...
            },
            ...
        ]

    `incluir_etiquetas` (por defecto False, por ahora: se está revisando
    solo la forma de ejes y curvas) controla los números Braille de los
    ticks y los títulos del gráfico/ejes. Las marcas físicas de los ticks y
    los ejes/curvas en sí no se ven afectados —no son texto—, y los
    márgenes ya quedan reservados para cuando se reactive (`True`), sin
    necesitar volver a acomodar la placa.

    `incluir_etiquetas=True` además escribe en Braille los valores que el
    gráfico original tenía anotados junto a la curva ("etiquetas de dato"),
    en su lugar, corridos lo justo para no pisar ninguna curva. Las
    categorías del eje X, y los números de un eje que no entran, se
    escriben como "A", "B"... (braille.Abreviador); qué significa cada
    letra no se imprime: va en el QR (diseno["abreviaturas"]).

    Distribución: el gráfico (título, números, ejes y curvas) va ARRIBA,
    con la proporción alto/ancho del original; lo que sobra abajo es la
    leyenda. En el gráfico los ejes llevan solo su letra, "X" e "Y", y la
    leyenda de abajo dice qué es cada uno ("X- Mes", "Y- Temperatura").

    `incluir_leyenda` (por defecto True): con 2 o más series, la leyenda de
    abajo lleva una muestra de la textura de cada serie y "Leyenda 1",
    "Leyenda 2"... (el nombre de cada curva va en el QR).

    `figura`: "Figura 4" (o "Página 3" si el PDF no la numera); va delante
    del título: "Figura 4. Deuda pública".

    `esquina`: de dónde sale la lámina ("Pág. 5, Fig. 1"); va en Braille en la
    esquina inferior derecha, para identificarla sin escanear el QR.

    La placa es siempre la de PLACA_ANCHO x PLACA_ALTO con la esquina
    recortada (PLACA_CHAFLAN).

    `diseno`: si se pasa un dict, se llena con dónde quedó cada cosa en la
    placa (mm, origen abajo a la izquierda) y la escala usada. Lo usa
    narracion.py para que un programa de narración sepa qué hay bajo el dedo.
    También trae "elementos": cada cosa en relieve (textos, ejes, curvas,
    leyenda) con sus primitivas, para dibujar la vista previa.

    `archivo_salida=None`: solo vista previa, se llena `diseno` sin armar
    las mallas ni escribir el STL (mucho más rápido).

    `ajustes`: lo que el supervisor cambió en la vista previa ("ocultar" y
    "mover"; los cambios de texto y las series ocultas se aplican antes,
    con aplicar_ajustes).

    `url_qr`: si se pasa, se agrega un QR en relieve con esa URL en la
    esquina superior izquierda (dentro del margen). Los títulos de arriba
    se escriben a su derecha y el gráfico empieza debajo de él.
    """

    dim_x, dim_y, chaflan = PLACA_ANCHO, PLACA_ALTO, PLACA_CHAFLAN
    alto_util = dim_y

    # ================================================================
    # 1. EXTRAER INFORMACIÓN DEL NUEVO SEGMENTADOR
    # ================================================================

    es_resultado_completo = isinstance(datos_segmentador, dict)

    if es_resultado_completo:
        resultado = datos_segmentador

        series = resultado.get("series") or []

        puntos_legacy = resultado.get("puntos_curva") or []

        modo_barras = resultado.get("tipo_grafica") == "barras"
        transpuesta = bool((resultado.get("ejes") or {}).get("transpuesta"))

        resumen = resultado.get("resumen") or {}

    elif isinstance(datos_segmentador, (list, tuple)):
        # Compatibilidad con el formato anterior
        resultado = {}
        series = []
        puntos_legacy = list(datos_segmentador)
        resumen = {}
        modo_barras = transpuesta = False

    else:
        raise ValueError(
            "La entrada debe ser el resultado del segmentador "
            "o una lista de puntos."
        )

    # Título, nombres de ejes, leyenda y etiquetas numéricas realmente
    # leídas por OCR ("textos" del JSON del segmentador). Con el formato
    # antiguo (lista de puntos) no hay nada de esto disponible.
    textos = resultado.get("textos") or {}

    ajustes = ajustes or {}
    ocultos = set(ajustes.get("ocultar") or [])
    movidos = {}
    for clave, d in (ajustes.get("mover") or {}).items():
        try:
            movidos[clave] = (float(d[0]), float(d[1]))
        except (TypeError, ValueError, IndexError):
            pass
    ocultos_info = []   # lo que no se imprime por decisión del supervisor

    def _titulo_visible(clave, texto, clase):
        # un título oculto ni siquiera reserva su renglón: el gráfico crece
        texto = (texto or "").strip()
        if texto and clave in ocultos:
            ocultos_info.append({"id": clave, "clase": clase, "texto": texto})
            return ""
        return texto

    _estilos = _ESTILOS_BARRA if modo_barras else _ESTILOS_SERIE
    esquina_txt = (esquina or "").strip() if incluir_etiquetas and "ubicacion" not in ocultos else ""
    titulo_grafico = _titulo_visible("titulo", textos.get("titulo"), "titulo")
    titulo_eje_x_txt = _titulo_visible("titulo_eje_x", textos.get("titulo_eje_x"), "titulo_eje")
    titulo_eje_y_txt = _titulo_visible("titulo_eje_y", textos.get("titulo_eje_y"), "titulo_eje")

    # ================================================================
    # 2. OBTENER LAS SERIES
    # ================================================================

    if series:

        series_puntos = []
        nombres_leidos = []
        ids_series = []    # posición en el JSON original (ver aplicar_ajustes)

        for k, serie in enumerate(series):

            puntos = serie.get("puntos", [])

            if isinstance(puntos, list) and len(puntos) >= (1 if modo_barras else 2):
                series_puntos.append(puntos)
                nombres_leidos.append(serie.get("nombre"))
                ids_series.append(serie.get("_id", k))

    elif puntos_legacy:

        series_puntos = [puntos_legacy]
        nombres_leidos = [None]
        ids_series = [0]

    else:

        raise ValueError(
            "El segmentador no detectó ninguna serie de puntos."
        )

    if not series_puntos:
        raise ValueError(
            "No hay suficientes puntos para generar el STL."
        )

    # ================================================================
    # 3. RECTÁNGULO REAL DEL GRÁFICO
    # ================================================================

    rect = resumen.get("rect_grafico")

    if rect and len(rect) == 4:

        rect_x1 = float(rect[0])
        rect_y1 = float(rect[1])
        rect_x2 = float(rect[2])
        rect_y2 = float(rect[3])

    else:

        # Compatibilidad con versiones antiguas.
        # Calculamos el rectángulo a partir de los puntos.

        todos = [
            p
            for serie in series_puntos
            for p in serie
        ]

        columnas = [
            float(p["px"])
            for p in todos
            if p.get("px") is not None
        ]

        filas = [
            float(p["py"])
            for p in todos
            if p.get("py") is not None
        ]

        if len(columnas) < 2 or len(filas) < 2:
            raise ValueError(
                "No se pudo determinar el área del gráfico."
            )

        rect_x1 = min(columnas)
        rect_x2 = max(columnas)
        rect_y1 = min(filas)
        rect_y2 = max(filas)

    if rect_x2 <= rect_x1 or rect_y2 <= rect_y1:
        raise ValueError(
            "El rectángulo del gráfico no es válido."
        )

    # ================================================================
    # 4. OBTENER CALIBRACIÓN DE LOS EJES
    # ================================================================

    calibracion_x = resultado.get("ejes", {}).get("calibracion_x", {})
    calibracion_y = resultado.get("ejes", {}).get("calibracion_y", {})

    m_x = calibracion_x.get("m")
    b_x = calibracion_x.get("b")

    m_y = calibracion_y.get("m")
    b_y = calibracion_y.get("b")

    # Eje logarítmico (ver segmentador.calibrar_eje): m y b convierten el
    # píxel en log10(valor). Todo el armado de la placa trabaja en ese
    # "espacio del eje" (así una curva exponencial queda recta, como en el
    # original) y solo los números que se escriben en Braille son el valor
    # real.
    log_x = calibracion_x.get("escala") == "log"
    log_y = calibracion_y.get("escala") == "log"

    # Si no viene dentro de "ejes", intentar buscarlo en resumen
    # o reconstruirlo desde los puntos calibrados.

    if m_x is None or b_x is None:

        puntos_calibrados = [
            p
            for serie in series_puntos
            for p in serie
            if p.get("valor_x") is not None
        ]

        if len(puntos_calibrados) >= 2:

            px1 = float(puntos_calibrados[0]["px"])
            px2 = float(puntos_calibrados[-1]["px"])

            vx1 = float(puntos_calibrados[0]["valor_x"])
            vx2 = float(puntos_calibrados[-1]["valor_x"])

            if abs(px2 - px1) > 1e-9:

                m_x = (vx2 - vx1) / (px2 - px1)
                b_x = vx1 - m_x * px1

    if m_y is None or b_y is None:

        puntos_calibrados = [
            p
            for serie in series_puntos
            for p in serie
            if p.get("valor_y") is not None
        ]

        if len(puntos_calibrados) >= 2:

            py1 = float(puntos_calibrados[0]["py"])
            py2 = float(puntos_calibrados[-1]["py"])

            vy1 = float(puntos_calibrados[0]["valor_y"])
            vy2 = float(puntos_calibrados[-1]["valor_y"])

            if abs(py2 - py1) > 1e-9:

                m_y = (vy2 - vy1) / (py2 - py1)
                b_y = vy1 - m_y * py1

    calibrados = (
        m_x is not None
        and b_x is not None
        and m_y is not None
        and b_y is not None
    )

    # ================================================================
    # 5. DOMINIO REAL DEL GRÁFICO
    # ================================================================

    if calibrados:

        # X:
        # izquierda -> derecha
        x_val_izquierda = m_x * rect_x1 + b_x
        x_val_derecha = m_x * rect_x2 + b_x

        x_min = min(x_val_izquierda, x_val_derecha)
        x_max = max(x_val_izquierda, x_val_derecha)

        # Y:
        # En la imagen y crece hacia abajo.
        #
        # Por eso el valor superior y el inferior se calculan
        # directamente mediante la calibración.

        y_val_superior = m_y * rect_y1 + b_y
        y_val_inferior = m_y * rect_y2 + b_y

        y_min = min(y_val_superior, y_val_inferior)
        y_max = max(y_val_superior, y_val_inferior)

    else:

        # Sin calibración, utilizar coordenadas de píxel.
        x_min = rect_x1
        x_max = rect_x2

        # Invertimos Y para obtener coordenadas cartesianas.
        y_min = -rect_y2
        y_max = -rect_y1

    if modo_barras:
        # Barras: el eje X son las categorías (la i-ésima en el valor i) y el
        # eje Y va de 0 (la base de las barras) al mayor valor, con lugar
        # arriba (y abajo, si hay negativas) para el valor de cada barra.
        n_categorias = len(textos.get("categorias_x") or []) or 1 + max(
            int(round(p.get("valor_x") or 0)) for s_ in series_puntos for p in s_)
        if n_categorias > MAX_CATEGORIAS_BARRAS:
            raise ValueError(f"El gráfico tiene {n_categorias} categorías: en la placa entran hasta "
                             f"{MAX_CATEGORIAS_BARRAS} barras legibles.")
        valores_barras = [float(p["valor_y"]) for s_ in series_puntos for p in s_
                          if p.get("valor_y") is not None and math.isfinite(float(p["valor_y"]))]
        if not valores_barras:
            raise ValueError("No se pudo leer el valor de ninguna barra: escríbelos en la vista "
                             "previa (haz clic en cada barra).")
        marcas_leidas = [e["valor"] for e in textos.get("etiquetas_eje_y") or []
                         if e.get("valor") is not None and math.isfinite(e["valor"])]
        lo = min([0.0] + valores_barras + marcas_leidas)
        hi = max([0.0] + valores_barras + marcas_leidas)
        if hi - lo < 1e-9:
            hi = lo + 1.0
        extra = (hi - lo) * BARRA_ESPACIO_VALOR
        x_min, x_max = -0.5, n_categorias - 0.5
        y_min = lo - (extra if min(valores_barras) < 0 else 0.0)
        y_max = hi + (extra if max(valores_barras) > 0 else 0.0)
        log_x = log_y = False
        calibrados = True

    rango_x = x_max - x_min
    rango_y = y_max - y_min

    if abs(rango_x) < 1e-9:
        rango_x = 1.0

    if abs(rango_y) < 1e-9:
        rango_y = 1.0

    # ================================================================
    # 6. VALORES DE LAS MARCAS
    # ================================================================
    # Antes las marcas eran siempre 5 valores equiespaciados entre x_min y
    # x_max (derivados del borde del rectángulo del gráfico), así que casi
    # nunca coincidían con los números que realmente estaban impresos en la
    # gráfica original. Ahora, si el segmentador leyó al menos 2 etiquetas
    # numéricas reales por eje, se usan ESAS —mismo valor que vio el OCR—;
    # solo se cae a marcas sintéticas equiespaciadas si no hay etiquetas
    # reales suficientes (p. ej. calibración hecha con las etiquetas de dato
    # pegadas a la curva, sin números de eje legibles).
    # Se calculan ANTES de repartir la placa: el ancho de los números del
    # eje Y decide cuánto margen dejarles a la izquierda.
    NUM_TICKS_SINTETICOS = 5
    MAX_TICKS_POR_EJE = 12  # límite defensivo: no cubrir la placa de números

    def _al_eje(etiquetas, log):
        """Etiquetas con su valor pasado al espacio del eje (log10 si es log)."""
        salida = []
        for e in etiquetas or []:
            v = e.get("valor")
            if v is None or not math.isfinite(v) or (log and v <= 0):
                continue
            salida.append({**e, "valor": math.log10(v) if log else v})
        return salida

    valores_x, valores_y = [], []   # en el espacio del eje (posición de cada marca)
    if calibrados:
        etiquetas_x_json = _al_eje(textos.get("etiquetas_eje_x"), log_x)
        etiquetas_y_json = _al_eje(textos.get("etiquetas_eje_y"), log_y)

        valores_x = _valores_reales_eje(etiquetas_x_json, 2, x_min, x_max)
        if not valores_x:
            valores_x = [x_min + (i / (NUM_TICKS_SINTETICOS - 1)) * rango_x
                         for i in range(NUM_TICKS_SINTETICOS)]

        valores_y = _valores_reales_eje(etiquetas_y_json, 2, y_min, y_max)
        if not valores_y:
            valores_y = [y_min + (i / (NUM_TICKS_SINTETICOS - 1)) * rango_y
                         for i in range(NUM_TICKS_SINTETICOS)]

        valores_x = valores_x[:MAX_TICKS_POR_EJE]
        valores_y = valores_y[:MAX_TICKS_POR_EJE]
        if modo_barras:
            # una marca por categoría; en el eje Y, solo hasta el mayor valor
            # (no en el espacio reservado para los números de las barras)
            valores_x = [float(i) for i in range(n_categorias)]
            valores_y = [v for v in valores_y if lo - 1e-9 <= v <= hi + 1e-9]
            if not _valores_reales_eje(etiquetas_y_json, 2, y_min, y_max):
                valores_y = _marcas_redondas(lo, hi)

    # Lo que se ESCRIBE en cada marca: el valor real (10 ** v en un eje log).
    reales_x = [10.0 ** v if log_x else v for v in valores_x]
    reales_y = [10.0 ** v if log_y else v for v in valores_y]
    decimales_x = _decimales_necesarios(reales_x) if reales_x else 0
    decimales_y = _decimales_necesarios(reales_y) if reales_y else 0

    # ================================================================
    # 6b. DISTRIBUCIÓN EN LA PLACA: gráfico ARRIBA, leyenda ABAJO
    # ================================================================
    # Horizontal: el gráfico llena el ancho con MARGEN_PLACA en cada borde:
    #   izquierda: números del eje Y + separación BANA hasta el eje;
    #   derecha:   hasta el margen, salvo lo justo para que el último rótulo
    #              del eje X (centrado en su valor) no se salga de la placa.
    #              Y la letra "X" a la derecha del eje X.
    # Vertical, de arriba hacia abajo:
    #   título con el número de figura ("Figura 4. Deuda pública", hasta
    #   TITULO_RENGLONES_MAX renglones), a la derecha del QR;
    #   la letra "Y", encima del eje Y;
    #   área del gráfico, con la proporción alto/ancho del original;
    #   rótulos del eje X;
    #   leyenda ("X- ...", "Y- ...", texturas de las series), en lo que sobra.
    #
    # Eje X de categorías ("España", "México"...): el valor i del eje es la
    # categoría i, y en la placa va su letra (A, B...). Un número de eje que
    # no entra también va con letra. El significado de cada letra no se
    # imprime: va en el QR (braille.Abreviador -> diseno["abreviaturas"]).

    categorias_x = [str(c) for c in (textos.get("categorias_x") or [])]
    ancho_texto = dim_x - 2 * MARGEN_PLACA     # un renglón de lado a lado

    # QR (esquina superior izquierda, dentro del margen): los títulos de
    # arriba se escriben a su derecha, más angostos, y el gráfico empieza
    # debajo de él, con la separación BANA.
    hay_qr = bool(url_qr)
    qr_lado = lado_qr(url_qr) if hay_qr else 0.0
    x_titulos = MARGEN_PLACA + (qr_lado + CLEARANCE_BRAILLE if hay_qr else 0.0)
    ancho_titulos = dim_x - MARGEN_PLACA - x_titulos

    # Título de arriba: "Figura 4. Deuda pública" (nada si el supervisor lo
    # quitó). Letras de los ejes y su explicación en la leyenda de abajo.
    figura_txt = (figura or "").strip()
    titulo_lamina = ". ".join(t for t in (figura_txt, titulo_grafico) if t) if "titulo" not in ocultos else ""
    CELDAS_X, CELDAS_Y = _celdas_braille_mixto("X"), _celdas_braille_mixto("Y")
    leyenda_ejes = [
        {"identificador": letra, "texto": texto, "donde": f"eje {letra}", "clave": clave,
         "celdas_identificador": celdas + ["menos"],        # "X-": el guion es 3-6
         "celdas_texto": _celdas_braille_mixto(texto)}
        for letra, texto, clave, celdas in (("X", titulo_eje_x_txt, "titulo_eje_x", CELDAS_X),
                                            ("Y", titulo_eje_y_txt, "titulo_eje_y", CELDAS_Y))
        if texto and incluir_etiquetas
    ]

    def _es_categoria(valor):
        i = int(round(valor))
        return bool(categorias_x) and abs(valor - i) <= 0.25 and 0 <= i < len(categorias_x)

    nombres_series = [nombre_de_serie(n, i) for i, n in enumerate(nombres_leidos)]
    series_leyenda = ([(i, nombres_series[i]) for i in range(len(series_puntos))
                       if f"leyenda_serie_{ids_series[i]}" not in ocultos]
                      if incluir_leyenda and len(series_puntos) > 1 else [])
    if incluir_leyenda and len(series_puntos) > 1:
        ocultos_info += [{"id": f"leyenda_serie_{ids_series[i]}", "clase": "leyenda",
                          "texto": nombres_series[i]} for i in range(len(series_puntos))
                         if f"leyenda_serie_{ids_series[i]}" in ocultos]
    proporcion = max(PROPORCION_MIN, (rect_y2 - rect_y1) / (rect_x2 - rect_x1))
    y_tope = alto_util - MARGEN_PLACA
    celdas_num_x = [None if _es_categoria(v) else _celdas_numero(v, decimales_x) for v in reales_x]
    celdas_num_y = [_celdas_numero(v, decimales_y) for v in reales_y]
    # pocos números en el eje: con letras se gana poco y se pierde lectura directa
    con_letras_y_posible = bool(celdas_num_y) and max(map(len, celdas_num_y)) >= CELDAS_NUMERO_LARGO

    def _alto_leyenda(n):
        return (CLEARANCE_BRAILLE + ALTURA_FILA_BRAILLE + (n - 1) * INTERLINEA_BRAILLE) if n else 0.0

    def _legibles(posiciones, celdas, tamanos, separacion):
        """Índices (de todos) que se escriben: solo los que tienen texto, y
        de esos, los que entran sin tocarse (ver _indices_legibles)."""
        con_texto = [i for i, c in enumerate(celdas) if c]
        elegidos = _indices_legibles([posiciones[i] for i in con_texto],
                                     [tamanos[i] for i in con_texto], separacion)
        return [con_texto[k] for k in elegidos]

    # Lo que va con letra (categorías siempre; números de los ejes solo si
    # completos no entran) ya no ocupa la leyenda de abajo: su significado
    # va en el QR. Se arma en dos pasadas: la primera reparte letras a las
    # marcas que entrarían; si con la distribución final se escriben otras,
    # la segunda reparte las letras justo a esas (así el QR explica
    # exactamente las letras que están en la placa).
    modo = ("ejes", "categorias")
    fijos_x = fijos_y = None
    for pasada in range(2):
        abreviador = Abreviador()

        def _abreviar(texto, ancho, donde, clave, minuscula=False):
            if not incluir_etiquetas or clave in ocultos:
                # no se escribe: no hace falta letra (ni ocupa lugar)
                celdas = [] if clave in ocultos else _celdas_braille_mixto(texto)
                return {"celdas": celdas, "usa_leyenda": False,
                        "identificador": None, "texto_original": texto, "texto_stl": texto}
            return abreviador.procesar(texto, ancho, donde, clave, minuscula=minuscula)

        def _letra(texto, celdas, donde, clave):
            if clave in ocultos:
                return None
            return abreviador.procesar(texto, -1.0, donde, clave, celdas=celdas)

        # Título de arriba, en hasta TITULO_RENGLONES_MAX renglones; si no
        # entra ni así, solo "Figura 4" (o su letra, sin número de figura).
        rotulo_titulo = None
        if titulo_lamina:
            max_celdas = int((ancho_titulos - ESPACIADO_BRAILLE - DIAM_PUNTO_BRAILLE) // CELDA_PITCH) + 1
            renglones_titulo = partir_en_renglones(_celdas_braille_mixto(titulo_lamina), max_celdas)
            if len(renglones_titulo) <= TITULO_RENGLONES_MAX:
                rotulo_titulo = {**_rotulo_simple(titulo_lamina), "usa_leyenda": False,
                                 "renglones": renglones_titulo}
            elif figura_txt:
                rotulo_titulo = {"texto_stl": figura_txt, "texto_original": titulo_lamina,
                                 "identificador": None, "usa_leyenda": True,
                                 "renglones": [_celdas_braille_mixto(figura_txt)]}
            else:
                r = abreviador.procesar(titulo_lamina, -1.0, "título del gráfico", "titulo")
                rotulo_titulo = {**r, "renglones": [r["celdas"]]}

        # --- Números del eje Y: con letras solo si son muy anchos (una
        # letra ocupa el mismo alto que un número: no hace entrar más
        # marcas, pero le devuelve ancho al gráfico) ---
        rotulos_y = [None] * len(reales_y)
        letras_y = "ejes" in modo and incluir_etiquetas and con_letras_y_posible
        if letras_y:
            for i in (fijos_y if fijos_y is not None else range(len(reales_y))):
                rotulos_y[i] = _letra(_texto_numero(reales_y[i], decimales_y), celdas_num_y[i],
                                      "número del eje Y", f"num_y_{i}")
        celdas_y = [r["celdas"] if r else ([] if letras_y else c)
                    for r, c in zip(rotulos_y, celdas_num_y)]
        anchos_y = [_ancho_celdas(len(c)) for c in celdas_y]
        ancho_numeros_y = max(anchos_y, default=0.0)
        bloque_izquierdo = (ancho_numeros_y + CLEARANCE_BRAILLE) if valores_y else 6.0
        izquierda = MARGEN_PLACA + bloque_izquierdo
        # a la derecha del eje X va su letra "X"
        disponible = dim_x - MARGEN_PLACA - izquierda - SEPARACION_LETRA_EJE - _ancho_celdas(len(CELDAS_X))
        posiciones = [(v - x_min) / rango_x * disponible for v in valores_x]

        # --- Categorías del eje X: siempre con su letra (A, B...) ---
        # en las barras, el nombre completo si entra bajo su barra (el
        # estudio prefiere rotular directo); si no, su letra
        ancho_categoria = (disponible / max(1, len(categorias_x)) - BARRA_HUECO_MIN
                           if modo_barras else -1.0)
        # letra minúscula (una celda) si la mayúscula (dos celdas) no entra
        minuscula_cat = modo_barras and ancho_categoria < _ancho_celdas(2) + BARRA_HUECO_MIN - BARRA_HUECO_MIN
        rotulos_x = [_abreviar(categorias_x[int(round(v))], ancho_categoria, "categoría del eje X",
                               f"cat_{int(round(v))}", minuscula=minuscula_cat)
                     if _es_categoria(v) else None for v in reales_x]

        # --- Números del eje X: con letras si completos no entran todos
        # y con letras entran más ---
        letras_x = [None] * len(reales_x)
        numericos = [i for i, c in enumerate(celdas_num_x) if c is not None]
        if "ejes" in modo and incluir_etiquetas and len(numericos) >= 2:
            pos = [posiciones[i] for i in numericos]
            completos = _indices_legibles(
                pos, [_ancho_celdas(len(celdas_num_x[i])) for i in numericos], CELDA_PITCH)
            con_letra = _indices_legibles(
                pos, [_ancho_celdas(CELDAS_LETRA)] * len(numericos), CELDA_PITCH)
            if len(completos) < len(numericos) and len(con_letra) > len(completos):
                elegidos = fijos_x if fijos_x is not None else [numericos[k] for k in con_letra]
                for i in elegidos:
                    letras_x[i] = _letra(_texto_numero(reales_x[i], decimales_x), celdas_num_x[i],
                                         "número del eje X", f"num_x_{i}")
        hay_letras_x = any(letras_x)
        celdas_x = [rotulos_x[i]["celdas"] if rotulos_x[i]
                    else letras_x[i]["celdas"] if letras_x[i]
                    else ([] if hay_letras_x else celdas_num_x[i])
                    for i in range(len(reales_x))]
        anchos_x = [_ancho_celdas(len(c)) for c in celdas_x]

        # Ancho del gráfico: hasta el margen derecho (menos la letra "X"),
        # achicado solo si algún rótulo del eje X (centrado en su valor)
        # quedaría fuera de la placa.
        ancho_plot = disponible
        for v, ancho_rotulo in zip(valores_x, anchos_x):
            fraccion = (v - x_min) / rango_x
            if fraccion > 1e-6:
                ancho_plot = min(ancho_plot, (disponible - ancho_rotulo / 2) / min(fraccion, 1.0))
        derecha = dim_x - izquierda - ancho_plot

        # --- Vertical ---
        filas_titulo = [y_tope - ALTURA_FILA_BRAILLE / 2 - k * INTERLINEA_BRAILLE
                        for k in range(len(rotulo_titulo["renglones"]) if rotulo_titulo else 0)]
        if filas_titulo:
            tope_plot = filas_titulo[-1] - ALTURA_FILA_BRAILLE / 2 - CLEARANCE_BRAILLE
        else:
            # el número más alto del eje Y va centrado en el borde superior
            # del gráfico: sobresale medio renglón
            tope_plot = y_tope - ALTURA_FILA_BRAILLE / 2
        if hay_qr:
            # el gráfico (y el medio renglón que sobresale el número más
            # alto del eje Y) empieza debajo del QR
            tope_plot = min(tope_plot, y_tope - qr_lado - CLEARANCE_BRAILLE - ALTURA_FILA_BRAILLE / 2)
        # encima del eje Y va su letra "Y", un renglón más arriba
        tope_plot -= INTERLINEA_BRAILLE
        # debajo del eje X: el renglón de sus rótulos
        bajo_plot = CLEARANCE_BRAILLE + ALTURA_FILA_BRAILLE / 2

        leyenda_letras = _ordenar_abreviaturas(abreviador.leyenda)
        renglones_leyenda = _armar_leyenda(
            [(i, f"Leyenda {i + 1}") for i, _ in series_leyenda], leyenda_ejes, ancho_texto)
        renglones_necesarios = len(renglones_leyenda)
        alto_ideal = ancho_plot * proporcion

        def _alto_libre(n):
            # con la página y la figura en la esquina de abajo, un renglón menos
            return (tope_plot - bajo_plot - _alto_leyenda(n) - MARGEN_PLACA
                    - (INTERLINEA_BRAILLE if esquina_txt else 0.0))

        umbral = min(ALTO_PLOT_MIN, alto_ideal)
        n_renglones = renglones_necesarios
        while n_renglones and _alto_libre(n_renglones) < umbral:
            n_renglones -= 1
        renglones_leyenda = renglones_leyenda[:n_renglones]
        alto_plot = min(alto_ideal, _alto_libre(n_renglones))
        abajo = tope_plot - alto_plot          # altura del eje X

        # Qué marcas se escriben con la distribución final
        x_finales = [min(max(izquierda + (v - x_min) / rango_x * ancho_plot, izquierda),
                         izquierda + ancho_plot) for v in valores_x]
        y_finales = [min(max(abajo + (v - y_min) / rango_y * alto_plot, abajo), abajo + alto_plot)
                     for v in valores_y]
        dibujar_x = _legibles(x_finales, celdas_x, anchos_x, BARRA_HUECO_MIN if modo_barras else CELDA_PITCH)
        dibujar_y = _legibles(y_finales, celdas_y, [ALTURA_FILA_BRAILLE] * len(celdas_y),
                              ESPACIADO_BRAILLE)
        con_letra_x = [i for i, r in enumerate(letras_x) if r]
        con_letra_y = [i for i, r in enumerate(rotulos_y) if r]
        if pasada == 0 and ((hay_letras_x and dibujar_x != con_letra_x)
                            or (letras_y and dibujar_y != con_letra_y)):
            fijos_x = dibujar_x if hay_letras_x else None
            fijos_y = dibujar_y if letras_y else None
            continue
        break

    avisos = []
    if n_renglones < renglones_necesarios:
        avisos.append(
            f"La leyenda no entra completa en la placa: se escribieron {n_renglones} de "
            f"{renglones_necesarios} renglones. El texto completo está en la descripción narrada."
        )
    for eje, letras in (("X", [letras_x[i] for i in dibujar_x if letras_x[i]]),
                        ("Y", [rotulos_y[i] for i in dibujar_y if rotulos_y[i]])):
        if letras:
            avisos.append(
                f"Eje {eje}: los números no entraban completos; van con letras (de la "
                f"«{letras[0]['identificador']}» a la «{letras[-1]['identificador']}») y su valor "
                "se escucha con el QR (no va impreso)."
            )
    if rotulo_titulo and rotulo_titulo["usa_leyenda"]:
        avisos.append(f"El título no entraba en {TITULO_RENGLONES_MAX} renglones: en la lámina dice "
                      f"«{rotulo_titulo['texto_stl']}» y el título completo está en el QR.")
    # primer renglón de la leyenda: debajo de lo que va bajo el eje X
    y_leyenda = abajo - bajo_plot - CLEARANCE_BRAILLE - ALTURA_FILA_BRAILLE / 2

    if ancho_plot <= 0 or alto_plot <= 0:
        raise ValueError(
            "Las dimensiones de la placa no dejan espacio suficiente "
            "para el gráfico."
        )

    # ================================================================
    # 7. CONVERSIÓN PIXEL -> VALOR -> MILÍMETROS
    # ================================================================

    def pixel_a_valor(px, py):

        if transpuesta:
            # barras horizontales: la calibración es de la orientación
            # normalizada (x de la imagen = valor, y = categoría)
            px, py = py, px

        if calibrados:

            x_val = m_x * px + b_x
            y_val = m_y * py + b_y

        else:

            x_val = px
            y_val = -py

        return x_val, y_val

    def valor_a_fisico(x_val, y_val):

        x_fis = (
            izquierda
            + (x_val - x_min)
            / rango_x
            * ancho_plot
        )

        y_fis = (
            abajo
            + (y_val - y_min)
            / rango_y
            * alto_plot
        )

        return x_fis, y_fis

    # ================================================================
    # 8. CONVERTIR CADA SERIE
    # ================================================================

    series_fisicas = []
    indices_fisicas = []   # posición de cada serie dibujada en series_puntos
    barras_fisicas = []    # (serie, categoría, x0, y0, x1, y1, valor) en mm

    if modo_barras:
        k_series = len(series_puntos)
        franja = ancho_plot / n_categorias
        hueco = min(BARRA_HUECO_MAX, max(BARRA_HUECO_MIN, 0.3 * franja))
        ancho_barra = min(BARRA_ANCHO_MAX, (franja - hueco) / k_series)
        if ancho_barra < BARRA_ANCHO_MIN:
            print(f"[STL] Barras angostas: {ancho_barra:.1f} mm", flush=True)
        y_base = valor_a_fisico(0, 0.0)[1]
        for j, puntos in enumerate(series_puntos):
            contorno = []
            for p in sorted(puntos, key=lambda q: q.get("valor_x") or 0):
                if p.get("valor_y") is None or p.get("valor_x") is None:
                    continue
                i = int(round(float(p["valor_x"])))
                v = float(p["valor_y"])
                if not (0 <= i < n_categorias and math.isfinite(v)):
                    continue
                cx = valor_a_fisico(float(i), 0.0)[0] + (j - (k_series - 1) / 2) * ancho_barra
                medio = ancho_barra / 2 - (BARRA_ENTRE_SERIES / 2 if k_series > 1 else 0.0)
                y_extremo = valor_a_fisico(0, v)[1]
                barras_fisicas.append((j, i, cx - medio, y_base, cx + medio, y_extremo, v))
                contorno += [(cx - medio, y_base), (cx - medio, y_extremo), (cx + medio, y_extremo),
                             (cx + medio, y_base)]
            if len(contorno) >= 2:
                series_fisicas.append(contorno)
                indices_fisicas.append(j)

    for indice, puntos in enumerate([] if modo_barras else series_puntos, start=1):

        puntos_fisicos = []

        for p in puntos:

            try:

                px = float(p["px"])
                py = float(p["py"])

            except (KeyError, TypeError, ValueError):

                continue

            if not math.isfinite(px) or not math.isfinite(py):
                continue

            x_val, y_val = pixel_a_valor(px, py)

            if not (
                math.isfinite(x_val)
                and math.isfinite(y_val)
            ):
                continue

            puntos_fisicos.append(
                valor_a_fisico(x_val, y_val)
            )

        if len(puntos_fisicos) >= 2:

            # Eliminar duplicados consecutivos
            limpios = [puntos_fisicos[0]]

            for p in puntos_fisicos[1:]:

                if hypot(
                    p[0] - limpios[-1][0],
                    p[1] - limpios[-1][1]
                ) > 1e-6:

                    limpios.append(p)

            if len(limpios) >= 2:

                puntos_simplificados = simplificar_polilinea(
                    limpios,
                    tolerancia=0.8,
                    max_puntos=60
                )

                series_fisicas.append(
                    puntos_simplificados
                )
                indices_fisicas.append(indice - 1)

                print(
                    f"[STL] Serie {indice}: "
                    f"{len(limpios)} puntos -> "
                    f"{len(puntos_simplificados)} puntos",
                    flush=True
                )

    if not series_fisicas:
        raise ValueError(
            "No quedaron puntos válidos después de convertir "
            "la curva a coordenadas físicas."
        )

    # ================================================================
    # 9. PLACA BASE
    # ================================================================

    # Todas las piezas en relieve (ejes, ticks, números y texto Braille,
    # curvas) se acumulan acá y se sueldan a la placa base de una sola vez
    # al final (ver _ensamblar) en vez de unirse una por una.
    piezas = []

    # Cada cosa de la lámina (un texto, un eje, una curva, una entrada de la
    # leyenda) con el tramo de `piezas` que le corresponde: es lo que la
    # vista previa dibuja y lo que el supervisor puede quitar o mover.
    elementos = []

    def _registrar(id_, clase, desde, **info):
        elementos.append({"id": id_, "clase": clase, "desde": desde, "hasta": len(piezas),
                          "ocultable": False, "movible": False, "editable": None, **info})

    def _texto(id_, clase, celdas, x0, y, tinta, **info):
        """Escribe un texto Braille (x0 = borde izquierdo) salvo que esté
        oculto, corrido si el supervisor lo movió. Devuelve su recuadro."""
        if id_ in ocultos:
            ocultos_info.append({"id": id_, "clase": clase,
                                 "texto": info.get("valor_edicion") or tinta})
            return None
        dx, dy = movidos.get(id_, (0.0, 0.0))
        x0, y = x0 + dx, y + dy
        desde = len(piezas)
        _dibujar_celdas(piezas, celdas, x0 + BORDE_A_CELDA, y)
        recuadro = [x0, y - ALTURA_FILA_BRAILLE / 2,
                    x0 + _ancho_celdas(len(celdas)), y + ALTURA_FILA_BRAILLE / 2]
        _registrar(id_, clase, desde, texto=tinta, recuadro=recuadro, ocultable=True,
                   movible=True, movido=bool(dx or dy), **info)
        return recuadro

    # ================================================================
    # 10. EJES
    # ================================================================

    eje_x_inicio = (izquierda, abajo)
    eje_x_fin = (
        dim_x - derecha,
        abajo
    )

    eje_y_inicio = (izquierda, abajo)
    eje_y_fin = (
        izquierda,
        abajo + alto_plot
    )

    # Ejes continuos, más bajos que las curvas: ver EJE_X_ESTILO / EJE_Y_ESTILO.
    # Los dos arrancan en la misma esquina: la tapa redonda de ahí la pone
    # el eje X; si el eje Y pusiera la suya, serían dos cilindros idénticos
    # uno encima del otro (caras coincidentes).
    desde = len(piezas)
    _agregar_eje(piezas, eje_x_inicio, eje_x_fin, EJE_X_ESTILO)
    _registrar("eje_x", "eje", desde, texto="Eje X")
    desde = len(piezas)
    mismo_inicio = EJE_Y_ESTILO == EJE_X_ESTILO and EJE_Y_ESTILO["patron"] == "solido"
    _agregar_eje(piezas, eje_y_inicio, eje_y_fin, EJE_Y_ESTILO, tapa_inicio=not mismo_inicio)
    _registrar("eje_y", "eje", desde, texto="Eje Y")

    # ================================================================
    # 11. NÚMEROS DE LOS EJES
    # ================================================================
    # Cada número va a la altura (eje Y) o debajo (eje X) de su valor, sin
    # marca que cruce el eje: los segmentos transversales cortaban la línea
    # del eje y desorientaban al seguirla con el dedo. Se escriben solo los
    # números que entran sin tocarse (ver _indices_legibles).
    textos_diseno = []   # dónde quedó cada texto escrito (para la narración)
    x_marcas = [min(max(valor_a_fisico(v, y_min)[0], izquierda), izquierda + ancho_plot)
                for v in valores_x]
    y_marcas = [min(max(valor_a_fisico(x_min, v)[1], abajo), abajo + alto_plot)
                for v in valores_y]

    if incluir_etiquetas:
        con_numero_x = dibujar_x
        for i in con_numero_x:
            inicio_x = min(max(MARGEN_PLACA, x_marcas[i] - anchos_x[i] / 2),
                           dim_x - MARGEN_PLACA - anchos_x[i])
            y_rotulo = abajo - CLEARANCE_BRAILLE
            if rotulos_x[i]:
                k = int(round(reales_x[i]))
                recuadro = _texto(f"cat_{k}", "categoria", celdas_x[i], inicio_x, y_rotulo,
                                  rotulos_x[i]["texto_stl"], editable="texto",
                                  clave_edicion=f"cat_{k}", valor_edicion=categorias_x[k])
                if recuadro:
                    textos_diseno.append(_texto_diseno("categoria", rotulos_x[i], recuadro))
            else:
                # número completo, o su letra (explicada en la leyenda)
                rotulo = letras_x[i] or _rotulo_simple(_texto_numero(reales_x[i], decimales_x))
                recuadro = _texto(f"num_x_{i}", "numero_eje", celdas_x[i], inicio_x, y_rotulo,
                                  rotulo["texto_stl"], valor_edicion=rotulo["texto_original"])
                if recuadro:
                    textos_diseno.append(_texto_diseno("numero_x", rotulo, recuadro))

        con_numero_y = dibujar_y
        for i in con_numero_y:
            inicio_y = max(MARGEN_PLACA, izquierda - CLEARANCE_BRAILLE - anchos_y[i])
            rotulo = rotulos_y[i] or _rotulo_simple(_texto_numero(reales_y[i], decimales_y))
            recuadro = _texto(f"num_y_{i}", "numero_eje", celdas_y[i], inicio_y, y_marcas[i],
                              rotulo["texto_stl"], valor_edicion=rotulo["texto_original"])
            if recuadro:
                textos_diseno.append(_texto_diseno("numero_y", rotulo, recuadro))

        for eje, total, escritos in (("X", len(valores_x), len(con_numero_x)),
                                     ("Y", len(valores_y), len(con_numero_y))):
            if escritos < total:
                avisos.append(
                    f"Eje {eje}: se escribieron {escritos} de {total} números en Braille "
                    "para que no se toquen."
                )

    # ================================================================
    # 11b. TÍTULO Y LETRAS DE LOS EJES
    # ================================================================
    # Título con el número de figura arriba de todo, centrado a la derecha
    # del QR (en hasta TITULO_RENGLONES_MAX renglones). Los ejes llevan solo
    # su letra: "X" a la derecha de la punta del eje X, "Y" un renglón
    # encima de la punta del eje Y; qué es cada uno lo dice la leyenda.
    # (con incluir_etiquetas=False se saltea todo el bloque: el espacio ya
    # quedó reservado, así que la placa no se reacomoda.)
    if incluir_etiquetas:
        if rotulo_titulo:
            dx, dy = movidos.get("titulo", (0.0, 0.0))
            desde = len(piezas)
            cajas = []
            centro = (x_titulos + dim_x - MARGEN_PLACA) / 2
            for celdas, y_fila in zip(rotulo_titulo["renglones"], filas_titulo):
                ancho = _ancho_celdas(len(celdas))
                x0 = min(max(x_titulos, centro - ancho / 2), dim_x - MARGEN_PLACA - ancho) + dx
                y = y_fila + dy
                _dibujar_celdas(piezas, celdas, x0 + BORDE_A_CELDA, y)
                cajas.append((x0, y - ALTURA_FILA_BRAILLE / 2, x0 + ancho, y + ALTURA_FILA_BRAILLE / 2))
            recuadro = [min(c[0] for c in cajas), min(c[1] for c in cajas),
                        max(c[2] for c in cajas), max(c[3] for c in cajas)]
            _registrar("titulo", "titulo", desde, texto=rotulo_titulo["texto_stl"], recuadro=recuadro,
                       ocultable=True, movible=True, movido=bool(dx or dy), editable="texto",
                       clave_edicion="titulo", valor_edicion=titulo_grafico)
            textos_diseno.append(_texto_diseno("titulo", rotulo_titulo, recuadro))

        for clave, letra, celdas, x0, y, titulo_eje in (
                ("titulo_eje_x", "X", CELDAS_X, eje_x_fin[0] + SEPARACION_LETRA_EJE, abajo,
                 titulo_eje_x_txt),
                ("titulo_eje_y", "Y", CELDAS_Y, izquierda - _ancho_celdas(len(CELDAS_Y)) / 2,
                 abajo + alto_plot + INTERLINEA_BRAILLE, titulo_eje_y_txt)):
            if clave in ocultos:
                continue
            recuadro = _texto(clave, "titulo_eje", celdas, x0, y, letra,
                              editable="texto" if titulo_eje else None,
                              clave_edicion=clave if titulo_eje else None, valor_edicion=titulo_eje)
            if recuadro:
                textos_diseno.append(_texto_diseno(clave, {"texto_stl": letra, "identificador": letra,
                                                           "texto_original": titulo_eje}, recuadro))

    # ================================================================
    # 11c. VALORES ANOTADOS JUNTO A LA CURVA EN EL GRÁFICO ORIGINAL
    # ================================================================
    # Los números que el gráfico ya tenía escritos al lado de sus puntos
    # (etiquetas de dato), en Braille y en su lugar. Un número Braille es
    # mucho más grande que el impreso: se prueba en su posición y, si pisa
    # una curva, un eje u otro número, se corre hacia arriba o abajo de a
    # 1,5 mm (hasta 18 mm), o se pone a la izquierda/derecha del punto; si
    # no hay lugar libre cerca, se omite (y se avisa). Puede sobresalir un
    # poco por arriba del gráfico o hacia el margen derecho (un valor
    # anotado en la esquina suele estar ahí), sin tocar la fila de títulos.
    etiquetas_dato = textos.get("etiquetas_dato") or []
    datos_diseno = []
    if incluir_etiquetas and calibrados and etiquetas_dato:
        SEPARACION_CURVA = 2.0
        # tampoco sobre las letras "X" e "Y" de los ejes
        ocupados = [e["recuadro"] for e in elementos if e["id"] in ("titulo_eje_x", "titulo_eje_y")]
        omitidas = 0
        for k_dato, e in enumerate(etiquetas_dato):
            if f"dato_{k_dato}" in ocultos:
                ocultos_info.append({"id": f"dato_{k_dato}", "clase": "dato",
                                     "texto": str(e.get("valor"))})
                continue
            try:
                valor = float(e["valor"])
                x_val, y_val = pixel_a_valor(float(e["px"]), float(e["py"]))
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(valor) and math.isfinite(x_val) and math.isfinite(y_val)):
                continue
            xf, yf = valor_a_fisico(x_val, y_val)
            decimales = _decimales_de(valor)
            ancho = _ancho_numero(valor, decimales) - CELDA_PITCH + ESPACIADO_BRAILLE + DIAM_PUNTO_BRAILLE
            alto = ALTURA_FILA_BRAILLE
            # centrado sobre el punto, o a su izquierda, o a su derecha
            x_max_texto = dim_x - MARGEN_PLACA - ancho
            opciones_x = [min(max(izquierda + 1.0, x), x_max_texto)
                          for x in (xf - ancho / 2, xf - ancho - 2.0, xf + 2.0)]
            colocado = None
            candidatos = [(x0, yf + signo * paso * 1.5)
                          for paso in range(0, 13)
                          for signo in ((1,) if paso == 0 else (1, -1))
                          for x0 in opciones_x]
            for x0, yc in candidatos:
                rect = (x0, yc - alto / 2, x0 + ancho, yc + alto / 2)
                if rect[1] < abajo + 1.0 or rect[3] > abajo + alto_plot + 3.0:
                    continue
                if any(not (rect[2] + 1 < o[0] or o[2] + 1 < rect[0] or
                            rect[3] + 1 < o[1] or o[3] + 1 < rect[1]) for o in ocupados):
                    continue
                if any(_distancia_rect_polilinea(rect, s) < SEPARACION_CURVA for s in series_fisicas):
                    continue
                colocado = rect
                break
            if not colocado:
                omitidas += 1
                continue
            ocupados.append(colocado)
            yc = (colocado[1] + colocado[3]) / 2
            tinta = _texto_numero(valor, decimales)
            recuadro = _texto(f"dato_{k_dato}", "dato", _celdas_numero(valor, decimales),
                              colocado[0], yc, tinta, editable="numero",
                              clave_edicion=f"dato_{k_dato}", valor_edicion=tinta)
            datos_diseno.append({"valor": valor, "recuadro": list(recuadro)})
            textos_diseno.append(_texto_diseno("dato", _rotulo_simple(tinta), recuadro))
        if omitidas:
            avisos.append(
                f"{omitidas} valor(es) anotado(s) junto a la curva no entraron en la lámina "
                "sin pisar una curva u otro número y se omitieron."
            )
        print(f"[STL] Valores junto a la curva: {len(datos_diseno)} escritos, "
              f"{omitidas} omitidos.", flush=True)

    # ================================================================
    # Notas del supervisor (ver NOTA_ANILLO_RADIO): un anillo en el punto
    # que marcó y el texto al lado (derecha, izquierda, arriba o abajo,
    # sin pisar curvas ni otros textos). Si no hay lugar libre, va a la
    # derecha igual y se avisa, para que lo mueva o lo acorte.
    notas_diseno = []
    if incluir_etiquetas:
        ocupados_notas = [list(e["recuadro"]) for e in elementos if e.get("recuadro")]
        max_celdas = int((ancho_plot - ESPACIADO_BRAILLE - DIAM_PUNTO_BRAILLE) // CELDA_PITCH) + 1
        for nota in ajustes.get("notas") or []:
            id_nota = str(nota.get("id") or "")
            texto_nota = " ".join(str(nota.get("texto") or "").split())
            if not re.fullmatch(r"nota_\d+", id_nota) or not texto_nota:
                continue
            if id_nota in ocultos:
                ocultos_info.append({"id": id_nota, "clase": "nota", "texto": texto_nota})
                continue
            try:
                x_val, y_val = pixel_a_valor(float(nota["px"]), float(nota["py"]))
                xf, yf = valor_a_fisico(x_val, y_val)
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            if not (math.isfinite(xf) and math.isfinite(yf)):
                continue
            xf = min(max(izquierda, xf), izquierda + ancho_plot)
            yf = min(max(abajo, yf), abajo + alto_plot)
            # el anillo, en el punto exacto
            desde = len(piezas)
            vertices = [(xf + NOTA_ANILLO_RADIO * math.cos(2 * math.pi * k / NOTA_ANILLO_LADOS),
                         yf + NOTA_ANILLO_RADIO * math.sin(2 * math.pi * k / NOTA_ANILLO_LADOS))
                        for k in range(NOTA_ANILLO_LADOS + 1)]
            _agregar_cadena(piezas, list(zip(vertices, vertices[1:])), NOTA_ANILLO_LINEA, RELIEVE_LINEA)
            _registrar(f"{id_nota}_punto", "nota_punto", desde, texto=texto_nota)
            # el texto, en hasta NOTA_RENGLONES_MAX renglones
            renglones = partir_en_renglones(_celdas_braille_mixto(texto_nota), max_celdas)
            if len(renglones) > NOTA_RENGLONES_MAX:
                avisos.append(f"La nota «{texto_nota[:40]}» es muy larga para la lámina: "
                              f"se escriben sus primeros {NOTA_RENGLONES_MAX} renglones. Acórtala.")
                renglones = renglones[:NOTA_RENGLONES_MAX]
            ancho = max(_ancho_celdas(len(r)) for r in renglones)
            paso_renglon = ALTURA_FILA_BRAILLE + 2.0
            alto = ALTURA_FILA_BRAILLE + paso_renglon * (len(renglones) - 1)
            hueco = NOTA_ANILLO_RADIO + 1.5
            x_min_t, x_max_t = MARGEN_PLACA, dim_x - MARGEN_PLACA - ancho
            candidatos = [(xf + hueco, yf - alto / 2), (xf - hueco - ancho, yf - alto / 2),
                          (xf - ancho / 2, yf + hueco), (xf - ancho / 2, yf - hueco - alto)]
            candidatos += [(x0, y0 + signo * k * 1.5) for k in range(1, 9) for signo in (1, -1)
                           for x0, y0 in candidatos[:2]]
            libre = None
            for x0, y0 in candidatos:
                x0 = min(max(x_min_t, x0), x_max_t)
                rect = (x0, y0, x0 + ancho, y0 + alto)
                if rect[1] < abajo + 0.5 or rect[3] > abajo + alto_plot + 3.0:
                    continue
                if any(not (rect[2] + 1 < o[0] or o[2] + 1 < rect[0] or
                            rect[3] + 1 < o[1] or o[3] + 1 < rect[1]) for o in ocupados_notas):
                    continue
                if _distancia_rect_polilinea(rect, vertices) < 1.0:
                    continue
                if any(_distancia_rect_polilinea(rect, s_) < 2.0 for s_ in series_fisicas):
                    continue
                libre = rect
                break
            if libre is None:
                x0 = min(max(x_min_t, xf + hueco), x_max_t)
                libre = (x0, yf - alto / 2, x0 + ancho, yf + alto / 2)
                avisos.append(f"La nota «{texto_nota[:40]}» no entra junto a su punto sin pisar "
                              "una curva u otro texto: muévela o acórtala.")
            dx, dy = movidos.get(id_nota, (0.0, 0.0))
            x0, y_arriba = libre[0] + dx, libre[3] + dy
            desde = len(piezas)
            for k, r in enumerate(renglones):
                yc = y_arriba - ALTURA_FILA_BRAILLE / 2 - k * paso_renglon
                _dibujar_celdas(piezas, r, x0 + BORDE_A_CELDA, yc)
            recuadro = [x0, y_arriba - alto, x0 + ancho, y_arriba]
            ocupados_notas.append(list(recuadro))
            _registrar(id_nota, "nota", desde, texto=texto_nota, recuadro=recuadro,
                       ocultable=True, movible=True, movido=bool(dx or dy),
                       editable="texto", clave_edicion=id_nota, valor_edicion=texto_nota)
            textos_diseno.append(_texto_diseno("nota", _rotulo_simple(texto_nota), recuadro))
            notas_diseno.append({"id": id_nota, "texto": texto_nota, "recuadro": recuadro,
                                 "punto_mm": [round(xf, 2), round(yf, 2)],
                                 "valor_x": x_val if calibrados else None,
                                 "valor_y": y_val if calibrados else None})

    # ================================================================
    # 12. DIBUJAR TODAS LAS SERIES
    # ================================================================
    # Cada serie usa una textura distinta (sólida / rayada / punteada) para
    # que, con más de una curva en la misma placa, se puedan distinguir al
    # tacto — antes todas se dibujaban idénticas pese a que el segmentador
    # ya avisa que "cada serie necesita su propia textura".

    # La textura va por la posición ORIGINAL de la serie (no por el orden
    # entre las que se pudieron dibujar), así coincide con la leyenda.
    for indice, puntos_stl in zip(indices_fisicas, series_fisicas) if modo_barras else ():
        desde = len(piezas)
        for j, i, x0b, y0b, x1b, y1b, v in barras_fisicas:
            if j == indice:
                agregar_barra(piezas, x0b, y0b, x1b, y1b, indice)
        sid = ids_series[indice]
        _registrar(f"serie_{sid}", "serie", desde, texto=nombres_series[indice],
                   textura=_estilos[indice % len(_estilos)]["nombre"],
                   ocultable=len(series_fisicas) > 1, editable="texto",
                   clave_edicion=f"serie_{sid}", valor_edicion=nombres_series[indice])
    if modo_barras and incluir_etiquetas:
        # el valor de cada barra, en Braille, a 3 mm de su extremo (si entra
        # sobre su barra sin tocar la vecina); el supervisor lo puede corregir
        sin_lugar = 0
        for j, i, x0b, y0b, x1b, y1b, v in barras_fisicas:
            sid = ids_series[j]
            dec = _decimales_de(v)
            celdas = _celdas_numero(v, dec)
            ancho_v = _ancho_celdas(len(celdas))
            # con una serie, el número puede ocupar todo el ancho de su categoría
            limite = (franja - 1.0) if k_series == 1 else (x1b - x0b) + BARRA_ENTRE_SERIES - 0.5
            if ancho_v > limite:
                sin_lugar += 1
                continue
            arriba = y1b >= y0b
            y_val = (y1b + BARRA_VALOR_SEPARACION + ALTURA_FILA_BRAILLE / 2 if arriba
                     else y1b - BARRA_VALOR_SEPARACION - ALTURA_FILA_BRAILLE / 2)
            tinta = _texto_numero(v, dec)
            recuadro = _texto(f"valor_{sid}_{i}", "valor_barra", celdas, (x0b + x1b) / 2 - ancho_v / 2,
                              y_val, tinta, editable="numero", clave_edicion=f"barra_{sid}_{i}",
                              valor_edicion=tinta)
            if recuadro:
                textos_diseno.append(_texto_diseno("valor_barra", _rotulo_simple(tinta), recuadro))
        if sin_lugar:
            avisos.append(f"{sin_lugar} valor(es) de barra no entran sobre su barra en Braille: "
                          "se escuchan con el QR.")

    for indice, puntos_stl in () if modo_barras else zip(indices_fisicas, series_fisicas):
        estilo = _ESTILOS_SERIE[indice % len(_ESTILOS_SERIE)]
        desde = len(piezas)
        agregar_funcion(
            piezas,
            puntos_stl,
            diametro=estilo["diametro"],
            altura=estilo["altura"],
            patron=estilo["patron"],
        )
        sid = ids_series[indice]
        _registrar(f"serie_{sid}", "serie", desde, texto=nombres_series[indice],
                   textura=estilo["nombre"], ocultable=len(series_fisicas) > 1, editable="texto",
                   clave_edicion=f"serie_{sid}", valor_edicion=nombres_series[indice])
        print(
            f"[STL] Serie {indice + 1} ('{nombres_series[indice]}') dibujada con "
            f"textura '{estilo['nombre']}' (patrón {estilo['patron']}).",
            flush=True,
        )

    # ================================================================
    # 12b. LEYENDA (abajo, en el espacio que sobra)
    # ================================================================
    # Primero qué es cada eje ("X- Mes", "Y- Temperatura"), después las
    # texturas de las series (con 2 o más): "Leyenda 1", "Leyenda 2"...
    # Renglones de INTERLINEA_BRAILLE.
    leyenda_diseno, leyenda_ejes_diseno = [], []
    recuadros_entrada = {}
    inicio_entrada = {}
    for r, renglon in enumerate(renglones_leyenda):
        y_fila = y_leyenda - r * INTERLINEA_BRAILLE
        for pieza in renglon:
            inicio_entrada.setdefault(pieza["entrada"], len(piezas))
            x = MARGEN_PLACA + pieza["dx"]
            if pieza["serie"] is not None and modo_barras:
                agregar_barra(piezas, x, y_fila - 2.5, x + LEYENDA_MUESTRA, y_fila + 2.5, pieza["serie"])
            elif pieza["serie"] is not None:
                estilo = _ESTILOS_SERIE[pieza["serie"] % len(_ESTILOS_SERIE)]
                r_tapa = estilo["diametro"] / 2   # la tapa redondeada no sale del margen
                agregar_funcion(
                    piezas, [(x + r_tapa, y_fila), (x + LEYENDA_MUESTRA - r_tapa, y_fila)],
                    diametro=estilo["diametro"], altura=estilo["altura"], patron=estilo["patron"],
                )
            if pieza["prefijo"]:
                _dibujar_celdas(piezas, pieza["prefijo"], x + BORDE_A_CELDA, y_fila)
            _dibujar_celdas(piezas, pieza["celdas"], x + pieza["sangria"] + BORDE_A_CELDA, y_fila)
            fin = x + pieza["sangria"] + _ancho_celdas(len(pieza["celdas"]))
            caja = [x, y_fila - ALTURA_FILA_BRAILLE / 2, fin, y_fila + ALTURA_FILA_BRAILLE / 2]
            previa = recuadros_entrada.get(pieza["entrada"])
            recuadros_entrada[pieza["entrada"]] = caja if previa is None else [
                min(previa[0], caja[0]), min(previa[1], caja[1]),
                max(previa[2], caja[2]), max(previa[3], caja[3])]

    # las piezas de una entrada son consecutivas (renglones seguidos)
    n_ejes = len(leyenda_ejes)
    orden = sorted(inicio_entrada)
    for pos, k in enumerate(orden):
        desde = inicio_entrada[k]
        hasta = inicio_entrada[orden[pos + 1]] if pos + 1 < len(orden) else len(piezas)
        if k < n_ejes:
            a = leyenda_ejes[k]
            info = {"id": f"leyenda_eje_{a['identificador'].lower()}",
                    "texto": f"{a['identificador']}- {a['texto']}", "editable": "texto",
                    "clave_edicion": a["clave"], "valor_edicion": a["texto"]}
        else:
            indice, nombre = series_leyenda[k - n_ejes]
            sid = ids_series[indice]
            info = {"id": f"leyenda_serie_{sid}", "texto": f"Leyenda {indice + 1}: {nombre} (textura "
                    f"{_estilos[indice % len(_estilos)]['nombre']})",
                    "ocultable": True, "editable": "texto",
                    "clave_edicion": f"serie_{sid}", "valor_edicion": nombre}
        elementos.append({"clase": "leyenda", "desde": desde, "hasta": hasta,
                          "ocultable": False, "movible": False, "editable": None,
                          "recuadro": recuadros_entrada[k], **info})

    for k, a in enumerate(leyenda_ejes):
        if k in recuadros_entrada:
            leyenda_ejes_diseno.append({"eje": a["identificador"], "texto": a["texto"],
                                        "recuadro": recuadros_entrada[k]})
    for k, (indice, nombre) in enumerate(series_leyenda, start=n_ejes):
        if k in recuadros_entrada:
            x0, y0, _, y1 = recuadros_entrada[k]
            y_muestra = (y0 + y1) / 2 if y1 - y0 <= ALTURA_FILA_BRAILLE + 1e-6 else y1 - ALTURA_FILA_BRAILLE / 2
            leyenda_diseno.append({
                "indice": indice,
                "etiqueta": f"Leyenda {indice + 1}",
                "nombre": nombre,
                "textura": _estilos[indice % len(_estilos)]["nombre"],
                "muestra": [(x0, y_muestra), (x0 + LEYENDA_MUESTRA, y_muestra)],
                "recuadro": recuadros_entrada[k],
                "recortado": False,
            })
    # Lo que en la placa va con una letra: su significado NO se imprime, va
    # en el QR (narracion.exportar_datos_lamina) para Hand_Tracking y el
    # modo exploración.
    abreviaturas_diseno = [{"identificador": a["identificador"], "texto": a["texto"],
                            "donde": a["donde"], "recuadro": None} for a in leyenda_letras]
    if renglones_leyenda:
        print(f"[STL] Leyenda abajo: {len(leyenda_ejes_diseno)} eje(s), {len(leyenda_diseno)} "
              f"textura(s), {len(renglones_leyenda)} renglón(es); {len(abreviaturas_diseno)} letra(s) "
              "explicadas solo en el QR.",
              flush=True)

    # ================================================================
    # 12b'. PÁGINA Y FIGURA (esquina inferior derecha)
    # ================================================================
    if esquina_txt:
        celdas_esq = _celdas_braille_mixto(esquina_txt)
        ancho_esq = _ancho_celdas(len(celdas_esq))
        recuadro = _texto("ubicacion", "ubicacion", celdas_esq, dim_x - MARGEN_PLACA - ancho_esq,
                          MARGEN_PLACA + ALTURA_FILA_BRAILLE / 2, esquina_txt)
        if recuadro:
            textos_diseno.append(_texto_diseno("ubicacion", _rotulo_simple(esquina_txt), recuadro))

    # ================================================================
    # 12c. QR (esquina superior izquierda, en el lugar reservado en 6b)
    # ================================================================
    qr_info = None
    if hay_qr:
        qr_x = MARGEN_PLACA
        qr_y = y_tope - qr_lado
        desde = len(piezas)
        qr_info = agregar_qr(piezas, url_qr, qr_x, qr_y, lado=qr_lado, altura=QR_ALTURA)
        if qr_info:
            _registrar("qr", "qr", desde, texto="Código QR",
                       recuadro=[qr_x, qr_y, qr_x + qr_lado, qr_y + qr_lado])

    if diseno is not None:
        diseno.update({
            "placa": {"ancho_mm": dim_x, "alto_mm": dim_y, "chaflan_mm": chaflan,
                      "contorno": [list(p) for p in contorno_placa(dim_x, dim_y, chaflan, PLACA_RADIO_ESQUINA)]},
            "area": {"izquierda": izquierda, "abajo": abajo, "ancho": ancho_plot, "alto": alto_plot},
            # zona del gráfico (arriba, con títulos y rótulos) y de la leyenda
            # (abajo): [x0, y0, x1, y1] en mm
            "zonas": {
                "grafico": [MARGEN_PLACA, abajo - bajo_plot, dim_x - MARGEN_PLACA, y_tope],
                "leyenda": [MARGEN_PLACA, MARGEN_PLACA, dim_x - MARGEN_PLACA,
                            abajo - bajo_plot - CLEARANCE_BRAILLE],
            },
            # en el espacio del eje: log10(valor) si la escala es "log"
            "dominio": {"x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max,
                        "calibrado": calibrados,
                        "escala_x": "log" if log_x else "lineal",
                        "escala_y": "log" if log_y else "lineal"},
            "ejes": {"x": [eje_x_inicio, eje_x_fin], "y": [eje_y_inicio, eje_y_fin]},
            "series": [{
                "indice": indice,
                "nombre": nombres_series[indice],
                "nombre_leido": bool((nombres_leidos[indice] or "").strip()),
                "textura": _estilos[indice % len(_estilos)]["nombre"],
                "puntos_mm": [tuple(p) for p in puntos_stl],
            } for indice, puntos_stl in zip(indices_fisicas, series_fisicas)],
            "leyenda": leyenda_diseno,
            # "X- Mes", "Y- Temperatura": qué es cada eje (en el gráfico, su letra)
            "leyenda_ejes": leyenda_ejes_diseno,
            # "Figura 4" (o "Página 3"), delante del título
            "figura": figura_txt,
            # lo que en la placa va con una letra (categorías, números que no
            # entraban): "identificador" y qué significa. No se imprime: va
            # en el QR ("recuadro" es siempre None)
            "abreviaturas": abreviaturas_diseno,
            # cada texto escrito (títulos, categorías): qué dice y dónde
            "textos": textos_diseno,
            "etiquetas_dato": datos_diseno,
            # notas del supervisor: texto, dónde quedó y el punto que marcan
            "notas": notas_diseno,
            # gráfico de barras: cada barra (serie, categoría, valor, recuadro en mm)
            "tipo_grafica": "barras" if modo_barras else "lineas",
            "barras": [{"serie": j, "categoria": i, "valor": v,
                        "recuadro": [min(x0b, x1b), min(y0b, y1b), max(x0b, x1b), max(y0b, y1b)]}
                       for j, i, x0b, y0b, x1b, y1b, v in barras_fisicas],
            # QR en relieve (None si no se pidió): esquina, lado y URL
            "qr": qr_info,
            "avisos": avisos,
            # vista previa: cada cosa en relieve con sus primitivas (mm)
            "elementos": [{
                **{k: v for k, v in e.items() if k not in ("desde", "hasta")},
                "primitivas": [_primitiva_json(p) for p in piezas[e["desde"]:e["hasta"]]],
            } for e in elementos],
            "ocultos": ocultos_info,
        })

    if archivo_salida is None:      # solo vista previa
        return None

    # ================================================================
    # 13. ENSAMBLAR Y EXPORTAR
    # ================================================================
    # Una sola concatenación de la placa base con todas las piezas juntas
    # (no unión booleana una por una): ver _ensamblar más arriba.

    print(f"[STL] Ensamblando {len(piezas)} piezas en relieve...", flush=True)
    modelo = _malla_prisma(contorno_placa(dim_x, dim_y, chaflan, PLACA_RADIO_ESQUINA), BASE_THICKNESS)
    triangulos = _ensamblar(modelo, piezas)
    _guardar_stl(triangulos, archivo_salida)

    print(
        f"[STL] Modelo táctil generado: {archivo_salida}",
        flush=True
    )

    return triangulos
