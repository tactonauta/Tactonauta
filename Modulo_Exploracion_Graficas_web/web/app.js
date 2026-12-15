// Explorador de gráficas · página accesible, con una sola tecla (cualquiera).
//
// El programa (interfaz_web.py) manda por /eventos:
//   {t:"estado", estado}            → se pinta la página
//   {t:"decir", texto, interrumpir} → lo lee el lector de pantalla (regiones aria-live)
//   {t:"callar"}                    → se vacían las regiones
//   {t:"foco", id}                  → el foco va a ese control
//   {t:"cerrado"}                   → el programa se cerró
// y la página le manda a /accion lo que hace la persona:
//   "tecla"        cualquier tecla tocada (o un clic en la zona grande)
//   "tecla_larga"  una tecla mantenida pulsada (estado.tecla_larga_ms): cambiar de lámina
'use strict';

const CLAVE = document.querySelector('meta[name="explorador-clave"]').content;
const $ = (id) => document.getElementById(id);
const zona = $('zona');

let estado = null;
let tFoco = 0;            // último cambio de foco: un aviso justo después no lo debe cortar
let focoDelPrograma = false;
let videoSesion = null;   // video (MJPEG) abierto ahora
let cerrado = false;

// ---------------------------------------------------------------- acciones
function accion(nombre, datos = {}) {
  return fetch('/accion', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Explorador': CLAVE },
    body: JSON.stringify({ accion: nombre, ...datos }),
  }).catch(() => {});
}

// ---------------------------------------------------------------- lo que se dice
// Cada frase es un párrafo nuevo dentro de la región: así se leen todas, en orden, aunque
// lleguen seguidas, y una frase repetida se vuelve a leer. "interrumpir" usa la región
// assertive, salvo justo después de un cambio de foco (cortaría lo que dice el lector).
const regionNormal = $('anuncio');
const regionUrgente = $('anuncio-urgente');

function anunciar(texto, interrumpir) {
  if (!texto) return;
  if (interrumpir && performance.now() - tFoco < 700) interrumpir = false;
  const region = interrumpir ? regionUrgente : regionNormal;
  if (interrumpir) {
    regionNormal.replaceChildren();
    regionUrgente.replaceChildren();
  }
  const p = document.createElement('p');
  p.textContent = texto;
  setTimeout(() => {
    region.appendChild(p);
    setTimeout(() => p.remove(), 20000);
  }, interrumpir ? 60 : 30);
}

function callar() {
  regionNormal.replaceChildren();
  regionUrgente.replaceChildren();
}

function enfocar(id) {
  const el = $(id);
  if (!el || el.closest('[hidden]')) return;
  if (document.activeElement === el) return;    // ya estaba ahí: nada que anunciar
  const det = el.closest('details');
  if (det && !det.open) det.open = true;
  focoDelPrograma = true;
  el.focus();
  focoDelPrograma = false;
  tFoco = performance.now();
}

// ---------------------------------------------------------------- pintar el estado
function disponible(boton, si) {
  boton.setAttribute('aria-disabled', si ? 'false' : 'true');
}

function pintarAviso(id, m) {
  const el = $(id);
  el.hidden = !m.texto;
  el.textContent = m.texto;
  el.dataset.tipo = m.tipo;
}

