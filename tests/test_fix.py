"""
Тест исправления «ИИ не ответил».
Проверяет, что при недоступном/выключенном ИИ пользователь НИКОГДА не
получает пустой экран, а видит найденные пункты + понятную причину.
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from normai.llm.client import LLMClient, LLMConnectionError, LLMNotConfigured
from normai.rag import ask
from normai.search import SearchBackend, demo_clauses


def _backend():
    return SearchBackend(demo_clauses())


def test_no_llm_shows_clauses_and_reason():
    res = ask("уклон трубопровода тепловой сети", _backend(), llm=None, llm_enabled=False)
    assert res.fallback is True
    assert res.reason  # есть понятная причина
    assert res.clauses  # и найденные пункты
    assert res.has_answer is False
    print("[OK] без ИИ: fallback+причина+пункты ->", res.reason[:50])


def test_llm_connection_error_falls_back():
    # endpoint указан, но сервер не запущен -> ConnectionError, НЕ "ИИ не ответил"
    dead = LLMClient(endpoint="http://127.0.0.1:9/v1", model="x", timeout=2, max_retries=0)
    res = ask("уклон трубопровода тепловой сети", _backend(), llm=dead, llm_enabled=True)
    assert res.fallback is True
    assert res.has_answer is False
    assert res.clauses
    assert "недоступен" in res.reason.lower() or "сервер" in res.reason.lower()
    print("[OK] сервер не запущен ->", res.reason[:60])


def test_llm_disabled_no_endpoint():
    dead = LLMClient(endpoint="", model="")  # не сконфигурирован
    res = ask("уклон трубопровода тепловой сети", _backend(), llm=dead, llm_enabled=True)
    assert res.fallback is True
    assert isinstance(res.reason, str) and res.reason
    print("[OK] endpoint пуст ->", res.reason[:60])


def test_search_finds_thermal_clauses():
    res = ask("уклон трубопровода тепловой сети", _backend(), llm=None, llm_enabled=False)
    nums = {c.number for c in res.clauses}
    assert "7.4" in nums  # пункт об уклоне
    print("[OK] поиск нашёл пункт 7.4 (уклон)")


if __name__ == "__main__":
    test_no_llm_shows_clauses_and_reason()
    test_llm_connection_error_falls_back()
    test_llm_disabled_no_endpoint()
    test_search_finds_thermal_clauses()
    print("\nВсе проверки пройдены: «ИИ не ответил» больше не появляется как тупик.")
