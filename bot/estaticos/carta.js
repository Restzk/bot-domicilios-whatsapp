// Carta web: el cliente arma su pedido y lo envía. Va en un archivo aparte porque la política de seguridad de la página
// no deja correr scripts dentro del HTML. Todo el texto del menú se pone con textContent (nunca como HTML).
// Al enviar solo salen números (producto, cantidad, índices de adiciones, sabores, mitad): los precios los calcula el
// servidor con el menú de hoy; los que se ven aquí son solo para que el cliente se haga una idea.
(function () {
  const raiz = document.getElementById("app");
  const token = raiz.dataset.token;
  const base = "/carta/" + encodeURIComponent(token);
  const plata = (n) => "$" + Math.round(n).toLocaleString("es-CO");

  let carta = null;                 // lo que mandó el servidor
  let porNumero = {};               // num -> producto
  let pedido = {};                  // num -> {cantidad, extras:Set(indices), sabores:[nombre|""], mitad:num|null}
  let recoger = false;
  let enviando = false;
  let mensajeError = "";
  let faltan = new Set();           // productos a los que les falta elegir sabores

  function el(tag, props, ...hijos) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (k === "class") e.className = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
    }
    for (const h of hijos.flat()) if (h != null) e.append(h.nodeType ? h : document.createTextNode(h));
    return e;
  }

  // ---- precios (la misma regla del servidor: la mitad y mitad vale la más cara; las adiciones "incluidas" salen gratis)
  function precioUnidad(p, st) {
    let base = p.precio;
    if (st.mitad != null && porNumero[st.mitad]) base = Math.max(base, porNumero[st.mitad].precio);
    const precios = [...st.extras].map((i) => p.adiciones[i].precio).sort((a, b) => b - a);
    const gratis = p.incluidas || 0;
    return base + precios.slice(gratis).reduce((a, b) => a + b, 0);
  }
  function totales() {
    let unidades = 0, suma = 0;
    for (const [num, st] of Object.entries(pedido)) {
      unidades += st.cantidad;
      suma += precioUnidad(porNumero[num], st) * st.cantidad;
    }
    return { unidades, suma };
  }

  // ---- acciones
  function cambiar(p, delta) {
    const max = carta.max_por_producto;
    let st = pedido[p.num];
    if (!st) {
      if (delta < 0) return;
      st = pedido[p.num] = { cantidad: 0, extras: new Set(), sabores: new Array(p.bolas || 0).fill(""), mitad: null };
    }
    st.cantidad = Math.min(max, st.cantidad + delta);
    if (st.cantidad <= 0) { delete pedido[p.num]; faltan.delete(p.num); }
    dibujar();
  }

  async function enviar() {
    if (enviando) return;
    mensajeError = "";
    faltan = new Set();
    for (const [num, st] of Object.entries(pedido)) {
      if (st.sabores.some((x) => !x)) faltan.add(Number(num));
    }
    if (faltan.size) {
      mensajeError = "Te falta elegir los sabores de lo marcado en rojo.";
      dibujar();
      const primero = document.querySelector(".falta");
      if (primero) primero.scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    enviando = true;
    dibujar();
    const items = Object.entries(pedido).map(([num, st]) => ({
      num: Number(num), cantidad: st.cantidad, extras: [...st.extras].sort((a, b) => a - b),
      sabores: st.sabores, mitad: st.mitad,
    }));
    try {
      const r = await fetch(base + "/enviar", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items, recoger }),
      });
      const d = await r.json().catch(() => ({}));
      if (d.estado === "ok") return final("ok", d.quitados || []);
      if (d.estado === "ya") return final("ya");
      if (d.estado === "vencido") return final("vencido");
      mensajeError = d.mensaje || "No pudimos enviar tu pedido. Inténtalo de nuevo.";
      if (r.status === 400) await cargar(true);   // lo más probable: el menú cambió mientras elegías
    } catch (e) {
      mensajeError = "Sin conexión. Revisa tu internet e inténtalo de nuevo (tu pedido sigue aquí).";
    }
    enviando = false;
    dibujar();
  }

  function final(que, quitados) {
    const textos = {
      ok: ["✅ ¡Pedido enviado!", "Vuelve a WhatsApp: ahí te pido tu nombre, dirección y forma de pago."],
      ya: ["✅ Ya recibimos tu pedido", "Vuelve a WhatsApp para terminarlo."],
      vencido: ["😕 Este link ya no sirve", "Vuelve a WhatsApp y escribe hola: te mandamos uno nuevo."],
    }[que];
    const extra = quitados && quitados.length ? el("p", { class: "aviso" }, "Se agotó y lo quitamos: " + quitados.join(", ")) : null;
    raiz.replaceChildren(el("div", { class: "final" }, el("h1", {}, textos[0]), el("p", {}, textos[1]), extra));
    window.scrollTo(0, 0);
  }

  // ---- dibujo
  function opciones(p, st) {
    const caja = el("div", { class: "opciones" });
    if (p.cambio) caja.append(el("div", { class: "nota" }, "⚠️ Hoy sale " + p.cambio + ". Al enviar aceptas este cambio."));
    if (p.mitades) {
      caja.append(el("h3", {}, "¿Entera o mitad y mitad? (la otra mitad)"));
      const sel = el("select", { onchange: (e) => { st.mitad = e.target.value === "" ? null : Number(e.target.value); dibujar(); } },
        el("option", { value: "" }, "Entera"),
        p.mitades.map((m) => el("option", { value: m.num, selected: st.mitad === m.num }, "Mitad " + m.nombre)));
      caja.append(sel);
    }
    if (p.bolas) {
      caja.append(el("h3", { class: faltan.has(p.num) ? "falta" : "" }, "Elige " + p.bolas + (p.bolas > 1 ? " sabores" : " sabor")));
      for (let i = 0; i < p.bolas; i++) {
        caja.append(el("select", { onchange: (e) => { st.sabores[i] = e.target.value; faltan.delete(p.num); dibujar(); } },
          el("option", { value: "" }, "Sabor " + (i + 1) + "…"),
          p.sabores.map((s) => el("option", { value: s, selected: st.sabores[i] === s }, s))));
      }
    }
    if (p.adiciones) {
      caja.append(el("h3", {}, "Adiciones" + (p.incluidas ? " (incluye " + p.incluidas + " gratis)" : "")));
      p.adiciones.forEach((a, i) => {
        caja.append(el("label", {},
          el("span", {}, el("input", {
            type: "checkbox", checked: st.extras.has(i),
            onchange: (e) => { e.target.checked ? st.extras.add(i) : st.extras.delete(i); dibujar(); },
          }), " " + a.nombre),
          el("span", {}, a.precio ? "+" + plata(a.precio) : "gratis")));
      });
    }
    if (st.cantidad > 1 && (p.adiciones || p.mitades || p.bolas)) {
      caja.append(el("div", { class: "nota" }, "Estas opciones aplican a las " + st.cantidad + " unidades."));
    }
    return caja;
  }

  function tarjeta(p) {
    const st = pedido[p.num];
    const cantidad = el("div", { class: "cantidad" },
      st ? [el("button", { type: "button", "aria-label": "Quitar uno", onclick: () => cambiar(p, -1) }, "−"), el("span", {}, st.cantidad)] : null,
      p.agotado ? el("span", { class: "nota" }, "Agotado")
        : el("button", { type: "button", class: "mas", "aria-label": "Agregar uno", disabled: st && st.cantidad >= carta.max_por_producto, onclick: () => cambiar(p, 1) }, "+"));
    const fila = el("div", { class: "fila" },
      p.foto ? el("img", { src: p.foto, alt: "", loading: "lazy" }) : null,
      el("div", { class: "info" },
        el("div", { class: "nombre" }, p.nombre),
        p.descripcion ? el("div", { class: "desc" }, p.descripcion) : null,
        el("div", { class: "precio" }, plata(p.precio))),
      cantidad);
    const nodo = el("div", { class: "producto" + (p.agotado ? " agotado" : ""), id: "p" + p.num }, fila);
    if (st && (p.adiciones || p.mitades || p.bolas || p.cambio)) nodo.append(opciones(p, st));
    return nodo;
  }

  let categoriaActiva = null;
  function alturaNav() { const n = document.querySelector("nav"); return n ? n.offsetHeight : 0; }
  function dibujar() {
    const { unidades, suma } = totales();
    const bloqueado = !carta.abierto && !carta.puede_programar || carta.pausado;
    const hijos = [];
    hijos.push(el("header", {}, el("h1", {}, carta.emoji + " " + carta.nombre),
      el("p", {}, "Elige lo que quieras y toca “Enviar pedido”.")));
    if (carta.pausado) hijos.push(el("p", { class: "aviso error" }, "En este momento no estamos recibiendo pedidos por alta demanda 🙏 Intenta en un rato."));
    else if (!carta.abierto) hijos.push(el("p", { class: "aviso" + (carta.puede_programar ? "" : " error") }, carta.mensaje_cerrado +
      (carta.puede_programar ? " Puedes armar tu pedido y programarlo para cuando abramos." : "")));
    if (mensajeError) hijos.push(el("p", { class: "aviso error", role: "alert" }, mensajeError));
    if (carta.recoger) {
      hijos.push(el("div", { class: "tipo" },
        el("label", {}, el("input", { type: "radio", name: "tipo", checked: !recoger, onchange: () => { recoger = false; } }), "🛵 Domicilio"),
        el("label", {}, el("input", { type: "radio", name: "tipo", checked: recoger, onchange: () => { recoger = true; } }), "🏃 Recoger")));
    }
    if (carta.categorias.length > 1) {
      hijos.push(el("nav", {}, carta.categorias.map((c) =>
        el("button", { type: "button", class: c.nombre === categoriaActiva ? "activa" : "", onclick: () => {
          categoriaActiva = c.nombre;
          dibujar();
          const nuevo = document.getElementById("c-" + carta.categorias.indexOf(c));
          if (nuevo) window.scrollTo({ top: nuevo.getBoundingClientRect().top + window.scrollY - alturaNav(), behavior: "smooth" });
        } }, c.nombre))));
    }
    for (const c of carta.categorias) {
      hijos.push(el("section", { id: "c-" + carta.categorias.indexOf(c) }, el("h2", {}, c.nombre), c.productos.map(tarjeta)));
    }
    hijos.push(el("button", { type: "button", class: "subir", "aria-label": "Volver arriba", onclick: () => window.scrollTo({ top: 0, behavior: "smooth" }) }, "↑"));
    hijos.push(el("div", { class: "barra" },
      el("div", { class: "total" }, el("small", {}, unidades ? unidades + (unidades === 1 ? " producto · aprox." : " productos · aprox.") : "Tu pedido está vacío"),
        el("strong", {}, plata(suma))),
      el("button", { type: "button", disabled: enviando || !unidades || bloqueado, onclick: enviar }, enviando ? "Enviando…" : "Enviar pedido")));
    const y = window.scrollY;
    raiz.replaceChildren(...hijos);
    window.scrollTo({ top: y, behavior: "instant" });   // "instant" evita que se anime y pelee con el dedo del cliente
  }

  async function cargar(conservar) {
    try {
      const r = await fetch(base + "/datos", { cache: "no-store" });
      const d = await r.json().catch(() => ({}));
      if (d.estado === "vencido") return final("vencido");
      if (d.estado === "ya") return final("ya");
      carta = d;
      porNumero = {};
      for (const c of d.categorias) for (const p of c.productos) porNumero[p.num] = p;
      // Si el menú cambió, se conserva lo elegido que todavía existe y está disponible
      for (const num of Object.keys(pedido)) {
        const p = porNumero[num];
        if (!p || p.agotado) delete pedido[num];
        else if (pedido[num].mitad != null && !(p.mitades || []).some((m) => m.num === pedido[num].mitad)) pedido[num].mitad = null;
      }
      if (!conservar) categoriaActiva = d.categorias.length ? d.categorias[0].nombre : null;
      dibujar();
    } catch (e) {
      raiz.replaceChildren(el("p", { class: "cargando" }, "No pudimos cargar la carta. Revisa tu internet y recarga la página."));
    }
  }

  cargar(false);
})();
