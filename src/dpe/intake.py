import csv
import math
import re
from collections import Counter
from pathlib import Path

from dpe.warnings import warn
from dpe.catalog import catalog_header_errors
from dpe.errors import DPEError
from dpe.ingest.fingerprint import AUTO_DUPLICATE, POSSIBLE_DUPLICATE, scores, signature, signature3, similar
from dpe.ingest.importer import local_import
from dpe.ingest.manifest import validate
from dpe.ingest.normalize import decode, digest, normalize, read_bytes
from dpe.intake_policy import rights_file, source_urls


def inspect_batch(directory, db=None, subject=None):
    root = Path(directory)
    catalog = root / "catalog.csv"
    problems = []

    def report(file, key, field, reason, severity="error"):
        problems.append(dict(file=str(file),source_key=key,field=field,reason=reason,severity=severity))

    if catalog.is_symlink():
        raise DPEError(f"{catalog}: symlinks are not allowed")
    try:
        with catalog.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            for error in catalog_header_errors(reader.fieldnames or []):
                report(catalog, "", "header", error)
            rows = list(reader) if not problems else []
    except (OSError, ValueError, csv.Error) as exc:
        report(catalog, "", "catalog", str(exc))
        return [], problems
    if problems:
        return [], problems
    sources = root / "sources"
    if not sources.is_dir() or sources.is_symlink():
        report(sources, "", "sources", "expected a local sources directory")
        return [], problems
    folders = {p.name for p in sources.iterdir() if p.is_dir() or p.is_symlink()}
    keys = Counter(row.get("source_key") for row in rows)
    for key in sorted(folders - keys.keys()):
        report(sources / key,key,"source_key","folder has no catalog row")
    urls, fingerprints = {}, []
    prepared = []
    for row in rows:
        key = row["source_key"] or ""
        if None in row or None in row.values():
            report(catalog,key,"row","wrong column count")
            continue
        for field, converter in (("word_count", int), ("duration_min", float)):
            if row[field]:
                try:
                    number = converter(row[field])
                    if number < 0 or not math.isfinite(number):
                        raise ValueError
                except (ValueError, OverflowError):
                    report(catalog,key,field,"expected a finite nonnegative number")
        if row["completeness"] not in ("", "partial", "full"):
            report(catalog,key,"completeness","expected full or partial")
        if keys[key] > 1:
            report(catalog,key,"source_key","duplicate source key")
        if not key or key not in folders:
            report(catalog,key,"source_key","missing source folder")
            continue
        folder = sources / key
        path = folder / "manifest.json"
        if folder.is_symlink() or path.is_symlink():
            report(path,key,"path","symlink forbidden")
            continue
        try:
            manifest = validate(read_bytes(path),path,assess_rights=False)
            source = manifest["source"]
            if source["source_key"] != key or subject and subject != manifest["subject_id"]:
                raise DPEError("source_key/subject_id: catalog and manifest disagree")
            prepared.append((key,path,row))
            basis = source.get("speaker_basis")
            if basis == "unlabeled" and (row["speakers_count"] or row["subject_word_share"]):
                report(catalog,key,"speaker_basis","unmeasured values must be blank","warning")
            if (basis == "single_speaker_verified" and source["source_type"] == "lecture"
                    and re.search(r"\bEP\s+\d+\b|\|\s*\w",source["title"],re.I)):
                report(path,key,"speaker_basis","possible multi-speaker","warning")
            catalog_urls = dict(url=row["url"],alt_urls=[x.strip() for x in row["alt_urls"].split(";") if x.strip()])
            for url in source_urls(source) | source_urls(catalog_urls):
                previous = urls.setdefault((manifest["subject_id"],url),key)
                if previous != key:
                    report(path,key,"url",f"url {url} already belongs to source {previous}")
                if db:
                    owner = db.execute("""SELECT s.source_key FROM source_urls u JOIN sources s ON s.id=u.source_id
                        WHERE u.subject_id=? AND u.url=? AND s.source_key<>?""",(manifest["subject_id"],url,key)).fetchone()
                    if owner:
                        report(path,key,"url",f"url {url} already belongs to source {owner[0]}")
            for entry in manifest["files"]:
                file = folder / entry["path"]
                if file.is_symlink():
                    raise DPEError("files.path: symlink forbidden")
                raw = read_bytes(file)
                if file.name == "transcript.txt" and digest(raw) != row["sha256"].lower():
                    report(file,key,"sha256","raw transcript checksum mismatch")
                body = normalize(decode(raw,file.name))
                sig = signature(body)
                three,count = signature3(body)
                previous = [(other_key,fp,n) for other_key,sid,_,fp,n in fingerprints if sid == manifest["subject_id"]]
                if db:
                    previous.extend(db.execute("""SELECT s.source_key,d.minhash3,d.shingles3 FROM documents d
                        JOIN sources s ON s.id=d.source_id WHERE s.subject_id=? AND s.source_key<>?""",
                        (manifest["subject_id"],key)))
                for other_key,fp,n in previous:
                    j,_,_ = scores(three,count,fp,n)
                    if POSSIBLE_DUPLICATE <= j < AUTO_DUPLICATE:
                        report(file,key,"minhash3",f"possible duplicate {other_key} and {key}: J={j:.3f}","warning")
                for other_key,other_subject,other_sig,_,_ in fingerprints:
                    if manifest["subject_id"] == other_subject and similar(sig,other_sig):
                        report(file,key,"minhash",f"near-duplicate: {other_key} and {key}")
                        break
                fingerprints.append((key,manifest["subject_id"],sig,three,count))
        except (DPEError,ValueError,OSError) as exc:
            report(path,key,"manifest",str(exc))
    if rows and all(r.get("recording_date") and r["recording_date"] == r["date_value"] for r in rows):
        report(catalog,"","recording_date","check that dates are not upload dates","warning")
    return prepared, problems


def intake(db, args):
    prepared, issues = inspect_batch(args.path,db,getattr(args,"subject",None))
    for issue in issues:
        if issue["severity"] == "warning":
            warn(issue["source_key"] or issue["file"], issue["reason"])
    errors = [i for i in issues if i["severity"] == "error"]
    if args.action == "validate":
        return {"problems":issues,"valid":not errors}
    if errors and (not args.continue_on_error or any(not e["source_key"] for e in errors)):
        raise DPEError(f"{args.path}: " + " | ".join(e["source_key"] + " " + e["reason"] for e in errors))
    bad = {e["source_key"]:e["reason"] for e in errors}
    rights = rights_file(args.rights) if args.rights else {}
    result = dict(imported=0,unchanged=0,skipped=bad,holdout_refused=0)
    for key,path,row in prepared:
        if key in bad:
            continue
        try:
            report = local_import(db,path,dry=args.dry_run,rights=rights.get(key),catalog=row,
                                  expected_subject=args.subject)
            result["unchanged" if report["status"] == "unchanged" else "imported"] += 1
        except DPEError as exc:
            if not args.continue_on_error:
                raise
            bad[key] = str(exc)
            result["holdout_refused"] += int("holdout refused by" in str(exc))
    return result
