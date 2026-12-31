from __future__ import annotations

import datetime as dt
import json
import warnings
from collections import namedtuple
from typing import TYPE_CHECKING, Any

import pytest

from aws_lambda_powertools.metrics import (
    EphemeralMetrics,
    MetricResolution,
    MetricResolutionError,
    Metrics,
    MetricUnit,
    MetricUnitError,
    MetricValueError,
    SchemaValidationError,
    single_metric,
)
from aws_lambda_powertools.metrics.base import SingleMetric
from aws_lambda_powertools.metrics.provider.cloudwatch_emf.cloudwatch import (
    AmazonCloudWatchEMFProvider,
)
from aws_lambda_powertools.metrics.provider.cloudwatch_emf.constants import (
    MAX_DIMENSIONS,
    MAX_METRIC_NAME_LENGTH,
    MAX_METRICS,
    MIN_METRIC_NAME_LENGTH,
)
from aws_lambda_powertools.metrics.provider.cloudwatch_emf.exceptions import MetricNameError
from aws_lambda_powertools.warnings import PowertoolsUserWarning

if TYPE_CHECKING:
    from aws_lambda_powertools.metrics.provider.cloudwatch_emf.types import (
        CloudWatchEMFOutput,
    )


def serialize_metrics(
    metrics: list[dict[str, Any]],
    dimensions: list[dict[str, Any]],
    namespace: str,
    metadatas: list[dict] | None = None,
) -> CloudWatchEMFOutput:
    """Helper function to build EMF object from a list of metrics, dimensions"""
    my_metrics = AmazonCloudWatchEMFProvider(namespace=namespace)
    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    for metric in metrics:
        my_metrics.add_metric(**metric)

    if metadatas is not None:
        for metadata in metadatas:
            my_metrics.add_metadata(**metadata)

    if len(metrics) != 100:
        return my_metrics.serialize_metric_set()


def serialize_single_metric(
    metric: dict[str, Any],
    dimension: dict[str, Any],
    namespace: str,
    metadata: dict[str, Any] | None = None,
    timestamp: int | dt.datetime | None = None,
) -> CloudWatchEMFOutput:
    """Helper function to build EMF object from a given metric, dimension and namespace"""
    my_metrics = AmazonCloudWatchEMFProvider(namespace=namespace)
    my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)

    if metadata is not None:
        my_metrics.add_metadata(**metadata)

    if timestamp:
        my_metrics.set_timestamp(timestamp)

    return my_metrics.serialize_metric_set()


def remove_timestamp(metrics: list):
    """Helper function to remove Timestamp key from EMF objects as they're built at serialization"""
    for metric in metrics:
        del metric["_aws"]["Timestamp"]


def capture_metrics_output(capsys):
    return json.loads(capsys.readouterr().out.strip())


def capture_metrics_output_multiple_emf_objects(capsys) -> list[CloudWatchEMFOutput]:
    return [json.loads(line.strip()) for line in capsys.readouterr().out.split("\n") if line]


def test_single_metric_logs_with_high_resolution_enum(capsys, metric_with_resolution, dimension, namespace):
    # GIVEN we have a metric with high resolution as enum
    # WHEN using single_metric context manager
    with single_metric(namespace=namespace, **metric_with_resolution) as my_metric:
        my_metric.add_dimension(**dimension)

    # THEN we should only have the first metric added
    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric_with_resolution, dimension=dimension, namespace=namespace)

    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_single_metric_logs_with_high_resolution_integer(capsys, metric_with_resolution, dimension, namespace):
    # GIVEN we have a metric with high resolution as integer
    metric_with_resolution["resolution"] = MetricResolution.High.value

    # WHEN using single_metric context manager
    with single_metric(namespace=namespace, **metric_with_resolution) as my_metric:
        my_metric.add_dimension(**dimension)

    # THEN we should only have the first metric added
    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric_with_resolution, dimension=dimension, namespace=namespace)

    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_single_metric_logs_one_metric_only(capsys, metric, dimension, namespace):
    # GIVEN we try adding more than one metric
    # WHEN using single_metric context manager
    with single_metric(namespace=namespace, **metric) as my_metric:
        my_metric.add_metric(name="second_metric", unit="Count", value=1)
        my_metric.add_dimension(**dimension)

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)

    # THEN we should only have the first metric added
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_single_metric_default_dimensions(capsys, metric, dimension, namespace):
    # GIVEN we provide default dimensions
    # WHEN using single_metric context manager
    default_dimensions = {dimension["name"]: dimension["value"]}
    with single_metric(namespace=namespace, default_dimensions=default_dimensions, **metric) as my_metric:
        my_metric.add_metric(name="second_metric", unit="Count", value=1)

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)

    # THEN we should have default dimension added to the metric
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_single_metric_with_custom_timestamp(capsys, metric, dimension, namespace):
    # GIVEN we provide a custom timestamp
    # WHEN using single_metric context manager

    default_dimensions = {dimension["name"]: dimension["value"]}

    timestamp = int((dt.datetime.now() - dt.timedelta(days=2)).timestamp() * 1000)
    with single_metric(
        namespace=namespace,
        default_dimensions=default_dimensions,
        **metric,
    ) as my_metric:
        my_metric.set_timestamp(timestamp)
        my_metric.add_metric(name="second_metric", unit="Count", value=1)

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace, timestamp=timestamp)

    # THEN we should have custom timestamp added to the metric
    assert expected == output


def test_single_metric_default_dimensions_inherit(capsys, metric, dimension, namespace):
    # GIVEN we provide Metrics default dimensions
    # WHEN using single_metric context manager
    metrics = Metrics()
    default_dimensions = {dimension["name"]: dimension["value"]}
    metrics.set_default_dimensions(**default_dimensions)
    with single_metric(namespace=namespace, default_dimensions=metrics.default_dimensions, **metric) as my_metric:
        my_metric.add_metric(name="second_metric", unit="Count", value=1)

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)

    # THEN we should have default dimension added to the metric
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_log_metrics_preconfigured_provider(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized
    provider = AmazonCloudWatchEMFProvider(namespace=namespace)
    my_metrics = Metrics(provider=provider)
    for metric in metrics:
        my_metrics.add_metric(**metric)
    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    # WHEN we manually the metrics
    my_metrics.flush_metrics()

    output = capture_metrics_output(capsys)
    expected = serialize_metrics(metrics=metrics, dimensions=dimensions, namespace=namespace)

    # THEN we should have no exceptions
    # and a valid EMF object should be flushed correctly
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_log_metrics(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    for metric in metrics:
        my_metrics.add_metric(**metric)
    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    # WHEN we utilize log_metrics to serialize
    # and flush all metrics at the end of a function execution
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    lambda_handler({}, {})
    output = capture_metrics_output(capsys)
    expected = serialize_metrics(metrics=metrics, dimensions=dimensions, namespace=namespace)

    # THEN we should have no exceptions
    # and a valid EMF object should be flushed correctly
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_log_metrics_manual_flush(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    for metric in metrics:
        my_metrics.add_metric(**metric)
    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    # WHEN we manually the metrics
    my_metrics.flush_metrics()

    output = capture_metrics_output(capsys)
    expected = serialize_metrics(metrics=metrics, dimensions=dimensions, namespace=namespace)

    # THEN we should have no exceptions
    # and a valid EMF object should be flushed correctly
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_namespace_env_var(monkeypatch, capsys, metric, dimension, namespace):
    # GIVEN POWERTOOLS_METRICS_NAMESPACE is set
    monkeypatch.setenv("POWERTOOLS_METRICS_NAMESPACE", namespace)

    # WHEN creating a metric without explicitly adding a namespace
    with single_metric(**metric) as my_metric:
        my_metric.add_dimension(**dimension)

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)

    # THEN we should add a namespace using POWERTOOLS_METRICS_NAMESPACE env var value
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_service_env_var(monkeypatch, capsys, metric, namespace):
    # GIVEN we use POWERTOOLS_SERVICE_NAME
    monkeypatch.setenv("POWERTOOLS_SERVICE_NAME", "test_service")

    # WHEN creating a metric without explicitly adding a dimension
    with single_metric(**metric, namespace=namespace):
        pass

    output = capture_metrics_output(capsys)
    expected_dimension = {"name": "service", "value": "test_service"}
    expected = serialize_single_metric(metric=metric, dimension=expected_dimension, namespace=namespace)

    # THEN a metric should be logged using the implicitly created "service" dimension
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_service_env_var_with_metrics_instance(monkeypatch, capsys, metric, namespace, service):
    # GIVEN we use POWERTOOLS_SERVICE_NAME
    monkeypatch.setenv("POWERTOOLS_SERVICE_NAME", service)

    # WHEN initializing Metrics without an explicit service name
    metrics = Metrics(namespace=namespace)
    metrics.add_metric(**metric)

    @metrics.log_metrics
    def lambda_handler(_, __):
        pass

    lambda_handler({}, {})

    output = capture_metrics_output(capsys)
    expected_dimension = {"name": "service", "value": service}
    expected = serialize_single_metric(metric=metric, dimension=expected_dimension, namespace=namespace)

    # THEN a metric should be logged using the implicitly created "service" dimension
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_metrics_spillover(monkeypatch, capsys, metric, dimension, namespace, a_hundred_metrics):
    # GIVEN Metrics is initialized and we have over a hundred metrics to add
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)

    # WHEN we add more than 100 metrics
    for _metric in a_hundred_metrics:
        my_metrics.add_metric(**_metric)

    # THEN it should serialize and flush all metrics at the 100th
    # and clear all metrics and dimensions from memory
    output = capture_metrics_output(capsys)
    spillover_metrics = output["_aws"]["CloudWatchMetrics"][0]["Metrics"]
    assert my_metrics.metric_set == {}
    assert len(spillover_metrics) == 100

    # GIVEN we add the 101th metric
    # WHEN we already had a Metric class instance
    # with an existing dimension set from the previous 100th metric batch
    my_metrics.add_metric(**metric)

    # THEN serializing the 101th metric should
    # create a new EMF object with a single metric in it (101th)
    # and contain the same dimension we previously added
    serialized_101th_metric = my_metrics.serialize_metric_set()
    expected_101th_metric = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)
    remove_timestamp(metrics=[serialized_101th_metric, expected_101th_metric])
    assert serialized_101th_metric == expected_101th_metric


