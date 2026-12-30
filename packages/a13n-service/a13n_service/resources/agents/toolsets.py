"""The toolset catalogue, normalized selections of it, and the Harness configuration they select.

The catalogue holds the built-in toolsets and one toolset per platform group, whose tools are its operations.
A stored selection is always complete: normalization materializes every toolset and tool of the catalogue
with its defaults and validates each typed config, so readers never merge defaults again.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import blake2s
from typing import Annotated, Literal, TypedDict, cast

from a13n_harness.capabilities import FILE_TOOL_KEYS, RECORD_TOOL_KEYS, FileToolKey, RecordToolKey
from a13n_harness.capabilities.object_store import ObjectStoreConfiguration
from a13n_harness.capabilities.web import (
    NativeWebFetchOptions,
    NativeWebSearchOptions,
    WebConfiguration,
    WebDownloadConfiguration,
    WebFetchConfiguration,
    WebScrapeConfiguration,
    WebSearchConfiguration,
)
from a13n_harness.environment import DynamicEnvironmentConfiguration
from a13n_harness.environment.configuration import ComputerConfiguration
from a13n_harness.providers.web.domains import DomainRestrictions
from a13n_harness.providers.web.options import MAX_SCRAPE_CONTENT_BYTES
from a13n_harness.tools import ToolIdentity, ToolPermissionMode, ToolPermissions, ToolPermissionSetting, source_tool_id
from a13n_harness.tools.prefix import RESERVED_TOOL_PREFIXES, normalize_prefix_key
from a13n_harness.toolsets.web_contracts import validate_web_backends
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from pydantic_ai.messages import Authority
from pydantic_core import InitErrorDetails

from a13n_service.infra.errors import PublicInputError
from a13n_service.infra.ids import ObjectId
from a13n_service.infra.platform import PLATFORM_TOOLS, PlatformGroup
from a13n_service.infra.schema import model_schema
from a13n_service.providers.registry import WebOperation

PUBLISH_ASSET_TOOL_ID = "service.publish_asset"
COMPUTER_NOTIFY_TOOL_ID = "service.computer_notify"
PLATFORM_SOURCE = "service-platform"

type BuiltinToolsetKey = Literal["files", "shell", "computer", "browser", "web", "memory", "assets", "object_store"]
type ToolsetKey = BuiltinToolsetKey | PlatformGroup
ToolKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
JsonObject = dict[str, JsonValue]
SupportedPermission = Literal["inherit", "allow", "ask", "deny", "review"]
_PERMISSIONS: tuple[SupportedPermission, ...] = ("inherit", "allow", "ask", "deny", "review")


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmptyConfiguration(_Frozen):
    pass


class _WebBackendConfiguration[NativeOptionsT](DomainRestrictions):
    backends: tuple[Literal["native"] | ObjectId, ...] = ()
    native: NativeOptionsT | None = None

    @model_validator(mode="before")
    @classmethod
    def _read_legacy_provider(cls, value: object) -> object:
        if not isinstance(value, Mapping) or "provider_id" not in value:
            return value
        config = dict(value)
        provider_id = config.pop("provider_id")
        if "backends" in config:
            raise ValueError("backends cannot be combined with provider_id")
        return {**config, "backends": () if provider_id is None else (provider_id,)}

    @model_validator(mode="after")
    def _validate_backend_selection(self):
        try:
            validate_web_backends(self.backends, has_native_options=self.native is not None)
        except ValueError as error:
            # This validator supplies only fixed route diagnostics, never provider IDs.
            raise PublicInputError(str(error), "backends") from None
        return self


class SearchConfiguration(_WebBackendConfiguration[NativeWebSearchOptions]):
    max_results: int = Field(default=5, ge=1, le=10)


class ScrapeConfiguration(_WebBackendConfiguration[NativeWebFetchOptions]):
    max_content_bytes: int = Field(default=512 * 1024, ge=1, le=MAX_SCRAPE_CONTENT_BYTES)


class FetchConfiguration(DomainRestrictions):
    max_content_bytes: int = Field(default=256 * 1024, ge=1, le=256 * 1024)


class DownloadConfiguration(DomainRestrictions):
    pass


class ToolSelection(_Frozen):
    enabled: bool = True
    permission: ToolPermissionSetting = "inherit"
    config: JsonObject = Field(default_factory=dict)


class ToolsetSelection(_Frozen):
    enabled: bool = True
    config: JsonObject = Field(default_factory=dict)
    tools: dict[ToolKey, ToolSelection] = Field(default_factory=dict, max_length=64)


class ToolResourceSelector(_Frozen):
    """The resource a tool needs before it can be enabled."""

    kind: Literal["web_provider"]
    operation: WebOperation


class ToolDefinition(_Frozen):
    key: str
    display_name: str
    description: str = ""
    # The tool's permission identity: the key of its rule in the compiled tool permissions.
    execution_id: str
    model_name: str
    default_enabled: bool
    default_permission: ToolPermissionMode
    config_schema: dict[str, JsonValue]
    supported_permissions: tuple[SupportedPermission, ...]
    resource_selector: ToolResourceSelector | None
    # Whether the deployment offers this tool independently of workspace resources.
    deployment_supported: bool


class ToolsetDefinition(_Frozen):
    key: ToolsetKey
    display_name: str
    description: str = ""
    default_enabled: bool
    # Its tools call Service operations with the run's own credential.
    platform: bool = False
    config_schema: dict[str, JsonValue]
    tools: tuple[ToolDefinition, ...]


@dataclass(frozen=True, slots=True)
class _Tool:
    key: str
    display_name: str
    execution_id: str
    model_name: str
    config: type[BaseModel] = EmptyConfiguration
    default_enabled: bool = True
    operation: WebOperation | None = None
    description: str = ""
    # Override the toolset owner for tools implemented by a different host capability.
    source: str | None = None
    # The Harness default an `inherit` selection takes.
    default_permission: ToolPermissionMode = "allow"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            key=self.key,
            display_name=self.display_name,
            description=self.description,
            execution_id=self.execution_id,
            model_name=self.model_name,
            default_enabled=self.default_enabled,
            # A selection starts with `inherit`, which takes this default.
            default_permission=self.default_permission,
            config_schema=model_schema(self.config),
            supported_permissions=_PERMISSIONS,
            resource_selector=None
            if self.operation is None
            else ToolResourceSelector(kind="web_provider", operation=self.operation),
            deployment_supported=True,
        )


@dataclass(frozen=True, slots=True)
class _Toolset:
    key: ToolsetKey
    display_name: str
    default_enabled: bool
    tools: tuple[_Tool, ...]
    description: str = ""
    config: type[BaseModel] = EmptyConfiguration
    platform: bool = False
    # Resource ownership may span several independently discoverable toolsets.
    source: str | None = None
    discover_by_default: bool = False

    def definition(self) -> ToolsetDefinition:
        return ToolsetDefinition(
            key=self.key,
            display_name=self.display_name,
            description=self.description,
            default_enabled=self.default_enabled,
            platform=self.platform,
            config_schema=model_schema(self.config),
            tools=tuple(tool.definition() for tool in self.tools),
        )


def _platform(group: PlatformGroup, display_name: str, description: str) -> _Toolset:
    """A group's operations, each called by its MCP tool name; reads default to allow and writes to ask."""
    return _Toolset(
        group,
        display_name,
        False,
        tuple(
            _Tool(
                tool.key,
                tool.summary,
                source_tool_id(PLATFORM_SOURCE, tool.key, kind="mcp"),
                tool.key,
                description=tool.summary,
                default_permission="allow" if tool.effect == "read" else "ask",
            )
            for tool in PLATFORM_TOOLS
            if tool.group == group
        ),
        description=description,
        platform=True,
    )


