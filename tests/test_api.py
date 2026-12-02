import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from studio.agent.tools import build_registry
from studio.api.app import create_app
from studio.api.studio import Studio
from studio.api.terminal import TerminalManager
from studio.config import get_settings
from studio.events import EventBus
from studio.jobs import JobManager
from studio.pipeline.service import Pipeline
from studio.projects import ProjectStore

from .conftest import make_deck, needs_ffmpeg


@pytest.fixture
def client(tmp_path: Path, pipeline: Pipeline) -> TestClient:
    bus = EventBus()
    studio = Studio(
        get_settings(),
        ProjectStore(tmp_path),
        bus,
        JobManager(bus, tmp_path),
        pipeline,
        build_registry(),
        model=None,
    )
    return TestClient(create_app(studio))


def test_create_upload_plan_and_files(client: TestClient, tmp_path: Path) -> None:
    assert client.post("/api/projects", json={"name": "My Talk"}).status_code == 200
    assert client.get("/api/projects").json() == ["my-talk"]

    deck = tmp_path / "deck.pptx"
    make_deck(deck)
    r = client.post(
        "/api/projects/my-talk/upload/deck", files={"file": ("deck.pptx", deck.read_bytes())}
    )
    assert r.status_code == 200
    assert [s["title"] for s in r.json()["slides"]][0] == "Robots That Learn"

    state = client.post("/api/projects/my-talk/actions/plan").json()
    assert len(state["shots"]) == 3
    assert client.get("/files/my-talk/shot_list.md").text.startswith("# Shot list")


def test_rejects_wrong_upload_type_and_path_escape(client: TestClient) -> None:
    client.post("/api/projects", json={"name": "t"})
    r = client.post("/api/projects/t/upload/audio", files={"file": ("notes.txt", b"hi")})
    assert r.status_code == 400
    assert client.get("/files/t/..%2F..%2Fetc%2Fpasswd").status_code in (403, 404)


@needs_ffmpeg
def test_cover_prefers_first_still_then_video_first_frame(
    client: TestClient, tmp_path: Path
) -> None:
    client.post("/api/projects", json={"name": "t"})
    assert client.get("/api/projects/t/cover").status_code == 404
    scene = tmp_path / "t" / "renders" / "spin"
    scene.mkdir(parents=True)
    ffmpeg = get_settings().ffmpeg_bin
    lavfi = ["-f", "lavfi", "-i", "color=c=red:s=64x64:d=1"]
    subprocess.run([ffmpeg, "-v", "error", *lavfi, str(scene / "spin.mp4")], check=True)
    r = client.get("/api/projects/t/cover")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    previews = tmp_path / "t" / "previews"
    previews.mkdir()
    subprocess.run(
        [ffmpeg, "-v", "error", *lavfi, "-frames:v", "1", str(previews / "shot_01.png")], check=True
    )
    assert client.get("/api/projects/t/cover").headers["content-type"] == "image/png"


def test_final_needs_approved_preview(client: TestClient, tmp_path: Path) -> None:
    client.post("/api/projects", json={"name": "t"})
    r = client.post("/api/projects/t/approve/preview")
    assert r.status_code == 400
    assert "preview" in r.json()["detail"].lower()


def test_chat_without_key_explains(client: TestClient) -> None:
    client.post("/api/projects", json={"name": "t"})
    with client.websocket_connect("/api/projects/t/ws") as ws:
        ws.send_json({"type": "chat", "text": "hello"})
        event = ws.receive_json()
        assert event["type"] == "chat" and "ANTHROPIC_API_KEY" in event["text"]


@pytest.fixture
def term_client(tmp_path: Path, pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("STUDIO_TERMINAL", "1")  # TestClient is not a loopback address
    monkeypatch.setenv("SHELL", "/bin/sh")
    bus = EventBus()
    studio = Studio(
        get_settings(),
        ProjectStore(tmp_path),
        bus,
        JobManager(bus, tmp_path),
        pipeline,
        build_registry(),
        model=None,
        terminals=TerminalManager(tmp_path, agent_cmd=""),
    )
    return TestClient(create_app(studio))


def test_terminal_runs_commands_in_project_context(term_client: TestClient) -> None:
    term_client.post("/api/projects", json={"name": "t"})
    with term_client.websocket_connect("/api/projects/t/terminal") as ws:
        ws.send_json({"type": "resize", "cols": 100, "rows": 30})
        ws.send_json({"type": "input", "data": "echo got-$((40+2))-$STUDIO_PROJECT\n"})
        seen = b""
        while b"got-42-t" not in seen:
            seen += ws.receive_bytes()


def test_terminal_refuses_other_websites(term_client: TestClient) -> None:
    term_client.post("/api/projects", json={"name": "t"})
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        term_client.websocket_connect(
            "/api/projects/t/terminal", headers={"origin": "https://evil.example"}
        ) as ws,
    ):
        ws.receive_bytes()
    assert exc.value.code == 4403


def test_asset_upload_keeps_safe_name(client: TestClient) -> None:
    client.post("/api/projects", json={"name": "t"})
    r = client.post("/api/projects/t/upload/asset", files={"file": ("../My Logo.png", b"\x89PNG")})
    assert r.status_code == 200
    assert r.json()["status"]["assets"] == ["My_Logo.png"]


@needs_ffmpeg
def test_renders_show_in_output_and_export_to_formats(client: TestClient, tmp_path: Path) -> None:
    client.post("/api/projects", json={"name": "t"})
    clip_dir = tmp_path / "t" / "renders" / "apple"
    clip_dir.mkdir(parents=True)
    clip = clip_dir / "apple.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=24:d=2",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
    )
    # Working files must not flood the gallery: frame sequences and optimizer test renders.
    (clip_dir / "apple.render").mkdir()
    (clip_dir / "apple.render" / "0001.png").write_bytes(b"x")
    test_dir = clip_dir / "apple.optimize" / "00_reference"
    test_dir.mkdir(parents=True)
    (test_dir / "0001.png").write_bytes(b"x")
    (clip_dir / "apple.optimize" / "compare.png").write_bytes(b"x")  # this one is a result

    media = client.get("/api/projects/t").json()["media"]
    assert sorted(m["path"] for m in media) == [
        "renders/apple/apple.mp4",
        "renders/apple/apple.optimize/compare.png",
    ]

    def save(fmt: str, **extra: float) -> str:
        r = client.post(
            "/api/projects/t/export",
            json={"path": "renders/apple/apple.mp4", "format": fmt, **extra},
        )
        assert r.status_code == 200, r.text
        assert client.get(r.json()["url"]).status_code == 200
        return r.json()["filename"]

    assert save("mp4") == "apple.mp4"  # original, no conversion
    assert save("gif") == "apple.gif"
    assert save("webm") == "apple.webm"
    assert save("mp4_720") == "apple_720p.mp4"
    assert save("png", at=1.0) == "apple_1-00s.png"
    assert save("frames_zip") == "apple_frames.zip"
    with zipfile.ZipFile(tmp_path / "t" / "exports" / "apple_frames.zip") as z:
        assert len(z.namelist()) == 48  # 2 s at 24 fps

    bad = client.post(
        "/api/projects/t/export", json={"path": "renders/apple/apple.mp4", "format": "exe"}
    )
    assert bad.status_code == 400
    escape = client.post(
        "/api/projects/t/export", json={"path": "../../etc/passwd", "format": "png"}
    )
    assert escape.status_code == 400
