import * as React from 'react'
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Loader2,
  PackageMinus,
  RefreshCw,
  Warehouse,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import { ApiError } from '@/lib/api/client'
import type { InventoryDetail, InventoryMoveRow, InventoryRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { Badge, Button, Field, Input, Segmented, Select } from '@/components/ui/primitives'
import { Drawer, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { ProductAvatar } from '@/components/domain'
import { money, moneyCompact, num } from '@/lib/format'
import { cn } from '@/lib/utils'

const HEALTH_TONE: Record<string, 'danger' | 'warning' | 'neutral' | 'success'> = {
  断货: 'danger',
  全部占用: 'danger',
  低于安全库存: 'warning',
  低于再订货点: 'warning',
  正常: 'success',
}

/** 库存台账：全部建过档的 SKU，可直接调整库存并查流水。 */
export function InventoryLedger({ onOpenDetail }: { onOpenDetail: (row: InventoryRow) => void }) {
  const [kw, setKw] = usePersistentState('inv-ledger-kw', '')
  const q = useDebounced(kw, 250)
  const [wh, setWh] = usePersistentState('inv-ledger-wh', '')
  const [riskOnly, setRiskOnly] = usePersistentState('inv-ledger-risk', false)

  const list = useAsync(() => api.inventory({ keyword: q, warehouse: wh || undefined, risk_only: riskOnly, limit: 200 }), [q, wh, riskOnly])
  const rows = list.data?.items ?? []
  const warehouses = list.data?.warehouses ?? []

  const stats = React.useMemo(() => {
    const total = rows.reduce((s, r) => s + r.on_hand, 0)
    const reserved = rows.reduce((s, r) => s + r.reserved, 0)
    const value = rows.reduce((s, r) => s + r.inventory_value_usd, 0)
    const risk = rows.filter((r) => r.health !== '正常').length
    return { total, reserved, value, risk }
  }, [rows])

  const columns: Column<InventoryRow>[] = [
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
    {
      key: 'warehouse',
      header: '仓库',
      width: 92,
      value: (r) => r.warehouse,
      render: (r) => <span className="whitespace-nowrap font-mono text-2xs text-ink-soft">{r.warehouse}</span>,
    },
    {
      key: 'on_hand',
      header: '实物 / 在途',
      width: 96,
      align: 'right',
      sortable: true,
      value: (r) => r.on_hand,
      render: (r) => (
        <span className="tnum whitespace-nowrap text-xs">
          {num(r.on_hand)}
          <span className="text-ink-muted"> / {num(r.inbound)}</span>
        </span>
      ),
    },
    {
      key: 'reserved',
      header: '已占用',
      width: 72,
      align: 'right',
      sortable: true,
      value: (r) => r.reserved,
      render: (r) => (
        <span className={cn('tnum text-xs', r.reserved > 0 ? 'text-warning' : 'text-ink-muted')}>
          {num(r.reserved)}
        </span>
      ),
    },
    {
      key: 'available',
      header: '可售',
      width: 66,
      align: 'right',
      sortable: true,
      value: (r) => r.available,
      render: (r) => (
        <span className={cn('tnum text-xs font-medium', r.available <= 0 ? 'text-danger' : 'text-ink')}>
          {num(r.available)}
        </span>
      ),
    },
    {
      key: 'health',
      header: '状态',
      width: 96,
      value: (r) => r.health,
      render: (r) => (
        <Badge tone={HEALTH_TONE[r.health] ?? 'neutral'} className="whitespace-nowrap">
          {r.health}
        </Badge>
      ),
    },
    {
      key: 'inventory_value_usd',
      header: '库存金额',
      width: 84,
      align: 'right',
      sortable: true,
      value: (r) => r.inventory_value_usd,
      render: (r) => <span className="tnum text-xs">{moneyCompact(r.inventory_value_usd)}</span>,
    },
    {
      key: 'ops',
      header: '',
      width: 68,
      align: 'right',
      render: (r) => (
        <Button
          size="sm"
          variant="ghost"
          className="whitespace-nowrap"
          onClick={(e) => {
            e.stopPropagation()
            onOpenDetail(r)
          }}
        >
          明细
        </Button>
      ),
    },
  ]

  return (
    <>
      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          { label: '台账 SKU', value: num(rows.length) },
          { label: '实物总量', value: num(stats.total) },
          { label: '已占用', value: num(stats.reserved) },
          { label: '库存金额', value: moneyCompact(stats.value) },
        ].map((it) => (
          <div key={it.label} className="rounded-lg border border-line bg-surface px-3 py-2">
            <p className="text-2xs text-ink-muted">{it.label}</p>
            <p className="tnum mt-0.5 text-sm font-semibold text-ink">{it.value}</p>
          </div>
        ))}
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => `${r.product_id}-${r.warehouse}`}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={onOpenDetail}
        defaultPageSize={20}
        emptyTitle={riskOnly ? '没有需要干预的 SKU' : '没有库存记录'}
        emptyDescription={
          riskOnly ? '取消「只看风险」可以看到全部建过档的 SKU' : '到「采购管理」下单入库，或直接在台账里做一次收货入库'
        }
        toolbar={
          <>
            <Input
              value={kw}
              onChange={(e) => setKw(e.target.value)}
              placeholder="搜索 SKU 或标题"
              className="h-8 w-[200px] text-xs"
            />
            <Select value={wh} onChange={(e) => setWh(e.target.value)} className="h-8 w-[124px] text-xs">
              <option value="">全部仓库</option>
              {warehouses.map((w) => (
                <option key={w} value={w}>
                  {w}
                </option>
              ))}
            </Select>
            <Segmented
              size="sm"
              options={[
                { value: 'all', label: '全部' },
                { value: 'risk', label: `只看风险 ${stats.risk || ''}`.trim() },
              ]}
              value={riskOnly ? 'risk' : 'all'}
              onChange={(v) => setRiskOnly(v === 'risk')}
            />
            <Button variant="ghost" size="sm" leftIcon={<RefreshCw className="h-3 w-3" />} onClick={list.reload}>
              刷新
            </Button>
          </>
        }
        footnote={`共 ${list.data?.total ?? rows.length} 条库存记录 · 数据源 /api/inventory`}
      />
    </>
  )
}

