"""A ``multipart/form-data`` body as a dict: its fields by name and its files under ``files``."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote


def read_form(content_type: str, raw: bytes) -> dict[str, Any]:
    """``{field: text, …, files: [{field, name, type, data}]}``. A field that comes twice keeps its first value; an empty
    file field (nothing chosen) is left out."""
    found = re.search(r'boundary="?([^";]+)"?', content_type, re.IGNORECASE)
    out: dict[str, Any] = {"files": []}
    if not found:
        return out
    mark = b"--" + found.group(1).strip().encode("latin-1", "replace")
    for part in (b"\r\n" + raw).split(b"\r\n" + mark)[1:]:
        if part.startswith(b"--"):
            break
        head, sep, body = part.removeprefix(b"\r\n").partition(b"\r\n\r\n")
        if not sep:
            continue
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in head.decode("utf-8", "replace").split("\r\n"))}
        says = headers.get("content-disposition", "")
        name = _param(says, "name")
        if re.search(r"\bfilename\*?=", says):
            file_name = _param(says, "filename")
            if body or file_name:
                out["files"].append({"field": name, "name": file_name, "type": headers.get("content-type", ""), "data": body})
        elif name and name != "files":
            out.setdefault(name, body.decode("utf-8", "replace"))
    return out


def _param(header: str, name: str) -> str:
    wide = re.search(rf"\b{name}\*=(?:utf-8|UTF-8)?''([^;]+)", header)
    if wide:
        return unquote(wide.group(1))
    plain = re.search(rf'\b{name}="((?:[^"\\]|\\.)*)"', header) or re.search(rf"\b{name}=([^;\s]+)", header)
    return re.sub(r'%22|\\"', '"', plain.group(1)) if plain else ""


__all__ = ["read_form"]
