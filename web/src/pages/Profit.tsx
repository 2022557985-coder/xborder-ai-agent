import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { RefreshCw, TrendingDown } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { EconomicsRow, ProfitDetailResponse } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Progress, Select } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { MetricRow, ProductAvatar } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { BarList, CHART_COLORS } from '@/components/charts'
import { cn } from '@/lib/utils'

const SORTS = [
  { value: 'net_margin', label: '按净利率（低→高）' },
  { value: 'net_profit', label: '按单件净利' },
  { value: 'price', label: '按售价' },
]

export default function Profit() {
  const navigate = useNavigate()
  const [market, setMarket] = usePersistentState('profit-market', '')
  const [sortBy, setSortBy] = usePersistentState('profit-sort', 'net_margin')
  const [active, setActive] = React.useState<EconomicsRow | null>(null)
  const [detail, setDetail] = React.useState<ProfitDetailResponse | null>(null)

  const list = useAsync<EconomicsRow[]>(
    () => api.profitList({ limit: 150, market: market || undefined, sort_by: sortBy }),
    [market, sortBy],
  )

  const rows = list.data ?? []
  const stats = React.useMemo(() => {
    const margins = rows.map((r) => r.net_margin_pct)
    return {
      count: rows.length,
      avgMargin: margins.length ? margins.reduce((s, m) => s + m, 0) / margins.length : 0,
      negative: rows.filter((r) => r.net_profit_usd < 0).length,
      low: rows.filter((r) => r.net_margin_pct >= 0 && r.net_margin_pct < 10).length,
      totalProfit: rows.reduce((s, r) => s + r.net_profit_usd, 0),
    }
  }, [rows])

  const worst = React.useMemo(
    () => [...rows].sort((a, b) => a.net_margin_pct - b.net_margin_pct).slice(0, 6),
    [rows],
  )

  const open = async (row: EconomicsRow) => {
    setActive(row)
    setDetail(null)
    try {
      setDetail(await api.profit(row.product_id, { ad_rate: 0.1, return_rate: 0.06, target_margin: 0.15 }))
    } catch {
      setDetail(null)
    }
  }

  const columns: Column<EconomicsRow>[] = [
    { key: 'sku', header: 'SKU', width: 100, sortable: true, value: (r) => r.sku, render: (r) => <span className="font-mono text-2xs text-ink">{r.sku}</span> },
    { key: 'market', header: '站点', width: 58, render: (r) => <Chip>{r.market}</Chip> },
    {
      key: 'selling_price_usd',
      header: '售价',
      width: 80,
      align: 'right',
      sortable: true,
      value: (r) => r.selling_price_usd,
      render: (r) => <span className="text-xs font-medium text-ink">{money(r.selling_price_usd)}</span>,
    },
    {
      key: 'total_cost_usd',
      header: '总成本',
      width: 84,
      align: 'right',
      sortable: true,
      value: (r) => r.total_cost_usd ?? 0,
      render: (r) => <span className="tnum text-2xs text-ink-muted">{money(r.total_cost_usd ?? 0)}</span>,
    },
    {
      key: 'net_profit_usd',
      header: '净利 / 件',
      width: 90,
      align: 'right',
      sortable: true,
      value: (r) => r.net_profit_usd,
      render: (r) => (
        <span className={cn('tnum text-xs font-medium', r.net_profit_usd >= 0 ? 'text-ink' : 'text-danger')}>
          {money(r.net_profit_usd)}
        </span>
      ),
    },
    {
      key: 'net_margin_pct',
      header: '净利率',
      width: 150,
      align: 'right',
      sortable: true,
      value: (r) => r.net_margin_pct,
      render: (r) => (
        <div className="flex items-center justify-end gap-2">
          <span className="w-14">
            <Progress
              value={Math.max(0, Math.min(100, r.net_margin_pct * 2.5))}
              tone={r.net_margin_pct >= 15 ? 'success' : r.net_margin_pct >= 8 ? 'brand' : 'danger'}
              height={5}
            />
          </span>
          <span className={cn('tnum w-12 text-right text-xs font-medium', r.net_margin_pct >= 15 ? 'text-success' : r.net_margin_pct >= 8 ? 'text-warning' : 'text-danger')}>
            {pct(r.net_margin_pct)}
          </span>
        </div>
      ),
    },
    {
      key: 'breakeven_price_usd',
      header: '保本价',
      width: 86,
      align: 'right',
      sortable: true,
      value: (r) => r.breakeven_price_usd ?? 0,
      render: (r) => <span className="tnum text-2xs text-ink-muted">{money(r.breakeven_price_usd ?? 0)}</span>,
    },
    {
      key: 'roi_pct',
      header: 'ROI',
      width: 76,
      align: 'right',
      sortable: true,
      value: (r) => r.roi_pct ?? 0,
      render: (r) => <span className="tnum text-2xs text-ink-soft">{pct(r.roi_pct ?? 0)}</span>,
    },
  ]

  return (
    <>
      <PageHeader
        title="利润分析"
        description="单件经济模型：售价扣除采购、头程、佣金、履约、广告分摊与退货损失后的净利；口径与财务中心一致"
        actions={
          <div className="flex items-center gap-2">
            <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-9 w-[110px] text-xs">
              <option value="">全部站点</option>
              {['US', 'DE', 'UK', 'JP'].map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
              刷新
            </Button>
          </div>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '商品数', value: num(stats.count) },
          { label: '平均净利率', value: pct(stats.avgMargin), tone: stats.avgMargin >= 15 ? 'positive' : 'warning' },
          { label: '亏损商品', value: num(stats.negative), tone: stats.negative ? 'negative' : 'positive' },
          { label: '净利率 < 10%', value: num(stats.low), tone: stats.low ? 'warning' : 'default' },
          { label: '单件净利合计', value: moneyCompact(stats.totalProfit) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="净利率最低的 6 个" description="这些是最该优先处理的商品" className="xl:col-span-7">
          {worst.length === 0 ? (
            <p className="py-14 text-center text-xs text-ink-muted">暂无数据</p>
          ) : (
            <BarList
              items={worst.map((r) => ({
                label: r.sku,
                sublabel: r.market,
                value: Math.abs(r.net_margin_pct),
                hint: `净利 ${money(r.net_profit_usd)} · 售价 ${money(r.selling_price_usd)} · 保本价 ${money(r.breakeven_price_usd ?? 0)}`,
              }))}
              color={CHART_COLORS.rose}
              valueFormatter={(v) => pct(v)}
            />
          )}
        </Section>
        <Section title="怎么读这张表" description="三个最容易误判的地方" className="xl:col-span-5" bodyClassName="p-4">
          <ul className="space-y-2 text-2xs leading-5 text-ink-soft">
            <li>
              <span className="font-medium text-ink">净利率 ≠ 毛利率。</span>
              毛利率只扣采购成本，净利率还扣了佣金（约 15%）、头程、履约、广告与退货损失，
              看起来「毛利 60%」的商品净利率可能只有 18%。
            </li>
            <li>
              <span className="font-medium text-ink">保本价是含费用后的门槛。</span>
              售价低于保本价即亏钱，此时靠冲量只会放大亏损。
            </li>
            <li>
              <span className="font-medium text-ink">亏损商品先看结构。</span>
              点开详情能看出是广告费率过高、重量导致头程贵，还是采购价本身没有空间。
            </li>
          </ul>
        </Section>
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => String(r.product_id)}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={open}
        defaultPageSize={20}
        emptyTitle="没有符合条件的商品"
        toolbar={
          <div className="flex flex-1 items-center justify-between gap-2">
            <span className="text-2xs text-ink-muted">共 {rows.length} 个商品（上限 150）</span>
            <Select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="h-8 w-[176px] text-xs">
              {SORTS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </Select>
          </div>
        }
        footnote="点击任意行查看成本拆解与定价建议"
      />

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && setActive(null)}
        title={active ? `${active.sku} · 利润拆解` : ''}
        description={active ? `${active.market} 站 · 售价 ${money(active.selling_price_usd)}` : undefined}
        width={560}
        footer={
          active && (
            <Button variant="primary" size="sm" onClick={() => navigate(`/cost`)}>
              去成本分析调费率
            </Button>
          )
        }
      >
        {active && (
          <div className="space-y-4 p-5">
            {detail?.economics ? (
              <>
                <div className="flex items-center gap-2 rounded-lg bg-surface-muted px-3 py-2">
                  <ProductAvatar title={active.sku} size={28} />
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-ink">{active.sku}</p>
                    <p className="text-2xs text-ink-muted">
                      售价 {money(active.selling_price_usd)} · 净利 {money(active.net_profit_usd)} ·{' '}
                      {pct(active.net_margin_pct)}
                    </p>
                  </div>
                </div>
                <div className="rounded-lg border border-line px-3 py-1">
                  <MetricRow label="售价" value={money(detail.economics.selling_price_usd)} />
                  <MetricRow label="采购成本" value={`-${money(detail.economics.cogs_usd)}`} indent tone="muted" />
                  <MetricRow label="头程运费" value={`-${money(detail.economics.head_freight_usd)}`} indent tone="muted" />
                  <MetricRow label="平台佣金" value={`-${money(detail.economics.referral_fee_usd)}`} indent tone="muted" />
                  <MetricRow label="履约费" value={`-${money(detail.economics.fulfillment_usd)}`} indent tone="muted" />
                  <MetricRow label="广告分摊" value={`-${money(detail.economics.ad_cost_usd ?? 0)}`} indent tone="muted" />
                  <MetricRow label="退货损失" value={`-${money(detail.economics.return_loss_usd ?? 0)}`} indent tone="muted" />
                  <MetricRow
                    label="单件净利"
                    value={money(detail.economics.net_profit_usd ?? 0)}
                    bold
                    tone={(detail.economics.net_profit_usd ?? 0) >= 0 ? 'positive' : 'negative'}
                  />
                </div>

                {detail.price_suggestion && (
                  <div className="rounded-lg border border-line p-3">
                    <p className="flex items-center gap-1.5 text-xs font-semibold text-ink">
                      <TrendingDown className="h-3.5 w-3.5 text-ink-muted" /> 定价建议
                    </p>
                    <p className="mt-1 text-2xs leading-5 text-ink-soft">
                      目标净利率 {pct(detail.price_suggestion.target_margin_pct * 100)} 对应售价{' '}
                      <span className="font-semibold text-brand">{money(detail.price_suggestion.suggested_price_usd)}</span>
                      ，当前 {money(detail.price_suggestion.current_price_usd)}，差额{' '}
                      <span className={detail.price_suggestion.delta_usd >= 0 ? 'text-success' : 'text-danger'}>
                        {detail.price_suggestion.delta_usd >= 0 ? '+' : ''}
                        {money(detail.price_suggestion.delta_usd)}
                      </span>
                      。
                    </p>
                  </div>
                )}

                <div className="rounded-lg bg-surface-muted px-3 py-2">
                  <p className="text-2xs font-medium text-ink">后端假设</p>
                  <p className="mt-1 text-2xs leading-4 text-ink-muted">
                    佣金 {pct((detail.economics.assumptions?.commission_rate ?? 0) * 100)} ·
                    VAT {pct((detail.economics.assumptions?.vat_rate ?? 0) * 100)} ·
                    广告 {pct((detail.economics.assumptions?.ad_rate ?? 0) * 100)} ·
                    退货 {pct((detail.economics.assumptions?.return_rate ?? 0) * 100)} ·
                    头程 ${detail.economics.assumptions?.head_freight_per_g ?? 0}/g
                  </p>
                </div>
              </>
            ) : (
              <p className="text-xs text-ink-muted">正在读取利润明细…</p>
            )}
            <Badge tone="neutral" dot>
              数据源 /api/profit/{active.product_id}
            </Badge>
          </div>
        )}
      </Drawer>
    </>
  )
}
