from dataclasses import dataclass
from datetime import datetime, timezone
import random
import time
import re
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
            self.page.wait(2)
            html = self.page.html
            rate_pct = self._extract_rate(html)
            if rate_pct is not None:
                logger.success(f"✓ {bank_name}: %{rate_pct}")
                return BankRateResult(
                    bank_name=bank_name,
                    url=url,
                    term_label=term_label,
                    rate_pct=rate_pct,
                    scraped_at=now_utc(),
                    success=True,
                )
            else:
                logger.warning(f"⚠ {bank_name}: oran bulunamadı, fallback deneniyor")
                return BankRateResult(
                    bank_name=bank_name,
                    url=url,
                    term_label=term_label,
                    rate_pct=None,
                    scraped_at=now_utc(),
                    success=False,
                    error_msg="Oran bulunamadı",
                )
        except Exception as e:
            error_msg = str(e)
            logger.error(f"✗ {bank_name}: {error_msg}")
            return BankRateResult(
                bank_name=bank_name,
                url=url,
                term_label=term_label,
                rate_pct=None,
                scraped_at=now_utc(),
                success=False,
                error_msg=error_msg,
            )
        finally:
            self.page.get("about:blank")

    def _extract_rate(self, html: str) -> float | None:
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text()
        matches = re.findall(r"(\d{1,3})[,\.](\d{2})\s*%", text)
        candidates = []
        for g1, g2 in matches:
            value = int(g1) + int(g2) / 100
            if 20.0 <= value <= 99.99:
                candidates.append(value)
        if not candidates:
            return None
        return max(candidates)

    def scrape_all(self, bank_configs: list[dict]) -> list[BankRateResult]:
        results = []
        for i, bank_config in enumerate(bank_configs):
            result = self.scrape_bank(bank_config)
            results.append(result)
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
                rate_pct = self._extract_rate_from_html(html)
                if rate_pct is not None:
                    logger.success(f"✓ {bank_name}: %{rate_pct}")
                    return BankRateResult(
                        bank_name=bank_name,
                        url=url,
                        term_label=term_label,
                        rate_pct=rate_pct,
                        scraped_at=now_utc(),
                        success=True,
                    )
                else:
                    logger.warning(f"⚠ {bank_name}: oran bulunamadı")
                    return BankRateResult(
                        bank_name=bank_name,
                        url=url,
                        term_label=term_label,
                        rate_pct=None,
                        scraped_at=now_utc(),
                        success=False,
                        error_msg="Oran bulunamadı",
                    )
            except Exception as e:
                error_msg = str(e)
                logger.error(f"✗ {bank_name}: {error_msg}")
                return BankRateResult(
                    bank_name=bank_name,
                    url=url,
                    term_label=term_label,
                    rate_pct=None,
                    scraped_at=now_utc(),
                    success=False,
                    error_msg=error_msg,
                )

        return asyncio.run(_async_scrape())

    def _extract_rate_from_html(self, html: str) -> float | None:
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text()
        matches = re.findall(r"(\d{1,3})[,\.](\d{2})\s*%", text)
        candidates = []
        for g1, g2 in matches:
            value = int(g1) + int(g2) / 100
            if 20.0 <= value <= 99.99:
                candidates.append(value)
        if not candidates:
            return None
        return max(candidates)


def scrape_with_fallback(bank_config: dict) -> BankRateResult:
    bank_name = bank_config["bank_name"]
    url = bank_config["url"]
    term_label = bank_config["term_label"]

    try:
        with DrissionPageScraper() as scraper:
            result = scraper.scrape_bank(bank_config)
        if result.success and result.rate_pct is not None:
            logger.info(f"DrissionPage scraper kullanıldı: {bank_name}")
            return result
    except Exception as e:
        logger.warning(f"⚠ {bank_name}: DrissionPage başarısız ({e}), nodriver deneniyor")

    try:
        result = NodriverScraper().scrape_bank(bank_config)
        if result.success and result.rate_pct is not None:
            logger.info(f"Nodriver scraper kullanıldı: {bank_name}")
            return result
    except Exception as e:
        logger.warning(f"⚠ {bank_name}: Nodriver da başarısız ({e})")

    logger.error(f"✗ {bank_name}: Her iki scraper da başarısız")
    return BankRateResult(
        bank_name=bank_name,
        url=url,
        term_label=term_label,
        rate_pct=None,
        scraped_at=now_utc(),
        success=False,
        error_msg="Her iki scraper da başarısız",
    )
