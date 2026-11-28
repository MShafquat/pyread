"""Search Open Library and retrieve public OCR from the Internet Archive."""

from urllib.parse import quote

import requests

OL_SEARCH_URL = "https://openlibrary.org/search.json"
IA_METADATA_URL = "https://archive.org/metadata/{identifier}"
IA_DOWNLOAD_URL = "https://archive.org/download/{identifier}/{filename}"
HEADERS = {"User-Agent": "pyread/0.1 (terminal reading tool)"}


def _public_text_filename(identifier: str) -> str | None:
    response = requests.get(IA_METADATA_URL.format(identifier=quote(identifier, safe="")),
                            headers=HEADERS, timeout=30)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    metadata = response.json()
    if str(metadata.get("is_dark", "false")).lower() == "true":
        return None
    for file in metadata.get("files", []):
        name = file.get("name", "")
        if name.endswith("_djvu.txt") and str(file.get("private", "false")).lower() != "true":
            return name
    return None


def is_text_public(identifier: str) -> bool:
    """Check for a public OCR file in item metadata."""
    return bool(_public_text_filename(identifier))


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


def search_books(subject: str, limit: int = 10) -> list[dict]:
    """Find public-access candidates; individual scans still need verification."""
    response = requests.get(OL_SEARCH_URL, params={
        "q": f"subject:{subject} AND ebook_access:public",
        "fields": "title,author_name,ia", "limit": limit,
    }, headers=HEADERS, timeout=30)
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
                            "identifiers": identifiers})
    return results


def resolve_public_identifier(identifiers: list[str]) -> str | None:
    """Find a public scan, tolerating a failure on an individual scan."""
    last_error = None
    for identifier in identifiers:
        try:
            if is_text_public(identifier):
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
