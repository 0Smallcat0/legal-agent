"""Read a typed description of someone's situation into numbers. No model.

The page always shows back what was read (`Case.read`) and what was assumed
(`Case.assumed`) or skipped (`Case.unclear`), so a misread sentence is visible
instead of silently wrong, and the person corrects the sentence.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field, replace

from ..currency import split as split_currency
from .income import CHILD, PARENT, SELF, SIBLING, SPOUSE, Person
from .params import PROFESSIONS

DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "兩": 2, "两": 2}
UNIT = {"十": 10, "百": 100, "千": 1000, "仟": 1000}
_NUM = r"(?:\d+(?:\.\d+)?|[零〇一二兩两三四五六七八九十百千仟]+)"
AMOUNT = re.compile(
    rf"(?P<yi>{_NUM})億(?:(?P<yi_wan>{_NUM})[多幾]?萬)?"
    rf"|(?P<wan>{_NUM})[多幾]?萬(?P<tail>\d{{1,4}}(?!\d*[萬歲個年月])|[一二兩三四五六七八九]千?(?![個歲萬月年]))?"
    rf"|(?P<qian>\d+(?:\.\d+)?|[一二兩三四五六七八九])千(?=[元塊,\s]|$)"
    rf"|(?P<plain>\d{{4,}})(?!\s*年)"
)


def number(text: str) -> float:
    """「150」「1.5」「一百五十」「兩」 → a number."""
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    total, digit = 0, None
    for c in text:
        if c in UNIT:
            total += (1 if digit is None else digit) * UNIT[c]
            digit = None
        else:
            digit = DIGIT[c]
    return float(total + (digit or 0))


def amount_of(m: re.Match) -> int:
    if m["yi"]:
        return round(number(m["yi"]) * 1e8 + (number(m["yi_wan"]) * 1e4 if m["yi_wan"] else 0))
    if m["wan"]:
        value, tail = number(m["wan"]) * 1e4, m["tail"]
        if tail:
            if tail.isdigit() and len(tail) > 1:
                value += int(tail)
            else:                       # 「兩萬五」「1萬5」 = 25,000 / 15,000
                value += number(tail.rstrip("千")) * 1000
        return round(value)
    if m["qian"]:
        return round(number(m["qian"]) * 1000)
    return int(m["plain"])


PEOPLE = [      # longest first inside each pattern
    ("couple", r"我們夫妻|夫妻|夫婦|我們倆|兩夫妻|小倆口", "夫妻"),
    (SPOUSE, r"我?(?:太太|老婆|先生|老公|配偶|另一半|妻子|丈夫|女朋友|男朋友|女友|男友|未婚[妻夫])", "配偶"),
    ("pronoun", r"[她他](?!們)", ""),
    ("parents", r"(?:我)?(?:爸媽|父母|雙親)(?:親)?|(?:公婆|岳父母)", "父母"),
    (PARENT, r"岳父|公公", "岳父/公公"),
    (PARENT, r"岳母|婆婆", "岳母/婆婆"),
    (PARENT, r"爸爸|父親|老爸|我爸", "爸爸"),
    (PARENT, r"媽媽|母親|老媽|我媽", "媽媽"),
    (PARENT, r"阿公|爺爺|祖父|外公(?!司)", "阿公"),
    (PARENT, r"阿嬤|奶奶|祖母|外婆", "阿嬤"),
    (SIBLING, r"哥哥|大哥|我哥|二哥", "哥哥"),
    (SIBLING, r"弟弟|我弟", "弟弟"),
    (SIBLING, r"姊姊|姐姐|大姊|大姐|我姊|我姐", "姊姊"),
    (SIBLING, r"妹妹|我妹", "妹妹"),
    (CHILD, r"小孩|孩子|子女|兒女|兒子|女兒|小朋友|寶寶|老大|老二|老三", "小孩"),
    (SELF, r"我們?|本人|自己", "你"),
]

KEYS = [
    ("rent_subsidy", r"(?:租金|房租|租屋)補貼|租補"),
    ("gift", r"給(?:了)?我(?=\S{0,3}\d)|(?:贈與|匯給|轉給|送)(?:了)?我"),
    ("asset", r"存款(?!利息)|現金(?!股利)|土地(?:值|價值|現值)?|不動產|房產|股票(?:值|市值)|公告現值"),
    ("mortgage", r"(?:房貸|貸款)(?:的)?(?:年)?利息"),
    ("rent_in", r"出租(?:給|的)?|收租|租金收入|房租收入|租給(?:別人|房客)?|當房東|收(?:房客)?(?:房租|租金)"),
    ("rent", r"房租|月租|租金|租屋|租房(?:子)?|在外租|租(?:了)?(?:一間)?套房|賃屋"),
    ("dividends", r"股利|股息|配息|現金股利|ETF配息"),
    ("overseas", r"海外所得|國外所得|海外收入|境外所得|海外投資(?:獲利|收益)?|美股(?:獲利|賺)?|海外基金"),
    ("royalty", r"稿費|版稅|演講費|講師費|鐘點費"),
    ("fee", r"接案|外包|Youtuber|YouTuber|youtuber|網紅|業配|直播|freelance|Freelance|Fiverr|fiverr|執行業務(?:所得|收入)|自由(?:工作|接案)(?:者)?|案子|(?:設計|軟體|翻譯|攝影|剪輯|程式)案"),
    ("prize", r"(?:比賽|競賽|競技|得獎)(?:的)?(?:獎金|收入)?|獎金"),
    ("scholarship", r"獎學金|獎助學金"),
    ("interest", r"(?:存款|定存|銀行)?利息"),
    ("nhi", r"健保費?"),
    ("labour", r"勞保費?|國民年金|農保費?"),
    ("insurance", r"(?:人壽|商業|醫療|壽險)?保險費?|保費"),
    ("medical", r"醫藥費|醫療費|看病|住院費?|生產費用?|牙齒|植牙"),
    ("donation", r"捐款|捐贈|捐(?:了|給)?"),
    ("tuition", r"學費"),
    ("lump", r"(?:一次)?(?:領|請領)?(?:勞退|退休金|資遣費|退職金)"),
    ("gift", r"贈與|贈送|過戶給|轉給|匯給|送給|留給(?!我)|想給|給(?=(?:我|我的|[一二兩三四五\d]個)?(?:小孩|兒子|女兒|孩子|子女|孫子|孫女|媳婦|女婿|弟弟|妹妹|哥哥|姊姊))|頭期款"),
    ("estate", r"遺產|身後|留下(?:來)?(?:的)?|過世(?:後|時)?|財產(?:總共|共|約|有)?|身家|總資產"),
    ("spouse_assets", r"配偶名下|太太名下|先生名下"),
    ("sell", r"賣(?:掉|出|了|價)?(?:房子?|房屋|這間|那間)?|售價|成交價"),
    ("buy", r"買(?:進|入|的|來|價)?(?:房子?)?|購入|取得成本|當初"),
    ("rebuy", r"換(?:屋|房|買)|再買|重購|新家|新房子?"),
    ("sales", r"營業額|營收|月營收|銷售額|網拍|網路賣|開(?:小)?店|擺攤|賣東西|小生意|工作室(?:收入)?"),
    ("profit", r"淨利|獲利|利潤|盈餘|淨賺"),
    ("withheld", r"(?:被)?(?:預)?扣繳|預扣|先扣(?:了)?|被扣(?:了)?|扣了"),
    ("salary", r"年薪|月薪|薪水|薪資|底薪|本薪|薪|收入|年收(?!租)(?:入)?|月收(?!租)(?:入)?|打工|兼職|兼差|家教"),
    ("earn", r"賺(?:了|到)?"),
]

FLAGS = [
    ("disabled", r"身心障礙|身障|殘障"),
    ("care", r"長照|長期照顧|外籍看護|看護|失能|失智|巴氏量表|臥床|外勞|養老院|安養|護理之家|養護中心"),
    ("college", r"(?:讀|念|唸|上)?(?:大學|大一|大二|大三|大四|碩士|研究所|博士|碩班|博班|大專)(?:生)?"),
    ("preschool", r"幼稚園|幼兒園|托嬰|還沒上小學|學齡前|剛出生|新生兒|嬰兒"),
    ("school", r"國小|小學|國中|高中|高職|未成年"),
    ("jobless", r"沒(?:有)?(?:在)?(?:工作|收入)|沒上班|待業|無業|退休了?|家管|家庭主婦"),
    ("home", r"(?:有|買了|名下有)(?:一間|自己的)?(?:房子|自住|自用住宅|自宅)|自有住宅|自己的房子|繳房貸|房貸"),
    ("live_in", r"自住|住了|設籍|戶籍"),
    ("subsidy", r"租金補貼|租補|公益出租人"),
    ("manager", r"包租代管|代管|包租"),
    ("social", r"社會住宅|社宅"),
    ("marry", r"結婚|婚嫁|出嫁|娶|嫁"),
    ("services", r"勞務|服務|設計|教學|剪片|工作室|維修|美容"),
    ("goods", r"賣東西|網拍|商品|貨|擺攤|開(?:小)?店|賣衣服|蝦皮"),
    ("abroad", r"出國|(?:國外|海外)(?:念書|讀書|工作|留學)|留學|移民|長住國外"),
    ("foreign_client", r"(?:國外|海外|外國|美國|日本)(?:的)?(?:客戶|公司|案主|平台)|Fiverr|fiverr|Upwork|upwork"),
    ("foreign_prize", r"(?:國外|海外|外國|美國|日本|歐洲|韓國)[^,。;]{0,8}(?:比賽|競賽|獎金)"),
    ("renounce", r"拋棄繼承|拋棄"),
    ("inherited", r"繼承(?:來)?的|繼承|留給我的房"),
    ("allowance", r"孝親費|給爸媽(?:的)?生活費"),
    ("company", r"開公司|公司行號|有限公司|成立公司|設公司"),
    ("student", r"我是?(?:大學|碩士|博士|研究)?生|我(?:還)?(?:在)?(?:念|讀|唸)(?:書|大學|碩士|研究所|博士)|我是學生|學生"),
    ("couple_to_be", r"女朋友|男朋友|女友|男友|未婚[妻夫]"),
    ("pension", r"(?<!不)(?:已經|已|每個?月|都|有在|我有|我)(?:有|在)?(?:勞退)?自提"),
    ("unclaimed", r"沒(?:有)?(?:申報|報)(?:扶養)?"),
]

SCALE_MONTH = re.compile(r"月薪|月收|月租|每個?月|一個月|/月|月營收|每月|按月")
SCALE_YEAR = re.compile(r"年薪|年收|每年|一年|全年|/年|整年|年租")


@dataclass
class Case:
    year: int = 115
    people: list[Person] = field(default_factory=lambda: [Person("你")])
    siblings: list[Person] = field(default_factory=list)    # earn enough to file themselves
    folks: list[Person] = field(default_factory=list)       # a student's working parents
    rent: int = 0
    rent_subsidy: int = 0
    owns_home: bool = False
    mortgage: int = 0
    donation: int = 0
    withheld: int = 0
    overseas: int = 0
    fee: int = 0
    profession: str = "程式設計師"
    royalty: int = 0
    prize: int = 0
    scholarship: int = 0
    rent_in: int = 0            # per month
    gift: int = 0
    estate: int = 0
    spouse_assets: int = 0
    sell: int = 0
    buy: int = 0
    held_months: int = 0
    house_gain: int = 0
    rebuy: int = 0
    sales: int = 0              # per month
    profit: int = 0             # per year
    lump: int = 0
    service_years: int = 0
    dead: str = ""
    heir_spouse: bool = False
    heir_children: int = 0
    heir_parents: int = 0
    heir_disabled: int = 0
    receivers: int = 1
    givers: int = 1
    foreign: list[str] = field(default_factory=list)     # amounts in foreign money: nothing is computed
    blocked: str = ""           # an income this program has no rates for
    flags: set[str] = field(default_factory=set)
    read: list[tuple[str, str]] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)

    def me(self) -> Person:
        return self.people[0]

    def of(self, rel: str) -> list[Person]:
        return [p for p in self.people if p.rel == rel]


def money(n: int) -> str:
    return f"{n:,} 元"


def _tokens(text: str):
    """(start, end, kind, value) in reading order; overlapping hits: earliest, then longest."""
    hits = []
    for m in AMOUNT.finditer(text):
        hits.append((m.start(), m.end(), "amount", amount_of(m)))
    for m in re.finditer(rf"({_NUM})([幾多]?)\s*歲", text):
        hits.append((m.start(), m.end(), "age", int(number(m[1])) + (5 if m[2] else 0)))    # 「70幾歲」 = 75
    for m in re.finditer(rf"({_NUM})\s*(?:個|位|名)(?!月)", text):
        hits.append((m.start(), m.end(), "count", int(number(m[1]))))
    for m in re.finditer(rf"({_NUM})\s*年(?:半)?(?!薪|收|終|度|級|租)", text):
        n = number(m[1])
        if n < 80:
            hits.append((m.start(), m.end(), "years", n + (0.5 if m[0].endswith("半") else 0)))
    for m in re.finditer(rf"(?:年終|獎金)?\s*({_NUM})\s*個月", text):
        hits.append((m.start(), m.end(), "months", number(m[1])))
    for m in re.finditer(r"(20\d\d|1[01]\d)\s*年\s*(?:(\d{1,2})\s*月)?(?=[^,。;]{0,6}(?:買|購入|取得|繼承))", text):
        y = int(m[1]) + (1911 if int(m[1]) < 1000 else 0)
        now = dt.date.today()
        hits.append((m.start(), m.end(), "since", max(1, (now.year - y) * 12 + now.month - int(m[2] or 6))))
    for rel, pat, name in PEOPLE:
        hits += [(m.start(), m.end(), "person", (rel, name if rel != CHILD else "小孩")) for m in re.finditer(pat, text)]
    for key, pat in KEYS:
        hits += [(m.start(), m.end(), "key", key) for m in re.finditer(pat, text)]
    hits += [(m.start(), m.end(), "sep", None) for m in re.finditer(r"[,。;!?\n]", text)]
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    out, end = [], 0
    for h in hits:
        if h[0] >= end:
            out.append(h)
            end = h[1]
    return out


FIELD_LABEL = {
    "salary": "薪水(全年)", "dividends": "股利", "interest": "存款利息", "insurance": "保險費",
    "nhi": "健保費", "labour": "勞保費", "medical": "醫藥費", "rent": "付出的房租(全年)",
    "mortgage": "房貸利息", "donation": "捐款", "withheld": "已被預扣的稅", "overseas": "海外所得",
    "fee": "接案收入", "royalty": "稿費、講演費", "prize": "比賽獎金", "scholarship": "獎學金",
    "rent_in": "收到的房租(每月)", "gift": "想給出去的", "estate": "財產總額",
    "house_gain": "賣房子的獲利", "rent_subsidy": "領到的租金補貼(全年)",
    "spouse_assets": "配偶名下財產", "sell": "房子賣價", "buy": "房子買價", "rebuy": "新房子買價",
    "sales": "營業額(每月)", "profit": "一年淨賺", "lump": "退休金一次領", "tuition": "學費",
}
PERSON_FIELDS = {"salary": "salary", "dividends": "dividends", "interest": "interest",
                 "insurance": "insurance", "nhi": "health", "labour": "labour", "medical": "medical"}


def _normalise(text: str) -> str:
    text = text.replace("，", ",").replace("、", ",").replace("；", ";").replace("？", "?").replace("！", "!")
    text = text.replace("（", ",").replace("）", ",").replace("(", ",").replace(")", ",").replace("NT$", "").replace("$", "")
    text = text.translate(str.maketrans("０１２３４５６７８９．", "0123456789."))
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)         # 1,500,000
    # 「爸爸70媽媽68」: a bare two-digit number right after a person is an age
    text = re.sub(r"(爸|媽|公|婆|嬤|父|母|太太|先生|小孩|兒子|女兒)(\d{1,2})(?![\d.]|\s*[萬千百億年月歲個元塊%])", r"\1\2歲", text)
    # 「年薪 150 萬」 is one phrase; 「年薪100萬 房租2萬」 is two
    text = re.sub(r"(?<=[0-9])[ \t　]+(?=[^\x00-\x7f])|(?<=[^\x00-\x7f])[ \t　]+(?=[0-9])", "", text)
    text = re.sub(r"(?<=[^\x00-\x7f])[ \t　]+(?=[^\x00-\x7f])", ",", text)
    return re.sub(r"[ \t　]+", " ", text)


def parse(text: str, year: int = 115) -> Case:
    c = Case(year=year)
    text, c.foreign = split_currency(text or "")
    if c.foreign:
        return c
    t = _normalise(text)
    toks = _tokens(t)
    me = Person("你")
    people: list[dict] = [{"p": me, "aged": False}]
    current = [0]                       # indexes into `people` the next fact belongs to
    clause_person = False
    pending_ages: list[int] = []
    pending_count = 0
    last_key, clause_key, topic = None, None, None
    last_other: list[int] = []
    written: set[tuple[int, str]] = set()
    monthly_salary: dict[int, int] = {}

    def clause(i: int) -> str:
        a = max((x[1] for x in toks[:i] if x[2] == "sep"), default=0)
        b = min((x[0] for x in toks[i + 1:] if x[2] == "sep"), default=len(t))
        return t[a:b]

    def add(rel: str, name: str, n: int = 1, word: str = "") -> list[int]:
        same = [k for k, q in enumerate(people) if q["p"].rel == rel and q["p"].name.startswith(name)]
        words = {q.get("word") for q in people} - {None}
        if rel == CHILD and word in ("兒子", "女兒", "老大", "老二", "老三") and words and word not in words:
            same = []                   # 「讀高中的女兒跟讀大學的兒子」
        if rel in (SPOUSE, PARENT, SIBLING) and same:
            return same[:1]
        if rel == CHILD and same and not pending_ages and n <= len(same):
            return same
        new = []
        for _ in range(max(n - len(same), len(pending_ages) if rel == CHILD else 0)):
            people.append({"p": Person(name, rel, {PARENT: 65, CHILD: 10}.get(rel, 40)), "aged": False})
            if word in ("兒子", "女兒", "老大", "老二", "老三"):
                people[-1]["word"] = word
            new.append(len(people) - 1)
        for k, a in zip(new, list(pending_ages), strict=False):
            people[k]["p"] = replace(people[k]["p"], age=a)
            people[k]["aged"] = True
        pending_ages.clear()
        return [*same, *new] if rel == CHILD and n > 1 else new

    def set_age(value: int) -> bool:
        for k in current:
            if not people[k]["aged"]:
                people[k]["p"] = replace(people[k]["p"], age=value)
                people[k]["aged"] = True
                return True
        if people[current[0]]["p"].rel == CHILD:
            current.extend(add(CHILD, "小孩"))
            if not people[current[-1]]["aged"]:
                people[current[-1]]["p"] = replace(people[current[-1]]["p"], age=value)
                people[current[-1]]["aged"] = True
            else:
                people.append({"p": Person("小孩", CHILD, value), "aged": True})
                current.append(len(people) - 1)
            return True
        return False

    for i, (start, end, kind, value) in enumerate(toks):
        if kind == "sep":
            topic = clause_key or topic     # 「我是自由工作者,一年 120 萬」
            clause_key, clause_person = None, False
        elif kind == "count":
            nxt = next((x for x in toks[i + 1:i + 4] if x[2] in ("person", "sep")), None)
            pending_count = value if nxt and nxt[2] == "person" else 0
            if not pending_count and people[current[0]]["p"].rel == CHILD:
                want = value - len([1 for q in people if q["p"].rel == CHILD])
                for _ in range(max(0, min(want, 8))):
                    people.append({"p": Person("小孩", CHILD, 10), "aged": False})
                    current.append(len(people) - 1)
        elif kind == "person":
            rel, name = value
            # 「給小孩」 after a gift word names the receiver, not whose income follows
            if rel == "parents":
                current = add(PARENT, "爸爸") + add(PARENT, "媽媽")
            else:
                before = current
                if rel == "pronoun":
                    current = last_other or current
                elif rel == SELF:
                    current = [0]
                elif rel == "couple":
                    current = [0, *add(SPOUSE, "配偶")]
                else:
                    current = add(rel, name, pending_count or 1, t[start:end])
                prev = toks[i - 1] if i else None
                if prev and prev[2] == "person" and (re.fullmatch(r"\s*[和跟與及]\s*", t[prev[1]:start])
                                                     or (prev[1] == start and prev[3][0] == rel == PARENT)):    # 阿公阿嬤
                    current = [*before, *(k for k in current if k not in before)]
            pending_count = 0
            clause_person = True
            if current != [0]:
                last_other = [k for k in current if k]
        elif kind == "age":
            gap = t[max(0, start - 4):start]
            prev = toks[i - 1] if i else None
            touching = prev and prev[2] == "person" and re.fullmatch(r"[^,。]{0,3}", t[prev[1]:start]) and not re.search(r"有|個", gap)
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            before_child = nxt and nxt[2] in ("person", "age") and not re.search(r"[,。]", t[end:nxt[0]])
            after = re.match(r"\s*(?:的|跟|和|與|,)?\s*(?:\S{0,4}歲)?\s*(?:的)?\s*(?:小孩|孩子|兒子|女兒|寶寶)", t[end:])
            if touching or not (before_child or after) or (people[current[0]]["p"].rel not in (SELF,) and not after):
                if "都" in gap and len(current) > 1:       # 「阿公阿嬤都八十幾歲」
                    for k in current:
                        people[k]["p"], people[k]["aged"] = replace(people[k]["p"], age=value), True
                elif not set_age(value):
                    pending_ages.append(value)
            else:
                pending_ages.append(value)
        elif kind == "key":
            if value == "salary" and t[start:end] in ("收入", "年收入", "年收", "月收入") and clause_key in ("fee", "royalty", "prize", "overseas", "rent_in", "sales"):
                continue                # 「接案收入」
            if value == "earn":         # 「賺」 says nothing by itself: 接案賺, 賣房賺, 開店賺
                if clause_key in ("fee", "royalty", "prize", "overseas", "salary", "profit"):
                    continue
                if clause_key == "sell" or topic == "sell" or re.search(r"賣(?:掉|了)?房", clause(i)):
                    value = "house_gain"
                else:
                    value = "profit" if re.search(r"公司|行號|店|網拍|擺攤|生意|營業額|賣東西|工作室", t) else "salary"
            clause_key = value
        elif kind == "since":
            c.held_months = value
        elif kind == "years":
            around = t[max(0, start - 8):end + 8]
            if re.search(r"年資|做了|服務|工作了", around):
                c.service_years = int(value)
            elif re.search(r"賣|售|房地合一", t) and re.search(r"買|持有|住了|前|房|繼承", around):
                c.held_months = c.held_months or round(value * 12)
        elif kind == "months":
            if "年終" in t[max(0, start - 3):end] or "獎金" in t[start:end]:
                for k in current:
                    if k in monthly_salary:
                        people[k]["p"] = replace(people[k]["p"], salary=round(monthly_salary[k] * (12 + value)))
        elif kind == "amount":
            ahead = None
            for x in toks[i + 1:]:
                if x[2] in ("sep", "amount", "person"):
                    break
                if x[2] == "key":
                    ahead = x[3]
                    break
            key = clause_key or ahead or (topic if not clause_person else None) or (last_key if clause_person or last_key in ("salary",) else None) or last_key
            if clause_key and ahead and toks[i - 1][2] == "amount":
                key = ahead
            if key is None:
                key = "salary" if re.search(r"賺|領|薪|收", clause(i)) else None
            if key is None:
                c.unclear.append(t[max(0, start - 8):end + 4].strip(" ,。"))
                continue
            near = clause(i)
            if key in ("profit", "salary") and re.search(r"美股|海外|國外|美國|香港", near) and re.search(r"股|投資|基金|ETF|債", near):
                key = "overseas"
            pos = near.find(t[start:end])
            left = near[:pos][-8:] if pos >= 0 else ""
            right = near[pos + (end - start):][:4] if pos >= 0 else ""
            month = bool(SCALE_MONTH.search(left)) or right.startswith(("/月", "一個月", "每月", "元/月"))
            yearly = bool(SCALE_YEAR.search(left)) or right.startswith(("/年", "一年", "每年"))
            if key == "salary" and not month and not yearly and value <= 200_000:
                month = True
                c.assumed.append(f"「{t[start:end]}」當成月薪")
            if key in ("rent", "rent_subsidy") and not month and not yearly and value <= 60_000:
                month = True
                c.assumed.append(f"「{t[start:end]}」當成每月")
            if key in ("rent_in", "sales"):
                value = value // 12 if yearly or (not month and value > 1_000_000 and key == "rent_in") else value
            elif month:
                if key == "salary":
                    for k in current:
                        monthly_salary[k] = value
                value *= 12
            if key in PERSON_FIELDS:
                targets = current
                if people[current[0]]["p"].rel == CHILD and not clause_person:
                    # 「兩個小孩3歲和5歲，年薪都是100萬」 is about the parents
                    targets = [0, *(k for k, q in enumerate(people) if q["p"].rel == SPOUSE)]
                each = re.search(r"[各都]|每人|分別", near)
                if "每人" in near:
                    targets = range(len(people))
                elif len(targets) > 1 and not each:
                    if key == "salary" and "couple" in near_people(near):
                        value //= 2
                        c.assumed.append("夫妻合計的薪水先當成一人一半")
                    else:
                        targets = targets[:1]
                again = all((k, key) in written for k in targets)
                if again and key == "salary" and re.search(r"兼職|兼差|家教|打工|副業|第二份", t):
                    value += people[targets[0]]["p"].salary
                elif again and key == "salary":       # 「今年 180 萬,明年 80 萬」
                    c.unclear.append(f"「{near.strip()}」(薪水寫了兩次,只用第一個)")
                    clause_key = None
                    continue
                written |= {(k, key) for k in targets}
                for k in targets:
                    people[k]["p"] = replace(people[k]["p"], **{PERSON_FIELDS[key]: value})
            elif key == "asset":
                if re.search(r"賣", t) and re.search(r"繼承|留給我|贈與", t):
                    c.buy = value           # §14-4: an inherited home costs its assessed value
                elif re.search(r"過世|去世|往生|遺產|財產|身故|走了|不在了", t):
                    c.estate += value
                elif re.search(r"過戶|贈與|送給|給(?:我|兒子|女兒|小孩|孩子)", t):
                    c.gift += value
                else:
                    c.unclear.append(t[max(0, start - 8):end].strip(" ,。"))
            elif key == "tuition":
                for k in current:
                    if people[k]["p"].rel == CHILD:
                        people[k]["p"] = replace(people[k]["p"], college=True)
            else:
                setattr(c, key, value)
            last_key, clause_key, topic = key, None, None

    pair = [q for q in people if q["p"].name in ("爸爸", "媽媽")]
    if len(pair) == 2 and re.search(PEOPLE[2][1], t) and pair[0]["aged"] != pair[1]["aged"]:
        both = max(pair, key=lambda q: q["aged"])["p"].age       # 「爸媽都70幾歲」
        for q in pair:
            q["p"], q["aged"] = replace(q["p"], age=both), True

    if pending_ages:                    # ages with nobody attached
        c.unclear += [f"{a} 歲是誰" for a in pending_ages]

    # Flags belong to the person named last before them, or to the case as a whole.
    for flag, pat in FLAGS:
        for m in re.finditer(pat, t):
            c.flags.add(flag)
            if flag in ("disabled", "care", "college", "preschool", "school", "jobless"):
                k = _whose(t, m, people)
                if flag == "care" and k == 0 and re.search(r"我們|跟我|和我|請", t[max(0, m.start() - 12):m.start()]):
                    k = next((j for j, q in enumerate(people) if q["p"].rel == PARENT), k)    # 「外婆跟我們住,請外勞」
                if k is None:
                    continue
                p, aged = people[k]["p"], people[k]["aged"]
                if flag == "disabled":
                    p = replace(p, disabled=True)
                elif flag == "care":
                    p = replace(p, care=True)
                    if m[0] == "外勞":
                        c.assumed.append(f"{p.name}請的外勞是有聘僱許可的家庭看護工")
                    elif m[0] in ("養老院", "安養", "護理之家", "養護中心"):
                        c.assumed.append(f"{p.name}住的是立案機構,今年住滿 90 天")
                elif flag == "college" and p.rel in (CHILD, SIBLING):
                    p = replace(p, college=True, age=p.age if aged else 20)
                elif flag == "preschool" and p.rel == CHILD and not aged:
                    p = replace(p, age=0 if "生" in m[0] or "嬰" in m[0] else 4)
                    people[k]["aged"] = True
                elif flag == "school" and p.rel == CHILD and not aged:
                    p = replace(p, age={"高": 16, "國中"[0]: 13}.get(m[0][0], 10))
                elif flag == "jobless" and p.rel == PARENT and not aged:
                    p = replace(p, age=65)
                people[k]["p"] = p
    named = [n for n in PROFESSIONS if n in t or (n == "著作人" and re.search(r"作家|寫作|寫書", t))]
    if named:
        c.profession = named[-1]
    if re.search(r"牙醫|中醫|醫師|醫生|診所|藥局|藥師", t) and "看診" not in t:
        c.blocked = "診所、藥局的收入有自己的費用標準(健保和自費分開算),這裡還沒收錄,算不出來"
    if re.search(r"寫程式|工程師|軟體|網站|app|App|自動化|爬蟲", t):
        c.profession = "程式設計師"
    elif c.fee and not named:
        c.assumed.append("接案的費用率先用 20%(程式設計師、美術工藝都是這個數字),別的職業不同")

    if c.prize and "foreign_prize" in c.flags:
        c.assumed.append("比賽先當成是在台灣參加的,獎金算國內所得(所得稅法第 8 條);在國外參加的不能照這樣算")

    _settle(c, people, t)
    return c


def near_people(text: str) -> set[str]:
    return {rel for rel, pat, _ in PEOPLE if re.search(pat, text)}


def _whose(t: str, m: re.Match, people: list[dict]) -> int | None:
    """Index of the person a flag describes: the nearest name, before or right after."""
    best, where = None, -1
    for k, q in enumerate(people):
        for rel, pat, name in PEOPLE:
            hit = rel == q["p"].rel and (rel in (SPOUSE, SELF, CHILD) or name == q["p"].name)
            hit = hit or (rel == "parents" and q["p"].rel == PARENT and q["p"].name in ("爸爸", "媽媽"))
            if not hit:
                continue
            for n in re.finditer(pat, t):
                if n.start() <= m.start() and n.end() > where and not re.search(r"[。;\n]", t[n.end():m.start()]):
                    best, where = k, n.end()
                elif m.end() <= n.start() <= m.end() + 3 and rel != SELF and "," not in t[m.end():n.start()]:
                    return k            # 「失能的媽媽」「念大學的兒子」
    return best


def _settle(c: Case, people: list[dict], t: str) -> None:
    kids = [q for q in people if q["p"].rel == CHILD]
    dead = re.search(r"(爸爸|父親|老爸|媽媽|母親|老媽|先生|老公|太太|老婆|配偶|阿公|阿嬤)[^,。;]{0,6}(?:過世|去世|往生|走了|死亡|身故)", t)
    if c.estate:
        # Whose heirs: a named person who died, otherwise the writer's own.
        gone = next((n for rel, pat, n in PEOPLE if dead and re.fullmatch(pat, dead[1])), None)
        c.dead = gone or "你"
        if gone in ("爸爸", "媽媽"):
            other = "媽媽" if gone == "爸爸" else "爸爸"
            c.heir_spouse = any(q["p"].name == other for q in people)
            c.heir_children = len(kids) or 1 + sum(q["p"].rel == SIBLING for q in people)
        elif gone == "配偶":
            c.heir_spouse, c.heir_children = True, len(kids)
        elif gone in ("阿公", "阿嬤"):
            c.heir_spouse = any(q["p"].name in ("阿公", "阿嬤") and q["p"].name != gone for q in people)
            c.heir_children = sum(q["p"].name in ("爸爸", "媽媽") for q in people) + len(set(re.findall(r"姑姑|叔叔|伯伯|阿伯|阿姨|舅舅", t)))
            people[:] = [q for q in people if q["p"].rel != PARENT]
        else:
            c.heir_spouse = bool(c.spouse_assets) or any(q["p"].rel == SPOUSE for q in people)
            c.heir_children = len(kids)
            c.heir_parents = sum(q["p"].rel == PARENT for q in people)
        c.heir_disabled = sum(q["p"].disabled for q in people if q["p"].name != gone)
        m = re.search(rf"({_NUM})\s*個?(?:兄弟姊妹|兄弟|手足)", t)
        if m and not kids:
            c.heir_children = int(number(m[1]))
        people[:] = [q for q in people if q["p"].name != gone and (gone not in ("爸爸", "媽媽") or q["p"].rel != CHILD)]
    c.receivers = max(1, len(kids))
    c.givers = 2 if any(q["p"].rel == SPOUSE for q in people) or re.search(r"我們|爸媽|父母", t) else 1
    if c.gift or c.estate or "marry" in c.flags:
        # A child named only as the receiver is a grown-up, not a dependant.
        people[:] = [q for q in people if q["p"].rel != CHILD or q["aged"] or q["p"].college or q["p"].age != 10]
    out = [q["p"] for q in people]
    names: dict[str, int] = {}
    kids = [p for p in out if p.rel == CHILD]
    for i, p in enumerate(out):
        if p.rel == CHILD and len(kids) > 1:
            names["n"] = names.get("n", 0) + 1
            out[i] = replace(p, name=f"小孩{'一二三四五六七八九'[min(names['n'], 9) - 1]}")
    # A brother or sister with a salary files alone and may claim a parent.
    c.siblings = [p for p in out if p.rel == SIBLING and p.salary > 0 and not p.college]
    c.people = [p for p in out if not (p.rel == SIBLING and not p.college)]
    if "student" in c.flags:
        c.folks = [q["p"] for q in people if q["p"].rel == PARENT and q["p"].salary and not (q["aged"] and q["p"].age >= 60)]
        c.people = [p for p in c.people if p not in c.folks]
        if c.folks and not (c.people[0].salary or c.fee or c.prize or c.royalty or c.profit):
            # The student earns nothing: the return to look at is the parents'.
            heads = [replace(p, rel=r, age=50) for p, r in zip(c.folks, (SELF, SPOUSE), strict=False)]
            child = replace(c.people[0], rel=CHILD, age=20 if c.people[0].age == 40 else c.people[0].age, college=True)
            c.people, c.folks = [*heads, child, *c.people[1:]], []
            c.flags.discard("student")
    c.people.sort(key=lambda p: {SELF: 0, SPOUSE: 1, CHILD: 2, PARENT: 3}.get(p.rel, 4))
    if c.gift and re.search(r"給(?:了)?我|(?:贈與|匯給|轉給|送)(?:了)?我", t):
        c.people = [p for p in c.people if p.rel != PARENT]     # the giver, not a dependant
    c.people = [p for p in c.people if not (p.rel == PARENT and re.search(r"繼承(?:了)?" + p.name, t))]
    if c.estate and not any(p.salary or p.dividends for p in c.people):
        c.people = [p for p in c.people if p.rel not in (PARENT, SPOUSE)]      # heirs here, not dependants
    if "home" in c.flags or c.mortgage:
        c.owns_home = True
    for q in people:
        p = q["p"]
        if p.rel == PARENT and p not in c.people:
            continue
        if p.rel in (CHILD, PARENT) and not q["aged"] and p not in c.folks:
            c.assumed.append(f"{p.name}沒寫年紀,先當 {p.age} 歲")
    describe(c)


def describe(c: Case) -> None:
    """What the reader is shown as 「我讀到的」."""
    rows = []
    for p in [*c.people, *c.siblings, *c.folks]:
        bits = []
        if (p.rel in (CHILD, PARENT) or p.age != 40) and p not in c.folks:
            bits.append(f"{p.age} 歲")
        for f, label in (("salary", "年薪"), ("dividends", "股利"), ("interest", "利息"), ("other", "其他所得"),
                         ("insurance", "保險費"), ("health", "健保費"), ("labour", "勞保費"), ("medical", "醫藥費")):
            if getattr(p, f):
                bits.append(f"{label} {getattr(p, f):,}")
        bits += [w for f, w in (("care", "需要長期照顧"), ("disabled", "身心障礙"), ("college", "讀大專以上")) if getattr(p, f)]
        if bits:
            rows.append((p.name, "、".join(bits)))
    for key in ("rent", "rent_subsidy", "mortgage", "donation", "withheld", "overseas", "fee", "royalty", "prize", "scholarship",
                "rent_in", "gift", "estate", "spouse_assets", "sell", "buy", "rebuy", "house_gain", "sales", "profit", "lump"):
        if getattr(c, key):
            rows.append((FIELD_LABEL[key], money(getattr(c, key))))
    if c.held_months:
        rows.append(("房子持有", f"{c.held_months // 12} 年" + (f" {c.held_months % 12} 個月" if c.held_months % 12 else "")))
    if c.service_years:
        rows.append(("年資", f"{c.service_years} 年"))
    if c.owns_home:
        rows.append(("名下有房子", "是"))
    if c.estate:
        heirs = (["配偶"] if c.heir_spouse else []) + ([f"子女 {c.heir_children} 人"] if c.heir_children else [])
        heirs += [f"父母 {c.heir_parents} 人"] if c.heir_parents else []
        rows.append((f"{c.dead}的繼承人", "、".join(heirs) or "沒讀到"))
    c.read = rows
