"""Deterministic compiler from the desk's spoken English to compiled rules (Rule Language §1.7).

Design rule: the parser only succeeds when it is sure. Any phrase it cannot link to exactly one
keyword, any ambiguous grouping, raises ParseFail so the caller can fall back to the LLM.
In lenient mode, an unlinkable leaf becomes a fact outside the keyword table (always missing),
which is what the spec mandates for things the table does not define.
"""
from __future__ import annotations

import json
import re
import unicodedata

from .features import FEATURES

UNDEFINED = "x.undefined"  # any name outside the keyword table reads as missing


class ParseFail(Exception):
    pass


REASONS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
}

# Published enum values that may appear unquoted ------------------------------------------
ENUM_WORDS = {
    # rails
    "npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL",
    # segments
    "student": "STUDENT", "students": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
    "elderly": "ELDERLY", "expat_family": "EXPAT_FAMILY", "expat family": "EXPAT_FAMILY",
    "expat families": "EXPAT_FAMILY", "general": "GENERAL",
    # entry modes
    "online": "ONLINE", "pos": "POS",
    # verdicts
    "fraud": "FRAUD", "legit": "LEGIT",
    # age bands
    "18-25": "18-25", "26-35": "26-35", "36-45": "36-45", "46-59": "46-59", "60+": "60+",
}
EVENT_TYPE_WORDS = {
    "transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT", "mfs cashout": "MFS_CASHOUT",
    "cash-out": "MFS_CASHOUT", "card payment": "CARD_TXN", "bill payment": "BILL_PAY",
    "login": "LOGIN", "sim swap": "SIM_SWAP", "device change": "DEVICE_CHANGE",
    "password reset": "PASSWORD_RESET", "beneficiary add": "BENEFICIARY_ADD",
    "salary credit": "SALARY_CREDIT", "incoming remittance": "REMITTANCE_IN",
}
_ENUM_ALT = "|".join(sorted((re.escape(k) for k in ENUM_WORDS), key=len, reverse=True))
NUM = r"(?<![\w\-])-?\d+(?![\w+\-])"
ITEM = rf"(?:qtok\d+|{NUM}|true|false|null|(?<![\w-])(?:{_ENUM_ALT})(?![\w+-]))"
VAL = rf"(?:the number\s+|the string\s+|the value\s+)?({ITEM})"


class Ctx:
    def __init__(self):
        self.quotes: list[str] = []
        self.parens: list[str] = []
        self.lists: list[list[str]] = []


# ----------------------------------------------------------------------------- preprocessing
def _preprocess(text: str, ctx: Ctx) -> str:
    t = unicodedata.normalize("NFC", text)
    t = (t.replace("“", '"').replace("”", '"').replace("‘", "'")
         .replace("’", "'").replace("—", " - ").replace("–", "-"))

    def q(m):
        ctx.quotes.append(m.group(1))
        return f" qtok{len(ctx.quotes) - 1} "
    t = re.sub(r'"([^"]*)"', q, t)
    if '"' in t:
        raise ParseFail("unbalanced quotes")
    t = t.lower()
    t = re.sub(r"\bdo not\b", "don't", t)
    t = re.sub(r"\bit's\b", "it is", t)
    t = re.sub(r"\bor more\b", " ormore ", t)
    t = re.sub(r"\bor fewer\b|\bor less\b", " orless ", t)
    t = re.sub(r"\bor null\b", " ornull ", t)
    # whether the current event counts: turn into tokens so surrounding commas don't split lists
    obj = r"(?:this|the\s+current)\s+(?:one|event|payment|transaction|transfer|cash-?out|login)"
    t = re.sub(rf",?\s*\b(?:not\s+counting|excluding|without\s+counting|leaving\s+out)\s+{obj}(?:\s+(?:itself|too))?\b\s*,?", " exctok ", t)
    t = re.sub(rf",?\s*\b(?:including|counting|plus|together\s+with|up\s+to\s+and\s+including)\s+{obj}(?:\s+(?:too|itself|as\s+well))?\b\s*,?", " inctok ", t)
    t = re.sub(rf",?\s*\b{obj}\s+(?:included|counts\s+too|also\s+counts|counted\s+too)\b\s*,?", " inctok ", t)

    def p(m):
        ctx.parens.append(m.group(1))
        return f" ptok{len(ctx.parens) - 1} "
    t = re.sub(r"\(([^()]*)\)", p, t)

    # empty lists / empty groups
    t = re.sub(r"\b(one of|none of|any of)\s+(?:an|the)\s+empty\s+list(?:\s+of\s+[a-z]+)?(?:\s*,?\s*which\s+is\s+(?:never|always)\s+true)?",
               lambda m: f"{m.group(1)} {_add_list(ctx, [])}", t)
    t = re.sub(r"\ball\s+of\s+an\s+empty\s+(?:list|group)\s+of\s+conditions[a-z ]*?(?:,\s*which\s+is\s+always\s+true)",
               " etokall ", t)
    t = re.sub(r"\bany\s+(?:one\s+)?of\s+an\s+empty\s+(?:list|group)\s+of\s+conditions[a-z ]*?(?:,\s*which\s+is\s+never\s+true)",
               " etokany ", t)

    # value lists after one of / none of / any of
    trig = r"\b(one of|none of|any of)(?:\s+(?:these|the following|the values|the words|the strings|this list|the list))?(?:\s*,?\s*ignoring\s+case)?\s*:?\s*"
    sep = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)"
    list_re = re.compile(trig + rf"({ITEM}(?:{sep}{ITEM})*)")

    def lst(m):
        items = re.findall(ITEM, m.group(2))
        return f"{m.group(1)} {_add_list(ctx, items)} "
    t = list_re.sub(lst, t)
    t = re.sub(r"\s+", " ", t).strip()
    ctx.parens = [re.sub(r"\s+", " ", x.lower()) for x in ctx.parens]
    return t


