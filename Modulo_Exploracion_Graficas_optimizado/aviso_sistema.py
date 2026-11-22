# -*- coding: utf-8 -*-
"""
AVISO DEL SISTEMA  ·  voz y avisos accesibles sin dependencias (solo biblioteca estándar)
=======================================================================================

Lo usan el lanzador (ABRIR_EXPLORADOR.pyw) y el instalador (instalar.py) cuando aún no
están instaladas las demás partes del programa:

  · jaws_activo()   ¿está JAWS en marcha? (su ventana oculta "JFWUI2")
  · hablar(texto)   lo dice JAWS si está abierto (su API COM, con su voz y velocidad);
                    si no, la voz de Windows (SAPI), en español si hay una instalada.
                    Se hace con PowerShell, que viene con Windows: no hace falta nada más.
  · mensaje(...)    cuadro de aviso nativo de Windows (JAWS lo lee entero; sin JAWS
                    además se dice en voz alta). Con pregunta=True devuelve Sí/No.
  · preparar_registro(carpeta)  sin consola (pythonw), lo que el programa imprime va a
                    registro_explorador.txt (y el anterior a registro_explorador_anterior.txt).
"""

import base64
import os
import subprocess
import sys
import time

ES_WINDOWS = sys.platform.startswith("win")
_SIN_VENTANA = 0x08000000           # CREATE_NO_WINDOW: que PowerShell no abra una consola


def jaws_activo():
    if not ES_WINDOWS:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.FindWindowW("JFWUI2", None))
    except Exception:
        return False


def _texto_ps(s):
    return "'" + str(s).replace("'", "''") + "'"


def powershell(script, esperar=False):
    """Ejecuta un script de PowerShell sin ventana. El script va codificado (UTF-16), así que
    tildes, eñes y comillas llegan intactas. Devuelve el proceso (o su código si esperar)."""
    if not ES_WINDOWS:
        return None
    cod = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                              "-EncodedCommand", cod], creationflags=_SIN_VENTANA,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    return p.wait() if esperar else p


_SAPI = """
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$es = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1
if ($es) { $s.SelectVoice($es.VoiceInfo.Name) }
$s.Speak(%s)
"""

_JAWS = """
try { $j = New-Object -ComObject FreedomSci.JawsApi; if (-not $j.SayString(%s, $true)) { throw 'no' } }
catch {
""" + _SAPI + """
}
"""


def hablar(texto, esperar=False):
    """Dice 'texto' con JAWS (si está abierto) o con la voz de Windows. Sin Windows, lo imprime."""
    if sys.stdout is not None:
        print(texto, flush=True)
    if not ES_WINDOWS or not texto:
        return None
    t = _texto_ps(texto)
    script = (_JAWS % (t, t)) if jaws_activo() else (_SAPI % t)
    return powershell(script, esperar=esperar)


def mensaje(titulo, texto, error=False, pregunta=False):
    """Cuadro de aviso nativo (accesible). Con pregunta=True devuelve True si elige Sí."""
    if not ES_WINDOWS:
        print(f"[{titulo}] {texto}")
        return False
    voz = None
    if not jaws_activo():                 # JAWS ya lee los cuadros de Windows por su cuenta
        extra = (" Elige Sí o No y pulsa Enter." if pregunta else " Pulsa Enter para cerrar este aviso.")
        voz = hablar(texto + extra)
    try:
        import ctypes
        estilo = (0x04 if pregunta else 0x00) | (0x10 if error else (0x20 if pregunta else 0x40)) | 0x40000 | 0x10000
        r = ctypes.windll.user32.MessageBoxW(None, str(texto), str(titulo), estilo)   # TOPMOST + SETFOREGROUND
    except Exception:
        r = 0
    if voz is not None and voz.poll() is None:
        try:
            voz.terminate()                # cerró el aviso: no seguir leyéndolo
        except OSError:
            pass
    return r == 6                         # IDYES


def preparar_registro(carpeta, nombre="registro_explorador.txt"):
    """Si no hay consola (pythonw), manda print() y los errores a un archivo de registro."""
    if sys.stdout is not None and sys.stderr is not None:
        return None
    for base in (carpeta, os.path.join(os.path.expanduser("~"), "ExploradorGraficas")):
        try:
            os.makedirs(base, exist_ok=True)
            ruta = os.path.join(base, nombre)
            if os.path.exists(ruta):
                anterior = ruta.replace(".txt", "_anterior.txt")
                try:
                    os.replace(ruta, anterior)
                except OSError:
                    pass
            f = open(ruta, "w", encoding="utf-8", errors="replace", buffering=1)
        except OSError:
            continue
        sys.stdout = sys.stderr = f
        print("Explorador de gráficas ·", time.strftime("%Y-%m-%d %H:%M:%S"), "· Python", sys.version.split()[0])
        return ruta
    return None
