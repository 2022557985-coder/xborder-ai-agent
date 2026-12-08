import * as React from 'react'
import {
  Activity, CheckCircle2, Database, ExternalLink, HardDrive, Play, RefreshCw, ServerCog, Timer,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '@/lib/api/endpoints'
import type { QueueHealth } from '@/lib/api/types'
import { useApp } from '@/lib/app-context'
import { useAsync } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { dateTime, duration, num, relativeTime } from '@/lib/format'
import { cn } from '@/lib/utils'

type Heartbeat = QueueHealth['worker_heartbeats'][number]

function maskUrl(u: string) {
  if (!u) return '—'
  return u.replace(/\/\/([^:/@]+):([^@]+)@/, '//$1:****@')
}

const JOBS_LABEL: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  success: '成功',
  failed: '失败',
  cancelled: '已撤销',
}

export default function Settings() {
  const toast = useToast()
  const app = useApp()
  const [submitting, setSubmitting] = React.useState<string | null>(null)

  const recon = useAsync(() => api.reconciliation(), [])
  const health = app.health
  const queue = app.queue

  async function submit(kind: string, label: string) {
    setSubmitting(kind)
    try {
      const job = await api.submitTask(kind, {})
      toast.success(`${label}任务已提交`, `${job.job_no} · 队列 ${job.queue}`)
      app.refresh()
    } catch (e) {
      toast.error('提交失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(null)
    }
  }

  const heartbeatColumns: Column<Heartbeat>[] = [
    {
      key: 'name',
      header: 'Worker',
      width: 200,
      value: (w) => w.name,
      render: (w) => (
        <div className="min-w-0">
          <p className="truncate font-mono text-2xs text-ink">{w.name}</p>
          <p className="truncate text-2xs text-ink-muted">
            {w.hostname}:{w.pid}
          </p>
        </div>
      ),
    },
    {
      key: 'queue',
      header: '队列',
      width: 90,
      value: (w) => w.queue,
      render: (w) => <Chip>{w.queue}</Chip>,
    },
    {
      key: 'status',
      header: '状态',
      width: 86,
      value: (w) => w.status,
      render: (w) => (
        <Badge tone={w.online ? 'success' : 'neutral'} dot>
          {w.online ? '在线' : '离线'}
        </Badge>
      ),
    },
    {
      key: 'done',
      header: '完成任务',
      width: 90,
      align: 'right',
      sortable: true,
      value: (w) => w.tasks_done,
      render: (w) => <span className="tnum text-2xs text-ink-soft">{num(w.tasks_done)}</span>,
    },
    {
      key: 'seen',
      header: '心跳',
      width: 110,
      align: 'right',
      sortable: true,
      value: (w) => w.seconds_since,
      render: (w) => (
        <span
          className={cn('tnum text-2xs', w.seconds_since <= 30 ? 'text-success' : 'text-warning')}
        >
          {w.seconds_since}s 前
        </span>
      ),
    },
  ]

  // 后端只返回出现过的状态，这里补齐四种，避免 0 值时卡片消失造成「少了什么」的错觉
  const jobs = React.useMemo(() => {
    const order = ['queued', 'running', 'success', 'failed']
    const src = queue?.jobs ?? {}
    const keys = [...order.filter((k) => k in src), ...Object.keys(src).filter((k) => !order.includes(k))]
    return keys.length ? keys.map((k) => [k, src[k] ?? 0] as [string, number]) : []
  }, [queue])

  const snapshotAt = React.useRef(new Date().toISOString())

  return (
    <>
      <PageHeader
        title="系统设置"
        description="只读的运行时诊断：数据库连接、异步队列与 Worker 心跳都来自后端实时探测。这里没有可改写的配置项——配置只能通过环境变量修改，避免在网页上误改生产参数。"
        meta={
          <>
            <Badge tone="neutral">/api/health</Badge>
            <Badge tone="neutral">/api/queue/health</Badge>
            {health && <span className="text-2xs text-ink-muted">业务日期 {health.date}</span>}
          </>
        }
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={app.refresh} loading={app.loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              刷新运行时
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => submit('reconcile', '数据对账')}
              loading={submitting === 'reconcile'}
            >
              <Play className="h-3.5 w-3.5" />
              跑一次对账
            </Button>
            <Button size="sm" onClick={() => submit('stress_suite', '压力测试')} loading={submitting === 'stress_suite'}>
              <Play className="h-3.5 w-3.5" />
              跑一次压测
            </Button>
          </>
        }
      />

      <div className="space-y-4">
        <StatStrip
          items={[
            {
              label: '数据库',
              value: health?.db.backend ?? '—',
              hint: health?.db.server_version ? `v${health.db.server_version}` : undefined,
              tone: health?.db.ok ? 'positive' : 'negative',
            },
            {
              label: '队列',
              value: health ? (health.queue.enabled ? '已启用' : '未启用') : '—',
              tone: health?.queue.enabled ? 'positive' : 'default',
            },
            { label: 'Broker 类型', value: health?.queue.broker_kind ?? '—' },
            {
              label: '在线 Worker',
              value: queue ? queue.worker_count : '—',
              tone: queue?.worker_count ? 'positive' : 'negative',
            },
            {
              label: '队列健康',
              value: queue ? (queue.healthy ? '健康' : '异常') : '—',
              tone: queue?.healthy ? 'positive' : 'negative',
            },
            {
              label: '任务超时',
              value: health ? `${health.queue.task_timeout}s` : '—',
            },
          ]}
        />

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <Section
            title="数据库"
            description="连接串中的密码在展示时打码，完整值只在服务端环境变量里"
            className="lg:col-span-2"
            actions={
              <Badge tone={health?.db.ok ? 'success' : 'danger'} dot>
                {health?.db.ok ? '连接正常' : '连接异常'}
              </Badge>
            }
          >
            {!health ? (
              <EmptyState
                title={app.error ? '无法读取运行时状态' : '加载中'}
                description={app.error?.friendly}
                action={
                  <Button size="sm" variant="secondary" onClick={app.refresh}>
                    重试
                  </Button>
                }
              />
            ) : (
              <div className="space-y-2">
                {[
                  { label: '后端', v: health.db.backend, mono: true },
                  { label: '驱动', v: health.db.driver, mono: true },
                  { label: '服务器版本', v: health.db.server_version ?? '—', mono: true },
                  { label: '连接串', v: maskUrl(health.db.url), mono: true },
                ].map((r) => (
                  <div
                    key={r.label}
                    className="flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-line px-3 py-2"
                  >
                    <span className="text-2xs text-ink-muted">{r.label}</span>
                    <span className="break-all font-mono text-xs text-ink">{r.v}</span>
                  </div>
                ))}

                {health.db.error && (
                  <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft px-3 py-2 text-2xs leading-5 text-danger">
                    {health.db.error}
                  </div>
                )}

                <div className="mt-2 rounded-lg bg-[#fafbfc] p-3">
                  <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                    连接池参数（来源 app/db/session.py）
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    <Chip>pool_size 10</Chip>
                    <Chip>max_overflow 20</Chip>
                    <Chip>pool_recycle 1800s</Chip>
                    <Chip>pool_pre_ping</Chip>
                    <Chip>SQLite 走 WAL + 短连接</Chip>
                  </div>
                  <p className="mt-1.5 text-2xs leading-4 text-ink-muted">
                    方言分流：PostgreSQL 用连接池并开启 pre_ping 防断连，SQLite 走 WAL 与单连接，避免并发写锁。
                  </p>
                </div>
              </div>
            )}
          </Section>

          <Section title="数据对账" description="最近一次勾稽校验结果" actions={
            <Link to="/reports" className="text-2xs text-brand hover:underline">
              <span className="inline-flex items-center gap-1">
                详情
                <ExternalLink className="h-2.5 w-2.5" />
              </span>
            </Link>
          }>
            {recon.data ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  {recon.data.passed ? (
                    <CheckCircle2 className="h-5 w-5 text-success" />
                  ) : (
                    <Activity className="h-5 w-5 text-danger" />
                  )}
                  <div>
                    <p className="text-sm font-semibold text-ink">
                      {recon.data.passed ? '全部通过' : `${recon.data.failed} 项失败`}
                    </p>
                    <p className="text-2xs text-ink-muted">
                      {recon.data.total - recon.data.failed} / {recon.data.total} 条勾稽关系
                    </p>
                  </div>
                </div>
                <div className="space-y-1">
                  {recon.data.results.slice(0, 6).map((c) => (
                    <div key={c.name} className="flex items-center justify-between gap-2 text-2xs">
                      <span className="truncate text-ink-soft">{c.name}</span>
                      <Badge tone={c.passed ? 'success' : 'danger'}>{c.passed ? '通过' : '失败'}</Badge>
                    </div>
                  ))}
                  {recon.data.results.length > 6 && (
                    <p className="pt-1 text-2xs text-ink-muted">还有 {recon.data.results.length - 6} 项…</p>
                  )}
                </div>
                <Button variant="secondary" size="sm" className="w-full" onClick={recon.reload} loading={recon.loading}>
                  <RefreshCw className="h-3 w-3" />
                  重新校验
                </Button>
              </div>
            ) : (
              <EmptyState
                compact
                title={recon.loading ? '校验中' : '没有结果'}
                description={recon.error?.friendly}
                action={
                  <Button size="sm" variant="secondary" onClick={recon.reload}>
                    重试
                  </Button>
                }
              />
            )}
          </Section>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Section
            title="异步队列"
            description="任务提交后由 Worker 异步执行，页面通过任务中心轮询状态"
            actions={
              <Badge tone={queue?.broker_ok ? 'success' : 'warning'} dot>
                {queue?.broker_ok ? 'Broker 可达' : 'Broker 异常'}
              </Badge>
            }
          >
            {!queue ? (
              <EmptyState compact title="队列状态不可用" description="后端 /api/queue/health 未返回" />
            ) : (
              <div className="space-y-2">
                {[
                  { label: '启用', v: queue.enabled ? '是' : '否' },
                  { label: 'Broker 类型', v: queue.broker_kind },
                  { label: 'Broker', v: maskUrl(queue.broker) },
                  { label: 'Backend', v: maskUrl(queue.backend) },
                  { label: '队列名', v: queue.queue },
                  { label: '积压消息', v: queue.queued_messages == null ? '不支持统计' : num(queue.queued_messages) },
                ].map((r) => (
                  <div
                    key={r.label}
                    className="flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-line px-3 py-2"
                  >
                    <span className="text-2xs text-ink-muted">{r.label}</span>
                    <span className="break-all font-mono text-xs text-ink">{r.v}</span>
                  </div>
                ))}
                {queue.note && (
                  <div className="flex items-start gap-2 rounded-lg bg-[#fafbfc] px-3 py-2">
                    <Timer className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    <p className="text-2xs leading-5 text-ink-soft">{queue.note}</p>
                  </div>
                )}
                {queue.broker_note && queue.broker_note !== queue.note && (
                  <div className="flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2">
                    <HardDrive className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
                    <p className="text-2xs leading-5 text-ink-soft">{queue.broker_note}</p>
                  </div>
                )}
              </div>
            )}
          </Section>

          <Section title="任务计数" description="按状态统计当前库里的任务">
            {jobs.length ? (
              <div className="grid grid-cols-2 gap-2">
                {jobs.map(([k, v]) => (
                  <div key={k} className="rounded-lg border border-line px-3 py-2">
                    <p className="text-2xs text-ink-muted">{JOBS_LABEL[k] ?? k}</p>
                    <p
                      className={cn(
                        'tnum mt-0.5 text-lg font-semibold',
                        k === 'failed' && v > 0 ? 'text-danger' : k === 'running' ? 'text-brand' : 'text-ink',
                      )}
                    >
                      {num(v)}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState compact title="没有任务记录" description="任务表当前为空" />
            )}
            <div className="mt-2 flex items-center gap-2">
              <Link to="/tasks" className="text-2xs text-brand hover:underline">
                <span className="inline-flex items-center gap-1">
                  去任务中心
                  <ExternalLink className="h-2.5 w-2.5" />
                </span>
              </Link>
              {queue && (
                <Hint content="Worker 心跳每 10 秒写一次 queue_workers 表，30 秒内视为在线">
                  <span className="text-2xs text-ink-muted">在线判定：30s 内有心跳</span>
                </Hint>
              )}
            </div>
          </Section>
        </div>

        <Section
          title="Worker 心跳"
          description="与 broker 解耦的自建心跳表，即使 Celery 状态查不到也能判断 Worker 是否活着"
          noBorder
          bodyClassName="p-0"
          actions={
            queue ? (
              <Badge tone={queue.worker_count ? 'success' : 'warning'}>
                {queue.worker_count} 个在线
              </Badge>
            ) : null
          }
        >
          <DataTable
            columns={heartbeatColumns}
            rows={queue?.worker_heartbeats ?? []}
            rowKey={(w) => w.name}
            loading={app.loading}
            dense
            emptyTitle="没有 Worker 心跳"
            emptyDescription="用 scripts/run_worker.py 启动一个 Worker，几秒后这里就会出现记录"
            footnote="心跳由后台线程每 10 秒写入，不依赖 Celery inspect；Worker 退出后记录保留但标记为离线。"
          />
        </Section>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Section title="环境变量" description="改动需要重启服务，网页端不提供写入入口">
            <div className="space-y-1.5">
              {[
                { k: 'XBORDER_DB_URL', d: '数据库连接串，默认指向本地 PostgreSQL' },
                { k: 'XBORDER_DATA_MODE', d: '默认数据模式 MOCK / PUBLIC / SANDBOX / LIVE' },
                { k: 'XBORDER_QUEUE_ENABLED', d: '是否启用异步队列，false 时同步执行' },
                { k: 'XBORDER_QUEUE_BROKER_URL', d: '显式指定 broker，配置后跳过自动探测' },
                { k: 'XBORDER_QUEUE_NAME', d: '队列名，默认 xborder' },
                { k: 'XBORDER_QUEUE_TIMEOUT', d: '单任务超时秒数，默认 3600' },
                { k: 'XBORDER_REDIS_URL', d: 'Redis 地址，版本过低会自动回退到数据库 broker' },
              ].map((r) => (
                <div key={r.k} className="flex flex-wrap items-baseline justify-between gap-2 rounded-md bg-[#fafbfc] px-2.5 py-1.5">
                  <code className="font-mono text-2xs font-semibold text-ink">{r.k}</code>
                  <span className="text-2xs text-ink-muted">{r.d}</span>
                </div>
              ))}
            </div>
          </Section>

          <Section title="为什么这些设置是只读的" description="刻意的取舍">
            <div className="space-y-2 text-xs leading-5 text-ink-soft">
              <p>
                <span className="font-semibold text-ink">连接串与 broker 改错会直接让服务不可用。</span>
                如果做成网页可改，一次误操作就需要登服务器恢复，收益远低于风险。
              </p>
              <p>
                <span className="font-semibold text-ink">配置一旦运行时可变，就会出现「代码一套、环境一套」的对不齐。</span>
                现在所有配置都从环境变量读取，重启即恢复确定状态，排查问题时只有一处需要看。
              </p>
              <p>
                <span className="font-semibold text-ink">可执行的动作已经拆到任务中心。</span>
                对账、压测、业务流程都能作为任务提交并留下日志，不需要在这里开操作口子。
              </p>
              <div className="mt-2 flex items-center gap-2 rounded-lg bg-[#fafbfc] px-3 py-2">
                <ServerCog className="h-3.5 w-3.5 shrink-0 text-brand" />
                <p className="text-2xs leading-4 text-ink-muted">
                  修改 .env 后重启 API 与 Worker 生效；数据库迁移见 docs/DEPLOY.md。
                </p>
              </div>
            </div>
          </Section>
        </div>

        <Section title="运行时快照" description="本次页面加载时读取到的关键状态，用于排查「刚才还好好的」类问题">
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-4">
            {[
              { icon: <Database className="h-3.5 w-3.5" />, label: 'DB 探测', v: health?.db.ok ? 'OK' : 'FAIL' },
              { icon: <Activity className="h-3.5 w-3.5" />, label: '队列可用', v: health?.queue.enabled ? 'YES' : 'NO' },
              {
                icon: <HardDrive className="h-3.5 w-3.5" />,
                label: 'Broker 可达',
                v: queue?.broker_ok ? 'YES' : 'NO',
              },
              {
                icon: <Timer className="h-3.5 w-3.5" />,
                label: '页面加载时间',
                v: relativeTime(snapshotAt.current),
              },
            ].map((c) => (
              <div key={c.label} className="flex items-center gap-2 rounded-lg border border-line px-3 py-2">
                <span className="text-ink-muted">{c.icon}</span>
                <div className="min-w-0">
                  <p className="text-2xs text-ink-muted">{c.label}</p>
                  <p className="truncate text-xs font-semibold text-ink">{c.v}</p>
                </div>
              </div>
            ))}
          </div>
          <p className="mt-3 text-2xs leading-4 text-ink-muted">
            快照只包含后端显式返回的字段；前端不做推断，也不会把「接口超时」当成「服务异常」展示。
          </p>
        </Section>
      </div>
    </>
  )
}
