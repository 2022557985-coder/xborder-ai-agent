/**
 * 后端 DTO 类型定义。
 * 字段全部来自 FastAPI 实际返回（对 /openapi.json 与真实响应采样后手写），
 * 新增接口时在这里补类型，组件里不要出现 any。
 */

export type Market = 'US' | 'DE' | 'UK' | 'JP'
export type SourceMode = 'MOCK' | 'PUBLIC' | 'SANDBOX' | 'LIVE'

export interface HealthResponse {
  status: string
  data_mode: SourceMode
  llm: {
    provider: string
    channel: string
    base_url: string
    model: string
    api_key_set: boolean
    note: string
  }
  llm_available: boolean
  db: { backend: string; url: string; driver: string; ok: boolean; server_version?: string; error?: string }
  queue: {
    enabled: boolean
    broker_kind: string
    broker: string
    backend: string
    note: string
    queue: string
    task_timeout: number
  }
  agents: number
  date: string
}

export interface Kpi {
  window_days: number
  period: { start: string; end: string }
  revenue_usd: number
  net_profit_usd: number
  net_margin_pct: number
  orders: number
  units: number
  aov_usd: number
  refund_rate_pct: number
  ad_cost_ratio_pct: number
  inventory_value_usd: number
  live_products: number
  pending_orders: number
  low_stock_skus: number
  inventory_turnover_days?: number
}

export interface DailyPoint {
  date: string
  orders: number
  revenue_usd: number
}

export interface MarketSlice {
  market: string
  orders: number
  revenue_usd: number
}

export interface OrderStats {
  total_orders: number
  by_status: Record<string, number>
  by_refund_status: Record<string, number>
  delayed_shipments: number
  shipments: number
  delay_rate_pct: number
  refund_reasons: { reason: string; count: number }[]
}

export interface OverviewResponse {
  kpi: Kpi
  daily: DailyPoint[]
  markets: MarketSlice[]
  orders: OrderStats
}

export interface ProductRow {
  id: number
  sku: string
  asin: string
  title: string
  brand: string
  category: string
  market: Market
  price_usd: number
  cost_usd: number
  weight_g: number
  rating: number
  review_count: number
  listing_status: 'draft' | 'live' | 'paused' | string
  supplier: string
}

export interface ProductListResponse {
  total: number
  items: ProductRow[]
}

export interface CompetitorDto {
  asin: string
  price_usd: number
  rating: number
  review_count: number
  bsr: number
}

export interface ReviewDto {
  rating: number
  date: string
  title: string
  body: string
  sentiment: string
}

export interface ProfitAssumptions {
  commission_rate: number
  vat_rate: number
  ad_rate: number
  return_rate: number
  head_freight_per_g: number
  fulfillment_model: string
  note: string
}

export interface UnitEconomics {
  product_id: number
  sku: string
  market: string
  currency: string
  selling_price_usd: number
  purchase_cost_usd: number
  weight_g: number
  gross_revenue_usd: number
  vat_usd: number
  net_revenue_usd: number
  cogs_usd: number
  head_freight_usd: number
  referral_fee_usd: number
  fulfillment_usd: number
  ad_cost_usd?: number
  return_loss_usd?: number
  total_cost_usd?: number
  net_profit_usd?: number
  net_margin_pct?: number
  breakeven_price_usd?: number
  price_floor_usd?: number
  net_margin?: number
  roi_pct?: number
  roi_on_cost?: number
  gross_margin_before_ad?: number
  breakeven_ad_rate?: number
  breakeven_ad_rate_pct?: number
  assumptions?: ProfitAssumptions
  [k: string]: number | string | boolean | ProfitAssumptions | undefined
}

export interface ProductDetail {
  product: ProductRow & { launch_date?: string | null }
  /** 未绑定供应商时后端返回 null */
  supplier: {
    id: number
    name: string
    country: string
    city: string
    lead_time_days: number
    moq: number
    on_time_rate: number
    defect_rate: number
    rating: number
  } | null
  /** 没有库存记录时后端返回 null（新品/未入仓），不要当成 0 处理 */
  inventory: { on_hand: number; inbound: number; reorder_point: number } | null
  units_sold: number
  economics: UnitEconomics
  reviews: ReviewDto[]
  competitors: CompetitorDto[]
}

export interface PriceSuggestion {
  target_margin_pct: number
  suggested_price_usd: number
  current_price_usd: number
  delta_usd: number
  current_margin_pct: number
}

export interface ProfitDetailResponse {
  economics: UnitEconomics
  price_suggestion: PriceSuggestion
}

export interface EconomicsRow extends UnitEconomics {
  net_profit_usd: number
  net_margin_pct: number
}

export interface Supplier {
  id: number
  name: string
  country: string
  city: string
  main_category: string
  rating: number
  lead_time_days: number
  moq: number
  cost_index: number
  on_time_rate: number
  defect_rate: number
  payment_terms: string
  products: number
}

export interface SupplierScore extends Supplier {
  supplier_id: number
  category: string
  avg_product_cost_usd: number
  score: number
}