function pintar(e) {
  const antes = estado;
  estado = e;
  const enCamara = e.pantalla === 'camara';
  const cambioPantalla = !antes || antes.pantalla !== e.pantalla;

  $('pantalla-inicio').hidden = enCamara;
  $('pantalla-camara').hidden = !enCamara;
  document.body.classList.toggle('ancho-completo', enCamara);
  document.title = e.zona.titulo + ' · Explorador de gráficas';

  // Zona grande: qué hace una tecla ahora
  $('zona-titulo').textContent = e.zona.titulo;
  $('zona-ayuda').textContent = e.zona.ayuda;

  pintarAviso('aviso-inicio', e.mensaje);
  pintarAviso('aviso-camara', e.mensaje);
  for (const id of ['grafica-inicio', 'grafica-camara']) {
    $(id).hidden = !e.grafica;
    $(id).textContent = e.grafica ? 'Gráfica cargada: ' + e.grafica : '';
  }

  // ----- más opciones: enlace
  $('panel-enlace').hidden = !e.panel_enlace;
  $('btn-enlace').setAttribute('aria-expanded', String(e.panel_enlace));
  if (!antes || antes.enlace.n !== e.enlace.n) $('enlace').value = e.enlace.texto;
  if (e.panel_enlace || e.panel_celular) $('mas-inicio').open = true;

  // ----- más opciones: celular
  $('panel-celular').hidden = !e.panel_celular;
  $('btn-celular').setAttribute('aria-expanded', String(e.panel_celular));
  if (e.celular) {
    const c = e.celular;
    if (!antes || !antes.celular || antes.celular.v !== c.v) {
      $('qr-celular').src = '/qr-celular.png?clave=' + encodeURIComponent(CLAVE) + '&v=' + c.v;
    }
    $('celular-red').textContent = 'En el celular, conectado a la ' + c.red + ', abre:';
    $('celular-url').textContent = c.url;
    $('celular-otras').textContent = c.otras && c.otras.length ? 'Otras direcciones: ' + c.otras.join(' · ') : '';
    disponible($('btn-otra-ip'), !!c.multiples);
    $('btn-firewall').hidden = !e.windows;
    $('btn-firewall').textContent = c.firewall || 'Permitir en el firewall';
  }

  // ----- ajustes
  for (const r of document.querySelectorAll('input[name="preferencia"]')) {
    r.checked = r.value === e.voz.preferencia;
  }
  $('voz-interfaz').checked = !!e.voz.interfaz;
  for (const r of document.querySelectorAll('input[name="modo-gesto"]')) {
    r.checked = r.value === e.modo_gesto;
  }
  $('ordenes-voz').checked = !!e.ordenes_voz.activo;
  $('ordenes-estado').textContent = e.ordenes_voz.activo ? ({
    preparando: 'Preparando el reconocimiento de voz…',
    escuchando: 'Escuchando.',
    sin_paquetes: 'No disponible: falta instalar vosk y sounddevice (ver LEEME).',
    sin_microfono: 'No encuentro el micrófono, o no hay permiso para usarlo.',
    error: 'No se pudo preparar el reconocimiento de voz (ver la consola).',
    apagado: '',
  }[e.ordenes_voz.estado] || '') : 'Micrófono apagado.';
  $('voz-ahora').textContent = 'Ahora se escucha con: ' + ({
    pagina: e.voz.lector ? e.voz.lector + ' (tu lector de pantalla)' : 'tu lector de pantalla',
    jaws: 'JAWS',
    propia: 'la voz propia del programa',
  }[e.voz.salida]) + '.';
  $('rutas').textContent = 'Configuración: ' + e.rutas.config + ' · Datos descargados: ' + e.rutas.datos;
  const cerrar = $('btn-cerrar');
  cerrar.textContent = e.confirmar_cierre ? 'Sí, cerrar el programa' : 'Cerrar el programa';
  cerrar.classList.toggle('confirmar', !!e.confirmar_cierre);

  // ----- cámara
  const explorando = e.fase === 'explorando';
  disponible($('btn-autodet'), explorando);
  disponible($('btn-calibrar'), explorando);
  $('btn-calibrar').setAttribute('aria-pressed', String(!!e.calibrando));
  if (e.calibrando) $('mas-camara').open = true;
  $('btn-luz').setAttribute('aria-pressed', String(!!e.luz));
  $('video-caja').classList.toggle('calibrando', !!e.calibrando);
  $('video-pie').textContent = e.calibrando
    ? 'Calibrando: haz clic en las cuatro esquinas de la placa, empezando arriba a la izquierda.'
    : 'Imagen de la cámara.';
  $('caja-elemento').hidden = !enCamara || !explorando;
  $('elemento').textContent = e.elemento || 'Nada todavía';
  $('video-caja').style.maxWidth = Math.round(Math.max(0.3, Math.min(1, e.vista_fraccion)) * 100) + '%';
  pintarVideo(e);

  if (cambioPantalla && antes) window.scrollTo(0, 0);
  // Si el foco se perdió (p. ej. se ocultó el control que lo tenía), vuelve a la zona.
  if (document.activeElement === document.body) zona.focus();
}

function pintarVideo(e) {
  const img = $('video');
  if (e.video && videoSesion === null) {
    videoSesion = Date.now();
    img.src = '/video?clave=' + encodeURIComponent(CLAVE) + '&s=' + videoSesion;
  } else if (!e.video && videoSesion !== null) {
    videoSesion = null;
    img.removeAttribute('src');
  }
  $('video-espera').hidden = !!(e.video && e.video_listo);
  $('video-espera').textContent = e.video ? 'Abriendo la cámara…' : 'Cámara apagada';
}

