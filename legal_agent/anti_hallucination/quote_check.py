"""Does the text inside 「」 say what the article says?

The other content passes compare figures and periods, so an altered WORD in a
quotation (不得逾 -> 得逾) passed them all. This one compares a quotation with
the article it is attributed to, word for word.

What must not count as a difference: punctuation and its width, line breaks,
臺/台, 二個月 vs 2個月, list markers, an omission marked with ……, and text in
brackets. What must not count as a quotation of the article at all: the user's
own words, a legal term (「侵權行為損害賠償請求權」) and another cited article's
text. `verifier.verify_answer` decides which article a quotation belongs to;
this module only reads text.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

# Below this many characters a quotation is a term, not a sentence of the law.
MIN_CHARS = 6
# …and an unpunctuated one stays a term up to this length, unless the
# difference is a word that turns the rule around.
MIN_UNPUNCTUATED = 16
_TURNING = re.compile(r"[不得應非未無免逾但均各]|以上|以下|以內|以前|以後|及|或")
# Share of the quotation that must be found in the article, in runs of three
# characters or more (two for a short one), before it is read as an altered
# copy of that article.
RESEMBLANCE = 0.7
# A quotation that starts right after one of these left the negation out.
_NEGATION = "不未非無免毋勿"
_CLAUSE_END_NEGATION = re.compile(rf"[{_NEGATION}](?=[^\w])")

_OPEN, _CLOSE = "「“", "」”"
_ELLIPSIS = re.compile(r"…+|⋯+|\.{3,}|。{3,}|[（(〔\[](?:前|中|下|後|以下|以上)?略[）)〕\]]")
_BRACKETS = re.compile(r"[（(〔\[][^（）()〔〕\[\]]*[）)〕\]]")
_MARKER = re.compile(
    r"(^|[\n。；;：:，,])\s*[（(]?(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3})(?:[）)]\s*、?|[、.．]|(?<=[0-9])\s)"
)
_NUMERAL = re.compile(r"[0-9〇零一二三四五六七八九十百千萬億兩]+")
_PUNCTUATION = re.compile(r"[，,。；;：:、]")

# Between an article number and the quotation of its text.
_ATTRIBUTES = re.compile(
    r"(?:規定|明定|明文|載明|寫明|指出|條文|原文|全文|內容|文字|如下|謂|稱|云|略以|前段|中段|後段|本文|但書|"
    r"第[0-9０-９一二三四五六七八九十]+[項款目]|同條|亦|並|也|就|即|則|之|的|為|是|有|[\s:：,，、*>（）()》-])*"
)
_SAYS = re.compile(r"規定|明定|明文|載明|寫明|條文|原文|全文|內容|謂|略以|[:：]")
# Between a quotation and the article number written after it.
_SOURCE_AFTER = re.compile(r"[\s,，、。;；(（\[〔【《—–-]*(?:依據|出自|參見|參照|來源|法源|見|依|參|為|是|即|:|：|\s)*[《]?")


def quotations(text: str) -> list[tuple[int, int, str]]:
    """(start, end, inside) of every outermost 「…」 or “…”; nested marks stay inside."""
    found, stack = [], []
    for i, ch in enumerate(text):
        if ch in _OPEN:
            stack.append((ch, i))
        elif ch in _CLOSE and stack and _OPEN.index(stack[-1][0]) == _CLOSE.index(ch):
            start = stack.pop()[1]
            if not stack:
                found.append((start, i + 1, text[start + 1: i]))
    return found


def attributed_after(gap: str) -> str:
    """How the words between 「第X條」 and a quotation tie the two together:
    "says" (…規定:「), "near" (only filler) or ""."""
    if not _ATTRIBUTES.fullmatch(gap):
        return ""
    # 「第184條所稱的「…」」 names a term of the article, it does not recite it.
    return "says" if _SAYS.search(gap) and not re.search(r"[的之稱]\s*$", gap) else "near"


def attributed_before(gap: str) -> bool:
    """「…」(民法第184條): only a bracket or 依/見/出自 stands between the two."""
    return bool(_SOURCE_AFTER.fullmatch(gap))


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("台", "臺")
    return "".join(re.findall(r"[^\W_]", text))


def _figures(text: str) -> str:
    """二個月 and 2個月 become the same characters."""
    from legal_agent.anti_hallucination.verifier import _parse_number

    text = re.sub(r"(?<=[0-9]),(?=[0-9]{3})", "", unicodedata.normalize("NFKC", text))

    def number(m: re.Match) -> str:
        value = _parse_number(m.group(0))
        return m.group(0) if value is None else str(value)

    return _NUMERAL.sub(number, text)


@lru_cache(maxsize=256)
def _readings(text: str) -> tuple[str, ...]:
    """The text as written, then with figures unified, and with list markers
    and brackets left out."""
    out = []
    for t in (text, _BRACKETS.sub("", text)):
        for u in (t, _MARKER.sub(r"\1", t)):
            out += [_plain(u), _plain(_figures(u))]
    return tuple(out)


def _pieces(said: str) -> list[str]:
    return [p for p in _ELLIPSIS.split(said) if len(_plain(p)) >= 2]


@lru_cache(maxsize=256)
def _unbroken(text: str) -> tuple[str, str]:
    """The text without list markers, and with figures unified. A negation that ends a
    clause (…之任免。) is blanked: it does not negate what the next one says."""
    text = _MARKER.sub(r"\1", _CLAUSE_END_NEGATION.sub("甲", text))
    return _plain(text), _plain(_figures(text))


def _dropped_negation(piece: str, law: str) -> str:
    """「得逾二個月」 for 「不得逾二個月」: the 不 it leaves out wherever it occurs."""
    lost = ""
    for part, whole in zip(_unbroken(piece), _unbroken(law), strict=True):
        at = whole.find(part)
        while at != -1:
            if at == 0 or whole[at - 1] not in _NEGATION:
                return ""
            lost = whole[at - 1]
            at = whole.find(part, at + 1)
    return lost


def is_verbatim(said: str, law: str) -> bool:
    """Every piece of the quotation (split at ……) stands in the article."""
    laws = _readings(law)
    return all(
        any(piece in whole for piece, whole in zip(_readings(p), laws, strict=True))
        and not _dropped_negation(p, law)
        for p in _pieces(said)
    )


def _blocks(said: str, law: str) -> list:
    shortest = 2 if len(said) < MIN_UNPUNCTUATED else 3
    return [b for b in SequenceMatcher(None, said, law, autojunk=False).get_matching_blocks()
            if b.size >= shortest]


def resembles(said: str, law: str) -> bool:
    said, law = _plain(_figures(said)), _plain(_figures(law))
    return bool(said) and sum(b.size for b in _blocks(said, law)) >= RESEMBLANCE * len(said)


def misquoted(said: str, law: str, *, recited: bool) -> str:
    """Why this quotation is not the article's text; '' when it is, or when it
    is not presented as the article's text.

    `recited`: the sentence says the article reads so (第7條規定:「…」). Only
    then is a quotation that looks nothing like the article reported.
    """
    size = len(_plain(said))
    if size < MIN_CHARS or is_verbatim(said, law):
        return ""
    sentence = bool(_PUNCTUATION.search(said.strip("，,。；;：:、 \n"))) or size >= MIN_UNPUNCTUATED
    if not resembles(said, law):
        return "引號裡的文字不是這一條的條文" if recited and sentence else ""
    lost = next(filter(None, (_dropped_negation(p, law) for p in _pieces(said))), "")
    if lost:
        return f"引號裡的文字和條文原文不同:條文在這段話前面還有一個「{lost}」字"
    wrote, reads = _first_difference(said, law)
    if not sentence and not (_TURNING.search(wrote[1]) or _TURNING.search(reads[1])):
        return ""
    if len(wrote[1]) > 20 or len(reads[1]) > 20:
        return "引號裡的文字和條文原文不同"
    return f"引號裡的文字和條文原文不同:寫的是「{''.join(wrote)}」,條文是「{''.join(reads)}」"


def _first_difference(said: str, law: str) -> tuple[tuple[str, str, str], tuple[str, str, str]]:
    """(before, differing, after) around the first difference, on both sides."""
    piece = next((p for p in _pieces(said) if not is_verbatim(p, law)), said)
    if re.search("[0-9]", unicodedata.normalize("NFKC", piece)):
        piece, law = _figures(piece), _figures(law)       # 2個月 is not the difference
    a, b = _plain(piece), _plain(law)
    blocks = _blocks(a, b)
    if not blocks:
        return ("", a, ""), ("", "", "")
    first = blocks[0]
    if first.a > 0:                      # differs before the first common run
        return (("", a[: first.a], a[first.a: first.a + 4]),
                ("", b[max(0, first.b - first.a): first.b], b[first.b: first.b + 4]))
    end_a, end_b = first.a + first.size, first.b + first.size
    then = blocks[1] if len(blocks) > 1 else None
    to_a, to_b = (then.a, then.b) if then else (len(a), min(len(b), end_b + len(a) - end_a))
    return ((a[max(0, end_a - 4): end_a], a[end_a: to_a], a[to_a: to_a + 4]),
            (b[max(0, end_b - 4): end_b], b[end_b: to_b], b[to_b: to_b + 4]))
