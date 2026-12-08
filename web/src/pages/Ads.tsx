import * as React from 'react'
import { Megaphone, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AdRow } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Hint, Progress, Select } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { MetricRow } from '@/components/domain'
import { adSummary } from '@/lib/derive'
import { ColumnChart, CHART_COLORS, BarList } from '@/components/charts'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { cn } from '@/lib/utils'

const SORTS = [
  { value: 'acos', label: '按 ACOS（高→低）' },
  { value: 'roas', label: '按 ROAS（高→低）' },
  { value: 'spend', label: '按花费' },
]

export default function Ads() {
  const [market, setMarket] = usePersistentState('ads-market', '')
  const [sortBy, setSortBy] = usePersistentState('ads-sort', 'acos')
  const [active, setActive] = React.useState<AdRow | null>(null)

  const list = useAsync<AdRow[]>(() => api.adPerformance(50), [])
  const all = list.data ?? []

  const rows = React.useMemo(() => {
    let r = market ? all.filter((a) => a.market === market) : all
    r = [...r]
    if (sortBy === 'acos') r.sort((a, b) => b.acos_pct - a.acos_pct)
    else if (sortBy === 'roas') r.sort((a, b) => b.roas - a.roas)
    else r.sort((a, b) => b.spend - a.spend)
    return r
  }, [all, market, sortBy])

  const s = adSummary(rows)
  const bad = rows.filter((a) => a.spend > 0 && a.acos_pct > 35)
  const good = rows.filter((a) => a.spend > 0 && a.roas >= 4)

  const chart = [...rows]
    .sort((a, b) => b.spend - a.spend)
    .slice(0, 6)
    .map((a) => ({
      name: a.name.length > 10 ? `${a.name.slice(0, 10)}…` : a.name,
      花费: Number(a.spend.toFixed(0)),
      归因销售: Number(a.attributed_sales.toFixed(0)),
    }))

  const columns: Column<AdRow>[] = [
    {
      key: 'name',
      header: '广告活动',
      width: 240,
      value: (a) => a.name,
      render: (a) => (
        <div>
          <p className="truncate text-xs font-medium text-ink" title={a.name}>
            {a.name}
          </p>
          <p className="text-2xs text-ink-muted">
            #{a.campaign_id} · {a.market}
          </p>
        </div>
      ),
    },
    { key: 'daily_budget', header: '日预算', width: 82, align: 'right', sortable: true, value: (a) => a.daily_budget, render: (a) => <span className="tnum text-2xs text-ink-muted">{money(a.daily_budget)}</span> },
    { key: 'impressions', header: '曝光', width: 86, align: 'right', sortable: true, value: (a) => a.impressions, render: (a) => <span className="tnum text-2xs text-ink-soft">{num(a.impressions)}</span> },
    { key: 'clicks', header: '点击', width: 74, align: 'right', sortable: true, value: (a) => a.clicks, render: (a) => <span className="tnum text-2xs text-ink-soft">{num(a.clicks)}</span> },
    { key: 'spend', header: '花费', width: 88, align: 'right', sortable: true, value: (a) => a.spend, render: (a) => <span className="tnum text-xs font-medium text-ink">{moneyCompact(a.spend)}</span> },
    { key: 'attributed_sales', header: '归因销售', width: 96, align: 'right', sortable: true, value: (a) => a.attributed_sales, render: (a) => <span className="tnum text-2xs text-ink-soft">{moneyCompact(a.attributed_sales)}</span> },
    {
      key: 'acos_pct',
      header: 'ACOS',
      width: 140,
      align: 'right',
      sortable: true,
      value: (a) => a.acos_pct,
      render: (a) => (
        <div className="flex items-center justify-end gap-2">
          <span className="w-12">
            <Progress
              value={Math.min(a.acos_pct, 100)}
              tone={a.acos_pct > 35 ? 'danger' : a.acos_pct > 20 ? 'warning' : 'success'}
              height={5}
            />
          </span>
          <span className={cn('tnum w-12 text-right text-xs font-medium', a.acos_pct > 35 ? 'text-danger' : a.acos_pct > 20 ? 'text-warning' : 'text-success')}>
            {pct(a.acos_pct)}
          </span>
        </div>
      ),
    },
    {
      key: 'roas',
      header: 'ROAS',
      width: 78,
      align: 'right',
      sortable: true,
      value: (a) => a.roas,
      render: (a) => <span className={cn('tnum text-xs font-medium', a.roas >= 4 ? 'text-success' : a.roas >= 2 ? 'text-ink' : 'text-danger')}>{a.roas.toFixed(2)}x</span>,
    },
    { key: 'ctr_pct', header: 'CTR', width: 70, align: 'right', sortable: true, value: (a) => a.ctr_pct, render: (a) => <span className="tnum text-2xs text-ink-muted">{pct(a.ctr_pct, 2)}</span> },
    { key: 'cvr_pct', header: 'CVR', width: 70, align: 'right', sortable: true, value: (a) => a.cvr_pct, render: (a) => <span className="tnum text-2xs text-ink-muted">{pct(a.cvr_pct, 2)}</span> },
  ]

  return (
    <>
      <PageHeader
        title="广告管理"
        description="按活动看花费、归因销售与 ROAS。ACOS = 花费 ÷ 归因销售，超过 35% 视为需要优化；ROAS ≥ 4 视为健康"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
            刷新
          </Button>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '广告花费', value: moneyCompact(s.spend) },
          { label: '归因销售', value: moneyCompact(s.sales) },
          { label: '综合 ROAS', value: `${s.roas.toFixed(2)}x`, tone: s.roas >= 4 ? 'positive' : s.roas >= 2 ? 'default' : 'negative' },
          { label: '综合 ACOS', value: pct(s.acos), tone: s.acos > 35 ? 'negative' : 'default' },
          { label: 'CTR', value: pct(s.ctr, 2) },
          { label: 'CVR', value: pct(s.cvr, 2) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="花费与产出" description="花费前 6 的活动，柱高为 USD" className="xl:col-span-7">
          {chart.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无广告数据</p>
          ) : (
            <ColumnChart
              data={chart}
              xKey="name"
              height={250}
              formatter={(v) => moneyCompact(Number(v))}
              series={[
                { key: '花费', name: '花费', color: CHART_COLORS.amber },
                { key: '归因销售', name: '归因销售', color: CHART_COLORS.brand },
              ]}
            />
          )}
        </Section>
        <Section title="ROAS 排行" description="越高越好，2x 以下基本是在亏钱买流量" className="xl:col-span-5">
          {rows.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无数据</p>
          ) : (
            <BarList
              items={[...rows]
                .filter((a) => a.spend > 0)
                .sort((a, b) => b.roas - a.roas)
                .slice(0, 6)
                .map((a) => ({
                  label: a.name.length > 18 ? `${a.name.slice(0, 18)}…` : a.name,
                  sublabel: a.market,
                  value: a.roas,
                  hint: `花费 ${moneyCompact(a.spend)} · ACOS ${pct(a.acos_pct)}`,
                }))}
              color={CHART_COLORS.brand}
              valueFormatter={(v) => `${v.toFixed(2)}x`}
            />
          )}
        </Section>
      </div>

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Section title={`需要优化（${bad.length}）`} description="ACOS > 35% 的活动" bodyClassName="p-0">
          {bad.length === 0 ? (
            <p className="px-4 py-6 text-center text-2xs text-ink-muted">没有高 ACOS 活动</p>
          ) : (
            <div className="divide-y divide-line">
              {bad.slice(0, 8).map((a) => (
                <button
                  key={a.campaign_id}
                  onClick={() => setActive(a)}
                  className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-[#fafbfc]"
                >
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-danger" />
                  <span className="min-w-0 flex-1 truncate text-2xs text-ink">{a.name}</span>
                  <span className="tnum shrink-0 text-2xs text-ink-muted">花费 {moneyCompact(a.spend)}</span>
                  <Badge tone="danger">{pct(a.acos_pct)}</Badge>
                </button>
              ))}
            </div>
          )}
        </Section>
        <Section title={`值得加投（${good.length}）`} description="ROAS ≥ 4 的活动" bodyClassName="p-0">
          {good.length === 0 ? (
            <p className="px-4 py-6 text-center text-2xs text-ink-muted">暂无明显高效活动</p>
          ) : (
            <div className="divide-y divide-line">
              {good.slice(0, 8).map((a) => (
                <button
                  key={a.campaign_id}
                  onClick={() => setActive(a)}
                  className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-[#fafbfc]"
                >
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-success" />
                  <span className="min-w-0 flex-1 truncate text-2xs text-ink">{a.name}</span>
                  <span className="tnum shrink-0 text-2xs text-ink-muted">花费 {moneyCompact(a.spend)}</span>
                  <Badge tone="success">{a.roas.toFixed(2)}x</Badge>
                </button>
              ))}
            </div>
          )}
        </Section>
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(a) => String(a.campaign_id)}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={(a) => setActive(a)}
        defaultPageSize={20}
        emptyTitle="没有匹配的广告活动"
        toolbar={
          <div className="flex flex-1 items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-8 w-[110px] text-xs">
                <option value="">全部站点</option>
                {['US', 'DE', 'UK', 'JP'].map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </Select>
              <Hint content="广告数据来自本地 ad_campaigns 表，非平台实时数据">
                <Chip className="cursor-help font-sans">数据源 /api/analytics/ads</Chip>
              </Hint>
            </div>
            <Select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="h-8 w-[160px] text-xs">
              {SORTS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </Select>
          </div>
        }
        footnote={`共 ${rows.length} 个活动`}
      />

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && setActive(null)}
        title={active?.name ?? ''}
        description={active ? `#${active.campaign_id} · ${active.market} 站` : undefined}
        width={520}
        footer={
          <Button variant="secondary" size="sm" onClick={() => setActive(null)}>
            关闭
          </Button>
        }
      >
        {active && (
          <div className="space-y-4 p-5">
            <div className="grid grid-cols-2 gap-2">
              {[
                { label: '花费', value: money(active.spend) },
                { label: '归因销售', value: money(active.attributed_sales) },
                { label: 'ACOS', value: pct(active.acos_pct), tone: active.acos_pct > 35 ? 'text-danger' : 'text-success' },
                { label: 'ROAS', value: `${active.roas.toFixed(2)}x` },
              ].map((it) => (
                <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
                  <p className="text-2xs text-ink-muted">{it.label}</p>
                  <p className={cn('tnum mt-0.5 text-sm font-semibold', it.tone ?? 'text-ink')}>{it.value}</p>
                </div>
              ))}
            </div>

            <div className="rounded-lg border border-line px-3 py-1">
              <MetricRow label="日预算" value={money(active.daily_budget)} />
              <MetricRow label="曝光" value={num(active.impressions)} />
              <MetricRow label="点击" value={num(active.clicks)} />
              <MetricRow label="CTR" value={pct(active.ctr_pct, 2)} />
              <MetricRow label="CPC" value={money(active.cpc)} />
              <MetricRow label="归因订单" value={num(active.attributed_orders)} />
              <MetricRow label="CVR" value={pct(active.cvr_pct, 2)} />
            </div>

            <div
              className={cn(
                'rounded-lg px-3 py-2.5',
                active.acos_pct > 35 ? 'bg-danger-soft' : active.roas >= 4 ? 'bg-success-soft' : 'bg-info-soft',
              )}
            >
              <p
                className={cn(
                  'flex items-center gap-1.5 text-2xs font-semibold',
                  active.acos_pct > 35 ? 'text-danger' : active.roas >= 4 ? 'text-success' : 'text-info',
                )}
              >
                <Megaphone className="h-3.5 w-3.5" /> 规则判断
              </p>
              <p
                className={cn(
                  'mt-1 text-2xs leading-5',
                  active.acos_pct > 35 ? 'text-danger' : active.roas >= 4 ? 'text-success' : 'text-info',
                )}
              >
                {active.acos_pct > 35
                  ? `ACOS ${pct(active.acos_pct)} 高于 35% 阈值：每卖出 $1 要花 $${(active.acos_pct / 100).toFixed(2)} 广告费。建议降价出价、加否定词，或把预算挪给 ROAS 更高的活动。`
                  : active.roas >= 4
                    ? `ROAS ${active.roas.toFixed(2)}x，投产健康。在库存允许的前提下可以逐步加预算（每次 +20%），观察 ACOS 是否恶化。`
                    : `ACOS ${pct(active.acos_pct)} 处于中间区间，可先优化 CTR：主图与标题是主要变量。`}
              </p>
            </div>

            <p className="text-2xs leading-4 text-ink-muted">
              广告数据为本地模拟投放结果，点击与转化按固定分布生成，不代表真实 Amazon Ads 后台。
            </p>
          </div>
        )}
      </Drawer>
    </>
  )
}
