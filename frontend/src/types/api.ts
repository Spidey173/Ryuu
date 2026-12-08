export interface User {
  id: string
  email: string
  username: string
  full_name: string | null
  avatar_color: string
  is_active: boolean
  created_at: string
}

export interface TokenResponse {
  access_token: string
  refresh_token?: string | null
  token_type: string
  expires_in?: number | null
  user: User
}

export interface Tag {
  id: string
  name: string
  color: string | null
  user_id: string
  created_at: string
}

export interface AIGeneration {
  id: string
  summary: string | null
  action_items: string[] | null
  suggested_title: string | null
  updated_at: string
}

export interface Note {
  id: string
  title: string
  content: string
  version: number
  is_pinned: boolean
  is_archived: boolean
  is_public: boolean
  share_token?: string | null
  user_id?: string
  tags: Tag[]
  ai_generation: AIGeneration | null
  created_at: string
  updated_at: string
}

export interface NoteCreatePayload {
  title?: string
  content?: string
  is_pinned?: boolean
  tag_ids?: string[]
}

export interface NoteUpdatePayload {
  title?: string
  content?: string
  is_pinned?: boolean
  is_archived?: boolean
  is_public?: boolean
  tag_ids?: string[]
  version?: number
}

export interface NoteListParams {
  search?: string
  tag_id?: string
  archived?: boolean
  sort?: 'updated_at' | 'created_at' | 'title'
  limit?: number
  offset?: number
}

export interface ConflictDetail {
  error: 'CONFLICT'
  message: string
  server_note: Note
  client_version: number
}

export type AIMode = 'insights' | 'format' | 'checklist' | 'custom'

export interface AIRequestPayload {
  note_id: string
  force_regenerate?: boolean
  mode?: AIMode
  custom_prompt?: string
}

export interface AIResponse {
  summary: string
  action_items: string[]
  suggested_title: string
  formatted_content?: string | null
  cached: boolean
  prompt_version?: string | null
  model_name?: string | null
  token_count?: number
}

export interface VaultSource {
  chunk_id?: string | null
  note_id: string
  title: string
  chunk_index: number
  chunk_text: string
  heading_path?: string | null
  score: number
  vector_similarity: number
  lexical_score: number
}

export interface ClaimVerification {
  text: string
  cited_chunk_ids: string[]
  supported: boolean
  confidence: number
  reason: string
}

export interface AnswerVerification {
  verifier: string
  faithfulness_score: number
  has_unsupported_claims: boolean
  unsupported_claims: string[]
  claims: ClaimVerification[]
}

export interface VaultQueryResponse {
  answer: string
  action_items: string[]
  suggested_title?: string | null
  sources: VaultSource[]
  prompt_version?: string | null
  verification?: AnswerVerification | null
}

export interface EvalRun {
  id: string
  dataset_name: string
  provider: string
  mode: string
  eval_type: string
  retrieval_backend: string
  recall_at_3: number
  mrr: number
  chunk_precision_at_3?: number | null
  negative_rejection_rate?: number | null
  verifier_precision?: number | null
  verifier_recall?: number | null
  verifier_f1?: number | null
  generation_faithfulness?: number | null
  answer_relevance?: number | null
  passed_gate: boolean
  created_at: string
}

export interface VaultStatusResponse {
  indexed_chunks: number
  total_notes: number
  embedding_model: string
  embedding_provider: string
  stale_model_chunks: number
  pending_jobs: number
  failed_jobs: number
}

export interface IndexingJob {
  id: string
  note_id: string
  target_version: number
  embedding_model: string
  status: 'pending' | 'processing' | 'completed' | 'failed' | 'superseded'
  attempts: number
  max_attempts: number
  last_error?: string | null
  created_at: string
  updated_at: string
  completed_at?: string | null
}

export interface DashboardStats {
  total_notes: number
  archived_notes: number
  public_notes: number
  total_tags: number
  ai_generations_count: number
  notes_this_week: number
  top_tags: Array<{ id: string; name: string; color: string; count: number }>
  recent_notes: Array<{ id: string; title: string; updated_at: string }>
  activity_by_day: Array<{ date: string; count: number }>
}
