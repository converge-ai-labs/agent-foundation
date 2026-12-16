"""Price a generation against the captured policy of the Model that selected it."""

from collections.abc import Iterable
from hashlib import sha256
from types import MappingProxyType

from a13n_harness.pricing import AbstractModelCostCapability, ModelCostInput, ModelCostQuote

from a13n_service.resources.models.service import ResolvedModel


class ModelPricingCapability(AbstractModelCostCapability):
    def __init__(self, models: Iterable[ResolvedModel], *, default_model_key: str | None = None) -> None:
        self._default_model_key = default_model_key
        entries = {model.key: (model.pricing, model.pricing_source) for model in models if model.pricing is not None}
        self._entries = MappingProxyType(entries)
        payload = "\n".join(
            f"{key}:{source}:{entry.model_dump_json()}" for key, (entry, source) in sorted(entries.items())
        )
        self._revision = "service-model-pricing-" + sha256(payload.encode()).hexdigest()[:24]

    @property
    def revision(self) -> str:
        return self._revision

    def quote(self, value: ModelCostInput) -> ModelCostQuote | None:
        key = value.selected_model_id if value.selected_model_id is not None else self._default_model_key
        selected = self._entries.get(key) if key is not None else None
        if selected is None:
            return None
        entry, source = selected
        return entry.quote(value, source=source, revision=self.revision)
