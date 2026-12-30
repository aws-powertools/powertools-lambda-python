import importlib
import sys

PACKAGE = "aws_lambda_powertools.utilities.parser.envelopes"
scenario = sys.argv[1]
envelopes = importlib.import_module(PACKAGE)


def loaded(package):
    return {name.removeprefix(f"{package}.") for name in sys.modules if name.startswith(f"{package}.")}


if scenario == "one_envelope":
    assert not loaded(PACKAGE), loaded(PACKAGE)
    assert set(envelopes.__all__) <= set(dir(envelopes))
    assert not loaded(PACKAGE), "dir() must not load envelopes"
    assert not hasattr(envelopes, "NotAnEnvelope")
    envelope = envelopes.SqsEnvelope
    assert loaded(PACKAGE) == {"base", "sqs"}, loaded(PACKAGE)
    assert loaded("aws_lambda_powertools.utilities.parser.models") == {"sqs"}
    assert envelope is envelopes.sqs.SqsEnvelope
elif scenario == "exports":
    for name in envelopes.__all__:
        envelope = getattr(envelopes, name)
        assert envelope is getattr(importlib.import_module(envelope.__module__), name), name
elif scenario == "star":
    from aws_lambda_powertools.utilities.parser.envelopes import *  # noqa: E402,F403

    for name in envelopes.__all__:
        assert globals()[name] is getattr(envelopes, name), name
else:
    raise ValueError(f"Unknown scenario: {scenario}")
