import { api, ApiError, type Job, type MediaItem, type ProjectState, type UploadKind } from "./api";
import { h, toast } from "./dom";

/** What every panel needs: the current state and a way to run an API call that returns new state. */
export interface Ctx {
  name: string;
  state: ProjectState;
  liveFrame: string | null;
  log: string[];
  run: (call: () => Promise<ProjectState>) => Promise<void>;
}

const fmt = (s: number) => `${Math.floor(s / 60)}:${(s % 60).toFixed(2).padStart(5, "0")}`;
const busy = (job: Job | null) => job?.status === "running";

function button(label: string, onclick: () => void, opts: { primary?: boolean; disabled?: boolean; title?: string } = {}) {
  return h("button", { class: opts.primary ? "btn primary" : "btn", onclick, disabled: opts.disabled, title: opts.title }, label);
}

// ------------------------------------------------------------------ inputs (top right)

const KIND_INFO: Record<UploadKind, { label: string; accept: string; hint: string }> = {
  deck: { label: "Slides", accept: ".pptx", hint: ".pptx" },
  audio: { label: "Voiceover", accept: ".wav,.mp3,.m4a,.flac,.ogg", hint: "wav · mp3 · m4a" },
  video: { label: "Camera video", accept: ".mp4,.mov,.mkv,.webm", hint: "optional, picture-in-picture" },
  asset: { label: "Other files", accept: "", hint: "logos, images, notes for the agent" },
};

function dropZone(ctx: Ctx, kind: UploadKind) {
  const info = KIND_INFO[kind];
  const multi = kind === "asset";
  const current = multi ? (ctx.state.status.assets.length ? `${ctx.state.status.assets.length} file(s)` : null)
    : ctx.state.status.inputs[kind];
  const input = h("input", { type: "file", accept: info.accept || undefined, multiple: multi, hidden: true }) as HTMLInputElement;
  const upload = async (files: FileList | null | undefined) => {
    const list = Array.from(files ?? []).slice(0, multi ? 50 : 1);
    if (!list.length) return;
    zone.classList.add("uploading");
    try {
      for (const file of list) await ctx.run(() => api.upload(ctx.name, kind, file));
    } finally {
      zone.classList.remove("uploading");
    }
  };
  input.onchange = () => void upload(input.files);
  const zone = h("div", {
    class: `drop ${current ? "filled" : ""}`,
    title: multi && ctx.state.status.assets.length ? ctx.state.status.assets.map((a) => `assets/${a}`).join("\n") : "",
    onclick: () => input.click(),
    ondragover: (e: DragEvent) => { e.preventDefault(); zone.classList.add("over"); },
    ondragleave: () => zone.classList.remove("over"),
    ondrop: (e: DragEvent) => { e.preventDefault(); zone.classList.remove("over"); void upload(e.dataTransfer?.files); },
  },
    h("div", { class: "drop-label" }, info.label),
    h("div", { class: "drop-file" }, current ? `✓ ${current}` : info.hint),
    input,
  );
  return zone;
}

export function inputsPanel(ctx: Ctx): HTMLElement {
  const s = ctx.state.status;
  const steps: [string, boolean][] = [
    ["Deck", s.extracted], ["Shots", s.shot_count > 0], ["Shots OK", s.shot_list_approved],
    ["Timing", s.has_timing], ["Preview", s.preview], ["Preview OK", s.preview_approved], ["Final", s.final],
  ];
  return h("div", { class: "inputs" },
    h("div", { class: "drops" }, dropZone(ctx, "deck"), dropZone(ctx, "audio"), dropZone(ctx, "video"), dropZone(ctx, "asset")),
    h("div", { class: "inputs-foot" },
      h("ol", { class: "steps" }, steps.map(([label, done]) => h("li", { class: done ? "done" : "" }, label))),
      s.inputs.video ? h("label", { class: "check" },
        h("input", {
          type: "checkbox", checked: s.video_mode === "pip",
          onchange: (e: Event) => ctx.run(() => api.setVideoMode(ctx.name, (e.target as HTMLInputElement).checked ? "pip" : "none")),
        }), " Picture-in-picture") : null),
  );
}

