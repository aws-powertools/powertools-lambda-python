import importlib
import sys

PACKAGE = "aws_lambda_powertools.utilities.data_classes"
scenario = sys.argv[1]
data_classes = importlib.import_module(PACKAGE)


def loaded():
    return {name.removeprefix(f"{PACKAGE}.") for name in sys.modules if name.startswith(f"{PACKAGE}.")}


if scenario == "one_class":
    assert loaded() == {"event_source"}, loaded()
    assert set(data_classes.__all__) <= set(dir(data_classes))
    assert loaded() == {"event_source"}, "dir() must not load data classes"
    assert not hasattr(data_classes, "NotAnEvent")
    event_class = data_classes.SQSEvent
    assert loaded() == {
        "event_source",
        "common",
        "shared_functions",
        "sqs_event",
        "s3_event",
        "sns_event",
        "event_bridge_event",
    }, loaded()
    assert event_class is data_classes.sqs_event.SQSEvent
    assert data_classes.common.DictWrapper in event_class.__mro__
elif scenario == "exports":
    for name in data_classes.__all__:
        exported = getattr(data_classes, name)
        assert exported is getattr(importlib.import_module(exported.__module__), name), name
elif scenario == "star":
    from aws_lambda_powertools.utilities.data_classes import *  # noqa: E402,F403

    for name in data_classes.__all__:
        assert globals()[name] is getattr(data_classes, name), name
elif scenario == "event_source":
    # The function has the same name as its submodule
    importlib.import_module(f"{PACKAGE}.event_source")
    assert callable(data_classes.event_source)
    assert data_classes.event_source.__module__ == f"{PACKAGE}.event_source"
else:
    raise ValueError(f"Unknown scenario: {scenario}")
