import argparse
import os
import sys
import time
from datetime import datetime, timezone

from loguru import logger

from config_loader import load_config
from scraper import scrape_with_fallback
from sheets_client import SheetsClient
from change_detector import detect_changes, prepare_rate_rows
from ai_analyzer import AiAnalyzer
from telegram_bot import TelegramNotifier, TelegramCommandHandler

logger.remove()
logger.add(
    sys.stderr,
    format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
    level="INFO",
)
logger.add(
    "logs/rateScanner_{time:YYYY-MM-DD}.log",
    rotation="1 day",
    retention="7 days",
    level="DEBUG",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RateScanner")
    parser.add_argument(
        "--mode",
        choices=["scrape", "on_demand", "bot"],
        default="scrape",
    )
    return parser.parse_args()


def run_scrape(config, sheets: SheetsClient, ai: AiAnalyzer, notifier: TelegramNotifier) -> None:
    run_id: str = os.environ.get("GITHUB_RUN_ID", f"local-{int(time.time())}")

    try:
        bank_configs: list[dict] = sheets.get_active_banks()
    except Exception as e:
        logger.error(f"Aktif bankalar alınamadı: {e}")
        return

    if not bank_configs:
        logger.warning("Aktif banka bulunamadı")
        return

    logger.info(f"{len(bank_configs)} aktif banka scrape edilecek")

    results = []
    for bank_config in bank_configs:
        try:
            result = scrape_with_fallback(bank_config)
            results.append(result)
        except Exception as e:
            logger.error(f"Scrape hatası [{bank_config.get('bank_name', '?')}]: {e}")

    try:
        alerts = detect_changes(results, sheets, config.alert_threshold_pct)
        logger.info(f"{len(alerts)} alert tespit edildi")
    except Exception as e:
        logger.error(f"Değişiklik tespiti hatası: {e}")
        alerts = []

    try:
        rows = prepare_rate_rows(results, alerts, run_id)
        sheets.write_rates(rows)
    except Exception as e:
        logger.error(f"Rate satırları yazılamadı: {e}")

    seven_days_ago = datetime.now(timezone.utc).timestamp() - 7 * 24 * 3600

    for alert in alerts:
        try:
            all_records: list[dict] = sheets.ws_rates.get_all_records()
            recent_rates: list[dict] = []
            for rec in all_records:
                scraped_at_str = rec.get("scraped_at", "")
                if rec.get("bank_name") == alert.bank_name and scraped_at_str:
                    try:
                        ts = datetime.fromisoformat(scraped_at_str).timestamp()
                        if ts >= seven_days_ago:
                            recent_rates.append(rec)
                    except Exception:
                        pass
        except Exception as e:
            logger.error(f"Son kayıtlar alınamadı [{alert.bank_name}]: {e}")
            recent_rates = []

        ai_summary: str = ""
        try:
            ai_summary = ai.analyze_change(alert, recent_rates)
        except Exception as e:
            logger.error(f"AI analizi başarısız [{alert.bank_name}]: {e}")

        scraped_at_for_bank: str = ""
        try:
            for r in results:
                if getattr(r, "bank_name", None) == alert.bank_name:
                    scraped_at_for_bank = getattr(r, "scraped_at", "")
                    break
            sheets.update_ai_summary(alert.bank_name, scraped_at_for_bank, ai_summary)
        except Exception as e:
            logger.error(f"AI özeti güncellenemedi [{alert.bank_name}]: {e}")

        try:
            sheets.write_alert(
                {
                    "alerted_at": datetime.now(timezone.utc).isoformat(),
                    "bank_name": alert.bank_name,
                    "term_label": alert.term_label,
                    "old_rate": alert.old_rate,
                    "new_rate": alert.new_rate,
                    "delta_pct": alert.delta_pct,
                    "telegram_sent": False,
                }
            )
        except Exception as e:
            logger.error(f"Alert yazılamadı [{alert.bank_name}]: {e}")

        chat_ids: list[str] = list(
            {
                b.get("chat_id", "")
                for b in bank_configs
                if b.get("bank_name") == alert.bank_name and b.get("chat_id", "")
            }
        )

        for chat_id in chat_ids:
            try:
                sent = notifier.send_alert(chat_id, alert, ai_summary)
                if sent:
                    logger.info(f"Telegram alert gönderildi → {chat_id} [{alert.bank_name}]")
                else:
                    logger.warning(f"Telegram alert gönderilemedi → {chat_id} [{alert.bank_name}]")
            except Exception as e:
                logger.error(f"Telegram alert hatası [{alert.bank_name}] → {chat_id}: {e}")

    logger.info(f"Tamamlandı — {len(results)} tarandı, {len(alerts)} alert")


def run_on_demand(config, sheets: SheetsClient, ai: AiAnalyzer, notifier: TelegramNotifier) -> None:
    run_scrape(config, sheets, ai, notifier)

    try:
        all_records: list[dict] = sheets.ws_rates.get_all_records()
        today_str: str = datetime.now(timezone.utc).date().isoformat()
        filtered_records: list[dict] = [
            r for r in all_records if today_str in r.get("scraped_at", "")
        ]
        if not filtered_records:
            filtered_records = all_records[-20:] if len(all_records) >= 20 else all_records
    except Exception as e:
        logger.error(f"Kayıtlar alınamadı (günlük özet): {e}")
        return

    try:
        summary: str = ai.analyze_daily_summary(filtered_records)
    except Exception as e:
        logger.error(f"Günlük özet AI analizi başarısız: {e}")
        summary = ""

    top_bank_dict: dict = {}
    try:
        if filtered_records:
            top_record = max(
                filtered_records,
                key=lambda r: float(r.get("rate_pct", 0) or 0),
            )
            top_bank_dict = {
                "bank_name": top_record.get("bank_name", ""),
                "rate_pct": top_record.get("rate_pct", ""),
                "term_label": top_record.get("term_label", ""),
            }
    except Exception as e:
        logger.error(f"En yüksek banka tespit edilemedi: {e}")

    try:
        bank_configs: list[dict] = sheets.get_active_banks()
        chat_ids: list[str] = list(
            {b.get("chat_id", "") for b in bank_configs if b.get("chat_id", "")}
        )
    except Exception as e:
        logger.error(f"Chat ID'ler alınamadı: {e}")
        chat_ids = []

    for chat_id in chat_ids:
        try:
            notifier.send_daily_summary(chat_id, summary, top_bank_dict)
        except Exception as e:
            logger.error(f"Günlük özet gönderilemedi → {chat_id}: {e}")


def run_bot(config, sheets: SheetsClient, ai: AiAnalyzer, notifier: TelegramNotifier) -> None:
    handler = TelegramCommandHandler(
        token=config.telegram_bot_token,
        sheets=sheets,
        ai=ai,
        notifier=notifier,
    )
    handler.run_polling()


def main() -> None:
    args = parse_args()
    start = time.time()
    logger.info(f"=== RateScanner başlıyor | Mode: {args.mode} ===")

    try:
        config = load_config()
    except ValueError as e:
        logger.error(f"Config hatası: {e}")
        sys.exit(1)

    try:
        sheets = SheetsClient(config)
        sheets.setup_headers()
    except Exception as e:
        logger.error(f"Sheets bağlantı hatası: {e}")
        sys.exit(1)

    ai = AiAnalyzer(api_key=config.groq_api_key)
    notifier = TelegramNotifier(token=config.telegram_bot_token)

    try:
        if args.mode == "scrape":
            run_scrape(config, sheets, ai, notifier)
        elif args.mode == "on_demand":
            run_on_demand(config, sheets, ai, notifier)
        elif args.mode == "bot":
            run_bot(config, sheets, ai, notifier)
    except Exception as e:
        logger.error(f"Beklenmeyen hata: {e}")
        sys.exit(1)

    elapsed = time.time() - start
    logger.info(f"=== Tamamlandı | Süre: {elapsed:.1f}s ===")


if __name__ == "__main__":
    main()
