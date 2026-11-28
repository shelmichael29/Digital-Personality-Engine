CREATE TABLE passage_anchor_counts(subject_id TEXT NOT NULL REFERENCES subjects, anchor TEXT NOT NULL, documents INTEGER NOT NULL CHECK(documents>0), PRIMARY KEY(subject_id,anchor)) WITHOUT ROWID;