def _add_list(ctx: Ctx, items):
    ctx.lists.append(items)
    return f"ltok{len(ctx.lists) - 1}"


def _value(tok: str, ctx: Ctx):
    tok = tok.strip()
    m = re.fullmatch(r"qtok(\d+)", tok)
    if m:
        return ctx.quotes[int(m.group(1))]
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    if tok in ("true", "false"):
        return tok == "true"
    if tok == "null":
        return None
    if tok in ENUM_WORDS:
        return ENUM_WORDS[tok]
    raise ParseFail(f"bad value {tok}")


def _list_value(tok: str, ctx: Ctx):
    m = re.fullmatch(r"ltok(\d+)", tok.strip())
    if m:
        return [_value(x, ctx) for x in ctx.lists[int(m.group(1))]]
    return [_value(tok, ctx)]


# ----------------------------------------------------------------------------- outcome
def _extract_outcome(t: str):
    stop_pats = [
        (r"(?:,\s*)?(?:\band\s+)?(?:then\s+)?don't\s+(?:check|evaluate|look\s+at)\s+any\s+(?:further|more|other)\s+rules?", True),
        (r"(?:,\s*)?(?:\band\s+)?(?:then\s+)?keep\s+checking\s+the\s+rest(?:\s+of\s+the\s+rules)?", False),
    ]
    stop = None
    for pat, val in stop_pats:
        ms = list(re.finditer(pat, t))
        if ms:
            if stop is not None or len(ms) > 1:
                raise ParseFail("stop said twice")
            stop = val
            t = re.sub(pat, " , ", t)
    if stop is None:
        raise ParseFail("stop not said")

    freeze = False
    fpat = r"(?:,\s*)?(?:\band\s+)?(?:also\s+)?freez(?:e|ing)\s+(?:the|their|this|that|its|the\s+customer's|the\s+source)\s+account"
    if re.search(fpat, t):
        freeze = True
        t = re.sub(fpat, " , ", t)

    rpat = r"\bas\s+(?:an?\s+)?(account takeover|mule activity|social engineering scam|card testing|dormant reactivation)\b|\bwith\s+no\s+fraud\s+reason\b"
    rms = list(re.finditer(rpat, t))
    if len(rms) != 1:
        raise ParseFail("reason not said exactly once")
    rm = rms[0]
    reason = REASONS[rm.group(1)] if rm.group(1) else "NONE"

    dpat = r"\b(approve|hold|decline)\b(?:\s+(?:it|this|that|the\s+(?:payment|transaction|event|request|transfer)))?(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+(?:review|look\s+at))?)?"
    dms = list(re.finditer(dpat, t))
    if not dms:
        raise ParseFail("decision not said")
    dm = min(dms, key=lambda m: abs(m.start() - rm.start()))
    decision = dm.group(1).upper()
    if freeze and decision != "DECLINE":
        raise ParseFail("freeze on a non-decline rule")

    spans = sorted([(dm.start(), dm.end()), (rm.start(), rm.end())])
    if spans[0][1] > spans[1][0]:
        raise ParseFail("overlap")
    t = t[:spans[0][0]] + " , " + t[spans[0][1]:spans[1][0]] + " , " + t[spans[1][1]:]
    return t, decision, reason, freeze, stop


_GLUE_EDGE = re.compile(
    r"^(?:[\s,.;:\-]+|and\b|then\b|if\b|when\b|whenever\b|where\b|so\b|in\s+case\b|provided\s+that\b|but\s+only\b|only\b)+|"
    r"(?:[\s,.;:\-]+|and\b|then\b|in\s+that\s+case\b|if\s+so\b)+$")


def _strip_glue(t: str) -> str:
    t = re.sub(r"\b(?:once|after|when|if)\s+(?:that|this|it|the\s+rule|this\s+rule)\s+(?:matches|has\s+matched|applies|is\s+true)\b", " , ", t)
    t = re.sub(r"\b(?:in\s+that\s+case|if\s+so|in\s+which\s+case)\b", " , ", t)
    t = re.sub(r"\s+", " ", t)
    prev = None
    while prev != t:
        prev = t
        t = _GLUE_EDGE.sub("", t).strip()
    t = re.sub(r"\s*,\s*(?:,\s*)+", ", ", t)     # collapse leftover comma runs
    t = re.sub(r"\s+and\s*,\s*", ", and ", t)
    return t.strip()


