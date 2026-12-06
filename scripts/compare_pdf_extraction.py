#PDF metin çıkarma karşılaştırması: bir kütüphane güncellemesi (pypdf, langchain-text-splitters, okuma/chunking kodu) yeni yüklenen
#PDF'lerin metnini ve parçalarını değiştiriyor mu? (notes2.md Temizlik: pypdf 6.21.4 → 7.2.0)
#
#Neden gerekli: güncelleme DB'deki mevcut parçalara dokunmaz, yalnızca yeni yüklenen PDF'leri (ve build_db.py ile yeniden
#kurulan DB'yi) etkiler. Metin farklı çıkarsa DB'de iki farklı biçimde parça birikir. Unit testler bunu göstermez
#
#Uygulamanın kendi yolu kullanılır (services/ingestion.py prepare_chunks: load_pdf_pages → normalize_blank_lines → parçalama)
#DB'ye, modellere ve Gemini'ye dokunulmaz; PDF'ler yalnızca okunur
#
#Kullanım (iki aşama; aynı sanal ortamda sürüm değiştirerek):
#  1) Bugünkü sürümle:  python scripts/compare_pdf_extraction.py extract
#  2) Yeni sürüme geç:  pip install pypdf==7.2.0
#                       python scripts/compare_pdf_extraction.py extract
#  3) Karşılaştır:      python scripts/compare_pdf_extraction.py compare scripts/extraction-results/pypdf-6.21.4-page.json scripts/extraction-results/pypdf-7.2.0-page.json
#  4) Geri dön:         pip install -r requirements.txt
#
#Çıktılar scripts/extraction-results/ (gitignore'da: PDF metinlerini içeriyor). --out ile başka yol verilebilir
#--pdf-dir: varsayılan uygulamanın yükleme klasörü (UPLOAD_DIR); --strategy: varsayılan uygulamanın ayarı (CHUNKING_STRATEGY)
#compare çıkış kodu: 0 = fark yok veya yalnızca boşluk farkı, 1 = gerçek metin farkı / eksik PDF / okuma hatası farkı
#
#Sonuç grupları (PDF başına):
#  aynı             sayfa metinleri, parçalar ve parça id'leri birebir aynı
#  yalnızca boşluk  boşluklar atılınca metin aynı (satır sonu, fazla boşluk); parça sınırları ve id'ler kayabilir
#  gerçek fark      boşluklar atıldıktan sonra da metin farklı (harf, kelime, sıra); örnekler gösterilir

import argparse
import difflib
import json
import logging
import sys
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

RESULTS_DIR = PROJECT_ROOT / "scripts" / "extraction-results"

SAME, WHITESPACE, DIFFERENT = "aynı", "yalnızca boşluk", "gerçek fark"


def package_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


#Boşluk farkını görmezden gelmek için: bütün boşluk dizileri (satır sonu dahil) tek boşluğa
def squash(text):
    return " ".join(text.split())


def classify_text(old, new):
    if old == new:
        return SAME
    if squash(old) == squash(new):
        return WHITESPACE
    return DIFFERENT


#--- extract ---

#Tek PDF: sayfa metinleri (normalize edilmiş, uygulamanın parçaladığı hâli) ve uygulamanın ürettiği parçalar
#Sayfalar ayrıca okunur: prepare_chunks sayfaları döndürmüyor; parça sınırları kaysa da metin sayfa düzeyinde karşılaştırılır
def extract_pdf(pdf_path, strategy):
    from services.ingestion import PdfUnreadableError, load_pdf_pages, normalize_blank_lines, prepare_chunks

    try:
        prepared = prepare_chunks(str(pdf_path), strategy)
    except PdfUnreadableError as exc:
        return {"error": str(exc), "pages": [], "chunks": []}
    pages = [normalize_blank_lines(doc.page_content) for doc in load_pdf_pages(str(pdf_path))]
    chunks = [{"id": cid, "page": doc.metadata["page_number"], "text": doc.page_content}
              for cid, doc in zip(prepared["ids"], prepared["chunks"])]
    return {"error": None, "pages": pages, "chunks": chunks}


def run_extract(args):
    from core.settings import get_settings

    settings = get_settings()
    pdf_dir = Path(args.pdf_dir) if args.pdf_dir else PROJECT_ROOT / settings.upload_dir
    strategy = args.strategy or settings.chunking_strategy
    pdf_paths = sorted(p for p in pdf_dir.iterdir() if p.suffix.lower() == ".pdf") if pdf_dir.is_dir() else []
    if not pdf_paths:
        print(f"PDF bulunamadı: {pdf_dir}")
        return 1

    pypdf_version = package_version("pypdf")
    out = Path(args.out) if args.out else RESULTS_DIR / f"pypdf-{pypdf_version}-{strategy}.json"
    result = {
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pypdf": pypdf_version,
        "langchain_text_splitters": package_version("langchain-text-splitters"),
        "strategy": strategy,
        "pdfs": {},
    }
    print(f"pypdf {pypdf_version} · langchain-text-splitters {result['langchain_text_splitters']} · strateji {strategy}")
    for path in pdf_paths:
        data = extract_pdf(path, strategy)
        result["pdfs"][path.name] = data
        status = f"HATA: {data['error']}" if data["error"] else f"{len(data['pages'])} sayfa, {len(data['chunks'])} parça"
        print(f"  {path.name}: {status}")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Kaydedildi: {out}")
    return 0


#--- compare ---

