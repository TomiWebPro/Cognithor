"""local_tools: the app against a small server that answers as the real programs do."""

from __future__ import annotations

import base64
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services  # noqa: E402
from apps.local_tools.handler import LocalToolsHandler, execute_local_tools  # noqa: E402
from endpoint import local_services  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n-picture"
APP = "local_tools"


class _Programs:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict | None]] = []
        self.ready = True
        self.fails = False
        programs = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _answer(self, body: dict | None) -> None:
                programs.asked.append((self.path, body))
                data = programs.answer(self.path, body)
                self.send_response(404 if data is None else 200)
                self.end_headers()
                self.wfile.write(data if isinstance(data, bytes) else json.dumps(data).encode())

            def do_GET(self) -> None:
                self._answer(None)

            def do_POST(self) -> None:
                self._answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.at = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path: str, body: dict | None):
        if path == "/models/checkpoints":
            return ["sd_xl_base.safetensors", "sdxl_turbo.safetensors"]
        if path == "/prompt":
            return {"prompt_id": "job-1"}
        if path == "/history/job-1":
            if self.fails:
                return {"job-1": {"status": {"status_str": "error", "messages": [
                    ["execution_error", {"exception_message": "out of memory"}]]}}}
            image = {"filename": "a.png", "subfolder": "", "type": "output"}
            return {"job-1": {"status": {"status_str": "success"}, "outputs": {"7": {"images": [image]}}}} \
                if self.ready else {}
        if path.startswith("/view?filename=a.png"):
            return PNG
        if path == "/sdapi/v1/sd-models":
            return [{"title": "dream.safetensors [1]"}]
        if path == "/sdapi/v1/txt2img":
            return {"images": [base64.b64encode(PNG).decode()]}
        if path == "/v1/audio/voices":
            return {"voices": ["af_heart", "zf_xiaoxiao"]}
        if path == "/v1/audio/speech":
            return b"ID3-sound"
        return None


@pytest.fixture
def programs():
    server = _Programs()
    known = dict(local_services.SERVICES)
    here = {i: {**known[i], "at": server.at} for i in ("comfyui", "sdwebui", "kokoro")}
    # Emptied and filled again as a whole, because the order of the services
    # is the order in which they are listed.
    local_services.SERVICES.clear()
    local_services.SERVICES.update(here)
    yield server
    local_services.SERVICES.clear()
    local_services.SERVICES.update(known)
    server.server.shutdown()


def _run(tmp_path, **params) -> dict:
    config = {"fs_allow_roots": [str(tmp_path)], **params.pop("config", {})}
    return execute_local_tools({"_app_config": config, "agent_id": "a1", **params})


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_through_the_protocol(programs, tmp_path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, APP)
        opened = result_of(dispatch(services, agent_id, {"command": "open", "app_id": APP, "params": {}}), "open")
        assert opened["status"] == "opened"
        seen = result_of(dispatch(services, agent_id, {
            "command": "execute", "app_id": APP, "action": {"action": "list"}}), "execute")
        assert [(s["id"], s["tasks"]) for s in seen["services"]] == [
            ("comfyui", ["draw"]), ("sdwebui", ["draw"]), ("kokoro", ["speak"])]
        drawn = result_of(dispatch(services, agent_id, {
            "command": "execute", "app_id": APP,
            "action": {"action": "draw", "prompt": "A quiet orbit", "seed": 7}}), "execute")
        assert drawn["success"] is True and drawn["service"] == "comfyui" and drawn["seed"] == 7
        path = Path(drawn["files"][0])
        assert path.read_bytes() == PNG and path.name == "a-quiet-orbit.png"
        assert path.is_relative_to(tmp_path)
        closed = result_of(dispatch(services, agent_id, {"command": "close", "tab_id": opened["tab_id"]}), "close")
        assert closed["status"] == "closed"
    finally:
        stop_services(services)


