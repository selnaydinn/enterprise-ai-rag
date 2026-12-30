#Reranker hız ve skor ölçümü (notes2.md Faz R, R2): bir sorunun aday parçalarını reranker kaç saniyede puanlıyor,
#bir değişiklik (ör. --max-length) puanları ve uygulamanın sonucunu değiştiriyor mu?
#Gemini çağrılmaz. DB yalnızca okunur (geçici kopyada, eval/common.py run_on_copy)
#
#İki adım:
#  1) candidates: 80 cevaplanabilir + 55 negatif sorunun e5 adaylarını DB'den bir kez çeker ve dosyaya yazar.
#     Bütün ölçümler aynı girdiyle yapılır; DB veya arama değişse bile karşılaştırma adil kalır
#       python scripts/bench_reranker.py candidates --out eval/results/rerank_candidates_2026-12-07.json
#  2) bench: adayları reranker'a verip süreyi ölçer (her soru tek başına; --threads: o tek sorunun hesabı kaç çekirdeğe
#     bölünür. 1 = Docker/production, OMP_NUM_THREADS=1) ve skorları kaydeder. --reference ile önceki bir ölçümle karşılaştırır
#       python scripts/bench_reranker.py bench --candidates eval/results/rerank_candidates_2026-12-07.json \
#           --threads 1 4 --out eval/results/rerank_bench_baseline.json
#       python scripts/bench_reranker.py bench --candidates ... --backend onnx --onnx-file model_int8.onnx --threads 1 \
#           --reference eval/results/rerank_bench_baseline.json --out eval/results/rerank_bench_onnx_int8.json
#       python scripts/bench_reranker.py bench --candidates ... --max-length 256 \
#           --reference eval/results/rerank_bench_baseline.json --out eval/results/rerank_bench_len256.json
#
#Reranker'a giden parçalar uygulamadaki gibi: e5 sırasındaki ilk --candidate-k adaydan e5 barajını (score_threshold)
#geçenler (services/query.py answer_question → rerank_chunks). Barajı geçen aday yoksa uygulama reranker'ı çağırmaz;
#o sorular süre ölçümüne girmez. Sonuç (Gemini'ye ne gider) eval'deki akışla hesaplanır (evaluate_evidence.py
#production_llm_chunks). Süreler Windows'ta Docker dışında ölçülür; Docker'daki mutlak süre farklı olabilir, seçenekler
#arasındaki oran karşılaştırılır (gerçek Docker süresi: scripts/time_retrieval.py)

import argparse
import json
import platform
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "eval"))
#scripts/onnx_reranker.py (--backend onnx)
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

#common import edilirken HF offline ve telemetri ayarları da yapılır (eval/common.py)
import common  # noqa: E402
from evaluate_evidence import (CachedQueryEmbeddings, is_evidence, load_evidence,  # noqa: E402
                               production_llm_chunks, squash)
from evaluate_negative import load_negative  # noqa: E402
from services.query import RERANK_BATCH_SIZE, rerank_scores  # noqa: E402

GOLDEN_PATH = PROJECT_ROOT / "eval" / "golden_set.jsonl"
NEGATIVE_PATH = PROJECT_ROOT / "eval" / "negative_set.jsonl"
#Token uzunluğu dağılımında raporlanan sınırlar (--max-length seçenekleri)
TOKEN_LIMITS = (256, 384, 512)
WARM_UP_CALLS = 3


