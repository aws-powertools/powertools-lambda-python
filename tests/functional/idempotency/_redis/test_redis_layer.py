# ruff: noqa
import copy
import dataclasses
import datetime
import json
import time as t
import warnings
from threading import Event, Lock as ThreadLock, Thread
from unittest import mock

import pytest
from multiprocess import Lock, Manager, Process

from aws_lambda_powertools.utilities.idempotency.exceptions import (
    IdempotencyAlreadyInProgressError,
    IdempotencyInconsistentStateError,
    IdempotencyItemAlreadyExistsError,
    IdempotencyItemNotFoundError,
    IdempotencyPersistenceConfigError,
    IdempotencyPersistenceConnectionError,
    IdempotencyPersistenceConsistencyError,
    IdempotencyPersistenceLayerError,
    IdempotencyValidationError,
)
from aws_lambda_powertools.utilities.idempotency.idempotency import (
    IdempotencyConfig,
    idempotent,
    idempotent_function,
)
from aws_lambda_powertools.utilities.idempotency.persistence.base import (
    STATUS_CONSTANTS,
    DataRecord,
)
from aws_lambda_powertools.utilities.idempotency.persistence.cache import CachePersistenceLayer
from aws_lambda_powertools.utilities.idempotency.persistence.redis import (
    RedisCachePersistenceLayer,
)

redis_badhost = "badhost"


class LambdaContext:
    def __init__(self):
        self.function_name = "test-func"
        self.memory_limit_in_mb = 128
        self.invoked_function_arn = "arn:aws:lambda:eu-west-1:809313241234:function:test-func"
        self.aws_request_id = "52fdfc07-2182-154f-163f-5f0f9a621d72"

    def get_remaining_time_in_millis(self) -> int:
        return 1000


@pytest.fixture
def lambda_context() -> LambdaContext:
    return LambdaContext()


class RedisExceptions:
    class RedisClusterException(Exception):
        "mock cluster exception"

    class RedisError(Exception):
        "mock redis exception"

    class ConnectionError(Exception):
        "mock connection exception"


class MockRedisBase:
    # use this class to test no get_connection_kwargs error
    exceptions = RedisExceptions

    def __call__(self, *args, **kwargs):
        if kwargs.get("host") == redis_badhost:
            raise self.exceptions.ConnectionError
        self.__dict__.update(kwargs)
        return self

    @property
    def Redis(self):
        self.mode = "standalone"
        return self

    @property
    def cluster(self):
        return self

    @property
    def RedisCluster(self):
        self.mode = "cluster"
        return self

    # use this to mimic Redis error
    def close(self):
        self.closed = True


class MockRedis(MockRedisBase):
    def __init__(self, cache: dict = None, mock_latency_ms: int = 0, **kwargs):
        self.cache = cache or {}
        self.expire_dict = {}
        self.acl = {}
        self.username = ""
        self.mode = ""
        self.url = ""
        self.__dict__.update(kwargs)
        self.closed = False
        self.mock_latency_ms = mock_latency_ms
        self.nx_lock = Lock()
        super().__init__()

    # check_closed is called before every mock redis operation
    def check_closed(self):
        if self.mock_latency_ms != 0:
            t.sleep(self.mock_latency_ms / 1000)
        if self.closed == False:
            return
        if self.mode == "cluster":
            raise self.exceptions.RedisClusterException
        raise self.exceptions.RedisError

    def from_url(self, url: str):
        self.url = url
        return self

    # not covered by test yet.
    def expire(self, name, time):
        self.check_closed()
        if time != 0:
            self.expire_dict[name] = t.time() + time

    def auth(self, username, **kwargs):
        self.username = username

    def delete(self, name):
        self.check_closed()
        self.cache.pop(name, {})

    # return None if nx failed, return True if done
    def set(self, name, value, ex: int = 0, nx: bool = False):
        # expire existing
        self.check_closed()
        if self.expire_dict.get(name, t.time() + 1) < t.time():
            self.cache.pop(name, {})

        if isinstance(value, str):
            value = value.encode()

        # nx logic, acquire a lock for multiprocessing safety
        with self.nx_lock:
            # key exist, nx mode will just return None
            if name in self.cache and nx:
                return None

            # key doesn't exist, set the key
            self.cache[name] = value
            self.expire(name, ex)
        return True

    # return None if not found
    def get(self, name: str):
        self.check_closed()
        if self.expire_dict.get(name, t.time() + 1) < t.time():
            self.cache.pop(name, {})

        resp = self.cache.get(name, None)

        return resp


@pytest.fixture
def persistence_store_standalone_redis_no_decode():
    redis_client = MockRedis(
        host="localhost",
        port="63005",
    )
    return RedisCachePersistenceLayer(client=redis_client)


@pytest.fixture
def persistence_store_standalone_redis():
    redis_client = MockRedis(
        host="localhost",
        port="63005",
    )
    return RedisCachePersistenceLayer(client=redis_client)


@pytest.fixture
def orphan_record():
    return DataRecord(
        idempotency_key="test_orphan_key",
        status=STATUS_CONSTANTS["INPROGRESS"],
        in_progress_expiry_timestamp=int(datetime.datetime.now().timestamp() * 1000 - 1),
    )


