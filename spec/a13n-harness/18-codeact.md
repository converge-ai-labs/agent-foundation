# Restricted CodeAct Orchestration

## Design Position

CodeAct lets model-authored restricted Python coordinate multiple tools in one model tool call. It provides an inline `run_code` surface and a file-backed `run_program` surface while preserving the executing Agent's final Pydantic tool policy.

CodeAct is an optional Harness Capability, not a second tool router, general CPython, Environment shell, or Environment mount. Sandboxed code may read system time through Monty's supported standard-library APIs. It has no ambient filesystem, network, process, environment-variable, or credential authority. Host tool actions enter through an explicitly eligible tool and the current Pydantic `RunContext.tool_manager`.

A saved program is reusable source. Running it again executes current tools against current external state; it is not recorded-output replay, a transaction, exactly-once execution, or continuation from an earlier program counter.

## Ownership

| Concern                                                                                                                    | Owner                              |
| -------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| Configuration, Agent/run lifecycle, wrapper composition, runner isolation hooks, and instructions                          | `CodeActCapability`                |
| `run_code` and `run_program` schemas, source/program validation, sandbox bridge, limits, and complete per-call behavior    | `CodeActToolset`                   |
| Restricted Python execution, pure-compute memory/recursion/deadline enforcement, and interpreter session lifecycle         | Monty public API                   |
| Final tool directory, argument validation, Capability hooks, owning Toolset dispatch, and successful-call usage accounting | Pydantic AI `ToolManager`          |
| Logical files and path authorization for program source                                                                    | Current Environment `FileOperator` |
| Durable execution, scheduling, checkpointing, delivery, and replay policy                                                  | Host                               |

CodeAct owns explicit stored values and their key directory through `CodeActStateOwner`. The existing `AgentContextState` coordinator exports detached namespace snapshots; the Host owns persistence of the resulting `HarnessState`. `RunBindings.codeact_state` optionally carries the same synchronized owner across Runs of one Thread so detached writes remain visible to later publication. Each child or fork receives an independent owner.

The Capability may create and bind the Toolset, but it does not act as the Toolset's Operations object or receive callbacks for complete model-tool execution. The Toolset owns each runner call over the narrow Monty, `ToolManager`, event, and `FileOperator` ports selected by the Capability.

## Architecture

```mermaid
flowchart TB
    Model[Model] --> Inline[run_code]
    Model --> Program[run_program]
    Program --> Files[Current Environment FileOperator]
    Files --> Source[Bounded validated source]
    Inline --> Monty[Run-local Monty runtime]
    Source --> Monty

    Monty --> Bridge[CodeAct host bridge]
    Bridge --> Limits[Atomic local limits]
    Limits --> Manager[Current final ToolManager]
    Manager --> Policy[Validation and Capability policy]
    Policy --> Owner[Original owning Toolset]
    Owner --> Host[Host or Environment effect]

    Manager --> Events[Normal tool hooks, events, and usage]
    Monty --> Result[Bounded outer result]
```

`CodeActCapability` wraps each Agent's effective non-output Toolset after mandatory tool-surface resolution. It never catalogs a candidate that declarative managed-tool supersession removed. A root Agent, named child, and self fork each receive an independent run-local wrapper, catalog, `ToolManager` view, interpreter state, and execution budget. A parent catalog is never copied into a child.

## Public Configuration

CodeAct is opt-in through a code-first `CodeActCapability(CodeActConfig(...))` in `AgentDefinition.capabilities`. Omitting the Capability exposes neither runner.

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class CodeActConfig:
    inline: bool = True
    programs: bool = True
    catalog_argument_schemas: bool = False
    allow_final_output: bool = False
    max_source_bytes: int = 256 * 1024
    max_output_bytes: int = 10 * 1024 * 1024
    max_state_bytes: int = 10 * 1024 * 1024
    max_state_entries: int = 256
    max_tool_calls: int = 128
    max_concurrency: int = 16
    timeout_seconds: float = 300.0
    max_memory_bytes: int = 100 * 1024 * 1024
    max_recursion_depth: int = 1000
