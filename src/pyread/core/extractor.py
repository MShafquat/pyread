"""Extract readable passages while retaining positions in the original OCR text."""

import re


# Facing pages can use either a book/chapter marker or a date and page number.
_PAGE_NUMBER = r"(?:[0-9Il|Oo]{1,4}|[1Il][aAzZ])"
_HEADER_TITLE = r"[A-Z][A-Z .,'’&–—-]+"
_RUNNING_HEAD = re.compile(
    rf"(?:{_PAGE_NUMBER}[ \t]+{_HEADER_TITLE}[ \t]+"
    rf"\[[ \t]*(?i:bk|book|ch|chap)\.[^\n]*"
    rf"|[12][0-9]{{3}}\][ \t]+{_HEADER_TITLE}[ \t]+{_PAGE_NUMBER})"
)


def strip_front_matter(text: str) -> tuple[str, int]:
    """Return the text after likely front matter and its original offset."""
    marker = re.search(r"^\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$",
                       text, re.MULTILINE | re.IGNORECASE)
    start = marker.end() if marker else 0
    opening = text[start:start + 30000]
    illustration = re.search(
        r"^[ \t]*(?:fr+ontispiece\b|(?:list of )?(?:illustrations|plates)[ \t]*$)",
        opening, re.MULTILINE | re.IGNORECASE,
    )
    if illustration:
        # A chapter heading on its own line distinguishes the body from caption entries.
        body = re.search(
            r"^[ \t]*chapter[ \t]+(?:[ivxlcdm]+|[0-9]+)[. \t]*\r?$",
            opening[illustration.end():], re.MULTILINE | re.IGNORECASE,
        )
        if body:
            start += illustration.end() + body.start()
            return text[start:], start
    if marker:
        while start < len(text) and text[start] in "\r\n":
            start += 1
        return text[start:], start
    heading = re.search(
        r"^[ \t]*(?:CHAPTER|BOOK|PART)\s+(?:[IVXLCDM]+|\d+)\b",
        text, re.MULTILINE | re.IGNORECASE,
    )
    for match in re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", text):
        block = match.group()
        letters = [c for c in block if c.isalpha()]
        if len(letters) >= 100 and sum(c.islower() for c in letters) / len(letters) > 0.6 and block.count('.') >= 2:
            return text[match.start():], match.start()
    if heading:
        return text[heading.start():], heading.start()
    return text, 0


def _clean_block(block: str) -> str:
    # Remove scan artifacts without editing the original bookmark coordinates.
    block = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", block)
    block = re.sub(r"[\x00-\x08\x0e-\x1f\x7f\ufeff\u00ad]", "", block)
    # Remove distinctive scan debris while preserving ordinary punctuation and quotes.
    block = re.sub(r"(?<!\S)(?:[|¦©®]+[ \t]*)+[)»]+(?=\s|$)", " ", block)
    block = re.sub(r"(?<!\S)(?:[|¦]+|[|¦«»©®�]{2,})(?!\S)", " ", block)
    block = block.replace("�", "")
    block = re.sub(r"(?<!\S)\^(?=[A-Za-z]{3,}\b)", "", block)
    block = re.sub(r"(\w)-[ \t]*\r?\n[ \t]*(\w)", r"\1\2", block)
    lines = []
    for line in block.splitlines():
        line = line.strip()
        if (not line or _RUNNING_HEAD.fullmatch(line)
                or not any(char.isalnum() for char in line)
                or re.fullmatch(r"(?:\[\d+\]|\d{1,3})", line)):
            continue
        lines.append(re.sub(r"\s*\[\d+\]\s*", " ", line))
    cleaned = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)


def book_text_end(text: str) -> int:
    """Return the end of the book body, before a Gutenberg footer."""
    marker = re.search(r"^\*\*\*\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$",
                       text, re.MULTILINE | re.IGNORECASE)
    end = marker.start() if marker else len(text)
    return len(text[:end].rstrip())


def collect_segments(text: str, target: int) -> list[tuple[str, int, int]]:
    """Return cleaned blocks with their start and end offsets in *text*."""
    text = text[:book_text_end(text)]
    segments = []
    words = 0
    header_gap = False
    for match in re.finditer(r"\S[\s\S]*?(?=\r?\n\s*\r?\n|\Z)", text):
        block = match.group()
        if _RUNNING_HEAD.fullmatch(block.strip()):
            header_gap = True
            continue
        cleaned = _clean_block(block)
        if not cleaned:
            continue
        if (header_gap and segments and cleaned[0].islower()
                and not segments[-1][0].endswith((".", "!", "?", "”", '"'))):
            previous, start, _ = segments[-1]
            segments[-1] = (previous + " " + cleaned, start, match.end())
        elif words >= target and segments:
            break
        else:
            segments.append((cleaned, match.start(), match.end()))
        header_gap = False
        words += len(cleaned.split())
    return segments


def paragraphs(text: str) -> list[str]:
    """Return cleaned OCR paragraphs without removing front matter."""
    return [segment[0] for segment in collect_segments(text, float('inf'))]


def collect_until(text: str, target: int) -> tuple[str, int]:
    """Return an excerpt and the original character span it consumes."""
    segments = collect_segments(text, target)
    return "\n\n".join(s[0] for s in segments), segments[-1][2] if segments else 0
