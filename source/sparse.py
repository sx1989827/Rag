from functools import cache

import torch
from FlagEmbedding import BGEM3FlagModel

SPARSE_DIM = 250002


@cache
def _get_sparse_model() -> BGEM3FlagModel:
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    return BGEM3FlagModel(
        "BAAI/bge-m3",
        devices=device,
        use_fp16=device != "cpu",
        passage_max_length=2048,
        query_max_length=512,
        batch_size=16,
    )


def to_sparsevec(weights: dict[str, float]) -> str:
    # sparsevec 文本格式的索引从 1 开始，所以 token id 要 +1
    items = sorted((int(k) + 1, float(v)) for k, v in weights.items())
    return "{" + ",".join(f"{i}:{v}" for i, v in items) + f"}}/{SPARSE_DIM}"


def encode_corpus_sparse(texts: list[str]) -> list[str]:
    if not texts:
        return []
    out = _get_sparse_model().encode_corpus(texts, return_dense=False, return_sparse=True)
    return [to_sparsevec(w) for w in out["lexical_weights"]]


def encode_query_sparse(text: str) -> str:
    out = _get_sparse_model().encode_queries([text], return_dense=False, return_sparse=True)
    return to_sparsevec(out["lexical_weights"][0])