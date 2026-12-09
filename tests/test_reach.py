"""Choosing and reaching the right people: board pages, inbox scoring, "reach
via", searching for a published address, writing through the inbox."""

import asyncio
from types import SimpleNamespace

import pytest

from sellbird.collectors import people
from sellbird.fit import company_fit
from sellbird.register import reach_via
from tests.test_scout_decision_maker import site_scout, no_network  # noqa: F401


# ── phase 1: who counts ──

def test_a_title_that_starts_with_another_persons_name_is_stray():
    assert people.is_stray_title("Josh Wolman, Head of School, ex officio")
    assert not people.is_stray_title("Director of Technology, Special Services")


def test_board_pages_count_only_for_staff_roles():
    url = "https://school.org/people/board-of-trustees/"
    assert not people.counts_from_page(url, "Partner")
    assert people.counts_from_page(url, "Head of School")
    assert people.counts_from_page("https://school.org/people/faculty-directory/", "Partner")


def test_school_leaders_outrank_other_directors():
    assert people.owner_rank("Head of School") > people.owner_rank("Director of Student Services")
    assert people.owner_rank("Director of Technology") > people.owner_rank("Director of Student Services")


# ── phase 2: a general inbox is worth less than a named address ──

def _cfg():
    return SimpleNamespace(
        icp=SimpleNamespace(industries=["school"], titles=["Head of School"], hiring_signals=[]),
        compliance=SimpleNamespace(do_not_contact=[]))


CO = {"industry": "school", "domain": "s.org"}
INBOX = {"first_name": "", "title": "General inbox", "email": "info@s.org",
         "email_status": "published", "status": "new"}
NAMED = {"first_name": "Josh", "title": "Head of School", "email": "",
         "email_status": "none", "status": "new"}


def test_inbox_only_scores_below_a_named_published_address():
    inbox_score, inbox_why = company_fit(CO, [INBOX], [], _cfg())
    named_score, _ = company_fit(CO, [{**NAMED, "email": "j@s.org", "email_status": "published"}], [], _cfg())
    assert "general inbox" in inbox_why and "published email" not in inbox_why
    assert named_score - inbox_score >= 15 + 25 - 10 - 5


def test_named_without_address_plus_inbox_is_not_full_reachability():
    score, why = company_fit(CO, [NAMED, INBOX], [], _cfg())
    assert "general inbox" in why
    assert score == 20 + 30 + 10


# ── phase 3: reach via ──

def test_reach_via_names_the_decision_maker_behind_the_inbox():
    kind, text = reach_via([INBOX, NAMED])
    assert kind == "inbox"
    assert "info@s.org" in text and "Josh" in text and "no address published" in text


def test_reach_via_prefers_a_named_address():
    kind, text = reach_via([INBOX, {**NAMED, "email": "j@s.org", "email_status": "published"}])
    assert kind == "named" and "j@s.org" in text


def test_reach_via_unlisted_and_nothing():
    assert reach_via([NAMED])[0] == "unlisted"
    assert reach_via([]) == ("", "")


# ── phase 4: a search that must print the address beside the full name ──

def _search_scout(results, pages=None, budget=2):
    scout = site_scout(pages or {})
    scout.config.icp.published_email_searches = budget
    searched = []

    async def search(q):
        searched.append(q)
        return results

    scout._web_search = search
    scout.searched = searched
    return scout


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_search_accepts_an_address_printed_beside_the_name(no_network):
    s = _search_scout([("https://x.org/a.pdf", "Josh Wolman, Head of School - jwolman@s.org - 970-555-0100")])
    assert run(s._search_published_address("Josh", "Wolman", "s.org", "Head of School")) == "jwolman@s.org"


def test_search_refuses_other_domains_and_other_people(no_network):
    s = _search_scout([("https://x.org/a", "Josh Wolman - josh@gmail.com"),
                       ("https://x.org/b", "Josh Wolman is away." + " " * 400
                        + "Contact Anna Lee at alee@s.org.")])
    assert run(s._search_published_address("Josh", "Wolman", "s.org", "Head of School")) == ""


def test_search_reads_a_card_on_the_companys_own_page(no_network):
    html = ('<div><h3>Josh Wolman</h3><p>Head of School</p><a href="mailto:jw@s.org">mail</a></div>')
    s = _search_scout([("https://s.org/staff", "")], {"https://s.org/staff": html})
    assert run(s._search_published_address("Josh", "Wolman", "s.org", "Head of School")) == "jw@s.org"


def test_search_is_limited_to_buyers_and_the_budget(no_network):
    s = _search_scout([], budget=1)
    assert run(s._search_published_address("Lee", "Kim", "s.org", "Lead Teacher")) == ""
    assert s.searched == []
    run(s._search_published_address("Josh", "Wolman", "s.org", "Head of School"))
    run(s._search_published_address("Ann", "Bell", "s.org", "Superintendent"))
    assert len(s.searched) == 1
    off = _search_scout([], budget=0)
    run(off._search_published_address("Josh", "Wolman", "s.org", "Head of School"))
    assert off.searched == []


# ── phase 5: writing through the inbox ──

def test_writer_names_the_decision_maker_only_when_enabled():
    from sellbird.agents.writer import Writer
    lead = SimpleNamespace(first_name="Josh", title="Head of School", email="", status="new",
                           full_name=lambda: "Josh Wolman")

    async def contacts(cid):
        return [lead]

    w = Writer.__new__(Writer)
    w.state = SimpleNamespace(get_contacts_for_company=contacts)
    inbox = SimpleNamespace(company_id="c1")
    w.config = SimpleNamespace(writer=SimpleNamespace(address_named_via_inbox=False))
    assert run(w._named_decision_maker(inbox)) is None
    w.config = SimpleNamespace(writer=SimpleNamespace(address_named_via_inbox=True))
    assert run(w._named_decision_maker(inbox)) is lead
