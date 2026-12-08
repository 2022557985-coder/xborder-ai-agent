import * as React from 'react'
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line,
  Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { cn } from '@/lib/utils'

/** 图表统一色板：与品牌色同源，避免每张卡各用一套颜色 */
export const CHART_COLORS = {
  brand: '#4f46e5',
  indigo: '#6366f1',
  teal: '#0e9f6e',
  sky: '#0284c7',
  amber: '#d97706',
  rose: '#e11d48',
  violet: '#7c3aed',
  slate: '#94a3b8',
}

export const SERIES_PALETTE = [
  CHART_COLORS.brand,
  CHART_COLORS.teal,
  CHART_COLORS.amber,
  CHART_COLORS.sky,
  CHART_COLORS.rose,
  CHART_COLORS.violet,
]

interface TooltipPayloadItem {
  name?: string
  value?: number | string
  color?: string
  dataKey?: string
}

function ChartTooltip({
  active,
  payload,
  label,
  formatter,
  labelFormatter,
}: {
  active?: boolean
  payload?: TooltipPayloadItem[]
  label?: string | number
  formatter?: (v: number | string, name?: string) => string
  labelFormatter?: (l: string | number) => string
}) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-lg border border-line bg-surface px-3 py-2 shadow-pop">
      <p className="mb-1 text-2xs font-medium text-ink-muted">
        {labelFormatter ? labelFormatter(label ?? '') : label}
      </p>
      <div className="space-y-0.5">
        {payload.map((p, i) => (
          <div key={i} className="flex items-center justify-between gap-4 text-2xs">
            <span className="flex items-center gap-1.5 text-ink-soft">
              <span className="h-1.5 w-1.5 rounded-full" style={{ background: p.color }} />
              {p.name}
            </span>
            <span className="tnum font-semibold text-ink">
              {formatter ? formatter(p.value ?? 0, p.name) : p.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

export interface SeriesDef {
  key: string
  name: string
  color?: string
  type?: 'line' | 'area'
  dashed?: boolean
  yAxis?: 'left' | 'right'
}

/** 折线/面积趋势图：支持双 Y 轴（金额 + 单量这类组合） */
export function TrendChart({
  data,
  series,
  xKey = 'date',
  height = 260,
  formatter,
  labelFormatter,
  showLegend,
  rightAxisFormatter,
  className,
}: {
  data: Record<string, unknown>[]
  series: SeriesDef[]
  xKey?: string
  height?: number
  formatter?: (v: number | string, name?: string) => string
  labelFormatter?: (l: string | number) => string
  showLegend?: boolean
  rightAxisFormatter?: (v: number) => string
  className?: string
}) {
  const hasRight = series.some((s) => s.yAxis === 'right')
  // 面积 + 折线混合必须用 ComposedChart：AreaChart 会忽略 Line 子节点
  const Comp = ComposedChart

  return (
    <div className={cn('w-full', className)} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <Comp data={data} margin={{ top: 8, right: hasRight ? 4 : 8, bottom: 0, left: -8 }}>
          <defs>
            {series.map((s, i) => (
              <linearGradient key={s.key} id={`grad-${s.key}-${i}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={s.color ?? SERIES_PALETTE[i]} stopOpacity={0.18} />
                <stop offset="100%" stopColor={s.color ?? SERIES_PALETTE[i]} stopOpacity={0} />
              </linearGradient>
            ))}
          </defs>
          <CartesianGrid strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey={xKey}
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11 }}
            interval="preserveStartEnd"
            minTickGap={24}
          />
          <YAxis
            yAxisId="left"
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11 }}
            width={52}
            tickFormatter={(v) => (formatter ? formatter(v) : String(v))}
          />
          {hasRight && (
            <YAxis
              yAxisId="right"
              orientation="right"
              tickLine={false}
              axisLine={false}
              tick={{ fontSize: 11 }}
              width={44}
              tickFormatter={rightAxisFormatter}
            />
          )}
          <Tooltip
            content={
              <ChartTooltip formatter={formatter} labelFormatter={labelFormatter} />
            }
            cursor={{ stroke: '#d5d8e0', strokeDasharray: '3 3' }}
          />
          {showLegend && (
            <Legend
              verticalAlign="top"
              align="right"
              height={28}
              iconType="circle"
              iconSize={6}
              wrapperStyle={{ fontSize: 11, color: '#475467' }}
            />
          )}
          {series.map((s, i) =>
            s.type === 'area' ? (
              <Area
                key={s.key}
                yAxisId={s.yAxis ?? 'left'}
                type="monotone"
                dataKey={s.key}
                name={s.name}
                stroke={s.color ?? SERIES_PALETTE[i]}
                strokeWidth={1.8}
                fill={`url(#grad-${s.key}-${i})`}
                dot={false}
                activeDot={{ r: 3, strokeWidth: 2, stroke: '#fff' }}
              />
            ) : (
              <Line
                key={s.key}
                yAxisId={s.yAxis ?? 'left'}
                type="monotone"
                dataKey={s.key}
                name={s.name}
                stroke={s.color ?? SERIES_PALETTE[i]}
                strokeWidth={1.8}
                strokeDasharray={s.dashed ? '4 3' : undefined}
                dot={false}
                activeDot={{ r: 3, strokeWidth: 2, stroke: '#fff' }}
              />
            ),
          )}
        </Comp>
      </ResponsiveContainer>
    </div>
  )
}

/** 迷你趋势线：KPI 卡右下角那种 */
export function Sparkline({
  data,
  dataKey = 'value',
  color = CHART_COLORS.brand,
  height = 34,
}: {
  data: Record<string, unknown>[]
  dataKey?: string
  color?: string
  height?: number
}) {
  const id = React.useId().replace(/:/g, '')
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 2, right: 0, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id={`spark-${id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.22} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <Area
            type="monotone"
            dataKey={dataKey}
            stroke={color}
            strokeWidth={1.5}
            fill={`url(#spark-${id})`}
            dot={false}
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}

/** 横向条形榜单：商品排行、供应商评分这类不需要坐标轴的场景 */
export function BarList({
  items,
  valueFormatter,
  color = CHART_COLORS.brand,
  height,
}: {
  items: { label: string; sublabel?: string; value: number; hint?: string }[]
  valueFormatter?: (v: number) => string
  color?: string
  height?: number
}) {
  const max = Math.max(...items.map((i) => i.value), 1)
  return (
    <div className="space-y-3" style={height ? { maxHeight: height, overflowY: 'auto' } : undefined}>
      {items.map((item, i) => (
        <div key={`${item.label}-${i}`} className="group">
          <div className="mb-1 flex items-baseline justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <span className="w-4 shrink-0 text-2xs font-semibold text-ink-muted">{i + 1}</span>
              <span className="truncate text-xs font-medium text-ink">{item.label}</span>
              {item.sublabel && (
                <span className="shrink-0 text-2xs text-ink-muted">{item.sublabel}</span>
              )}
            </div>
            <span className="tnum shrink-0 text-xs font-semibold text-ink-soft">
              {valueFormatter ? valueFormatter(item.value) : item.value}
            </span>
          </div>
          <div className="ml-6 h-1.5 overflow-hidden rounded-full bg-[#f1f2f5]">
            <div
              className="h-full rounded-full transition-all duration-500"
              style={{
                width: `${Math.max(3, (item.value / max) * 100)}%`,
                background: color,
                opacity: 1 - i * 0.07,
              }}
            />
          </div>
          {item.hint && <p className="ml-6 mt-1 text-2xs text-ink-muted">{item.hint}</p>}
        </div>
      ))}
    </div>
  )
}

/** 环形图：订单状态、库存分布、成本结构 */
export function DonutChart({
  data,
  height = 220,
  innerRadius = 62,
  outerRadius = 88,
  centerLabel,
  centerValue,
  valueFormatter,
  showLegend = true,
}: {
  data: { name: string; value: number; color?: string }[]
  height?: number
  innerRadius?: number
  outerRadius?: number
  centerLabel?: string
  centerValue?: string
  valueFormatter?: (v: number) => string
  showLegend?: boolean
}) {
  const total = data.reduce((s, d) => s + d.value, 0)
  return (
    <div className="flex min-w-0 items-center gap-2">
      {/* 环形图宽度不超过容器 58%，给图例留出空间，窄屏下不会把卡片撑出横向滚动 */}
      <div className="relative shrink-0" style={{ width: height, height, maxWidth: '58%' }}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={data}
              dataKey="value"
              nameKey="name"
              innerRadius={innerRadius}
              outerRadius={outerRadius}
              paddingAngle={1.5}
              stroke="none"
            >
              {data.map((d, i) => (
                <Cell key={d.name} fill={d.color ?? SERIES_PALETTE[i % SERIES_PALETTE.length]} />
              ))}
            </Pie>
            <Tooltip
              content={<ChartTooltip formatter={(v) => (valueFormatter ? valueFormatter(Number(v)) : String(v))} />}
            />
          </PieChart>
        </ResponsiveContainer>
        {(centerValue || centerLabel) && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <span className="tnum text-lg font-semibold text-ink">{centerValue}</span>
            <span className="text-2xs text-ink-muted">{centerLabel}</span>
          </div>
        )}
      </div>
      {showLegend && (
        <div className="min-w-0 flex-1 space-y-1.5">
          {data.map((d, i) => (
            <div key={d.name} className="flex items-center gap-2 text-2xs">
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full"
                style={{ background: d.color ?? SERIES_PALETTE[i % SERIES_PALETTE.length] }}
              />
              <span className="min-w-0 flex-1 truncate text-ink-soft">{d.name}</span>
              <span className="tnum shrink-0 font-medium text-ink">
                {valueFormatter ? valueFormatter(d.value) : d.value}
              </span>
              <span className="tnum w-9 shrink-0 text-right text-ink-muted">
                {total ? `${((d.value / total) * 100).toFixed(0)}%` : '0%'}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/** 竖向柱图：月度对比、渠道对比 */
export function ColumnChart({
  data,
  xKey,
  series,
  height = 220,
  formatter,
  stacked,
}: {
  data: Record<string, unknown>[]
  xKey: string
  series: SeriesDef[]
  height?: number
  formatter?: (v: number | string) => string
  stacked?: boolean
}) {
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -8 }} barGap={2}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={xKey} tickLine={false} axisLine={false} tick={{ fontSize: 11 }} />
          <YAxis
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 11 }}
            width={52}
            tickFormatter={formatter}
          />
          <Tooltip
            cursor={{ fill: 'rgba(79,70,229,0.04)' }}
            content={<ChartTooltip formatter={(v) => (formatter ? formatter(v) : String(v))} />}
          />
          {series.map((s, i) => (
            <Bar
              key={s.key}
              dataKey={s.key}
              name={s.name}
              stackId={stacked ? 'a' : undefined}
              fill={s.color ?? SERIES_PALETTE[i]}
              radius={stacked ? [0, 0, 0, 0] : [3, 3, 0, 0]}
              maxBarSize={28}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
