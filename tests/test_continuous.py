import sqlite3
from unittest.mock import Mock

from bs4 import BeautifulSoup
import pytest

import crawler
import database
import exporters
from harvesters.text_parser import extract_phones
from harvesters.web_extractor import TargetedWebExtractor
from normalizer import normalize_city


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(exporters, "CONTACTS_CSV_PATH", str(tmp_path / "contacts.csv"))
    monkeypatch.setattr(exporters, "PROJECTS_CSV_PATH", str(tmp_path / "projects.csv"))
    monkeypatch.setattr(crawler, "DIRECT_SITES", [])
    return crawler.LeadDiscoveryCrawler(str(tmp_path / "db.sqlite"))


def test_restart_after_114(bot):
    with sqlite3.connect(bot.db_path) as db:
        db.executemany("INSERT INTO contacts(id, entity_type, name, company, role, city, phone, email, social_handle, source_url, confidence, last_verified) VALUES (?, 'office', ?, '', '', '', '', '', '', '', '', '')",
                       [(str(i), f"Existing office {i}") for i in range(114)])
    bot.search_harvester.search_query = Mock(return_value=[])
    options = dict(max_telegram_channels=0, streak_limit=1, max_frontier_items=0)
    assert bot.run(**options)["total_contacts_in_cache"] == 114
    resumed = crawler.LeadDiscoveryCrawler(bot.db_path)
    resumed.search_harvester.search_query = Mock(return_value=[
        dict(title="Quartz Architects", href="https://quartz.example", body="Dubai architecture office hello@quartz.example")])
    result = resumed.run(max_passes=1, **options)
    assert resumed.search_harvester.search_query.call_args.args[0] == crawler.SEED_QUERIES[1]["q"]
    assert result["total_contacts_in_cache"] == 115
    assert resumed.run(max_passes=1, **options)["new_entities_this_run"] == 0


def test_nested_navigation_and_contact(bot):
    site = "https://design.example"
    pages = {
        site: '<nav><a href="/members#top">Team</a></nav>',
        site+"/members": '<a href="/profile/12">Studio</a>',
        site+"/profile/12": '<a href="/xyz">تماس با ما</a>',
        site+"/xyz": '<title>Quartz Architects</title>Dubai<footer><a href="mailto:info@quartz.example">Contact</a></footer>',
    }
    bot.web_extractor.fetch_page = lambda url: (url, BeautifulSoup(pages[url], "html.parser"))
    database.add_frontier_urls([dict(url=site)], bot.db_path)
    for _ in pages:
        result = bot.run(max_passes=0, max_telegram_channels=0)
    assert result["total_contacts_in_cache"] == 1
    assert database.get_all_contacts(bot.db_path)[0].email == "info@quartz.example"


def test_retry_and_fairness(bot):
    database.add_frontier_urls([dict(url=str(i)) for i in range(20)] + [dict(url="deep", depth=3)], bot.db_path)
    assert [row["url"] for row in database.get_pending_frontier(2, bot.db_path)] == ["0", "deep"]
    database.update_frontier_status("deep", "failed", bot.db_path)
    assert len(database.get_pending_frontier(30, bot.db_path)) == 20
    with sqlite3.connect(bot.db_path) as db:
        db.execute("UPDATE frontier SET visited_at='2001-01-01' WHERE url='deep'")
    assert len(database.get_pending_frontier(30, bot.db_path)) == 21


def test_retry_empty_cycle_then_stop(bot):
    stop = Mock()
    stop.is_set.side_effect = [False, False, False, True]
    bot.run = Mock(side_effect=[TimeoutError(), dict(cancelled=False, new_entities_this_run=0)])
    done = Mock()
    result = bot.run_continuously(stop_event=stop, log_fn=Mock(), on_cycle=done)
    assert result["cancelled"] and done.call_count == 1
    assert stop.wait.call_count == 2


def test_regional_contacts():
    assert normalize_city("Architecture firm in Baghdad") == "Baghdad"
    assert extract_phones("+971 4 123 4567 and +964 770 123 4567") == ["+97141234567", "+9647701234567"]
    with pytest.raises(ValueError):
        TargetedWebExtractor().fetch_page("http://127.0.0.1/contact")


def test_directory_isolation(bot):
    url = "https://www.caoi.ir/en/firm/test.html"
    page = BeautifulSoup("""
        <title>Quartz Architects - Contemporary Architecture of Iran</title>
        <div class="item-page">Dubai project 09123333333 info@quartz.example
        <h4>Address</h4><div class="sppb-addon-text">Tehran</div>
        <h4>Tel</h4><div class="sppb-addon-text">+98 (0)21 - 22223333</div>
        <a href="https://quartz.example/">quartz.example</a></div>
        <footer>shared@directory.example</footer>""", "html.parser")
    bot.web_extractor.fetch_page = lambda _: (url, page)
    contacts, _, links = bot.web_extractor.extract_from_website(url)
    assert links == ["https://quartz.example/"]
    assert contacts[0].email == "info@quartz.example"
    assert contacts[0].phone == "02122223333"
    assert contacts[0].city == "Tehran"


def test_unrelated_result_and_generic_title(bot):
    url = "https://design.example/contact"
    page = BeautifulSoup("<title>Contact – Quartz Architects</title>Dubai info@quartz.example", "html.parser")
    bot.web_extractor.fetch_page = lambda _: (url, page)
    contacts, _, _ = bot.web_extractor.extract_from_website(url)
    assert contacts[0].name == "Quartz Architects"
    page.title.string = "Music videos"
    assert not bot.web_extractor.extract_from_website(url)[0]
