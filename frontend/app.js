"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const state = { token: sessionStorage.getItem("eventhub_token"), user: null, view: "discover", authMode: "login", offsets: {events:0,bookings:0,organizer:0,adminEvents:0,adminUsers:0,adminSagas:0}, filters: {} };
const pageSize = 50;

function node(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "className") element.className = value;
    else if (key === "onClick") element.addEventListener("click", value);
    else if (key === "onSubmit") element.addEventListener("submit", value);
    else if (key === "text") element.textContent = value;
    else if (value !== null && value !== undefined) element.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined) element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return element;
}

function notice(message, isError = false) {
  const box = $("#notice"); box.textContent = message; box.className = `notice${isError ? " error" : ""}`; box.hidden = false;
}
function clearNotice() { $("#notice").hidden = true; }
function errorMessage(error) { return error instanceof Error ? error.message : "Something went wrong. Please try again."; }
async function api(service, path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(`/api/${service}${path}`, {method: options.method || (options.body === undefined ? "GET" : "POST"), headers, body: options.body === undefined ? undefined : JSON.stringify(options.body)});
  if (!response.ok) {
    let message = `Request failed (${response.status}).`;
    try { const body = await response.json(); if (typeof body.detail === "string") message = body.detail; } catch (_) { /* Non-JSON error. */ }
    if (response.status === 401 && state.token) { clearSession(); message = "Your session has expired. Please sign in again."; }
    throw new Error(message);
  }
  return response.status === 204 ? null : response.json();
}
function action(label, handler, style = "button-outline") {
  return node("button", {type:"button", className:`button button-small ${style}`, onClick: async event => {
    const button = event.currentTarget; button.disabled = true; clearNotice();
    try { await handler(); } catch (error) { notice(errorMessage(error), true); }
    finally { button.disabled = false; }
  }}, label);
}
function empty(container, message) { container.replaceChildren(node("div", {className:"empty"}, message)); }
function formatDate(value) { const date = new Date(value); return Number.isNaN(date.valueOf()) ? "Date unavailable" : new Intl.DateTimeFormat(undefined,{dateStyle:"medium",timeStyle:"short"}).format(date); }
function currency(amount, code) { try { const formatter = new Intl.NumberFormat(undefined,{style:"currency",currency:code}); return formatter.format(amount / 10 ** formatter.resolvedOptions().maximumFractionDigits); } catch (_) { return `${amount} ${code} (minor units)`; } }
function badge(value) { return node("span", {className:"badge"}, value.replaceAll("_", " ")); }
function field(label, name, value = "", extra = {}) {
  const input = node(extra.tag || "input", {name, ...(extra.tag === "textarea" ? {rows:"3"} : {}), ...extra.attrs});
  input.value = value ?? ""; return node("label", {}, label, input);
}
function pager(selector, key, count, load) {
  const target = $(selector); target.replaceChildren();
  const offset = state.offsets[key];
  if (offset) target.append(action("← Previous", async () => { state.offsets[key] = Math.max(0, offset - pageSize); await load(); }));
  if (count === pageSize) target.append(action("Next →", async () => { state.offsets[key] = offset + pageSize; await load(); }));
}
function roleControls() {
  all("[data-auth]").forEach(element => element.hidden = !state.user);
  all("[data-role]").forEach(element => element.hidden = !state.user || !element.dataset.role.split(" ").includes(state.user.role));
  $("#sign-in-button").hidden = !!state.user; $("#sign-out-button").hidden = !state.user;
  $("#account-label").textContent = state.user ? `${state.user.display_name} · ${state.user.role}` : "Discover something new";
}
function clearSession() {
  state.token = null; state.user = null; state.view = "discover"; sessionStorage.removeItem("eventhub_token");
  for (const selector of ["#booking-list", "#organizer-list", "#organizer-detail", "#admin-event-list", "#admin-user-list", "#admin-saga-list", "#message-list", "#simulated-email-list", "#checkin-result"]) $(selector).replaceChildren();
  $("#organizer-detail").hidden = true; $("#event-detail").hidden = true;
  $("#email-preference-form select").value = "false"; $("#email-preference-form select").disabled = true;
  $("#email-preference-form button").disabled = true;
  all(".view").forEach(element => element.hidden = element.id !== "view-discover");
  all(".nav-item").forEach(element => element.classList.toggle("active", element.dataset.go === "discover"));
  roleControls();
}
async function refreshUser() { state.user = await api("identity", "/me"); roleControls(); }

