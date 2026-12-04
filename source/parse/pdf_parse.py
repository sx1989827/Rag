from source.util import generate_content_hash
import asyncio
import gc
import json
import os
from asyncio import Semaphore
from concurrent.futures import ProcessPoolExecutor

import torch
from PIL import Image
from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
from docling.datamodel.document import ConversionResult
from docling_core.types import DoclingDocument
from openai import AsyncClient
from openai.types.shared_params.response_format_json_schema import ResponseFormatJSONSchema, JSONSchema
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionSystemMessageParam, \
    ChatCompletionUserMessageParam, ChatCompletionContentPartImageParam, ChatCompletionContentPartTextParam

from source.config import TITLE_SYSTEM_PROMPT, TITLE_USER_PROMPT, MODEL, TITLE_SCHEMA, API_KEY, BASE_URL, MODEL_VLM, \
    TABLE_DESC_SYSTEM_PROMPT, TABLE_DESC_USER_PROMPT, TABLE_DESC_SCHEMA, IMAGE_DESC_SCHEMA, IMAGE_DESC_SYSTEM_PROMPT, \
    IMAGE_DESC_USER_PROMPT,VERSION
from source.database import Database
from source.util import merge_table, cache_key, to_data_url, image_hash, to_rgb_on_white, generate_file_hash

from source.util import same_table_header
import re
from typing import TypedDict, cast

import jsbeautifier
from docling_core.types.doc import TextItem, TableItem, PictureItem, FormulaItem, SectionHeaderItem, DocItemLabel, \
    TitleItem, ImageRefMode

from source.types import Element, ElementType, CacheItem, CacheItemType, BookItem, BookItemStatus

from docling.datamodel.accelerator_options import AcceleratorOptions, AcceleratorDevice
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
import pymupdf
from pathlib import Path
_opts = jsbeautifier.default_options()
_opts.indent_size = 2
class TocItem(TypedDict):
    page: int
    title: str
    sections: list[str]
pipeline_options = PdfPipelineOptions()
pipeline_options.accelerator_options = AcceleratorOptions(
    device=AcceleratorDevice.MPS
)
pipeline_options.generate_picture_images = True
pipeline_options.images_scale = 2.0
pipeline_options.do_picture_classification=True
convertor = DocumentConverter(
    format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
    }
)

class TitleWrap(TypedDict):
    file_title: str
    meta_title: str
    pages: list[str]


