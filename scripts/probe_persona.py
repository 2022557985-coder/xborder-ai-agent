"""模拟真实使用者提问，端到端跑 Master Agent。

两类人：
- 普通使用者：不懂电商术语，问得短、口语化、常带「咋样/够不够/是不是」
- 运营：带缩写（ACOS/ROAS/P&L）、目标导向、常把两件事放一句里

输出刻意压成一行一条，便于判断「答得对不对」，而不是只看有没有返回。
用法：python scripts/probe_persona.py [lay|ops|hard|fresh|facet|follow|all]
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "http://127.0.0.1:8000/api/agents/master/run"
OUT = Path(__file__).resolve().parents[1] / "data" / "persona_probe.json"

# (标签, 问题)
LAY = [
    ("生意咋样", "最近生意咋样啊"),
    ("货够不够", "货还够卖不"),
    ("快卖完", "是不是有东西快卖完了"),
    ("谁最好卖", "哪个卖得最好啊"),
    ("赚多少", "这个月赚了多少"),
    ("有没有亏本", "有没有亏本的东西"),
    ("快递慢", "快递是不是变慢了"),
    ("退货多", "最近退货多不多"),
    ("广告花多", "广告是不是花太多了"),
    ("上新品", "我想上点新品，卖啥好啊"),
    ("打招呼", "你好"),
    ("在吗", "在吗"),
]

OPS = [
    ("acos高", "ACOS 有点高，咋整"),
    ("周转天数", "库存周转多少天"),
    ("补货", "哪几个 SKU 要补货"),
    ("调价", "给我个调价建议"),
    ("供应商", "供应商哪家靠谱"),
    ("退款率", "退款率多少"),
    ("广告+库存", "广告和库存一起看看"),
    ("listing问题", "listing 有啥问题"),
    ("模糊指代", "这个 SKU 还能赚钱吗"),
    ("p&l", "这个月 P&L 怎么样"),
    ("保本价", "帮我看下 XB-00017 的保本价"),
    ("差评", "十万火急，有个差评怎么办"),
    ("错别字", "库存周传天数是多少"),
    ("中英混", "listing 标题能不能再优化下"),
]

FOLLOW = [
    ("第一问", "哪个卖得最好啊"),
    ("第二问-序数", "那第二个呢"),
    ("第三问-换站", "换成 US 站呢"),
]

# 刻意写一批训练语料里没有的说法：不说术语、不带业务名词、甚至语义要绕一下。
# 这一组才是「通用性」的真实证据 —— 前三组多少沾了训练分布的光。
HARD = [
    ("挣钱了没", "这周挣着钱了吗"),
    ("店有毛病", "我这店是不是有啥毛病"),
    ("比上周", "跟上周比好点没"),
    ("压着的货", "压着的那批货咋处理"),
    ("单子不动", "单子老是不动是咋回事"),
    ("老外吐槽", "老外给差评说啥了"),
    ("还能上几款", "我还能再上几个款"),
    ("点进来的人", "这链接点进来的人多吗"),
    ("别人家价格", "别人家这个卖多少钱"),
    ("一周没动", "急！有个单子一周没动了"),
]

# 干净留出：写在这里的说法**永不加入训练语料**，只在最终验收时跑一次。
# 上面三组在迭代过程中被当作错例补过数据，指标已经不纯了；这组用来给一个
# 不受「考完补课」影响的数字。
FRESH = [
    ("白忙活", "这个月是不是白忙活了"),
    ("路上飘着", "哪几单还在路上飘着"),
    ("该砍的款", "手头这几款哪个该砍"),
    ("客人骂啥", "客人骂我们啥了"),
    ("堆着会烂", "货堆那儿会不会放坏"),
    ("厂里靠得住", "厂里那边靠得住吗"),
    ("还能干吗", "这买卖还能干下去吗"),
    ("打水漂", "广告投的钱打水漂没"),
]

# facet 头留出组：这些句子既不进训练语料，也不进 facet 的留出集（FACET_TEST）。
# 用于验收「问的是哪一面」是不是真的学到了语义，而不是记住了几个词。
# 注意：HARD / FRESH 里那几条「该砍 / 还能干吗 / 比上周 / 压着的货」后来
# 被写进了 facet 训练种子，已经不算干净留出，别再拿它们的分数当泛化证据。
FACET_FRESH = [
    ("留着没意思", "这几个里哪个留着没意思"),
    ("撑一阵", "生意还能撑一阵吗"),
    ("上礼拜", "跟上礼拜比是不是差了"),
    ("一直压着", "哪些货一直压着没出"),
    ("做一单赔一单", "有没有做一单赔一单的"),
    ("出货最猛", "出货最猛的是哪个"),
    ("快没货", "哪些快没货了得补"),
    ("该咋弄", "这事该咋弄"),
]

# 无域名词的干净留出：句子里没有「商品/SKU/利润/库存/店铺」这类名词，
# 只靠语气和动词判断域与面。写完就不再改，用来验收这次补的语料是不是泛化。
FRESH2 = [
    ("出得最快", "哪个走得最快"),
    ("不打算留", "不打算留的是哪几个"),
    ("干一单亏一次", "干一单亏一次的有没有"),
    ("折腾半天", "折腾半天落着钱没"),
    ("最近不行了", "最近是不是不行了"),
    ("跟早先比", "跟早先比有没有起色"),
    ("上游掉链子", "上游别掉链子吧"),
    ("挑个出得最快", "这几个里挑个出得最快的"),
]

NO_NUM = ("暂无", "没有记录", "无法", "这项", "第六项")


def call(query: str, cid: str = "", history: list | None = None) -> dict:
    body = json.dumps({"query": query, "conversation_id": cid, "history": history or []}).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            d = json.loads(r.read().decode())
    except Exception as exc:  # 网络/超时也要留证据
        return {"query": query, "error": f"{type(exc).__name__}: {exc}", "elapsed": round(time.time() - t0, 1)}
    ans = d.get("answer") or {}
    direct = (d.get("direct") or "").strip()
    intent = d.get("intent") or ""
    flags: list[str] = []
    if not direct:
        flags.append("空答")
    else:
        has_num = bool(re.search(r"\d", direct))
        if not has_num and d.get("answer_kind") != "list":
            flags.append("无数字")
        if any(w in direct for w in NO_NUM):
            flags.append("疑似搪塞")
    if intent in ("error", ""):
        flags.append("编排失败")
    if intent == "out_of_scope" and len(query) > 6:
        flags.append("越界误判")
    if d.get("failed"):
        flags.append("有Agent失败")
    el = round(time.time() - t0, 1)
    if el > 120:
        flags.append(f"慢{el}s")
    return {
        "query": query, "intent": intent, "kind": d.get("answer_kind"),
        "direct": direct, "basis": (d.get("basis") or [])[:3],
        "actions": (d.get("actions") or [])[:2],
        "rows": len(ans.get("rows") or []) if ans.get("kind") == "table" else 0,
        "cols": ans.get("columns") or [],
        "period": d.get("period") or "",
        "agents": d.get("agents_used") or [],
        "elapsed": el, "flags": flags, "error": d.get("error"),
    }


def show(tag: str, r: dict) -> None:
    bad = "  <<< " + ",".join(r["flags"]) if r["flags"] else ""
    print(f"[{tag}] {r['query']}")
    print(f"   → intent={r['intent']} kind={r['kind']} {r['elapsed']}s agents={r['agents']}{bad}")
    if r.get("error"):
        print(f"   error: {r['error']}")
        return
    print(f"   direct: {r['direct']}")
    if r["basis"]:
        print(f"   basis : {r['basis']}")
    if r["actions"]:
        print(f"   actions: {r['actions']}")
    if r["rows"]:
        print(f"   table : {r['rows']} 行 {r['cols']}")
    if r["period"]:
        print(f"   period: {r['period']}")


def run_batch(cases: list[tuple[str, str]], workers: int = 3) -> list[dict]:
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for tag, r in zip([c[0] for c in cases], pool.map(lambda c: call(c[1]), cases)):
            r["tag"] = tag
            results.append(r)
            show(tag, r)
            print("-" * 92, flush=True)
    return results


def run_follow() -> list[dict]:
    """同一会话连问三轮：验证追问是否真的接上文。"""
    out: list[dict] = []
    cid = "PERSONA-FOLLOW"
    hist: list[dict] = []
    for tag, q in FOLLOW:
        r = call(q, cid, hist)
        r["tag"] = tag
        out.append(r)
        show(tag, r)
        print("-" * 92, flush=True)
        if r.get("direct"):
            hist.append({"query": q, "answer": r["direct"]})
    return out


def main() -> int:
    mode = "all"
    for a in sys.argv[1:]:
        if a in ("lay", "ops", "follow", "hard", "fresh", "facet", "fresh2", "all"):
            mode = a

    results: list[dict] = []
    if mode in ("lay", "all"):
        print("=" * 30, "普通使用者（口语化）", "=" * 30)
        results += run_batch(LAY)
    if mode in ("ops", "all"):
        print("=" * 30, "运营（缩写/多意图）", "=" * 30)
        results += run_batch(OPS)
    if mode in ("hard", "all"):
        print("=" * 30, "极端口语（训练外说法）", "=" * 30)
        results += run_batch(HARD)
    if mode in ("fresh", "all"):
        print("=" * 30, "干净留出（永不进训练）", "=" * 30)
        results += run_batch(FRESH)
    if mode in ("facet", "all"):
        print("=" * 30, "facet 留出（问的是哪一面）", "=" * 30)
        results += run_batch(FACET_FRESH)
    if mode in ("fresh2", "all"):
        print("=" * 30, "无域名词留出（口语短句）", "=" * 30)
        results += run_batch(FRESH2)
    if mode in ("follow", "all"):
        print("=" * 30, "多轮追问", "=" * 30)
        results += run_follow()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [r for r in results if r["flags"]]
    print(f"\n共 {len(results)} 条，有问题标记 {len(bad)} 条，已写入 {OUT}")
    for r in bad:
        print(f"  ! {r['tag']}: {','.join(r['flags'])} → {r['direct'][:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
