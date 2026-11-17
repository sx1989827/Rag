from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict

from typing_extensions import NotRequired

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
    path:str
    index:int
    sparse: str | None
    embed_text:str

class FileType(StrEnum):
    PDF="pdf"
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
    path:str
    page:int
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
    path:str
