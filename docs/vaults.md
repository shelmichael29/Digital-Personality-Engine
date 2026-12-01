# Vaults

A public vault contains public-figure subjects. Migrating a schema 5 database creates a public vault. A family vault contains personal subjects and has its own SQLite file, media directory, and deletion ledger path. Keep each family vault in its own directory, outside Git or under an ignored path.

```sh
dpe vault init --kind family --id FAM-TEST --db data/family/vault.sqlite --owner "Synthetic Owner"
dpe vault show --db data/family/vault.sqlite --viewer OWNER
```

Initialization creates viewer key `OWNER` with the supplied display name, then records the creation in the access log. Use the same database path for subsequent family commands. The media path can be specified with `--media-dir` during initialization or through `DPE_MEDIA_DIR`. The default is `media` next to the database. On POSIX, the CLI creates private directories with mode 0700 and private files with mode 0600. On Windows, restrict access to the vault directory with OS permissions.

## Access model and its limits

The single-machine CLI treats `--viewer` as a declaration by a trusted local user. It is an authorization input. Anyone who can run the CLI on the machine can also use their OS permissions to open SQLite or the media directory directly. Protect the vault with a dedicated OS account, owner-only filesystem permissions and disk encryption such as BitLocker or FileVault (decision D5). An app, server, shared machine or remote deployment requires real authentication before serving a family vault.

Pass `--viewer` explicitly for administrative commands. Read commands can also use `DPE_VIEWER`. Family administration requires an owner or executor. Creating another owner requires an owner.

## Sessions and evidence rechecks

Personal session logs live at `<vault dir>/sessions/<subject>/`. A session header records the subject, viewer, and whether its provider was external. Continuing a saved session requires the same viewer. Before each turn, the engine checks recorded evidence against current audience, attribution, persona use, and applicable transfer permissions. It substitutes `[earlier answer withheld: source no longer available]` for both sides of affected history. Source display and `dpe session export FILE --subject ID --viewer VIEWER` apply the same visibility rules.

Audience changes, persona-use revocation, quarantine discard, and transfer revocation withhold the affected text at read time. Recording deletion, person deletion, and capture or retention revocation also replace affected questions and answers in stored logs with `[redacted: <tombstone id>]`. Session rewrites use a temporary file, fsync, and rename.

## Deletion ledger, repair and restore

The operator supplies a short administrative reason for deletion. Keep interview language and personal stories out of that reason. DPE fsyncs an intent to the vault ledger before committing database changes. It then deletes or redacts media and rewrites sessions, and fsyncs a completion record. The sequence and previous-record hash form a chain. The database tracks the committed head.

`dpe db check` reports an interrupted deletion. `dpe vault repair --viewer OWNER` completes it using the existing intent. Recording import waits for repair. A recording deletion removes a file after its last present reference is gone. If a participant revokes capture or retention, every asset with the same audio hash is redacted, even if another recording referenced the same file.

Backups include the database, present media, private session logs, the ledger at backup time, and artifact hashes. A restore uses a fresh directory and the latest ledger to reapply deletions made since the snapshot. Keep a second copy of the current ledger outside the backup set, for example in a separately protected synced folder. An older backup cannot account for later deletions on its own.

The explicit `--without-current-ledger "reason"` override records the loss in the new vault's ledger and access log. `dpe vault show` displays the warning that deletions made after the backup may have been undone. [Recording walkthrough](recordings.md)

## Personal evaluation and exported copies

Personal evaluation uses the owner-only `eval/` directory beside the vault database. Both `--eval-dir` and `DPE_EVAL_DIR` must point there when supplied. Backups include this directory. Recording deletion and capture or retention revocation erase affected runs, including reviewer packets and reports. Restore replays those deletions before publishing the vault. Earlier personal prompt-only runs inside the vault lack prompt provenance and are removed conservatively.

The owner must remove exports, WAV files written by `dpe source clip`, and any other copies outside the vault. Vault deletion cannot reach those copies, including personal evaluation directories created outside the vault by an earlier build.

## Transcription staging

Transcription stages private packages under `staging/<subject>/<recording_key>/` inside the vault, with owner-only directories and files. Staging contains the transcript, declared participants, engine metadata and references to the original audio. Successful import removes staging unless explicitly retained. Capture or retention revocation, person deletion and recording deletion remove affected staged packages through tombstones. Staging is excluded from backups. Restore never brings it back.

Personal ASR benchmarks belong under `eval/asr/`, are backed up with eval artifacts and are erased by the same ledger. Original audio-only packages outside the vault remain the owner's responsibility to erase.
