"""Immutable tool definitions with their historical JSON-compatible views."""

from dataclasses import dataclass
from typing import Any, Never

from .models import Wire


class FrozenList(list[Any]):
    """A JSON array constant with ordinary list equality."""

    def reject_change(self, *unused_args: object, **unused_kwargs: object) -> Never:
        """Prevent accidental mutation of the advertised schema."""
        raise TypeError("tool schema is immutable")

    __setitem__ = __delitem__ = __iadd__ = __imul__ = reject_change
    append = clear = extend = insert = pop = remove = reverse = sort = reject_change


class FrozenDict(dict[str, Any]):
    """A JSON object constant that remains serializable by the standard encoder."""

    def reject_change(self, *unused_args: object, **unused_kwargs: object) -> Never:
        """Prevent accidental mutation of the advertised schema."""
        raise TypeError("tool schema is immutable")

    __setitem__ = __delitem__ = __ior__ = reject_change
    clear = pop = popitem = setdefault = update = reject_change


def freeze(value: object) -> object:
    """Recursively freeze a JSON schema value without changing its JSON representation."""
    if isinstance(value, dict):
        return FrozenDict((key, freeze(item)) for key, item in value.items())
    if isinstance(value, list):
        return FrozenList(freeze(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """One advertised MCP tool with immutable schema and annotations."""

    name: str
    description: str
    input_schema: FrozenDict
    annotations: FrozenDict


def definition(record: Wire) -> ToolDefinition:
    """Construct the typed definition from its literal wire record."""
    return ToolDefinition(
        record["name"],
        record["description"],
        FrozenDict((key, freeze(value)) for key, value in record["inputSchema"].items()),
        FrozenDict((key, freeze(value)) for key, value in record["annotations"].items()),
    )


def wire(tool: ToolDefinition) -> FrozenDict:
    """Expose the definition in the historical order and field names."""
    return FrozenDict(
        {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
            "annotations": tool.annotations,
        }
    )