```

Runner switches, `catalog_argument_schemas`, and `allow_final_output` require strict booleans. At least one runner must be enabled. `catalog_argument_schemas` adds exact argument JSON Schemas to the catalog; its default is `False`. Integer limits and the finite deadline are positive. A configured limit must be enforced at its documented boundary; unsupported limits fail construction or execution rather than being ignored. A Host may lower these limits but cannot widen Monty, provider, Harness, or deployment ceilings.

Monty is a normal Harness dependency so installation shape does not change with runtime configuration. Importing the package still starts no sandbox process; the run-local runtime is initialized lazily on first execution and closed with the logical Harness run.

## Typed Eligibility

CodeAct eligibility is an owner-controlled typed policy, not arbitrary model-visible metadata.

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class CodeActToolPolicy:
    default: bool = False
    tools: Mapping[str, bool] = {}


class CodeActPolicyToolset(WrapperToolset[AgentDepsT]):
    policy: CodeActToolPolicy
```

A Toolset author can expose the same typed policy protocol directly. `CodeActPolicyToolset` attaches an immutable prepared-tool sidecar while retaining the exact source `ToolsetTool`; transparent prefix and Harness wrappers preserve that sidecar or owner-local identity. Eligibility resolves from the effective owner-local policy before final names are projected. Unknown policy entries can be rejected by the wrapper when strict declaration checking is requested.

The selector never infers eligibility from final name, description, JSON Schema, apparent read-only behavior, model visibility, MCP origin, `HarnessToolMetadata`, or arbitrary `ToolDefinition.metadata`. Metadata may contain a diagnostic projection, but changing it cannot grant CodeAct authority.

An effective true policy means only that the owner supports programmatic invocation from restricted CodeAct subject to normal runtime checks. It does not imply bypassed approval, inheritance to another Agent, read-only behavior, idempotency, retry safety, determinism, or transactional behavior.

