import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { aiApi } from '@/services/api'
import { ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, Legend } from 'recharts'
import { Activity, Play, CheckCircle2, AlertTriangle, Info } from 'lucide-react'
import toast from 'react-hot-toast'

function formatPercent(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) {
    return 'Unavailable'
  }
  return `${Math.round(val * 100)}%`
}

export default function EvalsPage() {
  const queryClient = useQueryClient()
  const { data: evalRuns = [], isLoading } = useQuery({
    queryKey: ['ai-evals'],
    queryFn: aiApi.evals,
  })

  const runEval = useMutation({
    mutationFn: aiApi.runEval,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ai-evals'] })
      toast.success('Golden retrieval eval run completed')
    },
    onError: () => {
      toast.error('Failed to run evaluation')
    },
  })

  const latest = evalRuns.length > 0 ? evalRuns[evalRuns.length - 1] : null
  const chartData = evalRuns.map((r, idx) => ({
    run: `#${idx + 1}`,
    date: new Date(r.created_at).toLocaleDateString(),
    'Recall@3': Math.round(r.recall_at_3 * 100),
    MRR: Math.round(r.mrr * 100),
    'Chunk Precision@3':
      r.chunk_precision_at_3 !== null && r.chunk_precision_at_3 !== undefined
        ? Math.round(r.chunk_precision_at_3 * 100)
        : null,
    'Neg. Rejection':
      r.negative_rejection_rate !== null && r.negative_rejection_rate !== undefined
        ? Math.round(r.negative_rejection_rate * 100)
        : null,
  }))

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-8 py-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-display font-bold text-ash-100 [html:not(.dark)_&]:text-[#1E1916] flex items-center gap-2.5">
            <Activity className="text-magma" size={22} />
            RAG Retrieval & Verification Evals
          </h1>
          <p className="text-xs font-mono text-ash-500 mt-1">
            Retrieval quality (Recall@3, MRR, Chunk Precision@3, Negative Rejection) and claim-verifier F1 across golden-set runs
          </p>
        </div>

        <button onClick={() => runEval.mutate()} disabled={runEval.isPending} className="btn-primary text-xs font-mono gap-2">
          <Play size={14} />
          {runEval.isPending ? 'RUNNING EVAL...' : 'RUN GOLDEN EVAL'}
        </button>
      </div>

      {latest && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-[10px] font-mono text-ash-500">
            <span className="px-2 py-0.5 rounded bg-obsidian-900 border border-obsidian-750">
              Dataset: {latest.dataset_name}
            </span>
            <span className="px-2 py-0.5 rounded bg-obsidian-900 border border-obsidian-750">
              Provider: {latest.provider}
            </span>
            <span className="px-2 py-0.5 rounded bg-obsidian-900 border border-obsidian-750">
              Backend: {latest.retrieval_backend}
            </span>
            <span className="px-2 py-0.5 rounded bg-obsidian-900 border border-obsidian-750">
              Scope: {latest.eval_type === 'end_to_end' ? 'Retrieval + Generation' : 'Retrieval-Only'}
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-6 gap-4">
            <MetricCard
              label="Recall@3"
              value={formatPercent(latest.recall_at_3)}
              description="Expected notes found in top 3"
            />
            <MetricCard
              label="MRR"
              value={formatPercent(latest.mrr)}
              description="Mean reciprocal rank of first hit"
            />
            <MetricCard
              label="Chunk Precision@3"
              value={formatPercent(latest.chunk_precision_at_3)}
              description="Top-3 chunks from expected notes"
            />
            <MetricCard
              label="Neg. Rejection"
              value={formatPercent(latest.negative_rejection_rate)}
              description="Unanswerable queries refused"
            />
            <MetricCard
              label="Verifier F1"
              value={formatPercent(latest.verifier_f1)}
              description="Claim verifier unsupported-claim F1"
            />
            <div className="card p-4 border-obsidian-750 flex items-center justify-between">
              <div>
                <p className="text-[10px] font-mono uppercase text-ash-500">CI Golden Gate</p>
                <p className="text-lg font-display font-bold text-ash-100 mt-1 [html:not(.dark)_&]:text-[#1E1916]">
                  {latest.passed_gate ? 'PASSED' : 'FAILED'}
                </p>
              </div>
              {latest.passed_gate ? (
                <CheckCircle2 className="text-emerald-400" size={24} />
              ) : (
                <AlertTriangle className="text-amber-400" size={24} />
              )}
            </div>
          </div>

          <div
            data-testid="generation-eval-section"
            className="card p-4 border-obsidian-750 bg-obsidian-950/50 [html:not(.dark)_&]:bg-[#FAF7F4]"
          >
            <div className="flex items-center gap-2 mb-2">
              <Info size={14} className="text-ash-400" />
              <h2 className="text-xs font-mono uppercase tracking-wider text-ash-300 [html:not(.dark)_&]:text-[#1E1916]">
                Answer-Generation Metrics (Distinct from Retrieval)
              </h2>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <p className="text-[10px] font-mono uppercase text-ash-500">Generation Faithfulness</p>
                <p className="text-sm font-mono font-semibold text-ash-200 mt-0.5 [html:not(.dark)_&]:text-[#1E1916]">
                  {latest.generation_faithfulness !== null && latest.generation_faithfulness !== undefined
                    ? `${Math.round(latest.generation_faithfulness * 100)}%`
                    : 'Unavailable (retrieval-only run)'}
                </p>
                <p className="text-[10px] text-ash-500 mt-0.5">
                  Measures whether generated LLM answers are supported by cited chunks; never aliased from retrieval precision.
                </p>
              </div>
              <div>
                <p className="text-[10px] font-mono uppercase text-ash-500">Answer Relevance</p>
                <p className="text-sm font-mono font-semibold text-ash-200 mt-0.5 [html:not(.dark)_&]:text-[#1E1916]">
                  {latest.answer_relevance !== null && latest.answer_relevance !== undefined
                    ? `${Math.round(latest.answer_relevance * 100)}%`
                    : 'Unavailable (not evaluated)'}
                </p>
                <p className="text-[10px] text-ash-500 mt-0.5">
                  Requires end-to-end LLM answer generation with a dedicated relevance judge; never aliased from Recall@3.
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="card p-6 border-obsidian-750">
        <h2 className="text-sm font-mono uppercase tracking-wider text-ash-300 mb-4 [html:not(.dark)_&]:text-[#1E1916]">
          Retrieval Metrics Over Time (%)
        </h2>
        {isLoading ? (
          <div className="h-72 flex items-center justify-center text-xs font-mono text-ash-500">Loading evaluation history...</div>
        ) : chartData.length === 0 ? (
          <div className="h-72 flex flex-col items-center justify-center text-xs font-mono text-ash-500 gap-2">
            <p>No evaluation runs recorded yet.</p>
            <p className="text-ash-600">Click &quot;RUN GOLDEN EVAL&quot; to record your baseline.</p>
          </div>
        ) : (
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#2D2622" />
                <XAxis dataKey="run" stroke="#9A8F87" fontSize={11} />
                <YAxis domain={[0, 100]} stroke="#9A8F87" fontSize={11} />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey="Recall@3" stroke="#27C974" strokeWidth={2} />
                <Line type="monotone" dataKey="MRR" stroke="#FF5722" strokeWidth={2} />
                <Line type="monotone" dataKey="Chunk Precision@3" stroke="#3B82F6" strokeWidth={2} connectNulls />
                <Line type="monotone" dataKey="Neg. Rejection" stroke="#A855F7" strokeWidth={2} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>
    </div>
  )
}

function MetricCard({ label, value, description }: { label: string; value: string; description: string }) {
  return (
    <div className="card p-4 border-obsidian-750">
      <p className="text-[10px] font-mono uppercase text-ash-500">{label}</p>
      <p className="text-2xl font-display font-bold text-ash-100 mt-1 [html:not(.dark)_&]:text-[#1E1916]">{value}</p>
      <p className="text-[10px] text-ash-500 mt-1 leading-snug">{description}</p>
    </div>
  )
}
