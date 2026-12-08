import * as React from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertCircle, ArrowUp, Bot, CheckCircle2, ChevronRight, Clock, Copy, Database, Download,
  Loader2, MessageSquarePlus, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen,
  RotateCcw, Sparkles, Square, Trash2, User, Wrench, XCircle, Zap,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import { submitJob, resumeJobByNo, initJobs } from '@/lib/jobs'
import type { AgentInfo, AgentResult, AgentRunRow, MasterAnswer, MasterResult, TaskJob, ToolCallRecord } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { useApp } from '@/lib/app-context'
import { PageHeader } from '@/components/layout/PageHeader'
import { Badge, Button, Hint, Segmented, Select } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { Markdown } from '@/lib/markdown'
import { duration, relativeTime } from '@/lib/format'
import { cn } from '@/lib/utils'

interface Msg {
  id: string
  role: 'user' | 'assistant'
  text: string
  at: number
  master?: MasterResult
  single?: AgentResult
  error?: string
  /** 异步任务：有 jobNo 且无结果时表示仍在后台执行 */
  jobNo?: string
  jobStatus?: string
  /**
   * 提交时选的执行方式与 Agent。
   * 必须记在消息上：切页面回来时页面的 mode/agentName 已回到默认值，
   * 若用当前状态渲染，会把"利润计算 Agent 正在分析"错显示成"Master Agent 正在分派"。
   */
  runMode?: 'master' | 'single'
  runAgent?: string
  /** 运行中的阶段进度（由任务轮询带回），让等待期能看到「正在取供应商数据」 */
  stages?: { seq: number; stage: string; label: string; agent: string; at: string }[]
}

interface Conv {
  id: string
  title: string
  at: number
  msgs: Msg[]
}

const QUICK = [
  { icon: '📊', title: '本周经营体检', q: '请根据当前经营数据，给出本周经营健康度诊断与三条最优先的动作' },
  { icon: '💸', title: '谁在亏钱', q: '列出当前净利率最低的商品，说明亏在哪个成本项，给出定价或换供应商建议' },
  { icon: '📦', title: '库存与补货', q: '哪些 SKU 存在断货或积压风险？请给出补货数量与清货建议' },
  { icon: '📣', title: '广告怎么调', q: '按 ROAS 与 ACOS 评估广告活动，指出应该加预算与应该砍掉的活动' },
]

/** 追问快捷语：一轮回答之后最常见的四个方向，点一下就当新问题发出去 */
const FOLLOW_UPS = [
  '按影响金额从大到小排序',
  '给出第一步具体怎么做',
  '这些数字的统计口径是什么',
  '如果只改一件事，改哪个',
]