# ----------------------------------------------------------------------------- structure
SEP = {
    "and": re.compile(r"\s*;\s*(?:and\s+)?|\s*,\s*and\s+|\s*,\s*plus\s+|\s+and\s+also\s+|\s+and\s+|\s*,\s*(?!and\b|or\b)"),
    "or": re.compile(r"\s*;\s*(?:or\s+)?|\s*,\s*or\s+|\s+or\s+|\s*,\s*(?!and\b|or\b)"),
}
_FILLER = re.compile(
    r"^(?:on\s+top\s+of\s+(?:all\s+)?(?:both\s+)?(?:of\s+)?(?:those|that|these|this|them|it)(?:\s+two|\s+three)?|"
    r"in\s+addition(?:\s+to\s+(?:that|those|both))?|additionally|also|as\s+well\s+as|besides\s+that|and\s+also|on\s+top)\b[\s,]*")
_NUMWORD = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}


def _clean(s: str) -> str:
    s = s.strip(" ,.;:")
    prev = None
    while prev != s:
        prev = s
        s = _FILLER.sub("", s).strip(" ,.;:")
        s = re.sub(r"\s+(?:too|as\s+well)$", "", s)
    return s


def _flatten(c):
    if isinstance(c, dict):
        for k in ("all", "any"):
            if k in c:
                out = []
                for x in c[k]:
                    x = _flatten(x)
                    if isinstance(x, dict) and k in x and len(x) == 1:
                        out.extend(x[k])
                    else:
                        out.append(x)
                return {k: out}
        if "not" in c:
            return {"not": _flatten(c["not"])}
    return c


class Parser:
    def __init__(self, ctx: Ctx, lenient: bool):
        self.ctx = ctx
        self.lenient = lenient
        self.memo: dict[str, object] = {}

    def parse(self, s: str):
        s = _clean(s)
        if s in self.memo:
            return self.memo[s]
        self.memo[s] = None  # guard against cycles
        r = self._parse(s)
        self.memo[s] = r
        return r

    def _parse(self, s: str):
        if not s:
            return None
        if s == "etokall":
            return {"all": []}
        if s == "etokany":
            return {"any": []}
        for conn in ("and", "or"):
            items = self._split(s, conn, min_items=2)
            if items:
                return {"all" if conn == "and" else "any": items}
        m = re.match(r"^it\s+is\s+not\s+(?:the\s+case|true)\s+that\s+(.+)$", s)
        if m:
            inner = self.parse(m.group(1))
            return {"not": inner} if inner is not None else None
        m = re.match(r"^(?:(all|each|every\s+one|any\s+one|any|at\s+least\s+one|one)\s+of\s+(?:these|the\s+following)(?:\s+(\w+))?(?:\s+(?:conditions|things|checks))?(?:\s+(?:is|are|holds?|apply|applies|come\s+together|are\s+met|is\s+met|are\s+true|is\s+true))?|"
                     r"(two|three|four|five|six|seven|\d+)\s+things(?:\s+[a-z ]+?)?|the\s+following(?:\s+[a-z ]+?)?)\s*:\s*(.+)$", s)
        if m:
            q, cnt_word, n_word, body = m.group(1), m.group(2), m.group(3), m.group(4)
            mode = "any" if q and q.replace("  ", " ") in ("any one", "any", "at least one", "one") else "all"
            n = None
            for w in (n_word, cnt_word):
                if w:
                    n = _NUMWORD.get(w) or (int(w) if w.isdigit() else None)
            items = self._split(body, "and" if mode == "all" else "or", min_items=2, exact=n)
            if items:
                return {mode: items}
            return None
        m = re.match(r"^both\s+(.+)$", s)
        if m:
            items = self._split(m.group(1), "and", min_items=2, exact=2)
            return {"all": items} if items else None
        m = re.match(r"^either\s+(.+)$", s)
        if m:
            items = self._split(m.group(1), "or", min_items=2)
            return {"any": items} if items else None
        return self._leaf(s)

    def _split(self, s: str, conn: str, min_items: int, exact: int | None = None):
        seps = [(m.start(), m.end(), conn in m.group(0) or ";" in m.group(0))
                for m in SEP[conn].finditer(s)]
        if not seps:
            return None
        results: list[list] = []

        def rec(start, j0, items, explicit):
            if len(results) > 1:
                return
            for j in range(j0, len(seps)):
                a, b, ex = seps[j]
                if a <= start:
                    continue
                r = self.parse(s[start:a])
                if r is not None:
                    rec(b, j + 1, items + [r], explicit or ex)
                    if len(results) > 1:
                        return
            if items:
                r = self.parse(s[start:])
                if r is not None and explicit:
                    full = items + [r]
                    if len(full) >= min_items and (exact is None or len(full) == exact):
                        results.append(full)

        rec(0, 0, [], False)
        if not results:
            return None
        keys = {json.dumps(_flatten({"all": r}), sort_keys=True) for r in results}
        if len(keys) > 1:
            raise ParseFail(f"ambiguous grouping: {s}")
        return results[0]

    def _leaf(self, s: str):
        try:
            return parse_leaf(s, self.ctx)
        except ParseFail:
            if self.lenient and _looks_like_leaf(s):
                return {"fact": UNDEFINED, "op": "eq", "value": True}
            return None


