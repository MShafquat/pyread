import re


def _is_ocr_noise(line: str) -> bool:
    """True if a line looks like a garbled running head or page marker."""
    if "^" in line:                    # caret noise → OCR garbage
        return True
    if re.fullmatch(r"\[\d+\]", line): # pure page number line
        return True
    return False

def strip_front_matter(text: str) -> str:
    """Slice away scanner/library front matter before the actual book."""
    for pattern in (
        r'^\s*CHAPTER\s+(?:[IVXLCDM]+|\d+)\b',
        r'^\s*Chapter\s+(?:[IVXLCDM]+|\d+)\b',
        r'^\s*BOOK\s+(?:[IVXLCDM]+|\d+)\b',
        r'^\s*PART\s+(?:[IVXLCDM]+|\d+)\b',
    ):
        m = re.search(pattern, text, re.MULTILINE)
        if m:
            return text[m.start():]

    # Fallback: skip to the first block that reads like prose.
    blocks = re.split(r'\n\s*\n', text)
    for i, block in enumerate(blocks):
        letters = [c for c in block if c.isalpha()]
        if len(letters) < 100:
            continue
        lower_ratio = sum(1 for c in letters if c.islower()) / len(letters)
        if lower_ratio > 0.6 and block.count(".") >= 2:
            return "\n\n".join(blocks[i:])
    return text

def paragraphs(text: str) -> list[str]:
    text = strip_front_matter(text)
    """Split OCR text into readable paragraph blocks, filtering noise."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # De-hyphenate across line breaks, tolerating whitespace: "wretched- \nness"
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)

    # Filter line-by-line BEFORE joining, so garbage doesn't get welded in.
    kept: list[str] = []
    for raw in text.split("\n"):
        s = raw.strip()
        if not s:
            kept.append("")            # preserve paragraph break
            continue
        if _is_ocr_noise(s):
            continue                   # drop garbage line entirely
        # Strip inline page markers like " [37] "
        s = re.sub(r"\s*\[\d+\]\s*", " ", s).strip()
        if s:
            kept.append(s)
    text = "\n".join(kept)

    # Join single newlines (visual line wraps) but keep blank-line breaks.
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    text = re.sub(r"[ \t]+", " ", text)

    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]

    # Merge blocks that don't end at a sentence boundary (page breaks).
    merged: list[str] = []
    buffer = ""
    for b in blocks:
        buffer = (buffer + " " + b).strip() if buffer else b
        if buffer and buffer[-1] in ".!?\"'":
            merged.append(buffer)
            buffer = ""
    if buffer:
        merged.append(buffer)

    return [p for p in merged if len(p) > 50]

def collect_until(text: str, target: int) -> tuple[str, int]:
    """Accumulate paragraphs until `target` words is reached.

    Returns (joined_text, chars_consumed). chars_consumed counts the
    original text span so a caller can advance a saved offset.
    """
    paras = paragraphs(text)
    out: list[str] = []
    words = 0
    chars = 0
    for p in paras:
        out.append(p)
        words += len(p.split())
        chars += len(p) + 2  # +2 for the "\n\n" join
        if words >= target:
            break
    return "\n\n".join(out), chars