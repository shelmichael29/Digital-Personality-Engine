import csv
import json
import random
from time import perf_counter

import pytest

from dpe.catalog import CATALOG_COLUMNS
from dpe.ingest.normalize import digest
from test_corpus_intake import BATCH, SID


@pytest.mark.slow
def test_66_bulk_performance(tmp_path,db,cli, capsys):
    cli("subject","add","--id",SID,"--name","Synthetic benchmark")
    template = json.loads((BATCH/"sources/SYN-C/manifest.json").read_text())
    rng = random.Random(66)
    words = [f"word{i}" for i in range(2048)]
    with (tmp_path/"catalog.csv").open("w",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=CATALOG_COLUMNS)
        writer.writeheader()
        for i in range(300):
            key = f"PERF-{i:03}"
            folder = tmp_path/"sources"/key
            folder.mkdir(parents=True)
            template["source"].update(source_key=key,url=f"https://fixture.invalid/perf/{i}",
                                      rights_status="owned_licensed")
            (folder/"manifest.json").write_text(json.dumps(template))
            body = "SUBJ: " + " ".join(rng.choices(words,k=15000))
            (folder/"transcript.txt").write_text(body)
            writer.writerow({"source_key":key,"url":template["source"]["url"],"sha256":digest(body),
                             "word_count":15000,"completeness":"full"})
    start = perf_counter()
    assert cli("intake","validate",tmp_path)["valid"]
    assert cli("intake","import",tmp_path,"--subject",SID)["imported"] == 300
    elapsed = perf_counter()-start
    with capsys.disabled():
        print(f"\n300 sources x 15,000 words: validate + import = {elapsed:.2f} seconds")
    assert elapsed < 120
