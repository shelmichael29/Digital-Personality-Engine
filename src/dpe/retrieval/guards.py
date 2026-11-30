"""SQL predicates shared by search, exchange display and evidence linking."""

NOT_HOLDOUT = """s.is_holdout=0 AND NOT EXISTS (
    SELECT 1 FROM holdouts h WHERE h.subject_id=s.subject_id AND (
    h.source_key=s.source_key OR (h.url IS NOT NULL AND (h.url=s.canonical_url OR (s.url IS NOT NULL AND h.url=dpe_normalize_url(s.url)) OR EXISTS (
    SELECT 1 FROM source_urls u WHERE u.source_id=s.id AND u.url=h.url))) OR EXISTS (
    SELECT 1 FROM documents hd WHERE hd.source_id=s.id AND (h.sha256 IN (hd.sha256,hd.raw_sha256)
    OR dpe_overlap(s.subject_id,hd.minhash3,hd.shingles3,h.minhash3,h.shingles3) IS NOT NULL
    OR (h.minhash IS NOT NULL AND dpe_similar(h.minhash,hd.minhash))))))"""
VISIBLE_TO_VIEWER = """(s.source_type <> 'personal_recording' OR EXISTS (
    SELECT 1 FROM viewers viewer WHERE viewer.viewer_key=dpe_viewer()
    AND (viewer.role='owner' OR EXISTS (
        SELECT 1 FROM source_audience audience WHERE audience.source_id=s.id
        AND (audience.viewer_key=viewer.viewer_key OR EXISTS(
            SELECT 1 FROM group_members member WHERE member.group_key=audience.group_key
            AND member.viewer_key=viewer.viewer_key))))))"""


def consent_sql(person, scope):
    return f"""coalesce((SELECT ce.action FROM persons cp JOIN consent_events ce
        ON ce.subject_id=cp.subject_id AND ce.person_key=cp.person_key
        WHERE cp.id={person} AND ce.scope='{scope}' ORDER BY ce.id DESC LIMIT 1),'revoke')='grant'"""


VISIBLE_SOURCE = NOT_HOLDOUT + " AND " + VISIBLE_TO_VIEWER
VISIBLE_SEGMENT = f"""(s.source_type <> 'personal_recording' OR (
    NOT EXISTS(SELECT 1 FROM quarantine WHERE segment_id=g.id AND state='discarded')
    AND (dpe_external()=0 OR {consent_sql('v.person_id', 'transfer')})
    AND (v.is_subject IS NOT 1 OR {consent_sql('v.person_id', 'persona_use')})))"""
VISIBLE_DOCUMENT = VISIBLE_SOURCE + """ AND s.rights_status NOT IN ('unknown','metadata_only')
    AND d.duplicate_of IS NULL"""
SUBJECT_SEGMENT = """g.duplicate_of IS NULL AND g.attribution_confidence <> 'low' AND
    ((d.media_format <> 'transcript' AND s.authored_by_subject=1 AND s.source_type NOT IN
      ('interview_transcript','lecture','podcast_episode','video'))
    OR (d.media_format='transcript' AND s.speaker_basis IN ('labeled','single_speaker_verified')
    AND v.is_subject=1 AND g.attribution_confidence IN ('verified','high')))""" + " AND " + VISIBLE_SEGMENT
VISIBLE_PRINCIPLE_EVIDENCE = f"""({VISIBLE_SOURCE}) AND (s.source_type<>'personal_recording' OR
    (e.segment_id IS NOT NULL AND ({VISIBLE_DOCUMENT}) AND ({SUBJECT_SEGMENT})))"""
VISIBLE_EXCHANGE = VISIBLE_DOCUMENT + f""" AND s.speaker_basis='labeled' AND NOT EXISTS (
    SELECT 1 FROM segments g LEFT JOIN speakers v ON v.id=g.speaker_id WHERE g.document_id=d.id
    AND g.ordinal BETWEEN first_prompt.ordinal AND last_answer.ordinal AND (
    NOT ({VISIBLE_SEGMENT}) OR g.attribution_confidence NOT IN ('verified','high') OR (g.ordinal>=first_answer.ordinal
    AND (v.is_subject IS NOT 1 OR g.duplicate_of IS NOT NULL))))"""
EXCHANGE_FROM = """ JOIN sources s ON s.id=x.source_id JOIN documents d ON d.id=x.document_id
    JOIN segments first_prompt ON first_prompt.id=x.prompt_first_segment
    JOIN segments first_answer ON first_answer.id=x.answer_first_segment
    JOIN segments last_answer ON last_answer.id=x.answer_last_segment
    JOIN speakers pv ON pv.id=first_prompt.speaker_id"""
SEGMENT_FROM = """ JOIN documents d ON d.id=g.document_id JOIN sources s ON s.id=g.source_id
    LEFT JOIN speakers v ON v.id=g.speaker_id"""
