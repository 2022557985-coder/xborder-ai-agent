import * as React from 'react'
import { Globe2, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { OverviewResponse } from '@/lib/api/types'
import { useAsync, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Button, Hint, Segmented } from '@/components/ui/primitives'
import { ColumnChart, DonutChart, CHART_COLORS } from '@/components/charts'
import { money, moneyCompact, num, pct } from '@/lib/format'

const WINDOWS = [
  { value: '30', label: '30 天' },
  { value: '90', label: '90 天' },
  { value: '180', label: '180 天' },
]

const MARKET_NAME: Record<string, string> = { US: '美国', DE: '德国', UK: '英国', JP: '日本' }

export default function Market() {
  const [windowKey, setWindowKey] = usePersistentState('market-window', '90')
  const state = useAsync<OverviewResponse>(() => api.overview(Number(windowKey)), [windowKey])

  const markets = React.useMemo(
    () => [...(state.data?.markets ?? [])].sort((a, b) => b.revenue_usd - a.revenue_usd),
    [state.data],
  )
  const totalRevenue = markets.reduce((s, m) => s + m.revenue_usd, 0)
  const totalOrders = markets.reduce((s, m) => s + m.orders, 0)
  const avgAov = totalOrders ? totalRevenue / totalOrders : 0
  const top = markets[0]

  const chart = markets.map((m) => ({
    name: `${m.market} ${MARKET_NAME[m.market] ?? ''}`.trim(),
    营收: Number(m.revenue_usd.toFixed(0)),
    订单: m.orders,
  }))

  const donut = markets.map((m, i) => ({
    name: `${m.market} ${MARKET_NAME[m.market] ?? ''}`.trim(),
    value: Number(m.revenue_usd.toFixed(0)),
    color: [CHART_COLORS.brand, CHART_COLORS.teal, CHART_COLORS.amber, CHART_COLORS.sky][i % 4],
  }))

  return (
    <>
      <PageHeader
        title="市场分析"
        description="按站点拆分营收与订单结构。站点口径由订单币种与站点字段聚合，未做汇率二次换算"
        actions={
          <div className="flex items-center gap-2">
            <Segmented options={WINDOWS} value={windowKey} onChange={setWindowKey} />
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={state.reload}>
              刷新
            </Button>
          </div>
        }
        meta={
          state.data && (
            <span className="text-2xs text-ink-muted">
              统计窗口 {state.data.kpi.period.start} ~ {state.data.kpi.period.end}
            </span>
          )
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '站点营收合计', value: moneyCompact(totalRevenue) },
          { label: '订单合计', value: num(totalOrders) },
          { label: '整体客单价', value: money(avgAov) },
          { label: '站点数', value: num(markets.length) },
          {
            label: '头部站点占比',
            value: top && totalRevenue ? pct((top.revenue_usd / totalRevenue) * 100) : '—',
            hint: top ? `${top.market} 站` : undefined,
          },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="各站点营收对比" description="柱高为营收（USD），悬停可看订单数" className="xl:col-span-7">
          {markets.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无站点数据</p>
          ) : (
            <ColumnChart
              data={chart}
              xKey="name"
              height={260}
              formatter={(v) => moneyCompact(Number(v))}
              series={[{ key: '营收', name: '营收', color: CHART_COLORS.brand }]}
            />
          )}
        </Section>
        <Section title="营收占比" description="站点集中度越高，单一市场风险越大" className="xl:col-span-5">
          {donut.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无数据</p>
          ) : (
            <DonutChart
              data={donut}
              height={200}
              innerRadius={56}
              outerRadius={78}
              centerValue={moneyCompact(totalRevenue)}
              centerLabel="总营收"
              valueFormatter={(v) => moneyCompact(v)}
            />
          )}
        </Section>
      </div>

      <div className="card overflow-hidden">
        <div className="border-b border-line px-4 py-2.5">
          <h3 className="text-sm font-semibold text-ink">站点明细</h3>
          <p className="text-2xs text-ink-muted">客单价与整体对比，偏离超过 ±25% 会标注原因方向</p>
        </div>
        <table className="w-full text-sm">
          <thead className="bg-surface-muted">
            <tr className="border-b border-line">
              {['站点', '营收', '订单数', '客单价', '营收占比', '与整体客单价对比', '判断'].map((h, i) => (
                <th
                  key={h}
                  className={`whitespace-nowrap px-4 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-muted ${
                    i === 0 ? 'text-left' : 'text-right'
                  }`}
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {markets.map((m) => {
              const aov = m.orders ? m.revenue_usd / m.orders : 0
              const diff = avgAov ? ((aov - avgAov) / avgAov) * 100 : 0
              const share = totalRevenue ? (m.revenue_usd / totalRevenue) * 100 : 0
              return (
                <tr key={m.market} className="border-b border-line last:border-0 hover:bg-[#fafbfc]">
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2">
                      <Globe2 className="h-3.5 w-3.5 text-ink-muted" />
                      <span className="text-xs font-medium text-ink">
                        {m.market} · {MARKET_NAME[m.market] ?? '—'}
                      </span>
                    </div>
                  </td>
                  <td className="tnum px-4 py-2.5 text-right text-xs font-medium text-ink">{moneyCompact(m.revenue_usd)}</td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{num(m.orders)}</td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{money(aov)}</td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{pct(share)}</td>
                  <td className={`tnum px-4 py-2.5 text-right text-2xs font-medium ${diff >= 0 ? 'text-success' : 'text-danger'}`}>
                    {diff >= 0 ? '+' : ''}
                    {diff.toFixed(1)}%
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    {Math.abs(diff) > 25 ? (
                      <Hint content={diff > 0 ? '客单价显著高于整体，通常是高价品类占比高或促销少' : '客单价显著偏低，可能是低价引流品占比高或折扣力度大'}>
                        <span className="cursor-help text-2xs text-warning underline decoration-dotted">
                          {diff > 0 ? '高价结构' : '低价结构'}
                        </span>
                      </Hint>
                    ) : (
                      <span className="text-2xs text-ink-muted">结构接近整体</span>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Section title="机会与风险" description="基于站点集中度与客单价的规则判断" bodyClassName="p-4">
          <ul className="space-y-2 text-xs leading-6 text-ink-soft">
            {top && (
              <li>
                <span className="font-medium text-ink">集中度：</span>
                {top.market} 站贡献 {pct((top.revenue_usd / Math.max(totalRevenue, 1)) * 100)} 的营收，
                {top.revenue_usd / Math.max(totalRevenue, 1) > 0.45
                  ? '单站点依赖偏高，建议把资源分散到第二站点，降低政策与汇率波动风险。'
                  : '站点结构相对均衡，可继续按现有节奏投放。'}
              </li>
            )}
            {markets.length > 1 && (
              <li>
                <span className="font-medium text-ink">客单价差异：</span>
                最高客单价站点与最低站点相差{' '}
                {money(
                  Math.max(...markets.map((m) => (m.orders ? m.revenue_usd / m.orders : 0))) -
                    Math.min(...markets.map((m) => (m.orders ? m.revenue_usd / m.orders : 0))),
                )}
                ，通常来自品类组合与定价策略差异，可用捆绑销售拉平。
              </li>
            )}
            <li>
              <span className="font-medium text-ink">下一步：</span>
              到「AI 智能选品」按站点筛选候选商品，再到「供应商管理」比价，形成「市场 → 商品 → 供应」的闭环。
            </li>
          </ul>
        </Section>
        <Section title="口径说明" description="避免误读数字" bodyClassName="p-4">
          <ul className="space-y-2 text-2xs leading-5 text-ink-muted">
            <li>· 站点营收为订单金额按订单创建日聚合，包含已发货与运输中订单，剔除已退款订单。</li>
            <li>· 客单价 = 站点营收 ÷ 站点订单数，分母为该站点的全部订单（含退款单），因此会略低于「已成交单」口径。</li>
            <li>· 营收占比以当前窗口为分母，切换时间范围后占比会变化。</li>
            <li>· 本页不做汇率换算：订单入库时已按 fx_rate_usd 折算为 USD。</li>
          </ul>
        </Section>
      </div>
    </>
  )
}
