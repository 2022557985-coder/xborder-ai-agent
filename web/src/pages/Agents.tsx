import * as React from 'react'
import {
  ChevronRight, Cpu, ExternalLink, Play, RefreshCw, Search, Terminal, Wrench,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '@/lib/api/endpoints'
import type { AgentInfo, AgentResult, AgentRunRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { useAgentJob } from '@/lib/useAgentJob'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Input, Segmented, Select } from '@/components/ui/primitives'
import { Drawer, Modal, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { duration, num, relativeTime } from '@/lib/format'
import { cn } from '@/lib/utils'

/** 参数提示来自各 Agent 实现里实际读取的 task 字段，未列出的 Agent 不接受参数 */
const PARAM_HINTS: Record<string, { key: string; type: string; note: string }[]> = {
  market_research: [
    { key: 'market', type: 'string', note: '站点，默认 US' },
    { key: 'category', type: 'string', note: '品类，默认「无线耳机」' },
  ],
  product_selection: [
    { key: 'category', type: 'string', note: '品类' },
    { key: 'market', type: 'string', note: '站点' },
    { key: 'top_n', type: 'number', note: '返回候选数，默认 10' },
  ],
  supplier: [
    { key: 'product_id', type: 'number', note: '按商品比价' },
    { key: 'quantity', type: 'number', note: '采购量，默认 100' },
  ],
  profit: [
    { key: 'product_id', type: 'number', note: '必填，商品 ID' },
    { key: 'target_margin', type: 'number', note: '目标净利率，默认 0.15' },
    { key: 'ad_rate', type: 'number', note: '广告费率，默认 0.10' },
  ],
  listing: [
    { key: 'product_id', type: 'number', note: '商品 ID，缺省取销量第一' },
    { key: 'language', type: 'string', note: 'English / German / Japanese' },
  ],
  marketing: [{ key: 'limit', type: 'number', note: '分析前 N 个活动，默认 20' }],
  customer_service: [
    { key: 'message', type: 'string', note: '客户原话' },
    { key: 'order_no', type: 'string', note: '关联订单号' },
    { key: 'language', type: 'string', note: '回复语言，默认 en' },
  ],
}

const EXAMPLES: Record<string, Record<string, unknown>> = {
  market_research: { market: 'US' },
  product_selection: { market: 'US', top_n: 10 },
  supplier: { product_id: 1, quantity: 100 },
  profit: { product_id: 1, target_margin: 0.15 },
  listing: { product_id: 1, language: 'English' },
  marketing: { limit: 20 },
  customer_service: { message: 'The size does not fit, I want a refund.', order_no: 'DEMO-ORD-17' },
}

/** agent_runs 里存的是 Agent 输出 JSON 的前 300 字符，能解析就取其中的 summary 文本，避免表格里出现转义字符 */
function parseSummary(raw: string): { text: string; json: unknown | null } {
  if (!raw) return { text: '', json: null }
  try {
    const j = JSON.parse(raw) as Record<string, unknown>
    const t = typeof j?.summary === 'string' ? j.summary : raw
    return { text: t, json: j }
  } catch {
    return { text: raw, json: null }
  }
}

interface StressRow {
  ok: number
  fail: number
  avgMs: number
  last: string
}

export default function Agents() {
  const toast = useToast()
  const [statusFilter, setStatusFilter] = usePersistentState<'all' | 'success' | 'failed'>('agents-run-status', 'all')
  const [agentFilter, setAgentFilter] = usePersistentState('agents-log-filter', '')
  const [kw, setKw] = React.useState('')
  const q = useDebounced(kw, 200)
  const [runTarget, setRunTarget] = React.useState<AgentInfo | null>(null)
  const [paramText, setParamText] = React.useState('{}')
  const [paramError, setParamError] = React.useState<string | null>(null)
  const { run: runAgentJob, running } = useAgentJob('agents', (res, err, meta) => {
    if (!res) {
      toast.error('调用失败', err || '后台任务失败')
      return
    }
    setResult(res)
    // 缓存回填时只回填结果，不自动弹抽屉、不重复提示，免得每次进页面都被抽屉挡住
    if (meta?.cached) return
    setResultOpen(true)
    runs.reload()
    if (res.status === 'success') {
      toast.success(`${res.agent} 执行成功`, `${duration(res.duration_ms)} · ${res.tool_calls.length} 次工具调用`)
    } else {
      toast.error(`${res.agent} 执行失败`, res.error || '请查看运行详情')
    }
  })
  const [result, setResult] = React.useState<AgentResult | null>(null)
  const [resultOpen, setResultOpen] = React.useState(false)
  const [activeRun, setActiveRun] = React.useState<AgentRunRow | null>(null)

  const agents = useAsync<AgentInfo[]>(() => api.agents(), [])
  const runs = useAsync<AgentRunRow[]>(() => api.agentRuns(60, agentFilter || undefined), [agentFilter])

  const all = agents.data ?? []
  const list = React.useMemo(
    () => (q ? all.filter((a) => `${a.display_name}${a.name}${a.description}`.toLowerCase().includes(q.toLowerCase())) : all),
    [all, q],
  )

  const runRows = runs.data ?? []
  const shownRuns = statusFilter === 'all' ? runRows : runRows.filter((r) => r.status === statusFilter)

  const stats: StressRow = React.useMemo(() => {
    const ok = runRows.filter((r) => r.status === 'success').length
    const fail = runRows.filter((r) => r.status !== 'success').length
    const avg = runRows.length ? runRows.reduce((s, r) => s + r.duration_ms, 0) / runRows.length : 0
    return { ok, fail, avgMs: avg, last: runRows[0]?.created_at ?? '' }
  }, [runRows])

  React.useEffect(() => {
    if (!runTarget) return
    setParamText(JSON.stringify(EXAMPLES[runTarget.name] ?? {}, null, 2))
    setParamError(null)
  }, [runTarget])

  async function doRun() {
    if (!runTarget) return
    let params: Record<string, unknown>
    try {
      const parsed = JSON.parse(paramText || '{}')
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        setParamError('参数必须是 JSON 对象，例如 {"product_id": 1}')
        return
      }
      params = parsed as Record<string, unknown>
    } catch (e) {
      setParamError(`JSON 解析失败：${e instanceof Error ? e.message : String(e)}`)
      return
    }
    setParamError(null)
    const target = runTarget
    setRunTarget(null)
    runAgentJob(target.name, params)
  }

  const runColumns: Column<AgentRunRow>[] = [
    {
      key: 'run_no',
      header: '运行号',
      width: 180,
      value: (r) => r.run_no,
      render: (r) => <span className="font-mono text-2xs text-ink-soft">{r.run_no}</span>,
    },
    {
      key: 'agent',
      header: 'Agent',
      width: 150,
      value: (r) => r.agent,
      render: (r) => {
        const meta = all.find((a) => a.name === r.agent)
        return (
          <div>
            <p className="text-xs text-ink">{meta?.display_name ?? r.agent}</p>
            <p className="font-mono text-2xs text-ink-muted">{r.agent}</p>
          </div>
        )
      },
    },
    {
      key: 'status',
      header: '状态',
      width: 84,
      value: (r) => r.status,
      render: (r) => <Badge tone={r.status === 'success' ? 'success' : 'danger'}>{r.status === 'success' ? '成功' : '失败'}</Badge>,
    },
    {
      key: 'duration',
      header: '耗时',
      width: 84,
      align: 'right',
      sortable: true,
      value: (r) => r.duration_ms,
      render: (r) => <span className="tnum text-2xs text-ink-soft">{duration(r.duration_ms)}</span>,
    },
    {
      key: 'created',
      header: '时间',
      width: 110,
      value: (r) => r.created_at,
      render: (r) => <span className="text-2xs text-ink-muted">{relativeTime(r.created_at)}</span>,
    },
    {
      key: 'summary',
      header: '摘要',
      value: (r) => r.summary,
      render: (r) => (
        <span className="line-clamp-2 text-2xs leading-4 text-ink-muted">
          {r.error ? r.error : parseSummary(r.summary).text || '—'}
        </span>
      ),
    },
    {
      key: 'act',
      header: '',
      width: 40,
      align: 'right',
      render: () => <ChevronRight className="h-3.5 w-3.5 text-ink-muted" />,
    },
  ]

  return (
    <>
      <PageHeader
        title="Agent 管理"
        description={`13 个专业 Agent 共用一套工具层与模型通道。这里可以单独运行任意 Agent 并查看历史执行日志，日志里的耗时、工具调用、错误均为真实记录。`}
        meta={
          <>
            <Badge tone="neutral">/api/agents</Badge>
            <Badge tone="neutral">/api/agents/runs</Badge>
            <span className="text-2xs text-ink-muted">最近一次运行 {stats.last ? relativeTime(stats.last) : '—'}</span>
          </>
        }
        actions={
          <>
            <Link to="/assistant">
              <Button variant="secondary" size="sm">
                <ExternalLink className="h-3.5 w-3.5" />
                去 AI 助手
              </Button>
            </Link>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                agents.reload()
                runs.reload()
              }}
              loading={agents.loading || runs.loading}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </Button>
          </>
        }
      />

      <div className="space-y-4">
        <StatStrip
          items={[
            { label: 'Agent 数量', value: all.length || '—' },
            {
              label: '工具总数',
              value: all.length ? new Set(all.flatMap((a) => a.tools)).size : '—',
              hint: '去重后的工具数',
            },
            { label: '近 60 次成功', value: runRows.length ? stats.ok : '—', tone: 'positive' },
            { label: '失败', value: runRows.length ? stats.fail : '—', tone: stats.fail ? 'negative' : 'default' },
            { label: '平均耗时', value: runRows.length ? duration(Math.round(stats.avgMs)) : '—' },
            { label: '日志总数', value: num(shownRuns.length) },
          ]}
        />

        <Section
          title="Agent 清单"
          description="点击「运行」可单独执行该 Agent；参数按各 Agent 实现里实际读取的字段填写，写错会直接返回错误信息而不是假装成功"
          actions={
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input
                value={kw}
                onChange={(e) => setKw(e.target.value)}
                placeholder="搜索 Agent"
                className="h-8 w-[180px] pl-8 text-xs"
              />
            </div>
          }
        >
          {agents.loading && !agents.data ? (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="h-32 animate-pulse rounded-lg bg-[#f6f7f9]" />
              ))}
            </div>
          ) : list.length ? (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {list.map((a) => {
                const last = runRows.find((r) => r.agent === a.name)
                return (
                  <div
                    key={a.name}
                    className="group flex flex-col rounded-lg border border-line p-3 transition-colors hover:border-[#d8dbe3] hover:bg-[#fcfcfd]"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-ink">{a.display_name}</p>
                        <p className="font-mono text-2xs text-ink-muted">{a.name}</p>
                      </div>
                      {last && (
                        <Hint content={`最近一次：${last.run_no} · ${last.status === 'success' ? '成功' : '失败'} · ${relativeTime(last.created_at)}`}>
                          <Badge tone={last.status === 'success' ? 'success' : 'danger'} dot>
                            {last.status === 'success' ? '正常' : '有失败'}
                          </Badge>
                        </Hint>
                      )}
                    </div>

                    <p className="mt-2 flex-1 text-2xs leading-5 text-ink-muted">{a.description}</p>

                    <div className="mt-2 flex flex-wrap gap-1">
                      {a.tools.map((t) => (
                        <Chip key={t}>{t}</Chip>
                      ))}
                    </div>

                    <div className="mt-3 flex items-center gap-2">
                      <Button size="sm" onClick={() => setRunTarget(a)} className="flex-1">
                        <Play className="h-3 w-3" />
                        运行
                      </Button>
                      <Hint content={`参数：${(PARAM_HINTS[a.name] ?? []).map((p) => p.key).join(' / ') || '无（直接运行）'}`}>
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => {
                            setRunTarget(a)
                            setParamText(JSON.stringify(EXAMPLES[a.name] ?? {}, null, 2))
                          }}
                        >
                          <Terminal className="h-3 w-3" />
                        </Button>
                      </Hint>
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <EmptyState title="没有匹配的 Agent" description="清空搜索词再试" />
          )}
        </Section>

        <Section
          title="执行日志"
          description="最近 60 条运行记录；摘要是 Agent 输出 JSON 的前 300 字符，点开可看完整内容"
          noBorder
          bodyClassName="p-0"
          actions={
            <>
              <Select
                value={agentFilter}
                onChange={(e) => setAgentFilter(e.target.value)}
                className="h-7 w-[150px] text-2xs"
                aria-label="按 Agent 过滤日志"
              >
                <option value="">全部 Agent</option>
                {all.map((a) => (
                  <option key={a.name} value={a.name}>
                    {a.display_name}
                  </option>
                ))}
              </Select>
              <Segmented
                size="sm"
                options={[
                  { value: 'all', label: `全部 ${runRows.length}` },
                  { value: 'success', label: `成功 ${runRows.filter((r) => r.status === 'success').length}` },
                  { value: 'failed', label: `失败 ${runRows.filter((r) => r.status !== 'success').length}` },
                ]}
                value={statusFilter}
                onChange={(v) => setStatusFilter(v)}
              />
            </>
          }
        >
          <DataTable
            columns={runColumns}
            rows={shownRuns}
            rowKey={(r) => r.run_no}
            loading={runs.loading}
            error={runs.error}
            onRetry={runs.reload}
            onRowClick={(r) => setActiveRun(r)}
            dense
            defaultPageSize={15}
            emptyTitle="没有运行记录"
            emptyDescription="上面选一个 Agent 运行一次，日志就会出现在这里"
            footnote={agentFilter ? `已按 Agent 过滤：${all.find((a) => a.name === agentFilter)?.display_name ?? agentFilter}；日志来自 agent_runs 表，只保留摘要。` : "日志来自 agent_runs 表，包含每次运行的输入参数与输出摘要；敏感信息未写入日志。"}
          />
        </Section>
      </div>

      {/* 运行参数 */}
      <Modal
        open={!!runTarget}
        onOpenChange={(v) => !v && setRunTarget(null)}
        title={`运行 ${runTarget?.display_name ?? ''}`}
        description={runTarget?.description}
        width="md"
        footer={
          <>
            <Button variant="secondary" size="sm" onClick={() => setRunTarget(null)}>
              取消
            </Button>
            <Button size="sm" onClick={doRun} loading={running}>
              <Play className="h-3.5 w-3.5" />
              开始运行
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          {runTarget && (PARAM_HINTS[runTarget.name] ?? []).length > 0 ? (
            <div>
              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                该 Agent 读取的参数
              </p>
              <div className="space-y-1">
                {(PARAM_HINTS[runTarget.name] ?? []).map((p) => (
                  <div key={p.key} className="flex items-center gap-2 rounded-md border border-line px-2.5 py-1.5">
                    <code className="font-mono text-2xs font-semibold text-brand">{p.key}</code>
                    <span className="rounded bg-[#f1f2f5] px-1 text-2xs text-ink-muted">{p.type}</span>
                    <span className="text-2xs text-ink-muted">{p.note}</span>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2 rounded-md bg-[#fafbfc] px-3 py-2">
              <Wrench className="h-3.5 w-3.5 text-ink-muted" />
              <p className="text-2xs text-ink-muted">该 Agent 不需要参数，直接运行即可</p>
            </div>
          )}

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-2xs font-semibold uppercase tracking-wide text-ink-muted">params（JSON）</p>
              <button
                type="button"
                onClick={() => {
                  setParamText(JSON.stringify(EXAMPLES[runTarget?.name ?? ''] ?? {}, null, 2))
                  setParamError(null)
                }}
                className="text-2xs text-brand hover:underline"
              >
                填入示例
              </button>
            </div>
            <textarea
              value={paramText}
              onChange={(e) => {
                setParamText(e.target.value)
                setParamError(null)
              }}
              spellCheck={false}
              rows={6}
              className={cn(
                'w-full resize-y rounded-lg border bg-surface px-3 py-2 font-mono text-xs leading-5 text-ink outline-none transition-colors',
                paramError ? 'border-danger focus:border-danger' : 'border-line-strong focus:border-brand',
              )}
            />
            {paramError && <p className="mt-1 text-2xs text-danger">{paramError}</p>}
            <p className="mt-1 text-2xs text-ink-muted">
              运行会真实调用后端并写入运行日志，不会修改经营数据。
            </p>
          </div>
        </div>
      </Modal>

      {/* 运行结果 */}
      <Drawer
        open={resultOpen}
        onOpenChange={(v) => !v && setResultOpen(false)}
        title={result ? `${result.agent} 运行结果` : '运行结果'}
        description={result ? `${result.status === 'success' ? '执行成功' : '执行失败'} · ${duration(result.duration_ms)}` : undefined}
        width={620}
        footer={
          <div className="flex items-center justify-between gap-2">
            <Link to="/tasks" className="text-2xs text-brand hover:underline">
              去任务中心看异步任务
            </Link>
            <Button size="sm" onClick={() => setResultOpen(false)}>
              关闭
            </Button>
          </div>
        }
      >
        {result && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={result.status === 'success' ? 'success' : 'danger'} dot>
                {result.status === 'success' ? '成功' : '失败'}
              </Badge>
              <Chip>{result.run_no ?? '未记录运行号'}</Chip>
              <Chip>{duration(result.duration_ms)}</Chip>
              <Badge tone={result.llm_used ? 'brand' : 'neutral'}>{result.llm_used ? '大模型成文' : '规则回退'}</Badge>
            </div>

            {result.error && (
              <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft px-3 py-2 text-xs leading-5 text-danger">
                {result.error}
              </div>
            )}

            <div>
              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">结论</p>
              <p className="whitespace-pre-wrap rounded-lg bg-[#fafbfc] p-3 text-xs leading-6 text-ink">
                {result.summary || '（无结论文本）'}
              </p>
            </div>

            {result.evidence.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">证据</p>
                <ul className="space-y-1">
                  {result.evidence.map((e, i) => (
                    <li key={i} className="flex gap-2 text-xs leading-5 text-ink-soft">
                      <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-ink-muted" />
                      <span>{e}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {result.recommendations.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">建议</p>
                <ol className="space-y-1.5">
                  {result.recommendations.map((r, i) => (
                    <li key={i} className="flex gap-2 rounded-lg border border-line px-3 py-2 text-xs leading-5 text-ink">
                      <span className="tnum shrink-0 font-semibold text-brand">{i + 1}.</span>
                      <span>{r}</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}

            {result.tool_calls.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                  工具调用（{result.tool_calls.length}）
                </p>
                <div className="space-y-1">
                  {result.tool_calls.map((t, i) => (
                    <div key={i} className="rounded-md border border-line px-2.5 py-1.5">
                      <div className="flex items-center justify-between font-mono text-2xs">
                        <span className="text-ink-soft">{t.tool ?? t.name ?? 'tool'}</span>
                        <span className="flex items-center gap-2 text-ink-muted">
                          {typeof t.duration_ms === 'number' && <span>{duration(t.duration_ms)}</span>}
                          <Badge tone={t.ok === false ? 'danger' : 'success'}>{t.ok === false ? '失败' : '成功'}</Badge>
                        </span>
                      </div>
                      {t.arguments && Object.keys(t.arguments).length > 0 && (
                        <p className="mt-0.5 truncate font-mono text-2xs text-ink-muted">
                          {JSON.stringify(t.arguments)}
                        </p>
                      )}
                      {t.error && <p className="mt-0.5 text-2xs text-danger">{t.error}</p>}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {result.data && Object.keys(result.data).length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                  原始 data
                </p>
                <pre className="max-h-[260px] overflow-auto rounded-lg bg-[#0f1420] p-3 font-mono text-2xs leading-5 text-[#d6e0f0]">
                  {JSON.stringify(result.data, null, 2)}
                </pre>
              </div>
            )}
          </div>
        )}
      </Drawer>

      {/* 日志详情 */}
      <Drawer
        open={!!activeRun}
        onOpenChange={(v) => !v && setActiveRun(null)}
        title={activeRun?.run_no ?? ''}
        description={activeRun ? `${activeRun.agent} · ${relativeTime(activeRun.created_at)}` : undefined}
        width={560}
        footer={
          <Button size="sm" onClick={() => setActiveRun(null)}>
            关闭
          </Button>
        }
      >
        {activeRun && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={activeRun.status === 'success' ? 'success' : 'danger'} dot>
                {activeRun.status === 'success' ? '成功' : '失败'}
              </Badge>
              <Chip>{duration(activeRun.duration_ms)}</Chip>
              <Chip>{activeRun.agent}</Chip>
            </div>

            {activeRun.error && (
              <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft px-3 py-2 text-xs leading-5 text-danger">
                {activeRun.error}
              </div>
            )}

            <div>
              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                输入参数（tools 字段）
              </p>
              <pre className="overflow-auto rounded-lg bg-[#fafbfc] p-3 font-mono text-2xs leading-5 text-ink-soft">
                {activeRun.tools || '{}'}
              </pre>
            </div>

            <div>
              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                输出摘要（截断至 300 字符）
              </p>
              <pre className="max-h-[320px] overflow-auto whitespace-pre-wrap rounded-lg bg-[#fafbfc] p-3 font-mono text-2xs leading-5 text-ink-soft">
                {parseSummary(activeRun.summary).json
                  ? JSON.stringify(parseSummary(activeRun.summary).json, null, 2)
                  : activeRun.summary || '—'}
              </pre>
            </div>

            <div className="flex items-center gap-2 rounded-lg bg-[#fafbfc] px-3 py-2">
              <Cpu className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
              <p className="text-2xs leading-4 text-ink-muted">
                日志只保留摘要；要看完整输出请在对应业务页面重新运行该 Agent。
              </p>
            </div>
          </div>
        )}
      </Drawer>
    </>
  )
}
