"""留出探针：只测「同一个说法族的另一种说法」能不能接住。

为什么单独一个脚本：`probe_100.py` 暴露过的说法族，已经按同族新句子补进训练语料，
那 101 题里的一部分就成了「训练时见过的族」。只看它会高估效果。
这里 24 句全部是另写的，既不进训练、也不在 101 题里，用来验证的是**族内泛化**：
只要模型学到的是「指标名 + 阈值 + 处置」这种结构，换个指标名、换个处置词也该接住。

判定只看路由（人工核对用，不自动打分）：每行给出实际域、置信度、top-2。
跑法：python scripts/probe_holdout.py
"""

from __future__ import annotations

import sys

from app.agents.intent_clf import get_classifier

# (问题, 可接受域)
CASES: list[tuple[str, set[str]]] = [
    # 指标 + 阈值 + 处置（训练族：指标名换 ACOS/CTR/投产比/转化率，处置换关/砍/停/继续）
    ("投产比不到 1.2 的活动要关掉吗", {"marketing"}),
    ("点击单价超过 3 块还想接着投吗", {"marketing"}),
    ("ACOS 打到 45% 还有必要跑吗", {"marketing"}),
    ("哪些推广计划的效果已经撑不住了", {"marketing"}),
    # 归因与单点优先级（训练族：增长靠什么 / 只改一件事）
    ("销量是靠什么拉起来的", {"business_analyst"}),
    ("这波涨是靠哪个环节", {"business_analyst"}),
    ("要是只动一个地方先动哪儿", {"business_analyst"}),
    # 「先投在哪」既可读成预算分配（营销），也可读成优先级排序（经营分析），两域都接受
    ("资源就这么多，先投在哪", {"business_analyst", "marketing"}),
    # 成本项变动 → 净利（训练族：采购价压 10% 净利提多少）
    ("包装费涨一块钱，一件少赚多少", {"profit"}),
    # 佣金是费用项（财务），「净利多几个点」是单件测算（利润），两者并列可接受
    ("佣金从 15% 谈到 12%，净利能多几个点", {"profit", "finance"}),
    ("要是头程降下来，利润能到多少", {"profit"}),
    # 推荐（训练族：推荐几款能做的）
    ("有什么品可以往上摆", {"product_selection"}),
    # 「投产」在投放语境里指投产比（营销），在选品语境里指能不能上，两域都接受
    ("给我几个能投产的方向", {"product_selection", "marketing"}),
    ("现在下手做哪几个款合适", {"product_selection"}),
    # 品类价格分布（训练族：价格带在哪）
    ("这个类目普遍卖什么价", {"market_research"}),
    ("竞品的价格都散在什么区间", {"market_research"}),
    ("大家定价大概在哪个段位", {"market_research"}),
    # 对照：原本就该分得开的邻近域，用来确认没有把边界搅乱
    ("这家工厂的报价还能不能再谈", {"supplier"}),
    ("我这个 SKU 一件能落多少钱", {"profit"}),
    ("广告账户这个月花了多少", {"marketing"}),
    ("仓库里的货还能撑几天", {"inventory"}),
    ("有几票已经延误了", {"logistics"}),
    ("今天进了多少单", {"order"}),
    ("这个月一共赚了多少", {"finance", "business_analyst"}),
]


def main() -> int:
    clf = get_classifier()
    if not clf.available:
        print("分类器不可用：", clf.error)
        return 2
    bad = 0
    for q, expect in CASES:
        r = clf.classify(q)
        hit = r["intent"] in expect
        bad += 0 if hit else 1
        flag = "  " if hit else "!!"
        top2 = ", ".join(f"{t['intent']} {t['p']:.2f}" for t in r["top"][:2])
        print(f"{flag} {q:<26} -> {r['intent']:<16} c={r['confidence']:.2f} [{top2}]")
    print(f"\n共 {len(CASES)} 题，路由错 {bad} 题")
    return 0


if __name__ == "__main__":
    sys.exit(main())
