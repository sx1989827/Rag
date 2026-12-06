import re
from pathlib import Path

from source.parse.parse import Parse
from source.types import ElementType, TocItem


_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _is_indented_code(line: str) -> bool:
    return line.startswith("    ") or line.startswith("\t")


def _is_closing_fence(line: str, marker: str) -> bool:
    candidate = line.lstrip(" ")
    closing = candidate.rstrip(" \t")
    return (len(line) - len(candidate) <= 3 and
            len(closing) >= len(marker) and set(closing) == {marker[0]})


def _mark_code(content: str) -> str:
    """Use the code delimiters understood by the shared chunker and answerer."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    result: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        fence = _FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            start = index
            index += 1
            while index < len(lines) and not _is_closing_fence(lines[index], marker):
                index += 1
            if index == len(lines):
                result.extend(lines[start:])
                break
            code = "\n".join(lines[start + 1:index])
            result.append(f"\n```code\n{code}\ncode```\n")
            index += 1
        elif _is_indented_code(line):
            code = [line]
            index += 1
            while index < len(lines):
                if _is_indented_code(lines[index]):
                    code.append(lines[index])
                    index += 1
                elif not lines[index].strip():
                    next_line = index
                    while next_line < len(lines) and not lines[next_line].strip():
                        next_line += 1
                    if next_line < len(lines) and _is_indented_code(lines[next_line]):
                        code.extend(lines[index:next_line])
                        index = next_line
                    else:
                        break
                else:
                    break
            code_text = "\n".join(code)
            result.append(f"\n```code\n{code_text}\ncode```\n")
        else:
            result.append(line)
            index += 1

    return "\n".join(result).strip()


class TextParse(Parse):
    """Load TXT into Elements; the Parse base handles caching and chunking."""

    async def _process_toc(self) -> tuple[list[TocItem], str]:
        return [], Path(self._path).stem

    async def _parse(self, meta_title: str, tocs: list[TocItem]) -> None:
        text = _mark_code(Path(self._path).read_text(encoding="utf-8-sig"))
        if not text:
            raise ValueError(f"Text file is empty: {self._path}")
        self._title = meta_title
        self._elements.append({
            "type": ElementType.TEXT,
            "text": text,
            "sections": [],
            "ref": "text/1",
            "page": 1,
            "bbox": {"left": 0.0, "top": 0.0, "type": "TOPLEFT"},
            "before_text": "",
            "after_text": "",
        })