// ---------------------------------------------------------------- CUALQUIER TECLA
// Toda tecla cuenta, salvo las que usan el sistema y los lectores de pantalla: si se
// mandaran a la página, dejarían de funcionar Alt+Tab, Comando+Q, las órdenes de VoiceOver
// (Control+Opción), de JAWS y NVDA (Insert, Bloq Mayús), el volumen o el brillo.
const NO_CUENTAN = new Set([
  'Shift', 'Control', 'Alt', 'AltGraph', 'Meta', 'OS', 'Super', 'Hyper', 'Fn', 'FnLock',
  'CapsLock', 'NumLock', 'ScrollLock', 'Insert', 'ContextMenu', 'PrintScreen', 'Unidentified',
  'Power', 'PowerOff', 'WakeUp', 'Sleep', 'Standby', 'Hibernate', 'LogOff', 'Eject',
]);
const PREFIJOS_SISTEMA = ['Audio', 'Media', 'Volume', 'Brightness', 'Launch', 'Browser', 'Mic', 'Zoom'];

function cuenta(ev) {
  if (ev.ctrlKey || ev.altKey || ev.metaKey) return false;   // atajos del sistema y del lector
  if (NO_CUENTAN.has(ev.key)) return false;
  return !PREFIJOS_SISTEMA.some((p) => ev.key.startsWith(p));
}

// ¿La tecla es para la zona? Sí si el foco está en ella o en ningún control (la página
// recién abierta). Si alguien que acompaña está usando "Más opciones", sus teclas son suyas.
function teclaParaLaZona() {
  const a = document.activeElement;
  return !a || a === zona || a === document.body || a === document.documentElement;
}

let teclaAbajo = null;
let reloj = null;

function soltar() {
  teclaAbajo = null;
  if (reloj !== null) clearTimeout(reloj);
  reloj = null;
  zona.classList.remove('pulsada');
}

document.addEventListener('keydown', (ev) => {
  if (!estado || cerrado) return;
  if (!teclaParaLaZona()) {
    if (ev.key === 'Escape' && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
      ev.preventDefault();
      accion('escape');                          // cerrar el panel de "Más opciones"
    }
    return;
  }
  if (!cuenta(ev)) return;
  ev.preventDefault();                            // que F5 no recargue, Espacio no baje la página...
  if (ev.repeat) return;                          // mantenida: la decide el reloj
  if (document.activeElement !== zona) zona.focus();
  teclaAbajo = ev.code || ev.key;
  zona.classList.add('pulsada');
  accion('tecla');                                // responde al instante, al bajar la tecla
  if (reloj !== null) clearTimeout(reloj);
  reloj = setTimeout(() => {
    reloj = null;
    if (teclaAbajo !== null) accion('tecla_larga');
  }, estado.tecla_larga_ms || 1500);
});

document.addEventListener('keyup', (ev) => {
  if ((ev.code || ev.key) === teclaAbajo) soltar();
});
window.addEventListener('blur', soltar);

// Un clic o un toque en la zona grande es como una tecla (pantallas táctiles, quien ve).
zona.addEventListener('click', () => {
  zona.focus();
  accion('tecla');
});

// ---------------------------------------------------------------- más opciones (con mouse)
const BOTONES = {
  'btn-enlace': () => accion('opcion_enlace'),
  'btn-pegar': () => accion('pegar'),
  'btn-qr': () => accion('opcion_qr'),
  'btn-celular': () => accion('opcion_celular'),
  'btn-otra-ip': () => accion('otra_direccion'),
  'btn-firewall': () => accion('permitir_firewall'),
  'btn-instrucciones': () => accion('instrucciones'),
  'btn-config': () => accion('abrir_config'),
  'btn-cerrar': () => accion('cerrar_programa'),
  'btn-autodet': () => accion('autodetectar'),
  'btn-calibrar': () => accion('calibrar'),
  'btn-orientacion': () => accion('orientacion'),
  'btn-luz': () => accion('luz'),
  'btn-volver': () => accion('volver'),
  'btn-video-mas': () => accion('video_mas'),
  'btn-video-menos': () => accion('video_menos'),
};

function nombreDe(boton) {
  const t = boton.querySelector('.role-title');
  return (t ? t.textContent : boton.textContent).trim();
}

for (const [id, hacer] of Object.entries(BOTONES)) {
  $(id).addEventListener('click', () => {
    const b = $(id);
    if (b.getAttribute('aria-disabled') === 'true') {
      accion('no_disponible', { nombre: nombreDe(b) });
      return;
    }
    hacer();
  });
}