_TOOLSETS: tuple[_Toolset, ...] = (
    _Toolset(
        "browser",
        "Browser",
        False,
        tuple(
            _Tool(key, key.title(), f"browser.{key}", f"browser_{key}", description=description)
            for key, description in (
                ("observe", "Observe the selected page and obtain element references"),
                ("read", "Read page text, links, forms, tables, or attributes"),
                ("navigate", "Navigate the selected tab or traverse its history"),
                ("act", "Interact with an observed element or screenshot location"),
                ("wait", "Wait for a page condition"),
                ("tabs", "List, open, select, or close accessible tabs"),
                ("dialog", "Inspect, accept, or dismiss a browser dialog"),
                ("files", "Inspect downloads or upload files through the browser binding"),
                ("screenshot", "Capture the selected page or a viewport region"),
                ("js", "Evaluate selected-page JavaScript and return its JSON value"),
                ("cdp", "Send a selected-page CDP command through the current browser binding"),
            )
        ),
        description="Native browser tools on the Thread's managed Browser binding.",
        discover_by_default=True,
    ),
    _Toolset(
        "files",
        "Files",
        True,
        (
            _Tool("view", "View", "filesystem.view", "view", description="Read file contents"),
            _Tool("write", "Write", "filesystem.write", "write", description="Create or replace a file"),
            _Tool("edit", "Edit", "filesystem.edit", "edit", description="Edit a file"),
            _Tool(
                "multi_edit",
                "Multi edit",
                "filesystem.multi_edit",
                "multi_edit",
                description="Apply several file edits",
            ),
            _Tool("mkdir", "Create directories", "filesystem.mkdir", "mkdir", description="Create directories"),
            _Tool("move", "Move", "filesystem.move", "move", description="Move a file or directory"),
            _Tool("copy", "Copy", "filesystem.copy", "copy", description="Copy a file or directory"),
            _Tool("delete", "Delete", "filesystem.remove", "delete", description="Delete a file or directory"),
            _Tool("ls", "List", "filesystem.ls", "ls", description="List directory contents"),
            _Tool("glob", "Find paths", "filesystem.glob", "glob", description="Find matching paths"),
            _Tool("grep", "Search files", "filesystem.grep", "grep", description="Search file contents"),
        ),
        description="Read, write, and organize files.",
        source="environment",
    ),
    _Toolset(
        "shell",
        "Terminal",
        True,
        (
            _Tool("exec", "Execute", "environment.shell_exec", "shell_exec", description="Execute a command"),
            _Tool(
                "info",
                "Inspect processes",
                "environment.process_info",
                "shell_info",
                description="Inspect a running process",
            ),
            _Tool(
                "wait", "Wait for process", "environment.process_wait", "shell_wait", description="Wait for a process"
            ),
            _Tool(
                "input",
                "Send process input",
                "environment.process_input",
                "shell_input",
                description="Send input to a process",
            ),
            _Tool(
                "signal", "Signal process", "environment.process_signal", "shell_signal", description="Signal a process"
            ),
        ),
        description="Run commands and manage processes.",
        source="environment",
    ),
    _Toolset(
        "computer",
        "Computer",
        False,
        (
            _Tool(
                "describe",
                "Describe desktop",
                "environment.computer.describe",
                "computer_describe",
                description="Describe displays and readiness",
            ),
            _Tool(
                "observe",
                "Observe desktop",
                "environment.computer.observe",
                "computer_observe",
                description="Capture the desktop for the model and the session",
            ),
            _Tool(
                "zoom",
                "Inspect desktop region",
                "environment.computer.zoom",
                "computer_zoom",
                description="Inspect fresh native detail while retaining full-screen action coordinates",
            ),
            _Tool(
                "click",
                "Click",
                "environment.computer.click",
                "computer_click",
                description="Click a location in an observed desktop",
            ),
            _Tool(
                "move",
                "Move pointer",
                "environment.computer.move",
                "computer_move",
                description="Move the desktop pointer",
            ),
            _Tool(
                "drag",
                "Drag",
                "environment.computer.drag",
                "computer_drag",
                description="Drag between observed desktop locations",
            ),
            _Tool(
                "scroll", "Scroll", "environment.computer.scroll", "computer_scroll", description="Scroll the desktop"
            ),
            _Tool(
                "type_text",
                "Type text",
                "environment.computer.type_text",
                "computer_type_text",
                description="Type text into the focused application",
            ),
            _Tool(
                "press_keys",
                "Press keys",
                "environment.computer.press_keys",
                "computer_press_keys",
                description="Press a desktop key combination",
            ),
            _Tool(
                "read_clipboard",
                "Read clipboard",
                "environment.computer.read_clipboard",
                "computer_read_clipboard",
                description="Read bounded plain text from the desktop clipboard",
            ),
            _Tool(
                "write_clipboard",
                "Write clipboard",
                "environment.computer.write_clipboard",
                "computer_write_clipboard",
                description="Replace the desktop clipboard with plain text without pasting",
            ),
            _Tool(
                "accessibility_describe",
                "Describe accessibility",
                "environment.computer.a11y_describe",
                "computer_accessibility_describe",
                description="Describe native accessibility readiness and methods",
            ),
            _Tool(
                "accessibility_roots",
                "Accessibility roots",
                "environment.computer.a11y_roots",
                "computer_accessibility_roots",
                description="Acquire bounded desktop accessibility roots",
            ),
            _Tool(
                "accessibility_inspect",
                "Inspect accessibility",
                "environment.computer.a11y_inspect",
                "computer_accessibility_inspect",
                description="Inspect native nodes without changing application state",
            ),
            _Tool(
                "accessibility_find",
                "Find accessibility nodes",
                "environment.computer.a11y_find",
                "computer_accessibility_find",
                description="Find native nodes within explicit read limits",
            ),
            _Tool(
                "accessibility_read",
                "Read accessibility content",
                "environment.computer.a11y_read",
                "computer_accessibility_read",
                description="Read text, selection, tables and native metadata",
            ),
            _Tool(
                "accessibility_range",
                "Acquire text range",
                "environment.computer.a11y_range",
                "computer_accessibility_range",
                description="Acquire or derive retained native text ranges",
            ),
            _Tool(
                "accessibility_range_read",
                "Read text range",
                "environment.computer.a11y_range_read",
                "computer_accessibility_range_read",
                description="Read native range text, attributes and geometry",
            ),
            _Tool(
                "ax",
                "macOS accessibility action",
                "environment.computer.ax",
                "computer_ax",
                description="Execute one explicitly permitted macOS AX operation",
            ),
            _Tool(
                "uia",
                "Windows accessibility action",
                "environment.computer.uia",
                "computer_uia",
                description="Execute one explicitly permitted Windows UIA operation",
            ),
            _Tool(
                "atspi",
                "Linux accessibility action",
                "environment.computer.atspi",
                "computer_atspi",
                description="Execute one explicitly permitted Linux AT-SPI operation",
            ),
            _Tool(
                "overlay",
                "Annotate desktop",
                "a13n.overlay.set",
                "overlay_set",
                source="computer-overlay",
                description="Draw transient visual annotations over the observed desktop",
            ),
            _Tool(
                "notify",
                "Notify on handback",
                COMPUTER_NOTIFY_TOOL_ID,
                "computer_notify",
                source="computer-notify",
                description="Register for a notice when human Computer control ends",
            ),
        ),
        description="Observe and control an explicitly authorized desktop. Requires a compatible environment.",
        config=ComputerConfiguration,
        source="environment",
        discover_by_default=True,
    ),
    _Toolset(
        "web",
        "Web",
        False,
        (
            _Tool(
                "search",
                "Search",
                "web.search",
                "search",
                SearchConfiguration,
                False,
                "search",
                description="Search the web",
            ),
            _Tool(
                "scrape",
                "Scrape",
                "web.scrape",
                "scrape",
                ScrapeConfiguration,
                False,
                "scrape",
                description="Extract page content",
            ),
            _Tool("fetch", "Fetch", "web.fetch", "fetch", FetchConfiguration, False, description="Fetch URL content"),
            _Tool(
                "download",
                "Download",
                "web.download",
                "download",
                DownloadConfiguration,
                False,
                description="Download a resource",
            ),
        ),
        description="Search and retrieve online content.",
    ),
    # The tools of the memories a run mounts; a read mount offers only viewing and searching.
    _Toolset(
        "memory",
        "Memory",
        True,
        (
            _Tool(
                "file_view",
                "View memory files",
                "memory.file.view",
                "memory_file_view",
                description="View memory files",
            ),
            _Tool(
                "file_grep",
                "Search memory files",
                "memory.file.grep",
                "memory_file_grep",
                description="Search memory files",
            ),
            _Tool(
                "file_create",
                "Create memory file",
                "memory.file.create",
                "memory_file_create",
                description="Create a memory file",
            ),
            _Tool(
                "file_edit",
                "Edit memory file",
                "memory.file.edit",
                "memory_file_edit",
                description="Edit a memory file",
            ),
            _Tool(
                "file_append",
                "Append to memory file",
                "memory.file.append",
                "memory_file_append",
                description="Append to a memory file",
            ),
            _Tool(
                "file_move",
                "Move memory file",
                "memory.file.move",
                "memory_file_move",
                description="Move a memory file",
            ),
            _Tool(
                "file_delete",
                "Delete memory file",
                "memory.file.delete",
                "memory_file_delete",
                description="Delete a memory file",
            ),
            _Tool(
                "record_search",
                "Search memory records",
                "memory.record.search",
                "memory_record_search",
                description="Search memory records",
            ),
            _Tool(
                "record_list",
                "List memory records",
                "memory.record.list",
                "memory_record_list",
                description="List memory records",
            ),
            _Tool(
                "record_add",
                "Add memory record",
                "memory.record.add",
                "memory_record_add",
                description="Add a memory record",
            ),
            _Tool(
                "record_update",
                "Update memory record",
                "memory.record.update",
                "memory_record_update",
                description="Update a memory record",
            ),
            _Tool(
                "record_delete",
                "Delete memory record",
                "memory.record.delete",
                "memory_record_delete",
                description="Delete a memory record",
            ),
            _Tool(
                "record_sm_get_profile",
                "Get Supermemory profile",
                "memory.record.sm_get_profile",
                "sm_get_profile",
                description="Read stable facts, recent context and custom buckets from a mounted Supermemory profile",
            ),
        ),
        description="Read and change the memories a session mounts.",
    ),
    _Toolset(
        "object_store",
        "Object Store",
        False,
        tuple(
            _Tool(
                key,
                key.title(),
                source_tool_id("a13n-object-store-tools", f"asset_{key}"),
                f"asset_{key}",
                description=description,
            )
            for key, description in (
                ("ref", "Snapshot an authorized file into temporary object storage"),
                ("store", "Retain an object long-term without changing its reference"),
                ("list", "List objects available in the current Thread"),
                ("info", "Read object metadata without payload bytes"),
                ("delete", "Remove an object from future lookup"),
            )
        ),
        config=ObjectStoreConfiguration,
        description="Reuse original file and media bytes through private Thread-scoped object references.",
    ),
    _Toolset(
        "assets",
        "Asset",
        False,
        (_Tool("publish", "Publish asset", PUBLISH_ASSET_TOOL_ID, "publish_asset", description="Publish an asset"),),
        description="Publish files as agent assets.",
    ),
    _platform("agents", "Agents", "Agents, their versions and the tool catalog."),
    _platform("models", "Models", "Models and the model catalog."),
    _platform("connections", "Connections", "Connections, their tools and connector apps."),
    _platform("skills", "Skills", "Skills and their versions."),
    _platform("environment_templates", "Environment templates", "Environment templates."),
    _platform(
        "environments",
        "Environments",
        "Discover and connect existing environments for this Run and optionally its Thread.",
    ),
    _platform(
        "providers",
        "Providers",
        "List, inspect and test saved Model, Environment, Connector, Web and Browser Providers.",
    ),
    _platform(
        "execution",
        "Execution",
        "Inspect Sessions, Threads, Runs, traces, tool executions, content and Findings. Create Findings or record recurrences during analysis.",
    ),
    _platform("execution_control", "Execution control", "Create threads, submit messages and interrupt runs."),
    _platform("schedules", "Schedules", "One-time and recurring Agent schedules, manual dispatch and trigger history."),
    _platform("usage", "Usage", "Recorded model costs, consumption and context usage."),
    _platform("subscriptions", "Webhooks", "Lifecycle subscriptions and delivery diagnostics; requires admin."),
    _platform("egress_credentials", "Egress credentials", "Nonsecret credentials and Session application status."),
)
_BY_KEY = {toolset.key: toolset for toolset in _TOOLSETS}


