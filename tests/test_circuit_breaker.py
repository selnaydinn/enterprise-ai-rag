import importlib
import sys
import threading
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

from core.settings import Settings
from services.circuit_breaker import TRIAL_RETRY_AFTER, CircuitBreaker, CircuitOpenError, get_circuit_breaker
from tests.test_metrics import Delta, sample
from tests.test_query import QUESTION, USAGE, chunk
from tests.test_upload import OPEN_USAGE, bypass_auth

THRESHOLD = 3
OPEN_SECONDS = 40
CONCURRENCY_ROUNDS = 30


#Testler gerçekten beklemesin: zamanı elle ilerletilen saat
class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds



#Devre kesici sınıfı (services/circuit_breaker.py)
class CircuitBreakerTests(unittest.TestCase):

    def setUp(self):
        self.clock = FakeClock()
        self.breaker = CircuitBreaker(THRESHOLD, OPEN_SECONDS, clock=self.clock)

    #Açan, kapatan ve deneme başlatan işlemler log yazıyor; çıktı test ekranına düşmesin
    def logs(self):
        return self.assertLogs("EnterpriseAI", level="INFO")

    def fail(self, times, kind="timeout"):
        for _ in range(times):
            self.breaker.record_failure(kind)

    def open_breaker(self, kind="timeout"):
        with self.logs():
            self.fail(THRESHOLD, kind)
        self.assertEqual(self.breaker.state, "open")

    def start_trial(self):
        self.open_breaker()
        self.clock.advance(OPEN_SECONDS)
        with self.logs():
            self.assertTrue(self.breaker.before_call())
        self.assertEqual(self.breaker.state, "half_open")

    def test_closed_passes_and_is_not_a_trial(self):
        self.assertFalse(self.breaker.before_call())
        self.assertEqual(self.breaker.state, "closed")

    def test_opens_only_at_threshold(self):
        self.fail(THRESHOLD - 1)
        self.assertEqual(self.breaker.state, "closed")
        with self.logs():
            self.fail(1)
        self.assertEqual(self.breaker.state, "open")

    #"Art arda": araya giren başarı sayacı sıfırlar
    def test_success_resets_failure_count(self):
        self.fail(THRESHOLD - 1)
        self.breaker.record_success()
        self.fail(THRESHOLD - 1)
        self.assertEqual(self.breaker.state, "closed")

    #Sınıflandırılamayan hata (None) ve listede olmayan tür sayılmaz
    def test_uncounted_errors_are_ignored(self):
        for kind in (None, "other"):
            self.fail(THRESHOLD, kind)
        self.assertEqual(self.breaker.state, "closed")

    def test_open_rejects_with_kind_and_remaining_time(self):
        self.open_breaker("quota")
        self.clock.advance(10.5)
        with self.assertRaises(CircuitOpenError) as raised:
            self.breaker.before_call()
        self.assertEqual(raised.exception.kind, "quota")
        #Kalan 29,5 sn yukarı yuvarlanır
        self.assertEqual(raised.exception.retry_after, 30)

    #Yarı açıkta tek deneme: aynı anda gelen ikinci soru beklemeden reddedilir
    def test_half_open_allows_single_trial(self):
        self.start_trial()
        with self.assertRaises(CircuitOpenError) as raised:
            self.breaker.before_call()
        self.assertEqual(raised.exception.retry_after, TRIAL_RETRY_AFTER)

    #Gerçek thread'ler: Barrier hepsini aynı anda başlatır; kilit olmasa birden fazlası "hak boşta" görüp deneme olabilirdi
    def run_together(self, func, count=20):
        barrier = threading.Barrier(count)
        results = []
        results_lock = threading.Lock()

        def worker():
            barrier.wait()
            try:
                result = func()
            except CircuitOpenError:
                result = "rejected"
            with results_lock:
                results.append(result)

        threads = [threading.Thread(target=worker) for _ in range(count)]
        #Python thread'ler arasında ~5 ms'de bir geçiyor; kilitli bölüm mikrosaniyeler sürdüğü için thread'ler neredeyse
        #hiç çakışmaz. Geçiş aralığı kısaltılınca her adımda araya girebilirler. Çakışma yine rastgele (kilitsiz bir
        #turda ~%4 yakalandı), bu yüzden testler CONCURRENCY_ROUNDS tur dönüyor
        old_interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
        finally:
            sys.setswitchinterval(old_interval)
        self.assertEqual(len(results), count)
        return results

    def test_concurrent_requests_get_single_trial(self):
        for _ in range(CONCURRENCY_ROUNDS):
            self.setUp()
            self.open_breaker()
            self.clock.advance(OPEN_SECONDS)
            with self.logs():
                results = self.run_together(self.breaker.before_call)
            self.assertEqual(results.count(True), 1)
            self.assertEqual(results.count("rejected"), len(results) - 1)
            self.assertEqual(self.breaker.state, "half_open")

    #Aynı anda gelen hatalar devreyi bir kez açar (iki kez açılmaz)
    def test_concurrent_failures_open_once(self):
        for _ in range(CONCURRENCY_ROUNDS):
            self.setUp()
            opens = Delta("llm_circuit_opens_total", kind="timeout")
            with self.logs() as logs:
                self.run_together(lambda: self.breaker.record_failure("timeout"))
            self.assertEqual(self.breaker.state, "open")
            self.assertEqual(opens.value, 1)
            self.assertEqual(sum("Devre açıldı" in line for line in logs.output), 1)

    def test_trial_success_closes(self):
        self.start_trial()
        with self.logs() as logs:
            self.breaker.record_success()
        self.assertEqual(self.breaker.state, "closed")
        self.assertTrue(any("INFO" in line and "Devre kapandı" in line for line in logs.output))
        self.assertFalse(self.breaker.before_call())

    #Deneme hatalıysa yeniden açılır, süre baştan başlar; son hata türü güncellenir
    def test_trial_failure_reopens_with_new_timer(self):
        self.start_trial()
        with self.logs():
            self.breaker.record_failure("server")
        self.assertEqual(self.breaker.state, "open")
        with self.assertRaises(CircuitOpenError) as raised:
            self.breaker.before_call()
        self.assertEqual((raised.exception.kind, raised.exception.retry_after), ("server", OPEN_SECONDS))

    #Deneme LLM'e ulaşmadan bittiyse hak bırakılır, durum değişmez; sıradaki soru deneme olur
    def test_release_trial_keeps_half_open(self):
        self.start_trial()
        self.breaker.release_trial()
        self.assertEqual(self.breaker.state, "half_open")
        with self.logs():
            self.assertTrue(self.breaker.before_call())

    #Devre açılmadan önce başlamış isteklerin hataları süreyi uzatmaz
    def test_failures_while_open_do_not_extend(self):
        self.open_breaker()
        self.clock.advance(30)
        self.fail(THRESHOLD)
        self.clock.advance(10)
        with self.logs():
            self.assertTrue(self.breaker.before_call())

    def test_open_is_logged_as_warning(self):
        with self.logs() as logs:
            self.fail(THRESHOLD, "connection")
        self.assertTrue(any("WARNING" in line and "Devre açıldı" in line and "connection" in line for line in logs.output))

    def test_metrics(self):
        opens = Delta("llm_circuit_opens_total", kind="quota")
        rejected = Delta("llm_circuit_rejected_total")
        self.assertEqual(sample("llm_circuit_state"), 0)
        self.open_breaker("quota")
        self.assertEqual(sample("llm_circuit_state"), 1)
        self.assertEqual(opens.value, 1)
        with self.assertRaises(CircuitOpenError):
            self.breaker.before_call()
        self.assertEqual(rejected.value, 1)
        self.clock.advance(OPEN_SECONDS)
        with self.logs():
            self.breaker.before_call()
        self.assertEqual(sample("llm_circuit_state"), 2)
        with self.logs():
            self.breaker.record_success()
        self.assertEqual(sample("llm_circuit_state"), 0)


