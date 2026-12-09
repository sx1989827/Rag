import asyncio
from concurrent.futures import ProcessPoolExecutor

import janus
import logging

logger = logging.getLogger(__name__)
from source.rag import Rag


def run_prepare(path:str):
    asyncio.run(Rag().prepare(path))

async def ingest_thread(pool:ProcessPoolExecutor,queue:janus.Queue):
    loop=asyncio.get_running_loop()
    while True:
        path=await queue.async_q.get()
        try:
            print(f"Received: {path}", flush=True)
            await loop.run_in_executor(
                pool,
                run_prepare,
                path
            )
            print(f"Completed: {path}", flush=True)
        except Exception:
            logger.exception(f"Prepare failed: {path}")
        finally:
            queue.async_q.task_done()

