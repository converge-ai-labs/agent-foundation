"""Export Service contracts and bundled Skill schemas without opening process resources."""

import argparse
import json
import os
from collections import Counter
from importlib import import_module
from pathlib import Path

from a13n_service.app import build_app
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.platform import PLATFORM_GROUPS
from a13n_service.platform_tools import validate_catalog
from a13n_service.resources.agents.configuration_tools import configuration_tools
from a13n_service.resources.agents.schemas import AgentConfig
from a13n_service.runs.realtime import frames_schema as realtime_frames_schema
from a13n_service.runs.stream import frames_schema
from a13n_service.runs.thread_stream import frames_schema as thread_frames_schema

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "proto/a13n-service"
SKILL_SCHEMA = ROOT / "packages/a13n-service/a13n_service/builtin_skills/platform-operations/schemas/agent-config.json"
COMPOSER_TOOLS = ROOT / "frontend/apps/a13n-console/src/service-client/composer-tools.json"
PLATFORM_TOOLS = ROOT / "packages/a13n-service/a13n_service/infra/platform_tools.json"


def platform_tools(distribution: Distribution = OSS) -> list[dict]:
    """Internal contracts come only from explicit platform tool definitions."""
    definitions = tuple(tool for contribution in distribution.platform_tools for tool in contribution())
    validate_catalog(definitions)
    return sorted(
        [
            {"key": tool.name, "group": tool.group, "effect": tool.effect, "summary": tool.description}
            for tool in definitions
        ],
        key=lambda tool: (PLATFORM_GROUPS.index(tool["group"]), tool["key"]),
    )


def documents(distribution: Distribution = OSS) -> dict[Path, object]:
    openapi = build_app(distribution=distribution, apps=()).openapi()
    return {
        TARGET / "openapi.json": openapi,
        TARGET / "session-stream.schema.json": frames_schema(),
        TARGET / "thread-stream.schema.json": thread_frames_schema(),
        TARGET / "realtime-stream.schema.json": realtime_frames_schema(),
        PLATFORM_TOOLS: platform_tools(distribution),
        COMPOSER_TOOLS: {tool.name: tool.parameters_json_schema for tool in configuration_tools()},
    }


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        duplicates = sorted(key for key, count in Counter(key for key, _ in pairs).items() if count > 1)
        raise ValueError(f"duplicate keys: {', '.join(duplicates)}")
    return result


def validate_overlay(openapi: dict, overlay: object) -> None:
    """Keep the authored SDK names and exclusions aligned with the exported OSS contract."""
    if not isinstance(overlay, dict):
        raise ValueError("overlay must be an object")
    operations, excluded, merges = (overlay.get(section) for section in ("operations", "excluded", "schema_merges"))
    if not isinstance(operations, dict) or not isinstance(excluded, dict) or not isinstance(merges, dict):
        raise ValueError("operations, excluded and schema_merges must be objects")
    wire = {}
    for path, methods in openapi["paths"].items():
        for method, operation in methods.items():
            name = operation["operationId"]
            if name in wire:
                raise ValueError(f"duplicate OpenAPI operationId: {name}")
            wire[name] = method.upper(), path, operation
    errors: list[str] = []
    ids = operations.keys() | excluded.keys()
    for description, invalid_ids in (
        ("missing operations", wire.keys() - ids),
        ("unknown operations", ids - wire.keys()),
        ("both included and excluded", operations.keys() & excluded.keys()),
    ):
        if invalid_ids:
            errors.append(f"{description}: {', '.join(sorted(invalid_ids))}")
    seen: dict[tuple[tuple[str, ...], str], str] = {}
    for name in sorted(ids & wire.keys()):
        row = operations.get(name) if name in operations else excluded[name]
        method, path, operation = wire[name]
        if not isinstance(row, dict) or (row.get("method"), row.get("path")) != (method, path):
            errors.append(f"{name}: expected {method} {path}")
            continue
        if name not in operations:
            if not row.get("exclude_reason"):
                errors.append(f"{name}: missing exclusion reason")
            continue
        node, member = row.get("node"), row.get("sdk_method")
        if not isinstance(node, list) or any(not isinstance(part, str) or not part for part in node):
            errors.append(f"{name}: invalid resource scope")
        elif not isinstance(member, str) or not member.isidentifier():
            errors.append(f"{name}: invalid SDK method name")
        else:
            scope = (tuple(node), member)
            if previous := seen.get(scope):
                errors.append(f"{name}: SDK method {member!r} collides with {previous} at {'/'.join(node) or '/'}")
            seen[scope] = name
        parameters = {(p["in"], p["name"].lower()) for p in operation.get("parameters", ())}
        for part in node if isinstance(node, list) else ():
            if (
                isinstance(part, str)
                and part.startswith("{")
                and ("path", part.removeprefix("{").removesuffix("}")) not in parameters
            ):
                errors.append(f"{name}: {part} is not a path parameter")
        query = {parameter for location, parameter in parameters if location == "query"}
        pagination = (
            "hybrid"
            if {"cursor", "offset"} <= query
            else "cursor"
            if "cursor" in query
            else "ordinal"
            if {"before", "after", "limit"} <= query
            else "none"
        )
        keyed = ("header", "idempotency-key") in parameters
        conditional = operation.get("x-a13n-if-match")
        expected = {
            "success_statuses": sorted(int(status) for status in operation["responses"] if status.startswith("2")),
            "if_match": "none" if conditional is None else "required" if conditional["required"] else "conditional",
            "idempotency_key": keyed,
            "workspace_scoped": ("header", "x-workspace-id") in parameters,
            "pagination": pagination,
            "retry": (
                "safe_read"
                if method in {"GET", "HEAD"} and operation.get("x-a13n-retry") != "none"
                else "idempotent_keyed_post"
                if keyed
                else "safe_repeat_post"
                if operation.get("x-a13n-safe-repeat")
                else "none"
            ),
        }
        for field, value in expected.items():
            if row.get(field) != value:
                errors.append(f"{name}: {field} must be {value!r}")
    for field, names in (
        ("top_level_methods", {member for node, member in seen if not node}),
        ("top_level_resources", {node[0] for node, _ in seen if node}),
    ):
        if overlay.get(field) != sorted(names):
            errors.append(f"{field} must match the top-level SDK names in operations")
    schemas = openapi["components"]["schemas"]
    for name, merge in sorted(merges.items()):
        input_name, output_name = f"{name}-Input", f"{name}-Output"
        if merge != {"input": input_name, "output": output_name} or not {input_name, output_name} <= schemas.keys():
            errors.append(f"{name}: merge must name existing {input_name} and {output_name} schemas")
        elif set(schemas[input_name].get("properties", {})) != set(schemas[output_name].get("properties", {})):
            errors.append(f"{name}: merged schemas must expose the same fields")
    if errors:
        raise ValueError("; ".join(errors))