class AutomaticToolSearch(_Frozen):
    """Select Service-owned sources for on-demand discovery."""

    capabilities: tuple[BuiltinToolsetKey, ...] = tuple(
        cast(BuiltinToolsetKey, toolset.key) for toolset in _TOOLSETS if toolset.discover_by_default
    )
    connections: bool = True
    exclude_connections: tuple[ObjectId, ...] = Field(default=(), max_length=128)
    exclude_platform: bool = False


class DiscoverySource(_Frozen):
    kind: Literal["capabilities", "platform", "connections"]
    id: str
    display_name: str
    description: str
    # Category entries have no group name.
    group_name: str | None
    fallback_group_name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    default_tool_prefix: str | Literal[False] | None = Field(default=None, exclude_if=lambda value: value is None)


@dataclass(frozen=True, slots=True)
class ConnectionInfo:
    name: str
    type: str
    tool_prefix: str | Literal[False] | None = None
    authority: Authority = "operator"


def connection_group_name(connection_id: str, prefix: str | bool | None = None) -> str:
    return prefix if isinstance(prefix, str) else "conn-" + blake2s(connection_id.encode(), digest_size=12).hexdigest()


def connection_discovery(
    connection_id: str, name: str, *, prefix: str | Literal[False] | None = None, use_fallback: bool = False
) -> DiscoverySource:
    """Describe a connection's group and provide its stable raw-name fallback."""
    return DiscoverySource(
        kind="connections",
        id=connection_id,
        display_name=name,
        description=f"Tools from {name}.",
        group_name=connection_group_name(connection_id, None if use_fallback else prefix),
        fallback_group_name=connection_group_name(connection_id),
        default_tool_prefix=prefix,
    )


