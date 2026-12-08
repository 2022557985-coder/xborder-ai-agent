import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { RefreshCw, Sparkles } from 'lucide-react'
import type { Insight } from '@/lib/derive'
import { Section } from '@/components/layout/PageHeader'
import { InsightCard } from '@/components/domain'
import { Badge, Button, CardSkeleton, Hint } from '@/components/ui/primitives'

/**
 * AI 经营建议面板。
 * 结论由本地规则引擎基于真实接口数据产出（每条都附判断阈值），
 * 需要更深入的归因时再跳 AI 助手让 Agent 跑完整分析。
 */
export function InsightsPanel({
  insights,
  loading,
  onRefresh,
  llmAvailable,
}: {
  insights: Insight[]
  loading: boolean
  onRefresh: () => void
  llmAvailable: boolean
}) {
  const navigate = useNavigate()
  const high = insights.filter((i) => i.level === 'high').length

  return (
    <Section
      title={
        <span className="flex items-center gap-2">
          AI 智能经营建议
          <Hint
            content={
              llmAvailable
                ? '这里展示的是本地规则引擎基于真实经营数据的判定结果，不消耗大模型调用；点「Agent 深挖」会交给 Qwen 驱动的多 Agent 链路做归因与方案'
                : '当前大模型通道不可用，本面板仅展示规则引擎结果；Agent 分析会退化为确定性计算'
            }
          >
            <Badge tone={llmAvailable ? 'brand' : 'neutral'} dot>
              {llmAvailable ? '规则引擎 + Agent 可用' : '仅规则引擎'}
            </Badge>
          </Hint>
          {high > 0 && <Badge tone="danger">{high} 项高风险</Badge>}
        </span>
      }
      description="按风险等级排序，每条都附量化依据；点「查看」跳到对应业务页处理"
      actions={
        <div className="flex items-center gap-1.5">
          <Button size="sm" variant="ghost" leftIcon={<RefreshCw className="h-3 w-3" />} onClick={onRefresh}>
            重新计算
          </Button>
          <Button
            size="sm"
            variant="soft"
            leftIcon={<Sparkles className="h-3 w-3" />}
            onClick={() => navigate('/assistant?q=请根据当前经营数据，给出本周最该做的三件事，并说明依据')}
          >
            Agent 深挖
          </Button>
        </div>
      }
      className="xl:col-span-5"
      bodyClassName="space-y-2.5 p-3"
    >
      {loading ? (
        <>
          <CardSkeleton rows={3} className="border-0 shadow-none" />
          <CardSkeleton rows={3} className="border-0 shadow-none" />
        </>
      ) : insights.length === 0 ? (
        <div className="py-12 text-center">
          <p className="text-xs font-medium text-ink">当前没有触发任何预警规则</p>
          <p className="mt-1 text-2xs text-ink-muted">
            库存、广告、退款、物流、毛利五项指标都在阈值内
          </p>
        </div>
      ) : (
        insights.map((i) => (
          <InsightCard
            key={i.id}
            level={i.level}
            title={i.title}
            reason={i.reason}
            action={i.action}
            metric={i.metric}
            rule={i.rule}
            onDetail={() => navigate(i.path)}
          />
        ))
      )}
    </Section>
  )
}
