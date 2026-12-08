import * as React from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, Info, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type {
  AdRow, DailyPoint, InventoryAlert, Pnl, ProductPerformance, QueueHealth, TaskJob,
} from '@/lib/api/types'
import { useAsync, usePolling, usePersistentState } from '@/lib/hooks'
import { useApp } from '@/lib/app-context'
import { buildInsights, pnlDeltas } from '@/lib/derive'
import { PageHeader } from '@/components/layout/PageHeader'
import { Button, ErrorState, Segmented } from '@/components/ui/primitives'
import { WelcomeBanner } from './dashboard/WelcomeBanner'
import { KpiGrid } from './dashboard/KpiGrid'
import { TrendCard } from './dashboard/TrendCard'
import { AdsCard, InventoryCard, OrderStatusCard, ProductRankCard } from './dashboard/Cards'
import { InsightsPanel } from './dashboard/InsightsPanel'
import { RecentTasksCard } from './dashboard/RecentTasksCard'

const fmtDate = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

const addDays = (s: string, n: number) => {
  const d = new Date(`${s}T00:00:00`)
  d.setDate(d.getDate() + n)
  return fmtDate(d)
}

const WINDOWS = [
  { value: '7', label: '7 天' },
  { value: '30', label: '30 天' },
  { value: '90', label: '90 天' },
]

interface DashData {
  kpi: Awaited<ReturnType<typeof api.overview>>['kpi']
  orders: Awaited<ReturnType<typeof api.overview>>['orders']
  dailyWindow: DailyPoint[]
  dailyLong: DailyPoint[]
  pnl: Pnl | null
  prevPnl: Pnl | null
  ads: AdRow[]
  alerts: InventoryAlert[]
  perfRevenue: ProductPerformance[]
  perfProfit: ProductPerformance[]
}

