# Raw `LLMJudgeClaimVerifier` Responses (`cv01`–`cv12`)

- **Model:** `qwen/qwen3.8-27b` via Groq (`_call_groq_api` called on `12/12` cases, `0` lexical fallbacks)
- **Prompt:** Tightened to require quoting exact `supporting_span` and flagging unsupported entities, numbers, and mechanisms.
- **Measured Score:** `TP=6, FP=0, FN=0, TN=6` | **`Precision=1.0000`**, **`Recall=1.0000`**, **`F1=1.0000`**

| Case | Expected Supported | Predicted Supported | Groq Called | Verifier Reason |
| :--- | :---: | :---: | :---: | :--- |
| `cv01` | `True` | `True` | `True` | Supported by cited chunk |
| `cv02` | `False` | `False` | `True` | Flagged as unsupported by LLM judge |
| `cv03` | `False` | `False` | `True` | Numeric value(s) ['503'] not found in cited chunk |
| `cv04` | `True` | `True` | `True` | Supported by cited chunk |
| `cv05` | `False` | `False` | `True` | Flagged as unsupported by LLM judge |
| `cv06` | `True` | `True` | `True` | Supported by cited chunk |
| `cv07` | `False` | `False` | `True` | Missing inline [Chunk: <id>] citation |
| `cv08` | `True` | `True` | `True` | Supported by cited chunk |
| `cv09` | `False` | `False` | `True` | Numeric value(s) ['300', '429'] not found in cited chunk |
| `cv10` | `True` | `True` | `True` | Supported by cited chunk |
| `cv11` | `False` | `False` | `True` | Cited chunk ID not found in retrieved context |
| `cv12` | `True` | `True` | `True` | Supported by cited chunk |

## Raw JSON Responses

### `cv01` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Ryuu prevents lost updates using a conditional SQL UPDATE and returns HTTP 409 Conflict",
        "supported": true,
        "supporting_span": "Ryuu prevents lost updates using a conditional SQL UPDATE with WHERE version = :expected RETURNING version. Stale writers receive HTTP 409 Conflict with the authoritative server_note."
      }
    ],
    "unsupported": []
  },
  "latency_ms": 871
}
```

### `cv02` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Ryuu prevents lost updates using a two-phase distributed lock in ZooKeeper [Chunk: note-occ:0].",
        "supported": false,
        "supporting_span": "NONE"
      }
    ],
    "unsupported": [
      "Ryuu prevents lost updates using a two-phase distributed lock in ZooKeeper [Chunk: note-occ:0]."
    ]
  },
  "latency_ms": 942
}
```

### `cv03` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Stale writers receive HTTP 503 Service Unavailable with retry headers",
        "supported": false,
        "supporting_span": "NONE"
      }
    ],
    "unsupported": [
      "Stale writers receive HTTP 503 Service Unavailable with retry headers"
    ]
  },
  "latency_ms": 536
}
```

### `cv04` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Workers claim indexing jobs via FOR UPDATE SKIP LOCKED with 120s leases and lease_token fencing",
        "supported": true,
        "supporting_span": "Workers claim jobs via FOR UPDATE SKIP LOCKED with 120s leases and fence commits with lease_token and lease_generation."
      }
    ],
    "unsupported": []
  },
  "latency_ms": 681
}
```

### `cv05` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Workers claim indexing jobs from Apache Kafka using 900s consumer group timeouts",
        "supported": false,
        "supporting_span": "NONE"
      }
    ],
    "unsupported": [
      "Workers claim indexing jobs from Apache Kafka using 900s consumer group timeouts"
    ]
  },
  "latency_ms": 793
}
```

### `cv06` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Refresh tokens use HttpOnly SameSite=Strict cookies while 15-minute access tokens stay in memory",
        "supported": true,
        "supporting_span": "Refresh tokens are stored in HttpOnly SameSite=Strict cookies scoped to /api/auth, while 15-minute access tokens stay in JavaScript memory."
      }
    ],
    "unsupported": []
  },
  "latency_ms": 1250
}
```

### `cv07` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Refresh tokens are stored in localStorage without CSRF headers.",
        "supported": false,
        "supporting_span": "Refresh tokens are stored in HttpOnly SameSite=Strict cookies scoped to /api/auth, while 15-minute access tokens stay in JavaScript memory. Double-submit X-CSRF-Token headers protect /api/auth/refresh and /api/auth/logout."
      }
    ],
    "unsupported": [
      "Refresh tokens are stored in localStorage without CSRF headers."
    ]
  },
  "latency_ms": 647
}
```

### `cv08` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Auth endpoints fail closed with HTTP 503 if Redis is unreachable, while read endpoints fail open",
        "supported": true,
        "supporting_span": "Auth endpoints fail closed with HTTP 503 if Redis is unreachable, while read endpoints fail open."
      }
    ],
    "unsupported": []
  },
  "latency_ms": 585
}
```

### `cv09` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Rate limiting uses a DynamoDB table with 429 retry-after of 300 seconds",
        "supported": false,
        "supporting_span": "NONE"
      }
    ],
    "unsupported": [
      "Rate limiting uses a DynamoDB table with 429 retry-after of 300 seconds"
    ]
  },
  "latency_ms": 573
}
```

### `cv10` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Ryuu fuses pgvector HNSW cosine similarity with a generated tsvector GIN index and Reciprocal Rank Fusion",
        "supported": true,
        "supporting_span": "Ryuu fuses pgvector HNSW cosine similarity (m=16, ef_construction=64) with native PostgreSQL full-text search using a generated tsvector column, GIN index, websearch_to_tsquery, and Reciprocal Rank Fusion (k=60)."
      }
    ],
    "unsupported": []
  },
  "latency_ms": 739
}
```

### `cv11` (expected_supported=`False`, predicted_supported=`False`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Ryuu indexes notes in Elasticsearch 8 with BM25F boosting",
        "supported": false,
        "supporting_span": "NONE"
      }
    ],
    "unsupported": [
      "Ryuu indexes notes in Elasticsearch 8 with BM25F boosting"
    ]
  },
  "latency_ms": 642
}
```

### `cv12` (expected_supported=`True`, predicted_supported=`True`)
```json
{
  "model": "qwen/qwen3.8-27b",
  "data": {
    "verdicts": [
      {
        "claim": "Streaming endpoints load a detached NoteSnapshot and close the SQLAlchemy session before opening the Groq SSE stream",
        "supported": true,
        "supporting_span": "Streaming endpoints load a detached NoteSnapshot and close the SQLAlchemy session before opening the Groq SSE stream"
      }
    ],
    "unsupported": []
  },
  "latency_ms": 697
}
```