#Sorgu akışı (services/query.py): kontrol arama ve rerank'ten önce, sonuç LLM çağrısından sonra
class QueryCircuitTests(unittest.TestCase):

    def setUp(self):
        self.query = importlib.import_module("services.query")
        reranker = mock.Mock()
        reranker.predict.side_effect = lambda pairs, **_: [-i for i in range(len(pairs))]
        self.reranker = mock.patch.object(self.query, "get_reranker", return_value=reranker).start()
        self.addCleanup(mock.patch.stopall)
        get_circuit_breaker.cache_clear()
        self.addCleanup(get_circuit_breaker.cache_clear)
        self.breaker = get_circuit_breaker()

    def ask(self, chain=None, chunks=None, search_error=None):
        chain = chain or (lambda _: AIMessage(content="Cevap", usage_metadata=USAGE))
        search = mock.Mock(return_value=[chunk(0.8456)] if chunks is None else chunks, side_effect=search_error)
        with mock.patch.object(self.query, "search_in_db", search), \
             mock.patch.object(self.query, "get_qa_chain", return_value=RunnableLambda(chain)) as qa_chain:
            try:
                return self.query.prepare_chunks_with_metadata(QUESTION)
            finally:
                self.search, self.qa_chain = search, qa_chain

    def open_breaker(self):
        with self.assertLogs("EnterpriseAI", level="INFO"):
            for _ in range(self.breaker.failure_threshold):
                self.breaker.record_failure("timeout")

    def start_half_open(self):
        self.open_breaker()
        self.breaker._opened_at -= self.breaker.open_seconds

    def test_open_circuit_skips_search_rerank_and_llm(self):
        self.open_breaker()
        with self.assertRaises(CircuitOpenError):
            self.ask()
        self.search.assert_not_called()
        self.reranker.assert_not_called()
        self.qa_chain.assert_not_called()

    #Gerçek akış: art arda LLM timeout'ları devreyi açar, sonraki soru aramaya hiç girmez
    def test_llm_timeouts_open_the_circuit(self):
        def timeout(_):
            raise httpx.ReadTimeout("zaman aşımı")
        with self.assertLogs("EnterpriseAI", level="INFO") as logs:
            for _ in range(self.breaker.failure_threshold):
                with self.assertRaises(self.query.LLMUnavailableError):
                    self.ask(timeout)
        self.assertEqual(self.breaker.state, "open")
        self.assertTrue(any("Devre açıldı" in line for line in logs.output))
        with self.assertRaises(CircuitOpenError):
            self.ask()
        self.search.assert_not_called()

    #Deneme e5 barajında elendi: LLM'e ulaşmadı, hak bırakılır, sıradaki soru deneme olur
    def test_trial_eliminated_by_threshold_releases_trial(self):
        self.start_half_open()
        with self.assertLogs("EnterpriseAI", level="INFO"):
            result = self.ask(chunks=[chunk(0.10)])
        self.assertEqual(result["status"], "no_result")
        self.qa_chain.assert_not_called()
        self.assertEqual(self.breaker.state, "half_open")
        with self.assertLogs("EnterpriseAI", level="INFO"):
            self.assertTrue(self.breaker.before_call())

    #BILGI_YOK hata değil: Gemini cevap verdi, devre kapanır
    def test_bilgi_yok_closes_the_circuit(self):
        self.start_half_open()
        with self.assertLogs("EnterpriseAI", level="INFO"):
            result = self.ask(lambda _: AIMessage(content=self.query.NO_ANSWER_MARKER, usage_metadata=USAGE))
        self.assertEqual(result["status"], "no_result")
        self.assertEqual(self.breaker.state, "closed")

    #Deneme beklenmeyen bir hatayla çökse de hak bırakılır (yoksa devre yarı açıkta kilitli kalırdı)
    def test_trial_crash_releases_trial(self):
        self.start_half_open()
        with self.assertLogs("EnterpriseAI", level="INFO"), self.assertRaises(RuntimeError):
            self.ask(search_error=RuntimeError("arama çöktü"))
        self.assertEqual(self.breaker.state, "half_open")
        with self.assertLogs("EnterpriseAI", level="INFO"):
            self.assertTrue(self.breaker.before_call())


