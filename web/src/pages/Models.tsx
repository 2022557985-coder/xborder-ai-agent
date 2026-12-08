import * as React from 'react'
import {
  AlertTriangle, CheckCircle2, KeyRound, Layers, RefreshCw, Server, Sparkles, XCircle, Zap,
} from 'lucide-react'
import type { AgentResult } from '@/lib/api/types'
import { useAgentJob } from '@/lib/useAgentJob'
import { usePersistentState } from '@/lib/hooks'
import { useApp } from '@/lib/app-context'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Progress } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { duration, relativeTime } from '@/lib/format'
import { cn } from '@/lib/utils'

interface ChannelStep {
  id: string
  title: string
  env: string[]
  desc: string
  /** 与后端 llm_endpoint 返回的 channel 值对应 */
  channel: string
}

const CHAIN: ChannelStep[] = [
  {
    id: 'custom',
    title: '显式覆盖',
    env: ['XBORDER_LLM_BASE_URL', 'XBORDER_LLM_API_KEY'],
    desc: '两个变量同时存在时优先使用，可直接指向任何 OpenAI 兼容端点',
    channel: 'custom',
  },
  {
    id: 'dashscope',
    title: 'Qwen 官方 DashScope',
    env: ['DASHSCOPE_API_KEY', 'DASHSCOPE_BASE_URL', 'DASHSCOPE_MODEL'],
    desc: 'provider=qwen 且配置了 DashScope Key 时走官方通道（OpenAI 兼容模式）',
    channel: 'dashscope',
  },
  {
    id: 'relay',
    title: 'Qwen 中转通道',
    env: ['VIRTAICLOUD_API_KEY', 'VIRTAICLOUD_BASE_URL', 'VIRTAICLOUD_MODEL'],
    desc: '没有 DashScope Key 但存在中转 Key 时，回退到 virtaicloud 的 OpenAI 兼容中转',
    channel: 'qwen-relay',
  },
  {
    id: 'degrade',
    title: '降级：确定性模板',
    env: [],
    desc: '没有任何可用 Key，或 XBORDER_LLM_DISABLED=1 时，Agent 输出规则结论并在界面标注「模板生成」',
    channel: '',
  },
]

function maskUrl(u: string) {
  if (!u) return '—'
  return u.replace(/\/\/([^:/@]+):([^@]+)@/, '//$1:****@')
}

