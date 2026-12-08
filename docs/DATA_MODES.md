# 数据模式接入指南

四种模式共用一套 DTO 与 10 个标准接口：`get_products / get_product_details / get_competitors /
get_reviews / get_suppliers / get_orders / get_inventory / get_shipments /
get_advertising_data / get_financial_data`。

切换方式：
- 后台「20 数据源管理」
- 或 `POST /api/data-sources/mode {"mode":"PUBLIC"}`
- 或 `app.adapters.set_mode("PUBLIC")`

**切换只影响取数适配器，不改动业务表**：切换前后经营读数完全一致（`tests/test_adapters.py::test_mode_switch_keeps_business_data`）。

---

## 1. MOCK（默认，完整可用）

本地 SQLite，由 `app/db/generator.py` 生成：

```bash
python scripts/init_db.py --reset --seed 42 --products 500 --orders 3000
```

- 数据量：500 SKU（40 在售）/ 1000 竞品 / 3000 订单 / 2000 客户 / 1000 评论 / 10 广告活动 / 12200+ 财务流水
- 时间轴：2026-05-25 ~ 2026-11-20，按天推演，含采购提前期、物流时效、退款回库
- 一致性：13 项对账全部通过

**注意**：这是模拟环境，竞品价格/BSR/评论均按分布生成，不能用于真实选品决策。

---

## 2. PUBLIC（公开数据集）

业务主数据仍取本地库，研究类数据取公开数据集——避免把历史公开数据混进经营口径。

### 2.1 Amazon Reviews 2023

来源：https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023

方式 A（推荐，本地文件，避免重复下载）：

```bash
# 下载某一品类，例如 Electronics
# 放到 data/public/Electronics.jsonl（或 .jsonl.gz）
python -c "from app.adapters.public_source import AmazonReviewsReader; \
r=AmazonReviewsReader(); print([x.rating for x in r.iter_reviews('Electronics', limit=5)])"
```

方式 B（HF 直连流式读取，不落盘）：不提供本地文件时自动走
`https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/resolve/main/raw/review_categories/{品类}.jsonl`，
逐行解析，读够 `limit` 条即中断连接。

实现要点：
- 逐行 `yield`，支持 `.gz` 增量解压，**不会把整个文件读进内存**
- 字段清洗：`asin/parent_asin`、`rating`、`title/text`（截断 1200 字符）、`verified_purchase`、`helpful_vote`、`timestamp(ms)`
- 元信息：`is_mock=False`、`confidence=0.85`、`data_source=amazon_reviews_2023`、`collected_at=读取时刻`
- 明确标注「历史公开数据，不代表当前实时市场」

### 2.2 Olist 巴西电商

来源：https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

```bash
mkdir -p data/public/olist
# 把 olist_orders_dataset.csv / olist_order_items_dataset.csv 等放入该目录
python -c "from app.adapters.public_source import OlistImporter; \
o,r=OlistImporter().import_dir('data/public/olist', limit=100); print(r.model_dump())"
```

- 自动识别列名（兼容 `order_purchase_timestamp` 等原始列名与常见别名）
- 清洗规则：缺 `order_id` / 时间不可解析 / 无明细 的行会被丢弃并计入 `drop_reasons`
- 状态映射：`delivered→delivered`、`shipped→in_transit`、`canceled→cancelled` 等
- 币种：BRL，按 `1 BRL ≈ 0.19 USD` 折算并标注为估算
- **这是巴西电商 2016-2018 数据，不是 Amazon 数据**，仅用于订单/物流/售后流程测试

---

## 3. SANDBOX（Amazon SP-API）

官方文档：https://developer-docs.amazon.com/sp-api/

已实现：
- LWA（OAuth2 refresh_token → access_token，带缓存与过期控制）
- AWS SigV4 签名（纯函数实现，可离线单测）
- 令牌桶限流，按 operation 配置文档中的典型速率（如 getOrders 0.0167 rps / burst 20）
- 请求日志：`data/logs/spapi_requests.jsonl`（请求、状态码、耗时、限流等待、RequestId）
- 6 组接口封装：Orders / Catalog Items / Listings Items / Inventory / Finances / Reports
- `dry_run()`：无凭证也能看将要发出的请求（方法、URL、参数、限流额度）

配置（`.env`）：

```
SPAPI_CLIENT_ID=amzn1.application-oa2-client.xxx
SPAPI_CLIENT_SECRET=xxx
SPAPI_REFRESH_TOKEN=Atzr|xxx
SPAPI_REGION=NA          # NA / EU / FE
SPAPI_USE_SANDBOX=true
```

**没有凭证时的行为**：所有请求抛 `NotConfiguredError`，并列出缺哪几个变量、如何申请。绝不会返回伪造数据。

```bash
python -c "from app.adapters.sandbox_source import SpApiClient; \
c=SpApiClient(); print(c.status()); print(c.dry_run('getOrders', query={'MarketplaceIds':'ATVPDKIKX0DER'}))"
```

说明：即使只用 Sandbox，也需要有效的开发者应用凭证（client_id/secret + refresh_token），这是 Amazon 的硬性要求。

---

## 4. LIVE（真实店铺，当前禁用）

已预留四个平台的配置项与状态检查：

| 平台 | 必需环境变量 | 文档 |
|---|---|---|
| Amazon SP-API | `SPAPI_CLIENT_ID` `SPAPI_CLIENT_SECRET` `SPAPI_REFRESH_TOKEN` | developer-docs.amazon.com/sp-api |
| Shopify | `SHOPIFY_SHOP_DOMAIN` `SHOPIFY_ACCESS_TOKEN` | shopify.dev/docs/api/admin-rest |
| eBay | `EBAY_CLIENT_ID` `EBAY_CLIENT_SECRET` | developer.ebay.com/docs |
| TikTok Shop | `TIKTOK_SHOP_APP_KEY` `TIKTOK_SHOP_APP_SECRET` | partner.tiktokshop.com/doc |

当前任何调用都抛 `NotAvailableError`，`status().available=False`。

开启真实接入前必须完成：
1. 平台侧 OAuth 授权与店铺绑定，确认权限范围（订单、库存、Listing 读写）
2. 写入操作改为「预览 → 人工确认 → 提交」两步，禁止自动改价/自动上架
3. 增加幂等键与失败重试，避免重复下单/重复发货
4. 合规审查：个人信息（买家姓名地址）最小化存储、加密与留存期限
