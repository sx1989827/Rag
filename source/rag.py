import asyncio
from collections.abc import Sequence

import ollama

from source.orchestrate import Orchestrate
from source.sparse import encode_corpus_sparse
from source.util import is_toc_or_noise, generate_embed_text
import json

from source.parse.parse import Parse
from source.types import Element, DatabaseItem, DatabaseItemBbox
from source.database import Database
class Rag:
    def __init__(self):
        pass
    async def prepare(self,filename:str):
        print("start parsing file:",filename)
        obj_parse=Parse(filename)
        data=await obj_parse.process()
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
        index=0
        client=ollama.AsyncClient()
        vector_list=[]
        input_list: list[str] = []
        for start in range(0,len(filter_list),32):
            batch=filter_list[start:start+32]
            for filter_item in batch:
                input_list.append(generate_embed_text(filter_item))
            vector_list += (await client.embed(model="bge-m3", input=[generate_embed_text(item) for item in batch])).embeddings
        sparse_list = await asyncio.to_thread(encode_corpus_sparse, input_list)
        for item, vector,sparse in zip(filter_list,vector_list,sparse_list,strict=True):
            index = index + 1
            vector_str = json.dumps(vector)
            db_data.append(DatabaseItem(
                ref=item["ref"],
                type=item["type"],
                sections=item["sections"],
                content=item["text"],
                payload=item.get("payload", ""),
                embedding=vector_str,
                page=item["page"],
                bbox=DatabaseItemBbox(**item["bbox"]),
                path=filename,
                index=index,
                sparse=sparse,
                embed_text=generate_embed_text(item)
            ))
        await obj_db.write(db_data)
        print("end writing database")
    async def question(self,question: str):
        obj=Orchestrate()
        text=await obj.process(question)
        return text
