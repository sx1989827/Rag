import asyncio
import json
from functools import cache
from typing import Any

import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification

from source.config import OFFLINE, API_KEY, EMBED_MODEL, BASE_URL
from source.sparse import encode_corpus, to_sparsevec, encode_query
import dashscope

from source.types import QueryItem

SPARSE_DIM=250002


@cache
def _get_reranker():
    tok = AutoTokenizer.from_pretrained("BAAI/bge-reranker-v2-m3")
    model = AutoModelForSequenceClassification.from_pretrained("BAAI/bge-reranker-v2-m3").eval()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model.to(device)
    return tok, model, device


@torch.no_grad()
def compute_scores(pairs, normalize=True, max_length=512):
    _tok,_model,_device = _get_reranker()
    inputs = _tok(pairs, padding=True, truncation=True,
                  return_tensors="pt", max_length=max_length).to(_device)
    logits = _model(**inputs, return_dict=True).logits.view(-1).float()
    if normalize:
        logits = torch.sigmoid(logits)
    return logits.cpu().tolist()

@cache
def _client() -> dashscope.AsyncClient:
    return dashscope.AsyncClient(api_key=API_KEY,base_url=BASE_URL.replace("/compatible-mode/v1", "/api/v1"))

def _to_sparsevec(entries: list[dict]) -> str:
    items = sorted((e["index"] + 1, float(e["value"])) for e in entries)
    return "{" + ",".join(f"{i}:{v}" for i, v in items) + f"}}/{SPARSE_DIM}"

async def _embed(texts: list[str], text_type: str) -> list[tuple[str, str]]:
    resp = await _client().embeddings.create(
        model=EMBED_MODEL,
        input=texts,
        dimension=1024,
        output_type="dense&sparse",
        text_type=text_type,
    )
    items = sorted(resp.embeddings, key=lambda e: e.index)
    if len(items) != len(texts):
        raise RuntimeError(f"embedding count mismatch: {len(items)} != {len(texts)}")
    return [(json.dumps(e.embedding), _to_sparsevec(getattr(e, "sparse_embedding", None) or [])) for e in items]


async def embed_contents(texts:list[str])->tuple[list[str],list[str]]:
    if OFFLINE:
        return await asyncio.to_thread(encode_corpus, texts)
    else:
        sem = asyncio.Semaphore(5)
        async def run(batch: list[str]):
            async with sem:
                return await _embed(batch, "document")
        batches = [texts[i:i + 10] for i in range(0, len(texts), 10)]
        results = await asyncio.gather(*[run(b) for b in batches])
        pairs = [p for r in results for p in r]
        return [d for d, _ in pairs], [s for _, s in pairs]

async def embed_query(question: str)->tuple[str,str]:
    if OFFLINE:
        return await asyncio.to_thread(encode_query, question)
    else:
        return (await _embed([question], "query"))[0]

async def generate_rerank(question:str,data: list[QueryItem])->list[tuple[QueryItem,float]]:
    if not data:
        return []
    pairs = [(question, item.embed_text) for item in data]
    if OFFLINE:
        scores: list[float] = await asyncio.to_thread(compute_scores, pairs, normalize=True)  # type: ignore
        arr_all = sorted(zip(data, scores), key=lambda o: o[1], reverse=True)
        return arr_all
    else:
        resp = await _client().rerank.create(
            model="qwen3-rerank",
            query=question,
            documents=[item.embed_text for item in data],
            instruct="Given a question about a book, retrieve passages from the book that answer the question.",
        )
        results=[(data[item.index],item.relevance_score ) for item in resp.results]
        return results
