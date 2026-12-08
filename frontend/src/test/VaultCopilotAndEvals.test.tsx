import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import VaultCopilotDrawer from '@/components/ai/VaultCopilotDrawer'
import EvalsPage from '@/pages/EvalsPage'
import type { EvalRun, VaultQueryResponse } from '@/types/api'

const mockAskVault = vi.fn()
const mockVaultStatus = vi.fn()
const mockEvalsList = vi.fn()
const mockRunEval = vi.fn()

vi.mock('@/services/api', () => ({
  aiApi: {
    askVault: (...args: unknown[]) => mockAskVault(...args),
    vaultStatus: (...args: unknown[]) => mockVaultStatus(...args),
    evals: (...args: unknown[]) => mockEvalsList(...args),
    runEval: (...args: unknown[]) => mockRunEval(...args),
  },
}))

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>
  )
}

describe('VaultCopilotDrawer RRF vs Semantic Score Display', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockVaultStatus.mockResolvedValue({
      indexed_chunks: 12,
      total_notes: 4,
      embedding_model: 'BAAI/bge-small-en-v1.5',
      embedding_provider: 'fastembed',
      stale_model_chunks: 0,
      pending_jobs: 0,
      failed_jobs: 0,
    })
  })

  it('displays rank indicators and honest semantic similarity instead of RRF percentages', async () => {
    const response: VaultQueryResponse = {
      answer: 'Atomic OCC uses conditional UPDATE [Chunk: c1].',
      action_items: [],
      suggested_title: 'OCC',
      sources: [
        {
          chunk_id: 'c1',
          note_id: 'n1',
          title: 'OCC Architecture',
          chunk_index: 0,
          chunk_text: 'Conditional SQL UPDATE prevents lost updates.',
          score: 0.032787,
          vector_similarity: 0.82,
          lexical_score: 1.0,
        },
        {
          chunk_id: 'c2',
          note_id: 'n2',
          title: 'Lexical Only Match',
          chunk_index: 0,
          chunk_text: 'Exact keyword match with zero vector score.',
          score: 0.016393,
          vector_similarity: 0,
          lexical_score: 0.75,
        },
      ],
      verification: {
        verifier: 'nli_heuristic',
        faithfulness_score: 1.0,
        has_unsupported_claims: false,
        unsupported_claims: [],
        claims: [],
      },
    }
    mockAskVault.mockResolvedValue(response)

    renderWithProviders(<VaultCopilotDrawer isOpen={true} onClose={vi.fn()} />)

    const input = screen.getByPlaceholderText(/Ask your vault anything/i)
    fireEvent.change(input, { target: { value: 'How does OCC work?' } })
    fireEvent.submit(input.closest('form')!)

    await waitFor(() => {
      expect(screen.getByTestId('source-score-badge-0')).toBeInTheDocument()
    })

    // First source has vector_similarity = 0.82 -> "82% semantic" (NOT "3% match" from RRF 0.032787)
    expect(screen.getByTestId('source-score-badge-0')).toHaveTextContent('82% semantic')
    expect(screen.getByText('#1')).toBeInTheDocument()

    // Second source has vector_similarity = 0 -> labelled RRF score, never a fabricated percentage
    expect(screen.getByTestId('source-score-badge-1')).toHaveTextContent('RRF 0.0164')
    expect(screen.getByText('#2')).toBeInTheDocument()
  })
})

describe('EvalsPage Honest Retrieval vs Generation Metrics', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    globalThis.ResizeObserver = class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  })

  it('renders retrieval metrics and marks unavailable generation metrics honestly', async () => {
    const sampleRuns: EvalRun[] = [
      {
        id: 'run-1',
        dataset_name: 'rag_golden_set.json',
        provider: 'fastembed',
        mode: 'hybrid_rrf',
        eval_type: 'retrieval_only',
        retrieval_backend: 'offline',
        recall_at_3: 0.9821,
        mrr: 0.9643,
        chunk_precision_at_3: 0.506,
        negative_rejection_rate: 1.0,
        verifier_precision: 1.0,
        verifier_recall: 0.6667,
        verifier_f1: 0.8,
        generation_faithfulness: null,
        answer_relevance: null,
        passed_gate: true,
        created_at: '2026-12-05T10:00:00Z',
      },
    ]
    mockEvalsList.mockResolvedValue(sampleRuns)

    renderWithProviders(<EvalsPage />)

    await waitFor(() => {
      expect(screen.getByText('98%')).toBeInTheDocument()
    })

    expect(screen.getByText('Recall@3')).toBeInTheDocument()
    expect(screen.getByText('MRR')).toBeInTheDocument()
    expect(screen.getByText('Chunk Precision@3')).toBeInTheDocument()
    expect(screen.getByText('51%')).toBeInTheDocument()
    expect(screen.getByText('Verifier F1')).toBeInTheDocument()
    expect(screen.getByText('80%')).toBeInTheDocument()
    expect(screen.getByText('PASSED')).toBeInTheDocument()

    const genSection = screen.getByTestId('generation-eval-section')
    expect(genSection).toHaveTextContent('Unavailable (retrieval-only run)')
    expect(genSection).toHaveTextContent('Unavailable (not evaluated)')
  })
})