export interface SupplierQuote {
  supplier_id: number
  name: string
  country?: string
  unit_cost_usd: number
  total_cost_usd: number
  moq: number
  moq_ok: boolean
  lead_time_days: number
  on_time_rate: number
  defect_rate: number
  rating: number
  score: number
  risk: string
}

export interface SupplierAdvice {
  product_id: number
  sku: string
  quantity: number
  current_cost_usd: number
  primary: SupplierQuote
  backup: SupplierQuote | null
  expected_spend_usd: number
  expected_arrival_days: number
  note: string
}

export interface InventoryAlert {
  product_id: number
  sku: string
  title: string
  market: string
  on_hand: number
  inbound: number
  reorder_point: number
  daily_velocity: number
  days_of_cover: number
  /** 后端只返回需要干预的 SKU：断货 / 低库存（可售天数 < 补货周期）/ 积压（>120 天） */
  level: '断货' | '低库存' | '积压' | string
  supplier: string
  lead_time_days: number
  inventory_value_usd: number
  action: string
}

/** 库存台账行：/api/inventory。与预警的区别是「全部建档 SKU」+ 明确给出 occupied/available */
export interface InventoryRow {
  product_id: number
  sku: string
  title: string
  market: string
  warehouse: string
  on_hand: number
  reserved: number
  available: number
  inbound: number
  reorder_point: number
  safety_stock: number
  /** 断货 / 全部占用 / 低于安全库存 / 低于再订货点 / 正常 */
  health: string
  listing_status: string
  cost_usd: number
  inventory_value_usd: number
  supplier: string
  lead_time_days: number
  updated_at: string
}

export interface InventoryLedger {
  items: InventoryRow[]
  total: number
  warehouses: string[]
}

export interface InventoryMoveRow {
  id: number
  move_type: string
  move_label: string
  qty: number
  /** 该笔变动之后的结存（按时间正序累计） */
  balance: number
  ref_type: string
  ref_no: string
  created_at: string
}

export interface InventoryAdjustmentRow {
  id: number
  warehouse: string
  kind: 'receive' | 'loss' | 'recount' | string
  kind_label: string
  delta: number
  move_id: number | null
  on_hand_before: number
  on_hand_after: number
  reason: string
  actor: string
  created_at: string
}

export interface InventoryDetail {
  product_id: number
  sku: string
  warehouse: string
  on_hand: number
  reserved: number
  available: number
  inbound: number
  reorder_point: number
  safety_stock: number
  moves: InventoryMoveRow[]
  move_total: number
  move_summary: Record<string, number>
  end_balance: number
  adjustments: InventoryAdjustmentRow[]
}

export interface AdjustResult {
  product_id: number
  sku: string
  warehouse: string
  delta: number
  move_type: string
  kind: string
  reason: string
  move_id: number
  on_hand_before: number
  on_hand: number
  reserved: number
  available: number
}

export interface OrderRow {
  order_no: string
  market: string
  status: string
  order_date: string
  currency: string
  total_usd: number
  channel: string
}

/** GET /api/orders/{order_no} 的真实返回：扁平结构，没有 order 包裹层 */
export interface OrderDetail {
  order_no: string
  market: string
  status: string
  order_date: string
  currency: string
  total_usd: number
  channel: string
  customer?: { name: string; email: string; country: string }
  items: { sku: string; title: string; qty: number; unit_price_usd: number; unit_cost_usd: number }[]
  items_amount: number
  shipping_fee: number
  discount: number
  shipment?: {
    carrier: string
    tracking_no: string
    status: string
    shipped_at?: string | null
    eta_date?: string | null
    delivered_at?: string | null
    is_delayed?: boolean
    events?: { status: string; location?: string; time: string }[]
  } | null
  refund?: { refund_no: string; reason: string; status: string; amount_usd: number } | null
}

export interface AnomaliesResponse {
  stale_unshipped: { order_no: string; days: number; market: string }[]
  delayed_shipments: { order_no: string; carrier?: string; days?: number; eta_date?: string }[]
  refund_pending: { refund_no: string; reason: string; amount_usd: number }[]
}

export interface AdRow {
  campaign_id: number
  name: string
  market: string
  daily_budget: number
  impressions: number
  clicks: number
  spend: number
  attributed_orders: number
  attributed_sales: number
  ctr_pct: number
  cvr_pct: number
  cpc: number
  roas: number
  acos_pct: number
}

export interface Pnl {
  period: { start: string; end: string }
  currency: string
  revenue: number
  refunds: number
  net_revenue: number
  cogs: number
  gross_profit: number
  gross_margin_pct: number
  commission: number
  fulfillment: number
  freight: number
  ad_spend: number
  tax: number
  operating_expense: number
  net_profit: number
  net_margin_pct: number
  orders: number
  aov_usd: number
  refund_rate_pct: number
  ad_cost_ratio_pct: number
  purchase_cash_out?: number
  refunded_cogs?: number
}

export interface ProductPerformance {
  product_id: number
  sku: string
  title: string
  market: string
  price_usd: number
  units: number
  revenue_usd: number
  cogs_usd: number
  commission_usd: number
  gross_profit_usd: number
  gross_margin_pct: number
  refund_units: number
}

