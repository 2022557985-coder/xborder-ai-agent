# 前端（web/）说明

React + TypeScript 的商业级后台，与 Streamlit 后台并存（Streamlit 未删除，仍在 `:8501`）。
前端只读后端数据、不做业务计算；所有口径以 API 返回为准。

---

## 1. 技术栈

| 层 | 选型 |
|---|---|
| 框架 | React 18.3 + TypeScript 5.7 + Vite 6 |
| 样式 | Tailwind 3.4 + CSS 变量 Design Token（`--canvas / --surface / --ink / --brand / --success ...`） |
| 组件 | 自建 shadcn 风格原语（Button / Card / Input / Select / Badge / Progress / Drawer / Modal / Toast / DataTable） |
| 图标 | lucide-react |
| 图表 | Recharts（面积+折线用 `ComposedChart`，环形/柱状/迷你趋势封装在 `components/charts`） |
| 路由 | React Router v7（`BrowserRouter` + 懒加载 + `Suspense`） |

## 2. 启动

```bash
# 1) 后端（必须在线，前端全部数据来自它）
uvicorn app.api.main:app --host 127.0.0.1 --port 8000

# 2) 前端
cd web
npm install
npm run dev      # http://localhost:5173
npm run build    # 产物在 web/dist
npx tsc --noEmit # 类型检查
```

`vite.config.ts` 已配 `/api`、`/docs` 代理到 `127.0.0.1:8000`，无需在前端配跨域。

## 3. 目录

```
web/src/
├── lib/
│   ├── api/client.ts        统一 http 封装（ApiError.friendly 做错误分档文案）
│   ├── api/endpoints.ts     一个函数对应一个后端路由，页面只调这里
│   ├── api/types.ts         按真实响应手写的 DTO，禁止 any
│   ├── derive.ts            派生计算（趋势分桶、环比、AI 建议规则、广告汇总）
│   ├── hooks.ts             useAsync / useDebounced / usePersistentState / usePolling
│   ├── nav.ts               8 个分组 27 个页面的路由表（与 App.tsx 一一对应）
│   ├── notifications.ts     通知中心（库存/订单/任务/队列/模型）
│   └── markdown.tsx         轻量 Markdown 渲染（表格带横向对比条）
├── components/
│   ├── layout/              AppShell（含错误边界）、Sidebar、TopBar、GlobalSearch、PageHeader
│   ├── ui/                  primitives（原语）、overlay（Toast/Modal/Drawer/Dropdown）、table（DataTable）
│   ├── charts/              TrendChart / Sparkline / BarList / DonutChart / ColumnChart
│   └── domain/              KpiCard / InsightCard / StatusPill / ModeBadge / MetricRow / LevelBar
└── pages/                   27 个页面 + dashboard 子组件
```

**约定**：页面不直接 `fetch`，不出现 `any`；所有请求走 `lib/api/endpoints.ts`。

## 4. 页面清单（8 组 27 页）

| 分组 | 页面 |
|---|---|
| 工作台 | 总览 Dashboard、AI 助手、任务中心 |
| 市场与选品 | 市场分析、竞品分析、AI 智能选品、商品数据库 |
| 供应链 | 供应商管理、采购管理、成本分析 |
| 商品管理 | 商品列表、Listing 优化、商品发布管理 |
| 营销管理 | 广告管理、营销分析、关键词研究 |
| 订单与履约 | 订单管理、库存管理、物流管理、售后管理 |
| 经营分析 | 财务中心、利润分析、经营报表（对账 + 压测） |
| 系统管理 | 数据源管理、Agent 管理、模型配置、系统设置 |

## 5. 数据模式与「不造假」约束

- 顶栏常驻 `ModeBadge`：`MOCK` 用警告色 + 呼吸点，Hint 明确写「不代表真实业绩」。
- Dashboard 在 MOCK 下有黄色横幅 + 链接到数据源页。
- 数据源页可切四种模式；不可用模式按钮禁用，并显示后端返回的缺失环境变量。
- 未接入的能力（如关键词搜索量、广告平台实时出价）**不展示占位数字**，页面直接写明「未接入」。

## 6. 交互真实性

| 交互 | 实现 |
|---|---|
| 页面切换 | React Router，27 条路由全部挂载，懒加载 + 骨架占位 |
| 全局搜索 | ⌘K / Ctrl+K，页面 + 商品（`/api/products` 关键词）+ Agent，最近访问持久化 |
| 筛选 / 排序 / 分页 | `DataTable` 内置（10/20/50/100 每页），服务端分页在商品数据库页 |
| 详情抽屉 | 订单、商品、供应商、广告、选品、采购、Agent 运行结果等 |
| 确认弹窗 | 上架/下架、数据模式切换、提交任务、撤销任务 |
| Toast | 所有写操作与 Agent 调用都有成功/失败反馈 |
| 状态持久化 | 侧栏折叠、趋势口径、筛选条件走 `localStorage`（`cbai:` 前缀） |
| 加载/错误/空态 | `Skeleton` / `ErrorState`（带重试）/ `EmptyState`（带动作） |
| 页面级容错 | `PageErrorBoundary`：单页崩溃只替换内容区，侧栏仍可用 |

## 7. 响应式

- 桌面 1600 / 1280：12 栅格，侧栏 248px 可折叠到 68px。
- 平板 768~1024：栅格降为 1~2 列。
- 手机 390：侧栏改为抽屉，顶栏只留汉堡 + 搜索图标 + MOCK 徽标。
- 26 个路由在 390px 下均无横向溢出（`document.scrollWidth === clientWidth` 已逐页验证）。

## 8. 字号刻度

后台信息密度高，但最小字号不能低于 12px。`tailwind.config.js` 的 `fontSize` 已整体上调一档：

| 类名 | 原值 | 现值 | 典型用途 |
|---|---|---|---|
| `text-2xs` | 11px | **12px / 17px** | 表格脚注、辅助说明、徽标 |
| `text-xs` | 12px | **13px / 19px** | 表格正文、表单、按钮 |
| `text-sm` | 13px | **14px / 21px** | 卡片标题、正文段落 |
| `text-base` | 14px | **15px / 23px** | 页面副标题 |
| `text-xl` | 20px | **21px / 29px** | 页面主标题 |
| `text-2xl` | 24px | **26px / 34px** | KPI 主数值 |

配套改动：
- `body` 基准字号 15px；Recharts 轴标签 12px。
- 侧栏、Kbd、Chip、Tab 计数等原 10px 硬编码统一提到 11px；页面正文里的 10px 全部改用 `text-2xs`。
- 字号上调后重新验证：26 个路由在 390px 下仍无横向溢出，控制台 0 error。

## 9. 已知取舍

- 关键词的搜索量/竞争度、广告平台实时出价、平台真实授权：均未接入，页面显式标注。
- Agent 单次运行可能耗时 50~90 秒（取决于大模型通道），前端有计时与阶段提示，不做假进度。
- `web/dist` 为构建产物，不入版本库。