@pytest.fixture
def valid_record():
    return DataRecord(
        idempotency_key="test_orphan_key",
        status=STATUS_CONSTANTS["INPROGRESS"],
        in_progress_expiry_timestamp=int(datetime.datetime.now().timestamp() * 1000 + 1000),
    )


@pytest.fixture
def in_progress_record_missing_expiry():
    return DataRecord(
        idempotency_key="test_orphan_key",
        status=STATUS_CONSTANTS["INPROGRESS"],
        expiry_timestamp=int(datetime.datetime.now().timestamp()) + 60,
        in_progress_expiry_timestamp=None,
    )


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_connection_standalone():
    # when RedisCachePersistenceLayer is init with the following params
    redis_conf = {
        "host": "host",
        "port": "port",
        "mode": "standalone",
        "username": "redis_user",
        "password": "redis_pass",
        "db_index": "db_index",
    }
    layer = RedisCachePersistenceLayer(**redis_conf)
    redis_conf["db"] = redis_conf["db_index"]
    redis_conf.pop("db_index")
    # then these params should be passed down to mock Redis identically
    for k, v in redis_conf.items():
        assert layer.client.__dict__.get(k) == v


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_connection_cluster():
    # when RedisCachePersistenceLayer is init with the following params
    redis_conf = {
        "host": "host",
        "port": "port",
        "mode": "cluster",
        "username": "redis_user",
        "password": "redis_pass",
        "db_index": "db_index",
    }
    layer = RedisCachePersistenceLayer(**redis_conf)
    redis_conf["db"] = None
    redis_conf.pop("db_index")

    # then these params should be passed down to mock Redis identically
    for k, v in redis_conf.items():
        assert layer.client.__dict__.get(k) == v


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_connection_conn_error():
    # when RedisCachePersistenceLayer is init with a bad host
    # then should raise IdempotencyRedisConnectionError
    with pytest.raises(IdempotencyPersistenceConnectionError):
        RedisCachePersistenceLayer(host=redis_badhost)


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_connection_conf_error():
    # when RedisCachePersistenceLayer is init with a not_supported_mode in mode param
    # then should raise IdempotencyRedisClientConfigError
    with pytest.raises(IdempotencyPersistenceConfigError):
        RedisCachePersistenceLayer(mode="not_supported_mode")


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_key_error():
    # when RedisCachePersistenceLayer is trying to get a non-exist key
    # then should raise IdempotencyItemNotFoundError
    with pytest.raises(IdempotencyItemNotFoundError):
        layer = RedisCachePersistenceLayer(host="host")
        layer._get_record(idempotency_key="not_exist")


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_key_corrupted():
    # when RedisCachePersistenceLayer got a non-json formatted record
    # then should raise IdempotencyOrphanRecordError
    with pytest.raises(IdempotencyPersistenceConsistencyError):
        layer = RedisCachePersistenceLayer(url="sample_url")
        layer.client.set("corrupted_json", "not_json_string")
        layer._get_record(idempotency_key="corrupted_json")


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_orphan_record(orphan_record, valid_record):
    layer = RedisCachePersistenceLayer(host="host")
    # Given orphan record exist
    layer._put_in_progress_record(orphan_record)
    # When we are tyring to update the record
    layer._put_in_progress_record(valid_record)
    # Then orphan record will be overwritten
    assert (
        layer._get_record(valid_record.idempotency_key).in_progress_expiry_timestamp
        == valid_record.in_progress_expiry_timestamp
    )


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_orphan_record_lock(orphan_record, valid_record):
    layer = RedisCachePersistenceLayer(host="host")
    # Given orphan record exist, lock also exist
    layer._put_in_progress_record(orphan_record)
    layer.client.set("test_orphan_key:lock", "True")
    #  when trying to overwrite the record
    # Then we should raise IdempotencyItemAlreadyExistsError
    with pytest.raises(IdempotencyItemAlreadyExistsError):
        layer._put_in_progress_record(valid_record)
    # And the record should not be overwritten
    assert (
        layer._get_record(valid_record.idempotency_key).in_progress_expiry_timestamp
        == orphan_record.in_progress_expiry_timestamp
    )


