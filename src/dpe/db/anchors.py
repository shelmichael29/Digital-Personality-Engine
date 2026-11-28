from dpe.ingest.fingerprint import anchor_set, holdout_overlap


def count_document(db, subject, signature):
    db.executemany("""INSERT INTO passage_anchor_counts VALUES(?,?,1)
        ON CONFLICT(subject_id,anchor) DO UPDATE SET documents=documents+1""",
        ((subject,str(a)) for a in anchor_set(signature)))


def overlap(db, subject, left, nleft, right, nright):
    def boilerplate(anchor):
        return db.execute("""SELECT 1 FROM passage_anchor_counts
            WHERE subject_id=? AND anchor=? AND documents>=2""",(subject,str(anchor))).fetchone() is not None
    return holdout_overlap(left,nleft,right,nright,boilerplate)
