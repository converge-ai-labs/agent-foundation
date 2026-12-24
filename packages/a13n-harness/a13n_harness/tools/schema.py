"""Model-facing JSON Schema for Harness function tools."""

from __future__ import annotations

from copy import deepcopy

from pydantic.json_schema import JsonSchemaMode, JsonSchemaValue
from pydantic_ai.tools import GenerateToolJsonSchema
from pydantic_core import CoreSchema


class HarnessToolJsonSchema(GenerateToolJsonSchema):
    """Publish the tags that Pydantic requires to select a union variant."""

    def generate(self, schema: CoreSchema, mode: JsonSchemaMode = "validation") -> JsonSchemaValue:
        result = super().generate(schema, mode)
        _require_union_tags(result, self.ref_template)
        return result


def _require_union_tags(root: JsonSchemaValue, ref_template: str) -> None:
    definitions = root.get("$defs", {})
    keys_by_ref = {ref_template.format(model=key): key for key in definitions}
    # The same definition can have different requirements at different use sites.
    uses: dict[str, dict[frozenset[str], list[tuple[JsonSchemaValue, str]]]] = {}
    pending: list[tuple[str, frozenset[str]]] = []

    def record_reference(schema: JsonSchemaValue, slot: str, tags: frozenset[str]) -> None:
        value = schema.get(slot)
        if isinstance(value, str) and value in keys_by_ref:
            key = keys_by_ref[value]
            groups = uses.setdefault(key, {})
            if tags not in groups:
                groups[tags] = []
                pending.append((key, tags))
            groups[tags].append((schema, slot))

    def visit(schema: object, tags: frozenset[str] = frozenset()) -> None:
        if not isinstance(schema, dict):
            return
        record_reference(schema, "$ref", tags)
        properties = schema.get("properties", {})
        for tag in sorted(tags & properties.keys()):
            required = schema.setdefault("required", [])
            if tag not in required:
                required.append(tag)
            properties[tag].pop("default", None)

        discriminator = schema.get("discriminator")
        if isinstance(discriminator, dict) and isinstance(name := discriminator.get("propertyName"), str):
            tags = tags | {name}
            mapping = discriminator.get("mapping", {})
            for tag, target in mapping.items():
                if isinstance(target, dict):
                    visit(target, tags)
                else:
                    record_reference(mapping, tag, tags)

        # Alternatives describe the same value, so nested union choices inherit outer tags.
        for keyword in ("oneOf", "anyOf", "allOf"):
            for child in schema.get(keyword, ()):
                visit(child, tags)
        # Descend through subschemas, not through examples or default values.
        for keyword in ("properties", "patternProperties", "dependentSchemas"):
            for child in schema.get(keyword, {}).values():
                visit(child)
        for keyword in ("items", "additionalProperties", "contains", "not", "if", "then", "else", "propertyNames"):
            visit(schema.get(keyword))
        for child in schema.get("prefixItems", ()):
            visit(child)

    visit(root)
    variants: dict[str, dict[frozenset[str], JsonSchemaValue]] = {}
    while pending:
        key, tags = pending.pop()
        variant = deepcopy(definitions[key])
        variants.setdefault(key, {})[tags] = variant
        visit(variant, tags)

    for key, group in variants.items():
        if len(group) == 1:
            definitions[key] = next(iter(group.values()))
            continue
        if frozenset() not in group:
            del definitions[key]
        for tags, variant in group.items():
            if not tags:
                definitions[key] = variant
                continue
            variant_key = f"{key}__tagged"
            while variant_key in definitions:
                variant_key += "_"
            definitions[variant_key] = variant
            ref = ref_template.format(model=variant_key)
            for schema, slot in uses[key][tags]:
                schema[slot] = ref
