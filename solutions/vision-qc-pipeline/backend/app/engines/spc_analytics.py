"""BQML ARIMA_PLUS SPC Anomaly Detection & Defect Pareto Analytics (with Offline EWMA Fallback)."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import DefectSeverity, ParetoItem, QCPackDefinition, SPCPoint, SPCSummaryResponse
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)

# Deterministic shift profiles per pack (60 daily shifts, planted spike on latest shift index 59).
_PACK_SPC_PROFILES: dict[str, dict[str, Any]] = {
    "pcb_electronics_qc": {
        "line_id": "SMT-LINE-04",
        "base_rate": 0.022,
        "amp": 0.005,
        "base_volume": 480,
        "spike_rate": 0.148,
        "weights": [("SOLDER_BRIDGE", 0.44), ("MISSING_COMPONENT", 0.24), ("FLUX_RESIDUE", 0.32)],
    },
    "retail_shelf_planogram": {
        "line_id": "AISLE-07",
        "base_rate": 0.031,
        "amp": 0.006,
        "base_volume": 360,
        "spike_rate": 0.164,
        "weights": [
            ("OUT_OF_STOCK", 0.46),
            ("PRICE_TAG_MISMATCH", 0.26),
            ("MISPLACED_SKU", 0.18),
            ("SEAL_BREACHED", 0.10),
        ],
    },
    "construction_surface_qc": {
        "line_id": "PIER-B12",
        "base_rate": 0.018,
        "amp": 0.004,
        "base_volume": 240,
        "spike_rate": 0.133,
        "weights": [("SPALL_EXPOSED_REBAR", 0.58), ("STRUCTURAL_CRACK", 0.42)],
    },
}

_ANCHOR_END_UTC = datetime(2026, 12, 18, 0, 0, 0, tzinfo=timezone.utc)


def build_seed_shift_telemetry(pack: QCPackDefinition, *, num_shifts: int = 60) -> list[dict[str, Any]]:
    """Generate deterministic daily shift telemetry rows matching BigQuery shift_telemetry DDL."""
    profile = _PACK_SPC_PROFILES.get(
        pack.pack_id,
        {
            "line_id": "LINE-01",
            "base_rate": 0.025,
            "amp": 0.005,
            "base_volume": 300,
            "spike_rate": 0.14,
            "weights": [(t.defect_code, 1.0 / max(1, len(pack.defect_taxonomy))) for t in pack.defect_taxonomy],
        },
    )
    weights: list[tuple[str, float]] = profile["weights"] or [("DEFECT", 1.0)]
    start_ts = _ANCHOR_END_UTC - timedelta(days=num_shifts - 1)
    rows: list[dict[str, Any]] = []

    for idx in range(num_shifts):
        ts = start_ts + timedelta(days=idx)
        vol = int(profile["base_volume"] + ((idx * 17) % 45) - 20)
        if idx == num_shifts - 1:
            rate = float(profile["spike_rate"])
            top_code, top_w = weights[0][0], max(0.55, weights[0][1])
        else:
            wave = math.sin(idx * 0.45) * float(profile["amp"])
            jitter = (((idx * 13) % 7) - 3) * 0.0009
            rate = max(0.004, min(0.08, float(profile["base_rate"]) + wave + jitter))
            # Rotate top defect deterministically weighted by profile share
            bucket = (idx * 29) % 100 / 100.0
            acc = 0.0
            top_code, top_w = weights[0]
            for code, w in weights:
                acc += w
                if bucket <= acc:
                    top_code, top_w = code, w
                    break

        defects = max(1, int(round(vol * rate)))
        actual_rate = round(defects / vol, 5)
        top_count = max(1, int(round(defects * min(0.75, max(0.35, top_w)))))
        rows.append(
            {
                "pack_id": pack.pack_id,
                "shift_ts": ts.isoformat().replace("+00:00", "Z"),
                "shift_label": ts.strftime("%b %d"),
                "line_id": profile["line_id"],
                "inspected_count": vol,
                "defect_count": defects,
                "defect_rate": actual_rate,
                "top_defect_code": top_code,
                "top_defect_count": top_count,
            }
        )
    return rows


def _build_pareto(pack: QCPackDefinition, counts: dict[str, int]) -> list[ParetoItem]:
    tax_map = {t.defect_code: t for t in pack.defect_taxonomy}
    total = sum(v for v in counts.values() if v > 0)
    if total <= 0:
        return []
    ordered = sorted(((k, v) for k, v in counts.items() if v > 0), key=lambda kv: kv[1], reverse=True)
    items: list[ParetoItem] = []
    cum = 0.0
    for code, cnt in ordered:
        share = round((cnt / total) * 100.0, 1)
        cum = round(min(100.0, cum + share), 1)
        tax = tax_map.get(code)
        items.append(
            ParetoItem(
                defect_code=code,
                label=tax.name if tax else code.replace("_", " ").title(),
                severity=tax.default_severity if tax else DefectSeverity.MINOR,
                count=cnt,
                share_pct=share,
                cumulative_pct=cum,
            )
        )
    if items:
        items[-1] = items[-1].model_copy(update={"cumulative_pct": 100.0})
    return items


def _compute_offline_ewma(rows: list[dict[str, Any]]) -> list[SPCPoint]:
    """Deterministic EWMA +/- 3-sigma control limits for offline Replay SPC charts."""
    lam = 0.25
    baseline_rates = [float(r["defect_rate"]) for r in rows[:-1]] or [float(r["defect_rate"]) for r in rows]
    mean = sum(baseline_rates) / max(1, len(baseline_rates))
    var = sum((x - mean) ** 2 for x in baseline_rates) / max(1, len(baseline_rates))
    sigma = max(0.0025, math.sqrt(var))

    ewma = mean
    points: list[SPCPoint] = []
    for idx, r in enumerate(rows):
        rate = float(r["defect_rate"])
        factor = math.sqrt((lam / (2.0 - lam)) * (1.0 - (1.0 - lam) ** (2 * (idx + 1))))
        half_band = 3.0 * sigma * max(0.65, factor * 1.45)
        lower = round(max(0.0, ewma - half_band), 5)
        upper = round(min(1.0, ewma + half_band), 5)
        z = abs(rate - ewma) / max(0.001, half_band / 3.0)
        is_anom = rate > upper or rate < lower
        prob = round(min(0.9999, max(0.05, math.erf(z / math.sqrt(2.0)))), 4)
        points.append(
            SPCPoint(
                shift_ts=str(r["shift_ts"]),
                shift_label=str(r["shift_label"]),
                inspected_count=int(r["inspected_count"]),
                defect_count=int(r["defect_count"]),
                defect_rate=round(rate, 5),
                lower_bound=lower,
                upper_bound=upper,
                is_anomaly=is_anom,
                anomaly_probability=prob,
            )
        )
        # Update EWMA without letting a verified spike corrupt subsequent baseline tracking
        if not is_anom:
            ewma = lam * rate + (1.0 - lam) * ewma
    return points


class SPCAnalyticsEngine:
    """Queries BQML ARIMA_PLUS ML.DETECT_ANOMALIES & Pareto breakdown with offline EWMA fallback."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    def get_spc_summary(self, *, pack_id: str, use_live_bq: bool = False) -> SPCSummaryResponse:
        pack = self.registry.get_pack(pack_id)
        if use_live_bq and self.settings.live_capable:
            try:
                return self._query_bqml_spc(pack)
            except Exception as exc:
                logger.warning("BQML ARIMA_PLUS SPC query failed, falling back to offline EWMA: %s", exc)

        rows = build_seed_shift_telemetry(pack)
        series = _compute_offline_ewma(rows)
        counts: dict[str, int] = {}
        for r in rows:
            code = str(r.get("top_defect_code") or "")
            if code:
                counts[code] = counts.get(code, 0) + int(r.get("top_defect_count") or 0)
        return self._assemble_summary(
            pack=pack,
            source="offline_ewma_spc",
            model_name="ewma_3sigma_offline",
            series=series,
            pareto=_build_pareto(pack, counts),
        )

    def _query_bqml_spc(self, pack: QCPackDefinition) -> SPCSummaryResponse:
        from google.cloud import bigquery

        bq = self.clients.bigquery()
        proj = self.settings.gcp_project_id
        ds = self.settings.bq_dataset
        model_fqn = f"{proj}.{ds}.{self.settings.bqml_spc_model}"
        tel_fqn = f"{proj}.{ds}.shift_telemetry"

        sql = f"""
        SELECT
          t.shift_ts,
          t.shift_label,
          t.inspected_count,
          t.defect_count,
          t.defect_rate,
          t.top_defect_code,
          t.top_defect_count,
          a.lower_bound,
          a.upper_bound,
          a.is_anomaly,
          a.anomaly_probability
        FROM ML.DETECT_ANOMALIES(
          MODEL `{model_fqn}`,
          STRUCT(0.95 AS anomaly_prob_threshold)
        ) AS a
        JOIN `{tel_fqn}` AS t
          ON a.pack_id = t.pack_id AND a.shift_ts = t.shift_ts
        WHERE t.pack_id = @pack_id
        ORDER BY t.shift_ts ASC
        """
        job_cfg = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("pack_id", "STRING", pack.pack_id)],
            maximum_bytes_billed=self.settings.max_bytes_billed,
            labels=self.settings.gcp_labels(component="bqml_spc_anomalies"),
        )
        rows = list(bq.query(sql, job_config=job_cfg).result(timeout=30.0))
        if not rows:
            raise RuntimeError(f"No shift_telemetry rows returned from ML.DETECT_ANOMALIES for {pack.pack_id}")

        series: list[SPCPoint] = []
        counts: dict[str, int] = {}
        for row in rows:
            ts_val = row["shift_ts"]
            ts_iso = ts_val.isoformat().replace("+00:00", "Z") if hasattr(ts_val, "isoformat") else str(ts_val)
            lb = float(row["lower_bound"]) if row["lower_bound"] is not None else 0.0
            ub = float(row["upper_bound"]) if row["upper_bound"] is not None else float(row["defect_rate"])
            prob = float(row["anomaly_probability"]) if row["anomaly_probability"] is not None else 0.0
            series.append(
                SPCPoint(
                    shift_ts=ts_iso,
                    shift_label=str(row["shift_label"]),
                    inspected_count=int(row["inspected_count"]),
                    defect_count=int(row["defect_count"]),
                    defect_rate=round(float(row["defect_rate"]), 5),
                    lower_bound=round(max(0.0, lb), 5),
                    upper_bound=round(min(1.0, max(lb, ub)), 5),
                    is_anomaly=bool(row["is_anomaly"]),
                    anomaly_probability=round(max(0.0, min(1.0, prob)), 4),
                )
            )
            code = str(row["top_defect_code"] or "")
            if code:
                counts[code] = counts.get(code, 0) + int(row["top_defect_count"] or 0)

        return self._assemble_summary(
            pack=pack,
            source="bqml_arima_plus",
            model_name=self.settings.bqml_spc_model,
            series=series,
            pareto=_build_pareto(pack, counts),
        )

    @staticmethod
    def _assemble_summary(
        *,
        pack: QCPackDefinition,
        source: str,
        model_name: str,
        series: list[SPCPoint],
        pareto: list[ParetoItem],
    ) -> SPCSummaryResponse:
        total_insp = sum(p.inspected_count for p in series)
        total_def = sum(p.defect_count for p in series)
        avg_rate = round(total_def / max(1, total_insp), 5)
        anom_cnt = sum(1 for p in series if p.is_anomaly)
        latest_rate = series[-1].defect_rate if series else 0.0
        return SPCSummaryResponse(
            pack_id=pack.pack_id,
            source=source,  # type: ignore[arg-type]
            model_name=model_name,
            total_inspected=total_insp,
            total_defects=total_def,
            avg_defect_rate=avg_rate,
            anomaly_count=anom_cnt,
            latest_defect_rate=latest_rate,
            series=series,
            pareto=pareto,
        )