def test_metric_values_spillover(monkeypatch, capsys, dimension, namespace, a_hundred_metric_values):
    # GIVEN Metrics is initialized and we have over a hundred metric values to add
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)
    metric = a_hundred_metric_values[0]

    # WHEN we add 100 metric values
    for _metric in a_hundred_metric_values:
        my_metrics.add_metric(**_metric)

    # THEN it should serialize and flush the metric at the 100th value
    # and clear all metrics and dimensions from memory
    output = capture_metrics_output(capsys)
    spillover_values = output[metric["name"]]
    assert my_metrics.metric_set == {}
    assert len(spillover_values) == 100

    # GIVEN we add the 101st metric
    # WHEN we already had a Metric class instance
    # with an existing dimension set from the previous 100th metric batch
    my_metrics.add_metric(**metric)

    # THEN serializing the 101st value should
    # create a new EMF object with a single value in it (101st)
    # and contain the same dimension we previously added
    serialized_101st_metric = my_metrics.serialize_metric_set()
    expected_101st_metric = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)
    remove_timestamp(metrics=[serialized_101st_metric, expected_101st_metric])
    assert serialized_101st_metric == expected_101st_metric


def test_log_metrics_decorator_call_decorated_function(metric, namespace, service):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used to serialize metrics
    @my_metrics.log_metrics
    def lambda_handler(evt, context):
        return True

    # THEN log_metrics should invoke the function it decorates
    # and return no error if we have a namespace and dimension
    assert lambda_handler({}, {}) is True


def test_log_metrics_decorator_with_additional_handler_args(namespace, service):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used to serialize metrics
    # AND the wrapped function uses additional parameters
    @my_metrics.log_metrics
    def lambda_handler(evt, context, additional_arg, additional_kw_arg="default_value"):
        return additional_arg, additional_kw_arg

    # THEN the decorator should not raise any errors when
    # the wrapped function is passed additional arguments
    assert lambda_handler({}, {}, "arg_value", additional_kw_arg="kw_arg_value") == ("arg_value", "kw_arg_value")
    assert lambda_handler({}, {}, "arg_value") == ("arg_value", "default_value")


def test_schema_validation_incorrect_metric_resolution(metric, dimension):
    # GIVEN we pass a metric resolution that is not supported by CloudWatch
    metric["resolution"] = 10  # metric resolution must be 1 (High) or 60 (Standard)

    # WHEN we try adding a new metric
    # THEN it should fail metric unit validation
    with pytest.raises(MetricResolutionError, match="Invalid metric resolution.*60"):
        with single_metric(**metric) as my_metric:
            my_metric.add_dimension(**dimension)


@pytest.mark.parametrize("resolution", ["sixty", False, [], {}, object])
def test_schema_validation_incorrect_metric_resolution_non_integer_enum(metric, dimension, resolution, namespace):
    # GIVEN we pass a metric resolution that is not supported by CloudWatch
    metric["resolution"] = resolution  # metric resolution must be 1 (High) or 60 (Standard)

    # WHEN we try adding a new metric
    # THEN it should fail metric unit validation
    with pytest.raises(MetricResolutionError, match="Invalid metric resolution.*60"):
        with single_metric(namespace=namespace, **metric) as my_metric:
            my_metric.add_dimension(**dimension)


def test_schema_validation_incorrect_metric_unit(metric, dimension, namespace):
    # GIVEN we pass a metric unit that is not supported by CloudWatch
    metric["unit"] = "incorrect_unit"

    # WHEN we try adding a new metric
    # THEN it should fail metric unit validation
    with pytest.raises(MetricUnitError):
        with single_metric(**metric) as my_metric:
            my_metric.add_dimension(**dimension)


def test_schema_validation_no_namespace(metric, dimension):
    # GIVEN we don't add any namespace
    # WHEN we attempt to serialize a valid EMF object
    # THEN it should fail namespace validation
    with pytest.raises(SchemaValidationError, match="Must contain a metric namespace."):
        with single_metric(**metric) as my_metric:
            my_metric.add_dimension(**dimension)


def test_schema_validation_empty_metric_name(metric, dimension, namespace):
    # GIVEN we pass an empty metric name
    my_metrics = AmazonCloudWatchEMFProvider(namespace=namespace)
    metric["name"] = ""

    # WHEN we attempt to add a metric
    # THEN it should fail validation and raise MetricNameError
    with pytest.raises(
        MetricNameError,
        match=f"The metric name should be between {MIN_METRIC_NAME_LENGTH} and {MAX_METRIC_NAME_LENGTH} characters",
    ):
        my_metrics.add_metric(**metric)


def test_schema_validation_long_metric_name(metric, dimension, namespace):
    # GIVEN we pass a metric name outside the maximum length constraint
    my_metrics = AmazonCloudWatchEMFProvider(namespace=namespace)
    metric[
        "name"
    ] = """Lorem ipsum dolor sit amet, consectetuer adipiscing elit. Aenean commodo ligula eget dolor. Aenean massa.
        Cum sociis natoque penatibus et magnis dis parturient montes, nascetur ridiculus mus. Donec quam felis,
        ultricies nec, pellentesque eu, pretium quis,."""

    # WHEN we attempt to serialize a valid EMF object
    # THEN it should fail validation and raise SchemaValidationError
    with pytest.raises(
        MetricNameError,
        match=f"The metric name should be between {MIN_METRIC_NAME_LENGTH} and {MAX_METRIC_NAME_LENGTH} characters",
    ):
        my_metrics.add_metric(**metric)


def test_schema_validation_incorrect_metric_value(metric, dimension, namespace):
    # GIVEN we pass an incorrect metric value (non-numeric)
    metric["value"] = "some_value"

    # WHEN we attempt to serialize a valid EMF object
    # THEN it should fail validation and raise SchemaValidationError
    with pytest.raises(MetricValueError, match=".*is not a valid number"):
        with single_metric(**metric):
            pass


def test_schema_no_metrics(service, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)

    # THEN it should fail validation and raise SchemaValidationError
    with pytest.raises(SchemaValidationError, match="Must contain at least one metric."):
        my_metrics.serialize_metric_set()


def test_exceed_number_of_dimensions(metric, namespace):
    # GIVEN we have more dimensions than CloudWatch supports (N+1)
    dimensions = [{"name": f"test_{i}", "value": "test"} for i in range(MAX_DIMENSIONS + 1)]

    # WHEN we attempt to serialize them into a valid EMF object
    # THEN it should fail validation and raise SchemaValidationError
    with pytest.raises(SchemaValidationError, match="Maximum number of dimensions exceeded.*"):
        with single_metric(**metric, namespace=namespace) as my_metric:
            for dimension in dimensions:
                my_metric.add_dimension(**dimension)