def test_settings_suit_the_model_and_nothing_is_overwritten(programs, tmp_path) -> None:
    first = _run(tmp_path, action="draw", prompt="Star", width=1001, height=99999)
    again = _run(tmp_path, action="draw", prompt="Star", model="turbo")
    graphs = [body["prompt"] for path, body in programs.asked if path == "/prompt"]
    assert graphs[0]["4"]["inputs"] == {"width": 1000, "height": 2048, "batch_size": 1}
    assert graphs[0]["5"]["inputs"]["steps"] == 28 and graphs[1]["5"]["inputs"]["steps"] == 8
    assert graphs[1]["1"]["inputs"]["ckpt_name"] == "sdxl_turbo.safetensors"
    assert first["files"] != again["files"] and len(list((tmp_path / "local_tools").iterdir())) == 2


def test_a_slow_picture_is_collected_later(programs, tmp_path) -> None:
    programs.ready = False
    started = _run(tmp_path, action="draw", prompt="Star", wait_seconds=5)
    assert started["success"] is True and started["files"] == [] and started["job"] == "job-1"
    assert "collect with job=job-1" in LocalToolsHandler().generate_interface({"result": started})
    programs.ready = True
    assert len(_run(tmp_path, action="collect", job="job-1")["files"]) == 1
    assert _run(tmp_path, action="collect", job="../../etc")["success"] is False


def test_the_other_programs(programs, tmp_path) -> None:
    drawn = _run(tmp_path, action="draw", prompt="Star", service="sdwebui")
    assert Path(drawn["files"][0]).read_bytes() == PNG
    spoken = _run(tmp_path, action="speak", text="Hello there", voice="xiaoxiao")
    assert Path(spoken["files"][0]).read_bytes() == b"ID3-sound"
    assert programs.asked[-1][1]["voice"] == "zf_xiaoxiao"


def test_a_workflow_comes_only_from_the_settings(programs, tmp_path) -> None:
    flow = tmp_path / "flow.json"
    flow.write_text(json.dumps({"9": {"class_type": "Flux", "inputs": {
        "text": "%prompt%, soft light", "seed": "%seed%", "size": ["%width%", "%height%"]}}}), encoding="utf-8")
    _run(tmp_path, action="draw", prompt="Star", seed=5, comfyui_workflow=str(flow))
    assert "1" in programs.asked[-3][1]["prompt"]
    _run(tmp_path, action="draw", prompt="Star", seed=5, config={"comfyui_workflow": str(flow)})
    assert programs.asked[-3][1]["prompt"]["9"]["inputs"] == {
        "text": "Star, soft light", "seed": 5, "size": [1024, 1024]}


def test_what_goes_wrong_is_said_plainly(programs, tmp_path, monkeypatch) -> None:
    def error(**params) -> str:
        result = _run(tmp_path, **params)
        assert result["success"] is False
        return result["error"]

    assert "'prompt' is required" in error(action="draw")
    assert "'text' is required" in error(action="speak")
    assert "4000 at most" in error(action="speak", text="a" * 4001)
    assert "has no model 'none'" in error(action="draw", prompt="Star", model="none")
    assert "cannot do this" in error(action="draw", prompt="Star", service="http://example.com")
    assert "Unknown action" in error(action="erase")
    assert "access denied" in error(action="draw", prompt="Star", folder=str(tmp_path.parent / "elsewhere"))
    programs.fails = True
    assert "out of memory" in error(action="draw", prompt="Star")
    monkeypatch.setitem(local_services.SERVICES["kokoro"], "at", "http://127.0.0.1:9")
    assert "Not running on this computer: Kokoro" in error(action="speak", text="Hi")


def test_only_this_computer_is_asked() -> None:
    for url in ("http://localhost.example.com/", "http://192.168.0.1/", "http://10.0.0.1:8188/"):
        with pytest.raises(ValueError):
            local_services.local_bytes(url)
    assert {s["at"].rsplit(":", 1)[0] for s in local_services.SERVICES.values()} == {"http://127.0.0.1"}
