const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const root = path.resolve(__dirname, "../..");
const html = fs.readFileSync(path.join(root, "frontend/index.html"), "utf8");
const script = fs.readFileSync(path.join(root, "frontend/app.js"), "utf8");
const event = {event_id:"11111111-1111-4111-8111-111111111111",organizer_id:"22222222-2222-4222-8222-222222222222",title:"<img src=x onerror=alert(1)>",description:"A real event",venue:"Room",city:"Rabat",category:"Workshop",starts_at:"2028-05-01T12:00:00Z",status:"PUBLISHED"};
const ticket = {ticket_type_id:"33333333-3333-4333-8333-333333333333",name:"General",capacity:20,price_minor:5000,currency:"MAD"};
const order = {order_id:"44444444-4444-4444-8444-444444444444",attendee_id:"55555555-5555-4555-8555-555555555555",event_id:event.event_id,ticket_type_id:ticket.ticket_type_id,quantity:1,status:"PENDING"};
const user = (role, id = order.attendee_id) => ({user_id:id,display_name:"Test User",email:"person@example.test",role,blocked:false});
const response = (value, status = 200) => new Response(status === 204 ? null : JSON.stringify(value), {status, headers:{"Content-Type":"application/json"}});

async function waitFor(predicate, label) {
  for (let i=0;i<100;i++) { if (predicate()) return; await new Promise(resolve=>setTimeout(resolve,10)); }
  throw new Error(`Timed out: ${label}`);
}
function setup(fetcher, session = false) {
  const dom = new JSDOM(html,{url:"http://localhost:8088/",runScripts:"outside-only"});
  const w = dom.window;
  w.fetch = fetcher; w.Headers = Headers;
  w.HTMLElement.prototype.scrollIntoView = function() {};
  w.HTMLDialogElement.prototype.showModal = function() { this.open=true; };
  w.HTMLDialogElement.prototype.close = function() { this.open=false; };
  w.confirm = () => true;
  let sequence=0;
  Object.defineProperty(w.crypto,"randomUUID",{value:()=>`aaaaaaaa-aaaa-4aaa-8aaa-${String(++sequence).padStart(12,"0")}`});
  if (session) w.sessionStorage.setItem("eventhub_token","test-session");
  w.eval(script);
  return dom;
}
function submit(w, form) { form.dispatchEvent(new w.Event("submit",{bubbles:true,cancelable:true})); }
function buttonWithText(doc, text) { return [...doc.querySelectorAll("button")].find(item=>item.textContent.includes(text)); }

test("successful check-in resets the form and keeps the success message", async () => {
  let submitted;
  const dom = setup(async (url, options = {}) => {
    if (url === "/api/identity/me") return response(user("organizer", event.organizer_id));
    if (url.startsWith("/api/availability/events?")) return response([]);
    if (url === "/api/tickets/check-in") {
      submitted = JSON.parse(options.body);
      return response({ticket_id:"demo-ticket"});
    }
    throw new Error(`Unexpected endpoint ${url}`);
  }, true);
  const w = dom.window, d = w.document;
  try {
    await waitFor(() => !d.querySelector('[data-go="checkin"]').hidden, "organizer session");
    d.querySelector('[data-go="checkin"]').click();
    const form = d.querySelector("#checkin-form");
    form.elements.code.value = "demo-ticket-code";
    submit(w, form);
    await waitFor(() => d.querySelector("#checkin-result").textContent.includes("successfully"), "check-in result");
    assert.deepEqual(submitted, {code:"demo-ticket-code"});
    assert.equal(form.elements.code.value, "");
    assert.equal(d.querySelector("#checkin-result .error"), null);
  } finally { dom.window.close(); }
});

test("simulated emails are explicitly labelled and rendered as text", async () => {
  const dom = setup(async url => {
    if (url === "/api/identity/me") return response(user("attendee"));
    if (url.startsWith("/api/availability/events?")) return response([]);
    if (url === "/api/notifications/messages") return response([]);
    if (url === "/api/notifications/simulated-emails") return response([{
      subject:"<img src=x>", body:"Local preview", recipient_email:"person@example.test", captured_at:"2028-01-01T00:00:00Z"
    }]);
    throw new Error(`Unexpected endpoint ${url}`);
  }, true);
  const d = dom.window.document;
  try {
    await waitFor(() => !d.querySelector('[data-go="messages"]').hidden, "session ready");
    d.querySelector('[data-go="messages"]').click();
    await waitFor(() => d.querySelector("#simulated-email-list h3"), "simulated email rendered");
    assert.equal(d.querySelector("#simulated-email-list h3").textContent, "<img src=x>");
    assert.equal(d.querySelector("#simulated-email-list img"), null);
    assert.match(d.querySelector("#simulated-email-list").textContent, /SIMULATED EMAIL/);
  } finally { dom.window.close(); }
});