The Computer Toolset opts in its available desktop, clipboard, and Accessibility tools. The optional Overlay Capability opts in `overlay_set`. Both runners preserve [Live Desktop admission](08-environment-integration.md#screen-streaming-and-live-control) when a share is active.

The effective execution catalog is the intersection of:

- tools present in the current run-step's final `ToolManager` directory;
- current Agent and Capability availability plus mandatory tool-surface resolution;
- effective typed CodeAct policy;
- ordinary function tools supported by the nested dispatch contract; and
- valid, collision-free sandbox callable names.

Deferred-loading function tools retain their typed CodeAct eligibility. Both the execution catalog and the model-facing directory include them only when the current Pydantic `RunContext.is_tool_available()` reports them available: after tool discovery or loading their deferred Capability. The authored `defer_loading` flag remains set. Loss of discovery or loading evidence removes them from subsequent catalogs; CodeAct never fabricates that evidence or bypasses the original manager's availability check. Preparation checks sandbox-name collisions across all eligible tools, including those not yet available.

The two runner tools, output tools (which have a separate [submission path](#final-output-submission)), external client tools, provider-native tools, deferred-loading controls, delegation, handoff/compaction, structured user interaction, and any tool requiring unresolved cross-turn continuation are never eligible. Other control tools remain denied unless their semantic owner deliberately publishes a typed true policy and the CodeAct Toolset's fixed exclusion rules allow the category.

Canonical names that are Python identifiers remain unchanged. Other valid final names are deterministically converted to sandbox identifiers. Canonical or sanitized collisions, reserved runner names, and an existing top-level `run_code` or `run_program` collision fail before runner exposure; no last-wins behavior is accepted. Calls are keyword-only. A valid object-schema tool with non-identifier property names remains callable through dictionary expansion such as `await tool(**mapping)`; Pydantic's prepared validator remains authoritative.

## Final Tool Directory and Nested Dispatch

For each execution, CodeAct derives one immutable name, schema, sequential-policy, and eligibility snapshot from the active run-step's final `ToolManager`. Execution stays on that same manager object. Monty owns Python name resolution, including forward references, closures, and comprehension bindings. The Harness does not approximate Python scoping with a static call-name analyzer; only actual external calls must resolve in the current catalog. An unavailable call may therefore fail after earlier calls have completed, under the normal side-effect uncertainty rules. CodeAct does not construct a divergent manager, call an underlying Python function directly, call `BaseTool.call`, or maintain an independent route table.

Each runner description contains its own invocation section. The first enabled runner (`run_code` when inline execution is enabled, otherwise `run_program`) also carries the shared orchestration rules and operational guidance, with a file reference in reference delivery and full details in inline delivery. The other runner points to the first runner for shared rules. The description carrying shared rules retains the `codeact` Toolset identification. Runner descriptions remain stable as the callable set changes.

One shared model-facing catalog lists callable sandbox names and canonical-name mappings. Each listed ordinary tool also has a native function tool definition in the same model request, including deferred tools after discovery. The exact schema appears once, in the native tool definition; the catalog adds compact, sorted-key argument JSON Schemas only when `catalog_argument_schemas` is enabled. The catalog carries no descriptions, Python declarations, or return schemas. Presentation never removes an otherwise eligible tool.

Ordinary model requests carry the catalog as a named dynamic instruction with native append-on-change behavior. Pydantic AI owns its initial baseline, canonical instruction deltas, and re-anchoring after history replacement. Unchanged catalogs add no delta; discovery and tool removal update the catalog, as do prepared argument-schema changes when `catalog_argument_schemas` is enabled, without rewriting runner definitions or the active instruction prefix. Handoff and compaction establish the new baseline from retained discovery and current availability in the same outgoing request. Suspended provider continuation preserves the original instruction prefix and existing deltas until the next ordinary request. Realtime sessions receive the shared catalog through native instruction resolution after final tool preparation.

Each nested function-tool callback:

1. resolves its sandbox name in the immutable execution catalog;
2. admits the call under the per-execution count limit before host argument materialization;
3. validates and charges the argument value against the cumulative byte budget before queueing the callback;
4. creates a fresh nested tool-call identity;
5. invokes `ToolManager.handle_call(..., wrap_validation_errors=False)`, retaining native validation and execution as one dispatch operation;
6. observes native validation/execution hooks to distinguish rejected arguments from a started invocation; and
7. converts the completed result back through the bounded CodeAct value boundary.

This path preserves the current prepared tool, custom validators, Capability validation/execution hooks, managed authorization and credentials, owning wrappers such as the Harness execution boundary, approval handlers that resolve inline, tracing, business usage producers, and Pydantic successful-call accounting. It never fabricates a second managed invocation or usage record.

`CodeActConfig.max_tool_calls` limits admitted nested attempts in one runner execution. Pydantic `UsageLimits.tool_calls_limit` remains independently authoritative for the parent run. Each successful nested call is counted by `ToolManager`; the Harness does not directly mutate successful usage. The runner must reject work before dispatch when the current public Pydantic usage contract proves that the projected outer plus nested call cannot fit. A callback may already have contributed successful usage while its after-execution hooks are still pending. If the conservative projection cannot fit while callbacks are pending, admission waits for them to settle and recomputes the projection before rejecting or dispatching. Waiting is cancellation- and deadline-bound; the Harness never adjusts Pydantic usage counters itself.

The runner converts and charges one argument payload at a time. `max_concurrency` limits admitted callbacks that are running validation hooks or executing a tool. Waiting for a slot or ordering barrier does not block the sandbox scheduler. A nested tool marked sequential is a barrier with respect to other nested calls in that execution, and a parent run-wide sequential execution policy remains authoritative. Completed host calls and sandbox timers settle incrementally as they finish; host timers (`asyncio.sleep`, `asyncio.wait` timeouts) are bounded by Monty's memory and feed-duration limits rather than `max_tool_calls`.

### ToolSearch Composition

Native ToolSearch groups and ordinary deferred tools use the same discovery-aware CodeAct catalog. Discover or load them outside the runner first, then invoke their sandbox names from `run_code` or `run_program`. Native grouped identifiers such as `crm__lookup` remain unchanged. Discovery grants availability, not typed CodeAct eligibility. Provider-native search and Capability-loading controls are not sandbox callables.

[Grouped ToolSearch discovery](07-tool-execution.md#grouped-toolsearch-discovery) in proxy mode can precede CodeAct without expanding its model-facing directory into every grouped schema. Only the discovery, description, and call controls are exported as sandbox callables for proxy-grouped sources; their grouped canonical names are not separately exported. Ungrouped eligible tools keep their callable catalog names and native definitions. Discovery returns bounded summaries or full definitions, while description reads one exact current definition. A program may discover, describe, and call within one runner execution. It must read a complete schema and instructions before constructing unknown arguments; summaries are not calling contracts.

For a proxy call callback, the existing CodeAct bridge resolves the exact `(group, tool, arguments)` envelope against the same prepared manager, independently checks the target's typed CodeAct eligibility and fixed exclusions, and invokes that original target through the normal nested path. A true policy on the call control does not grant eligibility to its targets. The proxy envelope is syntax in this path, not an additional dispatched tool: validation/execution hooks, managed policy, events, and native successful-call usage apply to the actual target. One successful runner with one target consumes two successful calls, or three if the program also searches once. Each discovery, description, or target callback consumes one admitted CodeAct tool attempt.

Both `run_code` and `run_program` use this path and the same bounded value, cancellation, side-effect uncertainty, and unresolved-deferral behavior. Proxy call callbacks remain conservatively sequential barriers, including inside `asyncio.gather`. Completing a sequential callback does not turn its async callable into a plain synchronous return; every host call remains awaitable.

### Final Output Submission

`allow_final_output` defaults to `False`. When enabled on a non-realtime run with available structured output targets, both runners expose the current `RunContext.output_tools` as final-output functions. Plain `output_type=str` runs do not expose Pydantic AI's synthetic text submission target. The catalog labels final-output functions and includes their argument schemas, including for targets without a native tool declaration. Output names follow the same sandbox name conversion and must not collide with each other, any eligible sandbox tool (including undiscovered tools), or either runner name.

Call a listed output function with keyword arguments, for example `final_result(value=total)`. The call stops the snippet at that point, including when it appears inside `try` or `finally`. The runner charges the argument payload and attempt to its existing limits, settles preceding host callbacks, and closes the stopped feed (resetting the inline session). An unresolved or failed deferred callback blocks submission even if the snippet caught its error. Successful inline approval or deferred resolution permits submission.

The runner remains in the foreground when final-output functions are available. A retained runner cannot acquire output targets from a later step. The foreground runner's async tool call submits the arguments through Pydantic AI's `RunContext.submit_output()`, which owns output validation, hooks, and completion. A rejection reaches the model through the native output retry budget and feedback. A new attempt requires a new runner call.

## Retained Runner Execution

Runners without final-output functions participate as whole invocations in [Host-held tool execution](07-tool-execution.md#host-held-tool-executions). Foreground expiry or immediate steering returns one outer receipt; nested calls continue awaiting real values on the original prepared ToolManager without independent runtime admission. A nested process-backed Shell call returns its native result or original-scope `process-*` reference, so subsequent callbacks can read output or send input within that runner. The retained scope keeps Monty, callbacks, policy/credential hooks, dynamic Environment generations and output resources alive until the actual runner settles. Task-affine cleanup remains with the task that entered each resource.

The original manager's native discovery and capability-loading evidence remains coupled to the logical Run's history. [Context replacement](09-context-and-memory.md#retained-execution-boundary) is deferred until the retained invocation releases its resources: automatic compaction skips preparation, and explicit Handoff returns `status: "busy"` and `accepted: false` before dispatch. CodeAct continues to use native availability checks without copying or overriding framework-owned evidence.

The runners' native batch declarations do not join unrelated retained executions. Explicit global Thread-ordering barriers and inline-session exclusivity last until actual completion, rather than ending at receipt delivery. A busy or rejected `restart=True` call cannot reset an active feed. Successful bindings remain usable only within their original logical Run. Native successful-call accounting and shared usage admission continue to cover outer and nested work without counting receipt delivery as a second invocation.

## Runner Isolation

Both runner definitions are sequential parent tools. Nested calls inside a runner may execute concurrently within the configured and parent limits.

- **Graph Runs:** A model response containing either runner must contain exactly one executable tool call. Harness rejects a runner with any sibling function/output call or a second runner before any tool body begins.
- **Live Runs:** The provider streams calls before the full response is available. Each runner forms a sequential dispatch barrier: earlier calls settle before the runner starts and later calls wait for it to settle. Siblings in the same response are allowed. Permission checks, desktop interruption, and the inline-session busy rule still apply.

Only one `run_code` call can own its inline session at a time. An overlapping entry, including one from a later model response while the first feed is retained, returns a normal result with `codeact: {status: "busy", inline_state: "unchanged", executed: false}` and guidance to wait for and inspect the active execution. Its completion event has status `busy`, zero nested calls, no error type, and `side_effect_uncertain: false`. The request evaluates no source and preserves the active feed even with `restart=True`. `run_program` always uses a fresh session. Independent retained programs from successive model responses, or a program and an inline feed, may overlap under ordinary parallel policy. Each execution retains its original catalog, budget, result and cancellation ownership; cancelling one does not cancel its sibling. Shared external effects and stored keys still require Agent-chosen ordering.

In an outbound [ACP prompt](25-acp.md#host-tools-and-instructions), the Host bridge uses the same CodeAct runner eligibility and wait policy as native Runs when the execution runtime and CodeAct state owner are bound. Without these bindings, the SDK bridge runs CodeAct inline and drains nested callbacks on prompt cancellation. ACP runners cannot submit native final output.

One lazily initialized worker pool belongs to the logical Run. Concurrent first use initializes it once; independent sessions acquire separate checkouts. The pool admits at most four workers, so occupied checkouts can impose capacity backpressure. A persistent inline session holds its checkout between successful feeds. This capacity wait is separate from explicit Thread ordering and the inline busy guard.

## `run_code`

```python
async def run_code(
    code: str,
    restart: bool = False,
) -> JsonValue: ...
```

Inline source is strict Python text bounded by UTF-8 bytes. Successful calls may leave bindings for later `run_code` calls in the same logical Harness run. Native model-recovery attempts inside that run reuse the same CodeAct state without replaying completed nested calls; they do not create a new logical-run owner. Capability preparation validates that run scope, while execution hooks validate finalized capability identity. `restart=True` discards all prior inline state before evaluation.

An inline feed that fails after acquiring the session discards it before control returns. Partial interpreter mutation does not survive a failed source feed. Inline interpreter state is never exported through `HarnessState`, copied into a child, restored into a new Harness run, retained across deferred resume, or treated as a crash/takeover checkpoint.

The final expression is the return value. Printed output is captured under `max_output_bytes`; it is not an unbounded logging side channel.

## Explicit Stored Values

CodeAct owns a version-`1` `a13n.codeact` Capability state namespace containing only a `values` map. It exposes ordinary CodeAct-eligible tools through the same final `ToolManager` as other nested calls:

```python
async def store(key: str, value: JsonValue) -> None: ...
async def load(key: str | None = None) -> JsonValue: ...
async def forget(key: str) -> bool: ...
```

`store` replaces one key's JSON value. `load(key=...)` returns a detached value; a missing key fails distinctly from a stored JSON null. `load()` lists all keys in sorted order, without values. `forget` deletes a key and returns whether it existed. There is no message, description, implicit variable capture, or interpreter serialization. Use meaningful keys. These tools are also available as ordinary model calls; omitting CodeAct exposes neither the runners nor its state tools. Tool name collisions follow normal Toolset composition and never overwrite an existing tool.

Keys contain 1–256 characters. Values use the finite JSON boundary below. `max_state_entries` bounds the key count and `max_state_bytes` bounds the compact UTF-8 JSON namespace payload, including keys and container overhead; no individual entry can exceed this aggregate bound. Imported state must satisfy the current configuration before execution. Updates are serialized by the shared namespace owner, validated before publishing, and exported as detached snapshots through `AgentContextState`. Rejected writes leave prior data intact; concurrent writes to different keys do not lose updates. Loads never expose mutable stored objects.

A successful write immediately updates the namespace owner, independently of Monty feed completion. Foreground and retained execution share this owner, so late writes cannot overwrite one another through stale whole-namespace copies. Already exported checkpoints remain immutable. A later sandbox exception, cancellation, `restart=True`, or program-session cleanup does not roll it back. It remains a Host responsibility to save an exported `HarnessState` and supply it on continuation. A process crash before Host persistence can lose writes; `store` is not a durable commit or replay checkpoint. A new run with no previous state starts empty. A Host fork receives the generic detached Capability-state copy, while a newly constructed child Context starts with its own namespace; no live map is shared. Restoring values never restores tools, credentials, a catalog, or executable authority.

Before model requests, CodeAct projects a key-only directory of at most 32 keys and 4 KiB. It reports the visible and total counts and points to `load()` for omitted keys. Stored values are not automatically inserted into model context or diagnostics. Values are, however, intentionally included in the Capability payload of exported `HarnessState` and may appear in normal tool results when explicitly loaded.

## `run_program`

```python
async def run_program(
    path: str,
    inputs: dict[str, JsonValue] | None = None,
    alias: str | None = None,
) -> JsonValue: ...
```

`run_program` selects the source with `select_files(path, alias=alias)` and reads through `open_files`. Its start event identifies the effective `source_alias`. Nested tools use their own Environment views and selectors. The Toolset reads at most `max_source_bytes + 1`, requires a `*.codeact.py` name and strict UTF-8, and hashes the exact source bytes that execute. A missing, inaccessible, or out-of-mount source reported by the Environment becomes a model-visible tool failure with its safe error code, not a fatal Run exception. No program execution starts on that failure, and cancellation still propagates.

Every invocation uses a fresh Monty session. A program cannot observe inline state or state from an earlier program invocation. Inputs cross as validated data and are never interpolated into source. Existing file tools own create, edit, list, and delete behavior; CodeAct adds no duplicate program-management API. `.agents/codeact/` may be an authoring convention but is not an authorization root.

A program defines exactly one undecorated `async def main(inputs)` entrypoint without defaults. Preflight parses source with the Host Python grammar to check this convention and reserved runtime-name collisions. File-backed source must therefore parse on the Host Python version as well as Monty. Monty owns supported declarations, annotations, decorators, imports, expressions, and execution semantics. Module initialization executes before the runner invokes `main`, in the same fresh session and under the same tool policy and execution budget. Initialization may have Host effects through eligible tools; failure does not roll them back. Programs should put their primary workflow in `main` so execution remains easy to follow.

The Harness does not maintain a second Python expression or module whitelist. Monty's lack of ambient authority remains the security boundary; removing authoring restrictions grants no Host filesystem or import mounts.

## Sandbox and Value Boundary

Monty receives no Host filesystem mount, environment mapping, network/process callback, or credential resolver. It receives only validated program inputs and callbacks for the immutable eligible catalog. Sandbox-supported builtins and modules such as `asyncio` remain available, including Monty's default system-time access through `datetime` and `time`, with UTC as the default sandbox timezone.

The boundary value algebra is JSON null, boolean, integer, finite float, UTF-8 string, list, and string-keyed map. Non-finite numbers, non-string keys, bytes, cycles, and arbitrary Host objects fail closed. Values are measured by a cycle-safe bounded traversal before an unbounded complete JSON encoding is allocated.

`max_output_bytes` bounds each input object, nested argument set, nested return value, cumulative nested bridge values, printed output, and ordinary final outer value. The producer-specific and mandatory Harness tool-result boundaries may narrow the final model-visible result further. CodeAct does not weaken a nested tool's own output policy.

A nested [skill review pause](09-context-and-memory.md#catalog-exposure-and-review-triggers) stops the feed before the gated tool executes. It cancels sandbox timers, stops queued host calls from starting, and drains in-flight host calls within the execution deadline. The pause takes precedence over normal sandbox completion or final-output submission. Timeout and cancellation retain their normal semantics while draining.

The runner settles successfully with `codeact.status: paused_for_skill_review`, the inline state, started and completed call information, and `skill_reviews` containing the nested checkpoints and call ordinals. It reports uncertain side effects when a started call failed, was cancelled, or deferred. An inline feed resets its interpreter; a program leaves the inline interpreter unchanged. Explicitly stored values persist. The return includes complete skill text with a read receipt when eligible and within the output limits; when the ordinary budget is exhausted, the 4 KiB diagnostic allowance retains an actionable, non-inline checkpoint.

For a nested `ToolReturn`, `return_value` is the value visible to restricted code. Supported supplemental model content remains outside Monty and is appended to the successful outer `ToolReturn` in nested-call order. Harness lowers only this outer settlement into native multimodal tool-result content under the [tool-content contract](07-tool-execution.md#approval-and-deferred-calls); no supplement is integrated as authored user input. Live projects supplemental context once, on the outer result. Unsupported supplemental content fails closed instead of being converted through object representation.

Owning hooks and usage producers retain access to nested metadata; Monty receives none of it. For actionable screenshots, the runner records the matching image identifiers and `pixel` or `normalized` geometry in `a13n.image.geometries` on the outer result. This preserves [image preparation](16-input-model-and-output.md) rules without granting Host display permission for other images in the result.

## Timeout, Cancellation, and Cleanup

`timeout_seconds` is the deadline that requests cancellation of the Monty feed and admitted Host calls. CodeAct cancels and drains its admitted callback tasks before releasing runtime ownership. Wall-clock completion may exceed the deadline when an in-process tool is slow to cooperate.

Live Desktop revocation cooperatively stops an active `run_code` or `run_program` at a sandbox boundary. It wakes timer waits, stops queued callbacks, and lets dispatched callbacks settle under the existing timeout. The runner returns a bounded failure with the interruption reason and started-call ledger. An interrupted inline feed resets its interpreter; an interrupted program leaves the inline interpreter unchanged.

External task cancellation follows the same drain rule and then re-raises `asyncio.CancelledError`. Timeout returns a bounded typed tool failure. Neither outcome implies rollback. A provider may have accepted a side effect before cancellation became observable.

Memory, recursion, and per-feed pure-compute duration limits are passed through Monty's public `ResourceLimits`. The per-feed duration excludes Host callback waits; the outer `timeout_seconds` deadline covers the complete execution. The Capability closes failed inline sessions and all run-local Monty sessions at logical-run cleanup. No interpreter frame, callback, `ToolManager`, credential, catalog, or Context object enters a reusable global pool or portable state.

## Approval, Deferred Calls, and Retry

Approval or external execution may succeed only when the active Pydantic capability resolves it inline before the nested callback returns. CodeAct dispatches through `ToolManager.handle_call()`, so root deferred handlers receive nested requests and the mandatory child boundary resolves them first. A root handler result returns normally into restricted code. For any Run without deferred tool support, a `ToolDenied` approval or `ToolFailed` external call terminates the current CodeAct execution as a bounded runner failure. An unresolved `ApprovalRequired` or `CallDeferred` in a Run with deferred tool support also terminates the runner. CodeAct does not export a Monty frame as deferred state, resume at the old program counter, or replay the whole source after feedback. The surrounding Agent loop can continue from that runner result.

Source-size, syntax, entrypoint, program-loading, sandbox runtime/resource, missing-tool, and nested argument-validation failures become bounded `ToolFailed` results, including before any nested call starts. They do not consume the runner's model-retry budget or terminate the surrounding Agent loop through retry exhaustion. The model may correct the source or choose another tool in a new explicit call. Raw nested validation does not consume the target tool's model-retry counter. Native validation of the outer tool-call schema and runner-isolation violations retain their normal retry policy.

After the first nested call starts, an unhandled nested validation error, target `ModelRetry`, policy/result failure, timeout, or later program failure is terminal for that runner invocation. It becomes a bounded `ToolFailed` result and must not trigger automatic whole-source replay. Transport retries wholly inside the owning real tool remain governed by that owner's idempotency contract. A new attempt requires a new explicit runner call.

Argument validation failures before dispatch do not count as started nested calls or emit nested call lifecycle events. A `ValidationError` raised by a target tool or execution hook after dispatch starts settles that nested call as `failed`, with `error_type=ValidationError` and side-effect uncertainty. Restricted code receives a value-free execution error rather than an invalid-arguments diagnostic.

A completed earlier callback is never rolled back. Failure and timeout metadata therefore preserve a side-effect-uncertain flag once any nested call has started.

Once execution starts, runner failures return a JSON diagnostic envelope bounded to 4 KiB of UTF-8, including JSON escaping and all fields. Its version-`1` `codeact` object retains `status=failed`, `execution_id`, the exact started `tool_call_count`, `cumulative_bytes`, and `side_effect_uncertain`. It also includes `calls`, an ordinal-ordered prefix of started calls, and `omitted_call_count`, the exact number of started calls outside that prefix. Each entry contains only `call_id`, `ordinal`, `canonical_tool_name`, and the observed `outcome` (`completed`, `failed`, `cancelled`, `deferred`, or `paused`). Whole entries are omitted when the envelope would exceed its bound; identities are never shortened. Calls rejected before dispatch are absent, so ordinals may have gaps. The `error` object contains a safe `type` and `message`, bounded to 128 and 256 UTF-8 bytes respectively before JSON encoding.

The `error` object also reports the failure `boundary` and whether `inline_state` was `reset` or `unchanged`. Syntax and sandbox runtime errors include the underlying `exception_type` and innermost numeric `location` (one-based line and column) when Monty supplies them. Filenames, source lines, and exception messages from the sandbox or Host are not copied. A bounded `nested_errors` prefix records observed nested failures with attempt ordinal, boundary (`arguments`, `tool_execution`, or `tool_output`), type, and value-free diagnostics. Argument-validation diagnostics retain bounded schema-declared top-level argument names and error codes, omitting caller-controlled location components. For a `ModelRetry` marked by the tool execution boundary, nested diagnostics may append the Host-owned guidance line within the existing envelope budget, without copying the tool's retry text. These observations can include errors caught by the program and are not an inferred cause of the terminal failure. Optional details and call entries share the total 4 KiB envelope budget. Program preflight errors report a safe authoring message and numeric syntax location without executing source.

The projection is produced after callback cleanup from the same observations used by lifecycle events. A completed call means its callback returned successfully, not that an external business transaction committed; a failed, cancelled, or deferred call does not imply rollback. These observations help the model inspect prior work before deciding on a new explicit call and confer no replay authority.

## Events and Data Safety

CodeAct emits typed Harness `diagnostic` extension payloads for execution start/completion and nested call start/completion. Correlation includes a fresh execution ID, the outer tool-call ID, nested call IDs and ordinals, canonical and sandbox names, execution kind, source digest and optional logical path, terminal status, durations, byte counts, error category, and side-effect uncertainty.

Native and ACP display streams correlate these observations to the owning runner tool row within the same display scope. The `content.codeact` summary contains `execution_id`, `kind`, `status`, `call_count`, and ordered `calls`, with `duration_ms`, `error_type`, and `side_effect_uncertain` when known. Each call contains `ordinal`, `tool`, and `outcome`, with `duration_ms` and `error_type` when known. The summary retains the first 64 calls by ordinal, reports further calls as `omitted_calls`, and bounds label sizes. A delayed tool row receives the matching summary; an unanchored execution has no synthetic tool row. Raw diagnostic events remain available to stream observers.

An inline approval override that triggers skill review after a nested call's start event settles that event pair with `outcome=paused` and no side-effect uncertainty. The pause return's `started_calls` and `completed_calls` exclude that unexecuted call.

Except for explicitly stored values in the portable Capability namespace, the default event, log, result metadata, and state projections contain no raw source, program inputs, nested arguments, nested return values, exception values, credential-bearing metadata, or content previews. Validation diagnostics omit input values. Events are process-local observations and may be missing after a hard crash; they are not a durable journal or replay authority.

## Compatibility

The Harness integrates only with public Pydantic AI `RunContext.tool_manager`, `ToolManager`, Toolset, Capability, usage, message, and deferred APIs and public Monty asynchronous session/snapshot APIs. The selected dependency versions must preserve nested validation/execution hooks, successful-call accounting, runner sequential behavior, cancellation, and configured resource limits in conformance tests.

CodeAct source is written for Monty's supported Python subset, not CPython. Harness pins `pydantic-monty==1.7.0`; changes in supported syntax or pure modules require an explicit dependency update and runner conformance validation. `*.codeact.py` distinguishes this contract from ordinary Python files, but source remains application data rather than a Harness state codec.

## Invariants

01. Omitting `CodeActCapability` exposes neither runner and starts no Monty resource.
02. Ordinary tools require true owner-defined CodeAct eligibility; arbitrary metadata cannot opt them in.
03. Every nested function-tool call validates and executes through the active final `ToolManager` and original owning Toolset.
04. Reserved names and sandbox-name collisions fail closed. Final-output functions use the opt-in submission path; other excluded tool surfaces remain unavailable.
05. Root, child, fork, and independent Harness runs never share a catalog or interpreter state.
06. A failed inline feed clears its session; `restart=True` clears it before evaluation.
07. Each program invocation rereads bounded strict UTF-8 source through the current Environment and uses a fresh session.
08. Restricted code may read system time but has no ambient Host filesystem, network, process, environment, or credential authority.
09. Inputs, arguments, results, supplemental content, printed output, and final values cross finite explicit boundaries.
10. Call count, concurrency, parent usage, deadline, memory, and recursion limits fail closed before they can be bypassed.
11. A response containing a runner and another executable call is rejected before either begins.
12. Nested deferred calls cross the active Pydantic handler chain; child denial and unresolved root work export no resumable interpreter frame, and completed prior effects are not replayed or rolled back.
13. Failure after a nested call starts never becomes an automatic source replay.
14. Cancellation drains admitted callbacks before ownership release and then propagates cancellation.
15. Default diagnostics contain identities, status, timing, and sizes but no source or nested values.
16. Explicit stored values survive sandbox reset and failure; only Host-persisted HarnessState provides cross-run continuity.
17. Stored data has no message field and never restores executable authority.
