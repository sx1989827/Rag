import ollama

from source.orchestrate import Orchestrate
from source.util import is_toc_or_noise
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
        index=0
        client=ollama.AsyncClient()
        for start in range(0,len(data),32):
            filter_list:list[Element]=[]
            batch=data[start:start+32]
            for item in batch:
                text = (item.get("text") or "").strip()
                if not text or is_toc_or_noise(text):
                    continue
                filter_list.append(item)
            if not filter_list:
                continue
            vector_list = (await client.embed(model="bge-m3", input=[item["text"] for item in filter_list])).embeddings
            for i,vector in enumerate(vector_list):
                index=index+1
                vector_str = json.dumps(vector)
                item=filter_list[i]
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
                    index=index
                ))
        await obj_db.write(db_data)
        print("end writing database")
    async def question(self,question: str):
        obj=Orchestrate()
        text=await obj.process(question)
        return text