test("in-app messages remain visible when the simulated email preview is unavailable", async () => {
  const dom = setup(async url => {
    if (url === "/api/identity/me") return response(user("attendee"));
    if (url.startsWith("/api/availability/events?")) return response([]);
    if (url === "/api/notifications/messages") return response([{
      kind:"confirmation", subject:"Booking confirmed", body:"Your booking is ready", sent_at:"2028-01-01T00:00:00Z"
    }]);
    if (url === "/api/notifications/simulated-emails") return response({detail:"Unavailable"},503);
    throw new Error(`Unexpected endpoint ${url}`);
  }, true);
  const d = dom.window.document;
  try {
    await waitFor(() => !d.querySelector('[data-go="messages"]').hidden, "session ready");
    d.querySelector('[data-go="messages"]').click();
    await waitFor(() => d.querySelector("#message-list h3"), "message rendered");
    assert.equal(d.querySelector("#message-list h3").textContent, "Booking confirmed");
    assert.match(d.querySelector("#simulated-email-list").textContent, /unavailable/);
  } finally { dom.window.close(); }
});

test("user can opt in and out of email notifications", async () => {
  let saved = false; const requests = [];
  const dom = setup(async (url, options = {}) => {
    if (url === "/api/identity/me") return response(user("attendee"));
    if (url.startsWith("/api/availability/events?")) return response([]);
    if (url === "/api/notifications/preferences") return response({email_enabled:saved});
    if (url === "/api/notifications/preferences/email" && options.method === "PUT") {
      const body = JSON.parse(options.body); requests.push(body.email_enabled); saved = body.email_enabled;
      assert.equal(options.headers.get("Authorization"), "Bearer test-session");
      return response({email_enabled:saved});
    }
    throw new Error(`Unexpected endpoint ${url}`);
  }, true);
  const w = dom.window, d = w.document;
  try {
    await waitFor(() => !d.querySelector('[data-go="profile"]').hidden, "session ready");
    d.querySelector('[data-go="profile"]').click();
    const form = d.querySelector("#email-preference-form"), select = form.elements.email_enabled;
    await waitFor(() => !select.disabled, "preference loaded");
    assert.equal(select.value, "false");
    select.value = "true"; submit(w, form);
    await waitFor(() => saved && !form.querySelector("button").disabled, "opt-in saved");
    select.value = "false"; submit(w, form);
    await waitFor(() => requests.length === 2 && !form.querySelector("button").disabled, "opt-out saved");
    assert.deepEqual(requests, [true, false]);
  } finally { dom.window.close(); }
});

test("attendee signs in, books, and event text is not interpreted as HTML", async () => {
  let bookingRequest; const bookingKeys=[];
  const dom=setup(async (url,options={})=>{
    if(url.startsWith("/api/availability/events?")) return response([event]);
    if(url==="/api/identity/login") return response({access_token:"test-session"});
    if(url==="/api/identity/me") return response(user("attendee"));
    if(url===`/api/availability/events/${event.event_id}/ticket-types`) return response([ticket]);
    if(url==="/api/orders/orders" && options.method==="POST") {bookingKeys.push(options.headers.get("Idempotency-Key"));if(bookingKeys.length===1)throw new dom.window.Error("Connection lost");bookingRequest=options;return response(order,201);}
    if(url.startsWith("/api/orders/orders?")) return response([order]);
    throw new Error(`Unexpected endpoint ${url}`);
  });
  const w=dom.window, d=w.document;
  try {
    await waitFor(()=>d.querySelector(".event-card"),"event rendered");
    assert.equal(d.querySelector(".event-card h3").textContent,event.title);
    assert.equal(d.querySelector(".event-card img"),null);
    d.querySelector("#sign-in-button").click();
    d.querySelector('#auth-form [name="email"]').value="person@example.test";
    d.querySelector('#auth-form [name="password"]').value="valid-password";
    submit(w,d.querySelector("#auth-form"));
    await waitFor(()=>!d.querySelector('[data-go="bookings"]').hidden,"signed in");
    await waitFor(()=>buttonWithText(d,"View event"),"events reloaded");
    buttonWithText(d,"View event").click();
    await waitFor(()=>buttonWithText(d,"Book tickets"),"ticket choices");
    buttonWithText(d,"Book tickets").click();
    await waitFor(()=>d.querySelector("#notice").textContent.includes("Connection lost"),"booking failure is shown");
    buttonWithText(d,"Book tickets").click();
    await waitFor(()=>bookingRequest && !d.querySelector("#view-bookings").hidden,"booking submitted");
    assert.deepEqual(JSON.parse(bookingRequest.body),{event_id:event.event_id,ticket_type_id:ticket.ticket_type_id,quantity:1});
    assert.deepEqual(bookingKeys,["aaaaaaaa-aaaa-4aaa-8aaa-000000000001","aaaaaaaa-aaaa-4aaa-8aaa-000000000001"]);
    assert.equal(bookingRequest.headers.get("Authorization"),"Bearer test-session");
  } finally { dom.window.close(); }
});

