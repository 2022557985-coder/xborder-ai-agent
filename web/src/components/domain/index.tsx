import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowDownRight, ArrowRight, ArrowUpRight, Boxes, CircleDollarSign, Info,
  Package, ShoppingBag, ShieldAlert, TrendingUp, type LucideIcon,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { Badge, Card, Hint, Progress } from '@/components/ui/primitives'
import { Sparkline } from '@/components/charts'
import { money, num, pct } from '@/lib/format'

/* ---------------------------------------------------------------- 状态标签 */
const STATUS_MAP: Record<string, { label: string; tone: 'neutral' | 'brand' | 'success' | 'warning' | 'danger' | 'info' }> = {
  // 订单
  pending: { label: '待处理', tone: 'warning' },
  processing: { label: '处理中', tone: 'info' },
  in_transit: { label: '运输中', tone: 'brand' },
  delivered: { label: '已完成', tone: 'success' },
  refunded: { label: '已退款', tone: 'danger' },
  shipped: { label: '已发货', tone: 'brand' },
  cancelled: { label: '已取消', tone: 'neutral' },
  // 退款单
  requested: { label: '已申请', tone: 'warning' },
  approved: { label: '已通过', tone: 'info' },
  rejected: { label: '已驳回', tone: 'neutral' },
  completed: { label: '已完成', tone: 'success' },
  // 任务 / Agent
  queued: { label: '排队中', tone: 'neutral' },
  running: { label: '执行中', tone: 'info' },
  success: { label: '成功', tone: 'success' },
  failed: { label: '失败', tone: 'danger' },
  // 库存（后端返回中文分级）
  断货: { label: '断货', tone: 'danger' },
  低库存: { label: '低库存', tone: 'warning' },
  积压: { label: '积压', tone: 'info' },
  critical: { label: '急需补货', tone: 'danger' },
  warning: { label: '偏低', tone: 'warning' },
  healthy: { label: '健康', tone: 'success' },
  overstock: { label: '积压', tone: 'info' },
  // 上架
  live: { label: '在售', tone: 'success' },
  draft: { label: '草稿', tone: 'neutral' },
  paused: { label: '已暂停', tone: 'warning' },
  // 数据模式
  MOCK: { label: '模拟数据', tone: 'warning' },
  PUBLIC: { label: '公开数据', tone: 'info' },
  SANDBOX: { label: '沙箱', tone: 'brand' },
  LIVE: { label: '真实数据', tone: 'success' },
}

export function StatusPill({
  status,
  label,
  dot = true,
  className,
}: {
  status: string
  label?: string
  dot?: boolean
  className?: string
}) {
  const cfg = STATUS_MAP[status] ?? { label: status || '—', tone: 'neutral' as const }
  return (
    <Badge tone={cfg.tone} dot={dot} className={className}>
      {label ?? cfg.label}
    </Badge>
  )
}

export function statusLabel(status: string) {
  return STATUS_MAP[status]?.label ?? status
}

/* ---------------------------------------------------------------- 数据模式 */
const MODE_HINT: Record<string, string> = {
  MOCK: '当前所有经营数据由固定随机种子的模拟引擎生成，不代表真实业绩，不可用于对外披露。',
  PUBLIC: '当前使用 Amazon Reviews 2023 / Olist 等公开历史数据集，属于历史公开数据。',
  SANDBOX: '当前连接 Amazon SP-API 沙箱环境，数据为官方测试数据。',
  LIVE: '当前连接真实店铺数据，请谨慎操作。',
}

export function ModeBadge({ mode, compact }: { mode: string; compact?: boolean }) {
  const isMock = mode === 'MOCK'
  return (
    <Hint content={MODE_HINT[mode] ?? mode}>
      <div
        className={cn(
          'flex cursor-help items-center gap-1.5 rounded-md border px-2 py-1',
          isMock
            ? 'border-[#f5e2c3] bg-warning-soft text-warning'
            : mode === 'LIVE'
              ? 'border-[#cdeee0] bg-success-soft text-success'
              : 'border-[#cbe8f6] bg-info-soft text-info',
        )}
      >
        <span className="relative flex h-1.5 w-1.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-50" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-current" />
        </span>
        <span className="text-2xs font-semibold tracking-wide">{mode}</span>
        {!compact && (
          // 窄屏只保留模式代码，避免徽标被挤成三行；桌面端仍然显示中文说明
          <span className="hidden whitespace-nowrap text-2xs opacity-80 sm:inline">
            {mode === 'MOCK' ? '模拟数据' : mode === 'LIVE' ? '真实数据' : '非生产'}
          </span>
        )}
      </div>
    </Hint>
  )
}

