"""Lets an agent use the programs that run on this computer.

The addresses come from one fixed table (``endpoint.local_services``). An agent
chooses a program by its id and can neither name an address nor hand over a
workflow of its own, because the nodes of a workflow may run any code.
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
from typing import Any, Optional

from apps._lib.interface import app_header, error_line, join_lines, not_executed, tab_result
from apps._lib.output import cap_lines, truncate_text
from apps._lib.path_guard import get_allowed_roots, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from endpoint.local_services import SERVICES, local_bytes, local_json, running_services

_MAX_TEXT = 4000
_MAX_FILES = 4
_MAX_WAIT = 300
_MAX_LINES = 40
_SHOWN_MODELS = 12
_POLL = 1.0


class _Trouble(Exception):
    """Something the agent should read."""


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(low, min(high, number))


def _text(value: Any, limit: int = _MAX_TEXT) -> str:
    return str(value or "").strip()[:limit]


def _call(what, *args, **kwargs):
    """Turns what can go wrong on the way into one readable sentence."""
    try:
        return what(*args, **kwargs)
    except urllib.error.HTTPError as exc:
        said = exc.read(600).decode("utf-8", errors="replace").strip()
        raise _Trouble(f"The program refused (HTTP {exc.code}): {said}") from None
    except TimeoutError:
        raise _Trouble("The program did not answer in time") from None
    except (urllib.error.URLError, ConnectionError, OSError) as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise _Trouble("The program did not answer in time") from None
        raise _Trouble("The program does not answer any more") from None
    except (ValueError, KeyError, TypeError) as exc:
        raise _Trouble(f"The program gave an answer that cannot be read: {exc}") from None


def _choose(task: str, wanted: str) -> dict:
    found = [s for s in running_services() if task in s["tasks"]]
    if wanted:
        found = [s for s in found if s["id"] == wanted]
    if found:
        return found[0]
    able = [s["label"] for i, s in SERVICES.items() if task in s["tasks"] and wanted in ("", i)]
    if not able:
        raise _Trouble(f"'{_text(wanted, 60)}' cannot do this. Use action 'list' to see what can")
    raise _Trouble(f"Not running on this computer: {', '.join(able)}. Ask the user to start it")


def _model(service: dict, wanted: str) -> str:
    models = service["models"]
    if not wanted:
        return models[0] if models else ""
    for model in models:
        if model == wanted:
            return model
    near = [m for m in models if wanted.lower() in m.lower()]
    if not near:
        raise _Trouble(f"{service['label']} has no model '{_text(wanted, 80)}'. It has: "
                       + (", ".join(models[:_SHOWN_MODELS]) or "none"))
    return near[0]


def _habits(model: str) -> tuple[int, float]:
    """Steps and guidance that suit a model, read from its name."""
    name = model.lower()
    if re.search(r"turbo|lightning|schnell|hyper|lcm", name):
        return (4 if "schnell" in name else 8), 1.5 if "turbo" not in name else 1.0
    if re.search(r"flux|krea", name):
        return 24, 1.0
    return 28, 6.5


def _folder(params: dict) -> str:
    config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
    agent = re.sub(r"[^\w-]", "_", str(params.get("agent_id") or "agent"))
    config = {**config, "agent_id": agent}
    given = _text(params.get("folder"), 1000)
    folder = resolve_fs_path(
        # Without a choice it is the last root: the agent's scratch folder.
        given or os.path.join(get_allowed_roots(config)[-1], "local_tools"),
        app_config=config, allow_missing_leaf=True, expect="dir",
    )
    os.makedirs(folder, exist_ok=True)
    return folder


def _save(folder: str, name: str, data: bytes) -> str:
    stem, ending = os.path.splitext(name)
    path, n = os.path.join(folder, name), 1
    while True:
        try:
            # Never writes over anything.
            with open(path, "xb") as handle:
                handle.write(data)
            return path
        except FileExistsError:
            n += 1
            path = os.path.join(folder, f"{stem}-{n}{ending}")


def _stem(words: str) -> str:
    return re.sub(r"[^\w]+", "-", words.lower()).strip("-")[:40] or "picture"


# ---- ComfyUI ----

def _graph(config: dict, model: str, values: dict) -> dict:
    path = _text(config.get("comfyui_workflow"), 1000)
    if path:
        try:
            with open(os.path.expanduser(path), encoding="utf-8") as handle:
                graph = json.load(handle)
        except (OSError, ValueError) as exc:
            raise _Trouble(f"The ComfyUI workflow from the settings cannot be read: {exc}") from None
        return _fill(graph, values)
    if not model:
        raise _Trouble("ComfyUI has no checkpoint. Ask the user to set a ComfyUI workflow in the settings of this app")
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": values["prompt"], "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": values["negative"], "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": values["width"], "height": values["height"], "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": values["seed"], "steps": values["steps"], "cfg": values["cfg"],
            "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0,
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "cognithor"}},
    }


def _fill(part: Any, values: dict) -> Any:
    if isinstance(part, dict):
        return {k: _fill(v, values) for k, v in part.items()}
    if isinstance(part, list):
        return [_fill(v, values) for v in part]
    if isinstance(part, str):
        # A value that stands alone keeps its type: "%seed%" becomes a number.
        if part[1:-1] in values and part == f"%{part[1:-1]}%":
            return values[part[1:-1]]
        for name, value in values.items():
            part = part.replace(f"%{name}%", str(value))
    return part


def _comfy_start(graph: dict) -> str:
    answer = _call(local_json, SERVICES["comfyui"]["at"] + "/prompt", {"prompt": graph}, 20)
    if not isinstance(answer, dict) or not answer.get("prompt_id"):
        raise _Trouble("ComfyUI did not take the job")
    return str(answer["prompt_id"])


def _comfy_result(job: str, until: float) -> Optional[list[bytes]]:
    """The pictures of a job, or None when it is not done by then."""
    base = SERVICES["comfyui"]["at"]
    while True:
        history = _call(local_json, f"{base}/history/{urllib.parse.quote(job, safe='')}", None, 10)
        entry = history.get(job) if isinstance(history, dict) else None
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                why = [m[1].get("exception_message") for m in status.get("messages") or []
                       if m and m[0] == "execution_error"]
                raise _Trouble(f"ComfyUI could not finish: {(why or ['no reason given'])[0]}")
            images = [i for node in (entry.get("outputs") or {}).values() for i in node.get("images") or []]
            images = [i for i in images if i.get("type") == "output"] or images
            if not images:
                raise _Trouble("The ComfyUI workflow ended without a picture")
            return [
                _call(local_bytes, f"{base}/view?" + urllib.parse.urlencode(
                    {k: str(i.get(k) or "") for k in ("filename", "subfolder", "type")}), None, 30)
                for i in images[:_MAX_FILES]
            ]
        if time.monotonic() >= until:
            return None
        time.sleep(min(_POLL, max(0.0, until - time.monotonic())))


# ---- what an agent can do ----

def _list() -> dict:
    found = running_services()
    return {
        "services": [
            {**{k: s[k] for k in ("id", "label", "kind", "tasks")},
             "models": s["models"][:_SHOWN_MODELS], "model_count": len(s["models"])}
            for s in found
        ],
        "past_action_summary": "Programs running here: " + (", ".join(s["label"] for s in found) or "none"),
    }


def _draw(params: dict, until: float) -> dict:
    prompt = _text(params.get("prompt"))
    if not prompt:
        raise _Trouble("'prompt' is required: say what the picture shows")
    config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
    service = _choose("draw", _text(params.get("service"), 60))
    model = _model(service, _text(params.get("model"), 300))
    steps, cfg = _habits(model)
    values = {
        "prompt": prompt, "negative": _text(params.get("negative")),
        # Multiples of eight, as the models work on blocks of that size.
        "width": _int(params.get("width"), 1024, 256, 2048) // 8 * 8,
        "height": _int(params.get("height"), 1024, 256, 2048) // 8 * 8,
        "steps": _int(params.get("steps"), 0, 0, 60) or steps, "cfg": cfg,
        "seed": _int(params.get("seed"), 0, 0, 2**53) or random.randrange(1, 2**32),
    }
    folder = _folder(params)
    done = {"service": service["id"], "model": model, "seed": values["seed"]}
    if service["id"] == "comfyui":
        job = _comfy_start(_graph(config, model, values))
        images = _comfy_result(job, until)
        if images is None:
            return {**done, "job": job, "files": [],
                    "past_action_summary": f"{service['label']} is still drawing; collect job {job} later"}
    else:
        body = {"prompt": prompt, "negative_prompt": values["negative"], "width": values["width"],
                "height": values["height"], "steps": values["steps"], "cfg_scale": cfg, "seed": values["seed"]}
        if model:
            body["override_settings"] = {"sd_model_checkpoint": model}
        answer = _call(local_json, SERVICES["sdwebui"]["at"] + "/sdapi/v1/txt2img", body,
                       max(5.0, until - time.monotonic()))
        images = _call(lambda: [base64.b64decode(i.split(",")[-1]) for i in answer["images"][:_MAX_FILES]])
        if not images:
            raise _Trouble("No picture came back")
    files = [_save(folder, _stem(prompt) + ".png", data) for data in images]
    return {**done, "files": files,
            "past_action_summary": f"Drew {len(files)} picture(s) with {service['label']}: {', '.join(files)}"}


def _collect(params: dict, until: float) -> dict:
    job = _text(params.get("job"), 100)
    if not re.fullmatch(r"[\w-]+", job):
        raise _Trouble("'job' is required: the one that draw returned")
    images = _comfy_result(job, until)
    if images is None:
        return {"service": "comfyui", "job": job, "files": [],
                "past_action_summary": f"ComfyUI is still drawing job {job}"}
    folder = _folder(params)
    files = [_save(folder, f"picture-{job[:8]}.png", data) for data in images]
    return {"service": "comfyui", "files": files,
            "past_action_summary": f"Fetched {len(files)} picture(s) from ComfyUI: {', '.join(files)}"}


def _speak(params: dict, until: float) -> dict:
    words = str(params.get("text") or "").strip()
    if not words:
        raise _Trouble("'text' is required: what to read aloud")
    if len(words) > _MAX_TEXT:
        raise _Trouble(f"The text has {len(words)} characters, {_MAX_TEXT} at most. Read it in parts")
    service = _choose("speak", _text(params.get("service"), 60))
    voice, model = _text(params.get("voice"), 100), _text(params.get("model"), 200)
    if service["id"] == "kokoro":
        # Its list holds voices, and it has only one model.
        voice, model = _model(service, voice), model or "kokoro"
    else:
        model = _model(service, model)
        if not model:
            raise _Trouble(f"{service['label']} has no voice model yet")
    body = {"model": model, "input": words, "response_format": "mp3", **({"voice": voice} if voice else {})}
    data = _call(local_bytes, SERVICES[service["id"]]["at"] + "/v1/audio/speech", body,
                 max(5.0, until - time.monotonic()))
    path = _save(_folder(params), _stem(words) + ".mp3", data)
    return {"service": service["id"], "model": model, "files": [path],
            "past_action_summary": f"Read a text aloud with {service['label']}: {path}"}


def execute_local_tools(params: dict) -> dict:
    action = _text(params.get("action"), 40).lower() or "list"
    until = time.monotonic() + _int(params.get("wait_seconds"), 120, 5, _MAX_WAIT)
    try:
        if action == "list":
            result = _list()
        elif action == "draw":
            result = _draw(params, until)
        elif action == "collect":
            result = _collect(params, until)
        elif action == "speak":
            result = _speak(params, until)
        else:
            raise _Trouble(f"Unknown action '{action}'. Use list, draw, collect or speak")
    except _Trouble as exc:
        said, _, _ = truncate_text(str(exc), max_chars=600, marker="... [truncated]")
        return {"success": False, "action": action, "error": said}
    except (PermissionError, ValueError, OSError) as exc:
        return {"action": action, **path_error_result(exc, params.get("folder"))}
    return {"success": True, "action": action, **result}


class LocalToolsHandler(AppHandler):
    def execute(self, params: dict) -> dict:
        result = execute_local_tools(params)
        label = params.get("_tab_label") or params.get("tab_label")
        if label:
            result["_update_tabs"] = [
                {"app_id": "local_tools", "tab_label": label, "params": {"result": dict(result)}}
            ]
        return result

    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        lines = [app_header("local_tools", tab_label)]
        result = tab_result(params)
        if not result:
            lines.append(not_executed(
                'execute with {"action": "list"} to see what runs here, then '
                '{"action": "draw", "prompt": "..."} or {"action": "speak", "text": "..."}'))
        elif not result.get("success"):
            lines.append(error_line(result))
        elif result.get("action") == "list":
            lines += [
                f"  {s['id']}: {s['label']} ({', '.join(s['tasks']) or 'only shown'})"
                + (f", {s['model_count']} models: {', '.join(s['models'])[:300]}" if s["models"] else "")
                for s in result["services"]
            ] or ["  Nothing suitable is running on this computer"]
        else:
            lines.append(f"  {result['service']}" + (f", {result['model']}" if result.get("model") else ""))
            lines += [f"  {path}" for path in result["files"]]
            if result.get("job"):
                lines.append(f"  Not ready. collect with job={result['job']}")
        return join_lines(cap_lines(lines, _MAX_LINES))

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary")
        return f"local_tools failed: {result.get('error', 'unknown error')}"
