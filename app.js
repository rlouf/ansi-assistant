const main = byId("main"),
  dialog = byId("dialog");
const $ = (sel) => document.querySelector(sel);
const escapeText = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const esc = escapeText;
const icons = {
  plus: "M12 5v14M5 12h14",
  edit: "m4 16 11-11 4 4L8 20H4zM13 7l4 4",
  close: "m6 6 12 12M6 18 18 6",
  download: "M12 3v12M7 10l5 5 5-5M4 16v4h16v-4",
  chat: "M4 4h16v13H9l-5 4zM8 9h8M8 12h5",
  file: "M5 3h9l5 5v13H5zM14 3v5h5M9 12h6M9 16h6",
  reset: "M4 10a8 8 0 1 1 1 6M4 3v7h7",
  send: "M12 20V4m-7 7 7-7 7 7",
  more: "M4 12h.2M12 12h.2M20 12h.2",
  tick: "m4 12 5 5L20 6",
  back: "M21 12H3m7-7-7 7 7 7",
  clock: "M21 12A9 9 0 1 0 3 12a9 9 0 1 0 18 0M12 7v5l3 2",
};
const ico = (k) =>
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="' +
  (k === "more" ? 4 : 1.75) +
  '" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  icons[k] +
  '"/></svg>';
const presets = [
  [
    "Plan my morning",
    "Pick a priority and find time for it.",
    "Morning brief",
    "Start with the most important thing I promised someone. Check my notes for deadlines and suggest a focused block of time. Keep the brief under 100 words.",
  ],
  [
    "Wrap up my day",
    "Carry unfinished work into tomorrow.",
    "Evening recap",
    "Summarize what I finished today. List open commitments and recommend one small action for tomorrow morning.",
  ],
  [
    "Just chat",
    "Ask questions and save a preference.",
    "Personal assistant",
    "Help me think through questions. Use my notes when relevant and ask a short follow-up if anything is unclear.",
  ],
  ["Create your own agent", "Start with a name and instructions.", "", ""],
];
const models = {
  "": "Workspace default",
  codex: "ChatGPT / Codex",
  claude: "Anthropic",
  ollama: "Local model via Ollama",
  customProfile: "Another profile…",
};
const scheduleLabels = { off: "On demand", weekdays: "Weekdays", daily: "Every day", weekly: "Mondays" };
let state = { revision: 0, agents: [], live: false },
  selected = "",
  tab = "chat",
  step = 0,
  queue = [],
  draft,
  editing = false,
  editSlot = -1,
  busy = false;
