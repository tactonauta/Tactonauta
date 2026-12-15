#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pruebas de las órdenes de voz (ordenes_voz.py), sin micrófono.

    python probar_ordenes_voz.py

· Siempre: cómo se interpreta un resultado de Vosk, la protección contra el eco y la gramática.
· En macOS, si están vosk y el modelo de voz (carpeta modelos), además se generan audios con
  las voces del sistema ("say") y se mide: órdenes dichas por 5 voces distintas, y frases de la
  propia narración y de una conversación que NO deben tomarse por órdenes.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
import wave

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import ordenes_voz as ov  # noqa: E402

PRUEBAS = []


def prueba(f):
    PRUEBAS.append(f)
    return f


def res(*palabras):
    """Resultado de Vosk: res(("qué", 1.0), ("es", 1.0), ...)."""
    return {"text": " ".join(p for p, _c in palabras),
            "result": [{"word": p, "conf": c} for p, c in palabras]}


@prueba
def interpreta_las_ordenes():
    assert ov.interpretar(res(("qué", 1.0), ("es", 1.0), ("esto", 1.0))) == "que_es"
    assert ov.interpretar(res(("qué", 0.8), ("hay", 1.0), ("aquí", 1.0))) == "que_es"
    assert ov.interpretar(res(("repite", 1.0))) == "repetir"
    assert ov.interpretar(res(("otra", 0.97), ("lámina", 1.0))) == "otra"
    assert ov.interpretar(res(("silencio", 1.0))) == "silencio"
    assert ov.interpretar(res(("ayuda", 1.0))) == "ayuda"
    assert ov.interpretar(res(("empieza", 1.0))) == "empezar"
    # Una palabra suelta delante (la voz de otra persona, un ruido) no estorba.
    assert ov.interpretar(res(("los", 0.21), ("otra", 1.0), ("lámina", 1.0))) == "otra"
    assert ov.interpretar(res(("[unk]", 0.7), ("es", 1.0), ("esto", 1.0))) == "que_es"


@prueba
def rechaza_lo_que_no_es_una_orden():
    assert ov.interpretar(res(("otra", 0.56), ("lámina", 0.73))) is None      # poca confianza
    assert ov.interpretar(res(("qué", 1.0), ("es", 1.0))) is None              # "qué es" a secas
    assert ov.interpretar(res(("lámina", 1.0), ("otra", 1.0))) is None         # desordenado
    assert ov.interpretar(res(("repetir", 1.0))) is None                       # palabra de la narración
    assert ov.interpretar({"text": ""}) is None and ov.interpretar({}) is None
    assert ov.interpretar(res(("repite", 1.0)), ignorar={"repetir"}) is None


@prueba
def gramatica_cerrada():
    g = ov.gramatica()
    assert g[-1] == "[unk]" and len(g) == len(set(g))
    for d in ov.ORDENES.values():
        for f in d["frases"]:
            assert f in g
            # Las claves salen de la propia frase (sin acentos).
            assert any(" ".join(c) in ov.normalizar(f) for c in d["claves"]), f
    assert "repite" not in ov.SENUELOS and "silencio" not in ov.SENUELOS


@prueba
def no_toma_el_eco_por_una_orden():
    oidas = []
    o = ov.OrdenesVoz({"depurar_voz": False}, oidas.append)
    o.oido(ov.AYUDA_ORDENES)                         # la ayuda nombra las órdenes por los altavoces
    eco = o.en_eco()
    assert {"que_es", "repetir", "otra", "silencio"} <= eco, eco
    assert o.procesar(res(("repite", 1.0))) is None and oidas == []
    assert o.procesar(res(("ayuda", 1.0))) == "ayuda" and oidas == ["ayuda"]   # no la nombra
    import time
    assert o.en_eco(time.monotonic() + 60) == set()  # cuando termina la frase, ya cuentan
    o.oido("Punto 3 de la serie Lima: marzo, 18 grados.")  # no nombra ninguna orden
    o._recientes.clear()
    o.oido("Punto 3 de la serie Lima: marzo, 18 grados.")
    assert o.procesar(res(("silencio", 1.0))) == "silencio" and oidas[-1] == "silencio"


@prueba
def ruta_del_modelo():
    assert ov.ruta_modelo_voz({}).endswith(os.path.join("modelos", ov.NOMBRE_MODELO_VOZ))
    assert ov.ruta_modelo_voz({"modelo_voz": "~/mi_modelo"}) == os.path.expanduser("~/mi_modelo")
    try:
        ov.asegurar_modelo_voz({"modelo_voz": "/no/existe"})
    except OSError:
        pass
    else:
        raise AssertionError("debía fallar con un modelo inexistente")


