"""Search Open Library and retrieve public OCR from the Internet Archive."""

from urllib.parse import quote, urlparse
from concurrent.futures import ThreadPoolExecutor
import re

import requests

OL_SEARCH_URL = "https://openlibrary.org/search.json"
IA_METADATA_URL = "https://archive.org/metadata/{identifier}"
IA_DOWNLOAD_URL = "https://archive.org/download/{identifier}/{filename}"
GUTENDEX_URL = "https://gutendex.com/books"
GUTENBERG_MIRRORS = ("https://gutenberg.pglaf.org",
                     "https://www.ibiblio.org/pub/docs/books/gutenberg")
HEADERS = {"User-Agent": "pyread/0.1 (terminal reading tool)"}


def _public_text_filename(identifier: str, language: str = "any") -> str | None:
    response = requests.get(IA_METADATA_URL.format(identifier=quote(identifier, safe="")),
                            headers=HEADERS, timeout=30)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    metadata = response.json()
    if str(metadata.get("is_dark", "false")).lower() == "true":
        return None
    languages = (metadata.get("metadata") or {}).get("language") or []
    if isinstance(languages, str):
        languages = [languages]
    if language == "en" and languages and not any(
        re.search(r"\b(?:en|eng|english)\b", str(value), re.IGNORECASE)
        for value in languages
    ):
        return None
    for file in metadata.get("files", []):
        name = file.get("name", "")
        if name.endswith("_djvu.txt") and str(file.get("private", "false")).lower() != "true":
            return name
    return None


def is_text_public(identifier: str, language: str = "any") -> bool:
    """Check for a public OCR file in item metadata."""
    return bool(_public_text_filename(identifier, language))


def fetch_ia_text(identifier: str) -> str:
    """Download public OCR, using the filename reported by the archive."""
    filename = _public_text_filename(identifier)
    if not filename:
        raise FileNotFoundError(f"No public full text found for {identifier}")
    url = IA_DOWNLOAD_URL.format(identifier=quote(identifier, safe=""),
                                 filename=quote(filename, safe=""))
    response = requests.get(url, headers=HEADERS, timeout=60)
    if response.status_code == 404:
        raise FileNotFoundError(f"No full text found for {identifier}")
    response.raise_for_status()
    return response.text



def _description_value(value: object) -> str:
    """Normalize catalog fields that may be text, a list, or a typed value."""
    if isinstance(value, list):
        return _description_value(value[0]) if value else ""
    if isinstance(value, dict):
        return _description_value(value.get("value"))
    return " ".join(value.split()) if isinstance(value, str) else ""


def book_description(book: dict) -> str:
    """Fetch an Open Library work description; use catalog summaries otherwise."""
    key = book.get("work_key", "")
    if re.fullmatch(r"/works/OL[0-9]+W", key):
        try:
            response = requests.get(f"https://openlibrary.org{key}.json", headers=HEADERS, timeout=3)
            response.raise_for_status()
            description = _description_value(response.json().get("description"))
            if description:
                return description
        except (requests.RequestException, ValueError):
            pass
    return book.get("description", "")

def _search_open_library(query: str, limit: int, language: str = "en") -> list[dict]:
    language_filter = " AND language:eng" if language == "en" else ""
    response = requests.get(OL_SEARCH_URL, params={
        "q": f"({query}) AND ebook_access:public{language_filter}",
        "fields": "key,title,author_name,ia,subject", "limit": limit,
    }, headers=HEADERS, timeout=15)
    response.raise_for_status()
    results = []
    for doc in response.json().get("docs", []):
        identifiers = doc.get("ia") or []
        if isinstance(identifiers, str):
            identifiers = [identifiers]
        identifiers = [identifier for identifier in identifiers if identifier]
        if identifiers:
            results.append({"title": doc.get("title") or "Untitled",
                            "author": (doc.get("author_name") or ["Unknown"])[0],
                            "identifiers": identifiers, "source": "Open Library",
                            "work_key": doc.get("key", ""),
                            "subjects": doc.get("subject") or []})
    return results


def _search_gutenberg(query: str, limit: int, language: str = "en") -> list[dict]:
    results = []
    # Gutendex separates subject searches from title/author searches.
    for field in ("topic", "search"):
        try:
            params = {field: query, "mime_type": "text/plain"}
            if language == "en":
                params["languages"] = "en"
            response = requests.get(GUTENDEX_URL, params=params, headers=HEADERS, timeout=6)
            response.raise_for_status()
        except requests.RequestException:
            if results:
                break
            raise
        for book in response.json().get("results", []):
            if not any(key.startswith("text/plain") for key in book.get("formats", {})):
                continue
            authors = book.get("authors") or []
            results.append({"title": book.get("title") or "Untitled",
                            "author": authors[0].get("name", "Unknown") if authors else "Unknown",
                            "identifiers": [f"gutenberg:{book['id']}"], "source": "Gutenberg",
                            "description": _description_value(book.get("summaries")),
                            "subjects": book.get("subjects") or []})
        if len(results) >= limit:
            break
    return results


