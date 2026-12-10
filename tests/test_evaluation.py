import unittest

from source.evaluation import EvalCase, Evaluator, _Chunk, build_chunks, normalize


class NormalizeTest(unittest.TestCase):
    def test_strips_spaces_punctuation_and_page_marks(self):
        self.assertEqual(normalize("闭包 会保留，\n它们313包含函数的作用域。"), "闭包会保留它们包含函数的作用域")

    def test_lowercases_latin(self):
        self.assertEqual(normalize("Hello, World_!"), "helloworld")


class PageRangeTest(unittest.TestCase):
    @staticmethod
    def row(id, page, index, path="/a/b.pdf"):
        return {"id": id, "page": page, "index": index, "path": path, "content": "x", "payload": ""}

    def test_runs_until_next_chunk_page(self):
        chunks = build_chunks([self.row(2, 14, 2), self.row(1, 12, 1), self.row(3, 14, 3)])
        self.assertEqual([(c.id, c.start, c.end) for c in chunks], [(1, 12, 14), (2, 14, 14), (3, 14, 14)])

    def test_does_not_cross_paths(self):
        chunks = build_chunks([self.row(1, 12, 1, "/a/b.pdf"), self.row(2, 40, 1, "/c/b.pdf")])
        self.assertEqual([(c.start, c.end) for c in chunks], [(12, 12), (40, 40)])


class GoldTest(unittest.TestCase):
    def setUp(self):
        self.case = EvalCase(id="t", book="b.pdf", page=313, question="q",
                             quote="闭包会保留它们包含函数的作用域", reference="r")

    def test_hit_on_spanning_chunk(self):
        chunk = _Chunk(1, 312, 313, normalize("x 闭包会保留它们 包含函数的作用域"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), ({1}, "ok"))

    def test_page_mismatch(self):
        chunk = _Chunk(2, 400, 400, normalize("闭包会保留它们包含函数的作用域"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), (set(), "page_mismatch"))

    def test_split_across_adjacent_chunks(self):
        a = _Chunk(4, 312, 313, normalize("前文 闭包会保留它们"), "/a/b.pdf")
        b = _Chunk(5, 313, 313, normalize("包含函数的作用域 后文"), "/a/b.pdf")
        self.assertEqual(Evaluator._gold(self.case, [a, b]), ({4, 5}, "split"))

    def test_split_needs_same_file(self):
        a = _Chunk(4, 313, 313, normalize("闭包会保留它们"), "/a/b.pdf")
        b = _Chunk(5, 313, 313, normalize("包含函数的作用域"), "/c/d.pdf")
        self.assertEqual(Evaluator._gold(self.case, [a, b]), (set(), "parse_lost"))

    def test_parse_lost(self):
        chunk = _Chunk(3, 313, 313, normalize("完全不相关的内容"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), (set(), "parse_lost"))


if __name__ == "__main__":
    unittest.main()