async function navigate(view) {
  if (view !== "discover" && !state.user) { openAuth(); return; }
  const nav = $(`.nav-item[data-go="${view}"]`);
  if (nav && nav.hidden) { notice("This area is not available for your account.", true); return; }
  state.view = view; clearNotice(); all(".view").forEach(element => element.hidden = element.id !== `view-${view}`);
  all(".nav-item").forEach(element => element.classList.toggle("active", element.dataset.go === view));
  try {
    if (view === "discover") await loadEvents();
    if (view === "bookings") await loadBookings();
    if (view === "organizer") await loadOrganizer();
    if (view === "admin") await loadAdminEvents();
    if (view === "messages") await loadMessages();
    if (view === "profile") {
      $("#profile-form [name=display_name]").value = state.user.display_name; $("#profile-form [name=email]").value = state.user.email;
      const token = state.token, userId = state.user.user_id, form = $("#email-preference-form");
      form.elements.email_enabled.disabled = true; $("button", form).disabled = true;
      const preference = await api("notifications", "/preferences");
      if (state.token === token && state.user?.user_id === userId) {
        form.elements.email_enabled.value = String(preference.email_enabled);
        form.elements.email_enabled.disabled = false; $("button", form).disabled = false;
      }
    }
  } catch (error) { notice(errorMessage(error), true); }
}

function openAuth(mode = "login") {
  state.authMode = mode; const register = mode === "register";
  $("#name-field").hidden = !register; $("#role-field").hidden = !register;
  $("#auth-form [name=display_name]").required = register;
  $("#auth-form [name=password]").minLength = register ? 12 : 1;
  $("#auth-form [name=password]").autocomplete = register ? "new-password" : "current-password";
  $("#auth-title").textContent = register ? "Join the community." : "Good to see you.";
  $("#auth-description").textContent = register ? "Create an attendee or organizer account." : "Sign in to book events and manage your account.";
  $("#auth-switch-text").textContent = register ? "Already have an account?" : "New here?";
  $("#auth-toggle").textContent = register ? "Sign in" : "Create an account";
  $(".auth-submit").textContent = register ? "Create account ↗" : "Sign in ↗";
  $("#auth-error").hidden = true; if (!$("#auth-dialog").open) $("#auth-dialog").showModal();
}

