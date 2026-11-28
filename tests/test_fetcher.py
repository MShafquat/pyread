import requests

from pyread.core import fetcher


class Response:
    def __init__(self, data=None, text="", status=200):
        self.data, self.text, self.status_code = data, text, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def test_fetch_uses_public_filename_from_metadata(monkeypatch):
    urls = []
    def get(url, **kwargs):
        urls.append(url)
        if "/metadata/" in url:
            return Response({"files": [{"name": "other scan_djvu.txt"}]})
        return Response(text="book text")
    monkeypatch.setattr(fetcher.requests, "get", get)
    assert fetcher.fetch_ia_text("book") == "book text"
    assert urls[-1].endswith("/book/other%20scan_djvu.txt")


def test_resolve_skips_failed_scan(monkeypatch):
    def check(identifier):
        if identifier == "bad":
            raise requests.ConnectionError("unavailable")
        return True
    monkeypatch.setattr(fetcher, "is_text_public", check)
    assert fetcher.resolve_public_identifier(["bad", "good"]) == "good"
