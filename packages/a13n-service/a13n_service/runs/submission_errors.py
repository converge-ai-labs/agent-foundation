"""Error and backoff rules for native Inbox submission, not provider calls or Run execution."""

import math
import random
import re
from datetime import datetime, timedelta

from psycopg import OperationalError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from a13n_service.infra.errors import RETRY_AFTER, ServiceError

# Only these conflicts describe capacity or a lifecycle transition that can resolve without editing input.
_TRANSIENT_CONFLICTS = {("workspace", "environment_limit"), ("browser", "browser_preparing")}
# Transaction rollback, lock/statement timeout, server shutdown/recovery and connection capacity.
_TRANSIENT_SQLSTATES = {"40001", "40P01", "55P03", "57014", "57P01", "57P02", "57P03", "53300"}
_REASON = re.compile(r"[a-z][a-z0-9_]{0,95}\Z")


def is_transient(error: Exception) -> bool:
    """Retry the whole short transaction only for an identified temporary refusal."""
    if isinstance(error, ServiceError):
        return error.code in {"unavailable", "rate_limited", "request_timeout"} or (
            error.code == "conflict"
            and isinstance(error.details.get("kind"), str)
            and isinstance(error.details.get("reason"), str)
            and (error.details.get("kind"), error.details.get("reason")) in _TRANSIENT_CONFLICTS
        )
    if isinstance(error, (TimeoutError, PoolTimeout)):
        return True
    if isinstance(error, DBAPIError):
        state = getattr(error.orig, "sqlstate", None)
        return (
            error.connection_invalidated
            or (isinstance(state, str) and (state.startswith("08") or state in _TRANSIENT_SQLSTATES))
            or (state is None and isinstance(error.orig, OperationalError))
        )
    return False


def is_internal(error: Exception) -> bool:
    return not isinstance(error, ServiceError) or error.code == "internal"


def label(error: Exception) -> str:
    """Persist codes and bounded machine reasons, never exception messages, SQL or provider details."""
    if isinstance(error, ServiceError):
        reason = error.details.get("reason")
        return f"{error.code}:{reason}" if isinstance(reason, str) and _REASON.fullmatch(reason) else error.code
    if isinstance(error, DBAPIError):
        return "database_conflict" if is_transient(error) else "database_error"
    if isinstance(error, (TimeoutError, PoolTimeout)):
        return "request_timeout"
    return "internal"


def retry_at(error: Exception, attempts: int, current: datetime) -> datetime:
    """Bound exponential backoff, but never shorten a valid Retry-After; use the caller's database clock."""
    delay = min(300, 5 * 2 ** min(max(attempts - 1, 0), 6)) * random.uniform(0.8, 1)
    hint = error.details.get(RETRY_AFTER) if isinstance(error, ServiceError) else None
    if isinstance(hint, (int, float)) and not isinstance(hint, bool) and 0 <= hint < math.inf:
        delay = max(delay, hint)
    latest = datetime.max.replace(tzinfo=current.tzinfo)
    if delay >= (latest - current).total_seconds():
        return latest
    return current + timedelta(seconds=delay)