def test_exceed_number_of_dimensions_with_service(metric, namespace, monkeypatch):
    # GIVEN we have service set and add more dimensions than CloudWatch supports (N-1)
    monkeypatch.setenv("POWERTOOLS_SERVICE_NAME", "test_service")
    dimensions = [{"name": f"test_{i}", "value": "test"} for i in range(MAX_DIMENSIONS)]

    # WHEN we attempt to serialize them into a valid EMF object
    # THEN it should fail validation and raise SchemaValidationError
    with pytest.raises(SchemaValidationError, match="Maximum number of dimensions exceeded.*"):
        with single_metric(**metric, namespace=namespace) as my_metric:
            for dimension in dimensions:
                my_metric.add_dimension(**dimension)


def test_overwrite_existing_dimension_at_max_dimensions(capsys, metric, namespace):
    # GIVEN Metrics has reached the maximum number of dimensions
    my_metrics = Metrics(namespace=namespace)
    for i in range(MAX_DIMENSIONS):
        my_metrics.add_dimension(name=f"d{i}", value="original")

    # WHEN we overwrite an existing dimension with a new value
    with pytest.warns(
        PowertoolsUserWarning,
        match="Dimension 'd0' has already been added. The previous value will be overwritten.",
    ):
        my_metrics.add_dimension(name="d0", value="updated")

    # AND overwrite the same dimension again with the same value
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("default")
        my_metrics.add_dimension(name="d0", value="updated")

    # THEN no overwrite warning is emitted for an unchanged value
    assert not [w for w in recorded if "has already been added" in str(w.message)]

    # AND adding a brand-new dimension beyond the limit still raises SchemaValidationError
    with pytest.raises(SchemaValidationError, match="Maximum number of dimensions exceeded.*"):
        my_metrics.add_dimension(name=f"d{MAX_DIMENSIONS}", value="new")

    # AND serialized EMF contains the updated value without exceeding MAX_DIMENSIONS
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()
    output = capture_metrics_output(capsys)
    assert len(output["_aws"]["CloudWatchMetrics"][0]["Dimensions"][0]) == MAX_DIMENSIONS
    assert output["d0"] == "updated"
    assert output[f"d{MAX_DIMENSIONS - 1}"] == "original"


def test_overwrite_existing_dimension_with_empty_value_at_max_dimensions(capsys, metric, namespace):
    # GIVEN Metrics has reached the maximum number of dimensions
    my_metrics = Metrics(namespace=namespace)
    for i in range(MAX_DIMENSIONS):
        my_metrics.add_dimension(name=f"d{i}", value="original")

    # WHEN we try to overwrite an existing dimension with an empty value
    with pytest.warns(PowertoolsUserWarning, match="The dimension d0 doesn't meet the requirements"):
        my_metrics.add_dimension(name="d0", value=" ")

    # THEN the existing dimension keeps its original value and serialization succeeds
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()
    output = capture_metrics_output(capsys)
    assert len(output["_aws"]["CloudWatchMetrics"][0]["Dimensions"][0]) == MAX_DIMENSIONS
    assert output["d0"] == "original"


def test_set_default_dimensions_at_max_dimensions_allows_overwrite(capsys, metric, namespace):
    # GIVEN Metrics has MAX_DIMENSIONS default dimensions set
    my_metrics = Metrics(namespace=namespace)
    defaults = {f"d{i}": "original" for i in range(MAX_DIMENSIONS)}
    my_metrics.set_default_dimensions(**defaults)

    # WHEN we update an existing default dimension at the limit
    with pytest.warns(
        PowertoolsUserWarning,
        match="Dimension 'd0' has already been added. The previous value will be overwritten.",
    ):
        my_metrics.set_default_dimensions(d0="updated")

    # AND re-applying the unchanged default dimension emits no warning
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("default")
        my_metrics.set_default_dimensions(d0="updated")
    assert not [w for w in recorded if "has already been added" in str(w.message)]

    # THEN serialized EMF reflects the updated default dimension
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()
    output = capture_metrics_output(capsys)
    assert len(output["_aws"]["CloudWatchMetrics"][0]["Dimensions"][0]) == MAX_DIMENSIONS
    assert output["d0"] == "updated"


def test_overwrite_existing_dimension_at_max_dimensions_single_metric(capsys, metric, namespace):
    # GIVEN a single_metric that has reached the maximum number of dimensions
    with single_metric(**metric, namespace=namespace) as my_metric:
        for i in range(MAX_DIMENSIONS):
            my_metric.add_dimension(name=f"d{i}", value="original")

        # WHEN we overwrite an existing dimension at the limit
        my_metric.add_dimension(name="d0", value="updated")

        # AND adding a new dimension beyond the limit still raises SchemaValidationError
        with pytest.raises(SchemaValidationError, match="Maximum number of dimensions exceeded.*"):
            my_metric.add_dimension(name=f"d{MAX_DIMENSIONS}", value="new")

    # THEN serialized EMF contains the updated dimension at MAX_DIMENSIONS
    output = capture_metrics_output(capsys)
    assert len(output["_aws"]["CloudWatchMetrics"][0]["Dimensions"][0]) == MAX_DIMENSIONS
    assert output["d0"] == "updated"
    assert output[f"d{MAX_DIMENSIONS - 1}"] == "original"


def test_log_metrics_during_exception(capsys, metric, dimension, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metric(**metric)

    # WHEN log_metrics is used to serialize metrics
    # but an error has been raised during handler execution
    @my_metrics.log_metrics
    def lambda_handler(evt, context):
        raise ValueError("Bubble up")

    with pytest.raises(ValueError):
        lambda_handler({}, {})

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace)

    # THEN we should log metrics either way
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_log_metrics_raise_on_empty_metrics(capsys, metric, dimension, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service="test_service", namespace=namespace)

    # WHEN log_metrics is used with raise_on_empty_metrics param and has no metrics
    @my_metrics.log_metrics(raise_on_empty_metrics=True)
    def lambda_handler(evt, context):
        pass

    # THEN the raised exception should be SchemaValidationError
    # and specifically about the lack of Metrics
    with pytest.raises(SchemaValidationError, match="Must contain at least one metric."):
        lambda_handler({}, {})


def test_all_possible_metric_units(metric, dimension, namespace):
    # GIVEN we add a metric for each metric unit supported by CloudWatch
    # where metric unit as MetricUnit key e.g. "Seconds", "BytesPerSecond"
    for unit in MetricUnit:
        metric["unit"] = unit.name
        # WHEN we iterate over all available metric unit keys from MetricUnit enum
        # THEN we raise no MetricUnitError nor SchemaValidationError
        with single_metric(namespace=namespace, **metric) as my_metric:
            my_metric.add_dimension(**dimension)

    # WHEN we iterate over all available metric unit keys from MetricUnit enum
    all_metric_units = [unit.value for unit in MetricUnit]

    for unit in all_metric_units:
        metric["unit"] = unit  # e.g. "Seconds", "Bytes/Second"
        # THEN we raise no MetricUnitError nor SchemaValidationError
        with single_metric(namespace=namespace, **metric) as my_metric:
            my_metric.add_dimension(**dimension)


