import logging
import math
import threading
import time
from functools import lru_cache

from core.metrics import record_circuit_open, record_circuit_rejected, set_circuit_state
from core.settings import get_settings

logger = logging.getLogger("EnterpriseAI")

#DEVRE KESİCİ (notes2.md Faz 5)
#Gemini art arda hata verince bir süre hiç çağrılmaz; kullanıcı 40 sn beklemek yerine hemen 503 alır
#closed: normal, her soru Gemini'ye gider; art arda hatalar sayılır
#open: Gemini çağrılmaz, sorular arama/rerank'ten önce reddedilir (CPU boşa harcanmasın)
#half_open: süre dolunca tek bir soru deneme olarak geçer; başarılıysa closed, hatalıysa yeniden open
#Durum bu işlemin belleğinde (tek uvicorn worker varsayımı, core/metrics.py ile aynı)

#Yalnızca beklemekle düzelebilecek hatalar sayılır (services/query.py classify_llm_error)
#Sınıflandırılamayan hatalar (yanlış key, model adı) sayılmaz; BILGI_YOK ve boş cevap hata değil
COUNTED_KINDS = frozenset({"timeout", "connection", "server", "quota"})
#Deneme sürerken reddedilen sorulara söylenen süre (sn, Retry-After)
TRIAL_RETRY_AFTER = 10


class CircuitOpenError(Exception):
    """Devre açık: Gemini çağrılmadı."""

    def __init__(self, kind, retry_after):
        super().__init__(kind)
        #Devreyi açan son hata: main.py kullanıcı mesajını buna göre seçer (quota veya diğerleri)
        self.kind = kind
        #Retry-After başlığı (sn)
        self.retry_after = retry_after


class CircuitBreaker:
    #clock: testlerde sahte saat verilebilsin diye; monotonic sistem saati değişse de geri gitmez
    def __init__(self, failure_threshold, open_seconds, clock=time.monotonic):
        self.failure_threshold = failure_threshold
        self.open_seconds = open_seconds
        self._clock = clock
        #Durum birden fazla thread'den okunup değiştiriliyor; kilit yalnızca bu kısa işlemler sırasında tutulur,
        #Gemini çağrısı sırasında değil
        self._lock = threading.Lock()
        self._state = "closed"
        self._failures = 0
        self._opened_at = 0.0
        self._last_kind = "server"
        self._trial_in_progress = False
        set_circuit_state("closed")

    @property
    def state(self):
        return self._state

    #Soru işlenmeden önce çağrılır. Deneme isteğiyse True döner (çağıran finally'de release_trial çağırmalı)
    #Geçemezse CircuitOpenError
    def before_call(self):
        with self._lock:
            if self._state == "closed":
                return False
            if self._state == "open":
                remaining = self.open_seconds - (self._clock() - self._opened_at)
                if remaining > 0:
                    record_circuit_rejected()
                    raise CircuitOpenError(self._last_kind, math.ceil(remaining))
                self._set_state("half_open")
            #Yarı açık: aynı anda yalnızca bir deneme; diğerleri beklemeden reddedilir
            if self._trial_in_progress:
                record_circuit_rejected()
                raise CircuitOpenError(self._last_kind, TRIAL_RETRY_AFTER)
            self._trial_in_progress = True
            logger.info("Devre yarı açık, Gemini deneniyor.")
            return True

    #Gemini cevap verdi (BILGI_YOK ve boş cevap da): çalışıyor demektir
    def record_success(self):
        with self._lock:
            self._failures = 0
            self._trial_in_progress = False
            if self._state != "closed":
                self._set_state("closed")
                logger.info("Devre kapandı, Gemini yanıt veriyor.")

    def record_failure(self, kind):
        if kind not in COUNTED_KINDS:
            return
        with self._lock:
            self._last_kind = kind
            if self._state == "half_open":
                self._open(kind)
            elif self._state == "closed":
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    self._open(kind)
            #open: devre açılmadan önce başlamış isteklerin hataları süreyi uzatmaz

    #Deneme Gemini'ye ulaşmadan bittiyse (eşikte elendi, beklenmeyen hata) hak bırakılır, durum değişmez;
    #bırakılmasa devre yarı açıkta kilitli kalırdı. Sonuç zaten yazıldıysa etkisiz
    def release_trial(self):
        with self._lock:
            self._trial_in_progress = False

    def _open(self, kind):
        self._set_state("open")
        self._opened_at = self._clock()
        self._failures = 0
        self._trial_in_progress = False
        record_circuit_open(kind)
        logger.warning(f"Devre açıldı (son hata: {kind}), {self.open_seconds} sn Gemini çağrılmayacak.")

    def _set_state(self, state):
        self._state = state
        set_circuit_state(state)


#Uygulama boyunca tek devre kesici; testler get_circuit_breaker.cache_clear() ile sıfırlayabilir
@lru_cache
def get_circuit_breaker():
    settings = get_settings()
    return CircuitBreaker(settings.circuit_failure_threshold, settings.circuit_open_seconds)
