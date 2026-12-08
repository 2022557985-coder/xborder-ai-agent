import * as React from 'react'
import {
  CheckCircle2, Clipboard, ExternalLink, Play, RefreshCw, ShieldCheck, XCircle,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '@/lib/api/endpoints'
import type { ReconCheck, ReconReport, StressScenario } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Segmented, Tabs } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { money, num, dateTime } from '@/lib/format'
import { cn } from '@/lib/utils'

type Tab = 'recon' | 'stress'

const SEV_TONE = (s: string) => (s === '高' ? 'danger' : s === '中' ? 'warning' : 'info')
const SEV_RANK = (s: string) => (s === '高' ? 0 : s === '中' ? 1 : 2)

/** 把 detail 里的一行（对象或字符串）压成可渲染文本，未知字段原样输出 */
function cellText(v: unknown): string {
  if (v == null) return '—'
  if (typeof v === 'number') return Number.isInteger(v) ? num(v) : v.toFixed(2)
  if (typeof v === 'boolean') return v ? '是' : '否'
  if (typeof v === 'string') return v
  if (Array.isArray(v)) return v.map((x) => cellText(x)).join(', ')
  return JSON.stringify(v)
}

/** 未收录的字段名直接美化：去掉单位后缀、下划线转空格，避免界面出现裸的 snake_case */
function labelOf(key: string): string {
  if (KEY_LABEL[key]) return KEY_LABEL[key]
  const m = key.match(/^(.*)_(usd|pct|days|g)$/)
  if (m) {
    const unit = m[2] === 'usd' ? '($)' : m[2] === 'pct' ? '(%)' : m[2] === 'days' ? '(天)' : '(g)'
    return `${m[1].replace(/_/g, ' ')} ${unit}`
  }
  return key.replace(/_/g, ' ')
}

/** 按字段后缀决定数值格式，未识别的后缀按原值输出 */
function fmtValue(key: string, v: unknown): string {
  if (typeof v === 'number') {
    if (key.endsWith('_usd')) return money(v, 2)
    if (key.endsWith('_pct')) return `${v}%`
    if (key.endsWith('_days')) return `${v} 天`
    if (key.endsWith('_g')) return `${num(v)} g`
  }
  return cellText(v)
}

function detailColumns(rows: Record<string, unknown>[]): string[] {
  const keys: string[] = []
  rows.slice(0, 8).forEach((r) => {
    Object.keys(r).forEach((k) => {
      if (!keys.includes(k)) keys.push(k)
    })
  })
  return keys
}

const KEY_LABEL: Record<string, string> = {
  // 影响概览
  affected_skus: '受影响 SKU',
  lost_revenue_usd: '损失营收',
  estimated_lost_units: '预计缺货件数',
  profit_before_usd: '冲击前利润',
  profit_after_usd: '冲击后利润',
  profit_drop_pct: '利润下降',
  profit_impact_pct: '利润影响',
  skus_below_10pct_margin: '净利率<10% 的 SKU',
  loss_making_skus: '亏损 SKU 数',
  monthly_loss_usd: '月度亏损额',
  low_stock_skus: '低库存 SKU',
  extra_freight_usd: '额外运费',
  extra_return_loss_30d_usd: '30 天退货损失',
  revenue_at_risk_usd: '风险营收',
  revenue_hit_usd: '营收影响',
  non_usd_revenue_usd: '非美元站点营收',
  revenue_share_pct: '营收占比',
  net_margin_before_pct: '变化前净利率',
  net_margin_after_pct: '变化后净利率',
  roas_before: '变化前 ROAS',
  roas_after: '变化后 ROAS',
  acos_after_pct: '变化后 ACOS',
  orders_before: '变化前订单',
  orders_after: '变化后订单',
  orders_in_transit: '在途订单',
  current_delay_rate_pct: '当前延迟率',
  surge_delay_rate_pct: '激增后延迟率',
  on_time_delivery_rate_pct: '准时交付率',
  on_time_rate: '准时率',
  otdr_status: '准时率状态',
  otdr_threshold: '准时率红线',
  lead_time_days: '交期天数',
  supplier: '供应商',
  spend: '花费',
  // 明细行
  sku: 'SKU',
  need_units: '需求件数',
  available: '可用库存',
  gap_units: '缺口件数',
  stockout_day: '预计断货日',
  old_margin_pct: '原净利率',
  new_margin_pct: '新净利率',
  net_margin_pct: '净利率',
  new_profit_usd: '新单件净利',
  net_profit_usd: '单件净利',
  price_usd: '售价',
  cost_usd: '成本',
  breakeven_price_usd: '保本价',
  freight_per_unit_usd: '单件运费',
  weight_g: '重量(g)',
  market: '站点',
  campaign: '广告活动',
  carrier: '承运商',
  shipments: '运单数',
  delayed: '延迟单数',
  delay_rate_pct: '延迟率',
  count: '数量',
  reason: '原因',
  hit_usd: '影响金额',
  revenue_usd: '营收',
  units: '件数',
  days: '天数',
  orders: '订单数',
  rate_pct: '比率',
  carriers: '承运商',
  delayed_orders: '延迟订单',
}

