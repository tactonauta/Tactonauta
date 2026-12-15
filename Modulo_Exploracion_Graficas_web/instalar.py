# -*- coding: utf-8 -*-
"""
INSTALAR  ·  prepara el Explorador de gráficas para abrirlo sin consola
======================================================================

Lo ejecuta INSTALAR.bat (basta pulsar Enter sobre él en el Explorador de archivos). Hace:

  1. Instala lo que necesita el programa (requirements.txt). Necesita internet.
  2. Comprueba que se pueda cargar todo.
  3. Crea el acceso directo «Explorador de gráficas»:
       · en el escritorio, con la tecla rápida Control + Alt + G;
       · en el menú Inicio (tecla Windows, escribir «explorador», Enter).
     Ambos abren ABRIR_EXPLORADOR.pyw con pythonw: sin ventana de consola.
  4. Pregunta si abrirlo ya.

Va diciendo cada paso en voz alta (con JAWS si está abierto) y termina con un cuadro de
aviso de Windows, que JAWS lee entero. Todo queda en registro_instalacion.txt.

    py instalar.py                 (lo mismo que INSTALAR.bat)
    py instalar.py --sin-paquetes  (solo los accesos directos)
"""

import os
import subprocess
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import aviso_sistema as av  # noqa: E402

TITULO = "Instalador del Explorador de gráficas"
NOMBRE_ACCESO = "Explorador de gráficas"
TECLA_RAPIDA = "CTRL+ALT+G"
LANZADOR = os.path.join(AQUI, "ABRIR_EXPLORADOR.pyw")
REGISTRO = os.path.join(AQUI, "registro_instalacion.txt")
_registro = None


def anotar(texto):
    print(texto, flush=True)
    if _registro is not None:
        _registro.write(texto + "\n")
        _registro.flush()


def paso(texto):
    """Lo dice en voz alta (sin esperar) y lo escribe en la consola y en el registro."""
    anotar(texto)
    av.hablar(texto)


def ejecutar(args):
    """Ejecuta un comando y copia su salida a la consola y al registro. Devuelve el código."""
    anotar("> " + " ".join(args))
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", cwd=AQUI)
    for linea in p.stdout:
        anotar(linea.rstrip())
    return p.wait()


def instalar_paquetes():
    if ejecutar([sys.executable, "-m", "pip", "--version"]) != 0:
        paso("Preparando el instalador de paquetes de Python.")
        ejecutar([sys.executable, "-m", "ensurepip", "--upgrade"])
    paso("Instalando las partes del programa. Puede tardar varios minutos; te aviso al terminar.")
    return ejecutar([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check",
                     "--progress-bar", "off", "-r", os.path.join(AQUI, "requirements.txt")]) == 0


def comprobar():
    # tkinter ya no hace falta: la interfaz es una página en el navegador (interfaz_web.py).
    codigo = ("import cv2, numpy, mediapipe, pyttsx3; "
              "print('Todo se carga: OpenCV', cv2.__version__, '· mediapipe', mediapipe.__version__)")
    if ejecutar([sys.executable, "-c", codigo]) != 0:
        return False
    # Opcional: sin esto el programa funciona, solo que sin órdenes de voz.
    if ejecutar([sys.executable, "-c", "import vosk, sounddevice; print('Órdenes de voz: listas.')"]) != 0:
        anotar("Aviso: las órdenes de voz no están disponibles en este equipo (vosk o sounddevice).")
    return True


def ruta_pythonw():
    carpeta = os.path.dirname(sys.executable)
    for nombre in ("pythonw.exe", "pythonw"):
        r = os.path.join(carpeta, nombre)
        if os.path.exists(r):
            return r
    return sys.executable            # sin pythonw: se abrirá con una consola, pero se abrirá


