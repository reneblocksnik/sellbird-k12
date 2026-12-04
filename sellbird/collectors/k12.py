"""K-12 signals — what a school or district says about its own technology.

Pure functions over a page's HTML (already stripped of script and style by the
profile collector). Three signals, each read from the school's own public site:

* K12_INCUMBENT_VENDOR  the web-filter / classroom-monitoring / student-safety
  product they already run (GoGuardian, Securly, ...). Who you would displace.
  Blocksi is in the list too, so an existing customer is recognised, not pitched.
* ONE_TO_ONE_DEVICES    a 1:1 device program (Chromebooks, iPads, laptops).
  Every 1:1 school needs filtering and monitoring on every device.
* SAFETY_TECH_RFP       an open bid or RFP for filtering, student-safety
  monitoring, device management or E-rate services on their purchasing page.

A claim is only recorded when the page says it plainly; a wrong incumbent is
worse than none.
"""

import re
from html import unescape

# Product name -> pattern. Ambiguous words ("Bark", "Lightspeed") only count
# with the rest of the product's name or its web address.
VENDORS: dict[str, str] = {
    "GoGuardian": r"go\s?guardian",
    "Securly": r"securly",
    "Lightspeed Systems": r"lightspeed\s+(?:systems|filter|classroom|alert|digital\s+insight)|lightspeedsystems\.com",
    "Linewize": r"linewize",
    "Gaggle": r"\bgaggle\b",
    "ContentKeeper": r"content\s?keeper",
    "iboss": r"\biboss\b",
    "Netsweeper": r"netsweeper",
    "Smoothwall": r"smoothwall",
    "Impero": r"\bimpero\b",
    "Hapara": r"hapara",
    "Bark for Schools": r"bark\s+for\s+schools|bark\.us/schools",
    "Cisco Umbrella": r"cisco\s+umbrella",
    "FortiGuard": r"forti(?:guard|gate)",
    "Deledao": r"deledao",
    "Blocksi": r"blocksi",
}
_VENDOR_RES = {name: re.compile(pat, re.I) for name, pat in VENDORS.items()}
_PRODUCT_CONTEXT = re.compile(
    r"filter|monitor|safety|safe\b|classroom|management|chromebook|device|"
    r"internet|cipa|block|alert|student", re.I)

_DEVICE_WORDS = {"Chromebook": r"chromebooks?", "iPad": r"ipads?",
                 "laptop": r"laptops?|macbooks?|notebooks?"}
_ONE_TO_ONE = re.compile(
    r"\b(?:1\s*:\s*1|1\s*-\s*to\s*-\s*1|1\s+to\s+1|one[\s-]to[\s-]one)\b", re.I)
_DEVICE_CONTEXT = re.compile(
    r"device|chromebook|ipad|laptop|technology|initiative|program|student|tablet|"
    r"digital\s+learning", re.I)
_CHROMEBOOK_PROGRAM = re.compile(
    r"(?:chromebooks?|ipads?)[^.]{0,80}(?:distribution|take[\s-]?home|check[\s-]?out|"
    r"insurance|handbook|loaner|repair|agreement|issued|each\s+student|every\s+student|"
    r"all\s+students)|(?:distribution|take[\s-]?home|check[\s-]?out|insurance|handbook|"
    r"loaner|issued|each\s+student|every\s+student|all\s+students)[^.]{0,80}"
    r"(?:chromebooks?|ipads?)", re.I)

_SOLICITATION = re.compile(
    r"\b(?:rfp|rfq|rfi|itb|bid|bids|proposal|proposals|solicitation|quote)\b|"
    r"request\s+for\s+(?:proposals?|quotes?|bids?|information)|invitation\s+to\s+bid", re.I)
_SAFETY_TOPIC = re.compile(
    r"(?:web|content|internet|network)\s*[- ]?filter|filtering|student\s+safety|"
    r"safety\s+(?:monitoring|management|platform|software)|threat\s+detection|"
    r"self[\s-]?harm|classroom\s+(?:management|monitoring)|monitoring\s+software|"
    r"online\s+safety", re.I)
_DEVICE_TOPIC = re.compile(
    r"device\s+management|\bmdm\b|chromebooks?|\b1\s*:\s*1\b|e[\s-]?rate|"
    r"google\s+admin|cybersecurity|cyber\s+security", re.I)


def _plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"(?s)<[^>]+>", " ", fragment))).strip()


def _text(html: str) -> str:
    return _plain(html)


def incumbent_vendors(pages: list[str]) -> list[tuple[str, float]]:
    """Filtering / monitoring / safety products named on the school's pages.

    0.85 when the name sits next to words about what the product does,
    0.6 for a bare mention (it may be a news item or a former vendor).
    """
    best: dict[str, float] = {}
    for html in pages:
        text = _text(html)
        # Links to the vendor's site count as naming it.
        hrefs = " ".join(re.findall(r'(?i)href=["\']([^"\']+)["\']', html))
        for name, rx in _VENDOR_RES.items():
            for m in rx.finditer(text):
                around = text[max(0, m.start() - 120): m.end() + 120]
                conf = 0.85 if _PRODUCT_CONTEXT.search(around) else 0.6
                best[name] = max(best.get(name, 0.0), conf)
            if name not in best and rx.search(hrefs) and name not in ("Bark for Schools",):
                best[name] = 0.6
    return sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))


def one_to_one_program(pages: list[str]) -> tuple[str, float] | None:
    """("1:1 Chromebook", 0.9): a 1:1 device program, with the device when named."""
    for html in pages:
        text = _text(html)
        for m in _ONE_TO_ONE.finditer(text):
            # The same sentence, so "the score was 1:1. Bring a laptop." is not a program.
            start = max(text.rfind(". ", 0, m.start()), text.rfind("? ", 0, m.start()), -2) + 2
            ends = [i for i in (text.find(". ", m.end()), text.find("? ", m.end())) if i >= 0]
            around = text[start: min(ends) if ends else len(text)]
            if _DEVICE_CONTEXT.search(around):
                device = next((d for d, pat in _DEVICE_WORDS.items()
                               if re.search(pat, around, re.I)), "")
                return (f"1:1 {device}".strip(), 0.9)
    for html in pages:
        text = _text(html)
        m = _CHROMEBOOK_PROGRAM.search(text)
        if m:
            device = "iPad" if re.search("ipad", m.group(0), re.I) else "Chromebook"
            return (f"{device} program", 0.7)
    return None


def safety_solicitations(html: str, limit: int = 3) -> list[tuple[str, float]]:
    """Open bids and RFPs about filtering, student safety or device management.

    Reads the links and list items on a purchasing / bids page: each line that
    is a solicitation AND names one of those topics. A filtering or safety
    topic is 0.85, a device or E-rate one 0.7.
    """
    out: list[tuple[str, float]] = []
    seen: set[str] = set()
    for m in re.finditer(r"(?is)<(a|li|tr|h[2-5]|p)\b[^>]*>(.*?)</\1>", html):
        line = _plain(m.group(2))[:220]
        if len(line) < 12 or line.lower() in seen:
            continue
        if not _SOLICITATION.search(line):
            continue
        if _SAFETY_TOPIC.search(line):
            conf = 0.85
        elif _DEVICE_TOPIC.search(line):
            conf = 0.7
        else:
            continue
        seen.add(line.lower())
        out.append((line, conf))
        if len(out) >= limit:
            break
    return out
