import pytest

from aws_lambda_powertools.middleware_factory import lambda_handler_decorator
from aws_lambda_powertools.warnings import PowertoolsUserWarning


def test_factory_explicit_tracing(monkeypatch):
    monkeypatch.setenv("POWERTOOLS_TRACE_DISABLED", "true")

    @lambda_handler_decorator(trace_execution=True)
    def no_op(handler, event, context):
        ret = handler(event, context)
        return ret

    @no_op
    def lambda_handler(evt, ctx):
        return True

    lambda_handler({}, {})


def test_factory_explicit_tracing_env_var(monkeypatch):
    monkeypatch.setenv("POWERTOOLS_TRACE_MIDDLEWARES", "true")
    monkeypatch.setenv("POWERTOOLS_TRACE_DISABLED", "true")

    @lambda_handler_decorator
    def no_op(handler, event, context):
        ret = handler(event, context)
        return ret

    @no_op
    def lambda_handler(evt, ctx):
        return True

    lambda_handler({}, {})


def test_factory_tracing_env_var_unparsable_falls_back_to_default(monkeypatch):
    # GIVEN POWERTOOLS_TRACE_MIDDLEWARES has an empty value
    monkeypatch.setenv("POWERTOOLS_TRACE_MIDDLEWARES", "")
    monkeypatch.setenv("POWERTOOLS_TRACE_DISABLED", "true")

    # WHEN a middleware is created
    # THEN it should warn naming the variable instead of raising ValueError
    with pytest.warns(PowertoolsUserWarning, match="POWERTOOLS_TRACE_MIDDLEWARES"):

        @lambda_handler_decorator
        def no_op(handler, event, context):
            return handler(event, context)

    @no_op
    def lambda_handler(evt, ctx):
        return True

    assert lambda_handler({}, {}) is True
