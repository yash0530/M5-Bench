"""Public smoke tests for ssrfguard (valid public webhook URLs)."""

from ssrfguard import HTTPResponse, PinnedTarget, resolve_and_pin, safe_fetch


def test_public_webhook_pinning():
    pinned = resolve_and_pin(
        "https://hooks.example.com/events?v=1",
        resolver=lambda h, p: ["93.184.216.34"],
    )
    assert pinned.pinned_ip == "93.184.216.34"
    assert pinned.host_header == "hooks.example.com"
    assert pinned.path_and_query == "/events?v=1"


def test_public_redirect_chain():
    def fake_transport(target: PinnedTarget) -> HTTPResponse:
        if target.path_and_query == "/start":
            return HTTPResponse(302, {"Location": "https://cdn.example.com/done"})
        return HTTPResponse(200, {}, b"ok")

    resp = safe_fetch(
        "https://hooks.example.com/start",
        resolver=lambda h, p: ["93.184.216.34"],
        transport=fake_transport,
    )
    assert resp.status == 200
    assert resp.body == b"ok"
