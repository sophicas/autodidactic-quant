"""Paper research operations for Research Director, Research Analyst, and Quantitative Researcher."""

from scripts.research.design import (
    ra_claim_audit,
    ra_scope_diff,
    ra_search_delta,
    ra_source_families,
    rd_budget,
    rd_exposure,
    rd_options,
    rd_scope_diff,
)
from scripts.research.quant import (
    qr_daily_brier_ratio,
    qr_effect_tests,
    qr_paired_blocks,
    qr_split_audit,
    qr_trial_family,
)

__all__ = [
    "rd_budget",
    "rd_exposure",
    "rd_scope_diff",
    "rd_options",
    "ra_source_families",
    "ra_claim_audit",
    "ra_scope_diff",
    "ra_search_delta",
    "qr_split_audit",
    "qr_trial_family",
    "qr_effect_tests",
    "qr_daily_brier_ratio",
    "qr_paired_blocks",
]
