# Book RAG

A retrieval-augmented question-answering system over books and long documents. Upload a PDF, ask questions in Chinese or English, and get grounded answers with paragraph-level citations back to the chapter, section and page.

**Live demo:** [rag.lovefeiyang.com](https://rag.lovefeiyang.com) · **Frontend:** [sx1989827/rag-web](https://github.com/sx1989827/rag-web)

## What it does

- **Layout-aware ingestion.** PDFs are parsed with docling, using the table of contents to attach a chapter and section path to every chunk. Tables, figures and code blocks are kept as separate elements: tables and figures get an LLM- or VLM-written description for retrieval, and the original is stored for display. Re-uploading an identical file reuses the cached descriptions.
- **Hybrid retrieval.** Each chunk has a dense and a sparse vector in Postgres (pgvector). A query runs both searches, merges the candidates, reranks them, applies MMR for diversity, and expands to neighbouring chunks.
- **Query routing.** A router rewrites follow-up questions using the conversation history, splits multi-part questions into sub-queries, answers small talk directly, and picks lookup or summary retrieval settings.
- **Grounded answers.** The model must answer only from the retrieved references, cite them per paragraph, and say "Not mentioned in the references" when the answer is absent. It refers to tables, figures and code by placeholder (`[TABLE_n]`, `[IMG_n]`, `[CODE_n]`); the program swaps in the originals, so code and table values shown to the user are never rewritten by the model.
- **Streaming chat.** Answers stream over a WebSocket, with multi-turn history.
- **Swappable models.** Parsing descriptions, embeddings, reranking and generation can run locally (BGE-M3, bge-reranker-v2-m3, a local LLM) for on-premises use, or through cloud APIs (Qwen) to keep the server light.
- **Built-in evaluation.** An evaluator generates a test set from the source PDFs and measures retrieval and answer quality end to end. See [Evaluation](#evaluation).

## Architecture

```mermaid
flowchart LR
    subgraph Ingest
        A[PDF / TXT] --> B[docling parse<br/>TOC, tables, figures, code]
        B --> C[Table & figure descriptions<br/>LLM / VLM]
        C --> D[Chunking with<br/>section path + page]
        D --> E[Dense + sparse<br/>embeddings]
        E --> F[(Postgres + pgvector)]
    end
    subgraph Query
        Q[Question] --> R[Router<br/>rewrite, split, route]
        R --> S[Dense + sparse search]
        F --> S
        S --> T[Rerank<br/>threshold 0.6]
        T --> U[MMR + neighbour expand]
        U --> V[LLM, JSON schema output]
        V --> W[Swap placeholders<br/>for originals + citations]
        W --> X[WebSocket stream]
    end
```

## Evaluation

`source/evaluation.py` ([details](docs/evaluation.md)) builds a test set and scores the whole pipeline:

1. **Questions come from the original PDF pages, not from database chunks**, so content lost during parsing is still tested. For each sampled page a model writes a question, a verbatim quote from the page, and a reference answer. Questions whose quote cannot be found on the page are dropped. Unanswerable questions are written near a page's topic and dropped if their out-of-scope keywords appear anywhere in the book.
2. **Gold chunks are located by rule**: the chunk whose page range covers the question's page and whose text contains the quote. This gives retrieval recall at every stage without any model judgement.
3. **A judge model from a different provider** grades each answer against the reference (correct / partial / wrong) and checks whether unanswerable questions were refused.
4. **Every rerank score is traced**, so retrieval thresholds can be tuned offline from a previous run without new API calls.

### Results

Test set: 50 single-page factual questions and 9 unanswerable questions, generated from a Chinese JavaScript textbook and an English MSc thesis.

| Stage | Baseline | After fixes |
| --- | ---: | ---: |
| Gold chunk located in the index | 50/50 | 50/50 |
| Gold reaches rerank input | 96% | 96% |
| Gold survives rerank and MMR, reaches the LLM | 96% | 96% |
| Gold cited in the answer | 92% | 94% |
| Answers judged correct | 48/50 | 49/50 |
| Unanswerable questions refused | 9/9 | 9/9 |
| Chunks sent to the LLM per question (mean) | 24.9 | 18.0 |

Reranker ranking quality (qwen3-rerank, scale-independent): the gold chunk ranks first for 81% of questions, in the top 3 for 96%, in the top 5 for 100% (MRR 0.89).

### What the evaluation found

**Answers hidden in code blocks.** One question asked what `Symbol.keyFor()` does with a non-symbol. The gold chunk was retrieved, reranked, sent to the LLM and even cited, yet the answer was "not mentioned". The parser had merged the explanatory sentence ("throws a TypeError") into an adjacent code block, and the pipeline replaced every code block in the LLM context with a bare `[CODE_n]` placeholder, so the model never saw it. The fix shows the model the code source inside `<code>` tags while keeping output placeholder-only: it may state facts it reads in code, but never writes code itself. The question went from wrong to correct with no regressions on the other 49.

**A rerank threshold that did nothing.** The 0.3 threshold was chosen for the local bge-reranker. The cloud reranker scores on a different scale (non-gold candidates have a median score of 0.51), so 0.3 passed 97% of candidates and a fallback refilled the list to 20 anyway. From the traced scores, the lowest best-gold score per question was 0.71, so the threshold for the cloud model is now 0.6, with a fallback to the top 3. Gold recall was unchanged and the context sent to the LLM shrank by 28%. A threshold alone cannot detect unanswerable questions: their top scores (0.47–0.97) overlap with gold scores, so refusal is left to the LLM.

### Limitations

- The questions are single-page factual lookups, the easiest kind for RAG. Cross-chapter, comparison, summary, follow-up and figure-based questions are not yet in the set.
- With 50 questions, 49/50 correct has a 95% confidence interval of roughly 89–99.6%. Zero hallucinations in 9 unanswerable questions only bounds the rate below about 30%.
- Judge verdicts have not yet been calibrated against a manual sample. In an earlier run, three of the four answers marked wrong or partial were in fact correct and were marked down because of flawed reference answers.
- The 0.6 threshold also applies to summary questions, whose effect is not measured yet.

## Tech stack

Python 3.13, FastAPI, docling, PyMuPDF, Postgres with pgvector (Neon), psycopg, OpenAI-compatible SDK with Qwen models via DashScope, BGE-M3 and bge-reranker-v2-m3 for local mode, uv. Frontend: Next.js on Vercel.

## Project layout

```
api/http.py              FastAPI app: upload, book list and removal, WebSocket chat, health
source/ingest.py         Ingestion queue: parse, describe, embed, store
source/parse/            docling PDF parser, TXT parser, chunking
source/orchestrate.py    Routing, retrieval, rerank, MMR, expansion, answer generation
source/switch.py         Local or cloud embeddings and reranking
source/database.py       pgvector storage and dense/sparse search
source/config.py         Prompts, JSON schemas, settings
source/evaluation.py     Evaluator (see docs/evaluation.md)
evaluate.py              Evaluation CLI
docs/                    Evaluation guide and chunk size investigation
```

## Getting started

```bash
uv sync
# create .env with the variables below
uv run start.py        # serves on http://0.0.0.0:8000
```

Environment variables:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Postgres with the pgvector extension |
| `AGENT_API_KEY`, `AGENT_BASE_URL` | OpenAI-compatible endpoint (DashScope for Qwen) |
| `AGENT_MODEL` | Answer and router model |
| `AGENT_VLM_MODEL` | Model for table and figure descriptions |
| `EMBED_MODEL` | Cloud embedding model (dense + sparse) |
| `STATIC_ADDRESS` | Public URL prefix for extracted images |
| `JUDGE_API_KEY`, `JUDGE_BASE_URL`, `JUDGE_MODEL` | Judge model for evaluation, from a different provider |

`OFFLINE` in `source/config.py` switches embeddings and reranking to the local models.

API:

| Endpoint | Description |
| --- | --- |
| `POST /upload` | Upload a PDF or TXT file; it joins the ingestion queue |
| `GET /list_book` | Ingested books and the queue |
| `DELETE /remove_book?id=` | Remove a book and its chunks |
| `WS /ws/chat` | Send a question, receive streamed answer events |
| `GET /health` | Health check |

Evaluation:

```bash
uv run evaluate.py gen --book path/to/book.pdf --n 25 --neg 5   # once; keep the set fixed
uv run evaluate.py run --name my-change
```

## Deployment

The live demo runs the backend on AWS EC2 (Sydney) as a systemd service, with Caddy in front of uvicorn at `api.lovefeiyang.com`, handling TLS and response compression. The index is in Neon Postgres, the Next.js frontend is on Vercel, and DNS is on Cloudflare. Parsing runs on the server; embeddings, reranking and generation use Qwen cloud APIs.

## Acknowledgements

Thanks to [James Mullane](https://github.com/jamesmullane05) for adding TXT ingestion through the shared parsing pipeline and for the [chunk size investigation](docs/chunking-research.md) that checked the current split settings against the reranker's token limit.
