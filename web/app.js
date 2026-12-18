"use strict";
const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
const currency = (value) => new Intl.NumberFormat("es-CO", {style:"currency",currency:"COP",maximumFractionDigits:0}).format(value || 0);
const date = (value) => new Intl.DateTimeFormat("es-CO", {day:"numeric",month:"long",year:"numeric",timeZone:"America/Bogota"}).format(new Date(value * 1000));
const shortDate = (value) => new Intl.DateTimeFormat("es-CO",{day:"numeric",month:"short",timeZone:"America/Bogota"}).formatToParts(new Date(value * 1000));
const categories = ["Todos","Música","Festivales","Teatro","Deportes","Comedia","Cultura"];
const covers = ["music","festival","theatre","sports","comedy","culture"];
const cover = (name) => covers.includes(name) ? name : "music";
const main = $("main");
const homeMarkup = main.innerHTML;
let session = null;
try { session = JSON.parse(sessionStorage.getItem("ticket-seats-session")); } catch (_) { sessionStorage.removeItem("ticket-seats-session"); }
let page = "home", category = "", city = "", query = "", config = {demo_mode:true}, catalog = [], selectedEvent = null, selectedIds = new Set();
let refreshPromise = null, toastTimer, countdownTimer, searchTimer, loadVersion = 0;

