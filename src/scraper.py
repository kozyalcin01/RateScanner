from dataclasses import dataclass
from datetime import datetime, timezone
import random
import re
import time
import asyncio
from loguru import logger
from bs4 import BeautifulSoup
from DrissionPage import ChromiumPage, ChromiumOptions


@dataclass
class BankRateResult:
    bank_name: str
    url: str
    term_label: str
    rate_pct: float | None
    scraped_at: str  # ISO 8601 UTC
    success: bool
    error_msg: str | None = None


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_max_rate(text: str) -> float | None:
    """
    Sayfadaki tüm % içeren sayısal değerleri bulur, en yükseğini döndürür.
    Binlik ayraç içeren sayıları (25.000, 50.000 gibi) filtreler.
    Desteklenen formatlar: %45,50 | %45.50 | 45,50% | 45.50% | 45%
    """
    candidates = []

    # Format 1: %45,50 veya %45.50 (başta % işareti, ondalıklı)
    for m in re.finditer(r"%\s*(\d{1,3})[,\.](\d{1,2})(?!\d)", text):
        value = int(m.group(1)) + int(m.group(2).ljust(2, "0")) / 100
        if 1.0 <= value <= 99.99:
            candidates.append(value)

    # Format 2: 45,50% veya 45.50% (sonda % işareti, ondalıklı)
    for m in re.finditer(r"(?<!\d)(\d{1,3})[,\.](\d{1,2})\s*%", text):
        value = int(m.group(1)) + int(m.group(2).ljust(2, "0")) / 100
        if 1.0 <= value <= 99.99:
            candidates.append(value)

    # Format 3: 45% (sonda % işareti, tam sayı — binlik ayraç olmayan)
    # Negatif lookbehind: öncesinde nokta/virgü+rakam olmasın (25.000 gibi)
    for m in re.finditer(r"(?<![,\.\d])(\d{1,2})\s*%", text):
        value = float(m.group(1))
        if 1.0 <= value <= 99.0:
            candidates.append(value)

    if not candidates:
        return None
    return max(candidates)


class DrissionPageScraper:
    def __init__(self):
        options = ChromiumOptions()
        options.headless(True)
        options.set_argument("--no-sandbox")
        options.set_argument("--disable-gpu")
        options.set_argument("--disable-dev-shm-usage")
        options.set_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
        options.set_timeouts(base=30)
        self.page = ChromiumPage(addr_or_opts=options)

    def scrape_bank(self, bank_config: dict) -> BankRateResult:
        bank_name = bank_config["bank_name"]
        url = bank_config["url"]
        term_label = bank_config["term_label"]
        logger.info(f"Scraping: {bank_name} — {url}")
        try:
            self.page.get(url)
            self.page.wait(5)
            html = self.page.html
            rate_pct = _parse_max_rate(BeautifulSoup(html, "html.parser").get_text())
            if rate_pct is not None:
                logger.success(f"✓ {bank_name}: %{rate_pct}")
                return BankRateResult(
                    bank_name=bank_name, url=url, term_label=term_label,
                    rate_pct=rate_pct, scraped_at=now_utc(), success=True,
                )
            else:
                logger.warning(f"⚠ {bank_name}: oran bulunamadı, fallback deneniyor")
                return BankRateResult(
                    bank_name=bank_name, url=url, term_label=term_label,
                    rate_pct=None, scraped_at=now_utc(), success=False,
                    error_msg="Oran bulunamadı",
                )
        except Exception as e:
            logger.error(f"✗ {bank_name}: {e}")
            return BankRateResult(
                bank_name=bank_name, url=url, term_label=term_label,
                rate_pct=None, scraped_at=now_utc(), success=False,
                error_msg=str(e),
            )
        finally:
            self.page.get("about:blank")

    def scrape_all(self, bank_configs: list[dict]) -> list[BankRateResult]:
        results = []
        for i, bank_config in enumerate(bank_configs):
            results.append(self.scrape_bank(bank_config))
            if i < len(bank_configs) - 1:
                time.sleep(random.uniform(2, 5))
        return results

    def close(self):
        try:
            self.page.quit()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


