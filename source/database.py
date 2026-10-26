from dataclasses import dataclass, asdict
from enum import Enum

from psycopg2._psycopg import connection, cursor
from psycopg2.extras import RealDictCursor,Json
import psycopg2

from source.config import DB_URI, DB_NAME, DB_USER

class DatabaseItemType(Enum):
    TABLE="table"
    TEXT="text"
    IMAGE="image"

@dataclass
class DatabaseItemBbox:
    left: float
    top: float
    type: str

@dataclass
class DatabaseItem:
    ref:str
    type:DatabaseItemType
    sections:list[str]
    content:str
    payload:str
    embedding:str
    page:int
    bbox:DatabaseItemBbox
    path:str
    index:int

class Database:
    def __init__(self):
        self._conn:connection = psycopg2.connect(host=DB_URI, dbname=DB_NAME, user=DB_USER)
    def write(self,data:list[DatabaseItem],path:str) -> None:
        cur: cursor = self._conn.cursor()
        index = 0
        for item in data:
            index = index + 1
            bbox:DatabaseItemBbox|None = getattr(item, "bbox", None)
            bbox_value = Json(asdict(bbox)) if bbox is not None else None
            cur.execute("insert into book_chunks (ref,type,sections,content,payload,embedding,page,bbox,path,index) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(item.ref, item.type, Json(item.sections or []), item.content, (item.payload if item.payload else ""), item.embedding, item.page,bbox_value, path, index))
            if index%20==0:
                self._conn.commit()
                print(f"{index}/{len(data)}")
        self._conn.commit()
        cur.close()
    def query(self,question_emb_str: list[float], top_k: int)->list[DatabaseItem]:
        cur = self._conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "select sections,payload,content,embedding,embedding <=> %s as dist,index,type,path,page from book_chunks order by dist limit %s",
            (question_emb_str, top_k))
        all_data = cur.fetchall()
        cur.close()
        return [DatabaseItem(**item) for item in all_data]

    def expand(self,data: list[DatabaseItem])->list[DatabaseItem]:
        result: set[tuple[str, int]] = set()
        for item in data:
            for i in range(item.index - 1, item.index + 2):
                result.add((item.path, i))
        paths = [item[0] for item in result]
        indexes = [item[1] for item in result]
        cur = self._conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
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
                   b.page
            FROM book_chunks AS b
                     JOIN wanted AS w
                          ON b.path = w.path
                              AND b.index = w.chunk_index
            ORDER BY b.path, b.index, b.id
            """,
            (paths, indexes),
        )
        all_data = cur.fetchall()
        cur.close()
        return [DatabaseItem(**row) for row in all_data]