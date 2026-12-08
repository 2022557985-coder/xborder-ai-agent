"""微调意图分类器（从 bge-small-zh 起步）。

结构：共享编码器 + 三个分类头
  - intent：15 类（12 个业务域 + full_flow + greeting + out_of_scope），**多标签**
  - shape ：3 类（list / value / analysis），单标签
  - facet ：9 类（general / loss / delist / restock / overstock / best / verdict / trend / action）
一次前向同时得出「问哪些域」「要清单/数字/判断」「问的是这个域的哪一面」。

为什么不用关键词表：路由是判别任务，词表只能覆盖见过的说法；模型学的是语义，
换个问法仍然能分对。这里不写任何匹配规则。

四处关键设计（都是被实测打过脸之后改的）：

1. **意图头是多标签（BCE），不是 softmax**。单标签在结构上说不出一句话属于两个域：
   「美国站无线耳机市场值得做吗，帮我选 10 个候选商品」里 product_selection 只有
   0.0096，选品那条线整个丢了（tests/test_agents.py 有用例锁定）。语料里用连接词
   合成双主题样本、标签给 multi-hot，模型才学得会「同时属于两类」。
2. **归一化余弦头 + 可学习温度**。bge 句向量是方向编码的，欧氏线性层会把模长也当
   特征学，小数据下容易死记；归一化后只比方向，泛化更稳。
3. **标签平滑 0.05 + dropout 0.15 + 分层学习率**（编码器 2e-5 / 头 1e-4）。
   上一版 loss 掉到 0.0096、独立测试句只有 0.897，是过拟合到模板壳子上。
4. **选 epoch 只看 dev，test 只在最后报一次**，避免一边调参一边报分。

用法：
  python scripts/train_intent_clf.py                # 训练并保存
  python scripts/train_intent_clf.py --epochs 6
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from torch import nn  # noqa: E402
from transformers import AutoModel, AutoTokenizer  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "intent"
OUT = ROOT / "models" / "intent_clf"
BASE = "BAAI/bge-small-zh-v1.5"
# 双主题句由两句拼成，48 会把第二个域截掉，等于白造样本
MAX_LEN = 64


class CosHead(nn.Module):
    """归一化余弦分类头：logits = scale * cos(x, w)。

    scale 可学习，作用等同温度：训练早期放大梯度，后期自动校准置信度。
    """

    def __init__(self, dim: int, n: int) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.randn(n, dim) * 0.02)
        self.scale = nn.Parameter(torch.tensor(20.0))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = F.normalize(x, dim=-1)
        w = F.normalize(self.weight, dim=-1)
        return self.scale * (x @ w.t())


class IntentModel(nn.Module):
    def __init__(self, base_name: str, n_intent: int, n_shape: int, n_facet: int) -> None:
        super().__init__()
        self.encoder = AutoModel.from_pretrained(base_name)
        hidden = self.encoder.config.hidden_size
        self.drop = nn.Dropout(0.15)
        self.intent_head = CosHead(hidden, n_intent)
        self.shape_head = CosHead(hidden, n_shape)
        self.facet_head = CosHead(hidden, n_facet)

    def forward(self, input_ids, attention_mask):
        out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        # bge 系列用 [CLS] 作为句向量
        pooled = self.drop(out.last_hidden_state[:, 0])
        return self.intent_head(pooled), self.shape_head(pooled), self.facet_head(pooled)


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def labels_of(row: dict) -> list[str]:
    """兼容旧的单标签字段 intent 和新的 labels 列表。"""
    if isinstance(row.get("labels"), list):
        return row["labels"]
    return [row["intent"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5, help="编码器学习率")
    ap.add_argument("--lr-head", type=float, default=1e-4, help="分类头学习率")
    ap.add_argument("--smooth", type=float, default=0.02, help="多标签 BCE 的目标平滑")
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--facet-weight", type=float, default=0.5,
                    help="facet 头损失权重；设 0 走两阶段训练的第一阶段（只训意图/形态）")
    args = ap.parse_args()

    torch.set_num_threads(args.threads)
    random.seed(20261205)
    torch.manual_seed(20261205)

    train = load_jsonl(DATA / "train.jsonl")
    holdout = load_jsonl(DATA / "test.jsonl")
    dev = [r for r in holdout if r.get("split") == "dev"]
    test = [r for r in holdout if r.get("split") == "test"]

    intents = sorted({lab for r in train for lab in labels_of(r)})
    shapes = sorted({r["shape"] for r in train})
    facets = sorted({r.get("facet", "general") for r in train})
    i2i = {k: n for n, k in enumerate(intents)}
    i2s = {k: n for n, k in enumerate(shapes)}
    i2f = {k: n for n, k in enumerate(facets)}

    def to_multi(rows: list[dict]) -> torch.Tensor:
        """multi-hot 目标。单主题一行只有一个 1，双主题有两个。

        做轻微目标平滑：正类目标 1-smooth、负类 smooth/n。BCE 上直接给 0/1 会让
        logits 一路推到 ±20，置信度虚高、错例也就跟着「很自信」——上一版的毛病。
        """
        y = torch.zeros(len(rows), len(intents))
        for i, r in enumerate(rows):
            for lab in labels_of(r):
                y[i, i2i[lab]] = 1.0
        if args.smooth > 0:
            y = y * (1 - args.smooth) + args.smooth / len(intents)
        return y

    tok = AutoTokenizer.from_pretrained(BASE)
    model = IntentModel(BASE, len(intents), len(shapes), len(facets))

    y_intent = to_multi(train)
    y_shape = torch.tensor([i2s[r["shape"]] for r in train])
    y_facet = torch.tensor([i2f[r.get("facet", "general")] for r in train])

    enc_params = list(model.encoder.parameters())
    head_params = [p for n, p in model.named_parameters() if not n.startswith("encoder.")]
    opt = torch.optim.AdamW([
        {"params": enc_params, "lr": args.lr, "weight_decay": 0.01},
        {"params": head_params, "lr": args.lr_head, "weight_decay": 0.0},
    ])
    steps_per_epoch = (len(train) + args.batch - 1) // args.batch
    total = steps_per_epoch * args.epochs
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min((s + 1) / max(total * 0.1, 1), (total - s) / max(total * 0.1, 1)))
    bce = nn.BCEWithLogitsLoss()
    ce = nn.CrossEntropyLoss(label_smoothing=0.05)

    def run(rows: list[dict], th: float = 0.5):
        """返回 (主标签准确率, shape 准确率, 标签集合 micro-F1, 错例, facet 准确率)。"""
        model.eval()
        ok_primary = ok_shape = ok_facet = 0
        tp = fp = fn = 0
        wrong: list[dict] = []
        with torch.no_grad():
            for start in range(0, len(rows), 64):
                chunk = rows[start:start + 64]
                enc = tok([r["text"] for r in chunk], padding=True, truncation=True,
                          max_length=MAX_LEN, return_tensors="pt")
                li, ls, lf = model(enc["input_ids"], enc["attention_mask"])
                prob = torch.sigmoid(li)
                pi = li.argmax(-1).tolist()
                ps = ls.argmax(-1).tolist()
                pf = lf.argmax(-1).tolist()
                for k, r in enumerate(chunk):
                    want = set(labels_of(r))
                    pred_primary = intents[pi[k]]
                    ok_primary += int(pred_primary in want)
                    ok_shape += int(shapes[ps[k]] == r["shape"])
                    ok_facet += int(facets[pf[k]] == r.get("facet", "general"))
                    got = {intents[j] for j, p in enumerate(prob[k].tolist()) if p >= th}
                    if not got:  # 阈值太高时至少保留主标签，避免空预测
                        got = {pred_primary}
                    tp += len(want & got)
                    fp += len(got - want)
                    fn += len(want - got)
                    if pred_primary not in want:
                        wrong.append({"text": r["text"], "want": sorted(want),
                                      "got": pred_primary,
                                      "conf": round(float(prob[k].max()), 3)})
        model.train()
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = 2 * prec * rec / max(prec + rec, 1e-9)
        return (ok_primary / max(len(rows), 1), ok_shape / max(len(rows), 1),
                f1, wrong, ok_facet / max(len(rows), 1))

    def tune_threshold(rows: list[dict]) -> tuple[float, float]:
        """在 dev 上挑多标签阈值，按标签集合 micro-F1。"""
        best_th, best_f1 = 0.5, -1.0
        for th in (0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.7):
            f1 = run(rows, th)[2]
            if f1 > best_f1:
                best_th, best_f1 = th, f1
        return best_th, best_f1

    print(f"train={len(train)} dev={len(dev)} test={len(test)} "
          f"intents={len(intents)} shapes={len(shapes)} facets={len(facets)} "
          f"多标签样本={sum(1 for r in train if len(labels_of(r)) > 1)}")
    print(f"steps/epoch={steps_per_epoch} total={total}")
    best = -1.0
    best_test = (0.0, 0.0, 0.0, 0.0)
    best_th = 0.5
    best_wrong: list[dict] = []
    history = []
    for ep in range(1, args.epochs + 1):
        t0 = time.time()
        order = list(range(len(train)))
        random.shuffle(order)
        running = 0.0
        for step in range(steps_per_epoch):
            idx = order[step * args.batch:(step + 1) * args.batch]
            if not idx:
                continue
            texts = [train[i]["text"] for i in idx]
            enc = tok(texts, padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
            li, ls, lf = model(enc["input_ids"], enc["attention_mask"])
            loss = (bce(li, y_intent[idx]) + 0.5 * ce(ls, y_shape[idx])
                    + args.facet_weight * ce(lf, y_facet[idx]))
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            running += float(loss)
            if (step + 1) % 20 == 0:
                print(f"  ep{ep} {step + 1}/{steps_per_epoch} loss={running / (step + 1):.4f}", flush=True)
        th, dev_f1 = tune_threshold(dev)
        dev_i, dev_s, _, _, dev_f = run(dev, th)
        # 选模型：路由正确是底线（标签集合 F1），面判对是加分项。
        # 权重 0.3 让两者冲突时优先保路由，路由持平（dev F1 常常早就到 1.0）时
        # 由 facet 决定留哪一版，避免第三个头白训。
        score = dev_f1 + (0.3 * dev_f if args.facet_weight > 0 else 0.0)
        history.append({"epoch": ep, "loss": round(running / steps_per_epoch, 4),
                        "dev_primary_acc": round(dev_i, 4), "dev_shape_acc": round(dev_s, 4),
                        "dev_facet_acc": round(dev_f, 4), "dev_label_f1": round(dev_f1, 4),
                        "threshold": th, "seconds": round(time.time() - t0, 1)})
        print(f"ep{ep} loss={running / steps_per_epoch:.4f} dev_primary={dev_i:.3f} "
              f"dev_shape={dev_s:.3f} dev_facet={dev_f:.3f} dev_f1={dev_f1:.3f} "
              f"score={score:.3f} th={th} ({time.time() - t0:.0f}s)", flush=True)
        if score >= best:
            best = score
            best_th = th
            ti, ts, tf1, best_wrong, tf = run(test, th)
            best_test = (ti, ts, tf1, tf)
            OUT.mkdir(parents=True, exist_ok=True)
            torch.save({
                "state_dict": model.state_dict(),
                "base": BASE, "max_len": MAX_LEN,
                "intents": intents, "shapes": shapes, "facets": facets,
                "multi_threshold": th,
                "dev_label_f1": round(dev_f1, 4),
                "dev_intent_acc": round(dev_i, 4),
                "dev_facet_acc": round(dev_f, 4),
                "test_intent_acc": round(best_test[0], 4),
                "test_shape_acc": round(best_test[1], 4),
                "test_label_f1": round(best_test[2], 4),
                "test_facet_acc": round(best_test[3], 4),
            }, OUT / "model.pt")
            (OUT / "labels.json").write_text(json.dumps(
                {"intents": intents, "shapes": shapes, "facets": facets},
                ensure_ascii=False, indent=1), encoding="utf-8")

    (OUT / "metrics.json").write_text(json.dumps(
        {"base": BASE, "train": len(train), "dev": len(dev), "test": len(test),
         "history": history, "threshold": best_th,
         "best_dev_label_f1": round(best, 4),
         "test_intent_acc": round(best_test[0], 4),
         "test_shape_acc": round(best_test[1], 4),
         "test_label_f1": round(best_test[2], 4),
         "test_facet_acc": round(best_test[3], 4),
         "test_wrong": best_wrong},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nbest dev score = {best:.3f} (th={best_th}) | test primary acc = {best_test[0]:.3f} | "
          f"test shape acc = {best_test[1]:.3f} | test label F1 = {best_test[2]:.3f} | "
          f"test facet acc = {best_test[3]:.3f}")
    for w in best_wrong:
        print(f"  错 {w['text']:<26} 期望 {w['want']} 预测 {w['got']} conf={w['conf']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