def discovery_sources(connections: Mapping[str, ConnectionInfo]) -> tuple[DiscoverySource, ...]:
    used = set(RESERVED_TOOL_PREFIXES)
    duplicate: set[str] = set()
    for item in connections.values():
        if isinstance(item.tool_prefix, str):
            key = normalize_prefix_key(item.tool_prefix)
            if key in used:
                duplicate.add(key)
            used.add(key)
    return (
        *(
            DiscoverySource(
                kind="capabilities",
                id=item.key,
                display_name=item.display_name,
                description=item.description,
                group_name=item.key,
            )
            for item in _TOOLSETS
            if not item.platform
        ),
        DiscoverySource(
            kind="platform",
            id="all",
            display_name="Platform tools",
            description="Manage selected platform resources.",
            group_name=None,
        ),
        *(
            DiscoverySource(
                kind="platform",
                id=item.key,
                display_name=item.display_name,
                description=item.description,
                group_name=item.key,
            )
            for item in _TOOLSETS
            if item.platform
        ),
        DiscoverySource(
            kind="connections",
            id="all",
            display_name="MCP tools",
            description="Tools from connected MCP servers.",
            group_name=None,
        ),
        *(
            connection_discovery(
                id,
                item.name,
                prefix=item.tool_prefix,
                use_fallback=isinstance(item.tool_prefix, str) and normalize_prefix_key(item.tool_prefix) in duplicate,
            )
            for id, item in connections.items()
        ),
    )


