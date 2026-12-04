import pytest

from relay import PermanentError, RelayClient, TransientError


class FakeTransport:
    def __init__(self, script):
        self.script = list(script)
        self.sent = []

    def send(self, payload):
        self.sent.append(payload)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_send_retries_transient_errors():
    t = FakeTransport([TransientError("503"), {"id": 1}])
    slept = []
    assert RelayClient(t, sleep=slept.append).send({"to": "a"}) == {"id": 1}
    assert slept == [0.2]


def test_send_validates_payload():
    with pytest.raises(PermanentError):
        RelayClient(FakeTransport([])).send({})


def test_send_many_collects_errors():
    t = FakeTransport([{"id": 1}, PermanentError("bad"), {"id": 3}])
    out = RelayClient(t, sleep=lambda s: None).send_many([{"to": "a"}, {"to": "b"}, {"to": "c"}])
    assert out[0] == {"id": 1} and isinstance(out[1], PermanentError) and out[2] == {"id": 3}
