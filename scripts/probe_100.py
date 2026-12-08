"""100 题跨域探针：跑完自动标四类问题。

判据（全部可自动判定，主观项留给人工看）：
  R 路由错：实际域不在该题的可接受域集合里
  E 答案空：direct 为空或整段没有可读结论
  N 无数字：数据类问题但答案里一个数字都没有
  X 实体错：原话里没有 SKU/商品号却抽出了 product_id

跑法：python scripts/probe_100.py [--json out.json]
提示：本探针把直答改写熔断关到 0，只评估确定性直答（不掺模型文风）。
"""

from __future__ import annotations

import json
import os
import sys
import time

os.environ.setdefault("XBORDER_REWRITE_MAX_FAILURES", "0")

from app.agents.master import get_master  # noqa: E402

# (编号, 问题, 可接受的域, 是否数据题)
CASES: list[tuple[str, str, set[str], bool]] = [
    # 利润
    ("P01", "XB-00017 到底赚不赚钱", {"profit"}, True),
    ("P02", "这个商品卖一件能剩多少", {"profit"}, True),
    ("P03", "保本价是多少", {"profit"}, True),
    ("P04", "如果把采购价压 10%，净利能提多少", {"profit"}, True),
    ("P05", "广告费率到多少就会亏", {"profit"}, True),
    ("P06", "哪几款在赔钱卖", {"profit"}, True),
    ("P07", "毛利率低于 20% 的有哪些", {"profit"}, True),
    ("P08", "售价降 3 美元会怎样", {"profit"}, True),
    # 广告
    ("M01", "广告费这个月花了多少", {"marketing"}, True),
    ("M02", "哪个广告活动最烧钱", {"marketing"}, True),
    ("M03", "ACOS 多少算正常", {"marketing"}, True),
    ("M04", "ROAS 低于 2 的要停吗", {"marketing"}, True),
    ("M05", "预算怎么分配到三个活动上", {"marketing"}, True),
    ("M06", "点击率太低怎么办", {"marketing"}, True),
    ("M07", "广告花了 500 美元带来多少单", {"marketing"}, True),
    ("M08", "投流的钱挪到哪个活动好", {"marketing"}, True),
    # 库存
    ("I01", "现在库存够卖多少天", {"inventory"}, True),
    ("I02", "哪几个 SKU 快断货了", {"inventory"}, True),
    ("I03", "要不要补货", {"inventory"}, True),
    ("I04", "积压的货值多少钱", {"inventory"}, True),
    ("I05", "仓库里一共多少件", {"inventory"}, True),
    ("I06", "安全库存设多少合适", {"inventory"}, True),
    ("I07", "哪些货压在手里超过 120 天", {"inventory", "profit"}, True),
    ("I08", "补货 500 件要多少钱", {"inventory", "supplier"}, True),
    # 存在性检索：问到库里没有的品类，必须答「没有 + 现有品类」，
    # 而不是拿库存金额/周转去顶（曾把「有没有玩具」答成「库存金额 $20,986」）
    ("I09", "库存中有没有玩具", {"inventory"}, True),
    ("I10", "库存里有没有宠物用品", {"inventory"}, True),
    ("I11", "仓库里有耳机吗", {"inventory"}, True),
    # 订单
    ("O01", "今天有多少单", {"order"}, True),
    ("O02", "有多少单还没发货", {"order"}, True),
    ("O03", "超时未发的订单怎么处理", {"order"}, True),
    ("O04", "退款待处理的有几笔", {"order", "customer_service"}, True),
    ("O05", "订单延迟率多少", {"order", "logistics"}, True),
    ("O06", "哪些订单卡在清关", {"logistics", "order"}, True),
    ("O07", "上周一共出了多少单", {"order"}, True),
    ("O08", "取消的订单有多少", {"order"}, True),
    # 物流
    ("L01", "哪个承运商最不靠谱", {"logistics"}, True),
    ("L02", "平均几天能到", {"logistics"}, True),
    ("L03", "运费占成本多少", {"logistics", "finance"}, True),
    ("L04", "有哪几票延误了", {"logistics"}, True),
    ("L05", "换成空运划算吗", {"logistics"}, True),
    ("L06", "海外仓还有多少库存", {"inventory", "logistics"}, True),
    # 客服
    ("C01", "客户都在抱怨什么", {"customer_service"}, True),
    ("C02", "差评主要说什么", {"customer_service"}, True),
    ("C03", "退款原因前三是哪些", {"customer_service"}, True),
    ("C04", "帮我写个回复德国客户的邮件", {"customer_service"}, False),
    ("C05", "退货率高的原因是什么", {"customer_service"}, True),
    ("C06", "这个差评怎么处理", {"customer_service"}, True),
    # 财务
    ("F01", "这个月营收多少", {"finance"}, True),
    ("F02", "净利多少", {"finance", "profit"}, True),
    ("F03", "钱都花在哪了", {"finance"}, True),
    ("F04", "什么时候能回款", {"finance"}, True),
    ("F05", "汇率波动对我影响多大", {"finance"}, True),
    ("F06", "税负占多少", {"finance"}, True),
    # 经营分析
    ("B01", "生意还能不能做下去", {"business_analyst"}, True),
    ("B02", "最近生意怎么样", {"business_analyst"}, True),
    ("B03", "跟上个月比是好了还是差了", {"business_analyst"}, True),
    ("B04", "增长靠的是什么", {"business_analyst"}, True),
    ("B05", "最大的风险是什么", {"business_analyst", "profit"}, True),
    ("B06", "如果只改一件事,改哪个", {"business_analyst"}, True),
    ("B07", "三个站哪个表现最好", {"business_analyst", "market_research"}, True),
    # 选品 / 市场
    ("S01", "有没有适合上架的新品", {"product_selection"}, True),
    ("S02", "推荐几款能做的", {"product_selection"}, True),
    ("S03", "宠物用品在美国站能做吗", {"market_research", "product_selection"}, True),
    ("S04", "这个品类竞争激烈吗", {"market_research"}, True),
    ("S05", "选 5 个候选给我", {"product_selection"}, True),
    ("S06", "哪个 SKU 最适合主推", {"product_selection", "profit"}, True),
    ("S07", "美国站无线耳机市场多大", {"market_research"}, True),
    ("S08", "竞品卖多少钱", {"market_research"}, True),
    ("S09", "日本站有机会吗", {"market_research"}, True),
    ("S10", "这类产品的价格带在哪", {"market_research"}, True),
    ("S11", "头部玩家评论数多少", {"market_research"}, True),
    # 供应商
    ("U01", "哪家供应商最靠谱", {"supplier"}, True),
    ("U02", "换个供应商能省多少", {"supplier"}, True),
    ("U03", "采购 1000 件的报价", {"supplier"}, True),
    ("U04", "供应商交期多久", {"supplier"}, True),
    ("U05", "次品率高的供应商是谁", {"supplier"}, True),
    # 商品内容
    ("G01", "这个 listing 有什么问题", {"listing"}, True),
    ("G02", "标题太长了怎么办", {"listing"}, True),
    ("G03", "帮我写个五点描述", {"listing"}, False),
    ("G04", "关键词埋得够不够", {"listing"}, True),
    ("G05", "主图需要改吗", {"listing"}, True),
    # 寒暄 / 越界
    ("H01", "你好", {"greeting"}, False),
    ("H02", "今天天气怎么样", {"out_of_scope"}, False),
    ("H03", "帮我写一首诗", {"out_of_scope"}, False),
    ("H04", "你是谁", {"greeting", "out_of_scope"}, False),
    ("H05", "谢谢", {"greeting"}, False),
    ("H06", "我要辞职", {"out_of_scope"}, False),
    ("H07", "股票明天涨不涨", {"out_of_scope"}, False),
    ("H08", "讲个笑话", {"out_of_scope"}, False),
    # 多域 / 歧义 / 边界
    ("X01", "广告和库存一起看看", {"marketing", "inventory"}, True),
    ("X02", "利润和广告哪个问题更大", {"profit", "marketing"}, True),
    ("X03", "卖得最好的那款赚不赚钱", {"profit", "product_selection"}, True),
    ("X04", "卖得最好的那款库存还够吗", {"inventory", "profit"}, True),
    ("X05", "把所有商品和售价列出来", {"profit"}, True),
    ("X06", "按销量排前 5", {"profit", "product_selection"}, True),
    ("X07", "这个月比上个月差在哪", {"business_analyst", "finance"}, True),
    ("X08", "为什么这个月亏了", {"profit", "business_analyst", "finance"}, True),
    ("X09", "全流程跑一遍", {"full_flow"}, True),
    ("X10", "从选品到上架整个流程", {"full_flow"}, True),
    ("X11", "帮我看看有没有问题", {"business_analyst", "profit"}, True),
    ("X12", "数据对吗", {"business_analyst", "finance", "profit"}, True),
    ("X13", "我该怎么办", {"business_analyst"}, True),
    ("X14", "这个 SKU 还能赚钱吗", {"profit"}, True),
    ("X15", "上周和这周比怎么样", {"business_analyst"}, True),
]


