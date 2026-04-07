import time

import gspread
from google.oauth2.service_account import Credentials
from loguru import logger

from config_loader import Config

SCOPES = [
    "https://spreadsheets.google.com/feeds",
    "https://www.googleapis.com/auth/drive",
]

_RATES_COLS  = ["scraped_at", "bank_name", "term_label", "rate_pct", "change_pct", "ai_summary", "run_id"]
_ALERTS_COLS = ["alerted_at", "bank_name", "term_label", "old_rate", "new_rate", "delta_pct", "telegram_sent"]
_CONFIG_COLS = ["bank_name", "url", "term_label", "threshold_pct", "is_active", "chat_id", "added_at"]


class SheetsClient:
    def __init__(self, config: Config) -> None:
        try:
            creds: Credentials = Credentials.from_service_account_info(
                config.google_credentials, scopes=SCOPES
            )
            client: gspread.Client = gspread.authorize(creds)
            self._spreadsheet: gspread.Spreadsheet = client.open_by_key(config.google_sheets_id)
            self.ws_config: gspread.Worksheet = self._spreadsheet.worksheet("config")
            self.ws_rates:  gspread.Worksheet = self._spreadsheet.worksheet("rates_data")
            self.ws_alerts: gspread.Worksheet = self._spreadsheet.worksheet("alert_log")
            logger.info("Google Sheets bağlantısı kuruldu.")
        except Exception as exc:
            logger.error(f"Google Sheets bağlantı hatası: {exc}")
            raise

    def get_active_banks(self) -> list[dict]:
        try:
            records: list[dict] = self.ws_config.get_all_records()
            active = [
                row for row in records
                if row.get("is_active") in ("TRUE", True)
            ]
            logger.debug(f"{len(active)} aktif banka bulundu.")
            return active
        except Exception as exc:
            logger.error(f"get_active_banks hatası: {exc}")
            return []

    def get_last_rate(self, bank_name: str, term_label: str) -> float | None:
        try:
            records: list[dict] = self.ws_rates.get_all_records()
            matches = [
                r for r in records
                if r.get("bank_name") == bank_name and r.get("term_label") == term_label
            ]
            if not matches:
                return None
            matches.sort(key=lambda r: str(r.get("scraped_at", "")))
            return float(matches[-1]["rate_pct"])
        except Exception as exc:
            logger.error(f"get_last_rate hatası ({bank_name}, {term_label}): {exc}")
            return None

    def write_rates(self, rows: list[dict]) -> None:
        if not rows:
            logger.debug("write_rates: yazılacak satır yok.")
            return
        matrix: list[list] = [
            [row.get(col, "") for col in _RATES_COLS]
            for row in rows
        ]
        self._retry_api_call(self.ws_rates.append_rows, matrix)
        logger.info(f"{len(matrix)} satır rates_data'ya yazıldı.")

    def write_alert(self, alert: dict) -> None:
        row: list = [alert.get(col, "") for col in _ALERTS_COLS]
        self._retry_api_call(self.ws_alerts.append_row, row)
        logger.info(f"Alert kaydedildi: {alert.get('bank_name')} / {alert.get('term_label')}")

    def update_ai_summary(self, bank_name: str, scraped_at: str, summary: str) -> None:
        try:
            all_values: list[list] = self.ws_rates.get_all_values()
            for idx, row in enumerate(all_values):
                if len(row) > 1 and row[0] == scraped_at and row[1] == bank_name:
                    row_number: int = idx + 1  # gspread 1-indexed
                    self.ws_rates.update_cell(row_number, 6, summary)
                    logger.info(f"ai_summary güncellendi: {bank_name} @ {scraped_at}")
                    return
            logger.warning(
                f"update_ai_summary: satır bulunamadı — bank_name={bank_name}, scraped_at={scraped_at}"
            )
        except Exception as exc:
            logger.error(f"update_ai_summary hatası: {exc}")

    def setup_headers(self) -> None:
        self._write_header_if_empty(self.ws_config, _CONFIG_COLS)
        self._write_header_if_empty(self.ws_rates,  _RATES_COLS)
        self._write_header_if_empty(self.ws_alerts, _ALERTS_COLS)
        logger.info("setup_headers tamamlandı.")

    def _retry_api_call(self, func, *args, **kwargs):
        delays = [1, 2]
        for attempt, delay in enumerate(delays, start=1):
            try:
                return func(*args, **kwargs)
            except gspread.exceptions.APIError as exc:
                logger.warning(f"APIError (deneme {attempt}/3): {exc} — {delay}s beklenecek.")
                time.sleep(delay)
        try:
            return func(*args, **kwargs)
        except gspread.exceptions.APIError as exc:
            logger.error(f"APIError: 3 denemede başarısız oldu: {exc}")
            raise

    def _write_header_if_empty(self, ws: gspread.Worksheet, headers: list[str]) -> None:
        try:
            a1_value: str = ws.acell("A1").value
            if not a1_value:
                ws.append_row(headers)
                logger.info(f"'{ws.title}' sayfasına header yazıldı.")
            else:
                logger.debug(f"'{ws.title}' sayfası zaten dolu, header atlandı.")
        except Exception as exc:
            logger.error(f"_write_header_if_empty hatası ({ws.title}): {exc}")