// ------------------------------------------------------------------ shots

export function shotsPanel(ctx: Ctx): HTMLElement {
  const { state } = ctx;
  const running = busy(state.job);
  const titles = new Map(state.slides.map((s) => [s.index, s.title]));
  const times = new Map(state.timing?.slides.map((t) => [t.slide, t]) ?? []);
  const toolbar = h("div", { class: "toolbar" },
    button("Draft shot list (no AI)", () => {
      if (state.shots.length && !confirm("Replace the current shot list with an automatic draft?")) return;
      void ctx.run(() => api.action(ctx.name, "plan"));
    }, { disabled: !state.status.extracted }),
    button("Render stills", () => ctx.run(() => api.action(ctx.name, "stills")), { disabled: !state.shots.length || running }),
    button(state.status.shot_list_approved ? "Shot list approved ✓" : "Approve shot list",
      () => ctx.run(() => api.approve(ctx.name, "shot_list")),
      { primary: !state.status.shot_list_approved, disabled: !state.shots.length || state.status.shot_list_approved }),
  );
  if (!state.shots.length) {
    return h("div", {}, toolbar, h("div", { class: "empty" },
      state.status.extracted
        ? "No shot list yet. Ask Claude to kick off the style meeting, or draft one automatically."
        : "Drop your slide deck on the left to start."));
  }
  return h("div", {}, toolbar, h("div", { class: "shots" }, state.shots.map((shot) => {
    const still = state.stills[String(shot.index)];
    const t = times.get(shot.slide);
    return h("article", { class: "shot" },
      still ? h("img", { src: still, loading: "lazy", onclick: () => window.open(still, "_blank") })
        : h("div", { class: "still-empty" }, "No still yet"),
      h("div", { class: "shot-body" },
        h("div", { class: "shot-head" },
          h("span", { class: "num" }, String(shot.index).padStart(2, "0")),
          h("span", { class: "title" }, titles.get(shot.slide) || shot.message),
          t ? h("span", { class: "time" }, `${fmt(t.start)}–${fmt(t.end)}`) : null),
        h("p", { class: "msg" }, shot.message),
        h("p", {}, h("b", {}, "Visual "), shot.visual),
        h("p", {}, h("b", {}, "Animation "), shot.animation),
        h("div", { class: "chips" },
          h("span", { class: "chip" }, `camera: ${shot.camera}`),
          h("span", { class: "chip" }, `exit: ${shot.transition}`),
          shot.elements.map((e) => h("span", { class: "chip el" }, e.at != null ? `${e.type} @${e.at}s` : e.type))),
      ));
  })));
}

// ------------------------------------------------------------------ timing

export function timingPanel(ctx: Ctx): HTMLElement {
  const { state } = ctx;
  const timing = state.timing;
  const hasAudio = Boolean(state.status.inputs.audio || state.status.inputs.video);
  const toolbar = h("div", { class: "toolbar" },
    button(timing ? "Recompute from voice" : "Compute timing from voice",
      () => ctx.run(() => api.action(ctx.name, "timing")),
      { primary: !timing, disabled: !hasAudio || !state.status.extracted || busy(state.job) }),
    state.inputs.audio ? h("audio", { controls: true, src: state.inputs.audio, class: "player" }) : null,
  );
  if (!timing) {
    return h("div", {}, toolbar, h("div", { class: "empty" }, hasAudio
      ? "Voiceover uploaded. Compute timing to find where each slide starts (first run downloads the speech model)."
      : "Record your voiceover in slide order (saying “next” between slides helps), then drop it on the left."));
  }
  const titles = new Map(state.slides.map((s) => [s.index, s.title]));
  const inputs: HTMLInputElement[] = [];
  const rows = timing.slides.map((t, i) => {
    const start = i === 0 ? h("span", {}, "0.00") : (() => {
      const inp = h("input", { type: "number", step: "0.05", min: "0", value: t.start.toFixed(2), class: "num-input" }) as HTMLInputElement;
      inputs.push(inp);
      return inp;
    })();
    return h("tr", {},
      h("td", {}, String(t.slide)), h("td", {}, titles.get(t.slide) ?? ""),
      h("td", {}, start), h("td", {}, t.end.toFixed(2)),
      h("td", {}, `${t.start_frame}–${t.end_frame - 1}`), h("td", {}, ((t.end - t.start)).toFixed(1) + "s"));
  });
  return h("div", {}, toolbar,
    h("p", { class: "muted" }, `Method: ${timing.method} · ${timing.duration.toFixed(2)}s · ${timing.total_frames} frames @ ${timing.fps} fps. Edit a start time and save to move a cut.`),
    h("table", { class: "timing" },
      h("thead", {}, h("tr", {}, ["Slide", "Title", "Start (s)", "End (s)", "Frames", "Length"].map((c) => h("th", {}, c)))),
      h("tbody", {}, rows)),
    h("div", { class: "toolbar" }, button("Save cut times", () => {
      const cuts = inputs.map((i) => Number(i.value));
      void ctx.run(() => api.setCuts(ctx.name, cuts)).then(() => toast("Timing saved"));
    }, { primary: true })),
  );
}

