"""A persistence layer shared by several functions must keep each function's records apart.

Regression tests for https://github.com/aws-powertools/powertools-lambda-python/issues/8971
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from aws_lambda_powertools.utilities.idempotency import idempotent_function
from aws_lambda_powertools.utilities.idempotency.exceptions import IdempotencyItemAlreadyExistsError
from aws_lambda_powertools.utilities.idempotency.persistence.base import BasePersistenceLayer, DataRecord


class InMemoryPersistenceLayer(BasePersistenceLayer):
    """Stores records in a dict the way a real table would, so replay reads back what was saved."""

    def __init__(self):
        super().__init__()
        self.records: dict[str, DataRecord] = {}
        self._records_lock = threading.Lock()

    def _put_record(self, data_record: DataRecord) -> None:
        with self._records_lock:
            if data_record.idempotency_key in self.records:
                raise IdempotencyItemAlreadyExistsError
            self.records[data_record.idempotency_key] = data_record

    def _update_record(self, data_record: DataRecord) -> None:
        with self._records_lock:
            self.records[data_record.idempotency_key] = data_record

    def _get_record(self, idempotency_key) -> DataRecord:
        with self._records_lock:
            return self.records[idempotency_key]

    def _delete_record(self, data_record: DataRecord) -> None:
        with self._records_lock:
            self.records.pop(data_record.idempotency_key, None)


def test_nested_functions_sharing_a_persistence_layer_keep_separate_records():
    # GIVEN two idempotent functions sharing one persistence layer, called with the same payload
    persistence_layer = InMemoryPersistenceLayer()
    calls = {"inner": 0, "outer": 0}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def inner(record):
        calls["inner"] += 1
        return {"result": "inner"}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def outer(record):
        calls["outer"] += 1
        return {"result": "outer", "inner": inner(record=record)}

    # WHEN the outer function runs and then replays
    first = outer(record={"id": 1})
    replay = outer(record={"id": 1})

    # THEN each function ran once, the replay returns the outer result,
    # and both records are COMPLETED under their own function's key
    assert first == replay == {"result": "outer", "inner": {"result": "inner"}}
    assert calls == {"inner": 1, "outer": 1}
    assert len(persistence_layer.records) == 2
    assert all(record.status == "COMPLETED" for record in persistence_layer.records.values())
    assert any(".inner#" in key for key in persistence_layer.records)
    assert any(".outer#" in key for key in persistence_layer.records)


def test_outer_failure_clears_only_its_own_record_when_sharing_a_persistence_layer():
    # GIVEN an outer function that fails after its inner function completed, sharing one layer
    persistence_layer = InMemoryPersistenceLayer()
    calls = {"inner": 0, "outer": 0}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def inner(record):
        calls["inner"] += 1
        return {"result": "inner"}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def outer(record):
        calls["outer"] += 1
        inner(record=record)
        if calls["outer"] == 1:
            raise ValueError("outer failed")
        return {"result": "outer"}

    # WHEN the outer function fails, then is retried with the same payload
    with pytest.raises(ValueError, match="outer failed"):
        outer(record={"id": 1})

    # THEN only the inner record remains, so the retry can run
    assert len(persistence_layer.records) == 1
    assert any(".inner#" in key for key in persistence_layer.records)

    assert outer(record={"id": 1}) == {"result": "outer"}
    # AND the inner function was not re-run on the retry
    assert calls == {"inner": 1, "outer": 2}


def test_concurrent_functions_sharing_a_persistence_layer_keep_separate_records():
    # GIVEN two idempotent functions sharing one persistence layer, forced to overlap
    persistence_layer = InMemoryPersistenceLayer()
    both_running = threading.Barrier(2, timeout=10)

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def first(record):
        both_running.wait()
        return {"result": "first"}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def second(record):
        both_running.wait()
        return {"result": "second"}

    # WHEN both run at the same time with the same payload
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fn, record={"id": 1}) for fn in (first, second)]
        results = [future.result(timeout=30) for future in futures]

    # THEN each keeps its own result and record, and each replays its own result
    assert results == [{"result": "first"}, {"result": "second"}]
    assert len(persistence_layer.records) == 2
    assert first(record={"id": 1}) == {"result": "first"}
    assert second(record={"id": 1}) == {"result": "second"}