def test_metrics_reuse_metric_set(metric, dimension, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN Metrics is initialized one more time
    my_metrics_2 = Metrics(namespace=namespace)

    # THEN Both class instances should have the same metric set
    assert my_metrics_2.metric_set == my_metrics.metric_set


def test_log_metrics_clear_metrics_after_invocation(metric, service, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN log_metrics is used to flush metrics from memory
    @my_metrics.log_metrics
    def lambda_handler(evt, context):
        pass

    lambda_handler({}, {})

    # THEN metric set should be empty after function has been run
    assert my_metrics.metric_set == {}


def test_log_metrics_clear_dimensions_and_metadata_when_no_metrics_are_added(capsys, metric, service, namespace):
    # GIVEN a handler that only adds a metric on some invocations
    my_metrics = Metrics(service=service, namespace=namespace)

    @my_metrics.log_metrics
    def lambda_handler(evt, context):
        if evt.get("skip_metric"):
            my_metrics.add_dimension(name="tenant", value="tenant-a")
            my_metrics.add_dimensions(environment="dev")
            my_metrics.add_metadata(key="request_id", value="request-a")
            return
        my_metrics.add_metric(**metric)

    # WHEN the first invocation adds dimensions and metadata but no metrics
    with pytest.warns(UserWarning, match="No application metrics to publish"):
        lambda_handler({"skip_metric": True}, {})

    # AND the next invocation adds a metric
    lambda_handler({}, {})
    output = capture_metrics_output(capsys)

    # THEN the dimensions and metadata from the first invocation are not emitted
    assert output["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["service"]]
    assert "tenant" not in output
    assert "environment" not in output
    assert "request_id" not in output


def test_log_metrics_raise_on_empty_metrics_clear_dimensions_and_metadata(capsys, metric, service, namespace):
    # GIVEN a handler using raise_on_empty_metrics that only adds a metric on some invocations
    my_metrics = Metrics(service=service, namespace=namespace)

    @my_metrics.log_metrics(raise_on_empty_metrics=True)
    def lambda_handler(evt, context):
        if evt.get("skip_metric"):
            my_metrics.add_dimension(name="tenant", value="tenant-a")
            my_metrics.add_metadata(key="request_id", value="request-a")
            return
        my_metrics.add_metric(**metric)

    # WHEN the first invocation adds dimensions and metadata but no metrics
    with pytest.raises(SchemaValidationError, match="Must contain at least one metric."):
        lambda_handler({"skip_metric": True}, {})

    # AND the next invocation adds a metric
    lambda_handler({}, {})
    output = capture_metrics_output(capsys)

    # THEN the dimensions and metadata from the first invocation are not emitted
    assert output["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["service"]]
    assert "tenant" not in output
    assert "request_id" not in output


def test_log_metrics_non_string_dimension_values(capsys, service, metric, non_str_dimensions, namespace):
    # GIVEN Metrics is initialized and dimensions with non-string values are added
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)
    for dimension in non_str_dimensions:
        my_metrics.add_dimension(**dimension)

    # WHEN we utilize log_metrics to serialize
    # and flush all metrics at the end of a function execution
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    lambda_handler({}, {})
    output = capture_metrics_output(capsys)

    # THEN we should have no exceptions
    # and dimension values should be serialized as strings
    for dimension in non_str_dimensions:
        assert isinstance(output[dimension["name"]], str)


def test_log_metrics_with_explicit_namespace(capsys, metric, service, namespace):
    # GIVEN Metrics is initialized with explicit namespace
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN we utilize log_metrics to serialize
    # and flush all metrics at the end of a function execution
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    lambda_handler({}, {})

    output = capture_metrics_output(capsys)

    # THEN we should have no exceptions and the namespace should be set
    # using the service value passed to Metrics constructor
    assert namespace == output["_aws"]["CloudWatchMetrics"][0]["Namespace"]


def test_log_metrics_with_implicit_dimensions(capsys, metric, namespace, service):
    # GIVEN Metrics is initialized with service specified
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN we utilize log_metrics to serialize and don't explicitly add any dimensions
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    lambda_handler({}, {})

    output = capture_metrics_output(capsys)

    # THEN we should have no exceptions and the dimensions should be set to the name provided in the
    # service passed to Metrics constructor
    assert service == output["service"]


def test_log_metrics_with_renamed_service(capsys, metric, service):
    # GIVEN Metrics is initialized with service specified
    my_metrics = Metrics(service=service, namespace="test_application")
    another_service_dimension = {"name": "service", "value": "another_test_service"}

    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        # WHEN we manually call add_dimension to change the value of the service dimension
        my_metrics.add_dimension(**another_service_dimension)
        my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    output = capture_metrics_output(capsys)

    lambda_handler({}, {})
    second_output = capture_metrics_output(capsys)

    # THEN we should have no exceptions and the dimensions should be set to the name provided in the
    # add_dimension call
    assert output["service"] == another_service_dimension["value"]
    assert second_output["service"] == another_service_dimension["value"]


def test_namespace_var_precedence(monkeypatch, capsys, metric, dimension, namespace):
    # GIVEN we use POWERTOOLS_METRICS_NAMESPACE
    monkeypatch.setenv("POWERTOOLS_METRICS_NAMESPACE", "a_namespace")

    # WHEN creating a metric and explicitly set a namespace
    with single_metric(namespace=namespace, **metric) as my_metrics:
        my_metrics.add_dimension(**dimension)

    output = capture_metrics_output(capsys)

    # THEN namespace should match the explicitly passed variable and not the env var
    assert namespace == output["_aws"]["CloudWatchMetrics"][0]["Namespace"]


def test_log_metrics_capture_cold_start_metric_with_default_name(capsys, namespace, service):
    # GIVEN Metrics is initialized without an explicit function_name parameter
    # AND no POWERTOOLS_METRICS_FUNCTION_NAME environment variable is set
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used with capture_cold_start_metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        pass

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    output = capture_metrics_output(capsys)

    # THEN ColdStart metric and function_name and service dimension should be logged
    # THEN use the Lambda context function_name as value (lowest priority fallback)
    assert output["ColdStart"] == [1.0]
    assert output["function_name"] == "example_fn"
    assert output["service"] == service


def test_log_metrics_capture_cold_start_metric_with_constructor_parameter(monkeypatch, capsys, namespace, service):
    # GIVEN Metrics is initialized with an explicit function_name parameter
    # and POWERTOOLS_METRICS_FUNCTION_NAME environment variable is set
    monkeypatch.setenv("POWERTOOLS_METRICS_FUNCTION_NAME", "example_fn_env_var")
    my_metrics = Metrics(service=service, namespace=namespace, function_name="example_fn_constructor")

    # WHEN log_metrics is used with capture_cold_start_metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        pass

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    output = capture_metrics_output(capsys)

    # THEN ColdStart metric and function_name and service dimension should be logged
    # THEN use the constructor-provided function_name as value (highest priority)
    assert output["ColdStart"] == [1.0]
    assert output["function_name"] == "example_fn_constructor"
    assert output["service"] == service


def test_log_metrics_capture_cold_start_metric_with_env_var(monkeypatch, capsys, namespace, service):
    # GIVEN POWERTOOLS_METRICS_FUNCTION_NAME environment variable is set
    # AND Metrics is initialized without an explicit function_name parameter
    monkeypatch.setenv("POWERTOOLS_METRICS_FUNCTION_NAME", "example_fn_env_var")
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used with capture_cold_start_metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        pass

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    output = capture_metrics_output(capsys)

    # THEN ColdStart metric and function_name and service dimension should be logged
    # THEN use the environment variable value as function_name value (second priority)
    assert output["ColdStart"] == [1.0]
    assert output["function_name"] == "example_fn_env_var"
    assert output["service"] == service


def test_log_metrics_capture_cold_start_metric_no_service(capsys, namespace):
    # GIVEN Metrics is initialized without service
    my_metrics = Metrics(namespace=namespace)

    # WHEN log_metrics is used with capture_cold_start_metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        pass

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    output = capture_metrics_output(capsys)

    # THEN ColdStart metric and function_name dimension should be logged
    assert output["ColdStart"] == [1.0]
    assert output["function_name"] == "example_fn"
    assert output.get("service") is None


def test_emit_cold_start_metric_only_once(capsys, namespace, service, metric):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used with capture_cold_start_metric
    # and handler is called more than once
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        my_metrics.add_metric(**metric)

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))
    _, _ = capture_metrics_output_multiple_emf_objects(capsys)  # ignore first stdout captured

    # THEN ColdStart metric and function_name dimension should be logged once
    lambda_handler({}, LambdaContext("example_fn"))
    output = capture_metrics_output(capsys)

    assert "ColdStart" not in output
    assert "function_name" not in output


def test_log_metrics_decorator_no_metrics_warning(dimensions, namespace, service):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace, service=service)

    # WHEN using the log_metrics decorator and no metrics have been added
    @my_metrics.log_metrics
    def lambda_handler(evt, context):
        pass

    # THEN it should raise a warning instead of throwing an exception
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        lambda_handler({}, {})
        assert len(w) == 1
        assert str(w[-1].message) == (
            "No application metrics to publish. The cold-start metric may be published if enabled. "
            "If application metrics should never be empty, consider using 'raise_on_empty_metrics'"
        )