export default function Dashboard() {
  const { mode, queue, health, refresh: refreshRuntime } = useApp()
  const [windowKey, setWindowKey] = usePersistentState('dash-window', '30')
  const windowDays = Number(windowKey)
  const [loadedAt, setLoadedAt] = React.useState<Date | null>(null)

  const data = useAsync<DashData>(async () => {
    const ov = await api.overview(windowDays)
    const period = ov.kpi.period
    const prevEnd = addDays(period.start, -1)
    const prevStart = addDays(prevEnd, -(windowDays - 1))

    const [ovLong, pnl, prevPnl, ads, alerts, perfRevenue, perfProfit] = await Promise.all([
      api.overview(180),
      api.pnl(period.start, period.end).catch(() => null),
      api.pnl(prevStart, prevEnd).catch(() => null),
      api.adPerformance(20).catch(() => []),
      api.inventoryAlerts(60).catch(() => []),
      api.productPerformance(6, 'revenue').catch(() => []),
      api.productPerformance(6, 'profit').catch(() => []),
    ])

    setLoadedAt(new Date())
    return {
      kpi: ov.kpi,
      orders: ov.orders,
      dailyWindow: ov.daily,
      dailyLong: ovLong.daily,
      pnl,
      prevPnl,
      ads,
      alerts,
      perfRevenue,
      perfProfit,
    }
  }, [windowDays])

  /* 任务单独轮询：有 queued/running 时每 5 秒刷新，避免整页重载 */
  const tasksState = useAsync<TaskJob[]>(() => api.tasks({ limit: 8 }), [])
  const hasActive = (tasksState.data ?? []).some((t) => t.status === 'running' || t.status === 'queued')
  usePolling(tasksState.reload, 5000, hasActive)

  const d = data.data
  const deltas = React.useMemo(() => pnlDeltas(d?.pnl ?? null, d?.prevPnl ?? null), [d?.pnl, d?.prevPnl])

  const insights = React.useMemo(
    () =>
      buildInsights({
        alerts: d?.alerts ?? [],
        ads: d?.ads ?? [],
        products: d?.perfProfit ?? [],
        pnl: d?.pnl ?? null,
        prevPnl: d?.prevPnl ?? null,
        orders: d?.orders ?? null,
      }),
    [d],
  )

  const sparkData = React.useMemo(
    () =>
      (d?.dailyWindow ?? []).map((p) => ({
        label: p.date,
        range: p.date,
        revenue: p.revenue_usd,
        orders: p.orders,
        aov: p.orders ? p.revenue_usd / p.orders : 0,
      })),
    [d?.dailyWindow],
  )

  const refreshAll = () => {
    data.reload()
    tasksState.reload()
    refreshRuntime()
  }

  if (data.error && !d) {
    return (
      <div className="card">
        <ErrorState error={data.error} onRetry={refreshAll} />
      </div>
    )
  }

  const firstLoad = data.loading && !d

  return (
    <>
      <PageHeader
        title="经营总览"
        description="营收、利润、履约与投放的实时快照；数字全部来自本地数据库，不做估算填充"
        actions={
          <div className="flex items-center gap-2">
            <Segmented options={WINDOWS} value={windowKey} onChange={setWindowKey} />
            <Button
              variant="secondary"
              size="md"
              loading={data.loading && !!d}
              leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={refreshAll}
            >
              刷新
            </Button>
          </div>
        }
        meta={
          <>
            {d && (
              <span className="text-2xs text-ink-muted">
                统计窗口 {d.kpi.period.start} ~ {d.kpi.period.end} · {d.kpi.window_days} 天
              </span>
            )}
            {loadedAt && (
              <span className="text-2xs text-ink-muted">
                · 更新于 {loadedAt.toLocaleTimeString('zh-CN', { hour12: false })}
              </span>
            )}
            {queue && (
              <span className="text-2xs text-ink-muted">
                · 队列 {queue.workers.length ? `${queue.workers.length} worker` : '无 worker'}
                {queue.queued_messages ? ` / 积压 ${queue.queued_messages}` : ''}
              </span>
            )}
          </>
        }
      />

      {mode === 'MOCK' && (
        <div className="mb-4 flex items-start gap-2 rounded-lg border border-[#f5e2c3] bg-warning-soft px-3.5 py-2.5">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
          <p className="text-2xs leading-5 text-warning">
            <span className="font-semibold">当前为模拟数据模式（MOCK）。</span>
            页面上的营收、订单、库存等全部由本地模拟引擎按固定随机种子生成，不是真实店铺业绩，
            不可用于对外披露或作为经营决策的唯一依据。如需接入真实数据，请到
            <Link to="/data-sources" className="mx-1 underline decoration-dotted">
              数据源管理
            </Link>
            配置 SP-API 凭证。
          </p>
        </div>
      )}

      <WelcomeBanner
        kpi={d?.kpi ?? null}
        mode={mode}
        prevRevenue={d?.prevPnl?.revenue ?? null}
        onRefresh={refreshAll}
      />

      <KpiGrid
        kpi={d?.kpi ?? null}
        pnl={d?.pnl ?? null}
        prevPnl={d?.prevPnl ?? null}
        deltas={deltas}
        daily={sparkData}
        loading={firstLoad}
        windowDays={windowDays}
        prevWindowDays={windowDays}
      />

      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <TrendCard daily={d?.dailyLong ?? []} loading={firstLoad} />
        <OrderStatusCard orders={d?.orders ?? null} loading={firstLoad} />
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <ProductRankCard
          title="商品销售排行"
          description="窗口内营收 Top 5，含毛利率对比"
          rows={d?.perfRevenue ?? []}
          loading={firstLoad}
          metric="revenue"
        />
        <ProductRankCard
          title="商品利润排行"
          description="按毛利额排序，注意与营收排行的差异"
          rows={d?.perfProfit ?? []}
          loading={firstLoad}
          metric="profit"
        />
        <AdsCard ads={d?.ads ?? []} loading={firstLoad} />
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <InsightsPanel
          insights={insights}
          loading={firstLoad}
          onRefresh={refreshAll}
          llmAvailable={!!health?.llm_available}
        />
        <RecentTasksCard
          tasks={tasksState.data ?? []}
          loading={tasksState.loading && !tasksState.data}
          queue={queue as QueueHealth | null}
          onRefresh={() => {
            tasksState.reload()
            refreshRuntime()
          }}
        />
        <InventoryCard
          alerts={d?.alerts ?? []}
          loading={firstLoad}
          inventoryValue={d?.kpi.inventory_value_usd}
          turnoverDays={d?.kpi.inventory_turnover_days}
        />
      </div>

      {d?.pnl && (
        <p className="mt-4 flex items-start gap-1.5 text-2xs leading-5 text-ink-muted">
          <Info className="mt-1 h-3 w-3 shrink-0" />
          口径说明：KPI 环比为「本窗口 vs 等长前一窗口」，营收/订单/净利/客单价由
          /api/finance/pnl 两个区间的实际值计算百分比变化；退款率、广告费占比本身是百分比指标，
          因此展示百分点（pp）差值而不是变化率。趋势图的日/周/月只做聚合，不补数据点。
        </p>
      )}
    </>
  )
}