class ToolsetCatalog(_Frozen):
    items: tuple[ToolsetDefinition, ...]
    discovery_defaults: AutomaticToolSearch
    discovery_sources: tuple[DiscoverySource, ...]


def catalog(*, connections: Mapping[str, ConnectionInfo] | None = None) -> ToolsetCatalog:
    return ToolsetCatalog(
        items=tuple(toolset.definition() for toolset in _TOOLSETS),
        discovery_defaults=AutomaticToolSearch(),
        discovery_sources=discovery_sources(connections or {}),
    )


def normalize_toolsets(
    value: dict[ToolsetKey, ToolsetSelection], info: ValidationInfo | None = None
) -> dict[ToolsetKey, ToolsetSelection]:
    """Every toolset of the catalogue with its defaults materialized and its typed config validated."""
    if info is not None and info.context:
        if info.context.get("stored_toolsets"):
            value = _without_retired_computer_tools(value)
        if info.context.get("preserve_toolsets"):
            return _read_legacy_web(value)
    return {toolset.key: _normalize(toolset, value.get(toolset.key)) for toolset in _TOOLSETS}


def normalize_toolset_overrides(
    value: dict[ToolsetKey, ToolsetSelection], info: ValidationInfo | None = None
) -> dict[ToolsetKey, ToolsetSelection]:
    """Only the submitted toolsets, each a whole replacement; omitted toolsets keep the revision's."""
    if info is not None and info.context:
        if info.context.get("stored_toolsets"):
            value = _without_retired_computer_tools(value)
        if info.context.get("preserve_toolsets"):
            return _read_legacy_web(value)
    return {key: _normalize(_BY_KEY[key], selected) for key, selected in value.items()}


