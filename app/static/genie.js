// Genie's web page. Text from the server is only ever set as textContent, never as HTML,
// so a dish name or LLM reply can never run as code.

const $ = (id) => document.getElementById(id);
const el = (tag, className = "", text = "") =>
  Object.assign(document.createElement(tag), { className, textContent: text });

let token = localStorage.getItem("token");
let formMode = "login"; // login, signup or profile
let page = new AbortController(); // stops the live orders when the chat is redrawn or the user logs out

async function api(method, path, body) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  if (body && !(body instanceof FormData)) { // a recording is sent as a form, everything else as JSON
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const response = await fetch("/api" + path, { method, headers, body });
  const data = response.status === 204 ? null : await response.json();
  if (response.ok) return data;
  if (response.status === 401 && token) logout();
  // Our own rules send error.message. Failed input checks send a list called detail.
  const problem = data.detail?.[0];
  throw new Error(data.error?.message ?? (problem ? `${problem.loc.at(-1)}: ${problem.msg}` : "Something went wrong"));
}

// ---- login, sign up and profile share one form ----

function showForm(mode, profile = {}) {
  formMode = mode;
  $("welcome").hidden = false;
  $("app").hidden = true;
  document.querySelectorAll("#account-form [data-for]").forEach((field) => {
    field.hidden = !field.dataset.for.split(" ").includes(mode);
    field.querySelectorAll("input:not([type=checkbox]), select").forEach((input) => {
      input.disabled = field.hidden;
      input.required = !field.hidden;
      if (input.name in profile) input.value = profile[input.name];
    });
    field.querySelectorAll("[type=checkbox]").forEach((box) => {
      box.checked = Boolean(profile.allergens?.includes(box.value));
    });
  });
  document.querySelector(".tabs").hidden = mode === "profile";
  $("show-login").classList.toggle("active", mode === "login");
  $("show-signup").classList.toggle("active", mode === "signup");
  $("form-submit").textContent = { login: "Log in", signup: "Create account", profile: "Save profile" }[mode];
  $("form-error").textContent = "";
}

async function submitForm(event) {
  event.preventDefault();
  const form = new FormData($("account-form"));
  const data = Object.fromEntries(form);
  if (formMode !== "login") {
    data.allergens = form.getAll("allergens");
    data.budget = Number(data.budget);
  }
  try {
    if (formMode === "profile") await api("PATCH", "/me", data);
    else token = (await api("POST", `/auth/${formMode}`, data)).token;
    await openApp();
  } catch (error) {
    $("form-error").textContent = error.message;
  }
}

function logout() {
  page.abort();
  if (token) fetch("/api/auth/logout", { method: "POST", headers: { Authorization: `Bearer ${token}` } });
  token = null;
  localStorage.removeItem("token");
  showForm("login");
}

async function openApp() {
  localStorage.setItem("token", token);
  page.abort();
  page = new AbortController();
  const [me, history, orders, usual] = await Promise.all([
    api("GET", "/me"), api("GET", "/genie/history"), api("GET", "/orders"), api("GET", "/usual"), refreshCart(),
  ]);
  const avoids = me.allergens.length ? `, no ${me.allergens.join(", ").replace("_", " ")}` : "";
  $("who").textContent = `${me.name}: ${me.diet}${avoids}, ${me.city}`;
  $("messages").replaceChildren();
  add("genie", `Hi ${me.name}! What would you like to eat?`);
  history.forEach((line) => add(line.role === "user" ? "user" : "genie", line.text));
  if (!history.length) addSuggestions(usual.dishes[0]);
  orders.filter((order) => !FINISHED.includes(order.status)).forEach((order) => followOrder(order.id));
  $("welcome").hidden = true;
  $("app").hidden = false;
  $("chat-input").focus();
}

// ---- cart ----

const row = (left, right, className = "line") => {
  const line = el("div", className);
  line.append(el("span", "", left), el("span", "", right));
  return line;
};

async function refreshCart() {
  const cart = await api("GET", "/cart");
  const box = $("cart");
  if (!cart.items.length) return box.replaceChildren(el("p", "note", "Empty. Ask Genie for something tasty."));
  box.replaceChildren(el("p", "note", cart.restaurant_name));
  for (const item of cart.items) {
    const stepper = el("div", "stepper");
    for (const [label, change] of [["−", -1], ["+", 1]]) {
      const button = el("button", "", label);
      button.ariaLabel = `${change > 0 ? "One more" : "One less"} ${item.name}`;
      button.onclick = async () => {
        await api("PATCH", `/cart/items/${item.dish_id}`, { quantity: item.quantity + change });
        refreshCart();
      };
      stepper.append(button);
    }
    stepper.children[0].after(el("span", "", item.quantity));
    box.append(row(item.name, `₹${item.line_total}`), stepper);
  }
  box.append(row("Total", `₹${cart.total}`, "line total"), el("p", "note", `Arrives in about ${cart.eta_minutes} min`));
  if (cart.over_budget) box.append(el("p", "warn", `Above your usual budget of ₹${cart.budget}`));
}

