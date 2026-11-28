import requests
from typing import Optional

OL_SEARCH_URL = "https://openlibrary.org/search.json"
IA_DOWNLOAD_URL = "https://archive.org/download/{identifier}/{identifier}_djvu.txt"

# Open Library asks for a User-Agent to identify your app[reference:4]
HEADERS = {"User-Agent": "pyread/0.1 (personal reading tool)"}

IA_METADATA_URL = "https://archive.org/metadata/{identifier}"

def is_text_public(identifier: str) -> bool:
    """Return True if the item's _djvu.txt is not lending-restricted."""
    r = requests.get(
        IA_METADATA_URL.format(identifier=identifier),
        headers=HEADERS,
        timeout=30,
    )
    if r.status_code != 200:
        return False
    metadata = r.json()
    for f in metadata.get("files", []):
        if f.get("name", "").endswith("_djvu.txt"):
            # The "private" field is the string "true" for restricted items.
            return f.get("private") != "true"
    return False  # no _djvu.txt at all

def find_book(subject: str, limit: int = 20) -> Optional[dict]:
    """Find a freely readable book on Open Library by subject."""
    params = {
        "q": f"subject:{subject} AND ebook_access:public",
        "fields": "title,author_name,ia,ebook_access",
        "limit": limit,
    }
    r = requests.get(OL_SEARCH_URL, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    docs = r.json().get("docs", [])

    for doc in docs:
        ia_ids = doc.get("ia")
        if not ia_ids:
            continue
        # ia_ids can be a list; normalise to a list of strings.
        if isinstance(ia_ids, str):
            ia_ids = [ia_ids]

        for identifier in ia_ids:
            if not identifier:
                continue
            # Even with ebook_access:public, individual scans can be private.
            if is_text_public(identifier):
                return {
                    "title": doc.get("title", "Untitled"),
                    "author": (doc.get("author_name") or ["Unknown"])[0],
                    "identifier": identifier,
                }
    return None

def fetch_ia_text(identifier: str) -> str:
    """Download the OCR full text of an Internet Archive item."""
    url = IA_DOWNLOAD_URL.format(identifier=identifier)
    r = requests.get(url, headers=HEADERS, timeout=60)
    if r.status_code == 404:
        raise FileNotFoundError(f"No full text found for {identifier}")
    r.raise_for_status()
    return r.text