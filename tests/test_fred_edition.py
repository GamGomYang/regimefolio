import io
import json
import sqlite3

import pytest

import fetch_data as fetch

CSV = b"observation_date,T5YIE\n2025-03-28,2.0\n2025-03-31,2.1\n"


def page(series="T5YIE", value="2.1", day="2025-03-31", stamp="2025-03-31T16:00:00-05:00"):
    dataset = {"@type": "Dataset", "alternateName": series, "dateModified": stamp,
               "distribution": {"contentUrl": f"https://fred.stlouisfed.org/series/{series}"}}
    return (f'<script type="application/ld+json">{json.dumps(dataset)}</script>'
            f'{day}: <span class="series-meta-observation-value">{value}</span>').encode()


@pytest.mark.parametrize("body", [page(series="OTHER"), page(value="2.2"), page(day="2025-03-28"),
                                   page(stamp="2025-03-31"), page(stamp="2100-01-01T00:00Z"), b""])
def test_unmatched_evidence_preserves_unverified_csv(monkeypatch, body):
    monkeypatch.setattr(fetch, "urlopen", lambda url, **kw: io.BytesIO(body if "/series/" in url else CSV))
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(fetch.SCHEMA)
        with pytest.warns(RuntimeWarning, match="edition evidence unavailable"):
            fetch.refresh_fred_series(conn, "T5YIE")
        assert conn.execute("SELECT count(*) FROM fred_series").fetchone() == (2,)
        assert conn.execute("SELECT count(published_ns) FROM market_vintages").fetchone() == (0,)


def test_only_latest_matching_edition_is_recorded_once(monkeypatch):
    body = page()
    monkeypatch.setattr(fetch, "urlopen", lambda url, **kw: io.BytesIO(body if "/series/" in url else CSV))
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(fetch.SCHEMA)
        for _ in range(2):
            fetch.refresh_fred_series(conn, "T5YIE")
        assert conn.execute("SELECT day,value,published_ns FROM market_vintages WHERE published_ns IS NOT NULL").fetchall() == [
            ("2025-03-31", 2.1, fetch.utc("2025-03-31T21:00Z").value)]
        assert conn.execute("SELECT page FROM fred_edition_pages").fetchall() == [(body,)]
