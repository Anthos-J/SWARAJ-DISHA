"""Strict Pydantic v2 request and response schemas for Global AI Factory Atlas."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.config import get_fx_rate

WorkloadType = Literal["pre_training", "fine_tuning", "inference", "hybrid_train_infer"]
PrecisionType = Literal["fp16", "bf16", "fp8"]
OwnershipMode = Literal["rent_cloud", "build_own", "either"]
SectorType = Literal["general", "bfsi", "government"]
MAX_BRIEF_CHARS = 200_000  # a long RFP; longer text is refused, longer PDF text is cut
IdText = Annotated[str, Field(min_length=1, max_length=80)]
ShortText = Annotated[str, Field(max_length=100)]
ComplianceList = Annotated[list[ShortText], Field(max_length=30)]
SovereigntyBand = Literal["Pass", "Conditional", "Gap"]
DispatchStatus = Literal["pending", "quoted", "shortlisted"]


class FreshnessProbeRequest(BaseModel):
    """How many source links to check. Unknown fields, such as a URL, are refused."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=15, ge=1, le=15)


class ClientBriefInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    client_name: str = Field(default="Confidential Enterprise Client", min_length=1, max_length=200)
    is_confidential: bool = False
    raw_input_text: Optional[str] = Field(default=None, max_length=MAX_BRIEF_CHARS)
    workload_type: WorkloadType = "pre_training"
    model_params_b: float = Field(default=70.0, gt=0.1, le=2000.0)
    concurrent_users: int = Field(default=1000, ge=0, le=50_000_000)
    precision: PrecisionType = "bf16"
    requested_gpu: Optional[ShortText] = None
    requested_gpu_count: Optional[int] = Field(default=None, ge=1, le=131072)
    ownership_mode: OwnershipMode = "rent_cloud"
    target_region: Optional[ShortText] = None
    residency_country: Optional[ShortText] = None
    compliance_required: ComplianceList = Field(default_factory=list)
    timeline_weeks: int = Field(default=13, ge=1, le=260)
    contract_months: int = Field(default=36, ge=1, le=120)
    max_budget_usd: Optional[float] = Field(default=None, gt=0, le=1e12)
    include_depin: bool = False
    include_consumer: bool = False
    storage_network_uplift_pct: float = Field(default=12.0, ge=0.0, le=100.0)
    managed_aiops_pct: float = Field(default=8.0, ge=0.0, le=100.0)
    hide_sample_prices: bool = False

    @field_validator("requested_gpu")
    @classmethod
    def normalize_empty_gpu(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        return s if s else None

    @field_validator("residency_country", "target_region")
    @classmethod
    def normalize_empty_str(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        return s if s else None


class ParsedBriefResponse(BaseModel):
    parser_mode: Literal["llm", "deterministic_fallback"]
    parser_provider: str
    extracted_text_preview: str
    spec: ClientBriefInput
    warnings: list[str] = Field(default_factory=list)


class SizingOutput(BaseModel):
    selected_gpu: str
    physics_chip_name: str
    physics_alias_note: Optional[str] = None
    gpu_count: int
    weight_memory_gb: float
    total_vram_required_gb: float
    vram_per_gpu_gb: float
    tdp_watts_per_gpu: float
    approx_chip_cost_usd: Optional[float] = None
    cluster_power_mw: float
    pue_and_overhead_multiplier: float = 1.45
    requires_high_speed_fabric: bool
    node_count_8gpu: int
    sizing_rationale: str


class FitSubScores(BaseModel):
    hardware: float
    readiness: float
    tco: float
    compliance: float
    trust: float


class PricingOption(BaseModel):
    offering_id: Optional[str] = None
    gpu_label: str
    commitment_tier: Optional[str] = None
    usd_per_gpu_hour: Optional[float] = None
    on_demand_usd_hr: Optional[float] = None
    interconnect: str = "unverified_confirm_rfq"
    is_from_price: bool = False
    source_url: Optional[str] = None
    checked_date: Optional[str] = None
    # "verified_clean" | "enterprise_quote" | "esds_client_rate" | "esds_rate_card"
    pricing_status: str
    # "atlas_clean" | "partner_verified_live" | "partner_rate_withheld" | "esds_client_rate" | "esds_rate_card"
    price_source: str = "atlas_clean"
    is_sample: bool = False  # a made-up ESDS price; every surface must say so
    inr_per_gpu_hour: Optional[float] = None  # rate-card prices are set in rupees


class FacilityTCO(BaseModel):
    contract_months: int
    total_hours: int
    hourly_rate_usd: Optional[float] = None
    commitment_tier_used: Optional[str] = None
    on_demand_hourly_usd: Optional[float] = None
    base_rental_usd: Optional[float] = None
    storage_network_usd: Optional[float] = None
    managed_aiops_usd: Optional[float] = None
    total_rental_usd: Optional[float] = None
    total_on_demand_usd: Optional[float] = None
    rental_12m_usd: Optional[float] = None
    rental_24m_usd: Optional[float] = None
    rental_36m_usd: Optional[float] = None
    turnkey_capex_usd: Optional[float] = None
    turnkey_colocation_opex_usd: Optional[float] = None
    turnkey_total_usd: Optional[float] = None
    payback_month: Optional[int] = None
    cost_of_delay_monthly_usd: float = 0.0
    delay_risk_active: bool = False
    delay_reason: Optional[str] = None


class FacilityMatch(BaseModel):
    rank: int
    facility_id: str
    provider_id: str
    provider_name: str
    site_name: str
    supply_bucket: str
    country: str
    city_or_region: Optional[str] = None
    lat: float
    lng: float
    coord_precision: str
    status: str
    energized_mw: Optional[float] = None
    peak_planned_mw: Optional[float] = None
    gpu_models: Optional[str] = None
    compliance_tags: Optional[str] = None
    official_url: Optional[str] = None
    fit_score: float
    sub_scores: FitSubScores
    recommendation_badge: Optional[str] = None
    pricing: PricingOption
    tco: FacilityTCO
    reasons: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    is_esds_native: bool = False
    has_live_overlay: bool = False
    provenance_badge: Optional[str] = None
    live_overlay: Optional[dict[str, Any]] = None


class SplitLeg(BaseModel):
    facility_id: str
    provider_id: str
    provider_name: str
    site_name: str
    supply_bucket: str
    country: str
    city_or_region: Optional[str] = None
    lat: float
    lng: float
    gpu_label: str
    usd_per_gpu_hour: Optional[float] = None
    commitment_tier: Optional[str] = None
    energized_mw: Optional[float] = None
    status: str
    interconnect: str = "unverified_confirm_rfq"
    role_rationale: str


class SplitPlan(BaseModel):
    triggered: bool = True
    trigger_reason: str
    training_leg: SplitLeg
    inference_leg: SplitLeg
    estimated_savings_pct: Optional[float] = None
    local_baseline_usd_hr: Optional[float] = None
    unmapped_cheaper_reference: Optional[str] = None
    rationale: str
    arc_geojson: dict[str, Any]


class TCOSummary(BaseModel):
    gpu_label: str
    gpu_count: int
    contract_months: int
    cluster_power_mw: float
    global_clean_median_usd_hr: Optional[float] = None
    global_clean_min_usd_hr: Optional[float] = None
    global_on_demand_median_usd_hr: Optional[float] = None
    turnkey_capex_usd: Optional[float] = None
    turnkey_colocation_opex_usd: Optional[float] = None
    turnkey_total_usd: Optional[float] = None
    estimated_3yr_deal_value_usd: float
    storage_network_uplift_pct: float
    managed_aiops_pct: float
    assumptions: list[str] = Field(default_factory=list)


class MatchResponse(BaseModel):
    brief_id: str
    client_name: str
    is_confidential: bool
    sizing: SizingOutput
    matches: list[FacilityMatch]
    total_candidates_evaluated: int
    split_plan: Optional[SplitPlan] = None
    tco_summary: TCOSummary
    created_at: str
    # The brief exactly as submitted, so exports and RFQs reuse its real requirements
    spec: Optional[ClientBriefInput] = None


class SavedBriefSummary(BaseModel):
    brief_id: str
    client_name: str
    is_confidential: bool
    raw_input_text: str
    workload_type: str
    requested_gpu: str
    gpu_count: int
    cluster_power_mw: float
    residency_country: Optional[str] = None
    estimated_3yr_value_usd: Optional[float] = None
    has_split_plan: bool
    top_match_name: Optional[str] = None
    created_at: str


class RFQCreateRequest(BaseModel):
    brief_id: Optional[IdText] = None
    facility_ids: list[IdText] = Field(..., min_length=1, max_length=5)
    client_label: Optional[str] = Field(default=None, max_length=200)
    is_confidential: bool = True
    gpu_label: Optional[ShortText] = None
    gpu_count: Optional[int] = Field(default=None, ge=1, le=131072)
    cluster_power_mw: Optional[float] = Field(default=None, ge=0.0, le=10_000.0)
    contract_months: int = Field(default=36, ge=1, le=120)
    timeline_weeks: int = Field(default=13, ge=1, le=260)
    compliance_required: ComplianceList = Field(default_factory=list)
    requires_high_speed_fabric: bool = True
    residency_country: Optional[str] = Field(default=None, max_length=100)
    ownership_mode: Optional[OwnershipMode] = None
    # Shown to every invited supplier
    supplier_notes: Optional[str] = Field(default=None, max_length=2000)
    # ESDS only. The old `notes` field maps here because it was never safe to send out.
    internal_notes: Optional[str] = Field(
        default=None,
        max_length=4000,
        validation_alias=AliasChoices("internal_notes", "notes"),
    )
    # Added to the checklist every supplier sees; the scorecard writes them without names
    sovereignty_questions: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(
        default_factory=list, max_length=30
    )
    # Set after a user has seen the warning that supplier notes name the client
    acknowledge_name_warning: bool = False


class VendorQuoteSubmit(BaseModel):
    quoted_usd_hr: float = Field(..., gt=0.0, le=500.0)
    commitment_offered: str = Field(..., min_length=1, max_length=100)
    handover_weeks: int = Field(..., ge=0, le=260)
    sla_uptime_pct: float = Field(..., ge=50.0, le=100.0)
    spare_node_pct: Optional[float] = Field(default=None, ge=0.0, le=50.0)
    interconnect_confirmed: str = Field(default="unverified_confirm_rfq", min_length=1, max_length=120)
    vendor_notes: Optional[str] = Field(default=None, max_length=2000)


class BenchmarkCreate(BaseModel):
    rfq_id: IdText
    provider_id: IdText
    nccl_busbw_gbps: float = Field(..., ge=0.0, le=5000.0)
    tokens_per_sec: float = Field(..., ge=0.0, le=1_000_000.0)
    storage_read_gbps: float = Field(..., ge=0.0, le=5000.0)
    thermal_throttle_detected: bool = False
    verified_by: str = Field(..., min_length=1, max_length=120)


class QuoteEvaluationRequest(BaseModel):
    gpu_label: str = Field(..., min_length=1, max_length=60)
    commitment_tier: str = Field(default="reserved_3yr_plus", max_length=60)
    quoted_usd_hr: float = Field(..., gt=0.0, le=500.0)
    interconnect: str = Field(default="unverified_confirm_rfq", max_length=80)
    supply_bucket: str = Field(default="neocloud", max_length=60)


class QuoteEvaluation(BaseModel):
    gpu_label: str
    commitment_tier: str
    quoted_usd_hr: float
    benchmark_usd_hr: float
    empirical_median_usd_hr: Optional[float] = None
    emp_min_usd_hr: Optional[float] = None
    p25_usd_hr: Optional[float] = None
    p75_usd_hr: Optional[float] = None
    emp_max_usd_hr: Optional[float] = None
    ml_predicted_usd_hr: float
    sample_count: int
    method: Literal["empirical_plus_ml", "ml_ridge_estimate"]
    delta_pct: float
    verdict: Literal["Strong Deal", "Fair Market", "Above Market"]
    model_cv_r2: float
    model_cv_mae_usd_hr: float
    training_rows: int
    caveat: str


class PricingModelStats(BaseModel):
    training_rows: int
    outlier_rows_excluded: int
    imputed_row_count: int
    cv_r2: float
    cv_mae_usd_hr: float
    cv_mape_pct: float
    supported_gpus: list[str]
    physics_medians: dict[str, float]


class BrokerageDefaults(BaseModel):
    fx_usd_to_inr: float


class BrokerageSimulationRequest(BaseModel):
    gpu_label: str = Field(default="B300", min_length=1, max_length=60)
    gpu_count: int = Field(default=64, ge=1, le=131072)
    contract_months: int = Field(default=36, ge=1, le=120)
    wholesale_usd_hr: float = Field(..., gt=0.0, le=100.0)
    fx_usd_to_inr: float = Field(default_factory=get_fx_rate, gt=0.0, le=500.0)
    wholesale_spread_pct: float = Field(default=6.0, ge=0.0, le=50.0)
    include_swaraj_portable_cloud: bool = True
    swaraj_portable_cloud_pct: float = Field(default=8.0, ge=0.0, le=50.0)
    include_swaraj_bodhi_aiops: bool = True
    swaraj_bodhi_aiops_pct: float = Field(default=5.0, ge=0.0, le=50.0)
    include_managed_security: bool = True
    managed_security_pct: float = Field(default=4.0, ge=0.0, le=50.0)
    include_fx_hedge_buffer: bool = True
    fx_hedge_buffer_pct: float = Field(default=3.0, ge=0.0, le=50.0)


class BrokerageLineItem(BaseModel):
    key: str
    label: str
    enabled: bool
    pct_of_wholesale: float
    amount_usd: float
    amount_inr_cr: float


class BrokerageSimulationResult(BaseModel):
    gpu_label: str
    gpu_count: int
    contract_months: int
    total_gpu_hours: int
    wholesale_usd_hr: float
    fx_usd_to_inr: float
    wholesale_total_usd: float
    wholesale_total_inr_cr: float
    line_items: list[BrokerageLineItem]
    swaraj_cloud_usd: float
    swaraj_bodhi_usd: float
    managed_security_usd: float
    fx_hedge_usd: float
    spread_usd: float
    total_uplift_usd: float
    total_uplift_inr_cr: float
    client_total_usd: float
    client_total_inr_cr: float
    effective_client_usd_hr: float
    effective_client_inr_hr: float
    total_markup_pct: float
    gross_margin_pct: float


class ShortlistEvaluationRequest(BaseModel):
    """Facilities plus the brief they are judged against (shared by Compare and BoQ).

    Without an active brief, `ownership_mode` is "either" and nothing is required.
    """

    brief_id: Optional[IdText] = None
    facility_ids: list[IdText] = Field(..., min_length=1, max_length=5)
    gpu_label: str = Field(default="B300", min_length=1, max_length=60)
    gpu_count: int = Field(default=64, ge=1, le=131072)
    contract_months: int = Field(default=36, ge=1, le=120)
    timeline_weeks: int = Field(default=13, ge=1, le=260)
    storage_network_uplift_pct: float = Field(default=12.0, ge=0.0, le=100.0)
    managed_aiops_pct: float = Field(default=8.0, ge=0.0, le=100.0)
    client_name: str = Field(default="Confidential Enterprise Client", max_length=200)
    is_confidential: bool = True
    compliance_required: ComplianceList = Field(default_factory=list)
    workload_type: WorkloadType = "pre_training"
    model_params_b: float = Field(default=70.0, gt=0.1, le=2000.0)
    concurrent_users: int = Field(default=1000, ge=0, le=50_000_000)
    precision: PrecisionType = "bf16"
    ownership_mode: OwnershipMode = "either"
    target_region: Optional[ShortText] = None
    residency_country: Optional[ShortText] = None
    include_depin: bool = False
    include_consumer: bool = False
    brokerage_scenario: Optional[BrokerageSimulationRequest] = None
    # Files shared with a client leave out made-up prices, so the site shows "Enterprise Quote"
    hide_sample_prices: bool = False

    def to_brief(self) -> ClientBriefInput:
        """Build the brief the engine scores, so every surface uses the same inputs."""
        return ClientBriefInput(
            client_name=self.client_name.strip()[:200] or "Confidential Enterprise Client",
            is_confidential=self.is_confidential,
            workload_type=self.workload_type,
            model_params_b=self.model_params_b,
            concurrent_users=self.concurrent_users,
            precision=self.precision,
            requested_gpu=self.gpu_label,
            requested_gpu_count=self.gpu_count,
            ownership_mode=self.ownership_mode,
            target_region=self.target_region,
            residency_country=self.residency_country,
            compliance_required=self.compliance_required,
            timeline_weeks=self.timeline_weeks,
            contract_months=self.contract_months,
            include_depin=self.include_depin,
            include_consumer=self.include_consumer,
            storage_network_uplift_pct=self.storage_network_uplift_pct,
            managed_aiops_pct=self.managed_aiops_pct,
            hide_sample_prices=self.hide_sample_prices,
        )


class RateCardServiceLine(BaseModel):
    name: ShortText
    quantity: float = Field(gt=0, le=1_000_000)


class RateCardEstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gpu_label: str = Field(min_length=1, max_length=60)
    gpu_count: int = Field(ge=1, le=131072)
    term_years: Literal[1, 3, 5] = 3
    services: list[RateCardServiceLine] = Field(default_factory=list, max_length=50)
    india_only: bool = False


class RateCardCostLine(BaseModel):
    label: str
    detail: str
    total_inr: float


class MarketPrice(BaseModel):
    """One company's lowest public price for the same GPU."""

    provider_name: str
    country: str
    commitment_tier: str
    usd_per_gpu_hour: float
    inr_per_gpu_hour: float
    vs_esds_pct: Optional[float] = None  # above 0 means dearer than ESDS


class RateCardEstimate(BaseModel):
    gpu_label: str
    gpu_count: int
    term_years: int
    is_sample: bool
    fx_usd_to_inr: float
    esds_inr_per_gpu_hour: Optional[float] = None  # None means "Enterprise Quote"
    esds_usd_per_gpu_hour: Optional[float] = None
    lines: list[RateCardCostLine] = Field(default_factory=list)
    total_inr: Optional[float] = None
    total_usd: Optional[float] = None
    market: list[MarketPrice] = Field(default_factory=list)
    market_companies: int = 0
    market_median_usd: Optional[float] = None


class RateCardUploadResult(BaseModel):
    """`applied` is false for a check, and whenever there are problems to fix."""

    applied: bool
    problems: list[str] = Field(default_factory=list)
    name: Optional[str] = None
    is_sample: Optional[bool] = None
    gpu_count: int = 0
    service_count: int = 0


class BrokerageVendorItem(BaseModel):
    provider_name: Optional[str] = Field(default=None, max_length=200)
    site_name: Optional[str] = Field(default=None, max_length=240)
    wholesale_usd_hr: Optional[float] = Field(default=None, gt=0.0, le=500.0)


class BOQExportRequest(ShortlistEvaluationRequest):
    anonymized_code: Optional[str] = Field(default=None, max_length=120)
    brokerage_items: Optional[list[BrokerageVendorItem]] = Field(default=None, max_length=20)
    # False keeps the ESDS client rate on the client sheets but leaves out the margin sheet
    include_internal_sheet: bool = True
    # Internal switch (decision D2): client files otherwise say "Partner A". ESDS is always named.
    reveal_partner_names: bool = False


class ProposalPDFRequest(ShortlistEvaluationRequest):
    anonymized_code: Optional[str] = Field(default=None, max_length=120)
    # Left empty, both are read from the brief
    target_residency: Optional[str] = Field(default=None, max_length=100)
    sector: Optional[SectorType] = None
    include_esds_wrapper: bool = False
    include_internal_margin: bool = False
    reveal_partner_names: bool = False


class ClientDocumentShare(BaseModel):
    """Share one file with one client. Send one of `proposal` (PDF), `boq` (Excel) or `quote_id`."""

    user_id: IdText
    title: str = Field(..., min_length=1, max_length=160)
    proposal: Optional[ProposalPDFRequest] = None
    boq: Optional[BOQExportRequest] = None
    quote_id: Optional[IdText] = None

    @model_validator(mode="after")
    def exactly_one_file(self) -> "ClientDocumentShare":
        if sum(x is not None for x in (self.proposal, self.boq, self.quote_id)) != 1:
            raise ValueError("Send one of proposal, boq or quote_id.")
        return self


class PersonUpdate(BaseModel):
    """An Ops Admin links a partner to their provider, or turns an account off."""

    model_config = ConfigDict(extra="forbid")

    provider_id: Optional[IdText] = None
    is_disabled: bool = False


class SovereigntyScorecardRequest(BaseModel):
    facility_ids: list[IdText] = Field(..., min_length=1, max_length=5)
    target_residency: str = Field(default="India", max_length=100)
    sector: SectorType = "general"
    include_esds_wrapper: bool = False
    # Both legs of the match's split plan, scored beside the shortlist
    split_training_facility_id: Optional[IdText] = None
    split_inference_facility_id: Optional[IdText] = None


class ScorecardEvidence(BaseModel):
    text: str
    source: str
    url: Optional[str] = None


class PillarScore(BaseModel):
    key: str
    label: str
    weight_pct: int
    score: float
    band: SovereigntyBand
    evidence: list[ScorecardEvidence]
    gaps: list[str]
    rfq_questions: list[str]
    citation_ids: list[str]


class SiteScorecard(BaseModel):
    facility_id: str
    provider_id: str
    provider_name: str
    site_name: str
    supply_bucket: str
    country: str
    is_esds_native: bool
    overall_score: float
    overall_band: SovereigntyBand
    overall_without_wrapper: float
    overall_with_wrapper: float
    band_without_wrapper: SovereigntyBand
    band_with_wrapper: SovereigntyBand
    pillars: list[PillarScore]
    notes: list[str] = Field(default_factory=list)


class SplitScorecard(BaseModel):
    label: str
    training: SiteScorecard
    inference: SiteScorecard


class RegulatoryCitation(BaseModel):
    id: str
    title: str
    claim: str
    source_url: str
    date_checked: str
    approver: Optional[str] = None


class SovereigntyScorecardResponse(BaseModel):
    target_residency: str
    sector: SectorType
    include_esds_wrapper: bool
    sites: list[SiteScorecard]
    split_plan: Optional[SplitScorecard] = None
    rfq_checklist: list[str]
    citations: list[RegulatoryCitation]
    disclaimer: str


class CompareEvaluateRequest(ShortlistEvaluationRequest):
    # "client" withholds partner wholesale rates; "brokerage" is the internal desk
    view: Literal["client", "brokerage"] = "client"


class CompareRow(BaseModel):
    match: FacilityMatch
    in_brief_scope: bool
    client_rate_usd_hr: Optional[float] = None
    client_total_usd: Optional[float] = None


class CompareResponse(BaseModel):
    view: Literal["client", "brokerage"]
    sizing: SizingOutput
    contract_months: int
    turnkey_capex_usd: Optional[float] = None
    turnkey_colocation_opex_usd: Optional[float] = None
    turnkey_total_usd: Optional[float] = None
    rows: list[CompareRow]
    unavailable_facility_ids: list[str] = Field(default_factory=list)


SubmissionType = Literal["claim_existing_pin", "map_unmapped_provider", "new_facility"]


class PartnerSubmissionCreate(BaseModel):
    submission_type: SubmissionType
    facility_id: Optional[str] = Field(default=None, max_length=80)
    provider_id: Optional[str] = Field(default=None, max_length=80)
    provider_name: Optional[str] = Field(default=None, max_length=200)
    site_name: Optional[str] = Field(default=None, max_length=240)
    supply_bucket: str = Field(default="neocloud", max_length=60)
    country: Optional[str] = Field(default=None, max_length=100)
    city_or_region: Optional[str] = Field(default=None, max_length=160)
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lng: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    available_gpu_model: str = Field(..., min_length=1, max_length=100)
    available_gpu_count: int = Field(..., gt=0, le=131072)
    wholesale_usd_hr: Optional[float] = Field(default=None, gt=0.0, le=500.0)
    commitment_offered: str = Field(default="reserved_3yr_plus", min_length=1, max_length=80)
    handover_weeks: Optional[int] = Field(default=None, ge=0, le=260)
    interconnect_confirmed: str = Field(default="unverified_confirm_rfq", min_length=1, max_length=120)
    energized_mw_live: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    cooling_type: Optional[str] = Field(default=None, max_length=160)
    compliance_notes: Optional[str] = Field(default=None, max_length=1000)
    contact_name: str = Field(..., min_length=1, max_length=160)
    contact_email: str = Field(..., min_length=3, max_length=200)
    evidence_url: Optional[str] = Field(default=None, max_length=500)

    @field_validator("evidence_url")
    @classmethod
    def validate_evidence_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if not (s.startswith("http://") or s.startswith("https://")):
            raise ValueError("evidence_url must start with http:// or https://")
        return s

    @field_validator("facility_id", "provider_id", "provider_name", "site_name", "country", "city_or_region")
    @classmethod
    def strip_optional(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        return s if s else None


class PartnerPriceCheckResult(BaseModel):
    """Supplier-safe price feedback: the verdict only, never ESDS's benchmark."""

    gpu_label: str
    commitment_tier: str
    verdict: Literal["Strong Deal", "Fair Market", "Above Market"]


class PartnerReviewRequest(BaseModel):
    reviewer_notes: Optional[str] = Field(default=None, max_length=1000)
