---
title: REST API
description: Core utility
---

Event handler for Amazon API Gateway REST and HTTP APIs, Application Load Balancer (ALB), Lambda Function URLs, and VPC Lattice.

## Key Features

* Lightweight routing to reduce boilerplate for API Gateway REST/HTTP API, ALB and Lambda Function URLs
* Support for CORS, binary and Gzip compression, Decimals JSON encoding and bring your own JSON serializer
* Built-in integration with [Event Source Data Classes utilities](../../utilities/data_classes.md){target="_blank"} for self-documented event schema
* Works with micro function (one or a few routes) and monolithic functions (all routes)
* Native async handler support with `resolve_async()` for non-blocking I/O
* Support for Middleware
* Support for OpenAPI schema generation
* Support data validation for requests/responses

## Getting started

???+ tip
    All examples shared in this documentation are available within the [project repository](https://github.com/aws-powertools/powertools-lambda-python/tree/develop/examples){target="_blank"}.

### Install

!!! info "This is not necessary if you're installing Powertools for AWS Lambda (Python) via [Lambda Layer/SAR](../../getting-started/install.md#lambda-layer){target="_blank"}."

**When using the data validation feature**, you need to add `pydantic` as a dependency in your preferred tool _e.g., requirements.txt, pyproject.toml_. At this time, we only support Pydantic V2.

### Required resources

<!-- markdownlint-disable-next-line MD013 -->
If you're using any API Gateway integration, you must have an existing [API Gateway Proxy integration](https://docs.aws.amazon.com/apigateway/latest/developerguide/set-up-lambda-proxy-integrations.html){target="_blank"} or [ALB](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/lambda-functions.html){target="_blank"} configured to invoke your Lambda function.

In case of using [VPC Lattice](https://docs.aws.amazon.com/lambda/latest/dg/services-vpc-lattice.html){target="_blank"}, you must have a service network configured to invoke your Lambda function.

This is the sample infrastructure for API Gateway and Lambda Function URLs we are using for the examples in this documentation.

???+ info "There is no additional permissions or dependencies required to use this utility."

=== "API Gateway SAM Template"

    ```yaml title="AWS Serverless Application Model (SAM) example"
    --8<-- "examples/event_handler_rest/sam/template.yaml"
    ```

=== "Lambda Function URL SAM Template"

    ```yaml title="AWS Serverless Application Model (SAM) example"
    --8<-- "examples/event_handler_lambda_function_url/sam/template.yaml"
    ```

### Event Resolvers

Before you decorate your functions to handle a given path and HTTP method(s), you need to initialize a resolver. A resolver will handle request resolution, including [one or more routers](#split-routes-with-router), and give you access to the current event via typed properties.

By default, we will use `APIGatewayRestResolver` throughout the documentation. You can use any of the following:

<!-- markdownlint-disable MD051 -->
| Resolver                                                | AWS service                            |
| ------------------------------------------------------- | -------------------------------------- |
| **[`APIGatewayRestResolver`](#api-gateway-rest-api)**   | Amazon API Gateway REST API            |
| **[`APIGatewayHttpResolver`](#api-gateway-http-api)**   | Amazon API Gateway HTTP API            |
| **[`ALBResolver`](#application-load-balancer)**         | Amazon Application Load Balancer (ALB) |
| **[`LambdaFunctionUrlResolver`](#lambda-function-url)** | AWS Lambda Function URL                |
| **[`VPCLatticeResolver`](#vpc-lattice)**                | Amazon VPC Lattice                     |
| **[`HttpResolverLocal`](#http-resolver-asgi)**         | ASGI-compatible resolver               |
<!-- markdownlint-enable MD051 -->

#### Response auto-serialization

> Want full control of the response, headers and status code? [Read about `Response` object here](#fine-grained-responses).

For your convenience, we automatically perform these if you return a dictionary response:

1. Auto-serialize `dictionary` responses to JSON and trim it
2. Include the response under each resolver's equivalent of a `body`
3. Set `Content-Type` to `application/json`
4. Set `status_code` to 200 (OK)

=== "getting_started_resolvers_response_serialization.py"

    ```python hl_lines="9"
    --8<-- "examples/event_handler_rest/src/getting_started_resolvers_response_serialization.py"
    ```

    1. This dictionary will be serialized, trimmed, and included under the `body` key

=== "getting_started_resolvers_response_serialization_output.json"

    ```json hl_lines="8"
    --8<-- "examples/event_handler_rest/src/getting_started_resolvers_response_serialization_output.json"
    ```

??? info "Coming from Flask? We also support tuple response"
    You can optionally set a different HTTP status code as the second argument of the tuple.

    ```python hl_lines="15 16"
    --8<-- "examples/event_handler_rest/src/getting_started_return_tuple.py"
    ```

#### API Gateway REST API

When using Amazon API Gateway REST API to front your Lambda functions, you can use `APIGatewayRestResolver`.

Here's an example on how we can handle the `/todos` path.

???+ info "Trailing slash in routes"
    For `APIGatewayRestResolver`, we seamless handle routes with a trailing slash (`/todos/`).

=== "getting_started_rest_api_resolver.py"

    ```python hl_lines="5 11 14 28"
    --8<-- "examples/event_handler_rest/src/getting_started_rest_api_resolver.py"
    ```

=== "getting_started_rest_api_resolver.json"

    This utility uses `path` and `httpMethod` to route to the right function. This helps make unit tests and local invocation easier too.

    ```json hl_lines="4-5"
    --8<-- "examples/event_handler_rest/src/getting_started_rest_api_resolver.json"
    ```

=== "getting_started_rest_api_resolver_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/getting_started_rest_api_resolver_output.json"
    ```

#### API Gateway HTTP API

When using Amazon API Gateway HTTP API to front your Lambda functions, you can use `APIGatewayHttpResolver`.

<!-- markdownlint-disable MD013 -->
???+ note
    Using HTTP API v1 payload? Use `APIGatewayRestResolver` instead. `APIGatewayHttpResolver` defaults to v2 payload.

    If you're using Terraform to deploy a HTTP API, note that it defaults the [payload_format_version](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/resources/apigatewayv2_integration#payload_format_version){target="_blank" rel="nofollow"} value to 1.0 if not specified.
<!-- markdownlint-enable MD013 -->

```python hl_lines="5 11" title="Using HTTP API resolver"
--8<-- "examples/event_handler_rest/src/getting_started_http_api_resolver.py"
```

#### Application Load Balancer

When using Amazon Application Load Balancer (ALB) to front your Lambda functions, you can use `ALBResolver`.

```python hl_lines="5 11" title="Using ALB resolver"
--8<-- "examples/event_handler_rest/src/getting_started_alb_api_resolver.py"
```

##### Validate response size

ALB limits the complete response JSON returned by Lambda to [1 MB](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/lambda-functions.html){target="_blank"}. An oversized response can produce a 502 error even when the Lambda handler finishes successfully.

Set `enable_response_size_validation=True` to check the response against the 1,048,576-byte limit before returning it to ALB. This option is disabled by default and applies only to `ALBResolver`, through both `resolve()` and `resolve_async()`.

The check includes the JSON envelope, serialized body, headers, and cookies after compression and base64 encoding. It follows the Lambda Python runtime's JSON encoding, including escaping and UTF-8 byte lengths.

When the limit is exceeded, `ResponseSizeExceededError` exposes `actual_size` and `max_size`, both in bytes. Without a registered exception handler, the exception propagates and fails the invocation. You can register a handler to log the sizes and return a small 500 response:

```python hl_lines="7 10-22" title="Validate ALB response size"
--8<-- "examples/event_handler_rest/src/alb_response_size_validation.py"
```

The handler's response is also validated. If it exceeds the limit, the exception propagates without invoking the handler again.

#### Lambda Function URL

When using [AWS Lambda Function URL](https://docs.aws.amazon.com/lambda/latest/dg/urls-configuration.html){target="_blank"}, you can use `LambdaFunctionUrlResolver`.

=== "getting_started_lambda_function_url_resolver.py"

    ```python hl_lines="5 11" title="Using Lambda Function URL resolver"
    --8<-- "examples/event_handler_lambda_function_url/src/getting_started_lambda_function_url_resolver.py"
    ```

=== "getting_started_lambda_function_url_resolver.json"

    ```json hl_lines="4-5" title="Example payload delivered to the handler"
    --8<-- "examples/event_handler_lambda_function_url/src/getting_started_lambda_function_url_resolver.json"
    ```

#### VPC Lattice

When using [VPC Lattice with AWS Lambda](https://docs.aws.amazon.com/lambda/latest/dg/services-vpc-lattice.html){target="_blank"}, you can use `VPCLatticeV2Resolver`.

=== "Payload v2 (Recommended)"

    ```python hl_lines="5 11" title="Using VPC Lattice resolver"
    --8<-- "examples/event_handler_rest/src/getting_started_vpclatticev2_resolver.py"
    ```

=== "Payload v2 (Recommended) - Sample Event"

    ```json hl_lines="2 3" title="Example payload delivered to the handler"
    --8<-- "examples/event_handler_rest/src/getting_started_vpclatticev2_resolver.json"
    ```

=== "Payload v1"

    ```python hl_lines="5 11" title="Using VPC Lattice resolver"
    --8<-- "examples/event_handler_rest/src/getting_started_vpclattice_resolver.py"
    ```

=== "Payload v1 - Sample Event"

    ```json hl_lines="2 3" title="Example payload delivered to the handler"
    --8<-- "examples/event_handler_rest/src/getting_started_vpclattice_resolver.json"
    ```

--8<-- "docs/includes/_http_resolver_local.md"

### Dynamic routes

You can use `/todos/<todo_id>` to configure dynamic URL paths, where `<todo_id>` will be resolved at runtime.

Each dynamic route you set must be part of your function signature. This allows us to call your function using keyword arguments when matching your dynamic route.

???+ tip
    You can also nest dynamic paths, for example `/todos/<todo_id>/<todo_status>`.

=== "dynamic_routes.py"

    ```python hl_lines="16 18"
    --8<-- "examples/event_handler_rest/src/dynamic_routes.py"
    ```

=== "dynamic_routes.json"

    ```json
    --8<-- "examples/event_handler_rest/src/dynamic_routes.json"
    ```

#### Dynamic path mechanism

Dynamic path parameters are defined using angle brackets `<parameter_name>` syntax. These parameters are automatically converted to regex patterns for efficient route matching and performance gains.

**Syntax**: `/path/<parameter_name>`

* **Parameter names** must contain only word characters (letters, numbers, underscore)
* **Captured values** can contain letters, numbers, underscores, and these special characters: `-._~()'!*:@,;=+&$%<> \[]{}|^`. Reserved characters must be percent-encoded in URLs to prevent errors.

| Route Pattern            | Matches                                          | Doesn't Match                |
| ------------------------ | ------------------------------------------------ | ---------------------------- |
| `/users/<user_id>`       | `/users/123`, `/users/user-456`                  | `/users/123/profile`         |
| `/api/<version>/users`   | `/api/v1/users`, `/api/2.0/users`                | `/api/users`                 |
| `/files/<path>`          | `/files/document.pdf`, `/files/folder%20name`    | `/files/sub/folder/file.txt` |
| `/files/<folder>/<name>` | `/files/src/document.pdf`, `/files/src/test.txt` | `/files/sub/folder/file.txt` |

=== "routing_syntax_basic.py"

    ```python hl_lines="11 18"
    --8<-- "examples/event_handler_rest/src/routing_syntax_basic.py"
    ```

=== "routing_advanced_examples.py"

    ```python hl_lines="11 22"
    --8<-- "examples/event_handler_rest/src/routing_advanced_examples.py"
    ```

???+ tip "Function parameter names must match"
    The parameter names in your route (`<user_id>`) must exactly match the parameter names in your function signature (`user_id: str`). This is how the framework knows which captured values to pass to which parameters.

#### Catch-all routes

For scenarios where you need to handle arbitrary or deeply nested paths, you can use regex patterns directly in your route definitions. These are particularly useful for proxy routes or when dealing with file paths.

**We recommend** having explicit routes whenever possible; use catch-all routes sparingly.

##### Using Regex Patterns

You can use standard [Python regex patterns](https://docs.python.org/3/library/re.html#regular-expression-syntax){target="_blank" rel="nofollow"} in your route definitions, for example:

| Pattern | Description                              | Examples                                               |
| ------- | ---------------------------------------- | ------------------------------------------------------ |
| `.+`    | Matches one or more characters (greedy)  | `/proxy/.+` matches `/proxy/any/deep/path`             |
| `.*`    | Matches zero or more characters (greedy) | `/files/.*` matches `/files/` and `/files/deep/path`   |
| `[^/]+` | Matches one or more non-slash characters | `/api/[^/]+` matches `/api/v1` but not `/api/v1/users` |
| `\w+`   | Matches one or more word characters      | `/users/\w+` matches `/users/john123`                  |

=== "dynamic_routes_catch_all.py"

    ```python hl_lines="11 17 18 24 25 30 31 36 37"
    --8<-- "examples/event_handler_rest/src/dynamic_routes_catch_all.py"
    ```

???+ warning "Route Matching Priority"
    - Routes are matched in **order of specificity**, not registration order
    - More specific routes (exact matches) take precedence over regex patterns
    - Among regex routes, the first registered matching route wins
    - Always place catch-all routes (`.*`) last

### HTTP Methods

You can use named decorators to specify the HTTP method that should be handled in your functions. That is, `app.<http_method>`, where the HTTP method could be `get`, `post`, `put`, `patch` and `delete`.

=== "http_methods.py"

    ```python hl_lines="14 17"
    --8<-- "examples/event_handler_rest/src/http_methods.py"
    ```

=== "http_methods.json"

    ```json
    --8<-- "examples/event_handler_rest/src/http_methods.json"
    ```

If you need to accept multiple HTTP methods in a single function, or support a HTTP method for which no decorator exists (e.g. [TRACE](https://developer.mozilla.org/en-US/docs/Web/HTTP/Methods/TRACE)), you can use the `route` method and pass a list of HTTP methods.

```python hl_lines="15" title="Handling multiple HTTP Methods"
--8<-- "examples/event_handler_rest/src/http_methods_multiple.py"
```

???+ note
    It is generally better to have separate functions for each HTTP method, as the functionality tends to differ depending on which method is used.

### Data validation

!!! note "This changes the authoring experience by relying on Python's type annotations"
    It's inspired by [FastAPI framework](https://fastapi.tiangolo.com/){target="_blank" rel="nofollow"} for ergonomics and to ease migrations in either direction. We support both Pydantic models and Python's dataclass.

    For brevity, we'll focus on Pydantic only.

All resolvers can optionally coerce and validate incoming requests by setting `enable_validation=True`. You can use Pydantic models to validate request bodies, query strings, headers, and form parameters.

With this feature, we can now express how we expect our incoming data and response to look like. This moves data validation responsibilities to Event Handler resolvers, reducing a ton of boilerplate code.

Let's rewrite the previous examples to signal our resolver what shape we expect our data to be.

<!-- markdownlint-disable MD013 -->

=== "data_validation.py"

    ```python hl_lines="13 16 25 29"
    --8<-- "examples/event_handler_rest/src/data_validation.py"
    ```

    1. This enforces data validation at runtime. Any validation error will return `HTTP 422: Unprocessable Entity error`.
    2. We create a Pydantic model to define how our data looks like.
    3. Defining a route remains exactly as before.
    4. By default, URL Paths will be `str`. Here, we are telling our resolver it should be `int`, so it converts it for us. <br/><br/> Lastly, we're also saying the return should be our `Todo`. This will help us later when we touch OpenAPI auto-documentation.
    5. `todo.json()` returns a dictionary. However, Event Handler knows the response should be `Todo` so it converts and validates accordingly.

=== "data_validation.json"

    ```json hl_lines="4"
    --8<-- "examples/event_handler_rest/src/data_validation.json"
    ```

=== "data_validation_output.json"

    ```json hl_lines="2-3"
    --8<-- "examples/event_handler_rest/src/data_validation_output.json"
    ```

<!-- markdownlint-enable MD013 -->

#### Handling validation errors

!!! info "By default, we hide extended error details for security reasons _(e.g., pydantic url, Pydantic code)_."

Any incoming request or and outgoing response that fails validation will lead to a `HTTP 422: Unprocessable Entity error` response that will look similar to this:

```json hl_lines="2 3" title="data_validation_error_unsanitized_output.json"
--8<-- "examples/event_handler_rest/src/data_validation_error_unsanitized_output.json"
```

You can customize the error message by catching the `RequestValidationError` exception. This is useful when you might have a security policy to return opaque validation errors, or have a company standard for API validation errors.

Here's an example where we catch validation errors, log all details for further investigation, and return the same `HTTP 422` with an opaque error.

=== "data_validation_sanitized_error.py"

    ```python hl_lines="8 24-25 31"
    --8<-- "examples/event_handler_rest/src/data_validation_sanitized_error.py"
    ```

    1. We use [exception handler](#exception-handling) decorator to catch **any** request validation errors. <br/><br/> Then, we log the detailed reason as to why it failed while returning a custom `Response` object to hide that from them.

=== "data_validation_sanitized_error_output.json"

    ```json hl_lines="2 3"
    --8<-- "examples/event_handler_rest/src/data_validation_sanitized_error_output.json"
    ```

#### Validating payloads

!!! info "We will automatically validate, inject, and convert incoming request payloads based on models via type annotation."

Let's improve our previous example by handling the creation of todo items via `HTTP POST`.

What we want is for Event Handler to convert the incoming payload as an instance of our `Todo` model. We handle the creation of that `todo`, and then return the `ID` of the newly created `todo`.

Even better, we can also let Event Handler validate and convert our response according to type annotations, further reducing boilerplate.

=== "validating_payloads.py"

    ```python hl_lines="11 14 22 31"
    --8<-- "examples/event_handler_rest/src/validating_payloads.py"
    ```

    1. This enforces data validation at runtime. Any validation error will return `HTTP 422: Unprocessable Entity error`.
    2. We create a Pydantic model to define how our data looks like.
    3. We define `Todo` as our type annotation. Event Handler then uses this model to validate and inject the incoming request as `Todo`.
    4. Lastly, we return the ID of our newly created `todo` item. <br/><br/> Because we specify the return type (`str`), Event Handler will take care of serializing this as a JSON string.
    5. Note that the return type is `List[Todo]`. <br><br> Event Handler will take the return (`todo.json`), and validate each list item against `Todo` model before returning the response accordingly.

=== "validating_payloads.json"

    ```json hl_lines="3 5-6"
    --8<-- "examples/event_handler_rest/src/validating_payloads.json"
    ```

=== "validating_payloads_output.json"

    ```json hl_lines="3"
    --8<-- "examples/event_handler_rest/src/validating_payloads_output.json"
    ```

##### Validating payload subset

With the addition of the [`Annotated` type starting in Python 3.10](https://docs.python.org/3/library/typing.html#typing.Annotated){target="_blank" rel="nofollow"}, types can contain additional metadata, allowing us to represent anything we want.

We use the `Annotated` and OpenAPI `Body` type to instruct Event Handler that our payload is located in a particular JSON key.

!!! note "Event Handler will match the parameter name with the JSON key to validate and inject what you want."

=== "validating_payload_subset.py"

    ```python hl_lines="8-9 23"
    --8<-- "examples/event_handler_rest/src/validating_payload_subset.py"
    ```

    1. `Body` is a special OpenAPI type that can add additional constraints to a request payload.
    2. `Body(embed=True)` instructs Event Handler to look up inside the payload for a key.<br><br> This means Event Handler will look up for a key named `todo`, validate the value against `Todo`, and inject it.

=== "validating_payload_subset.json"

    ```json hl_lines="3-4 6"
    --8<-- "examples/event_handler_rest/src/validating_payload_subset.json"
    ```

=== "validating_payload_subset_output.json"

    ```json hl_lines="3"
    --8<-- "examples/event_handler_rest/src/validating_payload_subset_output.json"
    ```

##### Discriminated unions

You can use Pydantic's `Field(discriminator="...")` with union types to create discriminated unions (also known as tagged unions). This allows the Event Handler to automatically determine which model to use based on a discriminator field in the request body.

```python hl_lines="1 3 7 30 35" title="discriminated_unions.py"
--8<-- "examples/event_handler_rest/src/discriminated_unions.py"
```

1. `Field(discriminator="action")` tells Pydantic to use the `action` field to determine which model to instantiate
2. `Body()` annotation tells the Event Handler to parse the request body using the discriminated union

#### Validating responses

You can use `response_validation_error_http_code` to set a custom HTTP code for failed response validation. When this field is set, we will raise a `ResponseValidationError` instead of a `RequestValidationError`.

For a more granular control over the failed response validation http code, the `custom_response_validation_http_code` argument can be set per route.
This value will override the value of the failed response validation http code set at constructor level (if any).

=== "customizing_response_validation.py"

    ```python hl_lines="1 16 29 33 38"
    --8<-- "examples/event_handler_rest/src/customizing_response_validation.py"
    ```

    1. A response with status code set here will be returned if response data is not valid.
    2. Operation returns a string as oppose to a `Todo` object. This will lead to a `500` response as set in line 16.
    3. Operation will return a `422 Unprocessable Entity` response if response is not a `Todo` object. This overrides the custom http code set in line 16.

=== "customizing_route_response_validation.py"

    ```python hl_lines="1 16 29 33"
    --8<-- "examples/event_handler_rest/src/customizing_response_validation.py"
    ```

    1. A response with status code set here will be returned if response data is not valid.
    2. Operation returns a string as oppose to a `Todo` object. This will lead to a `500` response as set in line 18.

=== "customizing_response_validation_exception.py"

    ```python hl_lines="1 18 38 39"
    --8<-- "examples/event_handler_rest/src/customizing_response_validation_exception.py"
    ```

    1. The distinct `ResponseValidationError` exception can be caught to customise the response.

#### Validating query strings

!!! info "You must set `enable_validation=True` to have access to the incoming query strings parameters via type annotation."

We use the `Annotated` type to tell the Event Handler that a particular parameter is not only an optional string, but also a query string with constraints.

In the following example, we use a new `Query` OpenAPI type to add [one out of many possible constraints](openapi.md#customizing-parameters), which should read as:

* `completed` is a query string with a `None` as its default value
* `completed`, when set, should have at minimum 4 characters
* No match? Event Handler will return a validation error response

<!-- markdownlint-disable MD013 -->

=== "validating_query_strings.py"

    ```python hl_lines="9-10 28"
    --8<-- "examples/event_handler_rest/src/validating_query_strings.py"
    ```

    1. If you're not using Python 10 or higher, you can install and use [`typing_extensions`](https://pypi.org/project/typing-extensions/){target="_blank" rel="nofollow"} to the same effect
    2. `Query` is a special OpenAPI type that can add constraints to a query string as well as document them
    3. **First time seeing `Annotated`?** <br><br> This special type uses the first argument as the actual type, and subsequent arguments as metadata. <br><br> At runtime, static checkers will also see the first argument, but any receiver can inspect it to get the metadata.

=== "skip_validating_query_strings.py"

    If you don't want to validate query strings but simply let Event Handler inject them as parameters, you can omit `Query` type annotation.

    This is merely for your convenience.

    ```python hl_lines="23"
    --8<-- "examples/event_handler_rest/src/skip_validating_query_strings.py"
    ```

    1. `completed` is still the same query string as before, except we simply state it's an string. No `Query` or `Annotated` to validate it.

=== "working_with_multi_query_values.py"

    If you need to handle multi-value query parameters, you can create a list of the desired type.

    ```python hl_lines="21"
    --8<-- "examples/event_handler_rest/src/working_with_multi_query_values.py"
    ```

    1. `example_multi_value_param` is a list containing values from the `ExampleEnum` enumeration.

=== "validating_query_string_with_pydantic.py"

    You can use Pydantic models to define your query string parameters.

    ```python hl_lines="17-21 26"
    --8<-- "examples/event_handler_rest/src/validating_query_string_with_pydantic.py"
    ```

    1. `todo` is a Pydantic model.

<!-- markdownlint-enable MD013 -->

#### Validating path parameters

Just like we learned in [query string validation](#validating-query-strings), we can use a new `Path` OpenAPI type to [add constraints](openapi.md#customizing-parameters).

For example, we could validate that `<todo_id>` dynamic path should be no greater than three digits.

```python hl_lines="9-10 28" title="validating_path.py"
--8<-- "examples/event_handler_rest/src/validating_path.py"
```

1. `Path` is a special OpenAPI type that allows us to constrain todo_id to be less than 999.

#### Validating headers

!!! info "You must set `enable_validation=True` to have access to the incoming headers parameters via type annotation."

We use the `Annotated` type to tell the Event Handler that a particular parameter is a header that needs to be validated. Also, we adhere to [HTTP RFC standards](https://www.rfc-editor.org/rfc/rfc7540#section-8.1.2){target="_blank" rel="nofollow"}, which means we treat HTTP headers as case-insensitive.

In the following example, we use a new `Header` OpenAPI type to add [one out of many possible constraints](openapi.md#customizing-parameters), which should read as:

* `correlation_id` is a header that must be present in the request
* `correlation_id` should have 16 characters
* No match? Event Handler will return a validation error response

<!-- markdownlint-disable MD013 -->

=== "validating_headers.py"

    ```python hl_lines="1 8 26"
    --8<-- "examples/event_handler_rest/src/validating_headers.py"
    ```

    1. If you're not using Python 3.10 or higher, you can install and use [`typing_extensions`](https://pypi.org/project/typing-extensions/){target="_blank" rel="nofollow"} to the same effect
    2. `Header` is a special OpenAPI type that can add constraints and documentation to a header
    3. **First time seeing `Annotated`?** <br><br> This special type uses the first argument as the actual type, and subsequent arguments as metadata. <br><br> At runtime, static checkers will also see the first argument, but any receiver can inspect it to get the metadata.

=== "working_with_headers_multi_value.py"

    You can handle multi-value headers by declaring it as a list of the desired type.

    ```python hl_lines="21"
    --8<-- "examples/event_handler_rest/src/working_with_headers_multi_value.py"
    ```

    1. `cloudfront_viewer_country` is a list that must contain values from the `CountriesAllowed` enumeration.

=== "validating_headers_with_pydantic.py"

    You can use Pydantic models to define your headers parameters.

    ```python hl_lines="17-21 26"
    --8<-- "examples/event_handler_rest/src/validating_headers_with_pydantic.py"
    ```

    1. `todo` is a Pydantic model.

#### Handling form data

!!! info "You must set `enable_validation=True` to handle file uploads and form data via type annotation."

You can use the `Form` type to tell the Event Handler that a parameter expects file upload or form data. This automatically sets the correct OpenAPI schema for `application/x-www-form-urlencoded` requests.

=== "working_with_form_data.py"

    ```python hl_lines="4 11 12"
    --8<-- "examples/event_handler_rest/src/working_with_form_data.py"
    ```

#### Handling file uploads

!!! info "You must set `enable_validation=True` to handle file uploads via type annotation."

You can use the `File` type to accept `multipart/form-data` file uploads. This automatically sets the correct OpenAPI schema, and Swagger UI will render a file picker for each `File()` parameter.

There are two ways to receive uploaded files:

* **`bytes`** — receive raw file content only
* **`UploadFile`** — receive file content along with metadata (filename, content type)

=== "working_with_file_uploads.py"

    ```python hl_lines="4 12"
    --8<-- "examples/event_handler_rest/src/working_with_file_uploads.py"
    ```

    1. `File` is a special OpenAPI type for `multipart/form-data` file uploads. When annotated as `bytes`, you receive the raw file content.

=== "working_with_file_uploads_metadata.py"

    ```python hl_lines="4 11 15-16"
    --8<-- "examples/event_handler_rest/src/working_with_file_uploads_metadata.py"
    ```

    1. Using `UploadFile` instead of `bytes` gives you access to file metadata.
    2. `filename` and `content_type` come from the multipart headers sent by the client.

=== "working_with_file_uploads_mixed.py"

    You can combine `File()` and `Form()` parameters in the same route to accept file uploads with additional form fields.

    ```python hl_lines="6 14-15"
    --8<-- "examples/event_handler_rest/src/working_with_file_uploads_mixed.py"
    ```

    1. File upload parameter — receives the uploaded file with metadata.
    2. Regular form field — receives a string value from the same multipart request.

!!! warning "API Gateway REST API (v1) requires Binary Media Types configuration"
    When using API Gateway REST API (v1), you must configure Binary Media Types to include `multipart/form-data`, otherwise binary file content will be corrupted.

    ```yaml title="SAM template.yaml"
    Globals:
      Api:
        BinaryMediaTypes:
          - "multipart~1form-data"
    ```

    API Gateway HTTP API (v2), Lambda Function URL, and ALB handle binary encoding automatically — no extra configuration needed.

#### Supported types for response serialization

With data validation enabled, we natively support serializing the following data types to JSON:

| Data type                                                            | Serialized type                                                                                                                               |
| -------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| **Pydantic models**                                                  | `dict`                                                                                                                                        |
| **Python Dataclasses**                                               | `dict`                                                                                                                                        |
| **Enum**                                                             | Enum values                                                                                                                                   |
| **Datetime**                                                         | Datetime ISO format string                                                                                                                    |
| **Decimal**                                                          | `int` if no exponent, or `float`                                                                                                              |
| **Path**                                                             | `str`                                                                                                                                         |
| **UUID**                                                             | `str`                                                                                                                                         |
| **Set**                                                              | `list`                                                                                                                                        |
| **Python primitives** _(dict, string, sequences, numbers, booleans)_ | [Python's default JSON serializable types](https://docs.python.org/3/library/json.html#encoders-and-decoders){target="_blank" rel="nofollow"} |

???+ info "See [custom serializer section](#custom-serializer) for bringing your own."
    Otherwise, we will raise `SerializationError` for any unsupported types _e.g., SQLAlchemy models_.

#### Pydantic serialization behavior

!!! warning "Important: Pydantic models are serialized using aliases by default"
    When `enable_validation=True` is set, **all Pydantic models in responses are automatically serialized using `by_alias=True`**. This differs from Pydantic's default behavior (`by_alias=False`).

When you return Pydantic models from your handlers, Event Handler will serialize them using field aliases defined in your model configuration:

=== "pydantic_alias_serialization.py"

    ```python hl_lines="1 2 11 20"
    --8<-- "examples/event_handler_rest/src/pydantic_alias_serialization.py"
    ```

    1. The `alias_generator=to_snake` converts camelCase field names to snake_case aliases
    2. `firstName` becomes `first_name` and lastName` becomes `last_name` in the JSON response

=== "pydantic_alias_serialization_output.json"

    ```json hl_lines="3"
    --8<-- "examples/event_handler_rest/src/pydantic_alias_serialization_output.json"
    ```

##### Serializing using field name

If you need to serialize using field names instead of aliases, you can dump the model:

=== "pydantic_field_name_serialization.py"

    ```python hl_lines="11 19 20"
    --8<-- "examples/event_handler_rest/src/pydantic_field_name_serialization.py"
    ```

### Accessing request details

Event Handler integrates with [Event Source Data Classes utilities](../../utilities/data_classes.md){target="_blank"}, and it exposes their respective resolver request details and convenient methods under `app.current_event`.

That is why you see `app.resolve(event, context)` in every example. This allows Event Handler to resolve requests, and expose data like `app.lambda_context` and  `app.current_event`.

#### Query strings and payload

Within `app.current_event` property, you can access all available query strings as a dictionary via `query_string_parameters`.

You can access the raw payload via `body` property, or if it's a JSON string you can quickly deserialize it via `json_body` property - like the earlier example in the [HTTP Methods](#http-methods) section.

```python hl_lines="17 22" title="Accessing query strings and raw payload"
--8<-- "examples/event_handler_rest/src/accessing_request_details.py"
```

#### Headers

Similarly to [Query strings](#query-strings-and-payload), you can access headers as dictionary via `app.current_event.headers`. Specifically for headers, it's a case-insensitive dictionary, so all lookups are case-insensitive.

```python hl_lines="19" title="Accessing HTTP Headers"
--8<-- "examples/event_handler_rest/src/accessing_request_details_headers.py"
```

### Handling not found routes

By default, we return `404` for any unmatched route.

You can use **`not_found`** decorator to override this behavior, and return a custom **`Response`**.

```python hl_lines="18 22" title="Handling not found"
--8<-- "examples/event_handler_rest/src/not_found_routes.py"
```

### Exception handling

You can use **`exception_handler`** decorator with any Python exception. This allows you to handle a common exception outside your route, for example validation errors.

```python hl_lines="17-18" title="Exception handling"
--8<-- "examples/event_handler_rest/src/exception_handling.py"
```

???+ info
    The `exception_handler` also supports passing a list of exception types you wish to handle with one handler.

### Raising HTTP errors

You can easily raise any HTTP Error back to the client using `ServiceError` exception. This ensures your Lambda function doesn't fail but return the correct HTTP response signalling the error.

???+ info
    If you need to send custom headers, use [Response](#fine-grained-responses) class instead.

We provide pre-defined errors for the most popular ones based on [AWS Lambda API Reference Common Erros](https://docs.aws.amazon.com/lambda/latest/api/CommonErrors.html).

```python hl_lines="7-15 27 32 37 42 47 52 57 62 67" title="Raising common HTTP Status errors (4xx, 5xx)"
--8<-- "examples/event_handler_rest/src/raising_http_errors.py"
```

### Enabling SwaggerUI

???+ tip "OpenAPI documentation has moved"
    For complete OpenAPI documentation including Swagger UI customization, security schemes, and OpenAPI Merge for micro-functions, see the dedicated [OpenAPI documentation](openapi.md).

Use `enable_swagger()` to serve interactive API documentation:

```python hl_lines="10-11" title="enabling_swagger.py"
--8<-- "examples/event_handler_rest/src/enabling_swagger.py"
```

![Swagger UI picture](../../media/swagger.png)

### Custom Domain API Mappings

When using [Custom Domain API Mappings feature](https://docs.aws.amazon.com/apigateway/latest/developerguide/rest-api-mappings.html){target="_blank"}, you must use **`strip_prefixes`** param in the `APIGatewayRestResolver` constructor.

**Scenario**: You have a custom domain `api.mydomain.dev`. Then you set `/payment` API Mapping to forward any payment requests to your Payments API.

**Challenge**: This means your `path` value for any API requests will always contain `/payment/<actual_request>`, leading to HTTP 404 as Event Handler is trying to match what's after `payment/`. This gets further complicated with an [arbitrary level of nesting](https://github.com/aws-powertools/powertools-lambda/issues/34){target="_blank"}.

To address this API Gateway behavior, we use `strip_prefixes` parameter to account for these prefixes that are now injected into the path regardless of which type of API Gateway you're using.

=== "custom_api_mapping.py"

    ```python hl_lines="8"
    --8<-- "examples/event_handler_rest/src/custom_api_mapping.py"
    ```

=== "custom_api_mapping.json"

    ```json
    --8<-- "examples/event_handler_rest/src/custom_api_mapping.json"
    ```

???+ note
    After removing a path prefix with `strip_prefixes`, the new root path will automatically be mapped to the path argument of `/`.

	For example, when using `strip_prefixes` value of `/pay`, there is no difference between a request path of `/pay` and `/pay/`; and the path argument would be defined as `/`.

For added flexibility, you can use regexes to strip a prefix. This is helpful when you have many options due to different combinations of prefixes (e.g: multiple environments, multiple versions).

=== "strip_route_prefix_regex.py"

    ```python hl_lines="12"
    --8<-- "examples/event_handler_rest/src/strip_route_prefix_regex.py"
    ```

## Advanced

### CORS

You can configure CORS at the `APIGatewayRestResolver` constructor via `cors` parameter using the `CORSConfig` class.

This will ensure that CORS headers are returned as part of the response when your functions match the path invoked and the `Origin`
matches one of the allowed values.

???+ tip
    Optionally disable CORS on a per path basis with `cors=False` parameter.

=== "setting_cors.py"

    ```python hl_lines="7 14-15 38"
    --8<-- "examples/event_handler_rest/src/setting_cors.py"
    ```

=== "setting_cors_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/setting_cors_output.json"
    ```

=== "setting_cors_extra_origins.py"

    ```python hl_lines="7 14 15 38"
    --8<-- "examples/event_handler_rest/src/setting_cors_extra_origins.py"
    ```

=== "setting_cors_extra_origins_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/setting_cors_extra_origins_output.json"
    ```

#### Pre-flight

Pre-flight (OPTIONS) calls are typically handled at the API Gateway or Lambda Function URL level as per [our sample infrastructure](#required-resources), no Lambda integration is necessary. However, ALB expects you to handle pre-flight requests.

For convenience, we automatically handle that for you as long as you [setup CORS in the constructor level](#cors).

#### Defaults

For convenience, these are the default values when using `CORSConfig` to enable CORS:

???+ warning
    Always configure `allow_origin` when using in production.

???+ tip "Multiple origins?"
    If you need to allow multiple origins, pass the additional origins using the `extra_origins` key.

| Key                                                                                                                                                         | Value                                                                        | Note                                                                                                                                                                                     |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **[allow_origin](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Allow-Origin){target="_blank" rel="nofollow"}**: `str`            | `*`                                                                          | Only use the default value for development. **Never use `*` for production** unless your use case requires it                                                                            |
| **[extra_origins](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Allow-Origin){target="_blank" rel="nofollow"}**: `List[str]`     | `[]`                                                                         | Additional origins to be allowed, in addition to the one specified in `allow_origin`                                                                                                     |
| **[allow_headers](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Allow-Headers){target="_blank" rel="nofollow"}**: `List[str]`    | `[Authorization, Content-Type, X-Amz-Date, X-Api-Key, X-Amz-Security-Token]` | Additional headers will be appended to the default list for your convenience                                                                                                             |
| **[expose_headers](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Expose-Headers){target="_blank" rel="nofollow"}**: `List[str]`  | `[]`                                                                         | Any additional header beyond the [safe listed by CORS specification](https://developer.mozilla.org/en-US/docs/Glossary/CORS-safelisted_response_header){target="_blank" rel="nofollow"}. |
| **[max_age](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Max-Age){target="_blank" rel="nofollow"}**: `int`                      | ``                                                                           | Only for pre-flight requests if you choose to have your function to handle it instead of API Gateway                                                                                     |
| **[allow_credentials](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Access-Control-Allow-Credentials){target="_blank" rel="nofollow"}**: `bool` | `False`                                                                      | Only necessary when you need to expose cookies, authorization headers or TLS client certificates.                                                                                        |

### Middleware

```mermaid
stateDiagram
    direction LR

    EventHandler: GET /todo
    Before: Before response
    Next: next_middleware()
    MiddlewareLoop: Middleware loop
    AfterResponse: After response
    MiddlewareFinished: Modified response
    Response: Final response

    EventHandler --> Middleware: Has middleware?
    state MiddlewareLoop {
        direction LR
        Middleware --> Before
        Before --> Next
        Next --> Middleware: More middlewares?
        Next --> AfterResponse
    }
    AfterResponse --> MiddlewareFinished
    MiddlewareFinished --> Response
    EventHandler --> Response: No middleware
```

A middleware is a function you register per route to **intercept** or **enrich** a **request before** or **after** any response.

Each middleware function receives the following arguments:

1. **app**. An Event Handler instance so you can access incoming request information, Lambda context, etc.
2. **next_middleware**. A function to get the next middleware or route's response.

Here's a sample middleware that extracts and injects correlation ID, using `APIGatewayRestResolver` (works for any [Resolver](#event-resolvers)):

=== "middleware_getting_started.py"

    ```python hl_lines="11 22 29" title="Your first middleware to extract and inject correlation ID"
    --8<-- "examples/event_handler_rest/src/middleware_getting_started.py"
    ```

    1. You can access current request like you normally would.
    2. Logger extracts it first in the request path, so we can use it. <br><br> If this was available before, we'd use `app.context.get("correlation_id")`.
    3. [Shared context is available](#sharing-contextual-data) to any middleware, Router and App instances. <br><br> For example, another middleware can now use `app.context.get("correlation_id")` to retrieve it.
    4. Get response from the next middleware (if any) or from `/todos` route.
    5. You can manipulate headers, body, or status code before returning it.
    6. Register one or more middlewares in order of execution.
    7. Logger extracts correlation ID from header and makes it available under `correlation_id` key, and `get_correlation_id()` method.

=== "middleware_getting_started_output.json"

    ```json hl_lines="9-10"
    --8<-- "examples/event_handler_rest/src/middleware_getting_started_output.json"
    ```

#### Accessing the Request object

After route resolution, Event Handler creates a `Request` object with the **resolved** route context. You can access it in two ways:

1. **`app.request`** - available in middleware functions.
2. **`request: Request` type annotation** - injected automatically into route handlers as a parameter.

`Request` gives you the resolved route context that `app.current_event` doesn't have:

| Property              | Example                                  | Description                                           |
| --------------------- | ---------------------------------------- | ----------------------------------------------------- |
| `route`               | `/todos/{todo_id}`                       | Matched route pattern in OpenAPI path-template format |
| `path_parameters`     | `{"todo_id": "123"}`                     | Powertools-resolved path parameters                   |
| `method`              | `GET`                                    | HTTP method (upper-case)                              |
| `headers`             | `{"content-type": "application/json"}`   | Request headers                                       |
| `query_parameters`    | `{"page": "1"}`                          | Query string parameters                               |
| `body`                | `'{"name": "task"}'`                     | Raw request body                                      |
| `json_body`           | `{"name": "task"}`                       | Deserialized request body                             |

=== "Using `app.request` in middleware"

    ```python hl_lines="10 13-15 21" title="Accessing Request via app.request"
    --8<-- "examples/event_handler_rest/src/middleware_request_object.py"
    ```

    1. Access the resolved `Request` object from the app instance.
    2. `request.route` returns the matched route pattern, e.g. `/todos/{todo_id}`.
    3. `request.path_parameters` returns the Powertools-resolved parameters, e.g. `{"todo_id": "123"}`.
    4. You can include route metadata in the response headers.

=== "Using `request: Request` in route handlers"

    ```python hl_lines="7 10" title="Accessing Request via type annotation"
    --8<-- "examples/event_handler_rest/src/middleware_request_handler_injection.py"
    ```

    1. Add `request: Request` as a parameter - Event Handler injects it automatically.
    2. Access resolved route, path parameters, headers, query parameters, and body.

???+ note "When to use `Request` vs `app.current_event`"
    Use `Request` for **route-aware** logic like authorization, logging, and metrics - it gives you the matched route pattern and Powertools-resolved path parameters.

    Use `app.current_event` when you need the **raw event** data like request context, stage variables, or authorizer context that is available from the start of the request, before route resolution.

#### Global middlewares

<figure markdown="span">
  ![Combining middlewares](../../media/middlewares_normal_processing-light.svg#only-light)
  ![Combining middlewares](../../media/middlewares_normal_processing-dark.svg#only-dark)
  <figcaption>Request flowing through multiple registered middlewares</figcaption>
</figure>

You can use `app.use` to register middlewares that should always run regardless of the route, also known as global middlewares.

Event Handler **calls global middlewares first**, then middlewares defined at the route level. Here's an example with both middlewares:

=== "middleware_global_middlewares.py"

    > Use [debug mode](#debug-mode) if you need to log request/response.

    ```python hl_lines="10"
    --8<-- "examples/event_handler_rest/src/middleware_global_middlewares.py"
    ```

    1. A separate file where our middlewares are to keep this example focused.
    2. We register `log_request_response` as a global middleware to run before middleware.
       ```mermaid
       stateDiagram
           direction LR

           GlobalMiddleware: Log request response
           RouteMiddleware: Inject correlation ID
           EventHandler: Event Handler

           EventHandler --> GlobalMiddleware
           GlobalMiddleware --> RouteMiddleware
       ```

=== "middleware_global_middlewares_module.py"

    ```python hl_lines="8"
    --8<-- "examples/event_handler_rest/src/middleware_global_middlewares_module.py"
    ```

#### Returning early

<center>
![Short-circuiting middleware chain](../../media/middlewares_early_return-light.svg#only-light)
![Short-circuiting middleware chain](../../media/middlewares_early_return-dark.svg#only-dark)

_Interrupting request flow by returning early_
</center>

Imagine you want to stop processing a request if something is missing, or return immediately if you've seen this request before.

In these scenarios, you short-circuit the middleware processing logic by returning a [Response object](#fine-grained-responses), or raising a [HTTP Error](#raising-http-errors). This signals to Event Handler to stop and run each `After` logic left in the chain all the way back.

Here's an example where we prevent any request that doesn't include a correlation ID header:

=== "middleware_early_return.py"

    ```python hl_lines="12"
    --8<-- "examples/event_handler_rest/src/middleware_early_return.py"
    ```

    1. This middleware will raise an exception if correlation ID header is missing.
    2. This code section will not run if `enforce_correlation_id` returns early.

=== "middleware_global_middlewares_module.py"

    ```python hl_lines="35 38"
    --8<-- "examples/event_handler_rest/src/middleware_global_middlewares_module.py"
    ```

    1. Raising an exception OR returning a Response object early will short-circuit the middleware chain.

=== "middleware_early_return_output.json"

    ```python hl_lines="2-3"
    --8<-- "examples/event_handler_rest/src/middleware_early_return_output.json"
    ```

#### Handling exceptions

!!! tip "For catching exceptions more broadly, we recommend you use the [exception_handler](#exception-handling) decorator."

By default, any unhandled exception in the middleware chain is eventually propagated as a HTTP 500 back to the client.

While there isn't anything special on how to use [`try/catch`](https://docs.python.org/3/tutorial/errors.html#handling-exceptions){target="_blank" rel="nofollow"} for middlewares, it is important to visualize how Event Handler deals with them under the following scenarios:

=== "Unhandled exception from route handler"

    An exception wasn't caught by any middleware during `next_middleware()` block, therefore it propagates all the way back to the client as HTTP 500.

    <center>
    ![Unhandled exceptions](../../media/middlewares_unhandled_route_exception-light.svg#only-light)
    ![Unhandled exceptions](../../media/middlewares_unhandled_route_exception-dark.svg#only-dark)

    _Unhandled route exceptions propagate back to the client_
    </center>

=== "Route handler exception caught by a middleware"

    An exception was only caught by the third middleware, resuming the normal execution of each `After` logic for the second and first middleware.

    <center>
    ![Middleware handling exceptions](../../media/middlewares_catch_route_exception-light.svg#only-light)
    ![Middleware handling exceptions](../../media/middlewares_catch_route_exception-dark.svg#only-dark)

    _Unhandled route exceptions propagate back to the client_
    </center>

=== "Middleware short-circuit by raising exception"

    The third middleware short-circuited the chain by raising an exception and completely skipping the fourth middleware. Because we only caught it in  the first middleware, it skipped the `After` logic in the second middleware.

    <center>
    ![Catching exceptions](../../media/middlewares_catch_exception-light.svg#only-light)
    ![Catching exceptions](../../media/middlewares_catch_exception-dark.svg#only-dark)

    _Middleware handling short-circuit exceptions_
    </center>

#### Extending middlewares

You can implement `BaseMiddlewareHandler` interface to create middlewares that accept configuration, or perform complex operations (_see [being a good citizen section](#being-a-good-citizen)_).

As a practical example, let's refactor our correlation ID middleware so it accepts a custom HTTP Header to look for.

```python hl_lines="5 11 23 36" title="Authoring class-based middlewares with BaseMiddlewareHandler"
--8<-- "examples/event_handler_rest/src/middleware_extending_middlewares.py"
```

1. You can add any constructor argument like you normally would
2. We implement `handler` just like we [did before](#middleware) with the only exception of the `self` argument, since it's a method.
3. Get response from the next middleware (if any) or from `/todos` route.
4. Register an instance of `CorrelationIdMiddleware`.

!!! note "Class-based **vs** function-based middlewares"
    When registering a middleware, we expect a callable in both cases. For class-based middlewares, `BaseMiddlewareHandler` is doing the work of calling your `handler` method with the correct parameters, hence why we expect an instance of it.

#### Middleware and data validation

When you enable data validation with `enable_validation=True`, we split validation into two separate middlewares:

1. **Request validation** runs first to validate incoming data
2. **Your middlewares** run in the middle and can return early responses
3. **Response validation** runs last, only for route handler responses

This ensures your middlewares can return early responses (401, 403, 429, etc.) without triggering validation errors, while still validating actual route handler responses for data integrity.

```python hl_lines="5 11 23 36" title="Middleware early returns work seamlessly with validation"
--8<-- "examples/event_handler_rest/src/middleware_and_data_validation.py"
```

#### Native middlewares

These are native middlewares that may become native features depending on customer demand.

| Middleware                 | Purpose                                                                                                                                 |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| SchemaValidationMiddleware | Validates API request body and response against JSON Schema, using [Validation utility](../../utilities/validation.md){target="_blank"} |

#### Being a good citizen

Middlewares can add subtle improvements to request/response processing, but also add significant complexity if you're not careful.

Keep the following in mind when authoring middlewares for Event Handler:

1. **Use built-in features over middlewares**. We include built-in features like [CORS](#cors), [compression](#compress), [binary responses](#binary-responses), [global exception handling](#exception-handling), and [debug mode](#debug-mode) to reduce the need for middlewares.
2. **Call the next middleware**. Return the result of `next_middleware(app)`, or a [Response object](#fine-grained-responses) when you want to [return early](#returning-early).
3. **Keep a lean scope**. Focus on a single task per middleware to ease composability and maintenance. In [debug mode](#debug-mode), we also print out the order middlewares will be triggered to ease operations.
4. **Catch your own exceptions**. Catch and handle known exceptions to your logic. Unless you want to raise [HTTP Errors](#raising-http-errors), or propagate specific exceptions to the client. To catch all and any exceptions, we recommend you use the [exception_handler](#exception-handling) decorator.
5. **Use context to share data**. Use `app.append_context` to [share contextual data](#sharing-contextual-data) between middlewares and route handlers, and `app.context.get(key)` to fetch them. We clear all contextual data at the end of every request. For route-aware request data, use [`app.request`](#accessing-the-request-object) instead.

### Fine grained responses

You can use the `Response` class to have full control over the response. For example, you might want to add additional headers, cookies, or set a custom Content-type.

???+ info
    Powertools for AWS Lambda (Python) serializes headers and cookies according to the type of input event.
    Some event sources require headers and cookies to be encoded as `multiValueHeaders`.

???+ warning "Using multiple values for HTTP headers in ALB?"
    Make sure you [enable the multi value headers feature](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/lambda-functions.html#multi-value-headers){target="_blank"} to serialize response headers correctly.

=== "fine_grained_responses.py"

    ```python hl_lines="9 29-35"
    --8<-- "examples/event_handler_rest/src/fine_grained_responses.py"
    ```

=== "fine_grained_responses_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/fine_grained_responses_output.json"
    ```

???- note "Using `Response` with data validation?"
    When using the [data validation](#data-validation) feature with `enable_validation=True`, you must specify the concrete type for the `Response` class. This allows the validation middleware to infer the underlying type and perform validation correctly.

    ```python hl_lines="8 26 32"
    --8<-- "examples/event_handler_rest/src/data_validation_fine_grained_response.py"
    ```

### Compress

You can compress with gzip and base64 encode your responses via `compress` parameter. You have the option to pass the `compress` parameter when working with a specific route or using the Response object.

???+ info
    The `compress` parameter used in the Response object takes precedence over the one used in the route.

???+ warning
    The client must send the `Accept-Encoding` header, otherwise a normal response will be sent.

=== "compressing_responses_using_route.py"

    ```python hl_lines="19 29"
     --8<-- "examples/event_handler_rest/src/compressing_responses_using_route.py"
    ```

=== "compressing_responses_using_response.py"

    ```python hl_lines="24"
     --8<-- "examples/event_handler_rest/src/compressing_responses_using_response.py"
    ```

=== "compressing_responses.json"

    ```json
    --8<-- "examples/event_handler_rest/src/compressing_responses.json"
    ```

=== "compressing_responses_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/compressing_responses_output.json"
    ```

### Binary responses

???+ warning "Amazon API Gateway does not support `*/*` binary media type [when CORS is also configured](https://github.com/aws-powertools/powertools-lambda-python/issues/3373#issuecomment-1821144779){target='blank'}."
    This feature requires API Gateway to configure binary media types, see [our sample infrastructure](#required-resources) for reference.

For convenience, we automatically base64 encode binary responses. You can also use in combination with `compress` parameter if your client supports gzip.

Like `compress` feature, the client must send the `Accept` header with the correct media type.

!!! note "Lambda Function URLs handle binary media types automatically."

=== "binary_responses.py"

    ```python hl_lines="17 23"
    --8<-- "examples/event_handler_rest/src/binary_responses.py"
    ```

=== "binary_responses_logo.svg"

    ```xml
    --8<-- "examples/event_handler_rest/src/binary_responses_logo.svg"
    ```

=== "binary_responses.json"

    ```json
    --8<-- "examples/event_handler_rest/src/binary_responses.json"
    ```

=== "binary_responses_output.json"

    ```json
    --8<-- "examples/event_handler_rest/src/binary_responses_output.json"
    ```

### Debug mode

You can enable debug mode via `debug` param, or via `POWERTOOLS_DEV` [environment variable](../../index.md#environment-variables){target="_blank"}.

This will enable full tracebacks errors in the response, print request and responses, and set CORS in development mode.

When printing the request, the values of the `Authorization`, `Proxy-Authorization`, `Cookie` and `X-Api-Key` headers, and of the HTTP API `cookies` field, are replaced with `*****`. Header names, other headers and the body are printed as received.

???+ danger
    This might reveal sensitive information in your logs, use it sparingly.

    It's best to use for local development only!

```python hl_lines="11" title="Enabling debug mode"
--8<-- "examples/event_handler_rest/src/debug_mode.py"
```

### OpenAPI

???+ tip "OpenAPI documentation has moved"
    For complete OpenAPI documentation including customization, security schemes, extensions, and OpenAPI Merge for micro-functions, see the dedicated [OpenAPI documentation](openapi.md).

### Custom serializer

You can instruct event handler to use a custom serializer to best suit your needs, for example take into account Enums when serializing.

```python hl_lines="35 40" title="Using a custom JSON serializer for responses"
--8<-- "examples/event_handler_rest/src/custom_serializer.py"
```

### Custom body deserializer

You can customize how the integrated [Event Source Data Classes](https://docs.powertools.aws.dev/lambda/python/latest/utilities/data_classes/#api-gateway-proxy) parse the JSON request body by providing your own deserializer function. By default it is `json.loads`

```python hl_lines="15" title="Using a custom JSON deserializer for body"
--8<-- "examples/event_handler_rest/src/custom_json_deserializer.py"
```

### Split routes with Router

As you grow the number of routes a given Lambda function should handle, it is natural to either break into smaller Lambda functions, or split routes into separate files to ease maintenance - that's where the `Router` feature is useful.

Let's assume you have `split_route.py` as your Lambda function entrypoint and routes in `split_route_module.py`. This is how you'd use the `Router` feature.

<!-- markdownlint-disable MD013 -->

=== "split_route_module.py"

	We import **Router** instead of **APIGatewayRestResolver**; syntax wise is exactly the same.

    !!! info
        This means all methods, including [middleware](#middleware) will work as usual.

    ```python hl_lines="7 10 15 18 27 30"
    --8<-- "examples/event_handler_rest/src/split_route_module.py"
    ```

=== "split_route.py"

	We use `include_router` method and include all user routers registered in the `router` global object.

    !!! note
          This method merges routes, [context](#sharing-contextual-data) and [middleware](#middleware) from `Router` into the main resolver instance (`APIGatewayRestResolver()`).

	```python hl_lines="11"
    --8<-- "examples/event_handler_rest/src/split_route.py"
	```

    1. When using [middleware](#middleware) in both `Router` and main resolver, you can make `Router` middlewares to take precedence by using `include_router` before `app.use()`.

<!-- markdownlint-enable MD013 -->
#### Route prefix

In the previous example, `split_route_module.py` routes had a `/todos` prefix. This might grow over time and become repetitive.

When necessary, you can set a prefix when including a router object. This means you could remove `/todos` prefix altogether.

=== "split_route_prefix.py"

	```python hl_lines="12"
    --8<-- "examples/event_handler_rest/src/split_route_prefix.py"
	```

=== "split_route_prefix_module.py"

    ```python hl_lines="14 26"
    --8<-- "examples/event_handler_rest/src/split_route_prefix_module.py"
    ```

#### Specialized router types

You can use specialized router classes according to the type of event that you are resolving. This way you'll get type hints from your IDE as you access the `current_event` property.

| Router                  | Resolver                  | `current_event` type   |
| ----------------------- | ------------------------- | ---------------------- |
| APIGatewayRouter        | APIGatewayRestResolver    | APIGatewayProxyEvent   |
| APIGatewayHttpRouter    | APIGatewayHttpResolver    | APIGatewayProxyEventV2 |
| ALBRouter               | ALBResolver               | ALBEvent               |
| LambdaFunctionUrlRouter | LambdaFunctionUrlResolver | LambdaFunctionUrlEvent |

```python hl_lines="1 5 9"
--8<-- "examples/event_handler_rest/src/split_route_specialized_router.py"
```

#### Sharing contextual data

You can use `append_context` when you want to share data between your App and Router instances. Any data you share will be available via the `context` dictionary available in your App or Router context.

???+ info "We always clear data available in `context` after each invocation."
    This can be useful for middlewares injecting contextual information before a request is processed.

=== "split_route_append_context.py"

	```python hl_lines="18"
    --8<-- "examples/event_handler_rest/src/split_route_append_context.py"
	```

=== "split_route_append_context_module.py"

	```python hl_lines="16"
    --8<-- "examples/event_handler_rest/src/split_route_append_context_module.py"
	```

#### Sample layout

This is a sample project layout for a monolithic function with routes split in different files (`/todos`, `/health`).

```shell hl_lines="4 7 10 12-13" title="Sample project layout"
.
├── pyproject.toml            # project app & dev dependencies; poetry, pipenv, etc.
├── poetry.lock
├── src
│       ├── __init__.py
│       ├── requirements.txt  # sam build detect it automatically due to CodeUri: src. poetry export --format src/requirements.txt
│       └── todos
│           ├── __init__.py
│           ├── main.py       # this will be our todos Lambda fn; it could be split in folders if we want separate fns same code base
│           └── routers       # routers module
│               ├── __init__.py
│               ├── health.py # /health routes. from routers import todos; health.router
│               └── todos.py  # /todos routes. from .routers import todos; todos.router
├── template.yml              # SAM. CodeUri: src, Handler: todos.main.lambda_handler
└── tests
    ├── __init__.py
    ├── unit
    │   ├── __init__.py
    │   └── test_todos.py     # unit tests for the todos router
    │   └── test_health.py    # unit tests for the health router
    └── functional
        ├── __init__.py
        ├── conftest.py       # pytest fixtures for the functional tests
        └── test_main.py      # functional tests for the main lambda handler
```

### Dependency injection

You can use `Depends()` to declare dependencies that are automatically resolved and injected into your route handlers. This provides type-safe, composable, and testable dependency injection.

#### Basic usage

Use `Annotated[Type, Depends(fn)]` to declare a dependency. The return value of `fn` is injected into the parameter automatically.

```python hl_lines="2 7 19 24"
--8<-- "examples/event_handler_rest/src/dependency_injection.py"
```

#### Nested dependencies

Dependencies can depend on other dependencies, forming a composable tree. Shared sub-dependencies are resolved once per invocation and cached automatically.

```python hl_lines="17 21 28-29"
--8<-- "examples/event_handler_rest/src/dependency_injection_nested.py"
```

#### Accessing the request

Dependencies that need access to the current request can declare a parameter typed as `Request`. It will be injected automatically.

The `Request` object provides:

* **`headers`**, **`query_parameters`**, **`body`**, **`json_body`**: common request data
* **`resolved_event`**: the full Powertools proxy event with all helpers, cookies, request context, and path
* **`context`**: shared resolver context (`app.context`) for bridging data between middleware and dependencies

```python hl_lines="5-6 14 20"
--8<-- "examples/event_handler_rest/src/dependency_injection_with_request.py"
```

#### Combining middleware and Depends()

Middleware and `Depends()` are **complementary patterns**. Use middleware for request interception (auth gates, redirects, response modification) and `Depends()` for typed data injection.

The bridge between them is `request.context`: middleware writes to `app.context`, and dependencies read from `request.context`:

```python hl_lines="12-18 22-23 27"
--8<-- "examples/event_handler_rest/src/dependency_injection_with_middleware.py"
```

Middleware can also declare `Depends()` parameters directly, the same way route handlers do. This is useful when the middleware itself needs typed data access - for example, looking up a user via a DAO before deciding whether to continue:

```python hl_lines="22 25"
--8<-- "examples/event_handler_rest/src/dependency_injection_middleware_depends.py"
```

Dependencies declared by middleware share the per-invocation cache with route dependencies, support `dependency_overrides` in tests, and can declare a `Request` parameter. This works for global (`app.use()`), router-level, and route-level (`@app.get(..., middlewares=[...])`) middleware.

???+ tip "When to use middleware vs Depends()"
    | Use case | Middleware | Depends() |
    | --- | --- | --- |
    | Return custom HTTP responses (redirects, 401s) | **Yes** | No, can only return values or raise exceptions |
    | Short-circuit the request pipeline | **Yes** | No |
    | Pre/post-process responses (add headers, compress) | **Yes** | No |
    | Inject typed, testable data into handlers | No | **Yes** |
    | Compose a dependency tree with caching | No | **Yes** |
    | Override dependencies in tests | No | **Yes**, via `dependency_overrides` |

#### Testing with dependency overrides

Use `dependency_overrides` to replace any dependency with a mock or stub during testing - no monkeypatching needed.

```python hl_lines="3 12 26"
--8<-- "examples/event_handler_rest/src/dependency_injection_testing.py"
```

???+ warning "Import path must match exactly when using dependency_overrides"
    When using `dependency_overrides` in tests, the imported dependency reference must use the **exact same import path** as the handler file. Python treats differently-imported modules as different objects in `sys.modules`, so the override will be silently ignored otherwise.

    === "✅ Correct"

        ```python
        # handler.py
        from depends import get_config

        # test_handler.py - matches handler's import path exactly
        from depends import get_config

        app.dependency_overrides[get_config] = lambda: "test-value"
        ```

    === "❌ Wrong"

        ```python
        # handler.py
        from depends import get_config

        # test_handler.py - different import path, override won't apply
        from my_app.api_handler.depends import get_config

        app.dependency_overrides[get_config] = lambda: "test-value"
        ```

???+ tip "Caching behavior"
    By default, dependencies are cached within the same invocation (`use_cache=True`). If the same dependency is used by multiple handlers or sub-dependencies, it is resolved once and the result is reused. Use `Depends(fn, use_cache=False)` to resolve every time.

???+ info "`append_context` vs `Depends()`"
    `append_context` remains available for backward compatibility. `Depends()` is recommended for new code because it provides type safety, IDE autocomplete, composable dependency trees, and `dependency_overrides` for testing.

### Async support

Use `resolve_async()` to natively support async route handlers with `async/await`. This enables non-blocking I/O operations like concurrent HTTP calls, database queries, and parallel processing within your Lambda function.

Both sync and async handlers can coexist in the same resolver. Async handlers are automatically detected and awaited.

=== "Getting started"

    ```python hl_lines="9 22" title="async_resolve_getting_started.py"
    --8<-- "examples/event_handler_rest/src/async_resolve_getting_started.py"
    ```

    1. Define your route handler as `async def` to use `await`
    2. Sync handlers continue to work as before, no changes needed
    3. Use `resolve_async()` instead of `resolve()` and wrap with `asyncio.run()`

=== "Concurrent I/O with gather"

    ```python hl_lines="21-24" title="async_resolve_concurrent.py"
    --8<-- "examples/event_handler_rest/src/async_resolve_concurrent.py"
    ```

    1. `asyncio.gather()` runs multiple I/O operations concurrently, reducing total latency

=== "All resolvers"

    ```python hl_lines="1 10-12" title="async_resolve_all_resolvers.py"
    --8<-- "examples/event_handler_rest/src/async_resolve_all_resolvers.py"
    ```

    1. API Gateway REST API
    2. API Gateway HTTP API
    3. Application Load Balancer

#### Middlewares

Both sync and async middlewares work in the async chain. Sync middlewares are executed in a background thread so the event loop is never blocked.

=== "Sync middleware"

    ```python hl_lines="11 24" title="async_resolve_middleware.py"
    --8<-- "examples/event_handler_rest/src/async_resolve_middleware.py"
    ```

    1. Sync middleware works as-is, no changes needed
    2. Async handler is awaited natively in the async chain

=== "Async middleware"

    ```python hl_lines="11 16" title="async_resolve_async_middleware.py"
    --8<-- "examples/event_handler_rest/src/async_resolve_async_middleware.py"
    ```

    1. Define your middleware as `async def` to use `await`
    2. Use `await next_middleware(app)` instead of `next_middleware(app)`

#### Async with data validation

Data validation with Pydantic works with async handlers. Use `enable_validation=True` as you would with sync handlers.

```python hl_lines="1 3 7"
app = APIGatewayHttpResolver(enable_validation=True)

@app.get("/todos/<todo_id>")
async def get_todo(todo_id: int) -> dict:
    return {"todo_id": todo_id}

def lambda_handler(event, context):
    return asyncio.run(app.resolve_async(event, context))
```

#### Operations that remain synchronous

These operations run synchronously on the event loop. They are CPU-bound and complete in microseconds, so they do not benefit from async.

| Operation | Why it stays synchronous |
| ----------------------------- | --------------------------------------------------------------- |
| **Route matching** | Regex matching and string comparison against registered routes |
| **Event deserialization** | Converting the raw event dict into a proxy event data class |
| **Response serialization** | JSON encoding, base64 encoding, header assembly |
| **Response validation** | Pydantic model validation is CPU-bound |
| **Request validation** | Pydantic model validation is CPU-bound |
| **Compression** | Gzip compression of response body |
| **CORS header injection** | Building Access-Control headers from config |
| **Dependency resolution** | `Depends()` tree is resolved synchronously |

#### Known limitations

| Limitation | Detail |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------- |
| **AWS X-Ray with `asyncio.gather`** | X-Ray SDK does not propagate trace context across `asyncio.gather` tasks. Use individual `await` calls if you need per-call tracing. |
| **Sync middlewares use thread pool** | Sync middlewares run in the default `ThreadPoolExecutor`. Avoid long blocking I/O inside sync middlewares when using `resolve_async()`. |

### Considerations

This utility is optimized for fast startup, minimal feature set, and to quickly on-board customers familiar with frameworks like Flask — it's not meant to be a fully fledged framework.

Event Handler naturally leads to a single Lambda function handling multiple routes for a given service, which can be eventually broken into multiple functions.

Both single (monolithic) and multiple functions (micro) offer different set of trade-offs worth knowing.

???+ tip
    TL;DR. Start with a monolithic function, add additional functions with new handlers, and possibly break into micro functions if necessary.

#### Monolithic function

![Monolithic function sample](./../../media/monolithic-function.png)

A monolithic function means that your final code artifact will be deployed to a single function. This is generally the best approach to start.

_**Benefits**_

* **Code reuse**. It's easier to reason about your service, modularize it and reuse code as it grows. Eventually, it can be turned into a standalone library.
* **No custom tooling**. Monolithic functions are treated just like normal Python packages; no upfront investment in tooling.
* **Faster deployment and debugging**. Whether you use all-at-once, linear, or canary deployments, a monolithic function is a single deployable unit. IDEs like PyCharm and VSCode have tooling to quickly profile, visualize, and step through debug any Python package.

_**Downsides**_

* **Cold starts**. Frequent deployments and/or high load can diminish the benefit of monolithic functions depending on your latency requirements, due to [Lambda scaling model](https://docs.aws.amazon.com/lambda/latest/dg/invocation-scaling.html){target="_blank"}. Always load test to pragmatically balance between your customer experience and development cognitive load.
* **Granular security permissions**. The micro function approach enables you to use fine-grained permissions & access controls, separate external dependencies & code signing at the function level. Conversely, you could have multiple functions while duplicating the final code artifact in a monolithic approach.
    * Regardless, least privilege can be applied to either approaches.
* **Higher risk per deployment**. A misconfiguration or invalid import can cause disruption if not caught earlier in automated testing. Multiple functions can mitigate misconfigurations but they would still share the same code artifact. You can further minimize risks with multiple environments in your CI/CD pipeline.

#### Micro function

![Micro function sample](./../../media/micro-function.png)

A micro function means that your final code artifact will be different to each function deployed. This is generally the approach to start if you're looking for fine-grain control and/or high load on certain parts of your service.

**Benefits**

* **Granular scaling**. A micro function can benefit from the [Lambda scaling model](https://docs.aws.amazon.com/lambda/latest/dg/invocation-scaling.html){target="_blank"} to scale differently depending on each part of your application. Concurrency controls and provisioned concurrency can also be used at a granular level for capacity management.
* **Discoverability**. Micro functions are easier to visualize when using distributed tracing. Their high-level architectures can be self-explanatory, and complexity is highly visible — assuming each function is named to the business purpose it serves.
* **Package size**. An independent function can be significant smaller (KB vs MB) depending on external dependencies it require to perform its purpose. Conversely, a monolithic approach can benefit from [Lambda Layers](https://docs.aws.amazon.com/lambda/latest/dg/invocation-layers.html){target="_blank"} to optimize builds for external dependencies.

**Downsides**

* **Upfront investment**. You need custom build tooling to bundle assets, including [C bindings for runtime compatibility](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html){target="_blank"}. Operations become more elaborate — you need to standardize tracing labels/annotations, structured logging, and metrics to pinpoint root causes.
    * Engineering discipline is necessary for both approaches. Micro-function approach however requires further attention in consistency as the number of functions grow, just like any distributed system.
* **Harder to share code**. Shared code must be carefully evaluated to avoid unnecessary deployments when that changes. Equally, if shared code isn't a library,
your development, building, deployment tooling need to accommodate the distinct layout.
* **Slower safe deployments**. Safely deploying multiple functions require coordination — AWS CodeDeploy deploys and verifies each function sequentially. This increases lead time substantially (minutes to hours) depending on the deployment strategy you choose. You can mitigate it by selectively enabling it in prod-like environments only, and where the risk profile is applicable.
    * Automated testing, operational and security reviews are essential to stability in either approaches.

**Example**

Consider a simplified micro function structured REST API that has two routes:

* `/users` - an endpoint that will return all users of the application on `GET` requests
* `/users/<id>` - an endpoint that looks up a single users details by ID on `GET` requests

Each endpoint will be it's own Lambda function that is configured as a [Lambda integration](https://docs.aws.amazon.com/apigateway/latest/developerguide/getting-started-with-lambda-integration.html){target="_blank"}. This allows you to set different configurations for each lambda (memory size, layers, etc.).

=== "`/users` Endpoint"
    ```python
    --8<-- "examples/event_handler_rest/src/micro_function_all_users_route.py"
    ```

=== "`/users/<id>` Endpoint"
    ```python
    --8<-- "examples/event_handler_rest/src/micro_function_user_by_id_route.py"
    ```

=== "Micro Function Example SAM Template"
    ```yaml
    --8<-- "examples/event_handler_rest/sam/micro_function_template.yaml"
    ```

<!-- markdownlint-disable MD013 -->
???+ note
    You can see some of the downsides in this example such as some code reuse. If set up with proper build tooling, the `User` class could be shared across functions. This could be accomplished by packaging shared code as a [Lambda Layer](https://docs.aws.amazon.com/lambda/latest/dg/chapter-layers.html){target="_blank"} or [Pants](https://www.pantsbuild.org/stable/docs/python/integrations/aws-lambda){target="_blank" rel="nofollow"}.
<!-- markdownlint-enable MD013 -->

## Testing your code

### Testing async handlers

You can test async handlers by calling `resolve_async()` with `asyncio.run()`.

```python hl_lines="24 26" title="async_resolve_testing.py"
--8<-- "examples/event_handler_rest/src/async_resolve_testing.py"
```

1. Import your app as usual
2. Use `asyncio.run(app.resolve_async(...))` instead of `app.resolve(...)`
3. Assert on the response dict as you would with sync handlers

### Testing sync handlers

You can test your routes by passing a proxy event request with required params.

???+ info
    Fields such as headers and query strings are always delivered as strings when events reach Lambda. When testing your Lambda function with local events, we recommend using the sample events available in our [repository](https://github.com/aws-powertools/powertools-lambda-python/tree/develop/tests/events).

=== "API Gateway REST API"

    === "assert_rest_api_resolver_response.py"

        ```python hl_lines="21-24"
        --8<-- "examples/event_handler_rest/src/assert_rest_api_resolver_response.py"
        ```

    === "assert_rest_api_response_module.py"

        ```python
        --8<-- "examples/event_handler_rest/src/assert_rest_api_response_module.py"
        ```

=== "API Gateway HTTP API"

    === "assert_http_api_resolver_response.py"

        ```python hl_lines="21-29"
        --8<-- "examples/event_handler_rest/src/assert_http_api_resolver_response.py"
        ```

    === "assert_http_api_response_module.py"

        ```python
        --8<-- "examples/event_handler_rest/src/assert_http_api_response_module.py"
        ```

=== "Application Load Balancer"

    === "assert_alb_api_resolver_response.py"

        ```python hl_lines="21-24"
        --8<-- "examples/event_handler_rest/src/assert_alb_api_resolver_response.py"
        ```

    === "assert_alb_api_response_module.py"

        ```python
        --8<-- "examples/event_handler_rest/src/assert_alb_api_response_module.py"
        ```

=== "Lambda Function URL"

    === "assert_function_url_api_resolver_response.py"

        ```python hl_lines="21-29"
        --8<-- "examples/event_handler_rest/src/assert_function_url_api_resolver_response.py"
        ```

    === "assert_function_url_api_response_module.py"

        ```python
        --8<-- "examples/event_handler_rest/src/assert_function_url_api_response_module.py"
        ```

## FAQ

**What's the difference between this utility and frameworks like Chalice?**

Chalice is a full featured microframework that manages application and infrastructure. This utility, however, is largely focused on routing to reduce boilerplate and expects you to setup and manage infrastructure with your framework of choice.

That said, [Chalice has native integration with Lambda Powertools](https://aws.github.io/chalice/topics/middleware.html){target="_blank" rel="nofollow"} if you're looking for a more opinionated and web framework feature set.
