"""Extract readable passages while retaining positions in the original OCR text."""

import re


def strip_front_matter(text: str) -> tuple[str, int]:
    """Return the text after likely front matter and its original offset."""
    marker = re.search(r"^\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$",
                       text, re.MULTILINE | re.IGNORECASE)
    if marker:
        start = marker.end()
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
    block = block.replace("\x00", "").replace("\u00ad", "")
    block = re.sub(r"(\w)-[ \t]*\r?\n[ \t]*(\w)", r"\1\2", block)
    lines = []
    for line in block.splitlines():
        line = line.strip()
        if not line or re.fullmatch(r"(?:\[\d+\]|\d{1,3})", line):
            continue
        lines.append(re.sub(r"\s*\[\d+\]\s*", " ", line))
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def collect_segments(text: str, target: int) -> list[tuple[str, int, int]]:
    """Return cleaned blocks with their start and end offsets in *text*."""
    end_marker = re.search(r"^\*\*\*\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$",
                           text, re.MULTILINE | re.IGNORECASE)
    if end_marker:
        text = text[:end_marker.start()]
    segments = []
    words = 0
    for match in re.finditer(r"\S[\s\S]*?(?=\r?\n\s*\r?\n|\Z)", text):
        cleaned = _clean_block(match.group())
        if not cleaned:
            continue
        segments.append((cleaned, match.start(), match.end()))
        words += len(cleaned.split())
        if words >= target:
            break
    return segments


def paragraphs(text: str) -> list[str]:
    """Return cleaned OCR paragraphs without removing front matter."""
    return [segment[0] for segment in collect_segments(text, float('inf'))]


def collect_until(text: str, target: int) -> tuple[str, int]:
    """Return an excerpt and the original character span it consumes."""
    segments = collect_segments(text, target)
    return "\n\n".join(s[0] for s in segments), segments[-1][2] if segments else 0