def load_distribution(reference: str) -> Distribution:
    """Load the explicitly selected artifact descriptor, never scan installed packages."""
    module, separator, attribute = reference.partition(":")
    if not separator or not module or not attribute:
        raise ValueError("Distribution must be module:attribute")
    value = getattr(import_module(module), attribute)
    if callable(value):
        value = value()
    if not isinstance(value, Distribution):
        raise TypeError("Distribution reference must name a Distribution or its zero-argument factory")
    return value


def check_documents(outputs: dict, *, validate_sdk_overlay: bool) -> None:
    """Check generated documents and their SDK overlay without rebuilding the application."""
    if validate_sdk_overlay:
        overlay_path = TARGET / "sdk-overlay.json"
        try:
            overlay = json.loads(overlay_path.read_text(), object_pairs_hook=_unique_object)
            validate_overlay(outputs[TARGET / "openapi.json"], overlay)
        except (OSError, ValueError) as error:
            raise ValueError(f"Service SDK overlay is invalid ({overlay_path}): {error}") from error
    changed = []
    for target, schema in outputs.items():
        try:
            current = json.loads(target.read_text())
        except (OSError, ValueError):
            current = None
        if current != schema:
            changed.append(str(target))
    if changed:
        raise ValueError(f"Service contract changed: {', '.join(changed)}. Run make service-contract-generate.")


def write_documents(outputs: dict[Path, object]) -> None:
    for target, schema in outputs.items():
        content = (json.dumps(schema, indent=2, sort_keys=True) + "\n").encode("utf-8")
        if target.is_file() and target.read_bytes() == content:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--clean-env", action="store_true", help="Ignore ambient A13N_* runtime settings")
    parser.add_argument("--skills-only", action="store_true", help="Prepare only release-bundled Skill schemas")
    parser.add_argument(
        "--distribution",
        default="a13n_service.distribution:OSS",
        help="Fixed artifact Distribution as module:attribute or zero-argument factory",
    )
    args = parser.parse_args()
    if args.clean_env:
        for key in tuple(os.environ):
            if key.startswith("A13N_"):
                del os.environ[key]
    distribution = load_distribution(args.distribution)
    outputs = {} if args.skills_only else documents(distribution)
    outputs[SKILL_SCHEMA] = AgentConfig.model_json_schema()
    if args.check:
        try:
            check_documents(outputs, validate_sdk_overlay=not args.skills_only and distribution is OSS)
        except ValueError as error:
            parser.exit(1, f"{error}\n")
    else:
        write_documents(outputs)


if __name__ == "__main__":
    main()