def parse_args():
    parser = argparse.ArgumentParser(description="Reranker speed and score benchmark (read-only)")
    sub = parser.add_subparsers(dest="command", required=True)

    cand = sub.add_parser("candidates", help="Collect e5 candidates of the golden and negative questions once")
    cand.add_argument("--chroma-dir", default=str(common.CHROMA_DIR))
    #R3'te aday sayısı artırılacağı için varsayılan production'dan derin; bench --candidate-k ile ilk kısmı kullanır
    cand.add_argument("--depth", type=int, default=20, help="Candidates stored per question")
    cand.add_argument("--out", required=True)
    cand.add_argument("--overwrite", action="store_true")

    bench = sub.add_parser("bench", help="Time the reranker on stored candidates and record scores")
    bench.add_argument("--candidates", required=True)
    bench.add_argument("--model", default=common.RERANKER_MODEL)
    bench.add_argument("--candidate-k", type=int, default=common.RERANK_CANDIDATE_K)
    bench.add_argument("--max-length", type=int, help="Token limit of a question-chunk pair (default: the model's, 512)")
    #onnx: scripts/onnx_reranker.py export ile üretilen dosya, onnxruntime ile (torch yerine)
    bench.add_argument("--backend", choices=["torch", "onnx"], default="torch")
    bench.add_argument("--onnx-dir", default="models/reranker-onnx", help="Folder of the exported ONNX model")
    bench.add_argument("--onnx-file", default="model.onnx", help="model.onnx (fp32) or model_int8.onnx")
    #Bir sorunun parçaları kaçarlı gruplar halinde işlenir; varsayılan uygulamanınki (services/query.py RERANK_BATCH_SIZE, 1).
    #32: eski davranış (10 parça tek grup, en uzununa kadar dolgu; notes2.md R2)
    bench.add_argument("--batch-size", type=int, help="Pairs per forward pass (default: the app's, services/query.py)")
    bench.add_argument("--threads", type=int, nargs="+", default=[1, 4], help="Torch threads for one question")
    bench.add_argument("--repeats", type=int, default=3, help="Timings per question (the median is used)")
    bench.add_argument("--reference", help="Earlier bench result to compare scores and outcomes with")
    bench.add_argument("--out", required=True)
    bench.add_argument("--overwrite", action="store_true")

    args = parser.parse_args()
    if args.command == "candidates" and args.depth < common.RERANK_CANDIDATE_K:
        parser.error(f"--depth must be at least the production candidate_k ({common.RERANK_CANDIDATE_K})")
    if args.command == "bench":
        if args.candidate_k < 1 or args.repeats < 1 or min(args.threads) < 1:
            parser.error("--candidate-k, --repeats and --threads must be at least 1")
        if args.max_length is not None and args.max_length < 32:
            parser.error("--max-length must be at least 32")
    return args


def check_out(path: Path, overwrite: bool):
    if path.exists() and not overwrite:
        sys.exit(f"ERROR: {path} already exists; pass --overwrite to replace it")


def write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# 1) ADAYLAR

def collect(copy_dir: Path, golden: list, negative: list, evidence: dict, depth: int) -> dict:
    from langchain_huggingface import HuggingFaceEmbeddings
    embeddings = CachedQueryEmbeddings(HuggingFaceEmbeddings(model_name=common.MODEL_NAME, model_kwargs={"device": "cpu"}))
    db = None
    try:
        db, db_info = common.open_checked_db(copy_dir, embeddings)
        collection = common.load_vectors(db, db_info["chunk_count"])
        questions = []
        for item, group in [(q, "golden") for q in golden] + [(q, q["kind"]) for q in negative]:
            ranked = common.exact_ranking(collection, embeddings.embed_query(common.QUERY_PREFIX + item["question"]))
            candidates = []
            for r in ranked[:depth]:
                source, page = r["metadata"].get("source_file"), r["metadata"].get("page_number")
                found = group == "golden" and is_evidence(item, evidence[item["id"]], source, page, r["text"])
                candidate = {"id": r["id"], "source_file": source, "page": page, "vector_rank": r["rank"], "score": r["score"],
                             "is_evidence": found, "text": r["text"]}
                if found:
                    #Bu parçada bulunan kanıt ifadesi (sayfa başına ifade varsa o sayfanınki); JSON'da sayı anahtarlar
                    #metne döndüğü için sözlük yerine ifadenin kendisi saklanır
                    phrase = evidence[item["id"]]
                    candidate["evidence_phrase"] = phrase.get(page) if isinstance(phrase, dict) else phrase
                candidates.append(candidate)
            questions.append({"id": item["id"], "group": group, "question": item["question"], "candidates": candidates})
    finally:
        db = None
        common.close_db()
    return {"db_info": db_info, "questions": questions}


def cmd_candidates(args):
    out = Path(args.out).resolve()
    check_out(out, args.overwrite)
    db_dir = Path(args.chroma_dir).resolve()
    golden = common.load_golden(GOLDEN_PATH)
    negative = load_negative(NEGATIVE_PATH)
    evidence = load_evidence()
    result = common.run_on_copy(db_dir, "chroma_rerank_bench_", lambda d: collect(d, golden, negative, evidence, args.depth))
    groups = {}
    for q in result["questions"]:
        groups[q["group"]] = groups.get(q["group"], 0) + 1
    write_json(out, {
        "meta": {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "description": "e5 candidates (exact ranking) of the golden and negative questions for bench_reranker.py",
                 "chroma_dir": db_dir.name, "chunk_count": result["db_info"]["chunk_count"], "model": common.MODEL_NAME,
                 "depth": args.depth, "score_threshold": common.SCORE_THRESHOLD, "questions": groups},
        "questions": result["questions"],
    })
    print(f"{len(result['questions'])} soru ({groups}), soru başına {args.depth} aday → {out}")


