import asyncio
from functools import cache

from openai.types.chat import ChatCompletionMessageParam, ChatCompletionSystemMessageParam, \
    ChatCompletionUserMessageParam
from openai.types.shared_params.response_format_json_schema import JSONSchema, ResponseFormatJSONSchema

from source.config import BASE_URL,API_KEY,MODEL
from ollama import AsyncClient
from openai import AsyncOpenAI
import json
from urllib.parse import quote
from source.database import Database
from source.sparse import encode_query_sparse
from source.types import DatabaseItem, QueryItem
from source.util import replace_first_remove_rest
from source.config import USER_PROMPT
from source.config import SYSTEM_PROMPT
import re
from typing import Any
import numpy as np
import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer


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
class Orchestrate:
    def __init__(self):
        self._codes: dict[str, str] = {}
        self._images: dict[str, str] = {}
        self._tables: dict[str, str] = {}
        self._references: dict[str, dict[str, Any]] = {}
        self._client = AsyncOpenAI(api_key=API_KEY,base_url=BASE_URL)
        self._db = Database()
        self._ollama=AsyncClient()
    def _replace_code(self,match: re.Match[str]):
        key = f"CODE_{len(self._codes) + 1}"
        self._codes[key] = match.group(1).strip()
        return f"\n\n[{key}]\n\n"

    async def _query(self,question: str, top_k: int):
        await self._db.connect()
        question_emb = (await self._ollama.embed(model="bge-m3", input=question)).embeddings[0]
        question_sparse = await asyncio.to_thread(encode_query_sparse, question)
        dense = await self._db.query(json.dumps(question_emb), top_k)
        sparse = await self._db.query_sparse(question_sparse, top_k)
        merged = {item.id: item for item in dense}
        for item in sparse:
            merged.setdefault(item.id, item)
        print(f"dense={len(dense)} sparse={len(sparse)} "
              f"sparse_only={len(merged) - len(dense)}")
        return list(merged.values())
    async def _output(self,data: list[QueryItem], question: str):
        if not data:
            return "Not mentioned in the references."
        context = ""
        for item in data:
            id = len(self._references) + 1
            ref_id = f"REF_{id}"
            self._references[ref_id] = {
                "path": item.path,
                "page": item.page,
                "section": " -> ".join(item.sections if item.sections else []),
                "type": item.type
            }
            if item.type == "image":
                key = f"IMG_{id}"
                self._images[key] = item.payload if item.payload else ""
                context += f"<ref id='{ref_id}'>\n\nImage Id:[{key}]\nImage Description:{item.content}\n\n</ref>\n\n"
                self._references[ref_id]["payload"] = item.payload
                self._references[ref_id]["key_id"] = key
            elif item.type == "table":
                key = f"TABLE_{id}"
                payload=item.payload if item.payload else ""
                self._tables[key] = payload
                table_content_line_list = payload.strip().splitlines()
                context += f"<ref id='{ref_id}'>\n\nTable Id:[{key}]\nTable Description:{item.content}\n\nTable Content{f'(rows 1-30 of {len(table_content_line_list)-2} shown)' if len(table_content_line_list) > 32 else "(all rows shown)"}:\n{"\n".join(table_content_line_list[:32]) if len(table_content_line_list) > 32 else payload.strip()}\n\n</ref>\n\n"
                self._references[ref_id]["payload"] = item.payload
                self._references[ref_id]["key_id"] = key
            else:
                new_text = re.sub(
                    r"```code\s*(.*?)\s*code```",
                    self._replace_code,
                    item.content,
                    flags=re.DOTALL
                )
                context += f"<ref id='{ref_id}'>\n\n{new_text}\n\n</ref>\n\n"

        schema = {
            "type": "object",
            "properties": {
                "used_images": {"type": "array", "items": {"type": "string"}},
                "used_tables": {"type": "array", "items": {"type": "string"}},
                "used_references": {
                    "type": "array",
                    "items": {"type": "string"}
                },
                "used_codes": {"type": "array", "items": {"type": "string"}},
                "answer": {"type": "string"}
            },
            "required": ["answer", "used_images", "used_tables", "used_references", "used_codes"]
        }
        if not MODEL:
            return ""
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(
                role="system",
                content=SYSTEM_PROMPT,
            ),
            ChatCompletionUserMessageParam(
                role="user",
                content=USER_PROMPT.format(context=context, question=question),
            ),
        ]
        print("start calling llm")
        with open("raw.md","w",encoding="utf-8") as f:
            json.dump(messages,f,ensure_ascii=False,indent=4)
        resp = await self._client.chat.completions.create(model=MODEL, messages=messages, stream=False, temperature=0, response_format=ResponseFormatJSONSchema(
                type="json_schema",
                json_schema=JSONSchema(
                    name="rag",
                    strict=True,
                    schema=schema,
                ),
            ),extra_body={"enable_thinking": False})
        result = resp.choices[0].message.content
        print("start parsing output")
        try:
            parsed = json.loads(result)
        except json.JSONDecodeError:
            parsed: Any = {"answer": result, "used_images": [], "used_tables": []}
        answer:str = parsed.get("answer", "")
        answer_list = answer.split("\n")
        for index,line in enumerate(answer_list):
            if re.search(r"\[REF_\d+\]",line):
                ref_list=re.findall(r"\[(REF_\d+)\]", line)
                ref_list=list(dict.fromkeys(ref_list))
                line=re.sub(r"\s*\[REF_\d+\]", "", line)
                line+="".join([f"[{item}]" for item in ref_list])
                answer_list[index]=line
        answer="\n".join(answer_list)
        answer = re.sub(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)\s*(/?)>", lambda m: f"`{m.group(0)}`", answer)
        used_images: list[str] = parsed.get("used_images", [])
        used_tables: list[str] = parsed.get("used_tables", [])
        cited = re.findall(r"\[(REF_\d+)\]", answer)
        used_references = list(dict.fromkeys(cited))
        for key, code in self._codes.items():
            answer = answer.replace(f"[{key}]", f"\n```\n{code}\n```\n")
        for reference_id in used_references:
            ref = self._references.get(reference_id)
            if not ref:
                continue
            if ref["type"] == "image" and not ref["key_id"] in used_images:
                used_images.append(ref["key_id"])
            elif ref["type"] == "table" and not ref["key_id"] in used_tables:
                used_tables.append(ref["key_id"])
        for key in used_tables.copy():
            if key in self._tables and answer.find(f"[{key}]") != -1:
                answer = answer.replace(f"[{key}]", f"\n\n{self._tables[key]}\n\n")
                used_tables.remove(key)
                for reference_id, obj in self._references.items():
                    if obj["type"] == "table" and obj["key_id"] == key and not reference_id in used_references:
                        used_references.append(reference_id)
        for key in used_images.copy():
            if key in self._images and answer.find(f"[{key}]") != -1:
                answer = answer.replace(f"[{key}]", f"\n\n![]({quote(self._images[key], safe='/:')})\n\n")
                used_images.remove(key)
                for reference_id, obj in self._references.items():
                    if obj["type"] == "image" and obj["key_id"] == key and not reference_id in used_references:
                        used_references.append(reference_id)
        for reference_id in used_references:
            ref = self._references.get(reference_id)
            if not ref:
                continue
            if ref["type"] == "image" and ref["key_id"] in used_images:
                answer = replace_first_remove_rest(answer, f"[{reference_id}]",
                                                   f"\n\n![]({quote(ref['payload'], safe='/:')})\n\n[{reference_id}]\n\n")
            elif ref["type"] == "table" and ref["key_id"] in used_tables:
                answer = replace_first_remove_rest(answer, f"[{reference_id}]",
                                                   f"\n\n{ref['payload']}\n\n[{reference_id}]\n\n")
        answer += "\n\n<details>\n<summary>References:</summary>\n\n"
        used_references.sort(key=lambda r: int(r.split("_")[1]))
        for reference_id in used_references:
            ref = self._references.get(reference_id)
            if not ref:
                continue
            answer += f"- **[{reference_id}]** {ref['path']}" +  (f"· {ref['section']} ·" if ref['section'] else " · ")+ f"p.{ref['page']} · {ref['type']}\n"
        answer += "\n</details>\n"
        return answer

    async def _rerank(self,data: list[QueryItem], question: str, size: int):
        pairs = [(question, item.embed_text) for item in data]
        scores: list[float] = await asyncio.to_thread(compute_scores,pairs, normalize=True)  # type: ignore
        arr_all = sorted(zip(data, scores), key=lambda o: o[1], reverse=True)  # type: ignore
        arr = [(d, s) for d, s in arr_all if s >= 0.3]
        if len(arr) < size:
            arr = [(d, s) for d, s in arr_all if s >= 0.03][:size]
        return arr[:size]

    def _mmr(self,data: list[tuple[QueryItem, float]], size: int):
        if not data:
            return []
        s = np.array([c[1] for c in data], dtype=float)
        min_max = (s - s.min()) / (s.max() - s.min() + 1e-8)
        embs = np.array([json.loads(c[0].embedding) for c in data], dtype=float)
        embs = embs / (np.linalg.norm(embs, axis=1, keepdims=True) + 1e-8)
        selected: list[int] = []
        remained = list(range(len(data)))
        while len(selected) < size and remained:
            best_i, best = None, -np.inf
            for i in remained:
                redundancy = max((float(embs[i] @ embs[j]) for j in selected), default=0.0)
                mmr = 0.85 * min_max[i] - (1 - 0.85) * redundancy
                if mmr > best:
                    best_i, best = i, mmr
            if best_i is not None:
                selected.append(best_i)
                remained.remove(best_i)
        return [data[i][0] for i in selected]

    async def _expand(self,data: list[QueryItem]):
        return await self._db.expand(data)
    async def process(self,question: str):
        self._codes = {}
        self._images = {}
        self._tables = {}
        self._references = {}
        print("start doing semantic search")
        data = await self._query(question, 30)
        print("start doing rerank")
        reranked_data = await self._rerank(data, question, 20)
        print("start doing mmr")
        result = self._mmr(reranked_data, 10)
        print("start doing expand")
        expand_data =await self._expand(result)
        print("start feeding results into llm")
        text = await self._output(expand_data, question)
        return text