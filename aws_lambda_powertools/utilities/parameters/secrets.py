"""
AWS Secrets Manager parameter retrieval and caching utility
"""

from __future__ import annotations

import json
import logging
import re
import warnings
from typing import TYPE_CHECKING, Any, Literal, overload

import boto3
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError

from aws_lambda_powertools.shared import user_agent
from aws_lambda_powertools.shared.json_encoder import Encoder
from aws_lambda_powertools.utilities.parameters.base import BaseProvider, resolve_parameters_max_age, transform_value
from aws_lambda_powertools.utilities.parameters.constants import DEFAULT_PROVIDERS, MAX_NAMES_PER_FILTER
from aws_lambda_powertools.utilities.parameters.exceptions import (
    GetSecretError,
    SetSecretError,
    TransformParameterError,
)
from aws_lambda_powertools.warnings import PowertoolsDeprecationWarning

if TYPE_CHECKING:
    from botocore.config import Config
    from mypy_boto3_secretsmanager.client import SecretsManagerClient
    from mypy_boto3_secretsmanager.type_defs import CreateSecretResponseTypeDef

    from aws_lambda_powertools.utilities.parameters.types import TransformOptions

logger = logging.getLogger(__name__)
_THROTTLING_CODES = {"Throttling", "ThrottlingException", "TooManyRequestsException"}


def _is_transient_error(error: Exception, endpoint_url: str) -> bool:
    # Credential refresh can raise the same errors from a different service during a read.
    if isinstance(error, ClientError):
        if error.operation_name != "GetSecretValue":
            return False
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        code = error.response.get("Error", {}).get("Code")
        return 500 <= status < 600 or status == 429 or code in _THROTTLING_CODES
    if isinstance(error, (ConnectTimeoutError, ReadTimeoutError, EndpointConnectionError)):
        return error.kwargs["endpoint_url"].rstrip("/") == endpoint_url.rstrip("/")
    return False


def _validate_failover_region(region: str, client: SecretsManagerClient, session: boto3.session.Session) -> None:
    if not region or region == client.meta.region_name:
        raise ValueError("failover_region must be a different AWS Region")
    if session.get_partition_for_region(region) != client.meta.partition:
        raise ValueError("failover_region must be in the same AWS partition")


