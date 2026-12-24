"""Local deterministic Fair-Market Quote ML evaluator (Ridge on log1p USD/GPU-hr).

Trains cleanly in memory from the data version in use (<1s) using strictly clean
offerings (is_outlier_flagged = 0; 1,021 rows in the original data/processed/atlas.db). Zero external
GPUs or opaque .joblib artifacts committed to Git.

Safeguard #4: Joins chip_specs strictly on amcompute_gpu_label after explicit
superchip physics aliasing, tracking exact imputed_row_count (327 rows in the original).
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import KFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from backend.db import active_atlas_path, get_atlas_conn
from backend.schemas import PricingModelStats, QuoteEvaluation

# Explicit superchip alias map -> chip_specs.amcompute_gpu_label values
ML_PHYSICS_ALIASES: dict[str, str] = {
    "GB300": "B300",
    "GB200": "B200",
    "GH200": "H200",
    "H100 PCIe / NVL": "H100 SXM",
    "A100 40GB": "A100 80GB",
}

CAT_COLS: list[str] = ["gpu_label", "commitment_tier", "interconnect", "supply_bucket"]
PHYSICS_COLS: list[str] = ["tdp_watts", "memory_gb", "h100_equivalent", "approx_chip_cost_usd"]
NUM_COLS: list[str] = PHYSICS_COLS + ["is_from_price"]

CANONICAL_TIERS: frozenset[str] = frozenset(
    {
        "on_demand",
        "spot",
        "reserved_short",
        "reserved_1yr",
        "reserved_2yr",
        "reserved_3yr_plus",
        "reserved_unspecified",
        "indicative_quote",
    }
)


def normalize_commitment_tier(raw: Optional[str]) -> str:
    """Map free-text RFQ commitment labels into one of the 8 normalized tiers."""
    if not raw:
        return "reserved_3yr_plus"
    s = raw.strip().lower()
    if s in CANONICAL_TIERS:
        return s
    if "spot" in s or "preempt" in s or "interrupt" in s:
        return "spot"
    if "on-demand" in s or "on demand" in s or "flexible" in s or "hourly" in s:
        return "on_demand"
    if "3" in s and ("yr" in s or "year" in s or "36" in s):
        return "reserved_3yr_plus"
    if "2" in s and ("yr" in s or "year" in s or "24" in s):
        return "reserved_2yr"
    if "1" in s and ("yr" in s or "year" in s or "12" in s):
        return "reserved_1yr"
    if "short" in s or "month" in s or "quarter" in s or "6 mo" in s or "3 mo" in s:
        return "reserved_short"
    if "indicative" in s or "quote" in s:
        return "indicative_quote"
    if "reserv" in s:
        return "reserved_unspecified"
    return "reserved_3yr_plus"


def _normalize_interconnect_for_ml(raw: Optional[str]) -> str:
    """Normalize partner-entered interconnect strings cleanly for ML encoding."""
    if not raw:
        return "unverified_confirm_rfq"
    s = raw.strip()
    sl = s.lower()
    if sl in ("infiniband", "nvlink", "roce / ethernet", "unverified_confirm_rfq"):
        return s if s in ("InfiniBand", "NVLink", "RoCE / Ethernet", "unverified_confirm_rfq") else {
            "infiniband": "InfiniBand",
            "nvlink": "NVLink",
            "roce / ethernet": "RoCE / Ethernet",
            "unverified_confirm_rfq": "unverified_confirm_rfq",
        }[sl]
    if "infiniband" in sl or "ndr" in sl or "xdr" in sl or "hdr" in sl:
        return "InfiniBand"
    if "nvlink" in sl:
        return "NVLink"
    if "roce" in sl or "ethernet" in sl or "spectrum-x" in sl:
        return "RoCE / Ethernet"
    return "unverified_confirm_rfq"


class FairMarketQuoteEvaluator:
    """Hybrid Empirical-IQR + Ridge-on-log1p quote evaluator trained from clean atlas.db rows."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or active_atlas_path()).resolve()
        self.df: pd.DataFrame = pd.DataFrame()
        self.chip_physics_map: dict[str, dict[str, float]] = {}
        self.numeric_medians: dict[str, float] = {}
        self.pipeline: Pipeline | None = None
        self.training_rows: int = 0
        self.outlier_rows_excluded: int = 0
        self.imputed_row_count: int = 0
        self.cv_r2: float = 0.0
        self.cv_mae_usd_hr: float = 0.0
        self.cv_mape_pct: float = 0.0
        self.supported_gpus: list[str] = []
        self._fit()

    def _fit(self) -> None:
        with get_atlas_conn(self.db_path) as conn:
            offerings = conn.execute(
                """
                SELECT o.gpu_label, o.commitment_tier, o.interconnect, o.usd_per_gpu_hour,
                       o.is_from_price, p.supply_bucket
                FROM compute_offerings o
                JOIN providers p ON o.provider_id = p.provider_id
                WHERE o.is_outlier_flagged = 0
                """
            ).fetchall()
            self.outlier_rows_excluded = int(
                conn.execute(
                    "SELECT COUNT(*) FROM compute_offerings WHERE is_outlier_flagged = 1"
                ).fetchone()[0]
            )
            # Safeguard #4: Join strictly on amcompute_gpu_label
            specs = conn.execute(
                """
                SELECT amcompute_gpu_label, tdp_watts, memory_gb, h100_equivalent, approx_chip_cost_usd
                FROM chip_specs
                WHERE amcompute_gpu_label IS NOT NULL
                """
            ).fetchall()

        df = pd.DataFrame([dict(r) for r in offerings])
        specs_df = pd.DataFrame([dict(r) for r in specs])

        self.chip_physics_map = {}
        for _, row in specs_df.iterrows():
            key = str(row["amcompute_gpu_label"])
            self.chip_physics_map[key] = {
                col: float(row[col]) if pd.notna(row[col]) else np.nan for col in PHYSICS_COLS
            }

        # Map each offering's gpu_label through explicit alias map -> strict amcompute_gpu_label join
        df["_join_label"] = df["gpu_label"].map(lambda g: ML_PHYSICS_ALIASES.get(str(g), str(g)))
        joined = df.merge(
            specs_df,
            how="left",
            left_on="_join_label",
            right_on="amcompute_gpu_label",
        )

        # Track exact count of clean rows lacking direct chip_specs match (327 in the original)
        self.imputed_row_count = int(joined["amcompute_gpu_label"].isna().sum())

        # Compute medians dynamically from joined training DataFrame and store for inference
        self.numeric_medians = {}
        for col in PHYSICS_COLS:
            med = float(joined[col].median(skipna=True))
            self.numeric_medians[col] = med
            joined[col] = joined[col].fillna(med)

        joined["is_from_price"] = joined["is_from_price"].fillna(0).astype(float)
        joined["interconnect"] = joined["interconnect"].fillna("unverified_confirm_rfq").astype(str)
        joined["supply_bucket"] = joined["supply_bucket"].fillna("neocloud").astype(str)
        joined["commitment_tier"] = joined["commitment_tier"].fillna("reserved_unspecified").astype(str)
        joined["gpu_label"] = joined["gpu_label"].astype(str)
        joined["usd_per_gpu_hour"] = joined["usd_per_gpu_hour"].astype(float)

        self.df = joined
        self.training_rows = int(len(joined))
        self.supported_gpus = sorted(joined["gpu_label"].unique().tolist())

        X = joined[CAT_COLS + NUM_COLS]
        y_raw = joined["usd_per_gpu_hour"].to_numpy(dtype=float)
        y_log = np.log1p(y_raw)

        preprocessor = ColumnTransformer(
            transformers=[
                ("cat", OneHotEncoder(handle_unknown="ignore"), CAT_COLS),
                ("num", StandardScaler(), NUM_COLS),
            ]
        )
        pipeline = Pipeline(
            steps=[
                ("prep", preprocessor),
                ("ridge", Ridge(alpha=1.0)),
            ]
        )

        # 5-fold cross-validation metrics computed once at fit time
        kf = KFold(n_splits=5, shuffle=True, random_state=42)
        cv_pred_log = cross_val_predict(pipeline, X, y_log, cv=kf)
        cv_pred = np.maximum(0.05, np.expm1(cv_pred_log))

        self.cv_r2 = float(r2_score(y_raw, cv_pred))
        self.cv_mae_usd_hr = float(mean_absolute_error(y_raw, cv_pred))
        denom = np.maximum(y_raw, 0.05)
        self.cv_mape_pct = float(np.mean(np.abs((y_raw - cv_pred) / denom)) * 100.0)

        # Final fit on all clean rows
        pipeline.fit(X, y_log)
        self.pipeline = pipeline

    def _physics_for_gpu(self, gpu_label: str) -> dict[str, float]:
        join_key = ML_PHYSICS_ALIASES.get(gpu_label, gpu_label)
        spec = self.chip_physics_map.get(join_key)
        resolved: dict[str, float] = {}
        for col in PHYSICS_COLS:
            val = spec.get(col) if spec else np.nan
            resolved[col] = (
                float(val) if val is not None and not np.isnan(val) else self.numeric_medians[col]
            )
        return resolved

    def get_model_stats(self) -> PricingModelStats:
        return PricingModelStats(
            training_rows=self.training_rows,
            outlier_rows_excluded=self.outlier_rows_excluded,
            imputed_row_count=self.imputed_row_count,
            cv_r2=round(self.cv_r2, 3),
            cv_mae_usd_hr=round(self.cv_mae_usd_hr, 2),
            cv_mape_pct=round(self.cv_mape_pct, 1),
            supported_gpus=self.supported_gpus,
            physics_medians={k: round(v, 2) for k, v in self.numeric_medians.items()},
        )

    def evaluate_quote(
        self,
        gpu_label: str,
        commitment_tier: str,
        quoted_usd_hr: float,
        interconnect: str = "unverified_confirm_rfq",
        supply_bucket: str = "neocloud",
    ) -> QuoteEvaluation:
        if quoted_usd_hr <= 0:
            raise ValueError("quoted_usd_hr must be > 0")
        assert self.pipeline is not None

        norm_tier = normalize_commitment_tier(commitment_tier)
        norm_interconnect = _normalize_interconnect_for_ml(interconnect)
        sku = gpu_label.strip()

        # Empirical clean sample for exact (gpu_label, commitment_tier)
        subset = self.df[
            (self.df["gpu_label"].str.lower() == sku.lower())
            & (self.df["commitment_tier"] == norm_tier)
        ]["usd_per_gpu_hour"].to_numpy(dtype=float)

        sample_count = int(len(subset))
        emp_min: Optional[float] = None
        p25: Optional[float] = None
        emp_median: Optional[float] = None
        p75: Optional[float] = None
        emp_max: Optional[float] = None
        if sample_count > 0:
            emp_min = float(np.min(subset))
            p25 = float(np.percentile(subset, 25))
            emp_median = float(np.median(subset))
            p75 = float(np.percentile(subset, 75))
            emp_max = float(np.max(subset))

        # Always compute Ridge ML estimate using is_from_price = 0
        # Preserve canonical casing if SKU exists in training data
        matched_gpu_name = next(
            (g for g in self.supported_gpus if g.lower() == sku.lower()), sku
        )
        physics = self._physics_for_gpu(matched_gpu_name)
        row_df = pd.DataFrame(
            [
                {
                    "gpu_label": matched_gpu_name,
                    "commitment_tier": norm_tier,
                    "interconnect": norm_interconnect,
                    "supply_bucket": supply_bucket or "neocloud",
                    "tdp_watts": physics["tdp_watts"],
                    "memory_gb": physics["memory_gb"],
                    "h100_equivalent": physics["h100_equivalent"],
                    "approx_chip_cost_usd": physics["approx_chip_cost_usd"],
                    "is_from_price": 0.0,
                }
            ]
        )
        pred_log = float(self.pipeline.predict(row_df)[0])
        ml_pred = float(np.maximum(0.05, np.expm1(pred_log)))

        # Hybrid selection rule: sample_count >= 5 -> empirical median; else Ridge ML
        if sample_count >= 5 and emp_median is not None:
            benchmark_raw = emp_median
            method = "empirical_plus_ml"
        else:
            benchmark_raw = ml_pred
            method = "ml_ridge_estimate"

        benchmark_raw = max(benchmark_raw, 0.05)
        raw_delta_pct = ((quoted_usd_hr - benchmark_raw) / benchmark_raw) * 100.0

        if raw_delta_pct <= -10.0:
            verdict = "Strong Deal"
        elif raw_delta_pct <= 15.0:
            verdict = "Fair Market"
        else:
            verdict = "Above Market"

        return QuoteEvaluation(
            gpu_label=matched_gpu_name,
            commitment_tier=norm_tier,
            quoted_usd_hr=round(float(quoted_usd_hr), 4),
            benchmark_usd_hr=round(benchmark_raw, 2),
            empirical_median_usd_hr=round(emp_median, 2) if emp_median is not None else None,
            emp_min_usd_hr=round(emp_min, 2) if emp_min is not None else None,
            p25_usd_hr=round(p25, 2) if p25 is not None else None,
            p75_usd_hr=round(p75, 2) if p75 is not None else None,
            emp_max_usd_hr=round(emp_max, 2) if emp_max is not None else None,
            ml_predicted_usd_hr=round(ml_pred, 2),
            sample_count=sample_count,
            method=method,
            delta_pct=round(raw_delta_pct, 1),
            verdict=verdict,
            model_cv_r2=round(self.cv_r2, 3),
            model_cv_mae_usd_hr=round(self.cv_mae_usd_hr, 2),
            training_rows=self.training_rows,
            caveat=(
                f"Benchmark excludes {self.outlier_rows_excluded} outlier-flagged rows. "
                "Confirm dedicated cluster SLA & interconnect via RFQ."
            ),
        )


_EVALUATOR_LOCK = threading.Lock()
_EVALUATORS: dict[Path, FairMarketQuoteEvaluator] = {}
_KEEP_EVALUATORS = 3


def get_pricing_evaluator() -> FairMarketQuoteEvaluator:
    """The model for the data version in use, trained once per version. Published files never change."""
    path = active_atlas_path().resolve()
    model = _EVALUATORS.get(path)
    if model is None:
        with _EVALUATOR_LOCK:
            model = _EVALUATORS.get(path)
            if model is None:
                model = FairMarketQuoteEvaluator(path)
                while len(_EVALUATORS) >= _KEEP_EVALUATORS:
                    del _EVALUATORS[next(iter(_EVALUATORS))]
                _EVALUATORS[path] = model
    return model
