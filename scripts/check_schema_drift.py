"""ORM 模型 ↔ 数据库实际结构一致性校验（Batch B / P1-15、P1-12）。

用法：
    python scripts/check_schema_drift.py                      # 用 settings.db_url
    python scripts/check_schema_drift.py --db-url <db-url>              # 指定要校验的库
    python scripts/check_schema_drift.py --json

退出码：0 = 一致；1 = 发现差异；2 = 连不上库 / 参数错误。

比对范围（逐表逐列）：
    1. ORM 声明的表是否都存在于库中（库里的额外表如 alembic_version / celery_*
       是运行时表，不算 drift）
    2. 列集合：缺列 / 多列
    3. 列类型：按方言归一化后比较（PG 的 DOUBLE PRECISION 等价于 ORM 的 FLOAT）
    4. nullable
    5. server_default（剥掉方言带来的引号差异）
    6. CHECK 约束名集合：与 0002 / 0004 迁移逐一对齐

为什么不直接用 `alembic check`：它只比较「迁移链能否生成新 revision」，
对已经 stamp 的存量库、以及 SQLite 的 NUMERIC→REAL 退化会给出误导性结论。
这里直接读真实结构，结论可以用于验收。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.db.models import Base  # noqa: E402
from sqlalchemy import CheckConstraint  # noqa: E402


def _norm_type(type_repr: str) -> str:
    """把两个方言的等价类型名收敛到同一写法。"""
    t = str(type_repr).upper().strip()
    aliases = {
        "DOUBLE PRECISION": "FLOAT",
        "DOUBLE": "FLOAT",
        "REAL": "FLOAT",
        "TIMESTAMP WITHOUT TIME ZONE": "DATETIME",
        "TIMESTAMP": "DATETIME",
        "CHARACTER VARYING": "VARCHAR",
        "DECIMAL": "NUMERIC",
        "BOOL": "BOOLEAN",
        "INT": "INTEGER",
    }
    for src, dst in aliases.items():
        if t == src or t.startswith(src + "("):
            return t.replace(src, dst, 1)
    return t


def _norm_default(value) -> str:
    """归一化 server_default 的方言表达差异：

        PG        '0' / 'active::character varying'
        SQLite    \"'0'\" / 'active'
        ORM       0 / active

    PG 还会给字符串默认值附加 `::type` 类型转换，需要一并剥掉。
    """
    if value is None:
        return ""
    s = str(value)
    for ch in ("'", '"', "`"):
        s = s.replace(ch, "")
    if "::" in s:
        s = s.split("::", 1)[0]
    return s.strip().lower()


def check_drift(engine: Engine) -> list[str]:
    insp = inspect(engine)
    db_tables = set(insp.get_table_names())
    diffs: list[str] = []

    for table_name, table in sorted(Base.metadata.tables.items()):
        if table_name not in db_tables:
            diffs.append(f"[缺表] {table_name} 在数据库中不存在")
            continue

        db_cols = {c["name"]: c for c in insp.get_columns(table_name)}
        orm_cols = {c.name: c for c in table.columns}

        for col in sorted(set(orm_cols) - set(db_cols)):
            diffs.append(f"[缺列] {table_name}.{col} 在数据库中不存在")
        for col in sorted(set(db_cols) - set(orm_cols)):
            diffs.append(f"[多列] {table_name}.{col} 在 ORM 中未声明")

        for col in sorted(set(orm_cols) & set(db_cols)):
            d, o = db_cols[col], orm_cols[col]
            want, got = _norm_type(o.type), _norm_type(d["type"])
            if want != got:
                diffs.append(f"[类型] {table_name}.{col}: ORM={want} DB={got}")
            if bool(o.nullable) != bool(d["nullable"]):
                diffs.append(f"[nullable] {table_name}.{col}: ORM={o.nullable} DB={d['nullable']}")
            # 主键列例外：PG 会自动给 SERIAL/IDENTITY 主键挂 nextval(...) 序列，
            # ORM 从不声明它。这是方言自动行为，不是结构漂移。
            if not o.primary_key:
                ow = _norm_default(o.server_default.arg if o.server_default is not None else None)
                dw = _norm_default(d.get("default"))
                if ow != dw:
                    diffs.append(f"[默认值] {table_name}.{col}: ORM={ow!r} DB={dw!r}")

        # CHECK 约束名集合（0002 加 6+2 条，0004 加 32 条）
        orm_ck = {c.name for c in table.constraints
                  if isinstance(c, CheckConstraint) and c.name}
        try:
            db_ck = {c["name"] for c in insp.get_check_constraints(table_name) if c.get("name")}
        except NotImplementedError:  # 方言不支持反射 CHECK：留空会让下面报出缺约束
            db_ck = set()
        for name in sorted(orm_ck - db_ck):
            diffs.append(f"[缺约束] {table_name}: {name} 在数据库中不存在")
        for name in sorted(db_ck - orm_ck):
            diffs.append(f"[多约束] {table_name}: {name} 在 ORM 中未声明")

    return diffs


def main() -> int:
    ap = argparse.ArgumentParser(description="ORM 与数据库结构一致性校验")
    ap.add_argument("--db-url", default=None, help="默认取 config.settings.db_url")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出差异")
    args = ap.parse_args()

    url = args.db_url
    if not url:
        from config.settings import get_settings
        url = get_settings().db_url

    try:
        engine = create_engine(url, future=True)
        with engine.connect() as conn:
            backend = conn.dialect.name
            conn.execute(text("select 1"))
        diffs = check_drift(engine)
        engine.dispose()
    except Exception as exc:
        msg = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(msg, ensure_ascii=False) if args.json else f"连库失败: {msg['error']}")
        return 2

    if args.json:
        print(json.dumps({"ok": not diffs, "backend": backend, "db_url": url.split("@")[-1],
                          "diff_count": len(diffs), "diffs": diffs}, ensure_ascii=False, indent=2))
    else:
        print(f"数据库后端: {backend} | ORM 表数: {len(Base.metadata.tables)}")
        if diffs:
            print(f"发现 {len(diffs)} 处结构差异：")
            for d in diffs:
                print("  -", d)
        else:
            print("结构一致：表 / 列 / 类型 / nullable / 默认值 / CHECK 约束全部对齐")
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