// ---- live order tracking ----

const STEPS = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant accepted",
  PREPARING: "Being prepared",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
};
const NEWS = { OUT_FOR_DELIVERY: "Your food is on the way!", DELIVERED: "Your food is here. Enjoy your meal!" };
const FINISHED = ["DELIVERED", "CANCELLED"];

function showOrder(card, order) {
  const steps = el("ol", "steps");
  for (const [status, label] of Object.entries(STEPS)) {
    const reached = order.timeline.find((step) => step.status === status);
    const time = reached ? new Date(reached.at).toLocaleTimeString([], { timeStyle: "medium" }) : "";
    const step = el("li", reached ? "done" : "");
    step.append(row(label, time));
    steps.append(step);
  }
  card.replaceChildren(el("h2", "", `${order.restaurant_name}, ₹${order.total}`), steps);
  if (order.status === "CANCELLED") card.append(el("p", "warn", "This order was cancelled."));
  if (!FINISHED.includes(order.status)) card.append(el("p", "note", "Demo speed: a full delivery takes 3 minutes."));
  if (order.can_cancel) {
    const cancel = el("button", "", "Cancel order");
    cancel.onclick = () =>
      api("POST", `/orders/${order.id}/cancel`)
        .then((cancelled) => showOrder(card, cancelled))
        .catch((error) => add("genie error", error.message));
    card.append(cancel);
  }
}

async function followOrder(id) {
  const { signal } = page;
  const card = add("card order");
  let status = null;
  while (!FINISHED.includes(status) && !signal.aborted) {
    try {
      // Not EventSource, because it cannot send the login token as a header.
      const response = await fetch(`/api/orders/${id}/live`, { headers: { Authorization: `Bearer ${token}` }, signal });
      if (!response.ok) return;
      await readLines(response, (line) => {
        if (!line.startsWith("data:")) return;
        const order = JSON.parse(line.slice(5));
        if (status && status !== order.status && NEWS[order.status]) add("genie", NEWS[order.status]);
        status = order.status;
        showOrder(card, order);
      });
    } catch {
      await new Promise((wait) => setTimeout(wait, 3000)); // the connection dropped, so connect again
    }
  }
}

// ---- chat ----

// Streams arrive in pieces that can end anywhere, so wait for each full line.
async function readLines(response, onLine) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (let part = await reader.read(); !part.done; part = await reader.read()) {
    const lines = (buffer + part.value).split("\n");
    buffer = lines.pop();
    lines.forEach(onLine);
  }
}

const TOOL_NAMES = {
  search_restaurants: "Search",
  get_menu: "Menu",
  add_to_cart: "Add to cart",
  update_cart_item: "Change cart",
  view_cart: "Cart",
  preview_order: "Preview",
  place_order: "Place order",
  track_order: "Track order",
  cancel_order: "Cancel order",
  get_usual: "Usual order",
};

function add(className, text = "", tag = "div") {
  const node = el(tag, className, text);
  $("messages").append(node);
  node.scrollIntoView({ block: "end" });
  return node;
}

function addSuggestions(favourite) {
  const ideas = { "Something spicy under ₹300": "Something spicy under ₹300", "A light lunch": "Get me a light lunch" };
  if (favourite && !favourite.problem) ideas[`My usual: ${favourite.name}`] = "Order my usual";
  const box = add("actions");
  for (const [label, message] of Object.entries(ideas)) {
    const button = el("button", "", label);
    button.onclick = () => send(message);
    box.append(button);
  }
}

function addTrace(event) {
  const trace = add("trace", "", "details");
  trace.append(el("summary", "", `${TOOL_NAMES[event.name] ?? event.name}…`), el("code", "", `${event.name} ${event.args}`));
  return trace;
}

function addPreview({ cart, delivery_address, needs_second_confirmation }) {
  const card = add("card preview");
  card.append(el("h2", "", `Your order from ${cart.restaurant_name}`));
  cart.items.forEach((item) => card.append(row(`${item.quantity} × ${item.name}`, `₹${item.line_total}`)));
  card.append(row("Total", `₹${cart.total}`, "line total"));
  card.append(el("p", "note", `To ${delivery_address}, in about ${cart.eta_minutes} min`));
  if (cart.over_budget) card.append(el("p", "warn", `Above your usual budget of ₹${cart.budget}`));
  if (needs_second_confirmation) card.append(el("p", "warn", "Above ₹2,000, so Genie will ask you twice"));
  const actions = el("div", "actions");
  const yes = el("button", "primary", "Yes, place the order");
  const no = el("button", "", "Not yet");
  yes.onclick = () => send("Yes, place the order");
  no.onclick = () => send("No, not yet");
  actions.append(yes, no);
  card.append(actions);
}

// ready, recording or waiting. Only one message can be on its way at a time.
function setMode(mode) {
  const recording = mode === "recording";
  $("send").disabled = mode !== "ready";
  $("speak").disabled = mode === "waiting";
  $("speak").textContent = recording ? "Done" : "Speak";
  $("speak").classList.toggle("recording", recording);
  $("chat-input").placeholder = recording ? "Listening. Press Done when you finish." : HINT;
}

