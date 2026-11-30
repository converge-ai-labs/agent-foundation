"""Conservative resident byte accounting for detached JSON and Pydantic value trees."""

from sys import getsizeof

from pydantic import BaseModel


def retained_size(value: object) -> int:
    """Count containers and scalars, charging repeated references to each owner."""
    size = getsizeof(value)
    if isinstance(value, BaseModel):
        return size + retained_size(value.__dict__) + retained_size(value.model_fields_set)
    if isinstance(value, dict):
        return size + sum(retained_size(key) + retained_size(entry) for key, entry in value.items())
    if isinstance(value, (tuple, list, set, frozenset)):
        return size + sum(retained_size(entry) for entry in value)
    return size