test("organizer creates an event and a priced ticket type", async () => {
  let created=false, eventRequest, ticketRequest;
  const draft={...event,title:"Community gathering",status:"DRAFT"};
  const dom=setup(async(url,options={})=>{
    if(url==="/api/identity/me")return response(user("organizer",event.organizer_id));
    if(url.startsWith("/api/availability/events?"))return response([]);
    if(url.startsWith("/api/availability/my/events?"))return response(created?[draft]:[]);
    if(url==="/api/availability/events"&&options.method==="POST"){eventRequest=JSON.parse(options.body);return response(draft,201);}
    if(url===`/api/availability/events/${event.event_id}/ticket-types`&&options.method==="POST"){ticketRequest=JSON.parse(options.body);created=true;return response(ticket,201);}
    throw new Error(`Unexpected endpoint ${url}`);
  },true);
  const w=dom.window,d=w.document;
  try {
    await waitFor(()=>!d.querySelector('[data-go="organizer"]').hidden,"organizer session");
    d.querySelector('[data-go="organizer"]').click();
    await waitFor(()=>!d.querySelector("#view-organizer").hidden,"organizer view");
    const form=d.querySelector("#create-event-form");
    for(const [name,value] of Object.entries({title:"Community gathering",venue:"Room",city:"Rabat",category:"Workshop",starts_at:"2028-05-01T12:00",ticket_name:"General",capacity:"20",price_minor:"5000",currency:"MAD"})) form.elements[name].value=value;
    submit(w,form);
    await waitFor(()=>created&&d.querySelector("#organizer-list").textContent.includes("Community gathering"),"created event displayed");
    assert.equal(eventRequest.title,"Community gathering"); assert.match(eventRequest.starts_at,/Z$/);
    assert.deepEqual(ticketRequest,{name:"General",capacity:20,price_minor:5000,currency:"MAD"});
  } finally {dom.window.close();}
});

test("organizer sees ticket-derived status counts", async () => {
  const dom=setup(async(url)=>{
    if(url==="/api/identity/me") return response(user("organizer",event.organizer_id));
    if(url.startsWith("/api/availability/events?")) return response([]);
    if(url.startsWith("/api/availability/my/events?")) return response([event]);
    if(url===`/api/dashboard/events/${event.event_id}`) return response({tickets_sold:3,remaining_capacity:17,revenue_by_currency:[],ticket_status_counts:{issued:1,checked_in:2,cancelled:1}});
    if(url===`/api/availability/events/${event.event_id}/ticket-types`) return response([ticket]);
    throw new Error(`Unexpected endpoint ${url}`);
  },true);
  const d=dom.window.document;
  try {
    await waitFor(()=>!d.querySelector('[data-go="organizer"]').hidden,"organizer session");
    d.querySelector('[data-go="organizer"]').click();
    await waitFor(()=>buttonWithText(d,"Manage"),"event list");
    buttonWithText(d,"Manage").click();
    await waitFor(()=>d.querySelector("#organizer-detail").textContent.includes("Checked in"),"ticket metrics");
    const stats=[...d.querySelectorAll("#organizer-detail .stat")].map(item=>[item.querySelector("span").textContent,item.querySelector("strong").textContent]);
    assert.deepEqual(stats.slice(-3),[["Issued","1"],["Checked in","2"],["Cancelled","1"]]);
  } finally {dom.window.close();}
});

