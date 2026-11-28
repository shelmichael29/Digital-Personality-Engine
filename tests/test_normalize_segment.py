import pytest

from dpe.ingest.normalize import normalize


@pytest.mark.parametrize("fixture", ["sample", "turns"])
def test_06_normalized_offsets(fixture, request, cli, db):
    path = request.getfixturevalue(fixture)
    cli("import", path, "--max-chars", "18")
    for row in db.execute(
        "SELECT * FROM segments JOIN documents ON documents.id=document_id"
    ):
        text = normalize(path.with_name(row["original_filename"]).read_text())
        assert text[row["char_start"] : row["char_end"]] == row["text"]
        assert len(row["text"]) <= 18
    assert normalize("e\u0301  \r\n\r\n\r\n\r\n“x”") == "é\n\n\n“x”"


def test_07_heading_page_locator(sample, cli, db):
    cli("import", sample)
    rows = db.execute(
        "SELECT section,page_start,page_end,locator,text FROM segments ORDER BY ordinal"
    ).fetchall()
    assert rows[0][0] == "Bench notes" and "#" not in rows[0][4]
    assert tuple(rows[1][:4]) == ("Bench notes", 8, 8, "p. 8")
