"""Schema for the optional x-knowledge manifest extension."""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict


class KnowledgeCatalog(TypedDict):
    engine: Literal["sqlite", "duckdb"]
    path: str
    tables: list[str]
    hidden_columns: NotRequired[list[str]]


class KnowledgeDeclaration(TypedDict, total=False):
    writes: list[str]
    catalog: KnowledgeCatalog
    events: list[str]


def _name(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip() and "\0" not in value


def validate_knowledge(value: object) -> list[str]:
    """Return field errors without resolving or opening the declared database."""
    prefix = "x-knowledge"
    if not isinstance(value, dict):
        return [f"{prefix} must be an object"]
    errors = [f"{prefix}.{key} is unknown" for key in sorted(value.keys() - KnowledgeDeclaration.__annotations__)]
    for key in ("writes", "events"):
        if key in value and not _names(value[key]):
            errors.append(f"{prefix}.{key} must be an array of non-empty strings")
    if "catalog" not in value:
        return errors

    catalog = value["catalog"]
    prefix += ".catalog"
    if not isinstance(catalog, dict):
        return [*errors, f"{prefix} must be an object"]
    errors.extend(f"{prefix}.{key} is unknown" for key in sorted(catalog.keys() - KnowledgeCatalog.__annotations__))
    if catalog.get("engine") not in ("sqlite", "duckdb"):
        errors.append(f"{prefix}.engine must be sqlite or duckdb")
    if not _name(catalog.get("path")):
        errors.append(f"{prefix}.path must be a non-empty path string")
    if not _names(catalog.get("tables")):
        errors.append(f"{prefix}.tables must be an array of non-empty strings")
    if "hidden_columns" in catalog:
        columns = catalog["hidden_columns"]
        if not _names(columns) or not all("." in item and all(map(_name, item.split("."))) for item in columns):
            errors.append(f"{prefix}.hidden_columns must be an array of table.column names")
    return errors


def _names(value: object) -> bool:
    return isinstance(value, list) and all(map(_name, value))
