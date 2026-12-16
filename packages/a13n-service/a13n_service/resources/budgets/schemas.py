"""Budget policy inputs. Semantic validation also uses the stored target and schedule on PATCH."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.ids import ObjectId

type BudgetScope = Literal["workspace", "agent", "service_account"]
type BudgetPeriod = Literal["day", "month"]
type BudgetMetric = Literal["usd", "tokens"]
type BudgetMode = Literal["notify", "block"]
type BudgetState = Literal["normal", "warning", "exceeded", "disabled"]
Timezone = Annotated[str, Field(min_length=1, max_length=64)]
ResetDay = Annotated[int, Field(ge=1, le=28)]
ResetHour = Annotated[int, Field(ge=0, le=23)]
WarningPercent = Annotated[int, Field(ge=1, le=99)]
LimitAmount = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=6, allow_inf_nan=False)]


class BudgetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: BudgetScope
    agent_id: ObjectId | None = None
    principal_id: ObjectId | None = None
    period: BudgetPeriod
    timezone: Timezone = "UTC"
    reset_day: ResetDay | MISSING | None = MISSING
    reset_hour: ResetHour = 0
    metric: BudgetMetric
    limit_amount: LimitAmount
    warning_percent: WarningPercent | None = 80
    mode: BudgetMode
    enabled: bool = True


class BudgetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: BudgetPeriod | MISSING = MISSING
    timezone: Timezone | MISSING = MISSING
    reset_day: ResetDay | MISSING | None = MISSING
    reset_hour: ResetHour | MISSING = MISSING
    limit_amount: LimitAmount | MISSING = MISSING
    warning_percent: WarningPercent | MISSING | None = MISSING
    mode: BudgetMode | MISSING = MISSING
    enabled: bool | MISSING = MISSING
