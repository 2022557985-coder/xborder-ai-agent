import * as React from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Ban, CheckCircle2, Clock, Loader2, PlayCircle, Plus, RefreshCw, ServerCog, XCircle,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { QueueHealth, TaskJob } from '@/lib/api/types'
import { useAsync, usePersistentState, usePolling } from '@/lib/hooks'
import { useApp } from '@/lib/app-context'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, EmptyState, ErrorState, Field, Hint, Input, Segmented, Select } from '@/components/ui/primitives'
import { ConfirmDialog, Drawer, Modal, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { StatusPill } from '@/components/domain'
import { dateTime, duration, num, relativeTime } from '@/lib/format'

const KIND_OPTIONS = [
  { value: '', label: '全部类型' },
  { value: 'reconcile', label: '数据对账' },
  { value: 'stress_suite', label: '压力场景套件' },
  { value: 'business_flow', label: '13 步业务流程' },
  { value: 'master_agent', label: 'Master Agent' },
  { value: 'specialist_agent', label: '专业 Agent' },
  { value: 'seed_data', label: '数据生成' },
]

const STATUS_TABS = [
  { value: '', label: '全部' },
  { value: 'queued', label: '排队中' },
  { value: 'running', label: '执行中' },
  { value: 'success', label: '成功' },
  { value: 'failed', label: '失败' },
]

const TASK_KINDS = [
  { kind: 'reconcile', label: '数据对账（13 项）', desc: '订单 / 库存 / 财务三方一致性校验，秒级完成' },
  { kind: 'stress_suite', label: '压力场景套件', desc: '10 个经营压力场景，输出影响面与建议' },
  { kind: 'business_flow', label: '13 步业务流程', desc: '完整闭环演练，历史耗时约 11 分钟' },
  { kind: 'master_agent', label: 'Master Agent 分析', desc: '按问题路由到多个专业 Agent 并汇总成稿' },
]

export default function Tasks() {
  const toast = useToast()
  const { queue, refresh: refreshRuntime } = useApp()
  const [params, setParams] = useSearchParams()
  const [status, setStatus] = usePersistentState('tasks-status', '')
  const [kind, setKind] = usePersistentState('tasks-kind', '')
  const [active, setActive] = React.useState<TaskJob | null>(null)
  const [cancelTarget, setCancelTarget] = React.useState<TaskJob | null>(null)
  const [cancelling, setCancelling] = React.useState(false)
  const [retrying, setRetrying] = React.useState('')
  const [createOpen, setCreateOpen] = React.useState(false)

  const list = useAsync<TaskJob[]>(
    () => api.tasks({ limit: 100, kind: kind || undefined, status: status || undefined }),
    [kind, status],
  )
  const qh = useAsync<QueueHealth>(() => api.queueHealth(), [])
  const hasActive = (list.data ?? []).some((t) => t.status === 'queued' || t.status === 'running')
  usePolling(list.reload, 4000, hasActive)

  /* 支持 /tasks?job=JOB-xxx 深链直接打开详情 */
  React.useEffect(() => {
    const jobNo = params.get('job')
    if (!jobNo) return
    api
      .task(jobNo)
      .then((t) => setActive(t))
      .catch(() => toast.error('任务不存在', `未找到任务 ${jobNo}`))
  }, [params, toast])

  const openTask = async (t: TaskJob) => {
    setActive(t)
    setParams({ job: t.job_no })
    try {
      const fresh = await api.task(t.job_no)
      setActive(fresh)
    } catch {
      /* 详情失败时保留列表里的快照 */
    }
  }

  const closeDrawer = () => {
    setActive(null)
    params.delete('job')
    setParams(params)
  }

  const cancel = async () => {
    if (!cancelTarget) return
    setCancelling(true)
    try {
      const r = await api.cancelTask(cancelTarget.job_no)
      toast.success('撤销请求已提交', r.reason || `任务 ${r.job_no} 当前状态 ${r.status}`)
      setCancelTarget(null)
      list.reload()
      qh.reload()
    } catch (e) {
      toast.error('撤销失败', e instanceof Error ? e.message : String(e))
    } finally {
      setCancelling(false)
    }
  }

  const retry = async (job: TaskJob) => {
    setRetrying(job.job_no)
    try {
      const r = await api.retryTask(job.job_no)
      toast.success('已重新提交', `新任务 ${r.job_no}，沿用原参数；来源 ${job.job_no}`)
      list.reload()
      qh.reload()
    } catch (e) {
      toast.error('重试失败', e instanceof Error ? e.message : String(e))
    } finally {
      setRetrying('')
    }
  }

  const jobs = list.data ?? []
  const counts = {
    queued: jobs.filter((j) => j.status === 'queued').length,
    running: jobs.filter((j) => j.status === 'running').length,
    success: jobs.filter((j) => j.status === 'success').length,
    failed: jobs.filter((j) => j.status === 'failed').length,
  }

  const columns: Column<TaskJob>[] = [
    {
      key: 'job_no',
      header: '任务号',
      width: 190,
      value: (r) => r.job_no,
      render: (r) => (
        <div>
          <p className="font-mono text-2xs text-ink">{r.job_no}</p>
          <p className="mt-0.5 text-2xs text-ink-muted">{r.kind_label}</p>
          {r.retry_of && <p className="mt-0.5 text-2xs text-brand">重试自 {r.retry_of}</p>}
        </div>
      ),
    },
    {
      key: 'status',
      header: '状态',
      width: 96,
      value: (r) => r.status,
      render: (r) => <StatusPill status={r.status} />,
    },
    {
      key: 'progress',
      header: '进度',
      width: 120,
      render: (r) =>
        r.status === 'running' ? (
          <span className="flex items-center gap-1 text-2xs text-brand">
            <Loader2 className="h-3 w-3 animate-spin" /> 执行中
          </span>
        ) : r.status === 'queued' ? (
          <span className="flex items-center gap-1 text-2xs text-ink-muted">
            <Clock className="h-3 w-3" /> 等待 worker
          </span>
        ) : r.status === 'success' ? (
          <span className="flex items-center gap-1 text-2xs text-success">
            <CheckCircle2 className="h-3 w-3" /> 已完成
          </span>
        ) : (
          <span className="flex items-center gap-1 text-2xs text-danger">
            <XCircle className="h-3 w-3" /> 失败
          </span>
        ),
    },
    {
      key: 'worker',
      header: 'Worker / 队列',
      width: 170,
      value: (r) => r.worker || '—',
      render: (r) => (
        <div className="text-2xs text-ink-soft">
          <p className="truncate font-mono">{r.worker || '未分配'}</p>
          <p className="text-ink-muted">{r.queue || '—'}</p>
        </div>
      ),
    },
    {
      key: 'duration_ms',
      header: '耗时',
      width: 86,
      align: 'right',
      sortable: true,
      value: (r) => r.duration_ms,
      render: (r) => <span className="text-2xs">{duration(r.duration_ms) || '—'}</span>,
    },
    {
      key: 'created_at',
      header: '创建时间',
      width: 130,
      sortable: true,
      value: (r) => r.created_at,
      render: (r) => (
        <div className="text-2xs text-ink-soft">
          <p>{dateTime(r.created_at).slice(5)}</p>
          <p className="text-ink-muted">{relativeTime(r.created_at)}</p>
        </div>
      ),
    },
    {
      key: 'ops',
      header: '操作',
      width: 132,
      align: 'right',
      render: (r) => (
        <div className="flex items-center justify-end gap-1 whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
          <Button size="sm" variant="ghost" className="whitespace-nowrap" onClick={() => openTask(r)}>
            详情
          </Button>
          {(r.status === 'queued' || r.status === 'running') && (
            <Button size="sm" variant="ghost" className="whitespace-nowrap text-danger" onClick={() => setCancelTarget(r)}>
              撤销
            </Button>
          )}
          {r.status === 'failed' && (
            <Button
              size="sm"
              variant="ghost"
              className="whitespace-nowrap text-brand"
              loading={retrying === r.job_no}
              onClick={() => retry(r)}
            >
              重试
            </Button>
          )}
        </div>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="任务中心"
        description="所有异步任务都落在 task_jobs 表，状态机为 排队中 → 执行中 → 成功/失败；撤销只能拦住还没开工的任务"
        actions={
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { list.reload(); qh.reload(); refreshRuntime() }}>
              刷新
            </Button>
            <Button variant="primary" size="md" leftIcon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
              新建任务
            </Button>
          </div>
        }
        meta={
          queue && (
            <>
              <Badge tone={queue.enabled ? 'brand' : 'neutral'} dot>
                {queue.enabled ? `队列已启用 · ${queue.broker_kind} broker` : '队列未启用（同步执行）'}
              </Badge>
              <span className="text-2xs text-ink-muted">
                {queue.worker_count > 0 ? `${queue.worker_count} 个 worker 在线` : '没有在线 worker，任务会排队'}
                {queue.queued_messages != null ? ` · 积压 ${queue.queued_messages}` : ''}
              </span>
            </>
          )
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '排队中', value: num(counts.queued), tone: counts.queued ? 'warning' : 'default' },
          { label: '执行中', value: num(counts.running) },
          { label: '成功', value: num(counts.success), tone: 'positive' },
          { label: '失败', value: num(counts.failed), tone: counts.failed ? 'negative' : 'default' },
          { label: 'broker', value: qh.data?.broker_kind ?? '—', hint: qh.data?.broker_note ? '已自动选择' : undefined },
          { label: '队列健康', value: qh.data?.healthy ? '正常' : '异常', tone: qh.data?.healthy ? 'positive' : 'negative' },
        ]}
      />

      {!queue?.enabled && (
        <div className="mb-3 flex items-start gap-2 rounded-lg border border-[#cbe8f6] bg-info-soft px-3.5 py-2.5 text-2xs leading-5 text-info">
          <ServerCog className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            当前 <code className="font-mono">XBORDER_QUEUE_ENABLED=false</code>，任务会走同步执行（请求内跑完再返回），
            此时看不到「排队 / 执行中」状态，也无法撤销。需要异步执行请启动
            <code className="mx-1 font-mono">start_worker.bat</code>。
          </span>
        </div>
      )}

      <DataTable
        rows={jobs}
        columns={columns}
        rowKey={(r) => r.job_no}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={openTask}
        defaultPageSize={20}
        emptyTitle="没有符合条件的任务"
        emptyDescription="切换筛选条件，或用右上角「新建任务」提交一个"
        toolbar={
          <>
            <Segmented options={STATUS_TABS} value={status} onChange={setStatus} size="sm" />
            <div className="flex items-center gap-2">
              <Select value={kind} onChange={(e) => setKind(e.target.value)} className="h-8 w-[150px] text-xs">
                {KIND_OPTIONS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.label}
                  </option>
                ))}
              </Select>
              <Hint content="执行中的任务每 4 秒自动刷新一次">
                <span className="text-2xs text-ink-muted">{hasActive ? '自动刷新中' : '已暂停轮询'}</span>
              </Hint>
            </div>
          </>
        }
        footnote={`共 ${jobs.length} 个任务 · 状态口径来自 task_jobs.status`}
      />

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && closeDrawer()}
        title={active?.kind_label ?? '任务详情'}
        description={active ? `${active.job_no} · ${active.queue || '默认队列'}` : undefined}
        width={620}
        footer={
          active && (
            <>
              {(active.status === 'queued' || active.status === 'running') && (
                <Button variant="danger" size="sm" leftIcon={<Ban className="h-3.5 w-3.5" />} onClick={() => setCancelTarget(active)}>
                  撤销任务
                </Button>
              )}
              <Button variant="secondary" size="sm" onClick={closeDrawer}>
                关闭
              </Button>
            </>
          )
        }
      >
        {active && <TaskDetail job={active} onReload={async () => setActive(await api.task(active.job_no))} />}
      </Drawer>

      <ConfirmDialog
        open={!!cancelTarget}
        onOpenChange={(v) => !v && setCancelTarget(null)}
        title="撤销这个任务？"
        description={
          <span>
            任务 <code className="font-mono">{cancelTarget?.job_no}</code> 会被标记为失败（原因「用户撤销」）。
            如果 worker 已经开始执行，撤销不会中断正在运行的步骤，只会在下一个检查点跳过。
          </span>
        }
        confirmText="确认撤销"
        tone="danger"
        loading={cancelling}
        onConfirm={cancel}
      />

      <CreateTaskModal
        open={createOpen}
        onOpenChange={setCreateOpen}
        onCreated={() => {
          list.reload()
          qh.reload()
        }}
      />
    </>
  )
}