def test_log_metrics_with_implicit_dimensions_called_twice(capsys, metric, namespace, service):
    # GIVEN Metrics is initialized with service specified
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN we utilize log_metrics to serialize and don't explicitly add any dimensions,
    # and the lambda function is called more than once
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)
        return True

    lambda_handler({}, {})
    output = capture_metrics_output(capsys)

    lambda_handler({}, {})
    second_output = capture_metrics_output(capsys)

    # THEN we should have no exceptions and the dimensions should be set to the name provided in the
    # service passed to Metrics constructor
    assert output["service"] == "test_service"
    assert second_output["service"] == "test_service"

    for metric_record in output["_aws"]["CloudWatchMetrics"]:
        assert ["service"] in metric_record["Dimensions"]

    for metric_record in second_output["_aws"]["CloudWatchMetrics"]:
        assert ["service"] in metric_record["Dimensions"]


def test_add_metadata_non_string_dimension_keys(service, metric, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN we utilize add_metadata with non-string keys
    my_metrics.add_metadata(key=10, value="number_ten")

    # THEN we should have no exceptions
    # and dimension values should be serialized as strings
    expected_metadata = {"10": "number_ten"}
    assert my_metrics.metadata_set == expected_metadata


def test_add_metadata(service, metric, namespace, metadata):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)

    # WHEN we utilize add_metadata with non-string keys
    my_metrics.add_metadata(**metadata)

    # THEN we should have no exceptions
    # and dimension values should be serialized as strings
    assert my_metrics.metadata_set == {metadata["key"]: metadata["value"]}


def test_log_metrics_with_metadata(capsys, metric, dimension, namespace, service, metadata):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)

    # WHEN we utilize log_metrics to serialize and add metadata
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metadata(**metadata)
        pass

    lambda_handler({}, {})

    output = capture_metrics_output(capsys)
    expected = serialize_single_metric(metric=metric, dimension=dimension, namespace=namespace, metadata=metadata)

    # THEN we should have no exceptions and metadata
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_serialize_high_resolution_metric_set_metric_definition(
    metric_with_resolution,
    dimension,
    namespace,
    service,
    metadata,
):
    expected_metric_definition = {
        "single_metric": [1.0],
        "_aws": {
            "Timestamp": 1592237875494,
            "CloudWatchMetrics": [
                {
                    "Namespace": "test_namespace",
                    "Dimensions": [["test_dimension", "service"]],
                    "Metrics": [{"Name": "single_metric", "Unit": "Count", "StorageResolution": 1}],
                },
            ],
        },
        "service": "test_service",
        "username": "test",
        "test_dimension": "test",
    }

    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric_with_resolution)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metadata(**metadata)

    # WHEN metrics are serialized manually
    metric_definition_output = my_metrics.serialize_metric_set()

    # THEN we should emit a valid embedded metric definition object
    assert "Timestamp" in metric_definition_output["_aws"]
    remove_timestamp(metrics=[metric_definition_output, expected_metric_definition])
    assert metric_definition_output == expected_metric_definition


def test_serialize_metric_set_metric_definition(metric, dimension, namespace, service, metadata):
    expected_metric_definition = {
        "single_metric": [1.0],
        "_aws": {
            "Timestamp": 1592237875494,
            "CloudWatchMetrics": [
                {
                    "Namespace": "test_namespace",
                    "Dimensions": [["test_dimension", "service"]],
                    "Metrics": [{"Name": "single_metric", "Unit": "Count"}],
                },
            ],
        },
        "service": "test_service",
        "username": "test",
        "test_dimension": "test",
    }

    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)
    my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metadata(**metadata)

    # WHEN metrics are serialized manually
    metric_definition_output = my_metrics.serialize_metric_set()

    # THEN we should emit a valid embedded metric definition object
    assert "Timestamp" in metric_definition_output["_aws"]
    remove_timestamp(metrics=[metric_definition_output, expected_metric_definition])
    assert metric_definition_output == expected_metric_definition


def test_log_metrics_capture_cold_start_metric_separately(capsys, namespace, service, metric, dimension):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics is used with capture_cold_start_metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        my_metrics.add_metric(**metric)
        my_metrics.add_dimension(**dimension)

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    cold_start_blob, custom_metrics_blob = capture_metrics_output_multiple_emf_objects(capsys)

    # THEN ColdStart metric and function_name dimension should be logged
    # in a separate EMF blob than the application metrics
    assert cold_start_blob["ColdStart"] == [1.0]
    assert cold_start_blob["function_name"] == "example_fn"
    assert cold_start_blob["service"] == service

    # and that application metrics dimensions are not part of ColdStart EMF blob
    assert "test_dimension" not in cold_start_blob

    # THEN application metrics EMF blob should not have
    # ColdStart metric nor function_name dimension
    assert "function_name" not in custom_metrics_blob
    assert "ColdStart" not in custom_metrics_blob

    # and that application metrics are recorded as normal
    assert custom_metrics_blob["service"] == service
    assert custom_metrics_blob["single_metric"] == [float(metric["value"])]
    assert custom_metrics_blob["test_dimension"] == dimension["value"]


def test_log_multiple_metrics(capsys, metrics_same_name, dimensions, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)

    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    # WHEN we utilize log_metrics to serialize
    # and flush multiple metrics with the same name at the end of a function execution
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        for metric in metrics_same_name:
            my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    output = capture_metrics_output(capsys)
    expected = serialize_metrics(metrics=metrics_same_name, dimensions=dimensions, namespace=namespace)

    # THEN we should have no exceptions
    # and a valid EMF object should be flushed correctly
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_serialize_metric_set_metric_definition_multiple_values(
    metrics_same_name,
    dimension,
    namespace,
    service,
    metadata,
):
    expected_metric_definition = {
        "metric_one": [1.0, 5.0],
        "_aws": {
            "Timestamp": 1592237875494,
            "CloudWatchMetrics": [
                {
                    "Namespace": "test_namespace",
                    "Dimensions": [["test_dimension", "service"]],
                    "Metrics": [{"Name": "metric_one", "Unit": "Count"}],
                },
            ],
        },
        "service": "test_service",
        "username": "test",
        "test_dimension": "test",
    }

    # GIVEN Metrics is initialized and multiple metrics are added with the same name
    my_metrics = Metrics(service=service, namespace=namespace)
    for metric in metrics_same_name:
        my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metadata(**metadata)

    # WHEN metrics are serialized manually
    metric_definition_output = my_metrics.serialize_metric_set()

    # THEN we should emit a valid embedded metric definition object
    assert "Timestamp" in metric_definition_output["_aws"]
    remove_timestamp(metrics=[metric_definition_output, expected_metric_definition])
    assert metric_definition_output == expected_metric_definition


def test_metric_manage_metadata_set():
    expected_dict = {"setting": "On"}

    try:
        metric = AmazonCloudWatchEMFProvider(metadata_set=expected_dict)
        assert metric.metadata_set == expected_dict
    except AttributeError:
        pytest.fail("AttributeError should not be raised")