async function loadEvents() {
  const query = new URLSearchParams({...state.filters,limit:String(pageSize),offset:String(state.offsets.events)});
  const events = await api("availability", `/events?${query}`); const list = $("#event-list"); list.replaceChildren(); $("#event-detail").hidden = true;
  if (!events.length) { empty(list,"No events found. Try a different search."); pager("#event-pages","events",0,loadEvents); return; }
  for (const event of events) {
    const art = node("div",{className:"card-art"}, node("span",{className:"art-label"},"GOOD TIMES AHEAD"), node("span",{className:"card-symbol"},"✳"));
    const body = node("div",{className:"card-body"}, badge(event.category), node("h3",{},event.title), node("p",{},event.description || "Join us for this event."),
      node("div",{className:"card-meta"},node("span",{},`◷  ${formatDate(event.starts_at)}`),node("span",{},`⌖  ${event.city}`)),
      node("div",{className:"card-bottom"},node("span",{className:"muted"},event.venue),node("button",{type:"button",className:"text-button",onClick:() => showEvent(event)},"View event ↗")));
    list.append(node("article",{className:"event-card"},art,body));
  }
  pager("#event-pages","events",events.length,loadEvents);
}
async function showEvent(event) {
  clearNotice(); const target = $("#event-detail"); target.hidden = false;
  target.replaceChildren(node("div",{className:"detail-top"},node("div",{},badge(event.category),node("h3",{},event.title),node("p",{className:"muted"},`${formatDate(event.starts_at)} · ${event.venue}, ${event.city}`)),action("Close ×",async()=>{target.hidden=true;})),node("p",{},event.description || ""));
  if (!state.user) { target.append(node("p",{className:"muted"},"Sign in as an attendee to view tickets and book."),action("Sign in",async()=>openAuth(),"button-dark")); target.scrollIntoView({behavior:"smooth",block:"start"}); return; }
  try {
    const types = await api("availability", `/events/${event.event_id}/ticket-types`);
    target.append(node("h3",{},"Tickets"));
    if (state.user.role === "attendee") target.append(node("p",{className:"muted"},"Payments are simulated in this local system; no real charge will be made."));
    if (!types.length) target.append(node("p",{className:"muted"},"No ticket types are available."));
    for (const type of types) {
      const controls = node("div",{className:"item-actions"});
      if (state.user.role === "attendee") {
        const qty = node("input",{type:"number",min:"1",value:"1","aria-label":"Ticket quantity"}); qty.value="1"; qty.className="quantity";
        controls.append(qty,action("Book tickets ↗",async()=>{
          const quantity=Number(qty.value); if (!Number.isInteger(quantity)||quantity<1) throw new Error("Choose a valid quantity.");
          const keyName=`eventhub_booking_${state.user.user_id}_${event.event_id}_${type.ticket_type_id}_${quantity}`;
          let key=sessionStorage.getItem(keyName); if(!key){key=crypto.randomUUID();sessionStorage.setItem(keyName,key);}
          const order=await api("orders","/orders",{body:{event_id:event.event_id,ticket_type_id:type.ticket_type_id,quantity},headers:{"Idempotency-Key":key}});
          sessionStorage.removeItem(keyName); state.offsets.bookings=0; notice(`Booking created. Order status: ${order.status}.`); await navigate("bookings"); notice(`Booking created. Order status: ${order.status}.`);
        },"button-dark"));
      }
      target.append(node("div",{className:"item"},node("div",{},node("h3",{},type.name),node("p",{},currency(type.price_minor,type.currency))),controls));
    }
  } catch (error) { target.append(node("p",{className:"error"},errorMessage(error))); }
  target.scrollIntoView({behavior:"smooth",block:"start"});
}

async function loadBookings() {
  const orders=await api("orders",`/orders?limit=${pageSize}&offset=${state.offsets.bookings}`); const list=$("#booking-list"); list.replaceChildren();
  if(!orders.length){empty(list,"No bookings yet. Explore an event to get started.");pager("#booking-pages","bookings",0,loadBookings);return;}
  for(const order of orders){
    let title = `Event ${order.event_id}`;
    try { title = (await api("availability", `/events/${order.event_id}`)).title; } catch (_) { /* An unavailable or cancelled event still leaves the order visible. */ }
    const info=node("div",{},badge(order.status),node("h3",{},title),node("p",{},`Order ${order.order_id.slice(0,8)} · ${order.quantity} ticket${order.quantity===1?"":"s"}`));
    const controls=node("div",{className:"item-actions"});
    if(order.status==="CONFIRMED") controls.append(action("Cancel booking",async()=>{if(!confirm("Cancel this booking? Eligible unused tickets will be refunded."))return;await api("orders",`/orders/${order.order_id}/cancel`,{body:{}});await loadBookings();notice("Cancellation requested. Refresh to check its progress.");},"button-danger"));
    const item=node("article",{className:"item"},info,controls); list.append(item);
    if(["CONFIRMED","CANCELLING","CANCELLED"].includes(order.status)){
      try { const tickets=await api("tickets",`/orders/${order.order_id}/tickets`); for(const ticket of tickets){
        const line=node("div",{className:"ticket"},node("p",{},`Ticket · ${ticket.status}`),node("p",{className:"ticket-code"},ticket.code));
        line.append(action("Download ticket",async()=>downloadTicket(ticket.ticket_id))); info.append(line);
      }} catch(error) { info.append(node("p",{className:"error"},`Tickets unavailable: ${errorMessage(error)}`)); }
    }
  }
  pager("#booking-pages","bookings",orders.length,loadBookings);
}
async function downloadTicket(id){
  const response=await fetch(`/api/tickets/tickets/${id}/download`,{headers:{Authorization:`Bearer ${state.token}`}});
  if(!response.ok)throw new Error(`Could not download ticket (${response.status}).`);
  const url=URL.createObjectURL(await response.blob()); const link=node("a",{href:url,download:`ticket-${id}.txt`}); document.body.append(link); link.click(); link.remove(); setTimeout(()=>URL.revokeObjectURL(url),1000);
}

