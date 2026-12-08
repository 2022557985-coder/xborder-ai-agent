import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Loader2, PlayCircle, Plus, RefreshCw } from 'lucide-react'
import type { QueueHealth, TaskJob } from '@/lib/api/types'
import { api } from '@/lib/api/endpoints'
import { Section } from '@/components/layout/PageHeader'
import { Badge, Button, CardSkeleton, Hint } from '@/components/ui/primitives'
import {
  Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger,
  useToast,
} from '@/components/ui/overlay'
import { StatusPill } from '@/components/domain'
import { duration, relativeTime } from '@/lib/format'
import { cn } from '@/lib/utils'

const KINDS: { kind: string; label: string; desc: string }[] = [
  { kind: 'reconcile', label: '数据对账（13 项）', desc: '几秒完成，校验订单/库存/财务一致性' },
  { kind: 'stress_suite', label: '压力场景套件', desc: '10 个经营压力场景，秒级出结果' },
  { kind: 'business_flow', label: '13 步业务流程', desc: '完整闭环，历史耗时约 11 分钟' },
]

/** 秒级刷新的"已运行多久"，只在本卡片内使用 */
function useNow(active: boolean) {
  const [now, setNow] = React.useState(Date.now())
  React.useEffect(() => {
    if (!active) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [active])
  return now
}

const elapsedMs = (job: TaskJob, now: number) => {
  const start = new Date((job.started_at || job.created_at).replace(' ', 'T')).getTime()
  if (Number.isNaN(start)) return 0
  return Math.max(0, now - start)
}

export function RecentTasksCard({
  tasks,
  loading,
  queue,
  onRefresh,
}: {
  tasks: TaskJob[]
  loading: boolean
  queue: QueueHealth | null
  onRefresh: () => void
}) {
  const navigate = useNavigate()
  const toast = useToast()
  const [submitting, setSubmitting] = React.useState<string | null>(null)
  const running = tasks.some((t) => t.status === 'running' || t.status === 'queued')
  const now = useNow(running)

  const submit = async (kind: string, label: string) => {
    setSubmitting(kind)
    try {
      const job = await api.submitTask(kind, {})
      toast.success(`${label} 已提交`, `任务号 ${job.job_no}，当前状态 ${job.status}`)
      onRefresh()
    } catch (e) {
      toast.error('提交失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(null)
    }
  }

  return (
    <Section
      title="最近任务"
      description="异步队列执行记录，点击查看详情"
      actions={
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" leftIcon={<RefreshCw className="h-3 w-3" />} onClick={onRefresh}>
            刷新
          </Button>
          <Dropdown>
            <DropdownTrigger asChild>
              <Button size="sm" variant="secondary" leftIcon={<Plus className="h-3 w-3" />}>
                新建
              </Button>
            </DropdownTrigger>
            <DropdownContent className="w-[280px]">
              <DropdownLabel>提交异步任务</DropdownLabel>
              {KINDS.map((k) => (
                <DropdownItem key={k.kind} onSelect={() => submit(k.kind, k.label)}>
                  <span className="block">{k.label}</span>
                  <span className="block text-2xs text-ink-muted">{k.desc}</span>
                </DropdownItem>
              ))}
              <DropdownSeparator />
              <DropdownItem icon={<ArrowRight className="h-3.5 w-3.5" />} onSelect={() => navigate('/tasks')}>
                打开任务中心
              </DropdownItem>
            </DropdownContent>
          </Dropdown>
        </div>
      }
      className="xl:col-span-3"
      bodyClassName="p-0"
    >
      <div className="flex items-center justify-between border-b border-line px-4 py-2">
        <Hint
          content={
            queue
              ? `broker：${queue.broker_kind}｜队列 ${queue.queue}｜积压 ${queue.queued_messages ?? 0} 条`
              : '队列状态读取中'
          }
        >
          <span className="flex cursor-help items-center gap-1.5 text-2xs text-ink-muted">
            <span
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                queue?.healthy ? 'bg-success' : queue?.enabled ? 'bg-warning' : 'bg-ink-muted',
              )}
            />
            {queue?.enabled ? `worker ${queue.worker_count} 个在线` : '队列未启用（同步执行）'}
          </span>
        </Hint>
        <span className="text-2xs text-ink-muted">积压 {queue?.queued_messages ?? 0}</span>
      </div>

      {loading ? (
        <div className="p-3">
          <CardSkeleton rows={3} className="border-0 shadow-none" />
        </div>
      ) : tasks.length === 0 ? (
        <p className="px-4 py-12 text-center text-2xs text-ink-muted">
          还没有任务记录，用右上角「新建」提交一个
        </p>
      ) : (
        <div className="divide-line">
          {tasks.slice(0, 6).map((t) => {
            const isRunning = t.status === 'running' || t.status === 'queued'
            return (
              <button
                key={t.job_no}
                onClick={() => navigate(`/tasks?job=${t.job_no}`)}
                className="block w-full px-4 py-2.5 text-left transition-colors hover:bg-[#fafbfc]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-medium text-ink">{t.kind_label}</span>
                  <StatusPill status={t.status} />
                </div>
                <div className="mt-1 flex items-center justify-between gap-2 text-2xs text-ink-muted">
                  <span className="truncate">{relativeTime(t.created_at || t.finished_at)}</span>
                  <span className="tnum shrink-0">
                    {isRunning && t.status === 'running' ? (
                      <span className="flex items-center gap-1 text-brand">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        {duration(elapsedMs(t, now))}
                      </span>
                    ) : (
                      duration(t.duration_ms) || '—'
                    )}
                  </span>
                </div>
                {isRunning && (
                  <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-brand/15">
                    <div className="h-full w-1/2 animate-pulse rounded-full bg-brand" />
                  </div>
                )}
                {t.status === 'failed' && t.error && (
                  <p className="mt-1 truncate text-2xs text-danger">{t.error}</p>
                )}
              </button>
            )
          })}
        </div>
      )}

      <div className="flex items-center justify-between border-t border-line px-4 py-2">
        <button
          onClick={() => navigate('/tasks')}
          className="flex items-center gap-0.5 text-2xs font-medium text-brand hover:text-brand-hover"
        >
          查看全部任务 <ArrowRight className="h-3 w-3" />
        </button>
        {submitting && (
          <span className="flex items-center gap-1 text-2xs text-ink-muted">
            <PlayCircle className="h-3 w-3 animate-pulse" /> 提交中
          </span>
        )}
        {!submitting && running && <Badge tone="info">有任务在执行</Badge>}
      </div>
    </Section>
  )
}
