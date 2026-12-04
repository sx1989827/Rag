from source.parse.pdf_parse import PdfParse
from source.types import FileType, Element


class ParseFactory:
    @staticmethod
    def _check_file_type(path:str):
        if path.endswith(".pdf"):
            return FileType.PDF
        return FileType.UNKNOWN

    @staticmethod
    async def process(path:str):
        type=ParseFactory._check_file_type(path)
        data: list[Element]=[]
        if type == FileType.PDF:
            print("start parsing PDF")
            obj=PdfParse(path)
            data=await obj.process()
        return data