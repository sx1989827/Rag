import asyncio
from collections.abc import Sequence, AsyncGenerator

from source.config import OFFLINE, VERSION
from source.orchestrate import Orchestrate
from source.parse.parse_factory import ParseFactory
from source.sparse import encode_corpus
from source.switch import embed_contents
from source.util import is_toc_or_noise, generate_embed_text, cache_key
import json

from source.parse.parse import Parse
from source.types import Element, DatabaseItem, DatabaseItemBbox, OutputItem, BookItemStatus
from source.database import Database
class Rag:
    def __init__(self):
        self._orchestrate=Orchestrate()
    async def prepare(self,filename:str):
        print("start parsing file:",filename)
        data,file_hash_item=await ParseFactory.process(filename)
        if not data:
            return
        print("start preparing database")
        obj_db=Database()
        await obj_db.connect()
        db_data:list[DatabaseItem]=[]
        filter_list: list[Element] = []
        for item in data:
            text = (item.get("text") or "").strip()
            if not text or is_toc_or_noise(text):
                continue
            filter_list.append(item)
        rows = [(item, (t := generate_embed_text(item)), cache_key("chunk", t, str(OFFLINE))) for item in filter_list]
        cached = await obj_db.query_all_chunks([filename])
        cache = {c.chunk_hash: (c.embedding, c.sparse) for c in cached}
        misses = [(i, t) for i, (_, t, h) in enumerate(rows) if h not in cache]
        new_vecs: dict[int, tuple[str, str]] = {}
        if misses:
            texts = [t for _, t in misses]
            dense, sparse = await embed_contents(texts)
            for (i, _), d, sp in zip(misses, dense, sparse, strict=True):
                new_vecs[i] = (d, sp)
        for i,(item, embed_text,chunk_hash) in enumerate(rows):
            embedding, sparse = new_vecs[i] if i in new_vecs else cache[chunk_hash]
            db_data.append(DatabaseItem(
                ref=item["ref"],
                type=item["type"],
                sections=item["sections"],
                content=item["text"],
                payload=item.get("payload", ""),
                embedding=embedding,
                page=item["page"],
                bbox=DatabaseItemBbox(**item["bbox"]),
                path=filename,
                index=i+1,
                sparse=sparse,
                embed_text=embed_text,
                chunk_hash=chunk_hash
            ))
        await obj_db.write(db_data)
        if file_hash_item:
            file_hash_item.status = BookItemStatus.DONE
            file_hash_item.version = VERSION
            await obj_db.update_book_item(file_hash_item)
        print("end writing database")
    async def question(self,question: str)->AsyncGenerator[OutputItem, None]:
        generator=self._orchestrate.process(question)
        async for content in generator:
            yield content
