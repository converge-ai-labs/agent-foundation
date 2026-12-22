"""Read-only views of a prepared tool input schema for describe_tool."""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from typing import Any
from urllib.parse import quote

type Schema = dict[str, Any]


def json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def schema_nodes(schema: Schema) -> Iterator[Schema]:
    """Visit physical schema nodes once, skipping defaults, examples and literal values."""
    pending = [schema]
    while pending:
        node = pending.pop()
        yield node
        for key in ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas"):
            children = node.get(key)
            if isinstance(children, dict):
                pending.extend(child for child in children.values() if isinstance(child, dict))
        for key in (
            "items",
            "additionalItems",
            "additionalProperties",
            "contains",
            "propertyNames",
            "unevaluatedItems",
            "unevaluatedProperties",
            "not",
            "if",
            "then",
            "else",
            "allOf",
            "anyOf",
            "oneOf",
            "prefixItems",
        ):
            child = node.get(key)
            if isinstance(child, dict):
                pending.append(child)
            elif isinstance(child, list):
                pending.extend(item for item in child if isinstance(item, dict))


def _segment(key: str) -> str:
    return quote(key, safe="").replace(".", "%2E")


def _field(path: str, key: str) -> str:
    return f"{path}.{_segment(key)}" if path else _segment(key)


def _mapping(value: Any) -> Schema:
    return value if isinstance(value, dict) else {}


def _choices(node: Schema) -> list[Schema]:
    branches = node.get("oneOf") or node.get("anyOf")
    return [v for v in branches if isinstance(v, dict)] if isinstance(branches, list) else []


def _scalar(node: Schema, kind: str) -> str:
    if "const" in node:
        kind = json.dumps(node["const"], ensure_ascii=False)
    elif "enum" in node:
        kind = json.dumps(node["enum"], ensure_ascii=False, separators=(",", ":"))
    for low, high, label in (
        ("minimum", "maximum", ""),
        ("minLength", "maxLength", " chars"),
        ("minItems", "maxItems", " items"),
    ):
        if low in node or high in node:
            kind += f" {node.get(low, '')}..{node.get(high, '')}{label}"
    if "format" in node:
        kind += f" ({node['format']})"
    if "pattern" in node:
        kind += f" /{node['pattern']}/"
    return kind