def test_redis_orphan_recovery_does_not_overwrite_completed_record(orphan_record, valid_record):
    # Given a caller that read the orphan and stalls before taking the lock,
    # while another caller recovers it, completes, and its lock expires
    client = MockRedis(host="localhost", port="63005")
    layer_b = CachePersistenceLayer(client=client)
    layer_b._put_in_progress_record(orphan_record)

    completed_record = DataRecord(
        idempotency_key="test_orphan_key",
        status=STATUS_CONSTANTS["COMPLETED"],
        expiry_timestamp=int(datetime.datetime.now().timestamp()) + 3600,
        response_data='{"result": "from B"}',
    )

    class StalledLayer(CachePersistenceLayer):
        def _acquire_lock(self, name):
            # While this caller was stalled, B recovered the orphan and
            # completed it; B's lock has since expired.
            layer_b._put_in_progress_record(valid_record)
            layer_b._update_record(completed_record)
            client.delete(f"{name}:lock")
            return super()._acquire_lock(name)

    layer_a = StalledLayer(client=client)

    # When the stalled caller resumes and takes the lock
    # Then it must not overwrite B's completed record
    with pytest.raises(IdempotencyItemAlreadyExistsError):
        layer_a._put_in_progress_record(valid_record)

    stored_record = layer_b._get_record("test_orphan_key")
    assert stored_record.status == STATUS_CONSTANTS["COMPLETED"]
    assert stored_record.response_data == '{"result": "from B"}'


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_in_progress_record_missing_expiry_is_not_treated_as_orphan(in_progress_record_missing_expiry):
    layer = RedisCachePersistenceLayer(host="host")
    layer._put_in_progress_record(in_progress_record_missing_expiry)

    contender = DataRecord(
        idempotency_key=in_progress_record_missing_expiry.idempotency_key,
        status=STATUS_CONSTANTS["INPROGRESS"],
        expiry_timestamp=in_progress_record_missing_expiry.expiry_timestamp + 60,
        in_progress_expiry_timestamp=None,
    )

    with pytest.raises(IdempotencyItemAlreadyExistsError):
        layer._put_in_progress_record(contender)

    stored_record = layer._get_record(in_progress_record_missing_expiry.idempotency_key)
    assert stored_record.status == STATUS_CONSTANTS["INPROGRESS"]
    assert stored_record.expiry_timestamp == in_progress_record_missing_expiry.expiry_timestamp


@pytest.mark.filterwarnings("ignore:Couldn't determine the remaining time left")
def test_idempotent_function_blocks_concurrent_invocation_without_lambda_context():
    layer = CachePersistenceLayer(client=MockRedis(host="localhost"))
    first_invocation_started = Event()
    release_first_invocation = Event()
    execution_lock = ThreadLock()
    execution_count = 0
    first_result = []
    first_errors = []

    @idempotent_function(data_keyword_argument="record", persistence_store=layer)
    def process(record):
        nonlocal execution_count
        with execution_lock:
            execution_count += 1
            current_execution = execution_count

        if current_execution == 1:
            first_invocation_started.set()
            if not release_first_invocation.wait(timeout=5):
                raise TimeoutError("Timed out waiting to release the first invocation")

        return {"execution": current_execution}

    def invoke_first():
        try:
            first_result.append(process(record={"id": "same"}))
        except Exception as exc:
            first_errors.append(exc)

    first_invocation = Thread(target=invoke_first)
    first_invocation.start()
    assert first_invocation_started.wait(timeout=2)

    try:
        with pytest.raises(IdempotencyAlreadyInProgressError):
            process(record={"id": "same"})
    finally:
        release_first_invocation.set()
        first_invocation.join(timeout=5)

    assert not first_invocation.is_alive()
    assert first_errors == []
    assert first_result == [{"execution": 1}]
    assert execution_count == 1


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_redis_error_in_progress(valid_record):
    layer = RedisCachePersistenceLayer(host="host", mode="standalone")
    layer.client.close()
    # given a Redis is returning RedisError
    # when trying to save inprogress
    # then layer should raise RedisExceptions.RedisError
    with pytest.raises(RedisExceptions.RedisError):
        layer._put_in_progress_record(valid_record)


@mock.patch("aws_lambda_powertools.utilities.idempotency.persistence.redis.redis", MockRedis())
def test_item_to_datarecord_conversion(valid_record):
    layer = RedisCachePersistenceLayer(host="host", mode="standalone")
    item = {
        "status": STATUS_CONSTANTS["INPROGRESS"],
        layer.in_progress_expiry_attr: int(datetime.datetime.now().timestamp() * 1000),
    }
    # given we have a dict of datarecord
    # when calling _item_to_data_record
    record = layer._item_to_data_record(idempotency_key="abc", item=item)
    # then all valid fields in dict should be copied into data_record
    assert record.idempotency_key == "abc"
    assert record.status == STATUS_CONSTANTS["INPROGRESS"]
    assert record.in_progress_expiry_timestamp == item[layer.in_progress_expiry_attr]


def test_item_to_datarecord_conversion_missing_optional_attributes(persistence_store_standalone_redis):
    """
    When data_attr or validation_key_attr is missing from Redis,
    response_data and payload_hash should be empty string, not the string "None".
    Regression test for: https://github.com/aws-powertools/powertools-lambda-python/issues/8090
    """
    idempotency_key = "test-func#abc123"
    item = {
        persistence_store_standalone_redis.status_attr: "COMPLETED",
        persistence_store_standalone_redis.expiry_attr: 9999999999,
        # data_attr and validation_key_attr intentionally absent
    }

    record = persistence_store_standalone_redis._item_to_data_record(idempotency_key, item)

    assert record.response_data == ""
    assert record.payload_hash == ""