def test_log_persist_default_dimensions(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized and we persist a set of default dimensions
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # WHEN we utilize log_metrics to serialize
    # and flush metrics and clear all metrics and dimensions from memory
    # at the end of a function execution
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        for metric in metrics:
            my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    first_invocation = capture_metrics_output(capsys)

    lambda_handler({}, {})
    second_invocation = capture_metrics_output(capsys)

    # THEN we should have default dimensions in both outputs
    assert "environment" in first_invocation
    assert "environment" in second_invocation


def test_clear_default_dimensions(namespace):
    # GIVEN Metrics is initialized and we persist a set of default dimensions
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # WHEN they are removed via clear_default_dimensions method
    my_metrics.clear_default_dimensions()

    # THEN there should be no default dimensions
    assert not my_metrics.default_dimensions


def test_clear_default_dimensions_removes_them_from_next_flush(capsys, metric, namespace):
    # GIVEN Metrics is initialized and we persist a default dimension
    my_metrics = Metrics(namespace=namespace, service="booking")
    my_metrics.set_default_dimensions(environment="test")

    # WHEN it is removed via clear_default_dimensions before the next flush
    my_metrics.clear_default_dimensions()
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()
    output = capture_metrics_output(capsys)

    # THEN the flushed metric should only have the service dimension
    assert output["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["service"]]
    assert "environment" not in output


def test_clear_default_dimensions_keeps_dimension_added_with_another_value(capsys, metric, namespace):
    # GIVEN a default dimension whose value is then replaced with add_dimension
    my_metrics = Metrics(namespace=namespace, service="booking")
    my_metrics.set_default_dimensions(environment="test")
    with pytest.warns(PowertoolsUserWarning, match="has already been added"):
        my_metrics.add_dimension(name="environment", value="prod")

    # WHEN default dimensions are cleared before the next flush
    my_metrics.clear_default_dimensions()
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()
    output = capture_metrics_output(capsys)

    # THEN the dimension added with add_dimension should still be flushed
    assert output["environment"] == "prod"


def test_set_default_dimensions_no_warning_on_first_call(namespace):
    # GIVEN a Metrics instance with no dimensions set
    my_metrics = Metrics(namespace=namespace)

    # WHEN we persist default dimensions for the first time
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # THEN no overwrite warning should be emitted
    assert not [warning for warning in w if "has already been added" in str(warning.message)]


def test_set_default_dimensions_no_warning_when_unchanged(namespace):
    # GIVEN a Metrics instance with default dimensions persisted
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # WHEN we persist the same default dimensions again e.g., on a warm invocation
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # THEN no overwrite warning should be emitted
    assert not [warning for warning in w if "has already been added" in str(warning.message)]


def test_set_default_dimensions_warns_when_value_changes(namespace):
    # GIVEN a Metrics instance with a default dimension persisted
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test")

    # WHEN we persist the same default dimension with a different value
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        my_metrics.set_default_dimensions(environment="prod")

    # THEN a single overwrite warning should be emitted
    assert len([warning for warning in w if "has already been added" in str(warning.message)]) == 1


def test_log_metrics_with_default_dimensions_no_warning_across_invocations(namespace, metric, capsys):
    # GIVEN a Metrics instance with default dimensions persisted
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)

    # WHEN metrics are flushed across multiple invocations
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        lambda_handler({}, {})
        lambda_handler({}, {})

    # THEN no overwrite warning should be emitted
    assert not [warning for warning in w if "has already been added" in str(warning.message)]


def test_provider_keeps_provided_default_dimensions_dict(namespace):
    # GIVEN a provider constructed with an empty default dimensions dict e.g., the one Metrics shares
    shared_default_dimensions: dict = {}
    my_provider = AmazonCloudWatchEMFProvider(namespace=namespace, default_dimensions=shared_default_dimensions)

    # WHEN default dimensions are set through the provider
    my_provider.set_default_dimensions(environment="test")

    # THEN the provided dict remains in use and receives the update
    assert my_provider.default_dimensions is shared_default_dimensions
    assert shared_default_dimensions == {"environment": "test"}


def test_metrics_shares_default_dimensions_with_provider(namespace):
    # GIVEN a Metrics instance with the default provider
    my_metrics = Metrics(namespace=namespace)

    # WHEN default dimensions are set
    my_metrics.set_default_dimensions(environment="test")

    # THEN Metrics and the provider hold the same dict, both with the update
    assert my_metrics.default_dimensions is my_metrics.provider.default_dimensions
    assert my_metrics.default_dimensions == {"environment": "test"}


def test_add_dimension_no_warning_when_value_unchanged(namespace):
    # GIVEN a Metrics instance with a dimension added
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension("environment", "test")

    # WHEN the same dimension is added again with the same value
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        my_metrics.add_dimension("environment", "test")

    # THEN no overwrite warning should be emitted
    assert not [warning for warning in w if "has already been added" in str(warning.message)]


def test_add_dimensions_with_empty_value(namespace, capsys, metric):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)

    my_dimension = "my_empty_dimension"

    # WHEN we try to add a dimension with empty value
    with pytest.warns(UserWarning, match=f"The dimension {my_dimension} doesn't meet the requirements *"):
        my_metrics.add_dimension(name="my_empty_dimension", value=" ")

    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()

    output = capture_metrics_output(capsys)

    # THEN the serialized metric should not contain this dimension
    assert my_dimension not in output


def _reject_non_finite(constant: str):
    raise ValueError(f"EMF output contains {constant}, which is not valid JSON")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_add_metric_with_non_finite_value(namespace, capsys, metric, dimension, value):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)

    # WHEN we add a non-finite metric value next to a valid metric
    with pytest.warns(PowertoolsUserWarning, match="The metric bad_metric has a non-finite value *"):
        my_metrics.add_metric(name="bad_metric", unit=MetricUnit.Count, value=value)
    my_metrics.add_metric(**metric)
    my_metrics.flush_metrics()

    # THEN the EMF output is valid JSON and only contains the valid metric
    output = json.loads(capsys.readouterr().out.strip(), parse_constant=_reject_non_finite)
    assert "bad_metric" not in output
    assert output[metric["name"]] == [1.0]


def test_single_metric_with_non_finite_value(namespace, capsys):
    # GIVEN a single metric with a NaN value
    # WHEN the context manager exits
    with pytest.warns(PowertoolsUserWarning, match="The metric bad_metric has a non-finite value *"):
        with single_metric(name="bad_metric", unit=MetricUnit.Count, value=float("nan"), namespace=namespace):
            pass

    # THEN nothing is published and no exception is raised
    assert capsys.readouterr().out == ""


def test_single_metric_body_raises(namespace, capsys):
    # GIVEN a single metric whose context manager body raises
    # WHEN the exception leaves the context manager
    with pytest.raises(RuntimeError, match="boom"):
        with single_metric(name="my_metric", unit=MetricUnit.Count, value=1, namespace=namespace):
            raise RuntimeError("boom")

    # THEN no metric or `null` line is printed
    assert capsys.readouterr().out == ""


def test_get_and_set_namespace_and_service_properties(namespace, service, metrics, capsys):
    # GIVEN Metrics instance is initialized without namespace and service
    my_metrics = Metrics()

    # WHEN we set service and namespace before flushing the metric
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.namespace = namespace
        my_metrics.service = service
        for metric in metrics:
            my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    invocation = capture_metrics_output(capsys)

    assert service in json.dumps(invocation)
    assert namespace in json.dumps(invocation)


def test_clear_default_dimensions_with_provider(namespace):
    # GIVEN Metrics is initialized with provider and we persist a set of default dimensions
    my_provider = AmazonCloudWatchEMFProvider(namespace=namespace)
    my_metrics = Metrics(provider=my_provider)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # WHEN they are removed via clear_default_dimensions method
    my_metrics.clear_default_dimensions()

    # THEN there should be no default dimensions in provider and metrics
    assert not my_metrics.default_dimensions
    assert not my_provider.default_dimensions


def test_default_dimensions_across_instances(namespace):
    # GIVEN Metrics is initialized and we persist a set of default dimensions
    my_metrics = Metrics(namespace=namespace)
    my_metrics.set_default_dimensions(environment="test", log_group="/lambda/test")

    # WHEN a new Metrics instance is created
    same_metrics = Metrics()

    # THEN default dimensions should also be present
    assert "environment" in same_metrics.default_dimensions


