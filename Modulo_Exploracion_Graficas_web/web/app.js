// Explorador de gráficas · página accesible.
//
// El programa (interfaz_web.py) manda por /eventos:
//   {t:"estado", estado}            → se pinta la página
//   {t:"decir", texto, interrumpir} → lo lee el lector de pantalla (regiones aria-live)
//   {t:"callar"}                    → se vacían las regiones
//   {t:"foco", id}                  → el foco va a ese control
//   {t:"cerrado"}                   → el programa se cerró
// y la página le manda a /accion lo que pulsa la persona.
'use strict';

const CLAVE = document.querySelector('meta[name="explorador-clave"]').content;
const $ = (id) => document.getElementById(id);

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
// assertive, salvo justo después de un cambio de foco (cortaría el nombre del botón).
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
  document.title = (enCamara ? e.titulo_camara : 'Inicio') + ' · Explorador de gráficas';

  // Mensaje de estado (visible; lo hablado llega aparte, por "decir")
  pintarAviso('aviso-inicio', e.mensaje);
  pintarAviso('aviso-camara', e.mensaje);
  for (const id of ['grafica-inicio', 'grafica-camara']) {
    $(id).hidden = !e.grafica;
    $(id).textContent = e.grafica ? 'Gráfica cargada: ' + e.grafica : '';
  }

  // ----- inicio: opción 1
  $('panel-enlace').hidden = !e.panel_enlace;
  $('btn-enlace').setAttribute('aria-expanded', String(e.panel_enlace));
  if (!antes || antes.enlace.n !== e.enlace.n) $('enlace').value = e.enlace.texto;
  actualizarEmpezar();

  // ----- inicio: opción 3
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
    disponible($('btn-empezar-celular'), !!c.empezar);
    disponible($('btn-otra-ip'), !!c.multiples);
    $('btn-firewall').hidden = !e.windows;
    $('btn-firewall').textContent = c.firewall || 'Permitir en el firewall';
  }

  // ----- ajustes
  for (const r of document.querySelectorAll('input[name="preferencia"]')) {
    r.checked = r.value === e.voz.preferencia;
  }
  $('voz-interfaz').checked = !!e.voz.interfaz;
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
  $('titulo-camara').textContent = e.titulo_camara;
  $('fase-camara').textContent = e.fase === 'explorando' ? 'Cámara · explorando' : 'Cámara';
  disponible($('btn-comenzar'), !!e.comenzar);
  $('btn-comenzar').hidden = e.fase === 'explorando';
  const explorando = e.fase === 'explorando';
  disponible($('btn-autodet'), explorando);
  disponible($('btn-calibrar'), explorando);
  $('btn-calibrar').setAttribute('aria-pressed', String(!!e.calibrando));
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
}

function actualizarEmpezar() {
  if (!estado) return;
  const valido = estado.enlace_validado;
  disponible($('btn-empezar'), !!valido && $('enlace').value.trim() === valido);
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

// ---------------------------------------------------------------- botones
const BOTONES = {
  'btn-enlace': () => accion('opcion_enlace'),
  'btn-pegar': () => accion('pegar'),
  'btn-empezar': () => accion('empezar_enlace', { texto: $('enlace').value }),
  'btn-qr': () => accion('opcion_qr'),
  'btn-celular': () => accion('opcion_celular'),
  'btn-empezar-celular': () => accion('empezar_celular'),
  'btn-otra-ip': () => accion('otra_direccion'),
  'btn-firewall': () => accion('permitir_firewall'),
  'btn-instrucciones': () => accion('instrucciones'),
  'btn-ayuda-camara': () => accion('instrucciones'),
  'btn-config': () => accion('abrir_config'),
  'btn-cerrar': () => accion('cerrar_programa'),
  'btn-comenzar': () => accion('comenzar'),
  'btn-repetir': () => accion('repetir'),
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
  return (t ? t.textContent : boton.textContent.replace(/\s+[A-Z]$/, '')).trim();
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

// Enter en el cuadro del enlace: verifica; si ya está verificado ese mismo texto, empieza.
$('panel-enlace').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const texto = $('enlace').value;
  if (estado && estado.enlace_validado && texto.trim() === estado.enlace_validado) {
    accion('empezar_enlace', { texto });
  } else {
    accion('verificar', { texto });
  }
});
$('enlace').addEventListener('input', actualizarEmpezar);

for (const r of document.querySelectorAll('input[name="preferencia"]')) {
  r.addEventListener('change', () => { if (r.checked) accion('preferencia_voz', { valor: r.value }); });
}
$('voz-interfaz').addEventListener('change', (ev) => accion('voz_interfaz', { valor: ev.target.checked }));

// Calibración: la persona vidente hace clic en las esquinas de la placa sobre el video.
$('video').addEventListener('click', (ev) => {
  if (!estado || !estado.calibrando) return;
  const r = ev.currentTarget.getBoundingClientRect();
  const img = ev.currentTarget;
  // La imagen se ajusta dentro de la caja (object-fit: contain): se descuentan las bandas.
  const nw = img.naturalWidth || 4, nh = img.naturalHeight || 3;
  const escala = Math.min(r.width / nw, r.height / nh);
  const ancho = nw * escala, alto = nh * escala;
  const x0 = r.left + (r.width - ancho) / 2, y0 = r.top + (r.height - alto) / 2;
  const fx = (ev.clientX - x0) / ancho, fy = (ev.clientY - y0) / alto;
  if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return;
  accion('clic', { fx, fy });
});

// ---------------------------------------------------------------- teclado
// Las letras solo llegan si el lector de pantalla las deja pasar (VoiceOver sí; JAWS y NVDA
// en modo formulario o de foco). Los botones hacen siempre lo mismo.
const TECLAS_CAMARA = { r: 'repetir', a: 'autodetectar', c: 'calibrar', o: 'orientacion', l: 'luz',
                        '+': 'video_mas', '=': 'video_mas', '-': 'video_menos' };

document.addEventListener('keydown', (ev) => {
  if (ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey || !estado) return;
  if (ev.key === 'Escape') {
    ev.preventDefault();
    accion('escape');
    return;
  }
  if (estado.pantalla !== 'camara' || ev.target.matches('input, textarea, select')) return;
  const a = TECLAS_CAMARA[ev.key.toLowerCase()];
  if (a) {
    ev.preventDefault();
    accion(a);
  }
});

// Sin lector de pantalla, la voz del programa dice el botón al que se llega con Tab.
document.addEventListener('focusin', (ev) => {
  tFoco = performance.now();
  if (focoDelPrograma || !estado || estado.voz.salida !== 'propia') return;
  const el = ev.target;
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
        const t = 'Se perdió la conexión con el programa del explorador. Si lo cerraste, vuelve a abrirlo desde su acceso directo.';
        mostrarConexion(t);
      }, 5000);
    }
  };
}

conectar();