@prueba
def zip_con_rutas_peligrosas_no_se_extrae():
    import zipfile
    import io
    from unittest import mock
    carpeta = tempfile.mkdtemp()
    try:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../fuera.txt", "x")
        datos = buf.getvalue()

        class Respuesta(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(ov, "CARPETA_MODELOS", carpeta), \
                mock.patch.object(ov.urllib.request, "urlopen", lambda *a, **k: Respuesta(datos)):
            try:
                ov.asegurar_modelo_voz({})
            except OSError as e:
                assert "no permitida" in str(e), e
            else:
                raise AssertionError("debía rechazar el zip")
        assert not os.path.exists(os.path.join(os.path.dirname(carpeta), "fuera.txt"))
        assert not any(f.endswith(".parcial") for f in os.listdir(carpeta))
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


# ------------------------------------------------------------
# Con audio (macOS + vosk + modelo)
# ------------------------------------------------------------
ORDENES_DICHAS = {"qué es esto": "que_es", "qué hay aquí": "que_es", "repite": "repetir",
                  "otra lámina": "otra", "silencio": "silencio", "ayuda": "ayuda"}
VOCES = ("Paulina", "Mónica", "Eddy (Español (México))", "Flo (Español (España))", "Grandpa (Español (México))")
NO_SON_ORDENES = (
    "El eje horizontal muestra los meses del año.",
    "Punto 3 de la serie Lima: marzo, 18 grados.",
    "Eje vertical: temperatura en grados Celsius.",
    "Ya puedes explorar. Deja el dedo quieto sobre la lámina para escuchar lo que hay debajo.",
    "Fuera de la placa.",
    "Gráfica de líneas con dos series: Lima y Cusco.",
    "Estoy buscando el código QR de la lámina. Ponla frente a la cámara.",
    "Mantén pulsada una tecla para cambiar de lámina.",
    "Cruce con Cusco.",
    "Tramo de la serie Cusco, subiendo de 10 a 14 grados.",
    "Barra de la serie América Latina: 4,2.",
    "Toca cualquier tecla para repetir la descripción de la gráfica.",
    "Gráfica cargada: temperatura promedio mensual.",
    "Leyenda: línea continua, Lima; línea punteada, Cusco.",
    "No veo tu mano. Colócala frente a la cámara, sobre la gráfica.",
    "Aquí no hay nada. Mueve el dedo hacia una línea, un punto o un eje.",
    # conversación alrededor
    "A ver, espera un momento, ya vuelvo.",
    "Sí, ya entendí, gracias.",
    "Esta curva sube mucho en julio.",
    "Mira, aquí está el eje de los meses.",
)


def _audio_disponible():
    if sys.platform != "darwin" or shutil.which("say") is None:
        return None, "solo en macOS (usa las voces del sistema)"
    try:
        import vosk  # noqa: F401
    except ImportError:
        return None, "falta vosk"
    ruta = ov.ruta_modelo_voz({})
    if not ov.modelo_valido(ruta):
        return None, f"falta el modelo de voz en {ruta} (se descarga al abrir el programa)"
    return ruta, ""


def _oir(modelo, archivo):
    import vosk
    w = wave.open(archivo)
    r = vosk.KaldiRecognizer(modelo, w.getframerate(), json.dumps(ov.gramatica(), ensure_ascii=False))
    r.SetWords(True)
    resultados = []
    while True:
        d = w.readframes(3200)
        if not d:
            break
        if r.AcceptWaveform(d):
            resultados.append(json.loads(r.Result()))
    resultados.append(json.loads(r.FinalResult()))
    return [o for o in (ov.interpretar(x) for x in resultados) if o]


@prueba
def con_audio_reconoce_y_no_inventa():
    ruta, motivo = _audio_disponible()
    if ruta is None:
        print(f"         (se salta la prueba con audio: {motivo})")
        return
    import vosk
    vosk.SetLogLevel(-1)
    modelo = vosk.Model(ruta)
    carpeta = tempfile.mkdtemp()
    try:
        aciertos, total, fallos = 0, 0, []
        for voz in VOCES:
            for frase, orden in ORDENES_DICHAS.items():
                f = os.path.join(carpeta, f"o{total}.wav")
                subprocess.run(["say", "-v", voz, "-o", f, "--data-format=LEI16@16000", frase], check=True)
                total += 1
                oido = _oir(modelo, f)
                if oido == [orden]:
                    aciertos += 1
                else:
                    fallos.append((frase, voz, oido))
        falsas = []
        for i, frase in enumerate(NO_SON_ORDENES):
            f = os.path.join(carpeta, f"n{i}.wav")
            subprocess.run(["say", "-v", "Paulina", "-o", f, "--data-format=LEI16@16000", frase], check=True)
            oido = _oir(modelo, f)
            if oido:
                falsas.append((frase, oido))
        print(f"         órdenes reconocidas {aciertos}/{total} · órdenes falsas {len(falsas)}/{len(NO_SON_ORDENES)}")
        for x in fallos:
            print("           no reconocida:", x)
        for x in falsas:
            print("           FALSA:", x)
        assert aciertos >= 0.9 * total and not falsas
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


def main():
    fallos = 0
    for f in PRUEBAS:
        try:
            f()
            print(f"  ok     {f.__name__}")
        except Exception:
            fallos += 1
            print(f"  FALLA  {f.__name__}")
            traceback.print_exc()
    print(f"\n{len(PRUEBAS) - fallos} de {len(PRUEBAS)} pruebas correctas.")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
