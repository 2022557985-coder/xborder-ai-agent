"""全局配置。

所有密钥只从环境变量 / .env 读取，不写入源码。
模型供应商通过 XBORDER_LLM_PROVIDER + BASE_URL + MODEL 切换，无需改代码。

数据库默认走生产级 PostgreSQL（psycopg3 驱动），保留 SQLite 作为单机回退。
异步任务队列走 Celery + Redis。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(PROJECT_ROOT / ".env")

# Qwen 官方 DashScope（OpenAI 兼容模式）
QWEN_DASHSCOPE_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
QWEN_DASHSCOPE_MODEL = "qwen-plus"
# 默认迁移/管理库（本机 PostgreSQL 16 监听 5433）。
# 注意：这是 Alembic 使用的连接，不是业务请求连接；业务请求见 app_db_url。
DEFAULT_DB_URL = "postgresql+psycopg://postgres@127.0.0.1:5433/xborder"
# C0.3：业务运行账号默认非超级用户。若 XBORDER_DB_URL 指向别的主机/库，
# app_db_url 会沿用其 host/port/dbname，只把用户名换成 xborder_app。
DEFAULT_APP_DB_USER = "xborder_app"

# 开发环境进程级随机密钥的存放处（不落盘、不进源码、不用于生产）
class _DevSecrets:
    pass


_dev_secrets = _DevSecrets()

# 开发环境默认放行的前端来源（Vite dev server / 打包预览 / Streamlit）。
# 这些只在本机可访问，且仅当 XBORDER_ENV 不是 production 时才会被使用。
DEFAULT_DEV_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:8501",
    "http://127.0.0.1:8501",
]


def _db_url_from(raw: str) -> str:
    """统一相对 SQLite 路径与 psycopg3 驱动名。"""
    if raw.startswith("sqlite:///") and not raw.startswith("sqlite:////"):
        # 相对路径统一锚定到项目根目录，避免受启动 cwd 影响
        rel = raw.replace("sqlite:///", "", 1)
        p = (PROJECT_ROOT / rel).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{p.as_posix()}"
    # 允许写 postgresql://user:pass@host/db，统一升级到 psycopg3 驱动
    if raw.startswith("postgresql://"):
        return raw.replace("postgresql://", "postgresql+psycopg://", 1)
    if raw.startswith("postgres://"):
        return raw.replace("postgres://", "postgresql+psycopg://", 1)
    return raw


def _db_url() -> str:
    return _db_url_from(os.getenv("XBORDER_DB_URL", DEFAULT_DB_URL))


def _redis_version(url: str) -> tuple[int, ...] | None:
    """探测 Redis 版本，连不上返回 None。"""
    try:
        import redis as _redis

        c = _redis.Redis.from_url(url, socket_connect_timeout=1.5, socket_timeout=2, protocol=2)
        info = c.info("server")
        c.close()
        raw = str(info.get("redis_version", ""))
        return tuple(int(x) for x in raw.split(".")[:2] if x.isdigit())
    except Exception:
        return None


# Celery 5.x 的 kombu Redis 传输依赖 Lua 脚本（脚本里先 TIME 再写），
# Redis 3.x 会直接拒绝（Write commands not allowed after non deterministic commands）。
REDIS_MIN_FOR_CELERY = (5, 0)


def _resolve_queue_urls(db_url: str) -> dict:
    """决定 broker / backend 用哪个后端。

    1. `XBORDER_QUEUE_BROKER_URL` 显式指定则完全按它来
    2. Redis 版本 >= 5 用 Redis（业界默认）
    3. Redis 不可用或版本过旧 → 用同一个 PostgreSQL 做 broker（kombu sqla 传输），
       并把原因写进 `note`，由 /api/queue/health 如实展示
    """
    explicit = os.getenv("XBORDER_QUEUE_BROKER_URL", "").strip()
    if explicit:
        return {
            "kind": "custom",
            "broker": explicit,
            "backend": os.getenv("XBORDER_QUEUE_BACKEND_URL", explicit).strip(),
            "note": "使用 XBORDER_QUEUE_BROKER_URL 显式指定的 broker",
        }

    redis_url = os.getenv("XBORDER_REDIS_URL", "redis://127.0.0.1:6379/0").strip()
    version = _redis_version(redis_url) if redis_url.startswith("redis") else None
    if version and version >= REDIS_MIN_FOR_CELERY:
        return {
            "kind": "redis",
            "broker": redis_url,
            "backend": os.getenv("XBORDER_QUEUE_BACKEND_URL", redis_url).strip(),
            "note": f"Redis {'.'.join(map(str, version))} 满足 Celery 要求",
        }

    if db_url.startswith("postgresql"):
        reason = (
            f"Redis 版本 {'.'.join(map(str, version))} 低于 Celery 5.x 要求（>=5.0），"
            "已自动改用 PostgreSQL 作为 broker（kombu sqla 传输）"
            if version
            else "Redis 不可达，已自动改用 PostgreSQL 作为 broker（kombu sqla 传输）"
        )
        return {
            "kind": "postgres",
            "broker": f"sqla+{db_url}",
            "backend": f"db+{db_url}",
            "note": reason,
        }

    return {
        "kind": "redis",
        "broker": redis_url,
        "backend": redis_url,
        "note": "未探测到可用 Redis，按配置直连（若无 Redis 则提交任务会失败并如实报错）",
    }


@dataclass(frozen=True)
class Settings:
    db_url: str = field(default_factory=_db_url)

    # 运行环境：development / production。
    # 生产环境下与安全相关的默认值一律"收紧"（CORS 白名单必须显式配置等）。
    environment: str = field(default_factory=lambda: os.getenv("XBORDER_ENV", "development").lower())

    # 数据模式：由数据库中的 data_source_config 覆盖，这里只是默认值
    default_data_mode: str = field(default_factory=lambda: os.getenv("XBORDER_DATA_MODE", "MOCK").upper())

    # 大模型
    llm_provider: str = field(default_factory=lambda: os.getenv("XBORDER_LLM_PROVIDER", "qwen").lower())
    llm_temperature: float = 0.2
    llm_timeout: int = field(default_factory=lambda: int(os.getenv("XBORDER_LLM_TIMEOUT", "60")))

    # 异步任务队列
    redis_url: str = field(default_factory=lambda: os.getenv("XBORDER_REDIS_URL", "redis://127.0.0.1:6379/0"))
    queue_name: str = field(default_factory=lambda: os.getenv("XBORDER_QUEUE_NAME", "xborder"))
    queue_enabled: bool = field(
        default_factory=lambda: os.getenv("XBORDER_QUEUE_ENABLED", "true").lower() in ("1", "true", "yes")
    )
    # 开发环境随 API 进程拉起内嵌 worker，不再要求手动 start_worker.bat。
    # 生产默认关闭：正式部署应独立跑 worker，API 重启不该中断在执行的长任务。
    embedded_worker: bool = field(
        default_factory=lambda: os.getenv(
            "XBORDER_EMBEDDED_WORKER",
            "false" if os.getenv("XBORDER_ENV", "development").strip().lower() in ("production", "prod")
            else "true",
        ).lower() in ("1", "true", "yes")
    )
    # worker 单任务最长执行秒数；压测/闭环都在其内
    queue_task_timeout: int = field(default_factory=lambda: int(os.getenv("XBORDER_QUEUE_TIMEOUT", "3600")))

    @property
    def queue_broker(self) -> dict:
        return _resolve_queue_urls(self.db_url)

    # ---------------- JWT / 会话安全（C0.3 / C0.4）----------------
    jwt_min_secret_length: int = 32

    @property
    def jwt_active_kid(self) -> str:
        return os.getenv("XBORDER_JWT_ACTIVE_KID", "default").strip() or "default"

    @property
    def jwt_keys(self) -> dict[str, str]:
        """kid -> secret 密钥环。

        - XBORDER_JWT_KEYS: JSON 对象，可同时保留新旧密钥用于轮换；
        - XBORDER_JWT_SECRET: 单密钥简写，视为 kid=XBORDER_JWT_ACTIVE_KID；
        - 开发环境未配置时进程级随机；生产环境缺配置抛错。
        """
        import json

        raw_ring = os.getenv("XBORDER_JWT_KEYS", "").strip()
        if raw_ring:
            try:
                parsed = json.loads(raw_ring)
            except Exception as exc:
                raise ValueError("XBORDER_JWT_KEYS 不是合法 JSON 对象") from exc
            if not isinstance(parsed, dict) or not parsed:
                raise ValueError("XBORDER_JWT_KEYS 必须是非空 JSON 对象")
            keys: dict[str, str] = {}
            for kid, secret in parsed.items():
                if not isinstance(kid, str) or not kid or not isinstance(secret, str):
                    raise ValueError("XBORDER_JWT_KEYS 的 kid 与 secret 必须是非空字符串")
                if len(secret) < self.jwt_min_secret_length:
                    raise ValueError(
                        f"JWT 密钥 kid={kid} 长度不足 {self.jwt_min_secret_length}，拒绝使用弱密钥"
                    )
                keys[kid] = secret
            return keys

        raw = os.getenv("XBORDER_JWT_SECRET", "").strip()
        if raw:
            if len(raw) < self.jwt_min_secret_length:
                raise ValueError(
                    f"JWT 密钥长度不足 {self.jwt_min_secret_length}，拒绝使用弱密钥"
                )
            return {self.jwt_active_kid: raw}

        if self.is_production:
            raise ValueError(
                "生产环境必须显式配置 XBORDER_JWT_KEYS 或 XBORDER_JWT_SECRET，禁止默认密钥"
            )
        cached = getattr(_dev_secrets, "jwt", None)
        if cached is None:
            import secrets as _secrets

            cached = _secrets.token_hex(32)
            setattr(_dev_secrets, "jwt", cached)
        return {self.jwt_active_kid: cached}

    @property
    def jwt_secret(self) -> str:
        """当前活跃密钥（兼容旧调用）。"""
        keys = self.jwt_keys
        kid = self.jwt_active_kid
        if kid not in keys:
            raise ValueError(f"活跃 JWT kid={kid} 不在密钥环中")
        return keys[kid]

    jwt_algorithm: str = "HS256"
    jwt_issuer: str = field(default_factory=lambda: os.getenv("XBORDER_JWT_ISSUER", "xborder-ai"))
    jwt_audience: str = field(default_factory=lambda: os.getenv("XBORDER_JWT_AUDIENCE", "xborder-clients"))
    jwt_access_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("XBORDER_JWT_ACCESS_TTL", "900"))
    )
    refresh_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("XBORDER_REFRESH_TTL", "1209600"))
    )

    # ---------------- 安全（P0-2 止血部分）----------------
    @property
    def is_production(self) -> bool:
        return self.environment in ("production", "prod")

    @property
    def cors_origins(self) -> list[str]:
        """允许的跨域来源白名单。

        - 只从 XBORDER_CORS_ORIGINS 读取（逗号分隔），不再有 "*" 默认值
        - 开发环境未配置时给一组本地地址，避免影响现有前端
        - 生产环境未配置就是空列表（等于禁用跨域），绝不自动放开
        - 生产环境显式配置了 "*" 直接报错，宁可起不来也不要敞开
        """
        raw = os.getenv("XBORDER_CORS_ORIGINS", "").strip()
        origins = [o.strip() for o in raw.split(",") if o.strip()] if raw else []

        if self.is_production:
            if "*" in origins:
                raise ValueError(
                    "生产环境（XBORDER_ENV=production）不允许 XBORDER_CORS_ORIGINS 包含 '*'，"
                    "请配置明确的来源，例如 https://app.example.com"
                )
            return origins
        return origins or list(DEFAULT_DEV_CORS_ORIGINS)

    @property
    def allow_mode_switch(self) -> bool:
        """是否允许调用 POST /api/data-sources/mode 切换数据模式。

        该接口没有身份认证，生产环境默认关闭；需要时显式设置
        XBORDER_ALLOW_MODE_SWITCH=1 才放开。
        """
        explicit = os.getenv("XBORDER_ALLOW_MODE_SWITCH", "").strip().lower()
        if explicit:
            return explicit in ("1", "true", "yes", "on")
        return not self.is_production

    # SP-API
    spapi_client_id: str = field(default_factory=lambda: os.getenv("SPAPI_CLIENT_ID", ""))
    spapi_client_secret: str = field(default_factory=lambda: os.getenv("SPAPI_CLIENT_SECRET", ""))
    spapi_refresh_token: str = field(default_factory=lambda: os.getenv("SPAPI_REFRESH_TOKEN", ""))
    spapi_region: str = field(default_factory=lambda: os.getenv("SPAPI_REGION", "NA"))
    spapi_use_sandbox: bool = field(
        default_factory=lambda: os.getenv("SPAPI_USE_SANDBOX", "true").lower() in ("1", "true", "yes")
    )

    # 其他平台（LIVE 预留）
    shopify_shop_domain: str = field(default_factory=lambda: os.getenv("SHOPIFY_SHOP_DOMAIN", ""))
    shopify_access_token: str = field(default_factory=lambda: os.getenv("SHOPIFY_ACCESS_TOKEN", ""))
    ebay_client_id: str = field(default_factory=lambda: os.getenv("EBAY_CLIENT_ID", ""))
    ebay_client_secret: str = field(default_factory=lambda: os.getenv("EBAY_CLIENT_SECRET", ""))
    tiktok_app_key: str = field(default_factory=lambda: os.getenv("TIKTOK_SHOP_APP_KEY", ""))
    tiktok_app_secret: str = field(default_factory=lambda: os.getenv("TIKTOK_SHOP_APP_SECRET", ""))

    # ------------------------------------------------------------ 模型端点解析
    @property
    def llm_endpoint(self) -> dict:
        """解析出当前真正可用的模型端点。

        优先级：
        1. 显式覆盖：XBORDER_LLM_BASE_URL + XBORDER_LLM_API_KEY（自建/任意中转）
        2. 供应商默认通道：qwen -> DashScope 官方；qwen 无官方 Key 时回退到
           virtaicloud 中转（复用已有的 VIRTAICLOUD_BASE_URL / VIRTAICLOUD_API_KEY）
        3. deepseek / openai 各自官方

        返回 channel / base_url / model / api_key / note，未配置时 api_key 为空串，
        调用方必须据此走确定性降级，不得编造内容。
        """
        # 显式禁用：测试与离线场景用，避免回归套件依赖外部网络与模型延迟
        if os.getenv("XBORDER_LLM_DISABLED", "").lower() in ("1", "true", "yes"):
            return {
                "channel": "disabled",
                "base_url": "",
                "model": "",
                "api_key": "",
                "note": "已通过 XBORDER_LLM_DISABLED 显式禁用大模型，Agent 走确定性模板",
            }

        base_override = os.getenv("XBORDER_LLM_BASE_URL", "").strip()
        key_override = os.getenv("XBORDER_LLM_API_KEY", "").strip()
        model_override = os.getenv("XBORDER_LLM_MODEL", "").strip()

        if base_override and key_override:
            return {
                "channel": "custom",
                "base_url": base_override,
                "model": model_override or QWEN_DASHSCOPE_MODEL,
                "api_key": key_override,
                "note": "使用 XBORDER_LLM_BASE_URL + XBORDER_LLM_API_KEY 显式指定的端点",
            }

        provider = self.llm_provider
        if provider == "qwen":
            dash_key = os.getenv("DASHSCOPE_API_KEY", "").strip()
            if dash_key:
                return {
                    "channel": "dashscope",
                    "base_url": os.getenv("DASHSCOPE_BASE_URL", QWEN_DASHSCOPE_BASE).strip(),
                    "model": model_override or os.getenv("DASHSCOPE_MODEL", QWEN_DASHSCOPE_MODEL),
                    "api_key": dash_key,
                    "note": "Qwen 官方 DashScope（OpenAI 兼容模式）",
                }
            relay_key = os.getenv("VIRTAICLOUD_API_KEY", "").strip()
            relay_base = os.getenv("VIRTAICLOUD_BASE_URL", "").strip()
            if relay_key and relay_base:
                return {
                    "channel": "qwen-relay",
                    "base_url": relay_base,
                    "model": model_override or os.getenv("VIRTAICLOUD_MODEL", "qwen3.6-27b"),
                    "api_key": relay_key,
                    "note": "未检测到 DASHSCOPE_API_KEY，回退到 virtaicloud 的 Qwen 中转通道",
                }
            return {
                "channel": "dashscope",
                "base_url": QWEN_DASHSCOPE_BASE,
                "model": model_override or QWEN_DASHSCOPE_MODEL,
                "api_key": "",
                "note": "未配置 DASHSCOPE_API_KEY（或 VIRTAICLOUD_API_KEY），大模型不可用",
            }

        mapping = {
            "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com", "deepseek-chat"),
            "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1", "gpt-4o-mini"),
        }
        if provider in mapping:
            key_name, default_base, default_model = mapping[provider]
            return {
                "channel": provider,
                "base_url": base_override or default_base,
                "model": model_override or default_model,
                "api_key": os.getenv(key_name, "").strip(),
                "note": f"{provider} 官方通道",
            }

        # 未知 provider：允许通过 XBORDER_LLM_API_KEY 兜底
        return {
            "channel": provider or "unknown",
            "base_url": base_override,
            "model": model_override,
            "api_key": key_override,
            "note": "未识别的 XBORDER_LLM_PROVIDER",
        }

    @property
    def llm_base_url(self) -> str:
        return self.llm_endpoint["base_url"]

    @property
    def llm_model(self) -> str:
        return self.llm_endpoint["model"]

    @property
    def llm_api_key(self) -> str:
        return self.llm_endpoint["api_key"]

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)

    @property
    def app_db_url(self) -> str:
        """业务请求使用的数据库连接（C0.3）。

        与 `db_url` 的区别：
        - `db_url`：Alembic / 建表 / Celery broker 使用的维护连接；
        - `app_db_url`：所有 ORM 业务读写使用的运行连接，必须是非超级用户。

        显式覆盖：XBORDER_APP_DB_URL。未设置时沿用 db_url 的 host/port/dbname，
        只把用户换成 xborder_app。SQLite 单机回退时两者相同。
        """
        if self.db_url.startswith("sqlite"):
            return self.db_url
        override = os.getenv("XBORDER_APP_DB_URL", "").strip()
        if override:
            return _db_url_from(override)
        from sqlalchemy.engine import make_url

        u = make_url(self.db_url)
        return u.set(
            username=os.getenv("XBORDER_APP_DB_USER", DEFAULT_APP_DB_USER),
            password=None,
        ).render_as_string(hide_password=False)

    @property
    def migrate_db_url(self) -> str:
        """Alembic 迁移连接，必须与业务 app_db_url 分离。

        显式覆盖：XBORDER_MIGRATE_DB_URL。未设置时沿用 db_url 的
        host/port/dbname，只把用户换成 xborder_migrate；SQLite 回退时相同。
        生产环境由 bootstrap 强制要求显式配置，不允许隐式默认。
        """
        if self.db_url.startswith("sqlite"):
            return self.db_url
        override = os.getenv("XBORDER_MIGRATE_DB_URL", "").strip()
        if override:
            return _db_url_from(override)
        from sqlalchemy.engine import make_url

        u = make_url(self.db_url)
        return u.set(
            username=os.getenv("XBORDER_MIGRATE_DB_USER", "xborder_migrate"),
            password=None,
        ).render_as_string(hide_password=False)

    @property
    def is_test_environment(self) -> bool:
        return self.environment in ("test", "testing", "development", "dev")

    @property
    def is_postgres(self) -> bool:
        return self.db_url.startswith("postgresql")

    @property
    def db_backend(self) -> str:
        return "postgresql" if self.is_postgres else "sqlite"

    @property
    def spapi_configured(self) -> bool:
        return bool(self.spapi_client_id and self.spapi_client_secret and self.spapi_refresh_token)

    def llm_summary(self) -> dict:
        ep = self.llm_endpoint
        return {
            "provider": self.llm_provider,
            "channel": ep["channel"],
            "base_url": ep["base_url"],
            "model": ep["model"],
            "api_key_set": bool(ep["api_key"]),
            "note": ep["note"],
        }

    def db_summary(self) -> dict:
        url = self.db_url
        # 隐藏密码
        if "@" in url and "//" in url:
            head, tail = url.split("//", 1)
            cred, host = tail.split("@", 1)
            if ":" in cred:
                user = cred.split(":", 1)[0]
                cred = f"{user}:***"
            safe = f"{head}//{cred}@{host}"
        else:
            safe = url
        return {"backend": self.db_backend, "url": safe, "driver": "psycopg3" if self.is_postgres else "sqlite3"}

    def queue_summary(self) -> dict:
        b = self.queue_broker
        return {
            "enabled": self.queue_enabled,
            "broker_kind": b["kind"],
            "broker": b["broker"],
            "backend": b["backend"],
            "note": b["note"],
            "queue": self.queue_name,
            "task_timeout": self.queue_task_timeout,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