export default function Models() {
  const toast = useToast()
  const app = useApp()
  const { run: runAgentJob, running: verifying } = useAgentJob('models', (res, err, meta) => {
    if (!res) {
      toast.error('验证失败', err || '后台任务失败')
      return
    }
    setVerifyResult(res)
    // 缓存回填时保留上次的真实验证时间，不假装刚刚验证过
    if (!meta?.cached) setVerifiedAt(new Date().toISOString())
    // 缓存回填的旧结果不再重复提示
    if (meta?.cached) return
    if (res.llm_used) {
      toast.success('模型通道可用', `本次调用由大模型成文，耗时 ${duration(res.duration_ms)}`)
    } else {
      toast.warning('通道未生效', '本次调用走的是规则回退，请检查 Key 与网络')
    }
  })
  const [verifyResult, setVerifyResult] = React.useState<AgentResult | null>(null)
  const [verifiedAt, setVerifiedAt] = usePersistentState('models:verified-at', '')

  const health = app.health
  const llm = health?.llm
  const activeChannel = llm?.channel ?? ''
  const activeStep = CHAIN.find((c) => c.channel && c.channel === activeChannel)

  function verify() {
    // 用一次真实的小样本 Agent 调用来验证通道，而不是只看配置
    runAgentJob('marketing', { limit: 3 })
  }

  return (
    <>
      <PageHeader
        title="模型配置"
        description="大模型通道由后端在启动时按固定优先级解析，前端只读取并展示结果，不改写任何配置。验证按钮会真实调用一次 Agent，用返回里的 llm_used 判断通道是否真的生效。"
        meta={
          <>
            <Badge tone="neutral">/api/health</Badge>
            <span className="text-2xs text-ink-muted">
              配置来源：config/settings.py · llm_endpoint
            </span>
          </>
        }
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={app.refresh} loading={app.loading}>
              <RefreshCw className="h-3.5 w-3.5" />
              刷新运行时
            </Button>
            <Button size="sm" onClick={verify} loading={verifying}>
              <Zap className="h-3.5 w-3.5" />
              验证通道
            </Button>
          </>
        }
      />

      <div className="space-y-4">
        <StatStrip
          items={[
            { label: '提供方', value: llm?.provider ?? '—' },
            { label: '生效通道', value: llm?.channel ?? '—' },
            { label: '模型', value: llm?.model ?? '—' },
            {
              label: 'API Key',
              value: llm ? (llm.api_key_set ? '已配置' : '未配置') : '—',
              tone: llm?.api_key_set ? 'positive' : 'negative',
            },
            {
              label: '可用性',
              value: health ? (health.llm_available ? '可用' : '不可用') : '—',
              tone: health?.llm_available ? 'positive' : 'negative',
            },
            {
              label: '上次验证',
              value: verifiedAt ? relativeTime(verifiedAt) : '未验证',
            },
          ]}
        />

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
          <Section
            title="当前生效配置"
            description="原样展示后端返回的端点信息，Key 不落前端"
            className="xl:col-span-2"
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
                  { k: 'provider', label: '提供方', v: llm?.provider ?? '—' },
                  { k: 'channel', label: '通道标识', v: llm?.channel ?? '—' },
                  { k: 'model', label: '模型名', v: llm?.model ?? '—' },
                  { k: 'base_url', label: '端点地址', v: maskUrl(llm?.base_url ?? '') },
                  { k: 'api_key_set', label: 'Key 状态', v: llm?.api_key_set ? '已注入（值不回显）' : '未注入' },
                ].map((row) => (
                  <div
                    key={row.k}
                    className="flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-line px-3 py-2"
                  >
                    <span className="text-2xs text-ink-muted">{row.label}</span>
                    <span className="break-all font-mono text-xs text-ink">{row.v}</span>
                  </div>
                ))}
                <div
                  className={cn(
                    'flex items-start gap-2 rounded-lg px-3 py-2',
                    llm?.api_key_set ? 'bg-[#fafbfc]' : 'bg-warning-soft',
                  )}
                >
                  <AlertTriangle
                    className={cn('mt-0.5 h-3.5 w-3.5 shrink-0', llm?.api_key_set ? 'text-ink-muted' : 'text-warning')}
                  />
                  <p className="text-2xs leading-5 text-ink-soft">{llm?.note || '后端未返回通道说明'}</p>
                </div>
              </div>
            )}
          </Section>

          <Section title="验证结果" description="最近一次真实调用">
            {!verifyResult ? (
              <EmptyState
                compact
                title="还没有验证过"
                description="点右上角「验证通道」，会用 3 个广告活动跑一次营销 Agent，观察是否由大模型成文"
              />
            ) : (
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  {verifyResult.llm_used ? (
                    <CheckCircle2 className="h-4 w-4 text-success" />
                  ) : (
                    <XCircle className="h-4 w-4 text-warning" />
                  )}
                  <p className="text-sm font-semibold text-ink">
                    {verifyResult.llm_used ? '大模型成文' : '规则回退'}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <Chip>{verifyResult.agent}</Chip>
                  <Chip>{duration(verifyResult.duration_ms)}</Chip>
                  <Chip>{verifyResult.tool_calls.length} 次工具调用</Chip>
                </div>
                <p className="line-clamp-6 rounded-lg bg-[#fafbfc] p-2.5 text-2xs leading-5 text-ink-soft">
                  {verifyResult.summary || '（无结论文本）'}
                </p>
                <p className="text-2xs text-ink-muted">
                  验证只读取广告数据，不改配置；判定依据是后端返回的 llm_used 字段，不是前端猜测。
                </p>
              </div>
            )}
          </Section>
        </div>

        <Section
          title="通道解析优先级"
          description="后端按顺序匹配，命中即停；下面的「当前」标记来自 /api/health 返回的 channel"
        >
          <ol className="space-y-2">
            {CHAIN.map((step, i) => {
              const active = !!activeStep && activeStep.id === step.id
              const isDegrade = step.id === 'degrade'
              const degradeActive = isDegrade && !health?.llm_available
              return (
                <li
                  key={step.id}
                  className={cn(
                    'rounded-lg border p-3 transition-colors',
                    active || degradeActive ? 'border-brand bg-brand-soft/40' : 'border-line',
                  )}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={cn(
                        'tnum flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-2xs font-semibold',
                        active || degradeActive ? 'bg-brand text-white' : 'bg-[#f1f2f5] text-ink-muted',
                      )}
                    >
                      {isDegrade ? '–' : i + 1}
                    </span>
                    <p className="text-xs font-semibold text-ink">{step.title}</p>
                    {(active || degradeActive) && <Badge tone="brand" dot>当前生效</Badge>}
                    {step.env.length > 0 && <Chip>{step.channel}</Chip>}
                  </div>
                  <p className="mt-1.5 pl-7 text-2xs leading-5 text-ink-muted">{step.desc}</p>
                  {step.env.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1 pl-7">
                      {step.env.map((e) => (
                        <code key={e} className="rounded bg-[#f4f5f7] px-1.5 py-0.5 font-mono text-2xs text-ink-soft">
                          {e}
                        </code>
                      ))}
                    </div>
                  )}
                </li>
              )
            })}
          </ol>
        </Section>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Section title="相关环境变量" description="变量名与作用，是否已设置由后端统一判断">
            <div className="space-y-1.5">
              {[
                { k: 'XBORDER_LLM_PROVIDER', d: '提供方，默认 qwen；也支持 deepseek / openai' },
                { k: 'XBORDER_LLM_BASE_URL', d: '自定义端点（需同时设置 API Key 才生效）' },
                { k: 'XBORDER_LLM_API_KEY', d: '自定义端点 Key，优先级最高' },
                { k: 'XBORDER_LLM_MODEL', d: '覆盖模型名' },
                { k: 'XBORDER_LLM_DISABLED', d: '置 1 强制禁用大模型，Agent 全走模板' },
                { k: 'XBORDER_LLM_TIMEOUT', d: '单次调用超时秒数，默认 120' },
              ].map((r) => (
                <div key={r.k} className="flex flex-wrap items-baseline justify-between gap-2 rounded-md bg-[#fafbfc] px-2.5 py-1.5">
                  <code className="font-mono text-2xs font-semibold text-ink">{r.k}</code>
                  <span className="text-2xs text-ink-muted">{r.d}</span>
                </div>
              ))}
            </div>
          </Section>

          <Section title="为什么需要降级" description="模型不可用时系统仍要能跑通业务">
            <div className="space-y-2 text-xs leading-5 text-ink-soft">
              <p>
                所有 Agent 都是「工具取数 → 规则计算 → 模型成文」三段式。模型只负责把已经算好的事实写成话术，
                不参与数字计算，所以模型挂掉时业务结论仍然正确，只是措辞变成模板。
              </p>
              <p>
                降级时接口会返回 <code className="rounded bg-[#f1f2f5] px-1 font-mono text-2xs">llm_used: false</code>
                ，界面上对应的卡片会显示「规则回退 / 模板生成」，不会伪装成大模型输出。
              </p>
              <div className="mt-2 flex items-center gap-2 rounded-lg bg-[#fafbfc] px-3 py-2">
                <Server className="h-3.5 w-3.5 shrink-0 text-brand" />
                <p className="text-2xs leading-4 text-ink-muted">
                  模型调用统一走后端 LLM 客户端，超时与重试都在服务端控制，前端不直接持有 Key。
                </p>
              </div>
            </div>
          </Section>
        </div>

        <Section title="模型使用分布" description="本系统里模型只做生成，不做判别">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {[
              {
                icon: <Sparkles className="h-3.5 w-3.5 text-brand" />,
                title: '生成类（用模型）',
                items: ['Agent 结论措辞', 'Listing 标题与五点', '多语言本地化', '经营建议话术'],
                tone: 'brand' as const,
              },
              {
                icon: <Layers className="h-3.5 w-3.5 text-info" />,
                title: '计算类（不用模型）',
                items: ['单件经济与保本价', '选品评分权重', '库存可售天数', '对账勾稽校验'],
                tone: 'info' as const,
              },
              {
                icon: <KeyRound className="h-3.5 w-3.5 text-warning" />,
                title: '前置条件',
                items: ['Key 有效且网络可达', '超时内完成（默认 120s）', '输出需为可解析 JSON', '解析失败自动回退'],
                tone: 'warning' as const,
              },
            ].map((c) => (
              <div key={c.title} className="rounded-lg border border-line p-3">
                <div className="flex items-center gap-2">
                  {c.icon}
                  <p className="text-xs font-semibold text-ink">{c.title}</p>
                </div>
                <ul className="mt-2 space-y-1">
                  {c.items.map((it) => (
                    <li key={it} className="text-2xs leading-4 text-ink-muted">
                      · {it}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          {llm && (
            <div className="mt-3 flex items-center gap-2">
              <span className="text-2xs text-ink-muted">通道健康度</span>
              <Progress
                value={llm.api_key_set && health?.llm_available ? 100 : llm.api_key_set ? 60 : 0}
                tone={llm.api_key_set && health?.llm_available ? 'success' : 'warning'}
                height={5}
                className="max-w-[200px]"
              />
              <Hint content="完全可用需要：Key 已注入 + 通道可解析 + 最近一次调用成功">
                <span className="text-2xs text-ink-muted">
                  {llm.api_key_set && health?.llm_available ? '配置完整' : llm.api_key_set ? '已配置，待验证' : '缺少 Key'}
                </span>
              </Hint>
            </div>
          )}
        </Section>
      </div>
    </>
  )
}
