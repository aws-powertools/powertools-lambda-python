"""
Parameter retrieval exceptions
"""


class GetParameterError(Exception):
    """When a provider raises an exception on parameter retrieval"""


class GetSecretError(GetParameterError):
    """When a provider raises an exception on secret retrieval.

    If both Regions fail, the primary exception is the cause and `failover_error`
    holds the exception from the failover Region.
    """

    failover_error: Exception | None = None


class TransformParameterError(Exception):
    """When a provider fails to transform a parameter value"""


class SetParameterError(Exception):
    """When a provider raises an exception on writing a SSM parameter"""


class SetSecretError(Exception):
    """When a provider raises an exception on writing a secret"""
