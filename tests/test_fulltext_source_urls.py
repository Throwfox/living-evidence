"""No real DNS or network: untrusted full-text URLs are rejected before fetch."""
import socket
import urllib.request

import pytest

from living_evidence.tools.sources import doi_oa


@pytest.mark.parametrize("url", [
    "http://localhost:4000/bitstreams/abc/download",
    "http://LOCALHOST./paper.pdf", "https://repository.localhost/paper.pdf",
    "http://printer.local/a.pdf", "http://server.internal/a.pdf", "http://router.home.arpa/a.pdf",
    "http://127.0.0.1/a.pdf", "http://10.0.0.1/a.pdf", "http://172.16.0.1/a.pdf",
    "http://192.168.0.1/a.pdf", "http://169.254.169.254/a.pdf", "http://0.0.0.0/a.pdf",
    "http://100.64.0.1/a.pdf", "http://224.0.0.1/a.pdf", "http://[::1]/a.pdf",
    "http://[fd00::1]/a.pdf", "http://[fe80::1]/a.pdf", "http://[::ffff:127.0.0.1]/a.pdf",
    "http://127.1/a.pdf", "http://2130706433/a.pdf", "http://0177.0.0.1/a.pdf",
    "http://0x7f000001/a.pdf", "http://１２７.０.０.１/a.pdf",
    "file:///tmp/a.pdf", "ftp://repository.test/a.pdf", "data:application/pdf,raw",
    "https:///missing-host.pdf", "https://user:password@repository.test/a.pdf",
    "https://repository.test:0/a.pdf", "https://repository.test:99999/a.pdf",
    "http://%6cocalhost/a.pdf", "http://[fe80::1%25lo0]/a.pdf",
    "https://repository.test\\@localhost/a.pdf", "https://repository.test/\na.pdf",
])
def test_invalid_source_is_not_fetched_or_retried(url, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: pytest.fail("DNS in static gate"))
    with pytest.raises(doi_oa.DoiOaInvalidSourceUrl):
        doi_oa.download_pdf(
            url, fetch=lambda _url: pytest.fail("invalid source reached fetch"),
            sleep=lambda _delay: pytest.fail("invalid source was retried"))


@pytest.mark.parametrize("url", [
    "https://repository.test/bitstreams/abc/download", "https://8.8.8.8/a.pdf",
    "https://[2606:4700:4700::1111]/a.pdf",
])
def test_public_source_passes_injected_fetch_without_dns(url, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: pytest.fail("DNS in static gate"))
    assert doi_oa.download_pdf(url, fetch=lambda target: b"%PDF" if target == url else b"") == b"%PDF"


def test_default_transport_rejects_private_dns_before_open(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))])
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: pytest.fail("opened private target"))
    with pytest.raises(doi_oa.DoiOaInvalidSourceUrl, match="resolves to a non-public"):
        doi_oa._default_fetch("https://repository.test/paper.pdf")


@pytest.mark.parametrize("target", [
    "http://localhost:4000/bitstreams/abc/download",
    "https://internal-target.test/paper.pdf",
    "file:///tmp/paper.pdf",
])
def test_default_transport_checks_redirect_before_following(target, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *_a, **_kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "",
         ("10.1.2.3" if host == "internal-target.test" else "8.8.8.8", 443))])

    def build_opener(handler):
        assert isinstance(handler, doi_oa._PublicSourceRedirectHandler)

        class Opener:
            def open(self, request, timeout):
                handler.http_error_302(request, None, 302, "Found", {"location": target})
                pytest.fail("unsafe redirect was allowed")

        return Opener()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    with pytest.raises(doi_oa.DoiOaInvalidSourceUrl):
        doi_oa._default_fetch("https://repository.test/paper.pdf")


def test_default_transport_checks_final_url_before_reading_body(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))])

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def geturl(self):
            return "http://localhost:4000/bitstreams/abc/download"

        def read(self):
            pytest.fail("read an unsafe response body")

    class Opener:
        def open(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: Opener())
    with pytest.raises(doi_oa.DoiOaInvalidSourceUrl):
        doi_oa._default_fetch("https://repository.test/paper.pdf")


def test_default_transport_preserves_final_url_in_bytes_compatible_response(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))])
    html = b'<link type="application/pdf" href="/bitstreams/abc/download">'

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def geturl(self):
            return "https://repository.test/entities/publication/one"

        def read(self):
            return html

    class Opener:
        def open(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: Opener())
    raw = doi_oa._default_fetch("https://hdl.handle.net/123/456")
    assert isinstance(raw, bytes) and raw == html
    assert raw.final_url == "https://repository.test/entities/publication/one"
    assert doi_oa.pdf_urls_from_landing(raw, "https://hdl.handle.net/123/456") == [
        "https://repository.test/bitstreams/abc/download"]
