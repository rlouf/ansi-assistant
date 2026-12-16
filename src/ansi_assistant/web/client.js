// All hosted requests are same-origin. A new service has a new unlock code.
let token = "";
if (hosted) {
  try {
    token = sessionStorage.getItem("assistant-token") || "";
  } catch {
    // Unlock again after reload if browser storage is disabled.
  }
}

async function request(path, data) {
  const headers = token ? { Authorization: "Bearer " + token } : {};
  const options = { cache: "no-store", headers };
  if (data) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify({ revision: state.revision, ...data });
    if (path === "/api/draft") options.keepalive = options.body.length < 16000;
  }
  const res = await fetch(path, options);
  if (!res.headers.get("content-type")?.includes("application/json"))
    throw Error("The service is unavailable. Reopen this page to reconnect.");
  const result = await res.json();
  if (res.status === 401 && path !== "/api/unlock") {
    token = "";
    unlockScreen();
  }
  if (!res.ok) throw Error(result.error || "Could not save your work.");
  return result;
}

function unlockScreen() {
  byId("topActions").textContent = "";
  byId("mode").textContent = "LOCAL WORKSPACE";
  byId("notice").textContent = "Only share access with people you trust.";
  main.className = "locked";
  main.innerHTML = `
    <section class="unlock">
      <div class="window"><div class="preHead">${tag("Private")}<span>127.0.0.1</span></div>${art}</div>
      <form id="unlock">
        ${heading("Unlock your workspace.", "Enter the browser unlock code shown in your terminal when you started Assistant.")}
        <label class="field">Unlock code
          <input type="password" name="code" autocomplete="off" required placeholder="Paste your code" spellcheck="false">
        </label>
        <div class="foot"><button type="submit" class="next">Unlock ${arrow}</button></div>
        <details class="note"><summary>Where’s my code?</summary>
          Run the same launcher command again. It will show your current code and leave your agents running.
        </details>
      </form>
    </section>`;
  scene(0);
  $("#unlock input").focus();
  $("#unlock").onsubmit = async (e) => {
    e.preventDefault();
    const box = $("#unlock input");
    try {
      const result = await request("/api/unlock", { code: box.value.trim() });
      token = result.token;
      try {
        sessionStorage.setItem("assistant-token", token);
      } catch {}
      await openApp();
    } catch (error) {
      box.select();
      toast(error.message);
    }
  };
}

let draftTimer;
let draftWrites = Promise.resolve();
function saveDraft(immediate = false) {
  if (busy) return;
  clearTimeout(draftTimer);
  const save = () => {
    const data = step ? { revision: state.revision, step, queue, draft, editSlot, editing } : {};
    if (hosted) {
      const snapshot = structuredClone(data);
      draftWrites = draftWrites
        .then(() => request("/api/draft", snapshot))
        .catch(() => toast("Draft couldn’t be saved. Check the service before closing this tab."));
    } else cache("set", storageKey + ".draft", JSON.stringify(data));
  };
  if (immediate || !hosted) save();
  else draftTimer = setTimeout(save, 220);
}
window.addEventListener("pagehide", () => {
  if (step && (!hosted || token)) saveDraft(true);
});

async function restoreDraft() {
  const data = hosted
    ? await request("/api/draft")
    : JSON.parse(cache("get", storageKey + ".draft") || "{}");
  if (data.revision !== state.revision || !data.step || !data.draft) return false;
  ({ step, queue, draft, editSlot, editing } = data);
  wizard(false);
  return true;
}

let profiles = [];
async function loadProfiles() {
  profiles = await request("/api/profiles");
}
function liveModels() {
  const choices = { "": "Choose a profile…" };
  for (const p of profiles) {
    choices[p.name] = p.name + (p.default ? " · Workspace default" : "") + (!p.ready ? " · Sign in" : "");
  }
  if (draft.model && !Object.hasOwn(choices, draft.model))
    choices[draft.model] = draft.model + " · Unavailable";
  return choices;
}

function accessNotice() {
  return "Tools can read and change files in the shared Assistant workspace. No Calendar or Telegram access.";
}

