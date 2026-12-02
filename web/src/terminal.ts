import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { h } from "./dom";

/** The agent terminal: a real shell on this machine (running `claude` by default), per project. */
export class AgentTerminal {
  readonly el: HTMLElement;
  private term = new Terminal({
    fontFamily: '"SF Mono", "JetBrains Mono", "Fira Code", ui-monospace, Menlo, monospace',
    fontSize: 13,
    cursorBlink: true,
    scrollback: 5000,
  });
  private fit = new FitAddon();
  private socket: WebSocket | null = null;
  private project: string | null | undefined = undefined;
  private status: HTMLElement;

  constructor() {
    const screen = h("div", { class: "term-screen" });
    this.status = h("span", { class: "muted small" });
    this.el = h("section", { class: "term" },
      h("div", { class: "term-head" },
        h("b", {}, "Agent terminal"), this.status,
        h("button", { class: "btn small-btn", title: "Kill this terminal and start a fresh one", onclick: () => this.restart() }, "Restart")),
      screen);
    this.term.loadAddon(this.fit);
    this.term.open(screen);
    this.term.onData((data) => this.send({ type: "input", data }));
    new ResizeObserver(() => this.resize()).observe(screen);
  }

  open(project: string | null): void {
    if (project === this.project) return;
    this.project = project;
    this.socket?.close();
    this.socket = null;
    this.term.reset();
    if (!project) {
      this.status.textContent = "";
      this.term.write("\x1b[2mChoose or create a project above to start the agent.\x1b[0m");
      return;
    }
    this.connect(project);
  }

  setTheme(dark: boolean): void {
    this.term.options.theme = dark
      ? { background: "#1c1c1e", foreground: "#f5f5f7", cursor: "#0a84ff", cursorAccent: "#1c1c1e", selectionBackground: "#0a84ff55" }
      : { background: "#ffffff", foreground: "#1d1d1f", cursor: "#0071e3", cursorAccent: "#ffffff", selectionBackground: "#0071e333",
          black: "#1d1d1f", white: "#8e8e93", brightWhite: "#6e6e73", yellow: "#a05a00", brightYellow: "#b36b00" };
  }

  focus(): void {
    this.term.focus();
  }

  private connect(project: string): void {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/api/projects/${encodeURIComponent(project)}/terminal`);
    ws.binaryType = "arraybuffer";
    this.socket = ws;
    this.status.textContent = " · connecting…";
    ws.onopen = () => {
      this.status.textContent = ` · ${project}`;
      this.term.reset();
      this.resize();
    };
    ws.onmessage = (msg) => this.term.write(new Uint8Array(msg.data as ArrayBuffer));
    ws.onclose = (ev) => {
      if (this.socket !== ws) return;
      if (ev.code === 4403) {
        this.status.textContent = " · only available from this computer";
        return;
      }
      this.status.textContent = " · reconnecting…";
      setTimeout(() => this.socket === ws && this.project === project && this.connect(project), 1500);
    };
  }

  private send(msg: object): void {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(msg));
  }

  private resize(): void {
    if (!this.el.isConnected) return;
    this.fit.fit();
    this.send({ type: "resize", cols: this.term.cols, rows: this.term.rows });
  }

  private restart(): void {
    if (!confirm("Restart the terminal? Anything running in it (including the agent) is stopped.")) return;
    this.term.reset();
    this.send({ type: "restart" });
    this.focus();
  }
}
