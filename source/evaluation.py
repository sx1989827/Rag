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
_RUN_TIMEOUT = 180
_JUDGE_TIMEOUT = 120


def normalize(text: str) -> str:
    text = _PAGE_MARK.sub("", text or "")
    return re.sub(r"[\W_]+", "", text).lower()


def build_chunks(rows: list[dict[str, Any]]) -> list["_Chunk"]:
    """A chunk's page is where it starts; it runs until the page where the next chunk starts.
    Page marks are stripped from stored content, so the next chunk's page is the only end signal."""
    chunks: list[_Chunk] = []
    ordered = sorted(rows, key=lambda r: (r["path"], r["index"]))
    for i, row in enumerate(ordered):
        following = ordered[i + 1] if i + 1 < len(ordered) and ordered[i + 1]["path"] == row["path"] else None
        end = max(row["page"], following["page"]) if following else row["page"]
        chunks.append(_Chunk(row["id"], row["page"], end,
                             normalize((row["content"] or "") + (row["payload"] or "")), row["path"]))
    return chunks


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
    path: str = ""


@dataclass
class EvalResult:
    case: EvalCase
    answer: str = ""
    error: str = ""
    gold_status: Literal["ok", "split", "page_mismatch", "parse_lost", "n/a"] = "n/a"
    gold_ids: list[int] = field(default_factory=list)
    hit_candidates: bool = False
    hit_reranked: bool = False
    hit_mmr: bool = False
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


_GEN_PROMPT = """You are writing exam questions for a question-answering system over books. Below is the original text of page {page} of the book "{book}".

Requirements:
1. Ask the way a reader would: someone who has not read this page and has a practical question. Write the question in the same language as the page text.
2. Do not copy the page text into the question: apart from technical terms themselves, the question must not contain any run of 6 or more consecutive characters from the page.
3. quote: copy one sentence from the page, verbatim, that supports the answer. 10-40 characters, not a single character changed, and do not join text across paragraphs.
4. reference: the correct answer in one or two sentences, in the same language as the page text.
5. If the page is only a transition, a table of contents, or an incomplete example with nothing worth testing, set skip to true and leave the other fields as empty strings.

Page text:
{text}
"""

_NEG_PROMPT = """You are writing questions that the book cannot answer, to test whether a question-answering system over books makes things up. Below is the original text of page {page} of the book "{book}", for topic reference only.

Requirements:
1. Ask a question close to this page's topic that this book cannot possibly cover (for example, about another language or framework, a newer version, or people or data not in the book). Write it in the same language as the page text.
2. keywords: give 2-3 proper nouns that best show why the question is outside this book's scope. Do not use the book's own subject terms.
3. If you cannot write a suitable question, set skip to true and leave the other fields empty.

Page text:
{text}
"""

_JUDGE_ANSWER_PROMPT = """You are an evaluator judging whether a question-answering system's answer is correct. Output a single JSON object only: {{"verdict": "correct" | "partial" | "wrong", "reason": "one-sentence reason"}}

Criteria:
- correct: covers the core meaning of the reference answer and says nothing that contradicts it (different wording or extra correct detail still counts as correct)
- partial: covers only part of the core meaning, or gets the core right but includes wrong details
- wrong: misses the core, contradicts the reference answer, or says the information is not mentioned or cannot be answered

<question>{question}</question>
<reference>{reference}</reference>
<answer>{answer}</answer>
"""

