import * as React from 'react'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { AppShell } from './components/layout/AppShell'
import NotFound from './pages/NotFound'
import { initJobs } from './lib/jobs'

/**
 * 路由表：与 lib/nav.ts 的 27 个页面一一对应。
 * 全部走懒加载，首屏只加载 Dashboard 所需代码；新增页面时两边同时补。
 */
const Dashboard = React.lazy(() => import('./pages/Dashboard'))
const Assistant = React.lazy(() => import('./pages/Assistant'))
const Tasks = React.lazy(() => import('./pages/Tasks'))

const Market = React.lazy(() => import('./pages/Market'))
const Competitors = React.lazy(() => import('./pages/Competitors'))
const Selection = React.lazy(() => import('./pages/Selection'))
const ProductDb = React.lazy(() => import('./pages/ProductDb'))

const Suppliers = React.lazy(() => import('./pages/Suppliers'))
const Purchasing = React.lazy(() => import('./pages/Purchasing'))
const Cost = React.lazy(() => import('./pages/Cost'))

const Products = React.lazy(() => import('./pages/Products'))
const Listing = React.lazy(() => import('./pages/Listing'))
const Publishing = React.lazy(() => import('./pages/Publishing'))

const Ads = React.lazy(() => import('./pages/Ads'))
const MarketingAnalysis = React.lazy(() => import('./pages/MarketingAnalysis'))
const Keywords = React.lazy(() => import('./pages/Keywords'))

const Orders = React.lazy(() => import('./pages/Orders'))
const Inventory = React.lazy(() => import('./pages/Inventory'))
const Logistics = React.lazy(() => import('./pages/Logistics'))
const AfterSales = React.lazy(() => import('./pages/AfterSales'))

const Finance = React.lazy(() => import('./pages/Finance'))
const Profit = React.lazy(() => import('./pages/Profit'))
const Reports = React.lazy(() => import('./pages/Reports'))

const DataSources = React.lazy(() => import('./pages/DataSources'))
const Agents = React.lazy(() => import('./pages/Agents'))
const Models = React.lazy(() => import('./pages/Models'))
const Settings = React.lazy(() => import('./pages/Settings'))

const PAGES: { path: string; el: React.ReactNode }[] = [
  // 工作台
  { path: '/', el: <Dashboard /> },
  { path: '/assistant', el: <Assistant /> },
  { path: '/tasks', el: <Tasks /> },
  // 市场与选品
  { path: '/market', el: <Market /> },
  { path: '/competitors', el: <Competitors /> },
  { path: '/selection', el: <Selection /> },
  { path: '/product-db', el: <ProductDb /> },
  // 供应链
  { path: '/suppliers', el: <Suppliers /> },
  { path: '/purchasing', el: <Purchasing /> },
  { path: '/cost', el: <Cost /> },
  // 商品管理
  { path: '/products', el: <Products /> },
  { path: '/listing', el: <Listing /> },
  { path: '/publishing', el: <Publishing /> },
  // 营销管理
  { path: '/ads', el: <Ads /> },
  { path: '/marketing-analysis', el: <MarketingAnalysis /> },
  { path: '/keywords', el: <Keywords /> },
  // 订单与履约
  { path: '/orders', el: <Orders /> },
  { path: '/inventory', el: <Inventory /> },
  { path: '/logistics', el: <Logistics /> },
  { path: '/after-sales', el: <AfterSales /> },
  // 经营分析
  { path: '/finance', el: <Finance /> },
  { path: '/profit', el: <Profit /> },
  { path: '/reports', el: <Reports /> },
  // 系统管理
  { path: '/data-sources', el: <DataSources /> },
  { path: '/agents', el: <Agents /> },
  { path: '/models', el: <Models /> },
  { path: '/settings', el: <Settings /> },
]

export default function App() {
  // 后台任务轮询在模块级运行：切页面/刷新都不中断已提交的 Agent 任务
  React.useEffect(() => { initJobs() }, [])
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes>
        <Route element={<AppShell />}>
          {PAGES.map((p) => (
            <Route key={p.path} path={p.path} element={p.el} />
          ))}
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