test("administrator can approve a pending event", async () => {
  let approved=false;
  const pending={...event,status:"PENDING",title:"Pending event"};
  const dom=setup(async(url,options={})=>{
    if(url==="/api/identity/me")return response(user("administrator"));
    if(url.startsWith("/api/availability/events?"))return response([]);
    if(url.startsWith("/api/availability/admin/events?"))return response([{...pending,status:approved?"PUBLISHED":"PENDING"}]);
    if(url===`/api/availability/events/${event.event_id}/transitions/approve`&&options.method==="POST"){approved=true;return response({...pending,status:"PUBLISHED"});}
    throw new Error(`Unexpected endpoint ${url}`);
  },true);
  const d=dom.window.document;
  try {
    await waitFor(()=>!d.querySelector('[data-go="admin"]').hidden,"administrator session");
    d.querySelector('[data-go="admin"]').click();
    await waitFor(()=>buttonWithText(d,"Approve"),"pending event");
    buttonWithText(d,"Approve").click();
    await waitFor(()=>approved&&d.querySelector("#admin-event-list").textContent.includes("PUBLISHED"),"event approved");
  } finally {dom.window.close();}
});

test("signing out clears private content even if revocation is unavailable", async () => {
  const dom=setup(async(url)=>{
    if(url==="/api/identity/me")return response(user("attendee"));
    if(url.startsWith("/api/availability/events?"))return response([]);
    if(url.startsWith("/api/orders/orders?"))return response([order]);
    if(url===`/api/availability/events/${event.event_id}`)return response({...event,title:"Private booking"});
    if(url==="/api/identity/logout")throw new Error("Identity unavailable");
    throw new Error(`Unexpected endpoint ${url}`);
  },true);
  const d=dom.window.document;
  try {
    await waitFor(()=>!d.querySelector('[data-go="bookings"]').hidden,"attendee session");
    d.querySelector('[data-go="bookings"]').click();
    await waitFor(()=>d.querySelector("#booking-list").textContent.includes("Private booking"),"private booking visible");
    d.querySelector("#sign-out-button").click();
    await waitFor(()=>!d.querySelector("#sign-in-button").hidden,"signed out");
    assert.equal(d.querySelector("#booking-list").textContent,"");
    assert.match(d.querySelector("#notice").textContent,/could not be revoked/);
  } finally {dom.window.close();}
});

test("administrator reviews a failed saga and schedules a safe retry", async () => {
  let retried=false;
  const saga={order_id:order.order_id,stage:"REFUND",attempts:5,last_error:"payment request failed (unavailable)",next_attempt_at:"2028-05-01T12:00:00Z"};
  const dom=setup(async(url,options={})=>{
    if(url==="/api/identity/me")return response(user("administrator"));
    if(url.startsWith("/api/availability/events?"))return response([]);
    if(url.startsWith("/api/availability/admin/events?"))return response([]);
    if(url.startsWith("/api/orders/admin/sagas?"))return response([saga]);
    if(url===`/api/orders/admin/sagas/${order.order_id}/retry`&&options.method==="POST"){retried=true;return response({status:"retry_scheduled"});}
    throw new Error(`Unexpected endpoint ${url}`);
  },true);
  const d=dom.window.document;
  try {
    await waitFor(()=>!d.querySelector('[data-go="admin"]').hidden,"administrator session");
    d.querySelector('[data-go="admin"]').click();
    d.querySelector("#admin-sagas-button").click();
    await waitFor(()=>buttonWithText(d,"Retry safely"),"failed saga displayed");
    assert.match(d.querySelector("#admin-saga-list").textContent,/REFUND/);
    buttonWithText(d,"Retry safely").click();
    await waitFor(()=>retried&&d.querySelector("#notice").textContent.includes("Retry scheduled"),"retry requested");
  } finally {dom.window.close();}
});

test("rate-limited sign-in shows the gateway message", async () => {
  const dom=setup(async(url)=>{
    if(url.startsWith("/api/availability/events?"))return response([]);
    if(url==="/api/identity/login")return response({detail:"Too many requests. Please try again later."},429);
    throw new Error(`Unexpected endpoint ${url}`);
  });
  const w=dom.window,d=w.document;
  try {
    d.querySelector("#sign-in-button").click();
    d.querySelector('#auth-form [name="email"]').value="person@example.test";
    d.querySelector('#auth-form [name="password"]').value="valid-password";
    submit(w,d.querySelector("#auth-form"));
    await waitFor(()=>!d.querySelector("#auth-error").hidden,"rate limit error displayed");
    assert.equal(d.querySelector("#auth-error").textContent,"Too many requests. Please try again later.");
  } finally {dom.window.close();}
});