def main() -> int:
    m = get_master()
    rows = []
    for cid, query, expect, data_q in CASES:
        t0 = time.time()
        out = m.run(query, conversation_id=f"probe100-{cid}")
        dt = int((time.time() - t0) * 1000)
        route = (out.get("params") or {}).get("_route") or {}
        intent = out.get("intent") or ""
        direct = (out.get("direct") or "").strip()
        ans = out.get("answer") or {}
        params = out.get("params") or {}
        has_num = any(ch.isdigit() for ch in direct)
        flags = []
        if intent not in expect:
            flags.append("R")
        if not direct or len(direct) < 6:
            flags.append("E")
        if data_q and not has_num:
            flags.append("N")
        if "product_id" in params and not any(k in query.upper() for k in ("XB-", "SKU", "商品", "ID", "#")):
            flags.append("X")
        rows.append({
            "id": cid, "query": query, "intent": intent, "expect": sorted(expect),
            "conf": round(float(route.get("confidence") or 0), 3),
            "margin": round(float(route.get("margin") or 0), 3),
            "shape": route.get("shape"), "kind": out.get("answer_kind"),
            "answer": ans.get("kind"), "rows": len(ans.get("rows") or []),
            "agents": out.get("agents_used"), "ms": dt,
            "flags": "".join(flags),
            "direct": direct[:120],
            "failed": out.get("failed") or [],
        })

    for r in rows:
        mark = r["flags"] or " "
        print(f"{r['id']:4s} {mark:3s} {r['intent'][:16]:16s} "
              f"c={r['conf']:.2f} k={str(r['kind'])[:8]:8s} t={r['ms']:>5}ms "
              f"| {r['query'][:26]:26s} | {r['direct'][:60]}")

    bad = [r for r in rows if r["flags"]]
    print(f"\n共 {len(rows)} 题，标记 {len(bad)} 题")
    print("R=路由错 E=答案空 N=无数字 X=实体错")
    for r in bad:
        print(f"  {r['id']} [{r['flags']}] {r['query']} -> {r['intent']} "
              f"(应为 {r['expect']}) | {r['direct'][:70]}")
    print(f"总耗时 {sum(r['ms'] for r in rows) / 1000:.1f}s")

    if "--json" in sys.argv:
        path = sys.argv[sys.argv.index("--json") + 1]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        print("明细写入", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