def _looks_like_leaf(s: str) -> bool:
    return not re.search(r"\b(both|either|it is not the case|things)\b|^(and|or)\b|,", s)


# ----------------------------------------------------------------------------- leaves
_KIND_PATS = [
    ("SIM_SWAP", r"\bsim\b"),
    ("PASSWORD_RESET", r"\bpassword"),
    ("DEVICE_CHANGE", r"device\s+changes?|chang(?:e|ed|ing)\s+(?:of\s+)?(?:their|the|its|a)?\s*(?:phone|device)|switch(?:ed)?\s+(?:to\s+)?(?:a\s+)?(?:new\s+)?(?:phone|device)|moved?\s+(?:the\s+account\s+)?to\s+a\s+new\s+(?:phone|device)|\bnew\s+device\b"),
    ("BENEFICIARY_ADD", r"beneficiar|(?:added|saved)\s+(?:this|the|that)\s+payee"),
    ("LOGIN", r"\blog\s*-?\s*ins?\b|\blogged\s+in\b|\blog\s+in\b|\bsign\s*-?\s*ins?\b|\bsigned\s+in\b|\blogins?\b"),
    ("MFS_CASHOUT", r"cash\s*-?\s*outs?\b|cashed\s+out"),
    ("CARD_TXN", r"card\s+payments?|card\s+transactions?|\bcharges?\b|payments?\s+(?:on|with|using|made\s+with)\s+(?:the|this|that)\s+(?:same\s+)?card|(?:the|this)\s+card\s+(?:was|has\s+been)\s+used|uses?\s+of\s+(?:the|this)\s+card"),
    ("BILL_PAY", r"\bbill\s+payments?\b|\bpaid\s+(?:\w+\s+)?bills?\b|\bbills?\s+paid\b|\bpay(?:s|ing)?\s+(?:a\s+|any\s+)?bills?\b|\bbills\b"),
    ("TRANSFER", r"\btransfers?\b|\btransferred\b"),
]


def _kinds(S: str) -> frozenset:
    if re.search(r"\boutgoing\s+payments?\b", S):
        return frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
    found = set()
    for k, pat in _KIND_PATS:
        if re.search(pat, S):
            found.add(k)
    return frozenset(found)


def _keys(S: str) -> set:
    keys = set()
    if re.search(r"\b(?:same|this|the|that|its)\s+card\b", S):
        keys.add("card")
    if re.search(r"\b(?:same|this|the|that|one)\s+(?:device|phone)\b", S):
        keys.add("device")
    if re.search(r"\b(?:same|this|the|that)\s+(?:payee|recipient|destination|beneficiary)\b|\bto\s+(?:this|that|the\s+same)\s+(?:payee|account)\b", S):
        keys.add("payee")
    if re.search(r"\b(?:same|this|the|that|their|its|customer's|own)\s+account\b|\bfrom\s+the\s+account\b", S):
        keys.add("account")
    if re.search(r"\bcustomer\b|\bthey\b|\btheir\b|\bthem\b|\bthis\s+person\b", S):
        keys.add("customer")
    return keys


_CMP = [
    ("is_missing", rf"\b(?:is|are|was)\s+(?:missing|absent|not\s+set)(?:\s+ornull)?\b|\bis\s+ornull\b|\bis\s+missing\b"),
    ("contains_any", r"\bcontains?\s+any\s+of\s+(ltok\d+)"),
    ("not_in", r"\b(?:(?:is|are|was)\s+)?none\s+of\s+(ltok\d+)"),
    ("in", r"\b(?:(?:is|are|was)\s+)?(?:one\s+of|any\s+of|among)\s+(ltok\d+)"),
    ("neq", rf"\b(?:is|was|are)\s+(?:not\s+equal\s+to|something\s+other\s+than|different\s+from|anything\s+other\s+than|anything\s+but|not)\s+{VAL}"),
    ("neq", rf"\b(?:does\s+not|doesn't)\s+equal\s+{VAL}"),
    ("lte", rf"\b(?:no\s+more\s+than|not\s+more\s+than|at\s+most)\s+({NUM})"),
    ("gte", rf"\b(?:at\s+least|no\s+less\s+than|not\s+less\s+than|no\s+fewer\s+than)\s+({NUM})"),
    ("gte", rf"({NUM})\s+(?:[a-z'\-]+\s+){{0,3}}?ormore\b"),
    ("lte", rf"({NUM})\s+(?:[a-z'\-]+\s+){{0,3}}?orless\b"),
    ("gt", rf"\b(?:more\s+than|greater\s+than|higher\s+than|larger\s+than|bigger\s+than)\s+({NUM})"),
    ("lt", rf"\b(?:less\s+than|fewer\s+than|lower\s+than|smaller\s+than)\s+({NUM})"),
    ("eq", rf"\b(?:is\s+equal\s+to|is\s+exactly|equals|equal\s+to|is|are|was|were|of\s+exactly|exactly|reads|says)\s+{VAL}"),
]


