import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  AlertTriangle, CheckCircle2, Filter, Loader2, PackageSearch, Sparkles, X,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AgentResult, ProductRow } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { useAgentJob } from '@/lib/useAgentJob'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Field, Segmented, Select } from '@/components/ui/primitives'
import { Drawer, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { LevelBar, ProductAvatar, SkuLink } from '@/components/domain'
import { money, num, pct } from '@/lib/format'
import { cn } from '@/lib/utils'

interface Candidate {
  product_id: number
  sku: string
  title: string
  price_usd: number
  cost_usd: number
  net_margin_pct: number
  net_profit_usd: number
  breakeven_price_usd: number
  review_count: number
  weight_g: number
  score: number
  risk_flags: number
}

const MARKETS = ['US', 'DE', 'UK', 'JP']

export default function Selection() {
  const toast = useToast()
  const navigate = useNavigate()
  // 选品条件持久化：切换页面/刷新后仍保留上次选的站点与品类，不再"变回默认值"
  const [market, setMarket] = usePersistentState('selection:market', 'US')
  const [category, setCategory] = usePersistentState('selection:category', '')
  const [topN, setTopN] = usePersistentState('selection:top-n', '10')
  const { run: runAgentJob, running, elapsed } = useAgentJob(
    'selection',
    (res, err, meta) => {
      if (!res) {
        toast.error('选品失败', err || '后台任务失败')
        return
      }
      setResult(res)
      // 从缓存回填的旧结果不再弹提示，否则每次进入页面都会提示一次"完成"
      if (meta?.cached) return
      if (res.status === 'success') {
        toast.success('选品完成', `${((res.data?.candidates as Candidate[]) ?? []).length} 个候选，按综合得分排序`)
      } else {
        toast.error('选品失败', res.error || 'Agent 未返回结果')
      }
    },
  )
  const [result, setResult] = React.useState<AgentResult | null>(null)
  const [minScore, setMinScore] = React.useState('0')
  const [minMargin, setMinMargin] = React.useState('0')
  const [sortBy, setSortBy] = React.useState('score')
  const [active, setActive] = React.useState<Candidate | null>(null)

  const pool = useAsync<{ total: number; items: ProductRow[] }>(() => api.products({ limit: 200 }), [])
  const categories = React.useMemo(() => {
    const s = new Set<string>()
    ;(pool.data?.items ?? []).forEach((p) => s.add(p.category))
    return [...s].sort()
  }, [pool.data])

  React.useEffect(() => {
    if (!category && categories.length) setCategory(categories[0])
  }, [categories, category, setCategory])

  const candidates: Candidate[] = React.useMemo(() => {
    const raw = (result?.data?.candidates ?? []) as Candidate[]
    return raw
      .filter((c) => c.score >= Number(minScore) && c.net_margin_pct >= Number(minMargin))
      .sort((a, b) => {
        if (sortBy === 'margin') return b.net_margin_pct - a.net_margin_pct
        if (sortBy === 'price') return a.price_usd - b.price_usd
        if (sortBy === 'weight') return a.weight_g - b.weight_g
        if (sortBy === 'risk') return a.risk_flags - b.risk_flags
        return b.score - a.score
      })
  }, [result, minScore, minMargin, sortBy])

  const all = ((result?.data?.candidates ?? []) as Candidate[]) ?? []
  const facts = (result?.data?.facts ?? {}) as Record<string, unknown>

  const run = () => {
    setResult(null)
    runAgentJob('product_selection', { category, market, top_n: Number(topN) })
  }

  const columns: Column<Candidate>[] = [
    {
      key: 'rankscore',
      header: '排名 / 得分',
      width: 120,
      render: (c) => {
        const idx = candidates.findIndex((x) => x.product_id === c.product_id) + 1
        return (
          <div className="flex items-center gap-2">
            <span className="tnum w-5 text-2xs font-semibold text-ink-muted">{idx}</span>
            <div className="w-[52px]">
              <LevelBar value={Math.max(0, c.score)} max={100} tone={c.score >= 80 ? 'success' : c.score >= 60 ? 'brand' : 'warning'} />
            </div>
            <span className="tnum text-xs font-semibold text-ink">{c.score.toFixed(1)}</span>
          </div>
        )
      },
    },
    {
      key: 'title',
      header: '候选商品',
      width: 320,
      value: (c) => c.sku,
      render: (c) => (
        <div className="flex items-center gap-2.5">
          <ProductAvatar title={c.title} size={30} />
          <div className="min-w-0">
            <p className="truncate text-xs font-medium text-ink" title={c.title}>
              {c.title}
            </p>
            <p className="flex items-center gap-1 font-mono text-2xs text-ink-muted">
              <SkuLink id={c.product_id} sku={c.sku} />
              <span>· 评论 {num(c.review_count)} · {num(c.weight_g)}g</span>
            </p>
          </div>
        </div>
      ),
    },
    {
      key: 'price_usd',
      header: '售价',
      width: 80,
      align: 'right',
      sortable: true,
      value: (c) => c.price_usd,
      render: (c) => <span className="text-xs font-medium text-ink">{money(c.price_usd)}</span>,
    },
    {
      key: 'net_margin_pct',
      header: '净利率',
      width: 96,
      align: 'right',
      sortable: true,
      value: (c) => c.net_margin_pct,
      render: (c) => (
        <span className={cn('tnum text-xs font-medium', c.net_margin_pct >= 15 ? 'text-success' : c.net_margin_pct >= 8 ? 'text-warning' : 'text-danger')}>
          {pct(c.net_margin_pct)}
        </span>
      ),
    },
    {
      key: 'net_profit_usd',
      header: '单件净利',
      width: 88,
      align: 'right',
      sortable: true,
      value: (c) => c.net_profit_usd,
      render: (c) => <span className="tnum text-2xs text-ink-soft">{money(c.net_profit_usd)}</span>,
    },
    {
      key: 'breakeven_price_usd',
      header: '保本价',
      width: 84,
      align: 'right',
      value: (c) => c.breakeven_price_usd,
      render: (c) => <span className="tnum text-2xs text-ink-muted">{money(c.breakeven_price_usd)}</span>,
    },
    {
      key: 'risk_flags',
      header: '风险扣分',
      width: 96,
      align: 'right',
      sortable: true,
      value: (c) => c.risk_flags,
      render: (c) =>
        c.risk_flags > 0 ? (
          <Badge tone={c.risk_flags >= 25 ? 'danger' : 'warning'}>-{c.risk_flags}</Badge>
        ) : (
          <span className="text-2xs text-success">无</span>
        ),
    },
    {
      key: 'ops',
      header: '',
      width: 72,
      align: 'right',
      render: (c) => (
        <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setActive(c) }}>
          详情
        </Button>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="AI 智能选品"
        description="按净利率、需求、竞争度、价格匹配度加权打分（权重 40/25/20/15），再按重量与成本结构扣风险分；评分逻辑写在选品 Agent 里，可复核"
        actions={
          <Button
            variant="primary"
            size="md"
            loading={running}
            disabled={!category}
            leftIcon={<Sparkles className="h-3.5 w-3.5" />}
            onClick={run}
          >
            {running ? `后台分析中 ${elapsed}s` : '开始选品'}
          </Button>
        }
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="选品条件" description="品类来自商品库实际存在的分类，不用假选项" className="xl:col-span-4" bodyClassName="p-4">
          <div className="grid grid-cols-2 gap-2">
            <Field label="站点">
              <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-8 text-xs">
                {MARKETS.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="候选数量">
              <Select value={topN} onChange={(e) => setTopN(e.target.value)} className="h-8 text-xs">
                {['5', '10', '20', '30'].map((n) => (
                  <option key={n} value={n}>
                    前 {n} 个
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Field label="品类" className="mt-2" hint={`商品库共有 ${categories.length} 个品类`}>
            <Select value={category} onChange={(e) => setCategory(e.target.value)} className="h-8 text-xs">
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
          </Field>
          <div className="mt-3 rounded-md bg-surface-muted px-3 py-2 text-2xs leading-5 text-ink-muted">
            选品 Agent 会先按品类 + 站点拉取最多 100 个候选，逐个计算单件经济模型，再与同品类竞品均价对比。
            整个过程是确定性计算，只有结论文案可能调用大模型。
          </div>
        </Section>

        <Section title="本轮结论" description="来自 /api/agents/product_selection/run" className="xl:col-span-8" bodyClassName="p-4">
          {running ? (
            <div className="flex flex-col items-center justify-center py-10">
              <Loader2 className="h-5 w-5 animate-spin text-brand" />
              <p className="mt-2 text-xs text-ink-soft">正在后台计算候选商品的单件经济模型… {elapsed}s</p>
              <p className="mt-1 text-2xs text-ink-muted">可切换页面或做其它操作，完成后结果会回到这里</p>
            </div>
          ) : !result ? (
            <div className="flex flex-col items-center justify-center py-10">
              <PackageSearch className="h-6 w-6 text-ink-muted" />
              <p className="mt-2 text-xs font-medium text-ink">还没有运行选品</p>
              <p className="mt-1 text-2xs text-ink-muted">选好站点与品类后点右上角「开始选品」</p>
            </div>
          ) : (
            <>
              <p className="text-xs leading-6 text-ink-soft">{result.summary}</p>
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <Badge tone={result.llm_used ? 'brand' : 'neutral'} dot>
                  {result.llm_used ? '结论由模型生成' : '结论为模板拼装'}
                </Badge>
                {facts.category ? <Chip>{String(facts.category)}</Chip> : null}
                {facts.market ? <Chip>{String(facts.market)}</Chip> : null}
                {facts.pool_size != null && <Chip>候选池 {String(facts.pool_size)}</Chip>}
                {facts.avg_competitor_price_usd != null && <Chip>竞品均价 {money(Number(facts.avg_competitor_price_usd))}</Chip>}
              </div>
              {result.recommendations?.length > 0 && (
                <ul className="mt-2.5 space-y-1 border-t border-line pt-2">
                  {result.recommendations.map((r, i) => (
                    <li key={i} className="text-2xs leading-5 text-brand-ink">
                      → {r}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </Section>
      </div>

      {result && (
        <StatStrip
          className="mb-3"
          items={[
            { label: '候选商品', value: num(all.length) },
            { label: '当前筛选后', value: num(candidates.length) },
            { label: '平均得分', value: all.length ? (all.reduce((s, c) => s + c.score, 0) / all.length).toFixed(1) : '—' },
            {
              label: '平均净利率',
              value: all.length ? pct(all.reduce((s, c) => s + c.net_margin_pct, 0) / all.length) : '—',
            },
            {
              label: '有风险扣分的',
              value: num(all.filter((c) => c.risk_flags > 0).length),
              tone: all.some((c) => c.risk_flags >= 25) ? 'warning' : 'default',
            },
          ]}
        />
      )}

      {result ? (
        <DataTable
          rows={candidates}
          columns={columns}
          rowKey={(c) => String(c.product_id)}
          defaultPageSize={20}
          onRowClick={(c) => setActive(c)}
          emptyTitle="筛选后没有候选"
          emptyDescription="放低得分或净利率门槛试试"
          toolbar={
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <span className="flex items-center gap-1 text-2xs text-ink-muted">
                <Filter className="h-3 w-3" /> 筛选
              </span>
              <Select value={minScore} onChange={(e) => setMinScore(e.target.value)} className="h-8 w-[130px] text-xs">
                <option value="0">得分不限</option>
                <option value="80">得分 ≥ 80</option>
                <option value="70">得分 ≥ 70</option>
                <option value="60">得分 ≥ 60</option>
              </Select>
              <Select value={minMargin} onChange={(e) => setMinMargin(e.target.value)} className="h-8 w-[140px] text-xs">
                <option value="0">净利率不限</option>
                <option value="10">净利率 ≥ 10%</option>
                <option value="15">净利率 ≥ 15%</option>
                <option value="20">净利率 ≥ 20%</option>
              </Select>
              <div className="ml-auto flex items-center gap-2">
                <span className="text-2xs text-ink-muted">排序</span>
                <Select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="h-8 w-[132px] text-xs">
                  <option value="score">综合得分</option>
                  <option value="margin">净利率</option>
                  <option value="price">售价</option>
                  <option value="weight">重量（轻优先）</option>
                  <option value="risk">风险扣分（少优先）</option>
                </Select>
              </div>
            </div>
          }
          footnote={`共 ${candidates.length} 个候选 · 评分权重：净利率 40%、需求 25%、竞争 20%、价格匹配 15%`}
        />
      ) : (
        <div className="card flex flex-col items-center justify-center py-16">
          <Sparkles className="h-6 w-6 text-ink-muted" />
          <p className="mt-2 text-xs font-medium text-ink">运行一次选品，得到带双评分的候选清单</p>
          <p className="mt-1 text-2xs text-ink-muted">列表会同时给出综合得分与净利率，方便在「好卖」与「赚钱」之间权衡</p>
        </div>
      )}

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && setActive(null)}
        title={active ? active.sku : ''}
        description={active?.title}
        width={520}
        footer={
          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              navigate(`/products?focus=${active?.product_id}`)
              setActive(null)
            }}
          >
            查看商品详情
          </Button>
        }
      >
        {active && (
          <div className="space-y-4 p-5">
            <div className="grid grid-cols-2 gap-2">
              {[
                { label: '综合得分', value: active.score.toFixed(1), tone: active.score >= 80 ? 'text-success' : 'text-ink' },
                { label: '净利率', value: pct(active.net_margin_pct), tone: active.net_margin_pct >= 15 ? 'text-success' : 'text-warning' },
                { label: '售价', value: money(active.price_usd) },
                { label: '单件净利', value: money(active.net_profit_usd) },
                { label: '保本价', value: money(active.breakeven_price_usd) },
                { label: '风险扣分', value: `-${active.risk_flags}` },
              ].map((it) => (
                <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
                  <p className="text-2xs text-ink-muted">{it.label}</p>
                  <p className={cn('tnum mt-0.5 text-sm font-semibold', it.tone ?? 'text-ink')}>{it.value}</p>
                </div>
              ))}
            </div>

            <div className="rounded-lg border border-line p-3">
              <p className="text-xs font-semibold text-ink">为什么是这个分数</p>
              <ul className="mt-1.5 space-y-1 text-2xs leading-5 text-ink-soft">
                <li>
                  · 净利率 {pct(active.net_margin_pct)} → 毛利分 {Math.min(100, (active.net_margin_pct / 30) * 100).toFixed(0)}/100（以 30% 为满分）
                </li>
                <li>· 评论数 {num(active.review_count)} → 需求分 {(Math.min(100, Math.sqrt(active.review_count + 20) * 2)).toFixed(0)}/100</li>
                <li>· 竞争分 {Math.min(100, 100 - active.review_count / 120).toFixed(0)}/100（评论越多越拥挤）</li>
                <li>· 重量 {num(active.weight_g)}g {active.weight_g > 1000 ? '→ 扣 12 分（头程成本高）' : '→ 未扣分'}</li>
                {active.net_margin_pct < 8 && <li className="text-danger">· 净利率低于 8% → 扣 25 分</li>}
                {active.cost_usd / Math.max(active.price_usd, 1e-6) > 0.35 && (
                  <li className="text-warning">· 采购成本占售价超过 35% → 扣 12 分</li>
                )}
              </ul>
            </div>

            <div className="flex items-start gap-2 rounded-lg bg-info-soft px-3 py-2.5">
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-info" />
              <p className="text-2xs leading-5 text-info">
                下一步：到「供应商管理」比价并确认起订量与交期，再到「利润计算」跑目标毛利定价，
                确认可落地后再进入 Listing 优化。
              </p>
            </div>

            {active.risk_flags >= 25 && (
              <div className="flex items-start gap-2 rounded-lg bg-danger-soft px-3 py-2.5">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-danger" />
                <p className="text-2xs leading-5 text-danger">
                  风险扣分较高（{active.risk_flags} 分），不建议直接入场；先与供应商重谈价格，或换更轻的规格。
                </p>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </>
  )
}
