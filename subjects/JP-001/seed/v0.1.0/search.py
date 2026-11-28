"""Search the seed corpus: python search.py responsibility"""
import sqlite3, sys, re
from pathlib import Path
terms=re.findall(r"\w+", " ".join(sys.argv[1:]))
if not terms: raise SystemExit("Usage: python search.py <search terms>")
query=" OR ".join('"'+t+'"' for t in terms)
with sqlite3.connect(Path(__file__).with_name("knowledge.sqlite")) as db:
    for row in db.execute("SELECT p.id,p.topic,p.summary,p.status,p.caveat FROM principle_search f JOIN principles p ON p.id=f.id WHERE principle_search MATCH ? ORDER BY bm25(principle_search) LIMIT 8",(query,)):
        print(" | ".join(row))
        for s in db.execute("SELECT s.id,s.title,s.url FROM sources s JOIN evidence e ON s.id=e.source_id WHERE e.principle_id=?",(row[0],)):
            print("  "+" | ".join(s))