const KINDS = [
  { value: 'receive', label: '收货入库' },
  { value: 'loss', label: '盘亏报损' },
  { value: 'recount', label: '账实修正' },
]

/** 单个 SKU 的库存抽屉：调整 + 流水 + 调整单。 */
export function InventoryDetailDrawer({
  row,
  onClose,
  onChanged,
}: {
  row: InventoryRow | null
  onClose: () => void
  onChanged: () => void
}) {
  const toast = useToast()
  const [kind, setKind] = React.useState('receive')
  const [qty, setQty] = React.useState(10)
  const [reason, setReason] = React.useState('')
  const [submitting, setSubmitting] = React.useState(false)
  const [detail, setDetail] = React.useState<InventoryDetail | null>(null)
  const [loading, setLoading] = React.useState(false)

  const load = React.useCallback(async () => {
    if (!row) return
    setLoading(true)
    try {
      setDetail(await api.inventoryDetail(row.product_id, row.warehouse))
    } catch (e) {
      toast.error('读取库存明细失败', e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [row, toast])

  React.useEffect(() => {
    setDetail(null)
    setReason('')
    setKind('receive')
    if (row) void load()
  }, [row, load])

  const submit = async () => {
    if (!row) return
    if (!Number.isFinite(qty) || qty === 0) {
      toast.error('数量不合法', '调整数量不能为 0')
      return
    }
    setSubmitting(true)
    try {
      const r = await api.adjustInventory(row.product_id, {
        kind,
        qty: kind === 'recount' ? qty : Math.abs(qty),
        warehouse: row.warehouse,
        reason: reason.trim(),
      })
      toast.success(
        '库存已调整',
        `${r.sku} ${r.delta > 0 ? '+' : ''}${r.delta} 件：实物 ${r.on_hand_before} → ${r.on_hand}，可售 ${r.available}`,
      )
      setReason('')
      setQty(10)
      await load()
      onChanged()
    } catch (e) {
      // 409 会带上「为什么不让改」的结构化说明，用 payload 里的 message，别把 JSON 抛给用户
      toast.error('库存调整失败', e instanceof ApiError ? e.friendly : e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  const d = detail
  const moveColumns: Column<InventoryMoveRow>[] = [
    {
      key: 'created_at',
      header: '时间',
      width: 132,
      render: (m) => (
        <span className="whitespace-nowrap font-mono text-2xs text-ink-muted">{m.created_at.slice(0, 16)}</span>
      ),
    },
    { key: 'move_label', header: '类型', width: 84, render: (m) => <Badge tone="neutral">{m.move_label}</Badge> },
    {
      key: 'qty',
      header: '变动',
      width: 72,
      align: 'right',
      render: (m) => (
        <span className={cn('tnum text-xs font-medium', m.qty > 0 ? 'text-success' : 'text-danger')}>
          {m.qty > 0 ? '+' : ''}
          {m.qty}
        </span>
      ),
    },
    {
      key: 'balance',
      header: '结存',
      width: 64,
      align: 'right',
      render: (m) => <span className="tnum text-xs text-ink-soft">{m.balance}</span>,
    },
    {
      key: 'ref_no',
      header: '来源单号',
      render: (m) => <span className="truncate font-mono text-2xs text-ink-muted">{m.ref_no}</span>,
    },
  ]

  return (
    <Drawer
      open={!!row}
      onOpenChange={(v) => !v && onClose()}
      title={row ? `${row.sku} · ${row.warehouse}` : ''}
      description={row?.title}
      width={720}
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={onClose}>
            关闭
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={submitting}
            leftIcon={kind === 'receive' ? <ArrowDownToLine className="h-3.5 w-3.5" /> : <ArrowUpFromLine className="h-3.5 w-3.5" />}
            onClick={submit}
          >
            {kind === 'receive' ? '确认入库' : kind === 'loss' ? '确认盘亏' : '确认修正'}
          </Button>
        </>
      }
    >
      {row && (
        <div className="space-y-4 p-5">
          <div className="grid grid-cols-4 gap-2">
            {[
              { label: '实物', value: num(d?.on_hand ?? row.on_hand), tone: '' },
              { label: '已占用', value: num(d?.reserved ?? row.reserved), tone: (d?.reserved ?? row.reserved) > 0 ? 'text-warning' : '' },
              { label: '可售', value: num(d?.available ?? row.available), tone: (d?.available ?? row.available) <= 0 ? 'text-danger' : 'text-ink' },
              { label: '在途', value: num(d?.inbound ?? row.inbound), tone: '' },
            ].map((it) => (
              <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
                <p className="text-2xs text-ink-muted">{it.label}</p>
                <p className={cn('tnum mt-0.5 text-sm font-semibold', it.tone || 'text-ink')}>{it.value}</p>
              </div>
            ))}
          </div>

          <div className="rounded-lg border border-line p-3">
            <p className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-ink">
              <PackageMinus className="h-3.5 w-3.5 text-ink-muted" /> 调整库存
            </p>
            <div className="flex flex-wrap items-end gap-2">
              <Field label="类型" className="w-[124px]">
                <Select value={kind} onChange={(e) => setKind(e.target.value)} className="h-8 text-xs">
                  {KINDS.map((k) => (
                    <option key={k.value} value={k.value}>
                      {k.label}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="数量" hint={kind === 'recount' ? '可填负数表示减少' : '填正数'} className="w-[104px]">
                <Input
                  type="number"
                  value={qty}
                  onChange={(e) => setQty(Number(e.target.value))}
                  className="h-8 text-xs"
                />
              </Field>
              <Field label="原因" hint="会留在调整单里，可追溯" className="min-w-[200px] flex-1">
                <Input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="例如：新批次到仓 / 运输破损 3 件"
                  className="h-8 text-xs"
                />
              </Field>
            </div>
            <p className="mt-2 text-2xs leading-4 text-ink-muted">
              调整会写一条库存流水并同步实物数量；盘亏不能扣掉已被订单占用的货（后端会拒绝并说明原因）。
            </p>
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-xs font-semibold text-ink">库存流水</p>
              <span className="text-2xs text-ink-muted">
                {loading ? '加载中…' : `共 ${d?.move_total ?? 0} 笔 · 当前结存 ${d?.end_balance ?? 0}`}
              </span>
            </div>
            {loading && !d ? (
              <p className="flex items-center gap-1.5 py-6 text-2xs text-ink-muted">
                <Loader2 className="h-3 w-3 animate-spin" /> 正在读取流水…
              </p>
            ) : (
              <DataTable
                rows={d?.moves ?? []}
                columns={moveColumns}
                rowKey={(m) => `${m.id}`}
                defaultPageSize={8}
                dense
                emptyTitle="还没有库存流水"
                emptyDescription="收货入库后这里会出现第一笔记录"
              />
            )}
          </div>

          {(d?.adjustments?.length ?? 0) > 0 && (
            <div>
              <p className="mb-1.5 text-xs font-semibold text-ink">调整单（人工改账留痕）</p>
              <ul className="space-y-1.5">
                {d!.adjustments.slice(0, 6).map((a) => (
                  <li key={a.id} className="rounded-md border border-line px-3 py-2">
                    <div className="flex items-center gap-2">
                      <Badge tone={a.delta > 0 ? 'success' : 'danger'}>{a.kind_label}</Badge>
                      <span className={cn('tnum text-2xs font-medium', a.delta > 0 ? 'text-success' : 'text-danger')}>
                        {a.delta > 0 ? '+' : ''}
                        {a.delta}
                      </span>
                      <span className="tnum text-2xs text-ink-muted">
                        {a.on_hand_before} → {a.on_hand_after}
                      </span>
                      <span className="ml-auto font-mono text-2xs text-ink-muted">{a.created_at.slice(0, 16)}</span>
                    </div>
                    <p className="mt-0.5 text-2xs text-ink-soft">{a.reason || '未填写原因'}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <p className="rounded-lg border border-dashed border-line px-3 py-2 text-2xs leading-4 text-ink-muted">
            <Warehouse className="mr-1 inline h-3 w-3 align-[-2px]" />
            库存满足「实物 = 流水求和」这一不变式，系统对账会逐 SKU 校验；库存金额按采购成本 × 实物数量估算，不是市价。
            {row.inventory_value_usd > 0 && <> 当前估值 {money(row.inventory_value_usd)}。</>}
          </p>
        </div>
      )}
    </Drawer>
  )
}