let toastTimer;
const storageKey = "ansi-assistant.v2";
function cache(action, key, value) {
  try {
    return action === "get" ? localStorage.getItem(key) : localStorage.setItem(key, value);
  } catch {
    return null;
  }
}
const selectedAgent = () => state.agents.find((a) => a.id === selected) || state.agents[0];
function toast(text, ms = 4200) {
  if (state.warning) {
    text = state.warning;
    ms = 9000;
    delete state.warning;
  }
  const t = byId("toast");
  t.hidden = false;
  t.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), ms);
}
async function request(path, data) {
  const res = await fetch(
    path,
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Ansi-Assistant": "1" },
          body: JSON.stringify({ revision: state.revision, ...data }),
        }
      : { cache: "no-store" },
  );
  if (!res.headers.get("content-type")?.includes("application/json"))
    throw Error("The service is unavailable. Reopen this page to reconnect.");
  const result = await res.json();
  if (!res.ok) throw Error(result.error || "Could not save your work.");
  return result;
}
async function write(data) {
  if (busy) return false;
  busy = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    if (hosted) state = await request(data.prompt ? "/api/chat" : "/api/state", data);
    else {
      const changed = { ...state, agents: data.agents, revision: state.revision + 1 };
      if (cache("set", storageKey, JSON.stringify(changed)) === null)
        toast("Browser storage is unavailable. Download your files before closing the tab.");
      state = changed;
    }
    return true;
  } catch (e) {
    toast(e.message, 8500);
    return false;
  } finally {
    busy = false;
    document.body.removeAttribute("aria-busy");
  }
}
function blank(kind = 0) {
  return {
    id: "",
    kind,
    name: presets[kind][2],
    instructions: presets[kind][3],
    model: "",
    enabled: true,
    calendar: false,
    telegram: false,
    schedule: "off",
    time: kind === 1 ? "17:30" : "08:30",
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    notes: "",
    messages: [],
  };
}
function slug(a) {
  if (a.id) return a.id;
  const norm =
    a.name
      .normalize("NFKD")
      .toLowerCase()
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]+/g, "-")
      .slice(0, 55)
      .replace(/^-|-$/g, "") || "my-agent";
  const taken = new Set([...state.agents, ...queue].map((item) => item.id));
  let id = norm,
    i = 2;
  while (taken.has(id)) id = norm + "-" + i++;
  return id;
}
function manifest(a) {
  const lines = ["---", "name: " + JSON.stringify(a.name.trim() || "Your agent")];
  if (a.model) lines.push("model: " + a.model);
  if (!a.enabled) lines.push("enabled: false");
  if (a.calendar) lines.push("plugins:", "  calendar: [read]");
  if (a.schedule !== "off") {
    const [hour, min] = (a.time || "08:30").split(":").map(Number);
    lines.push(
      "schedules:",
      '  - cron: "' +
        min +
        " " +
        hour +
        " * * " +
        { daily: "*", weekly: "1", weekdays: "1-5" }[a.schedule] +
        '"',
      "    timezone: " + JSON.stringify(a.timezone),
    );
  }
  return [...lines, "---", a.instructions.trim() || "Your instructions will appear here.", ""].join("\n");
}
function download(a) {
  const url = URL.createObjectURL(new Blob([manifest(a)], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = slug(a) + ".md";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
const frequency = (a) =>
  a.schedule === "off" ? "On demand" : scheduleLabels[a.schedule] + " · " + a.time;
const modelLabel = (a) => models[a.model] || a.model;
const heading = (title, body) =>
  '<h1 id="title" tabindex="-1">' + esc(title) + '</h1><p class="lead">' + body + "</p>";
const row = (k, v) => '<div class="smallbox"><span>' + esc(k) + "</span><b>" + esc(v) + "</b></div>";
const button = (id, label, cls = "action", extra = "") =>
  '<button type="button" class="' + cls + '" data-cmd="' + id + '" ' + extra + ">" + label + "</button>";
const select = (name, labels, chosen) =>
  '<select name="' +
  name +
  '">' +
  Object.entries(labels)
    .map(
      ([v, label]) =>
        '<option value="' +
        esc(v) +
        '" ' +
        (chosen === v ? "selected" : "") +
        ">" +
        esc(label) +
        "</option>",
    )
    .join("") +
  "</select>";
const toggle = (key, caption, info) =>
  '<label class="switch"><span><strong>' +
  esc(caption) +
  "</strong><small>" +
  esc(info) +
  '</small></span><input type="checkbox" name="' +
  key +
  '" ' +
  (draft[key] ? "checked" : "") +
  "></label>";
const tag = (txt) => '<span class="tag"><i class="light"></i>' + esc(txt) + "</span>";
const art = '<canvas class="art" id="scene" width="300" height="96" aria-hidden="true"></canvas>';
const textCode = (txt) => '<pre class="code">' + esc(txt) + "</pre>";
const tinyArt = (k) =>
  '<canvas class="thumb" width="300" height="96" data-scene="' + k + '" aria-hidden="true"></canvas>';
const miniatures = () =>
  document.querySelectorAll(".thumb").forEach((el) => scene(Number(el.dataset.scene), el));
function footer() {
  byId("mode").textContent = state.live ? "LOCAL RUNTIME" : hosted ? "WEB PREVIEW" : "OFFLINE PREVIEW";
  byId("notice").textContent = state.live
    ? "Messages run through your local ansi installation."
    : "Agent files are real. Sample replies and integrations are simulated.";
}
function sample(a) {
  if (a.kind === 0)
    return [
      "What should I focus on today?",
      "You promised Mira the launch plan <b>by noon</b>. The draft is ready. It still needs a price for the pilot.",
      a.calendar
        ? "Your first call starts at <b>09:30</b>. Use 08:45–09:15 to check the price and send the draft."
        : "Start with the pilot price. Confirm it with Jules, then send the plan to Mira.",
    ];
  if (a.kind === 1)
    return [
      "What do I need to carry over?",
      "You sent Mira the launch plan. <b>One thing is still open.</b> Jules needs your guest list tomorrow.",
      a.calendar
        ? "You meet Jules at <b>11:00</b>. Bring the list and check the room capacity together."
        : "I’d put the guest list at the top of tomorrow’s notes.",
    ];
  return [
    "What did I promise Mira?",
    "You promised Mira the <b>launch plan by noon</b>. You also agreed to include a price for the pilot.",
    a.calendar
      ? "You’re meeting her at <b>11:00</b>. You could send it ahead of the call."
      : "Your note from yesterday says Jules has the final price.",
  ];
}
function gotoTop() {
  byId("title")?.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}
function startWizard(fromWorkspace = false) {
  queue = [];
  editSlot = -1;
  editing = false;
  draft = blank();
  step = 1;
  wizard(fromWorkspace);
}
function chooseKind(kind) {
  draft = blank(kind);
  editSlot = -1;
  if (kind === 3) step = 2;
  wizard(kind === 3);
}
function modelEntry() {
  const custom = $("[name=model]").value === "customProfile";
  byId("modelEntry").innerHTML = custom
    ? '<label class="field">Profile name<input type="text" name="profile" pattern="[a-z0-9][a-z0-9_\\-]{0,62}" required maxlength="63" value="' +
      esc(draft.model) +
      '" placeholder="my-model" autocomplete="off"></label>'
    : "";
}
function wizard(focus = true) {
  const hasAgents = !!state.agents.length;
  byId("topActions").innerHTML = hasAgents
    ? button("cancel", ico("close") + "Cancel", "reset")
    : button("restart", ico("reset") + "Restart", "reset");
  const current = editing ? step - 1 : step,
    total = editing ? 2 : 4;
  let content = "",
    next = "Continue",
    back = "Back";
  if (step === 1) {
    content = heading(
      queue.length ? "Add another agent." : hasAgents ? "Create an agent." : "What should we try first?",
      queue.length
        ? "Choose a starting point or write instructions for a new agent."
        : "Start with a task or create your own agent. You can add more before finishing setup.",
    );
    content +=
      '<fieldset aria-label="Starting point">' +
      presets
        .slice(0, 3)
        .map(
          ([name, desc], k) =>
            '<label class="choice ' +
            (draft.kind === k ? "chosen" : "") +
            '"><input name="kind" type="radio" value="' +
            k +
            '" ' +
            (draft.kind === k ? "checked" : "") +
            "><span><strong>" +
            name +
            "</strong><small>" +
            desc +
            "</small></span></label>",
        )
        .join("") +
      "</fieldset>";
    content += button("custom", ico("plus") + "Create your own agent", "outline");
    if (queue.length) back = "Review agents";
  } else if (step === 2) {
    content = heading(
      editing || editSlot >= 0
        ? "Edit your agent."
        : draft.kind === 3
          ? "Create your agent."
          : "Make it yours.",
      "Give the agent a name and tell it how to work. You can change both later.",
    );
    content +=
      '<label class="field">Agent name<input type="text" name="name" required maxlength="64" autocomplete="off" placeholder="Research partner" value="' +
      esc(draft.name) +
      '"></label>';
    content +=
      '<label class="field">Instructions<textarea name="instructions" rows="5" required maxlength="8000" placeholder="When I share a paper, summarize its main finding, explain the evidence and flag one limitation.">' +
      esc(draft.instructions) +
      "</textarea></label>";
    content +=
      '<label class="field">Model profile' +
      select("model", models, Object.hasOwn(models, draft.model) ? draft.model : "customProfile") +
      '</label><div id="modelEntry"></div>';
    content +=
      '<p class="note">' +
      (draft.model
        ? "Requires the <code>" + esc(draft.model) + "</code> profile on your ansi host."
        : "Use the model configured in your ansi workspace.") +
      "</p>";
    if (editing || editSlot >= 0) back = editing ? "Cancel" : "Review agents";
  } else if (step === 3) {
    content = heading(
      "Access and routines.",
      "Set the permissions and timing for <b>" +
        esc(draft.name) +
        "</b>. Other agents keep their own settings.",
    );
    content +=
      '<div class="always">' +
      ico("tick") +
      "<span><strong>Web app</strong><small>" +
      (hosted ? "Close the tab and come back any time." : "Reopen this file in the same browser.") +
      '</small></span><span class="mono">' +
      (hosted ? "Always on" : "Offline") +
      "</span></div>";
    content += toggle("calendar", "Read calendar", "Grant read access to a configured calendar plugin.");
    content +=
      '<div class="schedule"><label class="field">When should it run?' +
      select("schedule", scheduleLabels, draft.schedule) +
      '</label><div id="timing"></div></div>';
    if (!state.live) {
      content += toggle(
        "telegram",
        "Also deliver to Telegram",
        "Preview a paired private chat. No account is connected.",
      );
    } else
      content += '<p class="note">Scheduled turns require an active ansi runtime and an awake host.</p>';
    next = editing ? "Save changes" : "Review setup";
  } else {
    content = heading(
      "Ready to go?",
      queue.length === 1
        ? "You can add more agents now or later from the web app."
        : "These agents will join your workspace. You can edit each one later.",
    );
    content +=
      '<div class="queue">' +
      queue
        .map(
          (a, i) =>
            '<div class="queueItem">' +
            tinyArt(a.kind) +
            '<div class="details"><strong>' +
            esc(a.name) +
            "</strong><small>" +
            esc(frequency(a)) +
            " · " +
            esc(modelLabel(a)) +
            "</small></div>" +
            button(
              "editSlot",
              ico("edit"),
              "minor",
              'data-index="' + i + '" aria-label="Edit ' + esc(a.name) + '"',
            ) +
            button(
              "removeSlot",
              ico("close"),
              "minor",
              'data-index="' + i + '" aria-label="Remove ' + esc(a.name) + '"',
            ) +
            "</div>",
        )
        .join("") +
      "</div>";
    content += button("another", ico("plus") + "Add another agent", "outline");
    content +=
      '<p class="note">' +
      (hosted
        ? "The web app keeps running when you close this tab. Your agents and conversations are saved in this workspace."
        : "This offline copy saves your agents and conversations in this browser.") +
      "</p>";
    next = hasAgents ? (queue.length === 1 ? "Add agent" : "Add agents") : "Open workspace";
  }
  const left =
    step === 1 && !queue.length
      ? '<span class="hint">' + (state.live ? "Local runtime" : "Interactive preview") + "</span>"
      : button("back", ico("back") + back, "back");
  main.className = "setup";
  main.innerHTML =
    '<section class="wizard" aria-label="Agent setup"><div class="top"><div class="command"><span>$</span> ansi-assistant<i class="cursor"></i></div><div class="step"><span>' +
    current +
    " / " +
    total +
    '</span><span class="progress">' +
    Array.from({ length: total }, (_, i) => '<i class="' + (i < current ? "on" : "") + '"></i>').join(
      "",
    ) +
    '</span></div></div><form id="form">' +
    content +
    '<div class="foot">' +
    left +
    '<button type="submit" class="next">' +
    next +
    arrow +
    "</button></div></form>" +
    button("sampleLink", "View preview ↓", "mobile") +
    '</section><aside class="window" tabindex="-1" aria-label="Agent preview"><div id="previewHead" class="preHead"></div>' +
    art +
    '<div id="previewBody"></div><div id="previewFoot"></div>' +
    button("sampleBack", "Back to setup ↑", "mobile return") +
    "</aside>";
  if (step === 2) modelEntry();
  if (step === 3) timing();
  miniatures();
  preview();
  if (focus) gotoTop();
}
function timing() {
  byId("timing").innerHTML =
    draft.schedule === "off"
      ? ""
      : '<div class="time"><input type="time" aria-label="Run time" name="time" value="' +
        esc(draft.time) +
        '" required><small>' +
        esc(draft.timezone) +
        "</small></div>";
}
function preview() {
  const a = step === 4 ? queue[queue.length - 1] : draft;
  scene(a.kind);
  const title = byId("previewHead"),
    body = byId("previewBody"),
    foot = byId("previewFoot");
  if (step === 1 && a.kind !== 3) {
    title.innerHTML = tag("Sample reply") + "<span>Web app</span>";
    const [q, r, h] = sample(a);
    body.innerHTML =
      '<div class="chat"><div class="label">You</div><p class="user">' +
      q +
      '</p><div class="label reply">ansi</div><p>' +
      r +
      "</p><p>" +
      h +
      "</p></div>";
    foot.innerHTML =
      '<details class="sources"><summary>View sources · 1</summary><p>notes/today.md\n' +
      (a.kind === 1
        ? "Launch plan sent. Jules needs tomorrow’s guest list. Check capacity."
        : "Send Mira the launch plan by noon. Draft ready. Ask Jules for the final pilot price.") +
      "</p></details>";
  } else if (step === 4) {
    title.innerHTML = tag("Workspace") + "<span>Web app</span>";
    body.innerHTML =
      '<div class="chat summary"><div class="label reply">Your agents</div><h2>' +
      esc(a.name) +
      '</h2><p class="clamp">' +
      esc(a.instructions) +
      '</p><div class="facts">' +
      row("Model", modelLabel(a)) +
      row("Calendar", a.calendar ? "Read only" : "No access") +
      row("Routine", frequency(a)) +
      row("Delivery", a.telegram ? "Web + Telegram preview" : "Web") +
      "</div></div>";
    foot.innerHTML =
      '<div class="sources">' +
      (queue.length > 1 ? "Showing the last agent added" : esc("agents/" + slug(a) + ".md")) +
      "</div>";
  } else {
    title.innerHTML = tag("Agent file") + "<span>Markdown</span>";
    body.innerHTML = '<div class="filePath">agents/' + esc(slug(a)) + ".md</div>" + textCode(manifest(a));
    foot.innerHTML = '<div class="sources">The agent definition updates as you type.</div>';
  }
}
function workspace(focus = true) {
  editing = false;
  step = 0;
  queue = [];
  editSlot = -1;
  if (!state.agents.length) {
    startWizard(focus);
    return;
  }
  const a = selectedAgent();
  selected = a.id;
  cache("set", storageKey + ".selected", selected);
  byId("topActions").innerHTML =
    '<div class="status" data-short="' +
    (hosted ? "Online" : "Offline") +
    '"><i></i>' +
    (hosted ? "Web app running" : "Saved in this browser") +
    "</div>";
  main.className = "workspace";
  const list = state.agents
    .map(
      (item) =>
        '<button type="button" class="agentRow" data-cmd="pick" data-id="' +
        item.id +
        '" aria-pressed="' +
        (item.id === selected) +
        '">' +
        tinyArt(item.kind) +
        '<span class="details"><strong>' +
        esc(item.name) +
        "</strong><small>" +
        esc(item.enabled ? frequency(item) : "Paused") +
        "</small></span><i></i></button>",
    )
    .join("");
  const head =
    '<div class="row heading"><h1 id="title" tabindex="-1">Your agents</h1>' +
    button("new", ico("plus") + "New agent", "next") +
    "</div>";
  const agentCard =
    '<section class="info"><div class="row"><h2>' +
    esc(a.name) +
    "</h2>" +
    button("edit", ico("edit") + "Edit", "quiet") +
    '</div><p class="instructions">' +
    esc(a.instructions) +
    '</p><div class="facts">' +
    row("Model", modelLabel(a)) +
    row("Calendar", a.calendar ? "Read only" : "No access") +
    row(
      "Routine",
      a.enabled ? frequency(a) + (a.schedule !== "off" ? " · " + a.timezone : "") : "Paused",
    ) +
    row("Delivery", a.telegram ? "Web + Telegram preview" : "Web") +
    '</div><div class="tools">' +
    button("download", ico("download") + "Download .md", "quiet") +
    button("pause", a.enabled ? "Pause" : "Resume", "quiet") +
    button("remove", "Remove", "quiet danger") +
    "</div></section>";
  const tabs = ["chat", "file", "notes"]
    .map((key, i) =>
      button(
        "tab",
        ["Chat", "Agent file", "Notes"][i],
        "tab",
        'data-tab="' + key + '" aria-pressed="' + (key === tab) + '"',
      ),
    )
    .join("");
  main.innerHTML =
    '<section class="manager">' +
    head +
    '<div class="agentList" aria-label="Select an agent">' +
    list +
    "</div>" +
    button("jump", "Open " + esc(a.name) + " ↓", "mobile") +
    agentCard +
    '</section><aside class="window panel" tabindex="-1" aria-label="Agent workspace"><div class="preHead"><div class="tabs">' +
    tabs +
    '</div><span class="tag"><i class="light"></i>' +
    (a.enabled ? (state.live ? "Live" : "Demo") : "Paused") +
    "</span></div>" +
    art +
    '<section id="pane"></section>' +
    button("jumpBack", "Back to agents ↑", "mobile return") +
    "</aside>";
  miniatures();
  scene(a.kind);
  renderPane(a);
  if (focus) gotoTop();
}
function renderPane(a) {
  const pane = byId("pane");
  if (tab === "file") {
    pane.innerHTML =
      '<div class="filePath">agents/' +
      esc(a.id) +
      ".md</div>" +
      textCode(manifest(a)) +
      '<div class="panelBottom">' +
      button("download", ico("download") + "Download Markdown", "ghost") +
      "</div>";
    return;
  }
  if (tab === "notes") {
    pane.innerHTML =
      '<form id="notes"><div class="chat"><label for="notesText" class="label reply">Notes for ' +
      esc(a.name) +
      '</label><textarea maxlength="8000" id="notesText" rows="8" placeholder="Add a reminder or a preference…">' +
      esc(a.notes) +
      '</textarea><small>These private notes stay in the app. They are separate from the agent instructions.</small></div><div class="panelBottom"><button class="ghost" type="submit">Save notes</button></div></form>';
    return;
  }
  const starter = state.live
    ? "Send a message to start a new turn."
    : a.kind === 3
      ? "Your instructions are saved. Try a sample question or open the agent file to take it with you."
      : "Try a sample question to see how this agent works.";
  const suggestions =
    a.kind === 3 ? ["What can you do?", "When do you run?"] : [sample(a)[0], "What can you do?"];
  let messages = a.messages
    .map(
      (m) =>
        '<div class="label">You</div><p class="user">' +
        esc(m.q) +
        '</p><div class="label reply">' +
        esc(a.name) +
        "</div><p>" +
        esc(m.a) +
        "</p>",
    )
    .join("");
  if (!messages) messages = "<h2>" + esc(a.name) + "</h2><p>" + starter + "</p>";
  const intro =
    !state.live && !a.messages.length && a.enabled
      ? '<div class="chips">' +
        suggestions.map((q, i) => button("prompt", esc(q), "chip", 'data-idx="' + i + '"')).join("") +
        "</div>"
      : "";
  const controls = a.enabled
    ? '<form id="composer"><textarea aria-label="Message" maxlength="4000" rows="1" placeholder="' +
      (state.live ? "Message this agent…" : "Try a demo message…") +
      '" required></textarea><button type="submit" class="send" aria-label="Send message">' +
      ico("send") +
      "</button></form>"
    : '<div class="smallRow">This agent is paused.' + button("pause", "Resume", "ghost") + "</div>";
  pane.innerHTML =
    '<div class="chat history" id="messages" role="log">' +
    messages +
    '</div><div class="composeBox">' +
    intro +
    controls +
    '<div class="chatNote"><span>' +
    (state.live ? "Uses your local ansi runtime" : "Sample replies · No model calls") +
    "</span>" +
    (a.messages.length ? button("clear", "Clear chat", "link") : "") +
    "</div></div>";
  const history = byId("messages");
  history.scrollTop = history.scrollHeight;
  pane.querySelectorAll("[data-cmd=prompt]").forEach((el, i) => (el.dataset.question = suggestions[i]));
}
function exampleReply(agent, prompt) {
  const q = prompt.toLowerCase();
  if (q.includes("when do you run") || q.includes("schedule"))
    return (
      frequency(agent) +
      (agent.schedule === "off"
        ? ". Start a turn whenever you need me."
        : " · " + agent.timezone + ". The schedule is included in my Markdown file.")
    );
  if (q.includes("what can you do") || q.includes("instructions"))
    return "Here are the instructions you gave me.\n\n" + agent.instructions;
  if (q.includes("my notes") || q.includes("remember"))
    return agent.notes || "Your notes are empty. Open Notes to save a preference.";
  if (agent.kind !== 3 && q === sample(agent)[0].toLowerCase())
    return sample(agent)
      .slice(1)
      .join("\n\n")
      .replace(/<\/?b>/g, "");
  return "This preview saves messages without sending them to a model. Ask “What can you do?” to check my instructions or “When do you run?” to check my schedule.";
}
async function send(text) {
  const a = selectedAgent();
  text = text.trim();
  if (!a.enabled || !text || busy) return;
  const box = $("#composer textarea");
  box.disabled = true;
  const element = document.createElement("p");
  element.textContent = state.live ? "Waiting for ansi…" : "Saving…";
  byId("messages").append(element);
  element.scrollIntoView({ block: "nearest" });
  let ok;
  if (state.live) ok = await write({ id: a.id, prompt: text });
  else ok = await updateAgent({ ...a, messages: [...a.messages, { q: text, a: exampleReply(a, text) }] });
  if (ok) {
    renderPane(selectedAgent());
    $("#composer textarea")?.focus({ preventScroll: true });
  } else {
    element.remove();
    box.disabled = false;
  }
}
const updateAgent = (agent) =>
  write({ agents: state.agents.map((a) => (a.id === agent.id ? agent : a)) });
function confirmAction(title, text, label, action) {
  dialog.innerHTML =
    '<form method="dialog"><h2>' +
    esc(title) +
    "</h2><p>" +
    esc(text) +
    '</p><div class="row"><button value="cancel" class="quiet" autofocus>Cancel</button><button class="next" value="yes">' +
    esc(label) +
    "</button></div></form>";
  dialog.returnValue = "cancel";
  dialog.onclose = () => {
    if (dialog.returnValue === "yes") action();
  };
  dialog.showModal();
}
async function advance() {
  if (step === 1) {
    step = 2;
    wizard();
    return;
  }
  if (step === 2) {
    draft.name = draft.name.trim();
    draft.instructions = draft.instructions.trim();
    if (!draft.name || !draft.instructions) {
      toast("Add both a name and instructions.");
      return;
    }
    const other = [...state.agents, ...queue].some(
      (a) => a.id !== draft.id && a.name.toLowerCase() === draft.name.toLowerCase(),
    );
    if (other) {
      toast("Choose a different name so you can tell your agents apart.");
      return;
    }
    step = 3;
    wizard();
    return;
  }
  if (step === 3) {
    if (editing) {
      if (await updateAgent(draft)) {
        tab = "file";
        workspace();
        toast("Agent updated.");
      }
      return;
    }
    draft.id = slug(draft);
    if (editSlot >= 0) queue[editSlot] = draft;
    else queue.push(draft);
    editSlot = -1;
    step = 4;
    wizard();
    return;
  }
  if (step === 4 && queue.length) {
    const count = queue.length,
      last = queue.at(-1).id;
    if (await write({ agents: [...state.agents, ...queue] })) {
      selected = last;
      tab = "chat";
      workspace();
      toast(count === 1 ? "Agent created." : count + " agents created.");
    }
  }
}
function editQueue(i) {
  editSlot = i;
  draft = { ...queue[i] };
  step = 2;
  wizard();
}
function back() {
  if (step === 1) {
    step = 4;
    wizard();
    return;
  }
  if (step === 4) {
    editQueue(queue.length - 1);
    return;
  }
  if (step === 2 && editing) {
    workspace();
    return;
  }
  if (step === 2 && editSlot >= 0) {
    step = 4;
    editSlot = -1;
    wizard();
    return;
  }
  step--;
  if (step === 1 && draft.kind === 3) draft = blank();
  wizard();
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (busy) return;
  if (e.target.id === "form") await advance();
  if (e.target.id === "composer") await send($("#composer textarea").value);
  if (e.target.id === "notes") {
    const a = selectedAgent();
    if (await updateAgent({ ...a, notes: byId("notesText").value })) toast("Notes saved.");
  }
});
dialog.addEventListener("submit", (e) => e.stopPropagation());
document.addEventListener("keydown", (e) => {
  if (e.target.matches("#composer textarea") && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
});
document.addEventListener("input", (e) => {
  const t = e.target;
  if (!t.closest("#form")) return;
  if (t.name === "kind") {
    if (draft.kind !== Number(t.value)) draft = blank(Number(t.value));
    document
      .querySelectorAll(".choice")
      .forEach((label) => label.classList.toggle("chosen", label.contains(t)));
  } else if (t.name) {
    if (t.name === "model") {
      draft.model = t.value === "customProfile" ? "" : t.value;
      modelEntry();
    } else if (t.name === "profile") draft.model = t.value;
    else draft[t.name] = t.type === "checkbox" ? t.checked : t.value;
    if (t.name === "schedule") timing();
    if (t.name === "model" || t.name === "profile")
      $("#form .note").innerHTML = draft.model
        ? "Requires the <code>" + esc(draft.model) + "</code> profile on your ansi host."
        : "Use the model configured in your ansi workspace.";
  }
  preview();
});
document.addEventListener("click", async (e) => {
  const target = e.target.closest("[data-cmd]");
  if (!target || busy) return;
  const action = target.dataset.cmd,
    i = Number(target.dataset.index);
  const a = selectedAgent();
  switch (action) {
    case "restart":
      if (queue.length || step > 1)
        confirmAction("Restart setup?", "Your unsaved agent drafts will be discarded.", "Restart", () =>
          startWizard(true),
        );
      else startWizard(true);
      break;
    case "cancel":
      workspace();
      break;
    case "custom":
      chooseKind(3);
      break;
    case "back":
      back();
      break;
    case "another":
      step = 1;
      draft = blank();
      wizard();
      break;
    case "editSlot":
      editQueue(i);
      break;
    case "removeSlot":
      queue.splice(i, 1);
      if (!queue.length) {
        draft = blank();
        step = 1;
      }
      wizard();
      break;
    case "new":
      startWizard(true);
      break;
    case "pick":
      selected = target.dataset.id;
      tab = "chat";
      workspace(false);
      break;
    case "edit":
      editing = true;
      draft = { ...a };
      editSlot = -1;
      step = 2;
      wizard();
      break;
    case "download":
      download(a);
      break;
    case "tab":
      tab = target.dataset.tab;
      workspace(false);
      break;
    case "pause":
      if (await updateAgent({ ...a, enabled: !a.enabled })) {
        workspace(false);
        toast(a.enabled ? "Agent paused." : "Agent resumed.");
      }
      break;
    case "remove":
      confirmAction(
        "Remove " + a.name + "?",
        "This removes its definition, saved notes and chat from this app.",
        "Remove",
        async () => {
          if (await write({ agents: state.agents.filter((agent) => agent.id !== a.id) })) {
            selected = "";
            tab = "chat";
            workspace();
            toast("Agent removed.");
          }
        },
      );
      break;
    case "clear":
      confirmAction(
        "Clear this chat?",
        "The next message will start a new conversation. Your agent and notes will stay.",
        "Clear chat",
        async () => {
          if (await updateAgent({ ...a, messages: [] })) workspace(false);
        },
      );
      break;
    case "prompt":
      await send(target.dataset.question);
      break;
    case "jump":
    case "sampleLink":
      $(".window").focus({ preventScroll: true });
      $(".window").scrollIntoView({ block: "start" });
      break;
    case "jumpBack":
    case "sampleBack":
      gotoTop();
      break;
  }
});
async function openApp() {
  try {
    if (hosted) state = await request("/api/state");
    else state = JSON.parse(cache("get", storageKey) || "null") || state;
    selected = cache("get", storageKey + ".selected") || "";
    footer();
    workspace(false);
  } catch (e) {
    main.innerHTML =
      "<div>" +
      heading("Couldn’t open the workspace.", esc(e.message)) +
      button("retry", "Try again", "next") +
      "</div>";
    main.querySelector("button").onclick = () => location.reload();
  }
}
openApp();
