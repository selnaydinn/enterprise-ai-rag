# Enterprise AI — Production Hazırlığı: Mimari Analiz

> İlk analiz: 2026-11-11 · Son güncelleme: 2026-12-06
> Bu dosya production yol haritası ve tek açık iş listesi. `notes.md` 2026-11-12'de kapandı; açık maddeleri (#13, #25, #43) aşağıdaki fazlara taşındı.

## Yapılacaklar

Ayrıntılar (dosyalar, riskler, ek RAM) "Yol haritası" tablosunda; gerekçeler §1–17'de.
Önerilen sıra: 0b → 1 → 2 → L → 3 → 4 → 5 → (6, 7, 8...). B ve B2 yayına alma kararıyla öne çekilir; R ve S bağımsızdır.
Güncel sıra (2026-12-06, kullanıcı kararı): Temizlik (Dependabot PR'ları, eski branch'ler) → Faz R → Faz S → production'a geçiş (3, kararlar, 10, B, B2). Faz Q 2026-12-07'de Faz R'ye taşındı (eval kuralı ve 👍/👎 geri bildirim maddeleri).

**Temizlik: bağımlılıklar (2026-12-06)**
- ✅ Dependabot PR'ları: küçük güncellemeler merge edildi (Actions v7, python-dotenv, frontend minor/patch, Next 16.5); birleşik hâl yerelde, Docker'da ve smoke testte denendi
- ✅ pypdf 7.2.0 (Faz R'deki deney)
- ✅ langchain toplu güncelleme: core 1.9.1, google-genai entegrasyonu 4.5.4, huggingface 1.3.0, chroma 1.2.0, text-splitters 1.2.0. Eval tabanla birebir aynı, parçalar 9/9 PDF'te aynı
  - `langchain-community` kaldırıldı (bakım almıyor; yalnızca `PyPDFLoader` için vardı). Yerine `services/ingestion.py` `load_pdf_pages` (pypdf doğrudan); metin ve metadata 9/9 PDF'te PyPDFLoader ile aynı
  - Bulgu: Google SDK'sı 3.x istekleri `httpx2` ile yapıyor; `classify_llm_error` yalnızca `httpx` hatalarını tanıdığı için timeout'lar 500 olacak, circuit breaker açılmayacaktı. İkisi de tanınıyor, test eklendi; gerçek çağrıyla doğrulandı. `google-genai` ve `httpx2` artık `requirements.txt`'te sabit
  - Not: langchain-google-genai, gemini-2.5-flash için `temperature`'ı göndermiyor (model sabit örnekleme kullanıyor; uyarı logu). `LLM_TEMPERATURE` bu modelde etkisiz
- ✅ `dependabot.yml`: langchain grubu (`langchain*`, `google-genai`, `httpx2`), @types/node ve TypeScript major'ları yok sayılıyor, Python imajında yalnızca patch. CI: `push: main` (merge sonrası birleşik hâl) ve frontend `npm run build`
- ✅ Grafana 13.3.2: yerelde monitoring profiliyle denendi (dashboard, Prometheus hedefi up)
- ✅ Açık PR'lar: Grafana 13.3.2 (yerelde dene), ESLint 10 (CI'ya bak), TypeScript 7 ve Python 3.15 imajı (kapat), üç langchain PR'ı (bu güncelleme merge edilince kapat)

**Faz 0b: Log temizliği**
- ✅ Upload logunda tam yol yerine yalnızca dosya adı (`main.py`, test: `test_upload_logs_name_not_full_path`)

