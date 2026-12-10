import argparse
import asyncio

from source.database import Database
from source.evaluation import Evaluator


async def main():
    parser = argparse.ArgumentParser(description="RAG evaluation")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("gen", help="generate eval/cases.jsonl from the original PDFs")
    gen.add_argument("--book", action="append", required=True, help="path of an ingested PDF, repeatable")
    gen.add_argument("--n", type=int, default=25, help="answerable questions per book")
    gen.add_argument("--neg", type=int, default=5, help="unanswerable questions per book")
    gen.add_argument("--seed", type=int, default=42)
    run = sub.add_parser("run", help="run the pipeline on eval/cases.jsonl and score it")
    run.add_argument("--name", default="baseline")
    args = parser.parse_args()

    evaluator = Evaluator()
    try:
        if args.command == "gen":
            await evaluator.generate_cases(args.book, args.n, args.neg, args.seed)
        else:
            await evaluator.run(args.name)
    finally:
        await Database.close()


if __name__ == "__main__":
    asyncio.run(main())