/* ------------------------------------------------------------------ 详情 */
function TaskDetail({ job, onReload }: { job: TaskJob; onReload: () => void }) {
  const rows: [string, React.ReactNode][] = [
    ['任务号', <span className="font-mono text-2xs">{job.job_no}</span>],
    ['类型', `${job.kind_label}（${job.kind}）`],
    ['状态', <StatusPill status={job.status} />],
    ['队列 / worker', `${job.queue || '—'} / ${job.worker || '未分配'}`],
    ['Celery ID', <span className="font-mono text-2xs">{job.celery_task_id || '—'}</span>],
    ['创建', dateTime(job.created_at)],
    ['开始', job.started_at ? dateTime(job.started_at) : '—'],
    ['结束', job.finished_at ? dateTime(job.finished_at) : '—'],
    ['耗时', duration(job.duration_ms) || '—'],
  ]

  return (
    <div className="space-y-4 p-5">
      <div className="rounded-lg border border-line">
        {rows.map(([k, v], i) => (
          <div
            key={k}
            className={`flex items-start justify-between gap-4 px-3 py-2 text-xs ${i ? 'border-t border-line' : ''}`}
          >
            <span className="shrink-0 text-ink-muted">{k}</span>
            <span className="text-right text-ink-soft">{v}</span>
          </div>
        ))}
      </div>

      {job.error && (
        <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft px-3 py-2">
          <p className="text-2xs font-semibold text-danger">错误信息</p>
          <p className="mt-1 whitespace-pre-wrap text-2xs leading-5 text-danger">{job.error}</p>
        </div>
      )}

      <div>
        <div className="mb-1.5 flex items-center justify-between">
          <p className="text-xs font-semibold text-ink">参数</p>
          <Button size="sm" variant="ghost" onClick={onReload}>
            重新读取
          </Button>
        </div>
        <pre className="max-h-[200px] overflow-auto rounded-lg bg-[#0c111d] p-3 text-2xs leading-5 text-[#c9d1e3]">
{JSON.stringify(job.params ?? {}, null, 2)}
        </pre>
      </div>

      <div>
        <p className="mb-1.5 text-xs font-semibold text-ink">执行结果</p>
        {job.result ? (
          <pre className="max-h-[320px] overflow-auto rounded-lg bg-[#0c111d] p-3 text-2xs leading-5 text-[#c9d1e3]">
{JSON.stringify(job.result, null, 2)}
          </pre>
        ) : (
          <p className="rounded-lg border border-dashed border-line px-3 py-6 text-center text-2xs text-ink-muted">
            {job.status === 'success' ? '该任务没有返回结构化结果' : '任务尚未产出结果'}
          </p>
        )}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ 新建 */
function CreateTaskModal({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  onCreated: () => void
}) {
  const toast = useToast()
  const [kind, setKind] = React.useState('reconcile')
  const [query, setQuery] = React.useState('请给出本周经营健康度诊断与三条优先动作')
  const [agent, setAgent] = React.useState('profit')
  const [submitting, setSubmitting] = React.useState(false)
  const agents = useAsync(() => api.agents(), [])

  const submit = async () => {
    setSubmitting(true)
    try {
      const params: Record<string, unknown> =
        kind === 'master_agent'
          ? { query }
          : kind === 'specialist_agent'
            ? { agent, params: {} }
            : {}
      const job = await api.submitTask(kind, params)
      toast.success('任务已提交', `${job.job_no} · 当前状态 ${job.status}`)
      onCreated()
      onOpenChange(false)
    } catch (e) {
      toast.error('提交失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="提交异步任务"
      description="任务会进入队列，由 worker 执行；结果与日志可在任务详情里查看"
      width="md"
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button variant="primary" size="sm" loading={submitting} leftIcon={<PlayCircle className="h-3.5 w-3.5" />} onClick={submit}>
            提交
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label="任务类型">
          <div className="space-y-1.5">
            {TASK_KINDS.map((k) => (
              <label
                key={k.kind}
                className={`flex cursor-pointer items-start gap-2.5 rounded-md border px-3 py-2 transition-colors ${
                  kind === k.kind ? 'border-brand bg-brand-soft/60' : 'border-line hover:border-line-strong'
                }`}
              >
                <input
                  type="radio"
                  name="kind"
                  checked={kind === k.kind}
                  onChange={() => setKind(k.kind)}
                  className="mt-0.5 accent-[var(--brand)]"
                />
                <span>
                  <span className="block text-xs font-medium text-ink">{k.label}</span>
                  <span className="block text-2xs text-ink-muted">{k.desc}</span>
                </span>
              </label>
            ))}
          </div>
        </Field>

        {kind === 'master_agent' && (
          <Field label="问题描述" hint="Master Agent 会按意图路由到多个专业 Agent，耗时通常 1-2 分钟">
            <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="例如：这周哪些商品在亏钱？" />
          </Field>
        )}

        {kind === 'specialist_agent' && (
          <Field label="选择 Agent" hint="直接调用单个专业 Agent，比 Master 更快">
            <Select value={agent} onChange={(e) => setAgent(e.target.value)}>
              {(agents.data ?? []).map((a) => (
                <option key={a.name} value={a.name}>
                  {a.display_name} · {a.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>
    </Modal>
  )
}
