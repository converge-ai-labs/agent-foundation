"""Native submission distinguishes retry-safe outages from invalid input and broken code."""

from datetime import UTC, datetime, timedelta

import pytest
from a13n_service.infra.errors import RETRY_AFTER, ServiceError, conflict, rate_limited
from a13n_service.runs import submission_errors as errors
from psycopg import OperationalError
from psycopg.errors import DeadlockDetected, ForeignKeyViolation, InvalidPassword, QueryCanceled, UndefinedTable
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout


@pytest.mark.parametrize(
    "error, transient",
    [
        (rate_limited("busy", 60), True),
        (ServiceError("unavailable", "busy"), True),
        (ServiceError("request_timeout", "timeout"), True),
        (conflict("workspace", "w", "environment_limit"), True),
        (conflict("browser", "b", "browser_preparing"), True),
        (conflict("thread", "t", "archived"), False),
        (conflict("thread", "t", "initial_run_not_accepted"), False),
        (ServiceError("invalid_argument", "bad input"), False),
        (ServiceError("forbidden", "revoked"), False),
        (ServiceError("internal", "broken"), False),
        (RuntimeError("broken"), False),
        (TimeoutError(), True),
        (PoolTimeout(), True),
    ],
)
def test_business_errors_and_unknown_failures(error, transient):
    assert errors.is_transient(error) is transient


@pytest.mark.parametrize(
    "cause, transient",
    [
        (DeadlockDetected(), True),
        (QueryCanceled(), True),
        (OperationalError("connection failed"), True),
        (ForeignKeyViolation(), False),
        (UndefinedTable(), False),
        (InvalidPassword(), False),
    ],
)
def test_database_failures_are_not_all_transient(cause, transient):
    error = DBAPIError("private SQL", {"secret": "private"}, cause)
    assert errors.is_transient(error) is transient
    assert errors.label(error) == ("database_conflict" if transient else "database_error")
    disconnected = DBAPIError(None, None, Exception(), connection_invalidated=True)
    assert errors.is_transient(disconnected)


@pytest.mark.parametrize("hint", [None, True, -1, "600", [], {}, float("nan"), float("inf")])
def test_invalid_retry_after_uses_bounded_backoff(hint):
    current = datetime(2026, 1, 1, tzinfo=UTC)
    error = ServiceError("rate_limited", "private", {RETRY_AFTER: hint})
    delay = (errors.retry_at(error, 1, current) - current).total_seconds()
    assert 4 <= delay <= 5
    delay = (errors.retry_at(error, 10000, current) - current).total_seconds()
    assert 240 <= delay <= 300


def test_retry_after_is_a_floor_even_above_backoff_cap():
    current = datetime(2026, 1, 1, tzinfo=UTC)
    assert errors.retry_at(rate_limited("busy", 600), 100, current) == current + timedelta(seconds=600)
    # A provider hint cannot overflow the timestamp or turn failure recording into another failure.
    assert errors.retry_at(rate_limited("busy", 10**1000), 1, current) == datetime.max.replace(tzinfo=UTC)


def test_failure_labels_preserve_machine_reason_without_messages_or_arbitrary_details():
    assert errors.label(conflict("thread", "private", "archived")) == "conflict:archived"
    assert errors.label(conflict("thread", "private", "private payload")) == "conflict"
    assert errors.label(RuntimeError("private payload")) == "internal"


@pytest.mark.parametrize(
    "error, reason",
    [
        (ServiceError("forbidden", "revoked"), "authority_invalid"),
        (ServiceError("disabled", "archived", {"kind": "workspace"}), "target_invalid"),
        (conflict("thread", "current", "archived"), "target_invalid"),
        (conflict("thread", "current", "run_configuration_immutable"), None),
        (conflict("thread", "old", "archived"), None),
        (ServiceError("not_found", "gone", {"kind": "session", "id": "old"}), None),
        (ServiceError("not_found", "gone", {"kind": "asset", "id": "input"}), None),
        (ServiceError("invalid_argument", "bad input"), None),
    ],
)
def test_only_persistent_current_target_errors_pause_future_schedules(error, reason):
    from a13n_service.runs.schedules.dispatch import _pause_reason
    from a13n_service.runs.schedules.tables import ScheduleRow

    row = ScheduleRow(session_id="current_session", thread_id="current")
    assert _pause_reason(error, row) == reason
