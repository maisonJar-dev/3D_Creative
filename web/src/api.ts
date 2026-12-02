// Types mirror studio/models.py and studio/api/routes.py:project_state.

export interface Slide { index: number; title: string; body: string[]; notes: string; images: string[] }
export interface Element { type: string; anim?: string; at?: number | null; [k: string]: unknown }
export interface Shot {
  index: number; slide: number; message: string; visual: string; animation: string;
  camera: string; elements: Element[]; transition: string;
}
export interface SlideTiming { slide: number; start: number; end: number; start_frame: number; end_frame: number }
export interface Timing { fps: number; duration: number; total_frames: number; method: string; slides: SlideTiming[] }
export interface Job {
  id: string; kind: string; status: "running" | "done" | "error" | "cancelled";
  progress: number; message: string; error: string; log: string[];
  started: number; finished: number | null;
}
export interface Status {
  name: string; inputs: { deck: string | null; audio: string | null; video: string | null };
  extracted: boolean; slide_count: number; has_style: boolean; shot_count: number;
  shot_list_approved: boolean; has_timing: boolean; built: boolean; preview: boolean;
  preview_approved: boolean; final: boolean; video_mode: "none" | "pip"; assets: string[];
}
/** Progress of a CLI command run in the terminal (studio/pipeline/reporter.py FileReporter). */
export interface Live { label: string; active: boolean; progress: number; message: string; frame: string | null; error?: string | null; t: number }
export interface ProjectState {
  status: Status; slides: Slide[]; style: Record<string, unknown>; shots: Shot[];
  stills: Record<string, string>; timing: Timing | null; job: Job | null;
  outputs: { preview?: string; final?: string }; inputs: { audio?: string; video?: string };
  live: Live | null;
  media: MediaItem[];
}
/** A video or picture in the project (studio/projects.py Project.media). */
export interface MediaItem { path: string; url: string; name: string; folder: string; kind: "video" | "image"; size: number; mtime: number }
export interface Health { blender: string; blender_ok: boolean; ffmpeg_ok: boolean; agent: string; agent_ok: boolean }
export type UploadKind = "deck" | "audio" | "video" | "asset";

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : (detail as { message?: string })?.message ?? `HTTP ${status}`);
  }
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: unknown }).detail ?? data);
  return data as T;
}

const p = (name: string) => `/api/projects/${encodeURIComponent(name)}`;

export const api = {
  health: () => call<Health>("GET", "/api/health"),
  projects: () => call<string[]>("GET", "/api/projects"),
  create: (name: string) => call<ProjectState>("POST", "/api/projects", { name }),
  project: (name: string) => call<ProjectState>("GET", p(name)),
  upload(name: string, kind: UploadKind, file: File) {
    const form = new FormData();
    form.append("file", file);
    return call<ProjectState>("POST", `${p(name)}/upload/${kind}`, form);
  },
  action: (name: string, action: string, confirm = false) =>
    call<ProjectState>("POST", `${p(name)}/actions/${action}${confirm ? "?confirm=true" : ""}`),
  approve: (name: string, what: "shot_list" | "preview") => call<ProjectState>("POST", `${p(name)}/approve/${what}`),
  setCuts: (name: string, cuts: number[]) => call<ProjectState>("PUT", `${p(name)}/timing`, { cuts }),
  export: (name: string, path: string, format: string, at = 0) =>
    call<{ url: string; filename: string }>("POST", `${p(name)}/export`, { path, format, at }),
  setVideoMode: (name: string, video_mode: "none" | "pip") => call<ProjectState>("PUT", `${p(name)}/meta`, { video_mode }),
  socket(name: string): WebSocket {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    return new WebSocket(`${proto}://${location.host}${p(name)}/ws`);
  },
};