/* ---------------------------------------------------------------- KPI 卡 */
export type KpiTone = 'brand' | 'success' | 'warning' | 'danger' | 'neutral'

const kpiToneRing: Record<KpiTone, string> = {
  brand: 'bg-brand-soft text-brand',
  success: 'bg-success-soft text-success',
  warning: 'bg-warning-soft text-warning',
  danger: 'bg-danger-soft text-danger',
  neutral: 'bg-[#f4f5f7] text-ink-soft',
}

export function KpiCard({
  label,
  value,
  delta,
  deltaLabel = '较上期',
  deltaUnit = '%',
  invert,
  hint,
  icon: Icon,
  tone = 'brand',
  spark,
  sparkColor,
  footer,
}: {
  label: string
  value: string
  delta?: number | null
  deltaLabel?: string
  /** 变化率的单位：普通指标用 %，本身就是百分比的指标用 pp */
  deltaUnit?: '%' | 'pp'
  /** true 表示「涨了是坏事」（退款率、ACOS 这类） */
  invert?: boolean
  hint?: React.ReactNode
  icon?: LucideIcon
  tone?: KpiTone
  spark?: Record<string, unknown>[]
  sparkColor?: string
  footer?: React.ReactNode
}) {
  const up = (delta ?? 0) >= 0
  const good = invert ? !up : up
  return (
    <Card className="card-hover relative overflow-hidden p-4">
      <div className="flex items-start justify-between">
        <div className="min-w-0">
          <p className="flex items-center gap-1 truncate text-xs font-medium text-ink-muted">
            {label}
            {hint && (
              <Hint content={hint}>
                <Info className="h-3 w-3 shrink-0 cursor-help text-ink-muted/70" />
              </Hint>
            )}
          </p>
          <p className="tnum mt-2 text-[26px] font-semibold leading-none tracking-tight text-ink">{value}</p>
        </div>
        {Icon && (
          <div className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg', kpiToneRing[tone])}>
            <Icon className="h-4 w-4" />
          </div>
        )}
      </div>

      <div className="mt-3 flex items-end justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-1">
          {delta !== undefined && delta !== null && (
            <span
              className={cn(
                'tnum inline-flex w-fit items-center gap-0.5 rounded px-1 py-0.5 text-2xs font-semibold',
                good ? 'bg-success-soft text-success' : 'bg-danger-soft text-danger',
              )}
            >
              {up ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
              {Math.abs(delta).toFixed(1)}
              {deltaUnit}
            </span>
          )}
          <span className="whitespace-nowrap text-2xs text-ink-muted">{deltaLabel}</span>
        </div>
        {spark && spark.length > 1 && (
          <div className="w-[76px] shrink-0">
            <Sparkline data={spark} color={sparkColor} />
          </div>
        )}
      </div>
      {footer && <div className="mt-2 border-t border-line pt-2 text-2xs leading-4 text-ink-muted">{footer}</div>}
    </Card>
  )
}

/* ---------------------------------------------------------------- AI 建议卡 */
export type InsightLevel = 'high' | 'medium' | 'low'

const levelCfg: Record<InsightLevel, { label: string; tone: 'danger' | 'warning' | 'info'; bar: string }> = {
  high: { label: '高风险', tone: 'danger', bar: 'bg-danger' },
  medium: { label: '需关注', tone: 'warning', bar: 'bg-warning' },
  low: { label: '机会', tone: 'info', bar: 'bg-info' },
}

export function InsightCard({
  level,
  title,
  reason,
  action,
  metric,
  rule,
  onDetail,
}: {
  level: InsightLevel
  title: string
  reason: string
  action: string
  metric?: string
  /** 触达该结论的量化阈值，便于复核 */
  rule?: string
  onDetail?: () => void
}) {
  const cfg = levelCfg[level]
  return (
    <div className="group relative flex gap-3 rounded-lg border border-line bg-surface p-3.5 transition-colors hover:border-line-strong">
      <div className={cn('mt-0.5 h-full w-[3px] shrink-0 rounded-full', cfg.bar)} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <Badge tone={cfg.tone}>{cfg.label}</Badge>
          <p className="truncate text-xs font-semibold text-ink">{title}</p>
        </div>
        <p className="mt-1.5 text-2xs leading-5 text-ink-soft">{reason}</p>
        <div className="mt-2 flex items-center justify-between gap-3">
          <p className="truncate text-2xs text-ink-muted">
            <span className="font-medium text-ink-soft">建议：</span>
            {action}
          </p>
          {onDetail && (
            <button
              onClick={onDetail}
              className="flex shrink-0 items-center gap-0.5 text-2xs font-medium text-brand transition-opacity hover:text-brand-hover"
            >
              查看 <ArrowRight className="h-3 w-3" />
            </button>
          )}
        </div>
        {(metric || rule) && (
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-ink-muted">
            {metric && <span className="font-medium">{metric}</span>}
            {rule && (
              <Hint content={`规则引擎判断条件：${rule}`}>
                <span className="cursor-help underline decoration-dotted">判断依据</span>
              </Hint>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/* ---------------------------------------------------------------- 其他小组件 */
/**
 * SKU 链接：点一下直接进该商品的详情页（/products?focus=id）。
 * 用于选品结果、Listing、关键词等地方——用户看到 SKU 就该能点到商品页。
 * 会阻止事件冒泡，避免触发外层表格行/卡片自己的点击行为。
 */
export function SkuLink({
  id,
  sku,
  className,
  title,
}: {
  id: number
  sku: string
  className?: string
  title?: string
}) {
  const navigate = useNavigate()
  return (
    <button
      type="button"
      title={title ?? `打开商品页：${sku}`}
      onClick={(e) => {
        e.stopPropagation()
        navigate(`/products?focus=${id}`)
      }}
      className={cn(
        'cursor-pointer font-mono underline decoration-dotted decoration-transparent underline-offset-2',
        'text-brand transition-colors hover:decoration-current hover:text-brand-hover',
        className,
      )}
    >
      {sku}
    </button>
  )
}

export function ProductAvatar({ title, market, size = 32 }: { title: string; market?: string; size?: number }) {
  const palette = ['#eef2ff|#4f46e5', '#e7f7f1|#0e9f6e', '#fef5e7|#d97706', '#e6f4fb|#0284c7', '#f3eeff|#7c3aed']
  const idx = (title.charCodeAt(0) + (title.charCodeAt(1) || 0)) % palette.length
  const [bg, fg] = palette[idx].split('|')
  return (
    <div
      className="flex shrink-0 items-center justify-center rounded-md text-2xs font-semibold"
      style={{ width: size, height: size, background: bg, color: fg }}
      title={title}
    >
      {title.slice(0, 2).toUpperCase()}
      {market && <span className="sr-only">{market}</span>}
    </div>
  )
}

export function MetricRow({
  label,
  value,
  tone,
  bold,
  indent,
}: {
  label: React.ReactNode
  value: React.ReactNode
  tone?: 'positive' | 'negative' | 'muted' | 'strong'
  bold?: boolean
  indent?: boolean
}) {
  return (
    <div
      className={cn(
        'flex items-baseline justify-between gap-4 py-1.5',
        indent && 'pl-3',
        bold && 'border-t border-line pt-2 font-semibold',
      )}
    >
      <span className={cn('text-xs', bold ? 'text-ink' : 'text-ink-soft')}>{label}</span>
      <span
        className={cn(
          'tnum text-xs',
          bold && 'text-sm font-semibold text-ink',
          tone === 'positive' && 'font-medium text-success',
          tone === 'negative' && 'font-medium text-danger',
          tone === 'muted' && 'text-ink-muted',
          !tone && !bold && 'text-ink',
        )}
      >
        {value}
      </span>
    </div>
  )
}

/** 进度条 + 数值组合，用于「库存可售天数」这类有明确阈值的指标 */
export function LevelBar({
  value,
  max,
  tone,
  label,
}: {
  value: number
  max: number
  tone: 'brand' | 'success' | 'warning' | 'danger'
  label?: string
}) {
  return (
    <div className="flex items-center gap-2">
      <Progress value={(value / max) * 100} tone={tone} height={5} className="min-w-[54px]" />
      <span className="tnum shrink-0 text-2xs text-ink-soft">{label ?? `${value}`}</span>
    </div>
  )
}

export const STAT_ICONS = {
  revenue: CircleDollarSign,
  orders: ShoppingBag,
  profit: TrendingUp,
  products: Package,
  stock: Boxes,
  risk: ShieldAlert,
}

export function KpiValue({ v, kind }: { v: number; kind: 'money' | 'num' | 'pct' }) {
  if (kind === 'money') return <>{money(v, Math.abs(v) >= 1000 ? 0 : 2)}</>
  if (kind === 'pct') return <>{pct(v)}</>
  return <>{num(v)}</>
}