#Endpoint'ler (main.py)
class CircuitEndpointTests(unittest.TestCase):

    def setUp(self):
        self.main = importlib.import_module("main")
        bypass_auth(self, self.main)
        self.client = TestClient(self.main.app)
        get_circuit_breaker.cache_clear()
        self.addCleanup(get_circuit_breaker.cache_clear)
        self.breaker = get_circuit_breaker()
        mock.patch.object(self.main, "get_status", return_value=OPEN_USAGE).start()
        self.record_usage = mock.patch.object(self.main, "record_usage").start()
        self.get_db = mock.patch.object(self.main, "get_db").start()
        self.addCleanup(mock.patch.stopall)
        self.get_db.return_value.get.return_value = {"ids": []}

    def open_breaker(self, kind):
        with self.assertLogs("EnterpriseAI", level="INFO"):
            for _ in range(self.breaker.failure_threshold):
                self.breaker.record_failure(kind)

    def ask(self):
        with self.assertLogs("EnterpriseAI", level="INFO") as logs:
            response = self.client.post("/query/", json={"question": "soru"})
        return response, logs

    #Mesaj devreyi açan hataya göre; timeout yüzünden açılmış olsa da 503 (bu istekte beklenmedi)
    def test_open_circuit_returns_503_with_message_and_retry_after(self):
        expected = {
            "quota": self.main.LLM_ERRORS["quota"][1],
            "timeout": self.main.LLM_ERRORS["server"][1],
            "connection": self.main.LLM_ERRORS["server"][1],
        }
        for kind, detail in expected.items():
            with self.subTest(kind=kind):
                get_circuit_breaker.cache_clear()
                self.breaker = get_circuit_breaker()
                self.open_breaker(kind)
                response, logs = self.ask()
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["detail"], detail)
                self.assertEqual(response.headers["Retry-After"], str(self.breaker.open_seconds))
                self.assertTrue(any("Soru reddedildi" in line for line in logs.output))
                self.record_usage.assert_not_called()

    def test_ready_stays_200_when_circuit_is_open(self):
        self.open_breaker("timeout")
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["llm_circuit"], "open")


class CircuitSettingsTests(unittest.TestCase):

    def test_values_must_be_positive(self):
        for field in ("circuit_failure_threshold", "circuit_open_seconds"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                Settings(**{field: 0})
