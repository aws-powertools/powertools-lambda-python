from __future__ import annotations

from inspect import isclass, signature
from typing import Any, get_origin

from pydantic import BaseModel

from aws_lambda_powertools.utilities.idempotency.exceptions import (
    IdempotencyModelTypeError,
    IdempotencyNoSerializationModelError,
)
from aws_lambda_powertools.utilities.idempotency.serialization.base import (
    BaseIdempotencyModelSerializer,
    BaseIdempotencySerializer,
)
from aws_lambda_powertools.utilities.idempotency.serialization.functions import get_actual_type

# Older Pydantic releases can't validate by field name
_VALIDATES_BY_NAME = "by_name" in signature(BaseModel.model_validate).parameters


def _has_split_aliases(value: Any) -> bool:
    """Whether any model in the value writes a field under an alias it doesn't read it back from."""
    if isinstance(value, BaseModel):
        model_fields = type(value).model_fields.values()
        if any(field.validation_alias != field.serialization_alias for field in model_fields):
            return True
        return _has_split_aliases(value.__dict__)
    if isinstance(value, dict):
        return any(_has_split_aliases(item) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_has_split_aliases(item) for item in value)
    return False


class PydanticSerializer(BaseIdempotencyModelSerializer):
    """Pydantic serializer for idempotency models"""

    def __init__(self, model: type[BaseModel]):
        """
        Parameters
        ----------
        model: Model
            Pydantic model to be used for serialization
        """
        self.__model: type[BaseModel] = model

    def to_dict(self, data: BaseModel) -> dict:
        # The result is stored as JSON, so dump JSON-compatible values; from_dict validates them back into the model.
        # Dump with aliases so the stored dict is what model_validate() accepts for models with field aliases.
        # Field names are used when the aliases differ; round_trip leaves computed fields out.
        by_alias = not (_VALIDATES_BY_NAME and _has_split_aliases(data))
        return data.model_dump(mode="json", by_alias=by_alias, round_trip=True)

    def from_dict(self, data: dict) -> BaseModel:
        if _VALIDATES_BY_NAME:
            return self.__model.model_validate(data, by_name=True)
        return self.__model.model_validate(data)

    @classmethod
    def instantiate(cls, model_type: Any) -> BaseIdempotencySerializer:
        model_type = get_actual_type(model_type=model_type)

        if model_type is None:
            raise IdempotencyNoSerializationModelError("No serialization model was supplied")

        if get_origin(model_type) is not None or not isclass(model_type) or not issubclass(model_type, BaseModel):
            raise IdempotencyModelTypeError("Model type is not inherited from pydantic BaseModel")

        return cls(model=model_type)
