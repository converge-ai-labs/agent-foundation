"""Classify Service journeys without starting fixtures or importing test modules."""

from dataclasses import dataclass

KUBERNETES_LANES = frozenset({"kubernetes-storage", "kubernetes-recovery"})
SERVICE_LANES = frozenset({"memory-recovery", "other", "docker"})
LANES = SERVICE_LANES | KUBERNETES_LANES


@dataclass(frozen=True)
class Journey:
    nodeid: str
    lane: str | None = None
    kubernetes: bool = False
    hosted: str | None = None

    def ci_lane(self) -> str | None:
        if self.hosted is not None:
            return None
        lane = self.lane or "other"
        allowed = KUBERNETES_LANES if self.kubernetes else SERVICE_LANES
        if lane not in allowed:
            raise ValueError(f"{self.nodeid} has no valid CI lane: {lane}")
        return lane

    def enabled(self, *, lane: str | None, hosted: bool, named: set[str], markers: set[str]) -> bool:
        if lane is not None:
            return self.ci_lane() == lane
        if self.hosted is not None:
            return hosted or self.hosted in named
        return not self.kubernetes or "kubernetes" in named | markers