def _without_retired_computer_tools(value: dict[ToolsetKey, ToolsetSelection]) -> dict[ToolsetKey, ToolsetSelection]:
    computer = value.get("computer")
    if computer is None or "batch" not in computer.tools:
        return value
    tools = {key: tool for key, tool in computer.tools.items() if key != "batch"}
    return {**value, "computer": computer.model_copy(update={"tools": tools})}


def _read_legacy_web(value: dict[ToolsetKey, ToolsetSelection]) -> dict[ToolsetKey, ToolsetSelection]:
    web = value.get("web")
    if web is None:
        return value
    updated = {}
    for key, model in (("search", SearchConfiguration), ("scrape", ScrapeConfiguration)):
        if (tool := web.tools.get(key)) is not None and "provider_id" in tool.config:
            updated[key] = tool.model_copy(
                update={"config": model.model_validate(tool.config).model_dump(mode="json", exclude_none=True)}
            )
    return {**value, "web": web.model_copy(update={"tools": {**web.tools, **updated}})} if updated else value


def _configuration(model: type[BaseModel], value: JsonObject, *path: str) -> JsonObject:
    try:
        return model.model_validate(value).model_dump(mode="json", exclude_none=True)
    except ValidationError as error:
        # Dynamic catalogue models cannot infer their parent keys during validation.
        raise ValidationError.from_exception_data(
            model.__name__,
            [
                cast(InitErrorDetails, {**item, "loc": (*path, *item["loc"])})
                for item in error.errors(include_url=False)
            ],
        ) from None


def _normalize(toolset: _Toolset, selected: ToolsetSelection | None) -> ToolsetSelection:
    selected = selected or ToolsetSelection(enabled=toolset.default_enabled)
    configuration = _configuration(toolset.config, selected.config, toolset.key, "config")
    unknown = selected.tools.keys() - {tool.key for tool in toolset.tools}
    if unknown:
        raise ValueError(f"unknown {toolset.key} tool {sorted(unknown)[0]!r}")
    tools: dict[str, ToolSelection] = {}
    for tool in toolset.tools:
        submitted = selected.tools.get(tool.key) or ToolSelection(enabled=tool.default_enabled)
        config = _configuration(tool.config, submitted.config, toolset.key, "tools", tool.key, "config")
        tools[tool.key] = submitted.model_copy(update={"config": config})
    return ToolsetSelection(enabled=selected.enabled, config=configuration, tools=tools)


def _validate_toolsets(
    value: dict[ToolsetKey, ToolsetSelection], info: ValidationInfo
) -> dict[ToolsetKey, ToolsetSelection]:
    normalized = normalize_toolsets(value, info)
    if info.context and info.context.get("platform_input"):
        check_web_routes(normalized)
    return normalized


