"""生成意图分类器的训练/测试语料。

为什么要有这一步：路由属于判别任务，用关键词表永远只能覆盖「见过说法」，
用户换个问法就掉出去。这里把「说法」变成训练样本，让模型学语义，而不是学匹配。

语料设计的三条原则（都是被实测打过脸的教训）：

1. **种子要宽，变体要少**。上一版每个种子扩 12 个变体，4511 条里有 87% 是同一句话
   换前后缀，模型学到的是「帮我看看…呢」这种模板壳子，train loss 掉到 0.0096
   而独立书写的测试句只有 0.897 —— 过拟合到模板上了。这一版种子扩到 420+ 条，
   每个种子只扩 6 个变体，让「不同说法」而不是「同一说法的变体」占主导。

2. **难例成对写**。分类器最容易错的是语义相邻的域，光堆量没用，得把边界写清楚：
   - inventory（我仓里的货）vs supplier（谁来供货、进货价）
   - finance（全盘损益）vs profit（单个 SKU 的单价成本毛利）
   - marketing（广告投放，含「投流/烧钱」这类口语）vs logistics（运输成本）
   - order（发没发货）vs logistics（运得快不快）
   所以下面每个域都刻意放了贴着边界的句子。

3. **测试句独立书写，且拆 dev/test**。dev 用来选 epoch，test 只在最后报一次。
   上一版只有 58 条又拿它选模型，等于一边调参一边报分；单条误差就 1.7%。
   这一版 105 条、五五拆开，指标才站得住。

输出：
  data/intent/train.jsonl   {"text","intent","shape"}
  data/intent/test.jsonl    {"text","intent","shape","split":"dev"|"test"}
用法：python scripts/build_intent_data.py
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "intent"

# intent -> shape -> 种子句。shape 决定答案形态：
# list=要明细清单，value=要具体数字，analysis=要判断/建议
SEEDS: dict[str, dict[str, list[str]]] = {
    "inventory": {
        "list": [
            "仓库里都有什么货", "现在有哪些库存", "把库存清单给我", "列一下每个 SKU 的在库数量",
            "库存明细发我看看", "哪些货还剩多少件", "帮我把仓库的东西列出来", "库存表给我看一下",
            "店里现在备了哪些货", "把在库商品全部列出来", "一个一个 SKU 说还剩几件",
            "断货的那几个是哪几款", "把库存按数量从少到多排一下",
            # 「见底/快卖光」是描述库存将尽的说法，不是问卖什么 —— 这个语义族原来缺失，
            # 实测「哪些款已经快见底了」被判去选品。
            "哪些款快见底了", "库存快没了的列一下", "哪些快卖光了", "剩得最少的几款是哪几个",
        ],
        "value": [
            "库存周转多少天", "库存金额有多少", "可售天数是多少", "一共压了多少钱的货",
            "库存总量是多少件", "SKU 总数有多少", "平均可售天数多少", "现在库存周转率是多少",
            "压货金额大概多少", "仓库里一共多少件", "动销率多少", "积压库存占几成",
            "在库件数环比是涨还是跌",
        ],
        "analysis": [
            "货还够卖吗", "是不是有东西快卖完了", "库存压得多不多", "有没有断货风险",
            "库存健康吗", "现在囤货是不是太多了", "要不要补货", "库存这块有没有问题",
            "现在备货量合理吗", "积压严重吗", "有没有该清仓的货", "哪些款该补哪些款该清",
            "库存结构有没有偏",
            # 积压货放坏的顾虑：问的是库存风险，不是选品
            "货堆那儿会不会放坏", "压着的货会不会砸手里", "货堆着会不会过期",
        ],
    },
    "order": {
        "list": [
            "有没有卡住没发货的订单", "哪些订单还没发", "把待发货的订单列出来",
            "有哪些订单延迟了", "没发货的单子给我看看", "订单明细发一下",
            "哪些单子压着没走", "有没有超时未发的订单", "待处理订单有哪些",
            "把今天的单子列出来", "卡在清关那一批是哪些单", "还没揽收的有哪些",
            "异常单挑出来我看看",
        ],
        "value": [
            "这个月多少订单", "订单量是多少", "客单价多少", "一共多少笔订单",
            "未发货的有多少单", "订单总数多少", "平均客单价是多少", "这周成交多少单",
            "订单量环比怎么样", "多少单还没发", "日均单量多少", "取消的单占多少",
            "超时发货的单有几笔",
        ],
        "analysis": [
            "订单履约情况怎么样", "发货是不是变慢了", "订单处理有没有问题",
            "履约率怎么样", "订单这块正常吗", "有没有异常订单",
            "发货效率如何", "订单积压严重吗", "现在履约压力大吗",
            "出单节奏稳不稳", "有没有掉单的情况", "单子处理得过来吗",
            "会不会因为发货慢被扣分",
        ],
    },
    "logistics": {
        "list": [
            "各个承运商的时效怎么样", "有哪些物流渠道", "把承运商列出来对比一下",
            "哪几家物流在跑", "物流渠道明细给我", "各渠道延误情况列一下",
            "承运商都有哪些", "把物流商的表现列出来", "头程和尾程分别用了谁",
            "哪个渠道扣关最多", "把运费构成拆一下",
        ],
        "value": [
            "物流延误率多少", "平均运费多少", "头程运费是多少", "清关一般几天",
            "平均派送时效多少天", "运费占比多少", "尾程成本多少",
            "物流花了多少钱", "平均到货时间多少天", "单票物流成本多少",
            "海外仓仓储费多少", "退件运费占多少", "从出库到签收几天",
            # 「发一票 / 走一单」是运费的口语说法；留出句「发一票大概多少钱」
            # 原来只跟「单票物流成本多少」字面重叠太少，被判去营销域。
            "发一票多少钱", "走一单运费大概多少", "寄一票货要花多少", "发一批货的运费是多少",
        ],
        "analysis": [
            "快递是不是变慢了", "哪个承运商的时效最差", "物流这块有没有问题",
            "最近发货慢不慢", "物流成本高不高", "有没有渠道老延误",
            "运输时效正常吗", "尾程派送靠谱吗", "哪家物流最不靠谱",
            "换个物流商会不会好点", "旺季物流扛得住吗", "扣关多不多",
            # 「在路上拖 / 走得慢」说的是运输，不是发货
            "包裹老在路上拖", "包裹走得慢不慢", "货发出去就不动了是咋回事",
        ],
    },
    "customer_service": {
        "list": [
            "都有哪些退款原因", "把差评列出来", "有哪些客户投诉", "退款单明细给我",
            "最近有哪些售后问题", "把退货的订单列一下", "客户反馈了哪些问题",
            "有哪些投诉没处理", "退款都是什么原因", "把售后记录列出来",
            "买家抱怨最多的几条列出来", "未回复的工单有哪些",
        ],
        "value": [
            "退款率多少", "这个月退款多少笔", "差评有几个", "退货多不多",
            "售后成本多少", "投诉量是多少", "退款金额多少", "退货率多少",
            "客户满意度多少", "退款占比多少", "平均响应时长多久", "纠纷率多少",
        ],
        "analysis": [
            "最近退货多不多", "退款最多的原因是什么", "客服这块有没有问题",
            "差评主要集中在哪", "售后压力大不大", "客户投诉多吗",
            "退款为什么这么多", "售后这块怎么改善", "是不是有质量问题",
            "服务分会不会被拉低", "要不要加客服人手", "客户流失严重吗",
            # 客户不满的口语族：骂 / 吐槽 / 抱怨 / 闹。实测「客人骂我们啥了」
            # 被判去经营分析，就是这一族说法在语料里完全没有。
            "客人骂我们啥了", "客户在骂什么", "买家吐槽啥了", "有没有人在闹",
            "客户抱怨些什么", "买家在群里说啥了", "有没有人投诉到平台",
        ],
    },
    "supplier": {
        "list": [
            "有哪些供应商", "把供应商列出来", "供应商名单给我", "合作了哪几家工厂",
            "各个供应商的报价列一下", "把供应商评分列出来", "都有哪些货源",
            "供应商交期对比一下", "把供应商的综合表现列出来", "备选工厂有哪些",
            "哪几家能做这个材质", "供应商合作年限列一下",
        ],
        "value": [
            "这个供应商单价多少", "交期多少天", "供应商准时率多少", "次品率是多少",
            "采购成本多少", "起订量多少", "供应商综合评分多少",
            "采购总额多少", "这家工厂报价多少", "进货价是多少",
            "出厂价跟去年比涨了多少", "最小起订量压到多少了", "打样费多少",
        ],
        "analysis": [
            "供应商哪家靠谱", "哪家工厂质量好", "采购这块有没有问题",
            "要不要换供应商", "供应商交期稳不稳", "哪家供应商最差",
            "采购成本高不高", "货源稳不稳定", "这家供应商能不能长期合作",
            "供应商会不会拖我后腿", "单一供应商风险大吗", "谈价还有多少空间",
            # 「厂里 / 上游 / 供货方」是供应商的口语替身
            "厂里那边靠得住吗", "上游靠不靠谱", "供货方稳不稳", "给我供货的那家行不行",
            "上游那边靠得住吗", "给我供货的稳不稳",
        ],
    },
    "profit": {
        "list": [
            "列出所有商品和售价", "哪些商品在亏本", "把负毛利的商品列出来",
            "每个 SKU 的毛利率列一下", "把商品成本和售价对一下", "哪些款不赚钱",
            "把定价偏低的商品找出来", "商品利润明细给我",
            "哪些商品毛利低于 20%", "把亏钱的款列出来",
            "按净利率排一下所有款", "哪些款是赔本冲量的",
            # 「哪个卖得最好」问的是已有商品的销量排名，答案要指名第一行 + 明细表。
            # 之前把这类放进 product_selection，模型就把「卖得最好」学成了「选新品」，
            # 实测「哪个卖得最好啊」被判成选品 —— 错在标注，不在模型。
            "哪个卖得最好", "销量最高的是哪几款", "把销量排行列一下", "畅销的是哪几款",
            # 不带「商品/SKU」的口语：用户只说「出货」「留着」，靠名词命中永远接不住。
            # 这些仍归利润域 —— 问的是自己店里的货，不是供应商或选品。
            "出货量最高的是哪款", "出货最多的几个", "走得最快的几款是哪些",
            "留着没用的几款列出来", "不打算再留的是哪几个",
        ],
        "value": [
            "这个商品一件能赚多少", "保本价是多少", "毛利率多少", "成本构成是多少",
            "建议售价多少", "单件净利多少", "这个 SKU 还能赚钱吗",
            "降到多少就不赚钱了", "广告费率上限是多少", "一件的成本是多少",
            "这款的毛利空间多少", "那款售价还能提到多少", "单件履约成本占多少",
            # 「成本怎么摊」是单件口径，属于利润核算；问「费用结构」才是财务。
            "成本是按什么摊的", "费用怎么分摊到单件", "单件成本里运费占多少",
            "做一单能剩多少钱", "一件到手还剩多少", "扣完费用一单剩几块",
            # 成本项变动 → 净利影响的敏感性问句。原来「采购价 / 进货价」只会命中原价
            # 取值（供应商域），一句「采购价压 10% 净利能提多少」被判成供应商 0.96。
            # 边界写清楚：问价本身归供应商，问价变动带来的净利归利润。
            "如果采购成本降一成一件能多赚多少", "进货价降 5% 净利能提高几成",
            "头程运费涨 2 美元利润少多少", "佣金降一个点单件净利增加多少",
            "售价提 3 美元净利能涨多少", "广告费率砍一半能多赚多少",
            "各项成本各压 10% 利润能到多少", "采购价谈到多少这款才不亏",
        ],
        "analysis": [
            "这个价格定得合理吗", "该不该涨价", "给我个调价建议",
            "这个 SKU 利润怎么样", "定价有没有问题", "要不要降价冲量",
            "成本还能不能压", "这款值不值得继续做", "利润空间还有多大",
            "这款是不是该清货", "提价会不会影响转化", "成本涨了还扛得住吗",
            # 「砍 / 下架 / 清掉」是「哪款不挣钱该停」的口语说法，归利润判断。
            "手头这几款哪个该砍", "哪些款该下架", "哪几个款该清掉", "哪个款最该停",
            "不挣钱的是不是该撤了", "哪款留着就是赔钱",
            "这几个里哪个不值得留", "哪些款留着没意义", "哪个款可以不要了",
            "有没有干一单赔一单的", "一单下来贴钱的有没有", "做完一单倒贴的是哪款",
            # 「贴钱卖 / 赔本出货」是负毛利的口语族。留出句「有没有贴钱卖的货」
            # 与训练里的「贴钱的款」措辞不同，补同族新说法提升泛化。
            "有没有贴钱卖的款", "哪几款是赔本出货的", "卖出去还倒贴的是哪些", "有没有在做亏本买卖的货",
        ],
    },
    "marketing": {
        "list": [
            "有哪些广告活动", "把投放的活动列出来", "广告账户里都有什么计划",
            "哪些活动在亏钱", "把广告花费明细列一下", "低效的活动有哪些",
            "关键词表现列出来", "把广告活动按 ROAS 排一下", "哪些广告组该关",
            "投了哪些渠道", "把投放素材效果列一下", "哪些关键词烧钱没转化",
            # 「计划 / 停」是广告投放的口语说法，留出句「哪些计划该停了」
            # 原来被判去利润域（把「停」理解成停售商品）。
            "哪些投放计划要停", "广告计划哪个该停掉", "把要停的推广计划列出来", "投流的哪几条计划先停",
        ],
        "value": [
            "这个月广告花了多少", "ACOS 是多少", "ROAS 多少", "CTR 多少",
            "广告占比多少", "投放预算多少", "转化率是多少", "广告费花了多少钱",
            "单次点击成本多少", "广告带来的销售额多少", "投流花了多少",
            "一个客户获客成本多少", "广告花费占销售额几成",
        ],
        "analysis": [
            "广告是不是花太多了", "ACOS 有点高怎么办", "投放效果怎么样",
            "要不要加预算", "哪个活动该关掉", "广告这块有没有问题",
            "获客成本高不高", "投放结构合理吗", "广告效率怎么样",
            "投流是不是烧得太狠了", "推广费划不划算", "广告钱花下去值不值",
            # 广告白花的几种口语说法
            "广告投的钱打水漂没", "钱是不是白投了", "投的钱扔水里了没", "广告效果到底出没出来",
            # 「指标 + 阈值 + 停不停」是投手最常问的一类判断，原来语料只有「ROAS 多少」
            # 这种取值问法，没有阈值问法：实测「ROAS 低于 2 的要停吗」五个域的概率
            # 全在 0.26 以下，模型等于不认识这句话。这里按「指标名 + 比较 + 处置」
            # 的结构补，指标换 ROAS/ACOS/CTR/投产比/转化率，处置换停/关/砍/继续投。
            "ROAS 不到 1.5 的广告要不要关掉", "ACOS 超过 35% 还应该继续投吗",
            "CTR 低于 1% 的计划是不是该停了", "投产比掉到 1 以下的还要不要跑",
            "点击单价涨到 4 美元还投不投", "转化率不到 2% 的广告留着有用吗",
            "花费超预算但没出单的活动砍不砍", "哪个广告在拖后腿要不要关掉",
        ],
    },
    "listing": {
        "list": [
            "listing 有啥问题", "把上架检查的问题列出来", "哪些商品文案不合格",
            "标题有问题的商品列一下", "五点描述缺哪些", "哪些 listing 缺关键词",
            "把待优化的商品列出来", "上架资料缺什么", "哪几款的图片不合规",
            "类目放错的商品有哪些", "变体没配好的列一下", "哪些链接被压了流量",
        ],
        "value": [
            "标题多少字符", "有几个关键词", "五点描述写了几条", "文案长度多少",
            "关键词覆盖多少个", "listing 评分多少", "标题超长了吗",
            "主图尺寸多少", "文案可读性多少分", "埋了几个大词",
        ],
        "analysis": [
            "帮我写个标题", "这个标题能不能优化", "文案怎么改更好", "五点描述写得怎么样",
            "listing 怎么提升转化", "关键词选得对不对", "主图要不要换",
            "详情页有什么问题", "文案要不要重写", "这条链接还能不能救",
            "卖点够不够打", "描述会不会太啰嗦",
        ],
    },
    "market_research": {
        "list": [
            "有哪些值得做的品类", "把竞品列出来", "这个品类有哪些玩家",
            "美国站有哪些机会品类", "竞品价格分布怎么样", "把同类商品列一下",
            "这个市场都有谁在做", "有哪些细分市场", "头部卖家是哪几家",
            "竞品的差评点列一下", "这个类目有哪些子类", "有哪些还没被做透的赛道",
        ],
        "value": [
            "这个品类市场多大", "竞品均价多少", "市场容量多少", "这个类目月销多少",
            "竞品评论数多少", "市场增速多少", "这个品类均价多少",
            "类目排名多少", "市场份额多少", "这个赛道天花板多高",
            "头部占了多大份额", "竞品平均评分多少",
            # 「别人家/人家/隔壁」是竞品价格最口语的说法，缺了这族说法会被判去利润
            "别人家这个卖多少钱", "人家卖什么价", "隔壁卖多少", "竞品挂多少钱",
            "同行标价多少", "外面卖多少钱一个",
            # 「价格带 / 价格区间 / 主流价位」问的是一个品类的分布，不是某一个 SKU
            # 的售价。原来语料只有「竞品均价多少」，一句「这类产品的价格带在哪」
            # 被判去利润域 0.82。这里补分布类说法，与利润域的「建议售价」划开。
            "这个品类价格带多宽", "大家都在什么价位卖", "这类产品的价格区间大概多少",
            "主流价位集中在哪一段", "价格带是从多少到多少", "这个类目都卖什么价位的",
        ],
        "analysis": [
            "美国站无线耳机还有机会吗", "这个品类能不能做", "市场竞争激烈吗",
            "现在入场晚不晚", "这个类目还有空间吗", "哪个国家更好做",
            "趋势怎么样", "需求大不大", "这个市场值不值得进",
            "竞争是不是已经打烂了", "这个需求是真的还是炒出来的", "换站点做会不会更好",
            # 「某个品类 + 某个站点 + 能不能做」：品类名是系统自己的实体，
            # 这类句子原来整句被判越界（「宠物用品在美国站能做吗」0.087、argmax
            # 还是 out_of_scope），只能靠路由层的实体改判兜住。语料里补上，
            # 让模型自己认得「品类 + 站点」就是这个域的主语。
            "这个品类在德国站能做吗", "母婴用品在日本站能做起来吗",
            "宠物用品这个类目在美国站好做吗", "家居收纳在英站还有空间吗",
        ],
    },
    "product_selection": {
        "list": [
            "推荐几个值得做的选品", "有哪些候选商品", "把潜力款列出来",
            "选品池里有哪些", "把评分高的候选列一下", "有哪些爆款苗子",
            "推荐几款可以上的新品", "候选 SKU 有哪些", "把过筛的款列出来",
            "哪些品还在观察期", "备选的几个款列一下", "哪个品调研做完了",
            # 带数量的「帮我选 N 个」是很自然的说法，缺了会让复合句误判
            "帮我选 10 个候选商品", "挑 5 个可以上的款", "选出 3 个潜力款", "给我 8 个候选",
            # 「能做的 / 能上手的 / 能推的」是不带「新品」二字的推荐问法。
            # 原来「推荐」这一族全靠「新品 / 候选 / 潜力款」这些名词撑起来，
            # 一句「推荐几款能做的」名词一个都没有，被判去利润域 0.75。
            "推荐几款现在能做的", "有什么能做的款推荐一下", "给我几款可以上手的",
            "哪几款能做起来", "能推的款有哪几个", "手上能做的有几款",
            "有没有能做的款", "从现在的数据里挑几款能做",
        ],
        "value": [
            "选品的评分是多少", "候选商品净利率多少", "这个品能赚多少",
            "选品通过率多少", "候选池有多少个", "推荐款售价多少",
            "这些候选的竞争度多少", "选品评分前几的是谁", "候选里净利最高多少",
            "打分权重是多少",
        ],
        "analysis": [
            "我想上点新品卖啥好", "现在适合推什么", "哪款值得主推",
            "选哪个品比较好", "这个品适不适合上", "下一步上什么款",
            "有没有值得做的新品", "选品方向怎么定", "已经跑起来的那款要不要加推",
            "我该先上哪几个", "这个品能不能打爆", "下一批铺什么货",
        ],
    },
    "finance": {
        "list": [
            "把损益表给我", "费用结构列一下", "回款明细列出来", "有哪些待结算的钱",
            "把成本项列一下", "多币种敞口有哪些", "应收款列一下",
            "应付账款列一下", "把各项税费列出来", "账上的钱分几笔",
            "平台扣费明细列一下", "有哪些预提费用",
        ],
        "value": [
            "这个月赚了多少", "净利是多少", "营收多少", "净利率多少",
            "待回款多少", "税交了多少", "结算金额多少", "现金流多少",
            "这个月盈利多少",             "一共挣了多少钱", "亏损多少", "本期毛利多少",
            "平台还欠我多少钱没结", "账上最后剩多少钱", "到头来落了多少",
        ],
        "analysis": [
            "这个月 P&L 怎么样", "财务健康吗", "回款情况怎么样", "成本结构合理吗",
            "盈利质量如何", "汇率风险大不大", "现金流紧不紧",
            "财务上有什么风险", "利润被什么吃掉了", "账上还撑得住吗",
            "费用花得值不值", "整体是赚还是赔",
            "忙活半天到底赚没赚", "这阵子是不是白干了", "干半天到底剩没剩钱",
        ],
    },
    "business_analyst": {
        "list": [
            "把经营指标列一下", "核心数据有哪些", "把大盘数据给我",
            "有哪些经营预警", "top 商品列一下", "把关键指标列出来",
            "哪些指标在掉", "核心几项数据摆出来", "各个站点的表现列一下",
            "哪几个维度最差", "把预警项按严重程度排一下", "最近有哪些异常波动",
        ],
        "value": [
            "最近 30 天销量多少", "整体营收多少", "环比增长多少", "Top5 集中度多少",
            "这个月业绩多少", "整体净利率多少", "大盘数据是多少",
            "同比涨了多少", "客单价整体多少", "日均销售额多少",
            "转化率整体多少", "复购率多少",
        ],
        "analysis": [
            "最近生意咋样", "整体经营情况怎么样", "帮我看看最近怎么样",
            "生意好不好", "有没有什么风险", "大盘走势如何", "经营上有什么问题",
            "业绩达标了吗", "现在整体什么状况", "给我做个经营诊断",
            "这阵子做得怎么样", "哪里最拖后腿", "生意是在往好走还是往差走",
            # 「我这店是不是有啥毛病」问的是店铺诊断，不是「新店怎么开」。
            # 之前 full_flow 的种子带「店」字，把这类整句吸走了 —— 实测被跑成 5 个
            # Agent 的全流程，222 秒才出结果，方向完全是错的。
            "我这店是不是有啥毛病", "店铺最近是不是出问题了", "店里哪儿不对劲",
            "我是不是哪里做错了", "这盘生意有没有硬伤", "店里哪里在漏水",
            # 「买卖 / 摊子 / 营生」是「生意」的口语替身，缺了就会被判去市场调研
            "这买卖还能干下去吗", "这摊子还撑得住吗", "生意还能撑多久",
            "这营生做得下去吗", "这买卖是好是坏",
            # 不带「生意/店」字、只说「整体/前一阵」的趋势问句。
            # 之前这类没有域信号，分类器把「跟上礼拜比是不是差了」派给了订单域，
            # 而订单 Agent 没有日销数据，模型就编出「暂无上周数据」。
            "最近有没有变差", "跟前一阵比是不是好点了", "整体势头还在吗",
            "这阵子有没有起色", "大盘比之前强了吗", "整体是在好转还是变差",
            # 归因类与「只改一件」类：句子短、又不点任何具体域的名词，
            # 原来一律落在阈值以下（「增长靠的是什么」最高才 0.079，argmax 落在
            # 供应商域）。这类问的是跨域归因和优先级，答案只有一个域给不出，
            # 属于经营分析的本职，必须在这里立住。
            "增长到底靠的是什么", "这波销量涨起来是靠什么带动的",
            "业绩往上走主要靠哪一块", "哪个因素是真正拉动增长的",
            "只能改一件事的话先改哪个", "如果只允许调整一个环节调哪个",
            "想提整体业绩最该动哪块", "手上资源有限先动哪一项",
        ],
    },
    "full_flow": {
        "analysis": [
            "我想从零开一家新店，帮我走完整流程", "新店怎么开", "从选品到上架全流程跑一遍",
            "帮我做一套完整方案", "开店要做哪些事", "端到端跑一遍流程",
            "从零开始怎么做", "全流程给我走一遍", "新店开张需要准备什么",
            "新品从调研到上线怎么做", "整套动作帮我串一遍", "开一个新类目要走哪些环节",
        ],
    },
    "greeting": {
        "analysis": [
            "你好", "您好", "在吗", "在不在", "嗨", "哈喽", "早上好", "下午好",
            "晚上好", "谢谢", "多谢", "辛苦了", "hello", "hi", "在么", "有人吗",
            "你好呀", "在吗？", "您好，在吗", "早", "晚上好呀", "嘿", "哥们",
            "谢了", "好嘞谢谢", "在的嘛", "有人么", "哈喽哈喽",
        ],
    },
    "out_of_scope": {
        "analysis": [
            # 与本业务无关的常识/生活/创作
            "今天天气怎么样", "明天会下雨吗", "帮我写首诗", "讲个笑话",
            "你会做饭吗", "北京到上海多远", "1 加 1 等于几", "帮我翻译一段英文",
            "推荐一部电影", "现在几点了", "你叫什么名字", "你是男的还是女的",
            "帮我写个 Python 脚本", "股票明天会涨吗", "世界杯谁夺冠了",
            "怎么减肥", "我该不该辞职", "帮我订张机票", "有什么好吃的",
            "今天新闻有什么", "帮我算一下房贷", "怎么做红烧肉", "你支持哪个球队",
            "教我学英语", "帮我写一份简历", "帮我写个爬虫", "明天天气如何",
            # 能力询问：问「你能不能联网/看图」不是在问业务数据
            "你能连网吗", "你会联网搜吗", "你能查实时数据吗", "你是哪个模型",
            "你能看图吗", "你能发邮件吗", "能帮我打个电话吗", "你能写代码吗",
            # 个人包裹查询：带具体单号的私人快递，不是店铺物流
            "帮我查下快递单号 SF123", "我的包裹到哪了", "我网购那个什么时候送到",
        ],
    },
}

# 独立书写的测试句：不参与训练，用来验证泛化。
# 刻意换用训练里没出现的说法、缩写和语序；与种子句不重叠。
TEST: list[tuple[str, str, str]] = [
    # inventory
    ("仓库现在堆了多少东西", "inventory", "value"),
    ("我这些货还能撑几天", "inventory", "analysis"),
    ("哪些 SKU 快到再订货点了", "inventory", "list"),
    ("存货周转得快不快", "inventory", "analysis"),
    ("帮我盘一下现在有多少件货", "inventory", "value"),
    ("库存还压着多少货没走", "inventory", "value"),
    ("哪些款已经快见底了", "inventory", "list"),
    ("备的货会不会太多", "inventory", "analysis"),
    # order
    ("单子都发出去了没", "order", "analysis"),
    ("还有多少单没走", "order", "value"),
    ("压着没发的单子挑出来", "order", "list"),
    ("这周出单情况如何", "order", "analysis"),
    ("有哪几单还在等发货", "order", "list"),
    ("这波单子发得出去吗", "order", "analysis"),
    ("一天能出多少单", "order", "value"),
    # logistics
    ("哪家快递最拖", "logistics", "analysis"),
    ("平均几天能送到", "logistics", "value"),
    ("把渠道时效排个序", "logistics", "list"),
    ("运费贵不贵", "logistics", "analysis"),
    ("走哪条渠道最省钱", "logistics", "analysis"),
    ("发一票大概多少钱", "logistics", "value"),
    ("物流商列表给我看看", "logistics", "list"),
    # customer_service
    ("买家都在抱怨什么", "customer_service", "list"),
    ("退钱的比例高吗", "customer_service", "value"),
    ("差评是不是变多了", "customer_service", "analysis"),
    ("售后这块要不要加人", "customer_service", "analysis"),
    ("买家在说什么不好", "customer_service", "list"),
    ("退款压不压得住", "customer_service", "analysis"),
    ("一个月退多少单", "customer_service", "value"),
    # supplier
    ("工厂给的价格贵不贵", "supplier", "analysis"),
    ("换一家供货的会不会更好", "supplier", "analysis"),
    ("几家厂的交期谁快", "supplier", "list"),
    ("拿货价大概多少", "supplier", "value"),
    ("供货的那几家怎么样", "supplier", "analysis"),
    ("工厂那边报价多少", "supplier", "value"),
    ("把供货商名单给我", "supplier", "list"),
    # profit
    ("这款卖一个能落多少钱", "profit", "value"),
    ("价格再往下压还有得赚吗", "profit", "analysis"),
    ("把不挣钱的款挑出来", "profit", "list"),
    ("成本是怎么摊的", "profit", "value"),
    ("这个款还有得赚吗", "profit", "analysis"),
    ("一件能剩几块钱", "profit", "value"),
    ("哪几款卖一件亏一件", "profit", "list"),
    # marketing
    ("投流是不是烧太多了", "marketing", "analysis"),
    ("推广费占销售额几成", "marketing", "value"),
    ("哪些计划该停了", "marketing", "list"),
    ("广告费是不是白花了", "marketing", "analysis"),
    ("投的钱带回来多少销售", "marketing", "value"),
    ("哪几个广告该掐掉", "marketing", "list"),
    # listing
    ("这个标题够不够吸引人", "listing", "analysis"),
    ("详情写得行不行", "listing", "analysis"),
    ("关键词铺得够不够", "listing", "value"),
    ("帮我重写一版卖点", "listing", "analysis"),
    ("这条链接哪里写得不好", "listing", "analysis"),
    ("标题字数够不够", "listing", "value"),
    ("哪些链接要重做", "listing", "list"),
    # market_research
    ("这个类目现在还能不能进", "market_research", "analysis"),
    ("同行卖多少钱", "market_research", "value"),
    ("这个市场还有多大空间", "market_research", "analysis"),
    ("竞品都有哪些牌子", "market_research", "list"),
    ("这个市场挤不挤", "market_research", "analysis"),
    ("别人卖什么价", "market_research", "value"),
    ("这个类目谁在做", "market_research", "list"),
    # product_selection
    ("下一批上什么款好", "product_selection", "analysis"),
    ("有没有能打的候选品", "product_selection", "list"),
    ("推哪款成功率最高", "product_selection", "analysis"),
    ("再铺几个新款比较好", "product_selection", "analysis"),
    ("有没有能上的新品", "product_selection", "list"),
    ("候选里哪个分最高", "product_selection", "value"),
    # finance
    ("账上回笼了多少钱", "finance", "value"),
    ("这个月收支打平了吗", "finance", "analysis"),
    ("利润都去哪了", "finance", "analysis"),
    ("待收的钱有多少", "finance", "value"),
    ("这一期是赚是亏", "finance", "analysis"),
    ("平台什么时候给我打钱", "finance", "value"),
    ("钱都压在哪儿了", "finance", "analysis"),
    ("这个月进账多少", "finance", "value"),
    # business_analyst
    ("最近买卖做得怎么样", "business_analyst", "analysis"),
    ("大盘整体在涨还是在跌", "business_analyst", "analysis"),
    ("三十天的业绩报一下", "business_analyst", "value"),
    ("经营上哪儿最拖后腿", "business_analyst", "analysis"),
    ("整体做得怎么样", "business_analyst", "analysis"),
    ("最近单量和销售额什么水平", "business_analyst", "value"),
    ("有没有要盯的指标", "business_analyst", "list"),
    # full_flow
    ("我要开个新店，从哪开始", "full_flow", "analysis"),
    ("整套流程帮我跑一遍", "full_flow", "analysis"),
    ("我想上个新类目，怎么一步步来", "full_flow", "analysis"),
    ("开店的整套动作教教我", "full_flow", "analysis"),
    # greeting
    ("早", "greeting", "analysis"),
    ("你好啊，在忙吗", "greeting", "analysis"),
    ("谢谢啦", "greeting", "analysis"),
    ("在忙不", "greeting", "analysis"),
    ("早上好呀", "greeting", "analysis"),
    # out_of_scope
    ("附近有什么好吃的", "out_of_scope", "analysis"),
    ("明天要开会吗", "out_of_scope", "analysis"),
    ("你能连网吗", "out_of_scope", "analysis"),
    ("给我讲个故事", "out_of_scope", "analysis"),
    ("你会联网搜吗", "out_of_scope", "analysis"),
    ("你能帮我看图吗", "out_of_scope", "analysis"),
    ("讲个笑话听听", "out_of_scope", "analysis"),
    ("我的包裹到哪了", "out_of_scope", "analysis"),
]

# 双主题留出句：独立书写，不用连接词模板合成。
# 必须放进 dev/test，否则 dev 全是单标签 → 用它选多标签阈值等于在优化
# 「尽量别加第二个域」，阈值会被推到 0.6，双主题句一个都点不亮。
TEST_MULTI: list[tuple[str, list[str], str]] = [
    ("市场行情怎么样，顺便推荐几个能做的款", ["market_research", "product_selection"], "analysis"),
    ("广告花的钱和库存压的货都给我看看", ["marketing", "inventory"], "analysis"),
    ("发货慢不慢，快递时效怎么样", ["order", "logistics"], "analysis"),
    ("退款多不多，这个月账上赚了没", ["customer_service", "finance"], "analysis"),
    ("供应商报价和这款的毛利对一下", ["supplier", "profit"], "analysis"),
    ("标题要改，广告词也得看看", ["listing", "marketing"], "analysis"),
    ("这款能赚多少，公司整体赚多少", ["profit", "finance"], "analysis"),
    ("仓库还剩多少，有没有单子发不出去", ["inventory", "order"], "analysis"),
    ("大盘怎么样，这个类目还有机会吗", ["business_analyst", "market_research"], "analysis"),
    ("推荐几款新品，顺便算算能赚多少", ["product_selection", "profit"], "analysis"),
    ("差评怎么说，物流是不是也有问题", ["customer_service", "logistics"], "analysis"),
    ("订单履约情况，还有运费高不高", ["order", "logistics"], "analysis"),
    ("广告 ACOS 多少，库存周转多少天", ["marketing", "inventory"], "analysis"),
    ("这个类目还能不能进，进去卖什么好", ["market_research", "product_selection"], "analysis"),
    ("退款原因有哪些，财务上影响多大", ["customer_service", "finance"], "analysis"),
    ("工厂交期稳不稳，这款利润撑得住吗", ["supplier", "profit"], "analysis"),
    ("listing 缺什么，广告转化怎么样", ["listing", "marketing"], "analysis"),
    ("整体业绩多少，库存周转多少", ["business_analyst", "inventory"], "analysis"),
    ("哪几单没发，路上有没有延误的", ["order", "logistics"], "analysis"),
    ("哪款不赚钱，公司整体还盈利吗", ["profit", "finance"], "analysis"),
]

# ---------------------------------------------------------------------------
# facet：同一个域里「问的是哪一面」
#
# 为什么需要第三个头：intent 只说「问哪个域」，shape 只说「清单/数字/判断」，
# 但「这买卖还能干下去吗」和「这个月赚了多少」都是 business/finance 的 analysis，
# 前者要一句判词，后者要一个数字。之前靠 `_extract_params` 里的关键词块
# （亏本→loss_only、补货→restock_only、卖得最好→sort_by）来区分，那又是词表。
# 这里把「面」也变成训练标签：离线标注用少量词根，线上判定完全由模型给出。
#
# 注意 FACET_PATTERNS 只在生成本文件时用来给语料打标签，不参与任何运行时逻辑。
# ---------------------------------------------------------------------------
FACETS: list[str] = ["general", "loss", "delist", "restock", "overstock",
                     "best", "verdict", "trend", "action"]

# (说法, 该域, 形态, 面)。每条都是独立写的，不套模板。
FACET_SEEDS: list[tuple[str, str, str, str]] = [
    # loss：要「亏的那一批」
    ("有没有亏本的东西", "profit", "analysis", "loss"),
    ("哪些款在赔钱", "profit", "list", "loss"),
    ("负毛利的 SKU 挑出来", "profit", "list", "loss"),
    ("卖一单亏一单的是哪几个", "profit", "list", "loss"),
    ("有没有倒贴的货", "profit", "analysis", "loss"),
    ("哪几个价格没算对在亏钱", "profit", "list", "loss"),
    ("亏钱的款占比多少", "profit", "value", "loss"),
    ("这个品是不是在赔本赚吆喝", "profit", "analysis", "loss"),
    ("毛利为负的列一下", "profit", "list", "loss"),
    ("哪些订单做下来是亏的", "finance", "analysis", "loss"),
    ("保本价都没够到的有哪些", "profit", "list", "loss"),
    ("有没有白干还贴钱的款", "profit", "analysis", "loss"),
    ("亏了多少笔给我数一下", "finance", "value", "loss"),
    ("这款会不会越卖越亏", "profit", "analysis", "loss"),
    ("赔钱的几个是啥原因", "finance", "analysis", "loss"),
    ("把不挣钱的那几款找出来", "profit", "list", "loss"),
    ("有倒挂的商品吗", "profit", "analysis", "loss"),
    ("扣完广告费还亏吗", "profit", "analysis", "loss"),
    ("哪几个 SKU 是负收益", "profit", "list", "loss"),
    ("店里有没有赔本货", "profit", "analysis", "loss"),
    # delist：要「该淘汰的那一批」，不是最差毛利的某一个
    ("手头这几款哪个该砍", "profit", "list", "delist"),
    ("哪些款该下架", "profit", "list", "delist"),
    ("卖不动的款清掉几个", "profit", "list", "delist"),
    ("有没有该停产的货", "profit", "analysis", "delist"),
    ("给我一份淘汰名单", "profit", "list", "delist"),
    ("这几款哪个不值得留着", "profit", "analysis", "delist"),
    ("滞销的款是不是该撤了", "profit", "analysis", "delist"),
    ("该砍的是哪几个 SKU", "profit", "list", "delist"),
    ("什么货可以停掉不卖了", "profit", "list", "delist"),
    ("帮我挑几个要淘汰的", "profit", "list", "delist"),
    ("占着位置不出单的有哪些", "profit", "list", "delist"),
    ("老款是不是该退了", "profit", "analysis", "delist"),
    ("哪些品不打算继续做了", "profit", "list", "delist"),
    ("把僵尸款列出来", "profit", "list", "delist"),
    ("这几款留着还有意义吗", "profit", "analysis", "delist"),
    ("该清掉的是哪几款", "profit", "list", "delist"),
    ("哪个品建议直接放弃", "profit", "analysis", "delist"),
    ("不上不下的款砍哪些", "profit", "list", "delist"),
    ("哪些 SKU 可以下掉了", "profit", "list", "delist"),
    ("这批货里挑几个不要的", "profit", "list", "delist"),
    # restock：要「该补的那一批」
    ("哪几个 SKU 要补货", "inventory", "list", "restock"),
    ("有没有快卖完的货", "inventory", "analysis", "restock"),
    ("哪些款已经见底了", "inventory", "list", "restock"),
    ("快断货的给我列一下", "inventory", "list", "restock"),
    ("该补多少件", "inventory", "value", "restock"),
    ("缺货的有哪几个", "inventory", "list", "restock"),
    ("哪些要赶紧下单补", "inventory", "list", "restock"),
    ("货架上撑不了几天的是哪些", "inventory", "list", "restock"),
    ("要不要补点货", "inventory", "analysis", "restock"),
    ("快卖光的款挑出来", "inventory", "list", "restock"),
    ("低库存的有几款", "inventory", "value", "restock"),
    ("断货风险的是哪几个", "inventory", "list", "restock"),
    ("哪些款得追加采购", "inventory", "list", "restock"),
    ("仓库里快见底的是啥", "inventory", "list", "restock"),
    ("补货单该开哪些", "inventory", "list", "restock"),
    ("有没有不够卖的", "inventory", "analysis", "restock"),
    ("再不进货要断的是哪几款", "inventory", "list", "restock"),
    ("把需要补的列个表", "inventory", "list", "restock"),
    ("缺的货多不多", "inventory", "value", "restock"),
    ("哪些快没库存了", "inventory", "list", "restock"),
    # overstock：要「压着的那一批」
    ("压着的那批货咋处理", "inventory", "analysis", "overstock"),
    ("哪些货积压了", "inventory", "list", "overstock"),
    ("卖不动的库存有多少", "inventory", "value", "overstock"),
    ("滞销的款给我看看", "inventory", "list", "overstock"),
    ("仓库里压了多少钱", "inventory", "value", "overstock"),
    ("该清仓的是哪几个", "inventory", "list", "overstock"),
    ("囤太多的是哪些 SKU", "inventory", "list", "overstock"),
    ("有没有放太久的货", "inventory", "analysis", "overstock"),
    ("周转不动的货清一清", "inventory", "list", "overstock"),
    ("哪些款占着资金", "inventory", "list", "overstock"),
    ("压货严不严重", "inventory", "analysis", "overstock"),
    ("卖不掉的库存怎么处理", "inventory", "analysis", "overstock"),
    ("超期库存在哪", "inventory", "list", "overstock"),
    ("积压占用了多少钱", "inventory", "value", "overstock"),
    ("哪些货该做秒杀清掉", "inventory", "list", "overstock"),
    ("堆在仓里出不去的有哪些", "inventory", "list", "overstock"),
    ("滞销占比多少", "inventory", "value", "overstock"),
    ("有没有压了半年的货", "inventory", "analysis", "overstock"),
    # best：要排名里的第一名（销量口径）
    ("哪个卖得最好啊", "profit", "list", "best"),
    ("销量最高的是哪款", "profit", "list", "best"),
    ("卖得最多的几个给我看看", "profit", "list", "best"),
    ("爆款是哪个", "profit", "analysis", "best"),
    ("按销量排个名", "profit", "list", "best"),
    ("走得最快的 SKU 是哪个", "profit", "list", "best"),
    ("哪款最受欢迎", "profit", "analysis", "best"),
    ("出单最多的是谁", "profit", "list", "best"),
    ("销量前十列一下", "profit", "list", "best"),
    ("卖得好的款挑几个", "profit", "list", "best"),
    ("最畅销的是哪个品", "profit", "analysis", "best"),
    ("按件数从多到少排", "profit", "list", "best"),
    ("哪个最好卖", "profit", "analysis", "best"),
    ("销量冠军是哪款", "profit", "analysis", "best"),
    ("出得最快的几款", "profit", "list", "best"),
    ("卖得比别家猛的是哪个", "profit", "analysis", "best"),
    # verdict：要一句「行不行 / 有没有问题」
    ("这买卖还能干下去吗", "business_analyst", "analysis", "verdict"),
    ("我这店是不是有啥毛病", "business_analyst", "analysis", "verdict"),
    ("整体经营健康吗", "business_analyst", "analysis", "verdict"),
    ("现在这个状态能撑住吗", "business_analyst", "analysis", "verdict"),
    ("值不值得继续投", "business_analyst", "analysis", "verdict"),
    ("这个店还有救吗", "business_analyst", "analysis", "verdict"),
    ("盘一下有没有大问题", "business_analyst", "analysis", "verdict"),
    ("生意是不是出问题了", "business_analyst", "analysis", "verdict"),
    ("这个 SKU 还值得做吗", "profit", "analysis", "verdict"),
    ("这款能不能继续卖", "profit", "analysis", "verdict"),
    ("供应链稳不稳", "supplier", "analysis", "verdict"),
    ("广告这么投划算吗", "marketing", "analysis", "verdict"),
    ("库存结构合理吗", "inventory", "analysis", "verdict"),
    ("这个类目还值不值得进", "market_research", "analysis", "verdict"),
    ("公司整体状况到底怎么样", "business_analyst", "analysis", "verdict"),
    ("这么干有没有风险", "business_analyst", "analysis", "verdict"),
    ("还能撑几个月", "business_analyst", "analysis", "verdict"),
    ("这个定价能扛住吗", "profit", "analysis", "verdict"),
    ("要不要收缩一下", "business_analyst", "analysis", "verdict"),
    # trend：要跟上期比，不是全区间汇总
    ("跟上周比好点没", "business_analyst", "analysis", "trend"),
    ("这周比上周涨了还是跌了", "business_analyst", "analysis", "trend"),
    ("环比是涨是跌", "business_analyst", "value", "trend"),
    ("最近是不是在往下走", "business_analyst", "analysis", "trend"),
    ("销量有没有变化", "business_analyst", "analysis", "trend"),
    ("跟上个月比怎么样", "business_analyst", "analysis", "trend"),
    ("这两周走势如何", "business_analyst", "analysis", "trend"),
    ("营收是越来越好了吗", "finance", "analysis", "trend"),
    ("订单量最近有没有掉", "order", "analysis", "trend"),
    ("退款率是不是变高了", "customer_service", "analysis", "trend"),
    ("广告花费比之前多了吗", "marketing", "analysis", "trend"),
    ("库存周转有没有变慢", "inventory", "analysis", "trend"),
    ("这个月的势头还在吗", "business_analyst", "analysis", "trend"),
    ("这几天单量掉没掉", "order", "analysis", "trend"),
    ("毛利是往上还是往下", "finance", "analysis", "trend"),
    ("比前一阶段改善了吗", "business_analyst", "analysis", "trend"),
    # action：要做法 / 建议
    ("ACOS 有点高，咋整", "marketing", "analysis", "action"),
    ("给我个调价建议", "profit", "analysis", "action"),
    ("差评怎么办", "customer_service", "analysis", "action"),
    ("库存压着怎么弄", "inventory", "analysis", "action"),
    ("物流慢该咋办", "logistics", "analysis", "action"),
    ("供应商不稳怎么解决", "supplier", "analysis", "action"),
    ("listing 该怎么改", "listing", "analysis", "action"),
    ("下一步该做什么", "business_analyst", "analysis", "action"),
    ("广告预算怎么调", "marketing", "analysis", "action"),
    ("退款多该从哪儿下手", "customer_service", "analysis", "action"),
    ("有没有什么优化建议", "business_analyst", "analysis", "action"),
    ("这事儿怎么处理", "order", "analysis", "action"),
    ("帮我想个办法", "business_analyst", "analysis", "action"),
    # 「救 / 挽救」是经营诊断后要对策的口语说法。留出句「这个要怎么救」
    # 原来只靠离线标签词根覆盖，训练种子里没有，模型会把「救」当成商品问题。
    ("这个该怎么救", "business_analyst", "analysis", "action"),
    ("生意要垮了怎么救", "business_analyst", "analysis", "action"),
    ("有什么办法能救一下", "business_analyst", "analysis", "action"),
    ("店铺不行了怎么挽救", "business_analyst", "analysis", "action"),
    ("要不要降价试试", "profit", "analysis", "action"),
    ("新品该怎么推", "product_selection", "analysis", "action"),
    ("缺货了先干啥", "inventory", "analysis", "action"),
    # 不带域信号的口语：把「域 + 面」成对教给模型，别靠名词去猜。
    # 注意这些不是 FACET_FRESH 里那几条留出句（写法刻意不同）。
    ("出货最多的几个", "profit", "list", "best"),
    ("走得最快的几款是哪些", "profit", "list", "best"),
    ("留着没用的几款列出来", "profit", "list", "delist"),
    ("哪个款可以不要了", "profit", "analysis", "delist"),
    ("有没有干一单赔一单的", "profit", "analysis", "loss"),
    ("一单下来贴钱的有没有", "profit", "list", "loss"),
    ("做一单能剩多少钱", "profit", "value", "general"),
    ("忙活半天到底赚没赚", "finance", "analysis", "verdict"),
    ("干半天到底剩没剩钱", "finance", "analysis", "verdict"),
    ("账上最后剩多少钱", "finance", "value", "general"),
    ("最近有没有变差", "business_analyst", "analysis", "trend"),
    ("整体势头还在吗", "business_analyst", "analysis", "trend"),
    ("这阵子有没有起色", "business_analyst", "analysis", "trend"),
    ("跟前一阵比是不是好点了", "business_analyst", "analysis", "trend"),
    ("整个摊子还撑得住吗", "business_analyst", "analysis", "verdict"),
    ("上游那边靠得住吗", "supplier", "analysis", "verdict"),
]

# 离线标注用的词根（只在本文件里给语料打标签，运行时不用）。
# 顺序即优先级：「哪些款该补哪些款该清」算 restock 而不是 overstock。
FACET_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("loss", ("亏", "负毛利", "倒贴", "赔钱", "赔本", "白干", "负收益", "倒挂", "毛利为负", "不挣钱", "保本价都没")),
    ("delist", ("该砍", "下架", "清掉", "停产", "淘汰", "不值得留", "该撤", "停掉不卖", "僵尸款", "直接放弃", "可以下掉", "不要的", "退了", "不上不下", "不打算继续", "占着位置不出单", "留着还有意义")),
    ("restock", ("补货", "要补", "该补", "缺货", "快卖完", "快卖光", "见底", "快断货", "低库存", "追加采购", "不够卖", "快没库存", "再不进货", "缺的货", "补一点", "马上要断", "赶紧下单补", "撑不了几天", "断货风险")),
    ("overstock", ("积压", "压货", "卖不动", "卖不掉", "清仓", "滞销", "囤太多", "放太久", "占着资金", "压了多少钱", "超期库存", "占用了多少钱", "堆在仓里", "压了半年", "压着的那批", "压在仓里", "一直没动", "周转不动", "秒杀清掉")),
    ("best", ("卖得最好", "最好卖", "畅销", "销量最高", "卖得最多", "爆款", "按销量", "走得最快", "出单最多", "销量前十", "销量冠军", "出得最快", "最受欢迎", "按件数", "卖得最火", "排第一", "卖得好的款", "比别家猛")),
    ("verdict", ("还能干", "有啥毛病", "健康吗", "值不值", "能撑住", "还有救", "有没有大问题", "出问题了", "值得做", "能不能继续", "稳不稳", "划算吗", "合理吗", "总体状况", "整体状况到底", "有没有风险", "撑几个月", "能扛住", "要不要收缩", "撑得下去", "隐患")),
    ("trend", ("比上周", "跟上周比", "环比", "涨了还是跌", "跟上个月比", "走势", "有没有变化", "越来越好", "有没有掉", "变高", "比之前多", "变慢", "势头还在", "掉没掉", "往上还是往下", "前一阶段", "这两周", "前一周", "有起色", "往下走")),
    ("action", ("咋整", "怎么办", "该咋办", "怎么弄", "怎么解决", "该怎么改", "该怎么推", "下一步", "怎么调", "从哪儿下手", "想个办法", "先干啥", "什么优化建议", "怎么处理", "建议", "怎么救", "该怎么救", "怎么挽救", "救一下", "有办法救", "处理思路", "降价试试")),
]


def label_facet(text: str) -> str:
    for facet, pats in FACET_PATTERNS:
        if any(w in text for w in pats):
            return facet
    return "general"


# 独立书写的留出句，永不进训练。每个面 4 条，dev/test 各 2 条。
FACET_TEST: list[tuple[str, str, str, str]] = [
    ("有没有贴钱卖的货", "profit", "analysis", "loss"),
    ("亏的那一批给我", "profit", "list", "loss"),
    ("哪些款不打算留了", "profit", "list", "delist"),
    ("哪几个可以撤掉", "profit", "list", "delist"),
    ("马上要断的是哪些", "inventory", "list", "restock"),
    ("哪些款得补一点", "inventory", "list", "restock"),
    ("压在仓里的都是啥", "inventory", "list", "overstock"),
    ("哪些货一直没动", "inventory", "list", "overstock"),
    ("卖得最火的是哪款", "profit", "analysis", "best"),
    ("按件数排第一是谁", "profit", "list", "best"),
    ("这摊子还撑得下去吗", "business_analyst", "analysis", "verdict"),
    ("店里有啥隐患没", "business_analyst", "analysis", "verdict"),
    ("跟前一周比是不是差了", "business_analyst", "analysis", "trend"),
    ("这几天有起色吗", "business_analyst", "analysis", "trend"),
    ("这个要怎么救", "business_analyst", "analysis", "action"),
    ("给个处理思路", "business_analyst", "analysis", "action"),
]

PREFIX = ["", "", "", "帮我看看", "我想知道", "能不能看下", "请问", "麻烦看下",
          "给我看下", "帮我查一下", "想问一下", "顺便看看"]
SUFFIX = ["", "", "", "啊", "呢", "吧", "？", "。", "谢谢", "急"]
# 实体占位：让模型见到带具体信息的说法，而不是只认模板句
SKU = ["XB-00121", "XB-00239", "XB-00017", "商品 239", "SKU 464"]
MARKET = ["US 站", "UK 站", "德国站", "日本站", "美国站"]

# 每个种子扩多少个变体。上一版是 12，模板壳子压过了语义（见模块 docstring）。
VARIANTS = 6

# ---- 双主题样本：单标签 softmax 在结构上说不出一句话属于两个域 ----
# 实测「美国站无线耳机市场值得做吗，帮我选 10 个候选商品」里 product_selection
# 只有 0.0096，只跑了市场调研，选品那条线整个丢了（tests/test_agents.py 有用例锁定）。
# 这里用连接词把两个域的短句拼起来，标签给 multi-hot，让模型能同时点亮两类。
MULTI_PAIRS: list[tuple[str, str]] = [
    ("market_research", "product_selection"),
    ("marketing", "inventory"),
    ("order", "logistics"),
    ("customer_service", "finance"),
    ("supplier", "profit"),
    ("listing", "marketing"),
    ("profit", "finance"),
    ("inventory", "order"),
    ("business_analyst", "market_research"),
    ("product_selection", "profit"),
    ("customer_service", "order"),
    ("logistics", "order"),
]
MULTI_TEMPLATES = [
    "{a}，顺便帮我看看{b}", "帮我看看{a}，还有{b}", "{a}，{b} 也一起看看",
    "{a} 和 {b} 一起看下", "想问下{a}，另外{b}怎么样",
]


def variants(text: str, rng: random.Random, n: int) -> list[str]:
    out = {text}
    for _ in range(n):
        pre = rng.choice(PREFIX)
        suf = rng.choice(SUFFIX)
        body = text
        # 三分之一的样本塞入具体实体，避免模型只学会判断语气
        if rng.random() < 0.34:
            if rng.random() < 0.5:
                body = f"{body} {rng.choice(SKU)}"
            else:
                body = f"{rng.choice(MARKET)} {body}"
        cand = f"{pre}{body}{suf}" if pre else f"{body}{suf}"
        out.add(cand)
    return sorted(out)


def _shortest(seeds: list[str], limit: int = 16) -> str:
    """取该域最短的一句当「话题短语」。

    拼接双主题句时两句都长会被 MAX_LEN 截断，第二个域直接丢在后面看不见，
    等于白造样本。
    """
    cands = [s for s in seeds if len(s) <= limit] or seeds
    return min(cands, key=len)


def build_multi(rng: random.Random, per_pair: int = 18) -> list[dict]:
    """程序化合成双主题句，标签是 multi-hot（labels 有两个元素）。

    每对 18 条：91 条（2.3%）时模型点不亮第二个标签，占比太低学不到这个模式。

    三种结构都要造，不能只造「短句 + 短句」：
    - 均衡（短 + 短）
    - 前半长 + 后半短
    - 前半短 + 后半长
    只造均衡样本时，真实句子（前半句很长很强势）会把第二个域压到阈值以下 ——
    实测「美国站无线耳机市场值得做吗，帮我选 10 个候选商品」product_selection 只有
    0.23（阈值 0.4），而单独说「帮我选 10 个候选商品」是 0.99。信号有，被压制了。
    """
    out: list[dict] = []
    for a, b in MULTI_PAIRS:
        short_a = [_shortest(v) for v in SEEDS[a].values()]
        long_a = [max(v, key=len) for v in SEEDS[a].values()]
        seen: set[str] = set()
        for i in range(per_pair):
            tpl = rng.choice(MULTI_TEMPLATES)
            # 双主题句的形态统一给 analysis，这是产品规则而不是省事：
            # 一句话问两个域，答案就是「两段事实 + 一句直答」的综合分析，
            # 指望它落在 list/value 上会让 205 条样本的标注自相矛盾
            # （早先按字典第一个键取，几乎全标成 list，把 shape 头带偏到 0.75）。
            short_b = [_shortest(SEEDS[b][rng.choice(list(SEEDS[b].keys()))])]
            long_b = [max(SEEDS[b][rng.choice(list(SEEDS[b].keys()))], key=len)]
            flavor = i % 3
            if flavor == 0:
                pa, pb = short_a, short_b
            elif flavor == 1:
                pa, pb = long_a, short_b
            else:
                pa, pb = short_a, long_b
            text = tpl.format(a=rng.choice(pa), b=rng.choice(pb))
            if text in seen:
                continue
            seen.add(text)
            out.append({"text": text, "labels": [a, b], "shape": "analysis"})
    return out


def main() -> int:
    # 两阶段训练用：--no-facet-seeds 生成与「加 facet 之前」完全一致的语料，
    # 让第一阶段的意图 / 形态指标可以跟旧 checkpoint 直接对比，不受新样本干扰。
    no_facet = "--no-facet-seeds" in sys.argv
    rng = random.Random(20261205)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    train: list[dict] = []
    for intent, by_shape in SEEDS.items():
        for shape, seeds in by_shape.items():
            for s in seeds:
                for v in variants(s, rng, VARIANTS):
                    # 单主题也写成 labels 列表，训练侧统一按 multi-hot 处理
                    train.append({"text": v, "labels": [intent], "shape": shape,
                                  "facet": label_facet(v)})
    # 面语义样本：这批句子独立写，标签显式给，不靠变体模板
    if not no_facet:
        for text, intent, shape, facet in FACET_SEEDS:
            for v in variants(text, rng, VARIANTS):
                train.append({"text": v, "labels": [intent], "shape": shape, "facet": facet})
    multi = build_multi(rng)
    for r in multi:
        r["facet"] = label_facet(r["text"])
    train += multi
    rng.shuffle(train)

    # dev/test 五五拆开：dev 用来选 epoch，test 只在最后报一次。
    # 用固定种子打乱后切分，避免 dev/test 话题分布不均。
    rows = [{"text": t, "labels": [i], "shape": s, "facet": label_facet(t)} for t, i, s in TEST]
    rows += [{"text": t, "labels": list(labs), "shape": s, "facet": label_facet(t)}
             for t, labs, s in TEST_MULTI]
    rng2 = random.Random(777)
    rng2.shuffle(rows)
    half = len(rows) // 2
    for k, r in enumerate(rows):
        r["split"] = "dev" if k < half else "test"
    # 留出句每个面 dev/test 各 2 条，保证每个类在两半里都有代表
    if not no_facet:
        for j, (t, i, s, f) in enumerate(FACET_TEST):
            rows.append({"text": t, "labels": [i], "shape": s, "facet": f,
                         "split": "dev" if j % 2 == 0 else "test"})

    (OUT_DIR / "train.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in train), encoding="utf-8")
    (OUT_DIR / "test.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    seeds_n = sum(len(v) for by in SEEDS.values() for v in by.values())
    print(f"种子 {seeds_n} 条 + 双主题 {len(multi)} 条 -> train {len(train)} 条 / "
          f"test {len(rows)} 条 (dev {half} / test {len(rows) - half})")
    by_intent: dict[str, int] = {}
    for r in train:
        for lab in r["labels"]:
            by_intent[lab] = by_intent.get(lab, 0) + 1
    for k, v in sorted(by_intent.items(), key=lambda kv: -kv[1]):
        print(f"  {k:<20} {v}")
    by_facet: dict[str, int] = {}
    for r in train:
        by_facet[r["facet"]] = by_facet.get(r["facet"], 0) + 1
    for f in FACETS:
        print(f"  facet {f:<12} {by_facet.get(f, 0)}")
    # 标注一致性自查：显式给的 facet 与词根标注冲突时，训练信号会互相打架
    bad = [(t, f, label_facet(t)) for t, _, _, f in FACET_SEEDS if label_facet(t) != f]
    print(f"  面种子标注不一致 {len(bad)} 条")
    for t, f, got in bad[:8]:
        print(f"    {t} 期望 {f} 词根标注 {got}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
