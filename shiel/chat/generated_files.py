"""Create text deliverables for Chat and store them in the account's file library.

The model supplies a filename and UTF-8 content. Only recognized text extensions are
accepted; the original bytes and a text preview are stored under the account owner.
"""
from shiel.chat import media

MAX_CONTENT_BYTES = 1024 * 1024
TOOL = {"type": "function", "function": {
    "name": "create_file",
    "description": "Create a downloadable text file for the user. Use for requested Markdown, HTML, CSV, JSON, source code or other text files. The file appears in the chat automatically. This cannot create PDF or Word files.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Filename with a text extension, for example report.md or page.html."},
        "content": {"type": "string", "description": "Complete text content of the file."},
    }, "required": ["name", "content"]},
}}


def create(store, owner, args):
    name, content = args.get("name"), args.get("content")
    if not isinstance(name, str) or not isinstance(content, str):
        return "Error: provide a filename and text content.", {"ok": False, "error": "Provide a filename and text content."}
    # Do not allow paths, control characters, or unsupported binary formats.
    name = name.strip()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if (not name or len(name) > 200 or name in (".", "..") or "/" in name or "\\" in name
            or any(ord(c) < 32 or ord(c) == 127 for c in name) or ext not in media.TEXT_EXT):
        return "Error: use a filename with a supported text extension.", {"ok": False, "error": "Use a filename with a supported text extension."}
    data = content.encode("utf-8")
    if len(data) > MAX_CONTENT_BYTES or "\x00" in content:
        return "Error: file must be text and at most 1 MB.", {"ok": False, "error": "File must be text and at most 1 MB."}
    info = store.save_file(owner, name, "text/plain", "document", data, text=content)
    return f"Created {name}. A download card is shown in the chat.", {"ok": True, "summary": name, "file": {k: info[k] for k in ("id", "name", "size")}}
