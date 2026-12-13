import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from main import (
    CampaignRequest,
    discover_case_context,
    load_requests,
    resolve_request_intents,
    run,
)
from source_retrieval import (
    get_ad_limits,
    get_campaign_ads,
    get_case_scopes,
    get_comparisons,
    get_deliveries,
    get_outcome_reports,
    get_secondary_reports,
    get_video_segments,
)
from metrics import calculate_ad_scope_metrics, calculate_comparison_facts
from evidence_bundle import prepare_evidence_bundle
from llm_client import synthesize_plan, validate_plan
import llm_client
from result_validator import parse_json_response, validate_result
from output import finalize_output, sort_allocations_json
from decision import deterministic_allocations
from cache import EvidenceCache, OutputCache
from prompt_builder import build_evidence_summary
from evaluation.main import evaluate


REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "dataset"


class CaseContextTests(unittest.TestCase):
    def test_default_input_and_concurrency(self):
        original = sys.argv
        try:
            sys.argv = ["main.py"]
            from main import parse_args
            args = parse_args()
        finally:
            sys.argv = original
        self.assertEqual(
            args.input,
            REPO_ROOT / "dataset" / "marketing_requests.csv",
        )
        self.assertEqual(args.max_concurrency, 8)

    def test_row_indices_and_output_cache_preserve_input_order(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        self.assertEqual(
            [request.row_index for request in requests],
            list(range(1, len(requests) + 1)),
        )

        output_cache = OutputCache()
        for request in reversed(requests[:5]):
            output_cache.set(
                request.row_index,
                {"row": {"case_id": request.case_id}},
            )
        ordered = output_cache.ordered()
        self.assertEqual(
            [entry["row"]["case_id"] for entry in ordered],
            [request.case_id for request in requests[:5]],
        )

    def test_main_stops_when_openai_api_key_is_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            output = temp / "output.csv"
            traces = temp / "traces"
            environment = os.environ.copy()
            environment.pop("OPENAI_API_KEY", None)
            result = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "code" / "main.py"),
                    "--input",
                    str(DATASET_DIR / "sample_marketing_requests.csv"),
                    "--output",
                    str(output),
                    "--trace-dir",
                    str(traces),
                ],
                cwd=REPO_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("OPENAI_API_KEY", result.stderr)
            self.assertFalse(output.exists())
            self.assertFalse(traces.exists())

    def test_allocations_sort_by_ad_variant_id_before_output(self):
        row = {
            "case_id": "case_01",
            "allocations_json": json.dumps(
                [
                    {
                        "ad_variant_id": "ad_13",
                        "scope": {"scope_id": "scope_29"},
                        "allocation_usd": 110,
                    },
                    {
                        "ad_variant_id": "ad_12",
                        "scope": {"scope_id": "scope_110"},
                        "allocation_usd": 55,
                    },
                ]
            ),
            "decision_metrics_json": json.dumps(
                [
                    {
                        "ad_variant_id": "ad_13",
                        "scope": {"scope_id": "scope_29"},
                        "primary": {},
                        "secondary": {},
                    },
                    {
                        "ad_variant_id": "ad_12",
                        "scope": {"scope_id": "scope_110"},
                        "primary": {},
                        "secondary": {},
                    },
                ]
            ),
        }
        sorted_row = sort_allocations_json(row)
        allocations = json.loads(sorted_row["allocations_json"])
        self.assertEqual(
            [item["ad_variant_id"] for item in allocations],
            ["ad_12", "ad_13"],
        )
        decision_metrics = json.loads(sorted_row["decision_metrics_json"])
        self.assertEqual(
            [item["ad_variant_id"] for item in decision_metrics],
            ["ad_12", "ad_13"],
        )

    def test_source_truth_fallback_fields_are_data_derived(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_12")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)
        facts["test_facts"] = {}
        bundle = prepare_evidence_bundle(evidence, facts)
        row, usage = synthesize_plan(bundle)

        allocations = json.loads(row["allocations_json"])
        allocation_set = {
            (
                item["ad_variant_id"],
                item["scope"]["scope_id"],
                int(item["allocation_usd"]),
            )
            for item in allocations
        }
        self.assertEqual(
            allocation_set,
            {
                ("ad_53", "scope_101", 75),
                ("ad_53", "scope_46", 50),
            },
        )
        refs = json.loads(row["evidence_refs_json"])
        self.assertNotIn(
            "Calculated evidence record.",
            [ref["detail"] for ref in refs],
        )
        self.assertIn("net_value", row["rationale"])

    def test_step_ten_cache_and_compact_prompt_summary(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)
        facts["test_facts"] = {}
        bundle = prepare_evidence_bundle(evidence, facts)
        summary = build_evidence_summary(bundle)

        cache = EvidenceCache()
        cache.set("case", request.case_id, request.as_of, evidence)
        cached = cache.get("case", request.case_id, request.as_of)
        self.assertEqual(cached["request"]["case_id"], "case_01")
        self.assertIsNone(cache.get("case", "missing", request.as_of))
        stats = cache.stats()
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["misses"], 1)
        self.assertNotIn("sqlite_master", summary)
        self.assertEqual(summary["request_id"], "case_01")

    def test_step_four_calculates_metrics_and_compact_bundle(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)

        self.assertGreater(len(facts["delivery_metrics"]), 0)
        for record in facts["ad_scope_metrics"]:
            primary = record["primary"]
            secondary = record["secondary"]
            self.assertIn(primary["status"], ("confirmed", "pending", "partial_window", "unavailable"))
            self.assertIn(secondary["status"], ("confirmed", "pending", "unavailable"))
            if primary["status"] == "confirmed" and primary["value"] is not None:
                self.assertGreater(primary["value"], 0)

        bundle = prepare_evidence_bundle(evidence, facts)
        self.assertEqual(bundle["request_id"], "case_01")
        self.assertEqual(bundle["as_of"], "2026-06-05")
        self.assertIn("source_ids", bundle)
        self.assertNotIn("sqlite_master", bundle)
        self.assertIn("call_policy", bundle)
        self.assertIn("permitted_json_shape", bundle)
        self.assertTrue(bundle["call_policy"]["call_llm"])
        self.assertIn("plan_synthesis", bundle["call_policy"]["call_reasons"])
        valid_payload = {
            "allocations_json": [
                {
                    "ad_variant_id": "ad_12",
                    "scope": {"scope_id": "scope_110"},
                    "allocation_usd": 55,
                },
                {
                    "ad_variant_id": "ad_13",
                    "scope": {"scope_id": "scope_29"},
                    "allocation_usd": 110,
                }
            ],
            "unallocated_budget_usd": 15,
            "decision_metrics_json": [],
            "creative_recommendations_json": [],
            "comparisons_json": [],
            "evidence_refs_json": [],
            "rationale": "Test allocation.",
        }
        self.assertEqual(validate_plan(valid_payload, bundle), [])

    def test_missing_api_key_reason_is_explicit(self):
        class FakeConfig:
            def get(self, key, default=None):
                values = {
                    "OpenAI.ApiKey": None,
                    "OpenAI.Provider": "openai",
                    "OpenAI.Model": "gpt-4.1-mini",
                }
                return values.get(key, default)

        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        bundle = prepare_evidence_bundle(evidence, facts)

        with patch.object(llm_client, "AppConfig", FakeConfig):
            _, usage = synthesize_plan(bundle)

        self.assertEqual(
            usage["reason"],
            "missing OPENAI_API_KEY environment variable",
        )

    def test_environment_key_is_used_when_config_is_stale(self):
        class FakeConfig:
            def get(self, key, default=None):
                values = {
                    "OpenAI.ApiKey": None,
                    "OpenAI.Provider": "openai",
                    "OpenAI.Model": "gpt-4.1-mini",
                    "OpenAI.BaseUrl": "https://api.openai.com/v1",
                    "OpenAI.TimeoutSeconds": 60,
                    "OpenAI.MaxRetries": 0,
                    "OpenAI.Organization": None,
                    "OpenAI.Project": None,
                    "OpenAI.Temperature": 0.2,
                    "OpenAI.MaxOutputTokens": 4096,
                }
                return values.get(key, default)

        class FakeUsage:
            input_tokens = 12
            output_tokens = 8

        class FakeResponse:
            usage = FakeUsage()
            output_text = json.dumps(
                {
                    "allocations_json": [
                        {
                            "ad_variant_id": "ad_12",
                            "scope": {"scope_id": "scope_110"},
                            "allocation_usd": 55,
                        },
                        {
                            "ad_variant_id": "ad_13",
                            "scope": {"scope_id": "scope_29"},
                            "allocation_usd": 110,
                        },
                    ],
                    "unallocated_budget_usd": 15,
                    "decision_metrics_json": [],
                    "creative_recommendations_json": [],
                    "comparisons_json": [],
                    "evidence_refs_json": [],
                    "rationale": "Environment-key model call.",
                }
            )

        class FakeResponses:
            def __init__(self):
                self.create_calls = 0

            def create(self, **kwargs):
                self.create_calls += 1
                return FakeResponse()

        class FakeClient:
            def __init__(self, **kwargs):
                self.responses = FakeResponses()

        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        bundle = prepare_evidence_bundle(evidence, facts)

        with patch.dict(os.environ, {"OPENAI_API_KEY": "env-key"}, clear=False), patch.object(
            llm_client,
            "AppConfig",
            FakeConfig,
        ), patch.object(llm_client, "OpenAI", FakeClient):
            _, usage = synthesize_plan(bundle)

        self.assertTrue(usage["api_key_present"])
        self.assertTrue(usage["call_attempted"])
        self.assertEqual(usage["call_count"], 1)
        self.assertEqual(usage["input_tokens"], 12)
        self.assertEqual(usage["output_tokens"], 8)

    def test_loaded_key_api_error_is_visible_and_attempted(self):
        class FakeConfig:
            def get(self, key, default=None):
                values = {
                    "OpenAI.ApiKey": "test-key",
                    "OpenAI.Provider": "openai",
                    "OpenAI.Model": "gpt-4.1-mini",
                    "OpenAI.BaseUrl": "https://api.openai.com/v1",
                    "OpenAI.TimeoutSeconds": 60,
                    "OpenAI.MaxRetries": 0,
                    "OpenAI.Organization": None,
                    "OpenAI.Project": None,
                    "OpenAI.Temperature": 0.2,
                    "OpenAI.MaxOutputTokens": 4096,
                }
                return values.get(key, default)

        class FakeClient:
            def __init__(self, **kwargs):
                raise RuntimeError("mock OpenAI request failure")

        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        bundle = prepare_evidence_bundle(evidence, facts)

        with patch.object(llm_client, "AppConfig", FakeConfig), patch.object(
            llm_client,
            "OpenAI",
            FakeClient,
        ):
            _, usage = synthesize_plan(bundle)

        self.assertTrue(usage["api_key_present"])
        self.assertTrue(usage["call_attempted"])
        self.assertIn("mock OpenAI request failure", usage["reason"])

    def test_step_four_falls_back_without_api_key(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        bundle = prepare_evidence_bundle(evidence, facts)

        row, usage = synthesize_plan(bundle)
        self.assertEqual(row["case_id"], "case_01")
        self.assertEqual(row["unallocated_budget_usd"], 15)
        self.assertEqual(
            set(
                (
                    item["ad_variant_id"],
                    item["scope"]["scope_id"],
                    int(item["allocation_usd"]),
                )
                for item in json.loads(row["allocations_json"])
            ),
            {
                (
                    "ad_12",
                    "scope_110",
                    55,
                ),
                (
                    "ad_13",
                    "scope_29",
                    110,
                ),
            },
        )
        self.assertEqual(usage["provider"], "openai")
        self.assertEqual(usage["call_count"], 0)
        self.assertIn("reason", usage)

    def test_deterministic_sample_allocations_match_worked_decisions(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        for case_id, expected in (
            (
                "case_01",
                [
                    ("ad_12", "scope_110", 55),
                    ("ad_13", "scope_29", 110),
                ],
            ),
            (
                "case_02",
                [
                    ("ad_05", "scope_54", 77),
                    ("ad_04", "scope_40", 77),
                ],
            ),
            (
                "case_03",
                [
                    ("ad_06", "scope_76", 73),
                ],
            ),
        ):
            request = next(item for item in requests if item.case_id == case_id)
            evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
            facts = calculate_ad_scope_metrics(evidence)
            facts["comparison_arms"] = calculate_comparison_facts(evidence)
            facts["test_facts"] = {}
            bundle = prepare_evidence_bundle(evidence, facts)
            allocations = deterministic_allocations(bundle)
            actual = [
                (
                    item["ad_variant_id"],
                    item["scope"]["scope_id"],
                    int(item["allocation_usd"]),
                )
                for item in allocations
            ]
            self.assertEqual(set(actual), set(expected))

    def test_llm_uses_responses_api_not_chat_completions(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)
        facts["test_facts"] = {}
        bundle = prepare_evidence_bundle(evidence, facts)

        class FakeUsage:
            input_tokens = 21
            output_tokens = 9

        class FakeResponse:
            usage = FakeUsage()
            output_text = json.dumps(
                {
                    "allocations_json": [
                        {
                            "ad_variant_id": "ad_12",
                            "scope": {"scope_id": "scope_110"},
                            "allocation_usd": 55,
                        }
                    ],
                    "unallocated_budget_usd": 15,
                    "decision_metrics_json": [],
                    "creative_recommendations_json": [],
                    "comparisons_json": [],
                    "evidence_refs_json": [],
                    "rationale": "Use the eligible Boston ad limit.",
                },
                separators=(",", ":"),
            )

        class FakeResponses:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                return FakeResponse()

        class FakeClient:
            def __init__(self, **kwargs):
                self.responses = FakeResponses()

        class FakeConfig:
            def get(self, key, default=None):
                values = {
                    "OpenAI.ApiKey": "test-key",
                    "OpenAI.Provider": "openai",
                    "OpenAI.Model": "gpt-4.1-mini",
                    "OpenAI.BaseUrl": "https://api.openai.com/v1",
                    "OpenAI.TimeoutSeconds": 60,
                    "OpenAI.MaxRetries": 0,
                    "OpenAI.Organization": None,
                    "OpenAI.Project": None,
                    "OpenAI.Temperature": 0.2,
                    "OpenAI.MaxOutputTokens": 4096,
                }
                return values.get(key, default)

        with patch.object(llm_client, "AppConfig", FakeConfig), patch.object(
            llm_client,
            "OpenAI",
            FakeClient,
        ):
            row, usage = synthesize_plan(bundle)

        self.assertEqual(row["case_id"], "case_01")
        self.assertEqual(row["unallocated_budget_usd"], 15)
        self.assertEqual(usage["call_count"], 1)
        self.assertEqual(usage["input_tokens"], 21)
        self.assertEqual(usage["output_tokens"], 9)
        decision_metrics = json.loads(row["decision_metrics_json"])
        evidence_refs = json.loads(row["evidence_refs_json"])
        self.assertEqual(len(decision_metrics), 4)
        self.assertGreater(len(evidence_refs), 0)
        self.assertNotIn(
            "Calculated evidence record.",
            [ref["detail"] for ref in evidence_refs],
        )
    def test_steps_seven_to_nine_recheck_and_finalize_output(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        facts = calculate_ad_scope_metrics(evidence)
        facts["comparison_arms"] = calculate_comparison_facts(evidence)
        facts["test_facts"] = {}
        bundle = prepare_evidence_bundle(evidence, facts)

        payload = parse_json_response(
            json.dumps(
                {
                    "allocations_json": [
                        {
                            "ad_variant_id": "ad_12",
                            "scope": {"scope_id": "scope_110"},
                            "allocation_usd": 55,
                        },
                        {
                            "ad_variant_id": "ad_13",
                            "scope": {"scope_id": "scope_29"},
                            "allocation_usd": 110,
                        },
                    ],
                    "unallocated_budget_usd": 15,
                    "decision_metrics_json": facts["ad_scope_metrics"],
                    "creative_recommendations_json": [],
                    "comparisons_json": [],
                    "evidence_refs_json": [],
                    "rationale": "Unsupported spending remains unallocated.",
                }
            )
        )
        self.assertEqual(validate_result(payload, bundle), [])

        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            output = temp / "output.csv"
            row = {
                "case_id": "case_01",
                "allocations_json": "[]",
                "unallocated_budget_usd": 180,
                "decision_metrics_json": "[]",
                "creative_recommendations_json": "[]",
                "comparisons_json": "[]",
                "evidence_refs_json": "[]",
                "rationale": "Unallocated.",
            }
            request_file = temp / "requests.csv"
            request_file.write_text("case_id\ncase_01\n", encoding="utf-8")
            finalize_output(output, [row], request_file)
            with output.open("r", encoding="utf-8", newline="") as handle:
                finalized = list(csv.DictReader(handle))
            self.assertEqual(len(finalized), 1)

    def test_step_three_source_adapters_respect_case_scope_and_cutoff(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")

        scopes, eligible, excluded = get_case_scopes(DATASET_DIR, request.case_id)
        self.assertEqual(len(scopes), len(eligible) + len(excluded))

        ads = get_campaign_ads(DATASET_DIR, request.campaign_id)
        ad_ids = [ad["ad_id"] for ad in ads]
        scope_ids = [scope["scope_id"] for scope in eligible]

        limits = get_ad_limits(DATASET_DIR, scope_ids, ad_ids, request.as_of)
        deliveries = get_deliveries(DATASET_DIR, scope_ids, ad_ids, request.as_of)
        delivery_ids = [delivery["delivery_id"] for delivery in deliveries]

        outcomes = get_outcome_reports(
            DATASET_DIR,
            delivery_ids,
            request.success_event,
            request.as_of,
        )
        secondary = get_secondary_reports(
            DATASET_DIR,
            delivery_ids,
            request.secondary_metric,
            request.as_of,
        )
        comparisons = get_comparisons(DATASET_DIR, delivery_ids, request.as_of)
        video_segments = get_video_segments(DATASET_DIR, delivery_ids, request.as_of)

        for scope in eligible:
            self.assertEqual(scope["eligible"], 1)
        for limit in limits:
            self.assertLessEqual(limit["effective_on"], request.as_of)
            self.assertLessEqual(limit["reported_on"], request.as_of)
            self.assertIn(limit["scope_id"], scope_ids)
            self.assertIn(limit["ad_id"], ad_ids)
        for delivery in deliveries:
            self.assertLessEqual(delivery["delivery_date"], request.as_of)
            self.assertIn(delivery["scope_id"], scope_ids)
            self.assertIn(delivery["ad_id"], ad_ids)
        for outcome in outcomes:
            self.assertEqual(outcome["event"], request.success_event)
            self.assertLessEqual(outcome["reported_on"], request.as_of)
        for report in secondary:
            self.assertEqual(report["metric"], request.secondary_metric)
            self.assertLessEqual(report["reported_on"], request.as_of)
        for comparison in comparisons:
            self.assertLessEqual(comparison["reported_on"], request.as_of)
        for segment in video_segments:
            self.assertLessEqual(segment["reported_on"], request.as_of)

    def test_case_context_is_exact_and_cutoff_scoped(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")

        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)
        context = evidence["context"]

        self.assertEqual(context["case_id"], "case_01")
        self.assertEqual(context["campaign_id"], "campaign_03")
        self.assertEqual(context["reporting_cutoff"], "2026-06-05")
        self.assertEqual(context["decision_deadline"], "2026-06-07")
        self.assertEqual(context["objective"], "cost_per_outcome")
        self.assertEqual(context["success_event"], "first_fulfilled_attributed_app_order")
        self.assertEqual(context["secondary_metric"]["name"], "seven_day_uninstall_rate")
        self.assertEqual(context["eligible_dimensions"]["regions"], ["Boston", "Seattle"])
        self.assertEqual(context["eligible_dimensions"]["countries"], ["US"])

        eligible_scope_ids = set(context["eligible_scope_ids"])
        for delivery in evidence["deliveries"]:
            self.assertIn(delivery["scope_id"], eligible_scope_ids)
            self.assertLessEqual(delivery["delivery_date"], request.as_of)
        for outcome in evidence["outcomes"]:
            self.assertLessEqual(outcome["reported_on"], request.as_of)
        for report in evidence["secondary_reports"]:
            self.assertLessEqual(report["reported_on"], request.as_of)
        for limit in evidence["ad_limits"]:
            self.assertLessEqual(limit["effective_on"], request.as_of)
            self.assertLessEqual(limit["reported_on"], request.as_of)

    def test_request_intents_are_derived_without_llm(self):
        request = CampaignRequest(
            case_id="test",
            campaign_id="campaign_01",
            question="Create a new creative test for $125 using a quote and propose the next opening shot.",
            as_of="2026-01-27",
            decision_deadline="2026-01-30",
            budget_usd=166,
            objective="cost_per_outcome",
            success_event="confirmed_eligible_kit_request",
            outcome_value_usd=None,
            incentive_cost_usd=None,
            secondary_metric="kit_request_rejection_rate",
            secondary_operator="<=",
            secondary_limit_pct=12,
        )
        intents = resolve_request_intents(request)

        self.assertTrue(intents["new_creative"])
        self.assertTrue(intents["creative_edit"])
        self.assertTrue(intents["proposed_test"])
        self.assertTrue(intents["test_pricing_present"])
        self.assertTrue(intents["result_deadline_present"])

    def test_media_assets_resolve_inside_dataset(self):
        requests = load_requests(DATASET_DIR / "sample_marketing_requests.csv")
        request = next(item for item in requests if item.case_id == "case_01")
        evidence = discover_case_context(REPO_ROOT, DATASET_DIR, request)

        media_assets = evidence["context"]["media_assets"]
        self.assertGreater(len(media_assets), 0)
        for asset in media_assets:
            self.assertTrue(asset["exists"], asset["media_path"])

    def test_evaluator_writes_one_verdict_per_sample_case(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            output = temp / "output.csv"
            trace_dir = temp / "traces"
            report = temp / "evaluation.md"
            row_count = run(
                DATASET_DIR / "sample_marketing_requests.csv",
                output,
                trace_dir,
            )
            failures = evaluate(
                DATASET_DIR / "sample_marketing_requests.csv",
                output,
                trace_dir,
                report,
            )
            text = report.read_text(encoding="utf-8")
            self.assertEqual(row_count, 37)
            self.assertEqual(text.count("\n## case_"), 37)
            self.assertIn("- Scored cases: 37", text)

    def test_sample_run_keeps_step_one_csv_behavior(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            output = temp / "sample_output.csv"
            trace_dir = temp / "traces"
            row_count = run(
                DATASET_DIR / "sample_marketing_requests.csv",
                output,
                trace_dir,
            )

            with output.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                rows = list(reader)

            self.assertEqual(row_count, 37)
            self.assertEqual(len(rows), 37)
            self.assertEqual(
                reader.fieldnames,
                [
                    "case_id",
                    "allocations_json",
                    "unallocated_budget_usd",
                    "decision_metrics_json",
                    "creative_recommendations_json",
                    "comparisons_json",
                    "evidence_refs_json",
                    "rationale",
                ],
            )
            self.assertTrue(all((trace_dir / f"{row['case_id']}.json").is_file() for row in rows))


if __name__ == "__main__":
    unittest.main()