$('panel-enlace').addEventListener('submit', (ev) => {
  ev.preventDefault();
  accion('verificar', { texto: $('enlace').value });
});

for (const r of document.querySelectorAll('input[name="preferencia"]')) {
  r.addEventListener('change', () => { if (r.checked) accion('preferencia_voz', { valor: r.value }); });
}
$('voz-interfaz').addEventListener('change', (ev) => accion('voz_interfaz', { valor: ev.target.checked }));
$('ordenes-voz').addEventListener('change', (ev) => accion('ordenes_voz', { valor: ev.target.checked }));
for (const r of document.querySelectorAll('input[name="modo-gesto"]')) {
  r.addEventListener('change', () => { if (r.checked) accion('modo_gesto', { valor: r.value }); });
}

// Calibración: la persona vidente hace clic en las esquinas de la placa sobre el video.
$('video').addEventListener('click', (ev) => {
  if (!estado || !estado.calibrando) return;
  const img = ev.currentTarget;
  const r = img.getBoundingClientRect();
  // La imagen se ajusta dentro de la caja (object-fit: contain): se descuentan las bandas.
  const nw = img.naturalWidth || 4, nh = img.naturalHeight || 3;
  const escala = Math.min(r.width / nw, r.height / nh);
  const ancho = nw * escala, alto = nh * escala;
  const x0 = r.left + (r.width - ancho) / 2, y0 = r.top + (r.height - alto) / 2;
  const fx = (ev.clientX - x0) / ancho, fy = (ev.clientY - y0) / alto;
  if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return;
  accion('clic', { fx, fy });
});

// Sin lector de pantalla, la voz del programa dice el control al que llega quien acompaña.
document.addEventListener('focusin', (ev) => {
  tFoco = performance.now();
  const el = ev.target;
  if (focoDelPrograma || el === zona || !estado || estado.voz.salida !== 'propia') return;
  const rotulo = el.closest('label');
  let aviso = el.dataset.aviso || el.getAttribute('aria-label')
    || (rotulo ? rotulo.textContent : el.textContent || '').replace(/\s+/g, ' ').trim();
  if (el.matches('input[type="radio"], input[type="checkbox"]')) {
    aviso += el.checked ? '. Marcada.' : '. Sin marcar.';
  }
  if (aviso) accion('foco', { aviso, disponible: el.getAttribute('aria-disabled') !== 'true' });
});

// ---------------------------------------------------------------- conexión con el programa
let tPerdida = null;

function mostrarConexion(texto) {
  const c = $('conexion');
  c.hidden = !texto;
  c.textContent = texto || '';
}

function programaCerrado() {
  cerrado = true;
  callar();
  videoSesion = null;
  $('video').removeAttribute('src');
  zona.hidden = true;
  $('pantalla-inicio').hidden = true;
  $('pantalla-camara').hidden = true;
  $('pantalla-cerrado').hidden = false;
  document.body.classList.remove('ancho-completo');
  document.title = 'Programa cerrado · Explorador de gráficas';
  mostrarConexion('');
  $('titulo-cerrado').focus();
}

function conectar() {
  const fuente = new EventSource('/eventos?clave=' + encodeURIComponent(CLAVE));
  fuente.onopen = () => {
    if (tPerdida !== null) clearTimeout(tPerdida);
    tPerdida = null;
    mostrarConexion('');
  };
  fuente.onmessage = (m) => {
    let d;
    try { d = JSON.parse(m.data); } catch { return; }
    if (d.t === 'estado') pintar(d.estado);
    else if (d.t === 'decir') anunciar(d.texto, d.interrumpir);
    else if (d.t === 'callar') callar();
    else if (d.t === 'foco') enfocar(d.id);
    else if (d.t === 'cerrado') { fuente.close(); programaCerrado(); }
  };
  fuente.onerror = () => {
    if (cerrado) { fuente.close(); return; }
    if (tPerdida === null) {
      tPerdida = setTimeout(() => {
        mostrarConexion('Se perdió la conexión con el programa del explorador. Si lo cerraste, vuelve a abrirlo desde su acceso directo.');
      }, 5000);
    }
  };
}

// Al abrir, el foco va a la zona: la primera tecla que se pulse ya sirve.
zona.focus();
window.addEventListener('focus', () => { if (teclaParaLaZona()) zona.focus(); });
conectar();
