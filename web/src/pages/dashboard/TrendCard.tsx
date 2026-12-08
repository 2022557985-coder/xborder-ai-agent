import * as React from 'react'
import { ArrowDownRight, ArrowUpRight } from 'lucide-react'
import type { DailyPoint } from '@/lib/api/types'
import type { TrendMode } from '@/lib/derive'
import { bucketedSeries } from '@/lib/derive'
import { Segmented, CardSkeleton } from '@/components/ui/primitives'
import { Section } from '@/components/layout/PageHeader'
import { TrendChart, CHART_COLORS } from '@/components/charts'
import { usePersistentState } from '@/lib/hooks'
import { money, moneyCompact, num } from '@/lib/format'
import { cn } from '@/lib/utils'

const MODES: { value: TrendMode; label: string }[] = [
  { value: 'day', label: '按日' },
  { value: 'week', label: '按周' },
  { value: 'month', label: '按月' },
]

const axisMoney = (v: number) =>
  v >= 1_000_000 ? `$${(v / 1_000_000).toFixed(1)}M` : v >= 1000 ? `$${(v / 1000).toFixed(0)}k` : `$${v}`

/** 销售趋势：日/周/月三种聚合，数据来自 /api/overview 的 daily 序列 */
export function TrendCard({ daily, loading }: { daily: DailyPoint[]; loading: boolean }) {
  const [mode, setMode] = usePersistentState<TrendMode>('dash-trend-mode', 'day')
  const points = React.useMemo(() => bucketedSeries(daily, mode), [daily, mode])

  const totalRevenue = points.reduce((s, p) => s + p.revenue, 0)
  const totalOrders = points.reduce((s, p) => s + p.orders, 0)
  const peak = points.length ? points.reduce((a, b) => (b.revenue > a.revenue ? b : a)) : null
  const half = Math.floor(points.length / 2)
  const firstHalf = points.slice(0, half).reduce((s, p) => s + p.revenue, 0)
  const secondHalf = points.slice(half).reduce((s, p) => s + p.revenue, 0)
  const momentum = firstHalf > 0 ? ((secondHalf - firstHalf) / firstHalf) * 100 : null
  const unitLabel = mode === 'day' ? '天' : mode === 'week' ? '周' : '月'

  return (
    <Section
      title="销售趋势"
      description="营收与订单量的时间分布；右侧坐标轴为订单数，切换粒度不会改变数据口径"
      actions={<Segmented options={MODES} value={mode} onChange={setMode} size="sm" />}
      className="xl:col-span-8"
      bodyClassName="p-4"
    >
      {loading ? (
        <CardSkeleton rows={5} className="border-0 shadow-none" />
      ) : points.length === 0 ? (
        <p className="py-16 text-center text-xs text-ink-muted">暂无可展示的日粒度销售数据</p>
      ) : (
        <>
          <div className="mb-3 flex flex-wrap items-end gap-x-6 gap-y-2">
            <div>
              <p className="text-2xs text-ink-muted">区间营收</p>
              <p className="tnum text-lg font-semibold text-ink">{money(totalRevenue, 0)}</p>
            </div>
            <div>
              <p className="text-2xs text-ink-muted">区间订单</p>
              <p className="tnum text-lg font-semibold text-ink">{num(totalOrders)}</p>
            </div>
            <div>
              <p className="text-2xs text-ink-muted">单{unitLabel}均营收</p>
              <p className="tnum text-lg font-semibold text-ink">
                {money(points.length ? totalRevenue / points.length : 0, 0)}
              </p>
            </div>
            {peak && (
              <div>
                <p className="text-2xs text-ink-muted">峰值</p>
                <p className="tnum text-lg font-semibold text-ink">
                  {money(peak.revenue, 0)}
                  <span className="ml-1 text-2xs font-normal text-ink-muted">{peak.range}</span>
                </p>
              </div>
            )}
            {momentum !== null && (
              <div className="ml-auto">
                <p className="text-2xs text-ink-muted">后半程动能</p>
                <p
                  className={cn(
                    'tnum flex items-center gap-0.5 text-lg font-semibold',
                    momentum >= 0 ? 'text-success' : 'text-danger',
                  )}
                >
                  {momentum >= 0 ? <ArrowUpRight className="h-4 w-4" /> : <ArrowDownRight className="h-4 w-4" />}
                  {Math.abs(momentum).toFixed(1)}%
                </p>
              </div>
            )}
          </div>

          <TrendChart
            data={points as unknown as Record<string, unknown>[]}
            xKey="label"
            height={248}
            showLegend
            formatter={(v, name) => (name === '订单数' ? num(Number(v)) : money(Number(v), 0))}
            rightAxisFormatter={(v) => `${v}`}
            series={[
              { key: 'revenue', name: '营收', type: 'area', color: CHART_COLORS.brand },
              { key: 'orders', name: '订单数', yAxis: 'right', color: CHART_COLORS.teal },
            ]}
          />
          <p className="mt-2 text-2xs leading-4 text-ink-muted">
            共 {points.length} 个{unitLabel}度点位 · 数据源 /api/overview?window=180 · 峰值取
            {mode === 'day' ? '单日' : mode === 'week' ? '单周' : '单月'}最高营收
            {mode !== 'day' && `（均值 ${moneyCompact(totalRevenue / Math.max(points.length, 1))}）`}
            。日序列已剔除已退款订单，因此合计单量会略低于上方 KPI 的订单数（后者按全部订单统计）。
          </p>
        </>
      )}
    </Section>
  )
}
