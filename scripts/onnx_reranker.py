#Reranker'ın ONNX denemesi (notes2.md Faz R, R2): modeli ONNX'e çevirir ve onnxruntime ile çalıştırır
#optimum kullanılmıyor: optimum-onnx transformers<4.58 istiyor, sentence-transformers 6 transformers>=5 (çakışma, 2026-12-09)
#Dönüştürme torch.onnx.export ile, int8 sıkıştırma onnxruntime.quantization ile; çalıştırma yalnızca onnxruntime + tokenizer
#Deneme aşamasında uygulama bunu kullanmıyor; ölçüm scripts/bench_reranker.py --backend onnx ile
#
#  python scripts/onnx_reranker.py export                  (models/reranker-onnx/ altına model.onnx + model_int8.onnx)
#  python scripts/onnx_reranker.py export --out-dir başka/klasör --overwrite
#
#Gerekli paket: onnx (yalnızca dönüştürme için; deneme aşamasında requirements'ta değil). onnxruntime chromadb ile geliyor

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

DEFAULT_OUT_DIR = PROJECT_ROOT / "models" / "reranker-onnx"
FP32_FILE = "model.onnx"
INT8_FILE = "model_int8.onnx"
MANIFEST_FILE = "export.json"
OPSET = 17


#CrossEncoder.predict'in ONNX karşılığı: soru-parça çiftleri → ham skor (logit). mMiniLM'de aktivasyon yok (Identity),
#tek çıktı; tokenizer ayarları CrossEncoder'la aynı (padding, truncation, max_length). services/query.py rerank_scores
#bu sınıfı CrossEncoder yerine olduğu gibi kullanabilir (predict imzası aynı)
class OnnxReranker:

    def __init__(self, model_dir, onnx_file=FP32_FILE, threads=1, max_length=None):
        from transformers import AutoTokenizer
        self.model_dir = Path(model_dir)
        self.onnx_path = self.model_dir / onnx_file
        if not self.onnx_path.is_file():
            raise FileNotFoundError(f"{self.onnx_path} bulunamadı (önce: python scripts/onnx_reranker.py export)")
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
        self.max_seq_length = max_length or self.tokenizer.model_max_length
        self.set_threads(threads)

    #onnxruntime torch'un çekirdek ayarını (torch.set_num_threads, OMP_NUM_THREADS) dinlemiyor; kendi ayarı burada
    #intra_op: bir hesabın kaç çekirdeğe bölüneceği; inter_op 1 ve sıralı çalışma: tek soru gerçekten n çekirdek kullanır
    def set_threads(self, threads):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.threads = threads
        self.session = ort.InferenceSession(str(self.onnx_path), sess_options=options, providers=["CPUExecutionProvider"])
        self.input_names = {i.name for i in self.session.get_inputs()}

    def predict(self, pairs, show_progress_bar=False, batch_size=32):
        pairs = list(pairs)
        if not pairs:
            return np.array([], dtype=np.float32)
        scores = []
        for start in range(0, len(pairs), batch_size):
            batch = pairs[start:start + batch_size]
            features = self.tokenizer([q for q, _ in batch], [t for _, t in batch], padding=True, truncation=True,
                                      max_length=self.max_seq_length, return_tensors="np")
            feed = {name: features[name].astype(np.int64) for name in self.input_names}
            logits = self.session.run(["logits"], feed)[0]
            scores.append(logits[:, 0])
        return np.concatenate(scores).astype(np.float32)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


#CrossEncoder'ın içindeki transformers modelini ONNX'e çevirir; tokenizer'ı da aynı klasöre yazar (klasör kendi başına yeter)
#Girdiler: input_ids, attention_mask (XLM-R token_type_ids kullanmıyor); toplu boyut ve uzunluk değişken
def export(model_name: str, out_dir: Path):
    import onnx
    import onnxruntime
    import sentence_transformers
    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic

    ce = sentence_transformers.CrossEncoder(model_name, device="cpu")
    model = ce.model.eval()
    model.config.return_dict = False
    out_dir.mkdir(parents=True, exist_ok=True)
    ce.tokenizer.save_pretrained(out_dir)

    sample = ce.tokenizer(["örnek soru"], ["örnek parça metni"], padding=True, truncation=True, return_tensors="pt")
    fp32 = out_dir / FP32_FILE
    with torch.inference_mode():
        #dynamo=False: TorchScript tabanlı dışa aktarma (yeni dışa aktarıcı ek paket, onnxscript, istiyor)
        torch.onnx.export(model, (sample["input_ids"], sample["attention_mask"]), str(fp32),
                          input_names=["input_ids", "attention_mask"], output_names=["logits"],
                          dynamic_axes={"input_ids": {0: "batch", 1: "sequence"},
                                        "attention_mask": {0: "batch", 1: "sequence"}, "logits": {0: "batch"}},
                          opset_version=OPSET, dynamo=False)
    onnx.checker.check_model(str(fp32))

    #int8: ağırlıklar 8 bit; ara değerler çalışırken ölçeklenir (dinamik). Ağırlık tipi QInt8: AVX2 işlemcilerde uyumlu
    int8 = out_dir / INT8_FILE
    quantize_dynamic(str(fp32), str(int8), weight_type=QuantType.QInt8)

    files = {name: {"bytes": (out_dir / name).stat().st_size, "sha256": sha256(out_dir / name)} for name in (FP32_FILE, INT8_FILE)}
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_model": model_name, "opset": OPSET, "files": files,
        "torch_version": torch.__version__, "onnx_version": onnx.__version__, "onnxruntime_version": onnxruntime.__version__,
        "sentence_transformers_version": sentence_transformers.__version__,
    }
    (out_dir / MANIFEST_FILE).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def main():
    from core.settings import get_settings
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Export the reranker to ONNX (fp32 + int8)")
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export")
    exp.add_argument("--model", default=get_settings().reranker_model)
    exp.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    exp.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).resolve()
    if (out_dir / FP32_FILE).exists() and not args.overwrite:
        sys.exit(f"ERROR: {out_dir / FP32_FILE} already exists; pass --overwrite to replace it")
    manifest = export(args.model, out_dir)
    for name, info in manifest["files"].items():
        print(f"{name}: {info['bytes'] / 1e6:.1f} MB")
    print(f"→ {out_dir}")


if __name__ == "__main__":
    main()
