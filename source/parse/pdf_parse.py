from source.parse.parse import Parse
import asyncio
import gc
import os

import torch
from docling.datamodel.document import ConversionResult
from docling_core.types import DoclingDocument
from source.util import merge_table, cache_key, to_data_url, image_hash, to_rgb_on_white, generate_file_hash, \
    normalize_text

from source.util import same_table_header
import re
from typing import cast

import jsbeautifier
from docling_core.types.doc import TextItem, TableItem, PictureItem, FormulaItem, SectionHeaderItem, DocItemLabel, \
     ImageRefMode, NodeItem

from source.types import Element, ElementType, TitleWrap, TocItem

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

class PdfParse(Parse):
    def __init__(self,path:str):
        super().__init__(path)
        self._doc: DoclingDocument|None =None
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

    async def _process_toc(self):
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

    async def _parse_file(self,meta_title:str):
        hash_path = f"{self._cache_path}/{self._file_hash}.json"
        if Path(hash_path).is_file():
            doc = DoclingDocument.load_from_json(hash_path)
            doc.load_local_images()
        else:
            result: ConversionResult = await asyncio.to_thread(convertor.convert, self._path)
            doc = result.document
            doc.save_as_json(hash_path + ".tmp", image_mode=ImageRefMode.REFERENCED,
                             artifacts_dir=(self._cache_path / f"{self._file_hash}_artifacts").resolve())
            os.replace(hash_path + ".tmp", hash_path)
            gc.collect()
            torch.mps.empty_cache()
        file_title = doc.name
        self._doc=doc
        items = list(doc.iterate_items())
        obj_title: TitleWrap = {
            "file_title": file_title,
            "meta_title": meta_title,
            "pages": []
        }
        for index, (item, level) in enumerate(items):
            if item.prov[0].page_no <= 3:
                if isinstance(item, TextItem) or isinstance(item, SectionHeaderItem):
                    obj_title["pages"].append(f"[{item.prov[0].page_no}][{item.label}]{item.text}")
            else:
                pages_str = "".join(obj_title["pages"])
                self._language = "chinese" if re.search(r"[\u4e00-\u9fff]", pages_str + meta_title) else "English"
                key_title = cache_key("title", pages_str, meta_title)
                cache_list = await self._db.query_cache([key_title])
                if not cache_list:
                    self._title = await self._process_title(obj_title, key_title)
                else:
                    print("retrieve title")
                    self._title = cache_list[0].content
                break
        return items
    def _parse_content(self,items: list[tuple[NodeItem, int]],tocs: list[TocItem]):
        if not self._doc:
            return
        sections = []
        for index, (item, level) in enumerate(items):
            if isinstance(item, TableItem):
                try:
                    md = item.export_to_dataframe(doc=self._doc).to_markdown(index=False)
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
                img = item.get_image(self._doc)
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

    async def _parse(self, meta_title: str,tocs:list[TocItem]):
        items=await self._parse_file(meta_title)
        self._parse_content(items,tocs)


