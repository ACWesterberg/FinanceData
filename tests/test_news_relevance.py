"""The trigger scan must not see old or unrelated articles (2026-12-22: a
month-old Times of India crime story alerted on KAR.ST)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from financedata import news
from financedata.cache import DataCache


def _ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")


def test_query_uses_the_company_name_not_a_short_stem():
    assert news.newsapi_query("KAR.ST", "Karnov Group AB (publ)") == '"Karnov Group"'
    assert news.newsapi_query("MSAB-B.ST", "Micro Systemation AB") == '"Micro Systemation" OR MSAB'
    assert news.newsapi_query("VOLV-B.ST", "Volvo B") == '"Volvo" OR VOLV'
    assert news.newsapi_query("MIPS.ST", "MIPS AB") == '"MIPS"'


def test_query_falls_back_to_the_stem_without_a_name():
    assert news.newsapi_query("KAR.ST") == "KAR"
    assert news.newsapi_query("AAPL", "") == "AAPL"


def test_newsapi_articles_that_do_not_name_the_company_are_dropped(monkeypatch):
    queries = []

    def fake_newsapi(query, max_age_hours=48, page_size=20):
        queries.append(query)
        return [
            {"headline": "Man bludgeons wife to death over affair suspicion in Prayagraj, held",
             "summary": "Police said the accused, Kar Singh, was arrested.", "published_at": _ago(1)},
            {"headline": "Karnov wins Danish court contract", "summary": "", "published_at": _ago(1)},
            {"headline": "Legal publishers rally", "summary": "Shares in Karnov rose 4%.",
             "published_at": _ago(1)},
        ]

    monkeypatch.setattr(news, "fetch_newsapi", fake_newsapi)
    monkeypatch.setattr(news, "newsapi_available", lambda: True)
    result = news.get_news(["KAR.ST"], feeds=[], names={"KAR.ST": "Karnov Group AB"})
    assert queries == ['"Karnov Group"']
    assert [a["headline"] for a in result["KAR.ST"]] == [
        "Karnov wins Danish court contract", "Legal publishers rally"]


def test_yahoo_fallback_articles_that_do_not_name_the_company_are_dropped(monkeypatch):
    monkeypatch.setattr(news, "fetch_yfinance_news", lambda ticker, limit=10: [
        {"headline": "Deutsche Konsum Real Estate (XTER:DKG) Q4 FFO Up 53%", "summary": ""},
        {"headline": "MSAB lands police forensics order", "summary": ""},
    ])
    result = news.get_news(["MSAB-B.ST"], feeds=[], names={"MSAB-B.ST": "Micro Systemation AB"},
                           use_newsapi=False, use_fallback=True)
    assert [a["headline"] for a in result["MSAB-B.ST"]] == ["MSAB lands police forensics order"]


def test_a_name_made_of_short_words_still_matches(monkeypatch):
    monkeypatch.setattr(news, "fetch_yfinance_news", lambda ticker, limit=10: [
        {"headline": "BW LPG Limited Q3 2026 Earnings Call Summary", "summary": ""},
        {"headline": "Tanker rates slide", "summary": ""},
    ])
    result = news.get_news(["BWLPG.OL"], feeds=[], names={"BWLPG.OL": "BW LPG Ltd"},
                           use_newsapi=False, use_fallback=True)
    assert [a["headline"] for a in result["BWLPG.OL"]] == ["BW LPG Limited Q3 2026 Earnings Call Summary"]


def test_articles_are_kept_when_there_is_nothing_to_check_against(monkeypatch):
    monkeypatch.setattr(news, "fetch_yfinance_news", lambda ticker, limit=10: [
        {"headline": "Something general", "summary": ""}])
    result = news.get_news(["KAR.ST"], feeds=[], use_newsapi=False, use_fallback=True)
    assert len(result["KAR.ST"]) == 1


def test_newsapi_description_is_kept_as_the_summary(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"articles": [{"title": "Legal publishers rally", "url": "https://example.test/a",
                                  "description": "<p>Shares in Karnov rose 4%.</p>",
                                  "publishedAt": "2026-12-22T08:00:00Z", "source": {"name": "Example"}}]}

    monkeypatch.setenv("NEWS_API_KEY", "test")
    monkeypatch.setattr(news.httpx, "get", lambda *args, **kwargs: Response())
    assert news.fetch_newsapi('"Karnov Group"')[0]["summary"] == "Shares in Karnov rose 4%."


def test_stale_fallback_keeps_to_the_requested_window(monkeypatch, tmp_path: Path):
    cache = DataCache(tmp_path / "cache.db")
    cache.save_news("KAR.ST", [
        {"headline": "a month old", "published_at": _ago(24 * 30)},
        {"headline": "newsapi style, a month old",
         "published_at": (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")},
        {"headline": "two hours old", "published_at": _ago(2)},
    ])
    monkeypatch.setattr("financedata.cache.get_cache", lambda: cache)

    def rate_limited(*args, **kwargs):
        news._record_provider("newsapi", "rate_limited", ticker="KAR.ST", warning="HTTP 429")
        return {}

    monkeypatch.setattr(news, "get_news", rate_limited)
    result = news.get_news_cached_with_provenance(
        ["KAR.ST"], feeds=[], max_age_hours=8, use_fallback=False, force_refresh=True)
    assert [a["headline"] for a in result.items["KAR.ST"]] == ["two hours old"]
    assert result.provenance["KAR.ST"].cache_state == "stale_fallback"


def test_stale_fallback_with_nothing_in_the_window_returns_nothing(monkeypatch, tmp_path: Path):
    cache = DataCache(tmp_path / "cache.db")
    cache.save_news("KAR.ST", [{"headline": "a month old", "published_at": _ago(24 * 30)}])
    monkeypatch.setattr("financedata.cache.get_cache", lambda: cache)

    def failing_feed(*args, **kwargs):
        news._record_provider("rss:one", "failure", warning="malformed")
        return {}

    monkeypatch.setattr(news, "get_news", failing_feed)
    result = news.get_news_cached_with_provenance(
        ["KAR.ST"], feeds=["one"], max_age_hours=8, use_newsapi=False, use_fallback=False,
        force_refresh=True)
    assert result.items == {}
    assert result.provenance["KAR.ST"].cache_state == "provider_failure"

    monkeypatch.setattr(news, "get_news", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    result = news.get_news_cached_with_provenance(
        ["KAR.ST"], feeds=["one"], max_age_hours=8, force_refresh=True)
    assert result.items == {}
    assert result.provenance["KAR.ST"].cache_state == "provider_failure"
