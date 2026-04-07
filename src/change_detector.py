from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger

from sheets_client import SheetsClient

if TYPE_CHECKING:
    from scraper import BankRateResult


@dataclass
class AlertEvent:
    bank_name: str
    term_label: str
    old_rate: float
    new_rate: float
    delta_pct: float   # işaretli: +0.25 veya -0.50
    direction: str     # "UP" veya "DOWN"


def detect_changes(
    results: list,
    sheets: SheetsClient,
    threshold_pct: float = 0.25,
) -> list[AlertEvent]:
    alerts: list[AlertEvent] = []

    for result in results:
        if not result.success:
            continue
        if result.rate_pct is None:
            continue

        old_rate: float | None = sheets.get_last_rate(result.bank_name, result.term_label)

        if old_rate is None:
            logger.info(f"İlk kayıt: {result.bank_name} / {result.term_label}")
            continue

        delta: float = round(result.rate_pct - old_rate, 4)

        if abs(delta) >= threshold_pct:
            direction: str = "UP" if delta > 0 else "DOWN"
            event = AlertEvent(
                bank_name=result.bank_name,
                term_label=result.term_label,
                old_rate=old_rate,
                new_rate=result.rate_pct,
                delta_pct=delta,
                direction=direction,
            )
            alerts.append(event)
            logger.warning(
                f"Alert: {result.bank_name} {old_rate}% -> {result.rate_pct}% ({delta:+.2f} puan)"
            )

    return alerts


def prepare_rate_rows(
    results: list,
    alerts: list[AlertEvent],
    run_id: str,
) -> list[dict]:
    alert_index: dict[tuple[str, str], float] = {
        (a.bank_name, a.term_label): a.delta_pct for a in alerts
    }

    rows: list[dict] = []
    for result in results:
        if not result.success:
            continue
        change_pct: float = alert_index.get((result.bank_name, result.term_label), 0.0)
        rows.append(
            {
                "scraped_at": result.scraped_at,
                "bank_name":  result.bank_name,
                "term_label": result.term_label,
                "rate_pct":   result.rate_pct,
                "change_pct": change_pct,
                "ai_summary": "",
                "run_id":     run_id,
            }
        )
    return rows
