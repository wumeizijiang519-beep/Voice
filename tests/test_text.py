import re

import pytest

from voicepqr.text import normalize_text, split_text


@pytest.mark.parametrize(
    "text",
    [
        "你好，今天我想介绍一个项目。它能够把文字读出来！" * 30,
        "Version 2.9.1 costs 12.50 dollars. Keep the entire sentence! " * 20,
        "这是一个没有标点的中文长段落" * 70,
        "他说：‘现在开始。’然后我们继续讨论。\n\n第二段另起一行。" * 20,
    ],
)
def test_no_words_lost_in_segmentation(text):
    chunks = split_text(text, 120)
    assert all(0 < len(part) <= 120 for part in chunks)

    def strip(s):
        return re.sub(r"\s+", "", s)

    assert strip("".join(chunks)) == strip(normalize_text(text))


def test_short_text_and_decimals_remain_intact():
    text = "数字 3.14，软件 2.9.1。Let's begin!"
    assert split_text(text) == [text]


@pytest.mark.parametrize("text", ["", "  \n", "！！！......"])
def test_empty_and_punctuation_only_rejected(text):
    with pytest.raises(ValueError):
        split_text(text)


def test_controls_are_removed_but_newlines_preserved():
    assert normalize_text("  a\x00\x03\t b\r\n\r\n中文  ") == "a b\n\n中文"
