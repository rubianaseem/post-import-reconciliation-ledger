"""Slice 4 of my Marketing Operations flagship: a lead-aware CRM import guard.

Adds, around the vendored slice 3 (recurring-crm-import-guard, unchanged under vendor/ and pinned by vendor/VENDOR.sha256):
  - a Salesforce Lead read next to slice 3's Contact-only read, for the sync-coverage check
  - an apply step that re-reads coverage and can only remove rows from the approved plan, never add
  - a stricter numeric profile for columns mapped to number properties
  - workflow, list and report dependencies read through a mock read-only connector instead of a local file
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S3 = ROOT / "vendor" / "recurring-crm-import-guard"
if str(S3) not in sys.path:
    sys.path.append(str(S3))  # appended so this repo's own modules win over vendored ones

import rig  # noqa: E402,F401  (adds slice 2 to sys.path)
