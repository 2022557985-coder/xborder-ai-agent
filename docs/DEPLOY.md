# 部署说明

## 1. 本地 Windows（推荐，当前验证环境）

### 前置
- Python 3.10+（本项目在 3.13.14 上验证）
- **PostgreSQL 16**（本机装好，监听 5433，库名 `xborder`；不想装可回退 SQLite）
- **Redis**（默认 6379，用于异步队列；只想同步跑可关掉队列）
- 无需 Docker、无需 GPU、无需外网（除可选的大模型调用）

### 步骤

```bash
cd xborder_ai
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

copy .env.example .env
# 按需编辑 .env：XBORDER_DB_URL / XBORDER_REDIS_URL / DASHSCOPE_API_KEY

# PostgreSQL 建库（只需一次）
"C:\Program Files\PostgreSQL\16\bin\createdb.exe" -h 127.0.0.1 -p 5433 -U postgres xborder
# 或用 psql：CREATE DATABASE xborder ENCODING 'UTF8' TEMPLATE template0;

python scripts/init_db.py --reset      # 建表 + 生成模拟数据（约 7 秒）
python scripts/validate_data.py        # 13 项对账，应全部 PASS
```

启动三个进程（分别开一个终端）：

```bash
python scripts/run_worker.py   # Celery worker（长任务/异步队列）
start_api.bat                  # 或  uvicorn app.api.main:app --port 8000
start_ui.bat                   # 或  streamlit run streamlit_app.py
```

- 后台：http://localhost:8501
- API 文档：http://127.0.0.1:8000/docs
- 队列健康：http://127.0.0.1:8000/api/queue/health

### 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `connection refused` 连 PG | PG 未启动/端口不对 | 服务默认监听 **5433**；`XBORDER_DB_URL` 里端口要一致 |
| `password authentication failed` | pg_hba 要求密码 | 连接串写成 `postgresql+psycopg://user:pass@host:5433/xborder` |
| 对账报 `GroupingError` | 在 PG 上跑了旧的 GROUP BY 写法 | 已修（`reconciler.check_inventory_balance`），拉最新代码 |
| `database is locked` | 回退到 SQLite 且多进程写 | 只跑一个写进程；已开启 WAL，读不受影响 |
| 提交任务返回 503 | Redis 不通 | 启动 Redis；或设 `XBORDER_QUEUE_ENABLED=false` 改同步 |
| 任务一直 `queued` | 没有 worker | `python scripts/run_worker.py` |
| `daemonic processes are not allowed to have children` | Windows 用了 prefork 池 | 必须 `--pool=solo`（`run_worker.py` 已默认） |
| Agent 全是模板文案 | 未配置大模型 Key | 正常降级，`.env` 填 `DASHSCOPE_API_KEY` 或 `VIRTAICLOUD_API_KEY` 后重启 |
| 模型报 402 | 账户余额不足 | 充值或换供应商（改 `XBORDER_LLM_PROVIDER/BASE_URL/MODEL`） |
| 模型调用很慢（~90s） | 当前走 Qwen 中转通道 | 配官方 `DASHSCOPE_API_KEY` 可明显更快；或把任务交异步队列 |
| 端口占用 | 8000/8501 被占 | `--port` 换端口 |
| 中文乱码（终端） | Windows 终端编码 | `chcp 65001`，或直接用浏览器看后台 |

## 2. Docker

```bash
docker compose up -d --build
# 后台 http://localhost:8501 ，API http://localhost:8000/docs
```

`docker-compose.yml` 中两个服务共用 `./data` 卷（SQLite 文件），首次启动需初始化：

```bash
docker compose exec api python scripts/init_db.py --reset
```

注意：SQLite 不适合多副本横向扩展，生产化建议换 PostgreSQL（改 `XBORDER_DB_URL` 即可，ORM 层无需改动）。

## 3. Linux 服务器

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/init_db.py --reset
# systemd 示例
sudo tee /etc/systemd/system/xborder-api.service >/dev/null <<'EOF'
[Unit]
Description=xborder api
After=network.target
[Service]
WorkingDirectory=/opt/xborder_ai
ExecStart=/opt/xborder_ai/.venv/bin/uvicorn app.api.main:app --host 0.0.0.0 --port 8000
Restart=always
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl enable --now xborder-api
```

后台服务建议加 Nginx 反向代理 + Basic Auth，不要直接暴露公网（后台无鉴权体系）。

## 4. 定时任务建议

耗时任务建议走异步队列而不是直接打同步接口：

```bash
curl -X POST http://127.0.0.1:8000/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"kind":"master_agent","params":{"query":"做一次经营诊断"}}'
```

| 任务 | 频率 | 方式 |
|---|---|---|
| 数据对账 | 每日 | `POST /api/tasks` kind=`reconcile` |
| 库存预警 | 每 4 小时 | `/api/inventory/alerts` |
| 经营日报 | 每日 08:00 | `POST /api/tasks` kind=`master_agent` |
| 广告优化建议 | 每日 | `POST /api/tasks` kind=`specialist_agent`（agent=marketing） |

Windows 计划任务 / Linux cron 只需 `curl` 上述接口，不必关心任务跑多久。

## 5. 生产化改造进度

已做（v0.2.0）：

1. **数据库**：SQLite → **PostgreSQL 16 + psycopg3**，连接池、`pool_pre_ping`、方言自动分流；
   迁移中修掉了 SQLite 放行、PG 严格禁止的隐式 GROUP BY 问题。详见 `docs/QUEUE_AND_DB.md`。
2. **异步队列**：闭环/压测/Master/专业 Agent/对账/数据重建全部入 **Celery + Redis**；
   作业状态落 `task_jobs` 表，接口提供提交/轮询/撤销。Windows 用 solo 池。
3. **大模型**：默认供应商换成 **Qwen**（DashScope 官方优先，无 Key 时回退 virtaicloud 中转），
   仍走 OpenAI 兼容协议，换供应商只改 `.env`。

仍未做（上线前必须补）：

1. 鉴权与多租户：后台与 API 目前无登录，仅限本机/内网使用。
2. 迁移脚本：表结构由 `Base.metadata.create_all` 创建，尚未生成 Alembic 版本化迁移。
3. 对象存储：图片、报告、日志落本地磁盘，应改 S3/OSS。
4. 密钥管理：`.env` → 密钥管理服务（KMS/Vault）。
5. 监控：请求日志已有，缺指标（Prometheus）与告警；worker 队列积压需接入监控。
6. 高可用：PG 单实例、单 worker（solo 池单并发），无主从、无读写分离、无并发压测。
7. Docker compose 未实跑（本机 Docker Desktop 未启动）。
