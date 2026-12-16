"""Validate the small, closed JSON Schema subset used by the MCP tool picker."""

import math
import re
import unicodedata

from tools.registry import ToolError

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z")


def description(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or any(unicodedata.category(c).startswith("C") and c not in "\r\n\t" for c in value)
    ):
        raise ToolError("Tool description is missing, too long or contains invalid characters.")
    return value


def compatible(value, kind):
    if kind == "string":
        return isinstance(value, str) and len(value) <= 4096
    if kind == "boolean":
        return type(value) is bool
    if kind == "integer":
        return type(value) is int and abs(value) < 2**53
    return type(value) in (int, float) and abs(value) < 2**53 and math.isfinite(value)


def checked_schema(schema):
    error = ToolError("Unsupported MCP input schema. Use a flat object with scalar properties.")
    if (
        not isinstance(schema, dict)
        or schema.get("type") != "object"
        or set(schema)
        - {
            "type",
            "title",
            "description",
            "properties",
            "required",
            "additionalProperties",
            "$schema",
        }
    ):
        raise error
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(props, dict) or len(props) > 24 or not isinstance(required, list):
        raise error
    if any(not isinstance(key, str) or key not in props for key in required):
        raise error
    if (
        len(set(required)) != len(required)
        or type(schema.get("additionalProperties", False)) is not bool
    ):
        raise error
    for obj in (schema, *props.values()):
        if not isinstance(obj, dict):
            raise error
        for key in ("title", "description"):
            if key in obj:
                description(obj[key])
    for key, prop in props.items():
        if not NAME.fullmatch(key) or set(prop) - {"type", "description", "title", "enum"}:
            raise error
        kind = prop.get("type")
        if kind not in ("string", "boolean", "integer", "number"):
            raise error
        if "enum" in prop:
            enum = prop["enum"]
            if not isinstance(enum, list) or not 1 <= len(enum) <= 32:
                raise error
            if any(not compatible(value, kind) for value in enum):
                raise error
    return schema


def validate_arguments(schema, args):
    props = schema.get("properties", {})
    if args.keys() - props.keys() or set(schema.get("required", [])) - args.keys():
        raise ToolError("Arguments differ from the discovered MCP schema.")
    for key, value in args.items():
        prop = props[key]
        if not compatible(value, prop["type"]) or ("enum" in prop and value not in prop["enum"]):
            raise ToolError("Argument value differs from the discovered MCP schema.")
