import { useQuery } from '@tanstack/react-query'
import { dashboardApi } from '@/services/api'
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, Cell } from 'recharts'
import { FileText, Archive, Globe, Tag, Flame, TrendingUp, Zap, ShieldCheck, Cpu } from 'lucide-react'
import { useAuth } from '@/context/AuthContext'

export default function DashboardPage() {
  const { data: stats, isLoading } = useQuery({
    queryKey: ['dashboard'],
    queryFn: dashboardApi.stats,
  })
  const { user } = useAuth()

  if (isLoading) return <DashboardSkeleton />

  const statCards = [
    { label: 'Active Notes', value: stats?.total_notes ?? 0, icon: <FileText size={16} />, color: '#FF3815', bg: 'rgba(255, 56, 21, 0.12)', border: 'rgba(255, 56, 21, 0.3)' },
    { label: 'AI Analyzed', value: stats?.ai_generations_count ?? 0, icon: <Flame size={16} />, color: '#FF8A00', bg: 'rgba(255, 138, 0, 0.12)', border: 'rgba(255, 138, 0, 0.3)' },
    { label: 'Public Slates', value: stats?.public_notes ?? 0, icon: <Globe size={16} />, color: '#27C974', bg: 'rgba(39, 201, 116, 0.12)', border: 'rgba(39, 201, 116, 0.3)' },
    { label: 'Active Tags', value: stats?.total_tags ?? 0, icon: <Tag size={16} />, color: '#FFB300', bg: 'rgba(255, 179, 0, 0.12)', border: 'rgba(255, 179, 0, 0.3)' },
    { label: 'This Week', value: stats?.notes_this_week ?? 0, icon: <TrendingUp size={16} />, color: '#FF5722', bg: 'rgba(255, 87, 34, 0.12)', border: 'rgba(255, 87, 34, 0.3)' },
    { label: 'Archived', value: stats?.archived_notes ?? 0, icon: <Archive size={16} />, color: '#8E7F75', bg: 'rgba(142, 127, 117, 0.12)', border: 'rgba(142, 127, 117, 0.3)' },
  ]

  return (
    <div className="h-full overflow-y-auto">
      <header className="sticky top-0 z-10 glass border-b border-obsidian-750 px-4 sm:px-6 py-4 [html:not(.dark)_&]:border-[#D8CECA]">
        <div className="flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
              <h1 className="font-display text-base font-bold tracking-wider text-ash-100 uppercase [html:not(.dark)_&]:text-[#1E1916]">
                WORKSPACE ANALYTICS
              </h1>
            </div>
            <p className="text-[11px] font-mono text-ash-500 mt-0.5">
              Operator: {user?.full_name || user?.username} · Workspace: Active
            </p>
          </div>
          <div className="hidden sm:flex items-center gap-2 px-3 py-1.5 rounded-md bg-obsidian-950 border border-obsidian-750 font-mono text-xs text-ash-400">
            <Cpu size={13} className="text-magma" />
            <span>AI ENGINE: GROQ (QWEN 3.8)</span>
          </div>
        </div>
      </header>

      <div className="px-4 sm:px-6 py-6 space-y-6 max-w-5xl">
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          {statCards.map((card, index) => (
            <div
              key={card.label}
              className="card p-3.5 flex flex-col gap-2 animate-fade-in border-obsidian-750 hover:border-magma/40 transition-colors"
              style={{ animationDelay: `${index * 40}ms` }}
            >
              <div
                className="w-7 h-7 rounded-md flex items-center justify-center border"
                style={{ background: card.bg, color: card.color, borderColor: card.border }}
              >
                {card.icon}
              </div>
              <div>
                <p className="text-2xl font-mono font-bold text-ash-100 tracking-tight tabular-nums [html:not(.dark)_&]:text-[#1E1916]">
                  {card.value}
                </p>
                <p className="text-[10px] font-mono uppercase tracking-wider text-ash-500 mt-0.5">{card.label}</p>
              </div>
            </div>
          ))}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="card p-5 col-span-1 lg:col-span-2 border-obsidian-750">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <Zap size={15} className="text-magma" />
                <h2 className="text-xs font-mono font-bold tracking-widest uppercase text-ash-200 [html:not(.dark)_&]:text-[#1E1916]">
                  WEEKLY ACTIVITY VELOCITY
                </h2>
              </div>
              <span className="text-[10px] font-mono text-ash-600">NOTES TEMPERED PER DAY</span>
            </div>

            {(stats?.activity_by_day || []).every((d) => d.count === 0) ? (
              <div className="flex items-center justify-center h-[160px] border border-dashed border-obsidian-750 rounded">
                <p className="text-xs font-mono text-ash-500">
                  No note updates in the last 7 days. Create or edit notes to see velocity.
                </p>
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={160}>
                <BarChart data={stats?.activity_by_day || []} barSize={24}>
                  <XAxis dataKey="date" tick={{ fill: '#8E7F75', fontSize: 10, fontFamily: 'monospace' }} axisLine={false} tickLine={false} />
                  <YAxis hide />
                  <Tooltip
                    contentStyle={{
                      background: '#0B0908',
                      border: '1px solid #2B2420',
                      borderRadius: '6px',
                      fontFamily: 'monospace',
                      fontSize: '11px',
                      color: '#F7F4F0',
                    }}
                    cursor={{ fill: 'rgba(255, 56, 21, 0.08)' }}
                  />
                  <Bar dataKey="count" radius={[4, 4, 0, 0]}>
                    {(stats?.activity_by_day || []).map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={entry.count > 0 ? '#FF3815' : '#191513'} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>

          <div className="card p-5 border-obsidian-750 flex flex-col justify-between">
            <div>
              <div className="flex items-center gap-2 mb-3">
                <ShieldCheck size={15} className="text-ember-gold" />
                <h2 className="text-xs font-mono font-bold tracking-widest uppercase text-ash-200 [html:not(.dark)_&]:text-[#1E1916]">
                  SYSTEM SPECIFICATIONS
                </h2>
              </div>
              <p className="text-xs font-sans text-ash-400 leading-relaxed [html:not(.dark)_&]:text-[#52463F]">
                Ryuu combines pgvector HNSW + PostgreSQL FTS RRF retrieval with citation-verified synthesis and atomic OCC.
              </p>
            </div>
            <div className="pt-4 border-t border-obsidian-750 mt-4 space-y-2 font-mono text-[11px]">
              <div className="flex items-center justify-between text-ash-500">
                <span>INFERENCE ENGINE:</span>
                <span className="text-magma-blaze font-bold">GROQ CLOUD</span>
              </div>
              <div className="flex items-center justify-between text-ash-500">
                <span>AUTH SECURITY:</span>
                <span className="text-ash-300">HTTPONLY + CSRF</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function DashboardSkeleton() {
  return (
    <div className="p-6 space-y-6 max-w-5xl">
      <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="h-24 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
        ))}
      </div>
      <div className="h-48 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
    </div>
  )
}
