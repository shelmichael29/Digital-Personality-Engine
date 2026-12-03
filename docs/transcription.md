# Local transcription

Install the base development environment with `pip install -e '.[dev]'`. ASR libraries load when the WhisperX engine transcribes. The optional extra uses WhisperX 3.8.6, faster-whisper 1.2.1, pyannote.audio 4.1.1, Torch 2.8.0 and torchaudio 2.8.0. The base dependency list stays empty.

Install FFmpeg through the operating system package manager, then `pip install -e '.[asr]'`. CPU installations can install Torch and torchaudio from the PyTorch CPU index before installing the extra. CPU defaults to `large-v3-turbo` with int8 computation. CUDA defaults to `large-v3` with float16. `--device`, `--asr-model`, `--compute-type` and `--batch-size` override these choices. Measure real-time factor on the intended machine with `dpe asr bench` before planning throughput.

## Model custody and offline execution

DPE reads models from `--model-dir` or `DPE_ASR_MODEL_DIR`. Prepare these directories yourself before invoking transcription.

```text
models/
  asr/large-v3-turbo/
  asr/large-v3/
  align/en/
  diarize/config.yaml
  nltk/tokenizers/punkt_tab/english/
  models.lock.json
```

The ASR directories contain converted faster-whisper models. The language alignment directory contains a Hugging Face wav2vec2 processor and weights. The diarization configuration must reference local community-1 model files. Local paths in configuration must resolve on the current machine. DPE refuses absent models and model-file changes after locking.

Create a Hugging Face account and accept the terms of `pyannote/speaker-diarization-community-1`. Its CC-BY-4.0 attribution must accompany redistributed copies. Record the upstream revision and license when downloading each model. The faster-whisper conversion of Whisper uses the MIT-licensed Whisper weights. The selected English alignment model, `facebook/wav2vec2-base-960h`, uses Apache-2.0. Keep its license alongside the local weights. Keep tokens in the download shell and model files outside git.

Prepare models manually from the shell where the optional extra is installed. These commands use the Hugging Face client installed with the pinned WhisperX stack. Set `HF_TOKEN` only in that download shell after accepting the community-1 terms. Choose a private `DPE_ASR_MODEL_DIR` outside git.

```sh
python - <<'PYMODELS'
import os
from pathlib import Path
from huggingface_hub import HfApi, snapshot_download

root = Path(os.environ["DPE_ASR_MODEL_DIR"]).resolve()
models = {
    "asr/large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "asr/large-v3": "Systran/faster-whisper-large-v3",
    "align/en": "facebook/wav2vec2-base-960h",
    "diarize": "pyannote/speaker-diarization-community-1",
}
for relative, repo in models.items():
    revision = HfApi().model_info(repo, token=os.environ.get("HF_TOKEN")).sha
    destination = root / relative
    snapshot_download(repo_id=repo, revision=revision, local_dir=destination,
                      token=os.environ.get("HF_TOKEN"))
    (destination / "revision.txt").write_text(revision + "\n")
PYMODELS
python -m nltk.downloader -d "$DPE_ASR_MODEL_DIR/nltk" punkt_tab
unset HF_TOKEN
dpe asr check --model-dir "$DPE_ASR_MODEL_DIR" --write-lock
```

Keep the complete community-1 snapshot together so `$model` references resolve to local files. These manual download commands require network access. DPE's own commands enforce offline operation. The real-model test is selected with `pytest -q -m asr` after local models are prepared. It generates fictional speech using FFmpeg's flite source and checks alignment and engine metadata.

Run `dpe asr check --model-dir DIR --write-lock` to record every model-file hash and available revision metadata. Later `dpe asr check --model-dir DIR` verifies the same bytes and reports the FFmpeg version. Transcription requires a matching lock.

