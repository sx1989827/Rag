from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict

from PIL import Image
from typing_extensions import NotRequired, Any


class TitleWrap(TypedDict):
    file_title: str
    meta_title: str
    pages: list[str]
class TocItem(TypedDict):
    page: int
    title: str
    sections: list[str]
class ElementImage(TypedDict):
    hash:str
    base64_uri:str
class ElementType(StrEnum):
    TABLE="table"
    TEXT="text"
    IMAGE="image"
    HEADER="header"
class Bbox(TypedDict):
    left: float
    top: float
    type: str
class Element(TypedDict):
    type: ElementType
    payload: NotRequired[str|None]
    sections: list[str] | None
    text: str
    ref: str | None
    page: int
    bbox: Bbox
    before_text: str
    after_text: str
    img:NotRequired[ElementImage]


@dataclass
class DatabaseItemBbox:
    left: float
    top: float
    type: str

@dataclass
class DatabaseItem:
    ref:str|None
    type:ElementType
    sections:list[str] |None
    content:str
    payload:str | None
    embedding:str
    page:int
    bbox:DatabaseItemBbox
    index:int
    sparse: str | None
    embed_text:str
    chunk_hash:str
    path:str

class FileType(StrEnum):
    PDF="pdf"
    TEXT="text"

    UNKNOWN="unknown"

@dataclass
class QueryItem:
    id:int
    sections: list[str] | None
    payload: str | None
    content:str
    embedding:str
    index:int
    type:ElementType
    page:int
    path: str
    embed_text:str=""
    dist:float|None=None


class CacheItemType(StrEnum):
    TITLE="title"
    TABLE="table"
    IMAGE="image"

@dataclass
class CacheItem:
    key:str
    type:CacheItemType
    content:str
    file_content_hash:str

class BookItemStatus(StrEnum):
    PROCESSING = "processing"
    DONE = "done"

@dataclass
class BookItem:
    version:int
    file_hash:str
    content_hash:str
    path:str
    status:BookItemStatus
    id:str|None=None

class OutputItemType(StrEnum):
    PROCESS="process"
    STREAM="stream"
    ANSWER="answer"
    IMG="img"

@dataclass
class OutputItem:
    type:OutputItemType
    content:Any
