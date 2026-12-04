import ollama

from source.util import is_toc_or_noise
import json
from enum import Enum

from source.parse.pdf_parse import PdfParse
from source.types import Element, FileType
from source.database import Database, DatabaseItem, DatabaseItemBbox



class Parse:
    def __init__(self,path:str):
        self._path = path
    def _check_file_type(self):
        if self._path.endswith(".pdf"):
            return FileType.PDF
        return FileType.UNKNOWN
    async def process(self):
        type=self._check_file_type()
        data: list[Element]=[]
        if type == FileType.PDF:
            print("start parsing PDF")
            obj=PdfParse(self._path)
            data=await obj.process()
        return data