async function loadOrganizer(){
  const events=await api("availability",`/my/events?limit=${pageSize}&offset=${state.offsets.organizer}`); const list=$("#organizer-list");list.replaceChildren();$("#organizer-detail").hidden=true;
  if(!events.length)empty(list,"You haven’t created any events yet.");
  for(const event of events){
    const actions=node("div",{className:"item-actions"},action("Manage",async()=>showOrganizerEvent(event)));
    if(["DRAFT","SUSPENDED"].includes(event.status))actions.append(action("Submit for approval",async()=>transition(event,"submit",loadOrganizer)));
    if(!["CANCELLED","REMOVED"].includes(event.status))actions.append(action("Cancel event",async()=>{if(confirm("Cancel this event and request refunds for affected bookings?"))await transition(event,"cancel",loadOrganizer);},"button-danger"));
    list.append(node("article",{className:"item"},node("div",{},badge(event.status),node("h3",{},event.title),node("p",{},`${formatDate(event.starts_at)} · ${event.city}`)),actions));
  }
  pager("#organizer-pages","organizer",events.length,loadOrganizer);
}
async function transition(event, actionName, reload){ await api("availability",`/events/${event.event_id}/transitions/${actionName}`,{body:{}}); await reload(); notice(`Event ${actionName} request completed.`); }
function eventForm(event){
  const form=node("form",{className:"form-grid"},field("Title","title",event.title,{attrs:{required:"",maxlength:"200"}}),field("Venue","venue",event.venue,{attrs:{required:""}}),field("City","city",event.city,{attrs:{required:""}}),field("Category","category",event.category,{attrs:{required:""}}),field("Start date and time","starts_at",localDateTime(event.starts_at),{attrs:{type:"datetime-local",required:""}}),field("Description","description",event.description,{tag:"textarea"}),node("div",{className:"wide"},node("button",{className:"button button-dark",type:"submit"},"Save event")));
  form.addEventListener("submit",async e=>{e.preventDefault();try{const data=Object.fromEntries(new FormData(form));data.starts_at=new Date(data.starts_at).toISOString();await api("availability",`/events/${event.event_id}`,{method:"PUT",body:data});await loadOrganizer();await showOrganizerEvent(await api("availability",`/events/${event.event_id}`));notice("Event updated.");}catch(error){notice(errorMessage(error),true);}});return form;
}
function localDateTime(value){const d=new Date(value);const pad=n=>String(n).padStart(2,"0");return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;}
function ticketFields(ticket={}){return [field("Ticket name","name",ticket.name || "",{attrs:{required:"",maxlength:"100"}}),field("Capacity","capacity",ticket.capacity || "",{attrs:{type:"number",min:"1",required:""}}),field("Price in minor units","price_minor",ticket.price_minor || "",{attrs:{type:"number",min:"1",required:""}}),field("Currency","currency",ticket.currency || "MAD",{attrs:{pattern:"[A-Z]{3}",maxlength:"3",required:""}})];}
async function showOrganizerEvent(event){
  const target=$("#organizer-detail");target.hidden=false;target.replaceChildren(node("div",{className:"detail-top"},node("div",{},badge(event.status),node("h3",{},event.title)),action("Close ×",async()=>{target.hidden=true;})));
  if(!["CANCELLED","REMOVED"].includes(event.status)){const edit=node("details",{},node("summary",{},"Edit event details"),eventForm(event));target.append(edit,node("hr",{className:"divider"}));}
  try {const stats=await api("dashboard",`/events/${event.event_id}`),counts=stats.ticket_status_counts||{};target.append(node("h3",{},"Event performance"),node("div",{className:"stats"},node("div",{className:"stat"},node("strong",{},stats.tickets_sold),node("span",{},"Tickets sold")),node("div",{className:"stat"},node("strong",{},stats.remaining_capacity),node("span",{},"Remaining")),node("div",{className:"stat"},node("strong",{},stats.revenue_by_currency.length?stats.revenue_by_currency.map(x=>currency(x.amount_minor,x.currency)).join(", "):"—"),node("span",{},"Revenue")),node("div",{className:"stat"},node("strong",{},counts.issued??"—"),node("span",{},"Issued")),node("div",{className:"stat"},node("strong",{},counts.checked_in??"—"),node("span",{},"Checked in")),node("div",{className:"stat"},node("strong",{},counts.cancelled??"—"),node("span",{},"Cancelled"))),node("p",{className:"muted"},"Dashboard figures update asynchronously; ticket status and sales may update at different times."));} catch(error){target.append(node("p",{className:"muted"},`Dashboard unavailable: ${errorMessage(error)}`));}
  const types=await api("availability",`/events/${event.event_id}/ticket-types`);target.append(node("hr",{className:"divider"}),node("h3",{},"Ticket types"));
  for(const ticket of types){
    const info=node("details",{},node("summary",{},`${ticket.name} · ${currency(ticket.price_minor,ticket.currency)} · ${ticket.capacity} capacity`));
    if(!["CANCELLED","REMOVED"].includes(event.status)){
      const form=node("form",{className:"form-grid"},ticketFields(ticket),node("div",{className:"wide"},node("button",{type:"submit",className:"button button-dark"},"Save ticket type")));
      form.addEventListener("submit",async e=>{e.preventDefault();try{const data=Object.fromEntries(new FormData(form));data.capacity=Number(data.capacity);data.price_minor=Number(data.price_minor);await api("availability",`/events/${event.event_id}/ticket-types/${ticket.ticket_type_id}`,{method:"PUT",body:data});await showOrganizerEvent(event);notice("Ticket type updated.");}catch(error){notice(errorMessage(error),true);}});info.append(form);
    } target.append(info);
  }
  if(!["CANCELLED","REMOVED"].includes(event.status)){
    const form=node("form",{className:"form-grid"},ticketFields(),node("div",{className:"wide"},node("button",{type:"submit",className:"button button-outline"},"Add ticket type")));
    form.addEventListener("submit",async e=>{e.preventDefault();try{const data=Object.fromEntries(new FormData(form));data.capacity=Number(data.capacity);data.price_minor=Number(data.price_minor);await api("availability",`/events/${event.event_id}/ticket-types`,{body:data});await showOrganizerEvent(event);notice("Ticket type added.");}catch(error){notice(errorMessage(error),true);}});
    target.append(node("hr",{className:"divider"}),node("h3",{},"Add ticket type"),form);
  } target.scrollIntoView({behavior:"smooth",block:"start"});
}