#Boşluk atılmış iki metindeki farklı bölgeler, iki yanında biraz bağlamla (en fazla limit tane)
def diff_snippets(old, new, limit, context=40):
    a, b = squash(old), squash(new)
    snippets = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        before = a[max(0, i1 - context):i1]
        snippets.append(f"…{before}[{a[i1:i2]!r} → {b[j1:j2]!r}]{a[i2:i2 + context]}…")
        if len(snippets) == limit:
            break
    return snippets


#İki çıkarma sonucunu PDF PDF karşılaştırır; ekrana yazmaz (test edilebilsin diye), print_report yazar
def compare_runs(old, new, examples=3):
    results = {}
    for name in sorted(set(old["pdfs"]) | set(new["pdfs"])):
        o, n = old["pdfs"].get(name), new["pdfs"].get(name)
        if o is None or n is None:
            results[name] = {"verdict": DIFFERENT, "notes": ["yalnızca " + ("yenide" if o is None else "eskide") + " var"]}
            continue
        if o["error"] or n["error"]:
            same_error = o["error"] == n["error"]
            results[name] = {"verdict": SAME if same_error else DIFFERENT,
                             "notes": [f"okuma hatası: eski={o['error']!r}, yeni={n['error']!r}"]}
            continue

        notes, details = [], []
        if len(o["pages"]) != len(n["pages"]):
            notes.append(f"sayfa sayısı {len(o['pages'])} → {len(n['pages'])}")
        page_verdicts = []
        for idx, (po, pn) in enumerate(zip(o["pages"], n["pages"]), start=1):
            verdict = classify_text(po, pn)
            page_verdicts.append(verdict)
            if verdict == DIFFERENT and len(details) < examples:
                details.extend(f"s.{idx}: {s}" for s in diff_snippets(po, pn, limit=examples - len(details)))
        changed_pages = sum(v != SAME for v in page_verdicts)
        if changed_pages:
            real = sum(v == DIFFERENT for v in page_verdicts)
            notes.append(f"{changed_pages}/{len(page_verdicts)} sayfa değişti ({real} gerçek fark)")

        oc, nc = o["chunks"], n["chunks"]
        if len(oc) != len(nc):
            notes.append(f"parça sayısı {len(oc)} → {len(nc)} (parça sınırları kaydı, id'ler farklı)")
        else:
            changed_ids = sum(a["id"] != b["id"] for a, b in zip(oc, nc))
            changed_chunks = sum(a["text"] != b["text"] for a, b in zip(oc, nc))
            if changed_chunks:
                notes.append(f"{changed_chunks}/{len(oc)} parçanın metni değişti")
            if changed_ids:
                notes.append(f"{changed_ids}/{len(oc)} parçanın id'si değişti")

        if len(o["pages"]) != len(n["pages"]) or DIFFERENT in page_verdicts:
            verdict = DIFFERENT
        elif notes:
            verdict = WHITESPACE
        else:
            verdict = SAME
        results[name] = {"verdict": verdict, "notes": notes, "examples": details}
    return results


def print_report(old, new, results):
    #Eski çıktılarda langchain-community sürümü yazıyordu (PDF'ler o paketle okunuyordu); yenilerde text-splitters
    for label, run in (("Eski", old), ("Yeni", new)):
        lib = (f"langchain-text-splitters {run['langchain_text_splitters']}" if "langchain_text_splitters" in run
               else f"langchain-community {run.get('langchain_community')}")
        print(f"{label}: pypdf {run['pypdf']} · {lib} · strateji {run['strategy']}")
    if old["strategy"] != new["strategy"]:
        print("UYARI: iki çıkarma farklı chunking stratejisiyle yapılmış; parça farkları bundan da gelebilir")
    print()
    for name, res in results.items():
        print(f"[{res['verdict']}] {name}")
        for note in res["notes"]:
            print(f"    - {note}")
        for example in res.get("examples", []):
            print(f"      {example}")
    counts = {v: sum(r["verdict"] == v for r in results.values()) for v in (SAME, WHITESPACE, DIFFERENT)}
    print()
    print(f"Özet: {len(results)} PDF · " + " · ".join(f"{k}: {v}" for k, v in counts.items()))


def run_compare(args):
    old = json.loads(Path(args.old).read_text(encoding="utf-8"))
    new = json.loads(Path(args.new).read_text(encoding="utf-8"))
    results = compare_runs(old, new, examples=args.examples)
    print_report(old, new, results)
    return 1 if any(r["verdict"] == DIFFERENT for r in results.values()) else 0


def main():
    parser = argparse.ArgumentParser(description="PDF metin çıkarma ve parçalama sonucunu iki sürüm arasında karşılaştırır.")
    sub = parser.add_subparsers(dest="command", required=True)

    ext = sub.add_parser("extract", help="Bugünkü kurulu sürümlerle bütün PDF'leri işleyip JSON'a yazar")
    ext.add_argument("--pdf-dir", help="PDF klasörü (varsayılan: uygulamanın yükleme klasörü)")
    ext.add_argument("--strategy", choices=["page", "madde"], help="Chunking stratejisi (varsayılan: uygulamanın ayarı)")
    ext.add_argument("--out", help="Çıktı dosyası (varsayılan: scripts/extraction-results/pypdf-<sürüm>-<strateji>.json)")

    cmp_ = sub.add_parser("compare", help="İki extract çıktısını karşılaştırır")
    cmp_.add_argument("old", help="Eski sürümün JSON'u")
    cmp_.add_argument("new", help="Yeni sürümün JSON'u")
    cmp_.add_argument("--examples", type=int, default=3, help="PDF başına gösterilecek en fazla fark örneği (varsayılan 3)")

    args = parser.parse_args()
    #Windows konsolunda Türkçe karakterler bozulmasın
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    return run_extract(args) if args.command == "extract" else run_compare(args)


if __name__ == "__main__":
    sys.exit(main())
