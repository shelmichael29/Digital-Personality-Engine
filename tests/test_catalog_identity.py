from dpe.catalog import CATALOG_COLUMNS, catalog_header_errors
from dpe.urls import normalize_url


def test_catalog_header_accepts_reordered_columns():
    assert len(CATALOG_COLUMNS) == 23
    assert catalog_header_errors(list(reversed(CATALOG_COLUMNS))) == []


def test_catalog_header_reports_all_defects():
    header = [*CATALOG_COLUMNS[1:], "notes", "extra"]
    assert set(catalog_header_errors(header)) == {
        "missing column source_key",
        "duplicate column 'notes'",
        "unexpected column 'extra'",
    }


def test_video_url_forms_share_one_identity():
    canonical = "https://www.youtube.com/watch?v=synthetic"
    for url in (
        canonical,
        "https://youtu.be/synthetic?utm_medium=example",
        "https://youtube.com/shorts/synthetic#part",
        "https://YouTube.com/watch?utm_source=fixture&v=synthetic",
    ):
        assert normalize_url(url) == canonical


def test_other_urls_keep_meaningful_parameters():
    assert normalize_url("HTTPS://EXAMPLE.ORG/a?x=2&utm_campaign=a#b") == (
        "https://example.org/a?x=2"
    )