const uid = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`

/** 与后端 /api/agents 的 name 一一对应（旧记录里的 analytics/review/pricing 作别名保留） */
const AGENT_LABEL: Record<string, string> = {
  market_research: '市场调研',
  product_selection: '智能选品',
  supplier: '供应商',
  profit: '利润计算',
  listing: '商品内容',
  marketing: '营销广告',
  order: '订单',
  inventory: '库存',
  logistics: '物流',
  customer_service: '客服售后',
  finance: '财务',
  business_analyst: '经营分析',
  analytics: '经营分析',
  review: '评价洞察',
  pricing: '定价策略',
}

export default function Assistant() {
  const toast = useToast()
  const { health, queue, refresh } = useApp()
  const [params, setParams] = useSearchParams()
  const [convs, setConvs] = usePersistentState<Conv[]>('assistant-convs', [])
  const [activeId, setActiveId] = usePersistentState<string>('assistant-active', '')
  const [input, setInput] = React.useState('')
  // 执行方式与目标 Agent 也要保留：否则切走再回来又变回 "智能路由 / 默认 Agent"，同样是"重置感"
  const [mode, setMode] = usePersistentState<'master' | 'single'>('assistant:mode', 'master')
  const [agentName, setAgentName] = usePersistentState('assistant:agent', 'profit')
  const [elapsed, setElapsed] = React.useState(0)
  const [cancelling, setCancelling] = React.useState(false)
  /**
   * 两侧面板的收纳状态，随用户选择持久化。
   * 中间对话区始终是 flex-1：收纳一侧就自动多出该侧的全部宽度，
   * 不写死中间栏尺寸，所以不需要任何 media query 或 magic number。
   */
  const [leftOpen, setLeftOpen] = usePersistentState('assistant:left-open', true)
  /**
   * 右栏默认收纳：左栏 236 + 右栏 288 会把 1440 视口下的对话区压到 ~590px，
   * 输入框显得窄。宽屏（≥1600）空间充裕才默认展开，其余交给一键展开。
   * 注意 usePersistentState 优先读 localStorage，所以只有首次访问用这个默认值。
   */
  const [railOpen, setRailOpen] = usePersistentState(
    'assistant:rail-open',
    typeof window !== 'undefined' && window.innerWidth >= 1600,
  )
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const taRef = React.useRef<HTMLTextAreaElement>(null)

  /* 输入框随内容增高：固定 3 行在长问题时会溢出滚动，在短问题时空占大片高度 */
  React.useEffect(() => {
    const el = taRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [input])

  const agents = useAsync<AgentInfo[]>(() => api.agents(), [])
  const runs = useAsync<AgentRunRow[]>(() => api.agentRuns(8), [])

  const active = convs.find((c) => c.id === activeId) ?? null
  // 右侧执行面板要显示「最近一次有结果」的运行；
  // 若用最后一条消息，正在跑的新任务还没结果，面板会变空白，看起来像被重置了
  const lastAssistant = [...(active?.msgs ?? [])]
    .reverse()
    .find((m) => m.role === 'assistant' && (m.master || m.single || m.error))

  // 当前是否有任务在本会话中等待结果（由订阅状态推导，不再用单一 running 布尔）
  const pendingCount = (active?.msgs ?? []).filter(
    (m) => m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error,
  ).length
  const running = pendingCount > 0
  // 进行中的那条消息（用于显示它实际请求的 Agent，而不是页面当前的默认选择）
  const lastPending = [...(active?.msgs ?? [])]
    .reverse()
    .find((m) => m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error)

  /* ?q= 预填问题（仪表盘「Agent 深挖」跳转过来时会带） */
  React.useEffect(() => {
    const q = params.get('q')
    if (q) {
      setInput(q)
      params.delete('q')
      setParams(params)
    }
  }, [params, setParams])

  /* 运行计时：以消息提交时间为起点，切页面回来时间继续走，不会从 0 重来 */
  const pendingStartedAt = React.useMemo(() => {
    const ts = (active?.msgs ?? [])
      .filter((m) => m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error)
      .map((m) => m.at)
    return ts.length ? Math.min(...ts) : 0
  }, [active?.msgs])

  React.useEffect(() => {
    if (!running || !pendingStartedAt) return
    const tick = () => setElapsed(Math.max(0, Math.round((Date.now() - pendingStartedAt) / 1000)))
    tick()
    const t = setInterval(tick, 500)
    return () => clearInterval(t)
  }, [running, pendingStartedAt])

  React.useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [active?.msgs.length, running])

  const patchConv = (id: string, fn: (c: Conv) => Conv) =>
    setConvs((prev) => prev.map((c) => (c.id === id ? fn(c) : c)))

  /**
   * 订阅所有"进行中"的消息：任务在后端 worker 执行，前端只接收状态。
   *
   * 注意：依赖必须是「稳定的任务号集合」，不能是整个 convs 数组。
   * resumeJobByNo 订阅时会立即回调当前状态，回调里又要 setConvs 更新进度；
   * 若依赖 convs，就会形成 effect → 回调 → setConvs → convs 变 → effect 重跑
   * 的无限循环，把主线程占满，页面表现为「锁死」。
   * 必须用 resumeJobByNo（不是 watchJob）：任务若在切走期间完成，会从 tracked
   * 删除，watchJob 找不到任务就永远不回调，消息会卡在 running。
   */
  const pendingSubs = (convs ?? []).flatMap((c) =>
    c.msgs
      .filter((m) => m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error)
      .map((m) => ({ convId: c.id, msgId: m.id, jobNo: m.jobNo as string })),
  )
  const pendingKey = pendingSubs.map((p) => p.jobNo).join('|')
  const settledRef = React.useRef<Set<string>>(new Set())

  React.useEffect(() => {
    initJobs()
    const unsubs = pendingSubs.map(({ convId, msgId, jobNo }) =>
      resumeJobByNo(jobNo, (job: TaskJob) => {
        if (job.status === 'success' || job.status === 'failed') {
          // 终态只处理一次，避免重复 reload / toast / 结果覆盖
          if (settledRef.current.has(jobNo)) return
          settledRef.current.add(jobNo)
          setConvs((prev) => {
            const next = prev.map((c) => {
              if (c.id !== convId) return c
              let changed = false
              const msgs = c.msgs.map((m) => {
                if (m.id !== msgId || m.master || m.single || m.error) return m
                changed = true
                if (job.status === 'failed') {
                  return { ...m, jobStatus: 'failed', error: job.error || '后台任务失败' }
                }
                const result = job.result ?? {}
                const isMaster = 'final_report' in result || 'sections' in result
                // 有 direct 就用它当气泡正文：直答已经带数字，后面再叠一整篇报告就啰嗦了
                const text = isMaster
                  ? (result.direct as string) ||
                    (result.final_report as string) ||
                    ((result.sections as { title: string; summary: string }[]) ?? [])
                      .map((s) => `## ${s.title}\n${s.summary}`).join('\n\n') ||
                    '本次运行没有返回成稿内容。'
                  : [result.summary as string,
                     ...((result.recommendations as string[]) ?? []).map((r) => `- ${r}`)]
                      .filter(Boolean).join('\n\n')
                return isMaster
                  ? { ...m, jobStatus: 'success', text, master: result as unknown as MasterResult, stages: job.progress }
                  : { ...m, jobStatus: 'success', text, single: result as unknown as AgentResult }
              })
              return changed ? { ...c, msgs } : c
            })
            return next.every((c, i) => c === prev[i]) ? prev : next
          })
          runs.reload()
          if (job.status === 'failed') toast.error('Agent 执行失败', job.error || '后台任务失败')
        } else {
          // 更新进度状态与阶段文案；状态和阶段数都没变则保持原引用，避免无谓重渲染
          setConvs((prev) => {
            const next = prev.map((c) => {
              if (c.id !== convId) return c
              let changed = false
              const msgs = c.msgs.map((m) => {
                if (m.id !== msgId) return m
                const stages = job.progress ?? m.stages
                const sameStatus = m.jobStatus === job.status
                const sameStages = (m.stages?.length ?? -1) === (stages?.length ?? -1)
                if (sameStatus && sameStages) return m
                changed = true
                return { ...m, jobStatus: job.status, stages }
              })
              return changed ? { ...c, msgs } : c
            })
            return next.every((c, i) => c === prev[i]) ? prev : next
          })
        }
      }),
    )
    return () => unsubs.forEach((fn) => fn())
    // 只在任务号集合变化时重订阅；进度/结果回填不改变依赖，故不会循环
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingKey])

  const send = async (override?: string) => {
    const q = (override ?? input).trim()
    if (!q || running) return

    let convId = activeId
    if (!active) {
      const conv: Conv = { id: uid(), title: q.slice(0, 20), at: Date.now(), msgs: [] }
      convId = conv.id
      setConvs((prev) => [conv, ...prev].slice(0, 8))
      setActiveId(conv.id)
    }

    const userMsg: Msg = { id: uid(), role: 'user', text: q, at: Date.now() }
    const pendingMsg: Msg = {
      id: uid(), role: 'assistant', text: '', at: Date.now(),
      jobStatus: 'queued',
      runMode: mode,
      runAgent: mode === 'master' ? undefined : agentName,
    }
    setConvs((prev) =>
      prev.map((c) => (c.id === convId
        ? { ...c, at: Date.now(), msgs: [...c.msgs, userMsg, pendingMsg] }
        : c)),
    )
    setInput('')

    try {
      /**
       * 带上会话上文：
       * - conversation_id 让后端把「那第二个呢」「换成 UK 站」接上一轮的参数与表格；
       * - history 只送最近 3 轮的问答摘要，够模型理解指代，又不会把请求撑大。
       */
      const prior = active?.msgs ?? []
      const history: { query: string; answer: string }[] = []
      for (let i = 0; i < prior.length - 1; i += 1) {
        const u = prior[i]
        const a = prior[i + 1]
        if (u.role === 'user' && a.role === 'assistant' && a.master) {
          history.push({ query: u.text, answer: (a.master.direct || a.master.final_report || '').slice(0, 300) })
        }
      }
      // 提交到后台 worker，立即拿到 job_no；真正的执行不阻塞 UI
      const jobNo = mode === 'master'
        ? await submitJob('master_agent', {
            query: q, conversation_id: convId, history: history.slice(-3),
          }, 'Master Agent')
        : await submitJob('specialist_agent', { agent: agentName, params: { query: q } }, agentName)
      setConvs((prev) => prev.map((c) => (c.id !== convId ? c : {
        ...c,
        msgs: c.msgs.map((m) => m.id === pendingMsg.id ? { ...m, jobNo } : m),
      })))
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setConvs((prev) => prev.map((c) => (c.id !== convId ? c : {
        ...c,
        msgs: c.msgs.map((m) => m.id === pendingMsg.id
          ? { ...m, error: msg, jobStatus: 'failed' } : m),
      })))
      toast.error('任务提交失败', msg)
    }
  }

  const newConv = () => {
    setActiveId('')
    setInput('')
  }

  const removeConv = (id: string) => {
    setConvs((prev) => prev.filter((c) => c.id !== id))
    if (id === activeId) setActiveId('')
  }

  /**
   * 两侧收纳的联动规则：按**实际可用宽度**判断，而不是写死视口阈值。
   * 主侧栏折叠后（72px）可用宽度会多出 196px，固定阈值会让「明明放得下」也被强制收起。
   * 底线是对话区 640px，低于这个值就自动收掉另一侧。
   */
  const layoutRef = React.useRef<HTMLDivElement>(null)
  const LEFT_W = 236
  const RAIL_W = 288
  const GAP = 12
  const MIN_CHAT_W = 640
  const available = () => layoutRef.current?.getBoundingClientRect().width ?? window.innerWidth

  const toggleLeft = () => {
    const next = !leftOpen
    setLeftOpen(next)
    if (next && railOpen && available() - LEFT_W - RAIL_W - GAP < MIN_CHAT_W) setRailOpen(false)
  }

  const toggleRail = () => {
    const next = !railOpen
    setRailOpen(next)
    if (next && leftOpen && available() - LEFT_W - RAIL_W - GAP < MIN_CHAT_W) setLeftOpen(false)
  }

  const agentMeta = (name: string) => (agents.data ?? []).find((a) => a.name === name)

  const clearAll = () => {
    if (!convs.length) return
    setConvs([])
    setActiveId('')
  }

  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success('已复制到剪贴板')
    } catch {
      toast.error('复制失败', '浏览器拒绝了剪贴板访问权限')
    }
  }

  /** 导出当前对话为 Markdown：Agent 的成稿本身就是结构化文本，落成文件便于贴进周报 */
  const exportConv = () => {
    if (!active || !active.msgs.length) return
    const head = `# ${active.title || 'AI 助手对话'}\n\n> 导出时间 ${new Date().toLocaleString('zh-CN')} · 数据来自本地 PostgreSQL\n`
    const body = active.msgs
      .filter((m) => m.text)
      .map((m) => (m.role === 'user' ? `## 提问\n\n${m.text}` : `## 回答\n\n${m.text}`))
      .join('\n\n---\n\n')
    const blob = new Blob([`${head}\n${body}`], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `助手对话-${(active.title || '对话').slice(0, 12)}-${new Date().toISOString().slice(0, 10)}.md`
    a.click()
    URL.revokeObjectURL(url)
  }

  /** 撤销后台任务：后端把状态置为 failed，这里同步把消息标记成「已取消」，
      避免订阅回调再把结果盖回来（见回调里 !m.error 的判断） */
  const cancelRun = async () => {
    const pend = (active?.msgs ?? []).filter(
      (m) => m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error,
    )
    if (!pend.length) return
    setCancelling(true)
    const settled = await Promise.allSettled(pend.map((m) => api.cancelTask(m.jobNo as string)))
    const ids = new Set(pend.map((m) => m.id))
    setConvs((prev) => prev.map((c) => (c.id !== activeId ? c : {
      ...c,
      msgs: c.msgs.map((m) => (ids.has(m.id)
        ? { ...m, error: '已取消执行（用户撤销）', jobStatus: 'cancelled' }
        : m)),
    })))
    const ok = settled.filter((r) => r.status === 'fulfilled' && r.value.ok).length
    setCancelling(false)
    if (ok) toast.success('已取消', `${ok} 个后台任务已撤销`)
    else toast.error('取消未生效', '任务可能已经结束，刷新后查看结果')
  }

  /** 重新生成：删掉这一问一答，再用同一个问题重跑 */
  const regenerate = (msg: Msg) => {
    if (!active || running) return
    const idx = active.msgs.findIndex((m) => m.id === msg.id)
    if (idx < 0) return
    const prevUser = [...active.msgs.slice(0, idx)].reverse().find((m) => m.role === 'user')
    if (!prevUser) return
    setConvs((prev) => prev.map((c) => (c.id !== activeId ? c : {
      ...c,
      msgs: c.msgs.filter((m) => m.id !== msg.id && m.id !== prevUser.id),
    })))
    const q = prevUser.text
    window.setTimeout(() => send(q), 0)
  }

  return (
    <>
      <PageHeader
        title="AI 助手"
        description="Master Agent 按意图路由到专业 Agent，汇总成稿；执行链与工具调用在右侧可展开"
        actions={
          <div className="flex items-center gap-2">
            <Segmented
              options={[
                { value: 'master', label: '智能路由 Master' },
                { value: 'single', label: '指定 Agent' },
              ]}
              value={mode}
              onChange={(v) => setMode(v as 'master' | 'single')}
            />
            {mode === 'single' && (
              <Select value={agentName} onChange={(e) => setAgentName(e.target.value)} className="h-8 w-[168px] text-xs">
                {(agents.data ?? []).map((a) => (
                  <option key={a.name} value={a.name}>
                    {a.display_name}
                  </option>
                ))}
              </Select>
            )}
            <Badge tone={health?.llm_available ? 'brand' : 'warning'} dot>
              {health?.llm_available ? `${health.llm.model} 已连接` : '大模型不可用'}
            </Badge>
          </div>
        }
      />

      {/* 骨架已锁死视口高度，这里只要 flex-1 就能精确填满剩余空间，
          不再用 calc(100vh-208px) 猜高度——字号一变那个常数就对不上了 */}
      {/* min-h 保底：窗口压得很矮时（笔记本半屏、浏览器下沿被任务栏吃掉），
          对话区会先被压到 0，输入框就可能被 overflow-hidden 裁掉。给一个地板高度，
          让 <main> 滚动，保证「提问输入框」永远可达 */}
      <div ref={layoutRef} className="flex min-h-[320px] flex-1 gap-3">
        {/* 左：会话列表（可收纳。收起后中间栏 flex-1 自动吃满腾出的宽度） */}
        {leftOpen && (
          <aside className="hidden min-h-0 w-[236px] shrink-0 flex-col gap-2 lg:flex">
            <Button
              variant="secondary"
              size="sm"
              className="w-full shrink-0"
              leftIcon={<MessageSquarePlus className="h-3.5 w-3.5" />}
              onClick={newConv}
            >
              新建对话
            </Button>
            {/* 列表高度随内容走，不用 flex-1 撑满：只有一两条对话时，
                整块空白边框比留白更扎眼；超出可视高度再内部滚动 */}
            {convs.length === 0 ? (
              <p className="px-1 text-2xs leading-5 text-ink-muted">
                还没有对话，提问后会自动建一条
              </p>
            ) : (
              <div className="card max-h-full min-h-0 shrink overflow-y-auto p-1.5">
                {convs.map((c) => (
                  <div
                    key={c.id}
                    className={cn(
                      'group flex cursor-pointer items-start gap-1 rounded-md px-2 py-1.5 transition-colors',
                      c.id === activeId ? 'bg-brand-soft' : 'hover:bg-[#f7f8fa]',
                    )}
                    onClick={() => setActiveId(c.id)}
                  >
                    <div className="min-w-0 flex-1">
                      <p
                        className={cn(
                          'truncate text-xs',
                          c.id === activeId ? 'font-medium text-brand-ink' : 'text-ink-soft',
                        )}
                      >
                        {c.title || '未命名对话'}
                      </p>
                      <p className="mt-0.5 text-2xs text-ink-muted">
                        {c.msgs.length} 条 · {relativeTime(new Date(c.at).toISOString())}
                      </p>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        removeConv(c.id)
                      }}
                      className="rounded p-0.5 text-ink-muted opacity-0 transition-opacity hover:text-danger group-hover:opacity-100"
                      aria-label="删除对话"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <div className="flex shrink-0 items-center justify-between gap-1 px-1">
              <span className="truncate text-2xs text-ink-muted">对话只存本浏览器</span>
              {convs.length > 0 && (
                <button
                  onClick={clearAll}
                  className="flex shrink-0 items-center gap-1 text-2xs text-ink-muted transition-colors hover:text-danger"
                >
                  <Trash2 className="h-3 w-3" /> 清空
                </button>
              )}
            </div>
          </aside>
        )}

        {/* 中：对话区 */}
        <section className="card flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {/* 常驻工具条：收纳开关、新建、导出都放这里。
              不挂在会话标题条上——那条只在有消息时出现，开关会跟着消失 */}
          <div className="flex shrink-0 items-center gap-1 border-b border-line px-2 py-1.5">
            <Hint content={leftOpen ? '收起会话列表' : '展开会话列表'} side="bottom">
              <button
                onClick={toggleLeft}
                className="hidden rounded p-1.5 text-ink-muted transition-colors hover:bg-[#f1f2f5] hover:text-ink lg:block"
                aria-label={leftOpen ? '收起会话列表' : '展开会话列表'}
              >
                {leftOpen ? (
                  <PanelLeftClose className="h-4 w-4" />
                ) : (
                  <PanelLeftOpen className="h-4 w-4" />
                )}
              </button>
            </Hint>
            {/* 左栏收起后新建对话的入口要跟着搬到工具条，否则只能靠提问被动建会话 */}
            {!leftOpen && (
              <Hint content="新建对话" side="bottom">
                <button
                  onClick={newConv}
                  className="hidden rounded p-1.5 text-ink-muted transition-colors hover:bg-[#f1f2f5] hover:text-ink lg:block"
                  aria-label="新建对话"
                >
                  <MessageSquarePlus className="h-4 w-4" />
                </button>
              </Hint>
            )}
            <p className="min-w-0 flex-1 truncate px-0.5 text-xs font-medium text-ink">
              {active ? active.title || '未命名对话' : '新对话'}
            </p>
            {active && active.msgs.length > 0 && (
              <>
                <span className="tnum shrink-0 text-2xs text-ink-muted">
                  {active.msgs.filter((m) => m.text).length} 条
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2"
                  leftIcon={<Download className="h-3 w-3" />}
                  onClick={exportConv}
                >
                  导出
                </Button>
              </>
            )}
            <Hint content={railOpen ? '收起执行面板' : '展开执行链与历史运行'} side="left">
              <button
                onClick={toggleRail}
                className={cn(
                  'hidden items-center gap-1 rounded transition-colors xl:flex',
                  railOpen
                    ? 'bg-[#f1f2f5] p-1.5 text-ink'
                    : 'p-1.5 text-ink-muted hover:bg-[#f1f2f5] hover:text-ink',
                )}
                aria-label={railOpen ? '收起执行面板' : '展开执行面板'}
              >
                {railOpen ? (
                  <PanelRightClose className="h-4 w-4" />
                ) : (
                  <>
                    <PanelRightOpen className="h-4 w-4" />
                    {/* 收起状态给文字标签：只留一个图标的话，没人知道执行链藏在这里 */}
                    <span className="text-2xs">执行面板</span>
                  </>
                )}
              </button>
            </Hint>
          </div>
          {/* worker 掉线时任务只会一直排队，之前页面毫无提示，用户会以为「AI 不理人」 */}
          {queue && queue.worker_count === 0 && (
            <div className="flex shrink-0 items-start gap-2 border-b border-[#f8e3c0] bg-warning-soft px-3 py-2 text-2xs text-warning">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <p className="min-w-0 flex-1 leading-4">
                任务队列里没有在线的 worker，提问只会一直排队、不会执行。在项目目录运行{' '}
                <span className="font-mono">start_worker.bat</span>（或{' '}
                <span className="font-mono">python scripts/run_worker.py</span>）后再试。
              </p>
              <button
                onClick={refresh}
                className="shrink-0 rounded border border-warning/40 px-1.5 py-0.5 transition-colors hover:bg-white/60"
              >
                重新检测
              </button>
            </div>
          )}
          <div ref={scrollRef} className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
            {!active || active.msgs.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center">
                <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 shadow-[0_4px_14px_rgba(79,70,229,.3)]">
                  <Sparkles className="h-5 w-5 text-white" />
                </div>
                <h3 className="text-sm font-semibold text-ink">问点什么，让 Agent 去查数据</h3>
                <p className="mt-1 max-w-xl text-center text-2xs leading-5 text-ink-muted">
                  所有结论都来自本地数据库的真实查询，Agent 会列证据与建议；大模型只负责组织语言，
                  不参与数字计算。
                </p>
                <div className="mt-5 grid w-full max-w-[680px] grid-cols-1 gap-2 sm:grid-cols-2">
                  {QUICK.map((q) => (
                    <button
                      key={q.title}
                      onClick={() => send(q.q)}
                      className="group rounded-lg border border-line bg-surface px-3 py-2.5 text-left transition-colors hover:border-brand/40 hover:bg-brand-soft/40"
                    >
                      <p className="flex items-center gap-1.5 text-xs font-medium text-ink">
                        <span>{q.icon}</span>
                        {q.title}
                        <ChevronRight className="ml-auto h-3 w-3 text-ink-muted transition-transform group-hover:translate-x-0.5" />
                      </p>
                      <p className="mt-0.5 line-clamp-2 text-2xs leading-4 text-ink-muted">{q.q}</p>
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              active.msgs.map((m) =>
                // 纯进行中占位消息由下方"运行中"气泡展示，不渲染空卡片
                (m.role === 'assistant' && m.jobNo && !m.master && !m.single && !m.error && !m.text)
                  ? null
                : m.role === 'user' ? (
                  <div key={m.id} className="flex justify-end gap-2">
                    <div className="max-w-[78%] rounded-lg rounded-tr-sm bg-brand px-3 py-2 text-xs leading-5 text-white">
                      {m.text}
                    </div>
                    <div className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#f1f2f5]">
                      <User className="h-3 w-3 text-ink-soft" />
                    </div>
                  </div>
                ) : (
                  <AssistantMessage
                    key={m.id}
                    msg={m}
                    agentLabel={(n) => AGENT_LABEL[n] ?? agentMeta(n)?.display_name ?? n}
                    onCopy={() => copyText(m.text)}
                    onRegenerate={
                      m.id === lastAssistant?.id && !running ? () => regenerate(m) : undefined
                    }
                  />
                ),
              )
            )}

            {running && (
              <div className="flex gap-2">
                <div className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-violet-600">
                  <Bot className="h-3.5 w-3.5 text-white" />
                </div>
                <div className="min-w-0 max-w-[78%] rounded-lg border border-line bg-surface px-3 py-2.5">
                  <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-ink">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-brand" />
                    <span className="min-w-0 truncate">
                      {/* 进度文案来自 worker 推送的真实阶段，不再写死「正在分派任务」 */}
                      {(lastPending?.stages ?? [])[(lastPending?.stages?.length ?? 0) - 1]?.label
                        ?? (lastPending?.jobStatus === 'queued'
                          ? '已提交，等待 worker 接单…'
                          : `${AGENT_LABEL[lastPending?.runAgent ?? ''] ?? 'Master Agent'} 正在执行…`)}
                    </span>
                    <span className="tnum text-2xs font-normal text-ink-muted">{elapsed}s</span>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="ml-auto h-7 px-2"
                      loading={cancelling}
                      leftIcon={<Square className="h-3 w-3" />}
                      onClick={cancelRun}
                    >
                      取消
                    </Button>
                  </p>
                  <ol className="mt-2 space-y-1">
                    {(lastPending?.stages ?? []).map((s) => (
                      <li key={s.seq} className="flex items-start gap-1.5 text-2xs text-ink-soft">
                        <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-success" />
                        <span className="min-w-0 flex-1">{s.label}</span>
                      </li>
                    ))}
                    <li className="flex items-center gap-1.5 text-2xs text-ink">
                      <Loader2 className="h-3 w-3 shrink-0 animate-spin text-brand" />
                      <span>
                        {lastPending?.jobStatus === 'queued'
                          ? '排队中'
                          : queue && queue.worker_count === 0
                            ? '没有在线 worker，任务不会执行'
                            : '继续处理中…'}
                      </span>
                    </li>
                  </ol>
                  <p className="mt-1.5 text-2xs text-ink-muted">
                    {queue && queue.worker_count === 0
                      ? '队列没有在线的 worker，这条任务不会被执行；启动 worker 后会继续'
                      : '已在后台执行，可切换页面或做其它操作；取消后不会写入结果'}
                  </p>
                </div>
              </div>
            )}
          </div>

          {/* 输入区：宽度完全由中间栏 flex-1 决定，收纳任一侧都会同步变宽 */}
          <div className="shrink-0 border-t border-line bg-surface px-3 py-2.5">
            {/* 有对话但没在跑时给追问入口：比空着更实用，也把这块高度用起来 */}
            {active && active.msgs.length > 0 && !running && (
              <div className="mb-2 flex flex-wrap items-center gap-1.5">
                <span className="text-2xs text-ink-muted">追问：</span>
                {FOLLOW_UPS.map((f) => (
                  <button
                    key={f}
                    onClick={() => send(f)}
                    className="rounded-full border border-line bg-surface px-2 py-0.5 text-2xs text-ink-soft transition-colors hover:border-brand/40 hover:bg-brand-soft hover:text-brand-ink"
                  >
                    {f}
                  </button>
                ))}
              </div>
            )}
            <div className="rounded-lg border border-line-strong focus-within:border-brand focus-within:ring-2 focus-within:ring-brand/15">
              <textarea
                ref={taRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  // 中文输入法选词时的 Enter 不能当发送，否则拼音还没上屏就发出去了
                  const composing = e.nativeEvent.isComposing || e.keyCode === 229
                  if (e.key === 'Enter' && !e.shiftKey && !composing) {
                    e.preventDefault()
                    send()
                  }
                }}
                rows={1}
                placeholder={
                  mode === 'master'
                    ? '描述你想了解的经营问题，例如：哪些商品在亏钱？库存该怎么补？'
                    : `向「${agentMeta(agentName)?.display_name ?? agentName}」提问…`
                }
                className="max-h-[200px] w-full resize-none bg-transparent px-3 py-2.5 text-xs leading-5 text-ink placeholder:text-ink-muted focus:outline-none"
              />
              <div className="flex items-center justify-between border-t border-line px-2.5 py-1.5">
                <span className="min-w-0 truncate text-2xs text-ink-muted">
                  Enter 发送 · Shift+Enter 换行 ·{' '}
                  {mode === 'master' ? '多 Agent 协同，约 1-2 分钟' : '单 Agent，约 20-60 秒'}
                  {input.trim() && <span className="ml-1.5 tnum">{input.trim().length} 字</span>}
                </span>
                <div className="flex shrink-0 items-center gap-1.5">
                  {running ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      loading={cancelling}
                      leftIcon={<Square className="h-3 w-3" />}
                      onClick={cancelRun}
                    >
                      停止
                    </Button>
                  ) : null}
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!input.trim() || running}
                    rightIcon={<ArrowUp className="h-3 w-3" />}
                    onClick={() => send()}
                  >
                    发送
                  </Button>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 右：执行状态（可收纳） */}
        {railOpen && (
          <aside className="hidden min-h-0 w-[288px] shrink-0 flex-col gap-3 overflow-y-auto xl:flex">
            <ExecutionPanel
              master={lastAssistant?.master}
              single={lastAssistant?.single}
              agentMeta={(n) => agentMeta(n)}
              label={(n) => AGENT_LABEL[n] ?? agentMeta(n)?.display_name ?? n}
            />

            <div className="card flex min-h-[120px] flex-1 flex-col p-3">
              <div className="mb-2 flex shrink-0 items-center justify-between">
                <p className="flex items-center gap-1.5 text-xs font-semibold text-ink">
                  <Clock className="h-3.5 w-3.5 text-ink-muted" /> 历史运行
                </p>
                <button onClick={runs.reload} className="text-2xs text-brand hover:text-brand-hover">
                  刷新
                </button>
              </div>
              {(runs.data ?? []).length === 0 ? (
                <p className="text-center text-2xs text-ink-muted">暂无运行记录</p>
              ) : (
                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto">
                  {(runs.data ?? []).slice(0, 6).map((r) => (
                    <div key={r.run_no} className="rounded-md bg-surface-muted px-2 py-1.5">
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate text-2xs font-medium text-ink">
                          {AGENT_LABEL[r.agent] ?? r.agent}
                        </span>
                        <span
                          className={cn(
                            'shrink-0 text-2xs',
                            r.status === 'success' ? 'text-success' : 'text-danger',
                          )}
                        >
                          {r.status === 'success' ? '成功' : '失败'}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-2xs text-ink-muted">
                        {duration(r.duration_ms)} · {relativeTime(r.created_at)}
                      </p>
                      {toolSummary(r.tools) && (
                        <p className="mt-0.5 truncate font-mono text-2xs text-ink-muted" title={toolSummary(r.tools)}>
                          {toolSummary(r.tools)}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
            <p className="shrink-0 px-1 text-2xs text-ink-muted">
              数据：/api/agents · 本地 PostgreSQL
            </p>
          </aside>
        )}
      </div>
    </>
  )
}

/* ------------------------------------------------------------------ 助手消息 */
/**
 * 结构化答案块：问清单直接给表，问数字直接给关键指标。
 * 这些行来自后端 Agent 查到的明细，不是模型写的，所以不再被「结论 + 行动项」覆盖掉。
 */
function AnswerBlock({ answer }: { answer: MasterAnswer }) {
  const hasTable = answer.kind === 'table' && (answer.rows?.length ?? 0) > 0
  return (
    <div>
      {answer.title && (
        <p className="mb-1.5 text-2xs font-medium text-ink-soft">{answer.title}</p>
      )}
      {hasTable && (
        <div className="max-h-[420px] overflow-auto rounded-md border border-line">
          <table className="w-full border-collapse text-2xs">
            <thead className="sticky top-0 bg-[#f4f6fa]">
              <tr className="text-left text-ink-soft">
                {(answer.columns ?? []).map((c, i) => (
                  <th key={i} className="whitespace-nowrap px-2 py-1.5 font-medium">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(answer.rows ?? []).map((row, ri) => (
                <tr key={ri} className="border-t border-line">
                  {row.map((cell, ci) => (
                    <td
                      key={ci}
                      className={cn(
                        'tnum whitespace-nowrap px-2 py-1.5',
                        ci === 0 ? 'font-medium text-ink' : 'text-ink-soft',
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(answer.facts?.length ?? 0) > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {answer.facts!.map((f, i) => (
            <span key={i} className="rounded bg-surface-muted px-1.5 py-0.5 text-2xs text-ink-muted">
              {f}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

function AssistantMessage({
  msg,
  agentLabel,
  onCopy,
  onRegenerate,
}: {
  msg: Msg
  agentLabel: (n: string) => string
  onCopy?: () => void
  onRegenerate?: () => void
}) {
  const [openSections, setOpenSections] = React.useState(false)

  if (msg.error) {
    // 用户主动取消不是失败，红色报错样式会让人以为系统出问题
    const cancelled = msg.jobStatus === 'cancelled'
    return (
      <div className="flex gap-2">
        <div
          className={cn(
            'mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full',
            cancelled ? 'bg-surface-muted' : 'bg-danger-soft',
          )}
        >
          {cancelled ? (
            <Square className="h-3 w-3 text-ink-muted" />
          ) : (
            <AlertCircle className="h-3.5 w-3.5 text-danger" />
          )}
        </div>
        <div
          className={cn(
            'rounded-lg border px-3 py-2.5',
            cancelled ? 'border-line bg-surface-muted' : 'border-[#f7d4d4] bg-danger-soft',
          )}
        >
          <p className={cn('text-xs font-semibold', cancelled ? 'text-ink-soft' : 'text-danger')}>
            {cancelled ? '已取消' : '执行失败'}
          </p>
          <p
            className={cn(
              'mt-1 max-w-lg break-words text-2xs leading-5',
              cancelled ? 'text-ink-muted' : 'text-danger',
            )}
          >
            {cancelled ? '这次运行已被撤销，没有写入任何结果。' : msg.error}
          </p>
        </div>
      </div>
    )
  }

  const master = msg.master
  const single = msg.single

  return (
    <div className="flex gap-2">
      <div className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-violet-600">
        <Bot className="h-3.5 w-3.5 text-white" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
          {master && (
            <>
              <Badge tone="brand">意图 · {master.intent}</Badge>
              {master.agents_used?.map((a) => (
                <Badge key={a} tone="neutral">
                  {agentLabel(a)}
                </Badge>
              ))}
              <Badge tone={master.llm_used ? 'success' : 'warning'}>
                {master.llm_used ? 'LLM 成稿' : '确定性计算'}
              </Badge>
              <span className="text-2xs text-ink-muted">{duration(master.duration_ms)}</span>
            </>
          )}
          {single && (
            <>
              <Badge tone="brand">{agentLabel(single.agent)}</Badge>
              <Badge tone={single.status === 'success' ? 'success' : 'danger'}>
                {single.status === 'success' ? '成功' : '失败'}
              </Badge>
              <Badge tone={single.llm_used ? 'success' : 'warning'}>
                {single.llm_used ? 'LLM 成稿' : '确定性计算'}
              </Badge>
              <span className="text-2xs text-ink-muted">{duration(single.duration_ms)}</span>
            </>
          )}
        </div>

        <div className="rounded-lg border border-line bg-surface px-3.5 py-3">
          {/* 清单型答案的正文就是表标题，再渲染一遍 Markdown 会重复 */}
          {master?.answer?.kind === 'table' ? (
            <>
              <AnswerBlock answer={master.answer} />
              {(master.actions?.length ?? 0) > 0 && (
                <div className="mt-2.5 border-t border-line pt-2">
                  <p className="text-2xs font-medium text-ink-muted">建议</p>
                  <ul className="mt-1 space-y-0.5">
                    {master.actions?.map((a) => (
                      <li key={a} className="text-2xs leading-5 text-ink-soft">· {a}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          ) : master?.direct ? (
            /* 结构由后端组装：一句直答 → 依据 → 建议，不再是一整篇「结论+行动项」模板 */
            <>
              <p className="text-xs leading-6 text-ink">{master.direct}</p>
              {master.period && (
                <span className="mt-1.5 inline-block rounded bg-surface-muted px-1.5 py-0.5 text-2xs text-ink-muted">
                  数据区间 {master.period}
                </span>
              )}
              {(master.basis?.length ?? 0) > 0 && (
                <div className="mt-2.5 border-t border-line pt-2">
                  <p className="text-2xs font-medium text-ink-muted">依据</p>
                  <ul className="mt-1 space-y-0.5">
                    {master.basis?.slice(0, 5).map((b) => (
                      <li key={b} className="text-2xs leading-5 text-ink-soft">· {b}</li>
                    ))}
                  </ul>
                </div>
              )}
              {(master.actions?.length ?? 0) > 0 && (
                <div className="mt-2 border-t border-line pt-2">
                  <p className="text-2xs font-medium text-ink-muted">建议</p>
                  <ul className="mt-1 space-y-0.5">
                    {master.actions?.map((a) => (
                      <li key={a} className="text-2xs leading-5 text-ink-soft">· {a}</li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          ) : (
            <>
              <Markdown text={msg.text} />
              {master?.answer && <div className="mt-2"><AnswerBlock answer={master.answer} /></div>}
            </>
          )}

          {/* 多 Agent：每个分节可展开，保留证据链 */}
          {master && master.sections?.length > 0 && (
            <div className="mt-3 border-t border-line pt-2">
              <button
                onClick={() => setOpenSections((v) => !v)}
                className="flex items-center gap-1 text-2xs font-medium text-brand hover:text-brand-hover"
              >
                <ChevronRight className={cn('h-3 w-3 transition-transform', openSections && 'rotate-90')} />
                {openSections ? '收起' : '展开'}各 Agent 的证据与建议（{master.sections.length} 个）
              </button>
              {openSections && (
                <div className="mt-2 space-y-2">
                  {master.sections.map((s) => (
                    <div key={s.agent} className="rounded-md bg-surface-muted px-2.5 py-2">
                      <div className="flex items-center justify-between">
                        <p className="text-2xs font-semibold text-ink">
                          {s.title || agentLabel(s.agent)}
                        </p>
                        <span className="text-2xs text-ink-muted">
                          {s.status === 'failed' ? '失败' : '成功'} · {duration(s.duration_ms)}
                        </span>
                      </div>
                      {s.summary && <p className="mt-1 text-2xs leading-5 text-ink-soft">{s.summary}</p>}
                      {s.evidence?.length > 0 && (
                        <ul className="mt-1 space-y-0.5">
                          {s.evidence.map((e, i) => (
                            <li key={i} className="text-2xs leading-4 text-ink-muted">
                              · {e}
                            </li>
                          ))}
                        </ul>
                      )}
                      {s.recommendations?.length > 0 && (
                        <ul className="mt-1 space-y-0.5">
                          {s.recommendations.map((r, i) => (
                            <li key={i} className="text-2xs leading-4 text-brand-ink">
                              → {r}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {single && single.evidence?.length > 0 && (
            <div className="mt-2 border-t border-line pt-2">
              <p className="text-2xs font-medium text-ink">证据</p>
              <ul className="mt-1 space-y-0.5">
                {single.evidence.map((e, i) => (
                  <li key={i} className="text-2xs leading-4 text-ink-muted">
                    · {e}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* 消息级操作：成稿要能直接拿去用（复制进周报）或重跑一遍看稳定性 */}
          {(onCopy || onRegenerate) && (
            <div className="mt-2 flex items-center gap-3 border-t border-line pt-2 text-2xs">
              {onCopy && (
                <button
                  onClick={onCopy}
                  className="flex items-center gap-1 text-ink-muted transition-colors hover:text-brand"
                >
                  <Copy className="h-3 w-3" /> 复制全文
                </button>
              )}
              {onRegenerate && (
                <button
                  onClick={onRegenerate}
                  className="flex items-center gap-1 text-ink-muted transition-colors hover:text-brand"
                >
                  <RotateCcw className="h-3 w-3" /> 重新生成
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ 右侧执行面板 */
function ExecutionPanel({
  master,
  single,
  agentMeta,
  label,
}: {
  master?: MasterResult
  single?: AgentResult
  agentMeta: (n: string) => AgentInfo | undefined
  label: (n: string) => string
}) {
  const toolCalls: ToolCallRecord[] = single?.tool_calls ?? []

  return (
    <>
      <div className="card p-3">
        <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink">
          <Zap className="h-3.5 w-3.5 text-ink-muted" /> 运行信息
        </p>
        {!master && !single ? (
          <p className="text-2xs leading-5 text-ink-muted">
            发出问题后这里显示意图、参与的 Agent 与耗时。
          </p>
        ) : (
          <div className="space-y-1.5 text-2xs">
            {master && (
              <>
                <Row k="意图" v={label(master.intent)} />
                <Row k="参与 Agent" v={`${master.agents_used?.length ?? 0} 个`} />
                <Row k="总耗时" v={duration(master.duration_ms)} />
                <Row k="成稿方式" v={master.llm_used ? 'Qwen 生成' : '模板拼装'} />
                {master.failed && Object.keys(master.failed).length > 0 && (
                  <Row k="失败分节" v={`${Object.keys(master.failed).length} 个`} danger />
                )}
              </>
            )}
            {single && (
              <>
                <Row k="Agent" v={label(single.agent)} />
                <Row k="状态" v={single.status === 'success' ? '成功' : '失败'} danger={single.status !== 'success'} />
                <Row k="耗时" v={duration(single.duration_ms)} />
                <Row k="工具调用" v={`${toolCalls.length} 次`} />
                <Row k="成稿方式" v={single.llm_used ? 'Qwen 生成' : '模板拼装'} />
              </>
            )}
          </div>
        )}
      </div>

      <div className="card p-3">
        <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-ink">
          <Bot className="h-3.5 w-3.5 text-ink-muted" /> Agent 执行链
        </p>
        {master?.sections?.length ? (
          <div className="space-y-2">
            {master.sections.map((s, i) => (
              <div key={s.agent} className="relative pl-4">
                <span className="absolute left-0 top-1 flex h-3 w-3 items-center justify-center rounded-full bg-brand text-[8px] font-bold text-white">
                  {i + 1}
                </span>
                {i < master.sections.length - 1 && (
                  <span className="absolute left-[5px] top-4 h-[calc(100%-4px)] w-px bg-line" />
                )}
                <div className="flex items-center justify-between gap-1">
                  <span className="truncate text-2xs font-medium text-ink">{label(s.agent)}</span>
                  {s.status === 'failed' ? (
                    <XCircle className="h-3 w-3 shrink-0 text-danger" />
                  ) : (
                    <CheckCircle2 className="h-3 w-3 shrink-0 text-success" />
                  )}
                </div>
                <p className="text-2xs text-ink-muted">{duration(s.duration_ms)}</p>
                {agentMeta(s.agent)?.tools?.length ? (
                  <p className="mt-0.5 truncate font-mono text-2xs text-ink-muted" title={agentMeta(s.agent)?.tools.join(' · ')}>
                    {agentMeta(s.agent)?.tools.slice(0, 2).join(' · ')}
                    {(agentMeta(s.agent)?.tools.length ?? 0) > 2 ? ' …' : ''}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        ) : single ? (
          <div className="space-y-1.5">
            <p className="text-2xs font-medium text-ink">{label(single.agent)}</p>
            <p className="text-2xs leading-4 text-ink-muted">
              可用工具：{agentMeta(single.agent)?.tools?.join(' · ') || '—'}
            </p>
          </div>
        ) : (
          <p className="text-2xs text-ink-muted">等待运行…</p>
        )}

        {/* 工具调用并入本卡：空态只占一行，不再单独占一张带边框的空卡片 */}
        <div className="mt-2.5 border-t border-line pt-2">
          <p className="mb-1.5 flex items-center gap-1.5 text-2xs font-semibold text-ink-soft">
            <Wrench className="h-3 w-3 text-ink-muted" /> 工具调用
            {toolCalls.length > 0 && <Badge tone="neutral">{toolCalls.length}</Badge>}
          </p>
          {toolCalls.length === 0 ? (
            <Hint content="Master 模式下每个专业 Agent 内部会自行调用工具，明细写在各分节的 evidence 里；指定 Agent 模式会记录每次调用的耗时与结果">
              <p className="cursor-help text-2xs leading-5 text-ink-muted">
                Master 模式不记录逐次调用，切「指定 Agent」可看明细。
              </p>
            </Hint>
          ) : (
            <div className="max-h-[200px] space-y-1.5 overflow-y-auto">
              {toolCalls.map((t, i) => (
                <div key={i} className="rounded-md bg-surface-muted px-2 py-1.5">
                  <div className="flex items-center justify-between gap-1">
                    <span className="truncate font-mono text-2xs text-ink">{t.tool ?? t.name ?? 'tool'}</span>
                    <span className={cn('shrink-0 text-2xs', t.ok === false ? 'text-danger' : 'text-success')}>
                      {t.ok === false ? '失败' : '成功'}
                    </span>
                  </div>
                  <p className="mt-0.5 text-2xs text-ink-muted">{duration(t.duration_ms)}</p>
                  {t.error && <p className="mt-0.5 truncate text-2xs text-danger">{t.error}</p>}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </>
  )
}

function Row({ k, v, danger }: { k: string; v: React.ReactNode; danger?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-ink-muted">{k}</span>
      <span className={cn('truncate font-medium', danger ? 'text-danger' : 'text-ink')}>{v}</span>
    </div>
  )
}

/** /api/agents/runs 的 tools 有时是 `{}`、有时是报错体，直接渲染成一串 JSON 看不出信息 */
function toolSummary(raw?: string | null): string {
  const text = (raw ?? '').trim()
  if (!text || text === '{}' || text === '[]') return ''
  try {
    const value = JSON.parse(text) as unknown
    if (Array.isArray(value)) {
      return value
        .map((i) => (typeof i === 'string' ? i : ((i as Record<string, unknown>)?.tool ??
          (i as Record<string, unknown>)?.name ?? '')))
        .filter(Boolean)
        .join(' · ')
    }
    if (value && typeof value === 'object') {
      const keys = Object.keys(value as Record<string, unknown>)
      return keys.length ? keys.slice(0, 3).join(' · ') : ''
    }
  } catch {
    // 不是 JSON 就原样显示
  }
  return text
}
