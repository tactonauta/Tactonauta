# -*- coding: utf-8 -*-
"""
PROBAR VOZ  ·  ¿por qué no se oye el explorador?
================================================

    PROBAR_VOZ.bat   (Enter o doble clic)      o      py probar_voz.py

Dice cuatro frases numeradas, cada una por un camino distinto, y anota el resultado en
diagnostico_voz.txt. Fíjate en qué números oyes:

  1. Voz de Windows (directa, sin el programa)  → si no la oyes: volumen, salida de
                                                    audio o altavoz/auriculares.
  2. pyttsx3, la voz propia del programa          → si oyes 1 pero no 2: pyttsx3/comtypes.
  3. JAWS (solo si está abierto)                  → si no la oyes: JAWS con la voz apagada,
                                                    demo de 40 min vencida, etc.
  4. La clase Voz del explorador, como al usarlo  → si oyes 2 o 3 pero no 4: es el programa.

Además muestra la configuración de voz guardada y el final del último registro_explorador.txt.
"""

import json
import os
import subprocess
import sys
import time
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import aviso_sistema as av  # noqa: E402

lineas = []


def anotar(t=""):
    print(t, flush=True)
    lineas.append(t)


def prueba_windows():
    anotar("1. Voz de Windows (SAPI, por PowerShell)…")
    if not av.ES_WINDOWS:
        anotar("   (no es Windows)")
        return
    script = av._SAPI % av._texto_ps("Prueba uno. Voz de Windows.")
    script = "try {" + script + "; exit 0 } catch { Write-Output $_; exit 3 }"
    cod = av.powershell(script, esperar=True)
    anotar("   terminó con código %s (0 = la dijo)" % cod)


def prueba_pyttsx3():
    anotar("2. pyttsx3 (la voz propia del programa)…")
    try:
        import pyttsx3
        e = pyttsx3.init()
        voces = e.getProperty("voices")
        anotar(f"   pyttsx3 {getattr(pyttsx3, '__version__', '?')} · {len(voces)} voces:")
        for v in voces:
            anotar(f"     - {v.name} · {getattr(v, 'languages', '')}")
        anotar(f"   voz actual: {e.getProperty('voice')} · volumen {e.getProperty('volume')} · velocidad {e.getProperty('rate')}")
        e.setProperty("volume", 1.0)
        e.say("Prueba dos. Voz propia del programa.")
        e.runAndWait()
        anotar("   dicha")
    except Exception:
        anotar("   ERROR:\n" + traceback.format_exc())


def prueba_jaws():
    anotar("3. JAWS…")
    if not av.jaws_activo():
        anotar("   JAWS no está abierto (no se prueba)")
        return
    try:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        api = comtypes.client.CreateObject("FreedomSci.JawsApi", dynamic=True)
        ok = api.SayString("Prueba tres. JAWS.", True)
        anotar(f"   JAWS contestó {ok} (True = la aceptó)")
        time.sleep(2.5)
    except Exception:
        anotar("   ERROR:\n" + traceback.format_exc())


def prueba_explorador(cfg):
    anotar("4. La voz del explorador (como al usarlo)…")
    try:
        import explorador_graficas_gui_qr as eg
        v = eg.Voz(cfg.get("velocidad_voz", 200), True, cfg.get("voz", ""),
                   cfg.get("lector_pantalla", "auto"), cfg.get("jaws_palabras_minuto", 260))
        v.voz_lista.wait(8)
        anotar(f"   motor propio disponible: {v.disponible} · voz: {v.nombre_voz} · en español: {v.voz_en_espanol}"
               f" · habla por JAWS: {v.usa_lector()}")
        v.decir("Prueba cuatro. Voz del explorador.", esencial=True)
        t0 = time.time()
        while time.time() - t0 < 8 and (v.hablando.is_set() or time.time() - t0 < 0.5):
            time.sleep(0.05)
        anotar("   terminada" if not v.hablando.is_set() else "   AVISO: sigue 'hablando' después de 8 s")
        v.cerrar()
    except Exception:
        anotar("   ERROR:\n" + traceback.format_exc())


def main():
    anotar(f"Prueba de voz · {time.strftime('%Y-%m-%d %H:%M')} · Python {sys.version.split()[0]} · {sys.executable}")
    cfg = {}
    try:
        with open(os.path.join(AQUI, "config_exploracion.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        anotar(f"(sin config_exploracion.json: {e})")
    anotar("Configuración: voz_interfaz=%s · lector_pantalla=%s · voz=%r · velocidad_voz=%s" % (
        cfg.get("voz_interfaz", True), cfg.get("lector_pantalla", "auto"), cfg.get("voz", ""),
        cfg.get("velocidad_voz", 200)))
    if cfg.get("voz_interfaz", True) is False:
        anotar("  ¡OJO! La voz de la interfaz está APAGADA (F9). En el programa, pulsa F9 para encenderla.")
    anotar(f"JAWS abierto: {av.jaws_activo()}")
    anotar()
    for prueba in (prueba_windows, prueba_pyttsx3, prueba_jaws):
        prueba()
        time.sleep(0.8)
    prueba_explorador(cfg)
    reg = os.path.join(AQUI, "registro_explorador.txt")
    if os.path.exists(reg):
        anotar()
        anotar("Final del último registro_explorador.txt (arranque desde el acceso directo):")
        with open(reg, encoding="utf-8", errors="replace") as f:
            for l in f.readlines()[-25:]:
                anotar("   | " + l.rstrip())
    anotar()
    anotar("¿Qué números oíste? (1 Windows · 2 pyttsx3 · 3 JAWS · 4 explorador)")
    with open(os.path.join(AQUI, "diagnostico_voz.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    print("Quedó todo en diagnostico_voz.txt")


if __name__ == "__main__":
    main()
