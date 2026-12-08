"""Page furniture read as people: dropped automatically, plus the user's exclude list."""

import pytest

from sellbird.collectors import people
from tests.test_published_emails import CARD, _grade
from tests.test_scout_decision_maker import no_network, site_scout  # noqa: F401


@pytest.mark.parametrize("heading", [
    "District Profile", "Finance Fridays", "Strategic Plan", "Administrative Structure",
    "Current Report", "District Librarian", "District Policies", "Superintendent's Vlog",
    "Guiding Principles", "Van Bio", "Say Something"])
def test_headings_are_not_names(heading):
    assert people.split_person_name(heading) is None


@pytest.mark.parametrize("name", [
    "Alejandro Ruvalcaba", "Khaleelah Lewis-Wilkins", "Chris O’Donnell", "Quazi Jahangir",
    "Philip Peeples", "Dr. Thomas Welch", "Tom Wain"])
def test_real_names_still_are(name):
    assert people.split_person_name(name)


@pytest.mark.parametrize("title", [
    "Meet the Superintendent", "View Superintendent's Vlog", "Superintendent Vlog",
    "Published Superintendent Reports for the 2026-27 school year", "Board President",
    "School Board Member", "PTO President", "Parent Liaison", "Student Council Advisor",
    "Superintendent's Office", "Principal’s Corner"])
def test_titles_that_are_page_furniture_or_not_buyers(title):
    assert people.is_stray_title(title)


@pytest.mark.parametrize("title", [
    "Superintendent of Schools", "Director of Student Services", "Director of Technology",
    "Dean of Students", "Coordinator of Student Services", "Chief Technology Officer",
    "Executive Director of Instructional Technology", "Principal, River Elementary School",
    "Director of Safety and Security", "Head of School"])
def test_real_titles_are_kept(title):
    assert not people.is_stray_title(title)


def test_the_exclude_list_takes_phrases_and_regexes():
    ex = ["Catholic School Finder", "/^finance\\b/"]
    assert people.matches_exclusion("Cameron Casper | Founder | Catholic School Finder", ex)
    assert people.matches_exclusion("finance team | x", ex)
    assert not people.matches_exclusion("Jane Roe | Principal | Catholic Schools of Denver", ex)
    assert not people.matches_exclusion("anything", [])
    assert not people.matches_exclusion("anything", ["/(unclosed/"])      # a bad regex is ignored


@pytest.mark.asyncio
async def test_the_scout_applies_both(no_network, monkeypatch):
    _grade(monkeypatch, "guess")
    page = (CARD.format(name="Alejandro Ruvalcaba", title="Superintendent of Schools", addr="a@x.org") +
            CARD.format(name="Jonathan Eilert", title="Board President", addr="b@x.org") +
            CARD.format(name="Cora Vale", title="Director of Technology", addr="c@x.org") +
            "<h3>District Profile</h3><p>Superintendent</p>")
    scout = site_scout({"https://x.org": page}, titles=["Superintendent", "President", "Director of Technology"])
    scout.config.icp.exclude = ["Vale"]
    contacts = await scout._contacts_from_company("c1", "x.org", "X", "K-12")
    assert [p.last_name for p in contacts if not p.is_company_inbox] == ["Ruvalcaba"]