class SecretsProvider(BaseProvider):
    """
    AWS Secrets Manager Parameter Provider

    Parameters
    ----------
    config: botocore.config.Config, optional
        Deprecated. Use boto_config instead.
    boto_config: botocore.config.Config, optional
        Botocore configuration for both regional clients.
    boto3_session : boto3.session.Session, optional
        Boto3 session used to create both regional clients.
    boto3_client: SecretsManagerClient, optional
        Secrets Manager client to use. Takes precedence over boto3_session.
    failover_region: str, optional
        Another AWS Region in the same partition with a replica of the secret.
        On transient errors, get() tries this Region after the primary client's retries.
        Use a secret name or the complete primary ARN. The clients must use distinct endpoints.
        Disabled by default. Incompatible with boto3_client.

    Example
    -------
    **Retrieves a parameter value from Secrets Manager**

        >>> from aws_lambda_powertools.utilities.parameters import SecretsProvider
        >>> secrets_provider = SecretsProvider()
        >>>
        >>> value = secrets_provider.get("my-parameter")

    **Read a replicated secret with optional Regional failover**

        >>> from botocore.config import Config
        >>> from aws_lambda_powertools.utilities.parameters import SecretsProvider
        >>>
        >>> config = Config(region_name="us-east-1")
        >>> secrets_provider = SecretsProvider(boto_config=config, failover_region="us-west-2")
        >>> value = secrets_provider.get("my-secret")

    **Retrieves a parameter value from Secrets Manager passing options to the SDK call**

        >>> from aws_lambda_powertools.utilities.parameters import SecretsProvider
        >>> secrets_provider = SecretsProvider()
        >>>
        >>> value = secrets_provider.get("my-parameter", VersionId="f658cac0-98a5-41d9-b993-8a76a7799194")
    """

    def __init__(
        self,
        config: Config | None = None,
        boto_config: Config | None = None,
        boto3_session: boto3.session.Session | None = None,
        boto3_client: SecretsManagerClient | None = None,
        *,
        failover_region: str | None = None,
    ):
        """
        Initialize the Secrets Manager client
        """
        if config:
            warnings.warn(
                message="The 'config' parameter is deprecated in V3 and will be removed in V4. "
                "Please use 'boto_config' instead.",
                category=PowertoolsDeprecationWarning,
                stacklevel=2,
            )

        if failover_region is not None and boto3_client is not None:
            raise ValueError("Use boto3_session instead of boto3_client with failover_region")

        self._config = boto_config or config
        if boto3_client is None:
            boto3_session = boto3_session or boto3.session.Session()
            boto3_client = boto3_session.client("secretsmanager", config=self._config)
            if failover_region is not None:
                _validate_failover_region(failover_region, boto3_client, boto3_session)

        self.client = boto3_client
        self._failover_region = failover_region
        self._session = boto3_session if failover_region else None
        self._failover_client: SecretsManagerClient | None = None

        super().__init__(client=self.client)

    def _replica_id(self, name: str, region: str) -> str | None:
        if not name.startswith("arn:"):
            return name

        # A partial ARN can look complete. Verify the returned ARN after the replica read.
        meta = self.client.meta
        prefix = f"arn:{meta.partition}:secretsmanager:{meta.region_name}:"
        resource = name.removeprefix(prefix)
        if re.fullmatch(r"\d{12}:secret:[\w/+=.@-]+-[a-zA-Z0-9]{6}", resource, re.ASCII):
            return f"arn:{meta.partition}:secretsmanager:{region}:{resource}"
        return None

    def _get_failover_client(self, session: boto3.session.Session, region: str) -> SecretsManagerClient:
        if self._failover_client is not None:
            return self._failover_client

        backup = session.client("secretsmanager", region_name=region, config=self._config)
        if backup.meta.endpoint_url.rstrip("/") == self.client.meta.endpoint_url.rstrip("/"):
            raise ValueError("The primary and failover clients use the same endpoint")
        user_agent.register_feature_to_client(client=backup, feature="parameters")
        self._failover_client = backup
        return backup

    def _get(self, name: str, **sdk_options) -> str | bytes:
        """
        Retrieve a secret from AWS Secrets Manager

        Parameters
        ----------
        name: str
            Name of the parameter
        sdk_options: dict, optional
            Dictionary of options that will be passed to the Secrets Manager get_secret_value API call
        """

        # Explicit arguments will take precedence over keyword arguments
        sdk_options["SecretId"] = name

        client = self.client
        try:
            secret_value = client.get_secret_value(**sdk_options)
        except Exception as primary_error:
            if (
                self._failover_region is None
                or self._session is None
                or not _is_transient_error(primary_error, client.meta.endpoint_url)
            ):
                raise
            replica_id = self._replica_id(name, self._failover_region)
            if replica_id is None:
                raise

            try:
                client = self._get_failover_client(self._session, self._failover_region)
                sdk_options["SecretId"] = replica_id
                secret_value = client.get_secret_value(**sdk_options)
                if replica_id != name and secret_value.get("ARN") != replica_id:
                    raise ValueError("The response did not identify the expected replica ARN")
            except Exception as failover_error:
                error = GetSecretError(
                    f"Unable to retrieve secret in {self.client.meta.region_name} or {self._failover_region}",
                )
                error.failover_error = failover_error
                raise error from primary_error

        if self._failover_region:
            logger.debug("Retrieved secret from Region %s", client.meta.region_name)

        if "SecretString" in secret_value:
            return secret_value["SecretString"]

        return secret_value["SecretBinary"]

    def _get_multiple(self, names: list[str], **sdk_options) -> dict[str, Any]:  # type: ignore[override]  # ty: ignore[invalid-method-override]
        """
        Retrieve multiple secrets using AWS Secrets Manager batch_get_secret_value API

        Parameters
        ----------
        names: list[str]
            List of secret names to retrieve
        sdk_options: dict, optional
            Additional options passed to batch_get_secret_value API call

        Returns
        -------
        dict[str, str]
            Dictionary mapping secret names to their values

        Raises
        ------
        GetParameterError
            When the parameter provider fails to retrieve secrets
        """

        # A filter takes at most 10 values, so names are requested in groups of 10.
        # Every request keeps any Filters the caller passed, without mutating the caller's list.
        caller_filters = sdk_options.get("Filters", [])

        # Remove SecretIdList if present to avoid conflicts, and a caller's NextToken,
        # since pagination is handled below for each group
        sdk_options.pop("SecretIdList", None)
        sdk_options.pop("NextToken", None)

        secrets: dict[str, Any] = {}
        requested_names = set(names)

        for start in range(0, len(names), MAX_NAMES_PER_FILTER):
            name_filter = {"Key": "name", "Values": names[start : start + MAX_NAMES_PER_FILTER]}
            request = {**sdk_options, "Filters": [*caller_filters, name_filter]}

            # Handle pagination automatically
            while True:
                try:
                    response = self.client.batch_get_secret_value(**request)
                except Exception as exc:
                    raise GetSecretError(f"Failed to retrieve secrets: {str(exc)}") from exc

                # Process successful secrets
                for secret in response.get("SecretValues", []):
                    secret_name = secret["Name"]
                    if secret_name not in requested_names:
                        continue

                    # Extract secret value (SecretString or SecretBinary)
                    if "SecretString" in secret:
                        secrets[secret_name] = secret["SecretString"]
                    elif "SecretBinary" in secret:
                        secrets[secret_name] = secret["SecretBinary"]

                # Check if there are more results
                next_token = response.get("NextToken")
                if not next_token:
                    break
                request["NextToken"] = next_token

        # If no secrets were found, raise an error
        if not secrets:
            raise GetSecretError(f"No secrets found matching the provided names: {names}")

        return secrets

    def get_multiple(  # type: ignore[override]  # ty: ignore[invalid-method-override]
        self,
        names: list[str],
        max_age: int | None = None,
        transform: TransformOptions = None,
        raise_on_transform_error: bool = False,
        force_fetch: bool = False,
        **sdk_options,
    ) -> dict[str, Any]:
        """
        Retrieve multiple secrets by name from AWS Secrets Manager

        Parameters
        ----------
        names: list[str]
            List of secret names to retrieve
        max_age: int, optional
            Maximum age of the cached value
        transform: str, optional
            Optional transformation of the parameter value. Supported values
            are "json" for JSON strings and "binary" for base 64 encoded values.
        raise_on_transform_error: bool, optional
            Raises an exception if any transform fails, otherwise this will
            return a None value for each transform that failed
        force_fetch: bool, optional
            Force update even before a cached item has expired, defaults to False
        sdk_options: dict, optional
            Arguments that will be passed directly to the underlying API call

        Returns
        -------
        dict[str, str | bytes | dict]
            Dictionary mapping secret names to their values

        Raises
        ------
        GetParameterError
            When the parameter provider fails to retrieve secrets
        TransformParameterError
            When the parameter provider fails to transform a secret value
        """
        if not names:
            raise GetSecretError("You must provide at least one secret name")

        # Create a unique cache key for this batch of secrets
        # Use sorted names to ensure consistent caching regardless of order
        cache_key_name = "|".join(sorted(names))
        key = self._build_cache_key(
            name=cache_key_name,
            transform=transform,
            is_nested=True,
            sdk_options=sdk_options,
        )

        # If max_age is not set, resolve it from the environment variable, defaulting to DEFAULT_MAX_AGE_SECS
        max_age = resolve_parameters_max_age(choice=max_age)

        if not force_fetch and self.has_not_expired_in_cache(key):
            cached_values = self.fetch_from_cache(key)
            # Return only the requested secrets from cache (in case cache has more)
            return {name: cached_values[name] for name in names if name in cached_values}

        try:
            values = self._get_multiple(names, **sdk_options)
        except Exception as exc:
            raise GetSecretError(str(exc)) from exc

        if transform:
            # Transform each secret value
            transformed_values = {}
            for name, value in values.items():
                try:
                    transformed_values[name] = transform_value(
                        key=name,
                        value=value,
                        transform=transform,
                        raise_on_transform_error=raise_on_transform_error,
                    )
                except TransformParameterError:
                    if raise_on_transform_error:
                        raise
                    transformed_values[name] = None  # pragma: no cover
            values = transformed_values

        # Cache the results
        self.add_to_cache(key=key, value=values, max_age=max_age)

        return values

    def _create_secret(self, name: str, **sdk_options) -> CreateSecretResponseTypeDef:
        """
        Create a secret with the given name.

        Parameters:
        ----------
        name: str
            The name of the secret.
        **sdk_options:
            Additional options to be passed to the create_secret method.

        Raises:
            SetSecretError: If there is an error setting the secret.
        """
        try:
            sdk_options["Name"] = name
            return self.client.create_secret(**sdk_options)
        except Exception as exc:
            raise SetSecretError(f"Error setting secret - {str(exc)}") from exc

    def _update_secret(self, name: str, **sdk_options):
        """
        Update a secret with the given name.

        Parameters:
        ----------
        name: str
            The name of the secret.
        **sdk_options:
            Additional options to be passed to the create_secret method.
        """
        sdk_options["SecretId"] = name
        return self.client.put_secret_value(**sdk_options)

    def set(
        self,
        name: str,
        value: str | bytes | dict,
        *,  # force keyword arguments
        client_request_token: str | None = None,
        **sdk_options,
    ) -> CreateSecretResponseTypeDef:
        """
        Modify the details of a secret or create a new secret if it doesn't already exist.

        We aim to minimize API calls by assuming that the secret already exists and needs updating.
        If it doesn't exist, we attempt to create a new one. Refer to the following workflow for a better understanding:


                          ┌────────────────────────┐      ┌─────────────────┐
                ┌───────▶│Resource NotFound error?│────▶│Create Secret API│─────┐
                │         └────────────────────────┘      └─────────────────┘     │
                │                                                                 │
                │                                                                 │
                │                                                                 ▼
        ┌─────────────────┐                                              ┌─────────────────────┐
        │Update Secret API│────────────────────────────────────────────▶│ Return or Exception │
        └─────────────────┘                                              └─────────────────────┘

        Parameters
        ----------
        name: str
            The ARN or name of the secret to add a new version to or create a new one.
        value: str, dict or bytes
            Specifies text data that you want to encrypt and store in this new version of the secret.
        client_request_token: str, optional
            This value helps ensure idempotency. It's recommended that you generate
            a UUID-type value to ensure uniqueness within the specified secret.
            This value becomes the VersionId of the new version. This field is
            auto-populated if not provided, but no idempotency will be enforced this way.
        sdk_options: dict, optional
            Dictionary of options that will be passed to the Secrets Manager update_secret API call

        Raises
        ------
        SetSecretError
            When attempting to update or create a secret fails.

        Returns:
        -------
        SetSecretResponse:
            The dict returned by boto3.

        Example
        -------
        **Sets a secret***

            >>> from aws_lambda_powertools.utilities import parameters
            >>>
            >>> parameters.set_secret(name="llamas-are-awesome", value="supers3cr3tllam@passw0rd")

        **Sets a secret and includes an client_request_token**

            >>> from aws_lambda_powertools.utilities import parameters
            >>> import uuid
            >>>
            >>> parameters.set_secret(
                    name="my-secret",
                    value='{"password": "supers3cr3tllam@passw0rd"}',
                    client_request_token=str(uuid.uuid4())
                )

        URLs:
        -------
            https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/secretsmanager/client/put_secret_value.html
            https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/secretsmanager/client/create_secret.html
        """

        if isinstance(value, dict):
            value = json.dumps(value, cls=Encoder)

        if isinstance(value, bytes):
            sdk_options["SecretBinary"] = value
        else:
            sdk_options["SecretString"] = value

        if client_request_token:
            sdk_options["ClientRequestToken"] = client_request_token

        try:
            logger.debug(f"Attempting to update secret {name}")
            response = self._update_secret(name=name, **sdk_options)
        except self.client.exceptions.ResourceNotFoundException:
            logger.debug(f"Secret {name} doesn't exist, creating a new one")
            response = self._create_secret(name=name, **sdk_options)
        except Exception as exc:
            raise SetSecretError(f"Error setting secret - {str(exc)}") from exc

        # Remove any cached value for this secret so the next read returns what we just wrote
        self._invalidate_cache(name)

        return response


