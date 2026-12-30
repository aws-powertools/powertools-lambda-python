"""DataclassSerializer must save results with non-JSON-native fields and rebuild them on replay."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Mapping, MutableMapping, MutableSequence, MutableSet, Sequence  # noqa: TC003 - read at runtime
from collections.abc import Set as AbstractSet  # noqa: TC003
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum, IntEnum

import pytest

from aws_lambda_powertools.utilities.idempotency import IdempotencyConfig, idempotent_function
from aws_lambda_powertools.utilities.idempotency.exceptions import IdempotencyItemAlreadyExistsError
from aws_lambda_powertools.utilities.idempotency.persistence.base import BasePersistenceLayer, DataRecord
from aws_lambda_powertools.utilities.idempotency.serialization.dataclass import DataclassSerializer


class InMemoryPersistenceLayer(BasePersistenceLayer):
    """Stores the serialized record the way a real table would, so replay reads back what was saved."""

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


class Color(Enum):
    RED = "red"


@dataclasses.dataclass
class Item:
    sku: str
    shipped_on: date


@dataclasses.dataclass
class Order:
    id: uuid.UUID
    created: datetime
    item: Item
    items: list[Item]
    color: Color
    total: Decimal
    coupon: Item | None = None
    by_name: dict[str, Item] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Receipt:
    number: str
    note: str | None = None


class Priority(IntEnum):
    HIGH = 1


class Size(str, Enum):
    SMALL = "small"


@dataclasses.dataclass
class StrEnumKeys:
    values: dict[Size, str]


@dataclasses.dataclass(frozen=True)
class Tag:
    name: str


@dataclasses.dataclass(frozen=True)
class Total:
    amount: int
    doubled: int = dataclasses.field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "doubled", self.amount * 2)


@dataclasses.dataclass
class Invoice:
    total: Total
    reference: str = dataclasses.field(init=False, default="")


def _build_invoice() -> Invoice:
    invoice = Invoice(total=Total(amount=1))
    invoice.reference = "set-after-init"
    return invoice


@dataclasses.dataclass
class Card:
    number: str


@dataclasses.dataclass
class Bank:
    iban: str


@dataclasses.dataclass
class Quote:
    id: str
    note: str = ""


@dataclasses.dataclass
class PaidQuote:
    id: str
    note: str = ""
    fee: int = 0


@dataclasses.dataclass
class CardOrBank:
    method: Card | Bank


@dataclasses.dataclass
class QuoteOrPaidQuote:
    quote: Quote | PaidQuote


@dataclasses.dataclass
class PaidQuoteOrQuote:
    quote: PaidQuote | Quote | None


@dataclasses.dataclass
class Scheduled:
    due: date


@dataclasses.dataclass
class DictOrScheduled:
    payload: dict[str, str] | Scheduled


@dataclasses.dataclass
class DatetimeOrDate:
    when: datetime | date


@dataclasses.dataclass
class DateOrDatetime:
    when: date | datetime


@dataclasses.dataclass
class IntKeys:
    values: dict[int, str]


@dataclasses.dataclass
class FloatKeys:
    values: dict[float, str]


@dataclasses.dataclass
class BoolKeys:
    values: dict[bool, str]


@dataclasses.dataclass
class IntEnumKeys:
    values: dict[Priority, str]


@dataclasses.dataclass
class SequenceField:
    values: Sequence[Card]


@dataclasses.dataclass
class MutableSequenceField:
    values: MutableSequence[Card]


@dataclasses.dataclass
class MappingField:
    values: Mapping[str, Card]


@dataclasses.dataclass
class MutableMappingField:
    values: MutableMapping[int, Card]


@dataclasses.dataclass
class SetField:
    values: AbstractSet[Tag]


@dataclasses.dataclass
class MutableSetField:
    values: MutableSet[date]


def _build_order() -> Order:
    return Order(
        id=uuid.UUID("12345678-1234-5678-1234-567812345678"),
        created=datetime(2026, 1, 1, 10, 30, tzinfo=timezone.utc),
        item=Item(sku="a", shipped_on=date(2026, 1, 2)),
        items=[Item(sku="b", shipped_on=date(2026, 1, 3))],
        color=Color.RED,
        total=Decimal("19.90"),
        coupon=Item(sku="c", shipped_on=date(2026, 1, 4)),
        by_name={"k": Item(sku="d", shipped_on=date(2026, 1, 5))},
    )


def _decorate(function, persistence_layer, output_serializer=DataclassSerializer):
    config = IdempotencyConfig(use_local_cache=False)
    config.register_lambda_context(FakeLambdaContext())
    return idempotent_function(
        function,
        data_keyword_argument="order",
        persistence_store=persistence_layer,
        config=config,
        output_serializer=output_serializer,
    )


def test_dataclass_serializer_saves_and_replays_non_json_native_fields():
    # GIVEN a function returning a dataclass with UUID, datetime, date, Enum, Decimal and nested dataclasses
    calls = []

    def process(order: dict) -> Order:
        calls.append(order)
        return _build_order()

    persistence_layer = InMemoryPersistenceLayer()
    decorated = _decorate(process, persistence_layer)

    # WHEN the same payload is sent twice
    first = decorated(order={"id": 1})
    second = decorated(order={"id": 1})

    # THEN the first result is saved as COMPLETED instead of raising
    assert [record.status for record in persistence_layer.records.values()] == ["COMPLETED"]

    # AND the second call replays the stored result without running the function again
    assert len(calls) == 1

    # AND the replayed value equals the original, nested dataclasses included
    assert first == _build_order()
    assert second == first
    assert isinstance(second.item, Item)
    assert isinstance(second.items[0], Item)
    assert isinstance(second.coupon, Item)
    assert isinstance(second.by_name["k"], Item)


def test_dataclass_serializer_replays_plain_string_fields_unchanged():
    # GIVEN a dataclass with only plain fields, as before this change
    def process(order: dict) -> Receipt:
        return Receipt(number="42", note="2026-01-01")

    decorated = _decorate(process, InMemoryPersistenceLayer())

    # WHEN it is replayed
    first = decorated(order={"id": 1})
    second = decorated(order={"id": 1})

    # THEN string values that merely look like dates are not converted
    assert first == second == Receipt(number="42", note="2026-01-01")


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(_build_invoice(), id="init-false-fields"),
        pytest.param(CardOrBank(method=Card(number="1")), id="union-first-dataclass"),
        pytest.param(CardOrBank(method=Bank(iban="X")), id="union-second-dataclass"),
        pytest.param(QuoteOrPaidQuote(quote=Quote(id="x")), id="union-subset-first"),
        pytest.param(QuoteOrPaidQuote(quote=PaidQuote(id="x")), id="union-superset-second"),
        pytest.param(PaidQuoteOrQuote(quote=Quote(id="x")), id="union-subset-second"),
        pytest.param(PaidQuoteOrQuote(quote=PaidQuote(id="x")), id="union-superset-first"),
        pytest.param(DictOrScheduled(payload={"due": "TBD"}), id="union-dict-before-dataclass"),
        pytest.param(DictOrScheduled(payload={"due": "2026-12-23"}), id="union-dict-before-dataclass-date-like"),
        pytest.param(DatetimeOrDate(when=date(2024, 1, 1)), id="datetime-or-date-with-date"),
        pytest.param(DatetimeOrDate(when=datetime(2024, 1, 1)), id="datetime-or-date-with-datetime"),
        pytest.param(DateOrDatetime(when=date(2024, 1, 1)), id="date-or-datetime-with-date"),
        pytest.param(DateOrDatetime(when=datetime(2024, 1, 1)), id="date-or-datetime-with-datetime"),
        pytest.param(IntKeys(values={2024: "a"}), id="int-keys"),
        pytest.param(FloatKeys(values={1.5: "a"}), id="float-keys"),
        pytest.param(BoolKeys(values={False: "b", True: "a"}), id="bool-keys"),
        pytest.param(IntEnumKeys(values={Priority.HIGH: "a"}), id="int-enum-keys"),
        pytest.param(StrEnumKeys(values={Size.SMALL: "a"}), id="str-enum-keys"),
        pytest.param(SequenceField(values=[Card(number="1")]), id="sequence"),
        pytest.param(MutableSequenceField(values=[Card(number="1")]), id="mutable-sequence"),
        pytest.param(MappingField(values={"a": Card(number="1")}), id="mapping"),
        pytest.param(MutableMappingField(values={1: Card(number="1")}), id="mutable-mapping"),
        pytest.param(SetField(values={Tag(name="a")}), id="set"),
        pytest.param(MutableSetField(values={date(2024, 1, 1)}), id="mutable-set"),
    ],
)
def test_dataclass_serializer_replays_the_same_result(result):
    # GIVEN a function returning a dataclass
    calls = []

    def process(order: dict):
        calls.append(order)
        return result

    decorated = _decorate(process, InMemoryPersistenceLayer(), DataclassSerializer(model=type(result)))

    # WHEN the same payload is sent twice
    first = decorated(order={"id": 1})
    second = decorated(order={"id": 1})

    # THEN the replay has the same values and types as the first result
    assert len(calls) == 1
    assert repr(second) == repr(first)
