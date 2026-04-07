import re
import requests
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from loguru import logger
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

if TYPE_CHECKING:
    from change_detector import AlertEvent
    from sheets_client import SheetsClient
    from ai_analyzer import AiAnalyzer


def escape_md(text: str) -> str:
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!])", r"\\\1", str(text))


class TelegramNotifier:

    def __init__(self, token: str):
        self.token = token
        self.base_url = f"https://api.telegram.org/bot{token}"

    def send_message(self, chat_id: str, text: str, parse_mode: str = "MarkdownV2") -> bool:
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
        }
        try:
            response = requests.post(f"{self.base_url}/sendMessage", json=payload)
            if response.status_code == 200:
                return True
            logger.error(
                "Telegram sendMessage başarısız: status={} body={}",
                response.status_code,
                response.text,
            )
            return False
        except requests.exceptions.RequestException as exc:
            logger.error("Telegram sendMessage isteği başarısız: {}", exc)
            return False

    def send_alert(self, chat_id: str, alert: "AlertEvent", ai_summary: str) -> bool:
        ok = "📈" if alert.direction == "UP" else "📉"
        timestamp = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")

        text = (
            f"🚨 *FAİZ ALARMI*\n\n"
            f"🏦 {escape_md(alert.bank_name)} — {escape_md(alert.term_label)}\n"
            f"{ok} %{escape_md(f'{alert.old_rate:.2f}')} → %{escape_md(f'{alert.new_rate:.2f}')}\n"
            f"📊 Değişim: {escape_md(f'{alert.delta_pct:+.2f}')} puan\n\n"
            f"💡 *Analiz:*\n"
            f"{escape_md(ai_summary)}\n\n"
            f"🕐 _{escape_md(timestamp)}_"
        )
        return self.send_message(chat_id, text)

    def send_daily_summary(self, chat_id: str, summary: str, top_bank: dict) -> bool:
        tarih = escape_md(datetime.now(timezone.utc).strftime("%d.%m.%Y"))

        text = (
            f"📈 *GÜNLÜK FAİZ ÖZETİ*\n"
            f"_{tarih}_\n\n"
            f"🥇 En Yüksek: *{escape_md(top_bank.get('bank_name', ''))}* "
            f"%{escape_md(str(top_bank.get('rate_pct', '')))} "
            f"\\({escape_md(top_bank.get('term_label', ''))}\\)\n\n"
            f"{escape_md(summary)}"
        )
        return self.send_message(chat_id, text)

    def send_to_all(self, chat_ids: list[str], text: str) -> int:
        success_count = 0
        for chat_id in chat_ids:
            if self.send_message(chat_id, text):
                success_count += 1
            else:
                logger.error("Mesaj gönderilemedi: chat_id={}", chat_id)
        return success_count


class TelegramCommandHandler:

    def __init__(
        self,
        token: str,
        sheets: "SheetsClient",
        ai: "AiAnalyzer",
        notifier: TelegramNotifier,
    ):
        self.sheets = sheets
        self.ai = ai
        self.notifier = notifier
        self.app = ApplicationBuilder().token(token).build()
        self.app.add_handler(CommandHandler("guncel_durum", self.cmd_guncel_durum))
        self.app.add_handler(CommandHandler("en_yuksek", self.cmd_en_yuksek))
        self.app.add_handler(CommandHandler("trend", self.cmd_trend))
        self.app.add_handler(CommandHandler("yardim", self.cmd_yardim))

    async def cmd_guncel_durum(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            all_records = self.sheets.ws_rates.get_all_records()
            recent = all_records[-10:] if len(all_records) >= 10 else all_records
            summary = self.ai.analyze_daily_summary(recent)
            top_bank = {}
            if recent:
                top = max(recent, key=lambda r: float(r.get("rate_pct", 0)))
                top_bank = {
                    "bank_name": top.get("bank_name", ""),
                    "rate_pct": top.get("rate_pct", ""),
                    "term_label": top.get("term_label", ""),
                }
            self.notifier.send_daily_summary(str(update.effective_chat.id), summary, top_bank)
        except Exception as exc:
            logger.error("cmd_guncel_durum hatası: {}", exc)
            await update.message.reply_text("Veriler alınırken bir hata oluştu.")

    async def cmd_en_yuksek(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            all_records = self.sheets.ws_rates.get_all_records()
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            today_records = [
                r for r in all_records if today_str in str(r.get("scraped_at", ""))
            ]
            source = today_records if today_records else all_records
            if not source:
                await update.message.reply_text("Henüz kayıt bulunamadı.")
                return
            top = max(source, key=lambda r: float(r.get("rate_pct", 0)))
            await update.message.reply_text(
                f"🥇 En yüksek: {top.get('bank_name')} %{top.get('rate_pct')} ({top.get('term_label')})"
            )
        except Exception as exc:
            logger.error("cmd_en_yuksek hatası: {}", exc)
            await update.message.reply_text("Veriler alınırken bir hata oluştu.")

    async def cmd_trend(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            all_records = self.sheets.ws_rates.get_all_records()
            now = datetime.now(timezone.utc)
            bank_latest: dict[str, dict] = {}
            for record in all_records:
                scraped_at_str = str(record.get("scraped_at", ""))
                try:
                    scraped_date = datetime.fromisoformat(scraped_at_str.replace("Z", "+00:00"))
                except ValueError:
                    try:
                        scraped_date = datetime.strptime(
                            scraped_at_str[:10], "%Y-%m-%d"
                        ).replace(tzinfo=timezone.utc)
                    except ValueError:
                        continue
                if (now - scraped_date).days <= 7:
                    bank_key = f"{record.get('bank_name', '')} ({record.get('term_label', '')})"
                    bank_latest[bank_key] = record

            if not bank_latest:
                await update.message.reply_text("Son 7 günde kayıt bulunamadı.")
                return

            lines = ["Banka                          | Oran"]
            lines.append("-" * 38)
            for bank_key, record in sorted(bank_latest.items()):
                lines.append(f"{bank_key:<30} | %{record.get('rate_pct', '?')}")

            table_text = "```\n" + "\n".join(lines) + "\n```"
            await update.message.reply_text(table_text, parse_mode="MarkdownV2")
        except Exception as exc:
            logger.error("cmd_trend hatası: {}", exc)
            await update.message.reply_text("Trend verisi alınırken bir hata oluştu.")

    async def cmd_yardim(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        text = (
            "📋 *RateScanner Bot — Komut Listesi*\n\n"
            "/guncel\\_durum — Son faiz oranlarının AI özetini gösterir\n"
            "/en\\_yuksek — Bugünün en yüksek faiz oranını gösterir\n"
            "/trend — Son 7 günlük banka bazında faiz tablosu\n"
            "/yardim — Bu yardım mesajını gösterir"
        )
        await update.message.reply_text(text, parse_mode="MarkdownV2")

    def run_polling(self):
        logger.info("Telegram bot polling başladı")
        self.app.run_polling()