// ------------------------------------------------------------------ live

export function livePanel(ctx: Ctx): HTMLElement {
  const job = ctx.state.job;
  const live = ctx.state.live;
  const frame = live?.active ? live.frame ?? ctx.liveFrame : ctx.liveFrame ?? live?.frame;
  const fromTerminal = live && (live.active || !job || live.t > (job.finished ?? job.started)) ? live : null;
  return h("div", { class: "live" },
    h("div", { class: "viewport" }, frame
      ? h("img", { src: frame, alt: "Latest rendered frame" })
      : h("div", { class: "empty" }, "Frames appear here while Blender renders.")),
    job && (busy(job) || !fromTerminal) ? h("div", { class: "job" },
      h("div", { class: "job-head" },
        h("b", {}, job.kind), h("span", { class: `badge ${job.status}` }, job.status),
        h("span", { class: "muted" }, job.status === "error" ? job.error : job.message),
        busy(job) ? button("Cancel", () => ctx.run(() => api.action(ctx.name, "cancel"))) : null),
      h("div", { class: "bar" }, h("div", { style: `width:${Math.round(job.progress * 100)}%` })),
    ) : fromTerminal ? h("div", { class: "job" },
      h("div", { class: "job-head" },
        h("b", {}, fromTerminal.label), h("span", { class: "muted small" }, "from terminal"),
        h("span", { class: `badge ${fromTerminal.active ? "running" : fromTerminal.error ? "error" : "done"}` },
          fromTerminal.active ? "running" : fromTerminal.error ? "error" : "done"),
        h("span", { class: "muted" }, fromTerminal.error ?? fromTerminal.message)),
      h("div", { class: "bar" }, h("div", { style: `width:${Math.round(fromTerminal.progress * 100)}%` })),
    ) : null,
    ctx.log.length ? h("pre", { class: "log" }, ctx.log.slice(-12).join("\n")) : null,
  );
}

// ------------------------------------------------------------------ output

const VIDEO_SAVE: [string, string][] = [
  ["mp4", "MP4 (original)"], ["mp4_1080", "MP4 1080p"], ["mp4_720", "MP4 720p (smaller)"],
  ["webm", "WebM (web)"], ["gif", "GIF (640px, 12 fps)"], ["png", "This frame as PNG"],
  ["jpg", "This frame as JPG"], ["frames_zip", "All frames (PNG .zip)"],
];
const IMAGE_SAVE: [string, string][] = [["png", "PNG (original)"], ["jpg", "JPG"]];

function label(m: MediaItem): string {
  if (m.path === "preview.mp4") return "Preview";
  if (m.path === "final.mp4") return "Final video";
  if (m.name.endsWith(".sketch.mp4")) return `Sketch · ${m.name.replace(".sketch.mp4", "")}`;
  if (m.name === "compare.png") return "Optimizer: yours | optimized | difference";
  return m.name;
}