def crear_accesos(pythonw):
    """Escritorio (con Control+Alt+G) y menú Inicio. Devuelve las rutas creadas."""
    t = av._texto_ps
    script = f"""
$ErrorActionPreference = 'Stop'
$sh = New-Object -ComObject WScript.Shell
function Crear($carpeta, $tecla) {{
  $ruta = Join-Path $carpeta ({t(NOMBRE_ACCESO)} + '.lnk')
  $l = $sh.CreateShortcut($ruta)
  $l.TargetPath = {t(pythonw)}
  $l.Arguments = {t('"' + LANZADOR + '"')}
  $l.WorkingDirectory = {t(AQUI)}
  $l.Description = 'Explorador de gráficas con textura (accesible, con voz)'
  $l.IconLocation = {t(pythonw + ",0")}
  if ($tecla) {{ $l.Hotkey = $tecla }}
  $l.Save()
  return $ruta
}}
$hechos = @()
$hechos += Crear ([Environment]::GetFolderPath('Desktop')) {t(TECLA_RAPIDA)}
$hechos += Crear ([Environment]::GetFolderPath('Programs')) ''
$hechos | Out-File -Encoding utf8 {t(os.path.join(AQUI, "accesos_creados.txt"))}
"""
    if av.powershell(script, esperar=True) != 0:
        return []
    try:
        with open(os.path.join(AQUI, "accesos_creados.txt"), encoding="utf-8-sig") as f:
            return [x.strip() for x in f if x.strip()]
    except OSError:
        return []


def main():
    global _registro
    solo_accesos = "--sin-paquetes" in sys.argv
    try:
        _registro = open(REGISTRO, "w", encoding="utf-8")
    except OSError:
        _registro = None
    anotar(f"{TITULO} · {time.strftime('%Y-%m-%d %H:%M')} · Python {sys.version.split()[0]} · {sys.executable}")

    if not sys.platform.startswith("win"):
        anotar("Este instalador es para Windows. En otro sistema: pip install -r requirements.txt "
               "y python ABRIR_EXPLORADOR.pyw")
        return 1
    if sys.maxsize <= 2 ** 32:
        av.mensaje(TITULO, "Este Python es de 32 bits y el seguimiento de la mano necesita uno de 64 bits. "
                           "Instala Python de 64 bits desde python.org y vuelve a abrir INSTALAR.bat.", error=True)
        return 1

    paso("Instalando el Explorador de gráficas. No cierres esta ventana.")
    if not solo_accesos:
        if not instalar_paquetes():
            av.mensaje(TITULO, "No se pudieron instalar las partes del programa. Revisa la conexión a "
                               "internet y vuelve a abrir INSTALAR.bat. Si se repite, pide ayuda y comparte "
                               "el archivo registro_instalacion.txt de la carpeta del explorador.", error=True)
            return 1
        paso("Comprobando que todo se pueda cargar.")
        if not comprobar():
            av.mensaje(TITULO, "Se instalaron los paquetes, pero alguno no se puede cargar. Pide ayuda y "
                               "comparte el archivo registro_instalacion.txt de la carpeta del explorador.",
                       error=True)
            return 1

    paso("Creando el acceso directo en el escritorio y en el menú Inicio.")
    pythonw = ruta_pythonw()
    hechos = crear_accesos(pythonw)
    for h in hechos:
        anotar("Acceso directo: " + h)
    if not hechos:
        abrir = av.mensaje(TITULO, "Todo quedó instalado, pero no pude crear el acceso directo. Puedes abrir el "
                                   "explorador pulsando Enter sobre el archivo ABRIR_EXPLORADOR de su carpeta. "
                                   "¿Quieres abrirlo ahora?", pregunta=True)
    else:
        abrir = av.mensaje(TITULO, "Listo. Para abrir el Explorador de gráficas en cualquier momento pulsa "
                                   "Control más Alt más G. También está en el escritorio y en el menú Inicio: "
                                   "pulsa la tecla Windows, escribe explorador y pulsa Enter. Si con JAWS abierto "
                                   "oyes la voz de JAWS, es lo esperado: el explorador habla a través de él. "
                                   "¿Quieres abrirlo ahora?", pregunta=True)
    if abrir:
        subprocess.Popen([pythonw, LANZADOR], cwd=AQUI)
    anotar("Instalación terminada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