function reviewLive(agents, apply) {
  if (!state.live || !agents.some((a) => a.enabled)) return apply(false);
  const names = [...new Set(agents.filter((a) => a.enabled).map((a) => a.model))].join(", ");
  const scheduled = agents.some((a) => a.enabled && a.schedule !== "off");
  confirmAction(
    "Enable live work?",
    "Assistant will check " +
      names +
      " with your provider. Checks, messages and scheduled runs can send data to your provider and incur charges. " +
      accessNotice() +
      (scheduled ? " Scheduled runs start automatically." : " You choose when to send the first message."),
    "Approve and save",
    () => apply(true),
  );
}

let pollTimer;
function followTurn() {
  clearTimeout(pollTimer);
  if (!state.pending || !token) return;
  pollTimer = setTimeout(async () => {
    try {
      const current = state;
      const next = await request("/api/state");
      if (state !== current) return;
      showFileStatus(next.syncError || (next.stalled ? "No recorded progress for five minutes. Check the runtime before cancelling. No message was resent." : ""));
      if (next.revision !== state.revision || next.stalled !== state.stalled) {
        state = next;
        if (tab === "chat" && !step) renderPane(selectedAgent());
        if (state.error) toast(state.error.message, 10000);
      }
      followTurn();
    } catch (e) {
      if (token) {
        showFileStatus("Reconnecting. Your message won’t be resent.");
        pollTimer = setTimeout(followTurn, 3000);
      }
    }
  }, 750);
}

async function renderRuns(a, pane) {
  pane.innerHTML = '<div class="chat"><h2>Recent runs</h2><p role="status">Reading the journal…</p></div>';
  try {
    const runs = await request("/api/runs/" + a.id);
    const results = runs
      .map((run) => {
        const time = new Intl.DateTimeFormat(undefined, {
          dateStyle: "medium",
          timeStyle: "short",
          timeZone: a.timezone,
        }).format(new Date(run.time));
        return (
          '<div class="label reply">' +
          esc(time) +
          " · " +
          esc(run.status) +
          "</div><p>" +
          esc(run.reply) +
          "</p>"
        );
      })
      .join("");
    if (pane !== byId("pane") || tab !== "runs") return;
    pane.innerHTML =
      '<div class="chat history"><h2>Recent runs</h2><p>' +
      esc(frequency(a) + " · " + a.timezone) +
      "</p>" +
      (results || "<p>No scheduled runs yet.</p>") +
      "</div>";
  } catch (e) {
    pane.innerHTML = '<div class="chat"><p>' + esc(e.message) + "</p></div>";
  }
  pane.insertAdjacentHTML(
    "beforeend",
    '<div class="panelBottom">' + button("runs", "Refresh runs", "ghost") + "</div>",
  );
}

// Don't replace a form, typed message or approval dialog with a newer revision.
let checkingFiles = false;
function showFileStatus(message) {
  const banner = byId("fileStatus");
  banner.textContent = message || "";
  banner.hidden = !message;
}
function hasDraft() {
  return dialog.open || (step && !(step === 1 && !queue.length && !state.agents.length && draft.kind === 0)) ||
    $("#composer textarea")?.value || (tab === "notes" && byId("notesText")?.value !== selectedAgent()?.notes);
}
async function checkFiles() {
  if (!token || busy || checkingFiles || state.pending || !state.workspaceId || document.hidden) return;
  checkingFiles = true;
  try {
    const current = state;
    const change = await request("/api/changes");
    if (busy || state !== current) return;
    showFileStatus(change.syncError);
    if (change.revision === state.revision) return;
    const next = await request("/api/state");
    if (busy || state !== current) return;
    if (hasDraft()) {
      showFileStatus("Agent files changed. Copy any unsaved text, then reload to review the changes.");
      return;
    }
    state = next;
    showFileStatus(state.syncError);
    if (!selectedAgent() || (tab === "runs" && selectedAgent().schedule === "off")) tab = "chat";
    workspace(false);
    followTurn();
  } catch (e) {
    if (token) showFileStatus(e.message);
  } finally {
    checkingFiles = false;
  }
}
if (hosted) setInterval(checkFiles, 1500);
