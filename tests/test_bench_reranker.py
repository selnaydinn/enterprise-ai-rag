import importlib.util
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location("bench_reranker", PROJECT_ROOT / "scripts" / "bench_reranker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#Yalnızca hesap mantığı; model ve DB kullanılmaz (candidates ve bench gerçek model/DB ister, elle çalıştırılır)
def cand(cid, score, evidence=False, phrase=None):
    c = {"id": cid, "score": score, "is_evidence": evidence, "text": f"metin {cid}"}
    if evidence:
        c["evidence_phrase"] = phrase or f"metin {cid}"
    return c


#Her karakter bir token (gerçek tokenizer'ın yerine; konum hesabını sınamak için yeterli)
class CharTokenizer:
    def __call__(self, question, text, truncation=False):
        return {"input_ids": list(question + text)}


class BenchRerankerTests(unittest.TestCase):

    def setUp(self):
        self.br = load_script()
        self.threshold = self.br.common.SCORE_THRESHOLD
        self.rerank_threshold = self.br.common.RERANK_SCORE_THRESHOLD

    #Uygulamadaki gibi: ilk candidate_k aday içinden yalnızca e5 barajını geçenler
    def test_reranker_input_uses_first_k_and_threshold(self):
        q = {"candidates": [cand("a", self.threshold + 0.1), cand("b", self.threshold - 0.01), cand("c", self.threshold),
                            cand("d", self.threshold + 0.2)]}
        self.assertEqual([c["id"] for c in self.br.reranker_input(q, 3)], ["a", "c"])

    def test_outcomes_golden_and_negative(self):
        hi = self.threshold + 0.1
        questions = [
            {"id": "q1", "group": "golden", "candidates": [cand("a", hi), cand("b", hi, evidence=True)]},
            {"id": "n1", "group": "near_domain", "candidates": [cand("x", hi)]},
            {"id": "n2", "group": "out_of_domain", "candidates": [cand("y", self.threshold - 0.1)]},
        ]
        scores = {"q1": {"a": 1.0, "b": 3.0}, "n1": {"x": self.rerank_threshold - 1}, "n2": {}}
        result = self.br.outcomes(questions, scores, 10)
        rows, s = result["per_question"], result["summary"]
        self.assertTrue(rows["q1"]["evidence_reaches_gemini"])
        self.assertEqual(rows["q1"]["top3"], ["b", "a"])
        #Reranker barajının altında: Gemini'ye gitmez, eşiği en çok zorlayan negatif olarak raporlanır
        self.assertFalse(rows["n1"]["sent_to_gemini"])
        self.assertEqual(s["highest_blocked_negative_scores"][0]["id"], "n1")
        #e5 barajını geçen aday yok: reranker çağrılmaz, skor yok
        self.assertIsNone(rows["n2"]["best_score"])
        self.assertEqual((s["evidence_reaches_gemini"], s["near_domain_sent_to_gemini"]), ("1/1", "0/1"))
        self.assertEqual(s["lowest_evidence_scores"], [{"id": "q1", "score": 3.0}])

    #Kanıt skoru eşiğin altına düşerse soru "bilgi yok"a döner: sonucu değişen soru olarak görünmeli
    def test_compare_reports_score_top3_and_outcome_changes(self):
        hi = self.threshold + 0.1
        questions = [{"id": "q1", "group": "golden", "candidates": [cand("a", hi), cand("b", hi, evidence=True)]}]
        ref_scores = {"q1": {"a": 1.0, "b": 3.0}}
        reference = {"scores": ref_scores, "outcomes": self.br.outcomes(questions, ref_scores, 10)}
        new_scores = {"q1": {"a": self.rerank_threshold - 0.5, "b": self.rerank_threshold - 0.1}}
        rows = self.br.outcomes(questions, new_scores, 10)["per_question"]
        c = self.br.compare(new_scores, rows, reference)
        self.assertAlmostEqual(c["max_score_difference"], 3.0 - (self.rerank_threshold - 0.1), places=5)
        self.assertEqual(c["top3_changed"], [])
        self.assertEqual(c["outcome_changed"], ["q1"])

    def test_compare_identical_has_no_changes(self):
        hi = self.threshold + 0.1
        questions = [{"id": "q1", "group": "golden", "candidates": [cand("a", hi), cand("b", hi, evidence=True)]}]
        scores = {"q1": {"a": 1.0, "b": 3.0}}
        reference = {"scores": scores, "outcomes": self.br.outcomes(questions, scores, 10)}
        c = self.br.compare(scores, self.br.outcomes(questions, scores, 10)["per_question"], reference)
        self.assertEqual((c["max_score_difference"], c["top3_changed"], c["outcome_changed"]), (0.0, [], []))

    #Kanıt eval'deki gibi boşluklardan bağımsız bulunur; konum soru + kanıtın sonuna kadarki metnin token sayısı
    def test_evidence_end_token_ignores_whitespace(self):
        end = self.br.evidence_end_token(CharTokenizer(), "S?", "giriş. Ders saati\n40 dakikadır. son", "saati 40 dakika")
        self.assertEqual(end, len("S?") + len("giriş. Ders saati\n40 dakika"))

    def test_evidence_end_token_missing_phrase(self):
        self.assertIsNone(self.br.evidence_end_token(CharTokenizer(), "S?", "başka metin", "bulunmayan ifade"))

    def test_token_stats_counts_long_pairs_and_cut_evidence(self):
        long_text = "x" * 300 + " kanıt cümlesi"
        q = {"id": "q1", "question": "S?",
             "candidates": [dict(cand("a", self.threshold + 0.1, evidence=True, phrase="kanıt cümlesi"), text=long_text)]}
        stats = self.br.token_stats(CharTokenizer(), [q], 10)
        self.assertEqual(stats["pairs_over"], {"256": 1, "384": 0, "512": 0})
        self.assertEqual(stats["evidence_cut_at"]["256"], ["q1"])
        self.assertEqual(stats["evidence_cut_at"]["384"], [])


if __name__ == "__main__":
    unittest.main()