function sessionSave(value) {
  if (value?.user?.id !== session?.user?.id) manageTab = "events";
  session = value;
  if (value) sessionStorage.setItem("ticket-seats-session",JSON.stringify(value));
  else sessionStorage.removeItem("ticket-seats-session");
  setHeader();
}
async function api(path, options = {}, retry = true) {
  const headers = {"Content-Type":"application/json", ...(options.headers || {})};
  if (session?.access_token) headers.Authorization = "Bearer " + session.access_token;
  const response = await fetch("/api" + path, {...options, headers, body: options.body === undefined ? undefined : JSON.stringify(options.body)});
  if (response.status === 401 && retry && session?.refresh_token && !path.startsWith("/auth/")) {
    if (!refreshPromise) refreshPromise = api("/auth/refresh",{method:"POST",body:{token:session.refresh_token}},false)
      .then(sessionSave).catch(() => sessionSave(null)).finally(() => { refreshPromise = null; });
    await refreshPromise;
    if (session) return api(path, options, false);
  }
  if (!response.ok) {
    let error = {};
    try { error = await response.json(); } catch (_) {}
    const detail = error.detail;
    throw new Error(Array.isArray(detail) ? detail.map((item) => item.msg).join(". ") : detail || "No se pudo completar la solicitud.");
  }
  return response.json();
}
function statusBadge(value) {
  const type = ["CONFIRMADA","CONFIRMADO","EMITIDA","ACTIVO","PUBLICADO","VALIDADA","ENTREGADA","VENDIDA","ACCESO_PERMITIDO"].includes(value) ? "good" : ["CANCELADA","CANCELADO","ANULADA","FALLIDA","FALLIDO","RECHAZADO","VENCIDA","BLOQUEADO","INACTIVO"].includes(value) ? "bad" : "pending";
  return '<span class="status '+type+'">'+escapeHtml(value.replaceAll("_"," "))+'</span>';
}
function toast(message) {
  $("toast").textContent = message;
  $("toast").classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("visible"),4500);
}
function modal(title, body) {
  clearInterval(countdownTimer);
  $("modal-title").textContent = title;
  $("modal-body").innerHTML = body;
  if (!$("modal").open) $("modal").showModal();
}
function closeModal() { clearInterval(countdownTimer); $("modal").close(); }
$("close-modal").addEventListener("click",closeModal);
$("modal").addEventListener("close",() => clearInterval(countdownTimer));
function empty(title, text, button = "") { return '<div class="empty"><h3>'+escapeHtml(title)+'</h3><p>'+escapeHtml(text)+'</p>'+button+'</div>'; }
function roles() { return session?.user?.roles || []; }
function has(...expected) { return expected.some(role => roles().includes(role)); }
function setHeader() {
  $("account-button").textContent = session ? session.user.first_name : "Iniciar sesión";
  $("notification-button").classList.toggle("hidden",!session);
  $("manage-nav").classList.toggle("hidden",!has("ADMIN","ORGANIZADOR"));
  $("create-event-nav").classList.toggle("hidden",!has("ADMIN","ORGANIZADOR"));
  $("validate-nav").classList.toggle("hidden",!has("ADMIN","VALIDADOR"));
}
function renderPage(title, subtitle, content, action = "") {
  main.innerHTML = '<section class="page"><div class="page-top"><div><h1>'+escapeHtml(title)+'</h1><p class="subtle">'+escapeHtml(subtitle)+'</p></div>'+action+'</div>'+content+'</section>';
}
function requireLogin() {
  if (session) return true;
  authModal("login");
  return false;
}
async function navigate(next) {
  if (next !== "home" && !requireLogin()) return;
  if (next === "manage" && !has("ADMIN","ORGANIZADOR")) return;
  if (next === "validate" && !has("ADMIN","VALIDADOR")) return;
  page = next;
  document.querySelectorAll(".nav-link").forEach(node => node.classList.toggle("active",node.dataset.page === next));
  window.scrollTo({top:0,behavior:"instant"});
  try {
    if (next === "home") { main.innerHTML = homeMarkup; await initializeHome(); }
    else if (next === "tickets") await ticketsPage();
    else if (next === "orders") await ordersPage();
    else if (next === "notifications") await notificationsPage();
    else if (next === "manage") await managementPage();
    else if (next === "validate") await validationPage();
  } catch(error) { renderPage("No pudimos cargar esta sección","Intenta de nuevo.",empty("Error de conexión",error.message)); }
}
async function initializeHome() {
  $("categories").innerHTML = categories.map(name => '<button class="chip '+((!category && name==="Todos") || name===category?"active":"")+'" data-category="'+escapeHtml(name)+'">'+escapeHtml(name)+'</button>').join("");
  $("search").value = query;
  const cities = await api("/cities");
  if (page !== "home") return;
  $("city").innerHTML += cities.map(item => '<option value="'+escapeHtml(item.id)+'">'+escapeHtml(item.name)+'</option>').join("");
  $("city").value = city;
  $("city").addEventListener("change",event => {city=event.target.value; loadEvents();});
  $("search").addEventListener("input",event => { query=event.target.value; clearTimeout(searchTimer); searchTimer=setTimeout(loadEvents,200); });
  $("explore-button").addEventListener("click",() => $("categories").scrollIntoView({behavior:"smooth",block:"center"}));
  await loadEvents();
}
async function loadEvents() {
  const version = ++loadVersion;
  try {
    catalog = await api("/events?" + new URLSearchParams({category,city_id:city,q:query}));
    if (page !== "home" || version !== loadVersion) return;
    $("results").textContent = catalog.length + (catalog.length === 1 ? " evento disponible" : " eventos disponibles");
    $("events").innerHTML = catalog.length ? catalog.map(eventCard).join("") : empty("No encontramos eventos","Prueba con otra ciudad o categoría.");
  } catch(error) { if(page==="home") $("events").innerHTML=empty("No pudimos cargar el catálogo",error.message); }
}
function eventCard(event) {
  const parts=shortDate(event.starts_at);
  const day=parts.find(item=>item.type==="day")?.value;
  const month=parts.find(item=>item.type==="month")?.value;
  return '<article class="card"><div class="card-cover '+cover(event.image)+'">'+eventCoverPhoto(event)+'<span class="category-badge">'+escapeHtml(event.category)+'</span><span class="date-tag"><strong>'+escapeHtml(day)+'</strong><small>'+escapeHtml(month)+'</small></span></div><div class="card-body"><h3>'+escapeHtml(event.title)+'</h3><p class="event-meta"><span>◉</span>'+escapeHtml(event.city)+' · '+escapeHtml(event.venue)+'</p><p class="event-meta"><span>▦</span>'+escapeHtml(date(event.starts_at))+'</p><div class="card-bottom"><div><div class="price-label">Desde</div><div class="price">'+currency(event.price)+'</div></div><button data-event="'+escapeHtml(event.id)+'">Ver entradas →</button></div></div></article>';
}
function eventCoverPhoto(event) {
  if (!event.image_version) return "";
  const src="/api/events/"+encodeURIComponent(event.id)+"/image?v="+encodeURIComponent(event.image_version);
  return '<img class="cover-photo" src="'+escapeHtml(src)+'" alt="" loading="lazy">';
}
async function showEvent(id) {
  const event = await api("/events/"+encodeURIComponent(id));
  selectedEvent = event;
  selectedIds = new Set();
  modal(event.title,'<div class="detail-cover '+cover(event.image)+'">'+eventCoverPhoto(event)+'</div><p class="event-meta">◉ '+escapeHtml(event.city)+' · '+escapeHtml(event.venue)+'</p><p class="event-meta">▦ '+escapeHtml(date(event.starts_at))+'</p><p class="detail-description">'+escapeHtml(event.description)+'</p><h3>Elige tus entradas</h3><div id="sections"></div><div class="selection-summary"><div><strong id="selection-count">0 entradas</strong><div id="selection-total" class="price">'+currency(0)+'</div></div><button class="button purple" id="reserve-button" disabled>Continuar a la reserva →</button></div><p class="error" id="reserve-error"></p>');
  $("sections").innerHTML = event.sections.map(section => {
    const available = section.entries.filter(entry=>entry.status==="DISPONIBLE");
    const sellable = event.status !== "CANCELADO" && section.sale_start <= Date.now()/1000 && section.sale_end > Date.now()/1000;
    return '<div class="section-choice"><div class="section-choice-head"><div><h3>'+escapeHtml(section.name)+'</h3><p class="subtle">'+available.length+' disponibles · '+(section.kind==="GENERAL"?"Entrada general":"Asientos numerados")+'</p></div><strong>'+currency(section.price)+'</strong></div>'+(section.kind==="GENERAL"?'<label class="event-meta">Cantidad <select data-general="'+escapeHtml(section.id)+'" '+(!sellable?"disabled":"")+'>'+Array.from({length:Math.min(available.length,section.max_per_order)+1},(_,i)=>'<option value="'+i+'">'+i+'</option>').join("")+'</select></label>':'<div class="seat-grid">'+section.entries.map(entry=>'<button class="seat" data-seat="'+escapeHtml(entry.id)+'" '+(entry.status!=="DISPONIBLE"||!sellable?"disabled":"")+'>'+escapeHtml(entry.label)+'</button>').join("")+'</div>')+'</div>';
  }).join("");
  $("sections").addEventListener("change", event => {
    const section = selectedEvent.sections.find(item=>item.id===event.target.dataset.general);
    if(!section) return;
    const old = new Set(selectedIds);
    section.entries.forEach(entry=>selectedIds.delete(entry.id));
    section.entries.filter(entry=>entry.status==="DISPONIBLE").slice(0,Number(event.target.value)).forEach(entry=>selectedIds.add(entry.id));
    if(selectedIds.size>10) {selectedIds=old;event.target.value=section.entries.filter(entry=>old.has(entry.id)).length;toast("Máximo 10 entradas por compra.");}
    updateSelection();
  });
  $("reserve-button").addEventListener("click",checkoutSelection);
}
function updateSelection() {
  let total=0;
  selectedEvent.sections.forEach(section=>section.entries.forEach(entry=>{if(selectedIds.has(entry.id)) total+=section.price;}));
  $("selection-count").textContent=selectedIds.size+" entrada"+(selectedIds.size!==1?"s":"");
  $("selection-total").textContent=currency(total);
  $("reserve-button").disabled=selectedIds.size===0;
  document.querySelectorAll("[data-seat]").forEach(node=>node.classList.toggle("selected",selectedIds.has(node.dataset.seat)));
}
async function checkoutSelection() {
  if(!session) {
    const id=selectedEvent.id, requested=[...selectedIds];
    authModal("login",async()=>{
      await showEvent(id);
      for(const section of selectedEvent.sections) {
        const available=section.entries.filter(entry=>entry.status==="DISPONIBLE"&&requested.includes(entry.id));
        available.forEach(entry=>selectedIds.add(entry.id));
        const select=document.querySelector('[data-general="'+section.id+'"]');
        if(select)select.value=available.length;
      }
      updateSelection();
    });
    return;
  }
  $("reserve-button").disabled=true;
  try {
    const reservation=await api("/reservations",{method:"POST",body:{event_id:selectedEvent.id,entry_ids:[...selectedIds],idempotency_key:crypto.randomUUID()}});
    const order=await api("/orders",{method:"POST",body:{reservation_id:reservation.id}});
    checkoutModal(order);
  } catch(error) { $("reserve-error").textContent=error.message; $("reserve-button").disabled=false; }
}
function checkoutModal(order) {
  const paymentKey=crypto.randomUUID();
  modal("Resumen de compra", '<h3>'+escapeHtml(order.event.title)+'</h3><div class="countdown" id="countdown"></div>'+order.items.map(item=>'<div class="summary-line"><span>'+escapeHtml(item.section)+' · '+escapeHtml(item.label)+'</span><strong>'+currency(item.price)+'</strong></div>').join("")+'<div class="summary-line"><strong>Total a pagar</strong><strong class="price">'+currency(order.total)+'</strong></div><form class="form" id="payment-form" style="margin-top:18px"><p class="notice">'+(config.demo_mode?"Pago de demostración. No se realizará ningún cobro ni se solicitan datos bancarios.":"El pago requiere una pasarela configurada.")+'</p><label>Método de pago<select name="method"><option value="PSE">PSE</option><option value="NEQUI">Nequi</option><option value="TARJETA">Tarjeta</option></select></label>'+(config.demo_mode?'<label>Resultado de demostración<select name="outcome"><option value="approved">Aprobado</option><option value="declined">Rechazado</option></select></label>':'')+'<p class="error"></p><button class="button purple full" type="submit" '+(!config.demo_mode?"disabled":"")+'>Confirmar pago · '+currency(order.total)+'</button><button type="button" class="button secondary full" id="cancel-order">Cancelar reserva</button></form>');
  function tick(){const remaining=Math.max(0,order.reservation.expires_at-Math.floor(Date.now()/1000));$("countdown").textContent=remaining?"Tu reserva vence en "+Math.floor(remaining/60)+":"+String(remaining%60).padStart(2,"0"):"La reserva ha vencido";if(!remaining){$("payment-form").querySelector("[type=submit]").disabled=true;clearInterval(countdownTimer);}}
  tick(); countdownTimer=setInterval(tick,1000);
  bindForm("payment-form",async(data)=>{
    const result=await api("/orders/"+order.id+"/pay",{method:"POST",body:{...data,idempotency_key:paymentKey}});
    closeModal();
    toast(result.status==="CONFIRMADA"?"Compra confirmada. Tus boletas están listas.":"Pago rechazado. Las entradas fueron liberadas.");
    await navigate(result.status==="CONFIRMADA"?"tickets":"orders");
  });
  $("cancel-order").addEventListener("click",async()=>{try{await api("/orders/"+order.id+"/cancel",{method:"POST"});closeModal();toast("Reserva cancelada.");navigate("orders");}catch(error){toast(error.message);}});
}
function bindForm(id, submit) {
  const form=$(id);
  form.addEventListener("submit",async event=>{
    event.preventDefault();
    const button=form.querySelector("[type=submit]");
    const error=form.querySelector(".error");
    if(error) error.textContent="";
    button.disabled=true;
    try{await submit(Object.fromEntries(new FormData(form)));}catch(problem){if(error)error.textContent=problem.message;else toast(problem.message);}finally{button.disabled=false;}
  });
}
function authModal(mode, after = null, token = "") {
  const login=mode==="login", register=mode==="register", verify=mode==="verify", reset=mode==="reset";
  let fields="";
  if(register) fields='<div class="form-grid"><label>Tipo de documento<select name="document_type"><option>CC</option><option>CE</option><option>TI</option><option>PASAPORTE</option></select></label><label>Documento<input name="document_number" required minlength="3" maxlength="30"></label></div><div class="form-grid"><label>Nombres<input name="first_name" required maxlength="80"></label><label>Apellidos<input name="last_name" required maxlength="80"></label></div><label>Teléfono<input name="phone" type="tel" minlength="5" required></label>';
  if(login||register||mode==="forgot") fields+='<label>Correo electrónico<input name="email" type="email" autocomplete="email" required></label>';
  if(login||register||reset) fields+='<label>Contraseña<input name="password" type="password" autocomplete="'+(login?"current-password":"new-password")+'" '+(!login?'minlength="8"':'')+' required></label>';
  if(verify||reset) fields+='<label>Token de '+(verify?"verificación":"recuperación")+'<input name="token" value="'+escapeHtml(token)+'" required></label>';
  const titles={login:"Iniciar sesión",register:"Crea tu cuenta",verify:"Verifica tu correo",forgot:"Recupera tu contraseña",reset:"Nueva contraseña"};
  modal(titles[mode],'<form class="form" id="auth-form">'+fields+'<p class="error"></p><button type="submit" class="button purple full">'+(login?"Entrar":register?"Crear cuenta":verify?"Verificar":reset?"Cambiar contraseña":"Enviar enlace")+'</button><div class="form-switch">'+(login?'<button type="button" class="text-button" data-auth="register">Crear cuenta</button><button type="button" class="text-button" data-auth="forgot">Olvidé mi contraseña</button>':'<button type="button" class="text-button" data-auth="login">Volver al inicio de sesión</button>')+'</div></form>');
  $("auth-form").querySelectorAll("[data-auth]").forEach(node=>node.addEventListener("click",()=>authModal(node.dataset.auth,after)));
  bindForm("auth-form",async data=>{
    const result=await api("/auth/"+mode,{method:"POST",body:data});
    if(login){sessionSave(result);closeModal();toast("Hola, "+result.user.first_name+".");if(after)await after();else if(page!=="home")navigate(page);}
    else if(register){toast(result.message);authModal("verify",after,result.demo_token||"");}
    else if(verify||reset){toast(result.message);authModal("login",after);}
    else {toast(result.message);authModal("reset",after);}
  });
}
async function accountModal() {
  if(!session){authModal("login");return;}
  const user=await api("/auth/me");
  modal("Mi cuenta",'<form class="form" id="profile-form"><p>'+escapeHtml(user.email)+' · '+escapeHtml(user.roles.join(", "))+'</p><div class="form-grid"><label>Nombres<input name="first_name" value="'+escapeHtml(user.first_name)+'" required></label><label>Apellidos<input name="last_name" value="'+escapeHtml(user.last_name)+'" required></label></div><label>Teléfono<input name="phone" value="'+escapeHtml(user.phone)+'" required></label><p class="error"></p><button type="submit" class="button purple">Guardar perfil</button><button type="button" id="logout" class="button secondary">Cerrar sesión</button></form>');
  bindForm("profile-form",async data=>{const profile=await api("/auth/me",{method:"PUT",body:data});sessionSave({...session,user:profile});closeModal();toast("Perfil actualizado.");});
  $("logout").addEventListener("click",async()=>{try{await api("/auth/logout",{method:"POST",body:{token:session.refresh_token}});}catch(_){}sessionSave(null);closeModal();navigate("home");});
}
async function ticketsPage() {
  const tickets=await api("/tickets");
  renderPage("Mis boletas","Tus entradas digitales, listas para el ingreso.",'<div class="page-grid">'+(tickets.length?tickets.map(ticket=>'<article class="ticket-card"><div class="ticket-head"><h3>'+escapeHtml(ticket.title)+'</h3>'+statusBadge(ticket.status)+'</div><p class="event-meta">'+escapeHtml(date(ticket.starts_at))+' · '+escapeHtml(ticket.city)+'</p><p>'+escapeHtml(ticket.section)+' · '+escapeHtml(ticket.label)+'</p><img class="qr-code" data-qr="'+escapeHtml(ticket.id)+'" alt="Código QR de la boleta"><p class="code">'+escapeHtml(ticket.code)+'</p></article>').join(""):empty("Aún no tienes boletas","Explora el catálogo y elige tu próximo evento.",'<button class="button purple" data-page="home">Explorar eventos</button>'))+'</div>');
  for(const image of document.querySelectorAll("[data-qr]")) {
    const response=await fetch("/api/tickets/"+image.dataset.qr+"/qr",{headers:{Authorization:"Bearer "+session.access_token}});
    if(response.ok){const url=URL.createObjectURL(await response.blob());image.onload=()=>URL.revokeObjectURL(url);image.src=url;}
  }
}
async function ordersPage() {
  const [orders,reservations]=await Promise.all([api("/orders"),api("/reservations")]);
  const active=reservations.filter(reservation=>reservation.status==="ACTIVA"&&!orders.some(order=>order.reservation_id===reservation.id));
  renderPage("Mis compras","Consulta tus órdenes y reservas.",(orders.length||active.length?'<div class="page-grid">'+orders.map(order=>'<article class="panel"><div class="ticket-head"><h3>'+escapeHtml(order.event.title)+'</h3>'+statusBadge(order.status)+'</div><p class="subtle">'+order.items.length+' entradas · '+escapeHtml(date(order.created_at))+'</p><p class="price" style="margin-top:15px">'+currency(order.total)+'</p>'+(order.status==="PENDIENTE_PAGO"?'<button class="button purple" data-order="'+escapeHtml(order.id)+'">Continuar pago</button>':order.status==="CONFIRMADA"?'<button class="button secondary" data-page="tickets">Ver boletas</button>':'')+'</article>').join("")+active.map(reservation=>'<article class="panel"><h3>Reserva activa</h3><p>'+reservation.items.length+' entradas · '+currency(reservation.total)+'</p><button class="button purple" data-reservation="'+escapeHtml(reservation.id)+'">Continuar compra</button></article>').join("")+'</div>':empty("Todavía no tienes compras","Tus órdenes aparecerán aquí.",'<button class="button purple" data-page="home">Encontrar eventos</button>')));
}
async function notificationsPage() {
  const [items,pref]=await Promise.all([api("/notifications"),api("/preferences")]);
  renderPage("Notificaciones","Sigue los cambios de tus compras y eventos.",'<div class="panel"><label><input id="preference" type="checkbox" '+(pref.in_app?"checked":"")+'> Recibir notificaciones en la aplicación</label></div>'+(items.length?items.map(item=>'<article class="panel notification '+(!item.read_at?"unread":"")+'"><div><h3>'+escapeHtml(item.subject)+'</h3><p>'+escapeHtml(item.content)+'</p><p class="subtle">'+escapeHtml(date(item.created_at))+'</p></div>'+(!item.read_at?'<button class="button small secondary" data-notification="'+escapeHtml(item.id)+'">Marcar leída</button>':'')+'</article>').join(""):empty("Estás al día","Las notificaciones de eventos y compras aparecerán aquí.")));
  $("preference").addEventListener("change",async event=>{try{await api("/preferences",{method:"PUT",body:{in_app:event.target.checked}});toast("Preferencias guardadas.");}catch(error){toast(error.message);}});
}
function table(headers, rows) {return '<div class="table-wrap"><table><thead><tr>'+headers.map(text=>'<th>'+escapeHtml(text)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(cell=>'<td>'+cell+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>';}
let manageTab="events";
async function managementPage() {
  const [events,report]=await Promise.all([api("/manage/events"),api("/reports")]);
  const sold=report.inventory.find(item=>item.status==="VENDIDA")?.quantity||0;
  const confirmed=report.orders.find(item=>item.status==="CONFIRMADA");
  const tabs=[["events","Eventos"],["reports","Reportes"],...(has("ADMIN")?[["users","Usuarios"],["venues","Ciudades y escenarios"],["audit","Auditoría"],["access","Accesos"],["messages","Mensajería"]]:[])];
  if (!tabs.some(([id]) => id === manageTab)) manageTab = "events";
  const metrics='<div class="metric-grid"><div class="metric"><strong>'+events.length+'</strong><span>Eventos</span></div><div class="metric"><strong>'+sold+'</strong><span>Entradas vendidas</span></div><div class="metric"><strong>'+(confirmed?.quantity||0)+'</strong><span>Compras confirmadas</span></div><div class="metric"><strong>'+currency(confirmed?.amount||0)+'</strong><span>Ventas confirmadas</span></div></div>';
  renderPage(has("ADMIN")?"Panel administrativo":"Panel del organizador","Gestiona tus eventos, ventas y operaciones.",metrics+'<div class="tabs">'+tabs.map(([id,label])=>'<button class="chip '+(manageTab===id?"active":"")+'" data-tab="'+id+'">'+label+'</button>').join("")+'</div><div id="manage-content"></div>','<button class="button purple" id="new-event">+ Crear evento</button>');
  $("new-event").addEventListener("click",createEventModal);
  const content=$("manage-content");
  if(manageTab==="events") content.innerHTML='<div class="panel"><h3>Eventos</h3>'+(events.length?table(["Evento","Ciudad","Estado","Vendidas / aforo","Acciones"],events.map(event=>[escapeHtml(event.title),escapeHtml(event.city),statusBadge(event.status),event.sold+" / "+event.capacity,'<button class="button secondary" data-manage-event="'+escapeHtml(event.id)+'">Detalles</button>'+(event.status==="BORRADOR"?'<button class="button purple" data-publish="'+escapeHtml(event.id)+'">Publicar</button>':["PUBLICADO","EN_VENTA"].includes(event.status)?'<button class="button secondary" data-reschedule="'+escapeHtml(event.id)+'">Reprogramar</button><button class="button danger" data-cancel-event="'+escapeHtml(event.id)+'">Cancelar</button>':"")])):empty("Sin eventos","Crea tu primer evento."))+'</div>';
  if(manageTab==="reports") content.innerHTML='<div class="panel"><h3>Distribución por ciudad</h3>'+table(["Ciudad","Shard lógico","Eventos","Entradas"],report.shards.map(shard=>[escapeHtml(shard.name),escapeHtml(shard.shard),shard.events,shard.entries]))+'</div><div class="panel"><h3>Inventario</h3>'+table(["Estado","Cantidad"],report.inventory.map(item=>[statusBadge(item.status),item.quantity]))+'<h3 style="margin-top:24px">Pagos</h3>'+table(["Estado","Cantidad","Importe"],report.payments.map(item=>[statusBadge(item.status),item.quantity,currency(item.amount)]))+'<button class="button secondary" id="export">Descargar CSV</button></div>';
  if(manageTab==="users") {const users=await api("/admin/users");content.innerHTML='<div class="panel"><div class="page-top"><h3>Usuarios</h3><button class="button purple" id="new-user">+ Crear usuario</button></div>'+table(["Nombre","Correo","Estado","Roles","Acciones"],users.map(user=>[escapeHtml(user.first_name+" "+user.last_name),escapeHtml(user.email),statusBadge(user.status),escapeHtml(user.roles.join(", ")),'<button class="button secondary" data-user="'+escapeHtml(user.id)+'">Editar</button>']))+'</div>';content.users=users;}
  if(manageTab==="venues") {
    const [venues,cities]=await Promise.all([api("/venues"),api("/cities")]);
    const names=Object.fromEntries(cities.map(item=>[item.id,item.name]));
    content.innerHTML='<div class="panel"><div class="page-top"><h3>Ciudades</h3><button class="button purple" id="new-city">+ Crear ciudad</button></div>'+table(["Ciudad","Departamento","Shard"],cities.map(item=>[escapeHtml(item.name),escapeHtml(item.department),escapeHtml(item.shard)]))+'</div><div class="panel"><div class="page-top"><h3>Escenarios</h3><button class="button purple" id="new-venue">+ Crear escenario</button></div>'+table(["Nombre","Ciudad","Dirección","Aforo"],venues.map(venue=>[escapeHtml(venue.name),escapeHtml(names[venue.city_id]),escapeHtml(venue.address),venue.capacity]))+'</div>';
  }
  if(manageTab==="access") {
    const records=await api("/admin/access");
    content.innerHTML='<div class="panel"><h3>Historial de accesos</h3>'+table(["Correo","Resultado","Fecha"],records.map(record=>[escapeHtml(record.email),statusBadge(record.result),escapeHtml(date(record.created_at))]))+'</div>';
  }
  if(manageTab==="audit")content.innerHTML='<div class="panel"><h3>Historial de auditoría</h3><form id="audit-form" class="form"><label>Identificador de correlación<input name="correlation_id" placeholder="Opcional"></label><button class="button purple" type="submit">Consultar</button></form><div id="audit-table"></div></div>';
  if(manageTab==="messages"){const messages=await api("/messaging");content.innerHTML='<div class="panel"><h3>Outbox de eventos</h3>'+table(["Evento","Origen","Estado","Intentos","Correlación","Acciones"],messages.map(item=>[escapeHtml(item.event_type),escapeHtml(item.origin),statusBadge(item.status),item.attempts,escapeHtml(item.correlation_id),item.status==="FALLIDO"?'<button class="button small secondary" data-retry-message="'+escapeHtml(item.id)+'">Reintentar</button>':""]))+'</div>';}
  if($("export")) $("export").addEventListener("click",async()=>{const res=await fetch("/api/reports/export",{headers:{Authorization:"Bearer "+session.access_token}});if(!res.ok){toast("No se pudo exportar.");return;}const href=URL.createObjectURL(await res.blob());const link=document.createElement("a");link.href=href;link.download="ticket-seats.csv";link.click();setTimeout(()=>URL.revokeObjectURL(href),1000);});
  if($("new-venue"))$("new-venue").addEventListener("click",createVenueModal);
  if($("new-city"))$("new-city").addEventListener("click",createCityModal);
  if($("new-user"))$("new-user").addEventListener("click",createUserModal);
  if($("audit-form")){bindForm("audit-form",async(data)=>{const entries=await api("/audit?"+new URLSearchParams(data));$("audit-table").innerHTML=table(["Evento","Servicio","Fecha","Correlación"],entries.map(item=>[escapeHtml(item.event_type),escapeHtml(item.origin),escapeHtml(date(item.created_at)),escapeHtml(item.correlation_id)]));});$("audit-form").requestSubmit();}
}
function imageUploadFields(required = false) {
  return '<div class="image-upload"><label>Imagen del evento<input type="file" id="event-image-file" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" '+(required?'required':'')+'></label><p class="subtle">JPG, PNG o WebP · máximo 5 MB. Las fotografías horizontales se ven mejor en el catálogo.</p><img id="event-image-preview" class="image-preview hidden" alt="Vista previa de la portada"><p class="error" id="image-file-error" aria-live="polite"></p></div>';
}
function readEventImage(file) {
  if (!file) return Promise.resolve(null);
  if (file.size > 5 * 1024 * 1024) return Promise.reject(new Error("La imagen debe pesar máximo 5 MB."));
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>{
      const value=String(reader.result);
      if(!/^data:image\/(jpeg|png|webp);base64,/i.test(value)) {
        reject(new Error("Selecciona una imagen JPG, PNG o WebP."));
      } else resolve(value);
    };
    reader.onerror=()=>reject(new Error("No pudimos leer la imagen."));
    reader.readAsDataURL(file);
  });
}
function bindImagePreview() {
  const input=$("event-image-file"), preview=$("event-image-preview"), error=$("image-file-error");
  input.addEventListener("change",async()=>{
    const file=input.files[0];
    input.setCustomValidity("");
    error.textContent="";
    preview.classList.add("hidden");
    preview.removeAttribute("src");
    try {
      const data=await readEventImage(file);
      if(data && input.files[0]===file){preview.src=data;preview.classList.remove("hidden");}
    } catch(problem) {
      if(input.files[0]===file){input.setCustomValidity(problem.message);error.textContent=problem.message;}
    }
  });
  return ()=>readEventImage(input.files[0]);
}
async function createEventModal() {
  if (!has("ADMIN","ORGANIZADOR")) return;
  const [cities,venues]=await Promise.all([api("/cities"),api("/venues")]);
  modal("Crear evento",'<form id="event-form" class="form"><label>Nombre del evento<input name="title" required minlength="3"></label><label>Descripción<textarea name="description" required minlength="5"></textarea></label><div class="form-grid"><label>Ciudad<select name="city_id" id="event-city">'+cities.map(c=>'<option value="'+escapeHtml(c.id)+'">'+escapeHtml(c.name)+'</option>').join("")+'</select></label><label>Escenario<select name="venue_id" id="event-venue"></select></label></div><div class="form-grid"><label>Categoría<select name="category">'+categories.slice(1).map(c=>'<option>'+escapeHtml(c)+'</option>').join("")+'</select></label><label>Portada predeterminada<select name="image">'+covers.map((c,i)=>'<option value="'+c+'">'+categories[i+1]+'</option>').join("")+'</select></label></div>'+imageUploadFields()+'<div class="form-grid"><label>Inicio<input name="starts_at" type="datetime-local" required></label><label>Fin<input name="ends_at" type="datetime-local" required></label></div><h3>Localidades</h3><div id="section-forms"></div><button class="button secondary" type="button" id="add-section">+ Agregar localidad</button><p class="error"></p><button class="button purple" type="submit">Guardar borrador</button></form>');
  const readImage=bindImagePreview();
  const venueOptions=()=>{$("event-venue").innerHTML=venues.filter(v=>v.city_id===$("event-city").value).map(v=>'<option value="'+escapeHtml(v.id)+'">'+escapeHtml(v.name)+' (aforo '+v.capacity+')</option>').join("");};
  $("event-city").addEventListener("change",venueOptions);venueOptions();
  function addSection(){const block=document.createElement("div");block.className="section-choice form";block.innerHTML='<div class="form-grid"><label>Nombre<input data-field="name" required value="General"></label><label>Tipo<select data-field="kind"><option value="GENERAL">General</option><option value="NUMERADA">Numerada</option></select></label><label>Capacidad<input data-field="capacity" type="number" min="1" max="10000" value="100" required></label><label>Precio COP<input data-field="price" type="number" min="0" value="50000" required></label><label>Filas<input data-field="rows_count" type="number" min="0" value="0" required></label><label>Asientos por fila<input data-field="seats_per_row" type="number" min="0" value="0" required></label><label>Máximo por compra<input data-field="max_per_order" type="number" min="1" max="10" value="6" required></label></div><button type="button" class="text-button remove-section">Quitar localidad</button>';block.querySelector(".remove-section").addEventListener("click",()=>{if($("section-forms").children.length>1)block.remove();});$("section-forms").append(block);}
  addSection();$("add-section").addEventListener("click",addSection);
  bindForm("event-form",async data=>{
    data.image_data=await readImage();
    data.starts_at=new Date(data.starts_at).toISOString();data.ends_at=new Date(data.ends_at).toISOString();
    data.sections=[...$("section-forms").children].map(block=>{const values={};block.querySelectorAll("[data-field]").forEach(input=>values[input.dataset.field]=input.type==="number"?Number(input.value):input.value);return {...values,sale_start:new Date().toISOString(),sale_end:data.starts_at};});
    await api("/manage/events",{method:"POST",body:data});closeModal();toast("Borrador guardado.");manageTab="events";await navigate("manage");
  });
}
async function createVenueModal(){const cities=await api("/cities");modal("Crear escenario",'<form id="venue-form" class="form"><label>Ciudad<select name="city_id">'+cities.map(c=>'<option value="'+escapeHtml(c.id)+'">'+escapeHtml(c.name)+'</option>').join("")+'</select></label><label>Nombre<input name="name" required></label><label>Dirección<input name="address" required></label><label>Aforo<input name="capacity" type="number" min="1" required></label><p class="error"></p><button class="button purple" type="submit">Crear</button></form>');bindForm("venue-form",async data=>{data.capacity=Number(data.capacity);await api("/venues",{method:"POST",body:data});closeModal();managementPage();});}
async function manageEventModal(id) {
  const event=await api("/manage/events/"+id);
  const editable=["PUBLICADO","EN_VENTA","AGOTADO"].includes(event.status);
  const imageEditable=!["CANCELADO","FINALIZADO"].includes(event.status);
  modal(event.title,'<div class="detail-cover '+cover(event.image)+'">'+(event.image_version?'<img id="managed-event-photo" class="cover-photo hidden" alt="Portada del evento">':"")+'</div><p>'+statusBadge(event.status)+' · '+escapeHtml(event.city)+' · '+escapeHtml(date(event.starts_at))+'</p>'+(imageEditable?'<button class="button secondary" id="change-event-image">Cambiar imagen</button>':"")+event.sections.map(section=>{
    const available=section.entries.filter(entry=>["DISPONIBLE","BLOQUEADA"].includes(entry.status));
    return '<div class="section-choice"><h3>'+escapeHtml(section.name)+'</h3><p>'+currency(section.price)+' · '+section.capacity+' entradas</p><p class="subtle">'+Object.entries(section.counts).map(([state,count])=>escapeHtml(state)+": "+count).join(" · ")+'</p>'+(editable&&available.length?'<details><summary>Administrar disponibilidad</summary><div class="seat-grid">'+available.map(entry=>'<button title="'+(entry.status==="BLOQUEADA"?"Desbloquear":"Bloquear")+'" class="seat '+(entry.status==="BLOQUEADA"?"selected":"")+'" data-inventory-entry="'+escapeHtml(entry.id)+'" data-inventory-event="'+escapeHtml(event.id)+'" data-blocked="'+(entry.status==="BLOQUEADA"?"false":"true")+'">'+escapeHtml(entry.label)+'</button>').join("")+'</div></details>':"")+'</div>';
  }).join(""));
  if ($("change-event-image")) $("change-event-image").addEventListener("click",()=>changeEventImageModal(event.id));
  const photo=$("managed-event-photo");
  if (photo) {
    const response=await fetch("/api/manage/events/"+encodeURIComponent(id)+"/image",{headers:{Authorization:"Bearer "+session.access_token}});
    if(response.ok){
      const url=URL.createObjectURL(await response.blob());
      if (!photo.isConnected) URL.revokeObjectURL(url);
      else {photo.onload=()=>URL.revokeObjectURL(url);photo.src=url;photo.classList.remove("hidden");}
    }
  }
}
function changeEventImageModal(id) {
  modal("Cambiar imagen del evento",'<form id="image-edit-form" class="form">'+imageUploadFields(true)+'<p class="error"></p><button class="button purple" type="submit">Guardar imagen</button></form>');
  const readImage=bindImagePreview();
  bindForm("image-edit-form",async ()=>{
    await api("/manage/events/"+encodeURIComponent(id)+"/image",{method:"PUT",body:{image_data:await readImage()}});
    toast("Imagen actualizada.");
    await manageEventModal(id);
  });
}
function createCityModal() {
  modal("Crear ciudad",'<form id="city-form" class="form"><label>Ciudad<input name="name" required minlength="2"></label><label>Departamento<input name="department" required minlength="2"></label><label>Identificador de shard<input name="shard" required minlength="2" placeholder="shard-norte"></label><p class="error"></p><button class="button purple" type="submit">Crear ciudad</button></form>');
  bindForm("city-form",async data=>{await api("/cities",{method:"POST",body:data});closeModal();toast("Ciudad creada.");await managementPage();});
}
function createUserModal() {
  const roles=["COMPRADOR","ORGANIZADOR","VALIDADOR","ADMIN"];
  modal("Crear usuario",'<form id="new-user-form" class="form"><div class="form-grid"><label>Nombres<input name="first_name" required maxlength="80"></label><label>Apellidos<input name="last_name" required maxlength="80"></label><label>Tipo de documento<select name="document_type"><option>CC</option><option>CE</option><option>TI</option><option>PASAPORTE</option></select></label><label>Documento<input name="document_number" required minlength="3" maxlength="30"></label><label>Correo<input type="email" name="email" required></label><label>Teléfono<input name="phone" type="tel" required minlength="5"></label></div><label>Contraseña inicial<input name="password" type="password" required minlength="8" autocomplete="new-password"></label><h3>Roles</h3>'+roles.map(role=>'<label style="display:flex;align-items:center"><input style="width:auto" type="checkbox" name="role" value="'+role+'" '+(role==="COMPRADOR"?"checked":"")+'>'+role+'</label>').join("")+'<p class="error"></p><button class="button purple" type="submit">Crear cuenta activa</button></form>');
  bindForm("new-user-form",async data=>{
    delete data.role;
    data.roles=[...$("new-user-form").querySelectorAll("[name=role]:checked")].map(input=>input.value);
    if (!data.roles.length) throw new Error("Selecciona al menos un rol.");
    await api("/admin/users",{method:"POST",body:data});
    closeModal();toast("Usuario creado.");await managementPage();
  });
}
function editUser(id){const user=$("manage-content").users.find(item=>item.id===id);modal("Editar usuario",'<form class="form" id="user-form"><p>'+escapeHtml(user.email)+'</p>'+["COMPRADOR","ORGANIZADOR","VALIDADOR","ADMIN"].map(role=>'<label style="display:flex;align-items:center"><input style="width:auto" type="checkbox" name="role" value="'+role+'" '+(user.roles.includes(role)?"checked":"")+'>'+role+'</label>').join("")+'<label>Estado<select name="status">'+["ACTIVO","BLOQUEADO","INACTIVO","PENDIENTE_VERIFICACION"].map(state=>'<option '+(state===user.status?"selected":"")+' '+(state==="PENDIENTE_VERIFICACION"?"disabled":"")+'>'+state+'</option>').join("")+'</select></label><p class="error"></p><button class="button purple" type="submit">Guardar</button></form>');bindForm("user-form",async data=>{const roles=[...$("user-form").querySelectorAll("[name=role]:checked")].map(input=>input.value);await api("/admin/users/"+id+"/roles",{method:"PUT",body:{roles}});if(data.status!==user.status&&data.status)await api("/admin/users/"+id+"/status",{method:"PUT",body:{status:data.status}});closeModal();managementPage();});}
function rescheduleModal(id){modal("Reprogramar evento",'<form class="form" id="schedule-form"><label>Nuevo inicio<input type="datetime-local" name="starts_at" required></label><label>Nuevo fin<input type="datetime-local" name="ends_at" required></label><p class="error"></p><button class="button purple" type="submit">Reprogramar</button></form>');bindForm("schedule-form",async data=>{data.starts_at=new Date(data.starts_at).toISOString();data.ends_at=new Date(data.ends_at).toISOString();await api("/manage/events/"+id+"/reschedule",{method:"POST",body:data});closeModal();managementPage();});}
async function validationPage(){const events=await api("/validation/events");renderPage("Validación de ingreso","Escanea o ingresa el código de una boleta.",'<div class="panel" style="max-width:650px"><form class="form" id="validate-form"><label>Evento<select name="event_id" required>'+events.map(event=>'<option value="'+escapeHtml(event.id)+'">'+escapeHtml(event.title)+' · '+escapeHtml(event.city)+'</option>').join("")+'</select></label><label>Código QR o lector USB<input name="code" autofocus required autocomplete="off" placeholder="Código de la boleta"></label><label>Punto de acceso<input name="device" value="Entrada principal" required></label><p class="error"></p><button class="button purple" type="submit">Validar entrada</button></form><div id="validation-result" style="margin-top:18px" aria-live="polite"></div></div>');bindForm("validate-form",async data=>{const result=await api("/validate",{method:"POST",body:data});$("validation-result").innerHTML='<div class="panel"><h3>'+statusBadge(result.result)+'</h3><p>'+(result.allowed?"Ingreso autorizado.":"No se puede permitir el ingreso con esta boleta.")+'</p></div>';$("validate-form").querySelector("[name=code]").value="";$("validate-form").querySelector("[name=code]").focus();});}

document.addEventListener("click",async event=>{
  const button=event.target.closest("button,a[data-page]");
  if(!button) return;
  const d=button.dataset;
  try {
    if(d.page){event.preventDefault();await navigate(d.page);}
    else if(d.createEvent)await createEventModal();
    else if(d.category){category=d.category==="Todos"?"":d.category;document.querySelectorAll("[data-category]").forEach(node=>node.classList.toggle("active",node===button));loadEvents();}
    else if(d.event)await showEvent(d.event);
    else if(d.seat){const section=selectedEvent.sections.find(s=>s.entries.some(e=>e.id===d.seat));if(selectedIds.has(d.seat))selectedIds.delete(d.seat);else if(selectedIds.size>=10||section.entries.filter(e=>selectedIds.has(e.id)).length>=section.max_per_order){toast("Alcanzaste el límite de entradas de esta localidad.");return;}else selectedIds.add(d.seat);updateSelection();}
    else if(d.order)checkoutModal(await api("/orders/"+d.order));
    else if(d.reservation)checkoutModal(await api("/orders",{method:"POST",body:{reservation_id:d.reservation}}));
    else if(d.notification){await api("/notifications/"+d.notification+"/read",{method:"POST"});notificationsPage();}
    else if(d.tab){manageTab=d.tab;managementPage();}
    else if(d.manageEvent)await manageEventModal(d.manageEvent);
    else if(d.inventoryEntry){await api("/manage/events/"+d.inventoryEvent+"/inventory/"+d.inventoryEntry,{method:"PUT",body:{blocked:d.blocked==="true"}});await manageEventModal(d.inventoryEvent);toast("Disponibilidad actualizada.");}
    else if(d.retryMessage){await api("/messaging/"+d.retryMessage+"/retry",{method:"POST"});await managementPage();toast("Reintento iniciado.");}
    else if(d.publish){await api("/manage/events/"+d.publish+"/publish",{method:"POST"});toast("Evento publicado.");managementPage();}
    else if(d.cancelEvent){if(window.confirm("¿Cancelar este evento y anular sus entradas?")){await api("/manage/events/"+d.cancelEvent+"/cancel",{method:"POST"});managementPage();}}
    else if(d.reschedule)rescheduleModal(d.reschedule);
    else if(d.user)editUser(d.user);
  } catch(error){toast(error.message);}
});
$("account-button").addEventListener("click",()=>accountModal().catch(error=>{sessionSave(null);authModal("login");toast(error.message);}));
(async function start(){
  setHeader();
  try{config=await api("/config");await initializeHome();}catch(error){toast(error.message);}
  const params=new URLSearchParams(location.search);
  if(params.has("verify"))authModal("verify",null,params.get("verify"));
  if(params.has("reset"))authModal("reset",null,params.get("reset"));
  if(params.has("verify")||params.has("reset"))history.replaceState({},document.title,location.pathname);
})();
