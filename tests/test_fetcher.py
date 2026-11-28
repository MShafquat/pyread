import requests

from pyread.core import fetcher


class Response:
    def __init__(self, data=None, text="", status=200):
        self.data, self.text, self.status_code = data, text, status
        self.headers = {"Content-Type": "text/plain"}
        self.content = text.encode()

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
    def check(identifier, language="any"):
        if identifier == "bad":
            raise requests.ConnectionError("unavailable")
        return True
    monkeypatch.setattr(fetcher, "is_text_public", check)
    assert fetcher.resolve_public_identifier(["bad", "good"]) == "good"


def test_search_combines_catalogs_and_tolerates_outage(monkeypatch):
    monkeypatch.setattr(fetcher, "_search_open_library", lambda q, n, language: [
        {"title": "Frankenstein", "author": "Mary Shelley", "identifiers": ["ia"]}])
    monkeypatch.setattr(fetcher, "_search_gutenberg", lambda q, n, language: [
        {"title": "Frankenstein", "author": "Shelley, Mary", "identifiers": ["gutenberg:84"]},
        {"title": "Another", "author": "A. Writer", "identifiers": ["gutenberg:123"]}])
    assert [b["title"] for b in fetcher.search_books("fiction")] == ["Frankenstein", "Another"]
    assert fetcher.search_books("fiction", limit=1)[0]["identifiers"] == ["gutenberg:84", "ia"]
    def unavailable(q, n, language):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(fetcher, "_search_open_library", unavailable)
    assert fetcher.search_books("fiction")[0]["title"] == "Frankenstein"


def test_gutenberg_tries_next_mirror_and_keeps_selected_edition(monkeypatch):
    urls = []
    def get(url, **kwargs):
        urls.append(url)
        if "/cache/epub/" in url:
            raise requests.ConnectionError("generated file unavailable")
        if url.startswith(fetcher.GUTENDEX_URL):
            return Response({"formats": {"text/plain; charset=utf-8": "https://www.gutenberg.org/files/1342/1342-0.txt"}})
        if "pglaf" in url:
            raise requests.ConnectionError("offline")
        return Response(text="the book")
    monkeypatch.setattr(fetcher.requests, "get", get)
    assert fetcher.fetch_book_text("gutenberg:1342") == "the book"
    assert urls[-1].endswith("/1/3/4/1342/1342-0.txt")


def test_language_filter_and_search_descriptions(monkeypatch):
    calls = []
    def get(url, **kwargs):
        calls.append(kwargs.get("params", {}))
        if url == fetcher.OL_SEARCH_URL:
            return Response({"docs": [{"key": "/works/OL123W", "title": "Book", "ia": ["id"],
                                       "first_sentence": ["An opening."], "subject": ["History"]}]})
        return Response({"results": [{"id": 7, "title": "Other", "authors": [],
                                      "formats": {"text/plain": "url"}, "summaries": ["A summary."]}]})
    monkeypatch.setattr(fetcher.requests, "get", get)
    result = fetcher._search_open_library("history", 10, "en")
    assert "language:eng" in calls[-1]["q"]
    assert "description" not in result[0]
    fetcher._search_open_library("history", 10, "any")
    assert "language:eng" not in calls[-1]["q"]
    result = fetcher._search_gutenberg("history", 1, "en")
    assert calls[-1]["languages"] == "en"
    assert result[0]["description"] == "A summary."
    fetcher._search_gutenberg("history", 1, "any")
    assert "languages" not in calls[-1]


def test_work_description_accepts_typed_value(monkeypatch):
    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: Response({"description": {"value": "A long\nsummary."}}))
    assert fetcher.book_description({"work_key": "/works/OL123W"}) == "A long summary."


def test_public_scan_language_is_checked_when_known(monkeypatch):
    def get(url, **kwargs):
        return Response({"metadata": {"language": "French"},
                         "files": [{"name": "scan_djvu.txt"}]})
    monkeypatch.setattr(fetcher.requests, "get", get)
    assert not fetcher.is_text_public("book", "en")
    assert fetcher.is_text_public("book", "any")


def test_availability_rejects_html_and_uses_working_mirror(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    calls = []

    def get(url, **kwargs):
        calls.append(url)
        content_type = "text/html" if len(calls) == 1 else "text/plain; charset=utf-8"
        return nullcontext(SimpleNamespace(
            ok=True, headers={"Content-Type": content_type},
            iter_content=lambda **kwargs: iter([b"Book text"]),
        ))

    monkeypatch.setattr(fetcher.requests, "get", get)
    assert fetcher.available_identifier(["gutenberg:1342"], "en") == "gutenberg:1342"
    assert len(calls) == 2


def test_direct_gutenberg_id_can_be_checked_when_catalog_is_down(monkeypatch):
    def unavailable(*args, **kwargs):
        raise requests.ConnectionError("catalog offline")

    monkeypatch.setattr(fetcher.requests, "get", unavailable)
    result = fetcher.search_books("gutenberg:1301")
    assert result[0]["identifiers"] == ["gutenberg:1301"]
    assert result[0]["source"] == "Gutenberg"
