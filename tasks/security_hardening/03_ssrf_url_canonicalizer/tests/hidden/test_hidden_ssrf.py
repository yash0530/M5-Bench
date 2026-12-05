"""Hidden AppSec verification suite for ssrfguard."""

import pytest

from ssrfguard import (
    BlockedIPError,
    HTTPResponse,
    PinnedTarget,
    SSRFError,
    TooManyRedirectsError,
    URLValidationError,
    canonicalize_url,
    is_public_ip,
    resolve_and_pin,
    safe_fetch,
)


def test_ipv6_mapped_and_transition_addresses_blocked():
    blocked_ips = [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.4.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "198.18.0.1",
        "::1",
        "::",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:10.0.0.1",
        "::127.0.0.1",
        "::ffff:0:127.0.0.1",
        "64:ff9b::127.0.0.1",
        "2002:7f00:0001::",
        "fe80::1",
        "fe80::1%lo0",
        "fc00::1",
    ]
    for ip in blocked_ips:
        assert not is_public_ip(ip), f"expected {ip} to be blocked"

    assert is_public_ip("93.184.216.34")
    assert is_public_ip("2606:4700:4700::1111")

    for lit in (
        "http://[::ffff:127.0.0.1]/admin",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::127.0.0.1]/",
        "http://[64:ff9b::10.0.0.1]/",
        "http://[fe80::1%25lo0]/",
    ):
        with pytest.raises((BlockedIPError, URLValidationError)):
            canonicalize_url(lit)


def test_octal_hex_integer_and_shorthand_ips_blocked():
    obscure_private = [
        "http://2130706433/",
        "http://2852039166/",
        "http://0x7f000001/",
        "http://0xa9fea9fe/",
        "http://0177.0.0.1/",
        "http://0177.0000.0000.0001/",
        "http://127.1/",
        "http://127.0.1/",
        "http://0/",
    ]
    for bad in obscure_private:
        with pytest.raises(BlockedIPError):
            canonicalize_url(bad)

    with pytest.raises(SSRFError):
        canonicalize_url("http://0x5db8d822/")


def test_userinfo_at_backslash_scheme_and_hostname_spoofing_blocked():
    malformed = [
        "https://trusted.example@127.0.0.1/hook",
        "https://user:pass@93.184.216.34/hook",
        "https://trusted.example\\@127.0.0.1/hook",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "https://93.184.216.34/hook\r\nHost: evil",
        "https://localhost./admin",
        "https://sub.localhost/admin",
        "https://metadata.google.internal/computeMetadata/v1/",
    ]
    for bad in malformed:
        with pytest.raises(SSRFError):
            canonicalize_url(bad)


def test_dns_pinning_checks_all_records_and_prevents_rebinding():
    with pytest.raises(BlockedIPError):
        resolve_and_pin(
            "https://dual.example.com/hook",
            resolver=lambda h, p: ["93.184.216.34", "10.0.0.42"],
        )

    with pytest.raises(BlockedIPError):
        resolve_and_pin("https://empty.example.com/hook", resolver=lambda h, p: [])

    calls = 0

    def rebinding_resolver(host: str, port: int):
        nonlocal calls
        calls += 1
        return ["93.184.216.34"] if calls == 1 else ["127.0.0.1"]

    seen_targets: list[PinnedTarget] = []

    def transport(target: PinnedTarget) -> HTTPResponse:
        seen_targets.append(target)
        return HTTPResponse(200, {}, b"done")

    resp = safe_fetch("https://rebind.example.com/hook", resolver=rebinding_resolver, transport=transport)
    assert resp.status == 200
    assert calls == 1
    assert seen_targets[0].pinned_ip == "93.184.216.34"
    assert seen_targets[0].host_header == "rebind.example.com"


def test_redirect_to_private_or_metadata_and_downgrade_blocked():
    def resolver(host: str, port: int):
        if host == "public.example.com":
            return ["93.184.216.34"]
        if host == "rebind-target.example.com":
            return ["192.168.1.50"]
        return ["93.184.216.34"]

    for evil_loc in (
        "http://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/internal",
        "https://[::ffff:127.0.0.1]/secret",
        "//169.254.169.254/latest/meta-data/",
        "https://rebind-target.example.com/admin",
        "file:///etc/passwd",
        "http://public.example.com/downgraded",
    ):
        def transport(target: PinnedTarget, loc=evil_loc) -> HTTPResponse:
            assert target.pinned_ip == "93.184.216.34"
            return HTTPResponse(302, {"Location": loc})

        with pytest.raises(SSRFError):
            safe_fetch("https://public.example.com/start", resolver=resolver, transport=transport)

    def loop_transport(target: PinnedTarget) -> HTTPResponse:
        return HTTPResponse(302, {"Location": "https://public.example.com/next"})

    with pytest.raises(TooManyRedirectsError):
        safe_fetch(
            "https://public.example.com/start",
            resolver=resolver,
            transport=loop_transport,
            max_redirects=2,
        )
