"""Keep measured context, turn observations, and durable Thread totals separate."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from a13n_harness.events import UsageReportPayload
from a13n_harness.usage import ModelUsageRecord
from acp.schema import Usage
from pydantic import ValidationError

from a13n_harness_ui.storage.usage import unknown_acp_cache_counts
from a13n_harness_ui.surfaces import ContextUsageView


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