def _validate_overrides(
    value: dict[ToolsetKey, ToolsetSelection], info: ValidationInfo
) -> dict[ToolsetKey, ToolsetSelection]:
    return normalize_toolset_overrides(value, info)


Toolsets = Annotated[dict[ToolsetKey, ToolsetSelection], AfterValidator(_validate_toolsets)]
ToolsetOverrides = Annotated[dict[ToolsetKey, ToolsetSelection], AfterValidator(_validate_overrides)]


def default_toolsets() -> dict[ToolsetKey, ToolsetSelection]:
    return normalize_toolsets({})


def enabled_tool(toolsets: dict[ToolsetKey, ToolsetSelection], toolset: ToolsetKey, tool: str) -> ToolSelection | None:
    """The tool's selection when both it and its toolset are enabled."""
    selected = toolsets[toolset]
    return selected.tools[tool] if selected.enabled and selected.tools[tool].enabled else None


def enabled_tools(toolsets: dict[ToolsetKey, ToolsetSelection], toolset: ToolsetKey) -> frozenset[str]:
    """The keys of the toolset's enabled tools; none when the toolset is disabled."""
    selected = toolsets[toolset]
    return frozenset(key for key, tool in selected.tools.items() if tool.enabled) if selected.enabled else frozenset()


def _enabled(toolsets: dict[ToolsetKey, ToolsetSelection]) -> list[tuple[_Tool, ToolSelection]]:
    return [
        (tool, selected)
        for toolset in _TOOLSETS
        for tool in toolset.tools
        if (selected := enabled_tool(toolsets, toolset.key, tool.key)) is not None
    ]


def model_names(toolsets: dict[ToolsetKey, ToolsetSelection]) -> frozenset[str]:
    """The names the model sees for the enabled built-in tools."""
    return frozenset(tool.model_name for tool, _ in _enabled(toolsets))


def discovery_members(
    toolsets: dict[ToolsetKey, ToolsetSelection], selected: tuple[BuiltinToolsetKey, ...]
) -> dict[str, frozenset[str] | None]:
    """Map logical sources to their existing runtime owner, selecting names only for shared owners."""
    members: dict[str, frozenset[str] | None] = {}
    for key in selected:
        entry = _BY_KEY[key]
        if entry.source is None:
            members[key] = None
        else:
            for tool in entry.tools:
                if enabled_tool(toolsets, key, tool.key) is not None:
                    source = tool.source or entry.source
                    members[source] = (members.get(source) or frozenset()) | {tool.model_name}
    return members


def permission_rules(toolsets: dict[ToolsetKey, ToolsetSelection]) -> dict[str, ToolPermissionSetting]:
    return {tool.execution_id: selected.permission for tool, selected in _enabled(toolsets)}


def discovery_tool_ids(selected: AutomaticToolSearch) -> frozenset[str]:
    """Select builtin identities without enabling tools or changing their runtime owners."""
    return frozenset(
        tool.execution_id
        for toolset in _TOOLSETS
        if toolset.key in selected.capabilities or (toolset.platform and not selected.exclude_platform)
        for tool in toolset.tools
    )


def platform_group_tools(
    toolsets: dict[ToolsetKey, ToolsetSelection], selected: Sequence[PlatformGroup]
) -> frozenset[str]:
    """The MCP tool names enabled in the selected platform groups."""
    return frozenset(
        tool.model_name
        for toolset in _TOOLSETS
        if toolset.key in selected
        for tool in toolset.tools
        if enabled_tool(toolsets, toolset.key, tool.key) is not None
    )


def platform_tools(toolsets: dict[ToolsetKey, ToolsetSelection]) -> dict[str, ToolIdentity]:
    """The enabled platform tools by MCP name, each with the identity its permission rule and default apply to."""
    return {
        tool.model_name: ToolIdentity(tool.execution_id, tool.default_permission)
        for toolset in _TOOLSETS
        if toolset.platform
        for tool in toolset.tools
        if enabled_tool(toolsets, toolset.key, tool.key) is not None
    }


# The memory toolset's tool keys name each memory kind's tools by their Harness keys, such as `file_view`.
_FILE_TOOLS: dict[str, FileToolKey] = {f"file_{key}": key for key in FILE_TOOL_KEYS}
_RECORD_TOOLS: dict[str, RecordToolKey] = {f"record_{key}": key for key in RECORD_TOOL_KEYS}


def memory_file_tools(toolsets: dict[ToolsetKey, ToolsetSelection]) -> frozenset[FileToolKey]:
    """The enabled memory file tools as the file memory capability names them, such as `view`."""
    return frozenset(_FILE_TOOLS[key] for key in enabled_tools(toolsets, "memory") if key in _FILE_TOOLS)


