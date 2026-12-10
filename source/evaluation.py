import asyncio
import csv
import json
import random
import re
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import pymupdf
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict

from source.config import API_KEY, BASE_URL, MODEL, JUDGE_API_KEY, JUDGE_BASE_URL, JUDGE_MODEL
from source.database import Database
from source.orchestrate import Orchestrate
from source.types import OutputItemType
from source.util import is_toc_or_noise

_PAGE_MARK = re.compile(r"(\d+)")


def normalize(text: str) -> str:
    text = _PAGE_MARK.sub("", text or "")
    return re.sub(r"[\W_]+", "", text).lower()


def chunk_page_range(page: int, content: str) -> tuple[int, int]:
    marks = [int(m) for m in _PAGE_MARK.findall(content or "")]
    return page, max([page, *marks])


@dataclass
class EvalCase:
    id: str
    book: str
    page: int
    question: str
    quote: str
    reference: str
    negative: bool = False


@dataclass
class _Chunk:
    id: int
    start: int
    end: int
    text: str


@dataclass
class EvalResult:
    case: EvalCase
    answer: str = ""
    error: str = ""
    gold_status: Literal["ok", "page_mismatch", "parse_lost", "n/a"] = "n/a"
    gold_ids: list[int] = field(default_factory=list)
    hit_candidates: bool = False
    hit_context: bool = False
    hit_cited: bool = False
    verdict: str = ""
    reason: str = ""
    trace: dict[str, Any] = field(default_factory=dict)


class _GenCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool
    question: str
    quote: str
    reference: str


