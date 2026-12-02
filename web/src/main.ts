import "./style.css";
import { api, ApiError, type Health, type ProjectState } from "./api";
import { h, mount, toast } from "./dom";
import { type Ctx, inputsPanel, livePanel, outputPanel, shotsPanel, timingPanel } from "./panels";
import { AgentTerminal } from "./terminal";

type Tab = "shots" | "timing" | "live" | "output";
const TABS: [Tab, string][] = [["shots", "Shots"], ["timing", "Timing"], ["live", "Live render"], ["output", "Output"]];
const POLL_MS = 2000;

type ThemeMode = "light" | "dark" | "system";
const THEMES: [ThemeMode, string][] = [["light", "Light"], ["dark", "Dark"], ["system", "Auto"]];
const systemDark = matchMedia("(prefers-color-scheme: dark)");

const app = {
  name: null as string | null,
  state: null as ProjectState | null,
  stateJson: "",
  panelKey: "",
  tab: "shots" as Tab,
  liveFrame: null as string | null,
  log: [] as string[],
  socket: null as WebSocket | null,
  health: null as Health | null,
  projects: [] as string[],
  theme: (localStorage.getItem("theme") as ThemeMode | null) ?? "system",
};

const root = document.getElementById("app")!;
const terminal = new AgentTerminal();
const els = {
  header: h("header"),
  tabs: h("nav", { class: "tabs" }),
  main: h("main", { class: "panel" }),
  inputs: h("section", { class: "inputs-wrap" }),
};
mount(root, els.header, h("div", { class: "layout" },
  h("section", { class: "center" }, els.tabs, els.main),
  h("aside", { class: "right" }, els.inputs, terminal.el)));

