"""在 dev 上重新标定多标签阈值，并写回 checkpoint。

为什么单独一个脚本：阈值是**事后校准**，不该为了换个阈值重训一遍模型。
训练脚本里用 F1 选阈值，但两类错误的代价并不对称 ——
漏掉第二个域 = 答案不完整；多跑一个域 = 多等几十秒、多一段事实。
所以这里用 F2（beta=2，更重召回）重标，同时把 F1 / 精确率 / 召回率都打出来看。

用法：python scripts/tune_intent_threshold.py [--beta 2]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import torch  # noqa: E402

from app.agents.intent_clf import MODEL_PATH, get_classifier  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data" / "intent"


def labels_of(row: dict) -> list[str]:
    return row.get("labels") or [row["intent"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--beta", type=float, default=2.0, help="F-beta 的 beta，>1 偏重召回")
    ap.add_argument("--split", default="dev")
    args = ap.parse_args()

    clf = get_classifier()
    if not clf.available:
        print("分类器不可用：", clf.error)
        return 1
    rows = [json.loads(x) for x in (DATA / "test.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()]
    rows = [r for r in rows if r.get("split") == args.split]
    if not rows:
        print("没有样本")
        return 1

    tok = clf._tokenizer
    model = clf._model
    intents = clf._meta["intents"]
    enc = tok([r["text"] for r in rows], padding=True, truncation=True,
              max_length=int(clf._meta.get("max_len") or 64), return_tensors="pt")
    with torch.no_grad():
        li, _, _ = model(enc["input_ids"], enc["attention_mask"])
        probs = torch.sigmoid(li)

    print(f"{args.split} 共 {len(rows)} 条，其中多标签 {sum(1 for r in rows if len(labels_of(r)) > 1)} 条")
    b2 = args.beta ** 2
    best = (-1.0, 0.5, (0, 0, 0))
    print(f"{'阈值':>6} {'精确':>7} {'召回':>7} {'F1':>7} {f'F{args.beta:g}':>7}")
    for th in (0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.6):
        tp = fp = fn = 0
        for i, r in enumerate(rows):
            want = set(labels_of(r))
            p = probs[i].tolist()
            got = {intents[j] for j, v in enumerate(p) if v >= th}
            if not got:
                got = {intents[int(probs[i].argmax())]}
            tp += len(want & got)
            fp += len(got - want)
            fn += len(want - got)
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = 2 * prec * rec / max(prec + rec, 1e-9)
        f2 = (1 + b2) * prec * rec / max(b2 * prec + rec, 1e-9)
        mark = ""
        if f2 > best[0]:
            best = (f2, th, (tp, fp, fn))
            mark = "  <-"
        print(f"{th:>6} {prec:>7.3f} {rec:>7.3f} {f1:>7.3f} {f2:>7.3f}{mark}")

    f2, th, (tp, fp, fn) = best
    print(f"\n选定阈值 {th}（F{args.beta:g}={f2:.3f}，tp={tp} fp={fp} fn={fn}）")
    ckpt = torch.load(MODEL_PATH, map_location="cpu", weights_only=False)
    old = ckpt.get("multi_threshold")
    ckpt["multi_threshold"] = th
    ckpt["tuned_beta"] = args.beta
    torch.save(ckpt, MODEL_PATH)
    print(f"已写回 {MODEL_PATH}（原阈值 {old} → {th}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
