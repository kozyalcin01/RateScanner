import time
from typing import TYPE_CHECKING
from loguru import logger
from groq import Groq, RateLimitError

if TYPE_CHECKING:
    from change_detector import AlertEvent

SYSTEM_PROMPT = """SEN Türkiye mevduat faizi konusunda uzman bir finans analistisin.
Kısa, net, aksiyon alınabilir Türkçe yorumlar üret.
Spekülatif olma — sadece verilen veriyi yorumla.
Maksimum 3 madde, her madde 1 cümle. Emoji kullan."""


class AiAnalyzer:

    def __init__(self, api_key: str, max_tokens: int = 400):
        self.client = Groq(api_key=api_key)
        self.model = "qwen/qwen3-32b"
        self.max_tokens = max_tokens

    def analyze_change(self, alert: "AlertEvent", recent_rates: list[dict]) -> str:
        tablo = "\n".join(
            [f"{r['scraped_at'][:10]} | %{r['rate_pct']}" for r in recent_rates[-7:]]
        )
        prompt = f"""Banka: {alert.bank_name} | Vade: {alert.term_label}
Değişim: %{alert.old_rate} → %{alert.new_rate} ({alert.delta_pct:+.2f} puan) | Yön: {alert.direction}

Son 7 gün:
{tablo}

Analiz et (3 madde):
1. Bu değişim önemli mi?
2. Trend yönü ne?
3. Yatırımcı için kısa öneri?"""
        try:
            return self._call_api(system=SYSTEM_PROMPT, user=prompt, max_tokens=400)
        except Exception:
            return self._fallback_alert_text(alert)

    def analyze_daily_summary(self, all_rates: list[dict]) -> str:
        tablo = "\n".join(
            [
                f"{r['bank_name']} | {r['term_label']} | %{r['rate_pct']} | {r.get('change_pct', 0):+.2f}"
                for r in all_rates
            ]
        )
        prompt = f"""Bugünkü mevduat faiz oranları:
{tablo}

Özet (3 madde):
1. En yüksek faiz hangi bankada?
2. Genel piyasa yönü (7 günlük trend)?
3. Dikkat çeken bir hareket var mı?"""
        try:
            return self._call_api(system=SYSTEM_PROMPT, user=prompt, max_tokens=400)
        except Exception:
            return self._fallback_summary_text(all_rates)

    def _call_api(self, system: str, user: str, max_tokens: int) -> str:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.3,
                max_tokens=max_tokens,
            )
        except RateLimitError:
            logger.warning("Rate limit, 60s bekleniyor")
            time.sleep(60)
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=0.3,
                max_tokens=max_tokens,
            )
        except Exception as e:
            logger.error(str(e))
            raise

        usage = response.usage
        logger.info(
            f"Groq kullanım — input: {usage.prompt_tokens} token, output: {usage.completion_tokens} token"
        )
        import re
        content = response.choices[0].message.content
        # Qwen3 chain-of-thought bloklarını temizle
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        return content

    def _fallback_alert_text(self, alert: "AlertEvent") -> str:
        return f"⚠️ {alert.bank_name}: %{alert.old_rate} → %{alert.new_rate} ({alert.delta_pct:+.2f} puan) | {alert.direction}"

    def _fallback_summary_text(self, rates: list[dict]) -> str:
        best = max(rates, key=lambda r: r["rate_pct"])
        return f"📊 En yüksek: {best['bank_name']} %{best['rate_pct']} ({best['term_label']})"
