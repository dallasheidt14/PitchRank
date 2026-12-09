-- Reddit Pulse history: one row per ISO week, paraphrased topic labels and counts only.
-- The weekly run connects as reddit_pulse, which can read the evidence tables and add a
-- history row, nothing else. The owner enables login and sets the password out of band.

CREATE TABLE IF NOT EXISTS public.reddit_pulse_weeks (
    week text PRIMARY KEY,
    run_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('complete','incomplete')),
    total_calls int NOT NULL,
    failed_calls int NOT NULL,
    spend_usd numeric(8,5) NOT NULL,
    monid_balance_usd numeric(8,4),
    topics jsonb NOT NULL DEFAULT '[]'
);

ALTER TABLE public.reddit_pulse_weeks ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "reddit_pulse_weeks_deny_all" ON public.reddit_pulse_weeks;
CREATE POLICY "reddit_pulse_weeks_deny_all" ON public.reddit_pulse_weeks
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

DROP POLICY IF EXISTS "reddit_pulse_weeks_service_role_all" ON public.reddit_pulse_weeks;
CREATE POLICY "reddit_pulse_weeks_service_role_all" ON public.reddit_pulse_weeks
    FOR ALL TO service_role USING (true) WITH CHECK (true);

REVOKE ALL ON public.reddit_pulse_weeks FROM anon, authenticated;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'reddit_pulse') THEN
        CREATE ROLE reddit_pulse NOLOGIN;
    END IF;
END
$$;

DROP POLICY IF EXISTS "reddit_pulse_weeks_reddit_pulse_select" ON public.reddit_pulse_weeks;
CREATE POLICY "reddit_pulse_weeks_reddit_pulse_select" ON public.reddit_pulse_weeks
    FOR SELECT TO reddit_pulse USING (true);

DROP POLICY IF EXISTS "reddit_pulse_weeks_reddit_pulse_insert" ON public.reddit_pulse_weeks;
CREATE POLICY "reddit_pulse_weeks_reddit_pulse_insert" ON public.reddit_pulse_weeks
    FOR INSERT TO reddit_pulse WITH CHECK (true);

GRANT USAGE ON SCHEMA public TO reddit_pulse;
GRANT SELECT ON public.games TO reddit_pulse;
GRANT SELECT ON public.teams TO reddit_pulse;
GRANT SELECT ON public.rankings_full TO reddit_pulse;
GRANT SELECT ON public.team_merge_map TO reddit_pulse;
GRANT SELECT ON public.reddit_pulse_weeks TO reddit_pulse;
-- run_at is left off the column list so it always defaults to now(); the staleness alarm
-- reads it, and a client-set future value would silence the alarm.
GRANT INSERT (week, status, total_calls, failed_calls, spend_usd, monid_balance_usd, topics)
    ON public.reddit_pulse_weeks TO reddit_pulse;

ALTER ROLE reddit_pulse SET statement_timeout = '30s';
ALTER ROLE reddit_pulse SET idle_in_transaction_session_timeout = '60s';
ALTER ROLE reddit_pulse CONNECTION LIMIT 3;

-- games and teams have RLS on with policies only for anon, authenticated and service_role,
-- so the grants above would read zero rows for this role. rankings_full and team_merge_map
-- already carry a public-read policy.
DROP POLICY IF EXISTS "games_reddit_pulse_select" ON public.games;
CREATE POLICY "games_reddit_pulse_select" ON public.games
    FOR SELECT TO reddit_pulse USING (true);

DROP POLICY IF EXISTS "teams_reddit_pulse_select" ON public.teams;
CREATE POLICY "teams_reddit_pulse_select" ON public.teams
    FOR SELECT TO reddit_pulse USING (true);
