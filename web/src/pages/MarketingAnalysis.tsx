import * as React from 'react'
import { BarChart3, RefreshCw, Sparkles, TrendingDown, TrendingUp } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AdRow, AgentResult } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { useAgentJob } from '@/lib/useAgentJob'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Progress, Select } from '@/components/ui/primitives'
import { Drawer, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { adSummary } from '@/lib/derive'
import { BarList, CHART_COLORS, ColumnChart, DonutChart } from '@/components/charts'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { cn } from '@/lib/utils'

/** 效率分层：以 ROAS 3 为盈亏参考线、以花费中位数为规模线，把活动切四象限 */
type Quad = 'scale' | 'fix' | 'watch' | 'cut'

const QUAD_META: Record<Quad, { label: string; desc: string; tone: 'success' | 'warning' | 'danger' | 'info' }> = {
  scale: { label: '加投区', desc: '花费高且 ROAS≥3，可继续放量', tone: 'success' },
  fix: { label: '抢救区', desc: '花费高但 ROAS<3，优先降本或改素材', tone: 'danger' },
  watch: { label: '观察区', desc: '花费低且 ROAS≥3，小步加预算验证', tone: 'info' },
  cut: { label: '削减区', desc: '花费低且 ROAS<3，效果差但影响有限', tone: 'warning' },
}

export default function MarketingAnalysis() {
  const [market, setMarket] = usePersistentState('mkt-market', '')
  const [quad, setQuad] = React.useState<Quad | null>(null)
  const [advice, setAdvice] = React.useState<AgentResult | null>(null)
  const { run: runAgentJob, running } = useAgentJob('marketing-analysis', (res, err, meta) => {
    if (!res) {
      toast.error('无法执行营销 Agent', err || '后台任务失败')
      setAdviceOpen(false)
      return
    }
    setAdvice(res)
    // 缓存回填的旧结果不再提示
    if (meta?.cached) return
    if (res.status === 'success') {
      toast.success('营销建议已生成', `耗时 ${res.duration_ms} ms · ${res.llm_used ? '大模型成文' : '规则回退'}`)
    } else {
      toast.error('Agent 执行失败', res.error || '请查看运行详情')
    }
  })
  const [adviceOpen, setAdviceOpen] = React.useState(false)
  const toast = useToast()

  const list = useAsync<AdRow[]>(() => api.adPerformance(50), [])

  const all = list.data ?? []
  const markets = React.useMemo(
    () => Array.from(new Set(all.map((a) => a.market))).sort(),
    [all],
  )

  const rows = React.useMemo(() => {
    const base = market ? all.filter((a) => a.market === market) : all
    return [...base].sort((a, b) => b.spend - a.spend)
  }, [all, market])

  // 花费中位数作为「规模线」，避免用绝对值拍脑袋
  const spendMedian = React.useMemo(() => {
    if (!rows.length) return 0
    const arr = rows.map((r) => r.spend).sort((a, b) => a - b)
    const mid = Math.floor(arr.length / 2)
    return arr.length % 2 ? arr[mid] : (arr[mid - 1] + arr[mid]) / 2
  }, [rows])

  const classify = React.useCallback(
    (a: AdRow): Quad => {
      const big = a.spend >= spendMedian
      const good = a.roas >= 3
      if (big && good) return 'scale'
      if (big && !good) return 'fix'
      if (!big && good) return 'watch'
      return 'cut'
    },
    [spendMedian],
  )

  const quads = React.useMemo(() => {
    const map: Record<Quad, AdRow[]> = { scale: [], fix: [], watch: [], cut: [] }
    rows.forEach((r) => map[classify(r)].push(r))
    return map
  }, [rows, classify])

  const shown = quad ? rows.filter((r) => classify(r) === quad) : rows
  const s = adSummary(shown)

  const byMarket = React.useMemo(() => {
    const m = new Map<string, { spend: number; sales: number; orders: number }>()
    rows.forEach((r) => {
      const cur = m.get(r.market) ?? { spend: 0, sales: 0, orders: 0 }
      cur.spend += r.spend
      cur.sales += r.attributed_sales
      cur.orders += r.attributed_orders
      m.set(r.market, cur)
    })
    return Array.from(m.entries()).map(([k, v]) => ({
      name: k,
      花费: Number(v.spend.toFixed(0)),
      归因销售: Number(v.sales.toFixed(0)),
    }))
  }, [rows])

  // 按站点聚合花费结构：单个活动名过长会撑坏图例，站点维度也只有 4 个切片
  const spendDonut = React.useMemo(() => {
    const m = new Map<string, number>()
    rows.filter((r) => r.spend > 0).forEach((r) => {
      m.set(r.market, (m.get(r.market) ?? 0) + r.spend)
    })
    return Array.from(m.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([k, v], i) => ({
        name: `${k} 站`,
        value: Number(v.toFixed(2)),
        color: [CHART_COLORS.brand, CHART_COLORS.sky, CHART_COLORS.teal, CHART_COLORS.amber][i % 4],
      }))
  }, [rows])

  const worst = rows
    .filter((r) => r.spend > 0)
    .slice()
    .sort((a, b) => b.acos_pct - a.acos_pct)
    .slice(0, 5)
  const best = rows
    .filter((r) => r.spend > 0)
    .slice()
    .sort((a, b) => b.roas - a.roas)
    .slice(0, 5)

  function runAdvisor() {
    setAdviceOpen(true)
    runAgentJob('marketing', { limit: 20 })
  }

  const columns: Column<AdRow>[] = [
    {
      key: 'name',
      header: '广告活动',
      width: 240,
      value: (a) => a.name,
      render: (a) => (
        <div className="min-w-0">
          <p className="truncate text-xs font-medium text-ink" title={a.name}>
            {a.name}
          </p>
          <div className="mt-1 flex items-center gap-1.5">
            <Chip>{a.market}</Chip>
            <Chip>预算 ${num(a.daily_budget)}/天</Chip>
          </div>
        </div>
      ),
    },
    {
      key: 'spend',
      header: '花费',
      align: 'right',
      sortable: true,
      value: (a) => a.spend,
      render: (a) => <span className="tnum text-xs">{money(a.spend)}</span>,
    },
    {
      key: 'sales',
      header: '归因销售',
      align: 'right',
      sortable: true,
      value: (a) => a.attributed_sales,
      render: (a) => <span className="tnum text-xs">{money(a.attributed_sales)}</span>,
    },
    {
      key: 'roas',
      header: 'ROAS',
      align: 'right',
      sortable: true,
      width: 110,
      value: (a) => a.roas,
      render: (a) => (
        <div className="flex items-center justify-end gap-1.5">
          <span
            className={cn(
              'tnum text-xs font-semibold',
              a.roas >= 4 ? 'text-success' : a.roas >= 3 ? 'text-ink' : a.roas >= 2 ? 'text-warning' : 'text-danger',
            )}
          >
            {a.roas.toFixed(2)}
          </span>
          {a.roas >= 3 ? (
            <TrendingUp className="h-3 w-3 text-success" />
          ) : (
            <TrendingDown className="h-3 w-3 text-danger" />
          )}
        </div>
      ),
    },
    {
      key: 'acos',
      header: 'ACOS',
      align: 'right',
      sortable: true,
      width: 120,
      value: (a) => a.acos_pct,
      render: (a) => (
        <div className="flex items-center justify-end gap-2">
          <Progress
            value={Math.min(100, a.acos_pct)}
            tone={a.acos_pct > 35 ? 'danger' : a.acos_pct > 25 ? 'warning' : 'success'}
            height={5}
            className="max-w-[52px]"
          />
          <span className="tnum w-10 shrink-0 text-right text-2xs text-ink-soft">{pct(a.acos_pct, 1)}</span>
        </div>
      ),
    },
    {
      key: 'ctr',
      header: 'CTR',
      align: 'right',
      sortable: true,
      value: (a) => a.ctr_pct,
      render: (a) => <span className="tnum text-2xs text-ink-soft">{a.ctr_pct.toFixed(2)}%</span>,
    },
    {
      key: 'cvr',
      header: 'CVR',
      align: 'right',
      sortable: true,
      value: (a) => a.cvr_pct,
      render: (a) => (
        <span className={cn('tnum text-2xs', a.cvr_pct >= 8 ? 'text-success' : 'text-ink-soft')}>
          {a.cvr_pct.toFixed(2)}%
        </span>
      ),
    },
    {
      key: 'diag',
      header: '诊断',
      width: 96,
      value: (a) => QUAD_META[classify(a)].label,
      render: (a) => {
        const m = QUAD_META[classify(a)]
        return <Badge tone={m.tone}>{m.label}</Badge>
      },
    },
  ]

  return (
    <>
      <PageHeader
        title="营销分析"
        description="按广告活动的花费规模与 ROAS 做四象限分层，区分「该加投」与「该抢救」；筛选、排序、分层都基于真实投放明细计算。"
        meta={
          <>
            <Badge tone="neutral">数据源 /api/analytics/ads</Badge>
            <span className="text-2xs text-ink-muted">
              共 {all.length} 个活动 · 规模线（花费中位数）{money(spendMedian)}
            </span>
          </>
        }
        actions={
          <>
            <Select
              value={market}
              onChange={(e) => setMarket(e.target.value)}
              className="w-[120px]"
              aria-label="站点筛选"
            >
              <option value="">全部站点</option>
              {markets.map((m) => (
                <option key={m} value={m}>
                  {m} 站
                </option>
              ))}
            </Select>
            <Button variant="secondary" size="sm" onClick={() => list.reload()} loading={list.loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </Button>
            <Button size="sm" onClick={runAdvisor} loading={running}>
              <Sparkles className="h-3.5 w-3.5" />
              让 Agent 出建议
            </Button>
          </>
        }
      />

      <div className="space-y-4">
        <StatStrip
          items={[
            { label: '花费', value: money(s.spend) },
            { label: '归因销售', value: money(s.sales) },
            { label: '综合 ROAS', value: s.roas.toFixed(2), tone: s.roas >= 3 ? 'positive' : 'negative', hint: '≥3 视为健康' },
            { label: '综合 ACOS', value: pct(s.acos, 1), tone: s.acos > 35 ? 'negative' : 'default' },
            { label: 'CTR', value: `${s.ctr.toFixed(2)}%` },
            { label: 'CVR', value: `${s.cvr.toFixed(2)}%`, hint: '<8% 应先优化素材' },
          ]}
        />

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
          <Section
            title="站点花费与产出"
            description="同一站点内比较投入与归因销售额，缺口越大的站点投放效率越低"
            className="xl:col-span-2"
            noBorder
            bodyClassName="p-4 pt-3"
          >
            {list.loading && !list.data ? (
              <div className="h-[220px] animate-pulse rounded-md bg-[#f6f7f9]" />
            ) : byMarket.length ? (
              <ColumnChart
                data={byMarket}
                xKey="name"
                series={[
                  { key: '花费', name: '广告花费', color: CHART_COLORS.amber },
                  { key: '归因销售', name: '归因销售', color: CHART_COLORS.brand },
                ]}
                height={228}
                formatter={(v) => moneyCompact(Number(v))}
              />
            ) : (
              <EmptyState title="没有广告活动" description="当前站点下没有投放记录" />
            )}
          </Section>

          <Section title="效率四象限" description="点击任一象限可筛选下方明细" noBorder bodyClassName="p-4 pt-3">
            <div className="grid grid-cols-2 gap-2">
              {(Object.keys(QUAD_META) as Quad[]).map((k) => {
                const m = QUAD_META[k]
                const items = quads[k]
                const spend = items.reduce((a, b) => a + b.spend, 0)
                const active = quad === k
                return (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setQuad(active ? null : k)}
                    className={cn(
                      'rounded-lg border p-2.5 text-left transition-all',
                      active
                        ? 'border-brand bg-brand-soft/60 ring-1 ring-brand/30'
                        : 'border-line bg-surface hover:border-[#d8dbe3] hover:bg-[#fafbfc]',
                    )}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span className="text-2xs font-semibold text-ink">{m.label}</span>
                      <span className="tnum text-sm font-semibold text-ink">{items.length}</span>
                    </div>
                    <p className="mt-1 text-2xs leading-4 text-ink-muted">{m.desc}</p>
                    <p className="tnum mt-1.5 text-2xs text-ink-soft">花费 {money(spend)}</p>
                  </button>
                )
              })}
            </div>
            {quad && (
              <button
                type="button"
                onClick={() => setQuad(null)}
                className="mt-2 w-full rounded-md border border-line py-1 text-2xs text-ink-muted hover:bg-[#fafbfc] hover:text-ink"
              >
                取消筛选，显示全部 {rows.length} 个活动
              </button>
            )}
          </Section>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Section
            title="ACOS 最高（优先降本）"
            description="ACOS 高于 35% 基本吃掉全部毛利，先降出价或改素材"
            actions={<Badge tone="danger">{worst.length} 个</Badge>}
          >
            {worst.length ? (
              <BarList
                items={worst.map((a) => ({
                  label: a.name.length > 18 ? `${a.name.slice(0, 18)}…` : a.name,
                  sublabel: a.market,
                  value: Number(a.acos_pct.toFixed(1)),
                  hint: `花费 ${money(a.spend)} · ROAS ${a.roas.toFixed(2)}`,
                }))}
                valueFormatter={(v) => `${v}%`}
                color={CHART_COLORS.rose}
              />
            ) : (
              <EmptyState title="暂无数据" />
            )}
          </Section>

          <Section
            title="ROAS 最高（值得加投）"
            description="ROAS≥3 且仍有预算空间的活动，可优先承接新增预算"
            actions={<Badge tone="success">{best.length} 个</Badge>}
          >
            {best.length ? (
              <BarList
                items={best.map((a) => ({
                  label: a.name.length > 18 ? `${a.name.slice(0, 18)}…` : a.name,
                  sublabel: a.market,
                  value: Number(a.roas.toFixed(2)),
                  hint: `花费 ${money(a.spend)} · ACOS ${pct(a.acos_pct, 1)}`,
                }))}
                valueFormatter={(v) => v.toFixed(2)}
                color={CHART_COLORS.teal}
              />
            ) : (
              <EmptyState title="暂无数据" />
            )}
          </Section>
        </div>

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-4">
          <Section title="站点花费结构" description="按站点汇总的预算占比" className="xl:col-span-1">
            {spendDonut.length ? (
              <DonutChart
                data={spendDonut}
                height={230}
                centerLabel="总花费"
                centerValue={moneyCompact(s.spend)}
                valueFormatter={(v) => money(v)}
              />
            ) : (
              <EmptyState title="暂无数据" />
            )}
          </Section>

          <Section
            title={quad ? `${QUAD_META[quad].label} · 活动明细` : '全部活动明细'}
            description="ACOS 越低越好；ROAS≥3 为健康线，CVR<8% 说明流量质量或详情页有问题"
            className="xl:col-span-3"
            noBorder
            bodyClassName="p-0"
            actions={
              quad ? (
                <Button variant="ghost" size="sm" onClick={() => setQuad(null)}>
                  清除象限筛选
                </Button>
              ) : null
            }
          >
            <DataTable
              columns={columns}
              rows={shown}
              rowKey={(a) => String(a.campaign_id)}
              loading={list.loading}
              error={list.error}
              onRetry={list.reload}
              defaultPageSize={10}
              emptyTitle="没有符合条件的活动"
              emptyDescription="调整站点或象限筛选后再试"
              footnote={`共 ${shown.length} 个活动；花费按近 180 天广告日报汇总，与财务中心广告费口径一致。`}
            />
          </Section>
        </div>
      </div>

      <Drawer
        open={adviceOpen}
        onOpenChange={(v) => !v && setAdviceOpen(false)}
        title="营销广告 Agent 建议"
        description="由本地 Agent 读取真实广告明细后生成，未接入的大模型会退化为规则结论"
        width={560}
        footer={
          <div className="flex items-center justify-between gap-2">
            <Hint content="Agent 只读取数据、不修改投放；预算调整需在广告平台手动执行">
              <span className="text-2xs text-ink-muted">只读分析</span>
            </Hint>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" onClick={runAdvisor} loading={running}>
                <RefreshCw className="h-3.5 w-3.5" />
                重新运行
              </Button>
              <Button size="sm" onClick={() => setAdviceOpen(false)}>
                关闭
              </Button>
            </div>
          </div>
        }
      >
        {running && !advice ? (
          <div className="space-y-3">
            <div className="h-3 w-1/3 animate-pulse rounded bg-[#eef0f4]" />
            <div className="h-16 animate-pulse rounded bg-[#eef0f4]" />
            <div className="h-3 w-2/3 animate-pulse rounded bg-[#eef0f4]" />
          </div>
        ) : advice ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={advice.status === 'success' ? 'success' : 'danger'}>
                {advice.status === 'success' ? '执行成功' : '执行失败'}
              </Badge>
              <Chip>{advice.agent}</Chip>
              <Chip>{advice.duration_ms} ms</Chip>
              <Badge tone={advice.llm_used ? 'brand' : 'neutral'}>
                {advice.llm_used ? '大模型成文' : '规则回退'}
              </Badge>
            </div>

            {advice.error && (
              <div className="rounded-lg border border-[#f5c6c6] bg-danger-soft px-3 py-2 text-xs text-danger">
                {advice.error}
              </div>
            )}

            <div>
              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">结论</p>
              <p className="whitespace-pre-wrap rounded-lg bg-[#fafbfc] p-3 text-xs leading-6 text-ink">
                {advice.summary || '（Agent 未返回结论文本）'}
              </p>
            </div>

            {advice.evidence.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">证据</p>
                <ul className="space-y-1">
                  {advice.evidence.map((e, i) => (
                    <li key={i} className="flex gap-2 text-xs text-ink-soft">
                      <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-ink-muted" />
                      <span className="leading-5">{e}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {advice.recommendations.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">建议动作</p>
                <ol className="space-y-1.5">
                  {advice.recommendations.map((r, i) => (
                    <li key={i} className="flex gap-2 rounded-lg border border-line px-3 py-2 text-xs leading-5 text-ink">
                      <span className="tnum shrink-0 font-semibold text-brand">{i + 1}.</span>
                      <span>{r}</span>
                    </li>
                  ))}
                </ol>
              </div>
            )}

            {advice.tool_calls.length > 0 && (
              <div>
                <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">工具调用</p>
                <div className="space-y-1">
                  {advice.tool_calls.map((t, i) => (
                    <div
                      key={i}
                      className="flex items-center justify-between rounded-md border border-line px-2.5 py-1.5 font-mono text-2xs"
                    >
                      <span className="text-ink-soft">{t.tool ?? t.name ?? 'tool'}</span>
                      <span className="flex items-center gap-2 text-ink-muted">
                        {typeof t.duration_ms === 'number' && <span>{t.duration_ms} ms</span>}
                        <Badge tone={t.ok === false ? 'danger' : 'success'}>{t.ok === false ? '失败' : '成功'}</Badge>
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <EmptyState title="尚未运行" description="点击「重新运行」让 Agent 分析当前广告数据" />
        )}
      </Drawer>
    </>
  )
}