@pytest.mark.parametrize("expiry_attr", ["expiration", "exp"])
def test_get_record_reads_expiry_from_expiry_attr(expiry_attr):
    # GIVEN a persistence layer configured with an expiry attribute name
    redis_client = MockRedis(host="localhost", port="63005")
    persistence_layer = RedisCachePersistenceLayer(client=redis_client, expiry_attr=expiry_attr)

    # AND a completed record stored with its expiry, in the past, under that name
    redis_client.set("test-func#abc123", json.dumps({"status": "COMPLETED", expiry_attr: 1, "data": "{}"}))

    # WHEN reading the record
    record = persistence_layer._get_record("test-func#abc123")

    # THEN the expiry is read from the configured attribute
    assert record.expiry_timestamp == 1
    assert record.is_expired
    assert record.get_expiration_datetime() == datetime.datetime.fromtimestamp(1)


@pytest.mark.parametrize("expiry_attr", ["expiration", "exp"])
def test_idempotent_function_redis_expiry_attr_round_trip(expiry_attr):
    # GIVEN a persistence layer configured with an expiry attribute name
    redis_client = MockRedis(host="localhost", port="63005")
    persistence_layer = RedisCachePersistenceLayer(client=redis_client, expiry_attr=expiry_attr)

    # AND a response hook that records the expiration of the stored record
    expirations = []

    def response_hook(response, data_record):
        expirations.append(data_record.get_expiration_datetime())
        return response

    result = {"message": "Foo"}

    @idempotent_function(
        persistence_store=persistence_layer,
        data_keyword_argument="record",
        config=IdempotencyConfig(response_hook=response_hook),
    )
    def record_handler(record):
        return result

    # WHEN the function runs for the first time
    assert record_handler(record={"data": "value"}) == {"message": "Foo"}

    # THEN its record is stored with the expiry under the configured attribute
    ((key, value),) = redis_client.cache.items()
    stored = json.loads(value)
    assert set(stored) == {"status", "data", expiry_attr}

    # WHEN the function is called again with the same payload
    result = {"message": "Bar"}

    # THEN the stored response is returned and the hook gets the stored expiration
    assert record_handler(record={"data": "value"}) == {"message": "Foo"}
    assert expirations == [datetime.datetime.fromtimestamp(stored[expiry_attr])]

    # WHEN the stored record has expired but is still in Redis
    stored[expiry_attr] = int(datetime.datetime.now().timestamp()) - 10
    redis_client.cache[key] = json.dumps(stored).encode()

    # THEN the function runs again instead of returning the expired response
    assert record_handler(record={"data": "value"}) == {"message": "Bar"}


def test_idempotent_function_and_lambda_handler_redis_basic(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"data": "value"}
    persistence_layer = persistence_store_standalone_redis
    expected_result = {"message": "Foo"}

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def record_handler(record):
        return expected_result

    @idempotent(persistence_store=persistence_layer)
    def lambda_handler(event, context):
        return expected_result

    # WHEN calling the function
    fn_result = record_handler(record=mock_event)
    # WHEN calling lambda handler
    handler_result = lambda_handler(mock_event, lambda_context)
    # THEN we expect the function and lambda handler to execute successfully
    assert fn_result == expected_result
    assert handler_result == expected_result


def test_idempotent_function_and_lambda_handler_redis_cache(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"data": "value2"}
    persistence_layer = persistence_store_standalone_redis
    result = {"message": "Foo"}
    expected_result = copy.deepcopy(result)

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def record_handler(record):
        return result

    @idempotent(persistence_store=persistence_layer)
    def lambda_handler(event, context):
        return result

    # WHEN calling the function and handler with idempotency
    fn_result = record_handler(record=mock_event)
    handler_result = lambda_handler(mock_event, lambda_context)
    # THEN we expect the function and lambda handler to execute successfully
    assert fn_result == expected_result
    assert handler_result == expected_result

    result = {"message": "Bar"}
    # Given idempotency record already in Redis
    # When we modified the actual function output and run the second time
    fn_result2 = record_handler(record=mock_event)
    handler_result2 = lambda_handler(mock_event, lambda_context)
    # Then the result should be the same as first time
    assert fn_result2 == expected_result
    assert handler_result2 == expected_result

    # Given idempotency record already in Redis
    # When we modified the actual function output and use a different payload
    mock_event = {"data": "value3"}
    fn_result3 = record_handler(record=mock_event)
    handler_result3 = lambda_handler(mock_event, lambda_context)
    # Then the result should be the actual function output
    assert fn_result3 == result
    assert handler_result3 == result


def test_idempotent_function_and_lambda_handler_redis_event_key(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"body": '{"user_id":"xyz","time":"1234"}'}
    persistence_layer = persistence_store_standalone_redis
    result = {"message": "Foo"}
    expected_result = copy.deepcopy(result)
    config = IdempotencyConfig(event_key_jmespath='powertools_json(body).["user_id"]')

    @idempotent(persistence_store=persistence_layer, config=config)
    def lambda_handler(event, context):
        return result

    # WHEN calling the function and handler with idempotency and event_key_jmespath config to only verify user_id
    handler_result = lambda_handler(mock_event, lambda_context)
    # THEN we expect the function and lambda handler to execute successfully
    assert handler_result == expected_result

    result = {"message": "Bar"}
    mock_event = {"body": '{"user_id":"xyz","time":"2345"}'}
    # Given idempotency record already in Redis
    # When we modified the actual function output, time in mock event and run the second time
    handler_result2 = lambda_handler(mock_event, lambda_context)
    # Then the result should be the same as first time
    assert handler_result2 == expected_result


