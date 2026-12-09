"""Only a published address is ever used: no pattern guessing.

A person's address counts when the organisation's own site prints it in their
card (or spells it for their name). Everyone else named on the site is kept as
"named, no email": listed, never written to. Fake sites, no network.
"""

from types import SimpleNamespace

import pytest

import sellbird.agents.scout as scout_mod
from sellbird.collectors import people
from tests.test_scout_decision_maker import site_scout  # noqa: F401  (fixture helper)
from tests.test_scout_decision_maker import no_network  # noqa: F401  (fixture)

CARD = ('<div class="card"><h3>{name}</h3><p class="title">{title}</p>'
        '<a href="mailto:{addr}">Email</a></div>')


# ── pairing an address with the person whose card it sits in ──

def test_an_address_in_a_persons_card_is_theirs_whatever_its_spelling():
    html = (CARD.format(name="Dr. Thomas Welch", title="Superintendent", addr="twelch@salemk12.org") +
            CARD.format(name="Jennifer Doucette-Ly", title="Director", addr="jdoucette-ly@salemk12.org") +
            CARD.format(name="Chris O’Donnell", title="CTO", addr="codonnell@salemk12.org"))
    assert people.card_emails(html) == [
        ("twelch@salemk12.org", "thomas", "welch"),
        ("jdoucette-ly@salemk12.org", "jennifer", "doucette-ly"),
        ("codonnell@salemk12.org", "chris", "o’donnell")]


def test_a_block_holding_several_addresses_pairs_nobody():
    html = ('<ul><li><a href="mailto:a@x.org">Email</a></li><li><a href="mailto:b@x.org">Email</a></li></ul>'
            "<h3>Jane Roe</h3>")
    assert people.card_emails(html) == []


def test_plain_paragraph_cards_without_headings_work_too():
    html = ('<div><p>Jeff Dowd</p><p>Superintendent of Schools</p><p>207-475-1334</p>'
            '<p><a href="mailto:jdowd@kitteryschools.com"><span>jdowd@kitteryschools.com</span></a></p></div>')
    assert people.card_emails(html) == [("jdowd@kitteryschools.com", "jeff", "dowd")]


def test_personal_mailboxes_are_left_out():
    assert people.card_emails(CARD.format(name="Jane Roe", title="Head", addr="jane.roe@gmail.com")) == []


# ── the Scout: published, or nothing ──

PAGE = (CARD.format(name="Dr. Thomas Welch", title="Superintendent", addr="twelch@salemk12.org") +
        CARD.format(name="Jennifer Doucette-Ly", title="Director of Technology", addr="jdoucette-ly@salemk12.org") +
        CARD.format(name="Pat Unlisted", title="Principal", addr="") .replace('<a href="mailto:">Email</a>', ""))
TITLES = ["Superintendent", "Director of Technology", "Principal"]


def _grade(monkeypatch, verdict):
    async def fake(email, env=None):
        return verdict(email) if callable(verdict) else verdict
    monkeypatch.setattr(scout_mod, "verify_published_address", fake)


@pytest.mark.asyncio
async def test_published_addresses_are_used_and_the_rest_are_named_without_email(no_network, monkeypatch):
    _grade(monkeypatch, "guess")          # no verifier could decide: the site is the evidence
    scout = site_scout({"https://salemk12.org": PAGE}, titles=TITLES)
    contacts = await scout._contacts_from_company("c1", "salemk12.org", "Salem", "K-12")
    got = {p.last_name: (p.email, p.email_status) for p in contacts if not p.is_company_inbox}
    assert got == {"Welch": ("twelch@salemk12.org", "published"),
                   "Doucette-Ly": ("jdoucette-ly@salemk12.org", "published"),
                   "Unlisted": ("", "none")}
    assert scout.contact_stats == {"companies": 1, "with_email": 2, "without_email": 1}


@pytest.mark.asyncio
async def test_a_verifier_can_confirm_or_reject_a_published_address(no_network, monkeypatch):
    _grade(monkeypatch, lambda e: "invalid" if e.startswith("twelch") else "verified")
    scout = site_scout({"https://salemk12.org": PAGE}, titles=TITLES)
    contacts = await scout._contacts_from_company("c1", "salemk12.org", "Salem", "K-12")
    got = {p.last_name: p.email_status for p in contacts if not p.is_company_inbox}
    assert got["Welch"] == "invalid" and got["Doucette-Ly"] == "verified"


@pytest.mark.asyncio
async def test_one_name_in_two_cards_with_different_addresses_is_not_guessed_between(no_network, monkeypatch):
    _grade(monkeypatch, "guess")
    page = (CARD.format(name="Jane Roe", title="Principal", addr="a1@x.org") +
            CARD.format(name="Jane Roe", title="Principal", addr="b2@x.org"))
    scout = site_scout({"https://x.org": page}, titles=TITLES)
    contacts = await scout._contacts_from_company("c1", "x.org", "X", "K-12")
    assert [(p.email, p.email_status) for p in contacts if not p.is_company_inbox] == [("", "none")]


@pytest.mark.asyncio
async def test_a_blocked_site_is_counted_as_blocked(no_network):
    scout = site_scout({})
    scout._challenged = {"x.org"}
    await scout._contacts_from_company("c1", "x.org", "X", "K-12")
    assert scout.contact_stats == {"companies": 1, "blocked": 1}


