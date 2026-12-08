import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight, CalendarDays, Info, ListChecks, PlayCircle, Sparkles, ShieldCheck,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { Kpi } from '@/lib/api/types'
import { greeting, money, num, pct, todayLabel } from '@/lib/format'
import { Button } from '@/components/ui/primitives'
import { ConfirmDialog, useToast } from '@/components/ui/overlay'
import { ModeBadge } from '@/components/domain'
import { changePct } from '@/lib/derive'

/**
 * 欢迎区：一句话说清「现在是什么状况」，并给出三个真实的下一步动作。
 * 所有数字来自 /api/overview，没有数字时不编。
 */
export function WelcomeBanner({
  kpi,
  mode,
  prevRevenue,
  onRefresh,
}: {
  kpi: Kpi | null
  mode: string
  prevRevenue: number | null
  onRefresh: () => void
}) {
  const navigate = useNavigate()
  const toast = useToast()
  const [confirm, setConfirm] = React.useState<null | 'business_flow' | 'reconcile'>(null)
  const [submitting, setSubmitting] = React.useState(false)

  const growth = kpi && prevRevenue ? changePct(kpi.revenue_usd, prevRevenue) : null

  const submit = async () => {
    if (!confirm) return
    setSubmitting(true)
    try {
      const job = await api.submitTask(confirm, {})
      toast.success(
        confirm === 'reconcile' ? '对账任务已提交' : '业务流程已提交',
        `任务号 ${job.job_no}，状态 ${job.status}，可在任务中心跟踪进度`,
      )
      setConfirm(null)
      onRefresh()
      navigate('/tasks')
    } catch (e) {
      toast.error('任务提交失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <div className="relative mb-4 overflow-hidden rounded-lg border border-line bg-surface p-5 shadow-card">
        {/* 极淡的品牌色渐层，避免大白块显得空 */}
        <div className="pointer-events-none absolute -right-16 -top-24 h-56 w-56 rounded-full bg-brand/[0.05] blur-2xl" />
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold tracking-tight text-ink">
                {greeting()}，运营管理员
              </h2>
              <ModeBadge mode={mode} />
            </div>
            <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
              <span className="flex items-center gap-1">
                <CalendarDays className="h-3 w-3" />
                {todayLabel()}
              </span>
              {kpi && (
                <span className="flex items-center gap-1">
                  <Info className="h-3 w-3" />
                  经营数据截至 {kpi.period.end}
                </span>
              )}
            </p>

            <p className="mt-3 max-w-2xl text-sm leading-6 text-ink-soft">
              {kpi ? (
                <>
                  最近 {kpi.window_days} 天营收{' '}
                  <span className="tnum font-semibold text-ink">{money(kpi.revenue_usd, 0)}</span>
                  ，净利{' '}
                  <span className="tnum font-semibold text-ink">{money(kpi.net_profit_usd, 0)}</span>
                  （净利率 {pct(kpi.net_margin_pct)}），共{' '}
                  <span className="tnum font-semibold text-ink">{num(kpi.orders)}</span> 单
                  {growth !== null && (
                    <>
                      ，营收较上一周期{' '}
                      <span className={growth >= 0 ? 'font-semibold text-success' : 'font-semibold text-danger'}>
                        {growth >= 0 ? '增长' : '下降'} {Math.abs(growth).toFixed(1)}%
                      </span>
                    </>
                  )}
                  。当前有 <span className="font-semibold text-ink">{num(kpi.pending_orders)}</span> 单待处理、
                  <span className="font-semibold text-ink"> {num(kpi.low_stock_skus)}</span> 个 SKU 库存预警。
                </>
              ) : (
                '正在读取经营数据…'
              )}
            </p>
          </div>

          <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto sm:shrink-0">
            <Button
              variant="primary"
              size="md"
              leftIcon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={() => navigate('/assistant')}
            >
              AI 经营助手
            </Button>
            <Button
              variant="secondary"
              size="md"
              leftIcon={<PlayCircle className="h-3.5 w-3.5" />}
              onClick={() => setConfirm('business_flow')}
            >
              跑一遍业务流程
            </Button>
            <Button
              variant="secondary"
              size="md"
              leftIcon={<ShieldCheck className="h-3.5 w-3.5" />}
              onClick={() => setConfirm('reconcile')}
            >
              数据对账
            </Button>
            <Button
              variant="ghost"
              size="md"
              leftIcon={<ListChecks className="h-3.5 w-3.5" />}
              rightIcon={<ArrowRight className="h-3 w-3" />}
              onClick={() => navigate('/tasks')}
            >
              任务中心
            </Button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(v) => !v && setConfirm(null)}
        title={confirm === 'reconcile' ? '提交数据对账任务？' : '提交 13 步业务流程？'}
        description={
          confirm === 'reconcile' ? (
            '对账会对 13 项数据一致性逐项校验（订单金额、库存平衡、财务凭证等），通常几秒内完成。'
          ) : (
            <span>
              完整的 13 步业务闭环包含选品、定价、上架、投放到对账，历史实测耗时约 11 分钟。
              任务会进入异步队列，可在任务中心查看进度并随时撤销。
            </span>
          )
        }
        confirmText={confirm === 'reconcile' ? '提交对账' : '提交任务'}
        loading={submitting}
        onConfirm={submit}
      />
    </>
  )
}