async function loadAdminEvents(){
  $("#admin-events").hidden=false;$("#admin-users").hidden=true;$("#admin-sagas").hidden=true;const status=$("#admin-status").value;const query=new URLSearchParams({limit:String(pageSize),offset:String(state.offsets.adminEvents)});if(status)query.set("status",status);
  const events=await api("availability",`/admin/events?${query}`);const list=$("#admin-event-list");list.replaceChildren();if(!events.length)empty(list,"No events match this status.");
  for(const event of events){const controls=node("div",{className:"item-actions"});const options={PENDING:["approve","remove"],PUBLISHED:["suspend","remove"],SUSPENDED:["remove"],DRAFT:["remove"]}[event.status]||[];
    for(const option of options)controls.append(action(option[0].toUpperCase()+option.slice(1),async()=>{if(option==="remove"&&!confirm("Remove this event?"))return;await transition(event,option,loadAdminEvents);},option==="remove"?"button-danger":"button-outline"));
    list.append(node("article",{className:"item"},node("div",{},badge(event.status),node("h3",{},event.title),node("p",{},`${formatDate(event.starts_at)} · ${event.venue}, ${event.city} · ${event.category}`),node("p",{},event.description || "No description provided."),node("p",{},`Organizer ${event.organizer_id}`)),controls));}
  pager("#admin-event-pages","adminEvents",events.length,loadAdminEvents);
}
async function loadAdminUsers(){
  $("#admin-events").hidden=true;$("#admin-users").hidden=false;$("#admin-sagas").hidden=true;const users=await api("identity",`/admin/users?limit=${pageSize}&offset=${state.offsets.adminUsers}`);const list=$("#admin-user-list");list.replaceChildren();if(!users.length)empty(list,"No users on this page.");
  for(const user of users){const control=user.user_id===state.user.user_id?null:action(user.blocked?"Unblock":"Block",async()=>{if(!user.blocked&&!confirm(`Block ${user.display_name}?`))return;await api("identity",`/admin/users/${user.user_id}/${user.blocked?"unblock":"block"}`,{body:{}});await loadAdminUsers();notice("User access updated.");},user.blocked?"button-outline":"button-danger");list.append(node("article",{className:"item"},node("div",{},badge(user.blocked?"BLOCKED":user.role.toUpperCase()),node("h3",{},user.display_name),node("p",{},user.email)),control));}pager("#admin-user-pages","adminUsers",users.length,loadAdminUsers);
}
async function loadAdminSagas(){
  $("#admin-events").hidden=true;$("#admin-users").hidden=true;$("#admin-sagas").hidden=false;
  const min=Number($("#admin-sagas-min").value);
  const sagas=await api("orders",`/admin/sagas?min_attempts=${min}&limit=${pageSize}&offset=${state.offsets.adminSagas}`);
  const list=$("#admin-saga-list");list.replaceChildren();if(!sagas.length)empty(list,"No booking issues match this filter.");
  for(const saga of sagas){
    const info=node("div",{},badge(saga.stage),node("h3",{},`Order ${saga.order_id}`),node("p",{},`${saga.attempts} consecutive failures · Next retry ${formatDate(saga.next_attempt_at)}`),node("p",{},saga.last_error));
    const history=node("div",{className:"muted"});
    const controls=node("div",{className:"item-actions"},
      action("Retry safely",async()=>{if(!confirm("Schedule this failed step to retry now? Existing payment and refund checks still apply."))return;await api("orders",`/admin/sagas/${saga.order_id}/retry`,{body:{}});await loadAdminSagas();notice("Retry scheduled. Check again for the result.");}),
      action("Retry history",async()=>{const rows=await api("orders",`/admin/sagas/${saga.order_id}/retry-history`);history.replaceChildren();if(!rows.length)history.textContent="No manual retries recorded.";for(const row of rows)history.append(node("p",{},`${formatDate(row.requested_at)} · ${row.stage} · administrator ${row.administrator_id}`));}));
    info.append(history);list.append(node("article",{className:"item"},info,controls));
  }
  pager("#admin-saga-pages","adminSagas",sagas.length,loadAdminSagas);
}
async function loadMessages(){
  const messages = await api("notifications", "/messages");
  let simulated = [], simulationUnavailable = false;
  try { simulated = await api("notifications", "/simulated-emails"); }
  catch (_) { simulationUnavailable = true; }
  const list = $("#message-list"), emails = $("#simulated-email-list");
  list.replaceChildren(); emails.replaceChildren();
  if (!messages.length) empty(list, "No messages yet.");
  if (simulationUnavailable) empty(emails, "Simulated email preview is unavailable.");
  else if (!simulated.length) empty(emails, "No simulated emails yet.");
  for (const message of messages) list.append(node("article", {className:"item"},
    node("div", {}, badge(message.kind.toUpperCase()), node("h3", {}, message.subject),
      node("p", {}, message.body), node("p", {}, formatDate(message.sent_at)))));
  for (const email of simulated) emails.append(node("article", {className:"item"},
    node("div", {}, badge("SIMULATED EMAIL"), node("h3", {}, email.subject),
      node("p", {}, `To: ${email.recipient_email}`), node("p", {}, email.body),
      node("p", {}, formatDate(email.captured_at)))));
}

