# -*- coding: utf-8 -*-
"""
Abre el Explorador de gráficas SIN consola, sin VSCode y sin CMD.

  · Desde el acceso directo que crea INSTALAR.bat (escritorio, menú Inicio o Control+Alt+G).
  · O con Enter / doble clic sobre este archivo en el Explorador de archivos
    (los archivos .pyw se abren con Python sin ventana negra).

Si falta algo por instalar, o el programa no puede abrirse, lo dice en voz alta (con JAWS
si está abierto) y en un cuadro de aviso de Windows. Lo que antes salía en la consola
queda en registro_explorador.txt, en esta misma carpeta.
"""

import os
import sys
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
os.chdir(AQUI)
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import aviso_sistema  # noqa: E402  (solo biblioteca estándar: funciona aunque falte todo lo demás)

TITULO = "Explorador de gráficas"
aviso_sistema.preparar_registro(AQUI)

try:
    import explorador_graficas_gui_qr as eg
except ImportError as e:
    traceback.print_exc()
    falta = (getattr(e, "name", None) or str(e)).split(".")[0]
    if falta in ("tkinter", "_tkinter"):
        texto = ("Python está instalado sin la parte de ventanas, tkinter. Vuelve a instalar Python "
                 "desde python punto org y deja marcada la opción tcl/tk and IDLE.")
    else:
        texto = (f"Falta instalar una parte del programa: {falta}. Abre el archivo INSTALAR.bat de la "
                 "carpeta del explorador y espera a que termine. Necesita internet.")
    aviso_sistema.mensaje(TITULO, texto, error=True)
    sys.exit(1)
except Exception as e:
    traceback.print_exc()
    aviso_sistema.mensaje(TITULO, f"El explorador no pudo abrirse: {e}. Los detalles quedaron en el "
                                  "archivo registro_explorador.txt de su carpeta.", error=True)
    sys.exit(1)

eg.main()