def test_log_metrics_with_default_dimensions(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized
    my_metrics = Metrics(namespace=namespace)
    default_dimensions = {"environment": "test", "log_group": "/lambda/test"}

    # WHEN we utilize log_metrics with default dimensions to serialize
    # and flush metrics and clear all metrics and dimensions from memory
    # at the end of a function execution
    @my_metrics.log_metrics(default_dimensions=default_dimensions)
    def lambda_handler(evt, ctx):
        for metric in metrics:
            my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    first_invocation = capture_metrics_output(capsys)

    lambda_handler({}, {})
    second_invocation = capture_metrics_output(capsys)

    # THEN we should have default dimensions in both outputs
    assert "environment" in first_invocation
    assert "environment" in second_invocation


def test_metrics_reuse_dimension_set(metric, dimension, namespace):
    # GIVEN Metrics is initialized with a metric and dimension
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metric(**metric)

    # WHEN Metrics is initialized one more time
    my_metrics_2 = Metrics(namespace=namespace)

    # THEN both class instances should have the same dimension set
    assert my_metrics_2.dimension_set == my_metrics.dimension_set


def test_metrics_reuse_metadata_set(metric, dimension, namespace):
    # GIVEN Metrics is initialized with a metric, dimension, and metadata
    my_metrics = Metrics(namespace=namespace)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metric(**metric)
    my_metrics.add_metadata(key="meta", value="data")

    # WHEN Metrics is initialized one more time
    my_metrics_2 = Metrics(namespace=namespace)

    # THEN both class instances should have the same metadata set
    assert my_metrics_2.metadata_set == my_metrics.metadata_set


def test_log_ephemeral_metrics_with_default_dimensions(capsys, metrics, dimensions, namespace):
    # GIVEN Metrics is initialized
    my_metrics = EphemeralMetrics(namespace=namespace)
    default_dimensions = {"environment": "test", "log_group": "/lambda/test"}

    # WHEN we utilize log_metrics with default dimensions to serialize
    # and flush metrics and clear all metrics and dimensions from memory
    # at the end of a function execution
    @my_metrics.log_metrics(default_dimensions=default_dimensions)
    def lambda_handler(evt, ctx):
        for metric in metrics:
            my_metrics.add_metric(**metric)

    lambda_handler({}, {})
    first_invocation = capture_metrics_output(capsys)

    lambda_handler({}, {})
    second_invocation = capture_metrics_output(capsys)

    # THEN we should have default dimensions in both outputs
    assert "environment" in first_invocation
    assert "environment" in second_invocation


def test_ephemeral_metrics_isolated_data_set_with_default_dimension(metric, dimension, namespace, capsys):
    # GIVEN two EphemeralMetrics instances are initialized
    # One with default dimension and another without
    my_metrics = EphemeralMetrics(namespace=namespace)

    my_metrics.set_default_dimensions(dev="powertools")
    isolated_metrics = EphemeralMetrics(namespace=namespace)

    # WHEN metrics added to the both instances
    my_metrics.add_metric(**metric)
    isolated_metrics.add_metric(**metric)

    # THEN the second instance should not have dimensions
    assert my_metrics.metric_set == isolated_metrics.metric_set
    assert my_metrics.dimension_set != isolated_metrics.dimension_set


def test_ephemeral_metrics_isolates_data_set(metric, dimension, namespace, metadata):
    # GIVEN two EphemeralMetrics instances are initialized
    my_metrics = EphemeralMetrics(namespace=namespace)
    isolated_metrics = EphemeralMetrics(namespace=namespace)

    # WHEN metrics, dimensions and metadata are added to the first instance
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metric(**metric)
    my_metrics.add_metadata(**metadata)

    # THEN the non-singleton instance should not have them
    assert my_metrics.metric_set != isolated_metrics.metric_set
    assert my_metrics.metadata_set != isolated_metrics.metadata_set
    assert my_metrics.dimension_set != isolated_metrics.dimension_set


def test_ephemeral_metrics_combined_with_metrics(metric, dimension, namespace, metadata):
    # GIVEN Metrics and EphemeralMetrics instances are initialized
    my_metrics = Metrics(namespace=namespace)
    isolated_metrics = EphemeralMetrics(namespace=namespace)

    # WHEN metrics, dimensions and metadata are added to the first instance
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metric(**metric)
    my_metrics.add_metadata(**metadata)

    # THEN EphemeralMetrics instance should not have them
    assert my_metrics.metric_set != isolated_metrics.metric_set
    assert my_metrics.metadata_set != isolated_metrics.metadata_set
    assert my_metrics.dimension_set != isolated_metrics.dimension_set


def test_ephemeral_metrics_nested_log_metrics(metric, dimension, namespace, metadata, capsys):
    # GIVEN two distinct Metrics are initialized
    my_metrics = Metrics(namespace=namespace)
    isolated_metrics = EphemeralMetrics(namespace=namespace)

    my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metadata(**metadata)

    isolated_metrics.add_metric(**metric)
    isolated_metrics.add_dimension(**dimension)
    isolated_metrics.add_metadata(**metadata)

    # WHEN we nest log_metrics to serialize
    # and flush all metrics at the end of a function execution
    @isolated_metrics.log_metrics
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    lambda_handler({}, {})

    output = capture_metrics_output_multiple_emf_objects(capsys)
    assert len(output) == 2


@pytest.mark.parametrize(
    "timestamp",
    [int((dt.datetime.now() - dt.timedelta(days=2)).timestamp() * 1000), 1711105187000],
)
def test_metric_with_custom_timestamp(namespace, metric, capsys, timestamp):
    # GIVEN Metrics instance is initialized
    my_metrics = Metrics(namespace=namespace)

    # Calculate the metric timestamp as 2 days before the current time
    metric_timestamp = timestamp

    # WHEN we set custom timestamp before to flush the metric
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)
        my_metrics.set_timestamp(metric_timestamp)

    lambda_handler({}, {})
    invocation = capture_metrics_output(capsys)

    # THEN Timestamp must be the custom value
    assert invocation["_aws"]["Timestamp"] == metric_timestamp


def test_metric_custom_timestamp_is_not_reused_on_next_invocation(namespace, metric, capsys):
    # GIVEN Metrics instance is initialized and the first invocation sets a custom timestamp
    my_metrics = Metrics(namespace=namespace)
    custom_timestamp = int((dt.datetime.now() - dt.timedelta(days=2)).timestamp() * 1000)

    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)
        if evt.get("custom"):
            my_metrics.set_timestamp(custom_timestamp)

    # WHEN a first invocation sets a custom timestamp and a second one does not
    lambda_handler({"custom": True}, {})
    first = capture_metrics_output(capsys)
    lambda_handler({}, {})
    second = capture_metrics_output(capsys)

    # THEN only the first invocation uses the custom timestamp
    assert first["_aws"]["Timestamp"] == custom_timestamp
    assert second["_aws"]["Timestamp"] != custom_timestamp


def test_metric_custom_timestamp_more_than_14days_ago(namespace, metric):
    # GIVEN Metrics instance is initialized
    my_metrics = Metrics(namespace=namespace)

    # Setting timestamp outside of contraints with 20 days before
    metric_timestamp = int((dt.datetime.now() - dt.timedelta(days=20)).timestamp() * 1000)

    # WHEN we set a wrong timestamp before to flush the metric
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)
        my_metrics.set_timestamp(metric_timestamp)

    # THEN should raise a warning
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        lambda_handler({}, {})
        assert len(w) == 1
        assert str(w[-1].message) == (
            "This metric doesn't meet the requirements and will be skipped by Amazon CloudWatch. "
            "Ensure the timestamp is within 14 days past or 2 hours future."
        )


def test_metric_custom_timestamp_with_wrong_type(namespace, metric):
    # GIVEN Metrics instance is initialized
    my_metrics = Metrics(namespace=namespace)

    # Setting timestamp outside of contraints with 20 days before
    metric_timestamp = "timestamp_as_string"

    # WHEN we set a wrong timestamp before to flush the metric
    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        my_metrics.add_metric(**metric)
        my_metrics.set_timestamp(metric_timestamp)

    # THEN should raise a warning
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("default")
        lambda_handler({}, {})
        assert len(w) == 1
        assert str(w[-1].message) == (
            "This metric doesn't meet the requirements and will be skipped by Amazon CloudWatch. "
            "Ensure the timestamp is within 14 days past or 2 hours future."
        )


