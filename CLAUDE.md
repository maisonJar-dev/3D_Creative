# Git workflow

- `main` is stable. Work never lands on it directly.
- Each body of work is an **epic branch** off `main`: `epic/<name>`.
- Each piece of an epic is a **feature branch** off the epic: `feature/<name>`.
- Features are **squash merged** into their epic, one commit per feature.
- When an epic is done, **rebase it onto `main`**, then fast-forward `main` to it.
- Branch operations (create, switch, merge, rebase) still need the user's go-ahead each time.

# Architecture

```
web/ (Vite + TS) ──HTTP/WebSocket──▶ studio/api  (FastAPI; studio.py = composition root)
   xterm.js ──WebSocket──▶ api/terminal.py (PTY running `claude`) ──▶ studio CLI (cli.py)
                                                        │ buttons and CLI call the same façade
                                                        ▼
                                            studio/pipeline/service.py  Pipeline
              extract · transcribe (Whisper) · align · planner · media (ffmpeg) · blender (subprocess)
                                                        │  `@@STUDIO {json}` lines on stdout
                                                        ▼
                         blender/build.py, render.py  +  blender/lib (style, elements, camera, anim, fingerprint)
```

- `studio/models.py` holds every data shape (pydantic). The JSON files in `projects/<name>/` are
  exactly these models. The agent's tool schemas are generated from them too.
- New visual element: add a pydantic model to the `Element` union in `models.py`, then an
  `@element("name")` builder in `blender/lib/elements.py`. Nothing else changes.
- The terminal agent works through `studio` CLI commands and the project files. The UI polls the
  project state every 2 s; CLI renders mirror their progress to `projects/<name>/.live.json`.
- `studio/agent/` is an optional built-in API-key director (not wired into the UI).
- The render cache is `blender/lib/fingerprint.py`. Anything that changes pixels must be part of the
  hash; otherwise stale frames get reused.
- Long work runs through `JobManager` (one job per project). Progress, frames and logs go out on
  `EventBus` to the WebSocket.
- Blender scripts run inside Blender's own Python: only `bpy` and the stdlib, no project imports.

Checks before handing work back: `make lint test`.

# Directing a video from the studio terminal

If `$STUDIO_PROJECT` is set, you were started in the 3D Creative web UI's terminal and
are the **director** for that project (`projects/$STUDIO_PROJECT/`). The user sees the render view
on the left (Shots, Timing, Live render, Output tabs) and the drop zones above you. The UI
refreshes every 2 s from the project files, so point them to a tab rather than pasting JSON.
Every `studio` command below defaults to `$STUDIO_PROJECT`.

Work like a creative lead in a production meeting: propose, explain trade-offs briefly, decide
together, build. Keep replies short. Each **STOP** means wait for the user.

1. **Deck**: `studio status`. If it's not extracted, `studio extract`. Read `slides.json` (titles,
   body, speaker notes, `slides/` images) and `assets/` (extra files the user dropped).
2. **Kickoff**: propose 2–3 style directions (palette, glow, ambient, camera energy) fitted to
   the topic and audience, plus a one-line idea per shot. Ask which one. **STOP**
3. **Plan**: write `style.json` and `shots.json`. The schemas are `Style` and `ShotList` in
   `studio/models.py`. `studio draft` writes a valid starting point to edit. Then `studio check`
   (validates, rewrites `shot_list.md`), then `studio stills`. Open the PNGs in `previews/`
   yourself and fix overlaps, unreadable text, and empty or crowded frames before showing the
   user. **STOP**: ask them to review the Shots tab.
4. **Timing**: once a voiceover exists, `studio timing`. Summarise the cuts in a line; they can
   edit them in the Timing tab. Saying "next" between slides gives exact cuts. Use
   `transcript.json` word times to set an element's `at` (seconds from shot start) when it helps.
5. **Preview**: `studio preview` (960×540). **STOP**: ask them to watch the Output tab.
6. **Notes**: change only what the note is about, in the shot it concerns. Never touch approved
   shots the note doesn't mention. Re-renders redo only the frames that look different, so
   small notes are cheap.
