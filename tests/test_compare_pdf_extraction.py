import importlib.util
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "compare_pdf_extraction", PROJECT_ROOT / "scripts" / "compare_pdf_extraction.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#Yalnızca karşılaştırma mantığı; PDF okunmaz (extract gerçek PDF ve kurulu pypdf ister, elle çalıştırılır)
def run(pdfs):
    return {"pypdf": "x", "langchain_text_splitters": "y", "strategy": "page", "pdfs": pdfs}


def pdf(pages, chunks=None, error=None):
    if chunks is None:
        chunks = [{"id": f"h_abc_p{i}_c{i - 1}", "page": i, "text": text} for i, text in enumerate(pages, start=1)]
    return {"error": error, "pages": pages, "chunks": chunks}


class CompareRunsTests(unittest.TestCase):

    def setUp(self):
        self.cpe = load_script()

    def verdict(self, old, new):
        return self.cpe.compare_runs(run({"a.pdf": old}), run({"a.pdf": new}))["a.pdf"]

    def test_identical(self):
        res = self.verdict(pdf(["MADDE 1 – Amaç"]), pdf(["MADDE 1 – Amaç"]))
        self.assertEqual(res["verdict"], self.cpe.SAME)
        self.assertEqual(res["notes"], [])

    def test_whitespace_only(self):
        res = self.verdict(pdf(["MADDE 1 –\nAmaç"]), pdf(["MADDE 1 –  Amaç \n"]))
        self.assertEqual(res["verdict"], self.cpe.WHITESPACE)

    #Türkçe karakter farkı boşluk sayılmaz ve örnekte görünür
    def test_real_difference_has_example(self):
        res = self.verdict(pdf(["Öğretmen görevlendirilir"]), pdf(["Ogretmen görevlendirilir"]))
        self.assertEqual(res["verdict"], self.cpe.DIFFERENT)
        self.assertTrue(res["examples"])
        self.assertIn("Ö", res["examples"][0])

    #Boşluk farkı parça sınırlarını kaydırabilir: içerik aynıysa gerçek fark değil ama not düşülür
    def test_chunk_count_change_with_same_text_is_whitespace(self):
        old = pdf(["a b"], chunks=[{"id": "h_p1_c0", "page": 1, "text": "a b"}])
        new = pdf(["a\nb"], chunks=[{"id": "h_p1_c0", "page": 1, "text": "a"}, {"id": "h_p1_c1", "page": 1, "text": "b"}])
        res = self.verdict(old, new)
        self.assertEqual(res["verdict"], self.cpe.WHITESPACE)
        self.assertTrue(any("parça sayısı 1 → 2" in note for note in res["notes"]))

    def test_page_count_change_is_real_difference(self):
        res = self.verdict(pdf(["a", "b"]), pdf(["a"]))
        self.assertEqual(res["verdict"], self.cpe.DIFFERENT)

    def test_missing_pdf_is_real_difference(self):
        results = self.cpe.compare_runs(run({"a.pdf": pdf(["a"])}), run({}))
        self.assertEqual(results["a.pdf"]["verdict"], self.cpe.DIFFERENT)

    def test_error_only_in_new_is_real_difference(self):
        res = self.verdict(pdf(["a"]), pdf([], chunks=[], error="Dosya okunamadı"))
        self.assertEqual(res["verdict"], self.cpe.DIFFERENT)


if __name__ == "__main__":
    unittest.main()
