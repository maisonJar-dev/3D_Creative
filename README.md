# 3D Creative

Turn a PowerPoint and a voiceover into an animated 1080p video, rendered by Blender and directed
by your own coding agent (Claude Code by default) in a terminal built into the page. No API key needed.

It also builds custom scenes beyond slide decks. Describe one, or drop in a reference photo, and the
agent builds it in Blender, sketches it for notes, optimizes the render settings and renders it.

<table>
  <tr>
    <td align="center"><img src="docs/media/apple_spin.gif" width="260" alt="A glossy black apple spinning on a turntable"></td>
    <td align="center"><img src="docs/media/hula_fall.gif" width="260" alt="A hula girl figurine falling through a sunlit sky"></td>
    <td align="center"><img src="docs/media/ast_spin.gif" width="260" alt="A 3D syntax tree of a for loop spinning"></td>
  </tr>
  <tr>
    <td align="center"><b>Apple spin</b><br><sub>Product turntable matched to a reference photo</sub></td>
    <td align="center"><b>Hula girl falling</b><br><sub>A stylised figurine dropping through the clouds</sub></td>
    <td align="center"><b>AST spin</b><br><sub>A for loop's syntax tree, built from shattered paper</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="3"><img src="docs/media/tank_smash.gif" width="560" alt="An armoured soldier ducks under a tank's cannon, levers the tank over his shoulder and slams it upside down into the ground"></td>
  </tr>
  <tr>
    <td align="center" colspan="3"><b>Tank smash</b><br><sub>Two imported models, a custom rig with joint limits, and a footstep-driven lift and slam<br>Models: <i>Cyborg Soldier Sci-Fi Character</i> by 3dUVpro · <i>Trebuchet Tank</i> by Pathfinder · via Sketchfab, <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a></sub></td>
  </tr>
</table>

```
┌──────────────────────────────┬───────────────────────────┐
│ Shots · Timing · Live · Out  │ Slides  Voiceover         │
│                              │ Video   Other files       │
│   stills / live frames /     ├───────────────────────────┤
│   preview + final video      │ $ claude                  │
│                              │ > let's kick off…         │
└──────────────────────────────┴───────────────────────────┘
```

Drop in a deck and talk to the agent in the terminal. It reads the slides, runs a short style
meeting with you, writes a shot list (one shot per slide) and builds every shot as a real 3D
Blender scene. Record your voiceover. The studio finds where each slide starts from your words,
renders a preview for notes, and then renders the final H.264/AAC MP4 in sync with your voice.

- **Left: what Blender made.** A stills grid, an editable timing table, live frames as they
  render, and players and downloads for the output.
- **Top right: drop zones.** Slides, voiceover, an optional camera video (shown as
  picture-in-picture), and any other files the agent should use (logos, images, notes).
- **Bottom right: a real terminal.** It starts `claude` on your own login. The agent drives the
  `studio` CLI and edits the plan files, following [CLAUDE.md](CLAUDE.md). It refreshes live on
  the left. The session survives page reloads.
- **Only changed frames re-render.** Each frame's visible state is fingerprinted, so a note like
  "rename card 3" re-renders just the frames where card 3 is on screen.
- **Headless.** Blender runs with no window (Eevee via EGL), and the UI streams the frames.

## Quick start (Linux)

```bash
./install.sh        # Python venv, web UI, Inter font, finds (or offers to download) Blender 5.x
make run            # http://localhost:8000
```

