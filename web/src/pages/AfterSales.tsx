import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { RefreshCw, Undo2 } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AnomaliesResponse, OrderRow, OverviewResponse, Pnl } from '@/lib/api/types'
import { useAsync } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, ErrorState, Hint } from '@/components/ui/primitives'
import { DataTable, type Column } from '@/components/ui/table'
import { StatusPill, statusLabel } from '@/components/domain'
import { BarList, CHART_COLORS, DonutChart } from '@/components/charts'
import { dateTime, money, moneyCompact, num, pct } from '@/lib/format'

export default function AfterSales() {
  const navigate = useNavigate()
  const overview = useAsync<OverviewResponse>(() => api.overview(30), [])
  const anomalies = useAsync<AnomaliesResponse>(() => api.anomalies(2), [])
  const refunded = useAsync<OrderRow[]>(() => api.orders({ limit: 300, status: 'refunded' }), [])
  const pnl = useAsync<Pnl>(() => api.pnl(), [])

  const orders = overview.data?.orders
  const reasons = orders?.refund_reasons ?? []
  const totalReasons = reasons.reduce((s, r) => s + r.count, 0)

  const refundStatus = React.useMemo(
    () =>
      Object.entries(orders?.by_refund_status ?? {}).map(([k, v], i) => ({
        name: statusLabel(k),
        value: v,
        color: [CHART_COLORS.amber, CHART_COLORS.teal, CHART_COLORS.slate][i % 3],
      })),
    [orders],
  )

  const columns: Column<OrderRow>[] = [
    { key: 'order_no', header: '订单号', width: 150, sortable: true, value: (r) => r.order_no, render: (r) => <span className="font-mono text-2xs text-ink">{r.order_no}</span> },
    { key: 'market', header: '站点', width: 64, render: (r) => <Badge tone="neutral">{r.market}</Badge> },
    { key: 'status', header: '状态', width: 92, render: (r) => <StatusPill status={r.status} /> },
    { key: 'order_date', header: '下单时间', width: 140, sortable: true, value: (r) => r.order_date, render: (r) => <span className="text-2xs text-ink-soft">{dateTime(r.order_date)}</span> },
    { key: 'channel', header: '渠道', width: 120, value: (r) => r.channel, render: (r) => <span className="text-2xs text-ink-muted">{r.channel}</span> },
    { key: 'total_usd', header: '订单金额', width: 96, align: 'right', sortable: true, value: (r) => r.total_usd, render: (r) => <span className="text-xs font-medium">{money(r.total_usd)}</span> },
  ]

  if (overview.error && !overview.data) {
    return (
      <div className="card">
        <ErrorState error={overview.error} onRetry={overview.reload} />
      </div>
    )
  }

  return (
    <>
      <PageHeader
        title="售后管理"
        description="退款原因、退款状态与待处理清单；退款率口径为退款金额 ÷ 营收（不是退款单量占比）"
        actions={
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { overview.reload(); anomalies.reload(); refunded.reload(); pnl.reload() }}>
              刷新
            </Button>
            <Button variant="secondary" size="md" onClick={() => navigate('/finance')}>
              财务口径
            </Button>
          </div>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '退款率（30 天）', value: pct(pnl.data?.refund_rate_pct ?? 0, 2), tone: (pnl.data?.refund_rate_pct ?? 0) > 5 ? 'negative' : 'default' },
          { label: '退款金额', value: moneyCompact(pnl.data?.refunds ?? 0) },
          { label: '退款订单', value: num(orders?.by_status?.refunded ?? 0) },
          { label: '待处理退款', value: num(anomalies.data?.refund_pending.length ?? 0), tone: (anomalies.data?.refund_pending.length ?? 0) > 0 ? 'warning' : 'default' },
          { label: '已完成退款', value: num(orders?.by_refund_status?.completed ?? 0) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section
          title="退款原因分布"
          description={`共 ${num(totalReasons)} 笔退款，按原因计数`}
          className="xl:col-span-7"
        >
          {reasons.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无退款记录</p>
          ) : (
            <>
              <BarList
                items={reasons.map((r) => ({
                  label: r.reason,
                  value: r.count,
                  hint: totalReasons ? `占比 ${((r.count / totalReasons) * 100).toFixed(1)}%` : undefined,
                }))}
                color={CHART_COLORS.rose}
                valueFormatter={(v) => `${num(v)} 笔`}
              />
              <p className="mt-3 border-t border-line pt-2 text-2xs leading-5 text-ink-muted">
                质量问题与商品破损合计{' '}
                <span className="font-medium text-ink">
                  {num(
                    reasons.filter((r) => r.reason.includes('质量') || r.reason.includes('破损')).reduce((s, r) => s + r.count, 0),
                  )}{' '}
                  笔
                </span>
                ，这类应优先查供应商批次；尺寸/描述不符属于 Listing 信息问题，改文案成本最低。
              </p>
            </>
          )}
        </Section>

        <Section title="退款状态" description="申请中 / 已通过 / 已完成" className="xl:col-span-5">
          {refundStatus.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无退款流程记录</p>
          ) : (
            <DonutChart
              data={refundStatus}
              height={190}
              innerRadius={54}
              outerRadius={76}
              centerValue={num(orders?.by_status?.refunded ?? 0)}
              centerLabel="退款订单"
              valueFormatter={(v) => `${num(v)} 笔`}
            />
          )}
        </Section>
      </div>

      <div className="mb-3">
        <Section
          title="待处理退款"
          description="来自 /api/orders-anomalies 的 refund_pending，超时未处理会影响店铺绩效"
          bodyClassName="p-0"
          actions={<Badge tone={(anomalies.data?.refund_pending.length ?? 0) > 0 ? 'warning' : 'neutral'}>{anomalies.data?.refund_pending.length ?? 0} 笔</Badge>}
        >
          {!anomalies.data?.refund_pending.length ? (
            <p className="px-4 py-8 text-center text-xs text-ink-muted">没有待处理退款</p>
          ) : (
            <div className="divide-y divide-line">
              {anomalies.data.refund_pending.slice(0, 12).map((r) => (
                <div key={r.refund_no} className="flex items-center gap-3 px-4 py-2.5">
                  <Undo2 className="h-3.5 w-3.5 shrink-0 text-warning" />
                  <span className="w-[150px] shrink-0 font-mono text-2xs text-ink">{r.refund_no}</span>
                  <span className="flex-1 text-2xs text-ink-soft">{r.reason}</span>
                  <span className="tnum shrink-0 text-xs font-medium text-ink">{money(r.amount_usd)}</span>
                  <Hint content="退款审核需要到平台后台操作，本系统只做数据呈现">
                    <Badge tone="warning">待审核</Badge>
                  </Hint>
                </div>
              ))}
            </div>
          )}
        </Section>
      </div>

      <DataTable
        rows={refunded.data ?? []}
        columns={columns}
        rowKey={(r) => r.order_no}
        loading={refunded.loading && !refunded.data}
        error={refunded.error}
        onRetry={refunded.reload}
        defaultPageSize={20}
        emptyTitle="没有已退款订单"
        footnote={`共 ${(refunded.data ?? []).length} 笔已退款订单（接口上限 300 条）`}
      />
    </>
  )
}
