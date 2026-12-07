from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


#Tüm ayarlar tek yerde; değerler .env'den (veya ortam değişkenlerinden) okunur, yoksa varsayılan kullanılır
#Değişken adları büyük/küçük harf duyarsız: GEMINI_API_KEY -> gemini_api_key
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        #Boş bırakılan değişkenler (ör. "CHROMA_DIR=") varsayılana düşer
        env_ignore_empty=True,
        #.env'deki tanımadığımız değişkenler hata vermesin
        extra="ignore",
    )

    #.env'den değiştirilebilenler (.env.example'da listeli)
    #Key zorunlu değil: eval script'leri Gemini kullanmıyor; uygulama başlangıçta get_llm() ile kontrol ediyor
    gemini_api_key: SecretStr | None = None
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    chroma_dir: Path = Path("chroma_db_normalization")
    token_limit: int = 10000
    token_window_hours: int = 6
    #data/ klasöründe: Docker'da bu klasör bağlanıyor (SQLite dosyanın yanına geçici dosya yazar, klasör yazılabilir olmalı)
    usage_db_path: Path = Path("data/usage.db")
    llm_model: str = "gemini-2.5-flash"
    llm_temperature: float = 0.2
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    #text: okunaklı satırlar (yerel kullanım); json: satır başına bir JSON nesnesi (log toplayan araçlar için, core/log_setup.py)
    log_format: Literal["text", "json"] = "text"
    #Prometheus metrikleri (notes2.md Faz 4, core/metrics.py): doluysa bu portta /metrics açılır, boşsa metrik sunucusu açılmaz
    #Uygulama portundan (8000) ayrı: Docker'da dışarıya yayınlanmaz, yalnızca aynı ağdaki Prometheus okur; giriş istemez
    metrics_port: int | None = None
    #Kimlik doğrulama yokken herkes silebileceği için varsayılan kapalı; açmak bilinçli bir karar olmalı
    allow_delete: bool = False

    #KİMLİK DOĞRULAMA (tek kullanıcı: parola + imzalı oturum cookie'si, core/auth.py)
    #Açıkken parola veya secret eksikse uygulama başlamaz (fail-closed: ayar unutulursa sistem sessizce açık kalmasın)
    #Kapatmak yalnızca yerel geliştirme içindir
    auth_enabled: bool = True
    #Girişte sorulan parola; SecretStr: repr/log'da "**********" görünür
    app_password: SecretStr | None = None
    #Oturum cookie'sini imzalayan gizli değer; sunucudan hiç çıkmaz. Değiştirilirse tüm oturumlar geçersiz olur
    #Üretmek için: python -c "import secrets; print(secrets.token_urlsafe(48))"
    session_secret: SecretStr | None = None
    #Oturum süresi; dolunca yeniden parola istenir. Kısa tutmak çalınan bir cookie'nin ömrünü sınırlar
    session_hours: int = 12
    #true: cookie yalnızca HTTPS üzerinden gönderilir (bulut). Yerelde (http://localhost) false olmalı, yoksa giriş tutmaz
    cookie_secure: bool = False

    #SAHTE LLM MODU (notes2.md Faz L): yük testi ve deneme için Gemini yerine gecikmeli sahte cevap (services/fake_llm.py)
    #fake: Gemini çağrılmaz, key gerekmez, token sayacına yazılmaz ve sınır kontrol edilmez; cevaplar "[SAHTE CEVAP]" ile
    #başlar. Arama, reranker, log ve hata yolları gerçek çalışır. Production'da açılmamalı: açılışta WARNING, /health/ready modu gösterir
    llm_mode: Literal["gemini", "fake"] = "gemini"
    #Başarılı sahte cevaptan önceki bekleme (sn)
    fake_llm_delay_seconds: float = 3
    #İsteklerin bu oranı (0-1) sahte hatayla biter
    fake_llm_error_rate: float = 0
    #timeout: gerçek en kötü durum kadar bekler (llm_timeout_seconds × llm_max_attempts) ve 504; connection: hemen 503;
    #mixed: ikisi yarı yarıya
    fake_llm_error_kind: Literal["timeout", "connection", "mixed"] = "mixed"

    #Kodda sabit tutulanlar (.env.example'da yok)
    #Değişirse DB yeniden kurulmalı
    embedding_model: str = "intfloat/multilingual-e5-base"
    collection_name: str = "langchain"
    chunk_size: int = 1200
    chunk_overlap: int = 300
    #Parçalama yöntemi (services/chunking.py CHUNKING_STRATEGIES): "page" (1200/300 karakter) veya "madde" (madde ve
    #sayfa sınırlarından). DB'yi kuran yöntemle aynı olmalı, yoksa yeni yüklenen PDF'ler DB'deki diğerlerinden farklı bölünür
    chunking_strategy: Literal["page", "madde"] = "page"
    #Değişirse eval ile ölçülmeli
    #Gemini'ye gönderilen en fazla parça sayısı
    retrieval_k: int = 3
    score_threshold: float = 0.72
    #Reranker (cross-encoder): e5'in ilk rerank_candidate_k adayından barajı geçenler yeniden sıralanır, ilk retrieval_k Gemini'ye gider
    #Kapalıyken e5 sırası kullanılır ve yalnızca retrieval_k aday çekilir (eval: eval/old-results/rerank_mminilm_c10_k10.json)
    reranker_enabled: bool = True
    reranker_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    rerank_candidate_k: int = 10
    #Soru düzeyinde baraj: barajı geçen parçaların en iyi reranker skoru bunun altındaysa Gemini çağrılmaz
    #Ham logit, modele özgü; model değişirse yeniden ölçülmeli (eval/evaluate_negative.py, eval/old-results/negative_mminilm_c10.json)
    rerank_score_threshold: float = -2.0
    #Gemini'nin düşünme (thinking) bütçesi, token: None gönderilmez (model varsayılanı, dinamik), -1 dinamik, 0 kapalı,
    #N üst sınır. Süreyi ve token kullanımını azaltır ama cevap kalitesini etkileyebilir; değişirse uçtan uca ölçülmeli
    llm_thinking_budget: int | None = None
    #Gemini çağrısı: her deneme için zaman aşımı (sn) ve toplam deneme sayısı (1 = yeniden deneme yok)
    #En kötü durumda bekleme yaklaşık deneme × zaman aşımı; kütüphane varsayılanı zaman aşımı yok, 6 deneme
    llm_timeout_seconds: float = 20
    llm_max_attempts: int = 2
    #Devre kesici (notes2.md Faz 5, services/circuit_breaker.py): art arda bu kadar geçici LLM hatasında (timeout,
    #connection, server, quota) devre açılır ve circuit_open_seconds boyunca sorular Gemini'ye gitmeden 503 alır
    circuit_failure_threshold: int = 3
    circuit_open_seconds: int = 40
    #Frontend'deki değerlerle aynı kalmalı (page.tsx MAX_UPLOAD_BYTES, ChatArea.tsx MAX_QUESTION_LENGTH)
    max_upload_mb: int = 20
    max_question_length: int = 500
    #Docker'daki bind mount'a bağlı
    upload_dir: Path = Path("uploaded_pdfs")

    @property
    def max_upload_bytes(self):
        return self.max_upload_mb * 1024 * 1024

    #Sadece boşluktan oluşan key de yok sayılır
    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def strip_api_key(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    #Parola ve secret'ın başındaki/sonundaki boşluklar atılır; yalnızca boşluktan oluşan değer "tanımlı değil" sayılır
    @field_validator("app_password", "session_secret", mode="before")
    @classmethod
    def strip_auth_secrets(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    #Kısa secret tahmin edilebilir ve mühür taklit edilebilir; token_urlsafe(48) 64 karakter üretir
    @field_validator("session_secret")
    @classmethod
    def secret_is_long_enough(cls, value):
        if value is not None and len(value.get_secret_value()) < 32:
            raise ValueError("SESSION_SECRET en az 32 karakter olmalı. Üretmek için: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
        return value

    @field_validator("session_hours")
    @classmethod
    def session_hours_is_positive(cls, value):
        if value <= 0:
            raise ValueError("SESSION_HOURS 0'dan büyük olmalı.")
        return value

    #-1 (dinamik) en küçük geçerli değer; daha küçüğü uygulamayı başlatmaz
    @field_validator("llm_thinking_budget")
    @classmethod
    def thinking_budget_not_below_dynamic(cls, value):
        if value is not None and value < -1:
            raise ValueError("LLM_THINKING_BUDGET -1 (dinamik), 0 (kapalı) veya pozitif bir token sayısı olmalı.")
        return value

    @field_validator("llm_timeout_seconds")
    @classmethod
    def timeout_is_positive(cls, value):
        if value <= 0:
            raise ValueError("LLM_TIMEOUT_SECONDS 0'dan büyük olmalı.")
        return value

    #Kütüphaneye max_retries olarak gidiyor ve orada toplam deneme sayısı anlamına geliyor; 0 "Google varsayılanı" demek
    @field_validator("llm_max_attempts")
    @classmethod
    def attempts_at_least_one(cls, value):
        if value < 1:
            raise ValueError("LLM_MAX_ATTEMPTS en az 1 olmalı (1 = yeniden deneme yok).")
        return value

    @field_validator("circuit_failure_threshold", "circuit_open_seconds")
    @classmethod
    def circuit_values_positive(cls, value, info):
        if value < 1:
            raise ValueError(f"{info.field_name.upper()} en az 1 olmalı.")
        return value

    #"FAKE" da kabul edilir; listede olmayan bir değer uygulamayı başlatmaz
    @field_validator("llm_mode", "fake_llm_error_kind", mode="before")
    @classmethod
    def lower_fake_llm_choices(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("fake_llm_delay_seconds")
    @classmethod
    def fake_delay_not_negative(cls, value):
        if value < 0:
            raise ValueError("FAKE_LLM_DELAY_SECONDS 0 veya daha büyük olmalı.")
        return value

    @field_validator("fake_llm_error_rate")
    @classmethod
    def fake_error_rate_is_ratio(cls, value):
        if not 0 <= value <= 1:
            raise ValueError("FAKE_LLM_ERROR_RATE 0 ile 1 arasında olmalı (ör. 0.1 = isteklerin %10'u).")
        return value

    @field_validator("metrics_port")
    @classmethod
    def metrics_port_in_range(cls, value):
        if value is not None and not 1 <= value <= 65535:
            raise ValueError("METRICS_PORT 1 ile 65535 arasında olmalı (ör. 9100) veya boş bırakılmalı.")
        return value

    #"debug" da kabul edilir; listede olmayan bir seviye uygulamayı başlatmaz
    @field_validator("log_level", mode="before")
    @classmethod
    def upper_log_level(cls, value):
        if isinstance(value, str):
            return value.strip().upper()
        return value

    #"JSON" da kabul edilir; text/json dışında bir değer uygulamayı başlatmaz
    @field_validator("log_format", mode="before")
    @classmethod
    def lower_log_format(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    #.env'de virgülle ayrılmış liste: "http://a,http://b" (pydantic-settings varsayılan olarak JSON bekliyor)
    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_origins(cls, value):
        if isinstance(value, str):
            return [o.strip() for o in value.split(",") if o.strip()]
        return value

    #Göreli yollar proje köküne göre çözülür (Docker'da /app, Windows'ta proje klasörü); mutlak yollar olduğu gibi kalır
    @field_validator("chroma_dir", "usage_db_path", "upload_dir")
    @classmethod
    def resolve_from_root(cls, value):
        return PROJECT_ROOT / value

    #Sınır saate bağlı pencerelerle sıfırlanır (6 saatte: 00:00, 06:00, 12:00, 18:00); pencereler günü tam bölmeli
    @field_validator("token_window_hours")
    @classmethod
    def window_divides_day(cls, value):
        if value <= 0 or 24 % value:
            raise ValueError("TOKEN_WINDOW_HOURS 24'ü tam bölmeli (ör. 1, 2, 3, 4, 6, 8, 12, 24).")
        return value


#Ayarlar bir kez okunur; testler get_settings.cache_clear() ile yeniden okutabilir
@lru_cache
def get_settings():
    return Settings()
