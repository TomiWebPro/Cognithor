MANIFEST = {
    "app_id": "local_tools",
    "name": "Local Tools",
    "description": (
        "Uses programs that already run on this computer. `list` shows which "
        "ones answer and what they can do; `draw` makes pictures with ComfyUI "
        "or Stable Diffusion WebUI (Forge); `collect` fetches a picture that "
        "took longer; `speak` reads a text aloud into a sound file with Kokoro "
        "or Speaches. Only fixed local addresses are asked, nothing leaves the "
        "computer, and files are written only inside the allowed folders."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "🌟",
    "parameters": [
        {
            "name": "action",
            "type": "string",
            "description": "One of: list (default), draw, collect, speak",
            "required": False,
            "default": "list",
            "enum": ["list", "draw", "collect", "speak"],
        },
        {
            "name": "service",
            "type": "string",
            "description": "Which program to use, by its id from list. Left out, the first suitable one is used",
            "required": False,
            "default": "",
        },
        {"name": "prompt", "type": "string", "description": "draw: what the picture shows", "required": False, "default": ""},
        {"name": "negative", "type": "string", "description": "draw: what it should not show", "required": False, "default": ""},
        {"name": "model", "type": "string", "description": "draw: a model from list; speak: a voice model", "required": False, "default": ""},
        {"name": "width", "type": "integer", "description": "draw: width in pixels (256-2048)", "required": False, "default": 1024},
        {"name": "height", "type": "integer", "description": "draw: height in pixels (256-2048)", "required": False, "default": 1024},
        {"name": "steps", "type": "integer", "description": "draw: steps (1-60); left out, it suits the model", "required": False, "default": 0},
        {"name": "seed", "type": "integer", "description": "draw: the same seed gives the same picture; 0 picks one", "required": False, "default": 0},
        {"name": "job", "type": "string", "description": "collect: the job that draw returned", "required": False, "default": ""},
        {"name": "text", "type": "string", "description": "speak: the text to read aloud (4000 characters at most)", "required": False, "default": ""},
        {"name": "voice", "type": "string", "description": "speak: a voice from list", "required": False, "default": ""},
        {
            "name": "folder",
            "type": "string",
            "description": "Where the files go (inside an allowed folder). Left out, the agent's own scratch folder",
            "required": False,
            "default": "",
        },
        {
            "name": "wait_seconds",
            "type": "integer",
            "description": "How long to wait for the result (5-300)",
            "required": False,
            "default": 120,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when it worked", "required": True},
        {"name": "action", "type": "string", "description": "What was done", "required": False},
        {"name": "service", "type": "string", "description": "The program that was used", "required": False},
        {"name": "services", "type": "list", "description": "list: programs that answer, with their models and tasks", "required": False},
        {"name": "files", "type": "list", "description": "Paths of the files that were written", "required": False},
        {"name": "job", "type": "string", "description": "Set while the picture is not ready; use it with collect", "required": False},
        {"name": "model", "type": "string", "description": "The model that was used", "required": False},
        {"name": "seed", "type": "integer", "description": "The seed that was used", "required": False},
        {"name": "error", "type": "string", "description": "Error message when unsuccessful", "required": False},
    ],
    "config_schema": [
        {
            "name": "comfyui_workflow",
            "type": "string",
            "label": "ComfyUI Workflow",
            "description": (
                "Path of a workflow saved with 'Export (API)' in ComfyUI, for "
                "models that are not a single checkpoint (such as FLUX or Krea). "
                "%prompt%, %negative%, %width%, %height%, %steps% and %seed% in "
                "it are filled in."
            ),
            "required": False,
            "default": "",
        },
    ],
    "timeout_seconds": 300,
}
