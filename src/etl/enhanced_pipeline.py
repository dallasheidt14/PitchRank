"""Enhanced ETL Pipeline with metrics tracking and bulk operations"""

import logging
import os
import random
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# Ensure project root is on path (needed for direct script execution only)
_project_root = str(Path(__file__).parent.parent.parent)
if _project_root not in sys.path:
    sys.path.append(_project_root)

from config.settings import BUILD_ID, MATCHING_CONFIG  # noqa: E402
from scripts.enqueue_helpers import expand_to_aliases, resolve_merges  # noqa: E402
from src.etl.bulk_ops import (  # noqa: E402
    bulk_backfill_null_scores,
    bulk_update_last_scraped_at,
    call_rpc_with_fallback,
)
from src.etl.game_corrections import apply_score_correction, moves_both_sides  # noqa: E402
from src.models.game_matcher import (  # noqa: E402
    REMATCH_PROVIDERS,
    SCHEDULE_ID_SUFFIX_PROVIDERS,
    GameHistoryMatcher,
)
from src.utils.enhanced_validators import EnhancedDataValidator, parse_game_date  # noqa: E402
from src.utils.provider_ids import PROVIDER_ID_GAME_UID, clean_provider_id, is_blank_provider_id  # noqa: E402
from supabase import Client, create_client  # noqa: E402

logger = logging.getLogger(__name__)


# Providers whose re-scraped score replaces a different stored one. GotSport, TGS and Kitman edit scores
# after posting them (placeholders, mid-tournament entries, later fixes); the others are not verified.
SCORE_CORRECTION_PROVIDERS = frozenset({"gotsport", "tgs", "mlsnext_kitman"})

# Providers whose changed score is held when both sides moved and the pair is not just the stored
# one the other way round: TGS has shown a correct result replaced by an unrelated one.
HOLD_BOTH_SIDES_CHANGED_PROVIDERS = frozenset({"tgs"})

# Providers whose stored row for a changed score is found by provider team ids as well as master
# ids, whatever game_uid it carries. Provider team ids, which a merge does not change, find a stored
# row the merge-resolved master-id lookup misses, such as when team_merge_map cannot be read.
PROVIDER_ID_CORRECTION_PROVIDERS = frozenset({"tgs", "mlsnext_kitman"})


@dataclass(frozen=True)
class UnscoredFixture:
    game_uid: Optional[str]
    home_first: bool  # the stored home team is the pair's sorted-first team, once merges are resolved
    own_pair: tuple  # the row's own two master ids, sorted, before merges are resolved


@dataclass
class ImportMetrics:
    """Track detailed metrics for build logs"""

    games_processed: int = 0
    games_accepted: int = 0
    games_quarantined: int = 0
    duplicates_found: int = 0
    duplicates_skipped: int = 0  # Perspective-based duplicates (should be ~50% of total)
    teams_matched: int = 0
    teams_created: int = 0
    fuzzy_matches_auto: int = 0
    fuzzy_matches_manual: int = 0
    fuzzy_matches_rejected: int = 0
    processing_time_seconds: float = 0.0
    memory_usage_mb: float = 0.0
    errors: List[str] = field(default_factory=list)
    # Debugging fields
    matched_games_count: int = 0
    partial_games_count: int = 0
    failed_games_count: int = 0
    skipped_empty_provider_ids: int = 0  # Games skipped due to empty provider IDs
    skipped_empty_game_date: int = 0  # Games skipped due to empty game_date
    skipped_empty_scores: int = 0  # Games skipped due to missing both scores
    duplicate_key_violations: int = 0  # Games rejected due to unique constraint (already in DB)
    duplicate_links_backfilled: int = 0  # Duplicate games where missing master IDs were healed
    scores_backfilled: int = 0  # Null-score games updated with actual scores
    # Shortfall on the above. Conflates three causes: the immutable-block bug,
    # the transient missing-RPC deploy window (42883), and benign races where
    # another worker scored the row first (no-clobber guard skips it). A
    # non-zero value is a signal to investigate, not a definitive error, and
    # should trend toward ~0 in steady state post-deploy.
    scores_backfill_failed: int = 0
    scores_corrected: int = 0  # Scored games whose stored score was replaced by a changed score from the provider
    scores_correct_failed: int = 0  # Changed scores that could not be applied
    scores_correct_held: int = 0  # Changed scores left alone because both sides moved

    def to_dict(self) -> Dict[str, Any]:
        """Convert metrics to dictionary for JSONB storage"""
        return {
            "games_processed": self.games_processed,
            "games_accepted": self.games_accepted,
            "games_quarantined": self.games_quarantined,
            "duplicates_found": self.duplicates_found,
            "duplicates_skipped": self.duplicates_skipped,
            "teams_matched": self.teams_matched,
            "teams_created": self.teams_created,
            "fuzzy_matches_auto": self.fuzzy_matches_auto,
            "fuzzy_matches_manual": self.fuzzy_matches_manual,
            "fuzzy_matches_rejected": self.fuzzy_matches_rejected,
            "processing_time_seconds": round(self.processing_time_seconds, 2),
            "memory_usage_mb": round(self.memory_usage_mb, 2),
            "errors": self.errors,
            "matched_games_count": self.matched_games_count,
            "partial_games_count": self.partial_games_count,
            "failed_games_count": self.failed_games_count,
            "skipped_empty_provider_ids": self.skipped_empty_provider_ids,
            "skipped_empty_game_date": self.skipped_empty_game_date,
            "skipped_empty_scores": self.skipped_empty_scores,
            "duplicate_key_violations": self.duplicate_key_violations,
            "duplicate_links_backfilled": self.duplicate_links_backfilled,
            "scores_backfilled": self.scores_backfilled,
            "scores_backfill_failed": self.scores_backfill_failed,
            "scores_corrected": self.scores_corrected,
            "scores_correct_failed": self.scores_correct_failed,
            "scores_correct_held": self.scores_correct_held,
        }



def matched_schedule_id(matched_game: dict) -> str:
    """The schedule_id of a matched game: ``match_game_history`` returns it only inside ``raw_data``."""
    raw_row = matched_game.get("raw_data") or {}
    return str(matched_game.get("schedule_id") or raw_row.get("schedule_id") or "").strip()


def rematch_game_uid(provider_code: str, master_game_uid: str, matched_game: dict) -> str:
    """Re-append the schedule_id suffix the master-id regeneration would strip.

    A bracket or a league doubleheader puts the same two teams on the pitch twice in a day, and
    these providers give each such meeting its own schedule_id. Without the suffix both games
    regenerate onto one uid and the unique index drops the second result.
    """
    if not (provider_code and provider_code.lower() in SCHEDULE_ID_SUFFIX_PROVIDERS):
        return master_game_uid
    suffix = matched_schedule_id(matched_game)
    return f"{master_game_uid}:{suffix}" if suffix else master_game_uid


