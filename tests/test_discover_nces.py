"""NCES schools provider — federal K-12 directories, no network.

Public districts come from the Urban Institute API plus NCES's district file
(for websites); private schools from NCES's Private School Survey plus a
TinyFish lookup for each school's site. These tests fake all of it.
"""

import csv
import io
import json
import zipfile

import httpx
import pytest

from sellbird.collectors import discover as D


def _zip(rows):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("data.csv", buf.getvalue())
    return out.getvalue()


LEA_ZIP = _zip([
    {"LEAID": "0800001", "WEBSITE": "http://www.bigdistrict.k12.co.us"},
    {"LEAID": "0800002", "WEBSITE": "N"},                       # no site listed
    {"LEAID": "0800003", "WEBSITE": "smalldistrict.org"},       # no scheme
])


def _pss(**over):
    base = {"PPIN": "A1", "PINST": "SAINT ANNE ACADEMY", "PADDRS": "1 MAIN ST",
            "PCITY": "DENVER", "PSTABB": "CO", "PZIP": "80202", "PPHONE": "3035550100",
            "NUMSTUDS": "400", "LEVEL": "3"}
    return {**base, **over}


PSS_ZIP = _zip([
    _pss(),
    _pss(PPIN="A2", PINST="CEDAR RIDGE SCHOOL", NUMSTUDS="900"),
    _pss(PPIN="A3", PINST="TINY PRESCHOOL", LEVEL="4"),        # pre-K: not K-12
    _pss(PPIN="A4", PINST="OTHER STATE SCHOOL", PSTABB="TX"),
])

DISTRICTS = {"count": 4, "next": None, "results": [
    {"leaid": "0800001", "lea_name": "Big District", "agency_type": 1, "enrollment": 5000,
     "phone": "(303) 555-0001", "city_location": "DENVER", "state_location": "CO",
     "street_location": "1 ELM ST", "zip_location": "80202"},
    {"leaid": "0800002", "lea_name": "No Site District", "agency_type": 1, "enrollment": 9000,
     "city_location": "X", "state_location": "CO"},
    {"leaid": "0800003", "lea_name": "Small District", "agency_type": 7, "enrollment": 300,
     "city_location": "Y", "state_location": "CO"},
    {"leaid": "0800004", "lea_name": "Regional Service Agency", "agency_type": 4,
     "enrollment": 100, "city_location": "Z", "state_location": "CO"},
]}


@pytest.fixture
def nces(tmp_path, monkeypatch):
    provider = D.NcesSchools()
    monkeypatch.setattr(provider, "cache_dir", lambda: tmp_path)
    return provider


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _federal(request):
    url = str(request.url)
    if "educationdata.urban.org" in url:
        return httpx.Response(200, json=DISTRICTS) if "/2024/" in url else httpx.Response(404)
    if url.endswith("ccd_lea_029_2223_w_1a_083023.zip"):
        return httpx.Response(200, content=LEA_ZIP)
    if url.endswith("pss2122_pu_csv.zip"):
        return httpx.Response(200, content=PSS_ZIP)
    raise AssertionError(f"unexpected request {url}")


def test_places_become_states():
    s = D.NcesSchools.states
    assert s("Denver, CO") == ["CO"]
    assert s("Colorado") == ["CO"]
    assert s("West Virginia") == ["WV"]            # not also Virginia
    assert s("Washington, DC") == ["DC"]           # not Washington state
    assert s("Seattle, WA") == ["WA"]
    assert s("Canada") == s("United Kingdom") == s("Europe") == []
    assert len(s("United States")) == len(s("")) == 51


def test_phrase_picks_the_segment():
    seg = D.NcesSchools.segments
    assert seg("K-12 Public School Districts") == (True, False)
    assert seg("Private and Independent K-12 Schools (including faith-based/Episcopal "
               "and Catholic schools)") == (False, True)
    assert seg("K-12 schools") == (True, True)
    assert seg("International Schools") == (False, False)
    assert seg("Primary and Secondary Education (UK/European schools)") == (False, False)


@pytest.mark.asyncio
async def test_public_districts_have_sites_and_skip_non_districts(nces):
    async with _client(_federal) as client:
        out = await nces.fetch(client, {}, D.DiscoveryQuery(
            term="K-12 Public School Districts", location="Denver, CO"))
    # Largest first; no site, and a service agency, are left out.
    assert [b.name for b in out] == ["Big District", "Small District"]
    big, small = out
    assert big.domain == "bigdistrict.k12.co.us" and big.has_website is True
    assert big.external_id == "nces:lea:0800001" and big.provider == "nces"
    assert big.phone == "(303) 555-0001" and big.location == "Denver, CO"
    # The industry becomes the search phrase, an icp.industries entry, so the fit
    # score's sector match recognises it; enrolment is its own signal.
    assert big.category == "" and big.students == 5000 and big.campuses is None
    assert small.domain == "smalldistrict.org"      # scheme added