export interface CarrierStat {
  carrier: string
  shipments: number
  delayed: number
  freight: number
  delay_rate_pct: number
  avg_freight_usd: number
}

export interface CarrierResponse {
  carriers: CarrierStat[]
  stats: OrderStats
}

export interface AgentInfo {
  name: string
  display_name: string
  description: string
  tools: string[]
}

export interface ToolCallRecord {
  tool?: string
  name?: string
  arguments?: Record<string, unknown>
  duration_ms?: number
  ok?: boolean
  error?: string
}

export interface AgentResult {
  agent: string
  status: 'success' | 'failed' | string
  summary: string
  evidence: string[]
  recommendations: string[]
  data?: Record<string, unknown>
  tool_calls: ToolCallRecord[]
  llm_used: boolean
  duration_ms: number
  error?: string
  run_no?: string
}

/** 结构化答案：问清单/问数字时由后端用明细数据直接生成，不经过模型改写 */
export interface MasterAnswer {
  kind: 'table' | 'bullets'
  title: string
  columns?: string[]
  rows?: string[][]
  facts?: string[]
  source?: string
}

export interface MasterResult {
  query: string
  intent: string
  answer_kind?: string
  answer?: MasterAnswer | null
  /** 一句话直答，必带具体数字（后端已校验） */
  direct?: string
  /** 依据：带数字的事实条目 */
  basis?: string[]
  /** 建议动作；没有可执行动作时为空数组 */
  actions?: string[]
  /** 数据口径（如财务汇总的实际区间） */
  period?: string
  agents_used: string[]
  sections: {
    agent: string
    title: string
    summary: string
    evidence: string[]
    recommendations: string[]
    duration_ms: number
    status: string
  }[]
  recommendations: string[]
  final_report: string
  llm_used: boolean
  duration_ms: number
  failed?: Record<string, string> | null
  task_no?: string
}

export interface AgentRunRow {
  run_no: string
  agent: string
  status: string
  duration_ms: number
  created_at: string
  error: string
  summary: string
  tools: string
}

export interface DataSourcesResponse {
  current_mode: SourceMode
  adapter: string
  counts: Record<string, number>
  modes: { mode: SourceMode; available: boolean; configured: boolean; detail: string; active: boolean }[]
  platforms: {
    platform: string
    label: string
    configured: boolean
    missing_env: string[]
    docs: string
    enabled: boolean
  }[]
  today: string
}

export interface TaskJob {
  job_no: string
  kind: string
  kind_label: string
  status: 'queued' | 'running' | 'success' | 'failed' | string
  queue: string
  worker: string
  celery_task_id: string
  duration_ms: number
  created_at: string
  started_at: string
  finished_at: string
  error: string
  /** 若该任务是重试而来，这里是原任务的 job_no */
  retry_of: string
  params: Record<string, unknown>
  result?: Record<string, unknown> | null
  /** 阶段进度：worker 每推进一步一条，运行中就能看到在干什么 */
  progress?: TaskProgressRow[]
}

export interface TaskProgressRow {
  seq: number
  stage: string
  label: string
  agent: string
  at: string
}

export interface QueueHealth {
  enabled: boolean
  broker_kind: string
  broker: string
  backend: string
  broker_note: string
  queue: string
  redis_url: string
  broker_ok: boolean
  workers: string[]
  worker_count: number
  queued_messages: number | null
  broker_messages_total?: number
  jobs: Record<string, number>
  worker_heartbeats: {
    name: string
    hostname: string
    pid: number
    queue: string
    status: string
    tasks_done: number
    online: boolean
    last_seen: string
    seconds_since: number
  }[]
  healthy: boolean
  note: string
}

export interface ReconCheck {
  name: string
  passed: boolean
  detail: string
  expected: string
  actual: string
  severity: string
}

export interface ReconReport {
  passed: boolean
  total: number
  failed: number
  results: ReconCheck[]
}

export interface StressScenario {
  key: string
  scenario: string
  severity: string
  impact: Record<string, unknown>
  /** 明细既可能是结构化行，也可能是纯文本说明，页面统一按字符串渲染 */
  detail?: (string | Record<string, unknown>)[]
  evidence: string[]
  recommendations: string[]
}

export interface ListingIssue {
  level: 'error' | 'warn' | 'info'
  item: string
  msg: string
}

export interface ListingCheck {
  product_id: number
  sku: string
  issues: ListingIssue[]
  can_publish: boolean
  /** 单件净利率（%），后端按站点佣金/履约/广告/退货口径算出 */
  net_margin_pct?: number
  net_profit_usd?: number
}

export interface PublishResult {
  ok: boolean
  product_id: number
  sku: string
  from_status: string
  status: string
  publish_mode: string
  event_id: number
  unchanged: boolean
  warnings: number
  blocking_errors: number
  note: string
}

export interface PublishEventRow {
  id: number
  sku: string
  from_status: string
  to_status: string
  mode: string
  blocking_errors: number
  warnings: number
  issues: ListingIssue[]
  note: string
  actor: string
  created_at: string
}
