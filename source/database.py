import asyncio
import os
from pathlib import Path
from typing import Any, Tuple

from psycopg import Connection, Cursor, connection_async, AsyncConnection, AsyncCursor
from psycopg.rows import dict_row, DictRow
from psycopg.types.json import Json

from source.types import DatabaseItem, DatabaseItemBbox, QueryItem, CacheItem, BookItem
from dataclasses import dataclass, asdict
from enum import Enum

import psycopg

from psycopg import AsyncConnection
from psycopg.rows import dict_row, DictRow
from psycopg_pool import AsyncConnectionPool

from source.config import DATABASE_URL



class Database:
    _pool: AsyncConnectionPool[AsyncConnection[DictRow]] | None = None
    async def connect(self):
        if not Database._pool:
            pool =AsyncConnectionPool(
                DATABASE_URL,
                connection_class=AsyncConnection[DictRow],
                kwargs={"autocommit": True, "row_factory": dict_row},
                min_size=1,
                max_size=5,
                check=AsyncConnectionPool.check_connection,
                open=False,
            )
            await pool.open(wait=True)
            Database._pool = pool

    @classmethod
    async def close(cls):
        if cls._pool is not None:
            await cls._pool.close()
            cls._pool = None
    async def write(self,data:list[DatabaseItem]) -> None:
        if not data:
            return
        paths=list(set((item.path for item in data)))
        arr=[]
        for item in data:
            bbox:DatabaseItemBbox|None = getattr(item, "bbox", None)
            bbox_value = Json(asdict(bbox)) if bbox is not None else None
            arr.append((item.ref, item.type, Json(item.sections or []), item.content, (item.payload if item.payload else ""), item.embedding, item.page,bbox_value, item.path, item.index,item.sparse,item.embed_text,item.chunk_hash))
        batch = 200
        async with Database._pool.connection() as conn:
            async with conn.transaction(), conn.cursor() as cur:
                await cur.execute("delete from book_chunks where path = any(%s)", (paths,))
                for start in range(0, len(arr), batch):
                    await cur.executemany("insert into book_chunks (ref,type,sections,content,payload,embedding,page,bbox,path,index,sparse,embed_text,chunk_hash) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", arr[start:start + batch])
                    print(f"{min(start + batch, len(arr))}/{len(arr)}")
    async def query(self,question_emb_str: str, top_k: int)->list[QueryItem]:
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select id,sections,payload,content,embedding,embedding <=> %s as dist,index,type,page,embed_text,path from book_chunks order by dist limit %s",
                (question_emb_str, top_k))
            all_data = await cur.fetchall()
            await cur.close()
            return [QueryItem(**item) for item in all_data]
    async def query_all_chunks(self,paths:list[str])->list[DatabaseItem]:
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select ref,type,sections,content,payload,embedding,page,bbox,path,index,sparse,embed_text,chunk_hash from book_chunks where path = any(%s)",
                (paths,))
            all_data = await cur.fetchall()
            await cur.close()
            return [DatabaseItem(**item) for item in all_data]

    async def query_book_chunks(self, filename: str) -> list[dict[str, Any]]:
        suffix = "/" + filename
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select id,page,type,content,payload,path,index from book_chunks where right(path, %s) = %s or path = %s",
                (len(suffix), suffix, filename),
            )
            all_data = await cur.fetchall()
            await cur.close()
            return [dict(row) for row in all_data]
    async def expand(self,data: list[QueryItem])->list[QueryItem]:
        if not data:
            return []
        result: set[tuple[str, int]] = set()
        for item in data:
            for i in range(item.index - 1, item.index + 2):
                result.add((item.path, i))
        paths = [item[0] for item in result]
        indexes = [item[1] for item in result]
        async with Database._pool.connection() as conn:
            cur=await conn.execute(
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
                       b.id,
                       b.embed_text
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
            arr.append((item.key, item.type, item.content,item.file_content_hash))
        batch = 200
        async with Database._pool.connection() as conn:
            async with conn.transaction(), conn.cursor() as cur:
                for start in range(0, len(arr), batch):
                    await cur.executemany(
                        "insert into book_cache (key,type,content,file_content_hash) values (%s,%s,%s,%s) on conflict (key) do nothing",
                        arr[start:start + batch])
                    print(f"write cache:{min(start + batch, len(arr))}/{len(arr)}")
    async def query_cache(self,keys:list[str])->list[CacheItem]:
        if not keys:
            return []
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select key,type,content,file_content_hash from book_cache where key = any(%s)", (keys,))
            all_data = await cur.fetchall()
            await cur.close()
            return [CacheItem(**item) for item in all_data]

    async def query_sparse(self, question_sparse: str, top_k: int) -> list[QueryItem]:
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select id,sections,payload,content,embedding,index,type,path,page,embed_text "
                "from book_chunks where sparse is not null "
                "order by sparse <#> %s::sparsevec limit %s",
                (question_sparse, top_k))
            all_data = await cur.fetchall()
            await cur.close()
            return [QueryItem(**item) for item in all_data]

    async def write_book_item(self,item: BookItem)->BookItem|None:
        if not item or not Database._pool:
            return None
        async with Database._pool.connection() as conn:
            async with conn.transaction(), conn.cursor() as cur:
                await cur.execute("insert into book_item (version,file_hash,content_hash,path,status) values (%s,%s,%s,%s,%s) on conflict do nothing RETURNING *",
                                  (item.version, item.file_hash, item.content_hash, item.path, item.status))
                new_item=await cur.fetchone()
                print(f"write item:{item.path}")
                if new_item:
                    return BookItem(**new_item)
                else:
                    return None

    async def query_book_item(self,file_hash:str|None=None,content_hash:str|None=None)->BookItem|None:
        if not Database._pool:
            return None
        if file_hash:
            async with Database._pool.connection() as conn:
                cur = await conn.execute(
                    "select id,version,file_hash,content_hash,path,status from book_item where file_hash = %s ",
                    (file_hash, ))
                data = await cur.fetchone()
                await cur.close()
                if data is not None:
                    return BookItem(**data)
        elif content_hash:
            async with Database._pool.connection() as conn:
                cur = await conn.execute(
                    "select id,version,file_hash,content_hash,path,status from book_item where content_hash = %s",
                    (content_hash,))
                data = await cur.fetchone()
                await cur.close()
                if data is not None:
                    return BookItem(**data)
        return None

    async def update_book_item(self,item: BookItem)->None:
        if not item or not Database._pool:
            return
        async with Database._pool.connection() as conn:
            async with conn.transaction(), conn.cursor() as cur:
                await cur.execute("update book_item set version=%s,file_hash=%s,content_hash=%s,path=%s,status=%s where id = %s",
                                  (item.version, item.file_hash, item.content_hash, item.path, item.status,item.id))
                print(f"update item:{item.path}")

    async def update_path(self,new_path:str,old_path:str,file_hash:str|None=None)->None:
        if not new_path or not old_path or not Database._pool:
            return
        async with Database._pool.connection() as conn:
            async with conn.transaction(), conn.cursor() as cur:
                if file_hash:
                    await cur.execute("update book_item set file_hash=%s,path=%s where path = %s",(file_hash,new_path,old_path))
                else:
                    await cur.execute("update book_item set path=%s where path = %s",(new_path,old_path))
                await cur.execute("update book_chunks set path=%s where path = %s",(new_path,old_path))

    async def list_book(self)->list[BookItem]:
        if not Database._pool:
            return []
        async with Database._pool.connection() as conn:
            cur = await conn.execute(
                "select * from book_item")
            data = await cur.fetchall()
            await cur.close()
            return [BookItem(**item) for item in data]

    async def remove_book(self,id:int|None=None,path:str|None=None):
        if not Database._pool:
            return
        async with Database._pool.connection() as conn:
            if id:
                cur=await conn.execute("select * from book_item where id = %s",(id,))
            else:
                cur = await conn.execute("select * from book_item where path = %s", (path,))
            item=await cur.fetchone()
            if not item:
                return
            cur = await conn.execute("select payload from book_chunks where path = %s", (item["path"],))
            all_payload = await cur.fetchall()
            async with conn.transaction(), conn.cursor() as cur:
                await cur.execute("delete from book_item where id = %s", (item["id"],)),
                await cur.execute("delete from book_cache where file_content_hash = %s", (item["content_hash"],))
                await cur.execute("delete from book_chunks where path = %s", (item["path"],))
            for item_payload in all_payload:
                if item_payload and item_payload["payload"] and item_payload["payload"].endswith(".png"):
                    Path(item_payload["payload"]).unlink(missing_ok=True)
            Path(item["path"]).unlink(missing_ok=True)
        return