@pytest.mark.asyncio
async def test_district_limit_is_per_state_largest_first(nces):
    async with _client(_federal) as client:
        out = await nces.fetch(client, {}, D.DiscoveryQuery(
            term="public districts", location="CO", limit=1))
    assert [b.name for b in out] == ["Big District"]


@pytest.mark.asyncio
async def test_private_schools_need_a_tinyfish_key(nces):
    async with _client(_federal) as client:
        out = await nces.fetch(client, {}, D.DiscoveryQuery(
            term="Private K-12 Schools", location="CO"))
    assert out == []
    assert "TINYFISH_API_KEY" in nces.last_error


@pytest.mark.asyncio
async def test_private_schools_resolve_sites_and_remember_them(nces, monkeypatch, tmp_path):
    searches = []

    class FakeTinyFish:
        async def fetch(self, client, env, query):
            searches.append(query.term)
            if "Cedar Ridge" in query.term:
                return [D.Business(domain="niche.com", website="https://niche.com/x",
                                   raw_title="Cedar Ridge School"),
                        D.Business(domain="cedarridge.org",
                                   website="https://cedarridge.org/admissions",
                                   raw_title="Cedar Ridge School")]
            return [D.Business(domain="unrelated.com", website="https://unrelated.com")]

    monkeypatch.setitem(D.PROVIDERS, "tinyfish", FakeTinyFish())
    env = {"tinyfish_api_key": "k"}
    query = D.DiscoveryQuery(term="Private K-12 Schools", location="CO")

    async with _client(_federal) as client:
        out = await nces.fetch(client, env, query)
    # The pre-K school and the Texas school are never searched for; the
    # directory hit is skipped; a site that does not carry the name is rejected.
    assert len(searches) == 2
    assert [b.name for b in out] == ["Cedar Ridge School"]
    assert out[0].website == "https://cedarridge.org"      # home page, not inner page
    assert out[0].external_id == "nces:pss:A2" and out[0].category == "" and out[0].students == 900

    # Both answers, found and not found, are remembered: no repeat searches.
    cached = json.loads((tmp_path / "private_websites.json").read_text())
    assert cached == {"A2": "https://cedarridge.org", "A1": ""}
    searches.clear()
    async with _client(_federal) as client:
        again = await nces.fetch(client, env, query)
    assert searches == [] and [b.name for b in again] == ["Cedar Ridge School"]


@pytest.mark.asyncio
async def test_exhausted_tinyfish_stops_the_run_and_keeps_progress(nces, monkeypatch, tmp_path):
    class Exhausted:
        async def fetch(self, client, env, query):
            raise D.ProviderExhausted("TinyFish allows 500 searches an hour")

    monkeypatch.setitem(D.PROVIDERS, "tinyfish", Exhausted())
    async with _client(_federal) as client:
        out = await nces.fetch(client, {"tinyfish_api_key": "k"}, D.DiscoveryQuery(
            term="Private K-12 Schools", location="CO"))
    assert out == []
    assert "500 searches" in nces.stop_reason     # the run reports it and stops


def test_it_is_in_the_menu_and_costs_nothing():
    row = next(r for r in D.provider_menu({}) if r["key"] == "nces")
    assert row["configured"] is True and row["needs_key"] is False
    q = [D.DiscoveryQuery(term="K-12", location="CO")]
    assert D.estimate_cost("nces", q) == 0.0


@pytest.mark.asyncio
async def test_one_failing_state_does_not_lose_the_others(nces):
    def handler(request):
        url = str(request.url)
        if "educationdata.urban.org" in url and "state_location=TX" in url:
            raise httpx.ReadTimeout("")
        if "educationdata.urban.org" in url:
            return httpx.Response(200, json=DISTRICTS)
        return _federal(request)

    async with _client(handler) as client:
        out = await nces.fetch(client, {}, D.DiscoveryQuery(
            term="public districts", location="CO and TX"))
    assert [b.name for b in out] == ["Big District", "Small District"]   # CO survived
    assert "1 of 2 states failed" in nces.last_error and "TX: ReadTimeout" in nces.last_error


@pytest.mark.asyncio
async def test_every_state_failing_still_raises_with_a_readable_message(nces):
    def handler(request):
        raise httpx.ReadTimeout("")

    async with _client(handler) as client:
        with pytest.raises(RuntimeError, match="CO: ReadTimeout"):
            await nces.fetch(client, {}, D.DiscoveryQuery(term="public districts", location="CO"))
