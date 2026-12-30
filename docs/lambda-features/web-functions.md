---
title: Lambda Web Functions
description: Using Powertools for AWS Lambda (Python) with Lambda Web Functions
status: new
---

<!-- markdownlint-disable MD043 -->

[Lambda Web Functions](https://docs.aws.amazon.com/lambda/latest/dg/web-functions.html){target="_blank" rel="nofollow"} run a Python web application as a serverless HTTP service. There is no handler, event or context: Lambda loads your ASGI or WSGI application, runs the HTTP server, terminates TLS at an HTTPS endpoint and routes each request to your code.

???+ warning "Python 3.15 is in public preview"
    Python support for Web Functions is in [public preview](https://docs.aws.amazon.com/lambda/latest/dg/web-functions-runtimes.html){target="_blank" rel="nofollow"} on the `python3.15` runtime. Preview runtimes are not covered by the Lambda SLA and should not be used for production workloads yet.

## Key differences from Lambda event functions

| Aspect              | Lambda event functions                       | Lambda Web Functions                                                   |
| ------------------- | -------------------------------------------- | ---------------------------------------------------------------------- |
| **Entry point**     | `lambda_handler(event, context)`             | An ASGI or WSGI callable, `main:app` by default                        |
| **Request**         | API Gateway, ALB or Function URL event       | A plain HTTP request, forwarded by Lambda to your application          |
| **Concurrency**     | One invocation per execution environment     | Up to `maxConcurrencyPerEnvironment` requests at once, 64 by default   |
| **Context**         | `LambdaContext` with request id and memory   | No context object; the request id arrives in `lambda-web-request-id`  |
| **Logs**            | One log stream per environment               | Same, plus a centralized `/aws/lambda/web/<name>` log group            |
| **Tracing**         | AWS X-Ray                                    | Not supported; the `X-Amzn-Trace-Id` header is only passed through    |
| **Architecture**    | x86_64 or arm64                              | arm64 only                                                             |
| **Dependencies**    | Deployment package or Lambda layer           | Deployment package only, dependencies at the root of the .zip file     |

## Getting started

`HttpResolver` is an ASGI application, so a Powertools application is already a Web Function. Put it in `main.py` and expose it as `app`. Routing, validation, OpenAPI, CORS, exception handling and middlewares work the same way as behind API Gateway.

```python hl_lines="1 3" title="main.py"
--8<-- "examples/lambda_features/web_functions/src/main.py"
```

1. Lambda loads `main:app` by default. Use the `AWS_LAMBDA_PYTHON_ENTRYPOINT` environment variable, or `--entry-point` in the CLI, for another module or callable.

### Packaging and deploying

Web Functions run on arm64 and expect every dependency at the root of the deployment package. Install Powertools and your dependencies into the application folder for Python 3.15 and arm64, then deploy the folder with the `aws lambda-web deploy` command, available in recent releases of the AWS CLI v2.

```bash title="Package for python3.15 on arm64 and deploy"
uv pip install --python-version 3.15 --python-platform aarch64-manylinux2014 --only-binary :all: \
    --target ./app "aws-lambda-powertools"

aws lambda-web deploy --name my-web-app --code ./app --runtime python3.15 --entry-point main:app
```

The command creates the Web Function, its first revision and an HTTPS endpoint, and prints the endpoint URL. For the full set of options, including IAM authentication for the endpoint, see [Creating a Lambda Web Function](https://docs.aws.amazon.com/lambda/latest/dg/web-functions-create.html){target="_blank" rel="nofollow"}.

### Running locally

Any ASGI server runs the same application on your machine, with no Lambda emulator.

```bash
pip install uvicorn
uvicorn main:app --reload
```

## Powertools integration

Each execution environment serves many requests at the same time, on one event loop for `async` route handlers and in a thread pool for synchronous ones. Utilities that keep state per invocation, Logger keys and Metrics, need the patterns below. Everything else, Parameters, Feature Flags, Data Masking, Auth, Metadata and the Event Handler itself, works unchanged.

???+ note "Found an issue?"
    If you encounter any issues using Powertools for AWS Lambda (Python) with Web Functions, please [open an issue](https://github.com/aws-powertools/powertools-lambda-python/issues/new?template=bug_report.yml){target="_blank"}.

### Event Handler

`HttpResolver` receives the request from Lambda's HTTP server through the ASGI interface. Lambda adds two headers to every request: `lambda-web-request-id`, the identifier it also returns to the client, and `lambda-web-endpoint-name`. Read them from `app.current_event.headers`.

`app.lambda_context` and `app.current_event.request_context.request_id` hold placeholder values in a Web Function, because Lambda does not pass a context object. Use the header for the request id and the `AWS_LAMBDA_FUNCTION_MEMORY_SIZE` environment variable for the memory size.

### Logger

Logger writes its JSON line to standard output and Lambda forwards it to CloudWatch Logs untouched. Lambda adds a `requestId` field only to log lines written through the standard `logging` module, so correlate your own lines with the request yourself, with the request id from the header.

Keys appended with `logger.append_keys()` live in the Logger instance, which is shared by every request the environment is serving at that moment. Use `thread_safe_append_keys()` instead: it keeps the keys in the request context, so each request sees only its own. A middleware is the natural place for this.

```python hl_lines="12-18 21" title="Request-scoped keys and correlation id"
--8<-- "examples/lambda_features/web_functions/src/using_logger.py"
```

1. Lambda sets this header on every request and returns the same value to the client, so a client can quote it when reporting a problem.
2. `thread_safe_append_keys` stores the keys in a `ContextVar`, isolated per request on the event loop and per thread in the pool.
3. Clear them when the response is done, so a reused context starts clean.
4. Every log line in the route handler carries the `correlation_id` of its own request.

`inject_lambda_context` has nothing to inject here and should not be used. `cold_start` is still evaluated per process, so the first request served by a new execution environment logs `cold_start: true`.

### Metrics

Lambda extracts [embedded metric format](https://docs.aws.amazon.com/lambda/latest/dg/web-functions-emf.html){target="_blank" rel="nofollow"} objects from standard output, so Metrics works.

The `Metrics` instance, though, accumulates metrics in a set shared by the whole process, and `log_metrics` flushes it when a handler returns, which does not exist here. With concurrent requests, metrics from one request would end up in another request's flush.

Use `single_metric` for metrics emitted per request. It builds its own metric set and writes one EMF object when the block ends, independent from anything else in flight.

```python hl_lines="2 11-12" title="One EMF object per request"
--8<-- "examples/lambda_features/web_functions/src/using_metrics.py"
```

1. Each `single_metric` block is self-contained; dimensions and metadata added inside it apply to that object only.

### Tracer

Web Functions do not support AWS X-Ray: Lambda creates no segment for the request and only forwards an `X-Amzn-Trace-Id` header when the caller sends one. The X-Ray SDK then discards every subsegment Tracer creates. Set `POWERTOOLS_TRACE_DISABLED=true` in the revision's environment variables to skip that work, or leave Tracer out of the application.

### Idempotency

The `idempotent` decorator expects the `(event, context)` handler signature. Use `idempotent_function` on the function that does the work and pass the request payload to it.

```python hl_lines="13 19" title="Idempotent operation behind a route"
--8<-- "examples/lambda_features/web_functions/src/using_idempotency.py"
```

1. `data_keyword_argument` names the argument that holds the payload; `event_key_jmespath` selects the idempotency key inside it.

## Known limitations

- Python support is in public preview, on `python3.15` only, and the architecture is always arm64.
- Response streaming is not supported by `HttpResolver`; a response is sent in full when the route handler returns.
- Lambda layers do not apply; install Powertools into the deployment package.
- `cold_start` is evaluated once per process. The first request after an environment starts reports it; concurrent requests arriving in the same instant may all report it.
