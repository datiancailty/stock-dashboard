#!/usr/bin/env python3
"""Synchronize Part 4 dividend notices from the official Eastmoney notice index.

This is a trusted local/private worker.  It deliberately does not use GitHub
Pages, GitHub Actions, browser storage, an LLM, or a public ``live`` JSON
artifact as the Part 4 source of truth.

Primary source:
  Eastmoney's public company-announcement index, paginated per current private
  watchlist code.  Every page in the requested window must be fetched before a
  sync can write.  Incomplete coverage fails closed and leaves private data
  unchanged.

Authentication reuses the already configured local private Worker session:
refresh token stays in macOS Keychain and this script prints only aggregate,
sanitary status.  It never calls Codex and cannot trade.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import dashboard_private_session
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from dashboard_http import SyncError, safe_curl_json

ROOT = Path(__file__).resolve().parents[1]
NOTICE_API = "https://np-anotice-stock.eastmoney.com/api/security/ann"
BEIJING = ZoneInfo("Asia/Shanghai")
NOTICE_PAGE_SIZE = 100
MAX_PAGES_PER_STOCK = 200
MAX_PARALLEL_NOTICE_REQUESTS = 3
PART4_WRITER_KEYCHAIN_SERVICE = "com.datiancailty.stock-dashboard.part4-writer-v1"
PART4_WRITER_SECRET_BYTES = 32
CODE_RE = re.compile(r"^\d{6}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ART_CODE_RE = re.compile(r"^AN\d{12,32}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")

# Title and official-column matching is intentionally narrow.  A generic annual
# report or board resolution alone does not become a dividend notice.
DIVIDEND_TITLE_TERMS = (
    "分红",
    "利润分配",
    "利润分派",
    "权益分派",
    "派息",
    "派发现金",
    "现金红利",
    "现金股利",
    "股利分配",
)
DIVIDEND_COLUMN_TERMS = ("分配预案", "权益分派", "分红", "分配方案实施", "分配方案决议公告")
IMPLEMENTATION_TITLE_REJECT_TERMS = ("不实施", "未实施", "取消", "终止", "预案", "拟", "待实施", "预披露")
DIRECT_SOURCE = "东方财富公司公告"


@dataclass(frozen=True)
class Stock:
    code: str
    name: str


@dataclass(frozen=True)
class ScanCoverage:
    code: str
    pages: int
    complete: bool
    error: str | None


def notice_diagnostics(raw: object) -> dict[str, str]:
    """Only reviewed literals may cross the child JSON and Actions log boundaries."""
    if type(raw) is str and raw in {
        'official_notice_subject_ambiguous', 'official_notice_security_identity_invalid',
        'official_notice_window_mismatch', 'official_notice_row_invalid', 'official_notice_row_date_invalid',
        'official_notice_local_io_failed', 'official_notice_transport_failed',
        'official_notice_response_failed', 'official_notice_response_shape_invalid',
        'official_notice_page_rows_invalid', 'official_notice_page_metadata_invalid',
        'official_notice_page_metadata_changed', 'official_notice_page_cap_exceeded', 'page_cap_reached',
        'official_notice_page_missing', 'official_notice_page_count_mismatch',
        'official_notice_page_identifier_invalid', 'official_notice_pagination_duplicate_identifier',
        'official_notice_pagination_repeated', 'official_notice_page_order_invalid',
        'official_notice_cross_page_order_invalid',
        'calendar_dates_incomplete', 'calendar_date_source_invalid', 'calendar_date_pagination_incomplete',
        'calendar_date_identity_invalid', 'calendar_notice_binding_invalid', 'calendar_input_shape_invalid',
        'calendar_source_date_invalid', 'calendar_source_date_conflict', 'calendar_implementation_row_missing',
        'calendar_implementation_identity_conflict', 'calendar_report_period_invalid',
        'calendar_report_period_conflict', 'calendar_duplicate_event_id',
    }:
        return {'rawCategory': raw}
    return {}


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def now_bj() -> datetime:
    return datetime.now(BEIJING)


def parse_iso_date(value: str, label: str) -> date:
    if not DATE_RE.fullmatch(str(value or "")):
        raise SyncError(f"{label}_invalid")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise SyncError(f"{label}_invalid") from error
    if parsed.isoformat() != value:
        raise SyncError(f"{label}_invalid")
    return parsed


def load_private_worker_module() -> Any:
    """Compatibility adapter for existing Part0/Part3/health consumers."""
    return dashboard_private_session


def load_private_session() -> tuple[Any, dict[str, str], str]:
    worker = load_private_worker_module()
    try:
        from dashboard_private_session import session_lock
        with session_lock():
            config = worker.load_config(worker.configured_worker_dir())
            access_token = worker.refresh_session(config)
    except Exception as error:
        category = getattr(error, "category", "private_session_unavailable")
        raise SyncError(str(category)) from error
    return worker, config, access_token


def part4_writer_secret(worker: Any, config: dict[str, str]) -> str:
    """Use the injected writer capability; Keychain is a local-only fallback."""
    secret = os.environ.get("PART4_WRITER_SECRET")
    if secret is None:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            raise SyncError("part4_writer_not_initialized")
        try:
            secret = worker.keychain_read(PART4_WRITER_KEYCHAIN_SERVICE, config["username"])
        except Exception as error:
            raise SyncError("part4_writer_not_initialized") from error
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,160}", secret):
        raise SyncError("part4_writer_secret_invalid")
    return secret


def initialize_part4_writer(worker: Any, config: dict[str, str], *, rotate: bool) -> str:
    """Generate a local-only writer capability and return its non-secret digest."""
    import secrets
    if not rotate:
        try:
            worker.keychain_read(PART4_WRITER_KEYCHAIN_SERVICE, config["username"])
        except Exception:
            pass
        else:
            raise SyncError("part4_writer_already_initialized")
    secret = secrets.token_urlsafe(PART4_WRITER_SECRET_BYTES)
    try:
        worker.keychain_write(PART4_WRITER_KEYCHAIN_SERVICE, config["username"], secret)
    except Exception as error:
        raise SyncError("part4_writer_keychain_write_failed") from error
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def private_rpc(worker: Any, config: dict[str, str], access_token: str, name: str, body: dict[str, Any]) -> Any:
    try:
        return worker.private_rpc(config, access_token, name, body)
    except Exception as error:
        category = getattr(error, "category", "private_rpc_failed")
        raise SyncError(str(category)) from error


def verify_notice_readback(events, payload):
    rows = payload.get('events') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or any(not isinstance(e, dict) for e in rows):
        raise SyncError('calendar_readback_failed')
    identified = [e for e in rows if isinstance(e.get('id'), str)]
    by_id = {e['id']: e for e in identified}
    if len(by_id) != len(identified) or any(e.get('id') not in by_id or any(by_id[e['id']].get(k) != v for k, v in e.items()) for e in events):
        raise SyncError('calendar_readback_failed')


def private_watchlist(worker: Any, config: dict[str, str], access_token: str) -> list[Stock]:
    payload = private_rpc(worker, config, access_token, "personal_get_part1", {})
    if not isinstance(payload, dict) or not isinstance(payload.get("watchlist"), list):
        raise SyncError("private_watchlist_shape_invalid")
    result: list[Stock] = []
    seen: set[str] = set()
    for item in payload["watchlist"]:
        if not isinstance(item, dict):
            raise SyncError("private_watchlist_item_invalid")
        code = str(item.get("code") or "").strip()
        name = str(item.get("name") or "").strip()
        if not CODE_RE.fullmatch(code) or not name or len(name) > 80 or code in seen:
            raise SyncError("private_watchlist_item_invalid")
        seen.add(code)
        result.append(Stock(code=code, name=name))
    if not result or len(result) > 50:
        raise SyncError("private_watchlist_count_invalid")
    return sorted(result, key=lambda item: item.code)


def announcement_url(code: str, art_code: str) -> str:
    return f"https://data.eastmoney.com/notices/detail/{code}/{art_code}.html"


def normalize_columns(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if isinstance(item, dict):
            label = str(item.get("column_name") or "").strip()
            if label:
                result.append(label[:80])
    return result


def official_notice_date(raw: dict[str, Any]) -> str | None:
    value = str(raw.get("notice_date") or raw.get("noticeDate") or "")[:10]
    try:
        return parse_iso_date(value, "official_notice_date").isoformat()
    except SyncError:
        return None


def is_direct_dividend_notice(title: str, columns: Iterable[str]) -> bool:
    # Discussion of an existing distribution is not a new plan/resolution.
    if any(term in title for term in ("投资者关系活动记录", "调研纪要")):
        return False
    return any(term in title for term in DIVIDEND_TITLE_TERMS) or any(
        any(term in column for term in DIVIDEND_COLUMN_TERMS) for column in columns
    )


def event_type_for(title: str, columns: Iterable[str]) -> tuple[str, str]:
    column_text = " ".join(columns)
    implementation = "实施" in title and not any(term in title for term in IMPLEMENTATION_TITLE_REJECT_TERMS)
    if "权益分派" in title or "权益分派" in column_text:
        return "权益分派公告", "implementation" if implementation else "proposal"
    if any(term in title for term in ("董事会", "监事会", "股东会决议", "股东大会决议")):
        return "分红相关决议", "proposal"
    return "分红方案公告", "implementation" if implementation else "proposal"


def notice_belongs_to_stock(stock: Stock, raw: dict[str, Any]) -> bool:
    """Require provider security identity; do not relabel a related issuer."""
    codes = raw.get('codes')
    if (not isinstance(codes, list) or not codes
            or any(not isinstance(item, dict) or not isinstance(item.get('stock_code'), str) for item in codes)
            or stock.code not in {item['stock_code'] for item in codes}):
        raise SyncError('official_notice_security_identity_invalid')
    import unicodedata
    def compact(value):
        if value is not None and not isinstance(value, str):
            raise SyncError('official_notice_security_identity_invalid')
        return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value or '')).casefold()
    own_names = {compact(item.get('short_name')) for item in codes if item['stock_code'] == stock.code} - {''}
    others = [item for item in codes if item['stock_code'] != stock.code]
    # Never infer a business issuer from Chinese title grammar. Distinct or
    # unknown related issuers require source review, regardless of publisher.
    # Same provider name on another listing remains the same known issuer.
    if others and (len(own_names) != 1 or any(compact(item.get('short_name')) not in own_names for item in others)):
        raise SyncError('official_notice_subject_ambiguous')
    return True


def source_evidence_hash(stock: Stock, art_code: str, event_date: str, title: str, columns: list[str], source_codes: list[dict[str, Any]]) -> str:
    """Stable hash of the source-index fields used for this calendar record."""
    return sha256_json(
        {
            "source": "eastmoney_official_announcement_index",
            "artCode": art_code,
            "stockCode": stock.code,
            "noticeDate": event_date,
            "title": title,
            "columns": columns,
            "sourceSecurities": source_codes,
        }
    )


def normalize_direct_event(stock: Stock, raw: dict[str, Any], window_start: date, window_end: date) -> dict[str, Any] | None:
    event_date = official_notice_date(raw)
    if event_date is None:
        return None
    parsed_date = date.fromisoformat(event_date)
    if not (window_start <= parsed_date <= window_end):
        return None
    art_code = str(raw.get("art_code") or raw.get("artCode") or "").strip()
    title = re.sub(r"\s+", " ", str(raw.get("title") or "")).strip()
    columns = normalize_columns(raw.get("columns"))
    if not ART_CODE_RE.fullmatch(art_code) or not title or len(title) > 300:
        return None
    if not is_direct_dividend_notice(title, columns):
        return None
    if not notice_belongs_to_stock(stock, raw):
        return None
    event_type, stage = event_type_for(title, columns)
    return {
        "id": f"eastmoney:{art_code}",
        "date": event_date,
        "code": stock.code,
        "name": stock.name,
        "type": event_type,
        "stage": stage,
        "title": title,
        "description": f"官方公告 · {title}",
        "source": DIRECT_SOURCE,
        "sourceUrl": announcement_url(stock.code, art_code),
        "sourceHash": source_evidence_hash(stock, art_code, event_date, title, columns, raw['codes']),
    }


def fetch_notice_page(code: str, page: int, *, window_start: date | None = None, window_end: date | None = None) -> dict[str, Any]:
    params = {
        "sr": "-1",
        "page_size": str(NOTICE_PAGE_SIZE),
        "page_index": str(page),
        "ann_type": "A",
        "client_source": "web",
        "f_node": "0",
        "s_node": "0",
        "stock_list": code,
    }
    if window_start is not None and window_end is not None:
        params.update(begin_time=window_start.isoformat(), end_time=window_end.isoformat())
    from dashboard_diagnostics import emit
    import uuid
    diagnostic = {'code': code, 'page': page, 'request_id': uuid.uuid4().hex,
                  'window_start': window_start.isoformat() if window_start else None,
                  'window_end': window_end.isoformat() if window_end else None}
    started = time.monotonic()
    emit('notice_page_start', **diagnostic)
    try:
        payload = safe_curl_json(f"{NOTICE_API}?{urlencode(params)}")
        if payload.get("success") not in (1, True, "1"):
            raise SyncError("official_notice_response_failed")
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("list"), list):
            raise SyncError("official_notice_response_shape_invalid")
    except BaseException:
        emit('notice_page_error', **diagnostic, elapsed_ms=int((time.monotonic()-started)*1000))
        raise
    total = data.get('total_hits')
    emit('notice_page_end', **diagnostic, elapsed_ms=int((time.monotonic()-started)*1000), rows=len(data['list']), total_hits=total if type(total) is int and 0<=total<=10**12 else None)
    return data


def scan_stock(stock: Stock, window_start: date, window_end: date) -> tuple[list[dict[str, Any]], ScanCoverage, int]:
    direct: list[dict[str, Any]] = []
    seen_page_fingerprints: set[str] = set()
    seen_art_codes: set[str] = set()
    page = 1
    official_notice_count = 0
    declared_total_hits: int | None = None
    declared_page_size: int | None = None
    previous_page_oldest: date | None = None
    try:
        while page <= MAX_PAGES_PER_STOCK:
            data = fetch_notice_page(stock.code, page, window_start=window_start, window_end=window_end)
            rows = data.get("list") or []
            if not isinstance(rows, list):
                raise SyncError("official_notice_page_rows_invalid")
            try:
                total_hits = int(data.get("total_hits"))
                page_size = int(data.get("page_size"))
            except (TypeError, ValueError) as error:
                raise SyncError("official_notice_page_metadata_invalid") from error
            if total_hits < 0 or page_size < 1 or page_size > NOTICE_PAGE_SIZE or len(rows) > page_size:
                raise SyncError("official_notice_page_metadata_invalid")
            if declared_total_hits is None:
                declared_total_hits, declared_page_size = total_hits, page_size
            elif total_hits != declared_total_hits or page_size != declared_page_size:
                raise SyncError("official_notice_page_metadata_changed")
            expected_pages = max(1, (total_hits + page_size - 1) // page_size)
            if expected_pages > MAX_PAGES_PER_STOCK:
                raise SyncError("official_notice_page_cap_exceeded")
            if page < expected_pages and not rows:
                raise SyncError("official_notice_page_missing")
            if len(rows) != max(0, min(page_size, total_hits - page_size * (page - 1))):
                raise SyncError("official_notice_page_count_mismatch")
            identifiers = [str(item.get("art_code") or item.get("artCode") or "") for item in rows if isinstance(item, dict)]
            if len(identifiers) != len(rows) or any(not ART_CODE_RE.fullmatch(value) for value in identifiers):
                raise SyncError("official_notice_page_identifier_invalid")
            if len(set(identifiers)) != len(identifiers) or any(value in seen_art_codes for value in identifiers):
                raise SyncError("official_notice_pagination_duplicate_identifier")
            seen_art_codes.update(identifiers)
            fingerprint = sha256_json(identifiers)
            if fingerprint in seen_page_fingerprints and rows:
                raise SyncError("official_notice_pagination_repeated")
            seen_page_fingerprints.add(fingerprint)
            page_dates: list[date] = []
            for raw in rows:
                if not isinstance(raw, dict):
                    raise SyncError("official_notice_row_invalid")
                text_date = official_notice_date(raw)
                if text_date is None:
                    raise SyncError("official_notice_row_date_invalid")
                row_date = date.fromisoformat(text_date)
                # After close the index may include tomorrow. Keep the row in
                # pagination and ordering checks, not in this window's count.
                page_dates.append(row_date)
                if row_date - window_end == timedelta(days=1):
                    continue
                if not window_start <= row_date <= window_end:
                    raise SyncError("official_notice_window_mismatch")
                official_notice_count += 1
                event = normalize_direct_event(stock, raw, window_start, window_end)
                if event is not None:
                    direct.append(event)
            if any(page_dates[index] < page_dates[index + 1] for index in range(len(page_dates) - 1)):
                raise SyncError("official_notice_page_order_invalid")
            if previous_page_oldest is not None and page_dates and previous_page_oldest < page_dates[0]:
                raise SyncError("official_notice_cross_page_order_invalid")
            if page_dates:
                previous_page_oldest = page_dates[-1]
            if page == expected_pages:
                if len(seen_art_codes) != declared_total_hits:
                    raise SyncError("official_notice_page_count_mismatch")
                return direct, ScanCoverage(stock.code, page, True, None), official_notice_count
            page += 1
        return direct, ScanCoverage(stock.code, MAX_PAGES_PER_STOCK, False, "page_cap_reached"), official_notice_count
    except SyncError as error:
        return direct, ScanCoverage(stock.code, page, False, error.category), official_notice_count


def scan_watchlist(stocks: list[Stock], window_start: date, window_end: date) -> tuple[list[dict[str, Any]], list[ScanCoverage], int]:
    direct: list[dict[str, Any]] = []
    coverage: list[ScanCoverage] = []
    official_notice_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL_NOTICE_REQUESTS) as pool:
        futures = [pool.submit(scan_stock, stock, window_start, window_end) for stock in stocks]
        for future in concurrent.futures.as_completed(futures):
            events, result, count = future.result()
            direct.extend(events)
            coverage.append(result)
            official_notice_count += count
    direct_by_id: dict[str, dict[str, Any]] = {}
    for item in direct:
        key = str(item["id"])
        existing = direct_by_id.get(key)
        if existing is not None and existing != item:
            raise SyncError("official_notice_id_conflict")
        direct_by_id[key] = item
    return (
        sorted(direct_by_id.values(), key=lambda item: (item["date"], item["code"], item["id"])),
        sorted(coverage, key=lambda item: item.code),
        official_notice_count,
    )


def ensure_complete_coverage(stocks: list[Stock], coverage: list[ScanCoverage]) -> None:
    expected = {stock.code for stock in stocks}
    got = {item.code for item in coverage}
    if got != expected or any(not item.complete or item.error for item in coverage):
        raise SyncError("official_notice_coverage_incomplete")


def aggregate_summary(
    stocks: list[Stock],
    coverage: list[ScanCoverage],
    official_notice_count: int,
    events: list[dict[str, Any]],
    window_start: date,
    window_end: date,
) -> dict[str, Any]:
    type_counts: dict[str, int] = {}
    for item in events:
        label = str(item["type"])
        type_counts[label] = type_counts.get(label, 0) + 1
    return {
        "windowStart": window_start.isoformat(),
        "windowEnd": window_end.isoformat(),
        "watchlistCount": len(stocks),
        "scannedWatchlistCount": sum(1 for item in coverage if item.complete and not item.error),
        "coverageComplete": len(stocks) == len(coverage) and all(item.complete and not item.error for item in coverage),
        "officialNoticeCount": official_notice_count,
        "selectedDividendNoticeCount": len(events),
        "directOfficialDividendNoticeCount": len(events),
        # Retain the production summary shape for official-only runs.
        "structuredPreDisclosureCount": 0,
        "structuredCandidateCount": 0,
        "structuredFailureCount": 0,
        "warnings": [],
        "selectedByType": type_counts,
        "source": "eastmoney_official_announcement_api",
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Part 4 official dividend-announcement scanner/synchronizer")
    parser.add_argument("command", choices=("audit", "sync", "init-writer"))
    parser.add_argument("--from", dest="window_start", help="YYYY-MM-DD inclusive")
    parser.add_argument("--to", dest="window_end", help="YYYY-MM-DD inclusive")
    parser.add_argument("--include-implementation-dates", action="store_true", help="collect and verify registration/ex-dividend/payment dates; requires the forward date-ledger migration")
    parser.add_argument("--rotate-writer", action="store_true", help="replace the local Keychain writer capability")
    parser.add_argument("--dry-run", action="store_true", help="scan only; never invoke the private write RPC")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    raw_category = None
    try:
        if args.command == "init-writer":
            if args.window_start or args.window_end or args.dry_run or args.include_implementation_dates:
                raise SyncError("part4_writer_init_arguments_invalid")
            worker = load_private_worker_module()
            try:
                config = worker.load_config(worker.configured_worker_dir())
            except Exception as error:
                raise SyncError("private_worker_config_unavailable") from error
            digest = initialize_part4_writer(worker, config, rotate=bool(args.rotate_writer))
            print(json.dumps({"status":"writer_initialized","writerSecretSha256":digest,"secret_not_emitted":True},ensure_ascii=False))
            return 0
        if not args.window_start or not args.window_end:
            raise SyncError("window_range_required")
        window_start = parse_iso_date(args.window_start, "window_start")
        window_end = parse_iso_date(args.window_end, "window_end")
        if window_start > window_end or (window_end - window_start).days > 366:
            raise SyncError("window_range_invalid")
        worker, config, access_token = load_private_session()
        stocks = private_watchlist(worker, config, access_token)
        events, coverage, official_notice_count = scan_watchlist(stocks, window_start, window_end)
        try:
            ensure_complete_coverage(stocks, coverage)
        except SyncError:
            raw_category = next((item.error for item in coverage if item.error), None)
            raise
        date_events = []
        if args.include_implementation_dates:
            from part4_date_sync import collect_dates
            try:
                date_events = collect_dates(events)['events']
            except SyncError as error:
                if not notice_diagnostics(error.category):
                    raise SyncError('part4_date_source_invalid') from error
                raw_category = error.category
                raise
            except (ValueError, TypeError, KeyError, OSError) as error:
                if isinstance(error, ValueError) and len(error.args) == 1:
                    raw_category = error.args[0]
                raise SyncError('part4_date_source_invalid') from error
        summary = aggregate_summary(
            stocks,
            coverage,
            official_notice_count,
            events,
            window_start,
            window_end,
        )
        if args.include_implementation_dates:
            summary['implementationDateCount'] = len(date_events)
        if args.command == "audit" or args.dry_run:
            print(json.dumps({"status": "audit_ok", **summary, "private_payload_not_emitted": True}, ensure_ascii=False))
            return 0
        run_id = f"part4-{window_end.isoformat()}-{now_bj().strftime('%H%M%S')}"
        if not RUN_ID_RE.fullmatch(run_id):
            raise SyncError("run_id_invalid")
        input_sha = sha256_json(
            {
                "schemaVersion": 1,
                "windowStart": window_start.isoformat(),
                "windowEnd": window_end.isoformat(),
                "watchlistCodes": [stock.code for stock in stocks],
                "officialNoticeCount": official_notice_count,
                "events": events,
            }
        )
        writer_secret = part4_writer_secret(worker, config)
        written = private_rpc(
            worker,
            config,
            access_token,
            "personal_sync_part4_dividend_notices",
            {
                "p_run_id": run_id,
                "p_window_start": window_start.isoformat(),
                "p_window_end": window_end.isoformat(),
                "p_expected_watchlist_count": len(stocks),
                "p_scanned_watchlist_count": summary["scannedWatchlistCount"],
                "p_official_notice_count": official_notice_count,
                "p_events": events,
                "p_worker_declared_input_sha256": input_sha,
                "p_writer_secret": writer_secret,
                "p_watchlist_codes": [stock.code for stock in stocks],
            },
        )
        if not isinstance(written, dict):
            raise SyncError("private_sync_response_invalid")
        verify_notice_readback(events, private_rpc(worker, config, access_token, 'personal_get_part4', {}))
        if args.include_implementation_dates:
            date_written = private_rpc(worker, config, access_token, 'personal_sync_part4_dividend_dates', {
                'p_run_id': run_id, 'p_as_of': now_bj().isoformat(timespec='seconds'),
                'p_events': date_events, 'p_watchlist_codes': [stock.code for stock in stocks],
                'p_writer_secret': writer_secret,
            })
            if not isinstance(date_written, dict) or type(date_written.get('stored')) is not int or date_written['stored'] != len(date_events):
                raise SyncError('part4_date_write_unconfirmed')
            verify_notice_readback(events + date_events, private_rpc(worker, config, access_token, 'personal_get_part4', {}))
        print(
            json.dumps(
                {
                    "status": "ok",
                    **summary,
                    "published": True,
                    "readbackVerified": True,
                    "privateWrite": {
                        "requested": written.get("requested"),
                        "stored": written.get("stored"),
                        "calendarNoticeCount": written.get("calendar_notice_count"),
                    },
                    "private_payload_not_emitted": True,
                },
                ensure_ascii=False,
            )
        )
        return 0
    except SyncError as error:
        print(json.dumps({"status": "error", "category": error.category,
                          **notice_diagnostics(raw_category)}, ensure_ascii=False))
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"status": "error", "category": "cancelled"}, ensure_ascii=False))
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