function applyTheme(): void {
  const dark = app.theme === "dark" || (app.theme === "system" && systemDark.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  terminal.setTheme(dark);
}

function setTheme(mode: ThemeMode): void {
  app.theme = mode;
  localStorage.setItem("theme", mode);
  applyTheme();
  renderHeader(app.projects);
}

applyTheme();
systemDark.addEventListener("change", applyTheme);

/** Store new state; returns false when nothing changed (so polling doesn't redraw for nothing). */
function setState(state: ProjectState): boolean {
  const json = JSON.stringify(state);
  if (json === app.stateJson) return false;
  const prev = app.state;
  app.state = state;
  app.stateJson = json;
  if (state.live?.active && !prev?.live?.active) app.tab = "live"; // the agent started a render
  const newest = state.media[0];
  if (prev && newest && !prev.media.some((m) => m.path === newest.path && m.mtime === newest.mtime)) {
    toast(`New render: ${newest.name}`);
    if (app.tab === "live" && !state.live?.active && state.job?.status !== "running") app.tab = "output";
  }
  return true;
}

/** Only the data a tab shows, so polling doesn't redraw (and restart videos) for nothing. */
function panelKey(tab: Tab, st: ProjectState): string {
  const pick = {
    shots: [st.shots, st.stills, st.slides, st.timing, st.status, st.job?.status],
    timing: [st.timing, st.inputs, st.status, st.job?.status],
    live: [st.job, st.live, app.liveFrame, app.log.length],
    output: [st.media, st.outputs, st.status, st.job?.status],
  }[tab];
  return tab + JSON.stringify(pick);
}

async function run(call: () => Promise<ProjectState>): Promise<void> {
  try {
    setState(await call());
    render();
  } catch (e) {
    if (e instanceof ApiError && e.status === 409 && typeof e.detail === "object") throw e; // caller confirms
    toast(e instanceof Error ? e.message : String(e), "error");
  }
}

function ctx(): Ctx {
  return { name: app.name!, state: app.state!, liveFrame: app.liveFrame, log: app.log, run };
}

function renderHeader(projects: string[]): void {
  app.projects = projects;
  const select = h("select", {
    onchange: (e: Event) => void open((e.target as HTMLSelectElement).value),
  }, h("option", { value: "" }, "Choose a project…"), projects.map((p) => h("option", { value: p, selected: p === app.name }, p)));
  const health = app.health;
  const dot = (ok: boolean | undefined, label: string, title: string) =>
    h("span", { class: `health ${ok ? "ok" : "bad"}`, title }, label);
  mount(els.header,
    h("div", { class: "brand", title: "All projects", onclick: () => void pick("") },
      h("span", { class: "logo" }, "3D"), "3D Creative"),
    h("div", { class: "project-pick" }, select,
      h("button", { class: "btn primary", onclick: newProject }, "Create")),
    h("div", { class: "header-end" }, h("div", { class: "healths" },
      dot(health?.blender_ok, "Blender", health?.blender ?? ""),
      dot(health?.ffmpeg_ok, "ffmpeg", "ffmpeg on PATH"),
      dot(health?.agent_ok, health?.agent || "agent",
        health?.agent_ok ? "Starts in the terminal for each project" : `"${health?.agent}" not found on PATH: the terminal opens a plain shell (set STUDIO_AGENT to change)`)),
      h("div", { class: "segmented", title: "Appearance" }, THEMES.map(([mode, label]) => h("button", {
        class: app.theme === mode ? "active" : "", onclick: () => setTheme(mode),
      }, label)))),
  );
}

function projectGrid(): HTMLElement {
  const card = (name: string) => {
    const thumb = h("div", { class: "project-thumb" });
    const img = h("img", { src: `/api/projects/${encodeURIComponent(name)}/cover`, alt: "", loading: "lazy" });
    img.onerror = () => thumb.classList.add("none");
    thumb.append(img);
    return h("button", { class: "project-card", onclick: () => void pick(name) },
      thumb, h("div", { class: "project-name" }, name));
  };
  return h("div", { class: "projects" }, h("div", { class: "project-grid" }, app.projects.map(card)));
}

async function pick(name: string): Promise<void> {
  await open(name);
  renderHeader(app.projects);
}

function render(): void {
  if (!app.state || !app.name) {
    app.panelKey = "";
    mount(els.tabs);
    mount(els.inputs);
    mount(els.main, app.projects.length ? projectGrid() : h("div", { class: "welcome" },
      h("h1", {}, "Turn a slide deck into an animated video"),
      h("ol", {},
        h("li", {}, "Create a project, then drop your slides, voiceover and any extra files top right."),
        h("li", {}, "Talk to your agent in the terminal (bottom right): it plans the shots and drives Blender."),
        h("li", {}, "Watch stills and renders appear here; give notes and only changed frames re-render."),
        h("li", {}, "Approve the preview, render the final 1080p video and download it.")),
      h("button", { class: "btn primary", onclick: newProject }, "Create your first project")));
    return;
  }
  mount(els.inputs, inputsPanel(ctx()));
  const running = app.state.job?.status === "running" || app.state.live?.active;
  mount(els.tabs, h("div", { class: "segmented" }, TABS.map(([id, label]) => h("button", {
    class: app.tab === id ? "active" : "", onclick: () => { app.tab = id; render(); },
  }, label, id === "live" && running ? h("span", { class: "pulse" }) : null))));
  const key = panelKey(app.tab, app.state);
  if (key === app.panelKey) return;
  app.panelKey = key;
  const panel = { shots: shotsPanel, timing: timingPanel, live: livePanel, output: outputPanel }[app.tab];
  const scroll = els.main.scrollTop;
  mount(els.main, panel(ctx()));
  els.main.scrollTop = scroll;
}

async function refresh(): Promise<void> {
  if (!app.name) return;
  const name = app.name;
  const state = await api.project(name);
  if (name === app.name && setState(state)) render();
}

async function open(name: string): Promise<void> {
  app.socket?.close();
  app.name = name || null;
  app.state = null;
  app.stateJson = "";
  app.liveFrame = null;
  app.log = [];
  terminal.open(app.name);
  if (!name) { render(); return; }
  await refresh();
  connect(name);
  terminal.focus();
}

/** Events for work started from the UI buttons (renders run inside the server). */
function connect(name: string): void {
  const ws = api.socket(name);
  app.socket = ws;
  ws.onmessage = (msg) => {
    const ev = JSON.parse(msg.data as string) as Record<string, unknown>;
    if (ev.type === "job" && app.state) {
      app.state.job = ev.job as ProjectState["job"];
      if (app.state.job?.status === "running" && app.state.job.kind !== "timing") app.tab = "live";
      render();
    } else if (ev.type === "frame") {
      app.liveFrame = String(ev.url);
      if (app.tab === "live") render();
    } else if (ev.type === "log") {
      app.log.push(String(ev.line));
    } else if (ev.type === "status_changed") {
      void refresh();
    }
  };
  ws.onclose = () => {
    if (app.socket === ws && app.name === name) setTimeout(() => app.name === name && connect(name), 1500);
  };
}

async function newProject(): Promise<void> {
  const name = prompt("Project name (letters, numbers, dashes):");
  if (!name) return;
  try {
    const state = await api.create(name);
    app.name = state.status.name;
    renderHeader(await api.projects());
    await open(state.status.name);
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e), "error");
  }
}

async function boot(): Promise<void> {
  const tab = new URLSearchParams(location.search).get("tab");
  if (TABS.some(([id]) => id === tab)) app.tab = tab as Tab;
  app.health = await api.health().catch(() => null);
  const projects = await api.projects();
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  renderHeader(projects);
  await open(""); // always start on the project picker
  // The agent works through the CLI and files, so poll for what it changed.
  setInterval(() => {
    if (document.visibilityState === "visible") void refresh().catch(() => undefined);
  }, POLL_MS);
}

void boot();