class PdfParse:
    def __init__(self,path:str):
        self._elements: list[Element] = []
        self._title=""
        self._path = path
        self._img_path = Path("./img")
        self._img_path.mkdir(parents=True, exist_ok=True)
        self._cache_path = Path("./cache")
        self._cache_path.mkdir(parents=True, exist_ok=True)
        self._pdf_path = Path(self._path)
        self._client=AsyncClient(api_key=API_KEY,base_url=BASE_URL)
        self._db = Database()
        self._language="english"
        self._file_hash=""
        self._content_hash=""

    def _process_text_node(self,elements: list[Element], item: TextItem, text: str, sections: list[str],
                          is_like_header: bool):
        if len(elements) == 0:
            elements.append({
                "type": ElementType.TEXT,
                "text": text,
                "sections": sections,
                "ref": item.self_ref,
                "page": item.prov[0].page_no,
                "bbox": {
                    "left": item.prov[0].bbox.l,
                    "top": item.prov[0].bbox.t,
                    "type": item.prov[0].bbox.coord_origin
                },
                "before_text": "",
                "after_text": ""
            })
            return
        last_item = elements[-1]
        if is_like_header or last_item["type"] in ["header", "image", "table"]:
            elements.append({
                "type": ElementType.TEXT,
                "text": text,
                "sections": sections,
                "ref": item.self_ref,
                "page": item.prov[0].page_no,
                "bbox": {
                    "left": item.prov[0].bbox.l,
                    "top": item.prov[0].bbox.t,
                    "type": item.prov[0].bbox.coord_origin
                },
                "before_text": "",
                "after_text": ""
            })
        elif last_item["type"] == "text":
            if last_item["text"].endswith("\ncode```\n") and text.startswith("\n```code\n"):
                last_item["text"] = last_item["text"][:-9] + "\n" + text[9:]
            else:
                page_mark = f"\ue000{item.prov[0].page_no}\ue001" if item.prov[0].page_no != last_item["page"] else ""
                last_item["text"] = last_item["text"] + "\n" + page_mark + text
    async def _process_table_description(self,key_content:str,title:str,context_before:str,payload:str,context_after:str,sections:str,semaphore:Semaphore):
        async with semaphore:
            messages: list[ChatCompletionMessageParam] = [
                ChatCompletionSystemMessageParam(
                    role="system",
                    content=TABLE_DESC_SYSTEM_PROMPT.format(language=self._language),
                ),
                ChatCompletionUserMessageParam(
                    role="user",
                    content=TABLE_DESC_USER_PROMPT.format(title=title, context_before=context_before,
                                                          context_after=context_after, table=payload),
                ),
            ]
            resp = await self._client.chat.completions.create(model=MODEL_VLM, messages=messages, stream=False,
                                                              temperature=0, response_format=ResponseFormatJSONSchema(
                type="json_schema",
                json_schema=JSONSchema(
                    name="table_description",
                    strict=True,
                    schema=TABLE_DESC_SCHEMA,
                ),
            ),extra_body={"enable_thinking": False})
            result = resp.choices[0].message.content
            description = ""
            try:
                parsed = json.loads(result)
                if not parsed["is_data_table"]:
                    description = f"{self._title}\n\n{sections}\n\n{context_before}\n\n{title}\n\n{context_after}"
                else:
                    description = f"{self._title}\n\n{sections}\n\n{title}\n\n{parsed['description']}"
            except json.JSONDecodeError:
                description = f"{self._title}\n\n{sections}\n\n{context_before}\n\n{title}\n\n{context_after}"
            return description, key_content
    async def _process_image_description(self,key_content:str,title:str,context_before:str,base64_uri:str,context_after:str,sections:str,semaphore:Semaphore):
        async with semaphore:
            user_text = IMAGE_DESC_USER_PROMPT.format(caption=title, before=context_before, after=context_after)
            messages: list[ChatCompletionMessageParam] = [
                ChatCompletionSystemMessageParam(
                    role="system",
                    content=IMAGE_DESC_SYSTEM_PROMPT.format(language=self._language),
                ),
                ChatCompletionUserMessageParam(
                    role="user",
                    content=[
                        ChatCompletionContentPartImageParam(
                            type="image_url",
                            image_url={"url": base64_uri},
                        ),
                        ChatCompletionContentPartTextParam(type="text", text=user_text),
                    ],
                ),
            ]
            resp = await self._client.chat.completions.create(model=MODEL_VLM, messages=messages, stream=False,
                                                              temperature=0, response_format=ResponseFormatJSONSchema(
                type="json_schema",
                json_schema=JSONSchema(
                    name="image_description",
                    strict=True,
                    schema=IMAGE_DESC_SCHEMA,
                ),
            ),extra_body={"enable_thinking": False})
            result = resp.choices[0].message.content
            description = ""
            is_informative = False
            try:
                parsed = json.loads(result)
                is_informative=parsed["is_informative"]
                description=parsed["description"]
                type=parsed["image_type"]
                if is_informative:
                    description = f"{self._title}\n\n{sections}\n\nCaption:{title}\n\nImage_Type:{type}\n\nDescription:{description}\n\nVisible_Text:{parsed["visible_text"]}"
            except json.JSONDecodeError:
                pass
            return description, key_content,is_informative
    async def _process_title(self,obj_title:TitleWrap,key_title:str):
        print("start requesting title")
        messages: list[ChatCompletionMessageParam] = [
            ChatCompletionSystemMessageParam(
                role="system",
                content=TITLE_SYSTEM_PROMPT,
            ),
            ChatCompletionUserMessageParam(
                role="user",
                content=TITLE_USER_PROMPT.format(file_title=obj_title["file_title"], meta_title=obj_title["meta_title"], pages="\n".join(obj_title["pages"])),
            ),
        ]
        resp = await self._client.chat.completions.create(model=MODEL_VLM, messages=messages, stream=False, temperature=0,response_format=ResponseFormatJSONSchema(
                type="json_schema",
                json_schema=JSONSchema(
                    name="title_description",
                    strict=True,
                    schema=TITLE_SCHEMA,
                ),
            ),extra_body={"enable_thinking": False})
        result = resp.choices[0].message.content
        try:
            parsed = json.loads(result)
            if not parsed["title"]:
                parsed["title"]=obj_title["file_title"]
        except json.JSONDecodeError:
            parsed = {"title": obj_title["file_title"]}
        title = parsed["title"]
        await self._db.write_cache([CacheItem(key=key_title,type=CacheItemType.TITLE,content=title,file_content_hash=self._content_hash)])
        return title
    def _process_toc(self):
        doc_mupdf = pymupdf.open(self._pdf_path)
        meta_title:str=doc_mupdf.metadata["title"]
        toc: list[tuple[int, str, int]] = cast(list[tuple[int, str, int]], doc_mupdf.get_toc())
        print("toc count:", len(toc))
        tocs: list[TocItem] = []
        pre_level_list: list[str] = []
        for level, title, page in toc:
            if level > len(pre_level_list):
                pre_level_list.append(title)
            elif level < len(pre_level_list):
                pre_level_list = pre_level_list[:level]
                pre_level_list[-1] = title
            else:
                pre_level_list[-1] = title
            if page <= 0:
                continue
            tocs.append({
                "page": page,
                "title": title,
                "sections": pre_level_list.copy()
            })
        return tocs,meta_title
    async def _process_content(self,tocs: list[TocItem],meta_title:str):
        file_hash = generate_file_hash(self._path)
        file_hash_item=await self._db.query_book_item(file_hash)
        if file_hash_item:
            path = Path(file_hash_item.path)
            if not path.is_file():
                await self._db.update_path(self._path, file_hash_item.path)
            if file_hash_item.version==VERSION:
                return
            else:
                content_hash = await asyncio.to_thread(generate_content_hash, self._path)
                file_hash_item.status=BookItemStatus.PROCESSING
                await self._db.update_book_item(file_hash_item)
        else:
            content_hash = await asyncio.to_thread(generate_content_hash, self._path)
            file_hash_item = await self._db.query_book_item(content_hash)
            if file_hash_item:
                path = Path(file_hash_item.path)
                if not path.is_file():
                    await self._db.update_path(self._path, file_hash_item.path,file_hash)
                if file_hash_item.version==VERSION:
                    return
                else:
                    file_hash_item.status = BookItemStatus.PROCESSING
                    await self._db.update_book_item(file_hash_item)
            else:
                file_hash_item=await self._db.write_book_item(BookItem(version=VERSION, file_hash=file_hash, status=BookItemStatus.PROCESSING,path=self._path,content_hash=content_hash))
                if not file_hash_item:
                    return
        self._file_hash=file_hash
        self._content_hash=content_hash
        hash_path=f"{self._cache_path}/{file_hash}.json"
        if Path(hash_path).is_file():
            doc = DoclingDocument.load_from_json(hash_path)
        else:
            result: ConversionResult = await asyncio.to_thread(convertor.convert, self._path)
            doc = result.document
            doc.save_as_json(hash_path+".tmp", image_mode=ImageRefMode.REFERENCED,artifacts_dir=(self._cache_path / f"{file_hash}_artifacts").resolve())
            os.replace(hash_path+".tmp",hash_path)
            gc.collect()
            torch.mps.empty_cache()
        file_title=doc.name
        sections = []
        items = list(doc.iterate_items())
        obj_title:TitleWrap={
            "file_title":file_title,
            "meta_title":meta_title,
            "pages":[]
        }
        for index, (item, level) in enumerate(items):
            if item.prov[0].page_no<=3:
                if isinstance(item, TextItem) or isinstance(item, SectionHeaderItem):
                    obj_title["pages"].append(f"[{item.prov[0].page_no}][{item.label}]{item.text}")
            else:
                pages_str="".join(obj_title["pages"])
                self._language="chinese" if re.search(r"[\u4e00-\u9fff]", pages_str+meta_title) else "English"
                key_title=cache_key("title",pages_str,meta_title)
                cache_list=await self._db.query_cache([key_title])
                if not cache_list:
                    self._title=await self._process_title(obj_title,key_title)
                else:
                    print("retrieve title")
                    self._title=cache_list[0].content
                break
        for index, (item, level) in enumerate(items):
            if isinstance(item, TableItem):
                try:
                    md = item.export_to_dataframe(doc=doc).to_markdown(index=False)
                except Exception:
                    md = str(item.data)
                md = re.sub(r"\uf02d(?=\s*\d)", "-", md)
                self._elements.append({
                    "type": ElementType.TABLE,
                    "payload": md,
                    "sections": sections,
                    "text": "",
                    "ref": item.self_ref,
                    "page": item.prov[0].page_no,
                    "bbox": {
                        "left": item.prov[0].bbox.l,
                        "top": item.prov[0].bbox.t,
                        "type": item.prov[0].bbox.coord_origin
                    },
                    "before_text": "",
                    "after_text": ""
                })

            elif isinstance(item, PictureItem):
                img = item.get_image(doc)
                if img is None:
                    continue
                if (meta := item.meta) and (classification := meta.classification) and (predictions:=classification.predictions) and (prediction:=predictions[0]):
                    if prediction.confidence is not None and prediction.confidence>=0.7 and prediction.class_name in ["logo","icon","signature","stamp","qr_code","bar_code","page_thumbnail","full_page_image"]:
                        continue
                rgb = to_rgb_on_white(img)
                img_hash = image_hash(rgb)
                path = self._img_path / f"{self._pdf_path.name}_{img_hash[:16]}.png"
                img.save(path)
                self._elements.append({
                    "type": ElementType.IMAGE,
                    "payload": str(path),
                    "sections": sections,
                    "text": "",
                    "ref": item.self_ref,
                    "page": item.prov[0].page_no,
                    "bbox": {
                        "left": item.prov[0].bbox.l,
                        "top": item.prov[0].bbox.t,
                        "type": item.prov[0].bbox.coord_origin
                    },
                    "before_text": "",
                    "after_text": "",
                    "img":{
                        "base64_uri":to_data_url(rgb),
                        "hash": img_hash
                    }
                })
            elif isinstance(item, FormulaItem):
                continue
            elif isinstance(item, SectionHeaderItem):
                text = item.text.strip()
                b_find = False
                for obj in tocs:
                    text_1: str = re.sub(r"\s+", "", obj["title"])
                    text_2: str = re.sub(r"\s+", "", text)
                    if (text_1 == text_2 or text_1.startswith(text_2) or text_1.endswith(text_2)) and obj["page"] == item.prov[
                                0].page_no:
                        sections = obj["sections"]
                        page = item.prov[0].page_no
                        for i in range(-1, -(len(sections) + 1), -1):
                            try:
                                last_element = self._elements[i]
                            except IndexError:
                                break
                            if last_element["type"] == "header" and last_element["page"] == page and last_element[
                                "text"] == obj["title"]:
                                b_find = True
                                break
                        if b_find:
                            break
                        index = 0
                        for i in range(-1, -(len(self._elements) + 1), -1):
                            if self._elements[i]["page"] == page:
                                index = i
                            else:
                                break
                        if index != 0 and self._elements[index]["bbox"]["top"] < item.prov[0].bbox.t:
                            self._elements.insert(index, {
                                "type": ElementType.HEADER,
                                "text": obj["title"],
                                "sections": sections,
                                "ref": item.self_ref,
                                "page": item.prov[0].page_no,
                                "bbox": {
                                    "left": item.prov[0].bbox.l,
                                    "top": item.prov[0].bbox.t,
                                    "type": item.prov[0].bbox.coord_origin
                                },
                                "before_text": "",
                                "after_text": ""
                            })
                            index = len(self._elements) + index
                            for i in range(index, len(self._elements)):
                                self._elements[i]["sections"] = sections
                        else:
                            self._elements.append({
                                "type": ElementType.HEADER,
                                "text": obj["title"],
                                "sections": sections,
                                "ref": item.self_ref,
                                "page": item.prov[0].page_no,
                                "bbox": {
                                    "left": item.prov[0].bbox.l,
                                    "top": item.prov[0].bbox.t,
                                    "type": item.prov[0].bbox.coord_origin
                                },
                                "before_text": "",
                                "after_text": ""
                            })
                        b_find = True
                        break
                if not b_find:
                    self._process_text_node(self._elements, item, text, sections, True)
            elif isinstance(item, TextItem):
                if (parent := item.parent) is None or (
                        len(item.text) <= 3 and item.label != DocItemLabel.CODE):  # type: ignore
                    continue
                if parent.cref.find("#/pictures/") != -1:
                    cref = parent.cref
                    for obj in self._elements:
                        if obj["type"] == "image" and obj["ref"] == cref:
                            obj["text"] = item.text
                            break
                elif parent.cref.find("#/tables/") != -1:
                    cref = parent.cref
                    for index, obj in enumerate(self._elements):
                        if obj["type"] == "table" and obj["ref"] == cref:
                            last_item = self._elements[index - 1]
                            obj["text"] = item.text
                            break
                else:
                    text = item.text
                    if item.label == DocItemLabel.CODE:
                        raw = item.text
                        try:
                            formatted = jsbeautifier.beautify(raw, _opts)
                            text = formatted if formatted.count("\n") > raw.count("\n") else raw
                        except Exception:
                            text = raw
                        text = "\n```code\n" + text + "\ncode```\n"
                    self._process_text_node(self._elements, item, text, sections, False)
        new_elements: list[Element] = []
        for index, element in enumerate(self._elements):
            if tocs and not element["sections"]:
                continue
            if element["type"] == "text":
                element["text"] = re.sub(r"(\d{1,}\n){3,}\d?", "", element["text"])
            if element["type"] == "table":
                last_table: Element | None = None
                pre_index = index - 1
                while pre_index >= 1:
                    last_item = self._elements[pre_index]
                    if last_item["type"] == "table":
                        last_table = last_item
                    elif last_item["type"] == "text":
                        element["before_text"] = last_item["text"][-100:] + "\n\n" + element["before_text"]
                        if len(last_item["text"]) >= 10 or index - pre_index > 3:
                            break
                    pre_index = pre_index - 1
                next_index = index + 1
                while next_index < len(self._elements) - 1:
                    next_item = self._elements[next_index]
                    if next_item["type"] == "text":
                        element["after_text"] = element["after_text"] + "\n\n" + next_item["text"][:100]
                        if len(next_item["text"]) >= 10 or next_index - index > 3:
                            break
                    next_index = next_index + 1
                if last_table and last_table["page"] + 1 == element["page"] and last_table["sections"] == element[
                    "sections"] and same_table_header(last_table.get("payload"), element.get("payload"), 1):
                    last_table["payload"] = merge_table(last_table.get("payload"), element.get("payload"))
                    continue
                element["text"] = re.sub(r"(\d{1,}\n){3,}\d?", "", element["text"])
                element["text"] = re.sub(r"```code.*?code```|```code.*?$|^.*?code```", "", element["text"],
                                         flags=re.DOTALL)
            elif element["type"] == "image":
                pre_index = index - 1
                while pre_index >= 1:
                    last_item = self._elements[pre_index]
                    if last_item["type"] == "text":
                        element["before_text"] = last_item["text"][-100:] + "\n\n" + element["before_text"]
                        if len(last_item["text"]) >= 10 or index - pre_index > 3:
                            break
                    pre_index = pre_index - 1
                next_index = index + 1
                while next_index < len(self._elements) - 1:
                    next_item = self._elements[next_index]
                    if next_item["type"] == "text":
                        element["after_text"] = element["after_text"] + "\n\n" + next_item["text"][:100]
                        if len(next_item["text"]) >= 10 or next_index - index > 3:
                            break
                    next_index = next_index + 1
                element["text"] = re.sub(r"(\d{1,}\n){3,}\d?", "", element["text"])
                element["text"] = re.sub(r"```code.*?code```|```code.*?$|^.*?code```", "", element["text"],
                                         flags=re.DOTALL)
            new_elements.append(element)
        self._elements = new_elements
        table_keys_dict:dict[str,Element]={}
        image_keys_dict:dict[str,Element]={}
        for item in self._elements:
            if item["type"] == "table":
                payload=item.get("payload")
                if payload:
                    key=cache_key("table",payload,item["text"])
                    table_keys_dict[key] = item
            elif item["type"] == "image":
                img=item.get("img")
                if img:
                    key=cache_key("image",img["hash"],item["text"])
                    image_keys_dict[key] = item
        table_result_list,image_result_list=await asyncio.gather(self._db.query_cache(list(table_keys_dict)),self._db.query_cache(list(image_keys_dict)))
        for cache_item in table_result_list:
            if table_keys_dict.get(cache_item.key):
                table_keys_dict[cache_item.key]["text"]=cache_item.content
                table_keys_dict.pop(cache_item.key)
        for cache_item in image_result_list:
            if image_keys_dict.get(cache_item.key):
                image_keys_dict[cache_item.key]["text"]=cache_item.content
                image_keys_dict.pop(cache_item.key)
        semaphore = asyncio.Semaphore(5)
        table_request_list=await asyncio.gather(*[self._process_table_description(key,item["text"],item["before_text"],item["payload"],item["after_text"]," ".join(item["sections"] or []),semaphore) for key,item in table_keys_dict.items()])
        for (request_description,request_key) in table_request_list:
            table_keys_dict[request_key]["text"]=request_description
        await self._db.write_cache(
            [CacheItem(key=key, type=CacheItemType.TABLE, content=description, file_content_hash=self._content_hash) for (description,key) in table_request_list])
        image_request_list = await asyncio.gather(*[
            self._process_image_description(key, item["text"], item["before_text"], item["img"]["base64_uri"], item["after_text"],
                                            " ".join(item["sections"] or []), semaphore) for key, item in
            image_keys_dict.items()])
        image_request_list_filter=[(item[0],item[1]) for item in image_request_list if item[2]]
        for (request_description, request_key,is_formative) in image_request_list:
            if not is_formative:
                self._elements.remove(image_keys_dict[request_key])
        for (request_description, request_key) in image_request_list_filter:
            image_keys_dict[request_key]["text"] = request_description
        await self._db.write_cache(
            [CacheItem(key=key, type=CacheItemType.IMAGE, content=description, file_content_hash=self._content_hash) for (description, key)
             in image_request_list_filter])
        file_hash_item.status=BookItemStatus.DONE
        file_hash_item.version=VERSION
        await self._db.update_book_item(file_hash_item)
    def _process_chunks(self):
        chunks: list[Element] = []
        for index, obj in enumerate(self._elements):
            match obj["type"]:
                case "image" | "table":
                    chunks.append(obj)
                case "text":
                    if len(obj["text"]) > 2000:
                        text = obj["text"]
                        size = len(text)
                        index_start = 1000
                        page = obj["page"]
                        while index_start < size:
                            start = text.rfind("```code", 0, index_start)
                            end = text.rfind("code```", 0, index_start)
                            if start > end:
                                in_code = True
                            else:
                                in_code = False
                            while index_start < size:
                                if text[index_start:index_start + 9] == "\n```code\n" or in_code:
                                    while text[index_start - 9:index_start] != "\ncode```\n" and index_start < size:
                                        index_start += 1
                                    break
                                elif text[index_start] != "\n":
                                    index_start += 1
                                else:
                                    break
                            item: Element = obj.copy()
                            item["page"] = page
                            temp_text=text[:index_start]
                            m = re.match(r"\ue000(\d+)\ue001", temp_text)
                            if m:
                                item["page"] = int(m.group(1))
                            matches = re.findall(r"\ue000(\d+)\ue001", temp_text)
                            if matches:
                                page = int(matches[-1])
                            item["text"] = self._title + "\n\n" + " ".join(item["sections"] or []) + "\n\n" + temp_text + "\n"
                            while index_start < size and text[index_start] == "\n":
                                index_start += 1
                            chunks.append(item)
                            text = text[index_start:]
                            size = len(text)
                            index_start = 1000
                        if text.strip():
                            chunks[-1]["text"] += text
                    else:
                        item = obj.copy()
                        item["text"] =self._title + "\n\n" + " ".join(item["sections"] or []) + "\n\n" + item["text"]
                        chunks.append(item)
                case _:
                    pass
        for item in chunks:
            if item["text"]:
                item["text"]=re.sub(r"\ue000(\d+)\ue001", "", item["text"])
        return chunks
    async def process(self):
        await self._db.connect()
        print("process toc")
        toc,title = self._process_toc()
        print("process content")
        await self._process_content(toc,title)
        print("process chunks")
        chunks=self._process_chunks()
        return chunks


