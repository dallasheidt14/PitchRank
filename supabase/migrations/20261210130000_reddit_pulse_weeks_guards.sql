-- Reddit Pulse guards: the weekly session that holds the reddit_pulse login reads untrusted Reddit
-- text, so the history table itself refuses any row an honest run would not write: a malformed or
-- past or future week, topics that are not a small list of paraphrased labels with counts,
-- impossible call counts, or a negative or NaN spend or balance. The week and topic guards are a
-- trigger because a CHECK cannot read the clock or look inside each topic; it fires on every INSERT,
-- from every role, so a past week cannot be inserted later. Later weeks read these topics back, so each label
-- is held to the rules finish.check_topics applies. The trigger's search_path puts pg_temp last and
-- every type in it is schema-qualified, so a temporary object cannot stand in for a built-in one;
-- it pins its own time zone and string syntax, and formats the Arizona time without converting it
-- back through the session's zone, so no session setting can move the week or rewrite a pattern.

ALTER TABLE public.reddit_pulse_weeks
    DROP CONSTRAINT IF EXISTS reddit_pulse_weeks_week_format,
    ADD CONSTRAINT reddit_pulse_weeks_week_format
        CHECK (week ~ '^[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])$'),
    DROP CONSTRAINT IF EXISTS reddit_pulse_weeks_topics_shape,
    ADD CONSTRAINT reddit_pulse_weeks_topics_shape
        CHECK (jsonb_typeof(topics) = 'array' AND octet_length(topics::text) <= 16384),
    DROP CONSTRAINT IF EXISTS reddit_pulse_weeks_call_counts,
    ADD CONSTRAINT reddit_pulse_weeks_call_counts
        CHECK (total_calls >= 0 AND failed_calls >= 0 AND failed_calls <= total_calls),
    DROP CONSTRAINT IF EXISTS reddit_pulse_weeks_spend_not_negative,
    ADD CONSTRAINT reddit_pulse_weeks_spend_not_negative
        CHECK (spend_usd >= 0 AND spend_usd <> 'NaN'),
    DROP CONSTRAINT IF EXISTS reddit_pulse_weeks_balance_not_negative,
    ADD CONSTRAINT reddit_pulse_weeks_balance_not_negative
        CHECK (monid_balance_usd IS NULL OR (monid_balance_usd >= 0 AND monid_balance_usd <> 'NaN'));

CREATE OR REPLACE FUNCTION public.reddit_pulse_weeks_current_week_only() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
SET "TimeZone" = 'UTC'
SET standard_conforming_strings = on
AS $$
DECLARE
    topic pg_catalog.jsonb;
    lowered pg_catalog.text;
BEGIN
    IF NEW.week IS DISTINCT FROM to_char(statement_timestamp() AT TIME ZONE 'America/Phoenix', 'IYYY"-W"IW') THEN
        RAISE EXCEPTION 'reddit_pulse_weeks takes only the current Arizona ISO week'
            USING ERRCODE = 'check_violation';
    END IF;
    IF octet_length(NEW.topics::pg_catalog.text) > 16384 THEN
        RAISE EXCEPTION 'reddit_pulse_weeks: topics must stay within 16384 bytes'
            USING ERRCODE = 'check_violation';
    END IF;
    IF jsonb_typeof(NEW.topics) = 'array' THEN
        FOR topic IN SELECT jsonb_array_elements(NEW.topics) LOOP
            IF jsonb_typeof(topic) IS DISTINCT FROM 'object' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: each topic must have exactly label, threads, comments and score'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NOT topic ?& ARRAY['label', 'threads', 'comments', 'score']
                OR (SELECT count(*) FROM jsonb_object_keys(topic)) <> 4 THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: each topic must have exactly label, threads, comments and score'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF jsonb_typeof(topic -> 'label') IS DISTINCT FROM 'string'
                OR btrim(topic ->> 'label', E' \t\n\u000b\f\r\u001c\u001d\u001e\u001f\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000') = '' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic label must be a non-empty string'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF (topic ->> 'label') ~ '[\u0001-\u001f\u007f-\u009f]' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic label must not hold control characters'
                    USING ERRCODE = 'check_violation';
            END IF;
            lowered := translate(topic ->> 'label', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz');
            IF length(lowered) > 80
                OR strpos(lowered, 'u/') > 0
                OR strpos(lowered, 'reddit.com') > 0
                OR strpos(lowered, 'redd.it') > 0
                OR strpos(lowered, '/comments/') > 0
                OR strpos(lowered, 'http') > 0
                OR strpos(lowered, 'www.') > 0
                OR lowered ~ '(^|[^a-z0-9_])r/[a-z0-9_]' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic label is too long or carries a username or link'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF jsonb_typeof(topic -> 'threads') IS DISTINCT FROM 'number'
                OR (topic ->> 'threads') !~ '^[0-9]+$'
                OR jsonb_typeof(topic -> 'comments') IS DISTINCT FROM 'number'
                OR (topic ->> 'comments') !~ '^[0-9]+$' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic threads and comments must be whole numbers, 0 or more'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF jsonb_typeof(topic -> 'score') IS DISTINCT FROM 'number' THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic score must be a number from -1000000 to 1000000'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF abs((topic -> 'score')::pg_catalog.numeric) > 1000000 THEN
                RAISE EXCEPTION 'reddit_pulse_weeks: topic score must be a number from -1000000 to 1000000'
                    USING ERRCODE = 'check_violation';
            END IF;
        END LOOP;
    END IF;
    RETURN NEW;
END
$$;

-- A trigger function runs without an EXECUTE check, so nobody needs to call it directly.
REVOKE ALL ON FUNCTION public.reddit_pulse_weeks_current_week_only() FROM PUBLIC, anon, authenticated, service_role;

DROP TRIGGER IF EXISTS reddit_pulse_weeks_current_week_only ON public.reddit_pulse_weeks;
CREATE TRIGGER reddit_pulse_weeks_current_week_only
    BEFORE INSERT ON public.reddit_pulse_weeks
    FOR EACH ROW EXECUTE FUNCTION public.reddit_pulse_weeks_current_week_only();
