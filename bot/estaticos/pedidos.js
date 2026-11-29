// Pantalla de pedidos en vivo: muestra lo nuevo sin recargar, suena hasta que alguien toca "Entendido" e imprime
// comandas. Va en un archivo aparte porque la política de seguridad del panel no deja correr scripts dentro de la página.
(function () {
  const CADA_CUANTO = 5000;   // cada cuánto se preguntan los pedidos (milisegundos)
  const REPETIR_SONIDO = 15000;
  const FALLOS_PARA_AVISAR = 2;  // un fallo suelto del internet no alcanza a ser un problema

  const caja = document.getElementById("pedidos");
  const alerta = document.getElementById("alerta");
  const alertaTexto = document.getElementById("alerta-texto");
  const barraSonido = document.getElementById("sonido");
  const sinConexion = document.getElementById("sin-conexion");
  const mensajes = document.getElementById("mensajes");
  const tituloOriginal = document.title;
  const memoria = "panel-" + caja.dataset.negocio;

  // Se recuerda lo ya visto para que, al volver de la página de Menú, suene lo que llegó mientras tanto.
  // El navegador puede negar este almacenamiento: entonces simplemente se empieza de cero.
  function recordado() {
    try {
      return JSON.parse(sessionStorage.getItem(memoria));
    } catch (e) {
      return null;
    }
  }

  function recordar() {
    try {
      sessionStorage.setItem(memoria, JSON.stringify({ conocidos: [...conocidos], sinVer: [...sinVer] }));
    } catch (e) { /* sin memoria sigue funcionando */ }
  }

  const previo = recordado();
  let conocidos = new Set(previo ? previo.conocidos : []);
  let sinVer = new Set(previo ? previo.sinVer : []);
  let primeraVez = !previo;       // lo que ya estaba al abrir el panel por primera vez no suena
  const silenciados = new Set();  // pedidos que este mismo computador acaba de tocar: no hay que avisarle
  let ultimoHtml = null;
  let turno = 0;                  // para ignorar respuestas viejas que lleguen después de una más nueva
  let fallos = 0;
  let imprimiendo = false;

  // ---------------------------------------------------------------- sonido
  const ContextoAudio = window.AudioContext || window.webkitAudioContext;
  const audio = ContextoAudio ? new ContextoAudio() : null;

  function pintarSonido() {
    barraSonido.hidden = !audio || audio.state === "running";
  }

  function sonar() {
    if (!audio || audio.state !== "running") return;
    const inicio = audio.currentTime;
    [0, 0.35, 0.7].forEach(function (espera, i) {
      const tono = audio.createOscillator();
      const volumen = audio.createGain();
      tono.frequency.value = i === 2 ? 1175 : 880;
      volumen.gain.value = 0.4;
      tono.connect(volumen).connect(audio.destination);
      tono.start(inicio + espera);
      tono.stop(inicio + espera + 0.25);
    });
  }

  // Los navegadores no dejan sonar una página hasta que alguien le da clic: cualquier clic sirve.
  function despertarAudio() {
    return audio && audio.state !== "running" ? audio.resume() : Promise.resolve();
  }

  document.addEventListener("pointerdown", despertarAudio);
  document.getElementById("activar-sonido").addEventListener("click", function () {
    despertarAudio().then(sonar);  // suena una vez para confirmar que quedó prendido
  });
  if (audio) audio.addEventListener("statechange", pintarSonido);
  pintarSonido();
  setInterval(function () {
    if (sinVer.size) sonar();
  }, REPETIR_SONIDO);

  // ---------------------------------------------------------------- pedidos
  function pintarAlerta(filas) {
    const etiquetas = filas.filter(function (f) {
      return sinVer.has(f.dataset.aviso);
    }).map(function (f) {
      f.classList.add("nuevo");
      return f.dataset.etiqueta;
    });
    alerta.hidden = !etiquetas.length;
    alertaTexto.textContent = "🔔 Por revisar: " + etiquetas.join(", ");
    document.title = etiquetas.length ? "🔔 (" + etiquetas.length + ") Pedidos" : tituloOriginal;
  }

  function revisarFilas() {
    const filas = [...caja.querySelectorAll("tr[data-aviso]")];
    const actuales = new Set(filas.map(function (f) { return f.dataset.aviso; }));
    let hayNuevos = false;
    filas.forEach(function (f) {
      const clave = f.dataset.aviso;
      if (!conocidos.has(clave) && !primeraVez && !silenciados.has(f.dataset.pedido)) {
        sinVer.add(clave);
        hayNuevos = true;
      }
    });
    sinVer = new Set([...sinVer].filter(function (clave) { return actuales.has(clave); }));
    conocidos = actuales;
    primeraVez = false;
    recordar();
    pintarAlerta(filas);
    if (hayNuevos) sonar();
  }

  async function actualizar() {
    if (imprimiendo) return;
    const mio = ++turno;
    const respuesta = await fetch(caja.dataset.vivo, { signal: AbortSignal.timeout(CADA_CUANTO * 2) });
    if (respuesta.redirected) {  // se cerró la sesión: mejor mostrarlo que parecer encendido sin estarlo
      location.reload();
      return;
    }
    if (!respuesta.ok) throw new Error("respuesta " + respuesta.status);
    const html = await respuesta.text();
    if (mio !== turno || imprimiendo) return;
    if (html !== ultimoHtml) {
      caja.innerHTML = html;
      ultimoHtml = html;
    }
    revisarFilas();
  }

  async function vuelta() {
    try {
      await actualizar();
      fallos = 0;
    } catch (e) {
      fallos += 1;
    }
    sinConexion.hidden = fallos < FALLOS_PARA_AVISAR;
    setTimeout(vuelta, CADA_CUANTO);
  }

  document.getElementById("entendido").addEventListener("click", function () {
    sinVer.clear();
    recordar();
    caja.querySelectorAll("tr.nuevo").forEach(function (f) { f.classList.remove("nuevo"); });
    pintarAlerta([]);
  });

  // ---------------------------------------------------------------- botones de cada pedido
  function mostrarMensaje(texto) {
    const aviso = document.createElement("div");
    aviso.className = "aviso";
    aviso.textContent = texto;
    mensajes.replaceChildren(aviso);
  }

  caja.addEventListener("submit", async function (evento) {
    evento.preventDefault();
    const formulario = evento.target;
    const boton = formulario.querySelector("button");
    const numero = formulario.getAttribute("action").match(/pedidos\/(\d+)\//);
    boton.disabled = true;
    if (numero) silenciados.add(numero[1]);
    try {
      const respuesta = await fetch(formulario.getAttribute("action"), {
        method: "POST",
        headers: { "X-Panel-Vivo": "1" },
        // Con el botón que se tocó: un formulario puede tener dos (p. ej. "Cerrar" y "Cerrar 1 hora")
        body: new URLSearchParams(new FormData(formulario, evento.submitter)),
      });
      if (respuesta.redirected) {
        location.reload();
        return;
      }
      if (!respuesta.ok) throw new Error("respuesta " + respuesta.status);
      mostrarMensaje((await respuesta.json()).mensaje);
      await actualizar();
    } catch (e) {
      boton.disabled = false;
      mostrarMensaje("⚠️ No se pudo hacer. Recarga la página y revisa el pedido antes de intentarlo otra vez.");
    } finally {
      if (numero) silenciados.delete(numero[1]);
    }
  });

  caja.addEventListener("click", function (evento) {
    const boton = evento.target.closest("[data-imprimir]");
    if (!boton) return;
    const fila = boton.closest("tr");
    fila.classList.add("a-imprimir");
    imprimiendo = true;
    window.print();
  });

  window.addEventListener("afterprint", function () {
    imprimiendo = false;
    caja.querySelectorAll("tr.a-imprimir").forEach(function (f) { f.classList.remove("a-imprimir"); });
  });

  revisarFilas();
  setTimeout(vuelta, CADA_CUANTO);
})();
