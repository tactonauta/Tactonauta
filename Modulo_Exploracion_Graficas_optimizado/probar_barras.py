#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PROBAR BARRAS  ·  gráficos de barras, sin cámara
================================================

    py probar_barras.py                   (deben salir todas correctas)
    py probar_barras.py otra_grafica.csv  (además, describe cómo queda ese archivo)

Usa datos_graficas/ejemplo_barras.csv: el formato del Gráfico I.15 de tactonauta (puntas de
barra como "punto", "curvas" entre puntas). Comprueba que:
  · se reconoce como gráfico de barras y cada punta se vuelve una barra desde la línea base;
  · se quitan las "curvas" entre puntas (no están impresas) y se lee el valor exacto (4,2, no 4);
  · con la yema sobre una barra se dice esa barra (lado a lado y superpuestas), en el hueco
    entre categorías no se dice ninguna, y las etiquetas y marcas siguen sonando;
  · las gráficas de líneas de datos_graficas/ quedan como antes;
  · también valen barras horizontales y filas "barra" con su recuadro.
"""

import glob
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import explorador_graficas_gui_qr as eg  # noqa: E402
import interaccion as ia  # noqa: E402

EJEMPLO = os.path.join(AQUI, "datos_graficas", "ejemplo_barras.csv")
resultados = []


def comprobar(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"  {'ok   ' if ok else 'FALLA'}  {nombre}" + (f"  ({detalle})" if detalle else ""))


def leer(ruta, **ajustes):
    viejos = dict(eg.AJUSTES_CARGA)
    eg.AJUSTES_CARGA.update(ajustes)
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            return eg.interpretar_csv(f.read())
    finally:
        eg.AJUSTES_CARGA.clear()
        eg.AJUSTES_CARGA.update(viejos)


def toca(datos, x, y):
    it = ia.Interaccion(None, {})
    it.configurar(datos, None)
    e = it._buscar(x, y)
    return e


def barras(d):
    return {e["id"]: e for e in d.elementos if e["tipo"] == "barra"}


def main():
    print("1. El Gráfico I.15 (barras de 2 series, puntas en el mismo sitio)")
    d = leer(EJEMPLO)
    b = barras(d)
    comprobar("se reconoce como gráfico de barras", d.tipo_grafica == "barras")
    comprobar("10 barras (una por punta) y ningún punto", len(b) == 10 and d.contar("punto") == 0)
    comprobar("sin las 'curvas' entre puntas", d.contar("curva") == 0)
    comprobar("valor exacto en la voz", b["s1_p1"]["texto"] == "2000-2009. América Latina: 4,2.", b["s1_p1"]["texto"])
    a, bb = b["s1_p1"], b["s2_p1"]
    comprobar("las barras arrancan en la línea base (valor 0, y = 142,7 mm)",
              abs(a["y2"] - 142.7) < 0.3 and abs(bb["y2"] - 142.7) < 0.3, f"{a['y2']:.1f} / {bb['y2']:.1f}")
    comprobar("y llegan a su punta", abs(a["y1"] - 117.7) < 0.01 and abs(bb["y1"] - 132.0) < 0.01)
    comprobar("lado a lado: 2000-2009 a la izquierda y Serie B a la derecha del centro 51,8",
              a["x2"] <= 51.8 + 1e-6 and bb["x1"] >= 51.8 - 1e-6, f"{a['x1']:.1f}-{a['x2']:.1f} | {bb['x1']:.1f}-{bb['x2']:.1f}")
    # Como generador_stl.py: franja 32 mm → hueco 6, paso min(10, 26/2) = 10, barras de 9 mm y 1 mm entre ellas.
    comprobar("mismas medidas que la lámina de Puntito (barras de 9 mm, 1 mm entre series)",
              abs((a["x2"] - a["x1"]) - 9.0) < 0.1 and abs((bb["x1"] - a["x2"]) - 1.0) < 0.1
              and abs(a["x1"] - (51.8 - 9.5)) < 0.1, f"ancho {a['x2'] - a['x1']:.2f}, hueco {bb['x1'] - a['x2']:.2f}")
    comprobar("las categorías se leen con el nombre primero",
              any(e["texto"] == "América Latina. Letra A." for e in d.elementos))
    comprobar("el resumen explica cómo están las barras", "una al lado de la otra" in d.resumen())
    comprobar("el aviso de carga cuenta barras", d.resumen_corto().endswith("10 barras"), d.resumen_corto())

    def id_en(x, y, datos=d):
        e = toca(datos, x, y)
        return e["id"] if e is not None else None
    comprobar("yema en la mitad izquierda de América Latina, abajo → 2000-2009", id_en(46.0, 138.0) == "s1_p1")
    comprobar("en el milímetro entre las dos barras: la más cercana (sin silencio)", id_en(51.8, 138.0) in ("s1_p1", "s2_p1"))
    comprobar("a 5 mm a la derecha de la barra Serie B (hueco entre grupos) → nada",
              id_en(51.8 + 9.5 + 5.0, 128.0) is None, str(id_en(51.8 + 9.5 + 5.0, 128.0)))
    comprobar("yema en la mitad derecha, abajo → Serie B", id_en(57.0, 138.0) == "s2_p1")
    comprobar("yema en lo alto de la barra 2000-2009 → 2000-2009", id_en(46.0, 119.0) == "s1_p1")
    comprobar("encima de la Serie B pero sin barra → nada", id_en(57.0, 120.0) is None, str(id_en(57.0, 120.0)))
    comprobar("en el hueco entre dos categorías → nada", id_en(67.8, 130.0) is None, str(id_en(67.8, 130.0)))
    comprobar("la letra de la categoría, bajo el eje → la categoría", id_en(51.8, 152.2) == "texto_1")
    comprobar("una marca del eje vertical → la marca", id_en(21.0, 118.9) == "texto_8")
    comprobar("la leyenda → la leyenda", id_en(50.0, 168.0) == "leyenda_1")

    print("2. Las mismas barras, superpuestas (\"barras_disposicion\": \"superpuestas\")")
    s = leer(EJEMPLO, barras_disposicion="superpuestas")
    comprobar("el resumen lo dice", "una delante de" in s.resumen())
    comprobar("abajo, donde se superponen → la más baja (Serie B)", id_en(51.8, 138.0, s) == "s2_p1")
    comprobar("más arriba, solo la alta → 2000-2009", id_en(51.8, 122.0, s) == "s1_p1")

    print("3. Otros casos")
    t = leer(EJEMPLO, barras_tendencias=True)
    comprobar("\"barras_tendencias\": true conserva las curvas", t.contar("curva") == 8)
    lineas = []
    for r in sorted(glob.glob(os.path.join(AQUI, "datos_graficas", "*.csv"))):
        if os.path.basename(r) == "ejemplo_barras.csv":
            continue
        try:
            g = leer(r)
        except eg.ErrorDatos:
            continue
        lineas.append((os.path.basename(r), g))
    comprobar("las gráficas de líneas siguen siendo de líneas",
              lineas and all(g.tipo_grafica == "lineas" and g.contar("barra") == 0 for _n, g in lineas),
              ", ".join(f"{n}: {g.contar('punto')} puntos" for n, g in lineas))
    f = leer(EJEMPLO, tipo_grafica="lineas")
    comprobar("\"tipo_grafica\": \"lineas\" lo deja como antes", f.tipo_grafica == "lineas" and f.contar("punto") == 10)

    # Barras horizontales: el valor crece hacia la derecha desde x = 40.
    filas = ["tipo,id,serie,x1_mm,y1_mm,x2_mm,y2_mm,valor_x,valor_y,tendencia,texto",
             "placa,placa,,0,0,220,220,,,,esquina superior izquierda",
             "descripcion,descripcion,,,,,,,,,Ventas. Gráfico de barras horizontales con 3 categorías.",
             "punto,p1,,100,50,,,0,6,,Norte: 6.", "punto,p2,,70,80,,,1,3,,Sur: 3.",
             "punto,p3,,140,110,,,2,10,,Este: 10.",
             "eje,eje_y,,40,30,40,130,,,,Eje vertical."]
    h = eg.interpretar_csv("\n".join(filas))
    p1 = barras(h)["p1"]
    comprobar("barras horizontales: desde x = 40 hasta la punta",
              abs(p1["x1"] - 40) < 0.5 and abs(p1["x2"] - 100) < 0.01 and p1["y1"] < 50 < p1["y2"],
              f"x {p1['x1']:.1f}-{p1['x2']:.1f}, y {p1['y1']:.1f}-{p1['y2']:.1f}")
    comprobar("y se tocan", id_en(70, 50, h) == "p1" and id_en(120, 50, h) is None)
    filas = ["tipo,id,serie,x1_mm,y1_mm,x2_mm,y2_mm,valor_x,valor_y,tendencia,texto",
             "placa,placa,,0,0,220,220,,,,esquina superior izquierda",
             "barra,b1,Ventas,40,60,60,140,0,8,,Ventas. Enero: 8.",
             "barra,b2,Ventas,80,100,100,140,1,4,,Ventas. Febrero: 4."]
    r = eg.interpretar_csv("\n".join(filas))
    comprobar("filas \"barra\" con su recuadro se usan tal cual",
              r.tipo_grafica == "barras" and barras(r)["b1"]["x1"] == 40 and id_en(50, 120, r) == "b1")

    for ruta in sys.argv[1:]:
        g = leer(ruta)
        print(f"\n{ruta}: {g.tipo_grafica}, {g.resumen_corto()}")
        print("  " + g.resumen())
        for e in g.elementos:
            if e["tipo"] == "barra":
                print(f"  {e['id']}: x {e['x1']:.1f}-{e['x2']:.1f}, y {e['y1']:.1f}-{e['y2']:.1f} · {e['texto']}")

    print()
    print(f"{sum(resultados)} de {len(resultados)} pruebas correctas.")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