def test_idempotent_function_and_lambda_handler_redis_validation(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"user_id": "xyz", "time": "1234"}
    persistence_layer = persistence_store_standalone_redis
    result = {"message": "Foo"}
    config = IdempotencyConfig(event_key_jmespath="user_id", payload_validation_jmespath="time")

    @idempotent(persistence_store=persistence_layer, config=config)
    def lambda_handler(event, context):
        return result

    # WHEN calling the function and handler with idempotency and event_key_jmespath,payload_validation_jmespath
    lambda_handler(mock_event, lambda_context)
    # THEN we expect the function and lambda handler to execute successfully

    result = {"message": "Bar"}
    mock_event = {"user_id": "xyz", "time": "2345"}
    # Given idempotency record already in Redis
    # When we modified the payload where validation is on and invoke again.
    # Then should raise IdempotencyValidationError
    with pytest.raises(IdempotencyValidationError):
        lambda_handler(mock_event, lambda_context)


def test_idempotent_function_and_lambda_handler_redis_validation_same_payload(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"user_id": "xyz", "time": "1234"}
    persistence_layer = persistence_store_standalone_redis
    expected_result = {"message": "Foo"}
    config = IdempotencyConfig(event_key_jmespath="user_id", payload_validation_jmespath="time")
    calls = 0

    @idempotent(persistence_store=persistence_layer, config=config)
    def lambda_handler(event, context):
        nonlocal calls
        calls += 1
        return expected_result

    # WHEN calling the handler with payload validation enabled
    first_result = lambda_handler(mock_event, lambda_context)

    # THEN the completed record keeps the payload hash
    stored_record = json.loads(next(iter(persistence_layer.client.cache.values())))
    assert stored_record["status"] == "COMPLETED"
    assert stored_record[persistence_layer.validation_key_attr]

    # WHEN calling the handler again with the same payload
    second_result = lambda_handler(mock_event, lambda_context)

    # THEN the stored response is returned without running the handler again
    assert first_result == expected_result
    assert second_result == expected_result
    assert calls == 1


def test_idempotent_function_and_lambda_handler_redis_basic_no_decode(
    persistence_store_standalone_redis_no_decode: RedisCachePersistenceLayer,
    lambda_context,
):
    # GIVEN redis client passed in has decode_responses=False
    mock_event = {"data": "value-nodecode"}
    persistence_layer = persistence_store_standalone_redis_no_decode
    result = {"message": "Foo"}
    expected_result = copy.deepcopy(result)

    @idempotent_function(persistence_store=persistence_layer, data_keyword_argument="record")
    def record_handler(record):
        return result

    @idempotent(persistence_store=persistence_layer)
    def lambda_handler(event, context):
        return result

    # WHEN calling the function and handler with idempotency
    fn_result = record_handler(record=mock_event)
    handler_result = lambda_handler(mock_event, lambda_context)
    # THEN we expect the function and lambda handler to execute successfully
    assert fn_result == expected_result
    assert handler_result == expected_result

    result = {"message": "Bar"}
    # Given idempotency record already in Redis
    # When we modified the actual function output and run the second time
    fn_result2 = record_handler(record=mock_event)
    handler_result2 = lambda_handler(mock_event, lambda_context)
    # Then the result should be the same as first time
    assert fn_result2 == expected_result
    assert handler_result2 == expected_result

    # Given idempotency record already in Redis
    # When we modified the actual function output and use a different payload
    mock_event = {"data": "value3"}
    fn_result3 = record_handler(record=mock_event)
    handler_result3 = lambda_handler(mock_event, lambda_context)
    # Then the result should be the actual function output
    assert fn_result3 == result
    assert handler_result3 == result


