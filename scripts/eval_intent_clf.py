"""评估意图分类器：留出集准确率 + 标签集合 F1 + 按类召回 + 真实提问抽查。

分类器是多标签（sigmoid），所以这里同时看两件事：
- primary acc：概率最高的那一类对不对（决定主 Agent）
- label F1：整句话包含的全部域（含第二个域）有没有被找齐

用法：
  python scripts/eval_intent_clf.py            # dev / test 两半都看
  python scripts/eval_intent_clf.py --real     # 附加真实提问抽查
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.intent_clf import get_classifier  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data" / "intent"

# 真实提问抽查：之前人工测过、有明确预期的问题（不参与训练）
REAL: list[tuple[str, str]] = [
    ("最近生意咋样啊", "business_analyst"),
    ("货还够卖不", "inventory"),
    ("是不是有东西快卖完了", "inventory"),
    ("哪个卖得最好啊", "profit"),
    ("这个月赚了多少", "finance"),
    ("有没有亏本的东西", "profit"),
    ("快递是不是变慢了", "logistics"),
    ("最近退货多不多", "customer_service"),
    ("广告是不是花太多了", "marketing"),
    ("我想上点新品，卖啥好啊", "product_selection"),
    ("你好", "greeting"),
    ("在吗", "greeting"),
    ("ACOS 有点高，咋整", "marketing"),
    ("库存周转多少天", "inventory"),
    ("哪几个 SKU 要补货", "inventory"),
    ("给我个调价建议", "profit"),
    ("供应商哪家靠谱", "supplier"),
    ("退款率多少", "customer_service"),
    ("listing 有啥问题", "listing"),
    ("这个 SKU 还能赚钱吗", "profit"),
    ("这个月 P&L 怎么样", "finance"),
    ("帮我看下 XB-00017 的保本价", "profit"),
    ("十万火急，有个差评怎么办", "customer_service"),
    ("库存周传天数是多少", "inventory"),
    ("listing 标题能不能再优化下", "listing"),
    ("今天天气怎么样", "out_of_scope"),
    ("美国站无线耳机这个品类还有机会吗", "market_research"),
    ("GUA-厨房46 的准时率和次品率怎么样", "supplier"),
    ("有没有卡住没发货的订单", "order"),
    ("现在仓库有什么货品?", "inventory"),
    ("帮我写个标题", "listing"),
    ("我这店是不是有啥毛病", "business_analyst"),
    ("客人骂我们啥了", "customer_service"),
    ("这买卖还能干下去吗", "business_analyst"),
]

# 双主题抽查：期望拿到两个域（看 extras 有没有把它们都点出来）
REAL_MULTI: list[tuple[str, set[str]]] = [
    ("美国站无线耳机市场值得做吗，帮我选 10 个候选商品", {"market_research", "product_selection"}),
    ("广告和库存一起看看", {"marketing", "inventory"}),
    ("库存有多少，广告又花了多少", {"inventory", "marketing"}),
    ("这个月退款和物流都怎么样", {"customer_service", "logistics"}),
]


def labels_of(row: dict) -> list[str]:
    return row.get("labels") or [row["intent"]]


def main() -> int:
    clf = get_classifier()
    info = clf.info
    print("model:", json.dumps(info, ensure_ascii=False))
    if not info.get("available"):
        return 1

    rows_all = [json.loads(x) for x in (DATA / "test.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    # dev 参与过 checkpoint / 阈值选择，只有 split=="test" 那半才是可比的原样留出；
    # 两个数都打出来，免得把「调过参的那份」当成最终成绩。
    for split in ("dev", "test"):
        rows = [r for r in rows_all if r.get("split") == split]
        if not rows:
            continue
        preds = clf.classify_batch([r["text"] for r in rows])
        ok = 0
        tp = fp = fn = 0
        per: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        bad: list[str] = []
        shape_ok = 0
        facet_ok = 0
        facet_bad: list[str] = []
        for r, p in zip(rows, preds):
            want = set(labels_of(r))
            got = {p["intent"], *(p.get("extras") or [])}
            hit = p["intent"] in want
            ok += hit
            shape_ok += p["shape"] == r["shape"]
            want_facet = r.get("facet", "general")
            facet_ok += p.get("facet") == want_facet
            if p.get("facet") != want_facet:
                facet_bad.append(f"  {r['text']:<28} 期望面 {want_facet} 预测 {p.get('facet')} "
                                 f"conf={p.get('facet_confidence', 0):.2f}")
            tp += len(want & got)
            fp += len(got - want)
            fn += len(want - got)
            per[labels_of(r)[0]][0] += int(hit)
            per[labels_of(r)[0]][1] += 1
            if not hit:
                bad.append(f"  {r['text']:<28} 期望 {sorted(want)} 预测 {p['intent']} "
                           f"conf={p['confidence']:.2f}")
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = 2 * prec * rec / max(prec + rec, 1e-9)
        print(f"\n[{split}] primary {ok}/{len(rows)} = {ok / len(rows):.1%}   "
              f"shape {shape_ok}/{len(rows)} = {shape_ok / len(rows):.1%}   "
              f"facet {facet_ok}/{len(rows)} = {facet_ok / len(rows):.1%}   "
              f"标签 P={prec:.3f} R={rec:.3f} F1={f1:.3f}  (阈值 {clf.info.get('multi_threshold')})")
        if split == "test" and facet_bad:
            print("面判错例:")
            print("\n".join(facet_bad))
        if split == "test":
            print("按类:")
            for k, (a, b) in sorted(per.items(), key=lambda kv: kv[1][0] / kv[1][1]):
                mark = "  " if a == b else "!!"
                print(f"  {mark} {k:<20} {a}/{b}")
        if bad:
            print("错例:")
            print("\n".join(bad))

    if "--real" in sys.argv:
        print("\n[real] 真实提问抽查")
        rp = clf.classify_batch([q for q, _ in REAL])
        bad = 0
        for (q, want), p in zip(REAL, rp):
            hit = p["intent"] == want
            bad += 0 if hit else 1
            print(f"  {'ok ' if hit else '!! '} {q:<28} 期望 {want:<18} 预测 {p['intent']:<18} "
                  f"conf={p['confidence']:.2f} shape={p['shape']}"
                  + (f" extras={p['extras']}" if p.get("extras") else ""))
        print(f"  正确 {len(REAL) - bad}/{len(REAL)} = {(len(REAL) - bad) / len(REAL):.1%}")
        print("混淆:", Counter((w, p["intent"]) for (q, w), p in zip(REAL, rp) if p["intent"] != w).most_common())

        print("\n[real-multi] 双主题抽查（期望两个域都被点亮）")
        rm = clf.classify_batch([q for q, _ in REAL_MULTI])
        for (q, want), p in zip(REAL_MULTI, rm):
            got = {p["intent"], *(p.get("extras") or [])}
            complete = want <= got
            print(f"  {'ok ' if complete else '!! '} {q:<34} 期望 {sorted(want)} 得到 {sorted(got)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
