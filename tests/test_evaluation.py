import unittest

from source.evaluation import EvalCase, Evaluator, _Chunk, chunk_page_range, normalize


class NormalizeTest(unittest.TestCase):
    def test_strips_spaces_punctuation_and_page_marks(self):
        self.assertEqual(normalize("闭包 会保留，\n它们313包含函数的作用域。"), "闭包会保留它们包含函数的作用域")

    def test_lowercases_latin(self):
        self.assertEqual(normalize("Hello, World_!"), "helloworld")


class PageRangeTest(unittest.TestCase):
    def test_single_page(self):
        self.assertEqual(chunk_page_range(12, "plain text"), (12, 12))

    def test_spans_pages(self):
        self.assertEqual(chunk_page_range(12, "a13b14c"), (12, 14))


class GoldTest(unittest.TestCase):
    def setUp(self):
        self.case = EvalCase(id="t", book="b.pdf", page=313, question="q",
                             quote="闭包会保留它们包含函数的作用域", reference="r")

    def test_hit_on_spanning_chunk(self):
        chunk = _Chunk(1, *chunk_page_range(312, "x313闭包会保留它们包含函数的作用域"),
                       normalize("x313闭包会保留它们 包含函数的作用域"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), ({1}, "ok"))

    def test_page_mismatch(self):
        chunk = _Chunk(2, 400, 400, normalize("闭包会保留它们包含函数的作用域"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), (set(), "page_mismatch"))

    def test_parse_lost(self):
        chunk = _Chunk(3, 313, 313, normalize("完全不相关的内容"))
        self.assertEqual(Evaluator._gold(self.case, [chunk]), (set(), "parse_lost"))


if __name__ == "__main__":
    unittest.main()