@overload
def get_secret(
    name: str,
    transform: None = None,
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> str: ...


@overload
def get_secret(
    name: str,
    transform: Literal["json"],
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> dict: ...


@overload
def get_secret(
    name: str,
    transform: Literal["binary"],
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> str | bytes | dict: ...


@overload
def get_secret(
    name: str,
    transform: Literal["auto"],
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> bytes: ...


def get_secret(
    name: str,
    transform: TransformOptions = None,
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> str | bytes | dict | None:
    """
    Retrieve a parameter value from AWS Secrets Manager

    Parameters
    ----------
    name: str
        Name of the parameter
    transform: str, optional
        Transforms the content from a JSON object ('json') or base64 binary string ('binary')
    force_fetch: bool, optional
        Force update even before a cached item has expired, defaults to False
    max_age: int, optional
        Maximum age of the cached value
    sdk_options: dict, optional
        Dictionary of options that will be passed to the get_secret_value call

    Raises
    ------
    GetParameterError
        When the parameter provider fails to retrieve a parameter value for
        a given name.
    TransformParameterError
        When the parameter provider fails to transform a parameter value.

    Example
    -------
    **Retrieves a secret***

        >>> from aws_lambda_powertools.utilities.parameters import get_secret
        >>>
        >>> get_secret("my-secret")

    **Retrieves a secret and transforms using a JSON deserializer***

        >>> from aws_lambda_powertools.utilities.parameters import get_secret
        >>>
        >>> get_secret("my-secret", transform="json")

    **Retrieves a secret and passes custom arguments to the SDK**

        >>> from aws_lambda_powertools.utilities.parameters import get_secret
        >>>
        >>> get_secret("my-secret", VersionId="f658cac0-98a5-41d9-b993-8a76a7799194")
    """

    # If max_age is not set, resolve it from the environment variable, defaulting to DEFAULT_MAX_AGE_SECS
    max_age = resolve_parameters_max_age(choice=max_age)

    # Only create the provider if this function is called at least once
    if "secrets" not in DEFAULT_PROVIDERS:
        DEFAULT_PROVIDERS["secrets"] = SecretsProvider()

    return DEFAULT_PROVIDERS["secrets"].get(
        name,
        max_age=max_age,
        transform=transform,
        force_fetch=force_fetch,
        **sdk_options,
    )


def get_secrets_by_name(
    names: list[str],
    transform: TransformOptions = None,
    force_fetch: bool = False,
    max_age: int | None = None,
    **sdk_options,
) -> dict[str, str | bytes | dict]:
    """
    Retrieve multiple secrets by name from AWS Secrets Manager

    Parameters
    ----------
    names: list[str]
        List of secret names to retrieve
    transform: str, optional
        Transforms the content from a JSON object ('json') or base64 binary string ('binary')
    force_fetch: bool, optional
        Force update even before a cached item has expired, defaults to False
    max_age: int, optional
        Maximum age of the cached value
    sdk_options: dict, optional
        Dictionary of options that will be passed to the batch_get_secret_value call

    Raises
    ------
    GetParameterError
        When the parameter provider fails to retrieve secrets
    TransformParameterError
        When the parameter provider fails to transform a secret value

    Returns
    -------
    dict[str, str | bytes | dict]
        Dictionary mapping secret names to their values

    Example
    -------
    **Retrieves multiple secrets**

        >>> from aws_lambda_powertools.utilities.parameters import get_secrets_by_name
        >>>
        >>> secrets = get_secrets_by_name(["db-password", "api-key", "jwt-secret"])
        >>> print(secrets["db-password"])

    **Retrieves multiple secrets with JSON transformation**

        >>> from aws_lambda_powertools.utilities.parameters import get_secrets_by_name
        >>>
        >>> secrets = get_secrets_by_name(["config", "settings"], transform="json")
        >>> print(secrets["config"]["database_url"])

    **Retrieves multiple secrets with additional filters**

        >>> from aws_lambda_powertools.utilities.parameters import get_secrets_by_name
        >>>
        >>> secrets = get_secrets_by_name(
        ...     names=["app-secret"],
        ...     Filters=[{"Key": "primary-region", "Values": ["us-east-1"]}]
        ... )
    """
    if not names:
        raise GetSecretError("You must provide at least one secret name")

    # If max_age is not set, resolve it from the environment variable, defaulting to DEFAULT_MAX_AGE_SECS
    max_age = resolve_parameters_max_age(choice=max_age)

    # Only create the provider if this function is called at least once
    if "secrets" not in DEFAULT_PROVIDERS:
        DEFAULT_PROVIDERS["secrets"] = SecretsProvider()

    return DEFAULT_PROVIDERS["secrets"].get_multiple(
        names=names,
        max_age=max_age,
        transform=transform,
        force_fetch=force_fetch,
        **sdk_options,
    )


def set_secret(
    name: str,
    value: str | bytes,
    *,  # force keyword arguments
    client_request_token: str | None = None,
    **sdk_options,
) -> CreateSecretResponseTypeDef:
    """
    Modify the details of a secret or create a new secret if it doesn't already exist.

    We aim to minimize API calls by assuming that the secret already exists and needs updating.
    If it doesn't exist, we attempt to create a new one. Refer to the following workflow for a better understanding:


                      ┌────────────────────────┐      ┌─────────────────┐
            ┌───────▶│Resource NotFound error?│────▶│Create Secret API│─────┐
            │         └────────────────────────┘      └─────────────────┘     │
            │                                                                 │
            │                                                                 │
            │                                                                 ▼
    ┌─────────────────┐                                              ┌─────────────────────┐
    │Update Secret API│────────────────────────────────────────────▶│ Return or Exception │
    └─────────────────┘                                              └─────────────────────┘

    Parameters
    ----------
    name: str
        The ARN or name of the secret to add a new version to or create a new one.
    value: str, dict or bytes
        Specifies text data that you want to encrypt and store in this new version of the secret.
    client_request_token: str, optional
        This value helps ensure idempotency. It's recommended that you generate
        a UUID-type value to ensure uniqueness within the specified secret.
        This value becomes the VersionId of the new version. This field is
        auto-populated if not provided, but no idempotency will be enforced this way.
    sdk_options: dict, optional
        Dictionary of options that will be passed to the Secrets Manager update_secret API call

    Raises
    ------
    SetSecretError
        When attempting to update or create a secret fails.

    Returns:
    -------
    SetSecretResponse:
        The dict returned by boto3.

    Example
    -------
    **Sets a secret***

        >>> from aws_lambda_powertools.utilities import parameters
        >>>
        >>> parameters.set_secret(name="llamas-are-awesome", value="supers3cr3tllam@passw0rd")

    **Sets a secret and includes an client_request_token**

        >>> from aws_lambda_powertools.utilities import parameters
        >>>
        >>> parameters.set_secret(
                name="my-secret",
                value='{"password": "supers3cr3tllam@passw0rd"}',
                client_request_token="YOUR_TOKEN_HERE"
            )

    URLs:
    -------
        https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/secretsmanager/client/put_secret_value.html
        https://boto3.amazonaws.com/v1/documentation/api/latest/reference/services/secretsmanager/client/create_secret.html
    """

    # Only create the provider if this function is called at least once
    if "secrets" not in DEFAULT_PROVIDERS:
        DEFAULT_PROVIDERS["secrets"] = SecretsProvider()

    return DEFAULT_PROVIDERS["secrets"].set(
        name=name,
        value=value,
        client_request_token=client_request_token,
        **sdk_options,
    )
