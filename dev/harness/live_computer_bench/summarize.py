"""Aggregate benchmark JSONL as JSON or a Markdown report."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import mean, median
from typing import Any

from .models import TOKEN_KEYS


def read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            required = {
                "model",
                "arm",
                "tier",
                "first_try_valid",
                "first_try_hit",
                "final_hit",
                "repairs",
                "repair_recovered",
            }
            if (
                not isinstance(row, dict)
                or not required <= row.keys()
                or row["tier"] not in {"L1", "L2", "L3", "L4"}
                or not ({"work_calls", "rounds", "codeact_used"} <= row.keys() or "turns" in row)
            ):
                raise ValueError(f"{path}:{index}: invalid benchmark row")
            rows.append(row)
    return rows


def aggregate(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for tier in (row["tier"], "all"):
            groups[row["model"], row["arm"], tier].append(row)
    report = []
    for (model, arm, tier), samples in sorted(groups.items()):
        errors: Counter[str] = Counter()
        mismatches: Counter[str] = Counter()
        for row in samples:
            errors.update(row.get("error_taxonomy", {}))
            if detail := row.get("mismatch_detail"):
                mismatches[detail["reason"]] += 1
        rounds = [row["rounds"] for row in samples if "rounds" in row]
        codeact = [row["codeact_used"] for row in samples if "codeact_used" in row]
        repairing = [row for row in samples if row["repairs"] > 0]
        stats = {
            "model": model,
            "arm": arm,
            "tier": tier,
            "n": len(samples),
            "first_try_valid_rate": mean(row["first_try_valid"] for row in samples),
            "first_try_hit_rate": mean(row["first_try_hit"] for row in samples),
            "final_hit_rate": mean(row["final_hit"] for row in samples),
            "mean_work_calls": mean(row["work_calls"] if "work_calls" in row else row["turns"] for row in samples),
            "mean_rounds": mean(rounds) if rounds else None,
            "codeact_used_rate": mean(codeact) if codeact else None,
            "repairs": sum(row["repairs"] for row in samples),
            "repair_recovery_rate": mean(row["repair_recovered"] for row in repairing) if repairing else None,
            "error_taxonomy": dict(sorted(errors.items())),
            "mismatch_reasons": dict(sorted(mismatches.items())),
        }
        for timer in ("e2e_ms", "total_ms"):
            values = [value for row in samples if (value := row.get(timer)) is not None]
            stats[f"median_{timer}"] = median(values) if values else None
        for token in TOKEN_KEYS:
            values = [value for row in samples if (value := row.get(token)) is not None]
            stats[token] = sum(values) if values else None
            stats[f"{token}_observed_n"] = len(values)
        report.append(stats)
    return report


def markdown(report: Sequence[dict[str, Any]]) -> str:
    def fmt(value: float | None, *, percent: bool = False) -> str:
        if value is None:
            return "—"
        return f"{value:.1%}" if percent else f"{value:.1f}"

    def table(headers: list[str], rows: Iterable[list[str]]) -> str:
        def row(values: list[str]) -> str:
            return "| " + " | ".join(values) + " |"

        return "\n".join([row(headers), row(["---"] * len(headers)), *(row(values) for values in rows)])

    def scope(item: dict[str, Any]) -> list[str]:
        return [item[key] for key in ("model", "arm", "tier")]

    def tokens(item: dict[str, Any], key: str) -> str:
        value = item[key]
        return "—" if value is None else f"{value:,} ({item[f'{key}_observed_n']}/{item['n']})"

    heading = ["Model", "Arm", "Tier"]
    rates = ["first_try_valid_rate", "first_try_hit_rate", "final_hit_rate"]
    performance = table(
        [
            *heading,
            "n",
            "First valid",
            "First hit",
            "Final hit",
            "Mean work calls",
            "Mean rounds",
            "Used CodeAct",
            "Repairs",
            "Recovered",
            "Median e2e ms",
            "Median total ms",
        ],
        (
            [
                *scope(item),
                str(item["n"]),
                *(fmt(item[key], percent=True) for key in rates),
                fmt(item["mean_work_calls"]),
                fmt(item["mean_rounds"]),
                fmt(item["codeact_used_rate"], percent=True),
                str(item["repairs"]),
                fmt(item["repair_recovery_rate"], percent=True),
                fmt(item["median_e2e_ms"]),
                fmt(item["median_total_ms"]),
            ]
            for item in report
        ),
    )
    observability = table(
        [*heading, "Input tokens", "Cached tokens", "Output tokens", "Error taxonomy", "Mismatch reasons"],
        (
            [
                *scope(item),
                *(tokens(item, key) for key in TOKEN_KEYS),
                *(
                    ", ".join(f"`{key}`: {count}" for key, count in item[field].items()) or "—"
                    for field in ("error_taxonomy", "mismatch_reasons")
                ),
            ]
            for item in report
        ),
    )
    return (
        "# Live Computer Use benchmark\n\n## Outcomes and latency\n\n"
        + performance
        + "\n\n## Observed usage and errors\n\nToken totals show observed sessions / group size. `—` means unreported or not applicable.\n\n"
        + observability
        + "\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", type=Path, nargs="+", help="One or more benchmark result files")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    args = parser.parse_args()
    report = aggregate(row for path in args.jsonl for row in read_rows(path))
    print(
        json.dumps(report, indent=2) if args.format == "json" else markdown(report),
        end="\n" if args.format == "json" else "",
    )


if __name__ == "__main__":
    main()
