"""Engine R — Deterministic Tamil Nadu Revenue Records & Cadastral Verification.

Offline-first, zero-hallucination verification of Tamil Nadu revenue records
(Rural Patta/Chitta, Grama Natham Patta, A-Register, Urban TSLR Extract, FMB
Sketch, and Poramboke/Cadastral metadata) wired into Engine C before Engine D.
"""
from __future__ import annotations

from .revenue_identity_resolver import (
    TenureRegime,
    ParcelScopeExpectation,
    RevenueIdentityResolver,
    resolve_revenue_identity,
    registration_to_revenue_district,
    load_tngis_district_master,
    revenue_district_to_tngis_code,
    extract_tngis_ward_letters,
    extract_tngis_ward_village,
)
from .tngis_public_codes import build_viewchitta_fill_plan, resolve_rural_case, resolve_urban_case
from .revenue_cache_and_budget import (
    TNGIS_CAPTCHA_POLICY,
    TNGIS_PORTAL_LIMIT_STATUS,
    TNGIS_SAFE_HOURLY_PLACEHOLDER_CAP,
    TNGIS_SAFE_DAILY_PLACEHOLDER_CAP,
    RevenueCacheAndBudget,
)
from .patta_document_parser import (
    RecordType,
    PattaDocumentParser,
    parse_revenue_file,
    parse_revenue_text,
    parse_tngis_rural_ownership_json,
    parse_tngis_urban_tslr_json,
    normalize_revenue_record,
    compute_extent_sqft_and_precision,
)
from .revenue_crosscheck_engine import (
    IdentityGateStatus,
    ExtentCheckStatus,
    PattadarMatchStatus,
    ClassificationRiskStatus,
    RevenueCrosscheckEngine,
    verify_revenue_records,
    write_revenue_verification_log,
)
from .nilam_tslr_query import (
    NilamNameError,
    NilamWardUnresolvedError,
    cascade_body,
    match_code_or_name,
    parse_urban_xml,
    resolve_codes,
    split_survey,
)
from .nilam_tslr_http import (
    NilamCaptchaRequiredError,
    NilamPdfError,
    NilamTslrClient,
    RequestsTransport,
    tslr_route,
)
from .cadastral_map_renderer import (
    CadastralMapRenderer,
    render_cadastral_visual,
)

__all__ = [
    "TenureRegime",
    "ParcelScopeExpectation",
    "RevenueIdentityResolver",
    "resolve_revenue_identity",
    "registration_to_revenue_district",
    "load_tngis_district_master",
    "revenue_district_to_tngis_code",
    "extract_tngis_ward_letters",
    "extract_tngis_ward_village",
    "TNGIS_CAPTCHA_POLICY",
    "TNGIS_PORTAL_LIMIT_STATUS",
    "TNGIS_SAFE_HOURLY_PLACEHOLDER_CAP",
    "TNGIS_SAFE_DAILY_PLACEHOLDER_CAP",
    "RevenueCacheAndBudget",
    "resolve_rural_case",
    "resolve_urban_case",
    "build_viewchitta_fill_plan",
    "RecordType",
    "PattaDocumentParser",
    "parse_revenue_file",
    "parse_revenue_text",
    "parse_tngis_rural_ownership_json",
    "parse_tngis_urban_tslr_json",
    "normalize_revenue_record",
    "compute_extent_sqft_and_precision",
    "IdentityGateStatus",
    "ExtentCheckStatus",
    "PattadarMatchStatus",
    "ClassificationRiskStatus",
    "RevenueCrosscheckEngine",
    "verify_revenue_records",
    "write_revenue_verification_log",
    "CadastralMapRenderer",
    "render_cadastral_visual",
]