# 2) ÖLÇÜM

#Uygulamada reranker'a giden parçalar: ilk candidate_k aday içinden e5 barajını geçenler (vektör sırasında)
def reranker_input(question: dict, candidate_k: int) -> list:
    return [c for c in question["candidates"][:candidate_k] if c["score"] >= common.SCORE_THRESHOLD]


def percentile(values: list, p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(p * len(ordered)) - 1))]


def describe(values: list) -> dict:
    return {"n": len(values), "mean": round(statistics.mean(values), 4), "median": round(statistics.median(values), 4),
            "p95": round(percentile(values, 0.95), 4), "max": round(max(values), 4)}


#Kanıt cümlesinin bittiği yer, soru-parça çiftinde kaçıncı token? (--max-length bundan küçükse kanıt kesilir)
#Kanıt ifadesi eval'deki gibi boşluklardan bağımsız aranır (evaluate_evidence.py squash)
def evidence_end_token(tokenizer, question: str, text: str, phrase) -> int | None:
    pattern = r"\s*".join(re.escape(ch) for ch in squash(phrase))
    match = re.search(pattern, text)
    if match is None:
        return None
    return len(tokenizer(question, text[:match.end()], truncation=False)["input_ids"])


def token_stats(tokenizer, questions: list, candidate_k: int) -> dict:
    lengths, evidence_ends = [], {}
    for q in questions:
        for c in reranker_input(q, candidate_k):
            lengths.append(len(tokenizer(q["question"], c["text"], truncation=False)["input_ids"]))
            if c["is_evidence"]:
                end = evidence_end_token(tokenizer, q["question"], c["text"], c["evidence_phrase"])
                if end is not None:
                    evidence_ends[q["id"]] = min(end, evidence_ends.get(q["id"], end))
    return {
        "pair_tokens": describe(lengths) if lengths else None,
        "pairs_over": {str(limit): sum(n > limit for n in lengths) for limit in TOKEN_LIMITS},
        "pairs_total": len(lengths),
        #Soru başına en erken biten kanıt parçası; bu sınırdan sonra biten kanıt --max-length ile kesilir
        "evidence_end_token": describe(list(evidence_ends.values())) if evidence_ends else None,
        "evidence_cut_at": {str(limit): sorted(qid for qid, end in evidence_ends.items() if end > limit) for limit in TOKEN_LIMITS},
    }


#Skorlarla uygulamanın sonucu: cevaplanabilir soruda kanıt Gemini'ye ulaşıyor mu, negatif soru Gemini'ye gidiyor mu?
def outcomes(questions: list, scores: dict, candidate_k: int) -> dict:
    rows = {}
    for q in questions:
        inputs = [dict(c, rerank_score=scores[q["id"]][c["id"]]) for c in reranker_input(q, candidate_k)]
        sent = production_llm_chunks(inputs, reranked=True)
        best = max((c["rerank_score"] for c in inputs), default=None)
        evidence_scores = [c["rerank_score"] for c in inputs if c["is_evidence"]]
        rows[q["id"]] = {
            "group": q["group"],
            "sent_to_gemini": bool(sent),
            "evidence_reaches_gemini": any(c["is_evidence"] for c in sent) if q["group"] == "golden" else None,
            "top3": [c["id"] for c in sorted(inputs, key=lambda c: -c["rerank_score"])[:common.PRODUCTION_K]],
            "best_score": round(best, 4) if best is not None else None,
            "evidence_score": round(max(evidence_scores), 4) if evidence_scores else None,
        }
    golden = [r for r in rows.values() if r["group"] == "golden"]
    near = [r for r in rows.values() if r["group"] == "near_domain"]
    out = [r for r in rows.values() if r["group"] == "out_of_domain"]
    #Eşik payı: kanıtı Gemini'ye ulaşan sorularda en düşük kanıt skoru (eşiğe en yakın) ve eşiğin altında kalan
    #negatiflerde en yüksek skor (eşiği en çok zorlayan); bir değişiklik bunları eşiğin öbür tarafına geçirebilir
    reached = sorted((r["evidence_score"], qid) for qid, r in rows.items() if r["evidence_reaches_gemini"])
    blocked = sorted(((r["best_score"], qid) for qid, r in rows.items()
                      if r["group"] != "golden" and r["best_score"] is not None and not r["sent_to_gemini"]), reverse=True)
    return {
        "summary": {
            "evidence_reaches_gemini": f"{sum(r['evidence_reaches_gemini'] for r in golden)}/{len(golden)}",
            "near_domain_sent_to_gemini": f"{sum(r['sent_to_gemini'] for r in near)}/{len(near)}",
            "out_of_domain_sent_to_gemini": f"{sum(r['sent_to_gemini'] for r in out)}/{len(out)}",
            "rerank_threshold": common.RERANK_SCORE_THRESHOLD,
            "lowest_evidence_scores": [{"id": qid, "score": s} for s, qid in reached[:3]],
            "highest_blocked_negative_scores": [{"id": qid, "score": s} for s, qid in blocked[:3]],
        },
        "per_question": rows,
    }


