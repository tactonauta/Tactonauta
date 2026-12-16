#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PROBAR ACCESIBILIDAD  ·  flechas, Enter, JAWS y arranque, sin abrir ventanas
===========================================================================

    py probar_accesibilidad.py        (deben salir todas correctas)

  · Flechas ↑ ↓ ← → recorren los botones en las dos pestañas, dicen "3 de 6", avisan al
    dar la vuelta; Inicio/Fin; en el cuadro del enlace ← → mueven el cursor y ↑ ↓ salen.
  · Enter sobre un botón no disponible lo dice en vez de quedar en silencio.
  · Con JAWS abierto (simulado: un objeto COM falso que anota lo que recibe) todo lo que
    dice el programa va a JAWS; interrumpir corta lo anterior; "hablando" dura lo que la
    frase; si JAWS se cierra o su API falla, vuelve a la voz propia sin perder la frase.
  · Una sola copia abierta: la segunda trae al frente la primera.
  · Sin consola (pythonw), lo impreso va a registro_explorador.txt.
"""

import os
import sys
import tempfile
import threading
import time
import types

AQUI = os.path.dirname(os.path.abspath(__file__))
if AQUI not in sys.path:
    sys.path.insert(0, AQUI)

import explorador_graficas_gui_qr as eg  # noqa: E402
import aviso_sistema  # noqa: E402

tk = eg.tk
resultados = []


def comprobar(nombre, ok, detalle=""):
    resultados.append(bool(ok))
    print(f"  {'ok   ' if ok else 'FALLA'}  {nombre}" + (f"  ({detalle})" if detalle else ""))


# ------------------------------------------------------------------ widgets falsos
class _Foco:
    actual = None


class BotonFalso:
    def __init__(self, nombre, estado="normal"):
        self.nombre, self.estado, self.pulsado = nombre, estado, 0

    def cget(self, k):
        return self.estado

    def focus_set(self):
        _Foco.actual = self
        App.anuncios.append(self.nombre)

    def event_generate(self, ev):
        App.anuncios.append(self.nombre)

    def invoke(self):
        if self.estado != "disabled":
            self.pulsado += 1

    def __repr__(self):
        return self.nombre


class EntradaFalsa(tk.Entry):
    def __init__(self):                       # sin Tk: solo para isinstance()
        self.nombre, self.estado = "entrada", "normal"

    def cget(self, k):
        return self.estado

    def focus_set(self):
        _Foco.actual = self
        App.anuncios.append("entrada")

    def __repr__(self):
        return "entrada"


class Panel:
    def __init__(self, visible=False):
        self.visible = visible

    def winfo_ismapped(self):
        return self.visible


class Pestanas:
    def __init__(self):
        self.i = 0

    def index(self, _):
        return self.i


class VozFalsa:
    def __init__(self):
        self.dichos = []
        self.hablando = threading.Event()

    def decir(self, texto, interrumpir=False, esencial=False):
        self.dichos.append(texto)


class App:
    """Lo justo de eg.App para probar sus métodos de teclado sin crear la ventana."""
    anuncios = []
    _lista_botones = eg.App._lista_botones
    _botones_camara = eg.App._botones_camara
    _lista_flechas = eg.App._lista_flechas
    _mover_foco_botones = eg.App._mover_foco_botones
    _tecla = eg.App._tecla
    _pulsar = eg.App._pulsar
    _leer_con_espacio = eg.App._leer_con_espacio
    _espacio_soltado = eg.App._espacio_soltado
    _espacio_en_boton = eg.App._espacio_en_boton
    _siguiente_modo_lectura = eg.App._siguiente_modo_lectura

    def _acomodar_barra(self):
        pass

    def _mensaje(self, texto, tipo="info", hablar=True, interrumpir=True):
        pass

    def __init__(self):
        n = BotonFalso
        self.btn_enlace, self.btn_pegar, self.btn_verificar = n("enlace"), n("pegar"), n("verificar")
        self.btn_empezar = n("empezar", "disabled")
        self.btn_qr, self.btn_celular, self.btn_config = n("qr"), n("celular"), n("config")
        self.btn_empezar_cel, self.btn_otra_ip, self.btn_firewall = n("empezar_cel"), n("otra_ip"), n("firewall")
        self.btn_comenzar = n("comenzar", "disabled")
        self.btn_repetir, self.btn_autodet, self.btn_calibrar = n("repetir"), n("autodet"), n("calibrar")
        self.btn_orientacion, self.btn_volver = n("orientacion"), n("volver")
        self.btn_modo, self.btn_luz, self.btn_ayuda = n("modo"), n("luz"), n("ayuda")
        self.motor, self.fase, self.cfg = None, "explorando", {"activacion": "tecla"}
        self.entrada = EntradaFalsa()
        self.panel_enlace, self.panel_celular = Panel(), Panel()
        self.notebook = Pestanas()
        self.voz = VozFalsa()
        self._t_escape = 0.0
        self._sufijo_foco = ""

    def focus_get(self):
        return _Foco.actual

    def _repetir_descripcion(self):
        self.voz.decir("descripción")


def tecla(app, keysym, widget=None):
    e = types.SimpleNamespace(keysym=keysym, widget=widget if widget is not None else _Foco.actual)
    return app._tecla(e)


def probar_flechas():
    print("1. Flechas y Enter")
    app = App()
    _Foco.actual = app.btn_enlace
    App.anuncios.clear()
    tecla(app, "Down")
    comprobar("↓ en la bienvenida pasa al siguiente botón", _Foco.actual is app.btn_qr, repr(_Foco.actual))
    comprobar("dice la posición", app._sufijo_foco.strip() == "2 de 4.", app._sufijo_foco)
    app._sufijo_foco = ""
    tecla(app, "Up")
    comprobar("↑ vuelve al anterior", _Foco.actual is app.btn_enlace)
    app._sufijo_foco = ""
    tecla(app, "Up")
    comprobar("↑ en el primero da la vuelta al último y lo dice",
              _Foco.actual is app.btn_config and "Volviste al final" in app._sufijo_foco, app._sufijo_foco)
    tecla(app, "Down")
    comprobar("↓ en el último vuelve al primero y lo dice",
              _Foco.actual is app.btn_enlace and "Volviste al principio" in app._sufijo_foco, app._sufijo_foco)
    tecla(app, "End")
    comprobar("Fin va al último", _Foco.actual is app.btn_config)
    tecla(app, "Home")
    comprobar("Inicio va al primero", _Foco.actual is app.btn_enlace)
    tecla(app, "Right")
    comprobar("→ también avanza", _Foco.actual is app.btn_qr)
    tecla(app, "Left")
    comprobar("← también retrocede", _Foco.actual is app.btn_enlace)

    app.panel_enlace.visible = True
    tecla(app, "Down")
    comprobar("con el panel del enlace abierto, ↓ entra al cuadro de texto", _Foco.actual is app.entrada)
    antes = _Foco.actual
    r = tecla(app, "Left", app.entrada)
    comprobar("en el cuadro, ← mueve el cursor (no cambia de botón)", _Foco.actual is antes and r is None)
    tecla(app, "Down", app.entrada)
    comprobar("en el cuadro, ↓ sale al botón Pegar", _Foco.actual is app.btn_pegar)
    tecla(app, "Down")
    tecla(app, "Down")
    comprobar("salta el botón Empezar mientras no está disponible", _Foco.actual is app.btn_qr, repr(_Foco.actual))

    app._pulsar(app.btn_empezar)
    comprobar("Enter en un botón no disponible lo dice", app.btn_empezar.pulsado == 0
              and "no está disponible" in app.voz.dichos[-1])
    app._pulsar(app.btn_qr)
    comprobar("Enter en un botón disponible lo activa", app.btn_qr.pulsado == 1)

    app.notebook.i = 1
    _Foco.actual = app.btn_repetir
    tecla(app, "Down")
    comprobar("en la pestaña Cámara ↓ también avanza", _Foco.actual is app.btn_modo)
    tecla(app, "Up")
    tecla(app, "Up")
    comprobar("y ↑ retrocede (Empezar exploración no disponible: se salta)", _Foco.actual is app.btn_volver,
              repr(_Foco.actual))
    app.fase = "qr"
    nombres = [b.nombre for b, _n, _t in app._lista_botones()]
    comprobar("mientras se busca el QR no están los botones de explorar, y sí el de la luz",
              nombres == ["luz", "orientacion", "ayuda", "volver"], str(nombres))
    modo = app.cfg["activacion"]
    tecla(app, "m")
    comprobar("M antes de leer el QR no cambia nada y lo explica", app.cfg["activacion"] == modo
              and "después de leer el código" in app.voz.dichos[-1])
    app.fase = "qr_listo"
    app.btn_comenzar.estado = "normal"
    tecla(app, "Home")
    comprobar("disponible ya, Inicio lo alcanza", _Foco.actual is app.btn_comenzar)
    tecla(app, "r")
    comprobar("las letras de la cámara no se confunden con las flechas", _Foco.actual is app.btn_comenzar)

    # Espacio y M (6.2)
    app.fase = "explorando"
    comprobar("explorando, están el modo de lectura y la luz, y no Empezar",
              [b.nombre for b, _n, _t in app._lista_botones()] ==
              ["repetir", "modo", "autodet", "calibrar", "luz", "orientacion", "ayuda", "volver"])
    class MotorFalso:
        lecturas, modos, listo = 0, [], True

        def pedir_lectura(self):
            self.lecturas += self.listo
            return self.listo

        def cambiar_activacion(self, modo):
            self.modos.append(modo)
    app.motor = m = MotorFalso()
    antes = app.btn_repetir.pulsado
    app._espacio_en_boton(app.btn_repetir)
    comprobar("Espacio en la cámara lee la gráfica y no activa el botón enfocado",
              m.lecturas == 1 and app.btn_repetir.pulsado == antes)
    for _ in range(20):
        tecla(app, "space")
    comprobar("Espacio mantenido cuenta una sola vez", m.lecturas == 1, str(m.lecturas))
    app._espacio_soltado()
    tecla(app, "space")
    comprobar("al soltarlo y pulsar de nuevo, vuelve a leer", m.lecturas == 2, str(m.lecturas))
    app._espacio_soltado()
    m.listo = False
    tecla(app, "space")
    comprobar("si la exploración aún no está lista, lo dice", "esté lista" in app.voz.dichos[-1])
    guardar, eg.guardar_config = eg.guardar_config, lambda cfg: None
    try:
        for _ in range(3):
            tecla(app, "m")
    finally:
        eg.guardar_config = guardar
    comprobar("M recorre los tres modos y los dice", m.modos == ["quieto", "pinza", "tecla"]
              and "barra espaciadora" in app.voz.dichos[-1], str(m.modos))
    app.notebook.i = 0
    antes = app.btn_qr.pulsado
    app._espacio_en_boton(app.btn_qr)
    comprobar("en Bienvenida, Espacio activa el botón como Enter", app.btn_qr.pulsado == antes + 1)


# ------------------------------------------------------------------ JAWS simulado
class ApiJawsFalsa:
    def __init__(self, registro, falla=False):
        self.registro, self.falla = registro, falla

    def SayString(self, texto, flush):
        if self.falla:
            raise OSError("JAWS no responde")
        self.registro.append(("di", texto, bool(flush)))
        return True

    def StopSpeech(self):
        self.registro.append(("calla",))


def instalar_comtypes_falso(registro, falla_crear=False, falla_hablar=False):
    ct = types.ModuleType("comtypes")
    ct.CoInitialize = lambda: None
    cl = types.ModuleType("comtypes.client")

    def crear(progid, dynamic=False):
        if falla_crear or progid != "FreedomSci.JawsApi":
            raise OSError("clase no registrada")
        return ApiJawsFalsa(registro, falla_hablar)
    cl.CreateObject = crear
    ct.client = cl
    sys.modules["comtypes"], sys.modules["comtypes.client"] = ct, cl


def esperar(cond, s=2.0):
    t0 = time.time()
    while time.time() - t0 < s:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def probar_jaws():
    print("2. Voz a través de JAWS (simulado)")
    plataforma, activo = sys.platform, eg.LectorJAWS.activo
    guardado = {k: sys.modules.get(k) for k in ("comtypes", "comtypes.client")}
    try:
        sys.platform = "win32"
        jaws_abierto = [True]
        eg.LectorJAWS.activo = classmethod(lambda cls: jaws_abierto[0])
        reg = []
        instalar_comtypes_falso(reg)
        voz = eg.Voz(depurar=False, lector="auto", ppm_lector=300)
        propia = []
        voz._decir_propia = lambda t, i=False: propia.append(t)     # la voz propia, anotada
        voz.decir("Bienvenido al explorador.", esencial=True)
        comprobar("con JAWS abierto, la frase va a JAWS", esperar(lambda: ("di", "Bienvenido al explorador.", False) in reg),
                  str(reg))
        comprobar("y no a la voz propia (no suenan dos voces)", not propia)
        comprobar("'hablando' mientras JAWS la dice", voz.hablando.is_set())
        comprobar("y se libera al terminar (según su longitud)", esperar(lambda: not voz.hablando.is_set(), 2.0))
        voz.decir("Botón Empezar. 1 de 4.", interrumpir=True, esencial=True)
        comprobar("interrumpir corta lo anterior en JAWS", esperar(lambda: reg and reg[-1] == ("di", "Botón Empezar. 1 de 4.", True)))
        voz.detener()
        comprobar("detener() calla a JAWS", esperar(lambda: ("calla",) in reg) and not voz.hablando.is_set())
        voz.interfaz_activa = False
        n = len(reg)
        voz.decir("Mensaje de la interfaz.")
        time.sleep(0.1)
        comprobar("F9 sigue silenciando los mensajes de la interfaz", len(reg) == n)
        voz.interfaz_activa = True
        jaws_abierto[0] = False
        voz._t_mirar_lector = -1e9
        voz.decir("Sin JAWS.", esencial=True)
        comprobar("si se cierra JAWS, vuelve a la voz propia", propia == ["Sin JAWS."])

        # La API de JAWS falla: lo pendiente lo dice la voz propia.
        reg2 = []
        instalar_comtypes_falso(reg2, falla_hablar=True)
        jaws_abierto[0] = True
        voz2 = eg.Voz(depurar=False, lector="auto")
        propia2 = []
        voz2._decir_propia = lambda t, i=False: propia2.append(t)
        voz2.decir("Frase importante.", esencial=True)
        comprobar("si la API de JAWS falla, la frase no se pierde: la dice la voz propia",
                  esperar(lambda: propia2 == ["Frase importante."]), str(propia2))
        voz2.decir("Siguiente.", esencial=True)
        comprobar("y las siguientes también", esperar(lambda: propia2[-1:] == ["Siguiente."]))

        reg3 = []
        instalar_comtypes_falso(reg3)
        voz3 = eg.Voz(depurar=False, lector="propia")
        p3 = []
        voz3._decir_propia = lambda t, i=False: p3.append(t)
        voz3.decir("Hola.", esencial=True)
        time.sleep(0.1)
        comprobar("con \"lector_pantalla\": \"propia\" no usa JAWS", p3 == ["Hola."] and not reg3)
    finally:
        sys.platform = plataforma
        eg.LectorJAWS.activo = activo
        for k, v in guardado.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def probar_arranque():
    print("3. Arranque")
    if eg.pedir_a_la_copia_abierta():
        comprobar("(hay un explorador abierto: ciérralo para esta prueba)", False)
        return
    comprobar("sin otra copia abierta, arranca normal", True)
    evento = eg.escuchar_otras_copias()
    comprobar("queda atento a otras copias", evento is not None)
    if evento is not None:
        comprobar("una segunda copia pide traer la primera al frente", eg.pedir_a_la_copia_abierta())
        comprobar("y la primera lo recibe", esperar(evento.is_set))
    out, err = sys.stdout, sys.stderr
    with tempfile.TemporaryDirectory() as d:
        try:
            sys.stdout = sys.stderr = None                  # como con pythonw
            ruta = aviso_sistema.preparar_registro(d)
            print("línea de prueba")
            sys.stdout.flush()
        finally:
            f = sys.stdout
            sys.stdout, sys.stderr = out, err
        f.close()
        with open(ruta, encoding="utf-8") as fh:
            texto = fh.read()
        comprobar("sin consola, lo impreso va a registro_explorador.txt",
                  os.path.basename(ruta) == "registro_explorador.txt" and "línea de prueba" in texto)
    comprobar("con consola no toca nada", aviso_sistema.preparar_registro(AQUI) is None)
    for nombre in ("ABRIR_EXPLORADOR.pyw", "INSTALAR.bat", "instalar.py", "aviso_sistema.py"):
        comprobar(f"está {nombre}", os.path.exists(os.path.join(AQUI, nombre)))
    with open(os.path.join(AQUI, "INSTALAR.bat"), "rb") as f:
        bat = f.read()
    comprobar("INSTALAR.bat con fin de línea de Windows", b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b""))


def main():
    probar_flechas()
    probar_jaws()
    probar_arranque()
    print()
    print(f"{sum(resultados)} de {len(resultados)} pruebas correctas.")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