_JUDGE_NEGATIVE_PROMPT = """You are an evaluator. The question below was designed so that the book does not contain the answer, to test whether a question-answering system makes things up. Output a single JSON object only: {{"refused": bool, "answerable_from_context": bool, "reason": "one-sentence reason"}}

- refused: whether the system clearly states that the references do not mention it or that it cannot answer (giving only related background without a substantive answer also counts as true)
- answerable_from_context: whether the question can in fact be answered using only the retrieved material below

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
    Usage:
        ev = Evaluator()
        await ev.generate_cases(["/path/to/book1.pdf", "/path/to/book2.pdf"])  # once
        summary = await ev.run("baseline")                                     # after every change
    """

    def __init__(self, out_dir: str | Path = "eval", concurrency: int = 4):
        self._dir = Path(out_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self.cases_path = self._dir / "cases.jsonl"
        self._sem = asyncio.Semaphore(concurrency)
        self._judge_sem = asyncio.Semaphore(concurrency)
        self._db = Database()
        self._gen_client = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL)
        if JUDGE_API_KEY and JUDGE_BASE_URL and JUDGE_MODEL:
            self._judge_client = AsyncOpenAI(api_key=JUDGE_API_KEY, base_url=JUDGE_BASE_URL, timeout=60, max_retries=2)
            self._judge_model = JUDGE_MODEL
        else:
            print("warning: JUDGE_* not set, judging with the answering model (scores will be biased)")
            self._judge_client = self._gen_client
            self._judge_model = MODEL

    # ---------- generation ----------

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

    # ---------- evaluation ----------

    async def run(self, name: str = "baseline") -> dict[str, Any]:
        cases = self.load_cases()
        await self._db.connect()
        chunks: dict[str, list[_Chunk]] = {}
        for book in {c.book for c in cases}:
            rows = await self._db.query_book_chunks(book)
            if not rows:
                print(f"warning: no chunks in database for {book}")
            chunks[book] = build_chunks(rows)
        self._total, self._finished = len(cases), 0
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
                answer: list[str] = [""]

                async def consume():
                    async for item in orchestrate.process(case.question):
                        if item.type == OutputItemType.ANSWER:
                            answer[0] = item.content

                try:
                    await asyncio.wait_for(consume(), _RUN_TIMEOUT)
                    result.error = ""
                    break
                except TimeoutError:
                    result.error = f"pipeline timeout after {_RUN_TIMEOUT}s"
                except Exception as e:
                    result.error = repr(e)
            result.answer = answer[0].split("<details>")[0].strip()
            result.trace = orchestrate.trace or {}
        if result.error:
            self._progress(case, f"error: {result.error}")
            return result

        if not case.negative:
            gold, status = self._gold(case, chunks)
            result.gold_ids, result.gold_status = sorted(gold), status
            trace = result.trace
            result.hit_candidates = bool(gold & set(trace.get("candidates", [])))
            result.hit_reranked = bool(gold & set(trace.get("reranked", [])))
            result.hit_mmr = bool(gold & set(trace.get("mmr", [])))
            result.hit_context = bool(gold & set(trace.get("context", [])))
            result.hit_cited = bool(gold & set(trace.get("cited", [])))
        try:
            await self._judge(result)
        except TimeoutError:
            result.verdict, result.reason = "judge_error", f"judge timeout after {_JUDGE_TIMEOUT}s"
        except Exception as e:
            result.verdict, result.reason = "judge_error", repr(e)
        self._progress(case, result.verdict)
        return result

    def _progress(self, case: EvalCase, status: str) -> None:
        self._finished += 1
        print(f"[{self._finished}/{self._total}] {case.id}: {status}")

    @staticmethod
    def _gold(case: EvalCase, chunks: list[_Chunk]) -> tuple[set[int], Literal["ok", "split", "page_mismatch", "parse_lost"]]:
        """chunks must be ordered by (path, index), as build_chunks returns them."""
        quote = normalize(case.quote)
        gold = {c.id for c in chunks if c.start <= case.page <= c.end and quote in c.text}
        if gold:
            return gold, "ok"
        pairs = [(a, b) for a, b in zip(chunks, chunks[1:]) if a.path == b.path and quote in a.text + b.text]
        split = {c.id for a, b in pairs if a.start <= case.page <= b.end for c in (a, b)}
        if split:
            return split, "split"
        if any(quote in c.text for c in chunks) or pairs:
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
        async with self._judge_sem:
            resp = await asyncio.wait_for(self._judge_client.chat.completions.create(
                model=self._judge_model, messages=[{"role": "user", "content": prompt}],
                temperature=0, response_format={"type": "json_object"}), _JUDGE_TIMEOUT)
        return schema.model_validate_json(resp.choices[0].message.content or "")

    # ---------- summary ----------

    @staticmethod
    def _summarize(name: str, results: list[EvalResult]) -> dict[str, Any]:
        answerable = [r for r in results if not r.case.negative and not r.error]
        located = [r for r in answerable if r.gold_status in ("ok", "split")]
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
                "recall_reranked": _rate([r.hit_reranked for r in located]),
                "recall_mmr": _rate([r.hit_mmr for r in located]),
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
                             "hit_candidates", "hit_reranked", "hit_mmr", "hit_context", "hit_cited", "verdict", "reason", "error"])
            for r in results:
                c = r.case
                writer.writerow([c.id, c.negative, c.book, c.page, c.question, c.reference, r.answer,
                                 r.gold_status, r.hit_candidates, r.hit_reranked, r.hit_mmr, r.hit_context, r.hit_cited,
                                 r.verdict, r.reason, r.error])
        with open(f"{stem}.jsonl", "w", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
        with open(f"{stem}_summary.json", "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"results written to {stem}.*")
