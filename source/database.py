from typing import Any, Tuple

from psycopg import Connection, Cursor, connection_async, AsyncConnection, AsyncCursor
from psycopg.rows import dict_row, DictRow
from psycopg.types.json import Json

from source.types import DatabaseItem, DatabaseItemBbox, QueryItem, CacheItem
from dataclasses import dataclass, asdict
from enum import Enum

import psycopg

from source.config import DB_URI, DB_NAME, DB_USER



class Database:
    _conn: AsyncConnection[DictRow] | None=None
    async def connect(self):
        if not Database._conn:
            Database._conn =await psycopg.AsyncConnection[DictRow].connect(host=DB_URI, dbname=DB_NAME, user=DB_USER, autocommit=True, row_factory=dict_row)
    async def write(self,data:list[DatabaseItem]) -> None:
        if not data:
            return
        paths=list(set((item.path for item in data)))
        arr=[]
        for item in data:
            bbox:DatabaseItemBbox|None = getattr(item, "bbox", None)
            bbox_value = Json(asdict(bbox)) if bbox is not None else None
            arr.append((item.ref, item.type, Json(item.sections or []), item.content, (item.payload if item.payload else ""), item.embedding, item.page,bbox_value, item.path, item.index,item.sparse,item.embed_text))
        batch = 200
        async with Database._conn.transaction(), Database._conn.cursor() as cur:
            await Database._conn.execute("delete from book_chunks where path = any(%s)", (paths,))
            for start in range(0, len(arr), batch):
                await cur.executemany("insert into book_chunks (ref,type,sections,content,payload,embedding,page,bbox,path,index,sparse,embed_text) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", arr[start:start + batch])
                print(f"{min(start + batch, len(arr))}/{len(arr)}")
    async def query(self,question_emb_str: str, top_k: int)->list[QueryItem]:
        cur = await Database._conn.execute(
            "select id,sections,payload,content,embedding,embedding <=> %s as dist,index,type,path,page,embed_text from book_chunks order by dist limit %s",
            (question_emb_str, top_k))
        all_data = await cur.fetchall()
        await cur.close()
        return [QueryItem(**item) for item in all_data]

    async def expand(self,data: list[QueryItem])->list[QueryItem]:
        if not data:
            return []
        result: set[tuple[str, int]] = set()
        for item in data:
            for i in range(item.index - 1, item.index + 2):
                result.add((item.path, i))
        paths = [item[0] for item in result]
        indexes = [item[1] for item in result]
        cur=await Database._conn.execute(
            """
            WITH wanted(path, chunk_index) AS (SELECT *
                                               FROM unnest(
                                                       %s::text[],
                                                       %s::integer[]
                                                    ))
            SELECT b.sections,
                   b.payload,
                   b.content,
                   b.embedding,
                   b.index,
                   b.type,
                   b.path,
                   b.page,
                   b.id
            FROM book_chunks AS b
                     JOIN wanted AS w
                          ON b.path = w.path
                              AND b.index = w.chunk_index
            ORDER BY b.path, b.index, b.id
            """,
            (paths, indexes),
        )
        all_data = await cur.fetchall()
        await cur.close()
        return [QueryItem(**row) for row in all_data]
    async def write_cache(self,data: list[CacheItem]) -> None:
        if not data:
            return
        arr :list[Tuple[str,str,str,str]]= []
        for item in data:
            arr.append((item.key, item.type, item.content,item.path))
        batch = 200
        async with Database._conn.cursor() as cur:
            for start in range(0, len(arr), batch):
                await cur.executemany(
                    "insert into book_cache (key,type,content,path) values (%s,%s,%s,%s) on conflict (key) do nothing",
                    arr[start:start + batch])
                print(f"write cache:{min(start + batch, len(arr))}/{len(arr)}")
    async def query_cache(self,keys:list[str])->list[CacheItem]:
        if not keys:
            return []
        cur = await Database._conn.execute(
            "select key,type,content,path from book_cache where key = any(%s)", (keys,))
        all_data = await cur.fetchall()
        await cur.close()
        return [CacheItem(**item) for item in all_data]

    async def query_sparse(self, question_sparse: str, top_k: int) -> list[QueryItem]:
        cur = await Database._conn.execute(
            "select id,sections,payload,content,embedding,index,type,path,page,embed_text "
            "from book_chunks where sparse is not null "
            "order by sparse <#> %s::sparsevec limit %s",
            (question_sparse, top_k))
        all_data = await cur.fetchall()
        await cur.close()
        return [QueryItem(**item) for item in all_data]