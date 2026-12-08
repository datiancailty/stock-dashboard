"""Read-only contracts for existing Part 6 results; no Worker or schema dependency."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "assets" / "app.js"
MIGRATION_PATH = ROOT / "supabase" / "migrations" / "20260830130000_personal_strategy_confidence_contract_v3.sql"
POSTFLIGHT_PATH = ROOT / "supabase" / "verification" / "personal_strategy_confidence_contract_v3_postflight.sql"
PREFLIGHT_PATH = ROOT / "supabase" / "verification" / "personal_strategy_confidence_contract_v3_preflight.sql"
RUNBOOK_PATH = ROOT / "supabase" / "contracts" / "personal-strategy-confidence-contract-v3-manual-runbook.md"
WORKER_RUNBOOK_PATH = ROOT / "supabase" / "contracts" / "personal-chatgpt-plus-worker-manual-runbook.md"
README_PATH = ROOT / "README.md"


class HistoricalResearchMatchTests(unittest.TestCase):
    def test_existing_frontend_and_storage_contracts(self):
        app = APP_PATH.read_text(encoding="utf-8")
        assert "RESEARCH_MATCH_SCHEMA_VERSION=3" in app
        assert "research_match_percent_0_to_100" in app
        assert "typeof value!=='number'" in app
        assert "研究匹配度待刷新" in app
        assert "RESEARCH_MATCH_MEANING='研究匹配度，不是涨跌概率、收益概率或自动下单依据'" in app
        assert "analysis?.confidenceMeaning!==RESEARCH_MATCH_MEANING" in app
        # No browser-generated fallback may pretend to be a fresh model result.
        assert "没有可绑定的真实建议，不能提交反馈。" in app
        assert "analysisForCommand={schemaVersion:" not in app
        assert "页面不会猜测 0.72、1" in app
        assert "legacyProbability" not in app

        migration = MIGRATION_PATH.read_text(encoding="utf-8")
        assert migration.count("begin;") == 1 and migration.count("commit;") == 1 and migration.count("$$") == 2
        assert "p_analysis->>'schemaVersion' is distinct from '3'" in migration
        assert "worker_confidence_contract_invalid" in migration
        assert "trunc(confidence_value) <> confidence_value" in migration
        assert "jsonb_typeof(p_analysis->'briefCommand'->'confidence') <> 'number'" in migration
        assert "jsonb_typeof(item->'confidence') <> 'number'" in migration
        assert "update public.personal_documents" not in migration.lower()
        assert "Historical v2 analysis payloads deliberately remain unchanged" in migration
        assert "personal_strategy_worker_runs" in migration
        assert "drop table" not in migration.lower()

        postflight = POSTFLIGHT_PATH.read_text(encoding="utf-8")
        preflight = PREFLIGHT_PATH.read_text(encoding="utf-8")
        assert "v3_current_documents_use_valid_integer_research_match" in postflight
        assert "legacy_current_documents_are_allowed_pending_refresh" in postflight
        assert "worker_rpc_requires_research_match_scale" in postflight
        assert "worker_rpc_requires_json_number_integer_confidence" in postflight
        assert "target.proc_oid::oid" in postflight
        assert "advice_item.value->'confidence'" in postflight
        obsolete_legacy_label = "safe_" + "legacy_probability_batch"
        obsolete_postflight_ratio = "13" + "/13"
        obsolete_postflight_row = "13" + ",13,0,[]"
        assert "legacy_pending_refresh" in preflight
        assert "already_v3" in preflight
        assert "requires_fresh_worker" in preflight
        assert "advice_item.value->'confidence'" in preflight
        assert obsolete_legacy_label not in preflight
        assert "update public.personal_documents" not in preflight.lower()

        runbook = RUNBOOK_PATH.read_text(encoding="utf-8")
        worker_runbook = WORKER_RUNBOOK_PATH.read_text(encoding="utf-8")
        readme = README_PATH.read_text(encoding="utf-8")
        assert "14,14,0,[]" in runbook and obsolete_postflight_row not in runbook
        assert "legacy_pending_refresh" in runbook
        assert "不做任何历史单位推断" in runbook
        assert "14/14" in worker_runbook and obsolete_postflight_ratio not in worker_runbook
        assert "14/14" in readme and obsolete_postflight_ratio not in readme
        assert "历史 v2 分析不转换、不回填" in readme
