import re


def _is_ocr_noise(line: str) -> bool:
    """True if a line looks like a garbled running head or page marker."""
    if "^" in line:                    # caret noise → OCR garbage
        return True
    if re.fullmatch(r"\[\d+\]", line): # pure page number line
        return True
    return False


def paragraphs(text: str) -> list[str]:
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