class NodriverScraper:
    def scrape_bank(self, bank_config: dict) -> BankRateResult:
        import nodriver as uc

        bank_name = bank_config["bank_name"]
        url = bank_config["url"]
        term_label = bank_config["term_label"]
        logger.info(f"Scraping (nodriver): {bank_name} — {url}")

        async def _async_scrape() -> BankRateResult:
            try:
                browser = await uc.start()
                page = await browser.get(url)
                await asyncio.sleep(4)
                html = await page.get_content()
                browser.stop()
                if isinstance(html, bytes):
                    html = html.decode("utf-8", errors="ignore")
                rate_pct = _parse_max_rate(BeautifulSoup(html, "html.parser").get_text())
                if rate_pct is not None:
                    logger.success(f"✓ {bank_name}: %{rate_pct}")
                    return BankRateResult(
                        bank_name=bank_name, url=url, term_label=term_label,
                        rate_pct=rate_pct, scraped_at=now_utc(), success=True,
                    )
                else:
                    logger.warning(f"⚠ {bank_name}: oran bulunamadı")
                    return BankRateResult(
                        bank_name=bank_name, url=url, term_label=term_label,
                        rate_pct=None, scraped_at=now_utc(), success=False,
                        error_msg="Oran bulunamadı",
                    )
            except Exception as e:
                logger.error(f"✗ {bank_name}: {e}")
                return BankRateResult(
                    bank_name=bank_name, url=url, term_label=term_label,
                    rate_pct=None, scraped_at=now_utc(), success=False,
                    error_msg=str(e),
                )

        return asyncio.run(_async_scrape())


def _requests_fallback(bank_config: dict) -> BankRateResult:
    """requests ile basit HTTP fallback — JS render gerekmeyenler için."""
    import requests as req
    bank_name = bank_config["bank_name"]
    url = bank_config["url"]
    term_label = bank_config["term_label"]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "tr-TR,tr;q=0.9",
    }
    try:
        r = req.get(url, headers=headers, timeout=15)
        r.encoding = r.apparent_encoding or "utf-8"
        text = BeautifulSoup(r.text, "html.parser").get_text()
        rate_pct = _parse_max_rate(text)
        if rate_pct is not None:
            logger.success(f"✓ {bank_name}: %{rate_pct} (requests)")
            return BankRateResult(
                bank_name=bank_name, url=url, term_label=term_label,
                rate_pct=rate_pct, scraped_at=now_utc(), success=True,
            )
    except Exception as e:
        logger.warning(f"⚠ {bank_name}: requests fallback başarısız ({e})")
    return BankRateResult(
        bank_name=bank_name, url=url, term_label=term_label,
        rate_pct=None, scraped_at=now_utc(), success=False,
        error_msg="requests fallback başarısız",
    )


def scrape_with_fallback(bank_config: dict) -> BankRateResult:
    bank_name = bank_config["bank_name"]
    url = bank_config["url"]
    term_label = bank_config["term_label"]

    # 1. DrissionPage (JS render, anti-bot)
    try:
        with DrissionPageScraper() as scraper:
            result = scraper.scrape_bank(bank_config)
        if result.success and result.rate_pct is not None:
            logger.info(f"DrissionPage kullanıldı: {bank_name}")
            return result
    except Exception as e:
        logger.warning(f"⚠ {bank_name}: DrissionPage başarısız ({e})")

    # 2. requests (basit HTTP, encoding sorunları olmadan)
    result = _requests_fallback(bank_config)
    if result.success and result.rate_pct is not None:
        return result

    logger.error(f"✗ {bank_name}: Tüm scraper'lar başarısız")
    return BankRateResult(
        bank_name=bank_name, url=url, term_label=term_label,
        rate_pct=None, scraped_at=now_utc(), success=False,
        error_msg="Tüm scraper'lar başarısız",
    )
