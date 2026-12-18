"""Keep measured context, turn observations, and durable Thread totals separate."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from a13n_harness.events import UsageReportPayload
from a13n_harness.pricing import ModelCostInput, ModelPricingEntry, PricingCatalog
from a13n_harness.usage import ModelUsageRecord, PricingStatus
from anyio import CancelScope
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_ai.usage import RequestUsage

from a13n_harness_ui.acp_sessions import ACP_CLOSE_SECONDS, resolve_local_transport
from a13n_harness_ui.configuration.models import AcpAgentPreset, AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.storage.usage import unknown_acp_cache_counts
from a13n_harness_ui.surfaces import ContextUsageView

if TYPE_CHECKING:
    from acp.schema import Usage

_ACP_PRICING_PROVIDERS: dict[AcpAgentPreset, str] = {
    "claude_code": "anthropic",
    "codex": "openai",
    "gemini_cli": "google",
    "github_copilot": "github-copilot",
}


def _flat_pricing(entry: ModelPricingEntry) -> ModelPricingEntry:
    # A peer prompt aggregates multiple requests with unknown individual sizes.
    if not any(rule.max_input_tokens is not None or any(price.tiers for price in rule.prices) for rule in entry.rules):
        return entry
    return entry.model_copy(
        update={
            "rules": tuple(
                rule.model_copy(
                    update={
                        "max_input_tokens": None,
                        "prices": tuple(price.model_copy(update={"tiers": ()}) for price in rule.prices),
                    }
                )
                for rule in entry.rules
            )
        }
    )


def estimate_acp_usage(
    record: ModelUsageRecord, *, catalog: PricingCatalog | None, preset: AcpAgentPreset
) -> ModelUsageRecord:
    """Value a peer's aggregate token counts at the Run catalog's base rates."""
    usage = record.request_usage
    clamped_read = min(usage.cache_read_tokens, usage.input_tokens)
    clamped_write = min(usage.cache_write_tokens, usage.input_tokens - clamped_read)
    clamped_reasoning = min(usage.details.get("thoughts_tokens", 0), usage.output_tokens)
    est_usage = RequestUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        output_reasoning_tokens=clamped_reasoning,
        cache_read_tokens=clamped_read,
        cache_write_tokens=clamped_write,
        input_audio_tokens=usage.input_audio_tokens,
        cache_audio_read_tokens=usage.cache_audio_read_tokens,
        output_audio_tokens=usage.output_audio_tokens,
    )
    model_ref = (record.model_name or "").strip()
    status: PricingStatus = "not_reached"
    revision = None
    quote = None
    if catalog is not None and model_ref and record.usage_status != "unavailable" and est_usage.has_values():
        revision = catalog.revision
        status = "declined"
        value = ModelCostInput(
            model_name=record.model_name,
            provider_name=record.provider_name,
            provider_url=None,
            request_started_at=record.request_started_at or record.response_timestamp,
            response_timestamp=record.response_timestamp,
            usage=est_usage,
            service_tier=None,
        )
        try:
            provider = _ACP_PRICING_PROVIDERS.get(preset) if ":" not in model_ref else None
            entry = catalog.resolve(model_ref, provider=provider) if provider is not None else None
            if entry is None:
                entry = catalog.resolve(model_ref)
            if entry is not None:
                quote = _flat_pricing(entry).quote(value, source="catalog", revision=revision)
        except Exception:
            status = "failed"
    return record.model_copy(
        update={
            "request_usage": usage.model_copy(update={"cost": quote.cost_usd if quote is not None else None}),
            "cost_source": "catalog" if quote is not None else "unknown",
            "pricing_status": "applied" if quote is not None else status,
            "pricing_revision": quote.pricing_revision if quote is not None else revision,
            "pricing_rule_id": quote.rule_id if quote is not None else None,
        }
    )


@dataclass(slots=True)
class AcpTurnUsage:
    records: dict[str, ModelUsageRecord] = field(default_factory=dict)
    invalidated: set[str] = field(default_factory=set)
    reported_context: str | None = None

    def observe(self, report: UsageReportPayload, run_id: str | None) -> bool:
        changed = False
        for raw in report.records:
            if raw.get("kind") != "model" or raw.get("run_id") != run_id:
                continue
            try:
                record = ModelUsageRecord.model_validate(raw)
            except ValidationError:
                continue
            if self.records.get(record.record_id) != record:
                self.records[record.record_id] = record
                changed = True
        return changed

    def invalidate_context(self) -> None:
        self.invalidated.update(self.records)
        if self.reported_context is not None:
            self.invalidated.add(self.reported_context)

    def accepts_context(self, context: ContextUsageView) -> bool:
        return context.record_id in self.records and context.record_id not in self.invalidated

    def aggregate(self) -> tuple[Usage | None, dict[str, Any]]:
        from acp.schema import Usage

        all_records = list(self.records.values())
        observed = [record for record in all_records if record.usage_status != "unavailable"]
        if not observed:
            return None, {"modelRequests": len(all_records), "observedModelRequests": 0, "partial": bool(all_records)}
        inputs = outputs = thoughts = read = write = 0
        unknown_thoughts = unknown_reads = unknown_writes = 0
        for record in observed:
            tokens = record.request_usage
            inputs += tokens.input_tokens
            outputs += tokens.output_tokens
            read += tokens.cache_read_tokens
            write += tokens.cache_write_tokens
            unknown_read, unknown_write = unknown_acp_cache_counts(record)
            unknown_reads += unknown_read
            unknown_writes += unknown_write
            for key in ("reasoning_tokens", "output_reasoning_tokens", "thoughts_tokens", "thought_tokens"):
                if key in tokens.details:
                    thoughts += tokens.details[key]
                    break
            else:
                unknown_thoughts += 1
        native = Usage(
            total_tokens=inputs + outputs,
            input_tokens=inputs,
            output_tokens=outputs,
            thought_tokens=thoughts if not unknown_thoughts else None,
            cached_read_tokens=None if unknown_reads else read,
            cached_write_tokens=None if unknown_writes else write,
        )
        return native, {
            **native.model_dump(mode="json", by_alias=True, exclude_none=True),
            "modelRequests": len(all_records),
            "observedModelRequests": len(observed),
            "partial": any(record.usage_status != "complete" for record in all_records),
            "unknownThoughtCounts": unknown_thoughts,
            "unknownCacheReads": unknown_reads,
            "unknownCacheWrites": unknown_writes,
        }


def report_data(report: UsageReportPayload, *, breakdown: bool) -> dict[str, Any]:
    result = report.model_dump(mode="json", exclude={"records"})
    records = []
    for record in report.records:
        view = {key: value for key, value in record.items() if breakdown or key != "context_breakdown"}
        if isinstance(request := view.get("request_usage"), dict):
            view["request_usage"] = {key: value for key, value in request.items() if key != "details"}
        records.append(view)
    result["records"] = records
    return result


# Antigravity quota probing is kept here with the ACP usage projection so both
# process-local observations share the package's usage boundary.

ACP_USAGE_TTL_SECONDS = 180.0
ACP_USAGE_REFRESH_DEBOUNCE_SECONDS = 10.0
ACP_USAGE_TIMEOUT_SECONDS = 15.0
ACP_USAGE_MAX_OUTPUT_BYTES = 256 * 1024

AcpUsageStatus = Literal["ready", "api_key", "auth_required", "unsupported", "executable_missing", "unavailable"]


class AcpUsageBucket(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    label: str
    window: str
    remaining_percent: float
    reset_at: datetime | None = None
    description: str | None = None


class AcpUsageGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    description: str | None = None
    buckets: tuple[AcpUsageBucket, ...] = ()


class AcpAgentUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    status: AcpUsageStatus
    groups: tuple[AcpUsageGroup, ...] = ()
    description: str | None = None
    observed_at: datetime | None = None
    checked_at: datetime
    error: str | None = None


def _clean_text(value: object, *, limit: int = 512) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text[:limit]


def _reset_at(value: object) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        return datetime.fromtimestamp(value, UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if parsed.timestamp() <= 0:
        return None
    return parsed.astimezone(UTC)


def _bounded_fraction(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0.0
    try:
        parsed = float(value)
    except ValueError:
        return 0.0
    if parsed != parsed:  # NaN
        return 0.0
    return max(0.0, min(1.0, parsed))


def parse_acp_usage(payload: object, *, now: datetime | None = None) -> AcpAgentUsage:
    """Parse the structured quota snapshot emitted by ``agy usage --json``."""
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    if isinstance(payload, Mapping) and str(payload.get("status", "")).upper() == "ERROR":
        diagnostic = " ".join(part for part in (payload.get("error"), payload.get("response")) if isinstance(part, str))
        status, message = _classify_usage_error(diagnostic, 1)
        return AcpAgentUsage(status=status, checked_at=timestamp, error=message)
    root: object = payload
    if isinstance(root, Mapping) and isinstance(root.get("command"), Mapping):
        root = root["command"]
    data = root.get("data", root) if isinstance(root, Mapping) else None
    if not isinstance(data, Mapping):
        raise ValueError("usage payload has no data")
    raw_groups = data.get("groups")
    if not isinstance(raw_groups, list):
        raise ValueError("usage payload has no groups")
    groups: list[AcpUsageGroup] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, Mapping):
            continue
        raw_buckets = raw_group.get("buckets")
        if not isinstance(raw_buckets, list):
            continue
        buckets: list[AcpUsageBucket] = []
        for raw_bucket in raw_buckets:
            if not isinstance(raw_bucket, Mapping):
                continue
            bucket_id = _clean_text(raw_bucket.get("id"), limit=128)
            if not bucket_id:
                continue
            label = (
                _clean_text(raw_bucket.get("name"), limit=128)
                or _clean_text(raw_bucket.get("label"), limit=128)
                or bucket_id
            )
            window = _clean_text(raw_bucket.get("window"), limit=64) or bucket_id
            buckets.append(
                AcpUsageBucket(
                    id=bucket_id,
                    label=label,
                    window=window,
                    remaining_percent=round(_bounded_fraction(raw_bucket.get("remaining_fraction")) * 100, 2),
                    reset_at=_reset_at(raw_bucket.get("reset_time")),
                    description=_clean_text(raw_bucket.get("description"), limit=512),
                )
            )
        if not buckets:
            continue
        groups.append(
            AcpUsageGroup(
                name=_clean_text(raw_group.get("name"), limit=128) or "Antigravity",
                description=_clean_text(raw_group.get("description"), limit=512),
                buckets=tuple(buckets),
            )
        )
    return AcpAgentUsage(
        status="ready",
        groups=tuple(groups),
        description=_clean_text(data.get("description"), limit=1024),
        observed_at=timestamp,
        checked_at=timestamp,
    )


class AcpUsageCache:
    """Process-local TTL cache with single-flight coalescing and stale-while-error retention."""

    def __init__(
        self,
        *,
        ttl_seconds: float = ACP_USAGE_TTL_SECONDS,
        debounce_seconds: float = ACP_USAGE_REFRESH_DEBOUNCE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.debounce_seconds = debounce_seconds
        self._clock = clock
        self._entries: dict[str, tuple[float, AcpAgentUsage]] = {}
        self._inflight: dict[str, tuple[int, asyncio.Task[AcpAgentUsage]]] = {}
        self._generation = 0
        self._lock = asyncio.Lock()

    def invalidate(self, key: str | None = None) -> None:
        self._generation += 1
        if key is None:
            self._entries.clear()
            self._inflight.clear()
        else:
            self._entries.pop(key, None)
            self._inflight.pop(key, None)

    async def get(
        self, key: str, probe: Callable[[], Awaitable[AcpAgentUsage]], *, force: bool = False
    ) -> AcpAgentUsage:
        now = self._clock()
        async with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                checked_mono, cached = entry
                age = now - checked_mono
                if not force and age < self.ttl_seconds:
                    return cached
                if force and age < self.debounce_seconds:
                    return cached
            inflight = self._inflight.get(key)
            if inflight is not None and inflight[0] == self._generation:
                task = inflight[1]
            else:
                generation = self._generation
                task = asyncio.create_task(self._run_probe(key, generation, probe))
                self._inflight[key] = (generation, task)
        return await asyncio.shield(task)

    async def _run_probe(
        self, key: str, generation: int, probe: Callable[[], Awaitable[AcpAgentUsage]]
    ) -> AcpAgentUsage:
        try:
            result = await probe()
        finally:
            async with self._lock:
                current = self._inflight.get(key)
                if current is not None and current[0] == generation:
                    self._inflight.pop(key, None)
        finished_mono = self._clock()
        async with self._lock:
            if generation != self._generation:
                return result
            previous = self._entries.get(key)
            previous_snapshot = previous[1] if previous is not None else None
            if result.status == "ready":
                self._entries[key] = (finished_mono, result)
                return result
            if result.status == "unavailable" and previous_snapshot is not None and previous_snapshot.groups:
                merged = result.model_copy(
                    update={
                        "groups": previous_snapshot.groups,
                        "description": previous_snapshot.description,
                        "observed_at": previous_snapshot.observed_at,
                    }
                )
                self._entries[key] = (finished_mono, merged)
                return merged
            # Clear stale quota groups for auth/API-key/unsupported/missing or when no prior groups exist.
            self._entries[key] = (finished_mono, result)
            return result


def _classify_usage_error(diagnostic: str, returncode: int | None) -> tuple[AcpUsageStatus, str]:
    text = diagnostic.lower()
    if (
        "gemini_api_key" in text
        or "aistudio.google.com" in text
        or "ai studio" in text
        or "api key" in text
        or (returncode == 2 and "quota" in text and "key" in text)
    ):
        return "api_key", "Quota is not available when using a Gemini API key. Check usage in Google AI Studio."
    if any(
        needle in text
        for needle in (
            "sign in",
            "log in",
            "login",
            "not signed in",
            "not authenticated",
            "authentication required",
            "unauthenticated",
            "verify your account",
            "not eligible",
            "eligibility",
        )
    ):
        return "auth_required", "Sign in to the Antigravity CLI on this Host to view quota."
    if (
        "unknown command" in text
        or "unknown subcommand" in text
        or ("usage" in text and any(needle in text for needle in ("unrecognized", "invalid", "not found", "unknown")))
    ):
        return "unsupported", "Upgrade the Antigravity CLI to v1.5.22 or newer to view quota."
    return "unavailable", "Antigravity quota is temporarily unavailable."


class _QuotaProbeProtocol(asyncio.subprocess.SubprocessStreamProtocol):
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(limit=65536, loop=loop)
        self.closed = asyncio.Event()

    def connection_lost(self, exc: Exception | None) -> None:
        super().connection_lost(exc)
        self.closed.set()


async def _terminate_process(transport: asyncio.SubprocessTransport, protocol: _QuotaProbeProtocol) -> None:
    if os.name == "posix" and transport.get_returncode() is None:
        with suppress(ProcessLookupError):
            os.killpg(transport.get_pid(), signal.SIGKILL)
    # Waiting for the launcher to exit does not close pipes inherited by a child.
    transport.close()
    with CancelScope(shield=True), suppress(TimeoutError):
        async with asyncio.timeout(ACP_CLOSE_SECONDS):
            await protocol.closed.wait()


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> bytes:
    chunks: list[bytes] = []
    remaining = limit + 1
    while remaining > 0:
        chunk = await stream.read(min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


async def probe_acp_usage(resource: AcpAgentResource, cwd: str) -> AcpAgentUsage:
    if resource.preset != "antigravity":
        raise HarnessUiError("Quota usage is supported only for Antigravity ACP agents.", code="acp_usage_unsupported")
    transport, availability = resolve_local_transport(resource, cwd, check_npx=False)
    checked = datetime.now(UTC)
    if availability == "missing":
        return AcpAgentUsage(
            status="executable_missing",
            checked_at=checked,
            error="Install the Antigravity CLI on this Host to view quota.",
        )
    command = [transport.executable, "--log-file", os.devnull, "usage", "--json"]
    subprocess_transport: asyncio.SubprocessTransport | None = None
    loop = asyncio.get_running_loop()
    protocol = _QuotaProbeProtocol(loop)
    try:
        async with asyncio.timeout(ACP_USAGE_TIMEOUT_SECONDS):
            subprocess_transport, _ = await loop.subprocess_exec(
                lambda: protocol,
                *command,
                cwd=transport.cwd,
                env=transport.environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=(os.name == "posix"),
            )
            assert protocol.stdout is not None and protocol.stderr is not None
            stdout, stderr = await asyncio.gather(
                _read_bounded(protocol.stdout, ACP_USAGE_MAX_OUTPUT_BYTES),
                _read_bounded(protocol.stderr, ACP_USAGE_MAX_OUTPUT_BYTES),
            )
            if len(stdout) > ACP_USAGE_MAX_OUTPUT_BYTES or len(stderr) > ACP_USAGE_MAX_OUTPUT_BYTES:
                await _terminate_process(subprocess_transport, protocol)
                return AcpAgentUsage(
                    status="unavailable",
                    checked_at=checked,
                    error="Antigravity quota response was too large.",
                )
            await protocol.closed.wait()
            returncode = subprocess_transport.get_returncode()
        if returncode != 0:
            diagnostic = stderr.decode("utf-8", "replace") + "\n" + stdout.decode("utf-8", "replace")
            status, message = _classify_usage_error(diagnostic, returncode)
            return AcpAgentUsage(status=status, checked_at=checked, error=message)
        try:
            return parse_acp_usage(json.loads(stdout), now=checked)
        except (ValueError, TypeError, json.JSONDecodeError):
            return AcpAgentUsage(
                status="unavailable",
                checked_at=checked,
                error="Antigravity quota returned invalid data.",
            )
    except FileNotFoundError:
        return AcpAgentUsage(
            status="executable_missing",
            checked_at=checked,
            error="Install the Antigravity CLI on this Host to view quota.",
        )
    except TimeoutError:
        if subprocess_transport is not None:
            await _terminate_process(subprocess_transport, protocol)
        return AcpAgentUsage(
            status="unavailable",
            checked_at=checked,
            error="Antigravity quota check timed out.",
        )
    except asyncio.CancelledError:
        if subprocess_transport is not None:
            await _terminate_process(subprocess_transport, protocol)
        raise
    except OSError:
        if subprocess_transport is not None:
            await _terminate_process(subprocess_transport, protocol)
        return AcpAgentUsage(
            status="unavailable",
            checked_at=checked,
            error="Antigravity quota is temporarily unavailable.",
        )
