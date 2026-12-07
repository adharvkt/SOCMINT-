import socket

from core import dnsfix


def test_doh_fallback(monkeypatch):
    monkeypatch.setattr(dnsfix, "system_resolves", lambda h: False)
    monkeypatch.setattr(dnsfix, "doh_lookup", lambda h: "149.154.167.99")
    ok, how = dnsfix.ensure("t.me")
    assert ok and "DNS-over-HTTPS" in how
    # Python's socket layer now resolves t.me to that IP (TLS still uses the name t.me)
    assert socket.getaddrinfo("t.me", 443)[0][4][0] == "149.154.167.99"
    assert dnsfix.is_dns_error(Exception("Failed to perform, curl: (6) Could not resolve host: t.me"))
    dnsfix._overrides.clear()