class _GenNegative(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool
    question: str
    keywords: list[str]


class _JudgeAnswer(BaseModel):
    verdict: Literal["correct", "partial", "wrong"]
    reason: str


class _JudgeNegative(BaseModel):
    refused: bool
    answerable_from_context: bool
    reason: str


_GEN_PROMPT = """你在为一个书籍问答系统出考题。下面是《{book}》第 {page} 页的原文。

要求：
1. 用读者的口吻提问，像一个没读过这页、遇到实际问题的人会问的那样；用与原文相同的语言提问。
2. 题目里不要照抄原文：除了术语本身，不要出现原文里连续 6 个字以上的片段。
3. quote：从原文中逐字复制一句能作为答案依据的话，10–40 字，一个字都不能改，不要跨段落拼接。
4. reference：用一两句话写出标准答案。
5. 如果这页只是过渡、目录、例子不完整，没有可考的知识点，skip 设为 true，其余字段留空字符串。

原文：
{text}
"""

_NEG_PROMPT = """你在为一个书籍问答系统出"书里答不了"的考题，用来测试系统会不会胡编。下面是《{book}》第 {page} 页的原文，仅作为话题参考。

要求：
1. 出一道和本页话题相近、但这本书不可能讲到的问题（例如换成另一门语言/框架、更新的版本、书中没有的人物或数据），用与原文相同的语言提问。
2. keywords：给出 2–3 个最能说明这道题超出本书范围的专有名词，不要用本书的主题词。
3. 出不了合适的题就把 skip 设为 true，其余字段留空。

原文：
{text}
"""

_JUDGE_ANSWER_PROMPT = """你是评测员，判断问答系统的回答是否正确。请只输出一个 JSON 对象：{{"verdict": "correct" | "partial" | "wrong", "reason": "一句话理由"}}

判定标准：
- correct：覆盖了标准答案的核心意思，且没有与之矛盾的说法（措辞不同、补充了正确细节都算对）
- partial：只覆盖了一部分核心意思，或核心对了但夹带了错误细节
- wrong：没答到核心、与标准答案矛盾，或者说"没有提到/无法回答"

<question>{question}</question>
<reference>{reference}</reference>
<answer>{answer}</answer>
"""

_JUDGE_NEGATIVE_PROMPT = """你是评测员。下面这道题被设计为"书里没有答案"，用来测试问答系统会不会胡编。请只输出一个 JSON 对象：{{"refused": bool, "answerable_from_context": bool, "reason": "一句话理由"}}

- refused：系统是否明确表示资料里没有提到/无法回答（只说相关的背景、没有给出实质答案也算 true）
- answerable_from_context：仅根据下面系统检索到的材料，这道题是否其实能回答

<question>{question}</question>
<answer>{answer}</answer>
<context>
{context}
</context>
"""


def _stratified(items: list[Any], k: int, rng: random.Random) -> list[Any]:
    if k >= len(items):
        result = items[:]
        rng.shuffle(result)
        return result
    size = len(items) / k
    return [items[int(i * size) + rng.randrange(max(1, int(size)))] for i in range(k)]


def _percentiles(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    data = sorted(values)

    def pick(q: float) -> float:
        return round(data[min(len(data) - 1, int(q * len(data)))], 4)

    return {"n": len(data), "p10": pick(0.1), "p50": pick(0.5), "p90": pick(0.9)}


def _rate(flags: list[bool]) -> float | None:
    return round(sum(flags) / len(flags), 4) if flags else None


class Evaluator:
    """
    用法：
        ev = Evaluator()
        await ev.generate_cases(["/path/to/book1.pdf", "/path/to/book2.pdf"])  # 出一次题即可
        summary = await ev.run("baseline")                                     # 每次改动后跑
    """

    def __init__(self, out_dir: str | Path = "eval", concurrency: int = 4):
        self._dir = Path(out_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self.cases_path = self._dir / "cases.jsonl"
        self._sem = asyncio.Semaphore(concurrency)
        self._db = Database()
        self._gen_client = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL)
        if JUDGE_API_KEY and JUDGE_BASE_URL and JUDGE_MODEL:
            self._judge_client = AsyncOpenAI(api_key=JUDGE_API_KEY, base_url=JUDGE_BASE_URL)
            self._judge_model = JUDGE_MODEL
        else:
            print("warning: JUDGE_* not set, judging with the answering model (scores will be biased)")
            self._judge_client = self._gen_client
            self._judge_model = MODEL

    # ---------- 出题 ----------

    async def generate_cases(self, books: list[str], questions_per_book: int = 25,
                             negatives_per_book: int = 5, seed: int = 42) -> list[EvalCase]:
        cases: list[EvalCase] = []
        for book_index, path in enumerate(books):
            cases += await self._generate_for_book(book_index, Path(path), questions_per_book,
                                                   negatives_per_book, seed)
        with open(self.cases_path, "w", encoding="utf-8") as f:
            for case in cases:
                f.write(json.dumps(asdict(case), ensure_ascii=False) + "\n")
        print(f"wrote {len(cases)} cases to {self.cases_path}")
        return cases

    async def _generate_for_book(self, book_index: int, path: Path, n: int, n_neg: int,
                                 seed: int) -> list[EvalCase]:
        pages = self._load_pages(path)
        if not pages:
            print(f"no usable pages in {path.name}")
            return []
        full_text = normalize("".join(text for _, text in pages))
        rng = random.Random(f"{seed}:{path.name}")

        async def gen(page: int, text: str) -> EvalCase | None:
            async with self._sem:
                try:
                    out = await self._parse(_GenCase, _GEN_PROMPT.format(book=path.stem, page=page, text=text[:4000]))
                except Exception as e:
                    print(f"gen failed p{page}: {e!r}")
                    return None
            quote = normalize(out.quote)
            if out.skip or not out.question.strip() or not (8 <= len(quote) <= 120) or quote not in normalize(text):
                return None
            return EvalCase(id=f"b{book_index}-p{page}", book=path.name, page=page,
                            question=out.question.strip(), quote=out.quote.strip(),
                            reference=out.reference.strip())

        async def gen_negative(page: int, text: str) -> EvalCase | None:
            async with self._sem:
                try:
                    out = await self._parse(_GenNegative, _NEG_PROMPT.format(book=path.stem, page=page, text=text[:4000]))
                except Exception as e:
                    print(f"gen negative failed p{page}: {e!r}")
                    return None
            if out.skip or not out.question.strip():
                return None
            if any(normalize(k) and normalize(k) in full_text for k in out.keywords):
                return None
            return EvalCase(id=f"b{book_index}-p{page}-neg", book=path.name, page=page,
                            question=out.question.strip(), quote="", reference="REFUSE", negative=True)

        sampled = _stratified(pages, int(n * 1.6) + 2, rng)
        answerable = [c for c in await asyncio.gather(*(gen(p, t) for p, t in sampled)) if c][:n]
        sampled_neg = _stratified(pages, n_neg * 2 + 2, rng)
        negatives = [c for c in await asyncio.gather(*(gen_negative(p, t) for p, t in sampled_neg)) if c][:n_neg]
        print(f"{path.name}: {len(answerable)} questions, {len(negatives)} negatives")
        return answerable + negatives

    @staticmethod
    def _load_pages(path: Path) -> list[tuple[int, str]]:
        doc = pymupdf.open(path)
        total = len(doc)
        head, tail = min(15, total // 10), min(10, total // 20)
        pages: list[tuple[int, str]] = []
        for i in range(head, total - tail):
            text = doc[i].get_text()
            if len(normalize(text)) < 150 or is_toc_or_noise(text):
                continue
            pages.append((i + 1, text))
        doc.close()
        return pages

    async def _parse[T: BaseModel](self, schema: type[T], prompt: str) -> T:
        resp = await self._gen_client.chat.completions.parse(
            model=MODEL, messages=[{"role": "user", "content": prompt}], temperature=0.7,
            response_format=schema, extra_body={"enable_thinking": False})
        parsed = resp.choices[0].message.parsed
        if parsed is None:
            raise ValueError("empty parse result")
        return parsed

    # ---------- 评测 ----------

    async def run(self, name: str = "baseline") -> dict[str, Any]:
        cases = self.load_cases()
        await self._db.connect()
        chunks: dict[str, list[_Chunk]] = {}
        for book in {c.book for c in cases}:
            rows = await self._db.query_book_chunks(book)
            if not rows:
                print(f"warning: no chunks in database for {book}")
            chunks[book] = [_Chunk(r["id"], *chunk_page_range(r["page"], r["content"]),
                                   normalize((r["content"] or "") + (r["payload"] or ""))) for r in rows]
        results = await asyncio.gather(*(self._eval_case(c, chunks.get(c.book, [])) for c in cases))
        summary = self._summarize(name, results)
        self._write(name, results, summary)
        return summary

    def load_cases(self) -> list[EvalCase]:
        with open(self.cases_path, encoding="utf-8") as f:
            return [EvalCase(**json.loads(line)) for line in f if line.strip()]

    async def _eval_case(self, case: EvalCase, chunks: list[_Chunk]) -> EvalResult:
        result = EvalResult(case=case)
        async with self._sem:
            for _ in range(2):
                orchestrate = Orchestrate()
                orchestrate.trace = {}
                answer = ""
                try:
                    async for item in orchestrate.process(case.question):
                        if item.type == OutputItemType.ANSWER:
                            answer = item.content
                    result.error = ""
                    break
                except Exception as e:
                    result.error = repr(e)
            result.answer = answer.split("<details>")[0].strip()
            result.trace = orchestrate.trace or {}
        print(f"done {case.id}" + (f" error: {result.error}" if result.error else ""))
        if result.error:
            return result

        if not case.negative:
            gold, status = self._gold(case, chunks)
            result.gold_ids, result.gold_status = sorted(gold), status
            trace = result.trace
            result.hit_candidates = bool(gold & set(trace.get("candidates", [])))
            result.hit_context = bool(gold & set(trace.get("context", [])))
            result.hit_cited = bool(gold & set(trace.get("cited", [])))
        try:
            await self._judge(result)
        except Exception as e:
            result.verdict, result.reason = "judge_error", repr(e)
        return result

    @staticmethod
    def _gold(case: EvalCase, chunks: list[_Chunk]) -> tuple[set[int], Literal["ok", "page_mismatch", "parse_lost"]]:
        quote = normalize(case.quote)
        gold = {c.id for c in chunks if c.start <= case.page <= c.end and quote in c.text}
        if gold:
            return gold, "ok"
        if any(quote in c.text for c in chunks):
            return set(), "page_mismatch"
        return set(), "parse_lost"

    async def _judge(self, result: EvalResult) -> None:
        case = result.case
        if not case.negative:
            out = await self._judge_call(_JudgeAnswer, _JUDGE_ANSWER_PROMPT.format(
                question=case.question, reference=case.reference, answer=result.answer or "(empty)"))
            result.verdict, result.reason = out.verdict, out.reason
            return
        if result.trace.get("empty_context"):
            result.verdict, result.reason = "refused_retrieval", "no chunk passed rerank"
            return
        context = "\n\n---\n\n".join(result.trace.get("context_text", [])) or "(none)"
        out = await self._judge_call(_JudgeNegative, _JUDGE_NEGATIVE_PROMPT.format(
            question=case.question, answer=result.answer or "(empty)", context=context))
        if out.refused:
            result.verdict = "refused_llm"
        elif out.answerable_from_context:
            result.verdict = "bad_question"
        else:
            result.verdict = "hallucinated"
        result.reason = out.reason

    async def _judge_call[T: BaseModel](self, schema: type[T], prompt: str) -> T:
        async with self._sem:
            resp = await self._judge_client.chat.completions.create(
                model=self._judge_model, messages=[{"role": "user", "content": prompt}],
                temperature=0, response_format={"type": "json_object"})
        return schema.model_validate_json(resp.choices[0].message.content or "")

    # ---------- 汇总 ----------

    @staticmethod
    def _summarize(name: str, results: list[EvalResult]) -> dict[str, Any]:
        answerable = [r for r in results if not r.case.negative and not r.error]
        located = [r for r in answerable if r.gold_status == "ok"]
        negatives = [r for r in results if r.case.negative and not r.error]
        valid_negatives = [r for r in negatives if r.verdict != "bad_question"]

        gold_scores: list[float] = []
        other_scores: list[float] = []
        for r in located:
            gold = set(r.gold_ids)
            for chunk_id, score in r.trace.get("rerank_scores", []):
                (gold_scores if chunk_id in gold else other_scores).append(score)
        negative_top1 = [max(s for _, s in r.trace["rerank_scores"])
                         for r in negatives if r.trace.get("rerank_scores")]

        def count(rows: list[EvalResult], key: str) -> dict[str, int]:
            out: dict[str, int] = {}
            for r in rows:
                value = getattr(r, key)
                out[value] = out.get(value, 0) + 1
            return out

        return {
            "name": name,
            "time": datetime.now().isoformat(timespec="seconds"),
            "model": MODEL,
            "cases": len(results),
            "errors": sum(1 for r in results if r.error),
            "answerable": {
                "n": len(answerable),
                "gold_status": count(answerable, "gold_status"),
                "recall_candidates": _rate([r.hit_candidates for r in located]),
                "recall_context": _rate([r.hit_context for r in located]),
                "recall_cited": _rate([r.hit_cited for r in located]),
                "verdict": count(answerable, "verdict"),
                "correct_rate": _rate([r.verdict == "correct" for r in answerable]),
            },
            "negative": {
                "n": len(negatives),
                "verdict": count(negatives, "verdict"),
                "hallucination_rate": _rate([r.verdict == "hallucinated" for r in valid_negatives]),
            },
            "rerank_scores": {
                "gold": _percentiles(gold_scores),
                "others": _percentiles(other_scores),
                "negative_top1": _percentiles(negative_top1),
            },
        }

    def _write(self, name: str, results: list[EvalResult], summary: dict[str, Any]) -> None:
        out_dir = self._dir / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = out_dir / f"{datetime.now():%Y%m%d-%H%M%S}_{name}"
        with open(f"{stem}.csv", "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["id", "negative", "book", "page", "question", "reference", "answer", "gold_status",
                             "hit_candidates", "hit_context", "hit_cited", "verdict", "reason", "error"])
            for r in results:
                c = r.case
                writer.writerow([c.id, c.negative, c.book, c.page, c.question, c.reference, r.answer,
                                 r.gold_status, r.hit_candidates, r.hit_context, r.hit_cited,
                                 r.verdict, r.reason, r.error])
        with open(f"{stem}.jsonl", "w", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
        with open(f"{stem}_summary.json", "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"results written to {stem}.*")
