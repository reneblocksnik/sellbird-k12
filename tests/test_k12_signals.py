"""K-12 signals: enrolment, incumbent filter vendor, 1:1 devices, safety RFPs.

Read from a school's own public pages (or federal data), and counted in the
company's fit score. No network.
"""

from types import SimpleNamespace

import pytest

from sellbird.collectors import discover as D
from sellbird.collectors import k12
from sellbird.collectors.profile import ProfileCollector
from sellbird.fit import company_fit
from sellbird.signals import SIGNAL_CATALOG

K12_CODES = {"ENROLLMENT", "SCHOOL_COUNT", "K12_INCUMBENT_VENDOR",
             "ONE_TO_ONE_DEVICES", "SAFETY_TECH_RFP"}


def test_catalog_has_the_k12_signals_with_valid_shape():
    by_code = {s["code"]: s for s in SIGNAL_CATALOG}
    assert K12_CODES <= set(by_code)
    for code in K12_CODES:
        sig = by_code[code]
        assert sig["category"] in ("discovery", "profile")
        assert sig["collector"] in ("discover", "profile")
        assert sig["value_type"] in ("num", "text", "bool")
    assert len({s["code"] for s in SIGNAL_CATALOG}) == len(SIGNAL_CATALOG)


# ── vendors ──

def test_vendor_named_next_to_what_it_does():
    page = "<p>Our students are protected by GoGuardian web filtering on every Chromebook.</p>"
    assert k12.incumbent_vendors([page]) == [("GoGuardian", 0.85)]


def test_vendor_found_by_link_and_bare_mention_is_weaker():
    linked = '<a href="https://www.securly.com/parents">Parents</a>'
    assert k12.incumbent_vendors([linked]) == [("Securly", 0.6)]
    assert k12.incumbent_vendors(["<p>Gaggle.</p>"]) == [("Gaggle", 0.6)]


def test_ambiguous_names_need_the_product_name():
    assert k12.incumbent_vendors(["<p>Bark loudly. Lightspeed travel. Dog bark.</p>"]) == []
    assert k12.incumbent_vendors(["<p>We use Lightspeed Systems Filter for students.</p>"]) \
        == [("Lightspeed Systems", 0.85)]


def test_blocksi_is_recognised():
    assert k12.incumbent_vendors(["<p>Blocksi web filter protects students</p>"]) \
        == [("Blocksi", 0.85)]


# ── 1:1 devices ──

def test_one_to_one_program_names_the_device():
    assert k12.one_to_one_program(["<p>Our 1:1 Chromebook initiative started in 2020.</p>"]) \
        == ("1:1 Chromebook", 0.9)
    assert k12.one_to_one_program(["<p>One-to-one iPad program for grades 3-8</p>"]) \
        == ("1:1 iPad", 0.9)


def test_device_handbook_is_a_weaker_yes_and_chatter_is_a_no():
    assert k12.one_to_one_program(
        ["<p>Chromebook insurance and take-home agreement for every student</p>"]) \
        == ("Chromebook program", 0.7)
    assert k12.one_to_one_program(["<p>Score was 1:1 at halftime. Bring a laptop.</p>"]) is None


# ── RFPs ──

def test_safety_rfps_are_read_from_a_purchasing_page():
    page = """
    <ul>
      <li><a href="/b1">RFP 24-07 Web Content Filtering and Student Safety Monitoring</a></li>
      <li><a href="/b2">Bid: Cafeteria Roof Replacement</a></li>
      <li><a href="/b3">RFP E-rate Category 2 network equipment</a></li>
      <li>Student safety week is in October</li>
    </ul>"""
    found = k12.safety_solicitations(page)
    assert [t for t, _ in found][0].startswith("RFP 24-07 Web Content Filtering")
    assert found[0][1] == 0.85
    assert found[1][0].startswith("RFP E-rate") and found[1][1] == 0.7
    assert len(found) == 2            # the roof and the awareness week are not RFPs on topic


# ── the profile collector ──

PAGES = {
    "https://dist.example": "<html>" + "x" * 600 + """
        <a href="/technology">Technology</a><a href="/bids">Bids</a></html>""",
    "https://dist.example/technology": "<html>" + "x" * 600 +
        "<p>Our 1:1 Chromebook program is protected by Securly web filtering.</p></html>",
    "https://dist.example/bids": "<html>" + "x" * 600 +
        "<ul><li><a href='/r'>RFP 9 Internet Filter and Student Safety Software</a></li></ul></html>",
}