all("[data-go]").forEach(button=>button.addEventListener("click",()=>navigate(button.dataset.go)));
$("#sign-in-button").addEventListener("click",()=>openAuth());$("#close-auth").addEventListener("click",()=>$("#auth-dialog").close());$("#auth-toggle").addEventListener("click",()=>openAuth(state.authMode==="login"?"register":"login"));
$("#sign-out-button").addEventListener("click",async()=>{let revoked=true;try{await api("identity","/logout",{body:{}});}catch(_){revoked=false;}clearSession();await navigate("discover");notice(revoked?"Signed out.":"Signed out on this tab, but the server session could not be revoked.",!revoked);});
$("#auth-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget,data=Object.fromEntries(new FormData(form)),button=$('.auth-submit');button.disabled=true;$("#auth-error").hidden=true;try{if(state.authMode==="register")await api("identity","/register",{body:{email:data.email,password:data.password,display_name:data.display_name,role:data.role}});const session=await api("identity","/login",{body:{email:data.email,password:data.password}});state.token=session.access_token;sessionStorage.setItem("eventhub_token",state.token);await refreshUser();form.reset();$("#auth-dialog").close();await navigate("discover");notice(`Welcome, ${state.user.display_name}.`);}catch(error){$("#auth-error").textContent=errorMessage(error);$("#auth-error").hidden=false;}finally{button.disabled=false;}});
$("#search-form").addEventListener("submit",async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.currentTarget));state.filters={};for(const key of ["keyword","city","category"])if(data[key].trim())state.filters[key]=data[key].trim();try{if(data.date_from)state.filters.date_from=new Date(`${data.date_from}T00:00:00`).toISOString();if(data.date_to){const end=new Date(`${data.date_to}T00:00:00`);end.setDate(end.getDate()+1);state.filters.date_to=end.toISOString();}state.offsets.events=0;await loadEvents();}catch(error){notice(errorMessage(error),true);}});
$("#create-event-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget,data=Object.fromEntries(new FormData(form)),button=$("button[type=submit]",form);let created;button.disabled=true;try{created=await api("availability","/events",{body:{title:data.title,description:data.description,venue:data.venue,city:data.city,category:data.category,starts_at:new Date(data.starts_at).toISOString()}});await api("availability",`/events/${created.event_id}/ticket-types`,{body:{name:data.ticket_name,capacity:Number(data.capacity),price_minor:Number(data.price_minor),currency:data.currency}});form.reset();await loadOrganizer();notice("Event created. Submit it for approval when ready.");}catch(error){if(created){await loadOrganizer();notice(`Event created, but the ticket type could not be added: ${errorMessage(error)}. Open Manage to add it.`,true);}else notice(errorMessage(error),true);}finally{button.disabled=false;}});
$("#checkin-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget;try{const result=await api("tickets","/check-in",{body:{code:new FormData(form).get("code")}});form.reset();$("#checkin-result").replaceChildren(node("div",{className:"notice"},`Ticket ${result.ticket_id} checked in successfully.`));}catch(error){$("#checkin-result").replaceChildren(node("div",{className:"notice error"},errorMessage(error)));}});
$("#profile-form").addEventListener("submit",async e=>{e.preventDefault();try{await api("identity","/me",{method:"PATCH",body:{display_name:new FormData(e.currentTarget).get("display_name")}});await refreshUser();notice("Profile updated.");}catch(error){notice(errorMessage(error),true);}});
$("#email-preference-form").addEventListener("submit",async e=>{e.preventDefault();const form=e.currentTarget,token=state.token,button=$("button",form);button.disabled=true;try{const result=await api("notifications","/preferences/email",{method:"PUT",body:{email_enabled:form.elements.email_enabled.value==="true"}});if(state.token===token&&state.user){form.elements.email_enabled.value=String(result.email_enabled);notice("Email preference saved.");}}catch(error){notice(errorMessage(error),true);}finally{if(state.token===token&&state.user)button.disabled=false;}});
$("#refresh-bookings").addEventListener("click",()=>loadBookings().catch(error=>notice(errorMessage(error),true)));$("#refresh-messages").addEventListener("click",()=>loadMessages().catch(error=>notice(errorMessage(error),true)));
$("#admin-events-button").addEventListener("click",()=>loadAdminEvents().catch(error=>notice(errorMessage(error),true)));$("#admin-users-button").addEventListener("click",()=>loadAdminUsers().catch(error=>notice(errorMessage(error),true)));$("#admin-status").addEventListener("change",()=>{state.offsets.adminEvents=0;loadAdminEvents().catch(error=>notice(errorMessage(error),true));});
$("#admin-sagas-button").addEventListener("click",()=>loadAdminSagas().catch(error=>notice(errorMessage(error),true)));$("#admin-sagas-min").addEventListener("change",()=>{state.offsets.adminSagas=0;loadAdminSagas().catch(error=>notice(errorMessage(error),true));});
$("#rebuild-button").addEventListener("click",async()=>{if(!confirm("Rebuild the dashboard projection from stored events?"))return;try{const result=await api("dashboard","/rebuild",{body:{}});notice(`Dashboard rebuilt from ${result.events_replayed} events.`);}catch(error){notice(errorMessage(error),true);}});
(async()=>{roleControls();if(state.token){try{await refreshUser();}catch(_){clearSession();}}await navigate("discover");})();
