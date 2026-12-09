"""Auditable Simplified-to-Traditional Chinese variants for call-centre phrases.

The table is deliberately a curated, code-reviewed mapping rather than a silent
runtime conversion.  Every entry is a single simplified character paired with
its traditional counterpart, so a reviewer can confirm each decision against the
call-centre wording register before a variant phrase is proposed and approved.
"""

# Simplified -> Traditional for the characters used in the desk phrase book.
# One-to-one character pairs keep the conversion deterministic and reviewable;
# phrases that need a phrase-level override must be entered as a normal phrase.
TRADITIONAL_CHARACTERS = {
    # 团体优惠 / 团票
    "团": "團",
    "体": "體",
    "优": "優",
    "惠": "惠",
    "票": "票",
    # 杉树总站
    "杉": "杉",
    "树": "樹",
    "总": "總",
    "站": "站",
    # 荒原换乘站 / 经
    "荒": "荒",
    "原": "原",
    "换": "換",
    "乘": "乘",
    "经": "經",
    # 从 / 到（方向词）
    "从": "從",
    "到": "到",
    # 港湾站
    "港": "港",
    "湾": "灣",
    # 常春藤站
    "常": "常",
    "春": "春",
    "藤": "藤",
    # 不要
    "不": "不",
    "要": "要",
    # 学生团
    "学": "學",
    "生": "生",
}

# The distinct traditional shapes introduced by the curated mapping.
TRADITIONAL_GLYPHS = frozenset(
    traditional for simplified, traditional in TRADITIONAL_CHARACTERS.items()
    if simplified != traditional
)


def convert_traditional(text):
    """Return the traditional rendering of a simplified zh phrase.

    Characters without a curated mapping pass through unchanged (many Chinese
    characters are shared).  The phrase must contain at least one mapped
    character, otherwise there is no genuine variant to register.
    """
    if not isinstance(text, str):
        raise ValueError("phrase must be text")
    changed = 0
    rendered = []
    for char in text:
        counterpart = TRADITIONAL_CHARACTERS.get(char)
        if counterpart is not None and counterpart != char:
            changed += 1
        rendered.append(counterpart if counterpart is not None else char)
    if changed == 0:
        raise ValueError("phrase has no curated traditional variant")
    return "".join(rendered)


def is_traditional(text):
    """True when the text contains at least one mapped traditional glyph."""
    return any(char in TRADITIONAL_GLYPHS for char in text)