class EnhancedETLPipeline:
    """Enhanced ETL pipeline with bulk operations, validation, and metrics tracking"""

    def __init__(
        self,
        supabase: Client,
        provider_code: str,
        dry_run: bool = False,
        skip_validation: bool = False,
        summary_only: bool = False,
    ):
        self.supabase = supabase
        self.provider_code = provider_code
        self.dry_run = dry_run
        self.skip_validation = skip_validation
        self.summary_only = summary_only
        self.metrics = ImportMetrics()
        self.batch_size = 1000
        self._batch_count = 0
        self._log_every_n_batches = 50
        self._log_every_n_games = 10000
        self._last_logged_games = 0
        self._total_games_hint = 0
        self.validator = EnhancedDataValidator()
        self.build_id = BUILD_ID

        # Deferred until first use via _ensure_initialized()
        self.provider_id = None
        self.alias_cache = {}
        self.matcher = None
        self._initialized = False

    def _should_log_modular11_game_details(self) -> bool:
        """Return True when per-game Modular11 details should be emitted."""
        return self.provider_code.lower() == "modular11" and not self.summary_only

    def _ensure_initialized(self):
        """Lazy init: run DB queries, health check, alias cache, and matcher setup on first use."""
        if self._initialized:
            return

        # Get provider UUID with retry logic
        max_retries = 5
        retry_delay = 0.5

        for attempt in range(max_retries):
            try:
                result = self.supabase.table("providers").select("id").eq("code", self.provider_code).single().execute()
                self.provider_id = result.data["id"]
                break
            except Exception as e:
                if attempt < max_retries - 1:
                    wait_time = retry_delay * (2**attempt)
                    logger.warning(
                        f"Provider lookup failed (attempt {attempt + 1}/{max_retries}), retrying in {wait_time}s: {e}"
                    )
                    time.sleep(wait_time)
                    continue
                else:
                    logger.error(f"Provider not found after {max_retries} attempts: {self.provider_code}")
                    raise ValueError(f"Provider not found: {self.provider_code}") from e

        # Pre-flight health check
        try:
            self.supabase.table("games").select("game_uid").limit(1).execute()
            logger.info("Pre-flight health check passed: Supabase connection OK")
        except Exception as e:
            raise ConnectionError(
                f"Pre-flight health check failed — cannot reach Supabase: {e}. "
                f"Check credentials and network before retrying."
            ) from e

        # Preload alias map cache via RPC (one round-trip) with paginated fallback.
        self.alias_cache = {}
        try:
            # Stagger concurrent matrix shards so 5 parallel workflow shards don't
            # hammer PostgREST with simultaneous ~13 MB alias-map responses.
            shard_idx = int(os.getenv("SCRAPE_SHARD_INDEX", "0"))
            if shard_idx > 0:
                time.sleep(shard_idx * 2)

            all_alias_data = (
                call_rpc_with_fallback(
                    self.supabase,
                    "get_approved_aliases",
                    {"p_provider_id": self.provider_id},
                    fallback=self._paginated_alias_preload,
                    log_msg="PERF REGRESSION: Falling back to paginated alias preload: %s",
                )
                or []
            )

            logger.info(f"Fetched {len(all_alias_data)} approved aliases from database")

            for alias in all_alias_data:
                if is_blank_provider_id(alias["provider_team_id"]):
                    continue
                raw_team_id = str(alias["provider_team_id"])
                cache_entry = {
                    "team_id_master": alias["team_id_master"],
                    "match_method": alias.get("match_method"),
                    "review_status": alias.get("review_status"),
                }

                if ";" in raw_team_id:
                    individual_ids = [id.strip() for id in raw_team_id.split(";") if id.strip()]
                    for individual_id in individual_ids:
                        if individual_id not in self.alias_cache:
                            self.alias_cache[individual_id] = cache_entry
                    if raw_team_id not in self.alias_cache:
                        self.alias_cache[raw_team_id] = cache_entry
                else:
                    if raw_team_id not in self.alias_cache:
                        self.alias_cache[raw_team_id] = cache_entry

            logger.info(f"Loaded {len(self.alias_cache)} alias mappings into cache (with semicolon expansion)")
        except Exception as e:
            logger.warning(f"Could not preload alias cache: {e}")
            self.alias_cache = {}

        # Initialize provider-specific matcher
        if self.provider_code.lower() == "modular11":
            from src.models.modular11_matcher import Modular11GameMatcher

            logger.info("Using Modular11GameMatcher (with age_group validation)")
            debug_mode = self.dry_run or self.summary_only
            self.matcher = Modular11GameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                debug=debug_mode,
                summary_only=self.summary_only,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "tgs":
            from src.models.tgs_matcher import TGSGameMatcher

            logger.info("Using TGSGameMatcher (with enhanced fuzzy matching)")
            self.matcher = TGSGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "sincsports":
            from src.models.sincsports_matcher import SincSportsGameMatcher

            logger.info("Using SincSportsGameMatcher (with enhanced fuzzy matching)")
            self.matcher = SincSportsGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "affinity_wa":
            from src.models.affinity_wa_matcher import AffinityWAGameMatcher

            logger.info("Using AffinityWAGameMatcher (WA-specific normalization + auto-create)")
            self.matcher = AffinityWAGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "affinity_or":
            from src.models.affinity_or_matcher import AffinityORGameMatcher

            logger.info("Using AffinityORGameMatcher (OR-specific normalization + auto-create)")
            self.matcher = AffinityORGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "affinity_ut":
            from src.models.affinity_ut_matcher import AffinityUTGameMatcher

            logger.info("Using AffinityUTGameMatcher (OR normalization, UT default state + auto-create)")
            self.matcher = AffinityUTGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "affinity_hi":
            from src.models.affinity_hi_matcher import AffinityHIGameMatcher

            logger.info("Using AffinityHIGameMatcher (HI normalization, HI default state + auto-create)")
            self.matcher = AffinityHIGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "affinity_ga":
            from src.models.affinity_ga_matcher import AffinityGAGameMatcher

            logger.info("Using AffinityGAGameMatcher (GA normalization, GA default state + auto-create)")
            self.matcher = AffinityGAGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "soccereventsgroup":
            from src.models.soccereventsgroup_matcher import SoccerEventsGroupGameMatcher

            # No registration_mode: only the roster pass creates SEG teams.
            logger.info("Using SoccerEventsGroupGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = SoccerEventsGroupGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "athletes2events":
            from src.models.athletes2events_matcher import Athletes2EventsGameMatcher

            # No registration_mode: only the roster pass creates Athletes2Events teams.
            logger.info("Using Athletes2EventsGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = Athletes2EventsGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "modular11_ea":
            from src.models.modular11_ea_matcher import Modular11EaGameMatcher

            logger.info("Using Modular11EaGameMatcher (alias-only; teams come from link_modular11_ea_teams.py)")
            self.matcher = Modular11EaGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "mlsnext_kitman":
            from src.models.mlsnext_kitman_matcher import MlsNextKitmanGameMatcher

            logger.info("Using MlsNextKitmanGameMatcher (alias-only; teams come from link_mlsnext_kitman_teams.py)")
            self.matcher = MlsNextKitmanGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "yssl":
            from src.models.yssl_matcher import YSSLGameMatcher

            # No registration_mode: only the roster pass in import_yssl.py creates YSSL teams.
            logger.info("Using YSSLGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = YSSLGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "tourneycentral":
            from src.models.tourneycentral_matcher import TourneyCentralGameMatcher

            # No registration_mode: only the roster pass in import_tourneycentral_event.py creates teams.
            logger.info("Using TourneyCentralGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = TourneyCentralGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "demosphere":
            from src.models.demosphere_matcher import DemosphereGameMatcher

            # No registration_mode: only the roster pass in import_demosphere.py creates teams.
            logger.info("Using DemosphereGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = DemosphereGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "htgsports":
            from src.models.htgsports_matcher import HtgSportsGameMatcher

            # No registration_mode: only the roster pass in import_htgsports_event.py creates teams.
            logger.info("Using HtgSportsGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = HtgSportsGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "heartland":
            from src.models.heartland_matcher import HeartlandGameMatcher

            # No registration_mode: only the roster pass in import_heartland.py creates teams.
            logger.info("Using HeartlandGameMatcher (alias-only; teams come from the roster pass)")
            self.matcher = HeartlandGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "playmetrics":
            from src.models.playmetrics_matcher import PlayMetricsGameMatcher

            logger.info("Using PlayMetricsGameMatcher (row-state-scoped fuzzy + auto-create)")
            self.matcher = PlayMetricsGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                dry_run=self.dry_run,
            )
        elif self.provider_code.lower() == "playmetrics_tournament":
            from src.models.playmetrics_matcher import PlayMetricsGameMatcher

            # Tournament path: no default state. Fuzzy candidate set spans all
            # states, autocreate resolves state from the club's existing teams
            # rows (unique non-null state) or leaves NULL. See
            # ``PlayMetricsGameMatcher.__init__`` for the contract.
            logger.info("Using PlayMetricsGameMatcher (multi-state tournament + auto-create)")
            self.matcher = PlayMetricsGameMatcher(
                self.supabase,
                provider_id=self.provider_id,
                alias_cache=self.alias_cache,
                default_state_code=None,
                dry_run=self.dry_run,
            )
        else:
            logger.info(f"Using standard GameHistoryMatcher for provider: {self.provider_code}")
            self.matcher = GameHistoryMatcher(self.supabase, provider_id=self.provider_id, alias_cache=self.alias_cache)

        self._initialized = True

    def _has_valid_scores(self, game: Dict) -> bool:
        """
        Return True only if both goals_for and goals_against are valid numeric values.

        Handles: None, 'None' (case-insensitive), 'null' (case-insensitive), empty strings,
        and non-numeric values. Returns False for any missing, invalid, or partial scores.

        Supports both source format (goals_for/goals_against) and transformed format
        (home_score/away_score).

        Args:
            game: Game dictionary with either:
                - 'goals_for' and 'goals_against' keys (source format), or
                - 'home_score' and 'away_score' keys (transformed format)

        Returns:
            True if both scores are valid numeric values, False otherwise
        """
        try:
            # Check for transformed format first (home_score/away_score)
            if "home_score" in game or "away_score" in game:
                goals_for = game.get("home_score")
                goals_against = game.get("away_score")
            else:
                # Source format (goals_for/goals_against)
                goals_for = game.get("goals_for")
                goals_against = game.get("goals_against")

            # Normalize to string and check for empty/missing values
            def normalize_score(score):
                if score is None:
                    return ""
                return str(score).strip().lower()

            gf = normalize_score(goals_for)
            ga = normalize_score(goals_against)

            # Check if either score is missing or invalid
            if gf in ("", "none", "null") or ga in ("", "none", "null"):
                return False

            # Validate that both can be converted to float (numeric)
            float(gf)
            float(ga)

            return True
        except (ValueError, TypeError):
            # Non-numeric values or conversion errors
            return False

    def _refresh_client(self) -> None:
        """Rebuild the Supabase client from the current client's own URL and key.

        Never rebuild from config: its SUPABASE_KEY is the anon key, which RLS refuses for game inserts.
        supabase 2.26+ stores the URL as a yarl URL, hence str().
        """
        self.supabase = create_client(str(self.supabase.supabase_url), self.supabase.supabase_key)
        self.matcher.db = self.supabase

    def _should_accept_for_insert(self, game: Dict) -> bool:
        """
        Return True if a transformed game record should be inserted.

        Accepts:
          - Games with valid scores
          - Future-dated games where BOTH scores are explicitly missing
            (scheduled — score arrives later)

        Rejects:
          - Past or today-dated games with NULL/invalid scores
          - Future-dated games with partial or malformed scores (one missing,
            one present, or unparseable). Scheduled = both missing, period.
        """
        if self._has_valid_scores(game):
            return True
        if not self._is_future_game(game):
            return False
        # Strict scheduled-game shape: both scores must be explicitly empty.
        home_empty = self._is_empty_score(game.get("home_score"))
        away_empty = self._is_empty_score(game.get("away_score"))
        return home_empty and away_empty

    def _make_composite_key(self, game: Dict) -> str:
        """
        Construct composite key matching the database unique constraint.

        Mirrors the DB constraint: (provider_id, home_provider_id, away_provider_id,
        game_date, COALESCE(home_score, -1), COALESCE(away_score, -1))

        Args:
            game: Game record dictionary with provider_id, home_provider_id,
                  away_provider_id, game_date, home_score, away_score

        Returns:
            Composite key string: "provider_id|home_provider_id|away_provider_id|game_date|home_score|-1|away_score|-1"
        """
        provider_id = str(game.get("provider_id", ""))
        home_provider_id = str(game.get("home_provider_id", ""))
        away_provider_id = str(game.get("away_provider_id", ""))
        game_date = str(game.get("game_date", ""))
        # Handle None scores by converting to -1 (matching COALESCE behavior)
        home_score = game.get("home_score")
        away_score = game.get("away_score")
        home_score_str = str(home_score) if home_score is not None else "-1"
        away_score_str = str(away_score) if away_score is not None else "-1"

        return f"{provider_id}|{home_provider_id}|{away_provider_id}|{game_date}|{home_score_str}|{away_score_str}"

    async def import_games(self, games: List[Dict], provider_code: Optional[str] = None) -> ImportMetrics:
        """
        Import games with bulk operations, validation, and metrics tracking

        Args:
            games: List of game dictionaries
            provider_code: Optional provider code override

        Returns:
            ImportMetrics object with detailed statistics for THIS BATCH ONLY
            (to avoid double-counting when batches run concurrently)
        """
        self._ensure_initialized()
        start_time = datetime.now()

        # Initialize import start time on first batch
        if not hasattr(self, "_import_start_time"):
            self._import_start_time = start_time

        # Create batch-specific metrics to avoid double-counting in concurrent batches
        # We'll still update self.metrics for overall tracking, but return batch_metrics
        batch_metrics = ImportMetrics()

        try:
            # Step 1: Validate all games (or skip if flag is set)
            if self.skip_validation:
                valid_games, invalid_games, val_stats = await self._validate_games_skip_validation(games)
            else:
                valid_games, invalid_games, val_stats = await self._validate_games(games)

            # Track batch-specific metrics (no self.metrics mutation in validation)
            batch_metrics.games_processed = len(games)
            batch_metrics.games_quarantined = len(invalid_games)
            batch_metrics.duplicates_skipped = val_stats["duplicates_skipped"]
            batch_metrics.skipped_empty_scores = val_stats["skipped_empty_scores"]
            if val_stats["date_mismatches"] > 0:
                batch_metrics.errors.append(f"{val_stats['date_mismatches']} games had date mismatches")

            # Also update shared metrics for logging (but aggregation will use batch_metrics)
            self.metrics.games_processed += len(games)  # ACCUMULATE
            self.metrics.games_quarantined += len(invalid_games)  # ACCUMULATE
            self.metrics.duplicates_skipped += val_stats["duplicates_skipped"]  # ACCUMULATE
            self.metrics.skipped_empty_scores += val_stats["skipped_empty_scores"]  # ACCUMULATE

            # Log invalid games for review
            if invalid_games:
                await self._log_invalid_games(invalid_games)

            # Step 2: Check for duplicates by game_uid
            # NOTE: We check game_uid here but DON'T filter yet, because game_uid doesn't include scores.
            # Games with the same game_uid but different scores should proceed to team matching,
            # where the composite key check (which includes scores) will catch true duplicates.
            existing_uids, game_uid_to_master_ids = await self._check_duplicates(valid_games)
            result_conflicts = val_stats.get("result_conflicts", frozenset())

            # Step 3: Match teams and prepare game records
            # We match ALL games, not just "new" ones, because game_uid check doesn't account for scores
            new_games = valid_games
            game_records = []
            matched_count = 0
            partial_count = 0
            failed_count = 0

            # Connection refresh interval (number of games between client refreshes)
            refresh_interval = MATCHING_CONFIG.get("connection_refresh_interval", 1000)
            games_since_refresh = 0

            for game in new_games:
                game_uid = game.get("game_uid", "N/A")

                # --- Periodic Supabase client refresh for long imports ---
                games_since_refresh += 1
                if refresh_interval and games_since_refresh >= refresh_interval:
                    try:
                        self._refresh_client()
                        games_since_refresh = 0
                        logger.info(f"[Pipeline] Refreshed Supabase client after {refresh_interval} games")
                    except Exception as refresh_err:
                        logger.warning(f"[Pipeline] Client refresh failed (non-fatal): {refresh_err}")

                try:
                    # Convert age_year to age_group if needed (for TGS and other providers using birth year)
                    if "age_year" in game and not game.get("age_group"):
                        from src.utils.team_utils import calculate_age_group_from_birth_year

                        age_year = game.get("age_year")
                        if age_year:
                            try:
                                birth_year = int(age_year)
                                age_group = calculate_age_group_from_birth_year(birth_year)
                                if age_group:
                                    game["age_group"] = age_group.lower()  # Normalize to lowercase
                            except (ValueError, TypeError):
                                pass  # Keep age_group as None if conversion fails

                    # Normalize gender: "Boys" -> "Male", "Girls" -> "Female" (for database compatibility)
                    gender = game.get("gender", "")
                    if gender:
                        gender_normalized = gender.strip()
                        if gender_normalized.lower() == "boys":
                            game["gender"] = "Male"
                        elif gender_normalized.lower() == "girls":
                            game["gender"] = "Female"
                        # Keep other values as-is (Male, Female, Coed, etc.)

                    # Log game details before matching (including mls_division for Modular11)
                    if self._should_log_modular11_game_details():
                        logger.info(
                            f"[Pipeline] Matching Modular11 game {game_uid}: "
                            f"team_id={game.get('team_id')}, opponent_id={game.get('opponent_id')}, "
                            f"age_group={game.get('age_group')}, mls_division={game.get('mls_division')}, "
                            f"gender={game.get('gender')}, game_date={game.get('game_date')}"
                        )
                    else:
                        logger.debug(
                            f"[Pipeline] Matching game {game_uid}: "
                            f"team_id={game.get('team_id')}, opponent_id={game.get('opponent_id')}, "
                            f"age_group={game.get('age_group')}, gender={game.get('gender')}, "
                            f"game_date={game.get('game_date')}"
                        )

                    # Match game history to get structured game record
                    # Pass dry_run flag to game_data for diagnostic mode
                    if self.dry_run:
                        game["dry_run"] = True
                    matched_game = self.matcher.match_game_history(game)
                    match_status = matched_game.get("match_status")
                    home_team_id = matched_game.get("home_team_master_id")
                    away_team_id = matched_game.get("away_team_master_id")
                    home_score = matched_game.get("home_score")
                    away_score = matched_game.get("away_score")

                    logger.debug(
                        f"[Pipeline] Match result for game {game_uid}: "
                        f"status={match_status}, home_team={home_team_id}, away_team={away_team_id}, "
                        f"scores={home_score}-{away_score}"
                    )

                    if match_status == "matched":
                        # Regenerate game_uid using master IDs so the same physical game
                        # always gets the same UID regardless of which scraper found it.
                        # This prevents cross-scraper duplicates at the game_uid level.
                        if home_team_id and away_team_id:
                            master_game_uid = GameHistoryMatcher.generate_game_uid(
                                provider=self.provider_code or "gotsport",
                                game_date=matched_game.get("game_date", ""),
                                team1_id=home_team_id,
                                team2_id=away_team_id,
                            )
                            master_game_uid = rematch_game_uid(self.provider_code, master_game_uid, matched_game)
                            old_uid = matched_game.get("game_uid", "")
                            if master_game_uid != old_uid:
                                logger.debug(
                                    f"[Pipeline] Regenerated game_uid from provider IDs to master IDs: "
                                    f"{old_uid} -> {master_game_uid}"
                                )
                            matched_game["game_uid"] = master_game_uid

                        game_records.append(matched_game)
                        matched_count += 1
                        batch_metrics.teams_matched += 2  # Home and away
                        self.metrics.teams_matched += 2  # Also update shared for logging
                        logger.debug(f"[Pipeline] Game {game_uid} added to records (MATCHED)")
                    elif match_status == "partial":
                        game_records.append(matched_game)
                        partial_count += 1
                        batch_metrics.teams_matched += 1
                        self.metrics.teams_matched += 1  # Also update shared for logging
                        logger.debug(f"[Pipeline] Game {game_uid} added to records (PARTIAL)")
                    else:
                        failed_count += 1
                        logger.warning(
                            f"[Pipeline] Game {game_uid} FAILED matching: "
                            f"match_status={match_status}, home_team={home_team_id}, away_team={away_team_id}"
                        )
                        # Don't increment teams_matched for failed matches
                except Exception as e:
                    failed_count += 1
                    logger.error(f"[Pipeline] Exception matching game {game_uid}: {e}", exc_info=True)
                    batch_metrics.errors.append(f"Match error for {game_uid}: {str(e)}")
                    self.metrics.errors.append(f"Match error for {game_uid}: {str(e)}")

            # Store counts in batch metrics for debugging
            batch_metrics.matched_games_count = matched_count
            batch_metrics.partial_games_count = partial_count
            batch_metrics.failed_games_count = failed_count
            # Also update shared metrics
            self.metrics.matched_games_count += matched_count
            self.metrics.partial_games_count += partial_count
            self.metrics.failed_games_count += failed_count

            logger.info(
                f"Matched {len(game_records)} games "
                f"(matched: {matched_count}, partial: {partial_count}, failed: {failed_count})"
            )

            # Every game the batch reported, before the duplicate filters below drop any of them
            reported_games = list(game_records)

            # Step 3b: Check for duplicates using composite key (after team matching)
            # For Modular11: game_uid now includes age_group and division, so it's more specific than composite key.
            # If game_uid doesn't exist, trust it (even if composite key matches,
            # because composite key doesn't include age_group/division).
            # For other providers: composite key is authoritative (includes scores).
            if self.provider_code and self.provider_code.lower() == "modular11":
                # For Modular11, game_uid was regenerated during team matching with age_group/division.
                # We need to check duplicates again using the regenerated game_uids.
                existing_uids, game_uid_to_master_ids = await self._check_duplicates(game_records)
                logger.info(
                    f"[Pipeline] Modular11: Re-checked duplicates after team matching, "
                    f"found {len(existing_uids)} existing game_uids out of {len(game_records)} total games"
                )

                # CRITICAL: Also check for LEGACY UIDs (without age_group/division suffix).
                # Older imports used format "modular11:{date}:{team1}:{team2}" while new imports
                # use "modular11:{date}:{team1}:{team2}:{age_group}:{division}".
                # Without this check, games imported under the old format would be re-imported.
                legacy_uid_map = {}  # maps legacy_uid -> new_uid for games not already matched
                legacy_uids_to_check = []
                for g in game_records:
                    new_uid = g.get("game_uid", "")
                    if new_uid and new_uid not in existing_uids:
                        # Strip the :AGE_GROUP:DIVISION suffix to get the legacy UID
                        parts = new_uid.split(":")
                        if len(parts) >= 6:
                            # New format: modular11:date:team1:team2:age_group:division
                            legacy_uid = ":".join(parts[:4])  # modular11:date:team1:team2
                            legacy_uid_map[legacy_uid] = new_uid
                            legacy_uids_to_check.append(legacy_uid)

                legacy_existing = set()
                if legacy_uids_to_check:
                    logger.info(
                        f"[Pipeline] Modular11: Checking {len(legacy_uids_to_check)} "
                        f"legacy UIDs for backward compatibility"
                    )
                    batch_size = 200
                    for chunk in self._chunks(legacy_uids_to_check, batch_size):
                        try:
                            result = self.supabase.table("games").select("game_uid").in_("game_uid", chunk).execute()
                            if result.data:
                                for row in result.data:
                                    uid = row.get("game_uid")
                                    if uid:
                                        legacy_existing.add(uid)
                                        # Also add the corresponding new UID to existing_uids
                                        # so it's treated as a duplicate
                                        new_uid = legacy_uid_map.get(uid)
                                        if new_uid:
                                            existing_uids.add(new_uid)
                        except Exception as e:
                            logger.error(f"CRITICAL: Error checking legacy UIDs: {e}")
                            raise

                    if legacy_existing:
                        logger.info(
                            f"[Pipeline] Modular11: Found {len(legacy_existing)} games "
                            f"with LEGACY UIDs in DB (these are NOT new games)"
                        )

                # For Modular11, check game_uid first (it includes age_group and division)
                # Only check composite key for games where game_uid already exists (to catch score updates)
                games_with_existing_uid = [
                    g for g in game_records if g.get("game_uid") and g.get("game_uid") in existing_uids
                ]
                games_with_new_uid = [
                    g for g in game_records if not g.get("game_uid") or g.get("game_uid") not in existing_uids
                ]

                logger.info(
                    f"[Pipeline] Modular11: {len(games_with_new_uid)} games with NEW game_uid, "
                    f"{len(games_with_existing_uid)} games with EXISTING game_uid"
                )

                # For games with new game_uid, trust it (don't check composite key -
                # it doesn't include age_group/division)
                # For games with existing game_uid, check composite key to see if scores differ
                if games_with_existing_uid:
                    existing_composite_keys = await self._check_duplicates_by_composite_key(games_with_existing_uid)
                    if existing_composite_keys:
                        logger.info(
                            f"[Pipeline] Found {len(existing_composite_keys)} duplicate games "
                            f"by composite key (already in DB)"
                        )
                        # Capture duplicates before filtering for backfill
                        m11_composite_dupes = [
                            g for g in games_with_existing_uid if self._make_composite_key(g) in existing_composite_keys
                        ]
                        # Filter out games with existing composite keys
                        games_with_existing_uid = [
                            g
                            for g in games_with_existing_uid
                            if self._make_composite_key(g) not in existing_composite_keys
                        ]
                        batch_metrics.duplicates_found = len(existing_composite_keys)
                        self.metrics.duplicates_found += len(existing_composite_keys)
                        logger.info(
                            f"[Pipeline] Filtered to {len(games_with_existing_uid)} games "
                            f"after composite key duplicate check"
                        )
                        # Backfill missing master IDs on Modular11 composite-key duplicates
                        bf = await self._backfill_duplicate_team_links(m11_composite_dupes)
                        batch_metrics.duplicate_links_backfilled += bf
                        self.metrics.duplicate_links_backfilled += bf

                # Combine: games with new game_uid (trust them) + games with existing
                # game_uid that passed composite key check
                game_records = games_with_new_uid + games_with_existing_uid
                logger.info(
                    f"[Pipeline] Modular11: Final - {len(games_with_new_uid)} new game_uid (trusted), "
                    f"{len(games_with_existing_uid)} existing game_uid (checked), total: {len(game_records)}"
                )

                # CRITICAL: For Modular11, skip composite key deduplication in _bulk_insert_games
                # because composite key doesn't include age_group/division, but game_uid does.
                # We've already filtered duplicates by game_uid above, so trust that.
                # Store a flag to skip composite key dedup in bulk insert
                for g in game_records:
                    g["_skip_composite_dedup"] = True
            else:
                # Game UIDs were regenerated using master IDs after team matching.
                # Re-check against the DB to catch cross-scraper duplicates where
                # the same game was already imported with master-ID-based UIDs.
                regen_existing_uids, regen_uid_master_ids = await self._check_duplicates(game_records)
                if regen_existing_uids:
                    pre_count = len(game_records)
                    regen_dupes_list = [g for g in game_records if g.get("game_uid") in regen_existing_uids]

                    # Separate null-score duplicates (scheduled games needing score backfill)
                    # from true duplicates (already have scores in DB)
                    null_score_updates = []
                    true_dupes = []
                    for g in regen_dupes_list:
                        uid = g.get("game_uid")
                        existing_info = regen_uid_master_ids.get(uid, {})
                        existing_has_scores = (
                            existing_info.get("home_score") is not None
                            and existing_info.get("away_score") is not None
                        )
                        incoming_has_scores = (
                            g.get("home_score") is not None
                            and g.get("away_score") is not None
                        )
                        if not existing_has_scores and incoming_has_scores:
                            null_score_updates.append(g)
                        else:
                            true_dupes.append(g)

                    game_records = [g for g in game_records if g.get("game_uid") not in regen_existing_uids]

                    if null_score_updates:
                        await self._backfill_scores(null_score_updates, regen_uid_master_ids, batch_metrics)

                    if self.provider_code and self.provider_code.lower() in SCORE_CORRECTION_PROVIDERS:
                        changed_score_updates = self._changed_score_games(
                            regen_dupes_list, true_dupes, regen_uid_master_ids, result_conflicts
                        )
                        if changed_score_updates:
                            await self._correct_changed_scores(
                                changed_score_updates, regen_uid_master_ids, batch_metrics
                            )

                    regen_dupes = len(true_dupes)
                    if regen_dupes > 0:
                        batch_metrics.duplicates_found = getattr(batch_metrics, "duplicates_found", 0) + regen_dupes
                        self.metrics.duplicates_found += regen_dupes
                        logger.info(
                            f"[Pipeline] Regenerated game_uid dedup: {regen_dupes} duplicates caught "
                            f"(master-ID UIDs matched existing records)"
                        )
                        # Backfill missing master IDs on the duplicates we just filtered out
                        bf = await self._backfill_duplicate_team_links(true_dupes)
                        batch_metrics.duplicate_links_backfilled += bf
                        self.metrics.duplicate_links_backfilled += bf
                    # Merge for downstream use
                    existing_uids.update(regen_existing_uids)
                    game_uid_to_master_ids.update(regen_uid_master_ids)

                # For other providers, composite key is authoritative
                existing_composite_keys = await self._check_duplicates_by_composite_key(game_records)
                if existing_composite_keys:
                    logger.info(
                        f"[Pipeline] Found {len(existing_composite_keys)} duplicate games "
                        f"by composite key (already in DB)"
                    )
                    # Capture duplicates before filtering for backfill
                    composite_dupes_list = [
                        g for g in game_records if self._make_composite_key(g) in existing_composite_keys
                    ]
                    # Filter out games with existing composite keys
                    game_records = [
                        g for g in game_records if self._make_composite_key(g) not in existing_composite_keys
                    ]
                    batch_metrics.duplicates_found = (
                        getattr(batch_metrics, "duplicates_found", 0) + len(existing_composite_keys)
                    )
                    self.metrics.duplicates_found += len(existing_composite_keys)
                    logger.info(
                        f"[Pipeline] Filtered to {len(game_records)} new games after composite key duplicate check"
                    )
                    # Backfill missing master IDs on composite-key duplicates
                    bf = await self._backfill_duplicate_team_links(composite_dupes_list)
                    batch_metrics.duplicate_links_backfilled += bf
                    self.metrics.duplicate_links_backfilled += bf

            # Step 3b2: Master-level dedup — catch cross-scraper duplicates
            # The event scraper and team scraper may use different provider_team_ids
            # (registration IDs vs API team IDs) for the same physical team. Since
            # game_uid and composite key both use provider_team_ids, they miss these.
            # After team matching resolves master IDs, check for existing games with
            # the same (game_date, master team pair, scores) regardless of provider IDs.
            master_dedup_removed = await self._check_duplicates_by_master_ids(
                game_records, reported_games, result_conflicts
            )
            fixture_score_updates = [g["_fixture_score_update"] for g in game_records if "_fixture_score_update" in g]
            if fixture_score_updates:
                game_records = [g for g in game_records if "_fixture_score_update" not in g]
                await self._backfill_scores(fixture_score_updates, {}, batch_metrics)
            row_corrections = [g["_scored_row_correction"] for g in game_records if "_scored_row_correction" in g]
            if row_corrections:
                game_records = [g for g in game_records if "_scored_row_correction" not in g]
                await self._correct_changed_scores(
                    [update for update, _ in row_corrections],
                    {update["game_uid"]: existing for update, existing in row_corrections},
                    batch_metrics,
                )
            if master_dedup_removed > 0:
                pre_count = len(game_records)
                master_dupes_list = [g for g in game_records if g.get("_master_dedup_skip")]
                game_records = [g for g in game_records if not g.get("_master_dedup_skip")]
                batch_metrics.duplicates_found = getattr(batch_metrics, "duplicates_found", 0) + master_dedup_removed
                self.metrics.duplicates_found += master_dedup_removed
                logger.info(
                    f"[Pipeline] Master-level dedup: removed {master_dedup_removed} cross-scraper "
                    f"duplicates ({pre_count} -> {len(game_records)} games)"
                )
                # Backfill missing master IDs on master-level duplicates
                bf = await self._backfill_duplicate_team_links(master_dupes_list)
                batch_metrics.duplicate_links_backfilled += bf
                self.metrics.duplicate_links_backfilled += bf

            # Step 3c: Handle games where game_uid exists but scores differ
            # Check if master team IDs match - if not, it's a different game (e.g., U13 vs U14)
            # and we should allow insertion (it will fail due to unique constraint, but we'll handle that)
            games_to_update = []
            games_to_insert = []
            games_with_age_conflict = []

            for game in game_records:
                game_uid = game.get("game_uid")
                if game_uid and game_uid in existing_uids:
                    # game_uid exists - check if master team IDs match
                    db_master_ids = game_uid_to_master_ids.get(game_uid, {})
                    csv_home_master = game.get("home_team_master_id")
                    csv_away_master = game.get("away_team_master_id")
                    db_home_master = db_master_ids.get("home_team_master_id")
                    db_away_master = db_master_ids.get("away_team_master_id")

                    # Check if master team IDs match (accounting for home/away swap)
                    master_ids_match = (csv_home_master == db_home_master and csv_away_master == db_away_master) or (
                        csv_home_master == db_away_master and csv_away_master == db_home_master
                    )

                    if master_ids_match:
                        # Provenance-gated: SincSports tournament-schedule re-ingest must NOT
                        # clobber scores from prior per-team imports. The schedule.aspx route
                        # is run alongside per-team scrapes and we treat the existing row as
                        # authoritative when scores differ. Other providers keep the
                        # UPDATE-on-score-diff behavior unchanged.
                        if game.get("source") == "sincsports_tournament_schedule":
                            logger.info(
                                f"[Pipeline] Skipping score UPDATE for tournament re-ingest: {game_uid} "
                                f"(existing per-team scrape scores are authoritative)"
                            )
                        else:
                            # Same teams, different scores - update existing game
                            games_to_update.append(game)
                            logger.info(
                                f"[Pipeline] Will UPDATE game {game_uid}: scores differ "
                                f"(home={game.get('home_provider_id')}, away={game.get('away_provider_id')}, "
                                f"new scores={game.get('home_score')}-{game.get('away_score')})"
                            )
                    else:
                        # Different teams (e.g., U13 vs U14, or HD vs AD) - this is a different game
                        # This should be rare now since game_uid includes age_group and division
                        # But handle it as a fallback for edge cases
                        age_group = game.get("age_group", "").upper() if game.get("age_group") else None
                        division = game.get("mls_division", "").upper() if game.get("mls_division") else None

                        if age_group and division:
                            # Generate modified game_uid with age group and division: modular11:2025-09-06:14:249:U14:HD
                            # Extract components from original game_uid
                            parts = game_uid.split(":")
                            if len(parts) >= 4:
                                provider = parts[0]
                                date = parts[1]
                                team1 = parts[2]
                                team2 = parts[3]
                                # Create new game_uid with age group and division suffix
                                modified_game_uid = f"{provider}:{date}:{team1}:{team2}:{age_group}:{division}"
                                game["game_uid"] = modified_game_uid
                                logger.info(
                                    f"[Pipeline] Modified game_uid for conflict: {game_uid} -> {modified_game_uid} "
                                    f"(CSV teams: home={csv_home_master}, away={csv_away_master}, "
                                    f"DB teams: home={db_home_master}, away={db_away_master})"
                                )
                                games_to_insert.append(game)
                            else:
                                logger.warning(
                                    f"[Pipeline] Cannot parse game_uid {game_uid} to add age_group/division - skipping"
                                )
                        elif age_group:
                            # Fallback: age group only
                            parts = game_uid.split(":")
                            if len(parts) >= 4:
                                provider = parts[0]
                                date = parts[1]
                                team1 = parts[2]
                                team2 = parts[3]
                                modified_game_uid = f"{provider}:{date}:{team1}:{team2}:{age_group}"
                                game["game_uid"] = modified_game_uid
                                logger.info(
                                    f"[Pipeline] Modified game_uid for conflict (age only): "
                                    f"{game_uid} -> {modified_game_uid}"
                                )
                                games_to_insert.append(game)
                            else:
                                logger.warning(f"[Pipeline] Cannot parse game_uid {game_uid} - skipping")
                        else:
                            # No age group available - this shouldn't happen for Modular11, but log it
                            logger.warning(
                                f"[Pipeline] game_uid conflict but no age_group in game data - "
                                f"CSV teams: home={csv_home_master}, away={csv_away_master}, "
                                f"DB teams: home={db_home_master}, away={db_away_master}. "
                                f"Will attempt insertion but may fail due to unique constraint."
                            )
                            games_to_insert.append(game)

                        games_with_age_conflict.append(game)
                else:
                    games_to_insert.append(game)

            if games_with_age_conflict:
                logger.warning(
                    f"[Pipeline] Found {len(games_with_age_conflict)} games with game_uid conflicts "
                    f"due to age group mismatch (U13 vs U14). These will fail insertion due to unique constraint."
                )

            if games_to_update:
                logger.info(
                    f"[Pipeline] Found {len(games_to_update)} games to update (game_uid exists with different scores)"
                )
                # Update existing games with CSV scores
                updated_count = await self._update_games_with_scores(games_to_update)
                batch_metrics.games_accepted += updated_count
                self.metrics.games_accepted += updated_count
                logger.info(f"[Pipeline] Updated {updated_count} games with new scores from CSV")

            # Use games_to_insert for the rest of the pipeline
            game_records = games_to_insert
            logger.info(f"[Pipeline] Final count: {len(game_records)} new games ready for insertion")

            # Step 4: Filter games with invalid scores before bulk insert
            valid_game_records = []
            skipped_games = []
            for g in game_records:
                if self._should_accept_for_insert(g):
                    valid_game_records.append(g)
                else:
                    skipped_games.append(g)
                    game_uid = g.get("game_uid", "N/A")
                    home_score = g.get("home_score")
                    away_score = g.get("away_score")
                    logger.warning(
                        f"[Pipeline] Game {game_uid} REJECTED due to invalid scores: "
                        f"home_score={home_score} (type={type(home_score)}), "
                        f"away_score={away_score} (type={type(away_score)})"
                    )

            skipped_count = len(skipped_games)
            if skipped_count > 0:
                batch_metrics.skipped_empty_scores = skipped_count
                self.metrics.skipped_empty_scores += skipped_count
                logger.warning(
                    f"[Pipeline] Skipped {skipped_count} games with invalid or missing scores "
                    f"(out of {len(game_records)} matched games)"
                )

            # Step 5: Bulk insert games
            if valid_game_records and not self.dry_run:
                logger.info(
                    f"[Pipeline] Attempting to insert {len(valid_game_records)} matched games "
                    f"(from {len(game_records)} total matched, {skipped_count} skipped scores)"
                )
                inserted_count = await self._bulk_insert_games(valid_game_records)
                batch_metrics.games_accepted = inserted_count  # Batch-specific count
                self.metrics.games_accepted += inserted_count  # Also update shared for logging

                if inserted_count != len(valid_game_records):
                    logger.warning(
                        f"[Pipeline] Insert mismatch: attempted {len(valid_game_records)}, "
                        f"inserted {inserted_count} games"
                    )
                else:
                    logger.info(
                        f"[Pipeline] Successfully inserted {inserted_count} games (batch accepted: {inserted_count})"
                    )

                # Step 5b: Propagate exclusions — auto-exclude newly inserted games
                # that match previously excluded games (same date + master teams + scores).
                # This prevents excluded tournament games from reappearing when re-scraped
                # from a different perspective (event scraper vs team scraper).
                excluded_count = await self._propagate_exclusions_to_new_games(valid_game_records)
                if excluded_count > 0:
                    logger.info(
                        f"[Pipeline] Auto-excluded {excluded_count} newly inserted game(s) "
                        f"matching previously excluded games"
                    )

                # Step 5c: Update last_scraped_at for teams based on imported games
                await self._update_team_scrape_dates(valid_game_records)
            elif self.dry_run:
                batch_metrics.games_accepted = len(valid_game_records)
                self.metrics.games_accepted += len(valid_game_records)  # Also update shared for logging
                logger.info("Dry run mode - games not inserted")
            elif not valid_game_records:
                logger.warning(
                    f"No game records to insert after matching and score validation "
                    f"(matched: {matched_count}, partial: {partial_count}, "
                    f"failed: {failed_count}, skipped scores: {skipped_count})"
                )

            # Step 6: Process team matching statistics
            await self._process_team_matching_stats()

            # Step 7: Calculate processing time
            batch_metrics.processing_time_seconds = (datetime.now() - start_time).total_seconds()
            self.metrics.processing_time_seconds += batch_metrics.processing_time_seconds  # Accumulate for logging

            # Step 8: Log build metrics and progress updates
            self._batch_count += 1

            # Check if we should log progress update (every 10k games)
            games_since_last_log = self.metrics.games_processed - self._last_logged_games
            should_log_progress = games_since_last_log >= self._log_every_n_games

            # Log to database (less frequent, every N batches)
            if self._batch_count % self._log_every_n_batches == 0 or self._batch_count == 1:
                await self._log_build_metrics()
                logger.info(
                    f"📊 [DB LOG] Batch {self._batch_count} | "
                    f"Processed: {self.metrics.games_processed:,} | "
                    f"Accepted: {self.metrics.games_accepted:,} | "
                    f"Quarantined: {self.metrics.games_quarantined:,} | "
                    f"Duplicates: {self.metrics.duplicates_found:,}"
                )

            # Log progress update to console (every 10k games)
            if should_log_progress:
                elapsed_time = (datetime.now() - getattr(self, "_import_start_time", datetime.now())).total_seconds()
                games_per_sec = self.metrics.games_processed / elapsed_time if elapsed_time > 0 else 0

                # ETA based on total_games_hint if set, otherwise just show rate
                eta_line = ""
                if getattr(self, "_total_games_hint", 0) > 0:
                    remaining = self._total_games_hint - self.metrics.games_processed
                    if remaining > 0 and games_per_sec > 0:
                        eta_minutes = (remaining / games_per_sec) / 60
                        pct = (self.metrics.games_processed / self._total_games_hint) * 100
                        eta_line = f"  ETA:             {eta_minutes:.1f} min remaining ({pct:.0f}% done)\n"

                logger.info(
                    f"\n{'=' * 80}\n"
                    f"PROGRESS UPDATE ({self.metrics.games_processed:,} games processed)\n"
                    f"{'=' * 80}\n"
                    f"  Accepted:        {self.metrics.games_accepted:,} games\n"
                    f"  Quarantined:     {self.metrics.games_quarantined:,} games\n"
                    f"  Duplicates:      {self.metrics.duplicates_found:,} games (already in DB)\n"
                    f"  Links backfilled:{self.metrics.duplicate_links_backfilled:,} healed\n"
                    f"  Scores backfilled:{self.metrics.scores_backfilled:,} "
                    f"({self.metrics.scores_backfill_failed:,} failed)\n"
                    f"  Scores corrected:{self.metrics.scores_corrected:,} "
                    f"({self.metrics.scores_correct_failed:,} failed, "
                    f"{self.metrics.scores_correct_held:,} held)\n"
                    f"  Perspective dup: {self.metrics.duplicates_skipped:,} skipped\n"
                    f"  Processing rate: {games_per_sec:.1f} games/sec\n"
                    f"  Elapsed time:    {elapsed_time / 60:.1f} minutes\n"
                    f"{eta_line}"
                    f"{'=' * 80}\n"
                )
                self._last_logged_games = self.metrics.games_processed

            if self.dry_run:
                logger.info("Dry run completed - no changes committed")
            else:
                logger.info(f"Batch completed: {batch_metrics.games_accepted} games imported")

            # Return batch-specific metrics (not shared self.metrics) to avoid double-counting
            return batch_metrics

        except Exception as e:
            batch_metrics.errors.append(str(e))
            self.metrics.errors.append(str(e))
            logger.error(f"Import failed: {e}")
            import traceback

            logger.error(f"Traceback: {traceback.format_exc()}")
            await self._log_build_metrics()  # Log partial metrics
            # Return batch metrics even on error so aggregation can track failures
            return batch_metrics

    async def _validate_games(self, games: List[Dict]) -> Tuple[List[Dict], List[Dict], Dict]:
        """Validate, deduplicate, and transform games. Delegates to shared implementation."""
        return await self._validate_and_dedup(games, run_validation=True)

    async def _validate_games_skip_validation(self, games: List[Dict]) -> Tuple[List[Dict], List[Dict], Dict]:
        """Dedup and transform without schema validation (for --skip-validation)."""
        return await self._validate_and_dedup(games, run_validation=False)

    @staticmethod
    def _is_empty_score(score) -> bool:
        return score is None or score == "" or str(score).strip().lower() in ("none", "null")

    @staticmethod
    def _is_future_game(game: Dict) -> bool:
        """
        Return True if game_date is strictly in the future (game_date > today).

        Used by the scheduled-game carveout in score-validation filters: future-dated
        rows with NULL scores are *scheduled*, not data quality issues, and must be
        persisted so the daily enqueue can trigger off them.
        """
        game_date_raw = game.get("game_date", "")
        if not game_date_raw:
            return False
        try:
            game_date_obj = parse_game_date(game_date_raw)
        except ValueError:
            return False
        return game_date_obj > date.today()

    async def _validate_and_dedup(
        self, games: List[Dict], *, run_validation: bool = True
    ) -> Tuple[List[Dict], List[Dict], Dict]:
        """
        Core validation + deduplication pipeline shared by both code paths.

        Returns (valid_games, invalid_games, stats) where stats is a dict:
            {duplicates_skipped, skipped_empty_scores, date_mismatches}

        IMPORTANT: This method does NOT mutate self.metrics.  The caller
        (import_games) is responsible for folding stats into batch_metrics
        to avoid race conditions under concurrent batch processing.
        """
        valid: List[Dict] = []
        invalid: List[Dict] = []
        seen_games: Dict[str, Dict] = {}
        result_conflicts: set = set()
        duplicates_skipped = 0
        date_mismatches = 0
        skipped_empty_scores = 0

        from src.models.game_matcher import GameHistoryMatcher

        for game in games:
            # Scoreless games: allow future-dated rows through (scheduled games —
            # daily enqueue uses them as scrape triggers). Skip past/today scoreless rows.
            if self._is_empty_score(game.get("goals_for")) and self._is_empty_score(game.get("goals_against")):
                if not self._is_future_game(game):
                    skipped_empty_scores += 1
                    if skipped_empty_scores <= 5:
                        logger.debug(
                            f"Skipping game with no scores: {game.get('team_id')} vs "
                            f"{game.get('opponent_id')} on {game.get('game_date')}"
                        )
                    continue
                # Scheduled game — falls through to dedup/insert with NULL scores

            # Schema validation (only when enabled)
            if run_validation:
                is_valid, errors = self.validator.validate_game(game)
                if not is_valid:
                    game_copy = game.copy()
                    game_copy["validation_errors"] = errors
                    invalid.append(game_copy)
                    continue

            # --- Perspective deduplication (shared by both paths) ---
            provider_code = game.get("provider", self.provider_code)
            game_date_raw = game.get("game_date", "")

            try:
                date_obj = parse_game_date(game_date_raw)
                game_date_normalized = date_obj.strftime("%Y-%m-%d")
            except ValueError:
                game_date_normalized = game_date_raw

            team1_id = str(game.get("team_id", ""))
            team2_id = str(game.get("opponent_id", ""))
            sorted_teams = sorted([team1_id, team2_id])

            # For Modular11, include age_group AND division in the dedup key
            # to avoid silently dropping games in different age groups
            if provider_code and provider_code.lower() == "modular11":
                age_group_key = (game.get("age_group") or "").upper()
                division_key = (game.get("mls_division") or "").upper()
                game_key = (
                    f"{provider_code}:{game_date_normalized}:"
                    f"{sorted_teams[0]}:{sorted_teams[1]}:"
                    f"{age_group_key}:{division_key}"
                )
            elif provider_code and provider_code.lower() in SCHEDULE_ID_SUFFIX_PROVIDERS:
                # A bracket (pool + final / consolation) or a league doubleheader has the
                # same teams playing twice on one day. Each provider gives such a meeting its own
                # schedule_id; without it in the key, rematches collapse to one.
                # Mirror of the Modular11 branch above.
                schedule_id_key = (game.get("schedule_id") or "").strip()
                if schedule_id_key:
                    game_key = (
                        f"{provider_code}:{game_date_normalized}:"
                        f"{sorted_teams[0]}:{sorted_teams[1]}:{schedule_id_key}"
                    )
                else:
                    game_key = f"{provider_code}:{game_date_normalized}:{sorted_teams[0]}:{sorted_teams[1]}"
            else:
                game_key = f"{provider_code}:{game_date_normalized}:{sorted_teams[0]}:{sorted_teams[1]}"

            if game_key in seen_games:
                existing_date = seen_games[game_key].get("game_date", "")
                if existing_date != game_date_normalized:
                    logger.warning(
                        f"Date mismatch for game {game_key}: existing={existing_date}, current={game_date_normalized}"
                    )
                    date_mismatches += 1
                if self._skipped_score_differs(game, seen_games[game_key]):
                    result_conflicts.add((game_date_normalized, frozenset(sorted_teams)))
                duplicates_skipped += 1
                logger.debug(f"Skipping duplicate game: {game_key}")
                continue

            # Transform perspective → neutral home/away format
            transformed_game = self._transform_game_perspective(game)
            game_uid = GameHistoryMatcher.generate_game_uid(
                provider=provider_code,
                game_date=game_date_normalized,
                team1_id=sorted_teams[0],
                team2_id=sorted_teams[1],
            )
            # Suffix the persistent game_uid with the same field that
            # disambiguates the dedup key above, so DB-side dedup matches
            # batch-side dedup.
            if provider_code and provider_code.lower() in SCHEDULE_ID_SUFFIX_PROVIDERS:
                schedule_id_suffix = (game.get("schedule_id") or "").strip()
                if schedule_id_suffix:
                    game_uid = f"{game_uid}:{schedule_id_suffix}"
            transformed_game["game_uid"] = game_uid
            transformed_game["game_date"] = game_date_normalized

            seen_games[game_key] = transformed_game
            valid.append(transformed_game)

        # Build stats dict (caller merges into metrics — no self.metrics mutation)
        stats = {
            "duplicates_skipped": duplicates_skipped,
            "skipped_empty_scores": skipped_empty_scores,
            "date_mismatches": date_mismatches,
            "result_conflicts": result_conflicts,
        }

        if date_mismatches > 0:
            logger.warning(f"Found {date_mismatches} games with date mismatches between perspectives")
        if skipped_empty_scores > 0:
            logger.info(f"Skipped {skipped_empty_scores} games with no scores")

        mode = "Validation" if run_validation else "Processing (validation skipped)"
        logger.info(
            f"{mode} complete: {len(valid)} unique games, "
            f"{duplicates_skipped} duplicates skipped, "
            f"{skipped_empty_scores} games with no scores skipped, "
            f"{len(invalid)} invalid"
        )

        return valid, invalid, stats

    @staticmethod
    def _skipped_score_differs(skipped: Dict, kept: Dict) -> bool:
        """True when a perspective dropped as a duplicate reports its team's score differently from the game kept."""
        kept_scores = {
            kept.get("home_provider_id"): kept.get("home_score"),
            kept.get("away_provider_id"): kept.get("away_score"),
        }
        try:
            return kept_scores.get(clean_provider_id(skipped.get("team_id"))) != int(float(skipped.get("goals_for")))
        except (ValueError, TypeError):
            return False

    def _transform_game_perspective(self, game: Dict) -> Dict:
        """
        Transform game from perspective-based format to neutral home/away format.

        Source format:
        - team_id, opponent_id, home_away ("H" or "A"), goals_for, goals_against

        Target format:
        - home_team_id, away_team_id, home_score, away_score
        """
        team_id = clean_provider_id(game.get("team_id"))
        opponent_id = clean_provider_id(game.get("opponent_id"))
        home_away = game.get("home_away", "H").upper()
        goals_for = game.get("goals_for")
        goals_against = game.get("goals_against")

        # Determine home/away based on home_away flag
        if home_away == "H":
            # team_id is home, opponent_id is away
            home_team_id = team_id
            away_team_id = opponent_id
            home_score = goals_for
            away_score = goals_against
        else:
            # team_id is away, opponent_id is home
            home_team_id = opponent_id
            away_team_id = team_id
            home_score = goals_against
            away_score = goals_for

        # Ensure scores are integers (not floats) - database expects INTEGER type
        # Handle None, empty string, and string 'None' cases
        if home_score is None or home_score == "" or str(home_score).strip().lower() == "none":
            home_score_int = None
        else:
            try:
                home_score_int = int(float(home_score))
            except (ValueError, TypeError):
                home_score_int = None

        if away_score is None or away_score == "" or str(away_score).strip().lower() == "none":
            away_score_int = None
        else:
            try:
                away_score_int = int(float(away_score))
            except (ValueError, TypeError):
                away_score_int = None

        # Create transformed game record
        transformed = game.copy()
        transformed["home_team_id"] = home_team_id
        transformed["away_team_id"] = away_team_id
        transformed["home_provider_id"] = home_team_id  # For provider ID lookup
        transformed["away_provider_id"] = away_team_id
        transformed["home_score"] = home_score_int
        transformed["away_score"] = away_score_int

        # Transform team names based on home/away
        team_name = game.get("team_name", "")
        opponent_name = game.get("opponent_name", "")
        club_name = game.get("club_name", "")
        opponent_club_name = game.get("opponent_club_name", "")

        if home_away == "H":
            transformed["home_team_name"] = team_name
            transformed["away_team_name"] = opponent_name
            transformed["home_club_name"] = club_name
            transformed["away_club_name"] = opponent_club_name
        else:
            transformed["home_team_name"] = opponent_name
            transformed["away_team_name"] = team_name
            transformed["home_club_name"] = opponent_club_name
            transformed["away_club_name"] = club_name

        # Keep original fields for reference
        transformed["_source_team_id"] = team_id
        transformed["_source_opponent_id"] = opponent_id
        transformed["_source_home_away"] = home_away

        # Preserve mls_division and age_group for Modular11 (needed for division-aware matching and unique constraint)
        if "mls_division" in game:
            transformed["mls_division"] = game["mls_division"]
        if "age_group" in game:
            transformed["age_group"] = game["age_group"]

        return transformed

    async def _check_duplicates(self, games: List[Dict]) -> Tuple[set, Dict[str, Dict]]:
        """
        Check for existing game UIDs - OPTIMIZED with larger batches.

        Returns:
            Tuple of (existing_game_uids_set, game_uid_to_master_ids_dict)
            The dict maps game_uid to {'home_team_master_id': ..., 'away_team_master_id': ...}
        """
        if not games:
            return set(), {}

        # Extract game UIDs
        game_uids = [g.get("game_uid") for g in games if g.get("game_uid")]

        if not game_uids:
            return set(), {}

        # CRITICAL: Use small batch size (100) to avoid Supabase URL length limit.
        # Master-id UIDs carry two UUIDs, and SCHEDULE_ID_SUFFIX_PROVIDERS append a
        # schedule_id ("playmetrics_tournament:2026-10-03:<uuid>:<uuid>:233329",
        # ~114 chars). 200 of those are rejected with a 400; 150 pass.
        existing = set()
        game_uid_to_master_ids = {}  # Map game_uid to master team IDs

        batch_size = 100  # Conservative batch size to stay well under URL length limit
        for chunk in self._chunks(game_uids, batch_size):
            try:
                # Query Supabase for existing game_uid values, master team IDs, and scores
                result = (
                    self.supabase.table("games")
                    .select("game_uid, home_team_master_id, away_team_master_id, home_score, away_score")
                    .in_("game_uid", chunk)
                    .execute()
                )

                if result.data:
                    for row in result.data:
                        game_uid = row.get("game_uid")
                        if game_uid:
                            existing.add(game_uid)
                            game_uid_to_master_ids[game_uid] = {
                                "home_team_master_id": row.get("home_team_master_id"),
                                "away_team_master_id": row.get("away_team_master_id"),
                                "home_score": row.get("home_score"),
                                "away_score": row.get("away_score"),
                            }
            except Exception as e:
                logger.error(f"CRITICAL: Error checking duplicates for batch of {len(chunk)} UIDs: {e}")
                # Re-raise instead of silently continuing - duplicate check failure
                # means ALL games will be treated as new, causing mass duplication
                raise

        return existing, game_uid_to_master_ids

    async def _check_duplicates_by_composite_key(self, game_records: List[Dict]) -> set:
        """
        Check for existing games using composite key matching database constraint.

        Database constraint: (provider_id, home_provider_id, away_provider_id,
        game_date, COALESCE(home_score, -1), COALESCE(away_score, -1))

        This catches duplicates that game_uid check missed (e.g., same game imported
        with different game_uid format but same composite key).
        """
        if not game_records:
            return set()

        existing_composite_keys = set()

        # Build composite keys for all games
        composite_keys_to_check = {}
        for game in game_records:
            # Only check games that have all required fields
            if not all(
                [
                    game.get("provider_id"),
                    game.get("home_provider_id"),
                    game.get("away_provider_id"),
                    game.get("game_date"),
                ]
            ):
                continue

            composite_key = self._make_composite_key(game)
            composite_keys_to_check[composite_key] = game

        if not composite_keys_to_check:
            return set()

        # Query database for existing games matching composite keys
        # We need to query by the components since we can't query by composite key directly
        # Group by provider_id for efficiency
        provider_id = self.provider_id
        games_by_date = {}

        for composite_key, game in composite_keys_to_check.items():
            game_date = game.get("game_date", "")
            if game_date:
                if game_date not in games_by_date:
                    games_by_date[game_date] = []
                games_by_date[game_date].append(game)

        # Query in batches by date
        for game_date, games_for_date in games_by_date.items():
            try:
                # Query all games for this provider and date
                result = (
                    self.supabase.table("games")
                    .select("provider_id, home_provider_id, away_provider_id, game_date, home_score, away_score")
                    .eq("provider_id", provider_id)
                    .eq("game_date", game_date)
                    .execute()
                )

                if result.data:
                    # Build composite keys for existing games
                    for row in result.data:
                        existing_key = self._make_composite_key(row)
                        if existing_key in composite_keys_to_check:
                            existing_composite_keys.add(existing_key)
            except Exception as e:
                logger.warning(f"Error checking composite key duplicates for date {game_date}: {e}")
                # Continue processing even if duplicate check fails

        return existing_composite_keys

    async def _check_duplicates_by_master_ids(
        self,
        game_records: List[Dict],
        reported_games: Optional[List[Dict]] = None,
        result_conflicts: frozenset = frozenset(),
    ) -> int:
        """
        Catch cross-scraper duplicates using master team IDs instead of provider IDs.

        The event scraper and team scraper may use different provider_team_ids
        (registration IDs vs API team IDs) for the same physical team. Since
        game_uid and composite key both rely on provider_team_ids, they miss
        these cross-scraper duplicates.

        After team matching has resolved master IDs, this method checks for
        existing games with matching (game_date, master team pair, scores)
        regardless of which provider_team_ids were used. Stored and incoming team ids are both read
        through the merge map, so a row saved under a team since merged away pairs with its game too.

        Marks duplicates with '_master_dedup_skip' = True for filtering by caller. A scored result
        whose pair has one unscored fixture (of several, only those saved under the result's own ids)
        and no other game that day is tagged '_fixture_score_update' instead, for the caller to write
        as a score backfill; it is not counted as a duplicate. A result that disagrees on score with
        the pair's one scored row (of several, the one saved under the result's own ids), saved under
        a provider-id uid, is tagged '_scored_row_correction' for the caller to
        apply as a score correction. For a provider in PROVIDER_ID_CORRECTION_PROVIDERS that
        row may carry any uid and is also found by the pair's provider team ids; a result that
        matches its score is a duplicate. ``reported_games`` is the whole batch before earlier duplicate
        filters dropped any of it: a pair's first meeting can be filtered out of ``game_records``
        and must still count when judging whether the pair met once. ``result_conflicts`` names the
        (date, provider team ids) pairs where validation dropped a perspective reporting a different
        score, so a second meeting dropped there counts as well.

        Returns:
            Number of duplicates found
        """
        if not game_records:
            return 0

        duplicates_found = 0

        def _safe_int(val):
            """Normalize score to int for consistent comparison."""
            if val is None:
                return None
            try:
                return int(float(val))
            except (ValueError, TypeError):
                return None

        def _own_pair(game_row):
            return tuple(sorted([game_row["home_team_master_id"], game_row["away_team_master_id"]]))

        # Group incoming games by date for efficient querying
        games_by_date: Dict[str, List[Dict]] = {}
        for game in game_records:
            game_date = game.get("game_date", "")
            home_master = game.get("home_team_master_id")
            away_master = game.get("away_team_master_id")

            # Only check games where BOTH master IDs are resolved
            if not game_date or not home_master or not away_master:
                continue

            if game_date not in games_by_date:
                games_by_date[game_date] = []
            games_by_date[game_date].append(game)

        if not games_by_date:
            return 0

        reported_by_date: Dict[str, List[Dict]] = {}
        for game in reported_games if reported_games is not None else game_records:
            if game.get("game_date") and game.get("home_team_master_id") and game.get("away_team_master_id"):
                reported_by_date.setdefault(game["game_date"], []).append(game)

        fills_disabled = bool(self.provider_code and self.provider_code.lower() in REMATCH_PROVIDERS)
        by_provider_ids = bool(self.provider_code and self.provider_code.lower() in PROVIDER_ID_CORRECTION_PROVIDERS)
        rematch_provider_ids = set()
        if not fills_disabled:
            try:
                result = self.supabase.table("providers").select("id").in_("code", sorted(REMATCH_PROVIDERS)).execute()
                rematch_provider_ids = {p["id"] for p in result.data or []}
            except Exception as e:
                # Without the ids a rematch provider's fixture cannot be told apart, so fill nothing
                logger.warning(f"Could not load rematch provider ids, fixture fills disabled: {e}")
                fills_disabled = True

        merge_map = self._merge_map_for(
            {
                g[side]
                for games in (*games_by_date.values(), *reported_by_date.values())
                for g in games
                for side in ("home_team_master_id", "away_team_master_id")
            }
        )

        def resolve(team_id):
            return merge_map.get(team_id, team_id)

        team_ids_under: Dict[str, set] = {}
        for team_id, canonical in merge_map.items():
            team_ids_under.setdefault(canonical, set()).add(team_id)

        # Query DB for existing games on each date
        for game_date, incoming_games in games_by_date.items():
            try:
                # Every id the incoming teams' games can be saved under, merged-away ones included
                master_ids = {
                    team_id
                    for g in incoming_games
                    for side in ("home_team_master_id", "away_team_master_id")
                    for team_id in team_ids_under.get(resolve(g[side]), {g[side]})
                }

                # Query existing games on this date involving any of these master teams,
                # 50 teams (100 or-terms) per call to stay inside the URI limit
                rows_by_id: Dict[str, Dict] = {}
                for team_batch in self._chunks(sorted(master_ids), 50):
                    or_filter = ",".join(
                        f"home_team_master_id.eq.{mid},away_team_master_id.eq.{mid}" for mid in team_batch
                    )
                    result = (
                        self.supabase.table("games")
                        .select(
                            "id, game_uid, provider_id, home_team_master_id, away_team_master_id, "
                            "home_score, away_score, is_excluded"
                        )
                        .eq("game_date", game_date)
                        .or_(or_filter)
                        .execute()
                    )
                    # A game whose two teams fall in different batches comes back twice
                    rows_by_id.update((row["id"], row) for row in result.data or [])

                provider_id_rows: Dict[frozenset, List[Dict]] = {}
                if by_provider_ids:
                    provider_id_rows = self._scored_rows_by_provider_ids(game_date, incoming_games)

                if not rows_by_id and not provider_id_rows:
                    continue

                # Build a set of existing master-level keys from DB
                # Key: (sorted_master_id_1, sorted_master_id_2, score_for_id_1, score_for_id_2)
                existing_master_keys = set()
                # Keyed by the merge-resolved sorted pair
                scored_pairs: Dict[tuple, int] = {}
                unscored_fixtures: Dict[tuple, List[UnscoredFixture]] = {}
                scored_rows: Dict[tuple, List[Dict]] = {}
                for row in rows_by_id.values():
                    h_master = resolve(row.get("home_team_master_id"))
                    a_master = resolve(row.get("away_team_master_id"))
                    h_score = _safe_int(row.get("home_score"))
                    a_score = _safe_int(row.get("away_score"))

                    if h_master and a_master:
                        sorted_ids = tuple(sorted([h_master, a_master]))
                        if sorted_ids[0] == h_master:
                            key = (sorted_ids[0], sorted_ids[1], h_score, a_score)
                        else:
                            key = (sorted_ids[0], sorted_ids[1], a_score, h_score)

                        if row.get("is_excluded"):
                            # Only under its own ids: a hidden copy a merge left must not swallow a
                            # changed result that corrects the live row
                            saved_home, saved_away = row["home_team_master_id"], row["away_team_master_id"]
                            if saved_home < saved_away:
                                existing_master_keys.add((saved_home, saved_away, h_score, a_score))
                            else:
                                existing_master_keys.add((saved_away, saved_home, a_score, h_score))
                            continue
                        existing_master_keys.add(key)
                        if row.get("provider_id") in rematch_provider_ids:
                            # One of possibly several same-day games for the pair: never a fill target,
                            # and its presence makes the pair's day ambiguous
                            scored_pairs[sorted_ids] = scored_pairs.get(sorted_ids, 0) + 1
                            scored_rows.setdefault(sorted_ids, []).append(row)
                        elif h_score is None and a_score is None:
                            unscored_fixtures.setdefault(sorted_ids, []).append(
                                UnscoredFixture(row.get("game_uid"), sorted_ids[0] == h_master, _own_pair(row))
                            )
                        elif h_score is not None and a_score is not None:
                            scored_pairs[sorted_ids] = scored_pairs.get(sorted_ids, 0) + 1
                            scored_rows.setdefault(sorted_ids, []).append(row)

                # The distinct results reported for each pair in this batch: more than one means
                # the pair met twice, so none of them can be read as a changed score
                reported_results: Dict[tuple, set] = {}
                for game in reported_by_date.get(game_date, []):
                    home_id = resolve(game["home_team_master_id"])
                    pair = tuple(sorted([home_id, resolve(game["away_team_master_id"])]))
                    first_home = pair[0] == home_id
                    home_score, away_score = _safe_int(game.get("home_score")), _safe_int(game.get("away_score"))
                    reported_results.setdefault(pair, set()).add(
                        (home_score, away_score) if first_home else (away_score, home_score)
                    )
                    if self._meeting_dropped(game, result_conflicts):
                        reported_results[pair].add("dropped perspective with another score")

                # Check incoming games against existing master-level keys
                for game in incoming_games:
                    if game.get("_master_dedup_skip"):
                        continue  # Already marked

                    h_master = resolve(game.get("home_team_master_id"))
                    a_master = resolve(game.get("away_team_master_id"))
                    h_score = _safe_int(game.get("home_score"))
                    a_score = _safe_int(game.get("away_score"))

                    sorted_ids = tuple(sorted([h_master, a_master]))
                    if sorted_ids[0] == h_master:
                        key = (sorted_ids[0], sorted_ids[1], h_score, a_score)
                    else:
                        key = (sorted_ids[0], sorted_ids[1], a_score, h_score)

                    if key in existing_master_keys:
                        game["_master_dedup_skip"] = True
                        duplicates_found += 1
                        logger.info(
                            f"[Pipeline] Master-level duplicate: game on {game_date} "
                            f"({h_master[:8]}.. vs {a_master[:8]}..) score {h_score}-{a_score} "
                            f"already exists with different provider IDs. "
                            f"game_uid={game.get('game_uid')}"
                        )
                        continue

                    # A result whose fixture was saved under a different game_uid (a partial
                    # match at the time keeps the provider-id uid; a merge leaves one naming the
                    # merged-away team). Fill that fixture in rather than add a second row, but only
                    # when it is the pair's only non-excluded game that day: two fixtures, or one
                    # already scored, may be a same-day rematch. Rematch providers give each same-day
                    # game its own uid, so a different uid there is a different game. Where merges
                    # gather several fixtures onto the pair, only those saved under the result's own
                    # ids count; a scored row under any of the pair's ids still blocks.
                    own_pair = _own_pair(game)
                    fixtures = unscored_fixtures.get(sorted_ids, [])
                    if len(fixtures) > 1:
                        fixtures = [f for f in fixtures if f.own_pair == own_pair]
                    if (
                        not fills_disabled
                        and h_score is not None
                        and a_score is not None
                        and len(fixtures) == 1
                        and fixtures[0].game_uid
                        and not scored_pairs.get(sorted_ids)
                    ):
                        fixture_uid = fixtures[0].game_uid
                        same_orientation = fixtures[0].home_first == (sorted_ids[0] == h_master)
                        game["_fixture_score_update"] = {
                            **game,
                            "game_uid": fixture_uid,
                            "home_score": h_score if same_orientation else a_score,
                            "away_score": a_score if same_orientation else h_score,
                        }
                        # The fixture is filled now: a copy of this result later in the batch is a
                        # duplicate, and any other result for the pair must not reuse the fixture
                        del unscored_fixtures[sorted_ids]
                        scored_pairs[sorted_ids] = 1
                        existing_master_keys.add(key)
                        logger.info(
                            f"[Pipeline] Result fills fixture {fixture_uid} on {game_date} "
                            f"instead of inserting game_uid={game.get('game_uid')}"
                        )
                        continue

                    # A result whose stored row sits under another uid (or, for
                    # PROVIDER_ID_CORRECTION_PROVIDERS, is found by its provider team ids) is the
                    # same game; inserting it would store the game twice. Only when it is the pair's
                    # single game that day and the batch reports it once; where merges gather rows from
                    # several saved ids, only scored rows saved under the result's own ids count, and only
                    # blanks saved under the result's or a scored row's ids (any other is a copy a merge
                    # left). A result that matches the stored score is a duplicate, not a correction. For
                    # a provider whose schedule_id names one meeting, a result carrying one is an
                    # identified meeting of a repeat day, even when its batch reports no other: the pair's
                    # other scored row is taken to be the other meeting, not a stale copy of this one.
                    # TGS's schedule_id is its division, so its corrections are untouched.
                    pair_rows = scored_rows.get(sorted_ids, [])
                    live_pairs = {own_pair} | {_own_pair(r) for r in pair_rows}
                    if len(pair_rows) > 1:
                        pair_rows = [r for r in pair_rows if _own_pair(r) == own_pair]
                    if (
                        not fills_disabled
                        and self.provider_code
                        and self.provider_code.lower() in SCORE_CORRECTION_PROVIDERS
                        and h_score is not None
                        and a_score is not None
                        and not any(f.own_pair in live_pairs for f in unscored_fixtures.get(sorted_ids, []))
                        and len(reported_results.get(sorted_ids, ())) == 1
                        and not (
                            self.provider_code.lower() in SCHEDULE_ID_SUFFIX_PROVIDERS and matched_schedule_id(game)
                        )
                        and self.provider_id
                    ):
                        target = self._scored_row_to_correct(
                            game,
                            sorted_ids,
                            pair_rows,
                            provider_id_rows.get(
                                frozenset((game.get("home_provider_id"), game.get("away_provider_id"))), []
                            ),
                            by_provider_ids,
                            resolve,
                        )
                        if target is None:
                            continue
                        row, same_orientation = target
                        corrected_scores = (h_score, a_score) if same_orientation else (a_score, h_score)
                        if corrected_scores == (_safe_int(row.get("home_score")), _safe_int(row.get("away_score"))):
                            game["_master_dedup_skip"] = True
                            duplicates_found += 1
                            existing_master_keys.add(key)
                            logger.info(
                                f"[Pipeline] Master-level duplicate: game on {game_date} already stored as "
                                f"{row['game_uid']} with the same score. game_uid={game.get('game_uid')}"
                            )
                            continue
                        game["_scored_row_correction"] = (
                            {
                                **game,
                                "game_uid": row["game_uid"],
                                "home_team_master_id": row["home_team_master_id"],
                                "away_team_master_id": row["away_team_master_id"],
                                "home_score": corrected_scores[0],
                                "away_score": corrected_scores[1],
                            },
                            {
                                "home_team_master_id": row["home_team_master_id"],
                                "away_team_master_id": row["away_team_master_id"],
                                "home_score": row["home_score"],
                                "away_score": row["away_score"],
                            },
                        )
                        existing_master_keys.add(key)
                        logger.info(
                            f"[Pipeline] Result corrects the score of {row['game_uid']} on {game_date} "
                            f"instead of inserting game_uid={game.get('game_uid')}"
                        )

            except Exception as e:
                logger.warning(f"Error in master-level dedup check for date {game_date}: {e}")
                # Non-fatal: continue without this check rather than block the import

        return duplicates_found

    def _merge_map_for(self, team_ids: set) -> Dict[str, str]:
        """Each team id, its survivor, and every team merged into that survivor, mapped to the survivor.

        Reads only these teams' merges: MergeResolver loads all of team_merge_map.
        """
        try:
            return expand_to_aliases(self.supabase, resolve_merges(self.supabase, team_ids))
        except Exception as e:
            logger.warning(f"Could not load team merges, pairing stored games on their saved ids: {e}")
            return {team_id: team_id for team_id in team_ids}

    def _scored_row_to_correct(
        self,
        game: Dict,
        sorted_ids: tuple,
        pair_rows: List[Dict],
        provider_rows: List[Dict],
        by_provider_ids: bool,
        resolve: Callable[[str], str],
    ) -> Optional[Tuple[Dict, bool]]:
        """The stored row a changed result corrects, and whether it is stored on the incoming sides.

        ``pair_rows`` are the pair's scored rows under its merge-resolved master ids (of several, those
        saved under the result's own ids), ``provider_rows`` those found by its provider team ids,
        which a merge leaves untouched.
        """
        if len(pair_rows) == 1:
            row = pair_rows[0]
            if row.get("provider_id") != self.provider_id:
                return None
            if not (by_provider_ids or PROVIDER_ID_GAME_UID.match(row.get("game_uid") or "")):
                return None
            incoming_first = sorted_ids[0] == resolve(game["home_team_master_id"])
            return row, (sorted_ids[0] == resolve(row["home_team_master_id"])) == incoming_first
        if pair_rows or not by_provider_ids or len(provider_rows) != 1:
            return None
        row = provider_rows[0]
        # A half-linked row is never ranked, so correcting it would drop the fully linked result
        if not (row.get("home_team_master_id") and row.get("away_team_master_id")):
            return None
        return row, row.get("home_provider_id") == game.get("home_provider_id")

    def _scored_rows_by_provider_ids(self, game_date: str, incoming_games: List[Dict]) -> Dict[frozenset, List[Dict]]:
        """This provider's scored, non-excluded rows on a date, keyed by their pair of provider team ids."""
        provider_team_ids = sorted(
            {
                team_id
                for g in incoming_games
                for team_id in (g.get("home_provider_id"), g.get("away_provider_id"))
                if not is_blank_provider_id(team_id)
            }
        )
        rows_by_pair: Dict[frozenset, List[Dict]] = {}
        for team_batch in self._chunks(provider_team_ids, 100):
            result = (
                self.supabase.table("games")
                .select(
                    "id, game_uid, provider_id, home_team_master_id, away_team_master_id, "
                    "home_provider_id, away_provider_id, home_score, away_score, is_excluded"
                )
                .eq("game_date", game_date)
                .eq("provider_id", self.provider_id)
                .in_("home_provider_id", team_batch)
                .execute()
            )
            for row in result.data or []:
                if row.get("is_excluded") or row.get("home_score") is None or row.get("away_score") is None:
                    continue
                pair = frozenset((row.get("home_provider_id"), row.get("away_provider_id")))
                rows_by_pair.setdefault(pair, []).append(row)
        return rows_by_pair

    async def _backfill_scores(
        self, games_to_update: List[Dict], game_uid_to_master_ids: Dict[str, Dict], batch_metrics: ImportMetrics
    ) -> None:
        """Fill null-score rows and record how many landed on both the batch and run metrics."""
        score_bf = await self._update_null_score_games(games_to_update, game_uid_to_master_ids)
        failed = len(games_to_update) - score_bf
        batch_metrics.scores_backfilled += score_bf
        batch_metrics.scores_backfill_failed += failed
        self.metrics.scores_backfilled += score_bf
        self.metrics.scores_backfill_failed += failed

    @staticmethod
    def _scores_on_stored_sides(game: Dict, existing: Dict) -> Optional[Tuple[int, int]]:
        """The incoming scores as (home, away) of the stored row, or None when they are not integers.

        A master-id game_uid sorts the two teams, so it also matches a row saved with home and away
        the other way round; the scores then belong on the opposite sides.
        """
        try:
            home_score = int(float(game.get("home_score")))
            away_score = int(float(game.get("away_score")))
        except (ValueError, TypeError):
            return None
        if (
            existing.get("home_team_master_id") == game.get("away_team_master_id")
            and existing.get("away_team_master_id") == game.get("home_team_master_id")
            and game.get("home_team_master_id") != game.get("away_team_master_id")
        ):
            return away_score, home_score
        return home_score, away_score

    def _score_change_held(self, game: Dict, existing: Dict) -> bool:
        """True when this provider holds both-sides changes and the score moved both sides, other than swapped."""
        if not (self.provider_code and self.provider_code.lower() in HOLD_BOTH_SIDES_CHANGED_PROVIDERS):
            return False
        sides = self._scores_on_stored_sides(game, existing)
        return sides is not None and moves_both_sides((existing["home_score"], existing["away_score"]), sides)

    def _stored_score_differs(self, game: Dict, existing: Dict) -> bool:
        """True when the incoming scores, read on the stored row's sides, differ from the stored ones."""
        sides = self._scores_on_stored_sides(game, existing)
        return sides is not None and sides != (existing["home_score"], existing["away_score"])

    @staticmethod
    def _meeting_dropped(game: Dict, result_conflicts: frozenset) -> bool:
        """True when validation dropped another same-day result for this game's pair of provider team ids."""
        teams = frozenset((game.get("home_provider_id"), game.get("away_provider_id")))
        return (game.get("game_date"), teams) in result_conflicts

    def _changed_score_games(
        self,
        incoming_dupes: List[Dict],
        true_dupes: List[Dict],
        game_uid_to_master_ids: Dict[str, Dict],
        result_conflicts: frozenset = frozenset(),
    ) -> List[Dict]:
        """One game per game_uid whose single reported score differs from the stored one.

        A game_uid without a schedule_id suffix is date plus team pair, so two meetings the same day (a
        pool game and a final) share one. A uid the batch reports with two different scores cannot be told apart
        from a changed score, so it is left alone, and so is a pair whose second meeting validation
        dropped (``result_conflicts``).
        """
        scores_by_uid: Dict[str, set] = {}
        for game in incoming_dupes:
            uid = game["game_uid"]
            scores_by_uid.setdefault(uid, set()).add(self._scores_on_stored_sides(game, game_uid_to_master_ids[uid]))

        changed: Dict[str, Dict] = {}
        for game in true_dupes:
            uid = game["game_uid"]
            if self._meeting_dropped(game, result_conflicts):
                continue
            if len(scores_by_uid[uid]) == 1 and self._stored_score_differs(game, game_uid_to_master_ids[uid]):
                changed.setdefault(uid, game)
        return list(changed.values())

    async def _correct_changed_scores(
        self, games: List[Dict], game_uid_to_master_ids: Dict[str, Dict], batch_metrics: ImportMetrics
    ) -> None:
        """Replace the stored score of already-scored games with the provider's changed one.

        A change that HOLD_BOTH_SIDES_CHANGED_PROVIDERS holds is counted, not written.
        """
        held_uids = {g["game_uid"] for g in games if self._score_change_held(g, game_uid_to_master_ids[g["game_uid"]])}
        if self.dry_run:
            logger.info(
                f"[Pipeline] Dry run: would correct the score on {len(games) - len(held_uids)} games "
                f"({len(held_uids)} held)"
            )
            return

        corrected = failed = 0
        held = len(held_uids)
        for game in games:
            game_uid = game["game_uid"]
            if game_uid in held_uids:
                continue
            existing = game_uid_to_master_ids[game_uid]
            home_score, away_score = self._scores_on_stored_sides(game, existing)
            if not game.get("result"):
                failed += 1
                continue

            if apply_score_correction(
                self.supabase,
                game_uid=game_uid,
                original={"home_score": existing["home_score"], "away_score": existing["away_score"]},
                corrected={"home_score": home_score, "away_score": away_score, "result": game["result"]},
                reason=f"{self.provider_code} re-scrape reports a different score",
                submitted_by="enhanced_pipeline",
            ):
                corrected += 1
            else:
                failed += 1

        batch_metrics.scores_corrected += corrected
        batch_metrics.scores_correct_failed += failed
        batch_metrics.scores_correct_held += held
        self.metrics.scores_corrected += corrected
        self.metrics.scores_correct_failed += failed
        self.metrics.scores_correct_held += held
        if corrected:
            logger.info(f"[Pipeline] Corrected the score on {corrected} games from a changed provider score")

    async def _update_null_score_games(
        self, games_to_update: List[Dict], game_uid_to_master_ids: Dict[str, Dict]
    ) -> int:
        """Update existing games that have null scores with actual scores from a re-scrape.

        Routes through the ``batch_backfill_null_scores`` RPC, which toggles
        is_immutable off -> writes scores (only on rows still NULL) -> on. A raw
        ``.update()`` is rejected by the prevent_game_updates trigger because
        scheduled rows are inserted with is_immutable=True.
        """
        if not games_to_update:
            return 0

        if self.dry_run:
            logger.info(f"[Pipeline] Dry run: would backfill scores on {len(games_to_update)} null-score games")
            return 0

        payload = []
        for game in games_to_update:
            game_uid = game.get("game_uid")
            home_score = game.get("home_score")
            away_score = game.get("away_score")
            result = game.get("result")

            if not game_uid or home_score is None or away_score is None:
                continue

            sides = self._scores_on_stored_sides(game, game_uid_to_master_ids.get(game_uid, {}))
            if sides is None:
                continue
            home_score_int, away_score_int = sides

            payload.append(
                {
                    "game_uid": game_uid,
                    "home_score": home_score_int,
                    "away_score": away_score_int,
                    "result": result,
                    "scraped_at": game.get("scraped_at"),
                }
            )

        if not payload:
            return 0

        updated = bulk_backfill_null_scores(self.supabase, payload, on_missing_function=lambda: 0)

        # Surface, don't swallow: a shortfall is the immutable-block bug, the
        # transient missing-RPC deploy window (42883 -> 0), or a benign race
        # where another worker scored the row first (no-clobber guard skips it).
        failed = len(payload) - updated
        if failed > 0:
            logger.warning(
                "[Pipeline] %d/%d null-score backfills did not land "
                "(immutable-block, missing RPC, or already-scored by a concurrent scrape)",
                failed,
                len(payload),
            )
        if updated:
            logger.info(f"[Pipeline] Backfilled scores on {updated} previously null-score games")
        return updated

    async def _backfill_duplicate_team_links(self, duplicate_games: List[Dict]) -> int:
        """
        Backfill missing home_team_master_id / away_team_master_id on existing
        DB rows that were identified as duplicates.

        When a duplicate game is skipped, the existing row may have NULL master
        IDs (partial match from an earlier import).  If the incoming candidate
        has resolved master IDs, we UPDATE only the NULL columns — never
        overwriting an existing non-null value.

        Args:
            duplicate_games: candidate game dicts that were filtered out as
                duplicates.  Each must have at least ``game_uid`` or enough
                composite-key fields to locate the DB row.

        Returns:
            Number of rows where at least one master ID was backfilled.
        """
        # Explicitly disable duplicate-link backfill for Modular11. Its identity
        # model includes age_group/division and we do not want any healing writes
        # on deduped Modular11 rows.
        if self.provider_code and self.provider_code.lower() == "modular11":
            return 0
        if not duplicate_games or self.dry_run:
            return 0

        backfilled = 0

        for game in duplicate_games:
            candidate_home = game.get("home_team_master_id")
            candidate_away = game.get("away_team_master_id")

            # Nothing to backfill if the candidate itself has no master IDs
            if not candidate_home and not candidate_away:
                continue

            game_uid = game.get("game_uid")
            existing_row = None

            # --- locate existing row ---
            # Try game_uid first (fast, indexed)
            if game_uid:
                try:
                    result = (
                        self.supabase.table("games")
                        .select("id, game_uid, home_team_master_id, away_team_master_id")
                        .eq("game_uid", game_uid)
                        .limit(1)
                        .execute()
                    )
                    if result.data:
                        existing_row = result.data[0]
                except Exception as e:
                    logger.warning(f"[Backfill] Error looking up game_uid {game_uid}: {e}")

            # Fallback: composite key lookup
            if not existing_row:
                try:
                    provider_id = game.get("provider_id") or self.provider_id
                    game_date = game.get("game_date")
                    home_pid = game.get("home_provider_id")
                    away_pid = game.get("away_provider_id")
                    if provider_id and game_date and home_pid and away_pid:
                        result = (
                            self.supabase.table("games")
                            .select("id, game_uid, home_team_master_id, away_team_master_id")
                            .eq("provider_id", provider_id)
                            .eq("game_date", game_date)
                            .eq("home_provider_id", home_pid)
                            .eq("away_provider_id", away_pid)
                            .limit(1)
                            .execute()
                        )
                        if result.data:
                            existing_row = result.data[0]
                except Exception as e:
                    logger.warning(f"[Backfill] Error in composite-key lookup: {e}")

            if not existing_row:
                continue

            # --- determine which fields need backfill ---
            updates = {}
            if not existing_row.get("home_team_master_id") and candidate_home:
                updates["home_team_master_id"] = candidate_home
            if not existing_row.get("away_team_master_id") and candidate_away:
                updates["away_team_master_id"] = candidate_away

            if not updates:
                continue

            # --- apply update ---
            row_id = existing_row.get("id")
            row_uid = existing_row.get("game_uid") or game_uid or "unknown"
            try:
                self.supabase.table("games").update(updates).eq("id", row_id).execute()
                backfilled += 1
                logger.info(f"[Backfill] Healed game {row_uid}: set {updates}")
            except Exception as e:
                logger.warning(f"[Backfill] Failed to update game {row_uid}: {e}")

        if backfilled > 0:
            logger.info(f"[Backfill] Backfilled missing master IDs on {backfilled} duplicate games")

        return backfilled

    async def _update_games_with_scores(self, game_records: List[Dict]) -> int:
        """
        Update existing games with new scores from CSV.

        This handles cases where game_uid exists but scores differ.
        Since CSV is fresh data, we trust it over existing database scores.
        """
        if not game_records:
            return 0

        updated_count = 0

        for game in game_records:
            game_uid = game.get("game_uid")
            if not game_uid:
                continue

            try:
                # Update the game by game_uid
                update_data = {
                    "home_score": game.get("home_score"),
                    "away_score": game.get("away_score"),
                }

                # Only update if scores are valid
                if update_data["home_score"] is not None and update_data["away_score"] is not None:
                    result = self.supabase.table("games").update(update_data).eq("game_uid", game_uid).execute()
                    if result.data:
                        updated_count += 1
                        logger.debug(
                            f"Updated game {game_uid} with scores "
                            f"{update_data['home_score']}-{update_data['away_score']}"
                        )
            except Exception as e:
                logger.warning(f"Failed to update game {game_uid}: {e}")
                continue

        return updated_count

    async def _propagate_exclusions_to_new_games(self, game_records: List[Dict]) -> int:
        """
        Auto-exclude newly inserted games that match previously excluded games.

        After bulk insert, check if any of the newly inserted games have a
        matching excluded game in the DB (same date, same sorted master team
        pair, same scores). If so, mark the new game as excluded too.

        This prevents excluded tournament games from reappearing when
        re-scraped from a different perspective (event scraper vs team scraper).

        Returns:
            Number of newly inserted games that were auto-excluded.
        """
        if not game_records:
            return 0

        def _safe_int(val):
            if val is None:
                return None
            try:
                return int(float(val))
            except (ValueError, TypeError):
                return None

        excluded_count = 0

        # Group by date for efficient querying
        games_by_date: Dict[str, List[Dict]] = {}
        for game in game_records:
            game_date = game.get("game_date", "")
            home_master = game.get("home_team_master_id")
            away_master = game.get("away_team_master_id")
            if not game_date or not home_master or not away_master:
                continue
            if game_date not in games_by_date:
                games_by_date[game_date] = []
            games_by_date[game_date].append(game)

        if not games_by_date:
            return 0

        for game_date, incoming_games in games_by_date.items():
            try:
                # Query for excluded games on this date involving any of these teams
                master_ids = set()
                for g in incoming_games:
                    master_ids.add(g["home_team_master_id"])
                    master_ids.add(g["away_team_master_id"])

                # 50 teams (100 or-terms) per call to stay inside the URI limit
                excluded_rows: List[Dict] = []
                for team_batch in self._chunks(sorted(master_ids), 50):
                    or_filter = ",".join(
                        f"home_team_master_id.eq.{mid},away_team_master_id.eq.{mid}" for mid in team_batch
                    )
                    result = (
                        self.supabase.table("games")
                        .select("home_team_master_id, away_team_master_id, home_score, away_score")
                        .eq("game_date", game_date)
                        .eq("is_excluded", True)
                        .or_(or_filter)
                        .execute()
                    )
                    excluded_rows.extend(result.data or [])

                if not excluded_rows:
                    continue

                # Build set of excluded master-level keys
                excluded_keys = set()
                for row in excluded_rows:
                    h = row.get("home_team_master_id")
                    a = row.get("away_team_master_id")
                    hs = _safe_int(row.get("home_score"))
                    as_ = _safe_int(row.get("away_score"))
                    if h and a:
                        sorted_ids = tuple(sorted([h, a]))
                        if sorted_ids[0] == h:
                            excluded_keys.add((sorted_ids[0], sorted_ids[1], hs, as_))
                        else:
                            excluded_keys.add((sorted_ids[0], sorted_ids[1], as_, hs))

                if not excluded_keys:
                    continue

                # Check each incoming game against excluded keys
                for game in incoming_games:
                    h = game.get("home_team_master_id")
                    a = game.get("away_team_master_id")
                    hs = _safe_int(game.get("home_score"))
                    as_ = _safe_int(game.get("away_score"))

                    sorted_ids = tuple(sorted([h, a]))
                    if sorted_ids[0] == h:
                        key = (sorted_ids[0], sorted_ids[1], hs, as_)
                    else:
                        key = (sorted_ids[0], sorted_ids[1], as_, hs)

                    if key in excluded_keys:
                        game_uid = game.get("game_uid", "N/A")
                        try:
                            self.supabase.table("games").update({"is_excluded": True}).eq("game_uid", game_uid).eq(
                                "is_excluded", False
                            ).execute()
                            excluded_count += 1
                            logger.info(
                                f"[Pipeline] Auto-excluded game {game_uid} on {game_date}: "
                                f"matches previously excluded game "
                                f"({h[:8]}.. vs {a[:8]}.. score {hs}-{as_})"
                            )
                        except Exception as e:
                            logger.warning(f"[Pipeline] Failed to auto-exclude game {game_uid}: {e}")

            except Exception as e:
                logger.warning(f"[Pipeline] Error in exclusion propagation for date {game_date}: {e}")

        return excluded_count

    async def _bulk_insert_games(self, game_records: List[Dict]) -> int:
        """Bulk insert games using Supabase batch operations"""
        if not game_records:
            logger.warning("_bulk_insert_games called with empty game_records list")
            return 0

        logger.info(f"Preparing {len(game_records)} game records for insertion...")
        inserted = 0
        duplicate_violations = 0  # Track duplicates caught during insert

        # Prepare game records for insertion
        insert_records = []
        skipped_empty_provider_ids = 0
        skipped_empty_game_date = 0

        for game in game_records:
            # Ensure all required fields are present
            # Convert scores to integers (database expects INTEGER, not FLOAT)
            home_score = game.get("home_score")
            away_score = game.get("away_score")
            # Handle string scores like "0.0" or float scores
            # Also handle string 'None' which can occur from JSON serialization issues
            if home_score is None or home_score == "" or str(home_score).strip().lower() == "none":
                home_score_int = None
            else:
                try:
                    home_score_int = int(float(home_score))
                except (ValueError, TypeError):
                    home_score_int = None

            if away_score is None or away_score == "" or str(away_score).strip().lower() == "none":
                away_score_int = None
            else:
                try:
                    away_score_int = int(float(away_score))
                except (ValueError, TypeError):
                    away_score_int = None

            # Fall back to team_id/opponent_id only when the matcher left the key unset. A
            # present blank means that side's own id was blank, and an `or` would refill it
            # from the other team's id and turn the game into a self-game.
            home_pid = game["home_provider_id"] if game.get("home_provider_id") is not None else game.get("team_id", "")
            away_pid = (
                game["away_provider_id"] if game.get("away_provider_id") is not None else game.get("opponent_id", "")
            )

            record = {
                "game_uid": game.get("game_uid"),
                "home_team_master_id": game.get("home_team_master_id"),
                "away_team_master_id": game.get("away_team_master_id"),
                "home_provider_id": home_pid,
                "away_provider_id": away_pid,
                "home_score": home_score_int,
                "away_score": away_score_int,
                "result": game.get("result"),
                "game_date": game.get("game_date"),
                "competition": game.get("competition"),
                "division_name": game.get("division_name"),
                "event_name": game.get("event_name"),
                "venue": game.get("venue"),
                "provider_id": self.provider_id,
                "source_url": game.get("source_url"),
                "scraped_at": game.get("scraped_at"),
                # Scheduled null-score rows are intentionally immutable; final
                # scores are written via the batch_backfill_null_scores RPC
                # (toggle off/on), not by flipping this to False.
                "is_immutable": True,
                "original_import_id": None,  # Can be set to build_id if needed
                # CRITICAL: Include age_group and mls_division for Modular11 unique constraint
                "age_group": game.get("age_group"),
                "mls_division": game.get("mls_division"),
            }

            # Validate required fields before adding to insert batch
            if is_blank_provider_id(record["home_provider_id"]) or is_blank_provider_id(record["away_provider_id"]):
                skipped_empty_provider_ids += 1
                if skipped_empty_provider_ids <= 5:  # Log first 5 examples
                    logger.warning(
                        f"Skipping game with empty provider IDs: "
                        f"home={record['home_provider_id']}, "
                        f"away={record['away_provider_id']}, game_uid={record['game_uid']}"
                    )
                # Don't increment metrics - this is a data quality issue
                continue
            if not record["game_date"]:
                skipped_empty_game_date += 1
                if skipped_empty_game_date <= 5:  # Log first 5 examples
                    logger.warning(f"Skipping game with empty game_date: game_uid={record['game_uid']}")
                continue

            # Normalize date to YYYY-MM-DD format for database consistency
            try:
                date_obj = parse_game_date(record["game_date"])
                record["game_date"] = date_obj.strftime("%Y-%m-%d")
            except ValueError as e:
                logger.warning(f"Failed to normalize date '{record['game_date']}': {e}")
                # Skip this record if date normalization fails
                skipped_empty_game_date += 1
                continue

            insert_records.append(record)

        if skipped_empty_provider_ids > 0:
            logger.warning(f"⚠️  Skipped {skipped_empty_provider_ids} games due to empty provider IDs")
            self.metrics.skipped_empty_provider_ids = skipped_empty_provider_ids
        if skipped_empty_game_date > 0:
            logger.warning(f"⚠️  Skipped {skipped_empty_game_date} games due to empty game_date")
            self.metrics.skipped_empty_game_date = skipped_empty_game_date

        logger.info(
            f"[Pipeline] Prepared {len(insert_records)} records for insertion "
            f"(skipped {skipped_empty_provider_ids} empty provider IDs, "
            f"{skipped_empty_game_date} empty game_date)"
        )

        # Deduplicate using composite key constraint (matches DB unique constraint)
        # This prevents duplicate constraint violations during insert
        # EXCEPTION: For Modular11, skip composite key dedup because composite key doesn't include
        # age_group/division, but game_uid does. We've already filtered by game_uid above.
        skip_composite_dedup = self.provider_code and self.provider_code.lower() == "modular11"

        if skip_composite_dedup:
            logger.info("[Pipeline] Modular11: Skipping composite key deduplication (game_uid is authoritative)")
            deduped_records = insert_records
        else:
            seen_composite_keys = set()
            deduped_records = []
            composite_duplicates_count = 0

            for record in insert_records:
                composite_key = self._make_composite_key(record)
                game_uid = record.get("game_uid", "N/A")
                if composite_key not in seen_composite_keys:
                    seen_composite_keys.add(composite_key)
                    deduped_records.append(record)
                else:
                    composite_duplicates_count += 1
                    logger.debug(
                        f"[Pipeline] Duplicate detected pre-insert for game {game_uid}: composite_key={composite_key}"
                    )
                    # These are cross-run duplicates (already exist in DB by composite constraint)
                    self.metrics.duplicates_found += 1

            if composite_duplicates_count > 0:
                logger.warning(
                    f"[Pipeline] Deduped {composite_duplicates_count} games pre-insert "
                    f"using composite constraint (already exist in DB)"
                )

        insert_records = deduped_records

        # Insert in batches
        # Track SSL error frequency for adaptive batch sizing
        ssl_error_count = 0
        current_batch_size = self.batch_size

        # current_batch_size shrinks adaptively under 429/SSL pressure;
        # re-slice each iteration so the reduction applies to the chunks
        # still to come
        chunk_offset = 0
        while chunk_offset < len(insert_records):
            chunk = insert_records[chunk_offset : chunk_offset + current_batch_size]
            chunk_offset += len(chunk)
            # Enhanced retry logic: more retries for SSL errors, fewer for other errors
            max_retries = 5  # Increased from 3 for SSL errors
            retry_delay = 1.0
            inserted_chunk = False
            is_ssl_error = False

            for attempt in range(max_retries):
                try:
                    # Use Supabase insert with batch (returning='minimal' for performance)
                    self.supabase.table("games").insert(chunk, returning="minimal").execute()

                    # Supabase Python client: if no exception is raised, insert succeeded
                    # With returning='minimal', result.data is typically [] or None
                    # No status_code attribute exists - success = no exception
                    inserted += len(chunk)
                    inserted_chunk = True
                    logger.info(
                        f"[Pipeline] ✅ Successfully inserted batch of {len(chunk)} games "
                        f"(total inserted so far: {inserted}/{len(insert_records)})"
                    )

                    # Reset SSL error count on success
                    if is_ssl_error:
                        ssl_error_count = 0
                        # Gradually restore batch size after successful inserts
                        if current_batch_size < self.batch_size:
                            current_batch_size = min(current_batch_size + 500, self.batch_size)
                            logger.info(f"Restoring batch size to {current_batch_size} after successful insert")
                    break

                except Exception as e:
                    import traceback

                    error_str = str(e).lower()
                    error_type = type(e).__name__

                    # Check for HTTP status code (Supabase APIError has code attribute)
                    status_code = None
                    if hasattr(e, "code"):
                        status_code = e.code
                    elif hasattr(e, "status_code"):
                        status_code = e.status_code

                    logger.error(
                        f"Exception during batch insert (attempt {attempt + 1}/{max_retries}): {error_type}: {str(e)}"
                    )
                    if status_code:
                        logger.error(f"HTTP status code: {status_code}")
                    logger.debug(f"Full traceback: {traceback.format_exc()}")

                    # Check for duplicate/unique constraint violations or 409 Conflict
                    is_duplicate_error = (
                        "duplicate" in error_str
                        or "unique" in error_str
                        or "23505" in error_str
                        or status_code == 409
                        or ("409" in error_str and "conflict" in error_str)
                    )

                    if is_duplicate_error:
                        # Duplicate key violation or 409 Conflict - fall back to
                        # individual inserts to save valid records
                        logger.warning(
                            f"⚠️  Duplicate key violation or 409 Conflict in batch of "
                            f"{len(chunk)} games - falling back to individual inserts"
                        )
                        logger.debug(f"Full error details: {str(e)}")

                        # Try inserting each record individually to save valid ones
                        individual_inserted = 0
                        individual_duplicates = 0
                        individual_other_errors = 0

                        for idx, record in enumerate(chunk):
                            try:
                                # Debug: Log what we're inserting for Modular11
                                if self.provider_code and self.provider_code.lower() == "modular11" and idx < 3:
                                    logger.info(
                                        f"[Pipeline] Inserting Modular11 game {idx}: "
                                        f"game_uid={record.get('game_uid')}, "
                                        f"age_group={record.get('age_group')}, "
                                        f"mls_division={record.get('mls_division')}, "
                                        f"home_provider_id={record.get('home_provider_id')}, "
                                        f"away_provider_id={record.get('away_provider_id')}, "
                                        f"game_date={record.get('game_date')}"
                                    )
                                self.supabase.table("games").insert(record, returning="minimal").execute()
                                individual_inserted += 1
                            except Exception as individual_e:
                                individual_error_str = str(individual_e).lower()
                                individual_status_code = None
                                if hasattr(individual_e, "code"):
                                    individual_status_code = individual_e.code
                                elif hasattr(individual_e, "status_code"):
                                    individual_status_code = individual_e.status_code

                                is_individual_duplicate = (
                                    "duplicate" in individual_error_str
                                    or "unique" in individual_error_str
                                    or "23505" in individual_error_str
                                    or individual_status_code == 409
                                    or ("409" in individual_error_str and "conflict" in individual_error_str)
                                )

                                # For Modular11: The composite key constraint doesn't include age_group/division.
                                # So if game_uid is unique (includes age_group/division), it's NOT a duplicate,
                                # even if the composite key collides. The composite key collision is expected
                                # for different age groups/divisions with same provider IDs/date/scores.
                                is_modular11_false_duplicate = False
                                if (
                                    self.provider_code
                                    and self.provider_code.lower() == "modular11"
                                    and is_individual_duplicate
                                ):
                                    # Check if game_uid exists in DB - if NOT, then this is a FALSE duplicate
                                    # (composite key collision but game_uid is unique)
                                    game_uid = record.get("game_uid")
                                    if game_uid:
                                        try:
                                            uid_check = (
                                                self.supabase.table("games")
                                                .select("game_uid")
                                                .eq("game_uid", game_uid)
                                                .limit(1)
                                                .execute()
                                            )
                                            if not uid_check.data or len(uid_check.data) == 0:
                                                # game_uid doesn't exist = this is a FALSE duplicate
                                                # The composite key constraint is blocking a legitimate unique game
                                                # This happens when: same provider IDs/date/scores but
                                                # different age_group/division
                                                # Example: 14_U14_HD vs 14_U15_HD playing on same date with same scores
                                                is_modular11_false_duplicate = True
                                                logger.error(
                                                    f"[Pipeline] Modular11 FALSE DUPLICATE DETECTED: "
                                                    f"game_uid={game_uid} is UNIQUE (not in DB), "
                                                    f"but composite key constraint is blocking insertion. "
                                                    f"This is a database constraint limitation - "
                                                    f"composite key doesn't include age_group/division. "
                                                    f"Game cannot be inserted due to DB constraint."
                                                )
                                        except Exception as check_e:
                                            logger.debug(f"Error checking game_uid: {check_e}")
                                            # If check fails, treat as duplicate to be safe

                                if is_modular11_false_duplicate:
                                    # This is a FALSE duplicate - game_uid is unique but composite key collides
                                    # We cannot insert due to database constraint, but it's NOT a real duplicate
                                    # Count as "other error" not "duplicate"
                                    individual_other_errors += 1
                                    logger.error(
                                        f"[Pipeline] BLOCKED: Modular11 game with unique "
                                        f"game_uid={record.get('game_uid')} cannot be inserted "
                                        f"due to composite key constraint. "
                                        f"This game is UNIQUE (different age_group/division) "
                                        f"but DB constraint blocks it."
                                    )
                                elif is_individual_duplicate:
                                    individual_duplicates += 1
                                    if individual_duplicates <= 3:  # Log first 3 duplicate errors
                                        logger.debug(f"Individual duplicate (game {idx}): {str(individual_e)}")
                                else:
                                    individual_other_errors += 1
                                    logger.warning(
                                        f"Individual insert failed (NOT duplicate, game {idx}): "
                                        f"{type(individual_e).__name__}: {str(individual_e)}"
                                    )
                                    if individual_status_code:
                                        logger.warning(f"  HTTP status code: {individual_status_code}")
                                    logger.debug(
                                        f"Failed record: game_uid={record.get('game_uid')}, "
                                        f"home_provider_id={record.get('home_provider_id')}, "
                                        f"away_provider_id={record.get('away_provider_id')}"
                                    )
                                    logger.debug(f"Full error: {traceback.format_exc()}")

                        inserted += individual_inserted
                        duplicate_violations += individual_duplicates
                        self.metrics.duplicates_found += individual_duplicates

                        if individual_other_errors > 0:
                            logger.error(
                                f"⚠️  {individual_other_errors} games failed for "
                                f"NON-DUPLICATE reasons! Check logs above."
                            )

                        logger.info(
                            f"✅ Fallback complete: {individual_inserted} inserted, "
                            f"{individual_duplicates} duplicates skipped, "
                            f"{individual_other_errors} other errors"
                        )
                        inserted_chunk = True
                        break
                    elif "429" in error_str or "rate limit" in error_str or "too many requests" in error_str:
                        # Rate limit error - wait longer and reduce batch size
                        logger.warning("⚠️  Rate limit hit (429) - reducing batch size and waiting longer")
                        if current_batch_size > 500:
                            new_batch_size = max(500, int(current_batch_size * 0.5))
                            logger.warning(
                                f"Reducing batch size from {current_batch_size} to {new_batch_size} due to rate limit"
                            )
                            current_batch_size = new_batch_size

                        # Longer wait for rate limits (60-120 seconds)
                        if attempt < max_retries - 1:
                            wait_time = 60 + (attempt * 20) + random.uniform(0, 10)  # 60s, 80s, 100s...
                            logger.warning(
                                f"Rate limit error (attempt {attempt + 1}/{max_retries}), "
                                f"waiting {wait_time:.1f}s before retry..."
                            )
                            time.sleep(wait_time)
                            continue
                        else:
                            logger.error(
                                f"Rate limit error after {max_retries} attempts - consider reducing batch size further"
                            )
                            self.metrics.errors.append(f"Rate limit error (429) after {max_retries} attempts")
                            break
                    elif (
                        "ssl" in error_str
                        or "sslv3" in error_str
                        or "bad record mac" in error_str
                        or "connection" in error_str
                        or "timeout" in error_str
                        or "forcibly closed" in error_str
                    ):
                        # Enhanced SSL/network error handling
                        is_ssl_error = True
                        ssl_error_count += 1

                        # Reduce batch size if multiple SSL errors occur
                        if ssl_error_count >= 3 and current_batch_size > 500:
                            new_batch_size = max(500, int(current_batch_size * 0.7))
                            logger.warning(
                                f"Reducing batch size from {current_batch_size} to {new_batch_size} due to SSL errors"
                            )
                            current_batch_size = new_batch_size

                        # Retry with exponential backoff + jitter
                        if attempt < max_retries - 1:
                            wait_time = retry_delay * (2**attempt) + random.uniform(0, 0.5)  # Add jitter
                            logger.warning(
                                f"SSL/Network error inserting batch "
                                f"(attempt {attempt + 1}/{max_retries}), "
                                f"retrying in {wait_time:.1f}s: {e}"
                            )
                            time.sleep(wait_time)
                            continue
                        else:
                            logger.error(f"SSL/Network error inserting batch after {max_retries} attempts: {e}")
                            self.metrics.errors.append(
                                f"Batch insert SSL/network error (attempts: {max_retries}): {str(e)[:200]}"
                            )
                            # Try splitting batch in half if SSL error persists
                            if len(chunk) > 100:
                                logger.info(
                                    f"Attempting to split failed batch of {len(chunk)} games into smaller chunks"
                                )
                                len(chunk) // 2
                                # Recursively try smaller batches (will be handled in next iteration)
                                # For now, just log and continue
                            break
                    elif "null" in error_str and ("violates" in error_str or "constraint" in error_str):
                        # NOT NULL constraint violation - log and skip batch
                        logger.error(f"❌ NOT NULL constraint violation: {str(e)}")
                        logger.error(f"Sample record: {chunk[0] if chunk else 'N/A'}")
                        self.metrics.errors.append(f"NOT NULL constraint violation: {str(e)[:200]}")
                        inserted_chunk = True  # Don't retry - fix the data first
                        break
                    else:
                        # Other errors - log and retry
                        logger.error(f"Error inserting batch (attempt {attempt + 1}/{max_retries}): {e}")
                        logger.error(f"Sample record from failed batch: {chunk[0] if chunk else 'No records'}")
                        logger.debug(f"Full traceback: {traceback.format_exc()}")
                        if attempt < max_retries - 1:
                            wait_time = retry_delay * (2**attempt)
                            logger.warning(f"Retrying in {wait_time}s...")
                            time.sleep(wait_time)
                            continue
                        else:
                            self.metrics.errors.append(f"Batch insert error: {str(e)[:200]}")
                            break

            if not inserted_chunk:
                logger.warning(f"Failed to insert batch of {len(chunk)} games after retries")

            # Add delay between batches to avoid rate limits (especially for large imports)
            # Small delay helps prevent hitting Supabase API rate limits
            if inserted_chunk and len(insert_records) > 10000:  # Only for large imports
                time.sleep(0.1)  # 100ms delay between batches

        # Update metrics with duplicate violations
        if duplicate_violations > 0:
            self.metrics.duplicate_key_violations = duplicate_violations
            logger.info(
                f"📊 Summary: Inserted {inserted} new games, {duplicate_violations} were duplicates (already in DB)"
            )

        return inserted

    async def _update_team_scrape_dates(self, game_records: List[Dict]):
        """
        Update last_scraped_at for teams based on scraped_at timestamps from imported games.

        This ensures that teams show as recently scraped even when importing from files,
        which helps the dashboard track which teams have recent data.

        Args:
            game_records: List of game records that were successfully inserted
        """
        if not game_records or self.dry_run:
            return

        try:
            # Extract unique team IDs and their most recent scraped_at timestamps
            team_scrape_dates: Dict[str, datetime] = {}

            for game in game_records:
                scraped_at_str = game.get("scraped_at")
                if not scraped_at_str:
                    continue

                # Parse scraped_at timestamp
                try:
                    # Handle ISO format with or without timezone
                    scraped_at = datetime.fromisoformat(scraped_at_str.replace("Z", "+00:00"))
                except (ValueError, TypeError):
                    try:
                        # Fallback: try parsing as standard format
                        scraped_at = datetime.strptime(scraped_at_str, "%Y-%m-%dT%H:%M:%S.%f")
                    except (ValueError, TypeError):
                        logger.debug(f"Could not parse scraped_at: {scraped_at_str}")
                        continue

                # Track most recent scraped_at for each team
                home_team_id = game.get("home_team_master_id")
                away_team_id = game.get("away_team_master_id")

                if home_team_id:
                    if home_team_id not in team_scrape_dates or scraped_at > team_scrape_dates[home_team_id]:
                        team_scrape_dates[home_team_id] = scraped_at

                if away_team_id:
                    if away_team_id not in team_scrape_dates or scraped_at > team_scrape_dates[away_team_id]:
                        team_scrape_dates[away_team_id] = scraped_at

            if not team_scrape_dates:
                logger.debug("No valid scraped_at timestamps found in imported games")
                return

            payload = [
                {"team_id_master": team_id, "last_scraped_at": scraped_at.isoformat()}
                for team_id, scraped_at in team_scrape_dates.items()
            ]

            updated_count = bulk_update_last_scraped_at(
                self.supabase,
                payload,
                on_missing_function=lambda: self._legacy_update_team_scrape_dates_per_team(team_scrape_dates),
                missing_function_log=(
                    "PERF REGRESSION: Falling back to per-team UPDATE in _update_team_scrape_dates: %s"
                ),
            )

            if updated_count > 0:
                logger.info(f"Updated last_scraped_at for {updated_count} teams based on imported games")

        except Exception as e:
            logger.warning(f"Error updating team scrape dates: {e}")
            # Don't fail the import if this step fails

    def _paginated_alias_preload(self) -> List[Dict[str, Any]]:
        """Paginated team_alias_map fallback for `get_approved_aliases` RPC.

        Triggered only on SQLSTATE 42883 during rolling deploys. Returns rows
        with the same shape the RPC produces, so the downstream cache-population
        loop is branch-agnostic.
        """
        rows: List[Dict[str, Any]] = []
        page_size = 1000
        offset = 0
        while True:
            fallback_result = (
                self.supabase.table("team_alias_map")
                .select("provider_team_id, team_id_master, match_method, review_status")
                .eq("provider_id", self.provider_id)
                .eq("review_status", "approved")
                .range(offset, offset + page_size - 1)
                .execute()
            )
            if not fallback_result.data:
                break
            rows.extend(fallback_result.data)
            if len(fallback_result.data) < page_size:
                break
            offset += page_size
        return rows

    def _legacy_update_team_scrape_dates_per_team(self, team_scrape_dates: Dict[str, datetime]) -> int:
        """Paginated per-team UPDATE fallback for _update_team_scrape_dates.

        Preserves the pre-RPC behavior verbatim. Invoked when
        `bulk_update_last_scraped_at` returns SQLSTATE 42883.
        """
        batch_size = 100
        updated_count = 0

        team_ids = list(team_scrape_dates.keys())
        for i in range(0, len(team_ids), batch_size):
            batch_ids = team_ids[i : i + batch_size]

            for team_id in batch_ids:
                scraped_at = team_scrape_dates[team_id]
                scraped_at_iso = scraped_at.isoformat()

                try:
                    self.supabase.table("teams").update({"last_scraped_at": scraped_at_iso}).eq(
                        "team_id_master", team_id
                    ).eq("provider_id", self.provider_id).execute()
                    updated_count += 1
                except Exception as e:
                    logger.warning(f"Error updating last_scraped_at for team {team_id}: {e}")

        return updated_count

    async def _process_team_matching_stats(self):
        """Process team matching statistics from alias map"""
        try:
            # Count direct ID matches
            direct_result = (
                self.supabase.table("team_alias_map")
                .select("id", count="exact")
                .eq("provider_id", self.provider_id)
                .eq("match_method", "direct_id")
                .eq("review_status", "approved")
                .execute()
            )

            if hasattr(direct_result, "count"):
                # Direct ID matches are tracked in teams_matched
                pass  # Already counted during import

            # Count fuzzy matches by confidence level
            # Auto-approved (>= 0.9)
            auto_result = (
                self.supabase.table("team_alias_map")
                .select("id", count="exact")
                .eq("provider_id", self.provider_id)
                .eq("match_method", "fuzzy_auto")
                .eq("review_status", "approved")
                .execute()
            )

            if hasattr(auto_result, "count"):
                self.metrics.fuzzy_matches_auto = auto_result.count or 0

            # Manual review (0.75-0.9)
            review_result = (
                self.supabase.table("team_alias_map")
                .select("id", count="exact")
                .eq("provider_id", self.provider_id)
                .eq("match_method", "fuzzy_review")
                .eq("review_status", "pending")
                .execute()
            )

            if hasattr(review_result, "count"):
                self.metrics.fuzzy_matches_manual = review_result.count or 0

            # Rejected matches would need to be tracked separately
            # For now, we'll estimate based on processing

        except Exception as e:
            logger.warning(f"Error processing team matching stats: {e}")

    async def _log_invalid_games(self, invalid_games: List[Dict]):
        """Log invalid games to quarantine table"""
        if not invalid_games or self.dry_run:
            return

        for game in invalid_games:
            try:
                self.supabase.table("quarantine_games").insert(
                    {
                        "raw_data": game,
                        "reason_code": "validation_failed",
                        "error_details": "; ".join(game.get("validation_errors", [])),
                    }
                ).execute()
            except Exception as e:
                logger.warning(f"Could not quarantine game: {e}")

    async def _log_build_metrics(self):
        """Log detailed metrics to build_logs table"""
        try:
            workflow_ref = os.environ.get("GITHUB_WORKFLOW_REF", "")
            # Get or create build log entry
            build_log_data = {
                "build_id": self.build_id,
                "stage": "game_import",
                "provider_id": self.provider_id,
                "parameters": {
                    "provider_code": self.provider_code,
                    "batch_size": self.batch_size,
                    "dry_run": self.dry_run,
                    "github_workflow": os.path.basename(workflow_ref.split("@", 1)[0]) or None,
                    "github_run_id": os.environ.get("GITHUB_RUN_ID"),
                },
                "started_at": datetime.now().isoformat(),
                "completed_at": datetime.now().isoformat(),
                "records_processed": self.metrics.games_processed,
                "records_succeeded": self.metrics.games_accepted,
                "records_failed": self.metrics.games_quarantined + self.metrics.duplicates_found,
                "errors": self.metrics.errors[:100],  # Limit stored errors
                "metrics": self.metrics.to_dict(),
            }

            # Check if build log exists
            existing = (
                self.supabase.table("build_logs")
                .select("id")
                .eq("build_id", self.build_id)
                .eq("stage", "game_import")
                .execute()
            )

            if existing.data:
                # Update existing
                self.supabase.table("build_logs").update(build_log_data).eq("build_id", self.build_id).eq(
                    "stage", "game_import"
                ).execute()
            else:
                # Create new
                self.supabase.table("build_logs").insert(build_log_data).execute()

        except Exception as e:
            logger.error(f"Error logging build metrics: {e}")

    def print_modular11_summary(self, metrics: ImportMetrics) -> None:
        """
        Print a clean structured summary for Modular11 imports.

        Includes:
        - Total games processed
        - Unique games, imported, duplicates
        - Teams matched, fuzzy matches, new teams
        - Age breakdown
        - Rejected fuzzy matches (top candidate only)
        - New teams created
        """
        if not hasattr(self.matcher, "summary") or self.provider_code.lower() != "modular11":
            return

        summary = self.matcher.summary

        print("\n" + "=" * 70)
        print("MODULAR11 IMPORT SUMMARY")
        print("=" * 70)

        # Game Statistics
        print("\nGAME STATISTICS:")
        print(f"  Total Games Processed: {metrics.games_processed:,}")
        unique_games = metrics.games_processed - metrics.duplicates_skipped
        print(f"  Unique Games: {unique_games:,}")
        print(f"  Imported: {metrics.games_accepted:,}")
        print(f"  Already in Database: {metrics.duplicates_found:,}")
        print(f"  Links Backfilled: {metrics.duplicate_links_backfilled:,}")
        print(f"  Duplicates Skipped: {metrics.duplicates_skipped:,}")
        print(f"  Quarantined: {metrics.games_quarantined:,}")

        # Team Matching Statistics
        print("\nTEAM MATCHING:")
        print(f"  Total Teams Seen: {summary['processed']:,}")
        print(f"  Alias Matches: {summary['alias_matches']:,}")
        print(f"  Fuzzy Matches: {summary['fuzzy_matches']:,}")
        print(f"  New Teams Created: {summary['new_teams']:,}")
        print(f"  Review Queue Entries (Optional): {summary['review_queue']:,}")

        # Age Breakdown
        if summary["by_age"]:
            print("\nBy Age:")
            for age in sorted(summary["by_age"].keys()):
                stats = summary["by_age"][age]
                matched = stats.get("matched", 0)
                new = stats.get("new", 0)
                print(f"  {age.upper()}: {new} created, {matched} matched")

        # Rejected Fuzzy Matches (top candidate only)
        if summary["fuzzy_reject_details"]:
            print("\nFUZZY MATCHES REJECTED (Top Candidate Only):")
            for i, detail in enumerate(summary["fuzzy_reject_details"], 1):
                print(f"\n  {i}. {detail['incoming']}")
                print(f"     Age: {detail['age']}, Division: {detail.get('division', 'N/A')}")
                if detail.get("top_candidates") and len(detail["top_candidates"]) > 0:
                    top = detail["top_candidates"][0]
                    div_info = f" (div: {top.get('division', 'N/A')})" if top.get("division") else ""
                    print(f"     Best Candidate: {top['team_name']}{div_info}")
                    print(f"       Score: {top['score']:.4f} (need >= 0.93)")
                    print(f"       Division Match: {'Yes' if top.get('division_match') else 'No'}")
                    print(f"       Token Overlap: {'Yes' if top.get('token_overlap') else 'No'}")
                    if detail.get("second_team"):
                        print(f"       Gap to 2nd: {detail.get('score_gap', 0):.4f} (need >= 0.07)")
                print(f"     Reason: {detail['reason']}")

        # New Teams Created
        if summary["new_team_details"]:
            print("\nNEW TEAMS CREATED:")
            for i, detail in enumerate(summary["new_team_details"], 1):
                print(f"  {i}. {detail['clean_name']}")
                print(f"     ID: {detail['team_id']}")
                print(f"     Age: {detail['age']}, Division: {detail.get('division', 'N/A')}")

        # Accepted Fuzzy Matches
        if summary["fuzzy_details"]:
            print("\nFUZZY MATCHES ACCEPTED:")
            for i, detail in enumerate(summary["fuzzy_details"], 1):
                print(f"  {i}. {detail['incoming']} → {detail['matched_team']}")
                print(f"     Score: {detail['score']:.4f}, Gap: {detail['gap']:.4f}")
                print(f"     Age: {detail['age']}, Division: {detail.get('division', 'N/A')}")

        print("\n" + "=" * 70 + "\n")

    @staticmethod
    def _chunks(lst: List, size: int):
        """Yield successive chunks from list"""
        for i in range(0, len(lst), size):
            yield lst[i : i + size]