def _collector(codes, pages):
    c = ProfileCollector(None, set(codes))

    async def get(url):
        return pages.get(url, "")
    c._get = get
    return c


@pytest.mark.asyncio
async def test_profile_collects_the_three_site_signals():
    c = _collector(K12_CODES, PAGES)
    rows = await c.profile_company("c1", "dist.example")
    by = {}
    for r in rows:
        by.setdefault(r["signal_code"], []).append(r)
    assert [r["value_text"] for r in by["K12_INCUMBENT_VENDOR"]] == ["Securly"]
    assert by["ONE_TO_ONE_DEVICES"][0]["value_text"] == "1:1 Chromebook"
    assert by["SAFETY_TECH_RFP"][0]["value_text"].startswith("RFP 9 Internet Filter")
    assert by["SAFETY_TECH_RFP"][0]["evidence_url"] == "https://dist.example/bids"
    # Enrolment is the discovery stage's, never the profile's.
    assert "ENROLLMENT" not in by


@pytest.mark.asyncio
async def test_a_clean_scan_records_none_found_and_unconfirmed_signals_are_skipped():
    bare = {"https://dist.example": "<html>" + "x" * 600 + "</html>"}
    rows = await _collector(K12_CODES, bare).profile_company("c1", "dist.example")
    closing = {r["signal_code"]: r for r in rows}
    for code in ("K12_INCUMBENT_VENDOR", "ONE_TO_ONE_DEVICES", "SAFETY_TECH_RFP"):
        assert closing[code]["value_num"] == 0 and closing[code]["value_text"] == ""
    only = await _collector({"ONE_TO_ONE_DEVICES"}, PAGES).profile_company("c1", "dist.example")
    assert {r["signal_code"] for r in only} == {"ONE_TO_ONE_DEVICES"}


# ── discovery records enrolment ──

def test_enrolment_and_school_count_are_recorded_when_confirmed():
    biz = D.Business(name="Big", domain="big.k12.us", students=5000, campuses=12,
                     provider="nces", source_url="u")
    rows = D._observations(biz, "c1", {"ENROLLMENT", "SCHOOL_COUNT"}, "run")
    assert {r["signal_code"]: r["value_num"] for r in rows} == {
        "ENROLLMENT": 5000.0, "SCHOOL_COUNT": 12.0}
    assert D._observations(biz, "c1", set(), "run") == []


# ── fit ──

def _cfg():
    return SimpleNamespace(
        icp=SimpleNamespace(industries=["K-12 Public School Districts"],
                            titles=["Director of Technology"], hiring_signals=[]),
        compliance=SimpleNamespace(do_not_contact=[]))


DISTRICT = {"id": "c", "name": "Big", "domain": "big.k12.us",
            "industry": "K-12 Public School Districts"}
PERSON = {"first_name": "Ann", "title": "Director of Technology",
          "email_status": "verified", "status": "new"}


def _obs(code, text="", num=None, at="2026-12-01"):
    return {"signal_code": code, "value_text": text, "value_num": num, "observed_at": at}


def test_k12_signals_raise_the_buying_score():
    base, _ = company_fit(DISTRICT, [PERSON], [], _cfg())
    assert base == 75
    score, reasons = company_fit(DISTRICT, [PERSON], [
        _obs("K12_INCUMBENT_VENDOR", "Securly"), _obs("ONE_TO_ONE_DEVICES", "1:1 Chromebook", 1)],
        _cfg())
    assert score == 100 and "uses Securly today" in reasons and "1:1 Chromebook" in reasons
    score, reasons = company_fit(DISTRICT, [PERSON],
                                 [_obs("SAFETY_TECH_RFP", "RFP 9 Filtering")], _cfg())
    assert score == 100 and reasons[-1] == "open RFP: RFP 9 Filtering"


def test_existing_customer_gets_no_competitor_points_and_a_closed_rfp_scores_nothing():
    score, reasons = company_fit(DISTRICT, [PERSON], [_obs("K12_INCUMBENT_VENDOR", "Blocksi")],
                                 _cfg())
    assert score == 75 and "already uses Blocksi" in reasons
    closed = [_obs("SAFETY_TECH_RFP", "RFP 9", at="2026-11-01"),
              _obs("SAFETY_TECH_RFP", "", 0, at="2026-12-01")]
    assert company_fit(DISTRICT, [PERSON], closed, _cfg())[0] == 75