def _extract_cmp(S: str, ctx: Ctx):
    found = []
    work = S
    for op, pat in _CMP:
        for m in re.finditer(pat, work):
            found.append((op, m))
        work = re.sub(pat, lambda m: "\x00" * len(m.group(0)), work)
    if len(found) > 1:
        raise ParseFail(f"several comparisons in leaf: {S}")
    if not found:
        return None, None, S
    op, m = found[0]
    rest = S[:m.start()] + " " + S[m.end():]
    if op == "is_missing":
        return op, None, rest
    tok = m.group(1)
    if op in ("in", "not_in", "contains_any"):
        val = _list_value(tok, ctx)
        if op == "contains_any" and not all(isinstance(x, str) for x in val):
            raise ParseFail("contains_any needs strings")
        return op, val, rest
    return op, _value(tok, ctx), rest


def parse_leaf(s: str, ctx: Ctx) -> dict:
    if re.search(r"\b(both|either|neither|it is not the case|things|unless)\b|^(?:and|or)\b", s):
        raise ParseFail("grouping words in leaf")
    if re.search(r",|\s(?:and|or)\s+(?:it|it's|its|the|their|they|this|there|on)\b", s):
        raise ParseFail("compound leaf")
    S = re.sub(r"ptok(\d+)", lambda m: " " + ctx.parens[int(m.group(1))] + " ", s)
    S = re.sub(r"\s+", " ", S).strip()

    # current event inclusion -------------------------------------------------------------
    inc = None
    if "exctok" in S and "inctok" in S:
        raise ParseFail("inclusion said both ways")
    if "exctok" in S:
        inc = False
    elif "inctok" in S:
        inc = True
    S = re.sub(r"\b(?:inc|exc)tok\b", " ", S)

    # window -------------------------------------------------------------------------------
    W = None
    win_pats = [
        r"\b(?:in|within|during|over|from)?\s*(?:the\s+)?(?:last\s+|past\s+|previous\s+|preceding\s+)?(\d+)\s+minutes?\s+(?:before|prior\s+to|leading\s+up\s+to|up\s+to|ending\s+(?:at|with))\s+(?:this|the\s+current|the|it)?\s*(?:one|event|payment|transaction|transfer|cash-?out|request|moment|it|now)?\b",
        r"\b(?:in|within|during|over)\s+the\s+(?:last|past|previous|preceding)\s+(\d+)\s+minutes?\b",
    ]
    for wp in win_pats:
        ms = list(re.finditer(wp, S))
        if ms:
            if W is not None or len(ms) > 1:
                raise ParseFail("two windows")
            W = int(ms[0].group(1))
            S = re.sub(wp, " ", S)

    # value filters that carry their own number ------------------------------------------------
    filt = None
    big = r"\b(?:of|for|worth|each\s+of)?\s*(?:at\s+least\s+10000|10000\s+(?:taka\s+)?ormore)(?:\s+taka)?(?:\s+each)?\b"
    small = r"\b(?:of|for|worth|each\s+of)?\s*(?:at\s+most\s+100|no\s+more\s+than\s+100|100\s+(?:taka\s+)?orless)(?:\s+taka)?(?:\s+each)?\b"
    if W is not None and re.search(big, S) and len(re.findall(NUM, S)) >= 2:
        filt = "big"
        S = re.sub(big, " ", S, count=1)
    elif W is not None and re.search(small, S) and len(re.findall(NUM, S)) >= 2:
        filt = "small"
        S = re.sub(small, " ", S, count=1)
    S = re.sub(r"\s+", " ", S).strip()

    op, val, R = _extract_cmp(S, ctx)

    fact = _resolve(S, R, W, inc, filt, op, val, ctx)
    natural = isinstance(fact, tuple)
    if natural:  # natural phrasing produced its own comparison
        fact, op, val = fact
    if op is None:
        raise ParseFail(f"no comparison: {s}")
    if inc is not None and not fact.startswith("f."):
        raise ParseFail("inclusion on a non-feature")
    _sanity(fact, op, val, S, natural)
    return {"fact": fact, "op": op, "value": val}


_STRING_FACTS = {"event.rail", "event.customer.segment", "event.customer.age_band", "event.entry_mode",
                 "event.memo", "event.geo", "event.customer.home_geo", "event.counterparty.bank",
                 "event.counterparty.name", "event.counterparty.account_id", "event.agent_id",
                 "event.merchant.id", "event.merchant.category", "event.merchant.country",
                 "event.biller_category", "event.source", "event.source_country", "event.card_id",
                 "event.device_id", "event.customer.id", "event.type", "f.last_memo", "f.last_out_memo",
                 "f.last_reset_method", "f.new_device"}
_BOOL_FACTS = {"counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home"}
_NATURAL_FAMILIES = [
    r"\bstudents?\b|\bsalaried\b|\belderly\b|\bexpat\s+famil",
    r"\bnpsb\b|\bbeftn\b|\brtgs\b|\binternal(?:ly)?\b",
    r"\bonline\b|point\s+of\s+sale|\bpos\b|\bin[\s-]person\b",
    r"\baged?\b|\byears?\s+old\b",
    r"\bnever\s+(?:before\s+)?(?:been\s+)?paid|\bnew\s+payee\b|\bpayee\s+is\s+new\b",
    r"\bconfirmed\b|\bfraudster\b",
    r"\bhome\b|\busual\s+(?:city|district)",
    r"\bamount\b",
]


