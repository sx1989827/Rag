# Evaluation

`source/evaluation.py` provides an `Evaluator` class that generates a test set from the original PDFs and scores the full pipeline (retrieval and answer) against it.

## Setup

Add a judge model from a different provider than the answering model to `.env`, so the system is not grading its own answers:

```
JUDGE_BASE_URL=https://api.deepseek.com
JUDGE_API_KEY=...
JUDGE_MODEL=deepseek-chat
```

If these are missing, the answering model is used as the judge and a warning is printed.

## Usage

```bash
# 1. Generate questions once. Use the same PDF files that were ingested, so page numbers line up.
uv run evaluate.py gen --book /path/to/book1.pdf --book /path/to/book2.pdf --n 25 --neg 5

# 2. Run after every change you want to measure.
uv run evaluate.py run --name baseline
```

Or from code:

```python
from source.evaluation import Evaluator

evaluator = Evaluator()
await evaluator.generate_cases(["/path/to/book1.pdf"], questions_per_book=25, negatives_per_book=5)
summary = await evaluator.run("baseline")
```

Outputs go to `eval/`: `cases.jsonl` holds the questions; `results/<time>_<name>.csv` has one row per question for manual review; `.jsonl` has full traces; `_summary.json` has the metrics.

## How it works

**Question generation.** Questions come from the original PDF page text (via pymupdf), not from database chunks, so content lost during parsing still gets tested. For each sampled page the generator returns a question, a verbatim `quote` from the page, and a short reference answer. A question is dropped if its quote cannot be found on the page. Unanswerable questions are generated near a page's topic; one is dropped if any of its out-of-scope keywords appears anywhere in the book.

**Gold chunks.** At run time each question's quote is located in the database: a chunk is gold if its page range (from its own page to the page where the next chunk of the same file starts, since page marks are stripped from stored content) covers the question's page, and its normalized `content + payload` contains the normalized quote. Gold ids are recomputed on every run because re-ingesting changes ids. If the quote was cut in two by chunking, the two adjacent chunks together are gold and the status is `split`. If no chunk matches, the status is `page_mismatch` (the quote exists on another page; check that the PDF matches what was ingested) or `parse_lost` (the text never made it into the database).

**Trace.** `Orchestrate.trace` is `None` in normal use. When the evaluator sets it to a dict, the pipeline records the route type, the rerank candidates, all rerank scores before the threshold, the chunks kept by rerank and by MMR, the context sent to the LLM, and the cited chunks.

**Judging.** For answerable questions the judge returns `correct`, `partial` or `wrong` against the reference answer. For unanswerable ones: `refused_retrieval` (nothing passed rerank), `refused_llm`, `hallucinated`, or `bad_question` (the retrieved context actually answers it, so the question should be removed).

## Metrics in the summary

- `recall_candidates / recall_reranked / recall_mmr / recall_context / recall_cited`: share of questions whose gold chunk reached rerank input, survived rerank, survived MMR, reached the LLM context (after expand, which can bring a dropped neighbour back), and was cited. Only questions with status `ok` or `split` are counted.
- `gold_status`: how many questions have their gold chunk found, mismatched by page, or lost in parsing.
- `correct_rate`: share of answerable questions judged `correct`.
- `hallucination_rate`: share of unanswerable questions (excluding `bad_question`) answered anyway.
- `rerank_scores`: p10/p50/p90 of rerank scores for gold chunks, other chunks, and the top chunk of unanswerable questions. Use it to choose the rerank thresholds in `Orchestrate._rerank`.

Read through the CSV after a run: check that the generated questions are ones a reader would actually ask, and spot-check about 20 verdicts against your own judgment before relying on the numbers.
