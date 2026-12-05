-- Migration: National rankings counts read the age index for one age
-- Date: 2026-12-04
-- Purpose: get_national_rankings_count and get_national_active_count wrapped their age
--          filter in "an.age_val IS NULL OR rf.age_group = ANY (...)" so that p_age = ''
--          could count every age. A SQL function's body is planned without its argument
--          values, so that OR kept the planner off idx_rankings_full_age_gender for every
--          call and both counts read the whole of rankings_full, timing out under the anon
--          role's statement_timeout.
--
-- Fix: each function chooses between two scalar subqueries, one for all ages and one
--      whose age filter stands alone, so the one-age
--      count is planned as an index scan. Only the chosen subquery runs.
--
-- What does NOT change: signatures, RETURNS BIGINT, every other filter, the u18 -> 19
-- fold, and the all-ages count for p_age = ''. CREATE OR REPLACE keeps existing GRANTs;
-- they are re-issued at the end for safety.

CREATE OR REPLACE FUNCTION get_national_rankings_count(
    p_age TEXT DEFAULT '',
    p_gender TEXT DEFAULT ''
)
RETURNS BIGINT LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN NULLIF(p_age, '') IS NULL THEN (
            SELECT COUNT(*)
            FROM rankings_full rf
            JOIN teams t ON t.team_id_master = rf.team_id
            WHERE rf.status IN ('Active', 'Not Enough Ranked Games')
              AND t.is_deprecated IS NOT TRUE
              AND rf.power_score_final IS NOT NULL
              AND (
                  NULLIF(p_gender, '') IS NULL
                  OR rf.gender = CASE
                      WHEN p_gender IN ('M', 'B') THEN 'Male'
                      WHEN p_gender IN ('F', 'G') THEN 'Female'
                      ELSE p_gender
                  END
              )
        )
        ELSE (
            SELECT COUNT(*)
            FROM rankings_full rf
            JOIN teams t ON t.team_id_master = rf.team_id
            WHERE rf.age_group = ANY (
                  CASE WHEN (CASE WHEN p_age::INTEGER = 18 THEN 19 ELSE p_age::INTEGER END) = 19
                       THEN ARRAY['u19','U19','19','u18','U18','18']
                       ELSE ARRAY['u'||(p_age::INTEGER)::text, 'U'||(p_age::INTEGER)::text, (p_age::INTEGER)::text]
                  END
              )
              AND rf.status IN ('Active', 'Not Enough Ranked Games')
              AND t.is_deprecated IS NOT TRUE
              AND rf.power_score_final IS NOT NULL
              AND (
                  NULLIF(p_gender, '') IS NULL
                  OR rf.gender = CASE
                      WHEN p_gender IN ('M', 'B') THEN 'Male'
                      WHEN p_gender IN ('F', 'G') THEN 'Female'
                      ELSE p_gender
                  END
              )
        )
    END;
$$;

CREATE OR REPLACE FUNCTION get_national_active_count(
    p_age TEXT DEFAULT '',
    p_gender TEXT DEFAULT ''
)
RETURNS BIGINT LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN NULLIF(p_age, '') IS NULL THEN (
            SELECT COUNT(*)
            FROM rankings_full rf
            JOIN teams t ON t.team_id_master = rf.team_id
            WHERE rf.status = 'Active'
              AND t.is_deprecated IS NOT TRUE
              AND rf.power_score_final IS NOT NULL
              AND (
                  NULLIF(p_gender, '') IS NULL
                  OR rf.gender = CASE
                      WHEN p_gender IN ('M', 'B') THEN 'Male'
                      WHEN p_gender IN ('F', 'G') THEN 'Female'
                      ELSE p_gender
                  END
              )
        )
        ELSE (
            SELECT COUNT(*)
            FROM rankings_full rf
            JOIN teams t ON t.team_id_master = rf.team_id
            WHERE rf.age_group = ANY (
                  CASE WHEN (CASE WHEN p_age::INTEGER = 18 THEN 19 ELSE p_age::INTEGER END) = 19
                       THEN ARRAY['u19','U19','19','u18','U18','18']
                       ELSE ARRAY['u'||(p_age::INTEGER)::text, 'U'||(p_age::INTEGER)::text, (p_age::INTEGER)::text]
                  END
              )
              AND rf.status = 'Active'
              AND t.is_deprecated IS NOT TRUE
              AND rf.power_score_final IS NOT NULL
              AND (
                  NULLIF(p_gender, '') IS NULL
                  OR rf.gender = CASE
                      WHEN p_gender IN ('M', 'B') THEN 'Male'
                      WHEN p_gender IN ('F', 'G') THEN 'Female'
                      ELSE p_gender
                  END
              )
        )
    END;
$$;

GRANT EXECUTE ON FUNCTION get_national_rankings_count(TEXT, TEXT) TO anon;
GRANT EXECUTE ON FUNCTION get_national_rankings_count(TEXT, TEXT) TO authenticated;
GRANT EXECUTE ON FUNCTION get_national_active_count(TEXT, TEXT) TO anon;
GRANT EXECUTE ON FUNCTION get_national_active_count(TEXT, TEXT) TO authenticated;