#Önceki ölçümle karşılaştırma: skor farkı, ilk 3'ün (Gemini'ye gidecek parçalar) değiştiği ve sonucun değiştiği sorular
def compare(scores: dict, result_rows: dict, reference: dict) -> dict:
    ref_scores, ref_rows = reference["scores"], reference["outcomes"]["per_question"]
    diffs = [abs(s - ref_scores[qid][cid]) for qid, chunk_scores in scores.items() for cid, s in chunk_scores.items()
             if cid in ref_scores.get(qid, {})]
    top3_changed = sorted(qid for qid, r in result_rows.items() if r["top3"] != ref_rows[qid]["top3"])
    outcome_changed = sorted(qid for qid, r in result_rows.items()
                             if (r["sent_to_gemini"], r["evidence_reaches_gemini"])
                             != (ref_rows[qid]["sent_to_gemini"], ref_rows[qid]["evidence_reaches_gemini"]))
    return {"max_score_difference": round(max(diffs), 6) if diffs else None,
            "mean_score_difference": round(statistics.mean(diffs), 6) if diffs else None,
            "top3_changed": top3_changed, "outcome_changed": outcome_changed}


#--batch-size için: services/query.py rerank_scores'un verdiği batch_size'ı (uygulamanın değeri) ezer
class FixedBatchSize:

    def __init__(self, inner, batch_size: int):
        self.inner, self.batch_size = inner, batch_size

    def predict(self, pairs, **kwargs):
        return self.inner.predict(pairs, **(kwargs | {"batch_size": self.batch_size}))

    def __getattr__(self, name):
        return getattr(self.inner, name)


def time_questions(reranker, inputs: dict, repeats: int) -> tuple:
    seconds, scores = {}, {}
    for qid, (question, texts, ids) in inputs.items():
        runs = []
        for _ in range(repeats):
            start = time.perf_counter()
            result = rerank_scores(reranker, question, texts)
            runs.append(time.perf_counter() - start)
        seconds[qid] = statistics.median(runs)
        scores[qid] = dict(zip(ids, result))
    return seconds, scores


