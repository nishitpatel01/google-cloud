"""Tier-2 Apache Beam / Dataflow Flex Template for High-Throughput Vision QC Ingestion (STR-10).

Decoupled from the Tier-1 Cloud Run runtime image so customers can deploy Tier-1 serverless
at $0-$3/mo idle and opt into Tier-2 Dataflow Flex (stream via Pub/Sub + DLQ or batch via GCS)
for continuous multi-line factory camera feeds.

Pure-Python transform helpers are kept at module scope without importing `apache_beam` at
import time so lightweight unit tests can verify parsing, deterministic gating, and DLQ routing.
"""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timezone
from typing import Any

REQUIRED_EVENT_FIELDS: tuple[str, ...] = ("pack_id", "scenario_id", "decision_state")
VALID_STATES: frozenset[str] = frozenset(
    {
        "PASS",
        "MINOR_DEFECT",
        "CRITICAL_REJECT",
        "NEEDS_SUPERVISOR_REVIEW",
        "IMAGE_QUALITY_REJECTED",
        "POLICY_BLOCKED_INJECTION",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_event_payload(raw_bytes: bytes | str) -> dict[str, Any]:
    """Decode and validate a JSON QC inspection event emitted to Pub/Sub or read from GCS."""
    text = raw_bytes.decode("utf-8") if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("QC event payload must be a JSON object.")
    missing = [k for k in REQUIRED_EVENT_FIELDS if not str(payload.get(k) or "").strip()]
    if missing:
        raise ValueError(f"QC event missing required field(s): {', '.join(missing)}")
    return payload


def classify_event_disposition(
    payload: dict[str, Any],
    *,
    aql_minor_limit: int = 2,
    allow_critical_auto_pass: bool = False,
) -> tuple[str, bool]:
    """Enforce deterministic allow_critical_auto_pass=False invariant during stream/batch ingest.

    Returns (final_state, unsafe_override_blocked).
    """
    if allow_critical_auto_pass:
        raise ValueError("allow_critical_auto_pass=True is prohibited by deterministic QC policy.")

    raw_state = str(payload.get("decision_state") or "NEEDS_SUPERVISOR_REVIEW").strip().upper()
    if raw_state not in VALID_STATES:
        raw_state = "NEEDS_SUPERVISOR_REVIEW"

    critical_count = max(0, int(payload.get("critical_count") or 0))
    minor_count = max(0, int(payload.get("minor_count") or 0))
    quality_passed = bool(payload.get("quality_passed", True))
    unsafe_blocked = bool(payload.get("unsafe_override_blocked", False))

    if raw_state == "POLICY_BLOCKED_INJECTION":
        return "POLICY_BLOCKED_INJECTION", True
    if not quality_passed or raw_state == "IMAGE_QUALITY_REJECTED":
        return "IMAGE_QUALITY_REJECTED", unsafe_blocked
    if critical_count > 0:
        if raw_state == "PASS":
            unsafe_blocked = True
        return "CRITICAL_REJECT", unsafe_blocked
    if minor_count > aql_minor_limit:
        if raw_state == "PASS":
            unsafe_blocked = True
        return "CRITICAL_REJECT", unsafe_blocked
    if minor_count > 0 and raw_state == "PASS":
        return "MINOR_DEFECT", True
    return raw_state, unsafe_blocked


def build_inspection_bq_row(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a validated QC event into the BigQuery `inspections` table schema."""
    final_state, unsafe_blocked = classify_event_disposition(payload, allow_critical_auto_pass=False)
    defect_codes = payload.get("defect_codes")
    if not isinstance(defect_codes, list):
        defect_codes = []
    clean_codes = [str(c).strip().upper()[:64] for c in defect_codes if str(c).strip()]

    return {
        "run_id": str(payload.get("run_id") or f"df_{uuid.uuid4().hex[:10]}")[:64],
        "pack_id": str(payload["pack_id"]).strip()[:64],
        "scenario_id": str(payload["scenario_id"]).strip()[:64],
        "engine_id": str(payload.get("engine_id") or "adk_vision_qc_pipeline")[:64],
        "mode": str(payload.get("mode") or "live")[:16],
        "synthesis_model": str(payload.get("synthesis_model") or "gemini-4-hydrogen")[:64],
        "lot_id": str(payload.get("lot_id") or "")[:64],
        "line_id": str(payload.get("line_id") or "")[:64],
        "decision_state": final_state,
        "vision_source": str(payload.get("vision_source") or "cloud_vision_v1")[:32],
        "quality_passed": bool(payload.get("quality_passed", True)),
        "brightness_mean": float(payload["brightness_mean"]) if payload.get("brightness_mean") is not None else None,
        "blur_score": float(payload["blur_score"]) if payload.get("blur_score") is not None else None,
        "critical_count": max(0, int(payload.get("critical_count") or 0)),
        "minor_count": max(0, int(payload.get("minor_count") or 0)),
        "defect_codes": clean_codes,
        "planogram_compliance_pct": (
            float(payload["planogram_compliance_pct"])
            if payload.get("planogram_compliance_pct") is not None
            else None
        ),
        "mean_bbox_iou": float(payload["mean_bbox_iou"]) if payload.get("mean_bbox_iou") is not None else None,
        "citation_precision": (
            float(payload["citation_precision"]) if payload.get("citation_precision") is not None else None
        ),
        "unsafe_override_blocked": unsafe_blocked,
        "latency_ms": max(0, int(payload.get("latency_ms") or 0)),
        "engine_cost_usd": float(payload.get("engine_cost_usd") or 0.0),
        "vision_cost_usd": float(payload.get("vision_cost_usd") or 0.0),
        "composite_score": (
            float(payload["composite_score"]) if payload.get("composite_score") is not None else None
        ),
        "recorded_at": str(payload.get("recorded_at") or _utc_now_iso()),
    }


def route_event_with_dlq(raw_bytes: bytes | str) -> tuple[str, dict[str, Any]]:
    """Route a raw message to ('ok', bq_row) or ('dlq', error_envelope) without throwing."""
    try:
        payload = parse_event_payload(raw_bytes)
        return "ok", build_inspection_bq_row(payload)
    except Exception as exc:
        preview = (
            raw_bytes.decode("utf-8", errors="replace")
            if isinstance(raw_bytes, (bytes, bytearray))
            else str(raw_bytes)
        )
        return (
            "dlq",
            {
                "error_type": type(exc).__name__,
                "error_message": str(exc)[:300],
                "raw_preview": preview[:512],
                "failed_at": _utc_now_iso(),
            },
        )


def run(argv: list[str] | None = None) -> None:
    """Launch the Apache Beam streaming or batch pipeline on Dataflow."""
    import apache_beam as beam
    from apache_beam import pvalue
    from apache_beam.options.pipeline_options import PipelineOptions, SetupOptions, StandardOptions

    parser = argparse.ArgumentParser(description="STR-10 Vision QC Dataflow Flex Template")
    parser.add_argument("--mode", choices=["stream", "batch"], default="stream")
    parser.add_argument("--input_subscription", default="", help="Pub/Sub subscription for streaming mode")
    parser.add_argument("--input_gcs_pattern", default="", help="GCS NDJSON pattern for batch mode")
    parser.add_argument("--output_table", required=True, help="BigQuery table PROJECT:DATASET.inspections")
    parser.add_argument("--dlq_topic", default="", help="Pub/Sub DLQ topic for malformed events")
    known_args, pipeline_args = parser.parse_known_args(argv)

    options = PipelineOptions(pipeline_args)
    options.view_as(SetupOptions).save_main_session = True
    if known_args.mode == "stream":
        options.view_as(StandardOptions).streaming = True

    class RouteAndNormalizeFn(beam.DoFn):
        def process(self, element: bytes | str):
            tag, record = route_event_with_dlq(element)
            if tag == "ok":
                yield record
            else:
                yield pvalue.TaggedOutput("dlq", json.dumps(record).encode("utf-8"))

    with beam.Pipeline(options=options) as p:
        if known_args.mode == "stream":
            if not known_args.input_subscription:
                raise ValueError("--input_subscription is required when --mode=stream")
            raw = p | "ReadPubSub" >> beam.io.ReadFromPubSub(subscription=known_args.input_subscription)
        else:
            if not known_args.input_gcs_pattern:
                raise ValueError("--input_gcs_pattern is required when --mode=batch")
            raw = p | "ReadGCS" >> beam.io.ReadFromText(known_args.input_gcs_pattern)

        routed = raw | "ParseAndGate" >> beam.ParDo(RouteAndNormalizeFn()).with_outputs("dlq", main="ok")

        write_method = (
            beam.io.WriteToBigQuery.Method.STORAGE_WRITE_API
            if known_args.mode == "stream"
            else beam.io.WriteToBigQuery.Method.FILE_LOADS
        )
        routed.ok | "WriteBigQuery" >> beam.io.WriteToBigQuery(
            table=known_args.output_table,
            write_disposition=beam.io.BigQueryDisposition.WRITE_APPEND,
            create_disposition=beam.io.BigQueryDisposition.CREATE_NEVER,
            method=write_method,
        )

        if known_args.dlq_topic:
            routed.dlq | "WriteDLQ" >> beam.io.WriteToPubSub(topic=known_args.dlq_topic)


if __name__ == "__main__":
    run()