**Faz 1: Structured logging (§7)**
- ✅ JSON log formatı (`LOG_FORMAT=text|json`, varsayılan text; Docker'da JSON Faz 2'nin prod compose'unda açılacak)
- ✅ Request ID middleware ve `X-Request-ID` header'ı (500'de de; istek sonu özet satırı)
- ✅ uvicorn loglarını aynı formata bağlama (uvicorn'un erişim satırı da kalıyor, kullanıcı kararı)

**Faz 2: Health ve Docker (§10, §11, §17; notes.md #25)**
- ✅ Yedek: `Desktop\Enterprise_AI_yedek_2026-11-13\` (DB, PDF'ler, `usage.db`; MD5 ile doğrulandı)
- ✅ Önce ölçüm (§17): asıl sebep WSL2 belleği (2 GB → 3 GB yapıldı); ölçüm aracı `scripts/time_retrieval.py`
- ✅ `/health/live` ve `/health/ready` endpoint'leri (oturumsuz, yalnızca durum; ready DB'den tek id okur, Gemini'ye gitmez; başarılı kontroller loglanmaz)
- ✅ Docker dev/prod ayrımı (`--reload` ve `.:/app` yalnızca `docker-compose.override.yml`'de; taban: kod imajda, veri klasörleri `.env`'deki yollarla bağlı, `LOG_FORMAT=json`). `usage.db` şimdilik tek dosya olarak bağlı; root olmayan kullanıcıya geçişte (aşağıda) `data/` klasörü kararı
- ✅ Docker healthcheck (`Dockerfile` HEALTHCHECK: 30 sn aralık, 120 sn açılış payı, 3 deneme; imaj yeniden derlenince geçerli)
- ✅ Graceful shutdown: `stop_grace_period: 120s` (compose) + `--timeout-graceful-shutdown 110` (Dockerfile ve dev override). Docker varsayılanı 10 sn'ydi; uzun soru/upload zorla kesiliyor ve kesilen upload'da geri alma çalışamıyordu
- ✅ Sahipsiz parçaları temizleme: 120 sn'yi aşan bir upload sırasında kapatılırsa veya süreç zorla öldürülürse (bellek bitmesi, elektrik) geri alma çalışmaz; DB'de yarım parçalar kalır, dosya listede normal görünür
  - ✅ Parça 1: her parçada `chunk_total` (PDF'in toplam parça sayısı; yalnızca yeni yüklemelerde)
  - ✅ Parça 2: upload'da `document_status`; yarım kalmış PDF 409 almaz, parçaları silinip baştan yüklenir. Gerçek denemeyle doğrulandı (2026-11-16: `docker kill` → 32/48 parça kaldı → yeniden yükleme → 48/48)
  - ✅ Parça 3: açılışta `check_documents`; yarım kalmış yükleme otomatik geri alınır (parçalar + dosya; dosya yalnızca adı ve içeriği tutarsa), diğer tutarsızlıklar yalnızca WARNING. Kontrol hata verirse uygulama yine açılır. Tek uygulama kopyası varsayılıyor (Faz 11)
  - ❌ Parça 4: elle çalıştırılan script (rapor, `--deep` ile eski kayıtları yeniden parçalayıp sayma, onaylı silme); Parça 3'ten sonra gerekip gerekmediğine bakılacak(şu anlık yazmıyoruz)
- ✅ Container'da root olmayan kullanıcı (`appuser`, uid 1000; kod root'a ait, yalnızca okunur). `usage.db` → `data/usage.db` (klasör bağlanıyor; varsayılan yol da bu). Production'da `hf_cache` salt okunur (`:ro`), geliştirmede yazılabilir. Eski volume için bir kerelik `chown 1000` (docs/configuration.md)
- ✅ `version` alanı silindi; sabit `dns` (8.8.8.8) kaldırıldı: Docker'ın kendi DNS'iyle Gemini cevap verdi (2026-11-14). Sabit DNS, Google DNS'ini engelleyen bir sunucuda Gemini'yi tamamen keserdi
- ✅ `.dockerignore`: `tests/`, `docs/`, `.github/`, notlar, `requirements-dev.txt`, `ruff.toml` imaja girmiyor; `eval/`'den yalnızca `golden_set.jsonl` (time_retrieval production container'ında soruları oradan okuyor). Eski `usage.db` satırı silindi (`.gitignore`'dan da)
- ✅ Compose bellek sınırı 2500M: ölçülen en yüksek 1.88 GB (soru + 34 sayfalık PDF yükleme), boşta 1.22 GB. Eski 3000M, 2.84 GB'lık VM'den büyük olduğu için işe yaramıyordu
- ✅ Saat dilimi (TZ) eklenmedi, gerek yok: token sayacı Türkiye saatini kendi hesaplıyor (`services/usage.py`), production JSON logları bilerek UTC. Yalnızca geliştirmedeki düz metin logların saati UTC görünüyor
- ✅ Sonra tekrar ölçüm (`--reload` kalkınca reranker); CPU: `OMP_NUM_THREADS=1` (Faz L yük testi); `cpus` sunucunun çekirdek sayısına göre, OMP artık cpus'a bağlı değil. DB'yi volume'a taşımaya gerek yok (§17). 
  ❌ 4e testinde (production, 2026-11-14) görülen iki yavaşlık da burada incelenecek:
  -Arama 4.7–6.1 sn (3 GB'a geçince dev modda 0.4–0.6 sn ölçülmüştü; swap yalnızca 60 MB, sebep bellek gibi görünmüyor)
  
  - 34 sayfa / 159 parçalık PDF yüklemesi 302 sn. Kapatma bekleme süresi (120 sn) bu hızda büyük PDF'lere yetmiyor: yükleme sırasında kapatılırsa geri alma çalışmaz, sahipsiz parçalar kalabilir. Süre kararı ölçümden sonra tekrar ele alınacak.

  BULGU:
  Arama docker ve dockersız çalıştırıldı. Dockersız hızlı çalışıyor. Docker kullanınca ard arda sorularda hızlı ama 1-2 dk beklenince hız 4-5 snye düşüyor. Nedeni windows köprüsü mü diye bakılması için db linux tarafına volume olarak verildi. Ama sonuç değişmedi. Neden windows köprüsü değilmiş.
  AÇIK MADDELERE SUNUCUDA BAKILACAK.

**Faz L: Sahte LLM modu ve yük testi (§16)**
- ✅  `LLM_MODE=fake`: Gemini yerine gecikmeli sahte cevap, isteğe bağlı sahte hata
- ✅  Sahte modda token'lar gerçek kullanım sınırını tüketmesin
- ✅  Sahte mod açıkken açılışta WARNING; varsayılan her zaman `gemini`
- ✅ Yük testi scripti (`scripts/load_test.py`): kapalı döngü (`--concurrency N` = aynı anda N kişi, saniyede N istek değil), golden + negatif sorular oranında ve her koşuda aynı (`--limit`), yalnızca `/health/ready` `llm_mode: fake` derse çalışır, sonuçlar `scripts/stress-results/` (gitignore'da)
  - İlk deneme (2026-11-20, production Docker, 2 çekirdek, 20 soru, hata yok):

    | Kişi | Toplam süre | Saniyede istek | Soru süresi p50 / p95 |
    |------|-------------|----------------|-----------------------|
    | 1    | 144.5 sn    | 0.138          | 7.3 / 9.9 sn          |
    | 2    | 100.2 sn    | 0.200          | 10.8 / 13.1 sn        |

  - Yorum: 2 kişide toplam süre kısaldı ama her soru uzadı. Sahte LLM'in 3 sn beklemesi CPU kullanmıyor; bir soru beklerken diğeri reranker çalıştırıyor. Saf CPU işi olan `no_result` sorular 4.3–4.9 → 6.7–7.0 sn: iki reranker iki çekirdeği paylaşıyor (`OMP_NUM_THREADS=2`, tek reranker zaten iki çekirdeği kullanıyor). CPU tavanı ≈ 1 / 4.3 sn ≈ saniyede 0.23 istek; 2 kişide neredeyse doldu. Beklenti: 4–8 kişide saniyedeki istek ~0.2'de sabit, bekleme kişi sayısıyla büyür (4 kişi ~20 sn, 8 kişi ~40 sn)
  - Değerlendirme: tek / birkaç kullanıcı için kabul edilebilir; donanım eksikliği değil. Darboğaz reranker'ın CPU süresi ve bilerek konan `cpus: 2`. Önce ucuz yollar (OMP ayarı, Faz R reranker hızı), sonra donanım (hedef sunucu 4 vCPU)
  - Notlar: ilk soru soğuk başlangıç (q01 20.9 sn); negatif n29 ve n50 reranker barajını geçti ve sahte LLM cevap verdi (gerçek Gemini büyük ihtimalle `BILGI_YOK` derdi, sahte modun sınırı)
- ✅ Tam koşu (2026-11-20, 135 soru × 4 düzey, 540 isteğin hepsi 200, en yüksek RAM 1.92 GB / 2.5 GB sınır; `scripts/stress-results/load-20261120-220350.json`):

    | Kişi | Toplam süre | Saniyede istek | Soru süresi p50 / p95 |
    |-------|------------|----------------|-----------------------|
    | 1     | 765 sn     | 0.176          |    6.6 / 7.6 sn       |
    | 2     | 616 sn     | 0.219          |    9.6 / 13.3 sn      |
    | 4     | 994 sn     | 0.136          |   30.7 / 40.7 sn      |
    | 8     | 922 sn     | 0.146          |   58.3 / 69.4 sn      |

  - Bulgu: beklentinin aksine 4 kişide kapasite sabit kalmadı, ~%40 düştü (1 kişiden bile düşük). Barajda elenen ve yalnızca arama yapan sorular bile yavaşladı (1 sn altı: 1–2 kişide 11 soru, 4 kişide 1, 8 kişide 0)
  - Sebep (muhtemel): iş parçacığı fazlalığı. Her istek torch'a 2 iş parçacığı açtırıyor (`OMP_NUM_THREADS=2`); 4 kişide 8, 8 kişide 16 iş parçacığı 2 çekirdekte yarışıyor, CPU'nun bir kısmı geçişlere gidiyor
  - Sonuç: 1–2 kullanıcı için sorun yok; 4+ eşzamanlı kullanıcıda yarım dakika–1 dakika bekleme. Daha çok çekirdek tavanı yükseltir ama çöküşü çözmez; asıl sorun eşzamanlı CPU işinin sınırsız olması. RAM sorun değil
- ✅ `OMP_NUM_THREADS=1` ile aynı test (2026-11-22, `--concurrency 1 2 4 --container meb_rag_backend`, 135 soru × 3 düzey, 405 isteğin hepsi 200; `scripts/stress-results/load-20261122-185931.json`). Karşılaştırma OMP=2 tam koşusuyla (CPU sayaçları OMP=2'de yalnızca 4 kişi / 40 soruluk kısa koşuda var: `load-20261122-181744.json`):

    | Kişi | Saniyede istek OMP=2 → **OMP=1** | Soru süresi p50/p95 OMP=2 → **OMP=1** | Ort. çekirdek (OMP=1) | Frenlenen dönem(OMP=1) | 
    |------|----------------------------------|---------------------------------------|-----------------------|------------------------|
    | 1    |       0.176 → **0.136**          |   6.6 / 7.6 → **8.3 / 9.7 sn**        |      0.73             |       %0.2             |
    | 2    |       0.219 → **0.253**          |   9.6 / 13.3 → **9.0 / 10.1 sn**      |      1.47             |        %15             |
    | 4    |       0.136 → **0.274**          |   30.7 / 40.7 → **15.6 / 19.7 sn**    |      1.97             |        %93             |

    |Soru başına CPU-sn OMP=2 → **OMP=1** |  
    |-------------------------------------|
    |            – → **5.4**              |
    |            – → **5.8**              | 
    |            14.5 → **7.2**           |

  - Bulgu: 4 kişide çöküş gitti; kapasite 2 katına çıktı, bekleme yarıya indi ve kişi arttıkça kapasite artmaya devam ediyor. Tek kişide ~2 sn yavaş (tek istek artık 1 çekirdek kullanıyor)
  - Sebep doğrulandı: OMP=2'de soru başına CPU maliyeti 2 katıydı (14.5 → 7.2 CPU-sn); fark iş parçacıklarının birbirini beklerken boşa dönmesi ve geçişler. 4 kişide frenleme hâlâ %93: talep 2 çekirdeği aşınca normal, CPU artık boşa gitmiyor
  - Sonuç: `OMP_NUM_THREADS=1` kalmalı (compose / `.env.example` varsayılanı 2 → 1 yapıldı). Süreler sahte LLM'in 3 sn beklemesini içeriyor


**Faz 3: Sentry backend (§6)**
- ❌ Sentry kurulumu ve hassas veri temizleyici (scrubber)
- ❌ Beklenen / beklenmeyen hata ayrımı

**Faz 4: Metrikler (§8)**
- ✅ `/metrics` (Prometheus, `prometheus-client` 0.26.0, `core/metrics.py`; 2026-11-27). Ayrıntılar `docs/development.md#metrics`, test `tests/test_metrics.py`
  - Ayrı port: `METRICS_PORT` (boşsa kapalı; testler ve yerel çalıştırma port açmaz). Docker'da `docker-compose.yml` 9100 veriyor ama yayınlamıyor (auth yok; yalnızca aynı ağdaki Prometheus, Faz 6). Geliştirmede override `127.0.0.1:9100`. Port doluysa uygulama başlamaz
  - 7 metrik + kütüphanenin `process_*`'ı: `http_requests_total`, `http_request_duration_seconds`, `rag_stage_duration_seconds` (search/rerank/llm), `rag_no_result_total` (e5_threshold, rerank_threshold, bilgi_yok, empty_answer, empty_db, unexpected_empty), `llm_errors_total`, `llm_tokens_total` (yalnızca Gemini modunda), `rag_llm_mode`
  - Başarılı sağlık kontrolleri sayılmıyor (logdaki kuralın aynısı, `is_quiet_health_check`); hatalılar sayılıyor
  - `route` adres şablonu (`/documents/{name}`); eşleşmeyen (404, CORS ön kontrolü) `unmatched`. Soru, dosya adı, kullanıcı, IP, request ID etiket olmaz
  - Kovalar: HTTP 0.05–900 sn (yükleme dakikalar sürüyor), aşamalar 0.05–90 sn. `_created` satırları kapalı
  - Değerler log ile aynı yerden (`timings`, log satırlarının yanında); metrik logu okumuyor
  - Bilerek dışarıda: ingestion metrikleri (süre zaten `/upload-pdf/` route'unda), yarım cevap (`finish_reason` ≠ STOP) sayacı (gerekirse sonra)
  - ⚠️ Tek uvicorn worker varsayımı: birden fazla worker'a geçilirse kütüphanenin multiprocess modu gerekir (her worker 9100'ü açmaya çalışır)
  - ✅  Docker'da elle kontrol: `docker compose up --build` → `http://localhost:9100/metrics`

**Faz 5: Circuit breaker (§10)**
- ✅ Gemini circuit breaker (`services/circuit_breaker.py`; 2026-11-30). Ayrıntılar `docs/development.md#circuit-breaker`, test `tests/test_circuit_breaker.py`
  - Sayılan hatalar yalnızca geçici olanlar: `timeout`, `connection`, `server`, `quota`. Sınıflandırılamayan (500) sayılmaz; BILGI_YOK ve boş cevap başarı sayılır
  - Art arda 3 hatada açılır (§10'daki 5 yerine: trafik düşük), 40 sn açık kalır (kota dahil tek süre); sonra yarı açıkta tek deneme. Ayarlar kodda (`circuit_failure_threshold`, `circuit_open_seconds`), `.env.example`'da yok
  - Kontrol arama ve rerank'ten önce (CPU boşa harcanmasın); bu yüzden devre açıkken cevabı DB'de olmayan sorular da 503 alır
  - Deneme Gemini'ye ulaşmadan biterse (eşik, boş DB, beklenmeyen hata) hak bırakılır (`finally`); yoksa devre yarı açıkta kilitli kalırdı
  - Cevap: 503 (timeout'ta da, bu istekte beklenmedi), mevcut sabit mesajlar (kota veya "yanıt vermiyor"), `Retry-After` (kalan süre; deneme sürerken 10). Frontend değişmedi
  - Readiness'e bağlanmadı (§10'dan farklı): `/health/ready` yalnızca `llm_circuit` alanını gösteriyor, 200 kalıyor; Gemini sorunu container'ı yeniden başlatmakla düzelmez (autoheal gereksiz restart yapardı)
  - Metrikler: `llm_circuit_state`, `llm_circuit_opens_total{kind}`, `llm_circuit_rejected_total`. Log: açılınca WARNING, deneme/kapanma/ret INFO
  - ⚠️ Durum işlem belleğinde, tek uvicorn worker varsayımı (Faz 4 ile aynı)
  - ✅ Docker'da elle kontrol: `.env`'de `LLM_MODE=fake`, `FAKE_LLM_ERROR_RATE=1` → 3 soru → 4. soru anında 503; `/health/ready` ve `/metrics`'te `llm_circuit_*`

**Faz 6: Grafana (§8)**
- ✅ 6a: Prometheus + Grafana compose profili ve dashboard (2026-11-30). Ayrıntılar `docs/configuration.md#monitoring`, `docs/development.md#monitoring-prometheus--grafana`
  - `profiles: ["monitoring"]`: düz `docker compose up` yalnızca backend'i açar; `--profile monitoring up/down`
  - Prometheus `v3.13.5` (LTS), scrape 15 sn, saklama 15 gün (§8'deki 3 gün yerine; disk ihtiyacı küçük), `prometheus_data` volume, 256 MB. Port yalnızca geliştirmede `127.0.0.1:9090`
  - Grafana `13.3.1`, `127.0.0.1:3001` (3000 frontend'de), 192 MB, `grafana_data` volume. `GRAFANA_ADMIN_PASSWORD` boşsa yalnızca Grafana başlamaz (entrypoint kontrolü; Compose'un `${VAR:?}`'i profil kapalıyken de backend'i durdururdu). Parola yalnızca ilk açılışta okunur. Anonim erişim, kayıt, kullanım istatistiği ve güncelleme kontrolü kapalı
  - Provisioning: data source (`uid: prometheus`, `access: proxy`) ve dashboard dosyadan; `allowUiUpdates: false` (kalıcı değişiklik JSON'u dışa aktarıp repoya koyarak)
  - Dashboard "RAG Backend" (`/d/rag-backend`): durum (up, devre, LLM modu, 5xx), trafik (route/status), süre (`/query/` p50/p95, aşamalara göre p95), RAG kalitesi (no_result sebepleri, LLM hataları + reddedilen, token), kaynak (bellek/CPU, container sınırlarıyla). Düşük trafik için sayaçlarda `increase`
  - Doğrulama: `docker compose config` (profilli/profilsiz), `promtool check config` SUCCESS, JSON geçerli; elle kontrol (2026-11-30): üç container açıldı, Grafana girişi ve dashboard çalıştı
  - Bilerek dışarıda: node-exporter/cAdvisor (process metrikleri yeterli), Prometheus'un kendini izlemesi
  - ✅ İmajlar Dependabot'ta (2026-12-01): `docker-compose` girdisi, aylık. Prometheus'a yalnızca patch (LTS korunur). CI compose'u çalıştırmadığı için bu PR'lar merge'den önce yerelde denenir
  - ⚠️ Gerçek RAM kullanımı (`docker stats`) henüz ölçülmedi; 192 MB Grafana'ya dar gelirse 256 MB
- ⏸️ 6b: Ertelendi (2026-12-01): yerelde container'lar yalnızca bakarken açık, alarmın uyaracağı bir sürekli sistem yok. Faz B'de (bulut) yeniden değerlendirilecek. Alarmlar (Grafana alerting) ve bildirim kanalı (e-posta/Telegram); önce birkaç gün dashboard'a bakıp normal değerler öğrenilecek. Adaylar: `up == 0`, devre 5 dk'dan uzun açık, `unexpected_empty` arttı, 5xx oranı (en az N istek şartıyla)

**Faz 7: Tracing (§9)**
- ❌ OpenTelemetry + Jaeger

**Faz 8: Frontend dayanıklılığı**
- ✅ `X-Request-ID` gönderme ve hata mesajında gösterme konsolda
- ✅ Fetch timeout (AbortController)-- yüklemede yok
- ✅ `error.tsx` hata sayfası
- ✅ Beklenen hatalar (503, 504, 429) `console.error` yerine `console.warn` veya hiç; yalnızca beklenmeyenler `console.error` (dev modda Next.js hata rozeti/penceresi gürültüsü, `Workspace.tsx:253`)
- ✅ Yüklemede de aynı ayrım (`Workspace.tsx:217`): beklenen hatalar (400 geçersiz ad/içerik, 409 zaten var, 413 boyut, 422 okunamayan PDF) bugün düz `Error` olarak fırlatılıyor (`services/api.ts:133`), gerçek hatalarla aynı yoldan `console.error`'a düşüp dev modda kırmızı hata penceresini açıyor (2026-11-16, 409 ile görüldü). Toast'taki Türkçe mesaj doğru; yalnızca konsol seviyesi değişmeli (ör. HTTP koduyla ayrı bir hata sınıfı)
- ✅ Ağ hatası mesajı: backend'e hiç ulaşılamazsa (çökme, kapalı, bağlantı koptu) `fetch` `TypeError: Failed to fetch` fırlatıyor ve bu İngilizce mesaj olduğu gibi toast'a basılıyor (`Workspace.tsx:216`; 2026-11-16, yükleme sırasında `docker kill` ile görüldü). Türkçe mesaj: "Sunucuya ulaşılamadı, lütfen tekrar deneyin." Bütün istekler için `services/api.ts` `request` içinde tek yerde
- ✅ Her cevabı konsola yazan `console.log("LLM frontende yanıtını döndü.", result)` satırını kaldırma (`Workspace.tsx:240`)
- ✅ Yükleme sonrası `console.log("PDF yüklendi ve frontende yanıtını döndü.")` satırı da kaldırılabilir (`Workspace.tsx:198`)
- ✅ PDF önbelleği: `/static-pdfs/{name}` cevabına `Cache-Control: private, no-store` (`main.py` `read_pdf`) + test. Planlanan `no-cache` değil: Starlette `FileResponse` 304 dönmediği için `no-cache` her seferinde tam indirme demekti, kazancı yoktu

**Faz 9: Sentry frontend**
- ❌ `@sentry/nextjs` (opsiyonel)

**Faz 10: Frontend container'ı**
- ❌ Next.js standalone container'ı compose'a

**Faz B: Bulut hazırlığı (§15)**
- ❌ Caddy ile HTTPS
- ❌ Rate limit
- ❌ Sunucu firewall'u (yalnızca 22, 80, 443)
- ❌ Proxy header'ları (doğru istemci IP'si)
- ❌ Prod CORS ve `ALLOW_DELETE`
- ❌ Bozulunca kendini toparlama: Docker Compose `unhealthy` container'ı yeniden başlatmıyor (healthcheck yalnızca etiket). Sunucuda autoheal (küçük ek container, `unhealthy` olanı yeniden başlatır) ve çökmeye karşı `restart: unless-stopped`. Yerelde bilerek eklenmedi (kullanıcı kararı, 2026-11-13). Haber verme Faz 3 (Sentry) / Faz 6 (Grafana alarmı)

**Faz B2: Deploy (§15)**
- ❌ İmajı GHCR'a push eden workflow
- ❌ Sunucu kurulumu
- ❌ Veriyi sunucuya kopyalama
- ❌ Sunucuda veri klasörlerinin (DB, `uploaded_pdfs/`, `data/`) sahibini uid 1000 (`appuser`) yapmak; Linux'ta Windows'taki gibi gevşek izin yok, yoksa uygulama yazamaz
- ❌ Yedekleme

**Faz R: Retrieval kalitesi (notes.md #13)**
- ✅ pypdf 6.21.4 → 7.2.0 (2026-12-06): metin yalnızca boşluk kaybediyor; 7.2.0 ile kurulan DB parça sınırları kaydığı için 79 → 77/80. Paket yükseltildi, DB korundu. Madde bazlı bölme yeniden denenmeyecek (Deneme A'da page'i geçmemişti). Ayrıntılar `eval/README.md`
- ✅ Taban (2026-12-07, uygulama DB'si, 10 PDF, 1.042 parça): kanıt Gemini'ye **77/80**, MRR 0.908, yakın negatif **10/44**, kapsam dışı **0/11**, rerank 3.1 sn/soru (`eval/results/*_2026-12-07_base_10pdf.json`). Eski sonuçlar `eval/old-results/`
  - Kaçırılan 3 sorunun (q23, q54, q74) doğru parçası vektör aramasında 11., 12. ve 14. sırada: reranker'a giden 10 adayın hemen dışında. Plan: reranker'ı hızlandırıp kazanılan süreyle aday sayısını artırmak (R2 → R3)
- Kural: her adım ayrı branch; eval (`evaluate_evidence.py --rerank-model ... --k 10` + `evaluate_negative.py`) `eval/results/`'a yazılır ve tabanla karşılaştırılır, özet `eval/README.md`'ye; kötüleşen değişiklik merge edilmez
- ✅ R1: sentence-transformers 5.6 → 6.3 (2026-12-07). Embedding ve rerank skorları bit bit aynı; eval soru bazında tabanla birebir aynı (77/80, 10/44, 0/11), rerank 2.95 sn; 456 test geçti (`eval/results/*_2026-12-07_st6.json`)
- ◐ R2: Reranker hızı (branch `faz-r/r2-reranker-speed`). Ölçüm aracı `scripts/bench_reranker.py`: 135 sorunun e5 adayları bir kez DB'den çekilir (`eval/results/rerank_candidates_2026-12-07.json`), her seçenek aynı girdiyle, soru tek tek, 1 çekirdekte (Docker/production koşulu) ölçülür; skorlar ve sonuç tabanla karşılaştırılır (`--reference`)
  - ✅ Taban (2026-12-07, PyTorch): 1 çekirdekte soru başına 4.38 sn (p95 5.4), 4 çekirdekte 2.64 sn. Soru+parça ortanca 267 token, en uzun 349 (hiçbiri 384'ü geçmiyor: 384 sınırı bir şey kazandırmaz). 256 sınırı çiftlerin %66'sını ve q32, q42'nin kanıtını keser; kanıtlar en geç 269. token'da bitiyor. Eşik payı dar: q16 kanıtı −1.78, n48 (negatif) −2.11 (eşik −2.0)
  - ➖ ONNX fp32 (2026-12-09, `scripts/onnx_reranker.py`; optimum transformers 5 ile çakıştığı için torch.onnx.export + onnxruntime): skorlar PyTorch'la aynı (fark ≤ 0.000013) ama **%8 daha yavaş**. Kullanılmayacak. (Ölçüm sırasında Ollama açıldı; yalnızca n01 etkilendi, 31 sn, 3 ölçümün ortancası diğerlerini korudu)
  - ⏸️ ONNX int8 (2026-12-09): yalnızca **%9 hızlı** (4.4 → ~4.0 sn). Skorlar çok kayıyor (ort 0.95, en çok 5.0; q16 −1.78 → −3.15, n48 −2.11 → −1.75) ama sonuç kötüleşmiyor: −2.0 eşiğinde 77/80, yakın negatif 10 → 7/44, kapsam dışı 0/11; eşik taraması −1.75'e kadar aynı. Ölçülemeyen: 80 sorunun 31'inde Gemini'ye giden 3 parçanın kümesi değişiyor (kanıt yine içinde; etkisi Deneme C ile görülür). Karar: reddedilmedi, **ertelendi** (kullanıcıyla, 2026-12-09); 0.4 sn için maliyet yüksek (118 MB model dosyası, yeni çalıştırma kodu, `onnx` paketi, Docker'a dağıtım, eşik ve cevap doğrulaması). Diğer seçeneklerle birlikte toplam kazanç anlamlı olursa yeniden değerlendirilir
  - ❌ Gruplamayı kaldırmak (`batch_size=1`): 10 parça en uzununa kadar dolguyla işleniyor; skorları değiştirmez
  - ❌ Metin sınırı 320: hiçbir kanıtı kesmez, yalnızca en uzun parçaların sonunu kırpar; skor kayması bench ile ölçülür
  - ❌ (Gerekirse) daha küçük model (ör. 6 katmanlı mMiniLM): tam eval + eşiklerin yeniden ayarı gerekir
  - Not: Hedef (~3 sn → ~1 sn) bu seçeneklerle gerçekçi değil; beklenti ~%20–30. R3'te 15 aday ~6.5 sn demek; R3'ün süre maliyeti ölçümlerden sonra ayrıca karar
- ❌ R3: Aday sayısı 10 → 15/20 (R2'de kazanılan süreyle). Ölçüt: q23, q54, q74 geri gelir (hedef 80/80), yakın negatif 10/44'ü geçmez
- ❌ R4: Hibrit arama (anahtar kelime + vektör); yalnızca R3 yetmezse
- ❌ R5 (isteğe bağlı): Soruda adı geçen dokümana öncelik. Genel ifadeli sorularda kaynaklar farklı yönetmeliklerdeki benzer kalıp maddelerden gelebiliyor (2026-11-16 örneği); doküman adı eşleşirse öncelik/filtre. Yanlış eşleşme doğru cevabı dışarıda bırakabilir, eval ile
- ❌ R6: Deneme C, Gemini cevap kalitesi (ayarlar oturduktan sonra, kota uygunken)
- ❌ R7: 👍/👎 geri bildirim: frontend'de her cevaba 👍/👎; backend endpoint + `rag_feedback_total{vote}` metriği (Grafana paneli). Soru, cevap ya da kullanıcı metrik etiketi olmaz; gerekirse yalnızca request ID loglanır. Retrieval'dan bağımsız, istenen zaman
- ➖ Eval regresyon kuralı yazılmayacak (2026-12-07, kullanıcı kararı); yukarıdaki kural notlarda yeterli

**Faz S: Streaming (notes.md #43)**
- ❌ Cevabın parça parça gelmesi (ayrı endpoint, mevcut `/query` bozulmadan)

**Faz 11: Öğrenme denemesi (opsiyonel)**
- ❌ Chroma server mode + ayrı ingestion worker (DB kopyasında)
- ❌ Birden fazla uygulama kopyasına geçerken: açılıştaki yarım yükleme temizliği (`check_documents`) devam eden yüklemeyi yarım sanıp siler. Yükleme durum kaydı + kalp atışı (yalnızca uzun süredir sinyal gelmeyenler temizlenir) veya temizliği tek ingestion işçisine vermek. Kullanıcıya özel dokümanlarda silme hash'e göre olduğu için kullanıcı bilgisi de gerekir; frontend'de yükleme durumu (yükleniyor / başarısız)
- ⚠️ Ön koşul: chromadb'nin sunucu modu açıkları (pre-auth code injection, code injection, RBAC/tenant yetki açıkları; GitHub Dependabot uyarıları 2026-11-12'de "embedded kullanılıyor" gerekçesiyle dismiss edildi) düzeltilmiş bir sürüm çıkmadan bu faz yapılmaz. Sunucu modunda bu açıklar doğrudan geçerli olur

**Verilecek kararlar**
- ❌ Sentry için SaaS ücretsiz plan mı? (Self-hosted ~4 GB+ RAM istiyor, önerilmez)
- ❌ OpenTelemetry opsiyonel mi (`requirements-otel.txt`), ana `requirements.txt`'e mi?
- ❌ Bulut sağlayıcı ve bölge (KVKK için AB bölgesi), makine boyutu (4 vCPU / 8 GB)
- ❌ Frontend nerede: aynı VPS'te container mı, Vercel gibi statik host mu?
- ❌ Domain (Caddy ile HTTPS için gerekli)



## Özet (TL;DR)

- **Mikroservise bölmeyi önermiyorum.** Proje temiz katmanlı bir *modüler monolit*. Ingestion ve query aynı embedding modelini (e5-base, ~1.1 GB RAM) ve aynı gömülü (embedded) Chroma'yı kullanıyor. Bölmek, modeli iki kez yüklemek (+1.1–1.6 GB) ve Chroma'yı ayrı bir sunucu container'ına taşımak demek. 3 GB'lık container sınırında bu kaldırılamaz, karşılığında da gerçek bir kazanç yok.
- **Asıl değer gözlemlenebilirlikte (observability):** request ID'li JSON loglar → Sentry (backend) → `/metrics` (Prometheus) → health/readiness → Gemini için circuit breaker → OpenTelemetry (opsiyonel).
- **Ek RAM (önerilen yol):** backend'e +~50–80 MB. Monitoring stack'i (Prometheus + Grafana + Jaeger) ancak `profiles` ile istenince açılıyor ve ~350–500 MB ekliyor.
- **Bulut:** Hedef, container'ları bir **VPS'te Docker Compose** ile çalıştırmak (§15). İnternete açılmadan önce Faz B tamamlanmalı.

---

## 1. Mevcut mimari ve istek akışı

```
Next.js (host'ta, compose'da değil) ──fetch──► FastAPI (tek container, tek uvicorn worker)
                                                ├─ main.py           endpoint'ler, validation, UPLOAD_LOCK, hata eşleme
                                                ├─ core/settings.py  pydantic-settings (.env)
                                                ├─ core/config.py    lru_cache'li singleton: LLM, e5, reranker, Chroma
                                                ├─ services/ingestion.py + chunking.py
                                                ├─ services/query.py retrieval + rerank + prompt + Gemini
                                                └─ services/usage.py SQLite token sayacı (usage.db)
                                               Disk: chroma_db_normalization/ (embedded PersistentClient), uploaded_pdfs/, usage.db
                                               Dış: Gemini API (HTTPS, google-genai → httpx)
```

**Query:** `POST /query/` (sync `def`, threadpool'da) → `get_status()` limit kontrolü → `search_in_db` (e5 query embedding + Chroma HNSW, k=10) → e5 eşiği 0.72 → reranker (mMiniLM, eşik −2.0) → ilk 3 parça → `<belge>` prompt → Gemini (20 sn × 2 deneme, retry kütüphanede) → BILGI_YOK / boş / yarım cevap ayrımı → `record_usage` → `QueryResponse`.

**Upload:** `POST /upload-pdf/` → ad, boyut ve `%PDF-` kontrolü → md5 hash → `UPLOAD_LOCK` → duplikasyon kontrolü (409) → diske yazma → `process_pdf` threadpool'da (PyPDF → normalize → split → 32'lik batch'lerle `add_documents`; ID = `h_{hash}_p{page}_c{idx}`, deterministik). Hata olursa o PDF'in chunk'ları geri alınır ve dosya silinir.

**Diğer:** `/auth/login`, `/auth/logout`, `/auth/me`; `GET /documents/`, `/usage/`, `/features/`, `DELETE /documents/{name}` (aynı kilitle), `GET /static-pdfs/{name}` (auth'lu), `GET /` (sabit cevap; bağımlılıkları kontrol etmiyor). `/`, login ve logout dışındaki her endpoint oturum ister.

**Hata modeli (iyi durumda):** kullanıcı hataları 4xx; Gemini'nin geçici hataları `LLMUnavailableError` → 503/504; beklenmeyen hatalar genel 500 dönüyor, stack trace kullanıcıya gitmiyor. Başlangıçta key, DB ve modeller yüklenip warm-up yapılıyor (fail-fast).

## 2. Monolit mi, modüler mi?

**Modüler monolit.** Katmanlar net: HTTP (main) / config / domain servisleri / persistence. Servisler HTTP'den habersiz, test edilebilir ve exception tabanlı. Tek deployment birimi, tek process ve paylaşılan bellek içi modeller var. `main.py` henüz router'lara bölmeyi gerektirecek kadar büyük değil.

## 3–5. Mikroservis değerlendirmesi

| Aday servis | Ayrılmalı mı? | Gerekçe |
|---|---|---|
| API Gateway | **Hayır** | Tek backend var; yönlendirilecek bir şey yok. FastAPI zaten validation yapıyor. Auth gelince de aynı uygulamada middleware/dependency olur. |
| Ingestion | **Şimdilik hayır** | e5 modeli gerekli (+1.1 GB). Embedded Chroma'ya iki process'ten yazmak güvenli değil (SQLite + HNSW dosyaları) ve Chroma server container'ı gerektirir (+200–400 MB). Tek kazanç, uzun bir upload'ın query'leri CPU'da yavaşlatmaması; bu da `cpus` kotasıyla sınırlı. |
| Query (retrieval + rerank) | **Hayır** | Ingestion ile aynı modeli ve DB'yi paylaşıyor; ayrılırsa veri sahipliği belirsizleşir. |
| Generation | **Hayır** | Gemini'ye yapılan ince bir HTTP çağrısı. Ayrı servis olursa bir ağ adımı, bir serileştirme ve bir hata noktası daha ekler. Failure isolation zaten `LLMUnavailableError` ve circuit breaker ile sağlanabilir. |
| Token usage | **Hayır** | Query yolunda senkron ve 2 sorguluk bir işlem. Ayrılırsa her soruya 2 ağ çağrısı eklenir ve tutarlılık sorunu çıkar (Gemini cevap verdi, usage servisi kapalıysa ne olacak?). |

**Gereksiz karmaşıklık:** Evet, getirir. Ağ hataları, servisler arası timeout ve retry, dağıtık veri tutarlılığı (Chroma ↔ uploaded_pdfs ↔ usage.db), çoklu imaj ve CI ile her serviste ayrı model RAM'i gerekir. Bugünkü yükte (tek kullanıcı, tek makine) karşılığı yok.

**Önerilen yol:** Modüler monoliti koru, **mikroservise hazır sınırları** kod içinde netleştir (servis fonksiyonları zaten bu şekilde). Öğrenme amacıyla ileride denenebilecek tek mantıklı ayrım (opsiyonel, Faz 11):
- `chroma` (server mode) + `ingestion-worker`. Yalnızca birden fazla kullanıcı ve uzun yüklemeler gerçek bir sorun olursa, yeterli RAM varsa ve DB'nin bir kopyası üzerinde denenerek. Mevcut `chroma_db_normalization` buna dokunulmadan korunur.

## 6. Sentry entegrasyon noktaları

**Backend (`sentry-sdk[fastapi]`, tek dependency):** `main.py`'nin başında, `SENTRY_DSN` env'de tanımlıysa `sentry_sdk.init(...)` çağrılır; tanımlı değilse hiçbir şey olmaz (CI ve testler etkilenmez).
- `send_default_pii=False`, **`include_local_variables=False`**. Bu kritik: stack frame'lerindeki local'ler prompt, chunk metni ve API key içerir.
- `max_request_body_size="never"` (PDF ve soru gövdesi gönderilmez).
- `before_send` / `before_breadcrumb` scrubber: `x-goog-api-key` / `authorization` header'ları, `question`, `raw_text` alanları ve query string temizlenir.
- **Beklenen ve beklenmeyen hata ayrımı:** 4xx HTTPException'lar gönderilmez (SDK varsayılanı yalnızca 5xx). `PdfUnreadableError` ve `LLMUnavailableError` *beklenen* hatalardır, event olarak gitmez, Prometheus sayacına yazılır. Ancak circuit breaker açıldığında tek bir uyarı event'i gönderilir. Sentry'ye yalnızca `logger.exception` ile loglanan beklenmeyen 500'ler gider.
- **Çift event riski:** `except Exception: logger.exception(...); raise HTTPException(500)` deseni hem logging integration'dan hem de 500 yanıtından event üretebilir. Çözüm: `failed_request_status_codes`'tan 500 çıkarılır, event'ler logging üzerinden gelir.
- Etiketler: `service=rag-backend`, `request_id`, `route` (template, ör. `/documents/{name}`; dosya adı değil), `environment`, `release` (git SHA).
- Kapsanan hatalar: endpoint hataları (otomatik), Gemini hataları (`classify_llm_error` → None olanlar, yani geçersiz key / model adı), Chroma hataları (`get_db`, `similarity_search`), model yükleme hataları (lifespan'da exception → başlangıç hatası olarak yakalanır, init lifespan'dan önce çağrılmalı).
- `traces_sample_rate=0` (tracing'i OTel yapacak; ikisini birden açmak gereksiz).

**Frontend (`@sentry/nextjs`):** Faydalı ama ağır bir paket (build süresini ve bundle'ı büyütür). Faz 9'da, yalnızca client-side hatalar ve `apiService` fetch hataları için. Replay ve tracing kapalı. Alternatif: bağımlılık eklemeden `app/error.tsx` error boundary.

## 7. Structured logging stratejisi

- **Bağımlılıksız:** stdlib `logging` + `JsonFormatter` (`core/log_setup.py`; `logging.py` adı stdlib modülünü gölgeleyebileceği için kullanılmadı). Alanlar: `ts`, `level`, `logger`, `request_id`, `msg`, `exc` (traceback). `service` ve `event` alanları ihtiyaç olunca eklenir.
- `LOG_FORMAT=text|json` ayarı: yerelde okunabilir text kalır (bugünkü format), Docker'da json kullanılır.
- **Request ID:** küçük bir ASGI middleware gelen `X-Request-ID`'yi kabul eder (uzunluk ve karakter doğrulamasıyla) ya da `uuid4` üretir, `contextvars`'a yazar ve yanıta header olarak ekler. Bir `logging.Filter` her kayda `request_id` ekler. Starlette `run_in_threadpool` contextvars'ı thread'e kopyaladığı için sync `/query/` ve `process_pdf` loglarında da ID görünür (bu bir testle doğrulanacak).
- CORS: `expose_headers=["X-Request-ID"]`, `allow_headers`'a `X-Request-ID` eklenir. Frontend hata mesajında ID'yi gösterebilir (opsiyonel).
- uvicorn access/error logger'ları aynı formatter'a bağlanır.
- **İçerik kuralları:** chunk metni, prompt, parola ve API key loglanmaz. Soru metni INFO'da kalır (kullanıcı kararı). Upload'da tam yol yerine dosya adı (Faz 0b). Mevcut `log_timings` satırı ve "Sonuç yok" mesajları zaten temiz; bunlar `event` alanlı kayıtlara dönüşür.
- "Farklı mikroservislerden aynı ID": tek servis olduğu için ID zinciri **Frontend → Backend → (Gemini çağrısında span/log)**. İleride servis eklenirse middleware ve httpx header propagation aynen kullanılır.

## 8. Prometheus + Grafana stratejisi

**Backend (`prometheus-client`, küçük ve bağımlılıksız):** `GET /metrics`. Tek uvicorn worker olduğu için multiprocess moduna gerek yok.

> Uygulanan hâli (Faz 4, 2026-11-27): ayrı port 9100 (`start_http_server`), ingestion metrikleri yok, `llm_errors_total`'da `other` yok (sınıflandırılamayan hata zaten 500), `rag_no_result_total` sebepleri `empty_answer`, `empty_db`, `unexpected_empty` olarak ayrıldı. Güncel liste: `docs/development.md#metrics`. Aşağıdaki tablo ilk plan.

| Metrik | Tür | Etiketler |
|---|---|---|
| `http_requests_total` | Counter | method, route (template), status |
| `http_request_duration_seconds` | Histogram | method, route |
| `rag_stage_duration_seconds` | Histogram | stage = search, rerank, llm |
| `ingestion_duration_seconds` / `ingestion_chunks_total` | Histogram / Counter | result |
| `llm_tokens_total` | Counter | kind = input, thinking, output |
| `llm_errors_total` | Counter | kind = timeout, quota, server, connection, other |
| `rag_no_result_total` | Counter | reason = e5_threshold, rerank_threshold, bilgi_yok, empty |
| `process_resident_memory_bytes`, `process_cpu_seconds_total` | (otomatik) | – (Linux/Docker'da) |

- **Embedding ve Chroma süresini ayırma riski:** bugün "arama" = embedding + Chroma. Ayırmak için `embed_query` + `similarity_search_by_vector...` gerekir; ancak bu yol **farklı skor dönüşümü** kullanabilir ve 0.72 eşiğini bozabilir. İlk aşamada `search` tek metrik olarak kalır; ayrım OTel span'ında (zaman damgasıyla) yapılır ya da eval ile birebir aynı sonuç kanıtlanırsa değişir.
- Etiket kardinalitesi: route template kullanılır, dosya adı / soru / request_id etiket olmaz.
- `/metrics` dışarı açılmaz (compose iç ağı; host portu yalnızca 8000 API için kalır). Starlette'de path'e göre kısıt veya ayrı bir port (prometheus_client `start_http_server(9100)`) değerlendirilecek.
- CPU/RAM için node-exporter veya cAdvisor **eklenmez** (RAM tasarrufu); process metrikleri yeterli.

> Uygulanan hâli (Faz 6a, 2026-11-30): saklama 15 gün, Grafana 192 MB ve port 3001, alarmlar Faz 6b'ye bırakıldı. Ayrıntılar yukarıda Faz 6.

**Compose (`profiles: [monitoring]`):** `prometheus` (scrape 15 sn, retention 3 gün, mem_limit 256M) + `grafana` (mem_limit 256M, provisioned datasource ve dashboard JSON'u repoda, admin şifresi `.env`'den). Dashboard: p50/p95 API latency, route bazında hata oranı, aşama bazında latency (search / rerank / llm), Gemini hata türleri, token tüketimi / pencere, no_result nedenleri, RSS ve CPU.

## 9. OpenTelemetry stratejisi

- Paketler: `opentelemetry-sdk`, `-exporter-otlp-proto-http`, `-instrumentation-fastapi`, `-instrumentation-httpx` (Gemini çağrısı httpx üzerinden gider). **Opsiyonel** olarak ayrı `requirements-otel.txt` veya `OTEL_ENABLED` ile.
- Manuel span'lar: `rag.query` → `rag.search` (`embed` + `chroma` alt span'ları mümkünse) → `rag.rerank` → `rag.llm` (httpx span'ı altında). `ingest.parse` → `ingest.chunk` → `ingest.embed_batch`.
- Span attribute'ları **yalnızca sayısal ve meta veri:** `k`, `passed_chunks`, `top_rerank_score`, `tokens.*`, `finish_reason`, `error.kind`. Prompt, soru, chunk ve dosya içeriği yok. httpx instrumentation'da header ve body capture kapalı; URL'de key yok (google-genai key'i header'da gönderiyor, doğrulanacak).
- `trace_id` log kayıtlarına da eklenir (log ↔ trace ilişkisi). Request ID ile trace ID aynı yapılabilir veya ikisi birlikte loglanabilir.
- Frontend: browser OTel SDK ağır, **eklenmez**. Fetch'te `X-Request-ID` (ve istenirse `traceparent`) header'ı üretmek yeterli.
- Backend: `jaeger` all-in-one (`profiles: [tracing]`, bellek içi depolama, `MEMORY_MAX_TRACES` ve mem_limit 256M).
- Cevaplanacak sorular (retrieval mi, LLM mi; hangi aşama hata verdi) span süreleriyle doğrudan görülür. Not: bugünkü `log_timings` zaten bunun kaba bir halini veriyor (Docker 28 sn ve native 9 sn farkı bu şekilde netleşir).

## 10. Timeout, retry, circuit breaker

> Uygulanan hâli (Faz 5, 2026-11-30): eşik 3, süre 40 sn (kota dahil tek süre), kontrol arama/rerank'ten önce; readiness'e bağlanmadı (yalnızca `llm_circuit` bilgi alanı, 200 kalır). Ayrıntılar yukarıda Faz 5 ve `docs/development.md#circuit-breaker`. Aşağıdaki tablo ilk plan.

| Bileşen | Bugün | Öneri |
|---|---|---|
| Gemini timeout + retry | 20 sn × 2 deneme (kütüphane, backoff dahil) | Aynen kalır. **Kendi retry'ımızı eklemeyiz** (çift retry sorunu). Toplam bütçe ~40 sn; frontend'e AbortController (~60 sn) eklenebilir. |
| Gemini circuit breaker | Yok | In-process, ~40 satır, dependency yok: ardışık N=5 geçici hatada 30 sn açık kalır. Bu sürede Gemini çağrılmaz, hemen 503 döner; ardından half-open'da tek deneme. Quota (429) hatasında daha uzun açık kalabilir. Durum, metrik ve readiness'e yansır. |
| Chroma | Embedded; ağ yok | Retry anlamlı değil (hatalar disk ve SQLite lock kaynaklı). Readiness'te `collection.count()` kontrolü yapılır. Chroma hatası 503 + Sentry olur. |
| Ingestion idempotency | Deterministik ID + kilit + yarım yazmada geri alma (yapıldı) | Aynen kalır. İstemci retry'ı ID'ler deterministik olduğu için duplicate üretmez. Upload endpoint'inde otomatik retry yok, olmamalı. Geri alma hatası Faz 3'te Sentry'ye gider. |
| Health | `GET /` sabit cevap veriyor | `GET /health/live` (process ayakta) · `GET /health/ready` (modeller yüklü + Chroma count + Gemini breaker kapalı/half-open; Gemini'ye istek **atılmaz**, token harcanmaz). `/` korunur. |
| Graceful shutdown | `--reload` ile belirsiz | `--reload` kaldırılır (dev override'a taşınır); `--timeout-graceful-shutdown 30`, compose'da `stop_grace_period: 40s`. Uzun upload bitmeden kesilirse geri alma devreye girer. |

## 11. Docker Compose değişiklikleri

- `docker-compose.yml`, production'a yakın taban: `--reload` yok, `.:/app` bind mount yok. Veri mount'ları korunur: `./uploaded_pdfs`, `./chroma_db_normalization` (açık mount, **mevcut DB olduğu gibi kullanılır**), `./usage.db` (veya bir data klasörü), `hf_cache` volume'u.
- `docker-compose.override.yml` (dev): bugünkü `.:/app` + `--reload`. **`docker compose up` bugünkü gibi davranmaya devam eder** (override otomatik yüklenir), yani mevcut kullanım bozulmaz.
- `healthcheck`: `python -c "urllib.request.urlopen('http://localhost:8000/health/ready')"` (slim imajda curl yok), `start_period: 120s` (model yükleme süresi).
- `profiles`: `monitoring` (prometheus, grafana), `tracing` (jaeger). Varsayılan açılışta ek RAM harcanmaz.
- Opsiyonel `frontend` servisi (Next.js standalone build, ~150 MB RAM). `NEXT_PUBLIC_API_URL` build-time olduğu için build arg gerekir.
- Ayrıca: Dockerfile'da non-root kullanıcı (faydalı), `version:` alanının kaldırılması (deprecated), `container_name` sabit kalır.
- Kaynak limitleri (2 CPU / 3 GB) korunur. Sabit `dns` ayarı Gemini bağlantı sorunu için eklenmişti; kaldırılmadan önce gerekip gerekmediği denenecek. (Yapıldı: dns kaldırıldı, bellek 2500M; yukarıdaki Faz 2 listesi.)
- Port zaten yalnızca `127.0.0.1`'e açık.

## 12. Güvenlik ve veri gizliliği

- Soru metni INFO logda kalır (kullanıcı kararı); Sentry'ye gidip gitmeyeceğine Faz 3'te karar verilir. Upload loglarında tam yol yerine ad (Faz 0b).
- Sentry: `include_local_variables=False`, `send_default_pii=False`, body gönderilmez, scrubber + bunun için **unit test** yazılır. Server tarafında da "Data Scrubbing" açık tutulur.
- Metrik ve trace etiketlerinde içerik ve dosya adı yok; dosya adının kendisi de hassas olabilir.
- `/metrics`, Prometheus, Grafana ve Jaeger portları host'a yalnızca `127.0.0.1` ile bind edilir. Grafana admin şifresi `.env`'de tutulur, `.env.example`'da boş bırakılır.
- `SENTRY_DSN` secret sayılır (gizli değil ama kötüye kullanılabilir); `.env`'de durur, image'a girmez (`.dockerignore` zaten `.env`'i dışlıyor).
- Gelen `X-Request-ID` doğrulanır (≤64 karakter, `[A-Za-z0-9-]`); doğrulanmazsa log injection'a yol açar.
- `/health/*` ve `/metrics` auth'suz olacaksa yalnızca durum bilgisi vermeli, doküman adı veya içerik vermemeli.

## 13. RAM ve performans maliyeti (tahmini)

| Bileşen | RAM | Not |
|---|---|---|
| Mevcut backend | ~1.8–2.3 GB | e5-base ~1.1 GB, mMiniLM ~0.45 GB, torch ve Chroma |
| + JSON log, request ID | ~0 | |
| + sentry-sdk | ~15–25 MB | Ağ çağrısı arka planda; istek başına ~0 ms |
| + prometheus-client | ~5–10 MB | İstek başına mikrosaniyeler |
| + OpenTelemetry SDK | ~30–50 MB | Batch exporter; istek başına <1 ms |
| Prometheus (profil) | 100–200 MB | retention 3 gün |
| Grafana (profil) | 100–150 MB | |
| Jaeger (profil) | 50–200 MB | Bellek içi, trace limitli |
| Frontend container (opsiyonel) | ~100–150 MB | |
| **Mikroservis ayrımı (karşılaştırma için)** | **+1.3–2 GB** | 2. model kopyası + Chroma server |

## 14. Test stratejisi

Testler `unittest` ile yazılıyor (`python -m unittest discover tests`; README'de pytest denmiş olabilir, CI unittest kullanıyor). Yeni testler aynı yapıda olacak; Gemini, Chroma ve modeller mevcut testlerdeki gibi sahte (mock) olacak.

- `test_logging.py`: JSON formatter alanları; `request_id` header'ının yanıtta dönmesi; gelen geçersiz ID'nin reddedilmesi; threadpool'daki logda aynı ID'nin görünmesi; parola ve API key'in hiçbir log kaydında geçmemesi.
- `test_sentry_scrub.py`: `before_send`'in header, body ve `question` alanlarını temizlemesi; DSN yokken init yapılmaması; 4xx ve beklenen hataların gönderilmemesi.
- `test_metrics.py`: `/metrics` 200 dönüyor; bir query sonrası sayaçlar ve aşama histogramları artıyor; route etiketi template.
- `test_health.py`: live her zaman 200; ready, Chroma hatasında veya breaker açıkken 503.
- `test_circuit_breaker.py`: closed → open → half-open → closed geçişleri; açıkken Gemini mock'u çağrılmıyor ve 503 dönüyor.
- Değişmeyen davranış: mevcut testlerin hepsi geçmeli. Retrieval kodu değişirse `eval/evaluate_evidence.py` ve `evaluate_negative.py` ile sonuçların `eval/results/` ile **birebir** aynı olduğu doğrulanır.
- Docker: `docker compose build && up`, healthcheck'in `healthy` olması, `/query/` ve `/upload-pdf/` için manuel smoke test. `--profile monitoring` ile Grafana'da verinin göründüğü kontrol edilir.
- CI: yeni bağımlılıklar `requirements.txt`'e eklenir; OTel opsiyonelse ayrı tutulur ve CI'da kurulmaz (testler OTel yokken de geçmeli).

## 15. Bulutta çalıştırma (deployment)

**Platform seçimi**

| Seçenek | Karar | Neden |
|---|---|---|
| **VPS + Docker Compose** (Hetzner, DigitalOcean, Lightsail vb.) | ✅ Önerilen | Mevcut compose dosyası neredeyse aynen kullanılır. Disk kalıcı olduğu için Chroma, `uploaded_pdfs` ve `usage.db` bind mount'ları korunur. Önerilen boyut **4 vCPU / 8 GB RAM**. Kesin fiyat ve bölge, seçim yapılırken kontrol edilecek. |
| Sunucusuz container (Cloud Run, Render, Railway) | ❌ | Container diski kalıcı değil (yüklenen PDF'ler ve chunk'lar kaybolur). Her soğuk açılışta ~1.6 GB model yükleniyor. |
| Kubernetes | ❌ | Tek uygulama için gereksiz karmaşıklık ve maliyet. |

**Bulutun önceki kararlara etkisi**
- Mikroservis: değişmiyor. RAM gevşiyor ama ikinci model kopyası (+1.5 GB) hâlâ bir kazanç sağlamıyor.
- Monitoring: 8 GB'lık makinede Prometheus ve Grafana sürekli açık tutulabilir (profil yerine varsayılan servis). Jaeger yine opsiyonel kalır.
- Docker'daki `cpus: 2` / `memory: 3000M` sınırları makine boyutuna göre yeniden ayarlanır. Yerelde Docker'da yaşanan yavaşlığın (notes.md GUNCEL 9) kaynağı §17'de ölçülecek; Windows'a özgü kısmı (dosya köprüsü, WSL2) Linux sunucuda yaşanmaz.
- Sentry SaaS ve Grafana zaten buluttan erişilebilir; self-hosted Sentry için yine 4 GB+ RAM gerektiğinden önerilmiyor.

**İnternete açılınca zorunlu hale gelenler (Faz B)**
- Auth ve auth'lu `/static-pdfs/{name}` yapıldı; internete açıkken `COOKIE_SECURE=true` olmalı (HTTPS).
- **HTTPS reverse proxy:** Caddy (otomatik Let's Encrypt, küçük config, ~20–40 MB). Dışarıya yalnızca 80 ve 443 açık olur; backend'in 8000 portu ve `/metrics`, Grafana, Jaeger host'a açılmaz (Grafana gerekiyorsa SSH tüneli veya auth'lu bir alt yol üzerinden).
- **Rate limit:** IP bazlı, Caddy'de veya backend'de. Login için `LoginGuard` zaten var (5 hatalı deneme → 15 dk kilit); diğer endpoint'ler için gerekli.
- **CORS:** `CORS_ORIGINS` gerçek domain olur; `ALLOW_DELETE` auth ile birlikte yeniden değerlendirilir.
- **Firewall:** sağlayıcı firewall'unda yalnızca 22 (tercihen yalnızca kendi IP'nizden), 80 ve 443 açık; SSH'ta key ile giriş, parola kapalı.
- **Proxy arkasında doğru istemci IP'si:** uvicorn `--proxy-headers --forwarded-allow-ips` ayarı. Rate limit ve loglar için gerekli.

**Deploy süreci**
- İmaj GitHub Actions'ta derlenir → GHCR'a push edilir → sunucuda `docker compose pull && up -d` çalışır (ilk aşamada manuel ya da SSH ile, ileride workflow ile).
- Frontend: Next.js standalone container'ı (bu Faz 10'u öne çeker) veya statik host (Vercel vb.). `NEXT_PUBLIC_API_URL` build sırasında gerçek domain ile verilir.
- Secret'lar: sunucuda `.env` (izinleri 600), repoda yok. CI'da gerekiyorsa GitHub Secrets.
- İlk veri taşıma: `chroma_db_normalization/`, `uploaded_pdfs/`, `usage.db` sunucuya `rsync`/`scp` ile **kopyalanır** (yerel DB silinmez, yeniden kurulmaz). Modeller ilk açılışta `HF_HUB_OFFLINE=0` ile bir kez indirilir.
- Yedekleme: üç veri klasörü için günlük snapshot veya `tar` ile yedek; geri yükleme bir kez denenir.

**Veri gizliliği**
- Kurumsal PDF'ler yurt dışındaki bir sunucuda saklanacak. KVKK açısından sağlayıcı ve bölge seçimi bilinçli bir karar olmalı (AB bölgesi tercih edilebilir). Gemini'ye zaten chunk gönderiliyor; bu durum değişmiyor ama dokümante edilmeli.

**Test**
- Sunucuda `curl https://<domain>/health/ready`, frontend'den soru ve upload smoke testi.
- Oturumsuz istekte 401, rate limit aşımında 429 dönüyor mu (frontend 429'u token sınırı sanıyor; ayrı bir kod veya mesaj gerekebilir, `services/api.ts`).
- Port taraması: dışarıdan yalnızca 22, 80 ve 443 açık mı.
- Restart sonrası verinin kaybolmadığı kontrol edilir.

## 16. Gemini kotası, az trafik ve sahte LLM modu (Faz L)

**Sorun:** Ücretsiz Gemini API'si günde ~20 istekle sınırlı ve uygulamayı tek kişi kullanıyor. Ölçüm için ne yeterli istek ne de yeterli trafik var.

**Hangi fazlar etkilenmiyor:**
- Faz 1 (log, request ID), Faz 2 (health; `/health/ready` Gemini'ye istek atmaz), Faz 3 (Sentry; hata bilerek tetiklenir) tek kullanıcıyla tam değer verir. Bunlar istatistik için değil, tek tek olayları incelemek için.
- Faz 5 (circuit breaker) unit testte mock ile test edilir.
- Faz R'nin retrieval eval'i (Hit@k, MRR) Gemini çağırmaz; yalnızca Deneme C Gemini ister.
- Gemini'nin 429 (kota) hatası da metrik ve circuit breaker için gerçek bir veri.

**Etkilenenler:** Faz 4 (metrikler) ve Faz 6 (Grafana) trafik ister. Çözüm: sahte LLM modu + yük testi.

**Sahte LLM modu:** Soru akışında (arama → eşik → reranker → prompt → **Gemini** → cevap ayıklama → token kaydı) yalnızca Gemini adımı değişir; geri kalanı gerçek çalışır (gerçek e5, reranker, DB, log, metrik).

| Davranış | Açıklama |
|---|---|
| Cevap | `[SAHTE CEVAP]` önekli; reranker'ın seçtiği ilk parçadan alıntı ve gerçek kaynaklar (PDF sayfa atlama da test edilir) |
| Gecikme | `FAKE_LLM_DELAY_SECONDS` (ör. 3); beklemezse yük testi gerçekçi olmaz |
| Hata | `FAKE_LLM_ERROR_RATE` (ör. 0.1): timeout / kota hatası; uygulama gerçek Gemini hatası gibi işler (503/504, log, metrik, circuit breaker) |
| Token | Metin uzunluğundan tahmini sayı; metrikler dolar ama `usage.db`'deki gerçek günlük sınırı tüketmez (yazılmaz veya ayrı işaretlenir, planda netleşecek) |

**Güvenlik:** Varsayılan `LLM_MODE=gemini`. Sahte modda açılışta WARNING; `/health/ready` modu gösterir; cevaplar `[SAHTE CEVAP]` etiketli. Sahte modda Gemini API key kontrolü atlanır (küçük bir istisna kuralı).

**Ölçer:** arama ve reranker süresi, eşzamanlı isteklerde davranış, RAM/CPU tıkanması, upload sırasında soruların yavaşlaması, log/metrik/Grafana/circuit breaker.
**Ölçmez:** Gemini'nin gerçek hızı, cevap kalitesi (Deneme C için gerçek Gemini gerekir), Gemini'nin gerçek hata davranışı.

**Testlerdeki mock'tan farkı:** mock yalnızca test kodunda yaşar (model ve DB yok); sahte mod çalışan gerçek uygulamanın içindedir (Docker'da açılır, tarayıcıdan kullanılır).

**Yük testi scripti:** golden (80) + negatif (55) set sorularını ayarlanabilir eşzamanlılıkla (ör. 1, 5, 10) gönderir; süre ve durum kodlarını özetler. Yeni bağımlılık gerektirmez (stdlib veya mevcut `httpx`). Production hâliyle (Faz 2 sonrası, `--reload` kapalı) çalıştırılmalı.

**Maliyet:** ~50–80 satır + test; yeni bağımlılık ve ek RAM yok; `LLM_MODE` yazılmazsa davranış değişmez.

**Alternatif / ek:** Gemini ücretli katman (harcama limitiyle) veya daha yüksek ücretsiz kotası olan bir model. Güncel kota ve fiyatlar Google AI Studio'dan kontrol edilecek.

## 17. Docker yavaşlığı (Faz 2'nin parçası)

**Durum (önce):** notes.md GUNCEL 9'da aynı soru Docker'da ~28 sn, native ~9 sn sürüyordu; 2026-11-12'de Docker'da bir soruda arama 6.93 sn, reranker 9.65 sn.

**Ölçüm (2026-11-13).** Native ve geçici container: `scripts/time_retrieval.py` (5 golden soru × 3 tur, Gemini çağrılmaz, ortanca). Uygulama açıkken: frontend'den sorulan 5 golden sorunun `Süreler:` logu (ilk soru hariç; script uygulama container'ında çalıştırılamaz, modeller ikinci kez yüklenir ve bellek taşar).

| Ortam                                                               | Arama        | Reranker      |
|---------------------------------------------------------------------|--------------|---------------|
| Native (Windows, torch 4 iş parçacığı)                              | 0.13 sn      | 2.27 sn       |
| Docker, geçici container (uygulama yok, `--reload` yok, 2 çekirdek) | 0.31 sn      | 4.21 sn       |
| Docker, uygulama açık, WSL2 2 GB (2026-11-12)                       | 6.93 sn      | 9.65 sn       |
| **Docker, uygulama açık, WSL2 3 GB**                                | 0.43–0.62 sn | 5.8–7.6 sn    |

**Sebepler ve payları:**

| Sebep | Etki | Durum |
|---|---|---|
| WSL2 belleği 2 GB (`%USERPROFILE%\.wslconfig`); uygulama ~2 GB istiyor, ~480 MB swap'a gidiyordu. Compose'daki 3000M sınırı VM'den büyük olduğu için etkisizdi | Arama ~13 kat | ✅ `memory=3GB` (Docker 2.84 GB görüyor; swap ~480 MB → ~145 MB) |
| `--reload` dosya izleyicisi: `.:/app` tüm klasörü izliyor, frontend dev (`rag-frontend/.next`) sürekli dosya yazıyor; boşta ~%10 CPU | Reranker ~1.5 kat | Faz 2: prod hâlinde `--reload` yok |
| CPU sınırı: Docker 2 çekirdek, native torch 4 iş parçacığı | Reranker ~2 kat | OMP=1 (Faz L); `cpus` sunucuya göre |
| Windows klasör köprüsü | Arama 0.13 → 0.31 sn (küçük) | Değişiklik gerekmiyor; DB yerinde kalır |

**Notlar:** Açılıştan sonraki ilk soru yavaş (soğuk disk önbelleği; ısınma bunu tamamen gidermiyor). Native'de bile sürenin çoğu reranker'da (2.27 / 2.41 sn) → Faz R "reranker hızı". Linux sunucuda klasör köprüsü ve WSL2 yok.

---

## Yol haritası (öncelik sırasıyla)

Etiketler: 🔴 Production için gerekli · 🟡 Faydalı iyileştirme · ⚪ İleriye dönük / opsiyonel

| Faz | İş | Sınıf | Değişecek dosyalar | Risk | Ek RAM |
|---|---|---|---|---|---|
| 0b | Upload logunda tam yol yerine dosya adı ("kalıcı olarak kaydedildi" satırı) | 🟡 | `main.py` | Yok | 0 |
| 2 | Önce/sonra performans ölçümü (§17) + health/readiness endpoint'leri + Docker prod/dev ayrımı + healthcheck + graceful shutdown + non-root kullanıcı, `version` alanı, sabit `dns` (notes.md #25) | 🔴 | `main.py`, `Dockerfile`, `docker-compose.yml`, yeni `docker-compose.override.yml`, `docs/` | Bugünkü `docker compose up` akışının bozulması (override bunu önler); chroma mount yolunun doğru olması; non-root kullanıcının DB ve `uploaded_pdfs`'e yazma izni; `usage.db` tek dosya mount'u (dosya yoksa Docker klasör oluşturur) | 0 |
| L | Sahte LLM modu (`LLM_MODE=fake`) + yük testi scripti (§16) | 🟡 | `core/settings.py`, `core/config.py` veya yeni `services/fake_llm.py`, `services/query.py`, yeni `scripts/load_test.py`, `.env.example`, `docs/`, test | Production'da yanlışlıkla açık kalması (varsayılan `gemini` + WARNING + etiket); sahte token'ların gerçek sınırı tüketmesi | 0 |
| B | **Bulut hazırlığı:** Caddy (HTTPS), rate limit, firewall, proxy header'ları, prod CORS (§15) | 🔴 (internete açılmadan önce) | yeni `deploy/Caddyfile`, `docker-compose.yml` (veya `docker-compose.prod.yml`), `main.py`, `services/api.ts`, `docs/`, test | Rate limit 429'unun token 429'uyla karışması | ~30 MB (Caddy) |
| B2 | **Deploy:** GHCR'a imaj push eden workflow, sunucu kurulumu, veri kopyalama, yedekleme | 🔴 (bulut için) | yeni `.github/workflows/deploy.yml` (veya yalnızca build+push), `docs/deployment.md` | Secret yönetimi; ilk veri taşıma | – |
| 3 | Sentry (backend) + scrubber + beklenen/beklenmeyen hata ayrımı | 🔴 | yeni `core/observability.py`, `main.py`, `services/query.py` (beklenen hatalar), `core/settings.py`, `requirements.txt`, test | Çift event; local variable sızıntısı (kapatılacak) | ~20 MB |
| 4 ✅ | Prometheus metrikleri (`/metrics`) | 🔴 | yeni `core/metrics.py`, `core/log_setup.py`, `core/settings.py`, `main.py`, `services/query.py`, `requirements.txt`, `Dockerfile`, compose dosyaları, test | Kardinalite; search ayrımının skorları bozması (ilk aşamada ayrılmayacak) | ~10 MB |
| 5 ✅ | Gemini circuit breaker (readiness'te yalnızca bilgi alanı) | 🟡 | yeni `services/circuit_breaker.py`, `services/query.py`, `main.py`, `core/settings.py`, `core/metrics.py`, test | Yanlış ayarlanırsa gereksiz 503; eşikler kodda | 0 |
| 6 ✅ (6a) | Prometheus + Grafana (yerelde profil, bulutta varsayılan) + provisioned dashboard; 6b alarmlar ertelendi (Faz B) | 🟡 | `docker-compose.yml`, override, `.env.example`, yeni `monitoring/` (prometheus.yml, grafana provisioning, dashboard JSON) | RAM; Grafana'nın dışarı açılmaması | 200–350 MB |
| 7 | OpenTelemetry (manuel span + FastAPI/httpx) + Jaeger profili | 🟡/⚪ | `core/observability.py`, `services/query.py`, `services/ingestion.py`, `requirements-otel.txt`, compose | Prompt'un attribute'a sızması (kural + test); dependency sayısı | 30–50 MB + Jaeger (opt-in) |
| 8 | Frontend: `X-Request-ID` gönderme ve hata mesajında gösterme, fetch timeout (AbortController), `error.tsx`, beklenen hatalarda `console.error` yerine `warn`, cevap `console.log`'unun kaldırılması; backend: PDF cevabında `Cache-Control: private, no-cache` | 🟡 (PDF önbelleği Faz B'den önce 🔴) | `rag-frontend/services/api.ts`, `components/Workspace.tsx`, `app/error.tsx`, `main.py`, test | PDF açılışlarının yavaşlaması (tarayıcı `304` yerine her seferinde tam indirirse; Network sekmesinde kontrol) | 0 |
| 9 | Sentry (frontend, `@sentry/nextjs`) | ⚪ | `rag-frontend/` config dosyaları | Build ağırlaşır | 0 (backend) |
| 10 | Frontend container'ı (standalone) compose'a; bulutta frontend de sunucuda olacaksa Faz B2'ye taşınır | 🟡 (bulut) / ⚪ | yeni `rag-frontend/Dockerfile`, compose | Build-time env | ~150 MB |
| R | Retrieval kalitesi (notes.md #13): R1 sentence-transformers 6.3, R2 reranker hızı, R3 aday sayısı (q23, q54, q74), R4 hibrit arama (gerekirse), R5–R7 | 🟡 | `services/query.py`, `eval/`, yeni deneme klasörü | Eval sonuçları golden + negatif setle ölçülmeden production'a girmez; mevcut DB'ye dokunulmaz (deneme kopyada) | hibrit aramaya göre |
| S | Streaming cevap (notes.md #43) | 🟡 | `main.py`, `services/query.py`, `rag-frontend/services/api.ts`, `ChatArea.tsx`, test | Token sayımı ve hata yönetiminin stream içinde yapılması; mevcut `/query` API'si bozulmamalı (ayrı endpoint) | 0 |
| 11 | Chroma server mode + ayrı ingestion worker (öğrenme denemesi, DB **kopyasında**) | ⚪ | çok sayıda | Yüksek: RAM, tutarlılık, yeniden mimari; chromadb sunucu modu açıkları (düzeltilmiş sürüm çıkmadan yapılmaz) | +1.3–2 GB |

**Her fazda süreç:** uygulamadan önce kısa plan ve onay → uygulama → `ruff check .` + `python -m unittest discover tests` → (Docker fazlarında) build + healthcheck + smoke test → değişen dosyalar, test çıktısı ve kalan sorunlarla rapor.
