"""Turn the wording of a late-delivery clause into the two terms the settlement calculator needs.

A reader points at words in the clause. Code in this module parses the numbers from those words and rejects any
reading that the clause text does not support. A rejected reading sends the case to a person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


MAX_GRACE_DAYS = 60
MAX_CREDIT_PCT = Decimal("25")

TEMPLATE_BASE = re.compile(
    r"Late delivery service credit Deliveries more than ([1-9][0-9]?) days overdue earn a one percent credit on affected goods\.")
TEMPLATE_AMENDMENT = "Amended late delivery credit A receipt more than four days overdue earns a two percent credit."

_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ORDINALS = {word: value for value, word in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
    "sixteenth seventeenth eighteenth nineteenth twentieth".split(), 1)}
_WORDS = {**{word: value for value, word in enumerate(_UNITS)}, **_TENS, **_ORDINALS, "thirtieth": 30}
_WORDS.update({f"{ten} {unit}": base + value for ten, base in _TENS.items()
               for value, unit in [*enumerate(_UNITS[1:10], 1), *((v, w) for w, v in _ORDINALS.items() if v < 10)]})
_WORD = "|".join(sorted(_WORDS, key=len, reverse=True))
_NUMBER = rf"(?:\d+(?:\.\d+)?|{_WORD})"
_PERCENT_SIGN = r"(?:%|per ?cent\b)"
# A number must not be the tail of a longer one, such as 2,5 or 1/2 or 3-5.
_START = r"(?<![\w.,/+\u2010-\u2015-])"
_FRACTIONS = {"half": Decimal("0.5"), "quarter": Decimal("0.25"), "three quarters": Decimal("0.75")}

# "After the delivery date" says when lateness starts. "After five days" says when the credit starts.
_DATE = r"(?:(?:the|its|their|an?|any|our|your) )?(?:[\w']+ ){0,3}(?:date|deadline|due|time)\b"
_DAY_SPAN = re.compile(rf"{_START}(?P<number>{_NUMBER}|an?)(?:st|nd|rd|th)? (?:or (?:more|longer) )?(?:full |calendar |clear |whole )*"
                       rf"(?P<unit>day|week|fortnight)s?\b|\bday (?P<numbered>{_NUMBER})\b(?! day)|\b(?P<next>the day) after (?={_DATE})")
_PERCENT = re.compile(
    rf"{_START}(?:(?P<whole>{_NUMBER}) and (?:a |one )?(?P<extra>half|quarter|three quarters) {_PERCENT_SIGN}"
    rf"|(?:an? |one )?(?P<part>three quarters|half|quarter)(?: of)?(?: an?| one| 1)? ?{_PERCENT_SIGN}"
    rf"|(?P<basis>{_NUMBER}) basis points?\b|(?P<plain>{_NUMBER}) ?{_PERCENT_SIGN})")
_SENTENCE = re.compile(r"[^.;?!]+(?:\.(?=\S)[^.;?!]+)*")


def _any(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(alternatives))


_ORDINAL = rf"(?:\d+(?:st|nd|rd|th)|{'|'.join(_ORDINALS)}|(?:twenty|thirty) (?:{'|'.join(_ORDINALS)}))"
# The stated day itself earns the credit.
_AT_LEAST = _any(
    r"\bor (?:more|longer|later|worse|greater|over|above|after\w*|any ?time)\b",
    r"\bat least\b", r"\bno(?:t)? (?:less|fewer) than\b", r"\b(?<!or )(?:less|fewer) than\b", r"\bminimum\b",
    r"\b(?:reach|hit)(?:es|ed|ing|s)?\b", r"\bonwards?\b",
    r"\b(?:from|on|upon|starting|beginning|commencing|as of)(?: and including)? (?:the )?(?:very )?"
    rf"(?:{_ORDINAL} \w*\s?day|day \w+)\b",
)
# The credit starts after the stated day.
_MORE_THAN = _any(
    r"\b(?:more|longer|later|greater) than\b(?! that)", r"\bexceed(?:s|ed|ing)?\b", r"\babove\b", r"\bin excess of\b",
    rf"(?<!handed )\bover (?=(?:the |an? )?(?:{_NUMBER}\b|week|fortnight))",
    rf"(?<!or )\b(?:after|past|beyond)\b(?! that\b| {_DATE})", r"\bsurpass(?:es|ed|ing)?\b",
    r"\bor (?:less|fewer)\b", r"\bup to\b", r"\bwithin\b", r"\bfirst (?=\w+ (?:\w+ )?(?:day|week))", r"\bby the end of\b",
    r"\bon or before\b", r"\bgrace\b", r"\ballow\w*\b", r"\btolera\w+\b", r"\bwindow\b",
    r"\b(?:float|leeway|slack|margin|buffer)\b", r"\b(?:elapsed?|expir\w+|passed|gone by|run out)\b",
)
_ANY_DELAY = _any(
    r"\bany (?:late|delay|overdue|length|number|amount|period|shipment|delivery|goods|item)\w*\b", r"\banything\b",
    r"\bhowever (?:short|small|brief|slight)\b", r"\bregardless of\b", r"\bno matter how\b", r"\b(?:no|without) (?:\w+ )?grace\b",
    r"\bas soon as\b", r"\bthe moment\b", rf"\bmiss(?:es|ed)? {_DATE}",
)
_VAGUE_DELAY = _any(
    r"\b(?:un)?reasonabl\w+",
    r"\b(?:material|significant|substantial|excessive|serious|considerabl|undu|persistent|repeated)\w*",
    r"\b(?:very|too|long|lengthy|prolonged|extended)\b",
)

# Structures the calculator cannot apply. They are checked for every reader.
_UNSUPPORTED = _any(
    # The credit grows with time.
    r"\b(?:per|each|every) (?:additional |further |full |extra |calendar )*(?:day|week)\b",
    r"(?:%|per ?cent|percent) an? (?:day|week)\b", r"\bdaily\b", r"\bweekly\b", r"\baccru\w+", r"\bpro ?rata\b", r"\bincremental\w*",
    r"\b(?:rising|capped|cap of|ceiling|maximum)\b", r"\bincreas(?:es|ing)\b",
    r"\b(?:per|each|every) (?:calendar )?month\b", r"\bmonthly\b", r"\bper annum\b", r"\bp\.a\.", r"\bannual\w*",
    # The clause gives a range or a number that is outside the supported form.
    rf"\b{_NUMBER} ?(?:[\u2010-\u2015-]|to|or|and) ?{_NUMBER} ?(?:(?:full |calendar |clear |whole )*(?:days?|weeks?)\b|{_PERCENT_SIGN})",
    r"\bhundred\b", r"\bthousand\b", r"\d/\d",
    # The delay is not counted in calendar days.
    r"\b(?:business|working|banking|trading|week) ?days?\b",
    # The credit is optional or still has to be agreed.
    r"\bdiscretion\w*", r"\bmay\b[^.;]{0,40}\b(?:agree|offer(?:ed)?|negotiate|consider|elect|choose|propose|grant|decide)\b",
    r"\bsees? fit\b", r"\bno (?:duty|obligation)\b", r"\bnot (?:obliged|required|bound)\b", r"\bnegotiat\w+", r"\bdiscuss\w*",
    r"\bsuggest\w*", r"\bsign(?:ed|s)?\b", r"\bcase by case\b", r"\bto be agreed\b", r"\bgoodwill\b", r"\bmutual\w*",
    # The percentage applies to something other than the late goods.
    r"\b(?:entire|whole|total|full|complete) (?:value of the |price of the )?(?:order|purchase order|contract|invoice|consignment)\b",
    r"\border(?:'s)? (?:value|total|price)\b", r"\b(?:value|price|total) of the (?:entire |whole )?(?:order|purchase order|contract)\b",
    r"\b(?:freight|shipping|carriage|transport)\b",
    # The credit depends on facts other than dates.
    r"\bcaused by\b", r"\battributable\b", r"\bfault\b", r"\bneglig\w+", r"\bforce majeure\b", r"\bonly (?:if|where|when)\b",
    r"\bunless\b", r"\bif [\w' ]{1,30} (?:can|could|is able to) (?:show|prove|demonstrate|establish)\b", r"\bon condition\b",
    r"\bsubject to (?!(?:an? )?(?:[\w.%]+ ){0,4}(?:credit|reduction|deduction|discount)\b)",
    r"\bprovided\b(?![^.;]{0,40}\b(?:late|delay|overdue|days?)\b)",
    # The credit is a sum of money.
    r"[$\u00a3\u20ac] ?\d", r"\b(?:usd|eur|gbp|cad|dollars?|euros?|pounds?)\b",
    # The value is in another document.
    r"\bschedule [a-z0-9]\b", r"\bappendix\b", r"\bannex\w*\b", r"\bexhibit\b",
    # The clause refuses a credit or adds a charge.
    r"\bnot (?:be )?(?:earn|receive|attract|carry|qualify|trigger|get|grant|credit|allow|owe|pay|reduce)\w*",
    r"\bsurcharge\w*", r"\buplift\w*", r"\bpremium\b", r"\bincreased by\b", rf"{_PERCENT_SIGN} (?:more|extra)\b",
    r"\bnot entitle\w*", r"\bno (?:claim|right|entitlement) to\b",
    r"\bno (?:credit|deduction|compensation)\b(?![^.;]*\b(?:first|until|within|days?|weeks?)\b)"
    r"[^.;]*\b(?:is|are|shall be) (?:due|owed|payable|given|available)\b",
)

# Words near a number show whether it concerns lateness or something else, such as a claim window.
_LATE_CONTEXT = _any(
    r"\b(?:late\w*|overdue|delay\w*|behind|(?<!packing )(?<!delivery )slips|slip(?:ped|ping|page)?|miss\w*|tard\w+|grace|tolera\w+)\b",
    rf"\b(?:after|past|beyond|following|since) {_DATE}",
    r"\bof (?:the |its |their )?(?:\w+ )?(?:due|delivery|promised|agreed|scheduled|contractual|confirmed|planned) (?:\w+ )?date\b",
)
_OTHER_CONTEXT = _any(
    r"\b(?:notice|notif\w+|(?:un)?claim\w*|raised?|submitted|payment|(?:payable|pay|paid)(?! (?:for )?at\b)|receipt|clause|section"
    r"|invoiced? within)\b",
)
_OTHER_PERCENT = _any(
    r"\b(?:tax|vat|duty|interest|deposits?|early|prompt\w*|settled?|retention|volume|if paid|paid within|payable within)\b",
)
_LIMIT = _any(
    r"\b(?:tolera\w+|grace|allowance|threshold|limit|period|window|float|leeway|slack|margin|buffer)\b",
    r"\b(?:stated|specified|listed|set out|defined|agreed|shown)\b(?! (?:\w+ )?date)",
)
_NO_GRACE = re.compile(r"\b(?:no|not|don't|without) (?:\w+ )?(?:grace(?: periods?)?|tolerance)\b")
# Sentences about late payment, which is the buyer's delay and not the supplier's.
_LATE_PAYMENT = re.compile(r"\b(?:late|overdue|delayed|unpaid) (?:payments?|invoices?|accounts?|sums?|amounts?|balances?)\b|\binterest\b")
_WRITTEN_FRACTION = re.compile(rf"{_START}(?:(\d+)[ -])?([1357])/([248])(?= ?{_PERCENT_SIGN})")
_STILL_PAYABLE = re.compile(r"\b(?:pay|pays|paid|payable|invoiced|charged|billed|bought|priced)(?: for)?(?: at)?(?: only)? $")


class DaysRule(StrEnum):
    MORE_THAN = "more_than"
    AT_LEAST = "at_least"


@dataclass(frozen=True)
class LateCreditTerms:
    grace_days: int
    credit_pct: Decimal


@dataclass(frozen=True)
class TermReading:
    """The words a reader selected. Code uses them to locate numbers that the clause itself contains."""

    days_quote: str
    percent_quote: str
    # Kept for evaluation only. Terms are never built from a number that a model supplied.
    model_grace_days: int | None = None


def _plain(text: str) -> str:
    text = text.casefold().replace("\u2019", "'")
    text = re.sub(r"(?<=[a-z0-9])[-\u2010-\u2015](?=[a-z])", " ", text)
    # "Fourteen (14) days" states one number twice. Two different numbers stay as written and are not read.
    text = re.sub(rf"\b({_WORD}) \((\d+)\)", lambda item: item[2] if _WORDS[item[1]] == int(item[2]) else item[0], text)
    text = _WRITTEN_FRACTION.sub(lambda item: str(int(item[1] or 0) + Decimal(item[2]) / Decimal(item[3])), text)
    return " ".join(text.split())


def _about_delivery(clause_text: str) -> str:
    clause = _plain(clause_text)
    return " ".join(item[0].strip() + "." for item in _SENTENCE.finditer(clause) if not _LATE_PAYMENT.search(item[0]) and item[0].strip())


def _value(token: str) -> Decimal:
    return Decimal(_WORDS[token]) if token in _WORDS else Decimal(token)


def _spans(text: str) -> list[tuple[int, int, int]]:
    """Return every span of days or weeks as its value and position."""
    found = []
    for item in _DAY_SPAN.finditer(text):
        number, unit = "one" if item["next"] else item["number"] or item["numbered"], item["unit"] or "day"
        if number in {"a", "an"} and unit == "day":
            continue
        count = Decimal(1) if number in {"a", "an"} else _value(number)
        if count == count.to_integral_value():
            found.append((int(count) * {"day": 1, "week": 7, "fortnight": 14}[unit], item.start(), item.end()))
    return found


def _percentages(text: str) -> list[Decimal]:
    values = []
    for item in _PERCENT.finditer(text):
        if item["whole"]:
            values.append(_value(item["whole"]) + _FRACTIONS[item["extra"]])
        elif item["part"]:
            values.append(_FRACTIONS[item["part"]])
        elif item["basis"]:
            values.append(_value(item["basis"]) / 100)
        else:
            value = _value(item["plain"])
            # "Paid at 95% of the price" leaves a 5% credit.
            values.append(100 - value if _STILL_PAYABLE.search(text[:item.start()]) and 50 <= value < 100 else value)
    return values


def _stated_percentages(text: str) -> set[Decimal]:
    return {_value(item["plain"]) for item in _PERCENT.finditer(text) if item["plain"]}


def parse_days(text: str) -> int | None:
    values = _spans(_plain(text))
    return values[0][0] if len(values) == 1 else None


def parse_percent(text: str) -> Decimal | None:
    values = _percentages(_plain(text))
    return values[0] if len(values) == 1 else None


def _rules(text: str) -> set[DaysRule]:
    rules = set()
    if _AT_LEAST.search(text):
        rules.add(DaysRule.AT_LEAST)
    if _MORE_THAN.search(text):
        rules.add(DaysRule.MORE_THAN)
    return rules


def _terms(days: int, rule: DaysRule, percent: Decimal) -> LateCreditTerms | None:
    grace = days - 1 if rule == DaysRule.AT_LEAST else days
    if not 0 <= grace <= MAX_GRACE_DAYS or not 0 < percent <= MAX_CREDIT_PCT:
        return None
    return LateCreditTerms(grace, percent)


def _sentence(clause: str, start: int, end: int) -> tuple[int, int]:
    for item in _SENTENCE.finditer(clause):
        if item.start() <= start and end <= item.end():
            return item.span()
    return start, end


def _credit_percentages(clause: str) -> set[Decimal]:
    """Return the percentages in the clause, leaving out sentences about tax, early payment, and similar matters."""
    return {value for item in _SENTENCE.finditer(clause) for value in _percentages(item[0])
            if _LATE_CONTEXT.search(item[0]) or not _OTHER_PERCENT.search(item[0])}


def _contexts(clause: str, spans: list[tuple[int, int, int]]) -> list[tuple[int, str, bool, bool]]:
    """Return each count with nearby words and whether those words concern lateness or something else."""
    found = []
    for value, start, end in spans:
        first, last = _sentence(clause, start, end)
        before, after = clause[max(first, start - 45):start], clause[end:min(last, end + 45)]
        found.append((value, before + clause[start:end] + after, _LATE_CONTEXT.search(before + clause[start:end] + after) is not None,
                      _OTHER_CONTEXT.search(before[-30:] + after[:22]) is not None))
    return found


def _calculable(clause: str) -> bool:
    months = [(0, item.start(), item.end()) for item in re.finditer(r"\bmonths?\b", clause)]
    return (_UNSUPPORTED.search(clause) is None and len(_credit_percentages(clause)) == 1
            and not any(late and not other for _, _, late, other in _contexts(clause, months)))


def _any_delay(clause: str, percent: Decimal) -> LateCreditTerms | None:
    """Accept a credit with no day count when nothing in the clause suggests an unstated limit."""
    if _VAGUE_DELAY.search(clause) or _LIMIT.search(_NO_GRACE.sub("", clause)):
        return None
    return _terms(0, DaysRule.MORE_THAN, percent)


def resolve_reading(clause_text: str, reading: TermReading) -> LateCreditTerms | None:
    """Derive terms from the numbers a reader selected, or return None when the clause does not support them."""
    clause = _about_delivery(clause_text)
    percent, days = parse_percent(reading.percent_quote), parse_days(reading.days_quote)
    if not _calculable(clause) or percent is None:
        return None
    credit, = _credit_percentages(clause)
    if percent != credit and (percent != 100 - credit or percent not in _stated_percentages(clause)):
        return None
    percent = credit
    contexts = _contexts(clause, _spans(clause))
    if not _spans(_plain(reading.days_quote)):
        return None if any(late or not other for _, _, late, other in contexts) else _any_delay(clause, percent)
    found = {_terms(value, rule, percent) for value, context, late, other in contexts if value == days and (late or not other)
             for rule in _rules(context)}
    return found.pop() if len(found) == 1 else None


def read_template(clause_text: str) -> LateCreditTerms | None:
    """Read the two standard wordings used in the original contract set."""
    base = TEMPLATE_BASE.fullmatch(clause_text)
    if base:
        return LateCreditTerms(int(base[1]), Decimal("1"))
    if clause_text == TEMPLATE_AMENDMENT:
        return LateCreditTerms(4, Decimal("2"))
    return None


def read_patterns(clause_text: str) -> LateCreditTerms | None:
    """Read common wording with fixed patterns. This is the no-model baseline for the reading task."""
    clause = _about_delivery(clause_text)
    if not _calculable(clause):
        return None
    percent, = _credit_percentages(clause)
    contexts = _contexts(clause, _spans(clause))
    relevant = [(value, context) for value, context, late, other in contexts if late and not other]
    if not relevant:
        # A day count that nothing explains might be the limit, so only a clause without one can mean any delay.
        unexplained = any(late or not other for _, _, late, other in contexts)
        return _any_delay(clause, percent) if _ANY_DELAY.search(clause) and not unexplained else None
    found = {_terms(value, rule, percent) for value, context in relevant for rule in _rules(context)}
    return found.pop() if len(found) == 1 else None