def cmd_bench(args):
    import sentence_transformers
    import torch

    out = Path(args.out).resolve()
    check_out(out, args.overwrite)
    data = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    if args.candidate_k > data["meta"]["depth"]:
        sys.exit(f"ERROR: --candidate-k ({args.candidate_k}) exceeds the stored depth ({data['meta']['depth']})")
    if data["meta"]["score_threshold"] != common.SCORE_THRESHOLD:
        sys.exit("ERROR: candidates were collected with a different score_threshold")
    reference = json.loads(Path(args.reference).read_text(encoding="utf-8")) if args.reference else None
    questions = data["questions"]

    if args.backend == "onnx":
        from onnx_reranker import OnnxReranker
        reranker = OnnxReranker(PROJECT_ROOT / args.onnx_dir, args.onnx_file, threads=args.threads[0], max_length=args.max_length)
    else:
        kwargs = {"device": "cpu"} | ({"max_length": args.max_length} if args.max_length else {})
        reranker = sentence_transformers.CrossEncoder(args.model, **kwargs)
    if args.batch_size:
        reranker = FixedBatchSize(reranker, args.batch_size)
    inputs = {}
    for q in questions:
        chunks = reranker_input(q, args.candidate_k)
        if chunks:
            inputs[q["id"]] = (q["question"], [c["text"] for c in chunks], [c["id"] for c in chunks])

    timing, scores_by_threads = {}, {}
    for threads in args.threads:
        #onnxruntime torch'un ayarını dinlemiyor; çekirdek sayısı kendi oturum ayarıyla (scripts/onnx_reranker.py)
        if args.backend == "onnx":
            reranker.set_threads(threads)
        else:
            torch.set_num_threads(threads)
        for _ in range(WARM_UP_CALLS):
            rerank_scores(reranker, "ısınma", ["ısınma"] * args.candidate_k)
        print(f"{threads} çekirdek: {len(inputs)} soru × {args.repeats} tekrar ölçülüyor...")
        seconds, scores = time_questions(reranker, inputs, args.repeats)
        timing[str(threads)] = describe(list(seconds.values())) | {"per_question": {k: round(v, 4) for k, v in seconds.items()}}
        scores_by_threads[threads] = scores

    #Skorlar ilk çekirdek sayısının ölçümünden; diğerleriyle fark yalnızca kayan nokta yuvarlaması olmalı
    scores = scores_by_threads[args.threads[0]]
    thread_diff = max((abs(s - other[qid][cid]) for other in scores_by_threads.values()
                       for qid, chunk_scores in scores.items() for cid, s in chunk_scores.items()), default=0.0)
    result = outcomes(questions, scores, args.candidate_k)
    report = {
        "meta": {
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "description": "Reranker time per question (one question at a time) and scores on stored candidates",
            "candidates_file": Path(args.candidates).name, "chunk_count": data["meta"]["chunk_count"],
            "model": args.model, "max_length": reranker.max_seq_length, "candidate_k": args.candidate_k,
            "backend": args.backend, "onnx_file": args.onnx_file if args.backend == "onnx" else None,
            "batch_size": args.batch_size or RERANK_BATCH_SIZE,
            "threads": args.threads, "repeats": args.repeats, "questions_reranked": len(inputs),
            "score_threshold": common.SCORE_THRESHOLD, "rerank_score_threshold": common.RERANK_SCORE_THRESHOLD,
            "max_score_difference_between_threads": round(thread_diff, 6),
            "platform": platform.platform(), "processor": platform.processor(),
            "torch_version": torch.__version__, "sentence_transformers_version": sentence_transformers.__version__,
            "reference": Path(args.reference).name if args.reference else None,
        },
        "timing_seconds": timing,
        "tokens": token_stats(reranker.tokenizer, questions, args.candidate_k),
        "outcomes": result,
        "comparison": compare(scores, result["per_question"], reference) if reference else None,
        "scores": {qid: {cid: round(s, 6) for cid, s in chunk_scores.items()} for qid, chunk_scores in scores.items()},
    }
    write_json(out, report)
    print_report(report)
    print(f"\n→ {out}")


def print_report(report: dict):
    meta, tokens, s = report["meta"], report["tokens"], report["outcomes"]["summary"]
    backend = meta["backend"] + (f", {meta['onnx_file']}" if meta["onnx_file"] else "")
    backend += f", batch_size {meta['batch_size']}" if meta.get("batch_size") else ""
    print(f"\nModel {meta['model']} ({backend}) | max_length {meta['max_length']} | aday {meta['candidate_k']} | {meta['questions_reranked']} soru")
    for threads, t in report["timing_seconds"].items():
        print(f"  {threads} çekirdek: soru başına ort {t['mean']} sn · ortanca {t['median']} · p95 {t['p95']} · max {t['max']}")
    over = ", ".join(f">{k}: {v}" for k, v in tokens["pairs_over"].items())
    print(f"Token (soru+parça): ortanca {tokens['pair_tokens']['median']} · max {tokens['pair_tokens']['max']} | "
          f"{tokens['pairs_total']} çiftten {over}")
    cut = ", ".join(f">{k}: {len(v)} soru" for k, v in tokens["evidence_cut_at"].items())
    print(f"Kanıtın bittiği token: ortanca {tokens['evidence_end_token']['median']} · max {tokens['evidence_end_token']['max']} | {cut}")
    print(f"Sonuç: kanıt Gemini'ye {s['evidence_reaches_gemini']} | yakın negatif {s['near_domain_sent_to_gemini']} | "
          f"kapsam dışı {s['out_of_domain_sent_to_gemini']}")
    print(f"Eşik ({s['rerank_threshold']}) payı: en düşük kanıt skorları {s['lowest_evidence_scores']} | "
          f"elenen en yüksek negatifler {s['highest_blocked_negative_scores']}")
    if report["comparison"]:
        c = report["comparison"]
        print(f"Referansla fark: skor en çok {c['max_score_difference']} (ort {c['mean_score_difference']}) | "
              f"ilk 3'ü değişen {c['top3_changed'] or 'yok'} | sonucu değişen {c['outcome_changed'] or 'yok'}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()
    if args.command == "candidates":
        cmd_candidates(args)
    else:
        cmd_bench(args)


if __name__ == "__main__":
    main()