class SchemaView:
    """Follow local references only. Paths identify input fields, never arbitrary JSON keys."""

    def __init__(self, schema: Schema):
        self.root = schema
        self.refs = {
            f"#/{container}/{key.replace('~', '~0').replace('/', '~1')}": (container, key, value)
            for container in ("$defs", "definitions")
            for key, value in _mapping(schema.get(container)).items()
            if isinstance(value, dict)
        }

    def fragment(self, selected: Schema) -> Schema:
        """Keep the original field including nullability and only its transitive definitions."""
        result = deepcopy(selected)
        pending = [selected]
        seen: set[str] = set()
        while pending:
            for node in schema_nodes(pending.pop()):
                ref = node.get("$ref")
                if not isinstance(ref, str) or ref in seen:
                    continue
                if ref not in self.refs:
                    raise ValueError("unresolved reference")
                seen.add(ref)
                container, key, target = self.refs[ref]
                result.setdefault(container, {})[key] = deepcopy(target)
                pending.append(target)
        return result

    def _resolve(self, node: Schema) -> tuple[Schema, bool]:
        seen: set[str] = set()
        nullable = False
        while True:
            ref = node.get("$ref")
            if isinstance(ref, str) and ref in self.refs and ref not in seen:
                seen.add(ref)
                node = self.refs[ref][2]
                continue
            choices = _choices(node)
            values = [v for v in choices if v.get("type") != "null"]
            nullable |= len(values) < len(choices)
            if len(values) != 1:
                return node, nullable
            node = values[0]

    def _variants(self, node: Schema, path: str) -> Iterator[tuple[str, Schema]]:
        discriminator = _mapping(node.get("discriminator"))
        tags = {v: k for k, v in _mapping(discriminator.get("mapping")).items() if isinstance(v, str)}
        options = [(i, v) for i, v in enumerate(_choices(node)) if v.get("type") != "null"]
        # Some unions accept an omitted tag on the default branch and lack a discriminator.
        properties = [_mapping(self._resolve(v)[0].get("properties")) for _, v in options]
        for key in properties[0] if properties else ():
            values = [_mapping(props.get(key)).get("const") for props in properties]
            if all(isinstance(v, str) for v in values) and len(set(values)) == len(options):
                for (_, option), value in zip(options, values, strict=True):
                    yield f"{path}[{_segment(key)}={_segment(str(value))}]", option
                return
        titles = [self._resolve(v)[0].get("title") for _, v in options]
        named = all(isinstance(v, str) and v and not v.isdigit() for v in titles) and len(set(titles)) == len(options)
        for (index, option), title in zip(options, titles, strict=True):
            tag = tags.get(str(option.get("$ref")))
            if tag is not None and isinstance(discriminator.get("propertyName"), str):
                suffix = f"{_segment(discriminator['propertyName'])}={_segment(tag)}"
            else:
                suffix = _segment(str(title)) if named else str(index)
            yield f"{path}[{suffix}]", option

    def _edges(self, node: Schema, path: str) -> Iterator[tuple[str, Schema]]:
        for name, child in _mapping(node.get("properties")).items():
            if isinstance(child, dict):
                yield _field(path, name), child
        if isinstance(node.get("items"), dict):
            yield path + "[]", node["items"]
        patterns = _mapping(node.get("patternProperties"))
        if len(patterns) == 1 and not isinstance(node.get("additionalProperties"), dict):
            child = next(iter(patterns.values()))
            if isinstance(child, dict):
                yield path + (".*" if path else "*"), child
        if isinstance(node.get("additionalProperties"), dict):
            yield path + (".*" if path else "*"), node["additionalProperties"]
        yield from self._variants(node, path)

    def select(self, path: str | None) -> Schema:
        if path is None:
            return self.root
        current, prefix = self.root, ""
        for _ in range(64):
            node, _ = self._resolve(current)
            for candidate, child in self._edges(node, prefix):
                if candidate == path:
                    return child
                if candidate and path.startswith((candidate + ".", candidate + "[")):
                    current, prefix = child, candidate
                    break
            else:
                break
        raise ValueError("unknown path")

    def _leaf(self, node: Schema, name: str, nullable: bool) -> str | Schema:
        """Keep short scalar constraints inline. Point to element schemas for complex collections."""
        kind = str(node.get("type", "any"))
        suffix = " | null" if nullable else ""
        variants = dict(self._variants(node, name))
        if variants:
            choices = [self._resolve(value)[0] for value in variants.values()]
            if all(v.get("type") in ("integer", "string", "number", "boolean") for v in choices):
                label = " | ".join(_scalar(v, v["type"]) for v in choices)
                if len(label) <= 120:
                    return label + suffix
            return {"variants": list(variants), **({"nullable": True} if nullable else {})}
        label = _scalar(node, kind)
        if kind in ("object", "array"):
            for edge, value in self._edges(node, name):
                element, allows_null = self._resolve(value)
                element_type = str(element.get("type", "any"))
                if kind == "object":
                    label = "map"
                if element_type in ("array", "object") or allows_null or _choices(element) or "$ref" in element:
                    return {"type": label + suffix, "expand": edge}
                label += f" of {_scalar(element, element_type)}"
                break
        if len(label) > 120 or "$ref" in node or "allOf" in node:
            return {"type": kind + suffix, "expand": name}
        return label + suffix

    def overview(self, selected: Schema, path: str, budget: int) -> Schema:
        """Render breadth first. Reserve all sibling fields before adding nested details."""
        root, nullable = self._resolve(selected)
        result: Schema = {"nullable": True} if nullable else {}
        if not root.get("properties"):
            leaf = self._leaf(root, path, nullable)
            return leaf if isinstance(leaf, dict) else {"type": leaf}
        queue: list[tuple[Schema, str, Schema, int]] = [(root, path, result, 0)]
        previews: list[tuple[Schema, list[str]]] = []
        for node, prefix, parent, depth in queue:
            fields: Schema = {}
            required = node.get("required", [])
            pending = []
            hints = []
            for key, raw in node["properties"].items():
                name = _field(prefix, key)
                child, allows_null = self._resolve(_mapping(raw))
                policy = _mapping(raw).get("x-a13n-discovery", child.get("x-a13n-discovery"))
                props = _mapping(child.get("properties"))
                if not props and policy != "collapse":
                    fields[key] = self._leaf(child, name, allows_null)
                    continue
                kind = str(child.get("type", "object" if props else "any"))
                item = {"type": kind + (" | null" if allows_null else ""), "expand": name}
                fields[key] = item
                if props:
                    hints.append((item, list(props)))
                if not props or policy == "collapse" or depth >= 3:
                    continue
                preferred = policy == "expand" or any(
                    _mapping(v).get("x-a13n-discovery") == "expand" for v in props.values()
                )
                size = json_bytes(props)
                if preferred or size <= 512 or (depth == 0 and key in required and len(node["properties"]) <= 3):
                    priority = (not preferred, key not in required, size)
                    pending.append((priority, (child, name, item, depth + 1)))
            previous = parent.copy()
            parent.pop("expand", None)
            if required:
                parent["required"] = required
            parent["fields"] = fields
            if json_bytes(result) > min(4096, budget):
                if not depth:
                    # A wide tool can still be explored by exact field name.
                    if json_bytes(result) > budget:
                        del result["fields"]
                        result["expand"] = [_field(prefix, key) for key in fields]
                    return result
                parent.clear()
                parent.update(previous)
                continue
            queue.extend(value for _, value in sorted(pending, key=lambda pair: pair[0]))
            previews.extend(hints)
        for item, names in previews:
            if "expand" in item:
                item["keys"] = names
                if json_bytes(result) > min(4096, budget):
                    del item["keys"]
        return result