def search_books(subject: str, limit: int = 10, language: str = "en", *,
                 parallel: bool = True) -> list[dict]:
    """Search independent catalogs and interleave results without duplicate works."""
    if language not in ("en", "any"):
        raise ValueError("Language must be en or any")
    def query(search):
        try:
            return search(subject, limit, language), None
        except (requests.RequestException, ValueError) as error:
            return [], error

    providers = (_search_open_library, _search_gutenberg)
    if parallel:
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(query, providers))
    else:
        responses = [query(provider) for provider in providers]
    catalogs = [books for books, _ in responses]
    errors = [error for _, error in responses if error is not None]
    if not any(catalogs) and errors:
        raise requests.RequestException("A book catalog was unavailable and no results were found") from errors[-1]
    seen = set()
    results = []
    for index in range(max(map(len, catalogs), default=0)):
        for catalog in catalogs:
            if index >= len(catalog):
                continue
            book = catalog[index]
            # Normalize author order so catalog-specific name formatting does not duplicate works.
            title = " ".join(re.findall(r"\w+", book["title"].casefold()))
            author = tuple(sorted(re.findall(r"\w+", book["author"].casefold())))
            key = (title, author)
            if not title or key in seen:
                continue
            seen.add(key)
            results.append(book)
            if len(results) >= limit:
                return results
    return results


def _gutenberg_text(identifier: str) -> str:
    number = identifier.removeprefix("gutenberg:")
    if not number.isascii() or not number.isdigit():
        raise ValueError("Invalid Gutenberg book identifier")
    # Generated UTF-8 files can be fetched without relying on the catalog.
    error = None
    for mirror in GUTENBERG_MIRRORS:
        try:
            response = requests.get(f"{mirror}/cache/epub/{number}/pg{number}.txt",
                                    headers=HEADERS, timeout=10)
            response.raise_for_status()
            if response.text.strip():
                return response.text
        except requests.RequestException as exc:
            error = exc
    try:
        response = requests.get(f"{GUTENDEX_URL}/{number}", headers=HEADERS, timeout=8)
        response.raise_for_status()
    except requests.RequestException:
        if error:
            raise error
        raise
    formats = response.json().get("formats", {})
    candidates = [(mime, url) for mime, url in formats.items() if mime.startswith("text/plain")]
    candidates.sort(key=lambda item: ("utf-8" not in item[0].lower(), "charset" not in item[0].lower()))
    for _, url in candidates:
        parsed = urlparse(url)
        if parsed.hostname not in ("www.gutenberg.org", "gutenberg.org"):
            continue
        path = parsed.path
        if path.startswith(f"/files/{number}/"):
            name = path.rsplit("/", 1)[-1]
            path = "/" + "/".join(number[:-1]) + f"/{number}/{name}"
        elif not path.startswith(f"/cache/epub/{number}/"):
            continue
        for mirror in GUTENBERG_MIRRORS:
            try:
                text_response = requests.get(mirror + path, headers=HEADERS, timeout=30)
                text_response.raise_for_status()
                if text_response.text.strip():
                    return text_response.text
            except requests.RequestException as exc:
                error = exc
    if error:
        raise error
    raise FileNotFoundError(f"No public text found for Gutenberg book {number}")


def fetch_book_text(identifier: str) -> str:
    """Fetch the selected edition without switching to a different text."""
    if identifier.startswith("gutenberg:"):
        return _gutenberg_text(identifier)
    return fetch_ia_text(identifier)


def resolve_public_identifier(identifiers: list[str], language: str = "any") -> str | None:
    """Find a public scan, tolerating a failure on an individual scan."""
    last_error = None
    for identifier in identifiers:
        if identifier.startswith("gutenberg:"):
            return identifier
        try:
            if is_text_public(identifier, language):
                return identifier
        except requests.RequestException as error:
            last_error = error
    if last_error:
        raise last_error
    return None


def find_book(subject: str, limit: int = 20) -> dict | None:
    """Find the first candidate with a public scan."""
    for book in search_books(subject, limit):
        identifier = resolve_public_identifier(book["identifiers"])
        if identifier:
            return {"title": book["title"], "author": book["author"], "identifier": identifier}
    return None


def available_identifier(identifiers: list[str], language: str) -> str | None:
    """Return an edition whose text server actually serves plain text."""
    for identifier in identifiers:
        if identifier.startswith("gutenberg:"):
            number = identifier.removeprefix("gutenberg:")
            if not re.fullmatch(r"[0-9]+", number):
                continue
            urls = [f"{mirror}/cache/epub/{number}/pg{number}.txt"
                    for mirror in GUTENBERG_MIRRORS]
        else:
            try:
                filename = _public_text_filename(identifier, language)
            except requests.RequestException:
                continue
            if not filename:
                continue
            urls = [IA_DOWNLOAD_URL.format(identifier=quote(identifier, safe=""),
                                           filename=quote(filename, safe=""))]
        for url in urls:
            try:
                with requests.get(url, headers=HEADERS, timeout=5, stream=True) as response:
                    if response.ok and response.headers.get("Content-Type", "").lower().startswith("text/plain"):
                        if next(response.iter_content(chunk_size=512), b"").strip():
                            return identifier
            except requests.RequestException:
                continue
    return None
