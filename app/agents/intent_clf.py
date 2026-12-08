"""意图分类器推理封装。

模型由 scripts/train_intent_clf.py 训练得到（编码器 + 双头）：
  - intent：12 个业务域 + full_flow + greeting + out_of_scope
  - shape ：list / value / analysis

设计要点：
- 懒加载：API 启动不因为加载模型变慢，第一次提问时才载入。
- 失败即降级：模型文件缺失或加载异常时 available=False，调用方据此给出可读的
  错误提示，不能因为分类器坏了就静默走回关键词表 —— 那就等于把词表留着没删。
- 不在这里写任何关键词/正则兜底：那等于把词表换个地方放，问题没解决。
- 返回 top-3 概率分布：多 Agent 协同要按「第二名够不够高」决定要不要一起跑，
  只返回 argmax 就退化成单标签，多个相关域问句只能靠猜。

用法：
    clf = get_classifier()
    r = clf.classify("最近生意咋样")
    # {"intent": "business_analyst", "confidence": 0.93, "shape": "analysis",
    #  "top": [{"intent": "business_analyst", "p": 0.93}, ...]}
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

# 本地权重，禁止联网（没网也要能推理）
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = ROOT / "models" / "intent_clf"
MODEL_PATH = MODEL_DIR / "model.pt"
MAX_LEN = 64


class _Net:
    """与训练脚本保持一致的网络结构（编码器 + 两个归一化余弦头）。"""

    def __new__(cls, base: str, n_intent: int, n_shape: int, n_facet: int):
        import torch
        import torch.nn.functional as F
        import torch.nn as nn
        from transformers import AutoModel

        class CosHead(nn.Module):
            def __init__(self, dim: int, n: int) -> None:
                super().__init__()
                self.weight = nn.Parameter(torch.randn(n, dim) * 0.02)
                self.scale = nn.Parameter(torch.tensor(20.0))

            def forward(self, x):
                x = F.normalize(x, dim=-1)
                w = F.normalize(self.weight, dim=-1)
                return self.scale * (x @ w.t())

        class Net(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.encoder = AutoModel.from_pretrained(base)
                hidden = self.encoder.config.hidden_size
                self.drop = nn.Dropout(0.15)
                self.intent_head = CosHead(hidden, n_intent)
                self.shape_head = CosHead(hidden, n_shape)
                self.facet_head = CosHead(hidden, n_facet)

            def forward(self, input_ids, attention_mask):
                out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
                pooled = self.drop(out.last_hidden_state[:, 0])
                return (self.intent_head(pooled), self.shape_head(pooled),
                        self.facet_head(pooled))

        return Net()


class IntentClassifier:
    def __init__(self, path: Path = MODEL_PATH) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._model: Any = None
        self._tokenizer: Any = None
        self._torch: Any = None
        self._meta: dict[str, Any] = {}
        self._error = ""
        self._failed = False
        self._vec_cache: dict[tuple[str, ...], Any] = {}

    # ---------------- 加载 ----------------
    def _ensure(self) -> bool:
        """加载模型，返回是否可用。

        「已尝试」标记必须只在加载**结束后**置位。早先的写法在进入锁时就把它置 True，
        于是并发的第二个请求走快速路径看到 True、而模型还是 None，直接返回「未就绪」——
        实测并发 3 个请求时 8 条里 7 条被打成「意图模型没加载成功」。
        现在失败的线程会先拿到锁、在锁上等第一个线程加载完，不会再看到半成品状态。
        """
        if self._model is not None:
            return True
        if self._failed:
            return False
        with self._lock:
            if self._model is not None:
                return True
            if self._failed:
                return False
            if not self.path.exists():
                self._error = f"模型文件不存在：{self.path}"
                self._failed = True
                return False
            try:
                import torch
                from transformers import AutoTokenizer

                ckpt = torch.load(self.path, map_location="cpu", weights_only=False)
                net = _Net(ckpt["base"], len(ckpt["intents"]), len(ckpt["shapes"]),
                           len(ckpt.get("facets") or ["general"]))
                net.load_state_dict(ckpt["state_dict"])
                net.eval()
                self._torch = torch
                self._tokenizer = AutoTokenizer.from_pretrained(ckpt["base"])
                self._meta = ckpt
                self._model = net
            except Exception as exc:  # noqa: BLE001 - 分类器坏了不能拖垮助手
                self._error = f"{type(exc).__name__}: {exc}"
                self._model = None
                self._failed = True
        return self._model is not None

    @property
    def available(self) -> bool:
        return self._ensure()

    @property
    def error(self) -> str:
        self._ensure()
        return self._error

    @property
    def info(self) -> dict[str, Any]:
        if not self.available:
            return {"available": False, "error": self.error}
        return {
            "available": True,
            "base": self._meta.get("base"),
            "intents": self._meta.get("intents"),
            "shapes": self._meta.get("shapes"),
            "facets": self._meta.get("facets"),
            "facet_general_bias": self._meta.get("facet_general_bias"),
            "multi_threshold": self._meta.get("multi_threshold"),
            "dev_intent_acc": self._meta.get("dev_intent_acc"),
            "dev_label_f1": self._meta.get("dev_label_f1"),
            "dev_facet_acc": self._meta.get("dev_facet_acc"),
            "test_intent_acc": self._meta.get("test_intent_acc"),
            "test_shape_acc": self._meta.get("test_shape_acc"),
            "test_label_f1": self._meta.get("test_label_f1"),
            "test_facet_acc": self._meta.get("test_facet_acc"),
        }

    # ---------------- 推理 ----------------
    def classify(self, text: str, topk: int = 3) -> dict[str, Any] | None:
        """返回 {"intent","confidence","margin","shape","extras","top"}；不可用时 None。

        意图头是多标签（sigmoid），不是 softmax：
        - `intent` = 概率最高的那一类，用于选主 Agent；
        - `extras` = 概率过阈值的其余类，用于同一句里第二个域也一起跑；
        - `confidence` 是这个标签的 sigmoid 概率，`margin` 与第二名的差值。
        用 softmax 的话「问两个域」在结构上表达不出来。
        """
        text = (text or "").strip()
        if not text or not self._ensure():
            return None
        torch = self._torch
        enc = self._tokenizer([text], padding=True, truncation=True,
                              max_length=int(self._meta.get("max_len") or MAX_LEN),
                              return_tensors="pt")
        with torch.no_grad():
            li, ls, lf = self._model(enc["input_ids"], enc["attention_mask"])
            pi = torch.sigmoid(li)[0]
            ps = torch.softmax(ls, dim=-1)[0]
        return self._decode(pi, ps, lf[0], topk)

    def _decode(self, pi, ps, lf, topk: int = 3, th: float | None = None) -> dict[str, Any]:
        intents = self._meta["intents"]
        shapes = self._meta["shapes"]
        facets = self._meta.get("facets") or ["general"]
        # general 偏置是 dev 上校准出来的，用来抵消稀有类加权带来的过度触发
        bias = float(self._meta.get("facet_general_bias") or 0)
        fl = lf.clone()
        if bias and "general" in facets:
            fl[facets.index("general")] += bias
        pf = fl.softmax(dim=-1)
        thr = self._meta.get("multi_threshold", 0.5) if th is None else th
        conf, idx = float(pi.max()), int(pi.argmax())
        k = min(topk, len(pi))
        vals, ids = pi.topk(k)
        ranked = [{"intent": intents[int(i)], "p": round(float(v), 4)}
                  for v, i in zip(vals.tolist(), ids.tolist())]
        top2 = ranked[1]["p"] if len(ranked) > 1 else 0.0
        sconf, sidx = float(ps.max()), int(ps.argmax())
        fconf, fidx = float(pf.max()), int(pf.argmax())
        primary = intents[idx]
        extras = [r["intent"] for r in ranked[1:] if r["p"] >= thr]
        return {
            "intent": primary,
            "confidence": round(conf, 4),
            "margin": round(conf - top2, 4),
            "shape": shapes[sidx],
            "shape_confidence": round(sconf, 4),
            "facet": facets[fidx],
            "facet_confidence": round(fconf, 4),
            "extras": extras,
            "threshold": thr,
            "top": ranked,
        }

    # ---------------- 语义对齐：哪条事实在回答这一问 ----------------
    def _embed(self, texts: list[str]):
        """句向量（CLS + 归一化）。复用分类器的编码器，不额外加载模型。"""
        torch = self._torch
        enc = self._tokenizer(texts, padding=True, truncation=True,
                              max_length=int(self._meta.get("max_len") or MAX_LEN),
                              return_tensors="pt")
        with torch.no_grad():
            out = self._model.encoder(input_ids=enc["input_ids"],
                                      attention_mask=enc["attention_mask"])
            v = out.last_hidden_state[:, 0]
            return torch.nn.functional.normalize(v, dim=-1)

    def rank(self, query: str, candidates: list[str]) -> list[float] | None:
        """把候选条目按「与这一问的语义距离」排序用的分数；不可用时 None。

        同一个域挂着一堆指标，用户每次只问其中一面（「周转多少天」要周转，
        「有没有快卖完」要断货数）。Agent 的 evidence 顺序是固定写死的，
        拿它当答案顺序必然答错某一个面；再补一张「多少天→周转」的关键词表
        又会回到老路。这里直接用编码器算句子相似度 —— 泛化到没见过的说法，
        也不引入新的模型或线上服务。
        """
        cands = [c for c in candidates if c]
        if not cands or not self._ensure():
            return None
        key = tuple(cands)
        vec = self._vec_cache.get(key)
        if vec is None:
            vec = self._embed(list(cands))
            if len(self._vec_cache) > 256:      # 指标名组合有限，超了清一轮即可
                self._vec_cache.clear()
            self._vec_cache[key] = vec
        q = self._embed([query or ""])[0]
        sims = (vec @ q).tolist()
        return [float(s) for s in sims]

    def classify_batch(self, texts: list[str], batch: int = 64) -> list[dict[str, Any]]:
        if not self._ensure():
            return []
        torch = self._torch
        out: list[dict[str, Any]] = []
        for start in range(0, len(texts), batch):
            chunk = texts[start:start + batch]
            enc = self._tokenizer(chunk, padding=True, truncation=True,
                                  max_length=int(self._meta.get("max_len") or MAX_LEN),
                                  return_tensors="pt")
            with torch.no_grad():
                li, ls, lf = self._model(enc["input_ids"], enc["attention_mask"])
                pis = torch.sigmoid(li)
                pss = torch.softmax(ls, dim=-1)
            for row in range(len(chunk)):
                out.append(self._decode(pis[row], pss[row], lf[row]))
        return out


_singleton: IntentClassifier | None = None


def get_classifier() -> IntentClassifier:
    global _singleton
    if _singleton is None:
        _singleton = IntentClassifier()
    return _singleton