def test_idempotent_lambda_redis_in_progress(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    """
    Test idempotent decorator where lambda_handler is already processing an event with matching event key
    """

    mock_event = {"data": "value4"}
    persistence_store = persistence_store_standalone_redis
    lambda_response = {"foo": "bar"}

    @idempotent(persistence_store=persistence_store)
    def lambda_handler(event, context):
        return lambda_response

    # Given in_progress idempotency record already in Redis
    lambda_handler(mock_event, lambda_context)
    mock_event = {"data": "value7"}
    try:
        persistence_store.save_inprogress(mock_event, 1000)
    except IdempotencyItemAlreadyExistsError:
        pass
    # when invoking with same payload
    # then should raise IdempotencyAlreadyInProgressError
    with pytest.raises(IdempotencyAlreadyInProgressError):
        lambda_handler(mock_event, lambda_context)


def test_idempotent_lambda_redis_delete(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
    lambda_context,
):
    mock_event = {"data": "test_delete"}
    persistence_layer = persistence_store_standalone_redis
    result = {"message": "Foo"}

    @idempotent(persistence_store=persistence_layer)
    def lambda_handler(event, _):
        return result

    handler_result = lambda_handler(mock_event, lambda_context)
    assert handler_result == result
    # Given the idempotency record from the first run deleted
    persistence_layer.delete_record(mock_event, IdempotencyItemNotFoundError)
    result = {"message": "Foo2"}
    # When lambda hander run for the second time
    handler_result2 = lambda_handler(mock_event, lambda_context)

    # Then lambda handler should return a actual function output
    assert handler_result2 == result


def test_idempotent_function_redis_response_not_json_serializable_runs_again(
    persistence_store_standalone_redis: RedisCachePersistenceLayer,
):
    # GIVEN a function whose response can't be serialized to JSON
    function_calls = 0

    @idempotent_function(persistence_store=persistence_store_standalone_redis, data_keyword_argument="order")
    def process_order(order):
        nonlocal function_calls
        function_calls += 1
        return {"created": datetime.datetime(2026, 1, 1)}

    # WHEN calling it twice with the same payload
    # THEN both calls fail to save the response, and the second call runs the function again
    # instead of finding the first call's record still in progress
    for _ in range(2):
        with pytest.raises(IdempotencyPersistenceLayerError):
            process_order(order={"id": 1})

    assert function_calls == 2


class MockRedisFailingCompletedWrite(MockRedis):
    # fails the write that stores the COMPLETED record, after or before it lands
    def __init__(self, write_lands: bool, **kwargs):
        self.write_lands = write_lands
        super().__init__(**kwargs)

    def set(self, name, value, ex: int = 0, nx: bool = False):
        if not nx and STATUS_CONSTANTS["COMPLETED"] in str(value):
            if self.write_lands:
                super().set(name=name, value=value, ex=ex, nx=nx)
            raise self.exceptions.RedisError
        return super().set(name=name, value=value, ex=ex, nx=nx)


@pytest.mark.parametrize("use_local_cache", [False, True])
def test_idempotent_function_redis_completed_write_landed_then_failed_keeps_record(use_local_cache):
    # GIVEN a store that saves the COMPLETED record but then fails the write call
    persistence_store = CachePersistenceLayer(
        client=MockRedisFailingCompletedWrite(write_lands=True, host="localhost", port="63005"),
    )
    config = IdempotencyConfig(use_local_cache=use_local_cache)
    function_calls = 0

    @idempotent_function(persistence_store=persistence_store, config=config, data_keyword_argument="order")
    def process_order(order):
        nonlocal function_calls
        function_calls += 1
        return {"order_id": order["id"]}

    # WHEN the first call fails to confirm the write
    with pytest.raises(IdempotencyPersistenceLayerError):
        process_order(order={"id": 1})

    # THEN the stored result is kept, and the next call returns it without running the function again
    assert process_order(order={"id": 1}) == {"order_id": 1}
    assert function_calls == 1


@pytest.mark.parametrize("use_local_cache", [False, True])
def test_idempotent_function_redis_completed_write_failed_keeps_in_progress_record(use_local_cache):
    # GIVEN a store that fails the write of the COMPLETED record before saving it
    persistence_store = CachePersistenceLayer(
        client=MockRedisFailingCompletedWrite(write_lands=False, host="localhost", port="63005"),
    )
    config = IdempotencyConfig(use_local_cache=use_local_cache)
    function_calls = 0

    @idempotent_function(persistence_store=persistence_store, config=config, data_keyword_argument="order")
    def process_order(order):
        nonlocal function_calls
        function_calls += 1
        return {"order_id": order["id"]}

    # WHEN the first call fails to save the response
    with pytest.raises(IdempotencyPersistenceLayerError):
        process_order(order={"id": 1})

    # THEN the in progress record is kept, as the write could have landed
    with pytest.raises(IdempotencyAlreadyInProgressError):
        process_order(order={"id": 1})
    assert function_calls == 1


def test_redis_orphan_record_race_condition(lambda_context):
    redis_client = MockRedis(
        host="localhost",
        port="63005",
        mock_latency_ms=50,
    )

    manager = Manager()
    # use a thread safe dict
    redis_client.expire_dict = manager.dict()
    redis_client.cache = manager.dict()
    # given a mock redis client with latency, orphan record exists
    layer = RedisCachePersistenceLayer(client=redis_client)

    mock_event = {"data": "value4"}
    lambda_response = {"foo": "bar"}

    @idempotent(persistence_store=layer)
    def lambda_handler(event, context):
        print("lambda executed")
        if redis_client.cache.get("exec_count", None) != None:
            redis_client.cache["exec_count"] += 1
        return lambda_response

    # run handler for the first time to create a valid record in cache
    lambda_handler(mock_event, lambda_context)

    # modify the cache expiration to create the orphan record
    for key, item in redis_client.cache.items():
        json_dict = json.loads(item)
        json_dict["expiration"] = int(t.time()) - 4000
        redis_client.cache[key] = json.dumps(json_dict).encode()

    # Given orphan idempotency record with same payload already in Redis
    # When running two lambda handler at the same time
    redis_client.cache["exec_count"] = 0
    p1 = Process(target=lambda_handler, args=(mock_event, lambda_context))
    p2 = Process(target=lambda_handler, args=(mock_event, lambda_context))
    p1.start()
    p2.start()
    p1.join()
    p2.join()

    # Then only one handler will actually run
    assert redis_client.cache["exec_count"] == 1


# race condition on empty record
def test_redis_race_condition(lambda_context):
    redis_client = MockRedis(
        host="localhost",
        port="63005",
        mock_latency_ms=50,
    )
    manager = Manager()
    # use a thread safe dict
    redis_client.expire_dict = manager.dict()
    redis_client.cache = manager.dict()
    # given a mock redis client with latency, orphan record exists
    layer = RedisCachePersistenceLayer(client=redis_client)

    mock_event = {"data": "value4"}
    lambda_response = {"foo": "bar"}

    @idempotent(persistence_store=layer)
    def lambda_handler(event, context):
        print("lambda executed")
        if redis_client.cache.get("exec_count", None) != None:
            redis_client.cache["exec_count"] += 1
        return lambda_response

    # When running two lambda handler at the same time
    redis_client.cache["exec_count"] = 0
    p1 = Process(target=lambda_handler, args=(mock_event, lambda_context))
    p2 = Process(target=lambda_handler, args=(mock_event, lambda_context))
    p1.start()
    p2.start()
    p1.join()
    p2.join()
    # Then only one handler will actually run
    assert redis_client.cache["exec_count"] == 1


def test_cache_names_do_not_emit_deprecation_warning():
    # GIVEN the non-deprecated Cache* names
    from aws_lambda_powertools.utilities.idempotency.persistence.cache import CacheClientProtocol, CacheConnection

    # WHEN they are used
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        CachePersistenceLayer(client=MockRedis(host="localhost", port="63005"))
        CacheConnection(host="localhost")

        class MyClient(CacheClientProtocol): ...

    # THEN no DeprecationWarning is raised


@pytest.mark.parametrize(
    "deprecated_name, kwargs",
    [
        ("RedisCachePersistenceLayer", {"client": MockRedis(host="localhost", port="63005")}),
        ("RedisConnection", {"host": "localhost"}),
    ],
)
def test_redis_names_still_emit_deprecation_warning(deprecated_name, kwargs):
    # GIVEN a deprecated Redis* name
    from aws_lambda_powertools.utilities.idempotency.persistence import redis as redis_module

    deprecated_cls = getattr(redis_module, deprecated_name)

    # WHEN it is instantiated
    # THEN a DeprecationWarning pointing to the Cache* name is raised
    with pytest.warns(DeprecationWarning, match=f"{deprecated_name} will be removed in v4.0.0"):
        instance = deprecated_cls(**kwargs)

    # AND it is still usable wherever a Cache* object is expected
    from aws_lambda_powertools.utilities.idempotency.persistence.cache import CacheConnection

    assert isinstance(instance, (CachePersistenceLayer, CacheConnection))


def test_redis_client_protocol_still_emits_deprecation_warning_on_subclass():
    from aws_lambda_powertools.utilities.idempotency.persistence.redis import RedisClientProtocol

    with pytest.warns(DeprecationWarning, match="RedisClientProtocol will be removed in v4.0.0"):

        class MyClient(RedisClientProtocol): ...


@pytest.mark.parametrize("expires_after_seconds, want_lock_ex", [(2, 2), (30, 10)])
def test_orphan_lock_ttl_follows_configured_expiry(expires_after_seconds, want_lock_ex, lambda_context):
    """The orphan lock must live no longer than the record it protects."""

    class RecordingRedis(MockRedis):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.set_calls = []

        def set(self, name, value, ex: int = 0, nx: bool = False):
            self.set_calls.append((name, ex))
            return super().set(name, value, ex=ex, nx=nx)

    redis_client = RecordingRedis(host="localhost", port="63005")
    persistence_layer = CachePersistenceLayer(client=redis_client)

    # An INPROGRESS record from an invocation that timed out before finishing.
    orphan = json.dumps(
        {
            "status": STATUS_CONSTANTS["INPROGRESS"],
            "expiration": int(t.time()) + expires_after_seconds,
            "in_progress_expiration": int(t.time() * 1000) - 1,
        },
    )
    config = IdempotencyConfig(expires_after_seconds=expires_after_seconds)
    mock_event = {"user_id": "orphan-lock-ttl"}

    @idempotent(persistence_store=persistence_layer, config=config)
    def lambda_handler(event, context):
        return {"message": "ok"}

    # The orphan record uses the hashed idempotency key, which the first call
    # generates. Seed it by letting the decorator compute the key via a first
    # call, then replace that record with the orphan and call again.
    lambda_handler(mock_event, lambda_context)
    record_key = next(name for name, _ in reversed(redis_client.set_calls) if not name.endswith(":lock"))
    redis_client.cache[record_key] = orphan.encode()
    redis_client.expire_dict[record_key] = t.time() + expires_after_seconds

    lock_before = len([c for c in redis_client.set_calls if c[0].endswith(":lock")])
    lambda_handler(mock_event, lambda_context)

    lock_calls = [c for c in redis_client.set_calls if c[0].endswith(":lock")]
    assert len(lock_calls) > lock_before, "orphan record did not trigger a lock acquisition"
    assert lock_calls[-1][1] == want_lock_ex, f"lock ex={lock_calls[-1][1]}, want {want_lock_ex}"


def test_redis_inconsistent_state_when_record_disappears():
    redis_client = MockRedis(host="localhost", port="63005")
    layer = CachePersistenceLayer(client=redis_client)

    mock_event = {"data": "value"}

    # Simulate SET NX reporting an existing key, followed by GET finding no record.
    redis_client.set = mock.Mock(return_value=None)
    redis_client.get = mock.Mock(return_value=None)

    with pytest.raises(IdempotencyInconsistentStateError):
        layer.save_inprogress(mock_event, 1000)


def test_redis_inconsistent_state_preserves_original_exception():
    redis_client = MockRedis(host="localhost", port="63005")
    layer = CachePersistenceLayer(client=redis_client)

    mock_event = {"data": "value"}

    redis_client.set = mock.Mock(return_value=None)
    redis_client.get = mock.Mock(return_value=None)

    with pytest.raises(IdempotencyInconsistentStateError) as exc_info:
        layer.save_inprogress(mock_event, 1000)

    assert isinstance(exc_info.value.__cause__, IdempotencyItemNotFoundError)


def test_redis_inconsistent_state_retries_and_executes_function():
    redis_client = MockRedis(host="localhost", port="63005")
    layer = CachePersistenceLayer(client=redis_client)

    mock_event = {"id": 1}
    execution_count = 0

    original_set = redis_client.set
    set_calls = 0

    def mock_set(*args, **kwargs):
        nonlocal set_calls
        set_calls += 1

        # First SET NX: simulate an existing record.
        if set_calls == 1:
            return None

        # Subsequent SET: allow the retry to succeed.
        return original_set(*args, **kwargs)

    original_get = redis_client.get
    get_calls = 0

    def mock_get(*args, **kwargs):
        nonlocal get_calls
        get_calls += 1

        # The record expires between SET NX and GET.
        if get_calls == 1:
            return None

        return original_get(*args, **kwargs)

    redis_client.set = mock_set
    redis_client.get = mock_get

    @idempotent_function(
        data_keyword_argument="order",
        persistence_store=layer,
    )
    def process(order):
        nonlocal execution_count
        execution_count += 1
        return "ok"

    result = process(order=mock_event)

    assert result == "ok"
    assert execution_count == 1
    assert set_calls >= 2
    assert get_calls >= 1


def test_idempotent_function_stores_response_with_mixed_key_types(lambda_context):
    # GIVEN a function whose response mixes int and str keys
    layer = RedisCachePersistenceLayer(client=MockRedis(host="localhost", port="63005"))
    executions = []

    @idempotent_function(data_keyword_argument="order", persistence_store=layer, config=IdempotencyConfig())
    def charge(order):
        executions.append(order)
        return {200: "ok", "default": "x"}

    # WHEN it is called twice with the same payload
    charge(order={"order_id": 1})
    second = charge(order={"order_id": 1})

    # THEN the function runs once and the second call returns the stored result
    assert len(executions) == 1
    assert second == {"200": "ok", "default": "x"}


@dataclasses.dataclass
class ChargeResult:
    details: dict


@pytest.mark.parametrize(
    "response",
    [
        {200: "charged", "200": "refunded"},
        {"outer": {None: "a", "null": "b"}},
        {"items": [{True: "a", "true": "b"}]},
        ChargeResult(details={200: "a", "200": "b"}),
    ],
    ids=["int-vs-str", "nested", "inside-list", "dataclass"],
)
def test_idempotent_function_does_not_store_response_with_colliding_keys(lambda_context, response):
    # GIVEN a response where two keys of one mapping become the same JSON key
    client = MockRedis(host="localhost", port="63005")
    layer = RedisCachePersistenceLayer(client=client)
    executions = []

    @idempotent_function(data_keyword_argument="order", persistence_store=layer, config=IdempotencyConfig())
    def charge(order):
        executions.append(order)
        return response

    # WHEN the function is called
    # THEN the response is rejected instead of being stored with an entry missing
    with pytest.raises(IdempotencyPersistenceLayerError):
        charge(order={"order_id": 1})

    # AND the in progress record is cleared so a retry can run the function again
    assert not client.cache


def test_idempotent_handler_runs_once_when_nested_idempotent_call_has_inconsistent_state(lambda_context):
    # GIVEN a nested idempotent function whose store keeps returning inconsistent results
    inner_client = MockRedis(host="localhost", port="63005")
    inner_client.set = mock.Mock(return_value=None)
    inner_client.get = mock.Mock(return_value=None)
    inner_layer = CachePersistenceLayer(client=inner_client)
    outer_layer = CachePersistenceLayer(client=MockRedis(host="localhost", port="63005"))
    execution_count = 0

    @idempotent_function(data_keyword_argument="order", persistence_store=inner_layer)
    def reserve_stock(order): ...

    @idempotent(persistence_store=outer_layer)
    def lambda_handler(event, context):
        nonlocal execution_count
        execution_count += 1
        reserve_stock(order=event)

    # WHEN the nested call gives up and raises
    with pytest.raises(IdempotencyInconsistentStateError):
        lambda_handler({"id": 1}, lambda_context)

    # THEN the outer handler must not run again within the same invocation
    assert execution_count == 1
