import * as React from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertTriangle, Package, RefreshCw, Search, Truck, Undo2 } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AnomaliesResponse, OrderDetail, OrderRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, ErrorState, Input, Segmented, Select } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { MetricRow, StatusPill, statusLabel } from '@/components/domain'
import { dateTime, money, num, relativeTime } from '@/lib/format'

const MARKETS = [
  { value: '', label: '全部站点' },
  { value: 'US', label: '美国 US' },
  { value: 'DE', label: '德国 DE' },
  { value: 'UK', label: '英国 UK' },
  { value: 'JP', label: '日本 JP' },
]

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'pending', label: '待处理' },
  { value: 'processing', label: '处理中' },
  { value: 'in_transit', label: '运输中' },
  { value: 'delivered', label: '已完成' },
  { value: 'refunded', label: '已退款' },
]

export default function Orders() {
  const [params, setParams] = useSearchParams()
  const [status, setStatus] = usePersistentState('orders-status', '')
  const [market, setMarket] = usePersistentState('orders-market', '')
  const [kw, setKw] = usePersistentState('orders-kw', '')
  const q = useDebounced(kw, 250)
  const [detail, setDetail] = React.useState<OrderDetail | null>(null)
  const [detailLoading, setDetailLoading] = React.useState(false)

  const list = useAsync<OrderRow[]>(() => api.orders({ limit: 300, status: status || undefined, market: market || undefined }), [status, market])
  const anomalies = useAsync<AnomaliesResponse>(() => api.anomalies(2), [])
  // 接口若返回非预期结构（例如 mock 适配器切换），这里兜底成空数组，避免整页崩掉
  const asArr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : [])
  const staleList = asArr<AnomaliesResponse['stale_unshipped'][number]>(anomalies.data?.stale_unshipped)
  const delayedList = asArr<AnomaliesResponse['delayed_shipments'][number]>(anomalies.data?.delayed_shipments)
  const refundList = asArr<AnomaliesResponse['refund_pending'][number]>(anomalies.data?.refund_pending)

  const rows = React.useMemo(() => {
    const all = list.data ?? []
    if (!q.trim()) return all
    const k = q.trim().toUpperCase()
    return all.filter((r) => r.order_no.toUpperCase().includes(k) || r.channel.toUpperCase().includes(k))
  }, [list.data, q])

  const openOrder = async (orderNo: string) => {
    setDetailLoading(true)
    setParams({ no: orderNo })
    try {
      setDetail(await api.order(orderNo))
    } catch {
      setDetail(null)
    } finally {
      setDetailLoading(false)
    }
  }

  React.useEffect(() => {
    const no = params.get('no')
    if (no) openOrder(no)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const closeDetail = () => {
    setDetail(null)
    params.delete('no')
    setParams(params)
  }

  const counts = React.useMemo(() => {
    const all = list.data ?? []
    return {
      total: all.length,
      pending: all.filter((r) => r.status === 'pending' || r.status === 'processing').length,
      transit: all.filter((r) => r.status === 'in_transit').length,
      refunded: all.filter((r) => r.status === 'refunded').length,
    }
  }, [list.data])

  const columns: Column<OrderRow>[] = [
    {
      key: 'order_no',
      header: '订单号',
      width: 150,
      sortable: true,
      value: (r) => r.order_no,
      render: (r) => <span className="font-mono text-2xs text-ink">{r.order_no}</span>,
    },
    {
      key: 'market',
      header: '站点',
      width: 64,
      render: (r) => <Badge tone="neutral">{r.market}</Badge>,
    },
    {
      key: 'status',
      header: '状态',
      width: 92,
      value: (r) => r.status,
      render: (r) => <StatusPill status={r.status} />,
    },
    {
      key: 'order_date',
      header: '下单时间',
      width: 130,
      sortable: true,
      value: (r) => r.order_date,
      render: (r) => <span className="text-2xs text-ink-soft">{dateTime(r.order_date)}</span>,
    },
    {
      key: 'channel',
      header: '渠道',
      width: 110,
      value: (r) => r.channel,
      render: (r) => <span className="text-2xs text-ink-muted">{r.channel}</span>,
    },
    {
      key: 'total_usd',
      header: '金额',
      width: 92,
      align: 'right',
      sortable: true,
      value: (r) => r.total_usd,
      render: (r) => <span className="text-xs font-medium">{money(r.total_usd)}</span>,
    },
    {
      key: 'ops',
      header: '',
      width: 60,
      align: 'right',
      render: (r) => (
        <Button
          size="sm"
          variant="ghost"
          onClick={(e) => {
            e.stopPropagation()
            openOrder(r.order_no)
          }}
        >
          详情
        </Button>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="订单管理"
        description="订单主表 + 履约与退款联动；异常清单来自 /api/orders-anomalies，按超时未发货、物流延迟、待处理退款三档"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { list.reload(); anomalies.reload() }}>
            刷新
          </Button>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '当前筛选订单', value: num(counts.total), hint: '上限 300 条' },
          { label: '待处理 / 处理中', value: num(counts.pending), tone: counts.pending ? 'warning' : 'default' },
          { label: '运输中', value: num(counts.transit) },
          { label: '已退款', value: num(counts.refunded), tone: counts.refunded ? 'negative' : 'default' },
          {
            label: '超时未发货',
            value: num(staleList.length),
            tone: staleList.length > 0 ? 'negative' : 'default',
          },
          {
            label: '物流延迟',
            value: num(delayedList.length),
            tone: delayedList.length > 0 ? 'warning' : 'default',
          },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-3">
        <Section title="超时未发货" description="订单已创建超过 2 天仍未发货" bodyClassName="p-0" noBorder>
          <AnomalyList
            empty="没有超时订单"
            items={staleList.map((x) => ({
              main: x.order_no,
              sub: `${x.market} · 已等待 ${x.days} 天`,
              tone: 'danger' as const,
              onClick: () => openOrder(x.order_no),
            }))}
          />
        </Section>
        <Section title="物流延迟" description="承运商时效超出承诺" bodyClassName="p-0" noBorder>
          <AnomalyList
            empty="没有延迟运单"
            items={delayedList.map((x) => ({
              main: x.order_no,
              sub: `${x.carrier ?? '未知承运商'}${x.days ? ` · 延迟 ${x.days} 天` : ''}`,
              tone: 'warning' as const,
              onClick: () => openOrder(x.order_no),
            }))}
          />
        </Section>
        <Section title="待处理退款" description="退款申请已提交，等待审核或退款" bodyClassName="p-0" noBorder>
          <AnomalyList
            empty="没有待退款"
            items={refundList.map((x) => ({
              main: x.refund_no,
              sub: `${x.reason} · ${money(x.amount_usd)}`,
              tone: 'info' as const,
            }))}
          />
        </Section>
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => r.order_no}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={(r) => openOrder(r.order_no)}
        defaultPageSize={20}
        emptyTitle="没有符合条件的订单"
        emptyDescription="调整状态或站点筛选，或清空搜索关键词"
        toolbar={
          <>
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <div className="relative w-[220px]">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
                <Input
                  value={kw}
                  onChange={(e) => setKw(e.target.value)}
                  placeholder="搜索订单号 / 渠道"
                  className="h-8 pl-8 text-xs"
                />
              </div>
              <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-8 w-[120px] text-xs">
                {MARKETS.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </Select>
              <Select value={status} onChange={(e) => setStatus(e.target.value)} className="h-8 w-[120px] text-xs">
                {STATUS_OPTIONS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>
            </div>
            <Segmented
              options={[
                { value: '20', label: '20/页' },
                { value: '50', label: '50/页' },
                { value: '100', label: '100/页' },
              ]}
              value="20"
              onChange={() => {}}
              size="sm"
              className="hidden"
            />
          </>
        }
        footnote={`共 ${rows.length} 条（接口上限 300 条，可在后端分页扩展）`}
      />

      <Drawer
        open={!!detail || detailLoading}
        onOpenChange={(v) => !v && closeDetail()}
        title={detail ? `订单 ${detail.order_no}` : '正在读取订单…'}
        description={detail ? `${detail.market} · ${statusLabel(detail.status)} · ${detail.channel}` : undefined}
        width={620}
        footer={
          <Button variant="secondary" size="sm" onClick={closeDetail}>
            关闭
          </Button>
        }
      >
        {detailLoading && !detail ? (
          <p className="p-6 text-center text-xs text-ink-muted">加载中…</p>
        ) : detail ? (
          <OrderDetailView detail={detail} />
        ) : null}
      </Drawer>
    </>
  )
}

function AnomalyList({
  items,
  empty,
}: {
  items: { main: string; sub: string; tone: 'danger' | 'warning' | 'info'; onClick?: () => void }[]
  empty: string
}) {
  if (!items.length) {
    return <p className="px-4 py-6 text-center text-2xs text-ink-muted">{empty}</p>
  }
  return (
    <div className="max-h-[156px] divide-y divide-line overflow-y-auto">
      {items.slice(0, 12).map((it, i) => (
        <button
          key={`${it.main}-${i}`}
          onClick={it.onClick}
          disabled={!it.onClick}
          className="flex w-full items-center gap-2 px-4 py-2 text-left transition-colors hover:bg-[#fafbfc] disabled:cursor-default"
        >
          <span
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
              it.tone === 'danger' ? 'bg-danger' : it.tone === 'warning' ? 'bg-warning' : 'bg-info'
            }`}
          />
          <span className="min-w-0 flex-1">
            <span className="block truncate font-mono text-2xs text-ink">{it.main}</span>
            <span className="block truncate text-2xs text-ink-muted">{it.sub}</span>
          </span>
        </button>
      ))}
    </div>
  )
}

function OrderDetailView({ detail }: { detail: OrderDetail }) {
  const o = detail
  // 物流事件是 shipment.events（后端真实字段），没有独立 timeline
  const timeline = detail.shipment?.events ?? []
  return (
    <div className="space-y-4 p-5">
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-lg border border-line p-3">
          <p className="text-2xs text-ink-muted">金额</p>
          <p className="tnum mt-1 text-base font-semibold text-ink">{money(o.total_usd)}</p>
          <p className="mt-0.5 text-2xs text-ink-muted">币种 {o.currency}</p>
        </div>
        <div className="rounded-lg border border-line p-3">
          <p className="text-2xs text-ink-muted">状态</p>
          <div className="mt-1.5">
            <StatusPill status={o.status} />
          </div>
          <p className="mt-1 text-2xs text-ink-muted">
            {detail.shipment?.shipped_at ? `发货 ${dateTime(detail.shipment.shipped_at)}` : '尚未发货'}
          </p>
        </div>
      </div>

      <div className="rounded-lg border border-line px-3 py-1">
        <MetricRow label="商品金额" value={money(o.items_amount)} />
        <MetricRow label="运费" value={money(o.shipping_fee)} />
        <MetricRow label="折扣" value={`-${money(o.discount)}`} tone="negative" />
        <MetricRow label="合计" value={money(o.total_usd)} bold />
        <MetricRow label="下单日期" value={dateTime(o.order_date)} />
      </div>

      {detail.customer && (
        <div className="rounded-lg border border-line px-3 py-1">
          <MetricRow label="客户" value={detail.customer.name} />
          <MetricRow label="邮箱" value={<span className="font-mono text-2xs">{detail.customer.email}</span>} />
          <MetricRow label="国家/地区" value={detail.customer.country} />
        </div>
      )}

      <div>
        <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink">
          <Package className="h-3.5 w-3.5 text-ink-muted" /> 商品明细（{detail.items.length}）
        </p>
        <div className="overflow-hidden rounded-lg border border-line">
          <table className="w-full text-2xs">
            <thead className="bg-surface-muted">
              <tr>
                {['SKU', '数量', '单价', '成本', '毛利'].map((h, i) => (
                  <th key={h} className={`px-2.5 py-1.5 font-semibold text-ink-muted ${i ? 'text-right' : 'text-left'}`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {detail.items.map((it, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="px-2.5 py-1.5 font-mono text-ink">{it.sku}</td>
                  <td className="tnum px-2.5 py-1.5 text-right text-ink-soft">{it.qty}</td>
                  <td className="tnum px-2.5 py-1.5 text-right text-ink-soft">{money(it.unit_price_usd)}</td>
                  <td className="tnum px-2.5 py-1.5 text-right text-ink-muted">{money(it.unit_cost_usd)}</td>
                  <td className="tnum px-2.5 py-1.5 text-right font-medium text-ink">
                    {money((it.unit_price_usd - it.unit_cost_usd) * it.qty)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {detail.shipment && (
        <div className="rounded-lg border border-line p-3">
          <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-ink">
            <Truck className="h-3.5 w-3.5 text-ink-muted" /> 物流
            {detail.shipment.is_delayed && <Badge tone="warning">延迟</Badge>}
          </p>
          <MetricRow label="承运商" value={detail.shipment.carrier} />
          <MetricRow label="运单号" value={<span className="font-mono text-2xs">{detail.shipment.tracking_no}</span>} />
          <MetricRow label="状态" value={statusLabel(detail.shipment.status)} />
          {detail.shipment.eta_date && <MetricRow label="预计送达" value={dateTime(detail.shipment.eta_date)} />}
        </div>
      )}

      {detail.refund && (
        <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft p-3">
          <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-danger">
            <Undo2 className="h-3.5 w-3.5" /> 退款
          </p>
          <MetricRow label="退款单号" value={<span className="font-mono text-2xs">{detail.refund.refund_no}</span>} />
          <MetricRow label="原因" value={detail.refund.reason} />
          <MetricRow label="状态" value={statusLabel(detail.refund.status)} />
          <MetricRow label="金额" value={money(detail.refund.amount_usd)} bold />
        </div>
      )}

      {timeline.length > 0 && (
        <div>
          <p className="mb-2 text-xs font-semibold text-ink">物流轨迹</p>
          <div className="space-y-2">
            {timeline.map((t, i) => (
              <div key={i} className="flex gap-2">
                <div className="mt-1 flex h-1.5 w-1.5 shrink-0 rounded-full bg-brand" />
                <div className="min-w-0 flex-1">
                  <p className="text-2xs font-medium text-ink">{statusLabel(t.status)}</p>
                  <p className="text-2xs text-ink-muted">
                    {dateTime(t.time)}
                    {t.time ? ` · ${relativeTime(t.time)}` : ''}
                    {t.location ? ` · ${t.location}` : ''}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {!detail.shipment && !detail.refund && (
        <p className="flex items-center gap-1.5 rounded-lg border border-dashed border-line px-3 py-3 text-2xs text-ink-muted">
          <AlertTriangle className="h-3.5 w-3.5" /> 该订单暂无物流或退款记录
        </p>
      )}
    </div>
  )
}
