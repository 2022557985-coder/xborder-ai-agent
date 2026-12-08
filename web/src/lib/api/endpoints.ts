/** 接口服务层：一个函数对应一个后端路由，页面只调这些函数。 */
import { http } from './client'
import type {
  AdRow, AdjustResult, AgentInfo, AgentResult, AgentRunRow, AnomaliesResponse, CarrierResponse,
  DataSourcesResponse, EconomicsRow, HealthResponse, InventoryAlert,
  InventoryDetail, InventoryLedger, ListingCheck, MasterResult, OrderDetail, OrderRow,
  OverviewResponse, Pnl, ProductDetail, ProductListResponse, ProductPerformance,
  ProfitDetailResponse, PublishEventRow, PublishResult, QueueHealth, ReconReport, SourceMode,
  StressScenario, Supplier, SupplierAdvice, SupplierScore, TaskJob,
} from './types'

export const api = {
  // ---------------- 系统
  health: () => http.get<HealthResponse>('/api/health'),
  reconciliation: () => http.get<ReconReport>('/api/reconciliation'),
  stressTest: () => http.get<StressScenario[]>('/api/stress-test'),
  queueHealth: () => http.get<QueueHealth>('/api/queue/health'),

  // ---------------- 经营
  overview: (window = 30) => http.get<OverviewResponse>('/api/overview', { window }),

  // ---------------- 商品
  products: (p: { keyword?: string; category?: string; market?: string; status?: string; limit?: number; offset?: number }) =>
    http.get<ProductListResponse>('/api/products', p),
  product: (id: number) => http.get<ProductDetail>(`/api/products/${id}`),
  listingCheck: (id: number) => http.get<ListingCheck>(`/api/products/${id}/listing-check`),
  publish: (id: number, status: string, note = '') =>
    http.post<PublishResult>(`/api/products/${id}/publish`, { status, confirm_simulated: true, note }),
  publishHistory: (id: number, limit = 20) =>
    http.get<PublishEventRow[]>(`/api/products/${id}/publish-history`, { limit }),

  // ---------------- 供应商
  suppliers: (category?: string, limit = 100) => http.get<Supplier[]>('/api/suppliers', { category, limit }),
  compareSuppliers: (category: string, quantity = 100) =>
    http.get<Supplier[]>('/api/suppliers/compare', { category, quantity }),
  supplierAdvice: (productId: number, quantity = 100) =>
    http.get<SupplierAdvice>(`/api/suppliers/advice/${productId}`, { quantity }),

  // ---------------- 利润
  profitList: (p: { limit?: number; market?: string; sort_by?: string }) =>
    http.get<EconomicsRow[]>('/api/profit', p),
  profit: (id: number, p?: { ad_rate?: number; return_rate?: number; target_margin?: number }) =>
    http.get<ProfitDetailResponse>(`/api/profit/${id}`, p),

  // ---------------- 订单 / 库存 / 物流
  orders: (p: { limit?: number; status?: string; market?: string }) => http.get<OrderRow[]>('/api/orders', p),
  order: (orderNo: string) => http.get<OrderDetail>(`/api/orders/${orderNo}`),
  anomalies: (staleDays = 2) => http.get<AnomaliesResponse>('/api/orders-anomalies', { stale_days: staleDays }),
  inventoryAlerts: (limit = 50) => http.get<InventoryAlert[]>('/api/inventory/alerts', { limit }),
  /** 库存台账：全部建过档的 SKU（不是只有预警的那些） */
  inventory: (p: { keyword?: string; warehouse?: string; risk_only?: boolean; limit?: number } = {}) =>
    http.get<InventoryLedger>('/api/inventory', p),
  inventoryDetail: (productId: number, warehouse = '') =>
    http.get<InventoryDetail>(`/api/inventory/${productId}`, { warehouse }),
  adjustInventory: (productId: number, body: { kind: string; qty: number; warehouse?: string; reason?: string }) =>
    http.post<AdjustResult>(`/api/inventory/${productId}/adjust`, body),
  carriers: () => http.get<CarrierResponse>('/api/logistics/carriers'),

  // ---------------- 财务 / 分析
  pnl: (start?: string, end?: string) => http.get<Pnl>('/api/finance/pnl', { start, end }),
  productPerformance: (limit = 20, orderBy = 'revenue') =>
    http.get<ProductPerformance[]>('/api/analytics/products', { limit, order_by: orderBy }),
  adPerformance: (limit = 20) => http.get<AdRow[]>('/api/analytics/ads', { limit }),
  supplierScore: (limit = 20) => http.get<SupplierScore[]>('/api/analytics/suppliers', { limit }),

  // ---------------- Agent
  agents: () => http.get<AgentInfo[]>('/api/agents'),
  runMaster: (query: string, conversationId = '', history: { query: string; answer: string }[] = []) =>
    http.post<MasterResult>('/api/agents/master/run', {
      query, conversation_id: conversationId, history,
    }),
  runAgent: (name: string, params: Record<string, unknown>) =>
    http.post<AgentResult>(`/api/agents/${name}/run`, { params }),
  agentRuns: (limit = 50, agent?: string) => http.get<AgentRunRow[]>('/api/agents/runs', { limit, agent }),

  // ---------------- 数据源
  dataSources: () => http.get<DataSourcesResponse>('/api/data-sources'),
  setMode: (mode: SourceMode, note = '') =>
    http.post<{ mode: SourceMode; available: boolean; detail: string }>('/api/data-sources/mode', { mode, note }),

  // ---------------- 队列 / 任务
  tasks: (p: { limit?: number; kind?: string; status?: string } = {}) => http.get<TaskJob[]>('/api/tasks', p),
  task: (jobNo: string) => http.get<TaskJob>(`/api/tasks/${jobNo}`),
  submitTask: (kind: string, params: Record<string, unknown> = {}) =>
    http.post<TaskJob>('/api/tasks', { kind, params }),
  cancelTask: (jobNo: string) => http.post<{ ok: boolean; job_no: string; status: string; reason: string }>(
    `/api/tasks/${jobNo}/cancel`,
  ),
  retryTask: (jobNo: string) => http.post<TaskJob>(`/api/tasks/${jobNo}/retry`),
}

export type Api = typeof api