export default function Reports() {
  const toast = useToast()
  const [tab, setTab] = usePersistentState<Tab>('reports-tab', 'recon')
  const [onlyFailed, setOnlyFailed] = React.useState<'all' | 'fail'>('all')
  const [openScenario, setOpenScenario] = React.useState<string | null>(null)
  const [submitting, setSubmitting] = React.useState(false)

  const recon = useAsync<ReconReport>(() => api.reconciliation(), [])
  const stress = useAsync<StressScenario[]>(() => api.stressTest(), [])

  const checks = recon.data?.results ?? []
  const shownChecks = onlyFailed === 'fail' ? checks.filter((c) => !c.passed) : checks

  const scenarios = React.useMemo(() => {
    const list = [...(stress.data ?? [])]
    list.sort((a, b) => SEV_RANK(a.severity) - SEV_RANK(b.severity))
    return list
  }, [stress.data])

  const sevCount = React.useMemo(() => {
    const m: Record<string, number> = { 高: 0, 中: 0, 低: 0 }
    scenarios.forEach((s) => {
      m[s.severity] = (m[s.severity] ?? 0) + 1
    })
    return m
  }, [scenarios])

  async function submitStressJob() {
    setSubmitting(true)
    try {
      const job = await api.submitTask('stress_suite', {})
      toast.success('压测任务已提交', `${job.job_no} · ${job.kind_label}`)
    } catch (e) {
      toast.error('提交失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSubmitting(false)
    }
  }

  async function copyReport() {
    const payload = tab === 'recon' ? recon.data : stress.data
    if (!payload) return
    try {
      await navigator.clipboard.writeText(JSON.stringify(payload, null, 2))
      toast.success('报告已复制', '完整 JSON 已写入剪贴板')
    } catch {
      toast.error('复制失败', '浏览器拒绝了剪贴板权限')
    }
  }

  const reconColumns: Column<ReconCheck>[] = [
    {
      key: 'name',
      header: '检查项',
      width: 220,
      value: (c) => c.name,
      render: (c) => (
        <div className="min-w-0">
          <p className="text-xs font-medium text-ink">{c.name}</p>
          {c.detail && <p className="mt-0.5 text-2xs leading-4 text-ink-muted">{c.detail}</p>}
        </div>
      ),
    },
    {
      key: 'passed',
      header: '结果',
      width: 84,
      value: (c) => (c.passed ? '通过' : '失败'),
      render: (c) => (
        <Badge tone={c.passed ? 'success' : 'danger'} dot>
          {c.passed ? '通过' : '失败'}
        </Badge>
      ),
    },
    {
      key: 'expected',
      header: '期望',
      width: 150,
      value: (c) => String(c.expected),
      render: (c) => <span className="tnum break-all font-mono text-2xs text-ink-soft">{String(c.expected)}</span>,
    },
    {
      key: 'actual',
      header: '实际',
      width: 150,
      value: (c) => String(c.actual),
      render: (c) => (
        <span
          className={cn('tnum break-all font-mono text-2xs', c.passed ? 'text-success' : 'font-semibold text-danger')}
        >
          {String(c.actual)}
        </span>
      ),
    },
    {
      key: 'gap',
      header: '差异',
      width: 110,
      render: (c) => {
        const e = Number(c.expected)
        const a = Number(c.actual)
        if (Number.isNaN(e) || Number.isNaN(a) || c.passed) return <span className="text-2xs text-ink-muted">—</span>
        const d = a - e
        return (
          <span className="tnum text-2xs font-semibold text-danger">
            {d > 0 ? '+' : ''}
            {d.toFixed(2)}
          </span>
        )
      },
    },
    {
      key: 'sev',
      header: '级别',
      width: 80,
      value: (c) => c.severity,
      render: (c) => {
        // 级别描述的是「这条校验失败时的后果」，通过时不必标红，避免整表看起来像在报错
        const label = c.severity === 'error' ? '阻断级' : c.severity === 'warn' ? '警告级' : c.severity
        const tone = c.passed ? 'neutral' : c.severity === 'error' ? 'danger' : 'warning'
        return <Badge tone={tone}>{label}</Badge>
      },
    },
  ]

  return (
    <>
      <PageHeader
        title="经营报表"
        description="两项可复核的自检报告：数据对账校验 13 条勾稽关系（金额、库存、流水三方对齐），压力测试用 10 个冲击场景估算影响面。两者都是纯计算，不写库、不改投放。"
        meta={
          <>
            <Badge tone="neutral">/api/reconciliation</Badge>
            <Badge tone="neutral">/api/stress-test</Badge>
            {recon.data && (
              <span className="text-2xs text-ink-muted">
                对账 {recon.data.passed ? '全部通过' : `有 ${recon.data.failed} 项失败`}
              </span>
            )}
          </>
        }
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={copyReport}>
              <Clipboard className="h-3.5 w-3.5" />
              复制 JSON
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                recon.reload()
                stress.reload()
              }}
              loading={recon.loading || stress.loading}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              重新计算
            </Button>
            <Button size="sm" onClick={submitStressJob} loading={submitting}>
              <Play className="h-3.5 w-3.5" />
              提交压测任务
            </Button>
          </>
        }
      />

      <div className="space-y-4">
        <Section noBorder bodyClassName="px-1 pt-0 pb-0">
          <Tabs
            tabs={[
              { value: 'recon', label: '数据对账', count: checks.length },
              { value: 'stress', label: '压力测试', count: scenarios.length },
            ]}
            value={tab}
            onChange={(v) => setTab(v as Tab)}
          />
        </Section>

        {tab === 'recon' ? (
          <>
            <StatStrip
              items={[
                { label: '检查项', value: recon.data?.total ?? '—', hint: '每条对应一句可复核的 SQL 勾稽' },
                { label: '通过', value: recon.data ? recon.data.total - recon.data.failed : '—', tone: 'positive' },
                {
                  label: '失败',
                  value: recon.data?.failed ?? '—',
                  tone: recon.data?.failed ? 'negative' : 'default',
                },
                {
                  label: '总体状态',
                  value: recon.data ? (recon.data.passed ? '通过' : '未通过') : '—',
                  tone: recon.data ? (recon.data.passed ? 'positive' : 'negative') : 'default',
                },
                {
                  label: '金额勾稽差',
                  value: checks.length
                    ? checks
                        .filter((c) => !c.passed)
                        .length
                      ? `${checks.filter((c) => !c.passed).length} 项`
                      : '0 项'
                    : '—',
                  hint: '失败项里含金额类时优先排查流水',
                },
              ]}
            />

            <Section
              title="勾稽校验明细"
              description="期望值来自业务定义，实际值来自库里实时聚合；不一致会直接把差异算出来"
              noBorder
              bodyClassName="p-0"
              actions={
                <Segmented
                  size="sm"
                  options={[
                    { value: 'all', label: `全部 ${checks.length}` },
                    { value: 'fail', label: `仅失败 ${checks.filter((c) => !c.passed).length}` },
                  ]}
                  value={onlyFailed}
                  onChange={(v) => setOnlyFailed(v)}
                />
              }
            >
              {recon.error ? (
                <EmptyState
                  title="对账接口不可用"
                  description={recon.error.friendly}
                  action={
                    <Button size="sm" variant="secondary" onClick={recon.reload}>
                      重试
                    </Button>
                  }
                />
              ) : (
                <DataTable
                  columns={reconColumns}
                  rows={shownChecks}
                  rowKey={(c) => c.name}
                  loading={recon.loading}
                  defaultPageSize={20}
                  dense
                  emptyTitle={onlyFailed === 'fail' ? '没有失败项' : '没有检查结果'}
                  emptyDescription={
                    onlyFailed === 'fail' ? '13 条勾稽关系全部通过，当前库内数据自洽' : '接口返回空列表'
                  }
                  footnote="对账结果仅反映当前库内数据是否自洽，不代表经营决策正确性。"
                />
              )}
            </Section>

            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Section title="怎么用这份对账" description="出问题时的排查顺序">
                <ol className="space-y-2 text-xs leading-5 text-ink-soft">
                  <li>
                    <span className="font-semibold text-ink">1. 先看金额类。</span>
                    「销售流水 = 订单收入」「退款流水 = 退款单」失败时，先查流水表与订单的时间边界是否跨期。
                  </li>
                  <li>
                    <span className="font-semibold text-ink">2. 再看库存类。</span>
                    「库存结存 = 流水求和」失败通常是采购入库或退款回库漏记，可去库存管理页核可售天数是否异常。
                  </li>
                  <li>
                    <span className="font-semibold text-ink">3. 最后看覆盖类。</span>
                    「订单-物流覆盖」「无悬空外键」失败属于结构问题，建议先修数据再跑经营分析。
                  </li>
                </ol>
                <div className="mt-3 flex items-center gap-2 rounded-lg bg-[#fafbfc] px-3 py-2">
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-brand" />
                  <p className="text-2xs leading-4 text-ink-muted">
                    这 13 条校验同时跑在迁移与验收脚本里，迁移后如果对账不通过，说明数据搬运有损。
                  </p>
                </div>
              </Section>

              <Section title="当前失败项" description="按级别排序，阻断类需要立刻处理">
                {checks.filter((c) => !c.passed).length ? (
                  <div className="space-y-2">
                    {checks
                      .filter((c) => !c.passed)
                      .map((c) => (
                        <div key={c.name} className="rounded-lg border border-[#f7d4d4] bg-danger-soft/40 px-3 py-2">
                          <div className="flex items-center gap-2">
                            <XCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
                            <p className="text-xs font-medium text-ink">{c.name}</p>
                          </div>
                          <p className="mt-1 text-2xs text-ink-muted">
                            期望 {String(c.expected)} · 实际 {String(c.actual)}
                          </p>
                        </div>
                      ))}
                  </div>
                ) : (
                  <div className="flex flex-col items-center justify-center py-8 text-center">
                    <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-lg bg-success-soft text-success">
                      <CheckCircle2 className="h-5 w-5" />
                    </div>
                    <p className="text-sm font-medium text-ink">没有失败项</p>
                    <p className="mt-1 text-xs text-ink-muted">
                      {checks.length} 条勾稽关系全部通过（{dateTime(new Date().toISOString())}）
                    </p>
                  </div>
                )}
              </Section>
            </div>
          </>
        ) : (
          <>
            <StatStrip
              items={[
                { label: '场景数', value: scenarios.length || '—' },
                { label: '高影响', value: sevCount['高'] ?? 0, tone: sevCount['高'] ? 'negative' : 'default' },
                { label: '中影响', value: sevCount['中'] ?? 0, tone: sevCount['中'] ? 'warning' : 'default' },
                { label: '低影响', value: sevCount['低'] ?? 0 },
                {
                  label: '合计损失估算',
                  value: (() => {
                    const total = scenarios.reduce((sum, s) => {
                      const v = s.impact['lost_revenue_usd'] ?? s.impact['impact_usd'] ?? s.impact['profit_drop_pct']
                      return sum + (typeof v === 'number' && String(s.impact['lost_revenue_usd'] ?? s.impact['impact_usd'] ?? '').length ? v : 0)
                    }, 0)
                    return total > 0 ? money(total, 0) : '—'
                  })(),
                  hint: '仅累加标记为金额的影响项',
                },
              ]}
            />

            {stress.error ? (
              <Section title="压力测试" description="接口不可用">
                <EmptyState
                  title="压测接口不可用"
                  description={stress.error.friendly}
                  action={
                    <Button size="sm" variant="secondary" onClick={stress.reload}>
                      重试
                    </Button>
                  }
                />
              </Section>
            ) : stress.loading && !stress.data ? (
              <Section title="压力测试" description="正在计算 10 个冲击场景">
                <div className="space-y-3">
                  {Array.from({ length: 3 }).map((_, i) => (
                    <div key={i} className="h-20 animate-pulse rounded-lg bg-[#f6f7f9]" />
                  ))}
                </div>
              </Section>
            ) : scenarios.length ? (
              <div className="space-y-3">
                {scenarios.map((s) => {
                  const open = openScenario === s.key
                  const detailRows = (s.detail ?? []).filter(
                    (d): d is Record<string, unknown> => typeof d === 'object' && d !== null,
                  )
                  const detailTexts = (s.detail ?? []).filter((d): d is string => typeof d === 'string')
                  const cols = detailRows.length ? detailColumns(detailRows) : []
                  return (
                    <section key={s.key} className="card overflow-hidden">
                      <button
                        type="button"
                        onClick={() => setOpenScenario(open ? null : s.key)}
                        className="flex w-full items-start justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-[#fafbfc]"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge tone={SEV_TONE(s.severity)} dot>
                              {s.severity}影响
                            </Badge>
                            <h3 className="text-sm font-semibold text-ink">{s.scenario}</h3>
                          </div>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1">
                            {Object.entries(s.impact).slice(0, 4).map(([k, v]) => (
                              <span key={k} className="text-2xs text-ink-muted">
                                {labelOf(k)}
                                <span className="tnum ml-1 font-semibold text-ink-soft">
                                  {k.endsWith('_usd') ? money(Number(v), 0) : fmtValue(k, v)}
                                </span>
                              </span>
                            ))}
                          </div>
                        </div>
                        <span className="mt-0.5 shrink-0 text-2xs text-ink-muted">{open ? '收起' : '展开明细'}</span>
                      </button>

                      {open && (
                        <div className="animate-fade-in border-t border-line px-4 py-3">
                          {detailRows.length > 0 && (
                            <div className="mb-3">
                              <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                                影响明细（{detailRows.length} 行）
                              </p>
                              <div className="overflow-x-auto rounded-lg border border-line">
                                <table className="w-full text-2xs">
                                  <thead>
                                    <tr className="bg-[#fafbfc] text-ink-muted">
                                      {cols.map((c) => (
                                        <th key={c} className="whitespace-nowrap px-2.5 py-1.5 text-left font-medium">
                                          {labelOf(c)}
                                        </th>
                                      ))}
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {detailRows.map((r, i) => (
                                      <tr key={i} className="border-t border-line/70">
                                        {cols.map((c) => (
                                          <td key={c} className="tnum whitespace-nowrap px-2.5 py-1.5 text-ink-soft">
                                            {fmtValue(c, r[c])}
                                          </td>
                                        ))}
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          )}

                          {detailTexts.length > 0 && (
                            <ul className="mb-3 space-y-1">
                              {detailTexts.map((t, i) => (
                                <li key={i} className="text-2xs leading-5 text-ink-soft">
                                  · {t}
                                </li>
                              ))}
                            </ul>
                          )}

                          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                            <div>
                              <p className="mb-1 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                                依据
                              </p>
                              <ul className="space-y-1">
                                {s.evidence.map((e, i) => (
                                  <li key={i} className="flex gap-1.5 text-2xs leading-5 text-ink-soft">
                                    <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-ink-muted" />
                                    <span>{e}</span>
                                  </li>
                                ))}
                              </ul>
                            </div>
                            <div>
                              <p className="mb-1 text-2xs font-semibold uppercase tracking-wide text-ink-muted">
                                应对建议
                              </p>
                              <ol className="space-y-1">
                                {s.recommendations.map((r, i) => (
                                  <li key={i} className="flex gap-1.5 text-2xs leading-5 text-ink">
                                    <span className="tnum shrink-0 font-semibold text-brand">{i + 1}.</span>
                                    <span>{r}</span>
                                  </li>
                                ))}
                              </ol>
                            </div>
                          </div>
                        </div>
                      )}
                    </section>
                  )
                })}
              </div>
            ) : (
              <Section title="压力测试">
                <EmptyState title="没有场景结果" description="压测接口返回空列表" />
              </Section>
            )}

            <Section
              title="关于这些数字"
              description="压测是「假设发生」的估算，不是预测，也不进损益表"
              actions={
                <Link to="/tasks" className="text-2xs text-brand hover:underline">
                  <span className="inline-flex items-center gap-1">
                    在任务中心运行完整压测
                    <ExternalLink className="h-3 w-3" />
                  </span>
                </Link>
              }
            >
              <div className="grid grid-cols-1 gap-3 text-xs leading-5 text-ink-soft md:grid-cols-2">
                <p>
                  每个场景都基于当前库内真实基线（在售 SKU 数、日均销量、成本结构）做倍数或百分比冲击，
                  影响金额由「缺口件数 × 售价」或「毛利率变化」推算，属于静态估算。
                </p>
                <p>
                  合计损失只累加标记为金额的影响项，不同场景相互独立、不能相加成「总风险」；
                  看单个场景的量级比看合计更有意义。
                </p>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                <Chip>基线数据：当前库</Chip>
                <Chip>计算方式：静态估算</Chip>
                <Chip>是否写库：否</Chip>
              </div>
            </Section>
          </>
        )}
      </div>
    </>
  )
}
