-- Migration: Index build_logs by the GitHub workflow that wrote each row
-- Date: 2026-12-14
-- Purpose: the Streamlit dashboard reads a workflow's newest build_logs rows by
--          filtering parameters->>'github_workflow'. With no index on that key, a
--          lookup with no date bound walked idx_build_logs_started_at across the
--          whole table to find a rarely-run workflow's rows, and timed out under
--          PostgREST's statement_timeout when the database was busy.

CREATE INDEX IF NOT EXISTS idx_build_logs_github_workflow_started_at
    ON build_logs ((parameters->>'github_workflow'), started_at DESC);