def _sanity(fact, op, val, S, natural):
    """Reject linkings whose comparison cannot fit the fact, or leaves that mention two things."""
    numeric_op = op in ("gt", "gte", "lt", "lte")
    if numeric_op and (fact in _STRING_FACTS or fact in _BOOL_FACTS):
        raise ParseFail(f"numeric comparison on {fact}")
    if op == "contains_any" and fact not in _STRING_FACTS:
        raise ParseFail(f"contains_any on {fact}")
    if natural:
        fams = sum(1 for p in _NATURAL_FAMILIES if re.search(p, S))
        if fams > 1:
            raise ParseFail(f"leaf mentions several things: {S}")


# ----------------------------------------------------------------------------- subject linking
def _measure(S: str, W):
    if re.search(r"\b(largest|biggest|highest|maximum|max|single\s+largest)\b", S):
        return "max"
    if re.search(r"\b(total|sum|adds?\s+up|added\s+up|altogether|combined|in\s+all)\b", S):
        return "sum"
    if re.search(r"\b(different|distinct|unique|separate)\b", S):
        return "distinct"
    if W is None and re.search(r"minutes?\s+(?:ago|since|have\s+passed|has\s+passed|had\s+passed|passed|elapsed|after)|\bsince\s+(?:the|their|its|this|that)\b|how\s+many\s+minutes|minutes\s+since", S):
        return "since"
    if W is None and re.search(r"\b(latest|last|most\s+recent|previous|prior)\b", S) and re.search(r"\b(memo|note|message|reference|method|new\s+device)\b", S):
        return "last"
    if W is not None:
        return "count"
    return None


def _feature(S, W, inc, filt, kinds, measure):
    if filt is None and "LOGIN" in kinds and measure in ("count", "since"):
        if re.search(r"\bfail|unsuccessful|wrong\s+password|didn't\s+work|did\s+not\s+work|could\s+not|couldn't", S):
            filt = "failed"
        elif re.search(r"\bsuccessful|succeeded|\bworked\b|successfully", S):
            filt = "success"
    if filt is None and measure == "sum" and kinds == frozenset({"TRANSFER"}) and re.search(r"never\s+(?:been\s+)?paid|new\s+payees?|not\s+paid\s+before|first\s+time", S):
        filt = "newpayee"
    field = None
    if measure in ("sum", "max"):
        field = "amount"
    elif measure == "distinct":
        if re.search(r"\bagents?\b", S):
            field = "agent_id"
        elif re.search(r"\bdevices?\b|\bphones?\b", S) and "DEVICE_CHANGE" not in kinds:
            field = "device_id"
        elif re.search(r"\bcustomers\b|\bpeople\b|\bpersons\b|\busers\b|\bclients\b", S):
            field = "customer.id"
        elif re.search(r"\baccounts\b|\bsenders\b|\bpayers\b|\bsending\b", S):
            field = "account_id"
        else:
            raise ParseFail("distinct of what?")
    elif measure == "last":
        if re.search(r"\bnew\s+device\b", S):
            field = "new_device_id"
        elif re.search(r"\bmethod\b|\bhow\b|\bway\b", S):
            field = "method"
        elif re.search(r"\b(memo|note|message|reference)\b", S):
            field = "memo"
    if kinds == frozenset({"DEVICE_CHANGE", "LOGIN"}):  # "new device" wording on a login count
        kinds = frozenset({"LOGIN"})
    cands = [f for f in FEATURES if f.measure == measure and f.kinds == kinds and f.filt == filt
             and (f.field == field or measure in ("count", "since"))]
    if not cands:
        raise ParseFail(f"no feature for {measure} {sorted(kinds)} {filt} {field}")
    if measure in ("since", "last"):
        if W is not None:
            raise ParseFail("window on a since/last feature")
        pool = cands
    else:
        if W is None:
            raise ParseFail("count/sum without window")
        pool = [f for f in cands if f.win == W]
        if not pool:
            return f"f.undefined_{measure}_{W}m"
    keys = _keys(S)
    if len(pool) > 1:
        narrowed = [f for f in pool if f.key in keys]
        if narrowed:
            pool = narrowed
    specific = keys & {"card", "device", "payee"}
    if specific:
        pool2 = [f for f in pool if f.key in specific or f.key not in ("account", "customer")]
        if not pool2:
            raise ParseFail("key mismatch")
        pool = pool2
    if inc is True:
        pool = [f for f in pool if f.inc]
        if not pool:
            return f"f.undefined_{measure}_{W}m_inc"
    elif inc is False:
        pool = [f for f in pool if not f.inc]
        if not pool:
            return f"f.undefined_{measure}_{W}m_exc"
    elif len(pool) > 1:
        excl = [f for f in pool if not f.inc]
        pool = excl or pool
    if len(pool) != 1:
        raise ParseFail(f"ambiguous feature {[f.name for f in pool]}")
    return pool[0].name