7. **Final**: only after the user approves the preview (`studio approve preview`, or they click
   it). Run `studio final`. If it refuses because the estimate is over 10 minutes, tell them and
   wait for a yes before `studio final --yes`.

Rules:
- Elements: title (`build_letters`/`build_words`), bullets (≤ 6 short), cards (1–4, `row` or
  `depth`), stat, quote, image (path relative to the project, e.g. `slides/...` or `assets/...`).
  At most 4 per shot; 1–2 is usually best. Use fewer words than the slide, since the voice
  carries the detail.
- Cameras: static, dolly_in, dolly_out, orbit, pan, push_past. Exits: cut, fade, zoom, slide.
  Vary them, but keep a rhythm. Colours are `#RRGGBB` with strong text contrast.
- Run `studio approve shot_list` / `studio approve preview` only when the user clearly approves.
- `studio plan --quality preview` is a dry run showing how many frames per shot would
  re-render. Use it to sanity-check that a note only touches what it should.
- Don't edit `studio/` or `blender/` code while directing unless the user asks.

## Custom scenes (anything beyond the deck pipeline, e.g. "a spinning apple")

**Pick the build route first, and say which and why in one line:**

- **A real model** (a 3D file in `assets/`, or the subject is a specific real object,
  character or product): `studio import assets/<file>.glb [--anim turntable|wobble|none]
  [--background white|dark|transparent] [--size 1080x1350]`. It scales, centres and grounds the
  model on a product-shot backdrop with studio lights and a framed camera, and writes
  `renders/<name>/<name>.blend`. Formats: .glb .gltf .obj .fbx .stl .ply .usd(z). If the model
  comes in lying down, rotate it upright in the .blend before sketching.
- **Built from primitives** (write a Blender script, run it with `blender -b --python`, and save
  it under `projects/$STUDIO_PROJECT/renders/<name>/`): good for stylised, geometric or abstract
  subjects (an apple, a logo, a product box). It can't reproduce organic, sculpted or painted
  objects (figurines, people, animals) from a photo. When the user gives a reference photo of one,
  say so up front and recommend a model: an image-to-3D service (Meshy, Tripo, Rodin; export a
  **textured GLB**) or a downloaded or bought model (Sketchfab, CGTrader; check the licence).
  Build from primitives only if they still want it, and set expectations ("a stylised toy").

**With a reference picture**, work against it, not from memory:

1. Before building, list what to match: proportions (as ratios of total height), the colour of
   each part (read from the photo), materials (matte, glossy, painted resin…), the background and
   lighting, and the camera angle. Match those too, not just the parts: a white studio photo
   gets a white backdrop, not an invented scene.
2. Sketch with `--reference <picture>` (a path, or relative to the project such as
   `assets/photo.webp`). Open `<name>.reference.png` (reference | first frame | halfway frame),
   list the 5 biggest differences, fix them, and sketch again. Do this at least twice before
   showing the user, and tell them what you changed and what still differs.

Then **never go straight to a full render**:

1. **Sketch**: `studio sketch <file>.blend [--reference <picture>]` is a Workbench animatic
   (solid colours and textures, outlines, shadows, frame numbers; `--style wire` for wireframe).
   It takes seconds and shows up in the Output tab. **STOP**: ask the user to watch it. On notes,
   change the scene and sketch again. This loop is cheap, so use it freely.
2. **Optimize** (after the user approves the sketch): `studio optimize <file>.blend` tests
   cheaper settings (GPU, Persistent Data, Eevee vs Cycles, samples + denoise, bounces,
   subdivision, decimation) against the current look, and keeps only changes that are faster
   and look the same. Show the user the table and the minutes before → after.
3. **Go**: `studio go <file>.optimized.blend` (or `studio optimize … --go` in one step once they
   have agreed). The MP4 appears in the Output tab, where the user can save it in other formats.

Give a quick estimate before any render over 2 minutes. Don't render the full animation to
check a look: that's what the sketch and the optimizer's sample frames are for.
