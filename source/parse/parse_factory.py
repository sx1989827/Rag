from pathlib import Path

from source.parse.pdf_parse import PdfParse
from source.parse.text_parse import TextParse
from source.types import FileType, Element, BookItem


class ParseFactory:
    @staticmethod
    def _check_file_type(path:str) -> FileType:
        suffix = Path(path).suffix.lower()
        if suffix == ".pdf":
            return FileType.PDF
        if suffix == ".txt":
            return FileType.TEXT
        return FileType.UNKNOWN

    @staticmethod
    async def process(path:str) -> tuple[list[Element],BookItem|None]:
        file_type = ParseFactory._check_file_type(path)
        if file_type == FileType.PDF:
            print("start parsing PDF")
            return await PdfParse(path).process()
        if file_type == FileType.TEXT:
            print("start parsing text")
            return await TextParse(path).process()
        return []
