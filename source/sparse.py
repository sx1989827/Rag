import json
from functools import cache
from FlagEmbedding import BGEM3FlagModel

SPARSE_DIM = 250002


@cache
def _get_sparse_model() -> BGEM3FlagModel:
    device = "cpu"
    return BGEM3FlagModel(
        "BAAI/bge-m3",
        devices=device,
        use_fp16=device != "cpu",
        passage_max_length=2048,
        query_max_length=512,
        batch_size=16,
    )


def to_sparsevec(weights: dict[str, float]) -> str:
    items = sorted((int(k) + 1, float(v)) for k, v in weights.items())
    return "{" + ",".join(f"{i}:{v}" for i, v in items) + f"}}/{SPARSE_DIM}"


def encode_corpus(texts: list[str]) -> tuple[list[str],list[str]]:
    if not texts:
        return [],[]
    out = _get_sparse_model().encode_corpus(texts, return_dense=True, return_sparse=True)
    dense = [json.dumps(v.tolist()) for v in out["dense_vecs"]]
    sparse = [to_sparsevec(w) for w in out["lexical_weights"]]
    return dense, sparse

def encode_query(text: str) -> tuple[str, str]:
    out = _get_sparse_model().encode_queries([text], return_dense=True, return_sparse=True)
    return json.dumps(out["dense_vecs"][0].tolist()), to_sparsevec(out["lexical_weights"][0])