async function send(text, spoken = false) {
  if (!text.trim() || $("send").disabled) return;
  speechSynthesis.cancel();
  document.querySelectorAll(".actions").forEach((old) => old.remove()); // only the newest preview has buttons
  setMode("waiting");
  $("chat-input").value = "";
  add("user", text);
  const thinking = add("genie thinking", "Thinking…");
  const traces = {};
  let bubble = null;
  let reply = ""; // what to read out if the user spoke
  let total = "";

  const handle = (event) => {
    if (event.type === "text") {
      bubble ??= add("genie");
      bubble.textContent += event.text;
      reply += event.text;
    } else if (event.type === "tool") {
      bubble = null; // text after a tool call starts a new bubble
      reply += " ";
      traces[event.id] = addTrace(event);
    } else if (event.type === "tool_result") {
      traces[event.id].classList.add(event.ok ? "ok" : "blocked");
      traces[event.id].firstChild.textContent = `${TOOL_NAMES[event.name] ?? event.name}: ${event.summary}`;
      if (event.name === "preview_order" && event.ok) {
        addPreview(event.data);
        total = `The total is ${event.data.cart.total} rupees. `;
      }
      if (event.name === "place_order" && event.data?.order) followOrder(event.data.order.id);
      refreshCart();
    } else if (event.type === "error") {
      add("genie error", event.message);
      reply += event.message;
    }
    $("messages").append(thinking); // keep it at the bottom
    thinking.scrollIntoView({ block: "end" });
  };

  try {
    const response = await fetch("/api/genie/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ message: text }),
    });
    if (response.status === 401) return logout();
    await readLines(response, (line) => handle(JSON.parse(line)));
    if (spoken) speak(total + reply);
  } catch {
    add("genie error", "The connection dropped. Please try again.");
  } finally {
    thinking.remove();
    setMode("ready");
    if (!spoken) $("chat-input").focus(); // on a phone this opens the keyboard
  }
}

// ---- voice ----

const HINT = $("chat-input").placeholder;
let recorder = null;

function speak(text) {
  const speech = new SpeechSynthesisUtterance(text);
  speech.lang = /[\u0900-\u097F]/.test(text) ? "hi-IN" : "en-IN"; // Hindi script needs a Hindi voice
  speechSynthesis.speak(speech);
}

// Checked in code, because an AI sometimes "hears" words in a silent recording.
async function isSilent(sound) {
  const audio = await new OfflineAudioContext(1, 1, 16000).decodeAudioData(await sound.arrayBuffer());
  return !audio.getChannelData(0).some((level) => Math.abs(level) > 0.01);
}

// Records until the user presses the button again, for 30 seconds at most.
async function record() {
  const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
  const parts = [];
  const tape = new MediaRecorder(mic);
  const stopped = new Promise((resolve) => (tape.onstop = resolve));
  tape.ondataavailable = (event) => parts.push(event.data);
  AbortSignal.any([page.signal, AbortSignal.timeout(30000)]).onabort = () => {
    if (tape.state === "recording") tape.stop();
  };
  tape.start();
  recorder = tape;
  setMode("recording");
  await stopped;
  recorder = null;
  setMode("waiting");
  mic.getTracks().forEach((track) => track.stop()); // turns the browser's recording sign off
  return new Blob(parts, { type: tape.mimeType });
}

async function talk() {
  if (recorder) return recorder.stop(); // the second press
  const { signal } = page;
  speechSynthesis.cancel(); // or it would record Genie's own voice
  setMode("waiting");
  try {
    const sound = await record();
    if (signal.aborted) return; // the user logged out or started a new chat
    if (await isSilent(sound)) throw new Error("I did not hear anything. Is your microphone on?");
    const form = new FormData();
    form.append("audio", sound, "voice");
    const { text } = await api("POST", "/genie/listen", form);
    if (signal.aborted) return;
    setMode("ready");
    await send(text, true);
  } catch (error) {
    const blocked = error.name === "NotAllowedError";
    add("genie error", blocked ? "Please allow the microphone in your browser, or type instead." : error.message);
  } finally {
    setMode("ready");
  }
}

// ---- wiring ----

$("show-login").onclick = () => showForm("login");
$("show-signup").onclick = () => showForm("signup");
$("account-form").onsubmit = submitForm;
$("form-cancel").onclick = openApp;
$("edit-profile").onclick = async () => showForm("profile", await api("GET", "/me"));
$("logout").onclick = logout;
$("new-chat").onclick = async () => {
  await api("DELETE", "/genie/history");
  openApp();
};
$("chat-form").onsubmit = (event) => {
  event.preventDefault();
  send($("chat-input").value);
};
$("speak").onclick = talk;
document.querySelectorAll("[data-demo]").forEach((button) => {
  button.onclick = async () => {
    token = (await api("POST", "/auth/login", { email: button.dataset.demo, password: "twiggy-demo-123" })).token;
    openApp();
  };
});

if (token) openApp().catch(() => showForm("login"));
else showForm("login");
