"""SQL predicates shared by search, exchange display and evidence linking."""

VISIBLE_SOURCE = """s.is_holdout=0 AND NOT EXISTS (
    SELECT 1 FROM holdouts h WHERE h.subject_id=s.subject_id AND (
    h.source_key=s.source_key OR (h.url IS NOT NULL AND (h.url=s.canonical_url OR (s.url IS NOT NULL AND h.url=dpe_normalize_url(s.url)) OR EXISTS (
    SELECT 1 FROM source_urls u WHERE u.source_id=s.id AND u.url=h.url))) OR EXISTS (
    SELECT 1 FROM documents hd WHERE hd.source_id=s.id AND (h.sha256 IN (hd.sha256,hd.raw_sha256)
    OR dpe_overlap(CASE WHEN substr(hd.minhash3,1,1)='[' AND substr(h.minhash3,1,1)='{'
        THEN dpe_passage_signature((SELECT group_concat(text,' ') FROM
        (SELECT text FROM segments WHERE document_id=hd.id ORDER BY ordinal)))
        ELSE hd.minhash3 END,hd.shingles3,h.minhash3,h.shingles3) IS NOT NULL
    OR (h.minhash IS NOT NULL AND dpe_similar(h.minhash,hd.minhash))))))"""
VISIBLE_DOCUMENT = VISIBLE_SOURCE + """ AND s.rights_status NOT IN ('unknown','metadata_only')
    AND d.duplicate_of IS NULL"""
SUBJECT_SEGMENT = """g.duplicate_of IS NULL AND g.attribution_confidence <> 'low' AND
    ((d.media_format <> 'transcript' AND s.authored_by_subject=1 AND s.source_type NOT IN
      ('interview_transcript','lecture','podcast_episode','video'))
    OR (d.media_format='transcript' AND s.speaker_basis IN ('labeled','single_speaker_verified')
    AND v.is_subject=1 AND g.attribution_confidence IN ('verified','high')))"""
VISIBLE_EXCHANGE = VISIBLE_DOCUMENT + """ AND s.speaker_basis='labeled' AND NOT EXISTS (
    SELECT 1 FROM segments g LEFT JOIN speakers v ON v.id=g.speaker_id WHERE g.document_id=d.id
    AND g.ordinal BETWEEN first_prompt.ordinal AND last_answer.ordinal AND (
    g.attribution_confidence NOT IN ('verified','high') OR (g.ordinal>=first_answer.ordinal
    AND (v.is_subject IS NOT 1 OR g.duplicate_of IS NOT NULL))))"""
EXCHANGE_FROM = """ JOIN sources s ON s.id=x.source_id JOIN documents d ON d.id=x.document_id
    JOIN segments first_prompt ON first_prompt.id=x.prompt_first_segment
    JOIN segments first_answer ON first_answer.id=x.answer_first_segment
    JOIN segments last_answer ON last_answer.id=x.answer_last_segment
    JOIN speakers pv ON pv.id=first_prompt.speaker_id"""
SEGMENT_FROM = """ JOIN documents d ON d.id=g.document_id JOIN sources s ON s.id=g.source_id
    LEFT JOIN speakers v ON v.id=g.speaker_id"""
