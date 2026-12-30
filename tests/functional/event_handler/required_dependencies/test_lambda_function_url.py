from __future__ import annotations

from aws_lambda_powertools.event_handler import (
    LambdaFunctionUrlResolver,
    Response,
    content_types,
)
from aws_lambda_powertools.shared.cookies import Cookie
from aws_lambda_powertools.utilities.data_classes import LambdaFunctionUrlEvent
from tests.functional.utils import load_event


def test_lambda_function_url_event():
    # GIVEN a Lambda Function Url type event
    app = LambdaFunctionUrlResolver()

    @app.post("/my/path")
    def foo():
        assert isinstance(app.current_event, LambdaFunctionUrlEvent)
        assert app.lambda_context == {}
        assert app.current_event.request_context.stage is not None
        return Response(200, content_types.TEXT_HTML, "foo")

    # WHEN calling the event handler
    result = app(load_event("lambdaFunctionUrlIAMEvent.json"), {})

    # THEN process event correctly
    # AND set the current_event type as LambdaFunctionUrlEvent
    assert result["statusCode"] == 200
    assert result["headers"]["Content-Type"] == content_types.TEXT_HTML
    assert "Cookies" not in result["headers"]
    assert result["body"] == "foo"


def test_lambda_function_url_event_path_trailing_slash():
    # GIVEN a Lambda Function Url type event
    app = LambdaFunctionUrlResolver()

    @app.post("/my/path")
    def foo():
        return Response(200, content_types.TEXT_HTML, "foo")

    # WHEN calling the event handler with an event with a trailing slash
    result = app(load_event("lambdaFunctionUrlEventPathTrailingSlash.json"), {})

    # THEN return a 404 error
    assert result["statusCode"] == 404
    assert result["headers"]["Content-Type"] == content_types.APPLICATION_JSON


def test_lambda_function_url_event_with_cookies():
    # GIVEN a Lambda Function Url type event
    app = LambdaFunctionUrlResolver()
    cookie = Cookie(name="CookieMonster", value="MonsterCookie")

    @app.get("/")
    def foo():
        assert isinstance(app.current_event, LambdaFunctionUrlEvent)
        assert app.lambda_context == {}
        return Response(200, content_types.TEXT_PLAIN, "foo", cookies=[cookie])

    # WHEN calling the event handler
    result = app(load_event("lambdaFunctionUrlEvent.json"), {})

    # THEN process event correctly
    # AND set the current_event type as LambdaFunctionUrlEvent
    assert result["statusCode"] == 200
    assert result["cookies"] == ["CookieMonster=MonsterCookie; Secure"]


def test_lambda_function_url_no_matches():
    # GIVEN a Lambda Function Url type event
    app = LambdaFunctionUrlResolver()

    @app.post("/no_match")
    def foo():
        raise RuntimeError()

    # WHEN calling the event handler
    result = app(load_event("lambdaFunctionUrlIAMEvent.json"), {})

    # THEN process event correctly
    # AND return 404 because the event doesn't match any known route
    assert result["statusCode"] == 404


def test_lambda_function_url_get_base_path_checks_http_path():
    # GIVEN a Lambda Function Url event with a custom stage prefixing the path
    event = load_event("lambdaFunctionUrlEvent.json")
    event["requestContext"]["stage"] = "live"
    event["rawPath"] = "/live/my/path"
    event["requestContext"]["http"]["path"] = "/live/my/path"

    app = LambdaFunctionUrlResolver()
    app.current_event = LambdaFunctionUrlEvent(event)

    # WHEN deriving the base path
    # THEN it comes from the http path, not the http method
    assert app._get_base_path() == "/live"


def test_lambda_function_url_set_cookie_header_goes_to_cookies():
    # GIVEN a route returning Set-Cookie values as a header (any casing) plus a Cookie object
    app = LambdaFunctionUrlResolver()

    @app.get("/")
    def foo():
        return Response(
            200,
            content_types.TEXT_PLAIN,
            "foo",
            headers={
                "set-cookie": ["session=abc; Expires=Wed, 21 Oct 2026 07:28:00 GMT", "theme=dark"],
                "X-Other": ["a", "b"],
            },
            cookies=[Cookie("lang", "en")],
        )

    # WHEN calling the event handler
    result = app(load_event("lambdaFunctionUrlEvent.json"), {})

    # THEN each value is its own cookie and no Set-Cookie header is comma-joined
    assert result["cookies"] == [
        "lang=en; Secure",
        "session=abc; Expires=Wed, 21 Oct 2026 07:28:00 GMT",
        "theme=dark",
    ]
    assert not any(k.lower() == "set-cookie" for k in result["headers"])
    assert result["headers"]["X-Other"] == "a, b"


def test_http_api_set_cookie_header_single_string_goes_to_cookies():
    # GIVEN a route returning a single Set-Cookie string header
    from aws_lambda_powertools.event_handler import APIGatewayHttpResolver

    app = APIGatewayHttpResolver()

    @app.get("/my/path")
    def foo():
        return Response(200, content_types.TEXT_PLAIN, "foo", headers={"Set-Cookie": "theme=dark"})

    # WHEN calling the event handler
    result = app(load_event("apiGatewayProxyV2Event_GET.json"), {})

    # THEN it is sent through the cookies field
    assert result["cookies"] == ["theme=dark"]
    assert "Set-Cookie" not in result["headers"]
