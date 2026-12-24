"""Amounts of foreign money in what someone typed.

Every amount here is computed in New Taiwan dollars and there is no exchange
rate in the program, so 「US$1,500」 must stop the computation, not become
1,500 元. Read before anything strips a 「$」 or a comma.
"""
from __future__ import annotations

import re

_LATIN = (r"US\$|USD[TC]?|U\.S\.\$|HK\$|HKD|JP¥|JPY|EUR|GBP|RMB|CNY|CN¥|KRW|AUD|AU\$|A\$|CAD|CA\$|C\$|SGD|S\$|NZD|NZ\$|CHF|THB"
          r"|VND|MYR|RM|IDR|INR|SEK|(?:US )?dollars?")
_SIGN = r"[€£￡¥￥₩฿₫₱₹]"
_WORD = (r"美[元金刀鈔]|鎂|港[幣元紙]|日[圓元幣円]|円|歐元|英鎊|人民[幣币]|韓[元圜幣]|澳[幣元]|加[幣元]|加拿大幣|新加坡幣|新幣|坡幣"
         r"|紐幣|瑞士法郎|瑞郎|泰[銖幣]|越南盾|越盾|馬幣|令吉|印尼盾|披索|盧比|泰達幣|外幣")
_NUM = (r"(?:[0-9０-９](?:[0-9０-９,，]*[0-9０-９])?(?:[.．][0-9０-９]+)?|[零〇一二兩两三四五六七八九十百千仟]+)"
        r"\s*(?:[多幾]?\s*[億萬万千百](?:[0-9一二兩两三四五六七八九]+[千百]?)?|[kKwWmM](?![A-Za-z]))?[多幾]?")
_END = r"(?=$|[\s,，。.;；!！?？、)）])"
_AFTER = rf"\s*[元塊]?\s*(?:(?:{_LATIN})(?![A-Za-z])|{_SIGN}|{_WORD}|(?:美|歐|鎊|刀){_END})"
_BEFORE = rf"(?:(?<![A-Za-z])(?:{_LATIN})|{_SIGN}|{_WORD})\s*[:：$]?\s*"
# 「美金定存利息 3000」: the currency is named, the figure has no unit of its own.
_NAMED = rf"(?:{_WORD})(?:(?!薪)[^\s\d,，。;；!！?？\n]){{1,8}}\s*"
_TWD = r"(?:新?[臺台]幣|NTD?\$?)"
_NOT_TWD = rf"(?!\s*(?:[元塊億萬万千百多幾]|{_TWD})|[,，.]?[0-9０-９])"
_FOREIGN = re.compile(
    rf"\$?(?:{_BEFORE}{_NUM}|(?<![0-9０-９.,，]){_NUM}{_AFTER}|{_NAMED}{_NUM}{_NOT_TWD})(?:\s*(?:{_WORD}|元))?", re.I)
# 「US$1,500(約 48,000 元)」 and 「48,000 元(US$1,500)」 give the New Taiwan dollars as well.
_LINK = r"(?:[(（=≈]|大約|約|折合|換算|等於|也就是|合)+\s*"
_IN_TWD = rf"(?:{_TWD}\s*\$?\s*{_NUM}|{_NUM}\s*(?:[元塊]|{_TWD})(?!\s*{_WORD}))"
_GIVEN_AFTER = re.compile(rf"\s*[,，]?\s*{_LINK}{_IN_TWD}", re.I)
_GIVEN_BEFORE = re.compile(rf"(?:{_IN_TWD}|{_NUM})\s*[(（]\s*(?:大約|約|折合|等於)?\s*$", re.I)


def split(text: str) -> tuple[str, list[str]]:
    """(the text without its foreign amounts, those of them that do not also
    stand there in New Taiwan dollars)."""
    left = [m[0].strip() for m in _FOREIGN.finditer(text)
            if not (_GIVEN_AFTER.match(text, m.end()) or _GIVEN_BEFORE.search(text[:m.start()]))]
    return _FOREIGN.sub("", text), list(dict.fromkeys(left))
