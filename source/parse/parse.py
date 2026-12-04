import asyncio
import re
from abc import ABC, abstractmethod
from asyncio import Semaphore
from pathlib import Path

from source.config import API_KEY, BASE_URL, TABLE_DESC_SYSTEM_PROMPT, TABLE_DESC_USER_PROMPT, MODEL_VLM, \
    TABLE_DESC_SCHEMA, IMAGE_DESC_USER_PROMPT, IMAGE_DESC_SYSTEM_PROMPT, IMAGE_DESC_SCHEMA, TITLE_SYSTEM_PROMPT, \
    TITLE_USER_PROMPT, TITLE_SCHEMA, VERSION
from source.util import is_toc_or_noise, generate_file_hash, generate_content_hash, cache_key
import json

from source.types import Element, FileType, CacheItem, CacheItemType, BookItemStatus, BookItem, TocItem, TitleWrap
from source.database import Database, DatabaseItem, DatabaseItemBbox
from openai import AsyncClient
from openai.types.shared_params.response_format_json_schema import ResponseFormatJSONSchema, JSONSchema
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionSystemMessageParam, \
    ChatCompletionUserMessageParam, ChatCompletionContentPartImageParam, ChatCompletionContentPartTextParam


class Parse(ABC):
    def __init__(self,path:str):
        self._elements: list[Element] = []
        self._title = ""
        self._path = path
        self._img_path = Path("./img")
        self._img_path.mkdir(parents=True, exist_ok=True)
        self._cache_path = Path("./cache")
        self._cache_path.mkdir(parents=True, exist_ok=True)
        self._pdf_path = Path(self._path)
        self._client = AsyncClient(api_key=API_KEY, base_url=BASE_URL)
        self._db = Database()
        self._language = "english"
        self._file_hash = ""
        self._content_hash = ""
    @abstractmethod
    async def _process_toc(self)->tuple[list[TocItem],str]:
        pass
    @abstractmethod
    async def _parse(self, meta_title: str,tocs:list[TocItem]):
        pass
    async def _process_content(self,tocs:list[TocItem], meta_title:str):
        file_hash_item = await self._check_hash()
        if not file_hash_item:
            return
        await self._parse(meta_title, tocs)
        await self._process_cache(file_hash_item)
    async def process(self)->list[Element]:
        await self._db.connect()
        print("process toc")
        tocs, meta_title =await self._process_toc()
        print("process content")
        await self._process_content(tocs, meta_title)
        print("process chunks")
        chunks = self._process_chunks()
        return chunks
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
            retry_count=1
            temperature=0
            while retry_count>=0:
                try:
                    resp = await self._client.chat.completions.create(model=MODEL_VLM, messages=messages, stream=False,
                                                                      temperature=temperature,
                                                                      response_format=ResponseFormatJSONSchema(
                                                                          type="json_schema",
                                                                          json_schema=JSONSchema(
                                                                              name="image_description",
                                                                              strict=True,
                                                                              schema=IMAGE_DESC_SCHEMA,
                                                                          ),
                                                                      ), extra_body={"enable_thinking": False})
                    break
                except:
                    retry_count-=1
                    temperature+=0.3
            description = ""
            is_informative = False
            try:
                result = resp.choices[0].message.content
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
    async def _check_hash(self)-> BookItem | None:
        file_hash = generate_file_hash(self._path)
        file_hash_item = await self._db.query_book_item(file_hash)
        if file_hash_item:
            path = Path(file_hash_item.path)
            if not path.is_file():
                await self._db.update_path(self._path, file_hash_item.path)
            if file_hash_item.version == VERSION:
                return None
            else:
                content_hash = await asyncio.to_thread(generate_content_hash, self._path)
                file_hash_item.status = BookItemStatus.PROCESSING
                await self._db.update_book_item(file_hash_item)
        else:
            content_hash = await asyncio.to_thread(generate_content_hash, self._path)
            file_hash_item = await self._db.query_book_item(content_hash=content_hash)
            if file_hash_item:
                path = Path(file_hash_item.path)
                if not path.is_file():
                    await self._db.update_path(self._path, file_hash_item.path, file_hash)
                if file_hash_item.version == VERSION:
                    return None
                else:
                    file_hash_item.status = BookItemStatus.PROCESSING
                    await self._db.update_book_item(file_hash_item)
            else:
                file_hash_item = await self._db.write_book_item(
                    BookItem(version=VERSION, file_hash=file_hash, status=BookItemStatus.PROCESSING, path=self._path,
                             content_hash=content_hash))
                if not file_hash_item:
                    return None
        self._file_hash = file_hash
        self._content_hash = content_hash
        return file_hash_item
    async def _process_cache(self,file_hash_item:BookItem|None):
        print("start processing content cache")
        table_keys_dict: dict[str, Element] = {}
        image_keys_dict: dict[str, Element] = {}
        for item in self._elements:
            if item["type"] == "table":
                payload = item.get("payload")
                if payload:
                    key = cache_key("table", payload, item["text"])
                    table_keys_dict[key] = item
            elif item["type"] == "image":
                img = item.get("img")
                if img:
                    key = cache_key("image", img["hash"], item["text"])
                    image_keys_dict[key] = item
        table_result_list, image_result_list = await asyncio.gather(self._db.query_cache(list(table_keys_dict)),
                                                                    self._db.query_cache(list(image_keys_dict)))
        for cache_item in table_result_list:
            if table_keys_dict.get(cache_item.key):
                table_keys_dict[cache_item.key]["text"] = cache_item.content
                table_keys_dict.pop(cache_item.key)
        for cache_item in image_result_list:
            if image_keys_dict.get(cache_item.key):
                image_keys_dict[cache_item.key]["text"] = cache_item.content
                image_keys_dict.pop(cache_item.key)
        semaphore = asyncio.Semaphore(10)
        async def _table():
            table_request_list = await asyncio.gather(*[
                self._process_table_description(key1, item1["text"], item1["before_text"], item1["payload"],
                                                item1["after_text"],
                                                " ".join(item1["sections"] or []), semaphore) for key1, item1 in
                table_keys_dict.items()])
            for (request_description, request_key) in table_request_list:
                table_keys_dict[request_key]["text"] = request_description
            await self._db.write_cache(
                [CacheItem(key=key1, type=CacheItemType.TABLE, content=description, file_content_hash=self._content_hash)
                 for
                 (description, key1) in table_request_list])
        async def _image():
            image_request_list = await asyncio.gather(*[
                self._process_image_description(key1, item1["text"], item1["before_text"], item1["img"]["base64_uri"],
                                                item1["after_text"],
                                                " ".join(item1["sections"] or []), semaphore) for key1, item1 in
                image_keys_dict.items()])
            image_request_list_filter = [(image_item[0], image_item[1]) for image_item in image_request_list if image_item[2]]
            for (request_description, request_key, is_formative) in image_request_list:
                if not is_formative:
                    self._elements.remove(image_keys_dict[request_key])
            for (request_description, request_key) in image_request_list_filter:
                image_keys_dict[request_key]["text"] = request_description
            await self._db.write_cache(
                [CacheItem(key=key1, type=CacheItemType.IMAGE, content=description, file_content_hash=self._content_hash)
                 for
                 (description, key1)
                 in image_request_list_filter])
        await asyncio.gather(_table(),_image())
        if not file_hash_item:
            return
        file_hash_item.status = BookItemStatus.DONE
        file_hash_item.version = VERSION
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