def memory_record_tools(toolsets: dict[ToolsetKey, ToolsetSelection]) -> frozenset[RecordToolKey]:
    """The enabled memory record tools as the record memory capability names them, such as `search`."""
    return frozenset(_RECORD_TOOLS[key] for key in enabled_tools(toolsets, "memory") if key in _RECORD_TOOLS)


def environment_configuration(toolsets: dict[ToolsetKey, ToolsetSelection]) -> DynamicEnvironmentConfiguration:
    files, shell = toolsets["files"], toolsets["shell"]
    computer = toolsets.get("computer")
    return DynamicEnvironmentConfiguration(
        files_enabled=files.enabled,
        shell_enabled=shell.enabled,
        computer_enabled=computer is not None and computer.enabled,
        computer_coordinate_space=ComputerConfiguration.model_validate(
            computer.config if computer else {}
        ).coordinate_space,
        computer_tools=frozenset(
            tool.model_name
            for tool in _BY_KEY["computer"].tools
            if tool.source is None and computer is not None and computer.tools.get(tool.key, ToolSelection()).enabled
        ),
        file_tools=frozenset(tool.model_name for tool in _BY_KEY["files"].tools if files.tools[tool.key].enabled),
        shell_tools=frozenset(tool.model_name for tool in _BY_KEY["shell"].tools if shell.tools[tool.key].enabled),
    )


@dataclass(frozen=True, slots=True)
class WebTools:
    """The enabled Web operations and their ordered backend selections."""

    search: SearchConfiguration | None
    scrape: ScrapeConfiguration | None
    fetch: FetchConfiguration | None
    download: DownloadConfiguration | None


def web_tools(toolsets: dict[ToolsetKey, ToolsetSelection]) -> WebTools | None:
    """None when no web tool is enabled."""

    def configured[C: BaseModel](key: str, model: type[C]) -> C | None:
        selected = enabled_tool(toolsets, "web", key)
        return None if selected is None else model.model_validate(selected.config)

    tools = WebTools(
        search=configured("search", SearchConfiguration),
        scrape=configured("scrape", ScrapeConfiguration),
        fetch=configured("fetch", FetchConfiguration),
        download=configured("download", DownloadConfiguration),
    )
    return None if tools == WebTools(None, None, None, None) else tools


def provider_tools(
    selections: dict[ToolsetKey, ToolsetSelection],
) -> dict[WebOperation, SearchConfiguration | ScrapeConfiguration]:
    """The enabled web tools that run through a web provider, by operation."""
    web = web_tools(selections)
    if web is None:
        return {}
    tools: tuple[tuple[WebOperation, SearchConfiguration | ScrapeConfiguration | None], ...] = (
        ("search", web.search),
        ("scrape", web.scrape),
    )
    return {operation: tool for operation, tool in tools if tool is not None}


def check_web_routes(selections: dict[ToolsetKey, ToolsetSelection]) -> None:
    permissions = ToolPermissions(rules=permission_rules(selections))
    for operation, tool in provider_tools(selections).items():
        path = ("web", "tools", operation, "config", "backends")
        if not tool.backends:
            raise PublicInputError("at least one backend is required while the tool is enabled", *path)
        if tool.backends == ("native",) and (
            tool.restricted or permissions.resolve(ToolIdentity(f"web.{operation}", "allow")) != "allow"
        ):
            raise PublicInputError("domain restrictions and non-allow permissions require a Host backend", *path)


def web_configuration(tools: WebTools) -> WebConfiguration:
    """Project the selected routes and bounds into the Harness Web capability."""
    search, scrape, fetch, download = tools.search, tools.scrape, tools.fetch, tools.download
    return WebConfiguration(
        search=WebSearchConfiguration(backends=())
        if search is None
        else WebSearchConfiguration(
            backends=search.backends,
            native=search.native,
            **_domains(search),
        ),
        scrape=WebScrapeConfiguration(backends=())
        if scrape is None
        else WebScrapeConfiguration(
            backends=scrape.backends,
            native=scrape.native,
            **_domains(scrape),
        ),
        fetch=WebFetchConfiguration(enabled=fetch is not None, **_domains(fetch)),
        download=WebDownloadConfiguration(enabled=download is not None, **_domains(download)),
        max_search_results=10 if search is None else search.max_results,
        max_scrape_bytes=512 * 1024 if scrape is None else scrape.max_content_bytes,
        max_text_bytes=256 * 1024 if fetch is None else fetch.max_content_bytes,
        deadline_seconds=30,
    )


class _Domains(TypedDict, total=False):
    allow_domains: tuple[str, ...]
    deny_domains: tuple[str, ...]


def _domains(restrictions: DomainRestrictions | None) -> _Domains:
    if restrictions is None:
        return {}
    return {"allow_domains": restrictions.allow_domains, "deny_domains": restrictions.deny_domains}
