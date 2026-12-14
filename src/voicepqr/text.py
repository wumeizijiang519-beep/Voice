"""Conservative text cleanup and punctuation-aware segmentation.

We intentionally do not guess pronunciations, silently rewrite dates, or run a
large language model over the user's words.
"""

from __future__ import annotations

import re
import unicodedata


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    # Preserve Unicode letters, emoji and normal whitespace, reject hidden controls.
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_text(text: str, max_chars: int = 180) -> list[str]:
    """Split without dropping punctuation, decimals, closing quotes or word tails.

    Prefer paragraph/sentence boundaries, then commas, then a whitespace boundary.
    If a single unbroken unit is too long, a hard Unicode character split is used.
    The concatenation preserves the normalized input up to inter-chunk whitespace.
    """
    if not 40 <= max_chars <= 300:
        raise ValueError("每段字数必须在 40–300 之间。")
    remaining = normalize_text(text)
    if not remaining or not any(c.isalnum() for c in remaining):
        raise ValueError("请输入包含中文、英文或数字的合成文本。")
    result: list[str] = []
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        cuts: list[int] = []
        for match in re.finditer(r"[。！？!?；;\n]+[\"'”’）)】\]]*|\.(?!\d)(?=\s|$)", window):
            cuts.append(match.end())
        # Do not create an excessively short fragment for a tiny early sentence.
        useful = [p for p in cuts if p >= max_chars // 3]
        if useful:
            cut = useful[-1]
        else:
            soft = list(re.finditer(r"[，、,:：]|\s+", window))
            later = [m.end() for m in soft if m.end() >= max_chars // 3]
            cut = later[-1] if later else (cuts[-1] if cuts else max_chars)
        # Attach closing quotes to the preceding sentence where they fit.
        while cut < max_chars and remaining[cut] in "\"'”’）)】]":
            cut += 1
        piece = remaining[:cut].strip()
        if piece:
            result.append(piece)
        remaining = remaining[cut:].lstrip()
    if remaining:
        result.append(remaining)
    return result
