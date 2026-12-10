import asyncio
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import replace

import jiter
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionSystemMessageParam, \
    ChatCompletionUserMessageParam
from openai.types.shared_params.response_format_json_schema import JSONSchema, ResponseFormatJSONSchema

from source.config import BASE_URL, API_KEY, MODEL, MODEL_VLM, ROUTER_SYSTEM_PROMPT, ROUTER_USER_PROMPT, \
    SCHEMA, RouterSchema, STATIC_ADDRESS, OFFLINE
from openai import AsyncOpenAI
import json
from urllib.parse import quote
from source.database import Database
from source.switch import embed_query, generate_rerank
from source.types import QueryItem, OutputItem, OutputItemType
from source.util import replace_first_remove_rest
from source.config import USER_PROMPT
from source.config import SYSTEM_PROMPT
import re
from typing import Any, TypedDict
import numpy as np
class HistoryMessageItem(TypedDict):
    question: str
    answer: str

class Orchestrate:
    def __init__(self):
        self._codes: dict[str, str] = {}
        self._images: dict[str, str] = {}
        self._tables: dict[str, str] = {}
        self._references: dict[str, dict[str, Any]] = {}
        self._last_chunks:list[QueryItem]=[]
        self._history_message_deque:deque[HistoryMessageItem]=deque(maxlen=3)
        self._client = AsyncOpenAI(api_key=API_KEY,base_url=BASE_URL)
        self._db = Database()
        self._route_info:RouterSchema|None=None
        self.trace:dict[str, Any]|None=None
    def _replace_code(self,match: re.Match[str]):
        key = f"CODE_{len(self._codes) + 1}"
        self._codes[key] = match.group(1).strip()
        return f"\n\nCode Id:[{key}]\n<code>\n{self._codes[key]}\n</code>\n\n"

    async def _query(self,question: str, top_k: int):
        await self._db.connect()
        question_emb, question_sparse = await embed_query(question)
        dense = await self._db.query(question_emb, top_k)
        sparse = await self._db.query_sparse(question_sparse, top_k)
        merged = {item.id: item for item in dense}
        for item in sparse:
            merged.setdefault(item.id, item)
        print(f"dense={len(dense)} sparse={len(sparse)} "
              f"sparse_only={len(merged) - len(dense)}")
        return list(merged.values())
    async def _output(self,data: list[QueryItem], question: str)->AsyncGenerator[OutputItem, None]:
        if self.trace is not None:
            self.trace["context"] = [item.id for item in data]
            self.trace["context_text"] = [item.content[:800] for item in data]
            self.trace["empty_context"] = not data
        if not data:
            self._last_chunks=[]
            yield OutputItem(type=OutputItemType.ANSWER, content="Not mentioned in the references.")
            return
        context = ""
        for item in data:
            id = len(self._references) + 1
            ref_id = f"REF_{id}"
            self._references[ref_id] = {
                "path": item.path,
                "page": item.page,
                "section": " -> ".join(item.sections if item.sections else []),
                "type": item.type,
                "item":replace(item)
            }
            if item.type == "image":
                key = f"IMG_{id}"
                self._images[key] = STATIC_ADDRESS+quote(item.payload, safe='/:').split("/")[-1] if item.payload else ""
                context += f"<ref id='{ref_id}'>\n\nImage Id:[{key}]\nImage Description:{item.content}\n\n</ref>\n\n"
                self._references[ref_id]["payload"] = self._images[key]
                self._references[ref_id]["key_id"] = key
            elif item.type == "table":
                key = f"TABLE_{id}"
                payload=item.payload if item.payload else ""
                self._tables[key] = payload
                table_content_line_list = payload.strip().splitlines()
                context += f"<ref id='{ref_id}'>\n\nTable Id:[{key}]\nTable Description:{item.content}\n\nTable Content{f'(rows 1-50 of {len(table_content_line_list)-2} shown)' if len(table_content_line_list) > 52 else "(all rows shown)"}:\n{"\n".join(table_content_line_list[:52]) if len(table_content_line_list) > 52 else payload.strip()}\n\n</ref>\n\n"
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
        if not MODEL:
            yield OutputItem(type=OutputItemType.ANSWER, content="Model not supported")
            return
        yield OutputItem(type=OutputItemType.IMG, content=self._images)
        history_message="(none)"
        if len(self._history_message_deque)>0 and self._route_info and self._route_info.is_follow_up:
            history_message = "\n\n".join([f"question:{item['question']}\nanswer:{item['answer']}" for item in list(self._history_message_deque)])
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(
                role="system",
                content=SYSTEM_PROMPT,
            ),
            ChatCompletionUserMessageParam(
                role="user",
                content=USER_PROMPT.format(context=context, question=question,history=history_message),
            ),
        ]
        print("start calling llm")
        with open("raw.md","w",encoding="utf-8") as f:
            json.dump(messages,f,ensure_ascii=False,indent=4)
        yield OutputItem(type=OutputItemType.PROCESS, content="start feeding materials into llm")
        stream = await self._client.chat.completions.create(model=MODEL, messages=messages, stream=True, temperature=0, response_format=ResponseFormatJSONSchema(
                type="json_schema",
                json_schema=JSONSchema(
                    name="rag",
                    strict=True,
                    schema=SCHEMA,
                ),
            ),extra_body={"enable_thinking": False})
        buf, sent = "", 0
        try:
            async for chunk in stream:
                if not chunk.choices or not (d := chunk.choices[0].delta.content):
                    continue
                buf += d
                ans = jiter.from_json(buf.encode(), partial_mode="trailing-strings").get("answer", "")
                if len(ans) > sent:
                    yield OutputItem(type=OutputItemType.STREAM, content=ans[sent:])
                    sent = len(ans)
        finally:
            await stream.close()
        result = buf
        print("start parsing output")
        try:
            parsed = json.loads(result)
        except json.JSONDecodeError:
            parsed: Any = {"answer": result, "used_images": [], "used_tables": []}
        answer:str = parsed.get("answer", "")
        text = re.sub(r"\s*\[REF_\d+\]", "", answer)
        text = re.sub(r"\[IMG_\d+\]", "(image)", text)
        text = re.sub(r"\[TABLE_\d+\]", "(table)", text)
        text = re.sub(r"\[CODE_\d+\]", "(code example)", text)
        self._history_message_deque.append({
            "question": question,
            "answer": text,
        })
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
                answer = answer.replace(f"[{key}]", f"\n\n![]({self._images[key]})\n\n")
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
                                                   f"\n\n![]({ref['payload']})\n\n[{reference_id}]\n\n")
            elif ref["type"] == "table" and ref["key_id"] in used_tables:
                answer = replace_first_remove_rest(answer, f"[{reference_id}]",
                                                   f"\n\n{ref['payload']}\n\n[{reference_id}]\n\n")
        answer += "\n\n<details>\n<summary>References:</summary>\n\n"
        used_references.sort(key=lambda r: int(r.split("_")[1]))
        self._last_chunks = [self._references[r]["item"] for r in used_references if r in self._references]
        if self.trace is not None:
            self.trace["cited"] = [item.id for item in self._last_chunks]
        sorted_reference:dict[str,int]={}
        for reference_id in used_references:
            ref = self._references.get(reference_id)
            if not ref:
                continue
            sorted_reference[reference_id]=len(sorted_reference)+1
            answer += f"- **[{reference_id}]** {ref['path'].split('/')[-1]}" +  (f"· {ref['section']} ·" if ref['section'] else " · ")+ f"p.{ref['page']} · {ref['type']}\n"
        answer += "\n</details>\n"
        for key,value in sorted_reference.items():
            answer=answer.replace(f"[{key}]", f"[{value}]")
        yield OutputItem(type=OutputItemType.ANSWER, content=answer)
        return

    async def _rerank(self,data: list[QueryItem], question: str, size: int):
        arr_all = await generate_rerank(question,data)
        if self.trace is not None:
            self.trace.setdefault("candidates", []).extend(item.id for item in data)
            self.trace.setdefault("rerank_scores", []).extend((d.id, float(s)) for d, s in arr_all)
        if OFFLINE:
            arr = [(d, s) for d, s in arr_all if s >= 0.3]
            if len(arr) < size:
                arr = [(d, s) for d, s in arr_all if s >= 0.03][:size]
        else:
            arr = [(d, s) for d, s in arr_all if s >= 0.6]
            if len(arr) < 3:
                arr = arr_all[:3]
        if self.trace is not None:
            self.trace.setdefault("reranked", []).extend(d.id for d, _ in arr[:size])
        return arr[:size]

    def _mmr(self,data: list[tuple[QueryItem, float]], size: int,fusion:float):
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
                mmr = fusion * min_max[i] - (1 - fusion) * redundancy
                if mmr > best:
                    best_i, best = i, mmr
            if best_i is not None:
                selected.append(best_i)
                remained.remove(best_i)
        if self.trace is not None:
            self.trace.setdefault("mmr", []).extend(data[i][0].id for i in selected)
        return [data[i][0] for i in selected]

    async def _expand(self,data: list[QueryItem]):
        return await self._db.expand(data)
    async def _request_query_routing(self,question: str)->RouterSchema|None:
        history_message = "(none)"
        lang = "Chinese" if re.search(r"[\u4e00-\u9fff]", question) else "English"
        if len(self._history_message_deque) > 0:
            history_message = "\n\n".join(
                [f"question:{item['question']}\nanswer:{item['answer']}" for item in list(self._history_message_deque)])
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(
                role="system",
                content=ROUTER_SYSTEM_PROMPT,
            ),
            ChatCompletionUserMessageParam(
                role="user",
                content=ROUTER_USER_PROMPT.format(question=question, history=history_message,lang=lang),
            ),
        ]
        resp = await self._client.chat.completions.parse(model=MODEL_VLM, messages=messages, temperature=0,
                                                          response_format=RouterSchema, extra_body={"enable_thinking": False})
        result = resp.choices[0].message.parsed
        return result
    async def process(self,question: str)->AsyncGenerator[OutputItem,None]:
        self._codes = {}
        self._images = {}
        self._tables = {}
        self._references = {}
        print("start query routing")
        yield OutputItem(type=OutputItemType.PROCESS, content="start query routing")
        self._route_info,data = await asyncio.gather(self._request_query_routing(question),self._query(question, 30))
        if not self._route_info:
            self._last_chunks = []
            return
        print("query routing:", self._route_info)
        if self.trace is not None:
            self.trace["route"] = self._route_info.type
        if self._route_info.type=="chitchat":
            self._last_chunks = []
            yield OutputItem(type=OutputItemType.ANSWER,content=self._route_info.direct_reply)
            return
        else:
            if not self._route_info.is_follow_up:
                self._last_chunks = []
            if len(self._route_info.sub_queries) > 1:
                async def _process(sub_question:str):
                    sub_data = await self._query(sub_question, 15)
                    if self._route_info and self._route_info.is_follow_up and self._last_chunks:
                        sub_data_ids = [item.id for item in sub_data]
                        for item in self._last_chunks:
                            if not item.id in sub_data_ids:
                                sub_data.append(item)
                    sub_reranked_data = await self._rerank(sub_data, sub_question, 10)
                    sub_result = self._mmr(sub_reranked_data, 5, 0.85)
                    return sub_result
                yield OutputItem(type=OutputItemType.PROCESS, content="start handling sub queries")
                results=await asyncio.gather(*([_process(question) for question in self._route_info.sub_queries] or [_process(question)]))
                merged: dict[int, QueryItem] = {}
                for items in results:
                    for item in items:
                        merged.setdefault(item.id, item)
                mmr_data=list(merged.values())
                print("start doing expand")
                yield OutputItem(type=OutputItemType.PROCESS, content="start expand")
                expand_data = await self._expand(mmr_data)
                print("start feeding results into llm")
                generator = self._output(expand_data, question)
                async for obj in generator:
                    yield obj
                return
            else:
                real_question=question
                if len(self._history_message_deque)>0 and self._route_info.is_follow_up and self._route_info.sub_queries:
                    real_question=self._route_info.sub_queries[0]
                    data=await self._query(real_question, 30)
                top_rerank=20 if self._route_info.type=="lookup" else 30
                top_mmr=10 if self._route_info.type=="lookup" else 20
                fusion=0.85 if self._route_info.type=="lookup" else 0.6
                is_expand=True if self._route_info.type=="lookup" else False
                print("start doing rerank")
                if self._route_info.is_follow_up and self._last_chunks:
                    data_ids=[item.id for item in data]
                    for item in self._last_chunks:
                        if not item.id in data_ids:
                            data.append(item)
                else:
                    self._last_chunks=[]
                yield OutputItem(type=OutputItemType.PROCESS, content="start rerank")
                reranked_data = await self._rerank(data, real_question, top_rerank)
                print("start doing mmr")
                yield OutputItem(type=OutputItemType.PROCESS, content="start mmr")
                result = self._mmr(reranked_data, top_mmr,fusion)
                if is_expand:
                    print("start doing expand")
                    yield OutputItem(type=OutputItemType.PROCESS, content="start expand")
                    expand_data = await self._expand(result)
                else:
                    expand_data=result
                print("start feeding results into llm")
                generator = self._output(expand_data, question)
                async for obj in generator:
                    yield obj
                return
