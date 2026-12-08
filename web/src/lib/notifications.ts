import * as React from 'react'
import { api } from './api/endpoints'
import type { AnomaliesResponse, HealthResponse, InventoryAlert, QueueHealth, TaskJob } from './api/types'

export type NotifyTone = 'danger' | 'warning' | 'info' | 'success'

export interface NotifyItem {
  id: string
  tone: NotifyTone
  title: string
  description: string
  /** 点击跳转 */
  path?: string
}

export interface NotifyData {
  items: NotifyItem[]
  loading: boolean
  counts: { danger: number; warning: number; info: number }
}

/**
 * 通知中心的数据来源全部是真实接口，不做假造：
 * 库存预警、订单异常、任务失败、队列健康四类。
 * 拉取失败的分支直接跳过，不生成占位通知。
 */
export function useNotifications(health: HealthResponse | null, queue: QueueHealth | null): NotifyData {
  const [alerts, setAlerts] = React.useState<InventoryAlert[] | null>(null)
  const [anomalies, setAnomalies] = React.useState<AnomaliesResponse | null>(null)
  const [tasks, setTasks] = React.useState<TaskJob[] | null>(null)
  const [loading, setLoading] = React.useState(true)

  React.useEffect(() => {
    let alive = true
    Promise.allSettled([
      api.inventoryAlerts(50),
      api.anomalies(2),
      api.tasks({ limit: 10 }),
    ]).then(([a, b, c]) => {
      if (!alive) return
      if (a.status === 'fulfilled') setAlerts(a.value)
      if (b.status === 'fulfilled') setAnomalies(b.value)
      if (c.status === 'fulfilled') setTasks(c.value)
      setLoading(false)
    })
    return () => {
      alive = false
    }
  }, [])

  const items = React.useMemo<NotifyItem[]>(() => {
    const out: NotifyItem[] = []

    ;(alerts ?? [])
      .filter((a) => a.level === '断货' || a.level === '低库存')
      .slice(0, 5)
      .forEach((a) => {
        out.push({
          id: `inv-${a.product_id}`,
          tone: a.level === '断货' ? 'danger' : 'warning',
          title: a.level === '断货' ? `${a.sku} 已断货` : `${a.sku} 库存偏低`,
          description: `可售 ${a.days_of_cover.toFixed(1)} 天 · 现有 ${a.on_hand} 件 · 在途 ${a.inbound} 件`,
          path: '/inventory',
        })
      })

    const stale = anomalies?.stale_unshipped ?? []
    if (stale.length) {
      out.push({
        id: 'anom-stale',
        tone: 'warning',
        title: `${stale.length} 笔订单超时未发货`,
        description: `最长已等待 ${Math.max(...stale.map((s) => s.days))} 天，需要核对库存与承运商`,
        path: '/orders',
      })
    }
    const delayed = anomalies?.delayed_shipments ?? []
    if (delayed.length) {
      out.push({
        id: 'anom-delay',
        tone: 'warning',
        title: `${delayed.length} 笔物流延迟`,
        description: '承运商时效超出承诺，可考虑切换渠道或主动通知买家',
        path: '/logistics',
      })
    }
    const refunds = anomalies?.refund_pending ?? []
    if (refunds.length) {
      out.push({
        id: 'anom-refund',
        tone: 'info',
        title: `${refunds.length} 笔退款待处理`,
        description: '退款申请已进入队列，超时会影响店铺绩效',
        path: '/after-sales',
      })
    }

    ;(tasks ?? [])
      .filter((t) => t.status === 'failed')
      .slice(0, 3)
      .forEach((t) => {
        out.push({
          id: `job-${t.job_no}`,
          tone: 'danger',
          title: `${t.kind_label} 执行失败`,
          description: t.error || '未返回错误详情，请到任务中心查看',
          path: '/tasks',
        })
      })

    if (queue && queue.enabled && queue.worker_count === 0) {
      out.push({
        id: 'queue-worker',
        tone: 'warning',
        title: '异步队列没有在线 worker',
        description: '任务会一直排队，请先启动 start_worker.bat',
        path: '/tasks',
      })
    }
    if (health && !health.llm_available) {
      out.push({
        id: 'llm-off',
        tone: 'warning',
        title: '大模型通道不可用',
        description: 'Agent 会退化为确定性计算，AI 文案与建议会缺失',
        path: '/models',
      })
    }

    const rank: Record<NotifyTone, number> = { danger: 0, warning: 1, info: 2, success: 3 }
    return out.sort((a, b) => rank[a.tone] - rank[b.tone]).slice(0, 10)
  }, [alerts, anomalies, tasks, queue, health])

  const counts = React.useMemo(
    () => ({
      danger: items.filter((i) => i.tone === 'danger').length,
      warning: items.filter((i) => i.tone === 'warning').length,
      info: items.filter((i) => i.tone === 'info').length,
    }),
    [items],
  )

  return { items, loading, counts }
}