def test_metrics_disabled_with_env_var(monkeypatch, namespace, capsys):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")

    # WHEN metrics is initialized and adding metrics
    metrics = Metrics(namespace=namespace)
    metrics.add_metric(name="test_metric", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN no Powertools metrics should be sent to CloudWatch
    output = capsys.readouterr()
    assert not output.out


def test_metrics_disabled_persists_after_flush(monkeypatch, capsys, namespace):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")
    metrics = Metrics(namespace=namespace)

    # WHEN multiple operations are performed with flush in between
    metrics.add_metric(name="metric1", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN first flush should not emit any metrics
    captured = capsys.readouterr()
    assert not captured.out

    # WHEN adding and flushing more metrics
    metrics.add_metric(name="metric2", unit="Count", value=2)
    metrics.flush_metrics()

    # THEN second flush should also not emit any metrics
    captured = capsys.readouterr()
    assert not captured.out


def test_metrics_disabled_clear_metrics_after_flush(monkeypatch, metric, dimension, metadata, namespace):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")
    my_metrics = Metrics(namespace=namespace)

    # WHEN metrics, dimensions and metadata are added and flushed
    my_metrics.add_metric(**metric)
    my_metrics.add_dimension(**dimension)
    my_metrics.add_metadata(**metadata)
    my_metrics.flush_metrics()

    # THEN they are cleared from memory even though nothing was emitted
    assert my_metrics.metric_set == {}
    assert my_metrics.dimension_set == {}
    assert my_metrics.metadata_set == {}


def test_metrics_disabled_with_namespace_and_service(monkeypatch, capsys):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")

    # WHEN metrics is initialized with namespace and service
    metrics = Metrics(namespace="test_namespace", service="test_service")
    metrics.add_metric(name="test_metric", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN no metrics should have been recorded
    captured = capsys.readouterr()
    assert not captured.out


def test_single_metric_disabled_with_env_var(monkeypatch, capsys, namespace):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")

    # WHEN a single metric is created
    with single_metric(name="test_metric", unit=MetricUnit.Count, value=1, namespace=namespace):
        pass

    # THEN no metrics should have been recorded
    assert not capsys.readouterr().out


def test_single_metric_disabled_with_powertools_dev(monkeypatch, capsys, namespace):
    # GIVEN POWERTOOLS_DEV is enabled and POWERTOOLS_METRICS_DISABLED is not set
    monkeypatch.setenv("POWERTOOLS_DEV", "true")
    monkeypatch.delenv("POWERTOOLS_METRICS_DISABLED", raising=False)

    # WHEN a single metric is created
    with single_metric(name="test_metric", unit=MetricUnit.Count, value=1, namespace=namespace):
        pass

    # THEN no metrics should have been recorded
    assert not capsys.readouterr().out


def test_cold_start_metric_disabled_with_env_var(monkeypatch, capsys, namespace, service):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")
    my_metrics = Metrics(service=service, namespace=namespace)

    # WHEN log_metrics captures the cold start metric
    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        my_metrics.add_metric(name="test_metric", unit=MetricUnit.Count, value=1)

    LambdaContext = namedtuple("LambdaContext", "function_name")
    lambda_handler({}, LambdaContext("example_fn"))

    # THEN neither the cold start metric nor the application metric should have been recorded
    assert not capsys.readouterr().out


def test_metrics_disabled_with_env_var_on_max_metrics_flush(monkeypatch, capsys, namespace):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")
    my_metrics = Metrics(namespace=namespace)

    # WHEN enough metrics are added to trigger the automatic flush
    for i in range(MAX_METRICS):
        my_metrics.add_metric(name=f"metric_{i}", unit=MetricUnit.Count, value=1)

    # THEN no metrics should have been recorded
    assert not capsys.readouterr().out
    # AND the metric set is still cleared
    assert not my_metrics.metric_set


def test_single_metric_does_not_print_when_block_raises(capsys, namespace):
    # GIVEN a single metric block
    # WHEN its body raises
    with pytest.raises(RuntimeError):
        with single_metric(name="test_metric", unit=MetricUnit.Count, value=1, namespace=namespace):
            raise RuntimeError("failure")

    # THEN nothing should have been printed
    assert not capsys.readouterr().out


def test_metrics_enabled_with_env_var_false(monkeypatch, capsys):
    # GIVEN environment variable is set to enable metrics
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "false")

    # WHEN metrics is initialized with namespace and metrics added
    metrics = Metrics(namespace="test")
    metrics.add_metric(name="test_metric", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN metrics should be written to stdout
    output = capsys.readouterr().out
    metrics_output = json.loads(output)

    assert "test_metric" in metrics_output
    assert metrics_output["test_metric"] == [1.0]
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "test"
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Name"] == "test_metric"


def test_metrics_enabled_with_env_var_not_set(monkeypatch, capsys):
    # GIVEN environment variable is not set
    monkeypatch.delenv("POWERTOOLS_METRICS_DISABLED", raising=False)

    # WHEN metrics is initialized with namespace and metrics added
    metrics = Metrics(namespace="test")
    metrics.add_metric(name="test_metric", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN metrics should be written to stdout
    output = capsys.readouterr().out
    metrics_output = json.loads(output)

    assert "test_metric" in metrics_output
    assert metrics_output["test_metric"] == [1.0]
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "test"
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Name"] == "test_metric"


def test_metrics_disabled_with_dev_mode(monkeypatch, namespace, capsys):
    # GIVEN environment variable is set to disable metrics
    monkeypatch.setenv("POWERTOOLS_DEV", "true")

    # WHEN metrics is initialized and adding metrics
    metrics = Metrics(namespace=namespace)
    metrics.add_metric(name="test_metric", unit="Count", value=1)

    # AND flushing metrics
    metrics.flush_metrics()

    # THEN no metrics should have been recorded
    captured = capsys.readouterr()
    assert not captured.out


def test_metrics_enabled_with_dev_mode_false(monkeypatch, capsys):
    # GIVEN environment variable is set to enable metrics
    monkeypatch.setenv("POWERTOOLS_DEV", "false")

    # WHEN metrics is initialized with namespace and metrics added
    metrics = Metrics(namespace="test")
    metrics.add_metric(name="test_metric", unit="Count", value=1)
    metrics.flush_metrics()

    # THEN metrics should be written to stdout
    output = capsys.readouterr().out
    metrics_output = json.loads(output)

    assert "test_metric" in metrics_output
    assert metrics_output["test_metric"] == [1.0]
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "test"
    assert metrics_output["_aws"]["CloudWatchMetrics"][0]["Metrics"][0]["Name"] == "test_metric"


def test_metrics_dev_mode_does_not_override_metrics_disabled(monkeypatch, capsys):
    # GIVEN dev mode is enabled but metrics disabled is explicitly false
    monkeypatch.setenv("POWERTOOLS_DEV", "true")
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "false")

    # WHEN metrics is initialized
    metrics = Metrics(namespace="test")
    metrics.add_metric(name="test_metric", value=1, unit="Count")
    metrics.flush_metrics()

    # THEN metrics should be written to stdout since POWERTOOLS_METRICS_DISABLED is false
    output = capsys.readouterr().out
    assert output  # First verify we have output
    metrics_output = json.loads(output)
    assert metrics_output
    assert "_aws" in metrics_output
    assert any(metric["Name"] == "test_metric" for metric in metrics_output["_aws"]["CloudWatchMetrics"][0]["Metrics"])


def test_metrics_disabled_with_dev_mode_false_and_metrics_disabled_true(monkeypatch, capsys):
    # GIVEN dev mode is false but metrics disabled is true
    monkeypatch.setenv("POWERTOOLS_DEV", "false")
    monkeypatch.setenv("POWERTOOLS_METRICS_DISABLED", "true")

    # WHEN metrics is initialized
    metrics = Metrics(namespace="test")
    metrics.add_metric(name="test_metric", value=1, unit="Count")
    metrics.flush_metrics()

    # THEN no metrics should have been recorded
    captured = capsys.readouterr()
    assert not captured.out


def test_log_metrics_with_durable_context(capsys, metrics, dimensions, namespace, durable_context):
    # GIVEN Metrics is initialized and a durable context wrapping the lambda context
    my_metrics = Metrics(namespace=namespace)
    for metric in metrics:
        my_metrics.add_metric(**metric)
    for dimension in dimensions:
        my_metrics.add_dimension(**dimension)

    @my_metrics.log_metrics
    def lambda_handler(evt, ctx):
        pass

    # WHEN handler is called with durable context
    lambda_handler({}, durable_context)
    output = capture_metrics_output(capsys)
    expected = serialize_metrics(metrics=metrics, dimensions=dimensions, namespace=namespace)

    # THEN metrics should be flushed correctly
    remove_timestamp(metrics=[output, expected])
    assert expected == output


def test_log_metrics_capture_cold_start_metric_with_durable_context(capsys, namespace, service, durable_context):
    # GIVEN Metrics is initialized and a durable context wrapping the lambda context
    my_metrics = Metrics(service=service, namespace=namespace)

    @my_metrics.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, context):
        pass

    # WHEN handler is called with durable context
    lambda_handler({}, durable_context)
    output = capture_metrics_output(capsys)

    # THEN ColdStart metric should use function_name from unwrapped lambda context
    assert output["ColdStart"] == [1.0]
    assert output["function_name"] == "example_fn"


def test_single_metric_log_metrics_with_durable_context(capsys, namespace, durable_context):
    # GIVEN SingleMetric is initialized with a durable context
    metric = SingleMetric(namespace=namespace)

    @metric.log_metrics(capture_cold_start_metric=True)
    def lambda_handler(evt, ctx):
        metric.add_metric(name="TestMetric", unit=MetricUnit.Count, value=1)

    # WHEN handler is called with durable context
    lambda_handler({}, durable_context)
    output = capsys.readouterr().out.strip().split("\n")

    # THEN cold start metric should use function_name from unwrapped context
    cold_start_output = json.loads(output[0])
    assert cold_start_output["ColdStart"] == [1.0]
    assert cold_start_output["function_name"] == "example_fn"
