MANIFEST = {
    "app_id": "image_describe",
    "name": "Image Describe",
    "description": (
        "Describe a local image into a compact, tab-readable form: format, "
        "dimensions, colour mode, sanitised EXIF metadata and a tiny ASCII "
        "luminance thumbnail rendered as plain text. No vision model is used "
        "(full VLM later); all binary data is reduced to tab-safe text and "
        "capped (pixels/chars/entries/seconds)."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "🖼️",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the local image file (must be inside an allowed root)",
            "required": True,
        },
        {
            "name": "includeThumbnail",
            "type": "boolean",
            "description": "Render a small ASCII luminance thumbnail into the tab",
            "required": False,
            "default": True,
        },
        {
            "name": "thumbnailWidth",
            "type": "integer",
            "description": "Thumbnail width in characters (hard cap 64)",
            "required": False,
            "default": 20,
        },
        {
            "name": "maxExif",
            "type": "integer",
            "description": "Maximum EXIF entries to report (hard cap 100)",
            "required": False,
            "default": 20,
        },
        {
            "name": "maxChars",
            "type": "integer",
            "description": "Max text characters to return (hard cap 20000)",
            "required": False,
            "default": 6000,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for decoding in seconds (hard cap 60)",
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the image was described", "required": True},
        {"name": "path", "type": "string", "description": "Resolved absolute image path", "required": False},
        {"name": "format", "type": "string", "description": "Image format (e.g. PNG, JPEG)", "required": False},
        {"name": "width", "type": "integer", "description": "Image width in pixels", "required": False},
        {"name": "height", "type": "integer", "description": "Image height in pixels", "required": False},
        {"name": "mode", "type": "string", "description": "Pillow colour mode (e.g. RGB)", "required": False},
        {"name": "size_bytes", "type": "integer", "description": "Image file size in bytes", "required": False},
        {"name": "exif", "type": "array", "description": "List of {tag, value} EXIF entries (sanitised text)", "required": False},
        {"name": "thumbnail", "type": "string", "description": "ASCII luminance thumbnail as plain text", "required": False},
        {"name": "chars", "type": "integer", "description": "Characters of thumbnail text returned", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether output was truncated", "required": False},
        {"name": "error", "type": "string", "description": "Error message when description failed", "required": False},
    ],
    "config_schema": [
        {
            "name": "fs_allow_roots",
            "type": "string",
            "label": "Allowed FS Roots",
            "description": "Comma-separated extra directories image_describe may read (default: workspace + temp).",
            "required": False,
            "default": "",
        },
    ],
}
