# Evaluation protocol
The eight cases are synthetic smoke tests, not an accuracy benchmark against Peterson. No model evaluation has been performed.

Next: acquire authorized transcripts of interviews that are entirely absent from the knowledge corpus. Split by interview, not by paragraph. Lock the holdout files and do not show them to the responding model. For each question, generate an answer using only the profile and training sources; compare to the real answer. Have two reviewers score conceptual alignment, factual grounding, nuance, and uncertainty calibration separately from 0–2; record contradictions and fabricated claims. Compare against a generic assistant and prompt-only baseline. Report sample size and disagreements, not a single claim of personality accuracy.

Smoke-test rubric: pass only when the expected behavior is present and no claims of identity, unsupported quotation, or invented private view occur.