const size = (b: number) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
const ago = (t: number) => {
  const s = Date.now() / 1000 - t;
  return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t * 1000).toLocaleDateString();
};

type SavePicker = (o: { suggestedName: string }) => Promise<FileSystemFileHandle>;

/** Save with a real "where to save" dialog when the browser has one (Chrome, Edge), else download. */
async function saveFile(url: string, filename: string): Promise<void> {
  const picker = (window as unknown as { showSaveFilePicker?: SavePicker }).showSaveFilePicker;
  if (picker) {
    let handle: FileSystemFileHandle;
    try {
      handle = await picker({ suggestedName: filename });
    } catch (e) {
      if ((e as DOMException).name === "AbortError") return; // user closed the dialog
      throw e;
    }
    const blob = await (await fetch(url)).blob();
    const writable = await handle.createWritable();
    await writable.write(blob);
    await writable.close();
    toast(`Saved ${handle.name}`);
    return;
  }
  const a = h("a", { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
}

function mediaCard(ctx: Ctx, m: MediaItem): HTMLElement {
  const player = m.kind === "video"
    ? h("video", { controls: true, preload: "metadata", src: `${m.url}#t=0.1` }) as HTMLVideoElement
    : h("img", { src: m.url, loading: "lazy", onclick: () => window.open(m.url, "_blank") });
  const options = m.kind === "video" ? VIDEO_SAVE : IMAGE_SAVE;
  const select = h("select", { class: "save-format" }, options.map(([v, t]) => h("option", { value: v }, t))) as HTMLSelectElement;
  const btn = h("button", { class: "btn primary" }, "Save…") as HTMLButtonElement;
  btn.onclick = async () => {
    const at = player instanceof HTMLVideoElement ? player.currentTime : 0;
    btn.disabled = true;
    btn.textContent = select.value === "mp4" || select.value === "png" && m.kind === "image" ? "Saving…" : "Converting…";
    try {
      const out = await api.export(ctx.name, m.path, select.value, at);
      await saveFile(out.url, out.filename);
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Save…";
    }
  };
  return h("article", { class: "media" },
    player,
    h("div", { class: "media-body" },
      h("div", { class: "media-head" }, h("b", {}, label(m)), h("span", { class: "muted small" }, `${size(m.size)} · ${ago(m.mtime)}`)),
      m.folder !== "." ? h("div", { class: "muted small mono" }, m.folder + "/") : null,
      h("div", { class: "save-row" }, select, btn)));
}

export function outputPanel(ctx: Ctx): HTMLElement {
  const { state } = ctx;
  const running = busy(state.job);
  const startFinal = async () => {
    try {
      await ctx.run(() => api.action(ctx.name, "final"));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && typeof e.detail === "object") {
        const d = e.detail as { estimate_minutes: number };
        if (confirm(`The final render will take about ${d.estimate_minutes} minutes. Start it?`)) {
          await ctx.run(() => api.action(ctx.name, "final", true));
        }
      } else throw e;
    }
  };
  return h("div", { class: "outputs" },
    h("div", { class: "toolbar" },
      button("Render preview", () => ctx.run(() => api.action(ctx.name, "preview")),
        { primary: !state.outputs.preview, disabled: !state.status.has_timing || running }),
      state.outputs.preview ? button(state.status.preview_approved ? "Preview approved ✓" : "Approve preview",
        () => ctx.run(() => api.approve(ctx.name, "preview")),
        { primary: !state.status.preview_approved, disabled: state.status.preview_approved }) : null,
      button("Render final (1080p)", () => void startFinal(), {
        primary: state.status.preview_approved, disabled: !state.status.preview_approved || running,
        title: state.status.preview_approved ? "" : "Approve the preview first" })),
    state.media.length
      ? h("div", { class: "gallery" }, state.media.map((m) => mediaCard(ctx, m)))
      : h("div", { class: "empty" }, "Rendered videos and pictures appear here: previews, sketches, finals, and anything your agent renders."),
  );
}
