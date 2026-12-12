-- One complete season prior to the Compare forecast windows. Read-only.
WITH RECURSIVE canonical(old_id, id) AS (
    SELECT m.deprecated_team_id, m.canonical_team_id
    FROM team_merge_map m
    WHERE NOT EXISTS (SELECT 1 FROM team_merge_map x WHERE x.deprecated_team_id = m.canonical_team_id)
    UNION ALL
    SELECT m.deprecated_team_id, c.id FROM team_merge_map m JOIN canonical c ON m.canonical_team_id = c.old_id
), teams_at_season AS MATERIALIZED (
    SELECT t.team_id_master original, t2.team_id_master id, t2.gender,
           coalesce(b.age_group, cb.age_group) AS age
    FROM teams t LEFT JOIN team_merge_map m ON m.deprecated_team_id=t.team_id_master
    LEFT JOIN canonical c ON c.old_id=m.deprecated_team_id
    LEFT JOIN teams t2 ON t2.team_id_master=CASE WHEN m.id IS NULL THEN t.team_id_master ELSE c.id END
    LEFT JOIN teams_age_rollover_backup_2026 b ON b.team_id_master=t.team_id_master
    LEFT JOIN teams_age_rollover_backup_2026 cb ON cb.team_id_master=t2.team_id_master
), src AS (
    SELECT g.game_date,coalesce(least(h.id,v.id),g.id) a,coalesce(greatest(h.id,v.id),g.id) b,g.provider_id,
           CASE WHEN g.source_url ~* '/(games?|match(es)?|fixtures?)/[0-9]+/?([?#].*)?$'
                   THEN regexp_replace(split_part(split_part(g.source_url,'?',1),'#',1),'/$','')
                WHEN g.source_url ~* '[?&](game|match|fixture)_?id=[0-9]+(&|$)'
                   THEN split_part(g.source_url,'?',1)||'#'||substring(lower(g.source_url) from '[?&]((?:game|match|fixture)_?id=[0-9]+)(?:&|$)') END fixture,
           CASE WHEN h.id<v.id THEN g.home_score ELSE g.away_score END ga,
           CASE WHEN h.id<v.id THEN g.away_score ELSE g.home_score END gb,
           CASE WHEN h.gender=v.gender AND h.gender IN ('Male','Female') THEN h.gender END gender,
           CASE WHEN lower(trim(g.age_group)) ~ '^u([5-9]|1[0-9]|20)$' THEN lower(trim(g.age_group))
                WHEN h.age=v.age THEN h.age END age,
           (h.id IS NOT NULL AND v.id IS NOT NULL AND h.id<>v.id) valid_pair
    FROM games g LEFT JOIN teams_at_season h ON h.original=g.home_team_master_id
    LEFT JOIN teams_at_season v ON v.original=g.away_team_master_id
    WHERE g.game_date >= DATE '2025-08-01' AND g.game_date < DATE '2026-08-01'
      AND g.is_excluded IS FALSE AND g.home_score>=0 AND g.away_score>=0
), snapshots AS (
    SELECT game_date,a,b,provider_id,fixture,ga,gb,gender,
           CASE WHEN age IN ('u18','u20') THEN 'u19' ELSE age END age, valid_pair,count(*) copies
    FROM src GROUP BY 1,2,3,4,5,6,7,8,9,10
), pairing AS (
    SELECT game_date,a,b,sum(copies) records,count(*) snapshots,count(DISTINCT fixture) fixtures,
           count(DISTINCT (provider_id,regexp_replace(fixture,'[0-9]+$',''))) families,
           bool_and(provider_id IS NOT NULL AND fixture IS NOT NULL) all_identified
    FROM snapshots GROUP BY 1,2,3
), labeled AS (
    SELECT s.*, CASE WHEN NOT valid_pair THEN 'unresolved or same team'
        WHEN NOT (p.records=1 OR (p.all_identified AND p.families=1 AND p.fixtures=p.snapshots))
            THEN 'ambiguous pair and day'
        WHEN gender IS NULL THEN 'unknown or mixed gender'
        WHEN age IS NULL OR age NOT IN ('u10','u11','u12','u13','u14','u15','u16','u17','u19')
            THEN 'unknown, mixed or unsupported age'
        ELSE 'eligible' END status
    FROM snapshots s JOIN pairing p USING (game_date,a,b)
)
SELECT status,CASE WHEN status='eligible' THEN age END age,CASE WHEN status='eligible' THEN gender END gender,
       count(*) AS fixtures,sum(copies) AS records,sum(ga+gb) AS goals,
       count(*) FILTER (WHERE ga+gb<=15) AS ordinary_fixtures,
       coalesce(sum(ga+gb) FILTER (WHERE ga+gb<=15),0) AS ordinary_goals
FROM labeled GROUP BY 1,2,3 ORDER BY 1,2,3
