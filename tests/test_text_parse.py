import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from source.parse.parse import Parse
from source.parse.parse_factory import ParseFactory
from source.parse.text_parse import TextParse
from source.types import DatabaseItemBbox, ElementType, FileType
from source.util import generate_content_hash, generate_embed_text


def complete(coroutine):
    """Run the TXT-only coroutine paths without database or model services."""
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    raise AssertionError("TXT parsing unexpectedly awaited an external operation")


class TextParseTests(unittest.TestCase):
    def test_factory_and_base_contract(self):
        self.assertEqual(ParseFactory._check_file_type("notes.TXT"), FileType.TEXT)
        self.assertEqual(ParseFactory._check_file_type("notes.PDF"), FileType.PDF)
        self.assertTrue(issubclass(TextParse, Parse))

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "Notes.TXT"
            path.write_text("\ufeffFirst sentence.\n\nSecond paragraph.", encoding="utf-8")
            parser = TextParse(str(path))
            tocs, title = complete(parser._process_toc())
            self.assertEqual((tocs, title), ([], "Notes"))
            complete(parser._parse(title, tocs))

        self.assertEqual(parser._title, "Notes")
        self.assertEqual(len(parser._elements), 1)
        item = parser._elements[0]
        self.assertEqual(item["type"], ElementType.TEXT)
        self.assertEqual(item["sections"], [])
        self.assertEqual(item["ref"], "text/1")
        self.assertEqual(item["page"], 1)
        self.assertIn("First sentence.\n\nSecond paragraph.", item["text"])
        DatabaseItemBbox(**item["bbox"])
        self.assertTrue(generate_embed_text(item))

    def test_factory_calls_text_parser(self):
        async def fake_process(_self):
            return ["parsed"]

        with patch.object(TextParse, "process", fake_process):
            self.assertEqual(complete(ParseFactory.process("notes.txt")), ["parsed"])

    def test_inherited_process_uses_text_elements(self):
        class MemoryDb:
            async def connect(self):
                pass

        async def found_hash():
            return object()

        async def skip_cache(_item):
            pass

        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "notes.txt"
            path.write_text("A complete sentence.", encoding="utf-8")
            parser = TextParse(str(path))
            parser._db = MemoryDb()
            with patch.object(parser, "_check_hash", found_hash), patch.object(parser, "_process_cache", skip_cache):
                chunks = complete(parser.process())

        self.assertEqual(len(chunks), 1)
        self.assertIn("A complete sentence.", chunks[0]["text"])

    def test_fenced_and_indented_code_use_shared_markers(self):
        code = "def answer():\n    return 42\n\n" + ("print(answer())\n" * 160)
        indented = "    def first():\n        return 1\n\n    def second():\n        return 2"
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "code.txt"
            path.write_text(f"Intro.\n\n```python\n{code}```\n\n{indented}\n\nEnd.", encoding="utf-8")
            parser = TextParse(str(path))
            complete(parser._parse("code", []))

        self.assertEqual(parser._elements[0]["text"].count("```code"), 2)
        self.assertEqual(parser._elements[0]["text"].count("code```"), 2)
        chunks = parser._process_chunks()
        self.assertEqual(sum(code.strip() in item["text"] for item in chunks), 1)
        self.assertEqual(sum(indented in item["text"] for item in chunks), 1)

    def test_empty_text_and_content_hash(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "empty.txt"
            path.write_text(" \n\n ", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Text file is empty"):
                complete(TextParse(str(path))._parse("empty", []))

            path.write_text("Some text", encoding="utf-8")
            first_hash = generate_content_hash(str(path))
            path.write_text("Different text", encoding="utf-8")
            self.assertNotEqual(first_hash, generate_content_hash(str(path)))


if __name__ == "__main__":
    unittest.main()
