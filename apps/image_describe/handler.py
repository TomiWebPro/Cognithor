from __future__ import annotations

import os
import re
import threading
import time
from typing import Optional

from apps._lib.fs import format_size
from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, finalize_interface
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover - dependency missing in a bare install
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

_DEFAULT_THUMB_W = 20
_HARD_THUMB_W = 64
_DEFAULT_MAX_EXIF = 20
_HARD_MAX_EXIF = 100
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 20000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
# One grayscale+resize of the source must stay bounded. 40 MP could keep the
# thumbnail worker busy for many seconds even with a per-step deadline (#154).
_HARD_PIXELS = 16_000_000
# Issue #502: reject oversized files before Image.open() is attempted,
# mirroring pdf_reader's _HARD_FILE_BYTES pre-check.
_HARD_FILE_BYTES = 25 * 1024 * 1024
_EXIF_VALUE_CHARS = 120
_RAMP = " .:-=+*#%@"
_INTERFACE_LINES = 48
_PREVIEW_ROWS = 24

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _sanitize_text(value) -> str:
    """Reduce arbitrary EXIF values to one line of tab-readable text."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, (list, tuple)):
        parts = [_sanitize_text(v) for v in value]
        value = ", ".join(p for p in parts if p)
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    text = text.replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=_EXIF_VALUE_CHARS, marker="...")
    return text.strip()


# A timed-out worker is abandoned, not cancelled: it keeps the PIL image and
# its file handle alive until it finishes. Left uncapped, repeated slow calls
# grow threads and memory without limit (#234). Cap live workers per app and
# release the slot in the worker's finally, so a saturated app reports "sandbox
# busy" honestly instead of spawning another abandoned worker.
_MAX_OUTSTANDING_WORKERS = 2
_worker_lock = threading.Lock()
_outstanding_workers = 0


class _SandboxBusy(Exception):
    """Raised when every bounded worker slot is held by abandoned work."""


def _run_bounded(fn, timeout_seconds: float):
    """Run ``fn`` in a bounded daemon worker, wait at most ``timeout_seconds``.

    Returns ``(value, False)`` on completion, ``(None, True)`` on timeout, and
    raises ``_SandboxBusy`` when all slots are occupied (#234). Exceptions from
    ``fn`` are re-raised here so callers keep their existing error handling
    (#154). A timed-out worker is abandoned (its ``finally`` may never run),
    so the slot is reclaimed here on the timeout path too — otherwise two
    slow calls brick the app with permanent "sandbox busy" (#543).
    """
    global _outstanding_workers
    if timeout_seconds <= 0:
        return None, True
    with _worker_lock:
        if _outstanding_workers >= _MAX_OUTSTANDING_WORKERS:
            raise _SandboxBusy("sandbox busy")
        _outstanding_workers += 1
    state: dict = {}

    def worker():
        global _outstanding_workers
        try:
            state["value"] = fn()
        except Exception as exc:
            state["error"] = exc
        finally:
            with _worker_lock:
                _outstanding_workers -= 1

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds)
    if thread.is_alive():
        with _worker_lock:
            _outstanding_workers -= 1
        return None, True
    if "error" in state:
        raise state["error"]
    return state.get("value"), False


def _image_busy_result(abs_path: str, width: int, height: int) -> dict:
    """Observable, bounded result when all worker slots are occupied (#234)."""
    return {
        "success": False,
        "error": "sandbox busy",
        "path": abs_path,
        "width": width,
        "height": height,
        "sandbox_busy": True,
        "past_action_summary": (
            f"Image describe busy on {os.path.basename(abs_path)} (worker slots full)"
        ),
    }


def _image_timeout_result(abs_path: str, timeout_seconds: int, width: int, height: int) -> dict:
    return {
        "success": False,
        "error": f"Image describe timed out after {timeout_seconds}s rendering the thumbnail",
        "path": abs_path,
        "width": width,
        "height": height,
        "timeout_exceeded": True,
        "past_action_summary": (
            f"Image describe timed out after {timeout_seconds}s on {os.path.basename(abs_path)}"
        ),
    }


def _ascii_thumbnail(img, width: int, max_chars: int) -> tuple[str, int, int, bool]:
    """Render a small grayscale luminance thumbnail as tab-readable text."""
    w = max(2, width)
    ow, oh = img.size
    h = max(1, min(_INTERFACE_LINES, int(round(w * oh / float(ow or 1) * 0.5))))
    try:
        gray = ImageOps.grayscale(img)
        gray = gray.resize((w, h))
        pixels = list(gray.getdata())
    except Exception:
        return "", 0, 0, True

    rows: list[str] = []
    used = 0
    truncated = False
    for y in range(h):
        line = "".join(_RAMP[min(len(_RAMP) - 1, (p * len(_RAMP)) // 256)] for p in pixels[y * w:(y + 1) * w])
        if used + len(line) + 1 > max_chars:
            truncated = True
            break
        rows.append(line)
        used += len(line) + 1
    return "\n".join(rows), w, len(rows), truncated


def execute_image_describe(
    file_path: str,
    include_thumbnail: bool = True,
    thumbnail_width: int = _DEFAULT_THUMB_W,
    max_exif: int = _DEFAULT_MAX_EXIF,
    max_chars: int = _DEFAULT_MAX_CHARS,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    agent_id: Optional[str] = None,
    app_config: Optional[dict] = None,
) -> dict:
    if not file_path or not str(file_path).strip():
        return {"success": False, "error": "filePath is required"}

    if Image is None or ImageOps is None:
        return {"success": False, "error": "Pillow (PIL) is not available in this environment. Install cognithor[media]."}

    thumbnail_width = _clamp_int(thumbnail_width, _DEFAULT_THUMB_W, 2, _HARD_THUMB_W)
    max_exif = _clamp_int(max_exif, _DEFAULT_MAX_EXIF, 0, _HARD_MAX_EXIF)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
    except Exception as e:
        return path_error_result(e, file_path)

    deadline = time.monotonic() + timeout_seconds
    try:
        size_bytes = os.path.getsize(abs_path)
    except OSError:
        size_bytes = 0
    # Issue #502: pre-check mirroring pdf_reader so an oversized image is
    # rejected before Image.open() is attempted.
    if size_bytes > _HARD_FILE_BYTES:
        return {
            "success": False,
            "error": (
                f"Image file size ({size_bytes} bytes) exceeds the "
                f"{_HARD_FILE_BYTES} byte safety cap"
            ),
            "path": abs_path,
            "size_bytes": size_bytes,
            "too_large": True,
        }

    def _open_loaded(path: str):
        # Load pixel data inside the worker: PIL defers decoding until first
        # access, so returning a merely-opened image would leave the blocking
        # decode on the main thread (#502).
        im = Image.open(path)
        try:
            im.load()
        except Exception:
            pass
        return im

    try:
        img, timed_out = _run_bounded(
            lambda: _open_loaded(abs_path), deadline - time.monotonic()
        )
    except _SandboxBusy:
        return _image_busy_result(abs_path, 0, 0)
    except Exception as e:
        return {"success": False, "error": f"Could not open image: {e}", "path": abs_path}
    if timed_out or img is None:
        return _image_timeout_result(abs_path, timeout_seconds, 0, 0)
    try:
        width, height = img.size
        fmt = getattr(img, "format", "") or ""
        mode = getattr(img, "mode", "") or ""

        if width <= 0 or height <= 0 or width * height > _HARD_PIXELS:
            return {
                "success": False,
                "error": f"Image dimensions {width}x{height} exceed the {_HARD_PIXELS} pixel safety cap",
                "path": abs_path,
                "width": width,
                "height": height,
            }

        truncated = False
        exif: list[dict] = []
        if max_exif > 0:
            # Issue #502: EXIF parsing walks the full IFD tree — bound it
            # like the thumbnail instead of running it on the main thread.
            def _read_exif():
                out = []
                exif_obj = img.getexif()
                for idx, (tag, raw) in enumerate(exif_obj.items()):
                    if idx >= max_exif:
                        break
                    value = _sanitize_text(raw)
                    if value:
                        out.append({"tag": str(tag), "value": value})
                return out, len(exif_obj) > max_exif

            try:
                exif, timed_out = _run_bounded(
                    _read_exif, deadline - time.monotonic()
                )
            except _SandboxBusy:
                return _image_busy_result(abs_path, width, height)
            except Exception:
                exif, timed_out = ([], False), False
            if timed_out:
                return _image_timeout_result(abs_path, timeout_seconds, width, height)
            exif, exif_truncated = exif
            truncated = bool(exif_truncated)

        thumbnail = ""
        thumb_w = 0
        thumb_h = 0
        if include_thumbnail:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _image_timeout_result(abs_path, timeout_seconds, width, height)
            try:
                # grayscale/resize/getdata are a single unbounded call;
                # check the deadline *around* it, not just before it (#154).
                rendered, timed_out = _run_bounded(
                    lambda: _ascii_thumbnail(img, thumbnail_width, max_chars),
                    remaining,
                )
            except _SandboxBusy:
                return _image_busy_result(abs_path, width, height)
            except Exception:
                rendered, timed_out = ("", 0, 0, True), False
            if timed_out:
                return _image_timeout_result(abs_path, timeout_seconds, width, height)
            thumbnail, thumb_w, thumb_h, t_trunc = rendered
            truncated = truncated or t_trunc
    except Exception as e:
        return {"success": False, "error": f"Could not describe image: {e}", "path": abs_path}

    try:
        img.close()
    except Exception:
        pass

    text = thumbnail
    clipped, t_clip, _ = truncate_text(text, max_chars=max_chars)
    if t_clip:
        truncated = True
        text = clipped

    result = {
        "success": True,
        "path": abs_path,
        "format": fmt,
        "width": width,
        "height": height,
        "mode": mode,
        "size_bytes": size_bytes,
        "exif": exif,
        "thumbnail": text,
        "chars": len(text),
        "truncated": truncated,
        "thumbnail_width": thumb_w,
        "thumbnail_height": thumb_h,
        "past_action_summary": mark_truncated(
            f"Described {os.path.basename(abs_path)} {width}x{height} {fmt} "
            f"({len(exif)} EXIF, {format_size(size_bytes)})", truncated
        ),
    }
    return result


def generate_image_describe_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    agent = params.get("agent_id") or ""
    requested = params.get("filePath", "")
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if requested:
        # Issue #473: per-line width bound with a visible marker.
        request_lines.append(f"  Requested file: {truncate_text(str(requested), max_chars=200, marker='...')[0]}")
    request_lines.append(f"  Thumbnail width: {params.get('thumbnailWidth', _DEFAULT_THUMB_W)}")

    def success_lines(res: dict):
        lines = [
            f"  File: {res.get('path', requested)}",
            f"  Format: {res.get('format', '?')}  Mode: {res.get('mode', '?')}",
            f"  Dimensions: {res.get('width', '?')}x{res.get('height', '?')}",
            f"  Size: {format_size(res.get('size_bytes', 0))}",
            f"  EXIF entries: {len(res.get('exif', []))}",
        ]
        if res.get("truncated"):
            lines.append("  Note: output truncated to stay tab-sized")
        exif = res.get("exif", [])
        if exif:
            lines.append("")
            lines.append("  EXIF:")
            for entry in exif[:8]:
                lines.append(f"    {entry['tag']}: {entry['value']}")
            if len(exif) > 8:
                lines.append(f"    ... {len(exif) - 8} more")
        thumb = res.get("thumbnail", "")
        lines.append("")
        if thumb:
            lines.append(f"  Thumbnail ({res.get('thumbnail_width', '?')}x{res.get('thumbnail_height', '?')}):")
            for line in thumb.splitlines()[:_PREVIEW_ROWS]:
                lines.append(f"  {line}")
        else:
            lines.append("  Thumbnail: (none)")
        return lines

    text = build_interface(
        "image_describe",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"filePath": "/path/to/image.png"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class ImageDescribeHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_image_describe_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_image_describe(
            params.get("filePath", ""),
            include_thumbnail=bool(params.get("includeThumbnail", True)),
            thumbnail_width=params.get("thumbnailWidth", _DEFAULT_THUMB_W),
            max_exif=params.get("maxExif", _DEFAULT_MAX_EXIF),
            max_chars=params.get("maxChars", _DEFAULT_MAX_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=params.get("agent_id"),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "image_describe",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "Described image"
        return f"image_describe failed: {result.get('error', 'unknown error')}"