_AGE = [(r"\b18\s*(?:-|to|through)\s*25\b", "18-25"), (r"\b26\s*(?:-|to|through)\s*35\b", "26-35"),
        (r"\b36\s*(?:-|to|through)\s*45\b", "36-45"), (r"\b46\s*(?:-|to|through)\s*59\b", "46-59"),
        (r"\b60\s*(?:\+|ormore|or\s+older|and\s+(?:up|older|above))", "60+")]
_SEGMENT = [(r"\bstudents?\b", "STUDENT"), (r"\bsalaried\b", "SALARIED"), (r"\bbusiness(?:es)?\b", "BUSINESS"),
            (r"\belderly\b", "ELDERLY"), (r"\bexpat[\s_]famil(?:y|ies)\b", "EXPAT_FAMILY"), (r"\bgeneral\b", "GENERAL")]
_RAIL = [(r"\bnpsb\b", "NPSB"), (r"\bbeftn\b", "BEFTN"), (r"\brtgs\b", "RTGS"), (r"\binternal(?:ly)?\b|\bwithin\s+(?:the|this)\s+bank\b|\bsame\s+bank\b", "INTERNAL")]
_NEG = r"\b(?:not|isn't|wasn't|aren't|doesn't|didn't|hasn't|haven't|no)\b"


def _one(S, table):
    hits = {v for p, v in table if re.search(p, S)}
    return hits.pop() if len(hits) == 1 else None


