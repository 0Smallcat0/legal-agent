"""Amounts of foreign money in what someone typed.

Every amount here is computed in New Taiwan dollars and there is no exchange
rate in the program, so 「US$1,500」 must stop the computation, not become
1,500 元. Read before anything strips a 「$」 or a comma.
"""
from __future__ import annotations

import re

_LATIN = (r"US\$|USD[TC]?|U\.S\.(?:\$|D\.?)|HK\$|HKD|JP¥|JPY|yens?|euros?|pounds?|won|bucks|EUR|GBP|RMB|CNY|CN¥|KRW|AUD|AU\$|A\$|CAD|CA\$|C\$|SGD|S\$|NZD|NZ\$|CHF|THB"
          r"|VND|MYR|IDR|INR|SEK|BTC|ETH|(?:U\.?S\.? ?|HK ?|[A-Z][a-z]+ )?dollars?")
_AFTER_ONLY = r"(?:U\.S\.|US|HK)"          # 「1500 US」; before a figure it may be anything
_SIGN = r"[€£￡¥￥₩฿₫₱₹]"
_WORD = (r"美[元圓金刀鈔]|鎂|港[幣元紙]|日[圓元幣円]|円|[歐欧]元|英鎊|人民[幣币]|韓[元圜幣]|澳[幣元]|加幣(?!別)|加元(?![大月旦])|加拿大幣|新加坡[幣元]|新幣|新元|坡幣"
         r"|紐幣|瑞士法郎|瑞郎|泰[銖幣]|越南盾|越盾|馬幣|令吉|印尼盾|(?:菲律賓|墨西哥)?披索|盧比|泰達幣|比特幣|以太幣|外幣")
_NUM = (r"(?:[0-9０-９](?:[0-9０-９,，]*[0-9０-９])?(?:[.．][0-9０-９]+)?|[零〇一二兩两三四五六七八九十百千仟壹貳參肆伍陸柒捌玖拾佰]+)"
        r"\s*(?:[多幾]?\s*[億萬万千百](?:[0-9一二兩两三四五六七八九]+[千百]?)?|[kKwWmM](?![A-Za-z])|(?:million|billion)(?![A-Za-z]))?[多幾]?")
_END = r"(?=$|[\s,，。.;；!！?？、)）])"
_CUR = rf"(?:(?:{_LATIN}|{_AFTER_ONLY})(?![A-Za-z])|{_SIGN}|{_WORD})"
_AFTER = (rf"\s*[元塊块]?\s*(?:in\s+|[/-]\s*)?(?:{_CUR}|(?:美|歐|鎊|刀){_END}|[(（]\s*{_CUR}\s*[)）]"
          # 「1500,美金」 「1500,單位是美元」, but not 「3000 萬,美金存款另計」
          rf"|[,，、]\s*(?:(?:單位|幣別)\s*(?:是|為|[:：])?\s*)?(?:(?:{_LATIN})(?![A-Za-z])|{_SIGN}|{_WORD})(?=\s*(?:$|[。;；!！?？)）,，])|\s+(?![\d$])))")
_ABOUT = r"(?:大概|大約|約|總共|共|將近|接近|近|差不多|至少|[,，]?\s*金額)"
_BEFORE = rf"(?:(?<![A-Za-z])(?:{_LATIN}|US(?=\s?\d)|RM(?=\s?\d))|{_SIGN}|{_WORD})\s*[:：$]?\s*(?:{_ABOUT}\s*(?:是|為|有)?\s*)?"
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


# 「接案收入 300000,客戶付的是美金」: every figure is meant, unless New Taiwan dollars stand there too
_PAID_IN = re.compile(rf"(?:付|收|領|拿|計價|計算|幣別|單位)\S{{0,4}}?(?:是|用|為)\s*(?:(?:{_LATIN})(?![A-Za-z])|{_WORD})(?=\s*(?:$|[。.;；!！?？)）,，]))"
                      rf"|(?:用|以)\s*(?:{_WORD})\s*(?:計價|付款|支付|給付|付)", re.I)
_WIDE = {n: n - 0xFEE0 for r in ((0xFF10, 0xFF1A), (0xFF21, 0xFF3B), (0xFF41, 0xFF5B)) for n in range(*r)} | {0xFF04: "$"}


def split(text: str) -> tuple[str, list[str]]:
    """(the text without its foreign amounts, those of them that do not also
    stand there in New Taiwan dollars)."""
    text = text.translate(_WIDE)        # 「ＵＳＤ１５００」
    left = [m[0].strip() for m in _FOREIGN.finditer(text)
            if not (_GIVEN_AFTER.match(text, m.end()) or _GIVEN_BEFORE.search(text[:m.start()]))]
    if not left and (paid := _PAID_IN.search(text)) and not re.search(_TWD, text, re.I):
        left = [paid[0]]
    return _FOREIGN.sub("", text), list(dict.fromkeys(left))
