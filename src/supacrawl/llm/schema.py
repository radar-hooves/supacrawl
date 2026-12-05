"""The caller's JSON schema: checked before use, and the yardstick a model's reply is validated against."""

from typing import Any

from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from supacrawl.exceptions import ValidationError

MAX_REPORTED_ERRORS = 5
# A message can quote the offending value, which may be the whole reply.
MAX_ERROR_CHARS = 200


def schema_validator(schema: Any) -> Any:
    """A validator for ``schema``; refuses one that is not valid JSON Schema or does not describe an object."""
    if not isinstance(schema, dict):
        raise ValidationError("schema must be a JSON object", field="schema", value=schema)
    if schema.get("type", "object") != "object":
        raise ValidationError(
            f'schema root must be an object (type "object"), got type {schema["type"]!r}',
            field="schema",
        )
    validator_class = validator_for(schema)
    try:
        validator_class.check_schema(schema)
    except SchemaError as e:
        raise ValidationError(f"schema is not valid JSON Schema: {e.message}", field="schema") from e
    return validator_class(schema)


def allow_null(schema: dict[str, Any]) -> dict[str, Any]:
    """``schema`` with every property also accepting null: the model's way to say the page does not show it."""
    out = dict(schema)
    if isinstance(out.get("properties"), dict):
        out["properties"] = {
            n: _nullable(allow_null(p)) if isinstance(p, dict) else p for n, p in out["properties"].items()
        }
    if isinstance(out.get("items"), dict):
        out["items"] = allow_null(out["items"])
    return out


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    kind = schema.get("type")
    if isinstance(kind, str) and kind != "null":
        schema = {**schema, "type": [kind, "null"]}
    elif isinstance(kind, list) and "null" not in kind:
        schema = {**schema, "type": [*kind, "null"]}
    if "enum" in schema and None not in schema["enum"]:
        schema = {**schema, "enum": [*schema["enum"], None]}
    return schema


def schema_errors(validator: Any, data: Any) -> list[str]:
    """Each way ``data`` breaks the schema, as ``<json path>: <message>``; the root must be an object."""
    if not isinstance(data, dict):
        return [f"$: the reply is a {type(data).__name__}, not a JSON object"]
    errors = sorted(validator.iter_errors(data), key=lambda e: e.json_path)
    return [f"{e.json_path}: {e.message[:MAX_ERROR_CHARS]}" for e in errors[:MAX_REPORTED_ERRORS]]