Requires Python 3.10+, Node 18+, ffmpeg and Blender 5.x. For the agent, install and log in to
[Claude Code](https://claude.com/claude-code) (`claude`). Any other terminal agent works too: set
`STUDIO_AGENT=codex` (or similar) in `.env`. Without one, the terminal is a plain shell and the
buttons still work. Blender is found automatically from
`BLENDER_BIN`, `PATH`, or an unpacked tarball in `~/Applications/blender-*`, `/opt`, snap or flatpak.

### Docker (servers, or to keep your system clean)

```bash
make docker         # builds the image (Blender 5.3 included) and serves on http://localhost:8000
```

An Intel or AMD GPU is passed through via `/dev/dri`. For NVIDIA (proprietary driver plus
nvidia-container-toolkit) run
`docker compose -f docker-compose.yml -f docker-compose.nvidia.yml up --build`. Without a GPU it still
works, just more slowly. Projects stay in `./projects` on your machine. The image doesn't include
an agent, so its terminal is a plain shell. Run natively to use your agent.

## How a session goes

1. **New project**, then drop `presentation.pptx`. Slides, speaker notes and images are extracted.
2. **Style meeting.** Tell the agent "let's kick off". It proposes 2–3 looks (palette, mood,
   camera energy) and a shot list. Without an agent, *Draft shot list (no AI)* gives a sensible
   default.
3. **Stills.** One 1080p frame per shot. Give notes, and the agent edits only the shots involved.
   **Approve the shot list.**
4. **Voiceover.** Record in slide order. Saying "next" between slides gives exact cuts; otherwise
   slides are matched by content. Check or edit the cut times in the **Timing** tab.
5. **Preview** (960×540). Watch it, give notes, re-render (only changed frames), then **approve**.
6. **Final** (1920×1080, 30 fps). The length is checked against the audio to within one frame. If the
   estimate is over 10 minutes you're asked first.

## Custom scenes: sketch → optimize → go

For anything beyond the slide pipeline (say "make a spinning apple"), ask the agent. It builds a
`.blend` and works through three stages so you never wait on a bad full render:

```bash
studio sketch apple.blend             # Workbench animatic in seconds (--style wire for wireframe)
studio optimize apple.blend           # finds faster settings that look the same, then reports
studio go apple.optimized.blend       # full render → MP4 (or: studio optimize apple.blend --go)
```

**From a real 3D model.** Building from primitives gives a stylised toy, never a sculpted,
painted object from a photo. For that, get a model: an image-to-3D service (Meshy, Tripo, Rodin;
download a **textured GLB**) or a downloaded or bought model. Drop it in *Other files*, then:

```bash
studio import assets/hula.glb --anim wobble   # or turntable / none; --background white|dark|transparent
```

It scales, centres and grounds the model on a seamless product-shot backdrop with studio lights
and a framed camera, then animates it. The result goes through sketch → optimize → go like any
scene.

**Matching a reference picture.** `studio sketch scene.blend --reference assets/photo.webp`
also saves `scene.reference.png`: your picture beside the sketch's first and halfway frames.
The agent compares them and fixes the biggest differences before showing you.

The optimizer renders a few sample frames at your settings, then tries cheaper ones one knob
at a time: GPU, Persistent Data, Eevee instead of Cycles, fewer samples with denoising, fewer
light bounces, lower subdivision, decimating heavy meshes. It keeps a change only if it's at
least 5% faster **and** still looks the same, measured by SSIM, a perceptual similarity score,
including on the worst-matching patch, so a lost detail can't hide. Your file is never modified;
you get `apple.optimized.blend` plus a side-by-side `compare.png`.

Everything lands in the **Output** tab. Each video or picture has a **Save…** menu: MP4 at the
original size, 1080p or 720p, WebM, GIF, the current frame as PNG/JPG, or every frame as a PNG
.zip. In Chrome or Edge you choose where it's saved; other browsers download it.

## Roadmap: motion capture

Planned: animate characters from real movement instead of hand-keyed poses.

- **Joint rigging.** Rig any imported character automatically: a skeleton fitted to the mesh,
  skin weights, and IK arms and legs with real joint limits, so knees and elbows can't
  hyperextend or bend backward.
- **Motion capture from video.** Drop in a video of someone performing the action. Their joints
  are tracked frame by frame and the motion is retargeted onto the rig, with feet locked to the
  floor while they're planted.
- **Object tracking.** Track props and the camera in the same video, so a held or thrown object
  follows the performer's hands and the 3D camera matches the real one.

## Command line

The same pipeline, for scripts, re-runs and the agent. Inside the studio terminal
`$STUDIO_PROJECT` is set, so the project name can be left out:

```bash
studio new my-talk --deck talk.pptx --audio voice.m4a [--video cam.mp4]
studio run my-talk          # whatever is out of date, through preview.mp4
studio stills my-talk --shots 2 5
studio plan my-talk         # dry run: frames that would re-render per shot
studio final my-talk [--yes]
studio status | extract | draft | check | approve shot_list|preview
studio import MODEL.glb [--anim turntable|wobble|none]
studio sketch FILE.blend [--reference photo.png]
studio optimize | go FILE.blend
```

## Project files

All of your content lives in `projects/<name>/`, which git ignores, so this repo stays a blank template:

```
presentation.pptx  voiceover.wav  video.mp4     inputs
assets/                                         other files you dropped
slides.json  slides/                            extracted text, notes, images
style.json  shots.json  shot_list.md            the plan (hand-editable)
transcript.json  timing.json                    word timestamps, slide cuts
project.blend  fingerprints.json                Blender scenes, per-frame cache
previews/shot_XX.png  render/<quality>/…        stills, frame sequences
preview.mp4  final.mp4                          outputs
```

## Configuration (`.env`)

| Variable | Default | |
|---|---|---|
| `STUDIO_AGENT` | `claude` | command started in each project's terminal |
| `BLENDER_BIN` | auto-detected | |
| `WHISPER_MODEL` / `WHISPER_DEVICE` | `small` / `cpu` | `cuda` with an NVIDIA GPU |
| `STUDIO_PROJECTS_DIR` | `./projects` | |

## Development

```bash
make dev     # API with reload on :8000, plus Vite on :5173 with hot reload
make test    # pytest (the Blender/ffmpeg tests skip when those are missing)
make lint    # ruff + tsc
```

The code layout and design are described in [CLAUDE.md](CLAUDE.md).
