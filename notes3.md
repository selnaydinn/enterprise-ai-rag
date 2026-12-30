# Enterprise AI — Deployment Hazırlık Değerlendirmesi ve Açık İşler

> Değerlendirme: 2026-12-30 · Branch: `faz-r/r2-reranker-speed` (commit edilmemiş R2 değişiklikleriyle)
> Kapsam: backend (FastAPI), frontend (Next.js), Docker/compose, CI, eval; `notes.md` (2026-11-12'de kapandı) ve `notes2.md`
> **Bu dosya artık tek açık iş listesi.** `notes2.md`'deki açık maddeler (❌ / ⏸️ / ⚠️) buraya taşındı ve oradan silindi.
> `notes2.md`'de yapılanların kaydı, gerekçeler (§1–17) ve yol haritası tablosu (dosyalar, riskler, ek RAM) duruyor.

## Sonuç (TL;DR)

- **İnternete açık bir production'a hazır değil.** Yerelde tek kullanıcıyla veya kapalı ağda birkaç kişiyle kullanılabilir.
- **Kod tarafı iyi durumda:** temiz modüler monolit, 461 unit test, ruff ve CI, fail-fast açılış, auth, path traversal koruması, prompt tag temizliği, request ID'li JSON loglar, Prometheus/Grafana, circuit breaker, healthcheck, graceful shutdown, yarım upload temizliği, root olmayan container. Retrieval eval ile ölçülüyor (77/80).
- **Eksik olan çalıştırma ortamı:** HTTPS/reverse proxy, istek gövdesi sınırı, proxy header'ları, log rotasyonu, restart, yedek, deploy, hata bildirimi (Faz B, B2).
- **Yayından önce iki iş kararı gerekiyor:** (1) Gemini ücretsiz katmandan çıkmak (günde ~20 istek, veri kullanım koşulları); (2) kullanıcı modeli (bugün herkes tek ortak parolayı kullanıyor).
- **Önerilen sıra:** 0 (branch'i kapat) → D (kararlar) → B → B2 → ilk yayın → R6, R7, 3/6b, S ve diğerleri.

## 1. Hazırlık durumu (alan bazında)

| Alan | Durum | Not |
|---|---|---|
| Kod kalitesi ve test | ✅ | 461 test, ruff, CI (backend + frontend build). Frontend'de unit test yok |
| Uygulama güvenliği | ✅ | Auth (HMAC cookie, HttpOnly, SameSite=Lax, fail-closed), login kilidi, ad doğrulama, `%PDF-` kontrolü, auth'lu PDF ve `no-store`, react-markdown HTML çalıştırmıyor |
| Ağ güvenliği | ❌ | HTTPS, gövde sınırı, rate limit, firewall, proxy header'ları yok (N1, N2) |
| Gözlemlenebilirlik | ◐ | JSON log, request ID, `/metrics`, dashboard var. Hata bildirimi ve alarm yok (N8) |
| Dayanıklılık | ◐ | Healthcheck, circuit breaker, rollback, açılış kontrolü var. `restart`/autoheal yok, log rotasyonu yok (N4, N5) |
| Veri | ❌ | Yedek yok, geri yükleme denenmedi (N9) |
| Deploy | ❌ | Sunucu, imaj registry'si, deploy workflow'u ve runbook yok |
| LLM / maliyet | ❌ | Ücretsiz Gemini kotası ve veri koşulları production'a uygun değil (N3) |
| Kalite | ◐ | Retrieval 77/80, kapsam dışı 0/11; uçtan uca cevap kalitesi (Deneme C) ölçülmedi (N10) |
| Performans | ◐ | 1–2 kullanıcıda iyi; 4 eşzamanlı kişide p50 ~15 sn (2 çekirdek). Çözülmemiş iki Docker yavaşlığı var (N11) |

## 2. Bulgular

Etiketler: 🔴 internete açmadan önce gerekli · 🟠 yayından önce karar veya iş · 🟡 izlenmeli · ⚪ küçük / ileriye dönük

- **N1 🔴 İstek gövdesi auth'tan önce okunuyor.** FastAPI, form ve JSON gövdesini dependency'lerden (`require_auth`) önce okuyor (`fastapi/routing.py`: `request.form()` → `solve_dependencies`). Oturumsuz biri `/upload-pdf/`'e çok büyük bir multipart gönderirse dosyanın tamamı container'ın geçici diskine yazılır; `/query/`'ye gönderilen büyük bir JSON belleğe okunur. `MAX_UPLOAD_BYTES` kontrolü ancak bundan sonra çalışıyor. Çözüm: Caddy'de `request_body max_size` (upload route'unda ~25 MB, diğerlerinde birkaç KB). Faz B'ye eklendi.
- **N2 🔴 Proxy arkasında giriş kilidi herkesi kilitler.** `client_key` = `request.client.host`. Caddy arkasında bütün istekler Caddy'nin IP'sinden gelir: 5 hatalı deneme herkesi 15 dk dışarıda bırakır ve bir saldırgan bunu sürekli tekrarlayabilir. Bu yüzden `--proxy-headers --forwarded-allow-ips=<caddy>` Faz B'nin en önemli maddesi.
- **N3 🔴 Gemini ücretsiz katmanı production'a uygun değil.** Kota günde ~20 istek (notes2 §16), gerçek kullanıma yetmez. Ayrıca Google'ın koşullarına göre ücretsiz katmanda gönderilen içerik ürün geliştirmede kullanılabiliyor; bu uygulama kurumsal PDF parçalarını ve soruları gönderiyor. Ücretli katman ve harcama limiti gerekiyor; güncel koşullar AI Studio'dan kontrol edilmeli. Bu karar KVKK ve bölge kararıyla birlikte verilmeli. `gemini-2.5-flash`'ın kullanımdan kalkma tarihine de bakılmalı. `TOKEN_LIMIT=10000 / 6 sa` (global) gerçek kullanıma göre yeniden ayarlanmalı.
- **N4 🔴 Log rotasyonu yok.** Compose'da `logging` ayarı yok. Docker'ın json-file sürücüsü varsayılan olarak sınırsız büyür ve her soru INFO'da loglanıyor, yani disk zamanla dolar. Çözüm: `logging: {driver: json-file, options: {max-size: "10m", max-file: "5"}}` (her servis için).
- **N5 🔴 `restart` politikası yok.** Sunucu yeniden başlarsa veya süreç çökerse uygulama kendiliğinden açılmaz (Faz B'deki autoheal maddesiyle birlikte).
- **N6 🟠 Cookie, frontend ile backend'in aynı "site"da olmasını gerektiriyor.** `SameSite=Lax` cookie farklı sitelerdeki (ör. `*.vercel.app` + kendi domain) fetch isteklerinde gönderilmez; giriş başarılı görünür ama sonraki istekler 401 alır. Öneri: aynı VPS ve tek domain; Caddy'de `/` → frontend, `/api/*` → backend (`handle_path` öneki siler). Böylece CORS'a da gerek kalmaz. Alternatif `app.` + `api.` alt alan adları. Frontend nerede barınacak kararını doğrudan etkiliyor.
- **N7 🟠 Tek ortak parola.** Kullanıcı kimliği olmadığı için kimin ne sorduğu, yüklediği veya sildiği bilinmiyor. Token sınırı ve dokümanlar herkese ortak, kullanıcı bazlı yetki yok. Birkaç kişilik iç kullanımda kabul edilebilir; kurum geneline açılacaksa kullanıcı hesapları (veya SSO), denetim logu ve kullanıcı bazlı sınır gerekir. Karar maddesi.
- **N8 🟠 Hata bildirimi yok.** Sentry (Faz 3) ve alarmlar (6b) yapılmadı. Sunucuda bir 500'ü, devrenin açılmasını veya çöküşü kimse fark etmez. Yayından önce en az biri (ör. Grafana alarmı + e-posta/Telegram ya da Sentry SaaS) kurulmalı.
- **N9 🟠 Yedek yok.** Chroma DB, `uploaded_pdfs/` ve `data/usage.db` yalnızca tek diskte duruyor (2026-11-13'teki elle alınmış yedek dışında). Günlük yedek alınmalı ve bir kez geri yükleme denenmeli (B2).
- **N10 🟠 Uçtan uca cevap kalitesi ölçülmedi.** Retrieval ölçülüyor (kanıt 77/80, MRR 0.908). Ancak Gemini cevaplarının doğruluğu (Deneme C, R6) hiç ölçülmedi. Yakın negatiflerin 10/44'ü Gemini'ye ulaşıyor; bu durumda modelin `BILGI_YOK` demesine güveniliyor. Ücretli katmana geçince kota engeli kalkar; yayından önce yapılması önerilir.
- **N11 🟡 Performans ve çözülmemiş yavaşlıklar.** Rerank tek çekirdekte soru başına ~3 sn (R2 sonrası). OMP=1 ve 2 çekirdekte kapasite ~0.27 istek/sn; 4 eşzamanlı kişide soru p50 ~15 sn (sahte LLM'in 3 sn'si dahil). Hedef 4 vCPU ile birkaç eşzamanlı kullanıcıya yeter. Çözülmemiş iki gözlem: Docker'da 1–2 dk boşta kaldıktan sonra arama 4–5 sn sürüyor; 34 sayfalık bir PDF'in yüklenmesi 302 sn sürüyor. İkisi de Linux sunucuda yeniden ölçülecek (Faz 2 kalanları).
- **N12 🟡 Uzun upload ve kapanma süresi.** Tek `UPLOAD_LOCK` var: büyük bir PDF dakikalarca işlenirken diğer yükleme ve silmeler bekler. Graceful shutdown 120 sn; daha uzun süren bir yükleme sırasında deploy/restart yapılırsa yarım parçalar kalır. Bunlar bir sonraki açılışta temizleniyor (`check_documents`), yani veri bozulmuyor ama yükleme kaybolur. Deploy, yükleme yokken yapılmalı (runbook'a yazılacak).
- **N13 ⚪ Doküman kimliği 32 bit.** md5'in ilk 8 hex karakteri. Birkaç bin dokümana kadar çakışma ihmal edilebilir. Çakışırsa farklı bir PDF 409 alır veya silme yanlış parçaları siler. Şimdilik kabul; doküman sayısı çok büyürse kimlik genişletilir (DB'nin yeniden kurulması gerekir).
- **N14 ⚪ CI Docker imajını derlemiyor.** Dockerfile ya da bağımlılık değişikliği imajı bozsa da CI yeşil kalır. Deploy workflow'una (B2) imaj build ve `/health/ready` smoke testi eklenmeli.
- **N15 ⚪ Güvenlik başlıkları yok.** HSTS, `X-Content-Type-Options`, CSP / `frame-ancestors` yok; Caddy'de eklenebilir. PDF iframe'i backend'den geldiği için backend'in `frame-ancestors` değeri frontend'e izin vermeli.
- **N16 ⚪ Bilinçli kısıtlar (değişmiyor, belgelenmeli).** Tek uvicorn worker (metrikler, circuit breaker ve login kilidi süreç belleğinde); tek uygulama kopyası (`check_documents` devam eden upload'ı yarım sanar); embedded Chroma. Ölçek ihtiyacı makineyi büyüterek (dikey) karşılanır. Yatay ölçek Faz 11'in konusu.

## 3. Yapılacaklar

Durum: ❌ yapılmadı · ⏸️ ertelendi · ⚠️ dikkat. "(yeni)" = bu değerlendirmede eklendi, diğerleri `notes2.md`'den taşındı.
Gerekçeler `notes2.md` §1–17'de, dosya/risk/RAM ayrıntıları oradaki "Yol haritası" tablosunda.

**0. Mevcut branch'i kapat (`faz-r/r2-reranker-speed`)**
- ✅ (yeni) R2 değişikliklerinin commit/PR'ı (kullanıcı): `services/query.py` `batch_size=1`, `tests/test_query.py`, `scripts/bench_reranker.py --batch-size`, `eval/old-results-2/*_2026-12-1{1,2}_*.json`, `notes2.md` R2/R3 güncellemesi. Merge sonrası `notes2.md`'de R2

**D. Verilecek kararlar** (yayından önce)
- ❌ Bulut sağlayıcı ve bölge (KVKK için AB bölgesi), makine boyutu (4 vCPU / 8 GB)
- ❌ Domain (Caddy ile HTTPS için gerekli)
- ✅ Frontend nerede: aynı VPS'te container mı, Vercel gibi statik host mu? Frontend aynı VPSte olacak.
- ✅ Gemini 3.5 flash litea geçildi. RPD değeri 500 yani günde max 500 istek.
- ✅ Kullanıcı modeli: tek parola, ayrı ayrı kullanıcı ve parolalar yok.
- ✅ Hata bildirimi: Yalnızca Grafana alarmı(N8)
- ❌ OpenTelemetry opsiyonel mi (`requirements-otel.txt`), ana `requirements.txt`'e mi? (yalnızca Faz 7 yapılacaksa)
- ✅ Token limiti 100.000 olacak.

**Faz B: Bulut hazırlığı (§15)** 🔴
- ❌ Caddy ile HTTPS; güvenlik başlıkları da burada (N15)
- ❌ (yeni) İstek gövdesi sınırı Caddy'de (N1)
- ❌ Proxy header'ları (doğru istemci IP'si): Caddy ile birlikte (Adım 3). Uvicorn proxy başlıklarını zaten okuyor (`--proxy-headers` varsayılan açık) ama yalnızca 127.0.0.1'e güveniyor; backend'e `FORWARDED_ALLOW_IPS=<Caddy'nin Docker ağı>` verilecek. Yapılmazsa giriş kilidi herkesi kilitler (N2)
- ❌ Rate limit. Frontend 429'u token sınırı sanıyor; ayrı bir kod veya mesaj gerekebilir (`services/api.ts`)
- ❌ Sunucu firewall'u (yalnızca 22, 80, 443; SSH yalnızca key ile, tercihen kendi IP'nden)
- ❌ Prod CORS (tek domain seçilirse gerekmez), `COOKIE_SECURE=true`, `ALLOW_DELETE` kararı
- ◐ Bozulunca kendini toparlama (N5): ✅ `restart: unless-stopped` üç serviste (`docker-compose.yml`, 2026-12-30); yerelde override `restart: "no"` (kullanıcı kararı, 2026-11-13). ❌ autoheal: Compose `unhealthy` container'ı yeniden başlatmıyor (healthcheck yalnızca etiket); sunucu adımında küçük ek container
- ✅ (yeni) Docker log rotasyonu (N4): üç serviste `json-file`, `max-size: 10m`, `max-file: 5` (2026-12-30)
- ✅ `TOKEN_LIMIT=100000` (`.env` ve `.env.example`, 2026-12-30)
- ❌ (yeni) En az bir hata bildirimi kanalı: Faz 3 veya Faz 6b (N8)

**Faz B2: Deploy (§15)** 🔴
- ❌ İmajı GHCR'a push eden workflow; (yeni) imaj build + `/health/ready` smoke testi (N14)
- ❌ Sunucu kurulumu
- ❌ Veriyi sunucuya kopyalama (`chroma_db_normalization/`, `uploaded_pdfs/`, `data/`; yerel DB silinmez). Production compose'da `hf_cache` salt okunur ve `HF_HUB_OFFLINE=1`: modeller ilk kurulumda bir kez yazılabilir volume ve `HF_HUB_OFFLINE=0` ile indirilmeli
- ❌ Sunucuda veri klasörlerinin (DB, `uploaded_pdfs/`, `data/`) sahibini uid 1000 (`appuser`) yapmak; Linux'ta Windows'taki gibi gevşek izin yok, yoksa uygulama yazamaz
- ❌ Yedekleme; (yeni) bir kez geri yükleme denemesi (N9)
- ❌ (yeni) Sunucuda kabul testi (§15 "Test"): `/health/ready`, soru ve upload smoke testi, oturumsuz 401, rate limit 429, dışarıdan port taraması, restart sonrası veri
- ❌ (yeni) `docs/deployment.md` runbook: kurulum, güncelleme (yükleme yokken, N12), geri alma, yedekten dönüş

**Faz 2 kalanları (sunucuda bakılacak)**
- ❌ 4e testinde (production, 2026-11-14) görülen iki yavaşlık (N11):
  - Arama 4.7–6.1 sn (3 GB'a geçince dev modda 0.4–0.6 sn ölçülmüştü; swap yalnızca 60 MB, sebep bellek gibi görünmüyor). Bulgu: Docker'sız hızlı; Docker'da art arda sorularda hızlı, 1–2 dk boşta kalınca 4–5 sn'ye düşüyor. DB'yi Linux volume'una taşımak sonucu değiştirmedi, yani sebep Windows köprüsü değil
  - 34 sayfa / 159 parçalık PDF yüklemesi 302 sn. Kapatma bekleme süresi (120 sn) bu hızda büyük PDF'lere yetmiyor; süre kararı ölçümden sonra (N12)
- ⏸️ Sahipsiz parçalar, Parça 4: elle çalıştırılan script (rapor, `--deep` ile eski kayıtları yeniden parçalayıp sayma, onaylı silme). Parça 3'ten sonra şimdilik yazılmıyor
- ⚠️ Grafana'nın gerçek RAM kullanımı (`docker stats`) ölçülmedi; 192 MB dar gelirse 256 MB

**Faz 3: Sentry backend (§6)**
- ❌ Sentry kurulumu ve hassas veri temizleyici (scrubber). Soru metninin Sentry'ye gidip gitmeyeceği burada karara bağlanacak (INFO logda kalıyor, kullanıcı kararı)
- ❌ Beklenen / beklenmeyen hata ayrımı

**Faz 6b: Alarmlar** ⏸️ (2026-12-01'de ertelendi, Faz B'de yeniden ele alınacak)
- ❌ Grafana alerting ve bildirim kanalı (e-posta/Telegram); önce birkaç gün dashboard'a bakıp normal değerler öğrenilecek. Adaylar: `up == 0`, devre 5 dk'dan uzun açık, `unexpected_empty` arttı, 5xx oranı (en az N istek şartıyla)

**Faz R: Retrieval ve cevap kalitesi (notes.md #13)**
- Kural: her adım ayrı branch; eval (`evaluate_evidence.py --rerank-model ... --k 10` + `evaluate_negative.py`) `eval/results/`'a yazılır ve tabanla karşılaştırılır, özet `eval/README.md`'ye; kötüleşen değişiklik merge edilmez
- ❌ R6: Deneme C, Gemini cevap kalitesi. Ücretli katmanla birlikte, yayından önce önerilir (N10)
- ❌ R7: 👍/👎 geri bildirim: frontend'de her cevaba 👍/👎; backend endpoint + `rag_feedback_total{vote}` metriği (Grafana paneli). Soru, cevap ya da kullanıcı metrik etiketi olmaz; gerekirse yalnızca request ID loglanır. İlk yayından sonra gerçek kullanıcı sinyali için faydalı
- ❌ R4: Hibrit arama (anahtar kelime + vektör). q23, q54 ve q74'ün kanıtı vektör sırasında 11–14'te (R3'te aday sayısı 10'da bırakıldı)
- ❌ R5 (isteğe bağlı): Soruda adı geçen dokümana öncelik. Genel ifadeli sorularda kaynaklar farklı yönetmeliklerdeki benzer kalıp maddelerden gelebiliyor (2026-11-16 örneği); doküman adı eşleşirse öncelik/filtre. Yanlış eşleşme doğru cevabı dışarıda bırakabilir; eval ile ölçülecek
- ⏸️ R2, ONNX int8 reranker (2026-12-09): yalnızca **%9 hızlı** (4.4 → ~4.0 sn). Skorlar çok kayıyor (ort 0.95, en çok 5.0; q16 −1.78 → −3.15, n48 −2.11 → −1.75) ama sonuç kötüleşmiyor: −2.0 eşiğinde 77/80, yakın negatif 10 → 7/44, kapsam dışı 0/11; eşik taraması −1.75'e kadar aynı. Ölçülemeyen: 80 sorunun 31'inde Gemini'ye giden 3 parçanın kümesi değişiyor (kanıt yine içinde; etkisi Deneme C ile görülür). Karar: reddedilmedi, **ertelendi** (kullanıcıyla, 2026-12-09); 0.4 sn için maliyet yüksek (118 MB model dosyası, yeni çalıştırma kodu, `onnx` paketi, Docker'a dağıtım, eşik ve cevap doğrulaması). Diğer seçeneklerle birlikte toplam kazanç anlamlı olursa yeniden değerlendirilir

**Faz S: Streaming (notes.md #43)**
- ❌ Cevabın parça parça gelmesi (ayrı endpoint, mevcut `/query` bozulmadan)

**Faz 7: Tracing (§9)** (opsiyonel)
- ❌ OpenTelemetry + Jaeger

**Faz 9: Sentry frontend** (opsiyonel)
- ❌ `@sentry/nextjs`

**Faz 10: Frontend container'ı**
- ❌ Next.js standalone container'ını compose'a eklemek. Frontend aynı VPS'te olacaksa (D, N6) Faz B2'ye çekilir

**Faz 11: Öğrenme denemesi (opsiyonel)**
- ❌ Chroma server mode + ayrı ingestion worker (DB kopyasında)
- ❌ Birden fazla uygulama kopyasına geçerken: açılıştaki yarım yükleme temizliği (`check_documents`) devam eden yüklemeyi yarım sanıp siler. Çözüm: yükleme durum kaydı + kalp atışı (yalnızca uzun süredir sinyal gelmeyenler temizlenir) veya temizliği tek ingestion işçisine vermek. Kullanıcıya özel dokümanlarda silme hash'e göre olduğu için kullanıcı bilgisi de gerekir; frontend'de yükleme durumu (yükleniyor / başarısız)
- ⚠️ Ön koşul: chromadb sunucu modunun açıkları (pre-auth code injection, code injection, RBAC/tenant yetki açıkları; Dependabot uyarıları 2026-11-12'de "embedded kullanılıyor" gerekçesiyle dismiss edildi) düzeltilmiş bir sürüm çıkmadan bu faz yapılmaz

**Kalıcı uyarılar (notes2'den)**
- ⚠️ Tek uvicorn worker varsayımı (Faz 4, 5): birden fazla worker'a geçilirse Prometheus'un multiprocess modu gerekir (her worker 9100'ü açmaya çalışır); circuit breaker ve login kilidi durumu süreç belleğinde (N16)

**Her fazda süreç:** uygulamadan önce kısa plan ve onay → uygulama → `ruff check .` + `python -m unittest discover tests` → (Docker fazlarında) build + healthcheck + smoke test → değişen dosyalar, test çıktısı ve kalan sorunlarla rapor.
