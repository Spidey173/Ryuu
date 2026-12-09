# ADR-007: Inline Chunk Citations, Claim Verification, and Golden-Set CI Gate

## Status
Accepted & Implemented (2026-12-01)

## Context
Generic RAG apps return LLM prose with loose document-level attributions, leaving users unable to tell which sentence came from which note or when the model hallucinated an unsupported claim.

## Decision
1. **Mandatory Inline Chunk IDs**: `synthesize_vault_answer()` labels every context excerpt with `[Chunk: <chunk_id>]` and instructs the model to attach `[Chunk: <chunk_id>]` inline on every factual claim.
2. **Pluggable Claim Verification (`ClaimVerifier`)**:
   - `LexicalNLIClaimVerifier` (default, deterministic, zero-network): splits the answer into claims, validates that each claim cites an in-context `chunk_id`, checks numeric consistency, and verifies content-token entailment against the cited chunk.
   - `LLMJudgeClaimVerifier` (`CITATION_VERIFIER_MODE=llm_judge`): adds an optional LLM-as-judge pass with deterministic fallback.
   - `VaultCopilotDrawer` renders an explicit warning banner listing unsupported claims whenever `verification.has_unsupported_claims` is `true`.
3. **Evaluation History & CI Gate**:
   - `eval_runs` (`0006_eval_runs`) persists `faithfulness`, `answer_relevance`, `context_precision`, `recall_at_3`, and `mrr`, surfaced in the `/evals` dashboard.
   - CI runs `evaluate_rag.py --dataset evals/rag_golden_set.json --k 3 --golden-gate` to fail builds on retrieval/citation regression.