def _resolve(S, R, W, inc, filt, op, val, ctx):
    kinds = _kinds(S)
    measure = _measure(S, W)

    if "BENEFICIARY_ADD" in kinds and re.search(r"\bminutes?\b", S):
        return "counterparty.mins_since_beneficiary_add"
    if kinds and measure is not None:
        return _feature(S, W, inc, filt, kinds, measure)
    if W is not None:
        raise ParseFail("window but no feature")

    neg = re.search(_NEG, R) is not None
    has_q = op is not None and isinstance(val, str)

    def natural_bool(fact, positive=True):
        if op is not None:
            return fact
        return (fact, "eq", positive)

    if re.search(r"\bnever\s+(?:before\s+)?(?:been\s+)?(?:paid|sent\s+(?:money\s+)?to|transferred\s+to)|\bnew\s+payee\b|\bpayee\s+is\s+new\b|\bfirst\s+time\s+.{0,40}\bpa(?:y|id)", S):
        if op is None and re.search(r"\b(?:not|isn't|wasn't)\b", S):
            raise ParseFail("negated is_new")
        return natural_bool("counterparty.is_new", True)
    if re.search(r"\b(?:already|previously|has|have)\s+(?:been\s+)?paid\b.{0,40}\bbefore\b|\bknown\s+payee\b", S) and op is None:
        raise ParseFail("is_new false phrasing")
    if re.search(r"\bfirst\s+(?:paid|payment|sent|transfer)|\bdays\s+since\s+.{0,40}\bfirst\b|\bfirst\s+.{0,30}\bdays\s+ago\b", S):
        return "counterparty.first_seen_days"
    if re.search(r"\bconfirmed\b|\bfraudster\b", S):
        if op is None and neg:
            return ("counterparty.confirmed_fraud", "eq", False)
        return natural_bool("counterparty.confirmed_fraud", True)
    if re.search(r"\bbalance\b|could\s+still\s+spend|available\s+(?:funds|money)|left\s+to\s+spend", S):
        return "account.balance"
    if re.search(r"\bpercent|per\s*cent|%", S):
        return "txn.amount_pct_of_monthly_avg"
    if re.search(r"\bhour\b|o'?clock|\bclock\b", S):
        return "txn.hour"
    if re.search(r"average\s+monthly|monthly\s+average|usual\s+monthly|avg\s+monthly", S):
        return "event.customer.avg_monthly_out"
    if re.search(r"\bhome\b|\busual\s+(?:city|district|place|location|area)\b", S):
        if has_q:
            return "event.customer.home_geo"
        if op is None:
            away = re.search(r"\b(?:outside|away\s+from|other\s+than|somewhere\s+else|elsewhere)\b", S) or neg
            return ("txn.geo_is_home", "eq", not away)
        return "txn.geo_is_home"
    if re.search(r"\bage\s+band\b|\baged?\b|\byears?\s+old\b", S):
        if op in (None, "gte", "eq"):
            band = _one(S, _AGE)
            if band and not neg:
                return ("event.customer.age_band", "eq", band)
        if op in ("in", "not_in", "eq", "neq") and val is not None:
            return "event.customer.age_band"
        raise ParseFail("age band phrasing")
    if re.search(r"\baccount\s+(?:was\s+|has\s+been\s+)?opened\b|\baccount\s+age\b|\baccount\s+is\s+\d+\s+days\s+old|days\s+old\b|\bopened\b", S):
        return "event.customer.account_age_days"
    if re.search(r"\blast\s+active\b|\binactive\b|\blast\s+activity\b|\bdormant\b|\bnot\s+been\s+active\b|\bidle\b", S):
        return "event.customer.last_active_days"
    if re.search(r"\bsegment\b", S) or (op is None and _one(S, _SEGMENT) and re.search(r"\bcustomers?\b", S)):
        if op is None:
            seg = _one(S, _SEGMENT)
            if not seg or neg:
                raise ParseFail("segment phrasing")
            return ("event.customer.segment", "eq", seg)
        return "event.customer.segment"
    if re.search(r"\brail\b|\bsent\s+(?:by|over|via|through|on)\b", S) or (op is None and _one(S, _RAIL)):
        if op is None:
            rail = _one(S, _RAIL)
            if not rail or neg:
                raise ParseFail("rail phrasing")
            return ("event.rail", "eq", rail)
        return "event.rail"
    if re.search(r"\bmemo\b|\bnote\b|\bmessage\b|\breference\b|\bdescription\b", S):
        return "event.memo"
    if re.search(r"payee's\s+bank|bank\s+of\s+the\s+payee|payee\s+banks|recipient's\s+bank|counterparty's\s+bank|payee\s+is\s+(?:with|at)", S):
        return "event.counterparty.bank"
    if re.search(r"payee's\s+name|name\s+of\s+the\s+payee|payee\s+is\s+(?:called|named)|recipient's\s+name|counterparty's\s+name", S):
        return "event.counterparty.name"
    if re.search(r"payee's\s+account|payee\s+account|account\s+of\s+the\s+payee|recipient's\s+account|sent\s+to\s+(?:the\s+)?account|counterparty's\s+account", S):
        return "event.counterparty.account_id"
    if re.search(r"\bagent\b", S):
        return "event.agent_id"
    if re.search(r"merchant's\s+country|merchant\s+country|merchant\s+is\s+(?:based|located|registered)\s+in|country\s+of\s+the\s+merchant", S):
        return "event.merchant.country"
    if re.search(r"merchant's\s+category|merchant\s+category|merchant\s+sells|kind\s+of\s+merchant|type\s+of\s+merchant|category\s+of\s+the\s+merchant|what\s+the\s+merchant\s+sells", S):
        return "event.merchant.category"
    if re.search(r"\bmerchant\b", S):
        return "event.merchant.id"
    if re.search(r"\bentry\s+mode\b|\bonline\b|point\s+of\s+sale|\bpos\b|\bin\s+person\b|\bin-person\b", S):
        if op is None:
            mode = _one(S, [(r"\bonline\b", "ONLINE"), (r"point\s+of\s+sale|\bpos\b|\bin[\s-]person\b", "POS")])
            if not mode or neg:
                raise ParseFail("entry mode phrasing")
            return ("event.entry_mode", "eq", mode)
        return "event.entry_mode"
    if re.search(r"\bbiller\b|kind\s+of\s+bill|type\s+of\s+bill|bill\s+is\s+for|bill\s+category|category\s+of\s+the\s+bill", S):
        return "event.biller_category"
    if re.search(r"source\s+country|remittance\s+came\s+from|country\s+.{0,20}remittance|sent\s+from\s+abroad", S):
        return "event.source_country"
    if re.search(r"paid\s+the\s+salary|salary\s+source|\bemployer\b", S):
        return "event.source"
    if re.search(r"\bamount\b|\bsize\s+of\s+(?:the|this)\b|\bsum\s+of\s+(?:the|this)\s+(?:payment|transfer)\b", S):
        return "event.amount"
    if re.search(r"\bcard\b", S) and has_q:
        return "event.card_id"
    if re.search(r"\bdevice\b|\bphone\b", S) and has_q:
        return "event.device_id"
    if re.search(r"\bgeo\b|\bcity\b|\bdistrict\b|\blocation\b|\bplace\b|\bmade\s+(?:from|in)\b|\bhappened\s+in\b", S):
        return "event.geo"
    if re.search(r"\bcustomer(?:'s)?\s+id\b|\bcustomer\s+is\b", S) and has_q:
        return "event.customer.id"
    m = re.fullmatch(r"(?:it|this|the\s+event|the\s+payment|the\s+transaction)\s+is\s+(?:an?\s+)?([a-z\- ]+?)s?", R.strip())
    if m and op is None and m.group(1) in EVENT_TYPE_WORDS:
        return ("event.type", "eq", EVENT_TYPE_WORDS[m.group(1)])
    if re.search(r"\bevent\s+type\b|\btype\s+of\s+(?:the\s+)?event\b", S):
        return "event.type"
    raise ParseFail(f"cannot link: {S}")


# ----------------------------------------------------------------------------- entry point
def parse_rule(text: str, lenient: bool = False) -> dict:
    """Return {"when": cond, "decision", "reason", "freeze", "stop"} or raise ParseFail."""
    ctx = Ctx()
    t = _preprocess(text, ctx)
    cond_text, decision, reason, freeze, stop = _extract_outcome(t)
    cond_text = _strip_glue(cond_text)
    if re.search(r"\.\s", cond_text):
        cond_text = re.sub(r"\.\s+", ", and ", cond_text) if lenient else cond_text
        if not lenient:
            raise ParseFail("condition spans sentences")
    when = Parser(ctx, lenient).parse(cond_text)
    if when is None:
        if not lenient:
            raise ParseFail(f"cannot parse condition: {cond_text}")
        when = {"fact": UNDEFINED, "op": "eq", "value": True}
    return {"when": _flatten(when), "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}