Model loading and inference set `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, `HF_DATASETS_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY`, and `DO_NOT_TRACK`. Pyannote metrics telemetry is disabled. Socket connect, connection creation and hostname lookup are intercepted for the full local adapter invocation. Every attempted host is recorded by the guard. Context exit aborts staging even when a library catches the initial network error. AF_UNIX attempts report the full path. Environment variables and socket functions are restored on success and exceptions. Temporary library caches are removed after the run. Diarization intervals also provide VAD intervals, avoiding a separate VAD model download. Speaker embeddings are never requested or persisted.

## Private recording flow

Audio-only manifests set `transcript` to null. Identified participants must have active capture and retention consent before DPE reads audio. An owner or executor invokes the flow.

```sh
dpe recording transcribe PACKAGE --subject ID --viewer OWNER --engine whisperx --model-dir DIR
dpe recording staging list --subject ID --viewer OWNER
dpe recording assign-speakers KEY --subject ID --viewer OWNER --map UNKNOWN_1=LABEL
dpe recording import VAULT/staging/ID/KEY --subject ID --viewer OWNER
```

Transcription creates a v2 staged package inside the vault. It contains only `recording.json`, `transcript.json` and `staging.json`. Originals stay in the operator's package folder and are rehashed at import. All output speaker labels start as `UNKNOWN_n`. Numbering continues across files while each file's engine labels remain independent. All staging list, show, discard and mapping operations require an owner or executor. A human maps labels to declared participants. Use `--merge` when assigning several diarized labels to one declared participant. `--single-speaker` requires exactly one engine label and one declared participant. Unmapped labels remain recording-local unknown speakers and contribute no subject evidence.

Words without a speaker inherit the segment majority. When fewer than 80 percent of timed words agree, split at speaker changes. Short split pieces and mixed pieces receive uncertain labels. Missing speaker information adds `no_speaker`; other diarization uncertainty adds `diarization_uncertain`. M5's confidence and overlap quarantine rules still apply. Segment confidence is the mean of available word probabilities. Missing word times remain null.

Successful import removes staging unless `--keep-staged` is supplied. Capture or retention revocation, person deletion and recording deletion erase affected staged packages. Staging is omitted from backups. Keep original audio packages under the owner's deletion process.

## Measurement

`dpe asr bench --engine mock --ref PACKAGES --hyp-out OUTPUT` runs the same adapter flow against human dpe_json references. Personal reports require their family vault through `--db` and belong under `VAULT/eval/asr/`. A public database accepts a recording benchmark only when its subject is registered there as a public subject. Reports record engine metadata, model lock hash, device, machine, collar and overlap policy.

WER is `(substitutions + deletions + insertions) / reference words`. It is undefined for an empty reference. Normalization casefolds text, turns Unicode dash punctuation into spaces, removes other punctuation and splits on whitespace. Numbers remain as written. For example, `real-world` matches `real world`. Apostrophes are removed without expanding contractions, so `he is` versus `he's` still costs one substitution and one deletion. The word-level alignment can match two adjacent tokens to one token at zero cost when their concatenation is identical, in either direction. For example, `to-night` matches `tonight` and `may be` matches `maybe`. The reference word count stays the denominator and `compound_matches` counts these alignments.

Read **clean WER** for content accuracy in memory and retrieval, **verbatim WER** for fidelity to speaking style, and **scorable WER** to see the effect of excluding buried speech. Verbatim counts every reference word. Scorable skips reference segments marked `unscorable` and discounts an aligned insertion when its word midpoint falls within an excluded span, using the segment midpoint if either word timestamp is missing. Clean uses `clean_text` where annotated on the remaining reference, with repeats and immediately corrected restarts removed. Each combined rate pools its corresponding errors and reference words across recordings.

DER reports missed speech, false alarm and speaker confusion divided by reference speaker time. All reference segments contribute, including those marked unscorable for WER. The default 250 ms collar excludes each side of every reference boundary. Overlapping speech is scored. Speaker labels are mapped optimally one-to-one by exhaustive assignment with at most eight speakers on either side. Word timing coverage counts hypothesis words having both start and end times. RTF is wall time divided by audio time.

Rescore saved benchmark hypotheses locally without loading models or opening reference audio.

```sh
dpe asr score --ref REFERENCE_PACKAGES --hyp SAVED_HYPOTHESES --out PRIVATE_SCORE_DIR --collar-ms 250
```

The command writes `score.json` and `score.md`, lists missing and unmatched hypotheses, and records the input directory and SHA-256 of each scored hypothesis. It recomputes the speaker mapping from the reference and hypothesis segments. Use `--json` for JSON on stdout. Compare WER across transcription runs only after scoring their hypotheses against the same reference for the same audio window.

In a family vault, owner or executor access and active capture and retention consent are required. Outputs belong under `VAULT/eval/asr/` and follow vault deletion rules. The input hypothesis and output paths must be Git-ignored or outside a worktree. A family bench output can be reused when the existing hypotheses have the same recording and participant provenance.

## Public material and future hosted adapters

Prefer publisher captions where available. Rights must allow local processing. `dpe asr transcribe-file AUDIO --out FILE.vtt --engine mock` creates anonymous WebVTT and an engine sidecar without opening a database. Relabel voices explicitly before public import.

Hosted adapters require Sheldon's approval, a new adapter module, the vault allow-list, and tests asserting the vendor's no-training and zero-retention parameters on every request. Every declared participant and the subject must have active capture, retention and transfer. Unknown participants are refused. A result containing undeclared speakers is discarded and logged as an incident. No hosted adapter ships in this milestone.


## Threads, timing and NLTK data

`--threads N` selects CPU threads for faster-whisper and Torch. The default is the number of logical CPUs. Try fewer threads if the computer becomes unresponsive or memory pressure increases. Models are loaded once per command. Minimum memory for this version has not been measured.

The English `punkt_tab` model contains `collocations.tab`, `sent_starters.txt`, `abbrev_types.txt` and `ortho_context.tab`. NLTK data is Apache-2.0. These are text/tabular files in the installed NLTK version. WhisperX requests a path ending in `.pickle`, which NLTK redirects to its non-pickle Punkt loader. The folder is trusted only after its contents have been hash-locked. After adding NLTK data to an existing model directory, rerun `dpe asr check --model-dir DIR --write-lock`.

The report distinguishes total RTF, including loading and lock verification, from inference RTF, which sums diarization, transcription, alignment and speaker assignment. It records stage times, CPU model, logical CPUs, RAM, thread count and peak process RSS. DPE decodes audio with FFmpeg and passes waveforms to pyannote. A torchcodec loading warning is harmless for that waveform path.
