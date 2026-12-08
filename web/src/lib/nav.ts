import {
  BarChart3, Binary, Boxes, Calculator, ClipboardList, Cpu, Database, FileBarChart,
  Globe2, LayoutDashboard, ListChecks, Megaphone, Package, PieChart, Plug, RotateCcw,
  Search, Settings, ShoppingCart, Sparkles, Store, Truck, Undo2, Users, Wallet, Wand2,
  type LucideIcon,
} from 'lucide-react'

export interface NavItem {
  key: string
  label: string
  path: string
  icon: LucideIcon
  /** 页面副标题，用于面包屑与页面头 */
  subtitle?: string
  /** 该页面依赖的主要后端接口，方便排查 */
  apis?: string[]
}

export interface NavGroup {
  key: string
  label: string
  items: NavItem[]
}

export const NAV_GROUPS: NavGroup[] = [
  {
    key: 'workspace',
    label: '工作台',
    items: [
      { key: 'dashboard', label: '总览 Dashboard', path: '/', icon: LayoutDashboard, subtitle: '经营全景与 AI 洞察', apis: ['/api/overview'] },
      { key: 'assistant', label: 'AI 助手', path: '/assistant', icon: Sparkles, subtitle: '多 Agent 协同对话', apis: ['/api/agents/master/run'] },
      { key: 'tasks', label: '任务中心', path: '/tasks', icon: ListChecks, subtitle: '异步任务与队列', apis: ['/api/tasks', '/api/queue/health'] },
    ],
  },
  {
    key: 'discovery',
    label: '市场与选品',
    items: [
      { key: 'market', label: '市场分析', path: '/market', icon: Globe2, subtitle: '站点规模与趋势', apis: ['/api/overview'] },
      { key: 'competitors', label: '竞品分析', path: '/competitors', icon: Binary, subtitle: '竞品价格与排名', apis: ['/api/products/{id}'] },
      { key: 'selection', label: 'AI 智能选品', path: '/selection', icon: Wand2, subtitle: 'AI 候选商品评分', apis: ['/api/agents/product_selection/run'] },
      { key: 'product-db', label: '商品数据库', path: '/product-db', icon: Database, subtitle: '全量 SKU 检索', apis: ['/api/products'] },
    ],
  },
  {
    key: 'supply',
    label: '供应链',
    items: [
      { key: 'suppliers', label: '供应商管理', path: '/suppliers', icon: Users, subtitle: '比价与交付能力', apis: ['/api/suppliers', '/api/analytics/suppliers'] },
      { key: 'purchasing', label: '采购管理', path: '/purchasing', icon: ShoppingCart, subtitle: '补货建议与采购测算', apis: ['/api/inventory/alerts', '/api/suppliers/advice/{id}'] },
      { key: 'cost', label: '成本分析', path: '/cost', icon: Calculator, subtitle: '单件成本结构拆解', apis: ['/api/profit'] },
    ],
  },
  {
    key: 'catalog',
    label: '商品管理',
    items: [
      { key: 'products', label: '商品列表', path: '/products', icon: Package, subtitle: 'SKU 与利润率', apis: ['/api/products'] },
      { key: 'listing', label: 'Listing 优化', path: '/listing', icon: FileBarChart, subtitle: 'AI 内容工作台', apis: ['/api/agents/listing/run', '/api/products/{id}/listing-check'] },
      { key: 'publishing', label: '商品发布管理', path: '/publishing', icon: Store, subtitle: '上架状态与检查', apis: ['/api/products', '/api/products/{id}/publish'] },
    ],
  },
  {
    key: 'marketing',
    label: '营销管理',
    items: [
      { key: 'ads', label: '广告管理', path: '/ads', icon: Megaphone, subtitle: 'ACOS / ROAS 与活动', apis: ['/api/analytics/ads'] },
      { key: 'marketing-analysis', label: '营销分析', path: '/marketing-analysis', icon: BarChart3, subtitle: '投放效率与建议', apis: ['/api/analytics/ads', '/api/agents/marketing/run'] },
      { key: 'keywords', label: '关键词研究', path: '/keywords', icon: Search, subtitle: 'AI 关键词与搜索词', apis: ['/api/agents/listing/run'] },
    ],
  },
  {
    key: 'fulfillment',
    label: '订单与履约',
    items: [
      { key: 'orders', label: '订单管理', path: '/orders', icon: ClipboardList, subtitle: '订单状态与异常', apis: ['/api/orders', '/api/orders-anomalies'] },
      { key: 'inventory', label: '库存管理', path: '/inventory', icon: Boxes, subtitle: '可售天数与预警', apis: ['/api/inventory/alerts'] },
      { key: 'logistics', label: '物流管理', path: '/logistics', icon: Truck, subtitle: '承运商与时效', apis: ['/api/logistics/carriers'] },
      { key: 'after-sales', label: '售后管理', path: '/after-sales', icon: Undo2, subtitle: '退款原因与处理', apis: ['/api/overview', '/api/orders-anomalies'] },
    ],
  },
  {
    key: 'analytics',
    label: '经营分析',
    items: [
      { key: 'finance', label: '财务中心', path: '/finance', icon: Wallet, subtitle: '损益与费用结构', apis: ['/api/finance/pnl'] },
      { key: 'profit', label: '利润分析', path: '/profit', icon: PieChart, subtitle: '单件经济与定价', apis: ['/api/profit', '/api/profit/{id}'] },
      { key: 'reports', label: '经营报表', path: '/reports', icon: RotateCcw, subtitle: '对账与压测报告', apis: ['/api/reconciliation', '/api/stress-test'] },
    ],
  },
  {
    key: 'system',
    label: '系统管理',
    items: [
      { key: 'data-sources', label: '数据源管理', path: '/data-sources', icon: Plug, subtitle: '四种数据模式', apis: ['/api/data-sources'] },
      { key: 'agents', label: 'Agent 管理', path: '/agents', icon: Cpu, subtitle: 'Agent 与执行日志', apis: ['/api/agents', '/api/agents/runs'] },
      { key: 'models', label: '模型配置', path: '/models', icon: Binary, subtitle: '大模型通道', apis: ['/api/health'] },
      { key: 'settings', label: '系统设置', path: '/settings', icon: Settings, subtitle: '数据库与运行时', apis: ['/api/health', '/api/reconciliation'] },
    ],
  },
]

export const ALL_ITEMS: NavItem[] = NAV_GROUPS.flatMap((g) => g.items)

export function findItemByPath(path: string): { item: NavItem; group: NavGroup } | null {
  for (const g of NAV_GROUPS) {
    const item = g.items.find((i) => i.path === path)
    if (item) return { item, group: g }
  }
  return null
}

export const PAGE_TITLES: Record<string, string> = Object.fromEntries(
  ALL_ITEMS.map((i) => [i.path, i.label]),
)