@pytest.mark.asyncio
async def test_a_directory_embedded_from_a_subdomain_is_read(no_network, monkeypatch):
    _grade(monkeypatch, "guess")
    pages = {
        "https://westottawa.net": '<a href="/staff-directory/">Staff Directory</a>',
        "https://westottawa.net/staff-directory/": (
            '<h1>Staff Directory</h1>'
            '<iframe src="https://www.googletagmanager.com/ns.html?id=GTM-1"></iframe>'
            '<iframe src="https://wo-web-1.westottawa.net/phonebook/"></iframe>'),
        "https://wo-web-1.westottawa.net/phonebook/": CARD.format(
            name="Dr. Thomas Welch", title="Superintendent", addr="twelch@westottawa.net"),
    }
    scout = site_scout(pages, titles=TITLES)
    contacts = await scout._contacts_from_company("c1", "westottawa.net", "West Ottawa", "K-12")
    assert [(p.last_name, p.email, p.email_status) for p in contacts if not p.is_company_inbox] == [
        ("Welch", "twelch@westottawa.net", "published")]
    assert not any("googletagmanager" in u for u in scout.fetched)


# ── what the rest of Sellbird does with the new statuses ──

def test_published_is_deliverable_and_scores_like_verified():
    from sellbird import fit, gate, state
    assert "published" in gate.DELIVERABLE_STATUSES and "published" in state.WRITABLE_EMAIL_STATUSES
    assert fit.EMAIL_POINTS["published"] == fit.EMAIL_POINTS["verified"] == 25
    assert "none" not in state.WRITABLE_EMAIL_STATUSES and "guess" not in state.WRITABLE_EMAIL_STATUSES


def test_register_calls_a_company_with_a_published_address_ready():
    from sellbird.register import company_status
    p = {"status": "new", "email_status": "published", "title": "Superintendent"}
    assert company_status({"domain": "x.org"}, [p], [], [], [])[0] == "Ready"


# ── who is picked when a district names many people ──

def test_the_superintendent_and_technology_leads_outrank_other_chiefs_and_directors():
    rank = people.owner_rank
    assert rank("Superintendent of Schools") > rank("Chief Academic Officer") == rank("Director of Student Services")
    assert rank("Director of Information Technology") > rank("Chief Academic Officer")
    assert rank("Head of School") > rank("Director of Student Services")
    # An assistant to the superintendent is not the superintendent.
    assert rank("Executive Assistant, Superintendent") < rank("Chief Academic Officer")
    assert rank("Assistant Superintendent of Instruction") < rank("Superintendent")


@pytest.mark.parametrize("title", [
    "Superintendent's Office", "Principal’s Corner", "Superintendent's Message",
    "Superintendent's Welcome", "Letter From the Principal", "Superintendent's Updates"])
def test_page_sections_are_not_roles(title):
    assert people.is_section_title(title)


@pytest.mark.parametrize("title", [
    "Superintendent of Schools", "Chief of Staff, Superintendent's Office", "Director of Technology"])
def test_real_titles_are_not_sections(title):
    assert not people.is_section_title(title)


@pytest.mark.asyncio
async def test_a_superintendent_is_not_crowded_out_by_two_directors_and_a_heading_is_dropped(no_network, monkeypatch):
    _grade(monkeypatch, "guess")
    page = (CARD.format(name="Philip Peeples", title="Director of Student Services", addr="ppeeples@x.org") +
            CARD.format(name="Esperanza Arce", title="Chief Academic Officer", addr="earce@x.org") +
            CARD.format(name="Alejandro Ruvalcaba", title="Superintendent of Schools", addr="aruvalcaba@x.org") +
            "<h3>Say Something</h3><p>Superintendent's Office</p>")
    scout = site_scout({"https://x.org": page}, titles=["Superintendent", "Director", "Chief"])
    contacts = await scout._contacts_from_company("c1", "x.org", "X", "K-12")
    assert [(p.last_name, p.email_status) for p in contacts if not p.is_company_inbox][0] == ("Ruvalcaba", "published")
    assert all(p.last_name != "Something" for p in contacts)


# Edlio / Cloudflare sites hide the mailto: link as /cdn-cgi/l/email-protection#hex,
# and the address lives on the parent domain (k12.nd.us), not the school's subdomain.
def _cf(addr: str) -> str:
    key = 0x39
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in addr)


CF_PAGE = ('<table><tr><td><p><span>Jessica Geis</span></p><div>Superintendent/Lincoln Elementary Principal</div>'
           '<div><p><a href="/cdn-cgi/l/email-protection#{h}"><span class="__cf_email__" '
           'data-cfemail="{h}">[email&#160;protected]</span></a></p></div></td></tr></table>')


def test_a_cloudflare_protected_link_in_a_card_is_paired():
    html = CF_PAGE.format(h=_cf("jessica.geis@k12.nd.us"))
    assert people.card_emails(html) == [("jessica.geis@k12.nd.us", "jessica", "geis")]


@pytest.mark.asyncio
async def test_a_protected_address_on_the_parent_domain_is_published(no_network, monkeypatch):
    _grade(monkeypatch, "guess")
    html = CF_PAGE.format(h=_cf("jessica.geis@k12.nd.us"))
    scout = site_scout({"https://beach.k12.nd.us": html}, titles=["Superintendent"])
    contacts = await scout._contacts_from_company("c1", "beach.k12.nd.us", "BEACH 3", "K-12")
    assert [(p.last_name, p.email, p.email_status) for p in contacts if not p.is_company_inbox] == [
        ("Geis", "jessica.geis@k12.nd.us", "published")]
