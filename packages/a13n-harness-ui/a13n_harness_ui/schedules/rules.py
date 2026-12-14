"""Validated schedule rules shared by preview, creation, and the timer sweep."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .calendar import Calendar, local_timezone


class CronRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["cron"]
    expression: Annotated[str, Field(max_length=256)]
    timezone: Annotated[str, Field(max_length=128)] | None = None


class IntervalRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["interval"]
    interval_seconds: Annotated[int, Field(strict=True, ge=60, le=2**31 - 1)]


class OnceRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["once"]
    run_at: AwareDatetime


Rule = Annotated[CronRule | IntervalRule | OnceRule, Field(discriminator="kind")]


def normalize_rule(rule: Rule) -> Rule:
    if isinstance(rule, CronRule):
        calendar = Calendar.parse(rule.expression, rule.timezone if rule.timezone is not None else local_timezone())
        return CronRule(kind="cron", expression=calendar.expression, timezone=calendar.timezone.key)
    if isinstance(rule, OnceRule):
        return OnceRule(kind="once", run_at=rule.run_at.astimezone(UTC))
    return rule


def next_fire(rule: Rule, *, after: datetime, anchor: datetime) -> datetime | None:
    """First slot strictly after `after`. An interval starts one period after its anchor."""
    if isinstance(rule, CronRule):
        assert rule.timezone is not None
        return Calendar.parse(rule.expression, rule.timezone).next(after)
    if isinstance(rule, OnceRule):
        return rule.run_at if rule.run_at > after else None
    period = timedelta(seconds=rule.interval_seconds)
    return anchor + period * max(1, (after - anchor) // period + 1)


def latest_fire(rule: Rule, *, now: datetime, anchor: datetime, first: datetime) -> datetime:
    """Coalesce a due range to its last slot, preserving exact slot boundaries."""
    if isinstance(rule, CronRule):
        assert rule.timezone is not None
        return max(first, Calendar.parse(rule.expression, rule.timezone).previous(now + timedelta(microseconds=1)))
    if isinstance(rule, OnceRule):
        return first
    period = timedelta(seconds=rule.interval_seconds)
    return anchor + period * ((now - anchor) // period)


def preview(rule: Rule, *, now: datetime) -> tuple[Rule, tuple[datetime, ...]]:
    rule = normalize_rule(rule)
    result: list[datetime] = []
    after = now
    for _ in range(3):
        slot = next_fire(rule, after=after, anchor=now)
        if slot is None:
            break
        result.append(slot)
        after = slot
    return rule, tuple(result)
