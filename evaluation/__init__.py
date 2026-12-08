"""Offline evaluation utilities; never imported by the phone workflow."""

from .core import deterministic_score, release_eligible, validate_candidate, validate_case

__all__ = ['validate_case', 'validate_candidate', 'deterministic_score', 'release_eligible']
