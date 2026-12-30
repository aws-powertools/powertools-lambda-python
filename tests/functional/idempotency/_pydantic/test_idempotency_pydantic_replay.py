"""PydanticSerializer must store results in a shape the model can read back on replay."""

from __future__ import annotations

import pytest
from pydantic import VERSION, BaseModel, ConfigDict, Field, Json, computed_field

from aws_lambda_powertools.utilities.idempotency import IdempotencyConfig, idempotent_function
from aws_lambda_powertools.utilities.idempotency.exceptions import IdempotencyItemAlreadyExistsError
from aws_lambda_powertools.utilities.idempotency.persistence.base import BasePersistenceLayer, DataRecord
from aws_lambda_powertools.utilities.idempotency.serialization.pydantic import PydanticSerializer

# Needs model_validate(by_name=True)
requires_validate_by_name = pytest.mark.skipif(
    tuple(int(part) for part in VERSION.split(".")[:2]) < (2, 11),
    reason="this Pydantic release cannot validate by field name",
)


class InMemoryPersistenceLayer(BasePersistenceLayer):
    def __init__(self):
        super().__init__()
        self.records: dict[str, DataRecord] = {}

    def _put_record(self, data_record: DataRecord) -> None:
        if data_record.idempotency_key in self.records:
            raise IdempotencyItemAlreadyExistsError
        self.records[data_record.idempotency_key] = data_record

    def _update_record(self, data_record: DataRecord) -> None:
        self.records[data_record.idempotency_key] = data_record

    def _get_record(self, idempotency_key) -> DataRecord:
        return self.records[idempotency_key]

    def _delete_record(self, data_record: DataRecord) -> None:
        self.records.pop(data_record.idempotency_key, None)


class FakeLambdaContext:
    def get_remaining_time_in_millis(self) -> int:
        return 1000


class DifferentAliases(BaseModel):
    amount: int = Field(validation_alias="inAmount", serialization_alias="outAmount")


class DifferentAliasesWithDefault(BaseModel):
    amount: int = Field(default=0, validation_alias="inAmount", serialization_alias="outAmount")


class ValidationAliasOnly(BaseModel):
    user: str = Field(default="nobody", validation_alias="userName")


class SerializationAliasOnly(BaseModel):
    user: str = Field(serialization_alias="userName")


class NestedAliases(BaseModel):
    order_id: str = Field(alias="orderId")
    lines: list[DifferentAliases]
    by_name: dict[str, DifferentAliases]


class ForbidExtraWithComputedField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: int

    @computed_field
    @property
    def doubled(self) -> int:
        return self.amount * 2


class JsonField(BaseModel):
    values: Json[list[int]]


def _replay(result):
    calls = []

    def process(order: dict):
        calls.append(order)
        return result

    config = IdempotencyConfig(use_local_cache=False)
    config.register_lambda_context(FakeLambdaContext())
    decorated = idempotent_function(
        process,
        data_keyword_argument="order",
        persistence_store=InMemoryPersistenceLayer(),
        config=config,
        output_serializer=PydanticSerializer(model=type(result)),
    )

    first = decorated(order={"id": 1})
    second = decorated(order={"id": 1})

    assert len(calls) == 1
    return first, second


@requires_validate_by_name
@pytest.mark.parametrize(
    "result",
    [
        pytest.param(DifferentAliases(inAmount=7), id="different-aliases"),
        pytest.param(DifferentAliasesWithDefault(inAmount=7), id="different-aliases-with-default"),
        pytest.param(ValidationAliasOnly(userName="bo"), id="validation-alias-only"),
        pytest.param(SerializationAliasOnly(user="bo"), id="serialization-alias-only"),
        pytest.param(
            NestedAliases(orderId="1", lines=[{"inAmount": 1}], by_name={"a": {"inAmount": 2}}),
            id="nested-aliases",
        ),
    ],
)
def test_pydantic_serializer_replays_models_with_validation_and_serialization_aliases(result):
    # GIVEN a model that can't validate its own dump by alias
    # WHEN the same payload is sent twice
    first, second = _replay(result)

    # THEN the replay has the same values as the first result
    assert second == first


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(ForbidExtraWithComputedField(amount=1), id="computed-field-with-extra-forbid"),
        pytest.param(JsonField(values="[1, 2]"), id="json-field"),
    ],
)
def test_pydantic_serializer_replays_models_with_computed_and_json_fields(result):
    # GIVEN a model whose plain dump is not valid input for the same model
    # WHEN the same payload is sent twice
    first, second = _replay(result)

    # THEN the replay has the same values as the first result
    assert second == first
