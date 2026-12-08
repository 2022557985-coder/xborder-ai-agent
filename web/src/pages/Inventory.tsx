import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { Boxes, PackageSearch, RefreshCw, ShoppingCart, TrendingDown } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { InventoryAlert, InventoryRow, SupplierAdvice } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, EmptyState, Field, Input, Segmented, Select } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { LevelBar, ProductAvatar, StatusPill } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { DonutChart, CHART_COLORS } from '@/components/charts'
import { InventoryDetailDrawer, InventoryLedger } from './InventoryLedger'

const LEVELS = [
  { value: '', label: '全部' },
  { value: '断货', label: '断货' },
  { value: '低库存', label: '低库存' },
  { value: '积压', label: '积压' },
]

const VIEWS: { value: 'ledger' | 'alerts'; label: string }[] = [
  { value: 'ledger', label: '库存台账' },
  { value: 'alerts', label: '风险预警' },
]

export default function Inventory() {
  const navigate = useNavigate()
  const [view, setView] = usePersistentState<'ledger' | 'alerts'>('inv-view', 'ledger')
  const [level, setLevel] = usePersistentState('inv-level', '')
  const [sortBy, setSortBy] = usePersistentState('inv-sort', 'danger')
  const [active, setActive] = React.useState<InventoryAlert | null>(null)
  const [ledgerRow, setLedgerRow] = React.useState<InventoryRow | null>(null)
  const [qty, setQty] = React.useState(100)
  const [advice, setAdvice] = React.useState<SupplierAdvice | null>(null)
  const [adviceLoading, setAdviceLoading] = React.useState(false)

  const list = useAsync<InventoryAlert[]>(() => api.inventoryAlerts(200), [])

  const rows = React.useMemo(() => {
    let r = list.data ?? []
    if (level) r = r.filter((x) => x.level === level)
    const sorted = [...r]
    if (sortBy === 'danger') {
      const rank: Record<string, number> = { 断货: 0, 低库存: 1, 积压: 2 }
      sorted.sort((a, b) => (rank[a.level] ?? 9) - (rank[b.level] ?? 9) || a.days_of_cover - b.days_of_cover)
    } else if (sortBy === 'value') {
      sorted.sort((a, b) => b.inventory_value_usd - a.inventory_value_usd)
    } else {
      sorted.sort((a, b) => a.days_of_cover - b.days_of_cover)
    }
    return sorted
  }, [list.data, level, sortBy])

  const stats = React.useMemo(() => {
    const all = list.data ?? []
    const by = (l: string) => all.filter((a) => a.level === l)
    return {
      total: all.length,
      out: by('断货').length,
      low: by('低库存').length,
      over: by('积压').length,
      overValue: by('积压').reduce((s, a) => s + a.inventory_value_usd, 0),
      value: all.reduce((s, a) => s + a.inventory_value_usd, 0),
    }
  }, [list.data])

  const openAdvice = async (row: InventoryAlert) => {
    setActive(row)
    setAdvice(null)
    setAdviceLoading(true)
    try {
      setAdvice(await api.supplierAdvice(row.product_id, Math.max(qty, row.reorder_point)))
    } catch {
      setAdvice(null)
    } finally {
      setAdviceLoading(false)
    }
  }

  const reloadAdvice = async () => {
    if (!active) return
    setAdviceLoading(true)
    try {
      setAdvice(await api.supplierAdvice(active.product_id, qty))
    } finally {
      setAdviceLoading(false)
    }
  }

  const columns: Column<InventoryAlert>[] = [
    {
      key: 'sku',
      header: '商品',
      width: 320,
      value: (r) => r.sku,
      render: (r) => (
        <div className="flex items-center gap-2">
          <ProductAvatar title={r.title} size={28} />
          <div className="w-[248px] min-w-0">
            <p className="truncate text-xs font-medium text-ink" title={r.title}>
              {r.title}
            </p>
            <p className="truncate font-mono text-2xs text-ink-muted">
              {r.sku} · {r.market}
            </p>
          </div>
        </div>
      ),
    },
    { key: 'level', header: '分级', width: 88, value: (r) => r.level, render: (r) => <StatusPill status={r.level} /> },
    {
      key: 'on_hand',
      header: '现有 / 在途',
      width: 110,
      align: 'right',
      sortable: true,
      value: (r) => r.on_hand,
      render: (r) => (
        <span className="tnum text-xs">
          {num(r.on_hand)}
          <span className="text-ink-muted"> / {num(r.inbound)}</span>
        </span>
      ),
    },
    {
      key: 'daily_velocity',
      header: '日均销量',
      width: 92,
      align: 'right',
      sortable: true,
      value: (r) => r.daily_velocity,
      render: (r) => <span className="tnum text-2xs">{r.daily_velocity.toFixed(2)}</span>,
    },
    {
      key: 'days_of_cover',
      header: '可售天数',
      width: 130,
      align: 'right',
      sortable: true,
      value: (r) => r.days_of_cover,
      render: (r) => (
        <div className="flex items-center justify-end">
          <LevelBar
            value={Math.min(r.days_of_cover, 200)}
            max={200}
            tone={r.level === '断货' ? 'danger' : r.level === '低库存' ? 'warning' : 'brand'}
            label={`${r.days_of_cover} 天`}
          />
        </div>
      ),
    },
    {
      key: 'lead_time_days',
      header: '补货周期',
      width: 86,
      align: 'right',
      sortable: true,
      value: (r) => r.lead_time_days,
      render: (r) => <span className="tnum text-2xs text-ink-muted">{r.lead_time_days} 天</span>,
    },
    {
      key: 'inventory_value_usd',
      header: '库存金额',
      width: 100,
      align: 'right',
      sortable: true,
      value: (r) => r.inventory_value_usd,
      render: (r) => <span className="tnum text-xs">{moneyCompact(r.inventory_value_usd)}</span>,
    },
    {
      key: 'action',
      header: '建议动作',
      width: 240,
      render: (r) => (
        <span className="line-clamp-1 text-2xs text-ink-muted" title={r.action}>
          {r.action}
        </span>
      ),
    },
    {
      key: 'ops',
      header: '',
      width: 84,
      align: 'right',
      render: (r) => (
        <Button
          size="sm"
          variant="ghost"
          onClick={(e) => {
            e.stopPropagation()
            openAdvice(r)
          }}
        >
          采购建议
        </Button>
      ),
    },
  ]

  const donut = [
    { name: '断货', value: stats.out, color: CHART_COLORS.rose },
    { name: '低库存', value: stats.low, color: CHART_COLORS.amber },
    { name: '积压', value: stats.over, color: CHART_COLORS.sky },
  ].filter((d) => d.value > 0)

  return (
    <>
      <PageHeader
        title="库存管理"
        description={
          view === 'ledger'
            ? '台账列出全部建过档的 SKU，实物 / 已占用 / 可售分开看；可直接收货入库、盘亏报损或做账实修正，每次调整都留流水与调整单'
            : '分级规则：现有库存为 0 判断货；可售天数 < 供应商补货周期判低库存；可售天数 > 120 天判积压。健康 SKU 不进预警列表'
        }
        actions={
          <div className="flex items-center gap-2">
            <Segmented options={VIEWS} value={view} onChange={setView} size="sm" />
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
              刷新
            </Button>
            <Button variant="secondary" size="md" leftIcon={<ShoppingCart className="h-3.5 w-3.5" />} onClick={() => navigate('/purchasing')}>
              采购测算
            </Button>
          </div>
        }
      />

      {view === 'ledger' ? (
        <>
          <InventoryLedger onOpenDetail={setLedgerRow} />
          <InventoryDetailDrawer
            row={ledgerRow}
            onClose={() => setLedgerRow(null)}
            onChanged={list.reload}
          />
        </>
      ) : (
        <>
      <StatStrip
        className="mb-3"
        items={[
          { label: '预警 SKU', value: num(stats.total) },
          { label: '断货', value: num(stats.out), tone: stats.out ? 'negative' : 'default' },
          { label: '低库存', value: num(stats.low), tone: stats.low ? 'warning' : 'default' },
          { label: '积压', value: num(stats.over), hint: `占用 ${moneyCompact(stats.overValue)}` },
          { label: '预警库存金额', value: moneyCompact(stats.value) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="预警结构" description="只统计触发预警的 SKU" className="xl:col-span-4">
          {donut.length === 0 ? (
            <EmptyState compact title="没有库存预警" description="所有 SKU 的可售天数都在合理区间" icon={<Boxes className="h-5 w-5" />} />
          ) : (
            <DonutChart
              data={donut}
              height={190}
              innerRadius={54}
              outerRadius={76}
              centerValue={num(stats.total)}
              centerLabel="预警 SKU"
              valueFormatter={(v) => `${num(v)} 个`}
            />
          )}
        </Section>

        <Section
          title="处置优先级"
          description="断货优先级最高，其次低库存；积压用促销释放资金，不要继续补货"
          className="xl:col-span-8"
          bodyClassName="p-3"
        >
          <div className="space-y-2">
            {(list.data ?? [])
              .filter((a) => a.level !== '积压')
              .sort((a, b) => a.days_of_cover - b.days_of_cover)
              .slice(0, 4)
              .map((a) => (
                <button
                  key={a.product_id}
                  onClick={() => openAdvice(a)}
                  className="flex w-full items-center gap-3 rounded-md border border-line px-3 py-2 text-left transition-colors hover:border-line-strong hover:bg-[#fafbfc]"
                >
                  <StatusPill status={a.level} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-medium text-ink">{a.title}</span>
                    <span className="block text-2xs text-ink-muted">
                      {a.sku} · 可售 {a.days_of_cover} 天 · 补货周期 {a.lead_time_days} 天 · {a.supplier}
                    </span>
                  </span>
                  <span className="shrink-0 text-2xs font-medium text-brand">看建议 →</span>
                </button>
              ))}
            {(list.data ?? []).filter((a) => a.level !== '积压').length === 0 && (
              <p className="py-8 text-center text-xs text-ink-muted">当前没有断货或低库存的 SKU</p>
            )}
          </div>
        </Section>
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => `${r.product_id}`}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={openAdvice}
        defaultPageSize={20}
        emptyTitle="没有符合条件的库存预警"
        toolbar={
          <>
            <Segmented options={LEVELS} value={level} onChange={setLevel} size="sm" />
            <div className="flex items-center gap-2">
              <span className="text-2xs text-ink-muted">排序</span>
              <Select value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="h-8 w-[132px] text-xs">
                <option value="danger">按紧急程度</option>
                <option value="days">按可售天数</option>
                <option value="value">按库存金额</option>
              </Select>
            </div>
          </>
        }
        footnote={`共 ${rows.length} 个预警 SKU · 数据源 /api/inventory/alerts`}
      />

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && setActive(null)}
        title={active ? `${active.sku} 采购建议` : ''}
        description={active?.title}
        width={600}
        footer={
          <>
            <Button variant="secondary" size="sm" onClick={() => setActive(null)}>
              关闭
            </Button>
            <Button variant="primary" size="sm" loading={adviceLoading} onClick={reloadAdvice}>
              按数量重新测算
            </Button>
          </>
        }
      >
        {active && (
          <div className="space-y-4 p-5">
            <div className="grid grid-cols-3 gap-2">
              {[
                { label: '现有库存', value: `${num(active.on_hand)} 件` },
                { label: '在途', value: `${num(active.inbound)} 件` },
                { label: '可售天数', value: `${active.days_of_cover} 天` },
              ].map((it) => (
                <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
                  <p className="text-2xs text-ink-muted">{it.label}</p>
                  <p className="tnum mt-0.5 text-sm font-semibold text-ink">{it.value}</p>
                </div>
              ))}
            </div>

            <div className="rounded-lg border border-line p-3">
              <p className="text-2xs font-semibold text-ink">后端给出的处置动作</p>
              <p className="mt-1 text-xs leading-5 text-ink-soft">{active.action}</p>
              <p className="mt-1.5 text-2xs text-ink-muted">
                供应商 {active.supplier} · 补货周期 {active.lead_time_days} 天 · 再订货点 {active.reorder_point}
              </p>
            </div>

            <Field label="采购数量" hint="数量会影响起订量是否满足与总成本，改完点「按数量重新测算」">
              <Input
                type="number"
                value={qty}
                min={1}
                onChange={(e) => setQty(Number(e.target.value) || 1)}
                className="w-[160px]"
              />
            </Field>

            {adviceLoading && <p className="text-xs text-ink-muted">正在权衡成本、时效与质量…</p>}

            {advice && (
              <>
                <div className="rounded-lg border border-line">
                  <div className="border-b border-line px-3 py-2">
                    <p className="flex items-center gap-1.5 text-xs font-semibold text-ink">
                      <PackageSearch className="h-3.5 w-3.5 text-ink-muted" /> 首选供应商
                      {!advice.primary.moq_ok && <Badge tone="warning">未达起订量</Badge>}
                    </p>
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 px-3 py-2 text-2xs">
                    <Info k="供应商" v={advice.primary.name} />
                    <Info k="风险" v={advice.primary.risk} />
                    <Info k="单价" v={money(advice.primary.unit_cost_usd)} />
                    <Info k="当前成本" v={money(advice.current_cost_usd)} />
                    <Info k="总成本" v={money(advice.primary.total_cost_usd)} />
                    <Info k="交期" v={`${advice.primary.lead_time_days} 天`} />
                    <Info k="准时率" v={pct(advice.primary.on_time_rate * 100)} />
                    <Info k="次品率" v={pct(advice.primary.defect_rate * 100, 2)} />
                    <Info k="综合评分" v={advice.primary.score.toFixed(1)} />
                    <Info k="预计到货" v={`${advice.expected_arrival_days} 天`} />
                  </div>
                </div>

                {advice.backup && (
                  <div className="rounded-lg border border-line">
                    <div className="border-b border-line px-3 py-2">
                      <p className="text-xs font-semibold text-ink">备选供应商</p>
                    </div>
                    <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 px-3 py-2 text-2xs">
                      <Info k="供应商" v={advice.backup.name} />
                      <Info k="风险" v={advice.backup.risk} />
                      <Info k="单价" v={money(advice.backup.unit_cost_usd)} />
                      <Info k="总成本" v={money(advice.backup.total_cost_usd)} />
                      <Info k="交期" v={`${advice.backup.lead_time_days} 天`} />
                      <Info k="综合评分" v={advice.backup.score.toFixed(1)} />
                    </div>
                  </div>
                )}

                <div className="rounded-lg bg-brand-soft px-3 py-2.5">
                  <p className="flex items-center gap-1.5 text-2xs font-semibold text-brand-ink">
                    <TrendingDown className="h-3.5 w-3.5" /> 采购测算
                  </p>
                  <p className="mt-1 text-xs text-brand-ink">
                    {num(advice.quantity)} 件预计支出 {money(advice.expected_spend_usd)}，
                    较当前单价{advice.primary.unit_cost_usd < advice.current_cost_usd ? '节省' : '增加'}{' '}
                    {money(Math.abs(advice.current_cost_usd - advice.primary.unit_cost_usd) * advice.quantity)}。
                  </p>
                </div>
              </>
            )}

            <p className="rounded-lg border border-dashed border-line px-3 py-2 text-2xs leading-4 text-ink-muted">
              {advice?.note || '采购建议基于供应商报价系数、准时率、次品率与起订量的加权评分，不构成实际下单。'}
            </p>
          </div>
        )}
      </Drawer>
        </>
      )}
    </>
  )
}

function Info({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-ink-muted">{k}</span>
      <span className="truncate font-medium text-ink">{v}</span>
    </div>
  )
}
