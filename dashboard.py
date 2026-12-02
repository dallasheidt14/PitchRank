"""PitchRank Settings Dashboard - Comprehensive Parameter Viewer"""
import os
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from config.settings import AGE_GROUPS, PROJECT_NAME, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL, VERSION
from src.utils.placeholder_team_names import is_placeholder_team_name
from src.utils.team_utils import scrape_excluded_birth_years
from supabase import create_client

# Optional Stripe SDK for account reconciliation
try:
    import stripe as _stripe_mod
    _HAVE_STRIPE = True
except ImportError:
    _HAVE_STRIPE = False

# Page configuration
st.set_page_config(
    page_title=f"{PROJECT_NAME} Settings Dashboard",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Title and version
st.title(f"⚽ {PROJECT_NAME} Settings Dashboard")
st.caption(f"Version {VERSION} | Comprehensive Parameter Viewer")
st.caption("All times are Arizona time")
st.sidebar.markdown("[⚽ MatchBalance Backtest Intake](./tournament_intake)")

# Database connection helper
@st.cache_resource
def get_database():
    """Get cached database connection"""
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        return None
    try:
        return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
    except Exception as e:
        st.error(f"Failed to connect to database: {e}")
        return None


def execute_with_retry(query_func, max_retries=3, base_delay=1.0):
    """
    Execute a database query with exponential backoff retry logic.

    Args:
        query_func: A callable that returns a Supabase query builder with .execute()
        max_retries: Maximum number of retry attempts
        base_delay: Initial delay in seconds (doubles each retry)

    Returns:
        The query result on success

    Raises:
        The last exception if all retries fail
    """
    last_exception = None
    for attempt in range(max_retries + 1):
        try:
            return query_func().execute()
        except Exception as e:
            last_exception = e
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                time.sleep(delay)
            else:
                raise last_exception

def fetch_all_rows(query_builder, page_size=1000):
    """
    Paginate through a Supabase query to fetch all rows, bypassing the
    default 1000-row API limit.  Returns the combined list of row dicts.
    Each page is fetched with retry/backoff so a transient blip mid-pagination
    doesn't abort the whole load.
    """
    all_rows = []
    offset = 0
    while True:
        page = execute_with_retry(
            lambda o=offset: query_builder.range(o, o + page_size - 1)
        )
        rows = page.data or []
        all_rows.extend(rows)
        if len(rows) < page_size:
            break
        offset += page_size
    return all_rows


# Arizona keeps Mountain Standard Time all year, so a fixed offset is exact.
ARIZONA = timezone(timedelta(hours=-7))


def format_az(value, fmt='%Y-%m-%d %H:%M'):
    """
    Format a stored timestamp in Arizona time.  A value without an offset is
    read as UTC; blank stays blank and text that is not a timestamp is shown
    as it was stored.
    """
    if not value:
        return ''
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(ARIZONA).strftime(fmt)


# ============================================================================
# Cached loaders for the Database Import Stats section
# ============================================================================
@st.cache_data(ttl=120, show_spinner=False)
def _load_overview_metrics():
    db = get_database()
    if not db:
        return None
    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    teams = db.table('teams').select('id', count='exact', head=True).execute()
    games = db.table('games').select('id', count='exact', head=True).execute()
    new_teams = db.table('teams').select('id', count='exact', head=True).gte('created_at', seven_days_ago).execute()
    new_games = db.table('games').select('id', count='exact', head=True).gte('created_at', seven_days_ago).execute()
    return {
        'total_teams': teams.count or 0,
        'total_games': games.count or 0,
        'new_teams': new_teams.count or 0,
        'new_games': new_games.count or 0,
    }


@st.cache_data(ttl=120, show_spinner=False)
def _load_daily_summary():
    db = get_database()
    if not db:
        return None
    az_midnight = datetime.now(ARIZONA).replace(hour=0, minute=0, second=0, microsecond=0)
    today_start = az_midnight.isoformat()
    yesterday_start = (az_midnight - timedelta(days=1)).isoformat()
    yesterday_end = today_start
    thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()

    today = db.table('games').select('id', count='exact', head=True).gte('created_at', today_start).execute()
    yesterday = db.table('games').select('id', count='exact', head=True).gte('created_at', yesterday_start).lt('created_at', yesterday_end).execute()
    month = db.table('games').select('id', count='exact', head=True).gte('created_at', thirty_days_ago).execute()
    recent_builds = db.table('build_logs').select(
        'records_succeeded, records_processed'
    ).order('started_at', desc=True).limit(10).execute()
    return {
        'today': today.count or 0,
        'yesterday': yesterday.count or 0,
        'month': month.count or 0,
        'recent_builds': recent_builds.data or [],
    }


@st.cache_data(ttl=300, show_spinner=False)
def _load_scrape_eligibility(provider_id):
    db = get_database()
    if not db:
        return {'recent': 0, 'stale': 0, 'never': 0}
    res = execute_with_retry(
        lambda: db.rpc(
            'get_scrape_eligibility_counts',
            {'p_provider_id': provider_id},
        )
    )
    row = (res.data or [{}])[0]
    return {
        'recent': int(row.get('recent_count') or 0),
        'stale': int(row.get('stale_count') or 0),
        'never': int(row.get('never_count') or 0),
    }


@st.cache_data(ttl=300, show_spinner=False)
def _load_providers():
    db = get_database()
    if not db:
        return []
    return (db.table('providers').select('id, name, code').execute().data) or []


@st.cache_data(ttl=300, show_spinner="Loading team status data...")
def _load_rankings_view_status():
    """Paginate rankings_view.status once and return a list of statuses."""
    db = get_database()
    if not db:
        return []
    statuses = []
    page_size = 1000
    offset = 0
    while True:
        res = db.table('rankings_view').select('status').range(offset, offset + page_size - 1).execute()
        rows = res.data or []
        statuses.extend(r.get('status') for r in rows)
        if len(rows) < page_size:
            break
        offset += page_size
    return statuses


@st.cache_data(ttl=180, show_spinner=False)
def _load_state_code_counts():
    """Counts for the Missing State Codes section. One round-trip per bucket
    via head=True; cached so the section doesn't re-fire 5 count queries on
    every rerun."""
    db = get_database()
    if not db:
        return None
    total = execute_with_retry(
        lambda: db.table('teams').select('id', count='exact', head=True)
    )
    no_state = execute_with_retry(
        lambda: db.table('teams').select('id', count='exact', head=True)
        .is_('state', 'null').is_('state_code', 'null')
    )
    has_state_no_code = execute_with_retry(
        lambda: db.table('teams').select('id', count='exact', head=True)
        .not_.is_('state', 'null').is_('state_code', 'null')
    )
    has_code_no_state = execute_with_retry(
        lambda: db.table('teams').select('id', count='exact', head=True)
        .is_('state', 'null').not_.is_('state_code', 'null')
    )
    has_both = execute_with_retry(
        lambda: db.table('teams').select('id', count='exact', head=True)
        .not_.is_('state', 'null').not_.is_('state_code', 'null')
    )
    return {
        'total': total.count or 0,
        'no_state': no_state.count or 0,
        'has_state_no_code': has_state_no_code.count or 0,
        'has_code_no_state': has_code_no_state.count or 0,
        'has_both': has_both.count or 0,
    }


@st.cache_data(ttl=300, show_spinner="Loading status breakdown by age group and state...")
def _load_rankings_view_age_state_status():
    """Paginate rankings_view age/gender/state/status once."""
    db = get_database()
    if not db:
        return []
    rows = []
    page_size = 1000
    offset = 0
    while True:
        res = db.table('rankings_view').select('age, gender, state, status').range(offset, offset + page_size - 1).execute()
        page = res.data or []
        rows.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    return rows


# Sidebar navigation
st.sidebar.title("Navigation")
_nav_options = [
    "📋 Review Queue",
    "🗺️ State Review Queue",
    "👥 Age Groups",
    "📈 Database Import Stats",
    "🆕 New Accounts",
    "🧩 Unknown Opponent Review",
    "🗺️ State Coverage",
    "📍 Missing State Codes",
    "🔀 Team Merge Manager",
    "✏️ Manual Team Edit",
    "🔎 Team Discovery Review",
    "🛡️ Due Diligence Review",
    "🔄 Scrape Queue",
    "🚫 Game Exclusion Manager"
]
section = st.sidebar.radio(
    "Select Section",
    _nav_options,
    index=_nav_options.index("🔀 Team Merge Manager"),
)

# Helper functions for fuzzy matching
def normalize_team_name(name: str) -> str:
    """Normalize team name for comparison"""
    if not name:
        return ''
    import string
    name = name.lower().strip()
    name = name.translate(str.maketrans('', '', string.punctuation))
    return ' '.join(name.split())

def calculate_similarity(str1: str, str2: str) -> float:
    """Calculate string similarity"""
    str1 = normalize_team_name(str1)
    str2 = normalize_team_name(str2)
    if str1 == str2:
        return 1.0
    return SequenceMatcher(None, str1, str2).ratio()

# ============================================================================
# REVIEW QUEUE SECTION
# ============================================================================
if section == "📋 Review Queue":
    st.header("Match Review Queue")
    st.markdown("Teams matched with **0.75 – 0.90 confidence** that need manual review before being linked.")

    db = get_database()

    if not db:
        st.error("Database connection required for Review Queue")
    else:
        # ------------------------------------------------------------------
        # Stats row
        # ------------------------------------------------------------------
        try:
            stats_result = execute_with_retry(
                lambda: db.rpc('get_match_review_stats', {})
            )
            stats_data = stats_result.data or []

            stat_map = {s['status']: s for s in stats_data}
            pending_stats = stat_map.get('pending', {})
            approved_stats = stat_map.get('approved', {})
            rejected_stats = stat_map.get('rejected', {})

            s1, s2, s3, s4 = st.columns(4)
            with s1:
                st.metric("Pending", f"{pending_stats.get('count', 0):,}")
            with s2:
                st.metric("Approved", f"{approved_stats.get('count', 0):,}")
            with s3:
                st.metric("Rejected", f"{rejected_stats.get('count', 0):,}")
            with s4:
                avg_conf = pending_stats.get('avg_confidence')
                st.metric("Avg Confidence (pending)", f"{float(avg_conf):.2f}" if avg_conf else "N/A")
        except Exception as e:
            st.warning(f"Could not load stats: {e}")

        st.divider()

        # ------------------------------------------------------------------
        # Filters
        # ------------------------------------------------------------------
        filter_col1, filter_col2, filter_col3 = st.columns(3)

        with filter_col1:
            rq_status_filter = st.selectbox(
                "Status",
                options=["pending", "approved", "rejected", "all"],
                key="rq_status"
            )
        with filter_col2:
            # Provider filter
            try:
                prov_result = execute_with_retry(
                    lambda: db.table('providers').select('id, name, code')
                )
                rq_providers = prov_result.data or []
            except Exception:
                rq_providers = []
            rq_provider_options = ["All Providers"] + [p['name'] for p in rq_providers]
            rq_provider_filter = st.selectbox("Provider", options=rq_provider_options, key="rq_provider")
        with filter_col3:
            rq_sort = st.selectbox(
                "Sort By",
                options=["Confidence (high first)", "Confidence (low first)", "Newest first", "Oldest first"],
                key="rq_sort"
            )

        # Reviewer email (needed for approve/reject)
        rq_reviewer_email = st.text_input("Your Email (required for approve / reject)", key="rq_reviewer_email")

        # ------------------------------------------------------------------
        # Build & execute query
        # ------------------------------------------------------------------
        try:
            rq_query = db.table('team_match_review_queue').select('*')

            if rq_status_filter != "all":
                rq_query = rq_query.eq('status', rq_status_filter)

            if rq_provider_filter != "All Providers":
                # provider_id in the queue is stored as the provider CODE string
                rq_prov_code = next((p['code'] for p in rq_providers if p['name'] == rq_provider_filter), None)
                if rq_prov_code:
                    rq_query = rq_query.eq('provider_id', rq_prov_code)

            # Sort
            if rq_sort == "Confidence (high first)":
                rq_query = rq_query.order('confidence_score', desc=True)
            elif rq_sort == "Confidence (low first)":
                rq_query = rq_query.order('confidence_score', desc=False)
            elif rq_sort == "Newest first":
                rq_query = rq_query.order('created_at', desc=True)
            else:
                rq_query = rq_query.order('created_at', desc=False)

            rq_items = fetch_all_rows(rq_query)

            # Batch-fetch suggested master team details
            rq_master_ids = list({
                item['suggested_master_team_id']
                for item in rq_items
                if item.get('suggested_master_team_id')
            })
            rq_teams_map = {}
            if rq_master_ids:
                for i in range(0, len(rq_master_ids), 50):
                    batch = rq_master_ids[i:i+50]
                    t_result = execute_with_retry(
                        lambda b=batch: db.table('teams')
                            .select('team_id_master, team_name, club_name, age_group, gender, state_code')
                            .in_('team_id_master', b)
                    )
                    for t in (t_result.data or []):
                        rq_teams_map[t['team_id_master']] = t

            # Attach suggested team info to each item
            for item in rq_items:
                item['suggested_team'] = rq_teams_map.get(item.get('suggested_master_team_id'), {})

            st.info(f"Showing **{len(rq_items)}** review queue entries")

            # ------------------------------------------------------------------
            # Render entries
            # ------------------------------------------------------------------
            if not rq_items:
                st.success("No entries match your filters.")
            else:
                for idx, item in enumerate(rq_items):
                    conf = float(item.get('confidence_score', 0))
                    status = item.get('status', 'pending')
                    suggested = item.get('suggested_team') or {}

                    # Status icon
                    status_icon = {"pending": "🟡", "approved": "🟢", "rejected": "🔴"}.get(status, "⚪")

                    label = (
                        f"{status_icon} {item.get('provider_team_name', '?')}  "
                        f"→  {suggested.get('team_name', 'Unknown master')}  "
                        f"({conf:.0%})"
                    )

                    with st.expander(label, expanded=False):
                        detail_col1, detail_col2 = st.columns(2)

                        with detail_col1:
                            st.markdown("**Provider Team**")
                            st.text(f"Name:     {item.get('provider_team_name', '?')}")
                            st.text(f"Provider: {item.get('provider_id', '?')}")
                            st.text(f"Prov ID:  {item.get('provider_team_id', '?')}")

                        with detail_col2:
                            st.markdown("**Suggested Master Team**")
                            st.text(f"Name:   {suggested.get('team_name', '?')}")
                            st.text(f"Club:   {suggested.get('club_name', 'N/A')}")
                            st.text(f"Age:    {suggested.get('age_group', '?')}  |  Gender: {suggested.get('gender', '?')}")
                            st.text(f"State:  {suggested.get('state_code', '?')}")
                            st.caption(f"Master ID: `{item.get('suggested_master_team_id', '?')}`")

                        st.text(f"Confidence: {conf:.2f}  |  Status: {status}  |  Created: {format_az(item.get('created_at')) or '?'}")

                        # Show match_details JSON if present
                        if item.get('match_details'):
                            with st.popover("Match Details JSON"):
                                st.json(item['match_details'])

                        # Action buttons (only for pending)
                        if status == 'pending':
                            btn_col1, btn_col2, btn_col3 = st.columns([1, 1, 3])
                            with btn_col1:
                                if st.button("Approve", key=f"rq_approve_{item['id']}_{idx}",
                                             type="primary", disabled=not rq_reviewer_email):
                                    try:
                                        execute_with_retry(
                                            lambda rid=item['id']: db.rpc('approve_team_match', {
                                                'review_id': rid,
                                                'approver': rq_reviewer_email
                                            })
                                        )
                                        st.success(f"Approved #{item['id']}")
                                        st.rerun()
                                    except Exception as exc:
                                        st.error(f"Approve failed: {exc}")
                            with btn_col2:
                                if st.button("Reject", key=f"rq_reject_{item['id']}_{idx}",
                                             disabled=not rq_reviewer_email):
                                    try:
                                        execute_with_retry(
                                            lambda rid=item['id']: db.rpc('reject_team_match', {
                                                'review_id': rid,
                                                'reviewer': rq_reviewer_email
                                            })
                                        )
                                        st.warning(f"Rejected #{item['id']}")
                                        st.rerun()
                                    except Exception as exc:
                                        st.error(f"Reject failed: {exc}")
                        elif status in ('approved', 'rejected'):
                            st.caption(f"Reviewed by **{item.get('reviewed_by', '?')}** at {format_az(item.get('reviewed_at')) or '?'}")

        except Exception as e:
            st.error(f"Error loading review queue: {e}")
            import traceback
            st.code(traceback.format_exc())

# ============================================================================
# STATE REVIEW QUEUE SECTION
# ============================================================================
elif section == "🗺️ State Review Queue":
    st.header("State Review Queue")
    db = get_database()

    st.markdown(
        "State changes `scripts/assign_team_states.py` would not make on its own authority: "
        "a club that needs curating, a name and a club that disagree, or a tier that may fill "
        "but never correct. Approving one writes it and mirrors it to the state board; "
        "rejecting one stops it being raised again while the same state is proposed."
    )

    srq_col1, srq_col2, srq_col3 = st.columns(3)
    with srq_col1:
        srq_status = st.selectbox(
            "Status", options=["pending", "approved", "rejected", "all"], key="srq_status"
        )
    with srq_col2:
        srq_tier = st.selectbox(
            "Tier", options=["All", "A", "B", "C", "D", "E", "R9"], key="srq_tier"
        )
    with srq_col3:
        srq_sort = st.selectbox(
            "Sort By",
            options=["Newest first", "Oldest first", "Confidence (high first)"],
            key="srq_sort",
        )

    srq_reviewer = st.text_input("Your Email (required for approve / reject)", key="srq_reviewer")

    if not db:
        st.error("Database connection required for State Review Queue")
        st.stop()

    try:
        srq_query = db.table('team_state_review_queue').select('*')
        if srq_status != "all":
            srq_query = srq_query.eq('status', srq_status)
        if srq_tier != "All":
            srq_query = srq_query.eq('tier', srq_tier)
        if srq_sort == "Confidence (high first)":
            srq_query = srq_query.order('confidence', desc=True)
        else:
            srq_query = srq_query.order('created_at', desc=(srq_sort == "Newest first"))

        srq_items = fetch_all_rows(srq_query)

        srq_team_ids = list({item['team_id_master'] for item in srq_items if item.get('team_id_master')})
        srq_teams = {}
        for i in range(0, len(srq_team_ids), 50):
            batch = srq_team_ids[i:i+50]
            t_result = execute_with_retry(
                lambda b=batch: db.table('teams')
                    .select('team_id_master, team_name, club_name, age_group, gender, state_code')
                    .in_('team_id_master', b)
            )
            for t in (t_result.data or []):
                srq_teams[t['team_id_master']] = t

        st.caption(f"{len(srq_items):,} rows")

        for idx, item in enumerate(srq_items[:200]):
            team = srq_teams.get(item.get('team_id_master'), {})
            status = item.get('status', 'pending')
            header = (
                f"#{item['id']}  {team.get('team_name', item.get('team_id_master', '?'))}  "
                f"— {item.get('current_state_code') or 'no state'} → {item.get('proposed_state_code')}"
            )
            with st.expander(header, expanded=False):
                st.text(f"Club:   {team.get('club_name', 'N/A')}")
                st.text(f"Age:    {team.get('age_group', '?')}  |  Gender: {team.get('gender', '?')}")
                st.text(f"State now: {team.get('state_code') or 'none'}")
                st.text(
                    f"Tier: {item.get('tier')}  |  Confidence: {item.get('confidence')}  |  "
                    f"Status: {status}  |  Created: {format_az(item.get('created_at')) or '?'}"
                )
                st.text(f"Why: {item.get('reason', '')}")
                st.caption(f"Team ID: `{item.get('team_id_master', '?')}`")

                # The queue stores the state the team had when the decision was filed.
                # If it has moved since, approving would overwrite a newer value, and the
                # RPC refuses -- so say so here rather than letting the button fail.
                stale = (
                    team
                    and (team.get('state_code') or None) != (item.get('current_state_code') or None)
                )
                if stale and status == 'pending':
                    st.warning(
                        f"Filed against state {item.get('current_state_code') or 'none'}, but the team "
                        f"is {team.get('state_code') or 'none'} now. Re-run the sweep instead of approving this."
                    )

                if status == 'pending':
                    srq_b1, srq_b2, _ = st.columns([1, 1, 3])
                    with srq_b1:
                        if st.button(
                            "Approve", key=f"srq_approve_{item['id']}_{idx}",
                            type="primary", disabled=not srq_reviewer or stale
                        ):
                            try:
                                execute_with_retry(
                                    lambda rid=item['id']: db.rpc('approve_team_state', {
                                        'p_review_id': rid,
                                        'p_approver': srq_reviewer
                                    })
                                )
                                st.success(f"Approved #{item['id']}")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Approve failed: {exc}")
                    with srq_b2:
                        if st.button(
                            "Reject", key=f"srq_reject_{item['id']}_{idx}", disabled=not srq_reviewer
                        ):
                            try:
                                execute_with_retry(
                                    lambda rid=item['id']: db.rpc('reject_team_state', {
                                        'p_review_id': rid,
                                        'p_reviewer': srq_reviewer
                                    })
                                )
                                st.warning(f"Rejected #{item['id']}")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Reject failed: {exc}")
                else:
                    st.caption(
                        f"Reviewed by **{item.get('reviewed_by', '?')}** at {format_az(item.get('reviewed_at')) or '?'}"
                    )

        if len(srq_items) > 200:
            st.caption(f"Showing the first 200 of {len(srq_items):,}. Narrow with the filters above.")

    except Exception as e:
        st.error(f"Error loading state review queue: {e}")
        import traceback
        st.code(traceback.format_exc())

# ============================================================================
# UNKNOWN OPPONENT REVIEW SECTION
# ============================================================================
elif section == "🧩 Unknown Opponent Review":
    st.header("Unknown Opponent Review")
    st.markdown(
        "Games where one side is mapped but the opponent is not. "
        "Find the **known team** on the frontend, check its game history, and link the unknown opponent there."
    )

    db = get_database()
    if not db:
        st.error("Database connection required.")
        st.stop()

    # ------------------------------------------------------------------
    # Fetch games with one side NULL
    # ------------------------------------------------------------------
    @st.cache_data(ttl=120, show_spinner="Loading unknown opponent games...")
    def load_unknown_opponent_games():
        page_size = 1000
        offset = 0
        all_games = []
        select_cols = (
            "id,provider_id,game_date,competition,"
            "home_provider_id,away_provider_id,"
            "home_team_master_id,away_team_master_id"
        )

        while True:
            q = db.table("games").select(select_cols).eq("is_excluded", False).or_(
                "home_team_master_id.is.null,away_team_master_id.is.null"
            ).not_.is_("home_provider_id", "null").not_.is_("away_provider_id", "null")
            batch = (execute_with_retry(
                lambda o=offset: q.range(o, o + page_size - 1)
            ).data) or []
            if not batch:
                break
            all_games.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size

        # Filter to games where exactly one side is mapped
        partial = [
            g for g in all_games
            if (g.get("home_team_master_id") is None) != (g.get("away_team_master_id") is None)
        ]

        # Collect known master IDs to look up team names
        known_ids = set()
        for g in partial:
            mid = g.get("home_team_master_id") or g.get("away_team_master_id")
            if mid:
                known_ids.add(mid)

        # Batch-fetch team details
        team_lookup = {}
        known_list = list(known_ids)
        for i in range(0, len(known_list), 500):
            batch_ids = known_list[i:i + 500]
            try:
                res = db.table("teams").select(
                    "team_id_master,team_name,club_name,age_group,gender"
                ).in_("team_id_master", batch_ids).execute()
                for t in (res.data or []):
                    team_lookup[t["team_id_master"]] = t
            except Exception:
                pass

        # Build display rows
        rows = []
        for g in partial:
            home_master = g.get("home_team_master_id")
            away_master = g.get("away_team_master_id")
            if home_master and not away_master:
                known_id = home_master
                unknown_provider_id = g.get("away_provider_id", "")
                unknown_side = "Away"
            else:
                known_id = away_master
                unknown_provider_id = g.get("home_provider_id", "")
                unknown_side = "Home"

            t = team_lookup.get(known_id, {})
            rows.append({
                "Game Date": g.get("game_date", ""),
                "Known Team": t.get("team_name", "???"),
                "Club": t.get("club_name", ""),
                "Age": t.get("age_group", ""),
                "Gender": t.get("gender", ""),
                "Unknown Side": unknown_side,
                "Unknown Provider ID": str(unknown_provider_id),
                "Provider": g.get("provider_id", ""),
                "Competition": g.get("competition", ""),
            })

        rows.sort(key=lambda r: r["Game Date"], reverse=True)
        return rows

    unknown_games = load_unknown_opponent_games()

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------
    m1, m2 = st.columns(2)
    m1.metric("Unknown Opponent Games", f"{len(unknown_games):,}")
    unique_unknown = len(set(
        (r["Provider"], r["Unknown Provider ID"]) for r in unknown_games
    ))
    m2.metric("Unique Unknown Team IDs", f"{unique_unknown:,}")

    # ------------------------------------------------------------------
    # Filter
    # ------------------------------------------------------------------
    uo_search = st.text_input(
        "Filter by known team name, club, or unknown provider ID",
        key="uo_search",
    )
    if uo_search.strip():
        term = uo_search.strip().lower()
        unknown_games = [
            r for r in unknown_games
            if term in r["Known Team"].lower()
            or term in r["Club"].lower()
            or term in r["Unknown Provider ID"].lower()
        ]

    # ------------------------------------------------------------------
    # Table
    # ------------------------------------------------------------------
    if not unknown_games:
        st.info("No unknown opponent games found.")
    else:
        st.dataframe(
            pd.DataFrame(unknown_games),
            use_container_width=True,
            hide_index=True,
        )

# ============================================================================
# AGE GROUPS SECTION
# ============================================================================
elif section == "👥 Age Groups":
    st.header("Age Groups Configuration")
    st.markdown("Birth years and anchor scores for cross-age normalization")

    # Age groups table
    age_df = pd.DataFrame([
        {
            "Age Group": age.upper(),
            "Birth Year": data['birth_year'],
            "Anchor Score": data['anchor_score']
        }
        for age, data in AGE_GROUPS.items()
    ])

    col1, col2 = st.columns([2, 3])

    with col1:
        st.dataframe(age_df, use_container_width=True, hide_index=True)

    with col2:
        st.subheader("Anchor Score Progression")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(8, 5))
        ax.plot(
            [data['birth_year'] for data in AGE_GROUPS.values()],
            [data['anchor_score'] for data in AGE_GROUPS.values()],
            marker='o',
            linewidth=2,
            markersize=8,
            color='#1f77b4'
        )
        ax.set_xlabel('Birth Year', fontsize=12)
        ax.set_ylabel('Anchor Score', fontsize=12)
        ax.set_title('Cross-Age Normalization Curve', fontsize=14, fontweight='bold')
        ax.grid(True, alpha=0.3)
        ax.invert_xaxis()  # Older birth years on the right

        st.pyplot(fig)

    st.divider()

    st.info("""
    **How Anchor Scores Work:**

    Anchor scores normalize team strengths across different age groups, allowing fair comparisons.

    - **U10 (0.40)**: Youngest age group, lowest anchor
    - **U18 (1.00)**: Oldest age group, highest anchor (reference)
    - Teams are scaled relative to these anchors using percentile matching
    - Higher anchor = higher expected team strength for that age
    """)

# ============================================================================
# DATABASE IMPORT STATS SECTION
# ============================================================================
elif section == "📈 Database Import Stats":
    st.header("Database Import Statistics")
    st.markdown("Track recent imports and database activity")

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        # Overview metrics
        st.subheader("Overview")

        col1, col2, col3, col4 = st.columns(4)

        try:
            metrics = _load_overview_metrics() or {}
            with col1:
                st.metric("Total Teams", f"{metrics.get('total_teams', 0):,}")
            with col2:
                st.metric("Total Games", f"{metrics.get('total_games', 0):,}")
            with col3:
                st.metric("New Teams (7d)", f"{metrics.get('new_teams', 0):,}")
            with col4:
                st.metric("New Games (7d)", f"{metrics.get('new_games', 0):,}")
        except Exception as e:
            st.error(f"Error loading overview metrics: {e}")

        # Daily import metrics (Today and Yesterday)
        st.divider()
        st.subheader("Daily Import Summary")

        col1, col2, col3, col4 = st.columns(4)

        try:
            daily = _load_daily_summary() or {}
            today_games = daily.get('today', 0)
            yesterday_games = daily.get('yesterday', 0)
            month_games = daily.get('month', 0)
            daily_avg = month_games / 30 if month_games > 0 else 0
            delta_vs_yesterday = today_games - yesterday_games if yesterday_games > 0 else None

            with col1:
                st.metric("Today's Imports", f"{today_games:,}",
                         delta=f"{delta_vs_yesterday:+,}" if delta_vs_yesterday is not None else None,
                         help="Games imported since midnight Arizona time (vs yesterday)")
            with col2:
                st.metric("Yesterday's Imports", f"{yesterday_games:,}")
            with col3:
                st.metric("Daily Average (30d)", f"{daily_avg:,.0f}")
            with col4:
                recent_builds = daily.get('recent_builds') or []
                if recent_builds:
                    total_processed = sum(b.get('records_processed', 0) or 0 for b in recent_builds)
                    total_succeeded = sum(b.get('records_succeeded', 0) or 0 for b in recent_builds)
                    success_rate = (total_succeeded / total_processed * 100) if total_processed > 0 else 100
                    st.metric("Success Rate (Recent)", f"{success_rate:.1f}%")
                else:
                    st.metric("Success Rate (Recent)", "N/A")

        except Exception as e:
            st.error(f"Error loading daily metrics: {e}")

        st.divider()

        # Team Scraping Status
        st.subheader("Team Scraping Status")
        st.caption(
            "Counts below include only **scrape-eligible** teams (U10-U19, excluding "
            "placeholder-named rows). Matches the exact filters applied by the scrape workflow, so the "
            "\"needs scraping\" totals reflect what the workflow will actually pick up."
        )

        try:
            providers_list = _load_providers()

            # Build provider filter options: "All Providers" + each provider
            provider_filter_options = ["All Providers"] + [p['name'] for p in providers_list]
            selected_provider = st.selectbox(
                "Filter by Provider",
                options=provider_filter_options,
                key="scrape_status_provider"
            )

            # Resolve selected provider's UUID (None = all providers)
            selected_provider_id = None
            if selected_provider != "All Providers":
                selected_provider_id = next(
                    (p['id'] for p in providers_list if p['name'] == selected_provider),
                    None,
                )

            counts = _load_scrape_eligibility(selected_provider_id)
            recent_count = counts['recent']
            stale_count = counts['stale']
            never_count = counts['never']

            # Total teams for percentage calculation
            total_teams = recent_count + stale_count + never_count

            provider_label = selected_provider if selected_provider != "All Providers" else "all providers"

            col1, col2, col3, col4 = st.columns(4)

            with col1:
                pct = (recent_count / total_teams * 100) if total_teams > 0 else 0
                st.metric("Recently Scraped (<7d)", f"{recent_count:,}",
                         help=f"{pct:.1f}% of {provider_label} teams")
            with col2:
                pct = (stale_count / total_teams * 100) if total_teams > 0 else 0
                st.metric("Stale (>7d)", f"{stale_count:,}",
                         help=f"{pct:.1f}% of {provider_label} teams - need re-scraping")
            with col3:
                pct = (never_count / total_teams * 100) if total_teams > 0 else 0
                st.metric("Never Scraped", f"{never_count:,}",
                         help=f"{pct:.1f}% of {provider_label} teams")
            with col4:
                up_to_date_pct = (recent_count / total_teams * 100) if total_teams > 0 else 0
                st.metric("Coverage", f"{up_to_date_pct:.1f}%",
                         help=f"Percentage of {provider_label} teams scraped within 7 days")

            # Per-provider summary table (always shown below the metrics).
            # Same eligibility RPC, once per provider.
            if selected_provider == "All Providers" and len(providers_list) > 1:
                with st.expander("Per-Provider Breakdown", expanded=True):
                    provider_rows = []
                    for prov in providers_list:
                        try:
                            p_counts = _load_scrape_eligibility(prov['id'])
                            p_recent_ct = p_counts['recent']
                            p_stale_ct = p_counts['stale']
                            p_never_ct = p_counts['never']
                            p_total = p_recent_ct + p_stale_ct + p_never_ct
                            p_coverage = (p_recent_ct / p_total * 100) if p_total > 0 else 0
                            provider_rows.append({
                                'Provider': prov['name'],
                                'Recent (<7d)': p_recent_ct,
                                'Stale (>7d)': p_stale_ct,
                                'Never Scraped': p_never_ct,
                                'Total': p_total,
                                'Coverage': f"{p_coverage:.1f}%",
                            })
                        except Exception as prov_err:
                            provider_rows.append({
                                'Provider': prov['name'],
                                'Recent (<7d)': '?',
                                'Stale (>7d)': '?',
                                'Never Scraped': '?',
                                'Total': '?',
                                'Coverage': f"Error: {prov_err}",
                            })
                    if provider_rows:
                        st.dataframe(pd.DataFrame(provider_rows), use_container_width=True, hide_index=True)

            # Show list of stale teams in expander. Applies the same eligibility
            # filters as the counts above so operators don't see U8/U9 or
            # placeholder teams in a list claiming "teams needing scraping."
            if stale_count > 0 or never_count > 0:
                with st.expander(f"View Teams Needing Scraping ({stale_count + never_count:,} teams)"):
                    excluded_birth_years = scrape_excluded_birth_years()
                    # Case variants on age_group cover stored 'u8' vs 'U8'.
                    excluded_age_groups = ['U8', 'U-8', 'U9', 'U-9', 'u8', 'u-8', 'u9', 'u-9']

                    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()

                    stale_query = db.table('teams').select(
                        'team_name, age_group, gender, state_code, last_scraped_at, birth_year, provider_team_id'
                    ).or_(
                        f'last_scraped_at.lt.{seven_days_ago},last_scraped_at.is.null'
                    ).not_.in_(
                        'age_group', excluded_age_groups
                    ).not_.in_(
                        'birth_year', excluded_birth_years
                    )
                    if selected_provider_id:
                        stale_query = stale_query.eq('provider_id', selected_provider_id)
                    # Over-fetch a bit so we can drop placeholder-named
                    # rows in Python (the PostgREST client can't express the
                    # legacy form's cross-column predicate).
                    stale_teams = stale_query.order('last_scraped_at', desc=False, nullsfirst=True).limit(200).execute()

                    display_rows = [
                        t for t in (stale_teams.data or [])
                        if not is_placeholder_team_name(t.get('team_name'), str(t.get('provider_team_id') or ''))
                    ][:100]

                    if display_rows:
                        df = pd.DataFrame(display_rows)[
                            ['team_name', 'age_group', 'gender', 'state_code', 'last_scraped_at']
                        ]
                        df['last_scraped_at'] = df['last_scraped_at'].apply(
                            lambda x: format_az(x, '%Y-%m-%d') if x else 'Never'
                        )
                        df.columns = ['Team Name', 'Age Group', 'Gender', 'State', 'Last Scraped']
                        st.dataframe(df, use_container_width=True, hide_index=True)
                        if len(display_rows) == 100:
                            st.caption("Showing first 100 eligible teams. More may need scraping.")

        except Exception as e:
            st.error(f"Error loading scraping status: {e}")

        st.divider()

        # Validation errors summary
        st.subheader("Validation Errors (Last 30 Days)")

        try:
            thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()

            errors_result = db.table('validation_errors').select(
                'error_type, record_type, created_at'
            ).gte('created_at', thirty_days_ago).execute()

            if errors_result.data:
                df = pd.DataFrame(errors_result.data)

                # Total error count
                total_errors = len(df)

                # Group by error type
                error_summary = df.groupby(['record_type', 'error_type']).size().reset_index(name='count')
                error_summary = error_summary.sort_values('count', ascending=False)

                # Show summary metrics
                col1, col2, col3 = st.columns(3)
                with col1:
                    st.metric("Total Errors", f"{total_errors:,}")
                with col2:
                    unique_types = len(error_summary)
                    st.metric("Error Types", f"{unique_types}")
                with col3:
                    # Most common error
                    if len(error_summary) > 0:
                        top_error = error_summary.iloc[0]
                        st.metric("Most Common", f"{top_error['error_type'][:20]}...",
                                 help=f"{top_error['count']} occurrences")
                    else:
                        st.metric("Most Common", "N/A")

                # Rename columns for display
                error_summary.columns = ['Record Type', 'Error Type', 'Count']
                st.dataframe(error_summary, use_container_width=True, hide_index=True)

                # Show recent errors in expander
                with st.expander("View Recent Errors"):
                    recent_errors = db.table('validation_errors').select(
                        'created_at, record_type, error_type, error_message'
                    ).gte('created_at', thirty_days_ago).order('created_at', desc=True).limit(10).execute()

                    if recent_errors.data:
                        recent_df = pd.DataFrame(recent_errors.data)
                        recent_df['created_at'] = recent_df['created_at'].apply(format_az)
                        recent_df.columns = ['Time', 'Record Type', 'Error Type', 'Message']
                        st.dataframe(recent_df, use_container_width=True, hide_index=True)
            else:
                st.success("No validation errors in the last 30 days!")

        except Exception as e:
            st.error(f"Error loading validation errors: {e}")

        st.divider()

        # Team Status Distribution
        st.subheader("Team Status Distribution")
        st.markdown("Breakdown of teams by ranking status (Active, Inactive, Not Enough Ranked Games)")

        try:
            all_statuses = _load_rankings_view_status()

            if all_statuses:
                # Count statuses
                from collections import Counter
                status_counts = Counter(all_statuses)
                total_teams = len(all_statuses)

                # Display metrics
                col1, col2, col3, col4 = st.columns(4)

                active_count = status_counts.get('Active', 0)
                inactive_count = status_counts.get('Inactive', 0)
                not_enough_count = status_counts.get('Not Enough Ranked Games', 0)
                other_count = total_teams - active_count - inactive_count - not_enough_count

                with col1:
                    active_pct = (active_count / total_teams * 100) if total_teams > 0 else 0
                    st.metric(
                        "Active Teams",
                        f"{active_count:,}",
                        help=f"{active_pct:.1f}% of all teams"
                    )
                    st.caption("Teams with enough ranked games")

                with col2:
                    not_enough_pct = (not_enough_count / total_teams * 100) if total_teams > 0 else 0
                    st.metric(
                        "Not Enough Ranked Games",
                        f"{not_enough_count:,}",
                        help=f"{not_enough_pct:.1f}% of all teams"
                    )
                    st.caption("Teams with <10 ranked games")

                with col3:
                    inactive_pct = (inactive_count / total_teams * 100) if total_teams > 0 else 0
                    st.metric(
                        "Inactive Teams",
                        f"{inactive_count:,}",
                        help=f"{inactive_pct:.1f}% of all teams"
                    )
                    st.caption("No games in last 155 days")

                with col4:
                    st.metric(
                        "Total Teams",
                        f"{total_teams:,}"
                    )
                    st.caption("All teams in rankings")

                # Display as table
                st.divider()
                status_df = pd.DataFrame([
                    {
                        'Status': 'Active',
                        'Count': active_count,
                        'Percentage': f"{(active_count / total_teams * 100):.1f}%"
                    },
                    {
                        'Status': 'Not Enough Ranked Games',
                        'Count': not_enough_count,
                        'Percentage': f"{(not_enough_count / total_teams * 100):.1f}%"
                    },
                    {
                        'Status': 'Inactive',
                        'Count': inactive_count,
                        'Percentage': f"{(inactive_count / total_teams * 100):.1f}%"
                    }
                ])

                if other_count > 0:
                    status_df = pd.concat([status_df, pd.DataFrame([{
                        'Status': 'Other/Unknown',
                        'Count': other_count,
                        'Percentage': f"{(other_count / total_teams * 100):.1f}%"
                    }])], ignore_index=True)

                st.dataframe(status_df, use_container_width=True, hide_index=True)

                # Status breakdown by age group and state
                st.divider()
                st.subheader("Status Breakdown by Age Group and State")

                rows = _load_rankings_view_age_state_status()
                age_state_status_data = [
                    {
                        'age': r.get('age'),
                        'gender': r.get('gender'),
                        'state': r.get('state') or 'Unknown',
                        'status': r.get('status'),
                    }
                    for r in rows
                ]

                if age_state_status_data:
                    age_state_status_df = pd.DataFrame(age_state_status_data)

                    # Create pivot table: Age Group x State x Status
                    pivot_3d = pd.crosstab(
                        [age_state_status_df['age'], age_state_status_df['state']],
                        age_state_status_df['status'],
                        margins=True,
                        margins_name='Total'
                    )

                    # Reorder status columns
                    col_order = ['Active', 'Not Enough Ranked Games', 'Inactive', 'Total']
                    available_cols = [c for c in col_order if c in pivot_3d.columns]
                    other_cols = [c for c in pivot_3d.columns if c not in col_order]
                    pivot_3d = pivot_3d[available_cols + other_cols]

                    # Reset index to make age and state regular columns
                    pivot_3d = pivot_3d.reset_index()
                    pivot_3d.columns.name = None

                    # Rename columns for display
                    pivot_3d = pivot_3d.rename(columns={'age': 'Age', 'state': 'State'})

                    # Filter out the Total row for the main display (we'll show it separately)
                    pivot_display = pivot_3d[pivot_3d['Age'] != 'Total'].copy()
                    total_row = pivot_3d[pivot_3d['Age'] == 'Total'].copy()

                    # Sort by Age, then by State
                    pivot_display['Age'] = pd.to_numeric(pivot_display['Age'], errors='coerce')
                    pivot_display = pivot_display.sort_values(['Age', 'State'])
                    pivot_display['Age'] = pivot_display['Age'].apply(lambda x: f'U{int(x)}' if pd.notna(x) else 'Unknown')

                    # Display the breakdown
                    st.dataframe(
                        pivot_display.style.background_gradient(
                            cmap='YlOrRd',
                            subset=[c for c in pivot_display.columns if c not in ['Age', 'State']]
                        ),
                        use_container_width=True,
                        hide_index=True
                    )

                    # Show totals row
                    if len(total_row) > 0:
                        st.markdown("**Totals:**")
                        st.dataframe(total_row, use_container_width=True, hide_index=True)

                    # Also show summary by age group only (simpler view)
                    with st.expander("View Simplified Breakdown by Age Group Only"):
                        age_only_df = age_state_status_df.groupby(['age', 'status']).size().reset_index(name='count')
                        age_only_pivot = age_only_df.pivot(index='age', columns='status', values='count').fillna(0)
                        age_only_pivot = age_only_pivot.astype(int)

                        # Add totals
                        age_only_pivot['Total'] = age_only_pivot.sum(axis=1)
                        age_only_pivot.loc['Total'] = age_only_pivot.sum(axis=0)

                        # Reorder columns
                        col_order = ['Active', 'Not Enough Ranked Games', 'Inactive', 'Total']
                        available_cols = [c for c in col_order if c in age_only_pivot.columns]
                        other_cols = [c for c in age_only_pivot.columns if c not in col_order]
                        age_only_pivot = age_only_pivot[available_cols + other_cols]

                        # Format age labels
                        age_only_pivot.index = age_only_pivot.index.map(lambda x: f'U{int(x)}' if isinstance(x, (int, float)) and pd.notna(x) else str(x))

                        st.dataframe(
                            age_only_pivot.style.background_gradient(cmap='YlOrRd', subset=age_only_pivot.columns[:-1]),
                            use_container_width=True
                        )
            else:
                st.warning("No team status data found. Rankings may not have been calculated yet.")

        except Exception as e:
            st.error(f"Error loading team status distribution: {e}")
            import traceback
            with st.expander("View Error Details"):
                st.code(traceback.format_exc())

# ============================================================================
# NEW ACCOUNTS SECTION
# ============================================================================
elif section == "🆕 New Accounts":
    st.header("New Accounts")
    st.markdown("Monitor user signup velocity, plan distribution, and newsletter growth.")

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        accounts_df = pd.DataFrame()
        newsletter_df = pd.DataFrame()
        newsletter_available = True
        newsletter_error = None

        # -----------------------------
        # Load accounts (user_profiles + auth.users fallback)
        # -----------------------------
        try:
            account_rows = fetch_all_rows(
                db.table('user_profiles')
                .select('id, email, plan, subscription_status, subscription_period_end, stripe_customer_id, cancel_at_period_end, created_at, updated_at')
                .order('created_at', desc=True)
            )
            accounts_df = pd.DataFrame(account_rows)

            # Also check auth.users for accounts missing from user_profiles
            # (e.g. trigger failure, manual deletes). Service role can read auth schema.
            try:
                auth_users = db.auth.admin.list_users()
                auth_ids = {str(u.id) for u in auth_users}
                profile_ids = set(accounts_df['id'].astype(str)) if not accounts_df.empty else set()
                orphan_ids = auth_ids - profile_ids
                if orphan_ids:
                    orphan_rows = []
                    for u in auth_users:
                        if str(u.id) in orphan_ids:
                            orphan_rows.append({
                                'id': str(u.id),
                                'email': u.email or '',
                                'plan': 'free',
                                'subscription_status': '',
                                'subscription_period_end': None,
                                'stripe_customer_id': '',
                                'created_at': u.created_at if hasattr(u, 'created_at') else None,
                                'updated_at': None,
                            })
                    if orphan_rows:
                        accounts_df = pd.concat([accounts_df, pd.DataFrame(orphan_rows)], ignore_index=True)
                        st.info(f"Found {len(orphan_rows)} auth user(s) missing from user_profiles (shown as 'free (no profile)').")
            except Exception:
                pass  # auth.admin may not be available in all environments
        except Exception as e:
            st.error(f"Error loading user profiles: {e}")

        # -------------------------------------
        # Load newsletter_subscribers (optional)
        # -------------------------------------
        try:
            newsletter_rows = fetch_all_rows(
                db.table('newsletter_subscribers')
                .select('id, email, source, subscribed_at, created_at')
                .order('subscribed_at', desc=True)
            )
            newsletter_df = pd.DataFrame(newsletter_rows)
        except Exception as e:
            newsletter_available = False
            newsletter_error = e

        now_utc = pd.Timestamp.utcnow()

        # Normalize account fields
        if not accounts_df.empty:
            accounts_df['email'] = accounts_df.get('email', '').fillna('')
            accounts_df['plan'] = accounts_df.get('plan', 'free').fillna('free').astype(str).str.lower()
            accounts_df['subscription_status'] = accounts_df.get('subscription_status', '').fillna('').astype(str).str.lower()
            accounts_df['subscription_period_end'] = pd.to_datetime(accounts_df.get('subscription_period_end'), errors='coerce', utc=True).dt.tz_convert(ARIZONA)
            accounts_df['stripe_customer_id'] = accounts_df.get('stripe_customer_id', '').fillna('')
            accounts_df['cancel_at_period_end'] = accounts_df.get('cancel_at_period_end', False).fillna(False).astype(bool)
            accounts_df['created_at_ts'] = pd.to_datetime(accounts_df.get('created_at'), errors='coerce', utc=True).dt.tz_convert(ARIZONA)
            accounts_df['updated_at_ts'] = pd.to_datetime(accounts_df.get('updated_at'), errors='coerce', utc=True).dt.tz_convert(ARIZONA)

            # Build display_plan: paid vs free vs trial
            def _display_plan(row):
                p = row['plan']
                ss = row['subscription_status']
                has_stripe = bool(row.get('stripe_customer_id'))
                canceling = bool(row.get('cancel_at_period_end'))
                if p == 'admin':
                    return 'admin'
                if p == 'premium':
                    if ss == 'trialing':
                        return 'trial'
                    if canceling:
                        return 'paid (canceling)'
                    if ss == 'past_due':
                        return 'paid (past due)'
                    return 'paid'
                if ss == 'trialing':
                    return 'trial'
                if ss in ('canceled', 'incomplete_expired'):
                    return 'free (churned)'
                # Has Stripe customer but no subscription data = webhook gap
                if has_stripe and not ss:
                    return 'pending (webhook gap)'
                # Orphan auth user with no user_profiles row
                if not row.get('updated_at') and not has_stripe:
                    return 'free (no profile)'
                return 'free'

            accounts_df['display_plan'] = accounts_df.apply(_display_plan, axis=1)

            # Reconcile with Stripe: resolve "pending (webhook gap)" into real status
            stripe_key = os.getenv('STRIPE_SECRET_KEY', '').strip()
            webhook_gap_mask = accounts_df['display_plan'] == 'pending (webhook gap)'
            if _HAVE_STRIPE and stripe_key and webhook_gap_mask.any():
                _stripe_mod.api_key = stripe_key
                for idx in accounts_df[webhook_gap_mask].index:
                    cust_id = accounts_df.at[idx, 'stripe_customer_id']
                    try:
                        subs = _stripe_mod.Subscription.list(customer=cust_id, limit=1)
                        if subs.data:
                            sub = subs.data[0]
                            status = sub.status  # active, trialing, canceled, past_due, etc.
                            if status == 'trialing':
                                accounts_df.at[idx, 'display_plan'] = 'trial'
                            elif status == 'active':
                                accounts_df.at[idx, 'display_plan'] = 'paid'
                            elif status == 'past_due':
                                accounts_df.at[idx, 'display_plan'] = 'paid (past due)'
                            elif status in ('canceled', 'incomplete_expired'):
                                accounts_df.at[idx, 'display_plan'] = 'free (churned)'
                            else:
                                accounts_df.at[idx, 'display_plan'] = f'stripe: {status}'
                            accounts_df.at[idx, 'subscription_status'] = status
                        else:
                            accounts_df.at[idx, 'display_plan'] = 'abandoned checkout'
                    except Exception:
                        pass  # Keep "pending (webhook gap)" if Stripe call fails
            elif webhook_gap_mask.any() and not stripe_key:
                pass  # No Stripe key available, keep "pending (webhook gap)" labels
        else:
            accounts_df = pd.DataFrame(columns=['id', 'email', 'plan', 'subscription_status', 'subscription_period_end', 'stripe_customer_id', 'display_plan', 'created_at_ts', 'updated_at_ts'])

        # Normalize newsletter fields
        if not newsletter_df.empty:
            newsletter_df['email'] = newsletter_df.get('email', '').fillna('')
            newsletter_df['source'] = newsletter_df.get('source', 'unknown').fillna('unknown')
            if 'subscribed_at' in newsletter_df.columns:
                newsletter_df['subscribed_at_ts'] = pd.to_datetime(newsletter_df['subscribed_at'], errors='coerce', utc=True).dt.tz_convert(ARIZONA)
            else:
                newsletter_df['subscribed_at_ts'] = pd.to_datetime(newsletter_df.get('created_at'), errors='coerce', utc=True).dt.tz_convert(ARIZONA)
        else:
            newsletter_df = pd.DataFrame(columns=['email', 'source', 'subscribed_at_ts'])

        # -----------------------------
        # Top summary metrics
        # -----------------------------
        total_accounts = len(accounts_df)
        created_valid = accounts_df['created_at_ts'].dropna()
        new_7d = int((created_valid >= (now_utc - pd.Timedelta(days=7))).sum()) if not created_valid.empty else 0
        prev_7d = int(((created_valid >= (now_utc - pd.Timedelta(days=14))) & (created_valid < (now_utc - pd.Timedelta(days=7)))).sum()) if not created_valid.empty else 0
        paid_accounts = int(accounts_df['display_plan'].isin(['paid', 'paid (past due)', 'paid (canceling)']).sum()) if total_accounts > 0 else 0
        trial_accounts = int((accounts_df['display_plan'] == 'trial').sum()) if total_accounts > 0 else 0
        free_accounts = total_accounts - paid_accounts - trial_accounts - int((accounts_df['display_plan'] == 'admin').sum()) if total_accounts > 0 else 0
        total_subscribers = len(newsletter_df)

        col1, col2, col3, col4, col5, col6 = st.columns(6)
        with col1:
            st.metric("Total Accounts", f"{total_accounts:,}")
        with col2:
            st.metric("New (7d)", f"{new_7d:,}", delta=f"{new_7d - prev_7d:+,} vs prior 7d")
        with col3:
            st.metric("Paid", f"{paid_accounts:,}")
        with col4:
            st.metric("Trial", f"{trial_accounts:,}")
        with col5:
            st.metric("Free", f"{free_accounts:,}")
        with col6:
            if newsletter_available:
                st.metric("Newsletter", f"{total_subscribers:,}")
            else:
                st.metric("Newsletter", "N/A")

        # Sync broken profiles to DB
        stripe_key = os.getenv('STRIPE_SECRET_KEY', '').strip()
        needs_sync = accounts_df[
            (accounts_df['display_plan'].isin(['paid', 'trial', 'paid (past due)']))
            & (accounts_df['plan'] != 'premium')
        ] if not accounts_df.empty else pd.DataFrame()
        if not needs_sync.empty and _HAVE_STRIPE and stripe_key:
            st.warning(f"**{len(needs_sync)} user(s)** have active Stripe subscriptions but plan=free in database (webhook was broken).")
            if st.button("🔧 Sync profiles from Stripe", key="sync_stripe"):
                _stripe_mod.api_key = stripe_key
                synced = 0
                for idx in needs_sync.index:
                    cust_id = needs_sync.at[idx, 'stripe_customer_id']
                    user_id = needs_sync.at[idx, 'id']
                    try:
                        subs = _stripe_mod.Subscription.list(customer=cust_id, limit=1)
                        if subs.data:
                            sub = subs.data[0]
                            period_end = sub['items']['data'][0].get('current_period_end') if sub['items']['data'] else None
                            plan = 'premium' if sub.status in ('active', 'trialing', 'past_due') else 'free'
                            update_data = {
                                'plan': plan,
                                'subscription_status': sub.status,
                                'stripe_subscription_id': sub.id,
                                'updated_at': datetime.utcnow().isoformat(),
                            }
                            if period_end:
                                update_data['subscription_period_end'] = datetime.utcfromtimestamp(period_end).isoformat()
                            db.table('user_profiles').update(update_data).eq('id', user_id).execute()
                            synced += 1
                    except Exception as e:
                        st.error(f"Failed to sync {cust_id}: {e}")
                st.success(f"Synced {synced} profile(s) from Stripe.")
                st.rerun()

        tabs = st.tabs(["Accounts Table", "Signup Analytics", "Newsletter Subscribers"])

        # -----------------------------
        # Accounts table tab
        # -----------------------------
        with tabs[0]:
            st.subheader("Filterable Accounts Table")

            if total_accounts == 0:
                st.info("No account records found in user_profiles.")
            else:
                f1, f2, f3, f4 = st.columns([1.2, 1.2, 1.6, 1.2])

                plan_options = sorted(accounts_df['display_plan'].dropna().unique().tolist())
                with f1:
                    selected_plans = st.multiselect("Plan", options=plan_options, default=plan_options, key="acct_plan_filter")
                with f2:
                    lookback_option = st.selectbox(
                        "Signup Window",
                        ["All Time", "Last 7 Days", "Last 30 Days", "Last 90 Days", "Last 365 Days"],
                        index=2,
                        key="acct_lookback_filter"
                    )
                with f3:
                    email_search = st.text_input("Search Email or User ID", key="acct_search_filter").strip().lower()
                with f4:
                    sort_option = st.selectbox("Sort", ["Newest First", "Oldest First", "Email A→Z"], key="acct_sort_filter")

                filtered_accounts = accounts_df.copy()

                if selected_plans:
                    filtered_accounts = filtered_accounts[filtered_accounts['display_plan'].isin(selected_plans)]

                cutoff_map = {
                    "Last 7 Days": now_utc - pd.Timedelta(days=7),
                    "Last 30 Days": now_utc - pd.Timedelta(days=30),
                    "Last 90 Days": now_utc - pd.Timedelta(days=90),
                    "Last 365 Days": now_utc - pd.Timedelta(days=365),
                }
                if lookback_option in cutoff_map:
                    filtered_accounts = filtered_accounts[filtered_accounts['created_at_ts'] >= cutoff_map[lookback_option]]

                if email_search:
                    filtered_accounts = filtered_accounts[
                        filtered_accounts['email'].str.lower().str.contains(email_search, na=False)
                        | filtered_accounts['id'].astype(str).str.lower().str.contains(email_search, na=False)
                    ]

                if sort_option == "Newest First":
                    filtered_accounts = filtered_accounts.sort_values('created_at_ts', ascending=False)
                elif sort_option == "Oldest First":
                    filtered_accounts = filtered_accounts.sort_values('created_at_ts', ascending=True)
                else:
                    filtered_accounts = filtered_accounts.sort_values('email', ascending=True)

                st.caption(f"Showing {len(filtered_accounts):,} of {total_accounts:,} accounts")

                display_accounts = filtered_accounts[['email', 'display_plan', 'subscription_status', 'subscription_period_end', 'created_at_ts', 'updated_at_ts', 'id']].copy()
                display_accounts['created_at_ts'] = display_accounts['created_at_ts'].dt.strftime('%Y-%m-%d %H:%M AZ')
                display_accounts['updated_at_ts'] = display_accounts['updated_at_ts'].dt.strftime('%Y-%m-%d %H:%M AZ')
                display_accounts['subscription_period_end'] = display_accounts['subscription_period_end'].dt.strftime('%Y-%m-%d %H:%M AZ')
                display_accounts['subscription_status'] = display_accounts['subscription_status'].replace('', '-')
                display_accounts.columns = ['Email', 'Plan', 'Sub Status', 'Sub Expires', 'Created At', 'Updated At', 'User ID']

                st.dataframe(display_accounts, use_container_width=True, hide_index=True)

        # -----------------------------
        # Signup analytics tab
        # -----------------------------
        with tabs[1]:
            st.subheader("Account Signup Analytics")

            valid_signup_df = accounts_df.dropna(subset=['created_at_ts']).copy()
            if valid_signup_df.empty:
                st.info("No timestamped signup data available for analytics.")
            else:
                analytics_window = st.selectbox(
                    "Analytics Window",
                    ["Last 30 Days", "Last 90 Days", "Last 365 Days", "All Time"],
                    index=1,
                    key="acct_analytics_window"
                )

                window_cutoff_map = {
                    "Last 30 Days": now_utc - pd.Timedelta(days=30),
                    "Last 90 Days": now_utc - pd.Timedelta(days=90),
                    "Last 365 Days": now_utc - pd.Timedelta(days=365),
                }

                if analytics_window in window_cutoff_map:
                    valid_signup_df = valid_signup_df[valid_signup_df['created_at_ts'] >= window_cutoff_map[analytics_window]]

                if valid_signup_df.empty:
                    st.info("No account signups in the selected analytics window.")
                else:
                    daily_signups = (
                        valid_signup_df
                        .set_index('created_at_ts')
                        .resample('D')
                        .size()
                        .rename('New Accounts')
                        .to_frame()
                    )

                    weekly_signups = (
                        valid_signup_df
                        .set_index('created_at_ts')
                        .resample('W')
                        .size()
                        .rename('Weekly New Accounts')
                        .to_frame()
                    )

                    col_left, col_right = st.columns(2)
                    with col_left:
                        st.markdown("**Daily New Accounts**")
                        st.line_chart(daily_signups)
                    with col_right:
                        st.markdown("**Weekly New Accounts**")
                        st.area_chart(weekly_signups)

                    st.markdown("**Plan Distribution (Selected Window)**")
                    plan_distribution = (
                        valid_signup_df['display_plan']
                        .value_counts()
                        .rename_axis('plan')
                        .reset_index(name='accounts')
                        .set_index('plan')
                    )
                    st.bar_chart(plan_distribution)

        # -----------------------------
        # Newsletter tab
        # -----------------------------
        with tabs[2]:
            st.subheader("Newsletter Subscribers")

            if not newsletter_available:
                st.info(f"newsletter_subscribers table is not available in this environment: {newsletter_error}")
            elif newsletter_df.empty:
                st.info("No newsletter subscribers found.")
            else:
                valid_subscribers = newsletter_df.dropna(subset=['subscribed_at_ts']).copy()

                sub_col1, sub_col2, sub_col3, sub_col4 = st.columns(4)
                new_subs_30d = int((valid_subscribers['subscribed_at_ts'] >= (now_utc - pd.Timedelta(days=30))).sum()) if not valid_subscribers.empty else 0
                top_source = newsletter_df['source'].value_counts().idxmax() if len(newsletter_df) > 0 else "N/A"
                source_count = newsletter_df['source'].nunique()
                account_overlap = len(
                    set(newsletter_df['email'].str.lower().tolist()) &
                    set(accounts_df['email'].str.lower().tolist())
                ) if total_accounts > 0 else 0

                with sub_col1:
                    st.metric("Total Subscribers", f"{len(newsletter_df):,}")
                with sub_col2:
                    st.metric("New Subscribers (30d)", f"{new_subs_30d:,}")
                with sub_col3:
                    st.metric("Top Source", str(top_source), delta=f"{source_count} sources")
                with sub_col4:
                    st.metric("Subscribers With Accounts", f"{account_overlap:,}")

                sf1, sf2, sf3 = st.columns([1.2, 1.6, 1.0])
                source_options = sorted(newsletter_df['source'].dropna().unique().tolist())
                with sf1:
                    selected_sources = st.multiselect("Source", options=source_options, default=source_options, key="newsletter_source_filter")
                with sf2:
                    subscriber_search = st.text_input("Search Subscriber Email", key="newsletter_search_filter").strip().lower()
                with sf3:
                    subscriber_window = st.selectbox(
                        "Signup Window",
                        ["All Time", "Last 30 Days", "Last 90 Days", "Last 365 Days"],
                        index=1,
                        key="newsletter_window_filter"
                    )

                filtered_subscribers = newsletter_df.copy()

                if selected_sources:
                    filtered_subscribers = filtered_subscribers[filtered_subscribers['source'].isin(selected_sources)]

                sub_cutoff_map = {
                    "Last 30 Days": now_utc - pd.Timedelta(days=30),
                    "Last 90 Days": now_utc - pd.Timedelta(days=90),
                    "Last 365 Days": now_utc - pd.Timedelta(days=365),
                }
                if subscriber_window in sub_cutoff_map:
                    filtered_subscribers = filtered_subscribers[filtered_subscribers['subscribed_at_ts'] >= sub_cutoff_map[subscriber_window]]

                if subscriber_search:
                    filtered_subscribers = filtered_subscribers[
                        filtered_subscribers['email'].str.lower().str.contains(subscriber_search, na=False)
                    ]

                filtered_subscribers = filtered_subscribers.sort_values('subscribed_at_ts', ascending=False)
                st.caption(f"Showing {len(filtered_subscribers):,} of {len(newsletter_df):,} subscribers")

                if not valid_subscribers.empty:
                    daily_newsletter = (
                        valid_subscribers
                        .set_index('subscribed_at_ts')
                        .resample('D')
                        .size()
                        .rename('New Subscribers')
                        .to_frame()
                    )
                    st.markdown("**Daily Newsletter Signups**")
                    st.line_chart(daily_newsletter)

                display_subscribers = filtered_subscribers[['email', 'source', 'subscribed_at_ts']].copy()
                display_subscribers['subscribed_at_ts'] = display_subscribers['subscribed_at_ts'].dt.strftime('%Y-%m-%d %H:%M AZ')
                display_subscribers.columns = ['Email', 'Source', 'Subscribed At']
                st.dataframe(display_subscribers, use_container_width=True, hide_index=True)

# ============================================================================
# STATE COVERAGE SECTION
# ============================================================================
elif section == "🗺️ State Coverage":
    st.header("State Coverage")
    st.markdown("Team distribution by state and age group")

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        try:
            # Fetch all teams with state and age group info
            # Paginate to get all results (Supabase default limit is 1000)
            all_teams = []
            page_size = 1000
            offset = 0

            with st.spinner("Loading all teams..."):
                while True:
                    teams_result = execute_with_retry(
                        lambda o=offset: db.table('teams').select(
                            'state_code, age_group, gender'
                        ).range(o, o + page_size - 1)
                    )

                    if not teams_result.data:
                        break

                    all_teams.extend(teams_result.data)

                    if len(teams_result.data) < page_size:
                        break

                    offset += page_size

            if all_teams:
                df = pd.DataFrame(all_teams)

                # Clean up data
                df['state_code'] = df['state_code'].fillna('Unknown')
                df['age_group'] = df['age_group'].fillna('Unknown')

                # Overview metrics
                st.subheader("Overview")
                col1, col2, col3, col4 = st.columns(4)

                with col1:
                    st.metric("Total Teams", f"{len(df):,}")
                with col2:
                    st.metric("States", f"{df['state_code'].nunique()}")
                with col3:
                    st.metric("Age Groups", f"{df['age_group'].nunique()}")
                with col4:
                    # Most covered state
                    top_state = df['state_code'].value_counts().idxmax()
                    top_count = df['state_code'].value_counts().max()
                    st.metric("Top State", f"{top_state}", help=f"{top_count:,} teams")

                st.divider()

                # State by Age Group heatmap/pivot table
                st.subheader("Teams by State and Age Group")

                # Create pivot table
                pivot_df = pd.crosstab(
                    df['state_code'],
                    df['age_group'],
                    margins=True,
                    margins_name='Total'
                )

                # Sort columns by age group order from AGE_GROUPS
                age_order = list(AGE_GROUPS.keys()) + ['Unknown', 'Total']
                available_cols = [col for col in age_order if col in pivot_df.columns]
                other_cols = [col for col in pivot_df.columns if col not in age_order]
                pivot_df = pivot_df[available_cols + other_cols]

                # Sort rows by total count (descending), keep 'Total' at bottom
                if 'Total' in pivot_df.index:
                    total_row = pivot_df.loc['Total']
                    pivot_df = pivot_df.drop('Total')
                    pivot_df = pivot_df.sort_values('Total', ascending=False)
                    pivot_df = pd.concat([pivot_df, total_row.to_frame().T])

                # Display the pivot table with styling
                st.dataframe(
                    pivot_df.style.background_gradient(cmap='Blues', subset=pivot_df.columns[:-1]),
                    use_container_width=True
                )

                st.divider()

                # Gender breakdown by state
                st.subheader("Gender Distribution by State")

                gender_pivot = pd.crosstab(
                    df['state_code'],
                    df['gender'],
                    margins=True,
                    margins_name='Total'
                )

                # Sort by total
                if 'Total' in gender_pivot.index:
                    total_row = gender_pivot.loc['Total']
                    gender_pivot = gender_pivot.drop('Total')
                    gender_pivot = gender_pivot.sort_values('Total', ascending=False)
                    gender_pivot = pd.concat([gender_pivot, total_row.to_frame().T])

                col1, col2 = st.columns([2, 1])

                with col1:
                    st.dataframe(
                        gender_pivot.style.background_gradient(cmap='Greens', subset=gender_pivot.columns[:-1]),
                        use_container_width=True
                    )

                with col2:
                    # Overall gender split
                    gender_counts = df['gender'].value_counts()
                    st.markdown("**Overall Gender Split**")
                    for gender, count in gender_counts.items():
                        pct = count / len(df) * 100
                        st.write(f"- {gender}: {count:,} ({pct:.1f}%)")

                st.divider()

                # Top 10 states detailed view
                st.subheader("Top 10 States - Detailed Breakdown")

                top_states = df['state_code'].value_counts().head(10).index.tolist()

                for state in top_states:
                    state_df = df[df['state_code'] == state]
                    total_teams = len(state_df)

                    with st.expander(f"**{state}** - {total_teams:,} teams"):
                        col1, col2 = st.columns(2)

                        with col1:
                            st.markdown("**By Age Group**")
                            age_counts = state_df['age_group'].value_counts().sort_index()
                            age_df = pd.DataFrame({
                                'Age Group': age_counts.index,
                                'Teams': age_counts.values
                            })
                            st.dataframe(age_df, use_container_width=True, hide_index=True)

                        with col2:
                            st.markdown("**By Gender**")
                            gender_counts = state_df['gender'].value_counts()
                            gender_df = pd.DataFrame({
                                'Gender': gender_counts.index,
                                'Teams': gender_counts.values
                            })
                            st.dataframe(gender_df, use_container_width=True, hide_index=True)

                st.divider()

                # States with low coverage
                st.subheader("States Needing More Coverage")

                state_counts = df['state_code'].value_counts()
                low_coverage = state_counts[state_counts < 50].sort_values()

                if len(low_coverage) > 0:
                    st.warning(f"Found {len(low_coverage)} states with fewer than 50 teams")

                    low_df = pd.DataFrame({
                        'State': low_coverage.index,
                        'Teams': low_coverage.values
                    })
                    st.dataframe(low_df, use_container_width=True, hide_index=True)
                else:
                    st.success("All states have at least 50 teams!")

            else:
                st.info("No teams found in the database.")
                st.caption("Note: The query fetched 0 teams. Check database connection.")

        except Exception as e:
            st.error(f"Error loading state coverage data: {e}")
            import traceback
            st.code(traceback.format_exc())

# ============================================================================
# MISSING STATE CODES SECTION
# ============================================================================
elif section == "📍 Missing State Codes":
    st.header("Teams Missing State Codes")
    st.markdown("View teams that are missing state or state_code information")

    # State code to state name mapping (used throughout this section)
    STATE_CODE_TO_NAME = {
        'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas',
        'CA': 'California', 'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware',
        'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii', 'ID': 'Idaho',
        'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas',
        'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland',
        'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota', 'MS': 'Mississippi',
        'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska', 'NV': 'Nevada',
        'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York',
        'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma',
        'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
        'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah',
        'VT': 'Vermont', 'VA': 'Virginia', 'WA': 'Washington', 'WV': 'West Virginia',
        'WI': 'Wisconsin', 'WY': 'Wyoming', 'DC': 'District of Columbia'
    }

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        try:
            with st.spinner("Loading teams without state codes..."):
                counts = _load_state_code_counts() or {}
                total_teams = counts.get('total', 0)
                no_state_count = counts.get('no_state', 0)
                has_state_no_code_count = counts.get('has_state_no_code', 0)
                has_code_no_state_count = counts.get('has_code_no_state', 0)
                has_both_count = counts.get('has_both', 0)

            # Display summary metrics
            st.subheader("Summary")
            col1, col2, col3, col4 = st.columns(4)

            with col1:
                st.metric("Total Teams", f"{total_teams:,}")
            with col2:
                st.metric("Complete State Info", f"{has_both_count:,}",
                         delta=f"{has_both_count/total_teams*100:.1f}%",
                         delta_color="normal")
            with col3:
                st.metric("Missing Both", f"{no_state_count:,}",
                         delta=f"{no_state_count/total_teams*100:.1f}%",
                         delta_color="inverse")
            with col4:
                partial_count = has_state_no_code_count + has_code_no_state_count
                st.metric("Partial Info", f"{partial_count:,}",
                         delta=f"{partial_count/total_teams*100:.1f}%",
                         delta_color="off")

            st.divider()

            # Detailed breakdown
            st.subheader("Detailed Breakdown")

            breakdown_data = {
                'Category': [
                    'Complete (both state and state_code)',
                    'Missing both state and state_code',
                    'Has state but no state_code',
                    'Has state_code but no state'
                ],
                'Count': [
                    has_both_count,
                    no_state_count,
                    has_state_no_code_count,
                    has_code_no_state_count
                ],
                'Percentage': [
                    f"{has_both_count/total_teams*100:.2f}%",
                    f"{no_state_count/total_teams*100:.2f}%",
                    f"{has_state_no_code_count/total_teams*100:.2f}%",
                    f"{has_code_no_state_count/total_teams*100:.2f}%"
                ]
            }

            breakdown_df = pd.DataFrame(breakdown_data)
            st.dataframe(breakdown_df, use_container_width=True, hide_index=True)

            st.divider()

            # Show teams without state codes
            st.subheader("Teams Missing State Codes")

            # Fetch teams without state_code (with retry logic)
            teams_no_state = []
            page_size = 1000
            offset = 0

            with st.spinner("Loading teams without state_code..."):
                while True:
                    try:
                        result = execute_with_retry(
                            lambda: db.table('teams').select(
                                'team_id_master, team_name, club_name, age_group, gender, state, state_code'
                            ).is_('state_code', 'null').range(offset, offset + page_size - 1),
                            max_retries=3,
                            base_delay=2.0
                        )
                    except Exception as e:
                        st.warning(f"⚠️ Error loading teams at offset {offset}: {str(e)[:200]}")
                        if teams_no_state:
                            st.info(f"Using {len(teams_no_state)} teams loaded so far...")
                        break

                    if not result.data:
                        break

                    teams_no_state.extend(result.data)
                    offset += page_size

                    if len(result.data) < page_size:
                        break

                    # Small delay between pages to avoid overwhelming the connection
                    time.sleep(0.3)

            if teams_no_state:
                st.info(f"Found **{len(teams_no_state)}** teams without state_code")

                # Create DataFrame
                teams_df = pd.DataFrame(teams_no_state)

                # Add filters
                col1, col2, col3 = st.columns(3)

                with col1:
                    age_filter = st.multiselect(
                        "Filter by Age Group",
                        options=sorted(teams_df['age_group'].dropna().unique()),
                        default=[]
                    )

                with col2:
                    gender_filter = st.multiselect(
                        "Filter by Gender",
                        options=sorted(teams_df['gender'].dropna().unique()),
                        default=[]
                    )

                with col3:
                    has_club = st.checkbox("Has Club Name", value=False)

                # Apply filters
                filtered_df = teams_df.copy()

                if age_filter:
                    filtered_df = filtered_df[filtered_df['age_group'].isin(age_filter)]

                if gender_filter:
                    filtered_df = filtered_df[filtered_df['gender'].isin(gender_filter)]

                if has_club:
                    filtered_df = filtered_df[filtered_df['club_name'].notna()]

                # Display table
                display_df = filtered_df[['team_name', 'club_name', 'age_group', 'gender', 'state', 'state_code']].copy()
                display_df = display_df.rename(columns={
                    'team_name': 'Team Name',
                    'club_name': 'Club Name',
                    'age_group': 'Age Group',
                    'gender': 'Gender',
                    'state': 'State (Full)',
                    'state_code': 'State Code'
                })

                st.dataframe(
                    display_df,
                    use_container_width=True,
                    hide_index=True
                )

                # Manual update form
                st.divider()
                st.subheader("✏️ Manually Update State Code")

                # Create team selection options
                team_options = {}
                for _, row in filtered_df.iterrows():
                    team_id = row['team_id_master']
                    team_name = row['team_name']
                    club_name = row['club_name'] if pd.notna(row['club_name']) else 'No Club'
                    age_group = row['age_group'] if pd.notna(row['age_group']) else 'Unknown'
                    gender = row['gender'] if pd.notna(row['gender']) else 'Unknown'
                    display_name = f"{team_name} ({club_name}) - {age_group} {gender}"
                    team_options[team_id] = display_name

                if team_options:
                    # Select team outside of form so it updates reactively
                    selected_team_id = st.selectbox(
                        "Select Team to Update",
                        options=[''] + list(team_options.keys()),
                        format_func=lambda x: team_options.get(x, 'Select a team...') if x else 'Select a team...',
                        help="Choose a team from the filtered list above"
                    )

                    # Show current team info (outside form so it updates reactively)
                    # Debug: Check what was selected
                    if selected_team_id:
                        # Check if it's a valid team ID
                        if selected_team_id in team_options:
                            try:
                                team_info_row = filtered_df[filtered_df['team_id_master'] == selected_team_id]
                                if not team_info_row.empty:
                                    team_info = team_info_row.iloc[0]
                                    st.info(f"""
                                    **Current Info:**
                                    - Team: {team_info['team_name']}
                                    - Club: {team_info['club_name'] if pd.notna(team_info['club_name']) else 'N/A'}
                                    - Current State: {team_info['state'] if pd.notna(team_info['state']) else 'None'}
                                    - Current State Code: {team_info['state_code'] if pd.notna(team_info['state_code']) else 'None'}
                                    """)
                                else:
                                    st.warning(f"⚠️ Team with ID '{selected_team_id}' not found in filtered results")
                            except Exception as e:
                                st.error(f"Error loading team info: {e}")
                                import traceback
                                with st.expander("Error Details"):
                                    st.code(traceback.format_exc())
                        else:
                            st.info("👆 Select a team above to see its current information")
                    else:
                        st.info("👆 Select a team above to see its current information")

                    st.divider()

                    # Form for state code selection and submission
                    with st.form("update_state_form"):
                        col1, col2 = st.columns(2)

                        with col1:
                            # Display selected team name (read-only, for reference)
                            if selected_team_id:
                                st.text_input(
                                    "Selected Team",
                                    value=team_options.get(selected_team_id, ''),
                                    disabled=True,
                                    help="Team selected above"
                                )
                            else:
                                st.warning("⚠️ Please select a team above first")

                        with col2:
                            state_code_input = st.selectbox(
                                "State Code",
                                options=[''] + sorted(STATE_CODE_TO_NAME.keys()),
                                help="Select the 2-letter state code (e.g., CA, AZ, TX)"
                            )

                            # Auto-populate state name if state code is selected
                            if state_code_input:
                                auto_state_name = STATE_CODE_TO_NAME[state_code_input]
                                st.success(f"State name will be set to: **{auto_state_name}**")

                            # Optional: Allow manual override of state name
                            manual_state_override = st.checkbox("Manually override state name", value=False)
                            if manual_state_override:
                                state_name_input = st.text_input(
                                    "State Name (Full)",
                                    value=STATE_CODE_TO_NAME.get(state_code_input, '') if state_code_input else '',
                                    help="Full state name (e.g., California, Arizona)"
                                )
                            else:
                                state_name_input = STATE_CODE_TO_NAME.get(state_code_input, '') if state_code_input else ''

                        submitted = st.form_submit_button("Update Team State", type="primary", use_container_width=True)

                        if submitted:
                            if not state_code_input:
                                st.error("Please select a state code")
                            elif not selected_team_id:
                                st.error("Please select a team")
                            else:
                                try:
                                    update_data = {
                                        'state_code': state_code_input.upper(),
                                        'state': state_name_input if state_name_input else STATE_CODE_TO_NAME.get(state_code_input.upper(), '')
                                    }

                                    result = db.table('teams').update(update_data).eq('team_id_master', selected_team_id).execute()

                                    if result.data:
                                        st.success(f"✅ Successfully updated **{team_options[selected_team_id]}** to State Code: **{update_data['state_code']}**, State: **{update_data['state']}**")
                                        time.sleep(1)  # Brief pause to show success message
                                        st.rerun()
                                    else:
                                        st.error("Failed to update team. No data returned from update operation.")

                                except Exception as e:
                                    st.error(f"Error updating team: {e}")
                                    import traceback
                                    with st.expander("View Error Details"):
                                        st.code(traceback.format_exc())
                else:
                    st.info("No teams available to update with current filters.")

                # Show breakdown by age group and gender
                if len(filtered_df) > 0:
                    st.divider()
                    st.subheader("Breakdown by Age Group and Gender")

                    breakdown_pivot = pd.crosstab(
                        filtered_df['age_group'].fillna('Unknown'),
                        filtered_df['gender'].fillna('Unknown'),
                        margins=True,
                        margins_name='Total'
                    )

                    st.dataframe(breakdown_pivot, use_container_width=True)

                    # Identify clubs spanning multiple states
                    if filtered_df['club_name'].notna().sum() > 0:
                        st.divider()
                        st.subheader("🌍 Clubs Spanning Multiple States")
                        st.markdown("These clubs have teams in multiple states. Review teams by state to assign correct state codes.")

                        # Fetch all teams (including those with state codes) to check for multi-state clubs
                        with st.spinner("Analyzing clubs across states..."):
                            all_teams_multi_state = []
                            page_size = 1000
                            offset = 0

                            try:
                                while True:
                                    result = execute_with_retry(
                                        lambda: db.table('teams').select(
                                            'team_id_master, team_name, club_name, age_group, gender, state, state_code'
                                        ).not_.is_('club_name', 'null').range(offset, offset + page_size - 1),
                                        max_retries=3,
                                        base_delay=2.0
                                    )

                                    if not result.data:
                                        break

                                    all_teams_multi_state.extend(result.data)
                                    offset += page_size

                                    if len(result.data) < page_size:
                                        break

                                    time.sleep(0.3)
                            except Exception as e:
                                st.warning(f"⚠️ Error loading teams for multi-state analysis: {str(e)[:200]}")
                                all_teams_multi_state = []

                            if all_teams_multi_state:
                                all_teams_df = pd.DataFrame(all_teams_multi_state)

                                # Find clubs with teams in multiple states
                                multi_state_clubs_info = {}
                                for club_name in filtered_df['club_name'].dropna().unique():
                                    club_teams = all_teams_df[all_teams_df['club_name'] == club_name]
                                    # Get unique states (non-null state codes)
                                    states = club_teams[club_teams['state_code'].notna()]['state_code'].unique()
                                    if len(states) > 1:
                                        multi_state_clubs_info[club_name] = {
                                            'states': sorted(states.tolist()),
                                            'state_counts': club_teams[club_teams['state_code'].notna()]['state_code'].value_counts().to_dict(),
                                            'teams_missing_state': len(club_teams[club_teams['state_code'].isna()])
                                        }

                                if multi_state_clubs_info:
                                    # Store multi-state clubs info in session state for later use
                                    st.session_state.multi_state_clubs_info = multi_state_clubs_info

                                    # Initialize session state for multi-state club selection
                                    if 'selected_multi_state_club' not in st.session_state:
                                        st.session_state.selected_multi_state_club = None

                                    # Create summary table
                                    multi_state_summary = []
                                    for club_name, info in multi_state_clubs_info.items():
                                        states_str = ', '.join(info['states'])
                                        state_counts_str = ', '.join([f"{state}: {count}" for state, count in info['state_counts'].items()])
                                        multi_state_summary.append({
                                            'Club Name': club_name,
                                            'States': states_str,
                                            'Teams by State': state_counts_str,
                                            'Teams Missing State': info['teams_missing_state']
                                        })

                                    multi_state_df = pd.DataFrame(multi_state_summary)
                                    multi_state_df = multi_state_df.sort_values('Teams Missing State', ascending=False)

                                    st.info(f"Found **{len(multi_state_clubs_info)}** clubs with teams in multiple states")

                                    # Club selector for multi-state clubs
                                    col1, col2 = st.columns([3, 1])
                                    with col1:
                                        multi_state_club_options = [''] + multi_state_df['Club Name'].tolist()
                                        default_multi_index = 0
                                        if st.session_state.selected_multi_state_club and st.session_state.selected_multi_state_club in multi_state_club_options:
                                            default_multi_index = multi_state_club_options.index(st.session_state.selected_multi_state_club)

                                        selected_multi_club = st.selectbox(
                                            "🔍 Select a multi-state club to review teams by state",
                                            options=multi_state_club_options,
                                            index=default_multi_index,
                                            help="Select a club to see its teams grouped by state"
                                        )
                                        if selected_multi_club:
                                            st.session_state.selected_multi_state_club = selected_multi_club
                                        else:
                                            st.session_state.selected_multi_state_club = None

                                    with col2:
                                        if st.session_state.selected_multi_state_club:
                                            if st.button("Clear Selection", key="clear_multi_state", use_container_width=True):
                                                st.session_state.selected_multi_state_club = None
                                                st.rerun()

                                    # Display teams grouped by state for selected club
                                    if st.session_state.selected_multi_state_club:
                                        club_info = multi_state_clubs_info[st.session_state.selected_multi_state_club]
                                        club_all_teams = all_teams_df[all_teams_df['club_name'] == st.session_state.selected_multi_state_club]

                                        st.markdown(f"### 📋 Teams for **{st.session_state.selected_multi_state_club}**")
                                        st.markdown(f"**States:** {', '.join(club_info['states'])} | **Teams Missing State Code:** {club_info['teams_missing_state']}")

                                        # Group teams by state
                                        for state_code in sorted(club_info['states']):
                                            state_teams = club_all_teams[club_all_teams['state_code'] == state_code]
                                            if not state_teams.empty:
                                                with st.expander(f"📍 {state_code} ({STATE_CODE_TO_NAME.get(state_code, state_code)}) - {len(state_teams)} teams", expanded=True):
                                                    state_display = state_teams[['team_name', 'age_group', 'gender', 'state', 'state_code']].copy()
                                                    state_display = state_display.rename(columns={
                                                        'team_name': 'Team Name',
                                                        'age_group': 'Age Group',
                                                        'gender': 'Gender',
                                                        'state': 'State (Full)',
                                                        'state_code': 'State Code'
                                                    })
                                                    st.dataframe(state_display, use_container_width=True, hide_index=True)

                                        # Show teams missing state codes for this club
                                        missing_state_teams = club_all_teams[club_all_teams['state_code'].isna()]
                                        if not missing_state_teams.empty:
                                            with st.expander(f"❓ Teams Missing State Code ({len(missing_state_teams)} teams)", expanded=True):
                                                st.warning("These teams need state codes assigned. Review the teams above to determine the correct state for each team.")

                                                # Prepare teams for editing - include team_id_master for updates
                                                missing_display = missing_state_teams[['team_id_master', 'team_name', 'age_group', 'gender', 'state', 'state_code']].copy()
                                                missing_display = missing_display.rename(columns={
                                                    'team_id_master': 'Team ID',
                                                    'team_name': 'Team Name',
                                                    'age_group': 'Age Group',
                                                    'gender': 'Gender',
                                                    'state': 'State (Full)',
                                                    'state_code': 'State Code'
                                                })

                                                st.info("💡 **How to edit:** Double-click on any cell in the 'State Code' column, then type a 2-letter state code (e.g., TX, CA, NY). Leave blank cells empty.")

                                                # Display editable table
                                                edited_missing_teams_df = st.data_editor(
                                                    missing_display,
                                                    column_config={
                                                        'Team ID': st.column_config.NumberColumn('Team ID', disabled=True),
                                                        'Team Name': st.column_config.TextColumn('Team Name', disabled=True),
                                                        'Age Group': st.column_config.TextColumn('Age Group', disabled=True),
                                                        'Gender': st.column_config.TextColumn('Gender', disabled=True),
                                                        'State (Full)': st.column_config.TextColumn('State (Full)', disabled=True),
                                                        'State Code': st.column_config.TextColumn(
                                                            'State Code',
                                                            help="💡 Double-click this cell to edit. Enter 2-letter state code (e.g., CA, TX, WA). Leave blank if unknown.",
                                                            max_chars=2,
                                                            default="",
                                                            required=False
                                                        )
                                                    },
                                                    use_container_width=True,
                                                    hide_index=True,
                                                    num_rows="fixed",
                                                    key=f"multi_state_editor_{st.session_state.selected_multi_state_club}"
                                                )

                                                # Apply updates button for multi-state club teams
                                                apply_multi_clicked = st.button(
                                                    "💾 Apply State Code Updates",
                                                    type="primary",
                                                    use_container_width=True,
                                                    key=f"apply_multi_state_{st.session_state.selected_multi_state_club}"
                                                )

                                                if apply_multi_clicked:
                                                    # Convert State Code column to string, handling NaN values
                                                    edited_missing_teams_df['State Code'] = edited_missing_teams_df['State Code'].fillna('').astype(str).str.strip().str.upper()

                                                    # Find teams that have valid state codes entered (ignore blanks)
                                                    valid_state_codes = set(STATE_CODE_TO_NAME.keys())
                                                    updates_to_apply = edited_missing_teams_df[
                                                        (edited_missing_teams_df['State Code'].str.len() == 2) &
                                                        (edited_missing_teams_df['State Code'] != '') &
                                                        (edited_missing_teams_df['State Code'].isin(valid_state_codes))
                                                    ]

                                                    if updates_to_apply.empty:
                                                        st.error("⚠️ No valid state codes found to apply!")
                                                        st.info("💡 **Blank cells are fine** - only teams with state codes entered will be updated.")
                                                        st.info("💡 Make sure you've entered **2-letter state codes** (e.g., TX, CA, NY).")
                                                    else:
                                                        with st.spinner(f"Updating {len(updates_to_apply)} teams..."):
                                                            updated_count = 0
                                                            error_count = 0
                                                            errors = []

                                                            for _, row in updates_to_apply.iterrows():
                                                                team_id = int(row['Team ID'])
                                                                state_code = str(row['State Code']).strip().upper()
                                                                team_name = row['Team Name']

                                                                state_name = STATE_CODE_TO_NAME[state_code]

                                                                try:
                                                                    result = db.table('teams').update({
                                                                        'state_code': state_code,
                                                                        'state': state_name
                                                                    }).eq('team_id_master', team_id).execute()

                                                                    if result.data:
                                                                        updated_count += 1
                                                                    else:
                                                                        error_msg = f"No data returned for {team_name} (ID: {team_id})"
                                                                        errors.append(error_msg)
                                                                        error_count += 1
                                                                except Exception as e:
                                                                    error_msg = f"Error updating {team_name} (ID: {team_id}): {str(e)}"
                                                                    errors.append(error_msg)
                                                                    error_count += 1

                                                            if updated_count > 0:
                                                                st.success(f"✅ Successfully updated {updated_count} teams with state codes!")
                                                                if error_count > 0:
                                                                    st.warning(f"⚠️ {error_count} teams had errors. See details below.")
                                                                time.sleep(1.5)
                                                                st.rerun()
                                                            else:
                                                                st.error(f"❌ Failed to update any teams. {error_count} errors occurred.")
                                                                if errors:
                                                                    with st.expander("View Error Details"):
                                                                        for err in errors[:20]:
                                                                            st.text(err)
                                                                        if len(errors) > 20:
                                                                            st.text(f"... and {len(errors) - 20} more errors")

                                        st.divider()

                                    # Display summary table
                                    st.markdown("#### Summary of Multi-State Clubs")
                                    st.dataframe(
                                        multi_state_df[['Club Name', 'States', 'Teams Missing State']],
                                        use_container_width=True,
                                        hide_index=True
                                    )
                                else:
                                    st.success("✅ No clubs found spanning multiple states!")

                                    # Clear selection if no multi-state clubs
                                    if 'selected_multi_state_club' in st.session_state:
                                        st.session_state.selected_multi_state_club = None
                                    if 'multi_state_clubs_info' in st.session_state:
                                        st.session_state.multi_state_clubs_info = {}

                        st.divider()

                    # Show breakdown by club name (top clubs)
                    if filtered_df['club_name'].notna().sum() > 0:
                        st.subheader("Top Clubs (Missing State Codes)")

                        club_counts = filtered_df['club_name'].value_counts().head(20)

                        # Get state codes for clubs that already have them (from teams with state codes)
                        clubs_with_states = {}
                        for club_name in club_counts.index:
                            # Check if any team with this club name has a state code
                            club_teams = teams_df[teams_df['club_name'] == club_name]
                            teams_with_state = club_teams[club_teams['state_code'].notna()]
                            if not teams_with_state.empty:
                                # Get the most common state code for this club
                                most_common_state = teams_with_state['state_code'].mode()
                                if not most_common_state.empty:
                                    clubs_with_states[club_name] = most_common_state.iloc[0]

                        club_df = pd.DataFrame({
                            'Club Name': club_counts.index,
                            'Teams Missing State Code': club_counts.values
                        })

                        # Add state code column (pre-populate if club already has state codes)
                        club_df['State Code'] = club_df['Club Name'].map(clubs_with_states).fillna('')

                        # Initialize session state for selected club
                        if 'selected_club_missing_state' not in st.session_state:
                            st.session_state.selected_club_missing_state = None

                        # Add club selector above the table
                        col1, col2 = st.columns([3, 1])
                        with col1:
                            club_options = [''] + club_df['Club Name'].tolist()
                            # Determine default index
                            default_index = 0
                            if st.session_state.selected_club_missing_state and st.session_state.selected_club_missing_state in club_options:
                                default_index = club_options.index(st.session_state.selected_club_missing_state)

                            selected_club = st.selectbox(
                                "🔍 Select a club to view its teams",
                                options=club_options,
                                index=default_index,
                                help="Select a club from the list to see all teams missing state codes for that club"
                            )
                            if selected_club:
                                st.session_state.selected_club_missing_state = selected_club
                            else:
                                st.session_state.selected_club_missing_state = None

                        with col2:
                            if st.session_state.selected_club_missing_state:
                                if st.button("Clear Selection", use_container_width=True):
                                    st.session_state.selected_club_missing_state = None
                                    st.rerun()

                        # Quick access: Clickable club buttons
                        with st.expander("🔗 Quick Access: Click a club name to view teams", expanded=False):
                            # Display clubs in a grid of buttons
                            num_cols = 3
                            club_list = club_df['Club Name'].tolist()
                            for i in range(0, len(club_list), num_cols):
                                cols = st.columns(num_cols)
                                for j, col in enumerate(cols):
                                    if i + j < len(club_list):
                                        club_name = club_list[i + j]
                                        team_count = club_df[club_df['Club Name'] == club_name]['Teams Missing State Code'].iloc[0]
                                        with col:
                                            if st.button(
                                                f"📋 {club_name}\n({team_count} teams)",
                                                key=f"club_btn_{club_name}",
                                                use_container_width=True
                                            ):
                                                st.session_state.selected_club_missing_state = club_name
                                                st.rerun()

                        # Display teams for selected club
                        if st.session_state.selected_club_missing_state:
                            selected_club_name = st.session_state.selected_club_missing_state

                            # Fetch teams missing state codes for this club
                            with st.spinner(f"Loading teams missing state codes for {selected_club_name}..."):
                                try:
                                    club_teams_missing_result = execute_with_retry(
                                        lambda: db.table('teams').select(
                                            'team_id_master, team_name, club_name, age_group, gender, state, state_code'
                                        ).eq('club_name', selected_club_name).is_('state_code', 'null'),
                                        max_retries=3,
                                        base_delay=2.0
                                    )
                                    club_teams_missing = pd.DataFrame(club_teams_missing_result.data) if club_teams_missing_result.data else pd.DataFrame()

                                    if not club_teams_missing.empty:
                                        st.markdown(f"### 📋 **{selected_club_name}**")
                                        st.info(f"Showing **{len(club_teams_missing)}** teams missing state codes")
                                        st.success("💡 **INSTRUCTIONS:** Double-click on any cell in the 'State Code' column below to edit it. Type a 2-letter state code (e.g., TX, CA, NY). Leave blank cells empty.")

                                        # Prepare teams for editing - include team_id_master for updates
                                        teams_display = club_teams_missing[['team_id_master', 'team_name', 'age_group', 'gender', 'state', 'state_code']].copy()
                                        teams_display = teams_display.rename(columns={
                                            'team_id_master': 'Team ID',
                                            'team_name': 'Team Name',
                                            'age_group': 'Age Group',
                                            'gender': 'Gender',
                                            'state': 'State (Full)',
                                            'state_code': 'State Code'
                                        })

                                        # Display editable table
                                        edited_teams_df = st.data_editor(
                                            teams_display,
                                            column_config={
                                                'Team ID': st.column_config.NumberColumn('Team ID', disabled=True),
                                                'Team Name': st.column_config.TextColumn('Team Name', disabled=True),
                                                'Age Group': st.column_config.TextColumn('Age Group', disabled=True),
                                                'Gender': st.column_config.TextColumn('Gender', disabled=True),
                                                'State (Full)': st.column_config.TextColumn('State (Full)', disabled=True),
                                                'State Code': st.column_config.TextColumn(
                                                    'State Code',
                                                    help="💡 Double-click to edit. Enter 2-letter state code (e.g., CA, TX, WA). Leave blank if unknown.",
                                                    max_chars=2,
                                                    default="",
                                                    required=False
                                                )
                                            },
                                            use_container_width=True,
                                            hide_index=True,
                                            num_rows="fixed"
                                        )

                                        # Apply updates button
                                        apply_clicked = st.button("💾 Apply State Code Updates", type="primary", use_container_width=True, key=f"apply_individual_updates_{selected_club_name}")

                                        if apply_clicked:
                                            # Convert State Code column to string, handling NaN values
                                            edited_teams_df['State Code'] = edited_teams_df['State Code'].fillna('').astype(str).str.strip().str.upper()

                                            # Find teams that have valid state codes entered (ignore blanks)
                                            # Filter for rows with exactly 2 characters that are valid state codes
                                            updates_to_apply = edited_teams_df[
                                                (edited_teams_df['State Code'].str.len() == 2) &
                                                (edited_teams_df['State Code'] != '') &
                                                (~edited_teams_df['State Code'].isin(['NA', 'NAN', 'NONE', 'NUL']))
                                            ]

                                            # Further filter to only include valid state codes
                                            valid_state_codes = set(STATE_CODE_TO_NAME.keys())
                                            updates_to_apply = updates_to_apply[
                                                updates_to_apply['State Code'].isin(valid_state_codes)
                                            ]

                                            if updates_to_apply.empty:
                                                st.error("⚠️ No valid state codes found to apply!")
                                                st.info("💡 **Blank cells are fine** - only teams with state codes entered will be updated.")
                                                st.info("💡 Make sure you've entered **2-letter state codes** (e.g., TX, CA, NY) in the State Code column above.")

                                                # Show what was actually captured
                                                rows_with_2_chars = edited_teams_df[edited_teams_df['State Code'].str.len() == 2]
                                                if not rows_with_2_chars.empty:
                                                    st.warning(f"Found {len(rows_with_2_chars)} rows with 2-character codes, but they may not be valid state codes.")

                                                # Debug info
                                                with st.expander("🔍 Debug: See what was captured", expanded=True):
                                                    st.write("**Total rows:**", len(edited_teams_df))
                                                    st.write("**Rows with 2-character codes:**", len(rows_with_2_chars))
                                                    st.write("**Sample of State Code values:**")
                                                    st.dataframe(edited_teams_df[['Team Name', 'State Code']].head(20), use_container_width=True)
                                                    if not rows_with_2_chars.empty:
                                                        st.write("**2-character codes found:**", rows_with_2_chars['State Code'].unique().tolist())
                                                        st.write("**Valid state codes:**", [code for code in rows_with_2_chars['State Code'].unique() if code in valid_state_codes])
                                                    else:
                                                        st.write("**No 2-character codes found.** Make sure you typed state codes like 'TX', 'CA', etc.")
                                            else:
                                                with st.spinner(f"Updating {len(updates_to_apply)} teams..."):
                                                    updated_count = 0
                                                    error_count = 0
                                                    errors = []

                                                    for _, row in updates_to_apply.iterrows():
                                                        team_id = int(row['Team ID'])
                                                        state_code = str(row['State Code']).strip().upper()
                                                        team_name = row['Team Name']

                                                        # Validate state code
                                                        if state_code not in STATE_CODE_TO_NAME:
                                                            error_msg = f"Invalid state code '{state_code}' for {team_name} (ID: {team_id})"
                                                            errors.append(error_msg)
                                                            error_count += 1
                                                            continue

                                                        state_name = STATE_CODE_TO_NAME[state_code]

                                                        try:
                                                            result = db.table('teams').update({
                                                                'state_code': state_code,
                                                                'state': state_name
                                                            }).eq('team_id_master', team_id).execute()

                                                            if result.data:
                                                                updated_count += 1
                                                            else:
                                                                error_msg = f"No data returned for {team_name} (ID: {team_id})"
                                                                errors.append(error_msg)
                                                                error_count += 1
                                                        except Exception as e:
                                                            error_msg = f"Error updating {team_name} (ID: {team_id}): {str(e)}"
                                                            errors.append(error_msg)
                                                            error_count += 1

                                                    if updated_count > 0:
                                                        st.success(f"✅ Successfully updated {updated_count} teams with state codes!")
                                                        if error_count > 0:
                                                            st.warning(f"⚠️ {error_count} teams had errors. See details below.")
                                                        time.sleep(1.5)
                                                        st.rerun()
                                                    else:
                                                        st.error(f"❌ Failed to update any teams. {error_count} errors occurred.")
                                                        if errors:
                                                            with st.expander("View Error Details"):
                                                                for err in errors[:20]:  # Show first 20 errors
                                                                    st.text(err)
                                                                if len(errors) > 20:
                                                                    st.text(f"... and {len(errors) - 20} more errors")

                                        # Bulk update section for this specific club
                                        st.divider()
                                        st.markdown("#### 🔧 Bulk Update State Code for This Club")

                                        col1, col2 = st.columns([2, 1])
                                        with col1:
                                            club_state_code = st.selectbox(
                                                "Select State Code to Apply",
                                                options=[''] + sorted(STATE_CODE_TO_NAME.keys()),
                                                key=f"club_state_{selected_club_name}",
                                                help="Select a state code to apply to all teams missing state codes for this club"
                                            )

                                        with col2:
                                            if club_state_code:
                                                state_name = STATE_CODE_TO_NAME[club_state_code]
                                                st.info(f"Will set state to: **{state_name}**")

                                        if st.button(
                                            f"🚀 Apply State Code '{club_state_code}' to All {len(club_teams_missing)} Teams",
                                            type="primary",
                                            use_container_width=True,
                                            disabled=not club_state_code or club_teams_missing.empty,
                                            key=f"apply_club_state_{selected_club_name}"
                                        ):
                                            if club_state_code and not club_teams_missing.empty:
                                                with st.spinner(f"Updating {len(club_teams_missing)} teams..."):
                                                    try:
                                                        team_ids = club_teams_missing['team_id_master'].tolist()
                                                        state_name = STATE_CODE_TO_NAME[club_state_code]

                                                        # Update in batches
                                                        batch_size = 100
                                                        updated_count = 0
                                                        for i in range(0, len(team_ids), batch_size):
                                                            batch = team_ids[i:i + batch_size]
                                                            result = db.table('teams').update({
                                                                'state_code': club_state_code,
                                                                'state': state_name
                                                            }).in_('team_id_master', batch).execute()
                                                            updated_count += len(batch)

                                                        st.success(f"✅ Successfully updated {updated_count} teams with state code '{club_state_code}' ({state_name})!")
                                                        time.sleep(1)
                                                        st.rerun()
                                                    except Exception as e:
                                                        st.error(f"Error updating teams: {e}")
                                                        import traceback
                                                        with st.expander("View Error Details"):
                                                            st.code(traceback.format_exc())

                                        st.divider()
                                    else:
                                        st.success(f"✅ **{selected_club_name}** has no teams missing state codes!")
                                except Exception as e:
                                    st.error(f"Error loading teams for {selected_club_name}: {e}")
                                    import traceback
                                    with st.expander("View Error Details"):
                                        st.code(traceback.format_exc())

                        # Display editable table
                        edited_club_df = st.data_editor(
                            club_df,
                            column_config={
                                'Club Name': st.column_config.TextColumn('Club Name', disabled=True),
                                'Teams Missing State Code': st.column_config.NumberColumn('Teams Missing State Code', disabled=True),
                                'State Code': st.column_config.TextColumn(
                                    'State Code',
                                    help="Enter 2-letter state code (e.g., CA, TX, WA). Leave empty if unknown.",
                                    max_chars=2,
                                    default=""
                                )
                            },
                            use_container_width=True,
                            hide_index=True,
                            num_rows="fixed"
                        )

                        # Check if any clubs in the table are multi-state clubs
                        multi_state_clubs_in_table = []
                        if 'multi_state_clubs_info' in st.session_state and st.session_state.multi_state_clubs_info:
                            for club_name in club_df['Club Name'].tolist():
                                if club_name in st.session_state.multi_state_clubs_info:
                                    multi_state_clubs_in_table.append(club_name)

                        if multi_state_clubs_in_table:
                            st.warning(f"⚠️ **Warning:** The following clubs span multiple states: {', '.join(multi_state_clubs_in_table)}. "
                                      f"Review these clubs in the 'Clubs Spanning Multiple States' section above before bulk updating. "
                                      f"Bulk updates will apply the same state code to ALL teams for a club.")

                        # Bulk update button
                        if st.button("🚀 Apply State Codes to All Teams", type="primary", use_container_width=True):
                            updates_to_apply = edited_club_df[
                                (edited_club_df['State Code'].notna()) &
                                (edited_club_df['State Code'].str.strip() != '') &
                                (edited_club_df['State Code'].str.len() == 2)
                            ]

                            if updates_to_apply.empty:
                                st.warning("⚠️ No valid state codes to apply. Please enter 2-letter state codes.")
                            else:
                                with st.spinner(f"Updating teams for {len(updates_to_apply)} clubs..."):
                                    updated_count = 0
                                    error_count = 0

                                    for _, row in updates_to_apply.iterrows():
                                        club_name = row['Club Name']
                                        state_code = row['State Code'].strip().upper()

                                        # Validate state code
                                        if state_code not in STATE_CODE_TO_NAME:
                                            st.warning(f"⚠️ Invalid state code '{state_code}' for {club_name}. Skipping.")
                                            error_count += 1
                                            continue

                                        state_name = STATE_CODE_TO_NAME[state_code]

                                        try:
                                            # Find all teams with this club name that are missing state codes
                                            teams_to_update = filtered_df[
                                                (filtered_df['club_name'] == club_name) &
                                                (filtered_df['state_code'].isna())
                                            ]

                                            if teams_to_update.empty:
                                                continue

                                            team_ids = teams_to_update['team_id_master'].tolist()

                                            # Update in batches
                                            batch_size = 100
                                            for i in range(0, len(team_ids), batch_size):
                                                batch = team_ids[i:i + batch_size]
                                                result = db.table('teams').update({
                                                    'state_code': state_code,
                                                    'state': state_name
                                                }).in_('team_id_master', batch).execute()

                                                updated_count += len(batch)

                                        except Exception as e:
                                            st.error(f"Error updating {club_name}: {e}")
                                            error_count += len(teams_to_update)

                                    if updated_count > 0:
                                        st.success(f"✅ Successfully updated {updated_count} teams with state codes!")
                                        time.sleep(1)
                                        st.rerun()
                                    else:
                                        st.info("No teams were updated. They may have already been updated.")

                                    if error_count > 0:
                                        st.warning(f"⚠️ {error_count} teams had errors during update.")

                        st.info("💡 **Tip:** Enter state codes in the table above, then click 'Apply State Codes to All Teams' to bulk update all teams for each club!")

                    # ============================================================================
                    # INDIVIDUAL TEAM STATE CODE EDITOR - Enhanced for multi-state clubs
                    # ============================================================================
                    st.divider()
                    st.subheader("🔧 Individual Team State Code Editor")
                    st.markdown("""
                    **For clubs with teams in multiple states** (like Sting Soccer Club), use this section to:
                    1. Select a club and see ALL teams missing state codes
                    2. Filter teams by name, age group, or gender
                    3. Use **Quick Assign** to set the same state code for multiple selected teams
                    4. Review all pending changes before saving
                    """)

                    # Initialize session state for individual team editor
                    if 'individual_editor_club' not in st.session_state:
                        st.session_state.individual_editor_club = None
                    if 'pending_state_changes' not in st.session_state:
                        st.session_state.pending_state_changes = {}  # {team_id: {'state_code': XX, 'team_name': YY}}
                    if 'selected_teams_for_quick_assign' not in st.session_state:
                        st.session_state.selected_teams_for_quick_assign = set()

                    # Get ALL clubs with missing state codes (not just top 20)
                    all_clubs_missing = filtered_df['club_name'].dropna().value_counts()

                    if not all_clubs_missing.empty:
                        # Club selector with search
                        col1, col2, col3 = st.columns([2, 1, 1])

                        with col1:
                            # Create club options with team count
                            club_options_with_count = [''] + [f"{club} ({count} teams)" for club, count in all_clubs_missing.items()]
                            club_names_only = [''] + all_clubs_missing.index.tolist()

                            default_idx = 0
                            if st.session_state.individual_editor_club and st.session_state.individual_editor_club in club_names_only:
                                default_idx = club_names_only.index(st.session_state.individual_editor_club)

                            selected_club_display = st.selectbox(
                                "🔍 Select Club to Edit Teams",
                                options=club_options_with_count,
                                index=default_idx,
                                key="individual_club_selector",
                                help="Select a club to view and edit state codes for all its teams"
                            )

                            # Extract actual club name from display string
                            if selected_club_display:
                                selected_individual_club = selected_club_display.rsplit(' (', 1)[0]
                                st.session_state.individual_editor_club = selected_individual_club
                            else:
                                st.session_state.individual_editor_club = None

                        with col2:
                            if st.session_state.individual_editor_club:
                                if st.button("🔄 Clear Selection", key="clear_individual_club", use_container_width=True):
                                    st.session_state.individual_editor_club = None
                                    st.session_state.pending_state_changes = {}
                                    st.session_state.selected_teams_for_quick_assign = set()
                                    st.rerun()

                        with col3:
                            if st.session_state.pending_state_changes:
                                if st.button("🗑️ Clear All Changes", key="clear_pending_changes", use_container_width=True):
                                    st.session_state.pending_state_changes = {}
                                    st.rerun()

                        # Show teams for selected club
                        if st.session_state.individual_editor_club:
                            selected_club_name = st.session_state.individual_editor_club

                            # Check if this is a multi-state club
                            is_multi_state = False
                            multi_state_info = None
                            if 'multi_state_clubs_info' in st.session_state and selected_club_name in st.session_state.multi_state_clubs_info:
                                is_multi_state = True
                                multi_state_info = st.session_state.multi_state_clubs_info[selected_club_name]
                                st.warning(f"⚠️ **Multi-State Club:** {selected_club_name} has teams in {len(multi_state_info['states'])} states: {', '.join(multi_state_info['states'])}")

                            # Fetch all teams missing state codes for this club
                            with st.spinner(f"Loading teams for {selected_club_name}..."):
                                try:
                                    club_teams_result = execute_with_retry(
                                        lambda: db.table('teams').select(
                                            'team_id_master, team_name, club_name, age_group, gender, state, state_code'
                                        ).eq('club_name', selected_club_name).is_('state_code', 'null'),
                                        max_retries=3,
                                        base_delay=2.0
                                    )
                                    club_teams_df = pd.DataFrame(club_teams_result.data) if club_teams_result.data else pd.DataFrame()

                                    if not club_teams_df.empty:
                                        st.markdown(f"### 📋 {selected_club_name} - {len(club_teams_df)} teams missing state codes")

                                        # Filtering options
                                        st.markdown("#### 🔍 Filter Teams")
                                        filter_col1, filter_col2, filter_col3 = st.columns(3)

                                        with filter_col1:
                                            team_name_filter = st.text_input(
                                                "Team Name Contains",
                                                key="team_name_filter",
                                                placeholder="e.g., 'Elite', '2012', 'Boys'",
                                                help="Filter teams by name (case-insensitive)"
                                            )

                                        with filter_col2:
                                            age_groups = ['All'] + sorted(club_teams_df['age_group'].dropna().unique().tolist())
                                            age_filter = st.selectbox("Age Group", age_groups, key="age_filter_individual")

                                        with filter_col3:
                                            gender_options = ['All', 'Male', 'Female']
                                            gender_filter = st.selectbox("Gender", gender_options, key="gender_filter_individual")

                                        # Apply filters
                                        display_df = club_teams_df.copy()
                                        if team_name_filter:
                                            display_df = display_df[display_df['team_name'].str.contains(team_name_filter, case=False, na=False)]
                                        if age_filter != 'All':
                                            display_df = display_df[display_df['age_group'] == age_filter]
                                        if gender_filter != 'All':
                                            display_df = display_df[display_df['gender'] == gender_filter]

                                        st.info(f"Showing **{len(display_df)}** of {len(club_teams_df)} teams (after filters)")

                                        # Quick Assign Section
                                        st.markdown("#### ⚡ Quick Assign State Code")
                                        st.markdown("Select teams below, then assign a state code to all selected teams at once.")

                                        quick_col1, quick_col2, quick_col3 = st.columns([2, 1, 1])

                                        with quick_col1:
                                            quick_state_code = st.selectbox(
                                                "State Code to Assign",
                                                options=[''] + sorted(STATE_CODE_TO_NAME.keys()),
                                                key="quick_assign_state",
                                                help="Select a state code to apply to selected teams"
                                            )

                                        with quick_col2:
                                            if quick_state_code:
                                                st.markdown(f"**{STATE_CODE_TO_NAME[quick_state_code]}**")

                                        with quick_col3:
                                            select_all_filtered = st.button(
                                                f"☑️ Select All {len(display_df)}",
                                                key="select_all_filtered",
                                                help="Add all filtered teams to selection"
                                            )
                                            if select_all_filtered:
                                                for team_id in display_df['team_id_master'].tolist():
                                                    st.session_state.selected_teams_for_quick_assign.add(str(team_id))
                                                st.rerun()

                                        # Apply quick assign
                                        quick_assign_col1, quick_assign_col2 = st.columns([1, 1])
                                        with quick_assign_col1:
                                            selected_count = len(st.session_state.selected_teams_for_quick_assign)
                                            if st.button(
                                                f"🎯 Apply {quick_state_code} to {selected_count} Selected Teams",
                                                key="apply_quick_assign",
                                                disabled=not quick_state_code or selected_count == 0,
                                                type="primary"
                                            ):
                                                for team_id in st.session_state.selected_teams_for_quick_assign:
                                                    team_row = club_teams_df[club_teams_df['team_id_master'] == team_id]
                                                    if not team_row.empty:
                                                        team_name = team_row['team_name'].iloc[0]
                                                        st.session_state.pending_state_changes[team_id] = {
                                                            'state_code': quick_state_code,
                                                            'team_name': team_name
                                                        }
                                                st.session_state.selected_teams_for_quick_assign = set()
                                                st.rerun()

                                        with quick_assign_col2:
                                            if st.button("🔲 Clear Selection", key="clear_selection"):
                                                st.session_state.selected_teams_for_quick_assign = set()
                                                st.rerun()

                                        # Team selection table
                                        st.markdown("#### 📝 Select Teams")

                                        # Build display data with selection checkboxes and pending status
                                        teams_for_display = []
                                        for _, row in display_df.iterrows():
                                            team_id = str(row['team_id_master'])
                                            is_selected = team_id in st.session_state.selected_teams_for_quick_assign
                                            pending_change = st.session_state.pending_state_changes.get(team_id)

                                            teams_for_display.append({
                                                'Select': is_selected,
                                                'Team ID': team_id,
                                                'Team Name': row['team_name'],
                                                'Age Group': row['age_group'],
                                                'Gender': row['gender'],
                                                'Pending State': pending_change['state_code'] if pending_change else '',
                                                'Current State': row['state'] if pd.notna(row['state']) else ''
                                            })

                                        teams_edit_df = pd.DataFrame(teams_for_display)

                                        # Use data_editor for selection
                                        edited_selection = st.data_editor(
                                            teams_edit_df,
                                            column_config={
                                                'Select': st.column_config.CheckboxColumn(
                                                    'Select',
                                                    help="Check to include in Quick Assign",
                                                    default=False
                                                ),
                                                'Team ID': st.column_config.TextColumn('Team ID', disabled=True, width="small"),
                                                'Team Name': st.column_config.TextColumn('Team Name', disabled=True),
                                                'Age Group': st.column_config.TextColumn('Age', disabled=True, width="small"),
                                                'Gender': st.column_config.TextColumn('Gender', disabled=True, width="small"),
                                                'Pending State': st.column_config.TextColumn(
                                                    'Pending',
                                                    disabled=True,
                                                    width="small",
                                                    help="State code pending save"
                                                ),
                                                'Current State': st.column_config.TextColumn('Current', disabled=True, width="small")
                                            },
                                            use_container_width=True,
                                            hide_index=True,
                                            num_rows="fixed",
                                            height=400,
                                            key=f"team_selection_{selected_club_name}"
                                        )

                                        # Update selections based on checkboxes
                                        new_selections = set()
                                        for _, row in edited_selection.iterrows():
                                            if row['Select']:
                                                new_selections.add(row['Team ID'])

                                        if new_selections != st.session_state.selected_teams_for_quick_assign:
                                            st.session_state.selected_teams_for_quick_assign = new_selections

                                        # Pending Changes Summary
                                        if st.session_state.pending_state_changes:
                                            st.divider()
                                            st.markdown("#### 📊 Pending Changes Summary")

                                            # Group by state code
                                            state_groups = {}
                                            for team_id, change in st.session_state.pending_state_changes.items():
                                                sc = change['state_code']
                                                if sc not in state_groups:
                                                    state_groups[sc] = []
                                                state_groups[sc].append(change['team_name'])

                                            # Display summary
                                            summary_cols = st.columns(min(len(state_groups), 4))
                                            for idx, (state_code, team_names) in enumerate(state_groups.items()):
                                                col_idx = idx % len(summary_cols)
                                                with summary_cols[col_idx]:
                                                    state_name = STATE_CODE_TO_NAME.get(state_code, state_code)
                                                    st.metric(f"{state_code} ({state_name})", f"{len(team_names)} teams")

                                            st.info(f"**Total: {len(st.session_state.pending_state_changes)} teams** will be updated")

                                            # Show detailed pending changes
                                            with st.expander("📋 View All Pending Changes", expanded=False):
                                                pending_list = []
                                                for team_id, change in st.session_state.pending_state_changes.items():
                                                    pending_list.append({
                                                        'Team Name': change['team_name'],
                                                        'State Code': change['state_code'],
                                                        'State Name': STATE_CODE_TO_NAME.get(change['state_code'], '')
                                                    })
                                                pending_df = pd.DataFrame(pending_list)
                                                pending_df = pending_df.sort_values(['State Code', 'Team Name'])
                                                st.dataframe(pending_df, use_container_width=True, hide_index=True)

                                            # Remove individual changes
                                            remove_state = st.selectbox(
                                                "Remove pending changes by state:",
                                                options=[''] + list(state_groups.keys()),
                                                key="remove_state_group"
                                            )
                                            if remove_state and st.button(f"🗑️ Remove All {remove_state} Changes", key="remove_state_changes"):
                                                teams_to_remove = [tid for tid, change in st.session_state.pending_state_changes.items()
                                                                   if change['state_code'] == remove_state]
                                                for tid in teams_to_remove:
                                                    del st.session_state.pending_state_changes[tid]
                                                st.rerun()

                                            # Save Changes Button
                                            st.divider()
                                            if st.button(
                                                f"💾 Save All {len(st.session_state.pending_state_changes)} Changes to Database",
                                                type="primary",
                                                use_container_width=True,
                                                key="save_all_pending_changes"
                                            ):
                                                with st.spinner(f"Updating {len(st.session_state.pending_state_changes)} teams..."):
                                                    updated_count = 0
                                                    error_count = 0
                                                    errors = []

                                                    # Group updates by state code for potential batch optimization
                                                    for team_id, change in st.session_state.pending_state_changes.items():
                                                        state_code = change['state_code']
                                                        team_name = change['team_name']

                                                        if state_code not in STATE_CODE_TO_NAME:
                                                            errors.append(f"Invalid state code '{state_code}' for {team_name}")
                                                            error_count += 1
                                                            continue

                                                        state_name = STATE_CODE_TO_NAME[state_code]

                                                        try:
                                                            result = db.table('teams').update({
                                                                'state_code': state_code,
                                                                'state': state_name
                                                            }).eq('team_id_master', team_id).execute()

                                                            if result.data:
                                                                updated_count += 1
                                                            else:
                                                                errors.append(f"No data returned for {team_name}")
                                                                error_count += 1
                                                        except Exception as e:
                                                            errors.append(f"Error updating {team_name}: {str(e)}")
                                                            error_count += 1

                                                    if updated_count > 0:
                                                        st.success(f"✅ Successfully updated {updated_count} teams!")
                                                        st.session_state.pending_state_changes = {}
                                                        st.session_state.selected_teams_for_quick_assign = set()
                                                        if error_count > 0:
                                                            st.warning(f"⚠️ {error_count} teams had errors")
                                                        time.sleep(1.5)
                                                        st.rerun()
                                                    else:
                                                        st.error(f"❌ Failed to update any teams. {error_count} errors occurred.")
                                                        if errors:
                                                            with st.expander("View Error Details"):
                                                                for err in errors[:20]:
                                                                    st.text(err)
                                        else:
                                            st.info("💡 **No pending changes.** Select teams above and use Quick Assign to add state codes.")

                                    else:
                                        st.success(f"✅ **{selected_club_name}** has no teams missing state codes!")

                                except Exception as e:
                                    st.error(f"Error loading teams: {e}")
                                    import traceback
                                    with st.expander("View Error Details"):
                                        st.code(traceback.format_exc())
                    else:
                        st.info("No clubs with teams missing state codes found.")
            else:
                st.success("🎉 All teams have state codes! No action needed.")

        except Exception as e:
            st.error(f"Error loading teams without state codes: {e}")
            import traceback
            with st.expander("View Error Details"):
                st.code(traceback.format_exc())

# ============================================================================
# TEAM MERGE MANAGER SECTION
# ============================================================================
elif section == "🔀 Team Merge Manager":
    st.header("Team Merge Manager")
    st.markdown("Merge duplicate teams and view AI-powered merge suggestions")

    db = get_database()

    if not db:
        st.error("Database connection required for Team Merge Manager")
    else:
        # Create tabs for different operations
        merge_tab, suggestions_tab, history_tab = st.tabs([
            "🔗 Manual Merge",
            "💡 AI Suggestions",
            "📜 Merge History"
        ])

        # ========================
        # TAB 1: Manual Merge
        # ========================
        with merge_tab:
            st.subheader("Merge Duplicate Teams")
            st.markdown("""
            Select two teams to merge. The **deprecated team** will be hidden from rankings,
            and all references will resolve to the **canonical team**.

            > **Note:** This is reversible. No game data is modified - only lookup mappings are created.
            """)

            # User email for audit
            merge_user_email = st.text_input("Your Email (for audit)", key="merge_email")

            # Age, Gender, and State filters to narrow down team selection
            st.markdown("##### Filter Teams")
            filter_col1, filter_col2, filter_col3 = st.columns(3)

            with filter_col1:
                manual_age_filter = st.selectbox(
                    "Age Group",
                    options=[""] + [f"u{i}" for i in range(8, 20)],
                    key="manual_merge_age"
                )

            with filter_col2:
                manual_gender_filter = st.selectbox(
                    "Gender",
                    options=["", "Male", "Female"],
                    key="manual_merge_gender"
                )

            with filter_col3:
                # Common US state codes for youth soccer
                state_codes = ["", "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
                              "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
                              "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
                              "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
                              "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC"]
                manual_state_filter = st.selectbox(
                    "State (optional)",
                    options=state_codes,
                    key="manual_merge_state"
                )

            # Only show team selection if required filters are set
            if not manual_age_filter or not manual_gender_filter:
                st.info("👆 Select age group and gender above to see teams")
                deprecated_team_id = None
                canonical_team_id = None
                all_teams = []
                team_options = {}
            else:
                # Fetch filtered teams
                try:
                    age_num = manual_age_filter.lower().replace('u', '')
                    query = db.table('teams') \
                        .select('team_id_master, team_name, club_name, state_code, age_group, gender') \
                        .eq('is_deprecated', False) \
                        .eq('gender', manual_gender_filter) \
                        .or_(f"age_group.eq.{age_num},age_group.eq.u{age_num},age_group.eq.U{age_num}")

                    # Add state filter if selected
                    if manual_state_filter:
                        query = query.eq('state_code', manual_state_filter)

                    all_teams = fetch_all_rows(query.order('team_name'))

                    filter_desc = f"{manual_age_filter} {manual_gender_filter}"
                    if manual_state_filter:
                        filter_desc += f" in {manual_state_filter}"

                    if not all_teams:
                        st.warning(f"No teams found for {filter_desc}")
                        team_options = {}
                    else:
                        st.success(f"Found {len(all_teams)} teams for {filter_desc}")

                        # Create team options with more detail. Teams that are exact
                        # duplicates share a label, so disambiguate those with the team
                        # ID - otherwise only one of them is selectable.
                        from collections import Counter

                        label_counts = Counter(
                            f"{t['team_name']} ({t.get('club_name', 'N/A')}) - {t.get('state_code', '??')}"
                            for t in all_teams
                        )
                        team_options = {}
                        for t in all_teams:
                            label = f"{t['team_name']} ({t.get('club_name', 'N/A')}) - {t.get('state_code', '??')}"
                            if label_counts[label] > 1:
                                label = f"{label} [{t['team_id_master'][:8]}]"
                            team_options[label] = t['team_id_master']

                except Exception as e:
                    st.error(f"Failed to load teams: {e}")
                    all_teams = []
                    team_options = {}

                # Team selection columns
                col1, col2 = st.columns(2)

                with col1:
                    st.markdown("##### Team to Deprecate (will be hidden)")

                    if team_options:
                        deprecated_selection = st.selectbox(
                            "Select duplicate team to deprecate",
                            options=[""] + list(team_options.keys()),
                            key="deprecated_team"
                        )
                        deprecated_team_id = team_options.get(deprecated_selection) if deprecated_selection else None
                    else:
                        deprecated_team_id = None

                with col2:
                    st.markdown("##### Canonical Team (keep this one)")

                    if team_options and deprecated_team_id:
                        # Filter out the deprecated team from options
                        canonical_options = {k: v for k, v in team_options.items() if v != deprecated_team_id}
                        canonical_selection = st.selectbox(
                            "Select team to keep",
                            options=[""] + list(canonical_options.keys()),
                            key="canonical_team"
                        )
                        canonical_team_id = canonical_options.get(canonical_selection) if canonical_selection else None
                    else:
                        if not deprecated_team_id and team_options:
                            st.info("Select a team to deprecate first")
                        canonical_team_id = None

            # Merge reason
            merge_reason = st.text_input("Reason for merge (optional)", key="merge_reason")

            # Execute merge button
            if st.button("🔗 Execute Merge", type="primary", disabled=not (deprecated_team_id and canonical_team_id and merge_user_email)):
                try:
                    result = execute_with_retry(
                        lambda: db.rpc('execute_team_merge', {
                            'p_deprecated_team_id': deprecated_team_id,
                            'p_canonical_team_id': canonical_team_id,
                            'p_merged_by': merge_user_email,
                            'p_merge_reason': merge_reason or None
                        })
                    )

                    # Parse RPC response - Supabase wraps JSONB in weird ways
                    response = result.data

                    # Unwrap list if needed
                    if isinstance(response, list) and len(response) > 0:
                        response = response[0]

                    # Check if success is buried in 'details' field (Supabase JSONB quirk)
                    if isinstance(response, dict) and 'details' in response:
                        details_str = str(response.get('details', ''))

                        # Check for success pattern (handle various quote styles and spacing)
                        import re
                        success_match = re.search(r'success["\']?\s*:\s*true', details_str, re.IGNORECASE)

                        if success_match:
                            # Extract the message from details
                            msg_match = re.search(r'message["\']?\s*:\s*["\']([^"\']+)["\']', details_str)
                            if msg_match:
                                st.success(f"✅ {msg_match.group(1)}")
                            else:
                                st.success("✅ Merge completed successfully!")
                            # Don't show balloons for already-merged case
                            if 'already_merged' not in details_str.lower():
                                st.balloons()
                        elif re.search(r'success["\']?\s*:\s*false', details_str, re.IGNORECASE):
                            # Extract error message
                            err_match = re.search(r'error["\']?\s*:\s*["\']([^"\']+)["\']', details_str)
                            if err_match:
                                st.error(f"❌ Merge failed: {err_match.group(1)}")
                            else:
                                st.error("❌ Merge failed - check details")
                        else:
                            # Unknown response but might have worked - check database
                            st.warning("⚠️ Merge may have completed - please verify in database")
                    elif isinstance(response, dict) and 'success' in response:
                        # Direct response (no wrapper)
                        if response.get('success'):
                            if response.get('already_merged'):
                                st.success(f"✅ {response.get('message', 'Team is already merged')}")
                            else:
                                merge_id = response.get('merge_id', 'unknown')
                                games_affected = response.get('games_affected', 0)
                                aliases_updated = response.get('aliases_updated', 0)
                                cascaded_teams = response.get('cascaded_teams', 0)
                                st.success(f"✅ Successfully merged teams! Merge ID: {merge_id}")
                                stats_msg = f"📊 Games affected: {games_affected} | Aliases updated: {aliases_updated}"
                                if cascaded_teams > 0:
                                    stats_msg += f" | Cascaded merges: {cascaded_teams}"
                                st.info(stats_msg)
                                st.balloons()
                        else:
                            st.error(f"❌ Merge failed: {response.get('error', 'Unknown error')}")
                    else:
                        st.warning(f"Unexpected response format: {response}")

                except Exception as e:
                    st.error(f"❌ Merge failed: {e}")

        # ========================
        # TAB 2: AI Suggestions
        # ========================
        with suggestions_tab:
            st.subheader("AI-Powered Merge Suggestions")

            # Show success message if we just merged
            if 'last_merge_success' in st.session_state and st.session_state.last_merge_success:
                st.success(st.session_state.last_merge_success)
                st.session_state.last_merge_success = None

            st.markdown("""
            Find potential duplicate teams using multiple signals:
            - **Name Similarity (55%)** - Fuzzy name matching (penalizes Roman numeral differences)
            - **Club Match (30%)** - Same club name
            - **Geography (15%)** - Same state
            - **Opponent Overlap (+10% bonus)** - Shared opponents confirm duplicates
            """)

            # Initialize session state for dismissed suggestions
            if 'dismissed_suggestions' not in st.session_state:
                st.session_state.dismissed_suggestions = set()

            # User email for merges (required for one-click merge)
            merge_email = st.text_input("Your Email (required for merging)", key="suggestion_merge_email")

            # Filters
            filter_row1 = st.columns(4)

            with filter_row1[0]:
                age_filter = st.selectbox(
                    "Age Group",
                    options=[""] + [f"u{i}" for i in range(8, 20)],
                    key="suggest_age"
                )

            with filter_row1[1]:
                gender_filter = st.selectbox(
                    "Gender",
                    options=["", "Male", "Female"],
                    key="suggest_gender"
                )

            with filter_row1[2]:
                # State filter (optional)
                state_codes = ["", "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
                              "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
                              "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
                              "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
                              "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC"]
                state_filter = st.selectbox(
                    "State (optional)",
                    options=state_codes,
                    key="suggest_state"
                )

            with filter_row1[3]:
                min_confidence = st.slider(
                    "Min Confidence",
                    min_value=0.3,
                    max_value=0.9,
                    value=0.5,
                    step=0.1,
                    key="suggest_confidence"
                )

            # Helper functions for improved analysis
            def extract_roman_numeral(name):
                """Extract Roman numerals from team name (I, II, III, IV, V, etc.)"""
                import re
                # Match Roman numerals at word boundaries
                pattern = r'\b(I{1,3}|IV|V|VI{0,3}|IX|X)\b'
                match = re.search(pattern, name.upper())
                return match.group(1) if match else None

            def has_roman_numeral_difference(name_a, name_b):
                """Check if two names differ by Roman numeral (likely different squads)

                Catches cases like:
                - 'Team II' vs 'Team III' (both have numerals, different)
                - 'Team' vs 'Team II' (one has numeral, one doesn't)
                """
                import re
                roman_a = extract_roman_numeral(name_a)
                roman_b = extract_roman_numeral(name_b)

                # Case 1: Both have Roman numerals but they're different
                # Case 2: One has a Roman numeral, the other doesn't
                if roman_a != roman_b:
                    # Remove Roman numerals and compare base names
                    pattern = r'\b(I{1,3}|IV|V|VI{0,3}|IX|X)\b'
                    base_a = re.sub(pattern, '', name_a.upper()).strip()
                    base_b = re.sub(pattern, '', name_b.upper()).strip()
                    # Clean up extra spaces
                    base_a = ' '.join(base_a.split())
                    base_b = ' '.join(base_b.split())
                    # If base names are very similar, they're different squads (NOT duplicates)
                    if calculate_similarity(base_a.lower(), base_b.lower()) > 0.85:
                        return True
                return False

            # ── Division / location / structural distinction detection ──
            # Mirrors the logic in find_fuzzy_duplicate_teams.py to prevent
            # suggesting merges for teams that differ only by division tier
            # (HD vs AD), location branch (SEV vs WV), or program level.
            DIVISION_CODES = frozenset({
                "hd", "ad", "ea",   # Higher Division, Academy Division, Elite Academy
            })
            LOCATION_CODES_DASH = frozenset({
                # AZ sub-regions
                "sev", "wv", "ev", "phx",
                # TX sub-regions
                "ctx", "ntx", "stx", "etx", "wtx",
                # CA sub-regions
                "sm", "av", "mv", "le", "hb", "nb", "lb", "oc", "ie", "sfv",
                # General location codes (within-club branches)
                "cp", "wc", "up", "rc", "go", "sl", "tw", "tt", "cy",
            })
            PROGRAM_CODES = frozenset({
                "ecnl", "ecrl", "npl", "ga", "rl", "dpl", "mls",
                "premier", "select", "elite", "academy", "classic",
                "next", "copa", "nal", "reserve", "fdl", "pre",
            })
            TEAM_COLORS = frozenset({
                "red", "blue", "white", "black", "gold", "grey", "gray",
                "green", "orange", "purple", "yellow", "navy", "maroon",
                "silver", "pink", "sky", "royal", "crimson",
            })
            DIRECTION_MAP = {
                "north": "north", "south": "south", "east": "east", "west": "west",
                "central": "central",
                "n": "north", "s": "south", "e": "east", "w": "west",
                "nw": "northwest", "ne": "northeast", "sw": "southwest", "se": "southeast",
            }
            NOISE_WORDS = frozenset({
                "fc", "sc", "sa", "ac", "cf", "fcs", "ysa",
                "soccer", "club", "futbol", "football", "youth",
                "boys", "girls", "the", "of", "and",
            })

            def _extract_structural_features(name, club_name=""):
                """Extract division codes, location codes, colors, directions, and programs from a team name."""
                import re as _re
                if not name:
                    return {"divisions": frozenset(), "locations": frozenset(),
                            "programs": frozenset(), "colors": frozenset(),
                            "directions": frozenset(), "squad_words": frozenset(),
                            "team_number": None}
                # Tokenize
                normalized = _re.sub(r"[-_./]", " ", name.lower())
                tokens = [w.strip("()[]'*") for w in normalized.split() if w.strip("()[]'*")]

                # Strip club name tokens (but keep programs)
                if club_name:
                    club_tokens = set(_re.sub(r"[-_./]", " ", club_name.lower()).split()) - NOISE_WORDS - PROGRAM_CODES
                    tokens = [t for t in tokens if t not in club_tokens]

                divisions = set()
                locations = set()
                programs = set()
                colors = set()
                directions = set()
                team_number = None
                classified = set()

                for idx, tok in enumerate(tokens):
                    if tok in DIVISION_CODES:
                        divisions.add(tok)
                        classified.add(idx)
                    elif tok in TEAM_COLORS:
                        colors.add(tok)
                        classified.add(idx)
                    elif tok in DIRECTION_MAP:
                        directions.add(DIRECTION_MAP[tok])
                        classified.add(idx)
                    elif tok in PROGRAM_CODES:
                        programs.add(tok)
                        classified.add(idx)
                    elif tok in LOCATION_CODES_DASH:
                        locations.add(tok)
                        classified.add(idx)
                    elif tok in NOISE_WORDS:
                        classified.add(idx)
                    elif _re.fullmatch(r"(i{1,3}|iv|v|vi{0,3})", tok):
                        team_number = tok
                        classified.add(idx)
                    elif _re.fullmatch(r"[1-9]|10", tok):
                        team_number = tok
                        classified.add(idx)

                # Classify age tokens
                _re.compile(r"\b(20\d{2})\b|'(\d{2})(?:/(\d{2}))?|\b[Uu]-?(\d{1,2})\b")
                for idx, tok in enumerate(tokens):
                    if idx in classified:
                        continue
                    if _re.fullmatch(r"(\d{1,4})u?[bgmf]|[bgmf](\d{1,4})u?|u(\d{1,2})[bgmf]", tok):
                        classified.add(idx)
                    elif _re.fullmatch(r"20\d{2}", tok) or _re.fullmatch(r"\d{2}/\d{2}", tok):
                        classified.add(idx)
                    elif _re.fullmatch(r"u-?\d{1,2}", tok):
                        classified.add(idx)
                    elif _re.fullmatch(r"\d+m?", tok):
                        classified.add(idx)

                # Remaining tokens → squad words or location codes (by length)
                squad_words = set()
                for idx, tok in enumerate(tokens):
                    if idx in classified or not tok:
                        continue
                    if not tok.isalpha() and not tok.isdigit() and len(tok) >= 2:
                        squad_words.add(tok)
                        continue
                    if not tok.isalpha():
                        continue
                    if len(tok) == 1:
                        squad_words.add(tok)
                    elif 2 <= len(tok) <= 3:
                        locations.add(tok)
                    elif len(tok) >= 4:
                        squad_words.add(tok)

                return {
                    "divisions": frozenset(divisions),
                    "locations": frozenset(locations),
                    "programs": frozenset(programs),
                    "colors": frozenset(colors),
                    "directions": frozenset(directions),
                    "squad_words": frozenset(squad_words),
                    "team_number": team_number,
                }

            def has_structural_difference(name_a, name_b, club_a="", club_b=""):
                """Return True if two team names differ by a structural feature
                (division code, location branch, color, direction, program, squad word,
                or team number) — meaning they are distinct teams, NOT duplicates."""
                fa = _extract_structural_features(name_a, club_a)
                fb = _extract_structural_features(name_b, club_b)
                # Any structural feature mismatch → different teams
                for key in ("divisions", "locations", "programs", "colors",
                            "directions", "squad_words", "team_number"):
                    if fa[key] != fb[key]:
                        return True
                return False

            def get_opponents(team_id, games_data):
                """Get set of opponent IDs for a team from games data"""
                opponents = set()
                for g in games_data:
                    if g.get('home_team_master_id') == team_id:
                        opp = g.get('away_team_master_id')
                        if opp:
                            opponents.add(opp)
                    elif g.get('away_team_master_id') == team_id:
                        opp = g.get('home_team_master_id')
                        if opp:
                            opponents.add(opp)
                return opponents

            def calculate_opponent_overlap(opponents_a, opponents_b):
                """Calculate Jaccard similarity of opponent sets"""
                if not opponents_a or not opponents_b:
                    return 0.0
                # Remove each other from opponent sets
                opponents_a = opponents_a.copy()
                opponents_b = opponents_b.copy()
                intersection = len(opponents_a & opponents_b)
                union = len(opponents_a | opponents_b)
                return intersection / union if union > 0 else 0.0

            def count_games_per_team(team_ids, games_data):
                """Count total games for each team from games data"""
                game_counts = {tid: 0 for tid in team_ids}
                for g in games_data:
                    home_id = g.get('home_team_master_id')
                    away_id = g.get('away_team_master_id')
                    if home_id in game_counts:
                        game_counts[home_id] += 1
                    if away_id in game_counts:
                        game_counts[away_id] += 1
                return game_counts

            # Button to trigger search - stores results in session state
            if st.button("🔍 Find Potential Duplicates", type="primary"):
                if not age_filter or not gender_filter:
                    st.warning("Please select both age group and gender")
                else:
                    with st.spinner("Analyzing teams for duplicates (including opponent overlap)..."):
                        try:
                            # Fetch teams in cohort
                            age_num = age_filter.lower().replace('u', '')
                            query = db.table('teams') \
                                .select('team_id_master, team_name, club_name, state_code') \
                                .eq('is_deprecated', False) \
                                .eq('gender', gender_filter) \
                                .or_(f"age_group.eq.{age_num},age_group.eq.u{age_num},age_group.eq.U{age_num}")

                            # Add state filter if selected
                            if state_filter:
                                query = query.eq('state_code', state_filter)

                            teams = fetch_all_rows(query)

                            # Build filter description for messages
                            filter_desc = f"{age_filter} {gender_filter}"
                            if state_filter:
                                filter_desc += f" in {state_filter}"

                            if len(teams) < 2:
                                st.session_state.suggestions = []
                                st.session_state.suggestions_message = f"Only {len(teams)} teams found for {filter_desc} - need at least 2 for comparison"
                            else:
                                st.info(f"Analyzing {len(teams)} {filter_desc} teams...")
                                progress_bar = st.progress(0)

                                # Fetch games for opponent overlap analysis
                                team_ids = [t['team_id_master'] for t in teams]

                                # Fetch all games involving these teams
                                st.text("Fetching game data for opponent analysis...")
                                all_games = []
                                batch_size = 50
                                for i in range(0, len(team_ids), batch_size):
                                    batch = team_ids[i:i+batch_size]
                                    # Home games
                                    home_result = execute_with_retry(
                                        lambda b=batch: db.table('games')
                                            .select('home_team_master_id, away_team_master_id, game_date')
                                            .in_('home_team_master_id', b)
                                    )
                                    all_games.extend(home_result.data or [])
                                    # Away games
                                    away_result = execute_with_retry(
                                        lambda b=batch: db.table('games')
                                            .select('home_team_master_id, away_team_master_id, game_date')
                                            .in_('away_team_master_id', b)
                                    )
                                    all_games.extend(away_result.data or [])
                                    progress_bar.progress(min(0.3, (i + batch_size) / len(team_ids) * 0.3))

                                # Build opponent sets for each team
                                st.text("Building opponent profiles and counting games...")
                                opponents_by_team = {}
                                for team_id in team_ids:
                                    opponents_by_team[team_id] = get_opponents(team_id, all_games)

                                # Count games per team
                                games_by_team = count_games_per_team(team_ids, all_games)

                                # Analyze pairs
                                st.text("Comparing team pairs...")
                                suggestions = []
                                total_pairs = len(teams) * (len(teams) - 1) // 2
                                pair_count = 0

                                for i, team_a in enumerate(teams):
                                    for team_b in teams[i+1:]:
                                        pair_count += 1
                                        if pair_count % 100 == 0:
                                            progress_bar.progress(0.3 + (pair_count / total_pairs) * 0.7)

                                        raw_name_a = team_a.get('team_name') or ''
                                        raw_name_b = team_b.get('team_name') or ''
                                        raw_club_a = team_a.get('club_name') or ''
                                        raw_club_b = team_b.get('club_name') or ''

                                        # Skip pairs that differ by division, location,
                                        # color, direction, program, or squad word —
                                        # these are distinct teams, not duplicates.
                                        if has_structural_difference(
                                            raw_name_a, raw_name_b,
                                            raw_club_a, raw_club_b
                                        ):
                                            continue

                                        name_a = raw_name_a.lower()
                                        name_b = raw_name_b.lower()
                                        club_a = raw_club_a.lower()
                                        club_b = raw_club_b.lower()
                                        state_a = team_a.get('state_code', '')
                                        state_b = team_b.get('state_code', '')

                                        # Check for Roman numeral difference (different squads)
                                        roman_diff = has_roman_numeral_difference(
                                            team_a.get('team_name', ''),
                                            team_b.get('team_name', '')
                                        )

                                        # Calculate signals
                                        name_sim = calculate_similarity(name_a, name_b)
                                        club_sim = calculate_similarity(club_a, club_b) if club_a and club_b else 0
                                        state_match = 1.0 if state_a == state_b else 0.0

                                        # Opponent overlap (most important signal)
                                        opponent_overlap = calculate_opponent_overlap(
                                            opponents_by_team.get(team_a['team_id_master'], set()),
                                            opponents_by_team.get(team_b['team_id_master'], set())
                                        )

                                        # Apply Roman numeral penalty
                                        roman_penalty = 0.5 if roman_diff else 1.0

                                        # Weighted score - name similarity is PRIMARY signal
                                        # Opponent overlap is a BONUS (true duplicates often have 0 overlap
                                        # because they ARE the same team, not opponents!)
                                        # Base weights: name=55%, club=30%, state=15% = 100%
                                        base_score = (
                                            0.55 * name_sim * roman_penalty +
                                            0.30 * club_sim +
                                            0.15 * state_match
                                        )

                                        # Opponent overlap as confirming bonus (up to +10%)
                                        # High overlap confirms they're likely duplicates
                                        overlap_bonus = 0.10 * opponent_overlap

                                        raw_score = min(1.0, base_score + overlap_bonus)

                                        # CRITICAL: Cap the final confidence at the name similarity
                                        # If names are only 85% similar, confidence should never exceed 85%
                                        # This prevents "Colorado EDGE Eagles" matching "Colorado EDGE Legends" at 100%
                                        score = min(raw_score, name_sim * roman_penalty)

                                        if score >= min_confidence:
                                            suggestion_key = f"{team_a['team_id_master']}_{team_b['team_id_master']}"

                                            # Skip if dismissed
                                            if suggestion_key in st.session_state.dismissed_suggestions:
                                                continue

                                            # Get game counts for merge direction recommendation
                                            games_a = games_by_team.get(team_a['team_id_master'], 0)
                                            games_b = games_by_team.get(team_b['team_id_master'], 0)

                                            suggestions.append({
                                                'key': suggestion_key,
                                                'team_a_id': team_a['team_id_master'],
                                                'team_a_name': team_a['team_name'],
                                                'team_a_club': team_a.get('club_name', ''),
                                                'team_a_games': games_a,
                                                'team_b_id': team_b['team_id_master'],
                                                'team_b_name': team_b['team_name'],
                                                'team_b_club': team_b.get('club_name', ''),
                                                'team_b_games': games_b,
                                                'confidence': score,
                                                'name_sim': name_sim,
                                                'club_sim': club_sim,
                                                'state_match': state_match,
                                                'opponent_overlap': opponent_overlap,
                                                'roman_diff': roman_diff
                                            })

                                progress_bar.progress(1.0)

                                # Sort by confidence
                                suggestions.sort(key=lambda x: x['confidence'], reverse=True)

                                # Store suggestions in session state for persistent display
                                st.session_state.suggestions = suggestions
                                if suggestions:
                                    st.session_state.suggestions_message = f"Found {len(suggestions)} potential duplicates"
                                else:
                                    st.session_state.suggestions_message = f"No potential duplicates found above {min_confidence:.0%} confidence"

                                # Rerun to display the suggestions outside the button block
                                st.rerun()

                        except Exception as e:
                            st.error(f"Error analyzing teams: {e}")
                            import traceback
                            st.code(traceback.format_exc())

            # ========================
            # DISPLAY SUGGESTIONS FROM SESSION STATE (persists across reruns)
            # ========================
            if 'suggestions' in st.session_state:
                # Show status message
                if 'suggestions_message' in st.session_state and st.session_state.suggestions_message:
                    if st.session_state.suggestions:
                        st.success(st.session_state.suggestions_message)
                    else:
                        st.info(st.session_state.suggestions_message)

                suggestions = st.session_state.suggestions

                if suggestions:
                    # Filter out dismissed suggestions on each render
                    suggestions = [s for s in suggestions if s['key'] not in st.session_state.dismissed_suggestions]

                    for idx, s in enumerate(suggestions[:30]):
                        # Color based on confidence and warnings
                        if s['roman_diff']:
                            confidence_color = "⚠️"  # Warning - likely different squads
                        elif s['confidence'] >= 0.8:
                            confidence_color = "🟢"
                        elif s['confidence'] >= 0.6:
                            confidence_color = "🟡"
                        else:
                            confidence_color = "🟠"

                        # Add warning text if Roman numeral difference detected
                        warning_text = " ⚠️ DIFFERENT SQUADS?" if s['roman_diff'] else ""

                        # Get game counts for header display
                        header_games_a = s.get('team_a_games', 0)
                        header_games_b = s.get('team_b_games', 0)
                        games_info = f" [{header_games_a}g ↔ {header_games_b}g]"

                        with st.expander(f"{confidence_color} {s['team_a_name']} ↔ {s['team_b_name']} ({s['confidence']:.0%} match){games_info}{warning_text}"):

                            # Warning banner for Roman numeral differences
                            if s['roman_diff']:
                                st.warning("⚠️ These teams have different Roman numerals (I, II, III, etc.) - likely different squads within the same club. NOT recommended to merge!")

                            # Get game counts with defaults for older cached suggestions
                            games_a = s.get('team_a_games', 0)
                            games_b = s.get('team_b_games', 0)

                            # Determine recommended merge direction based on game counts
                            if games_a > games_b:
                                recommended = "B→A"
                                rec_reason = f"Team A has more games ({games_a} vs {games_b})"
                            elif games_b > games_a:
                                recommended = "A→B"
                                rec_reason = f"Team B has more games ({games_b} vs {games_a})"
                            else:
                                recommended = None
                                rec_reason = "Equal game counts"

                            # Show recommendation banner if there's a clear winner
                            if recommended and not s['roman_diff']:
                                st.info(f"💡 **Recommended:** Merge **{recommended}** - {rec_reason}")

                            col1, col2 = st.columns(2)

                            with col1:
                                st.markdown(f"**Team A:** {s['team_a_name']}")
                                st.caption(f"Club: {s['team_a_club'] or 'N/A'}")
                                st.caption(f"ID: `{s['team_a_id'][:8]}...`")
                                # Show game count with visual indicator
                                if games_a >= games_b and games_a > 0:
                                    st.success(f"🎮 **{games_a} games**")
                                else:
                                    st.caption(f"🎮 {games_a} games")

                            with col2:
                                st.markdown(f"**Team B:** {s['team_b_name']}")
                                st.caption(f"Club: {s['team_b_club'] or 'N/A'}")
                                st.caption(f"ID: `{s['team_b_id'][:8]}...`")
                                # Show game count with visual indicator
                                if games_b >= games_a and games_b > 0:
                                    st.success(f"🎮 **{games_b} games**")
                                else:
                                    st.caption(f"🎮 {games_b} games")

                            st.divider()

                            st.markdown("**Signal Breakdown:**")
                            signal_cols = st.columns(4)
                            with signal_cols[0]:
                                st.metric("Opponent Overlap", f"{s['opponent_overlap']:.0%}")
                            with signal_cols[1]:
                                st.metric("Name Match", f"{s['name_sim']:.0%}")
                            with signal_cols[2]:
                                st.metric("Club Match", f"{s['club_sim']:.0%}")
                            with signal_cols[3]:
                                st.metric("Same State", "Yes" if s['state_match'] else "No")

                            st.divider()

                            # Action buttons
                            action_cols = st.columns(4)

                            with action_cols[0]:
                                # Capture values in default args to avoid closure issues
                                if st.button("🔗 Merge A→B", key=f"merge_ab_{idx}",
                                           disabled=not merge_email or s['roman_diff']):
                                    try:
                                        # Use values directly from suggestion dict
                                        result = execute_with_retry(
                                            lambda tid_a=s['team_a_id'], tid_b=s['team_b_id'], conf=s['confidence']: db.rpc('execute_team_merge', {
                                                'p_deprecated_team_id': tid_a,
                                                'p_canonical_team_id': tid_b,
                                                'p_merged_by': merge_email,
                                                'p_merge_reason': f"AI suggestion ({conf:.0%} confidence)"
                                            })
                                        )
                                        # Parse response - check for success in details or direct
                                        response = result.data
                                        if isinstance(response, list) and len(response) > 0:
                                            response = response[0]

                                        # Check if success is in 'details' field (Supabase JSONB quirk)
                                        import re
                                        details_str = str(response.get('details', '')) if isinstance(response, dict) else ''
                                        if re.search(r'success["\']?\s*:\s*true', details_str, re.IGNORECASE):
                                            st.session_state.dismissed_suggestions.add(s['key'])
                                            st.session_state.last_merge_success = f"✅ Merged! {s['team_a_name']} → {s['team_b_name']}"
                                            st.rerun()
                                        elif isinstance(response, dict) and response.get('success'):
                                            st.session_state.dismissed_suggestions.add(s['key'])
                                            st.session_state.last_merge_success = f"✅ Merged! {s['team_a_name']} → {s['team_b_name']}"
                                            st.rerun()
                                        else:
                                            # Extract error from details or response
                                            err_match = re.search(r'error["\']?\s*:\s*["\']([^"\']+)["\']', details_str)
                                            if err_match:
                                                err_msg = err_match.group(1)
                                            else:
                                                err_msg = response.get('error', 'Unknown error') if isinstance(response, dict) else 'Unknown error'
                                            st.error(f"❌ Merge failed: {err_msg}")
                                    except Exception as e:
                                        st.error(f"❌ Merge failed: {e}")

                            with action_cols[1]:
                                # Capture values in default args to avoid closure issues
                                if st.button("🔗 Merge B→A", key=f"merge_ba_{idx}",
                                           disabled=not merge_email or s['roman_diff']):
                                    try:
                                        result = execute_with_retry(
                                            lambda tid_a=s['team_a_id'], tid_b=s['team_b_id'], conf=s['confidence']: db.rpc('execute_team_merge', {
                                                'p_deprecated_team_id': tid_b,
                                                'p_canonical_team_id': tid_a,
                                                'p_merged_by': merge_email,
                                                'p_merge_reason': f"AI suggestion ({conf:.0%} confidence)"
                                            })
                                        )
                                        # Parse response - check for success in details or direct
                                        response = result.data
                                        if isinstance(response, list) and len(response) > 0:
                                            response = response[0]

                                        # Check if success is in 'details' field (Supabase JSONB quirk)
                                        import re
                                        details_str = str(response.get('details', '')) if isinstance(response, dict) else ''
                                        if re.search(r'success["\']?\s*:\s*true', details_str, re.IGNORECASE):
                                            st.session_state.dismissed_suggestions.add(s['key'])
                                            st.session_state.last_merge_success = f"✅ Merged! {s['team_b_name']} → {s['team_a_name']}"
                                            st.rerun()
                                        elif isinstance(response, dict) and response.get('success'):
                                            st.session_state.dismissed_suggestions.add(s['key'])
                                            st.session_state.last_merge_success = f"✅ Merged! {s['team_b_name']} → {s['team_a_name']}"
                                            st.rerun()
                                        else:
                                            # Extract error from details or response
                                            err_match = re.search(r'error["\']?\s*:\s*["\']([^"\']+)["\']', details_str)
                                            if err_match:
                                                err_msg = err_match.group(1)
                                            else:
                                                err_msg = response.get('error', 'Unknown error') if isinstance(response, dict) else 'Unknown error'
                                            st.error(f"❌ Merge failed: {err_msg}")
                                    except Exception as e:
                                        st.error(f"❌ Merge failed: {e}")

                            with action_cols[2]:
                                if st.button("❌ Not a Duplicate", key=f"dismiss_{idx}"):
                                    st.session_state.dismissed_suggestions.add(s['key'])
                                    st.rerun()

                            with action_cols[3]:
                                if not merge_email:
                                    st.caption("Enter email above to enable merge")

            # Show dismissed count
            if st.session_state.dismissed_suggestions:
                st.caption(f"📋 {len(st.session_state.dismissed_suggestions)} suggestions dismissed this session")
                if st.button("🔄 Reset Dismissed Suggestions"):
                    st.session_state.dismissed_suggestions = set()
                    st.rerun()

        # ========================
        # TAB 3: Merge History
        # ========================
        with history_tab:
            st.subheader("Recent Merge Activity")

            # Show success message if we just merged
            if 'last_merge_success' in st.session_state and st.session_state.last_merge_success:
                st.success(st.session_state.last_merge_success)
                st.session_state.last_merge_success = None

            try:
                # Fetch from team_merge_map (the actual merge records)
                history_result = execute_with_retry(
                    lambda: db.table('team_merge_map')
                        .select('*, deprecated_team:teams!team_merge_map_deprecated_team_id_fkey(team_name), canonical_team:teams!team_merge_map_canonical_team_id_fkey(team_name)')
                        .order('merged_at', desc=True)
                        .limit(50)
                )

                merges = history_result.data or []

                if merges:
                    st.info(f"Found {len(merges)} team merges")

                    for idx, merge in enumerate(merges):
                        deprecated_name = merge.get('deprecated_team', {}).get('team_name', 'Unknown') if merge.get('deprecated_team') else 'Unknown'
                        canonical_name = merge.get('canonical_team', {}).get('team_name', 'Unknown') if merge.get('canonical_team') else 'Unknown'

                        with st.expander(
                            f"~~{deprecated_name}~~ → **{canonical_name}**"
                        ):
                            col1, col2 = st.columns(2)

                            with col1:
                                st.markdown("**Deprecated Team**")
                                st.write(f"Name: {deprecated_name}")
                                st.write(f"ID: `{merge.get('deprecated_team_id', 'N/A')[:8]}...`")

                            with col2:
                                st.markdown("**Canonical Team**")
                                st.write(f"Name: {canonical_name}")
                                st.write(f"ID: `{merge.get('canonical_team_id', 'N/A')[:8]}...`")

                            st.divider()

                            st.write(f"**Merged by:** {merge.get('merged_by', 'N/A')}")
                            st.write(f"**Merged at:** {format_az(merge.get('merged_at')) or 'N/A'}")
                            st.write(f"**Reason:** {merge.get('merge_reason', 'No reason provided')}")

                            # Revert button
                            revert_email = st.text_input(
                                "Your email to revert",
                                key=f"revert_email_{idx}"
                            )

                            if st.button(
                                "⏪ Revert This Merge",
                                key=f"revert_{idx}",
                                disabled=not revert_email
                            ):
                                try:
                                    merge_id = merge.get('id')
                                    revert_result = execute_with_retry(
                                        lambda mid=merge_id: db.rpc('revert_team_merge', {
                                            'p_merge_id': mid,
                                            'p_reverted_by': revert_email,
                                            'p_revert_reason': 'Reverted via dashboard'
                                        })
                                    )
                                    st.session_state.last_merge_success = f"✅ Merge reverted: {deprecated_name} is now active again"
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"❌ Revert failed: {e}")
                else:
                    st.info("No team merges found yet. Use the Manual Merge or AI Suggestions tab to merge duplicate teams.")

            except Exception as e:
                st.error(f"Error loading merge history: {e}")
                import traceback
                st.code(traceback.format_exc())

# ============================================================================
# MANUAL TEAM EDIT SECTION
# ============================================================================
elif section == "✏️ Manual Team Edit":
    st.header("✏️ Manual Team Edit")
    st.markdown("**Look up any team and edit their information, aliases, and more**")

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        # Initialize session state for selected team
        if 'edit_selected_team' not in st.session_state:
            st.session_state.edit_selected_team = None

        # ========================
        # STEP 1: TEAM LOOKUP
        # ========================
        st.subheader("Step 1: Find a Team")

        # Search options in columns
        search_col1, search_col2, search_col3, search_col4 = st.columns([2, 2, 1, 1])

        with search_col1:
            search_name = st.text_input(
                "🔍 Search by Team Name or Club",
                placeholder="e.g., Barcelona FC, Legends Premier...",
                key="edit_search_name"
            )

        with search_col2:
            search_id = st.text_input(
                "🔑 Or Search by Team ID / Provider ID",
                placeholder="e.g., team_id_master or provider_team_id",
                key="edit_search_id"
            )

        with search_col3:
            search_age = st.selectbox(
                "Age Group",
                options=[""] + list(AGE_GROUPS.keys()),
                key="edit_search_age"
            )

        with search_col4:
            search_gender = st.selectbox(
                "Gender",
                options=["", "Male", "Female"],
                key="edit_search_gender"
            )

        # Search button
        if st.button("🔍 Search Teams", type="primary"):
            if not search_name and not search_id and not search_age and not search_gender:
                st.warning("Please enter a search term (name, ID) or select filters (age group, gender)")
            else:
                # Clear previous selection when doing a new search
                st.session_state.edit_selected_team = None
                with st.spinner("Searching..."):
                    try:
                        found_teams = []
                        select_fields = (
                            'team_id_master, provider_team_id, team_name, club_name, '
                            'age_group, gender, state_code, birth_year, is_deprecated, '
                            'created_at, updated_at, last_scraped_at, state, provider_id, '
                            'league, distinction, team_name_original'
                        )

                        # Search by ID first (exact match) - highest priority
                        if search_id:
                            search_id_clean = search_id.strip()

                            # Try team_id_master (UUID)
                            try:
                                id_result = execute_with_retry(
                                    lambda: db.table('teams').select(select_fields)
                                    .eq('team_id_master', search_id_clean).limit(10)
                                )
                                if id_result.data:
                                    found_teams.extend(id_result.data)
                            except Exception:
                                pass  # Invalid UUID format, skip

                            # Try provider_team_id (can be any string)
                            pid_result = execute_with_retry(
                                lambda: db.table('teams').select(select_fields)
                                .eq('provider_team_id', search_id_clean).limit(50)
                            )
                            if pid_result.data:
                                existing_ids = {t['team_id_master'] for t in found_teams}
                                for team in pid_result.data:
                                    if team['team_id_master'] not in existing_ids:
                                        found_teams.append(team)

                        # Search by name using database ILIKE (partial match)
                        if search_name:
                            search_term = search_name.strip()

                            # Build query with ILIKE for team_name
                            query = db.table('teams').select(select_fields)

                            # Use ilike for case-insensitive partial match
                            query = query.ilike('team_name', f'%{search_term}%')

                            # Apply filters
                            if search_age:
                                query = query.eq('age_group', search_age)
                            if search_gender:
                                query = query.eq('gender', search_gender)

                            name_result = execute_with_retry(lambda: query.order('team_name').limit(100))

                            if name_result.data:
                                existing_ids = {t['team_id_master'] for t in found_teams}
                                for team in name_result.data:
                                    if team['team_id_master'] not in existing_ids:
                                        # Calculate similarity for sorting
                                        team['_similarity'] = calculate_similarity(
                                            search_term.lower(),
                                            (team['team_name'] or '').lower()
                                        )
                                        found_teams.append(team)

                            # Also search by club_name
                            club_query = db.table('teams').select(select_fields)
                            club_query = club_query.ilike('club_name', f'%{search_term}%')

                            if search_age:
                                club_query = club_query.eq('age_group', search_age)
                            if search_gender:
                                club_query = club_query.eq('gender', search_gender)

                            club_result = execute_with_retry(lambda: club_query.order('team_name').limit(100))

                            if club_result.data:
                                existing_ids = {t['team_id_master'] for t in found_teams}
                                for team in club_result.data:
                                    if team['team_id_master'] not in existing_ids:
                                        team['_similarity'] = calculate_similarity(
                                            search_term.lower(),
                                            (team.get('club_name') or '').lower()
                                        )
                                        found_teams.append(team)

                            # Sort by similarity (best matches first)
                            found_teams.sort(key=lambda x: x.get('_similarity', 0), reverse=True)

                        # If only filters provided (no name or ID), fetch filtered results
                        elif not search_id and (search_age or search_gender):
                            query = db.table('teams').select(select_fields)

                            if search_age:
                                query = query.eq('age_group', search_age)
                            if search_gender:
                                query = query.eq('gender', search_gender)

                            filter_result = execute_with_retry(
                                lambda: query.eq('is_deprecated', False).order('team_name').limit(200)
                            )

                            if filter_result.data:
                                found_teams.extend(filter_result.data)

                        # Store results in session state
                        st.session_state.edit_search_results = found_teams[:100]

                        if not found_teams:
                            st.warning("No teams found matching your search criteria")

                    except Exception as e:
                        st.error(f"Search failed: {e}")
                        import traceback
                        with st.expander("View Error Details"):
                            st.code(traceback.format_exc())
                        st.session_state.edit_search_results = []

        # Display search results
        if 'edit_search_results' in st.session_state and st.session_state.edit_search_results:
            st.success(f"Found {len(st.session_state.edit_search_results)} teams")

            # Create a selection table
            results_df = pd.DataFrame([
                {
                    'Team Name': t['team_name'],
                    'Club': t.get('club_name', ''),
                    'Age': t.get('age_group', ''),
                    'Gender': t.get('gender', ''),
                    'State': t.get('state_code', ''),
                    'Deprecated': '⚠️' if t.get('is_deprecated') else '',
                    'ID': t['team_id_master']
                }
                for t in st.session_state.edit_search_results
            ])

            st.dataframe(results_df, use_container_width=True, hide_index=True)

            # Team selector
            team_options = {
                f"{t['team_name']} ({t.get('age_group', '?')} {t.get('gender', '?')}) - {t.get('club_name', 'N/A')}": t['team_id_master']
                for t in st.session_state.edit_search_results
            }

            select_col, button_col = st.columns([4, 1])

            with select_col:
                selected_team_label = st.selectbox(
                    "Select a team to edit:",
                    options=[""] + list(team_options.keys()),
                    key="edit_team_selector"
                )

            with button_col:
                st.write("")  # Spacing
                load_clicked = st.button("📂 Load Team", type="primary", use_container_width=True)

            if load_clicked and selected_team_label and selected_team_label in team_options:
                selected_team_id = team_options[selected_team_label]
                # Find the full team data
                selected_team = next(
                    (t for t in st.session_state.edit_search_results if t['team_id_master'] == selected_team_id),
                    None
                )
                if selected_team:
                    st.session_state.edit_selected_team = selected_team
                    st.rerun()
            elif load_clicked and not selected_team_label:
                st.warning("Please select a team from the dropdown first")

        # ========================
        # STEP 2: DISPLAY & EDIT TEAM
        # ========================
        if st.session_state.edit_selected_team:
            team = st.session_state.edit_selected_team
            st.divider()

            # Create tabs for different editing sections
            info_tab, aliases_tab, games_tab = st.tabs([
                "📋 Team Information",
                "🔗 Aliases & Mappings",
                "📊 Game History"
            ])

            # ========================
            # TAB 1: TEAM INFORMATION
            # ========================
            with info_tab:
                st.subheader(f"Editing: {team['team_name']}")

                # Status badges
                status_cols = st.columns(4)
                with status_cols[0]:
                    if team.get('is_deprecated'):
                        st.error("⚠️ DEPRECATED")
                    else:
                        st.success("✅ ACTIVE")
                with status_cols[1]:
                    st.caption("🆔 Team ID (click copy icon)")
                    st.code(team['team_id_master'], language=None)
                with status_cols[2]:
                    st.info(f"📅 Age: {team.get('age_group', 'N/A').upper()}")
                with status_cols[3]:
                    st.info(f"🏷️ Provider ID: {team.get('provider_team_id', 'N/A')}")

                st.markdown("---")

                # Editable fields in a form
                with st.form("edit_team_form"):
                    st.markdown("### Core Information")

                    edit_col1, edit_col2 = st.columns(2)

                    with edit_col1:
                        new_team_name = st.text_input(
                            "Team Name",
                            value=team.get('team_name', ''),
                            key="edit_team_name"
                        )
                        new_club_name = st.text_input(
                            "Club Name",
                            value=team.get('club_name', '') or '',
                            key="edit_club_name"
                        )

                        # League dropdown
                        league_options = [
                            "",  # Unaffiliated
                            "ECNL", "ECNL_RL", "MLS_NEXT_HD", "MLS_NEXT_AD",
                            "GA", "DPL", "NPL", "EA", "EA2", "NL", "ASPIRE"
                        ]
                        current_league = team.get('league', '') or ''
                        current_league_idx = league_options.index(current_league) if current_league in league_options else 0
                        new_league = st.selectbox(
                            "League",
                            options=league_options,
                            index=current_league_idx,
                            format_func=lambda x: x if x else "(Unaffiliated)",
                            key="edit_league"
                        )

                        new_state = st.text_input(
                            "State (Full Name)",
                            value=team.get('state', '') or '',
                            key="edit_state_full"
                        )

                    with edit_col2:
                        # State code dropdown
                        state_codes = ["", "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
                                      "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
                                      "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
                                      "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
                                      "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC"]
                        current_state_idx = state_codes.index(team.get('state_code', '')) if team.get('state_code', '') in state_codes else 0
                        new_state_code = st.selectbox(
                            "State Code",
                            options=state_codes,
                            index=current_state_idx,
                            key="edit_state_code"
                        )

                        # Age group - can change but be careful
                        age_options = list(AGE_GROUPS.keys())
                        current_age = team.get('age_group', '').lower()
                        current_age_idx = age_options.index(current_age) if current_age in age_options else 0
                        new_age_group = st.selectbox(
                            "Age Group",
                            options=age_options,
                            index=current_age_idx,
                            key="edit_age_group"
                        )

                        # Gender
                        gender_options = ["Male", "Female"]
                        current_gender_idx = gender_options.index(team.get('gender', 'Male')) if team.get('gender') in gender_options else 0
                        new_gender = st.selectbox(
                            "Gender",
                            options=gender_options,
                            index=current_gender_idx,
                            key="edit_gender"
                        )

                    st.markdown("### Metadata (Read-Only)")
                    meta_col1, meta_col2, meta_col3 = st.columns(3)

                    with meta_col1:
                        st.text_input("Team ID (Master)", value=team['team_id_master'], disabled=True)
                        st.text_input("Provider Team ID", value=team.get('provider_team_id', ''), disabled=True)

                    with meta_col2:
                        st.text_input("Birth Year", value=str(team.get('birth_year', '')), disabled=True)
                        st.text_input("Created At", value=format_az(team.get('created_at'), '%Y-%m-%d %H:%M:%S'), disabled=True)

                    with meta_col3:
                        st.text_input("Updated At", value=format_az(team.get('updated_at'), '%Y-%m-%d %H:%M:%S'), disabled=True)
                        st.text_input("Last Scraped", value=format_az(team.get('last_scraped_at'), '%Y-%m-%d %H:%M:%S'), disabled=True)

                    # Submit button
                    submitted = st.form_submit_button("💾 Save Changes", type="primary", use_container_width=True)

                    if submitted:
                        try:
                            # Prepare update data
                            update_data = {
                                'team_name': new_team_name.strip(),
                                'club_name': new_club_name.strip() if new_club_name else None,
                                'league': new_league if new_league else None,
                                'state': new_state.strip() if new_state else None,
                                'state_code': new_state_code if new_state_code else None,
                                'age_group': new_age_group,
                                'gender': new_gender,
                                'updated_at': datetime.now(timezone.utc).isoformat()
                            }

                            # Execute update
                            result = execute_with_retry(
                                lambda: db.table('teams').update(update_data).eq(
                                    'team_id_master', team['team_id_master']
                                )
                            )

                            st.success(f"✅ Successfully updated team: **{new_team_name}**")

                            # Update session state with new values
                            st.session_state.edit_selected_team.update(update_data)

                        except Exception as e:
                            st.error(f"❌ Failed to update team: {e}")
                            import traceback
                            with st.expander("View Error Details"):
                                st.code(traceback.format_exc())

                # Deprecation toggle (outside form for immediate action)
                st.markdown("---")
                st.markdown("### Team Status")

                if team.get('is_deprecated'):
                    st.warning("⚠️ This team is currently **DEPRECATED** (hidden from rankings)")
                    if st.button("🔄 Restore Team (Un-deprecate)", key="restore_team"):
                        try:
                            execute_with_retry(
                                lambda: db.table('teams').update({
                                    'is_deprecated': False,
                                    'updated_at': datetime.now(timezone.utc).isoformat()
                                }).eq('team_id_master', team['team_id_master'])
                            )
                            st.success("✅ Team restored!")
                            st.session_state.edit_selected_team['is_deprecated'] = False
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ Failed to restore: {e}")
                else:
                    st.success("✅ This team is **ACTIVE** (included in rankings)")
                    with st.expander("⚠️ Deprecate Team (Hide from Rankings)"):
                        st.warning("**Warning:** This will hide the team from all rankings. Use Team Merge Manager if you're merging duplicates.")
                        if st.button("⚠️ Deprecate This Team", type="secondary", key="deprecate_team"):
                            try:
                                execute_with_retry(
                                    lambda: db.table('teams').update({
                                        'is_deprecated': True,
                                        'updated_at': datetime.now(timezone.utc).isoformat()
                                    }).eq('team_id_master', team['team_id_master'])
                                )
                                st.success("Team deprecated")
                                st.session_state.edit_selected_team['is_deprecated'] = True
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Failed to deprecate: {e}")

            # ========================
            # TAB 2: ALIASES & MAPPINGS
            # ========================
            with aliases_tab:
                st.subheader("Aliases & Provider Mappings")
                st.markdown(f"**Team:** {team['team_name']} ({team.get('age_group', '').upper()} {team.get('gender', '')})")

                # Fetch existing aliases
                try:
                    aliases_result = execute_with_retry(
                        lambda: db.table('team_alias_map').select(
                            'id, provider_id, provider_team_id, match_confidence, match_method, '
                            'review_status, division, created_at'
                        ).eq('team_id_master', team['team_id_master']).order('created_at', desc=True)
                    )

                    # Get providers for display
                    providers_result = execute_with_retry(
                        lambda: db.table('providers').select('id, name, code')
                    )
                    providers_map = {p['id']: p for p in (providers_result.data or [])}

                    if aliases_result.data:
                        st.success(f"Found **{len(aliases_result.data)}** alias mappings")

                        # Display each alias with edit/delete options
                        for idx, alias in enumerate(aliases_result.data):
                            provider = providers_map.get(alias['provider_id'], {})
                            provider_name = provider.get('name', 'Unknown')

                            with st.expander(f"📎 {provider_name}: `{alias['provider_team_id']}`", expanded=idx == 0):
                                alias_col1, alias_col2 = st.columns(2)

                                with alias_col1:
                                    st.write(f"**Provider:** {provider_name}")
                                    st.write(f"**Provider Team ID:** `{alias['provider_team_id']}`")
                                    st.write(f"**Match Method:** {alias.get('match_method', 'N/A')}")

                                with alias_col2:
                                    st.write(f"**Confidence:** {alias.get('match_confidence', 0):.0%}")
                                    st.write(f"**Status:** {alias.get('review_status', 'N/A')}")
                                    if alias.get('division'):
                                        st.write(f"**Division:** {alias['division']}")
                                    st.write(f"**Created:** {format_az(alias.get('created_at'), '%Y-%m-%d')}")

                                # Edit alias
                                st.markdown("---")
                                edit_alias_col1, edit_alias_col2, edit_alias_col3 = st.columns([2, 2, 1])

                                with edit_alias_col1:
                                    new_provider_team_id = st.text_input(
                                        "Provider Team ID",
                                        value=alias['provider_team_id'],
                                        key=f"edit_alias_ptid_{alias['id']}"
                                    )

                                with edit_alias_col2:
                                    status_options = ['pending', 'approved', 'rejected', 'new_team']
                                    current_status_idx = status_options.index(alias.get('review_status', 'approved')) if alias.get('review_status') in status_options else 1
                                    new_status = st.selectbox(
                                        "Status",
                                        options=status_options,
                                        index=current_status_idx,
                                        key=f"edit_alias_status_{alias['id']}"
                                    )

                                with edit_alias_col3:
                                    new_division = st.text_input(
                                        "Division",
                                        value=alias.get('division', '') or '',
                                        key=f"edit_alias_div_{alias['id']}"
                                    )

                                action_col1, action_col2 = st.columns(2)

                                with action_col1:
                                    if st.button("💾 Update Alias", key=f"update_alias_{alias['id']}"):
                                        try:
                                            execute_with_retry(
                                                lambda aid=alias['id']: db.table('team_alias_map').update({
                                                    'provider_team_id': new_provider_team_id,
                                                    'review_status': new_status,
                                                    'division': new_division if new_division else None
                                                }).eq('id', aid)
                                            )
                                            st.success("✅ Alias updated!")
                                            st.rerun()
                                        except Exception as e:
                                            st.error(f"❌ Failed: {e}")

                                with action_col2:
                                    if st.button("🗑️ Delete Alias", key=f"delete_alias_{alias['id']}", type="secondary"):
                                        try:
                                            execute_with_retry(
                                                lambda aid=alias['id']: db.table('team_alias_map').delete().eq('id', aid)
                                            )
                                            st.success("✅ Alias deleted!")
                                            st.rerun()
                                        except Exception as e:
                                            st.error(f"❌ Failed: {e}")
                    else:
                        st.info("No aliases found for this team")

                except Exception as e:
                    st.error(f"Failed to load aliases: {e}")

                # Add new alias section
                st.markdown("---")
                st.subheader("➕ Add New Alias")

                with st.form("add_alias_form"):
                    new_alias_col1, new_alias_col2 = st.columns(2)

                    with new_alias_col1:
                        # Provider selector
                        try:
                            providers_list = [{'id': p['id'], 'name': p['name']} for p in (providers_result.data or [])]
                        except Exception:
                            providers_list = []

                        provider_options = {p['name']: p['id'] for p in providers_list}
                        selected_provider_name = st.selectbox(
                            "Provider",
                            options=list(provider_options.keys()),
                            key="new_alias_provider"
                        )

                        new_alias_provider_team_id = st.text_input(
                            "Provider Team ID *",
                            placeholder="e.g., 544491",
                            key="new_alias_ptid"
                        )

                    with new_alias_col2:
                        new_alias_confidence = st.slider(
                            "Match Confidence",
                            min_value=0.0,
                            max_value=1.0,
                            value=1.0,
                            step=0.1,
                            key="new_alias_confidence"
                        )

                        new_alias_method = st.selectbox(
                            "Match Method",
                            options=['manual', 'direct_id', 'auto', 'import', 'fuzzy_auto', 'fuzzy_review'],
                            key="new_alias_method"
                        )

                        new_alias_division = st.text_input(
                            "Division (optional)",
                            placeholder="e.g., HD or AD",
                            key="new_alias_division"
                        )

                    alias_submitted = st.form_submit_button("➕ Add Alias", type="primary", use_container_width=True)

                    if alias_submitted:
                        if not new_alias_provider_team_id:
                            st.error("❌ Provider Team ID is required")
                        else:
                            try:
                                selected_provider_id = provider_options.get(selected_provider_name)

                                # Check if alias already exists
                                existing = execute_with_retry(
                                    lambda: db.table('team_alias_map').select('id').eq(
                                        'provider_id', selected_provider_id
                                    ).eq('provider_team_id', new_alias_provider_team_id)
                                )

                                if existing.data:
                                    st.error(f"❌ An alias for provider team ID `{new_alias_provider_team_id}` already exists!")
                                else:
                                    # Insert new alias
                                    alias_data = {
                                        'provider_id': selected_provider_id,
                                        'provider_team_id': new_alias_provider_team_id,
                                        'team_id_master': team['team_id_master'],
                                        'match_confidence': new_alias_confidence,
                                        'match_method': new_alias_method,
                                        'review_status': 'approved',
                                        'division': new_alias_division if new_alias_division else None,
                                        'created_at': datetime.now(timezone.utc).isoformat()
                                    }

                                    execute_with_retry(
                                        lambda: db.table('team_alias_map').insert(alias_data)
                                    )

                                    st.success(f"✅ Alias created for `{new_alias_provider_team_id}`!")
                                    st.balloons()

                            except Exception as e:
                                st.error(f"❌ Failed to create alias: {e}")
                                import traceback
                                with st.expander("View Error Details"):
                                    st.code(traceback.format_exc())

            # ========================
            # TAB 3: GAME HISTORY
            # ========================
            with games_tab:
                st.subheader("Game History")
                st.markdown(f"**Team:** {team['team_name']}")

                try:
                    # Fetch recent games for this team (only columns that exist in games table)
                    home_games = execute_with_retry(
                        lambda: db.table('games').select(
                            'game_uid, game_date, home_team_master_id, away_team_master_id, '
                            'home_score, away_score, is_excluded'
                        ).eq('home_team_master_id', team['team_id_master']).order(
                            'game_date', desc=True
                        ).limit(50)
                    )

                    away_games = execute_with_retry(
                        lambda: db.table('games').select(
                            'game_uid, game_date, home_team_master_id, away_team_master_id, '
                            'home_score, away_score, is_excluded'
                        ).eq('away_team_master_id', team['team_id_master']).order(
                            'game_date', desc=True
                        ).limit(50)
                    )

                    all_games = (home_games.data or []) + (away_games.data or [])
                    # Sort by date descending
                    all_games.sort(key=lambda x: x.get('game_date', ''), reverse=True)
                    all_games = all_games[:50]  # Limit to 50 most recent
                    live_games = [g for g in all_games if not g.get('is_excluded')]
                    hidden_count = len(all_games) - len(live_games)

                    if all_games:
                        # Get all unique team IDs to look up names
                        opponent_ids = set()
                        for g in all_games:
                            if g.get('home_team_master_id'):
                                opponent_ids.add(g['home_team_master_id'])
                            if g.get('away_team_master_id'):
                                opponent_ids.add(g['away_team_master_id'])

                        # Fetch team names in one query
                        team_names = {team['team_id_master']: team['team_name']}  # Include current team
                        if opponent_ids:
                            teams_result = execute_with_retry(
                                lambda: db.table('teams').select('team_id_master, team_name')
                                .in_('team_id_master', list(opponent_ids))
                            )
                            if teams_result.data:
                                for t in teams_result.data:
                                    team_names[t['team_id_master']] = t['team_name']

                        hidden_note = f" (plus {hidden_count} hidden)" if hidden_count else ""
                        st.success(f"Found **{len(live_games)}** games{hidden_note}")

                        # Calculate record (unscored rows are unplayed fixtures, not 0-0 draws)
                        wins = losses = draws = gf = ga = 0
                        for g in live_games:
                            home_score = g.get('home_score')
                            away_score = g.get('away_score')
                            if home_score is None or away_score is None:
                                continue
                            is_home = g.get('home_team_master_id') == team['team_id_master']

                            if is_home:
                                gf += home_score
                                ga += away_score
                                if home_score > away_score:
                                    wins += 1
                                elif home_score < away_score:
                                    losses += 1
                                else:
                                    draws += 1
                            else:
                                gf += away_score
                                ga += home_score
                                if away_score > home_score:
                                    wins += 1
                                elif away_score < home_score:
                                    losses += 1
                                else:
                                    draws += 1

                        # Display record
                        record_col1, record_col2, record_col3, record_col4 = st.columns(4)
                        with record_col1:
                            st.metric("Record", f"{wins}W-{losses}L-{draws}D")
                        with record_col2:
                            st.metric("Goals For", gf)
                        with record_col3:
                            st.metric("Goals Against", ga)
                        with record_col4:
                            st.metric("Goal Diff", f"{gf - ga:+d}")

                        st.markdown("---")

                        # Display games table
                        games_df = pd.DataFrame([
                            {
                                'Date': g.get('game_date', '')[:10] if g.get('game_date') else '',
                                'Home': team_names.get(g.get('home_team_master_id'), 'Unknown'),
                                'Score': f"{g.get('home_score', '-')} - {g.get('away_score', '-')}",
                                'Away': team_names.get(g.get('away_team_master_id'), 'Unknown'),
                                'Hidden': 'hidden' if g.get('is_excluded') else '',
                                'Result': (
                                    '—' if g.get('home_score') is None or g.get('away_score') is None
                                    else 'W' if (g.get('home_team_master_id') == team['team_id_master'] and (g.get('home_score', 0) or 0) > (g.get('away_score', 0) or 0)) or
                                           (g.get('away_team_master_id') == team['team_id_master'] and (g.get('away_score', 0) or 0) > (g.get('home_score', 0) or 0))
                                    else 'L' if (g.get('home_team_master_id') == team['team_id_master'] and (g.get('home_score', 0) or 0) < (g.get('away_score', 0) or 0)) or
                                                (g.get('away_team_master_id') == team['team_id_master'] and (g.get('away_score', 0) or 0) < (g.get('home_score', 0) or 0))
                                    else 'D'
                                )
                            }
                            for g in all_games
                        ])

                        st.dataframe(games_df, use_container_width=True, hide_index=True)

                    else:
                        st.info("No games found for this team")

                except Exception as e:
                    st.error(f"Failed to load games: {e}")
                    import traceback
                    with st.expander("View Error Details"):
                        st.code(traceback.format_exc())

# ============================================================================
# TEAM DISCOVERY REVIEW SECTION
# ============================================================================
elif section == "🔎 Team Discovery Review":
    st.header("Team Discovery Review")
    st.markdown(
        "Review teams recently created by the **discover_teams_from_opponents** pipeline. "
        "Verify metadata is correct, flag bad entries, or delete teams that should not exist."
    )

    db = get_database()
    if not db:
        st.error("Database connection required.")
        st.stop()

    # ------------------------------------------------------------------
    # Controls
    # ------------------------------------------------------------------
    ctrl_col1, ctrl_col2, ctrl_col3 = st.columns(3)
    with ctrl_col1:
        disc_days = st.selectbox(
            "Created within",
            options=[1, 3, 7, 14, 30],
            index=2,
            format_func=lambda d: f"Last {d} day{'s' if d > 1 else ''}",
            key="disc_days",
        )
    with ctrl_col2:
        disc_sort = st.selectbox(
            "Sort by",
            options=["Newest first", "Oldest first", "Most games first", "Name A-Z"],
            key="disc_sort",
        )
    with ctrl_col3:
        disc_filter_state = st.text_input(
            "Filter by state code (e.g. TX, FL)", key="disc_filter_state"
        )

    disc_search = st.text_input(
        "Search by team name, club, or provider team ID", key="disc_search"
    )

    # ------------------------------------------------------------------
    # Load recently discovered teams via alias table
    # ------------------------------------------------------------------
    @st.cache_data(ttl=60, show_spinner="Loading discovered teams...")
    def load_discovered_teams(_days: int):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=_days)).isoformat()

        # Fetch aliases created by discover script (direct_id method, recent)
        page_size = 1000
        offset = 0
        all_aliases = []
        while True:
            batch = (
                db.table("team_alias_map")
                .select("provider_id,provider_team_id,team_id_master,match_confidence,match_method,review_status,created_at")
                .eq("match_method", "direct_id")
                .gte("created_at", cutoff)
                .order("created_at", desc=True)
                .range(offset, offset + page_size - 1)
                .execute()
                .data or []
            )
            all_aliases.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size

        if not all_aliases:
            return [], {}

        # Batch-fetch team details
        team_ids = list({a["team_id_master"] for a in all_aliases if a.get("team_id_master")})
        team_lookup = {}
        for i in range(0, len(team_ids), 100):
            batch_ids = team_ids[i:i + 100]
            try:
                res = db.table("teams").select(
                    "team_id_master,team_name,club_name,age_group,gender,state_code,provider_team_id"
                ).in_("team_id_master", batch_ids).execute()
                for t in (res.data or []):
                    team_lookup[t["team_id_master"]] = t
            except Exception:
                pass

        # Count games per team_id_master (home + away)
        game_counts = {}
        for tid in team_ids[:500]:  # Limit to avoid excessive queries
            try:
                home_count = (
                    db.table("games")
                    .select("id", count="exact", head=True)
                    .eq("home_team_master_id", tid)
                    .execute()
                    .count or 0
                )
                away_count = (
                    db.table("games")
                    .select("id", count="exact", head=True)
                    .eq("away_team_master_id", tid)
                    .execute()
                    .count or 0
                )
                game_counts[tid] = home_count + away_count
            except Exception:
                game_counts[tid] = 0

        return all_aliases, team_lookup, game_counts

    try:
        disc_result = load_discovered_teams(disc_days)
        disc_aliases, disc_team_map, disc_game_counts = disc_result
    except Exception as e:
        st.error(f"Error loading discovered teams: {e}")
        import traceback
        st.code(traceback.format_exc())
        disc_aliases, disc_team_map, disc_game_counts = [], {}, {}

    # ------------------------------------------------------------------
    # Build display rows
    # ------------------------------------------------------------------
    disc_rows = []
    for alias in disc_aliases:
        tid = alias.get("team_id_master", "")
        team = disc_team_map.get(tid, {})
        disc_rows.append({
            "team_id_master": tid,
            "provider_team_id": alias.get("provider_team_id", ""),
            "team_name": team.get("team_name", "???"),
            "club_name": team.get("club_name", ""),
            "age_group": team.get("age_group", ""),
            "gender": team.get("gender", ""),
            "state_code": team.get("state_code", ""),
            "games": disc_game_counts.get(tid, 0),
            "created_at": alias.get("created_at", ""),
        })

    # Apply filters
    if disc_filter_state.strip():
        state_term = disc_filter_state.strip().upper()
        disc_rows = [r for r in disc_rows if r["state_code"] == state_term]

    if disc_search.strip():
        term = disc_search.strip().lower()
        disc_rows = [
            r for r in disc_rows
            if term in r["team_name"].lower()
            or term in r["club_name"].lower()
            or term in r["provider_team_id"].lower()
        ]

    # Sort
    if disc_sort == "Newest first":
        disc_rows.sort(key=lambda r: r["created_at"], reverse=True)
    elif disc_sort == "Oldest first":
        disc_rows.sort(key=lambda r: r["created_at"])
    elif disc_sort == "Most games first":
        disc_rows.sort(key=lambda r: r["games"], reverse=True)
    elif disc_sort == "Name A-Z":
        disc_rows.sort(key=lambda r: r["team_name"].lower())

    # ------------------------------------------------------------------
    # Summary metrics
    # ------------------------------------------------------------------
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Discovered Teams", f"{len(disc_rows):,}")
    total_games = sum(r["games"] for r in disc_rows)
    m2.metric("Total Games Linked", f"{total_games:,}")
    states = set(r["state_code"] for r in disc_rows if r["state_code"])
    m3.metric("States", f"{len(states)}")
    age_groups = set(r["age_group"] for r in disc_rows if r["age_group"])
    m4.metric("Age Groups", f"{len(age_groups)}")

    st.divider()

    # ------------------------------------------------------------------
    # Summary table (overview)
    # ------------------------------------------------------------------
    if not disc_rows:
        st.info("No discovered teams found for the selected filters.")
    else:
        st.subheader(f"Discovered Teams ({len(disc_rows):,})")

        # Show overview dataframe
        overview_df = pd.DataFrame([
            {
                "Provider ID": r["provider_team_id"],
                "Team Name": r["team_name"],
                "Club": r["club_name"],
                "Age": r["age_group"],
                "Gender": r["gender"],
                "State": r["state_code"],
                "Games": r["games"],
                "Created": format_az(r["created_at"], '%Y-%m-%d'),
            }
            for r in disc_rows
        ])
        st.dataframe(overview_df, use_container_width=True, hide_index=True)

        # ------------------------------------------------------------------
        # Expandable detail cards with delete action
        # ------------------------------------------------------------------
        st.divider()
        st.subheader("Review & Actions")
        st.markdown(
            "Expand a team to see full details. **Delete** removes the team, alias, "
            "and un-backfills game FKs (sets master IDs back to NULL)."
        )

        disc_reviewer = st.text_input(
            "Your email (required for delete actions)", key="disc_reviewer_email"
        )

        for idx, row in enumerate(disc_rows):
            age_gender = f"{row['age_group']} {row['gender']}" if row['age_group'] else ""
            label = (
                f"{'✅' if row['games'] >= 5 else '⚠️'} "
                f"[{row['provider_team_id']}] {row['team_name']}  "
                f"({age_gender}, {row['state_code']})  —  {row['games']} games"
            )

            with st.expander(label, expanded=False):
                dc1, dc2 = st.columns(2)
                with dc1:
                    st.markdown("**Team Details**")
                    st.text(f"Name:     {row['team_name']}")
                    st.text(f"Club:     {row['club_name']}")
                    st.text(f"Age:      {row['age_group']}")
                    st.text(f"Gender:   {row['gender']}")
                    st.text(f"State:    {row['state_code']}")
                with dc2:
                    st.markdown("**Identifiers**")
                    st.text(f"Master ID:    {row['team_id_master']}")
                    st.text(f"Provider ID:  {row['provider_team_id']}")
                    st.text(f"Games:        {row['games']}")
                    st.text(f"Created:      {format_az(row['created_at'])}")

                # Delete button
                btn_col1, btn_col2, _ = st.columns([1, 1, 3])
                with btn_col1:
                    if st.button(
                        "🗑️ Delete Team",
                        key=f"disc_delete_{row['team_id_master']}_{idx}",
                        type="secondary",
                        disabled=not disc_reviewer,
                    ):
                        try:
                            tid = row["team_id_master"]
                            pid = row["provider_team_id"]

                            # 1. Un-backfill games (set master IDs back to NULL)
                            execute_with_retry(
                                lambda t=tid: db.table("games")
                                .update({"home_team_master_id": None})
                                .eq("home_team_master_id", t)
                            )
                            execute_with_retry(
                                lambda t=tid: db.table("games")
                                .update({"away_team_master_id": None})
                                .eq("away_team_master_id", t)
                            )

                            # 2. Delete alias
                            execute_with_retry(
                                lambda t=tid: db.table("team_alias_map")
                                .delete()
                                .eq("team_id_master", t)
                            )

                            # 3. Delete team
                            execute_with_retry(
                                lambda t=tid: db.table("teams")
                                .delete()
                                .eq("team_id_master", t)
                            )

                            st.success(f"Deleted team {row['team_name']} ({tid})")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Delete failed: {exc}")
                            import traceback
                            st.code(traceback.format_exc())

                with btn_col2:
                    gs_url = f"https://system.gotsport.com/api/v1/team_ranking_data/team_details?team_id={row['provider_team_id']}"
                    st.link_button("🔗 GotSport API", gs_url)

        # ------------------------------------------------------------------
        # Bulk CSV export
        # ------------------------------------------------------------------
        st.divider()
        csv_data = overview_df.to_csv(index=False)
        st.download_button(
            label="📥 Download CSV",
            data=csv_data,
            file_name=f"team_discovery_review_{datetime.now(ARIZONA).strftime('%Y%m%d')}.csv",
            mime="text/csv",
        )

# ============================================================================
# DUE DILIGENCE REVIEW SECTION
# ============================================================================
elif section == "🛡️ Due Diligence Review":
    st.header("Due Diligence Review")
    st.markdown(
        "Review auto-link candidates that **failed due diligence checks** and need manual approval or rejection. "
        "These are unknown opponents that fuzzy-matched to an existing team but had at least one check mismatch."
    )

    db = get_database()
    if not db:
        st.error("Database connection required for approve actions.")

    # ------------------------------------------------------------------
    # File picker — find needs_review CSVs
    # ------------------------------------------------------------------
    exports_dir = Path("data/exports")
    review_csvs = sorted(
        exports_dir.glob("*_needs_review.csv"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ) if exports_dir.exists() else []

    if not review_csvs:
        st.info(
            "No needs-review CSV files found in `data/exports/`. "
            "Upload one from your CI artifacts below, or run the due diligence script locally."
        )

    # File uploader — always visible so user can upload from CI artifacts
    uploaded_file = st.file_uploader(
        "Upload needs-review CSV from CI artifacts",
        type=["csv"],
        key="dd_upload",
    )
    if uploaded_file is not None:
        exports_dir.mkdir(parents=True, exist_ok=True)
        dest = exports_dir / uploaded_file.name
        if "_needs_review" not in dest.name:
            dest = exports_dir / dest.name.replace(".csv", "_needs_review.csv")
        dest.write_bytes(uploaded_file.getvalue())
        st.success(f"Saved to `{dest}`")
        review_csvs = sorted(
            exports_dir.glob("*_needs_review.csv"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

    if not review_csvs:
        st.stop()

    selected_csv = st.selectbox(
        "Select needs-review CSV",
        options=review_csvs,
        format_func=lambda p: f"{p.name} ({p.stat().st_size / 1024:.0f} KB)",
        key="dd_csv_select",
    )

    # ------------------------------------------------------------------
    # Load CSV
    # ------------------------------------------------------------------
    dd_df = pd.read_csv(selected_csv, dtype=str).fillna("")
    original_count = len(dd_df)

    # ------------------------------------------------------------------
    # Filter out items already processed in the database
    # (handles cases where CSV cleanup failed on previous runs)
    # ------------------------------------------------------------------
    if db and not dd_df.empty and "unknown_provider_team_id" in dd_df.columns:
        pids = dd_df["unknown_provider_team_id"].str.strip().tolist()
        already_processed = set()

        # Check team_alias_map for approved links (batch by 100 for URI limits)
        for i in range(0, len(pids), 100):
            batch = pids[i : i + 100]
            try:
                resp = db.table("team_alias_map").select("provider_team_id").in_(
                    "provider_team_id", batch
                ).eq("review_status", "approved").execute()
                already_processed.update(r["provider_team_id"] for r in (resp.data or []))
            except Exception:
                pass  # Non-fatal — worst case we show an already-processed item

        # Check team_match_review_queue for rejected items
        for i in range(0, len(pids), 100):
            batch = pids[i : i + 100]
            try:
                resp = db.table("team_match_review_queue").select("provider_team_id").in_(
                    "provider_team_id", batch
                ).eq("review_status", "rejected").execute()
                already_processed.update(r["provider_team_id"] for r in (resp.data or []))
            except Exception:
                pass

        if already_processed:
            dd_df = dd_df[~dd_df["unknown_provider_team_id"].str.strip().isin(already_processed)]
            skipped = original_count - len(dd_df)
            # Also clean up the CSV file so it stays in sync
            if skipped > 0:
                try:
                    dd_df.to_csv(selected_csv, index=False)
                except Exception:
                    pass  # Non-fatal
                st.info(
                    f"Loaded **{len(dd_df)}** needs-review candidates from `{selected_csv.name}` "
                    f"({skipped} already processed items filtered out)"
                )
            else:
                st.info(f"Loaded **{len(dd_df)}** needs-review candidates from `{selected_csv.name}`")
        else:
            st.info(f"Loaded **{len(dd_df)}** needs-review candidates from `{selected_csv.name}`")
    else:
        st.info(f"Loaded **{len(dd_df)}** needs-review candidates from `{selected_csv.name}`")

    if dd_df.empty:
        st.success("No items to review — CSV is empty.")
        st.stop()

    # ------------------------------------------------------------------
    # Check columns — color-code helper
    # ------------------------------------------------------------------
    CHECK_COLS = [
        "alias_conflict", "club_check", "age_check", "gender_check",
        "state_check", "cohort_age_check", "cohort_gender_check", "name_literal_check",
    ]

    def _check_badge(col_name: str, value: str) -> str:
        """Return emoji badge for a check value."""
        v = str(value).strip().lower()
        if col_name == "alias_conflict":
            return "🔴 CONFLICT" if v == "true" else "✅ None"
        if col_name == "name_literal_check":
            return "✅ Match" if v == "true" else "⚠️ No match"
        if col_name == "gender_check" and v == "unknown":
            return "🔴 Unread"
        if v == "coed":
            return "🔴 Coed"
        if v == "ok" or v == "exact":
            return "✅ OK"
        if v == "partial":
            return "🟡 Partial"
        if v == "mismatch":
            return "🔴 Mismatch"
        return "⚪ Unknown"

    # ------------------------------------------------------------------
    # Summary metrics
    # ------------------------------------------------------------------
    total_games_impacted = dd_df["total_games_impacted"].astype(int).sum() if "total_games_impacted" in dd_df.columns else 0
    m1, m2, m3 = st.columns(3)
    m1.metric("Items to Review", f"{len(dd_df)}")
    m2.metric("Games Impacted", f"{total_games_impacted:,}")
    # Count how many have each type of failure
    failure_counts = {}
    for col in CHECK_COLS:
        if col in dd_df.columns:
            if col == "alias_conflict":
                count = (dd_df[col].str.lower() == "true").sum()
            elif col == "name_literal_check":
                count = (dd_df[col].str.lower() != "true").sum()
            elif col == "gender_check":
                count = dd_df[col].str.lower().isin(["mismatch", "unknown", "coed"]).sum()
            else:
                count = (dd_df[col].str.lower() == "mismatch").sum()
            if count > 0:
                failure_counts[col] = int(count)
    m3.metric("Distinct Failures", f"{len(failure_counts)}")

    if failure_counts:
        st.markdown("**Failure breakdown:** " + " | ".join(
            f"`{k}`: {v}" for k, v in sorted(failure_counts.items(), key=lambda x: -x[1])
        ))

    st.divider()

    # ------------------------------------------------------------------
    # Reviewer email for approve actions
    # ------------------------------------------------------------------
    dd_reviewer = st.text_input(
        "Your email (required for approve/reject)", key="dd_reviewer_email"
    )

    # Track approvals/rejections in session state
    if "dd_decisions" not in st.session_state:
        st.session_state.dd_decisions = {}  # unknown_provider_team_id -> "approved" | "rejected"

    # ------------------------------------------------------------------
    # Render each candidate
    # ------------------------------------------------------------------
    for idx, row in dd_df.iterrows():
        unknown_pid = row.get("unknown_provider_team_id", "")
        matched_name = row.get("matched_team_name", "???")
        matched_age = row.get("matched_team_age_group", "")
        matched_gender = row.get("matched_team_gender", "")
        matched_state = row.get("matched_team_state", "")
        matched_club = row.get("matched_team_club", "")
        matched_tid = row.get("matched_team_id_master", "")
        best_score = row.get("best_score", "")
        games = row.get("total_games_impacted", "0")
        api_name = row.get("unknown_api_full_name", "")
        api_club = row.get("unknown_api_club_name", "")
        api_age = row.get("unknown_api_age_group", "")
        api_gender = row.get("unknown_api_gender", "")
        api_state = row.get("unknown_api_state", "")

        # Check if already decided this session
        decision = st.session_state.dd_decisions.get(unknown_pid)
        if decision:
            decision_icon = "✅" if decision == "approved" else "❌"
            st.markdown(f"{decision_icon} **[{unknown_pid}]** {api_name} → {matched_name} — **{decision.upper()}**")
            continue

        # Build failure summary for the label
        failures = []
        for col in CHECK_COLS:
            val = str(row.get(col, "")).strip().lower()
            if col == "alias_conflict" and val == "true":
                failures.append("alias_conflict")
            elif col == "name_literal_check" and val != "true":
                pass  # name check alone is not a hard failure
            elif col == "gender_check" and val == "unknown":
                # The gate holds a record whose gender nothing reads, not only a contradiction.
                failures.append("gender unread")
            elif col == "gender_check" and val == "coed":
                failures.append("coed")
            elif val == "mismatch":
                failures.append(col.replace("_check", ""))

        failure_str = ", ".join(failures) if failures else "soft failures"
        label = (
            f"⚠️ [{unknown_pid}] {api_name or '???'} → {matched_name} "
            f"({matched_age} {matched_gender}, {matched_state}) — "
            f"**{failure_str}** | {games} games | score={best_score}"
        )

        with st.expander(label, expanded=False):
            ec1, ec2 = st.columns(2)

            with ec1:
                st.markdown("**Unknown Opponent (GotSport API)**")
                st.text(f"Name:     {api_name}")
                st.text(f"Club:     {api_club}")
                st.text(f"Age:      {api_age}")
                st.text(f"Gender:   {api_gender}")
                st.text(f"State:    {api_state}")
                st.caption(f"Provider Team ID: `{unknown_pid}`")

            with ec2:
                st.markdown("**Suggested Match (Database)**")
                st.text(f"Name:     {matched_name}")
                st.text(f"Club:     {matched_club}")
                st.text(f"Age:      {matched_age}")
                st.text(f"Gender:   {matched_gender}")
                st.text(f"State:    {matched_state}")
                st.caption(f"Master ID: `{matched_tid}`")

            # Check results grid
            st.markdown("**Due Diligence Checks**")
            check_cols = st.columns(4)
            for ci, col in enumerate(CHECK_COLS):
                with check_cols[ci % 4]:
                    val = row.get(col, "")
                    badge = _check_badge(col, val)
                    display_name = col.replace("_", " ").title()
                    st.markdown(f"**{display_name}**: {badge}")

            # The stored gender column can be the wrong reading, which is what the gender hold
            # exists to catch, so show every reading the gate compared.
            record_readings = row.get("record_gender_readings", "")
            row_readings = row.get("row_gender_readings", "")
            if record_readings or row_readings:
                st.text(
                    f"Gender readings: record {record_readings or 'none'}  |  team {row_readings or 'none'}"
                )

            st.text(f"Match score: {best_score}  |  Games impacted: {games}  |  Sides: {row.get('sides', '')}")

            # Action buttons
            btn_col1, btn_col2, btn_col3 = st.columns([1, 1, 3])
            with btn_col1:
                if st.button(
                    "✅ Approve & Link",
                    key=f"dd_approve_{unknown_pid}_{idx}",
                    type="primary",
                    # PitchRank does not rank coed teams (owner, 2026-11-10), so a reviewer cannot
                    # link a coed record's games to a ranked team.
                    disabled=not dd_reviewer or not db or str(row.get("gender_check", "")).strip().lower() == "coed",
                ):
                    try:
                        provider_id = row.get("provider_id", "")

                        # 1. Upsert alias
                        execute_with_retry(
                            lambda pid=provider_id, upid=unknown_pid, tid=matched_tid: db.table("team_alias_map").upsert(
                                {
                                    "provider_id": pid,
                                    "provider_team_id": upid,
                                    "team_id_master": tid,
                                    "match_method": "fuzzy_auto",
                                    "match_confidence": 1.0,
                                    "review_status": "approved",
                                },
                                on_conflict="provider_id,provider_team_id",
                            )
                        )

                        # 2. Backfill home games
                        execute_with_retry(
                            lambda pid=provider_id, upid=unknown_pid, tid=matched_tid: db.table("games")
                            .update({"home_team_master_id": tid})
                            .eq("provider_id", pid)
                            .eq("home_provider_id", upid)
                            .is_("home_team_master_id", "null")
                        )

                        # 3. Backfill away games
                        execute_with_retry(
                            lambda pid=provider_id, upid=unknown_pid, tid=matched_tid: db.table("games")
                            .update({"away_team_master_id": tid})
                            .eq("provider_id", pid)
                            .eq("away_provider_id", upid)
                            .is_("away_team_master_id", "null")
                        )

                        # Remove approved row from CSV on disk
                        try:
                            remaining_df = pd.read_csv(selected_csv, dtype=str).fillna("")
                            remaining_df = remaining_df[
                                remaining_df["unknown_provider_team_id"].str.strip() != unknown_pid.strip()
                            ]
                            remaining_df.to_csv(selected_csv, index=False)
                        except Exception:
                            # Log but don't block — DB write succeeded,
                            # and the DB cross-check on next load will filter it out
                            pass

                        st.session_state.dd_decisions[unknown_pid] = "approved"
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Approve failed: {exc}")

            with btn_col2:
                if st.button(
                    "❌ Reject",
                    key=f"dd_reject_{unknown_pid}_{idx}",
                    disabled=not dd_reviewer,
                ):
                    # 1. Write rejection to team_match_review_queue in DB
                    if db:
                        try:
                            provider_id = row.get("provider_id", "")
                            execute_with_retry(
                                lambda pid=provider_id, upid=unknown_pid, tid=matched_tid: db.table("team_match_review_queue").upsert(
                                    {
                                        "provider_id": pid,
                                        "provider_team_id": upid,
                                        "suggested_team_id_master": tid,
                                        "match_confidence": float(best_score) if best_score else 0.0,
                                        "review_status": "rejected",
                                        "reviewed_by": dd_reviewer,
                                    },
                                    on_conflict="provider_id,provider_team_id",
                                )
                            )
                        except Exception as exc:
                            st.error(f"DB reject write failed (still removing from CSV): {exc}")

                    # 2. Remove rejected row from the CSV file on disk
                    try:
                        remaining_df = pd.read_csv(selected_csv, dtype=str).fillna("")
                        remaining_df = remaining_df[
                            remaining_df["unknown_provider_team_id"].str.strip() != unknown_pid.strip()
                        ]
                        remaining_df.to_csv(selected_csv, index=False)
                    except Exception as exc:
                        st.error(f"CSV update failed: {exc}")

                    st.session_state.dd_decisions[unknown_pid] = "rejected"
                    st.rerun()

            with btn_col3:
                gs_url = f"https://system.gotsport.com/api/v1/team_ranking_data/team_details?team_id={unknown_pid}"
                st.link_button("🔗 GotSport API", gs_url)

    # ------------------------------------------------------------------
    # Session summary
    # ------------------------------------------------------------------
    approved_this_session = sum(1 for v in st.session_state.dd_decisions.values() if v == "approved")
    rejected_this_session = sum(1 for v in st.session_state.dd_decisions.values() if v == "rejected")
    remaining = len(dd_df) - approved_this_session - rejected_this_session

    if approved_this_session or rejected_this_session:
        st.divider()
        sc1, sc2, sc3 = st.columns(3)
        sc1.metric("Approved this session", approved_this_session)
        sc2.metric("Rejected this session", rejected_this_session)
        sc3.metric("Remaining", remaining)

        if remaining == 0:
            st.success("All items reviewed! Queue is clear.")

        # Reset button
        if st.button("🔄 Reset session decisions"):
            st.session_state.dd_decisions = {}
            st.rerun()

elif section == "🔄 Scrape Queue":
    st.header("🔄 Scrape Queue")
    st.markdown(
        "Live view of `scrape_requests` — the priority queue drained by "
        "`process_missing_games` (every 15 min, 200 teams per run). Lower priority "
        "number = drained first."
    )

    db = get_database()
    if not db:
        st.error("Database connection required.")
        st.stop()

    # Priority + request_type labels for display
    PRIORITY_LABELS = {
        1: "1 · User click",
        2: "2 · Yesterday game",
        3: "3 · Discovery / new team",
        4: "4 · Safety net",
        5: "5 · Default",
    }
    REQUEST_TYPE_LABELS = {
        "missing_game": "User click",
        "yesterday_game": "Yesterday game",
        "discovery": "Discovery",
        "safety_net": "Safety net",
        "new_team": "New team",
    }

    # ── Refresh control ──────────────────────────────────────────────────
    # All loaders below are wrapped in @st.cache_data with short TTLs
    # (15s / 60s). st.rerun() alone re-runs the script but Streamlit still
    # serves the cached values until TTL expires, so a plain rerun makes
    # the Refresh button misleading. st.cache_data.clear() drops every
    # cache_data entry app-wide — broader than necessary, but the
    # individual loader handles are defined later in this script (some
    # conditionally), so referencing them up here would NameError.
    refresh_col, _ = st.columns([1, 5])
    with refresh_col:
        if st.button("🔄 Refresh", help="Re-query the queue (clears 15s/60s caches)"):
            st.cache_data.clear()
            st.rerun()

    now_utc = datetime.now(timezone.utc)

    # ── Status counts (no .data fetch — just counts) ─────────────────────
    @st.cache_data(ttl=15)
    def queue_status_counts():
        out = {}
        for status in ("pending", "processing", "completed", "failed"):
            r = execute_with_retry(
                lambda s=status: db.table("scrape_requests")
                .select("id", count="exact", head=True)
                .eq("status", s)
            )
            out[status] = r.count or 0
        return out

    status_counts = queue_status_counts()

    # ── Top metrics ──────────────────────────────────────────────────────
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Pending", f"{status_counts['pending']:,}")
    m2.metric("Processing", f"{status_counts['processing']:,}")
    m3.metric("Completed (all-time)", f"{status_counts['completed']:,}")
    m4.metric("Failed (all-time)", f"{status_counts['failed']:,}")

    drain_per_day = 200 * 4 * 24  # 19,200
    pending = status_counts["pending"]
    if pending > 0:
        eta_hours = pending / (200 * 4)
        if eta_hours < 24:
            eta_str = f"~{eta_hours:.1f}h to drain at 200/15min"
        else:
            eta_str = f"~{eta_hours / 24:.1f}d to drain at 200/15min"
        st.caption(f"Current backlog: {pending:,} pending · {eta_str} · max drain rate {drain_per_day:,}/day")
    else:
        st.success("Queue is empty.")

    st.divider()

    # ── Pending detail ───────────────────────────────────────────────────
    st.subheader("Pending requests")

    if pending == 0:
        st.info("Nothing pending right now. The queue is fully drained.")
    else:
        @st.cache_data(ttl=15)
        def fetch_pending():
            rows = fetch_all_rows(
                db.table("scrape_requests")
                .select(
                    "id, team_id_master, team_name, request_type, priority, "
                    "game_date, requested_at, provider_team_id"
                )
                .eq("status", "pending")
                .order("priority", desc=False)
                .order("requested_at", desc=False)
            )
            return rows

        pending_rows = fetch_pending()

        # Breakdown by priority
        pri_counts = {}
        type_counts = {}
        for r in pending_rows:
            pri = r.get("priority") or 5
            pri_counts[pri] = pri_counts.get(pri, 0) + 1
            rt = r.get("request_type") or "(none)"
            type_counts[rt] = type_counts.get(rt, 0) + 1

        bc1, bc2 = st.columns(2)
        with bc1:
            st.markdown("**By priority**")
            pri_df = pd.DataFrame(
                [{"Priority": PRIORITY_LABELS.get(p, f"{p} · ?"), "Count": c} for p, c in sorted(pri_counts.items())]
            )
            st.dataframe(pri_df, hide_index=True, use_container_width=True)
        with bc2:
            st.markdown("**By request type**")
            type_df = pd.DataFrame(
                [
                    {"Request type": REQUEST_TYPE_LABELS.get(t, t), "Count": c}
                    for t, c in sorted(type_counts.items(), key=lambda x: -x[1])
                ]
            )
            st.dataframe(type_df, hide_index=True, use_container_width=True)

        # Filters for the detail table
        st.markdown("**Filter pending rows**")
        fc1, fc2, fc3 = st.columns([1, 1, 2])
        with fc1:
            pri_filter = st.selectbox(
                "Priority",
                ["All"] + [PRIORITY_LABELS.get(p, str(p)) for p in sorted(pri_counts.keys())],
            )
        with fc2:
            type_filter = st.selectbox(
                "Request type",
                ["All"] + sorted([REQUEST_TYPE_LABELS.get(t, t) for t in type_counts.keys()]),
            )
        with fc3:
            name_search = st.text_input("Search team name", value="").strip().lower()

        # Apply filters
        filtered = pending_rows
        if pri_filter != "All":
            pri_num = int(pri_filter.split(" · ")[0])
            filtered = [r for r in filtered if (r.get("priority") or 5) == pri_num]
        if type_filter != "All":
            inverse = {v: k for k, v in REQUEST_TYPE_LABELS.items()}
            target_type = inverse.get(type_filter, type_filter)
            filtered = [r for r in filtered if r.get("request_type") == target_type]
        if name_search:
            filtered = [r for r in filtered if name_search in (r.get("team_name") or "").lower()]

        # Render table
        st.markdown(f"**{len(filtered):,} pending row(s)**")
        if filtered:
            display = []
            for r in filtered:
                requested_at = r.get("requested_at") or ""
                age_str = ""
                if requested_at:
                    try:
                        ts = datetime.fromisoformat(requested_at.replace("Z", "+00:00"))
                        delta = now_utc - ts
                        if delta.total_seconds() < 3600:
                            age_str = f"{int(delta.total_seconds() / 60)}m"
                        elif delta.total_seconds() < 86400:
                            age_str = f"{int(delta.total_seconds() / 3600)}h"
                        else:
                            age_str = f"{delta.days}d"
                    except Exception:
                        pass
                display.append(
                    {
                        "Priority": PRIORITY_LABELS.get(r.get("priority") or 5, str(r.get("priority"))),
                        "Team": r.get("team_name") or "(unknown)",
                        "Type": REQUEST_TYPE_LABELS.get(r.get("request_type") or "", r.get("request_type") or ""),
                        "Game date": r.get("game_date") or "",
                        "Age": age_str,
                        "Provider team id": r.get("provider_team_id") or "",
                        "team_id_master": r.get("team_id_master") or "",
                    }
                )
            df = pd.DataFrame(display)
            st.dataframe(df, hide_index=True, use_container_width=True)

    st.divider()

    # ── Recent failures ──────────────────────────────────────────────────
    st.subheader("Recent failures (last 7 days)")

    @st.cache_data(ttl=60)
    def fetch_recent_failures():
        since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        r = execute_with_retry(
            lambda: db.table("scrape_requests")
            .select(
                "id, team_id_master, team_name, request_type, priority, "
                "error_message, requested_at, completed_at"
            )
            .eq("status", "failed")
            .gte("completed_at", since)
            .order("completed_at", desc=True)
            .limit(200)
        )
        return r.data or []

    failures = fetch_recent_failures()
    st.caption(f"{len(failures):,} failed request(s) in the last 7 days")

    if failures:
        fail_display = [
            {
                "Failed at": format_az(r.get("completed_at"), '%Y-%m-%d %H:%M:%S'),
                "Team": r.get("team_name") or "(unknown)",
                "Type": REQUEST_TYPE_LABELS.get(r.get("request_type") or "", r.get("request_type") or ""),
                "Priority": r.get("priority") or "",
                "Error": (r.get("error_message") or "")[:140],
                "team_id_master": r.get("team_id_master") or "",
            }
            for r in failures
        ]
        st.dataframe(pd.DataFrame(fail_display), hide_index=True, use_container_width=True)

    # ── Recent completions ───────────────────────────────────────────────
    st.subheader("Throughput (last 24 hours)")

    @st.cache_data(ttl=60)
    def fetch_recent_completions():
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        r = execute_with_retry(
            lambda: db.table("scrape_requests")
            .select("id", count="exact", head=True)
            .eq("status", "completed")
            .gte("completed_at", since)
        )
        return r.count or 0

    completed_24h = fetch_recent_completions()
    tc1, tc2 = st.columns(2)
    tc1.metric("Completed last 24h", f"{completed_24h:,}")
    tc2.metric("Drain capacity (24h)", f"{drain_per_day:,}")
    if drain_per_day > 0:
        utilization = (completed_24h / drain_per_day) * 100
        st.caption(f"Drain utilization: {utilization:.1f}% of theoretical capacity")

    st.divider()

    # ── Upcoming games (by day, next 14 days) ────────────────────────────
    UPCOMING_DAYS = 14
    st.subheader(f"Upcoming games — next {UPCOMING_DAYS} days")

    @st.cache_data(ttl=60)
    def fetch_upcoming_game_dates(days_ahead: int = UPCOMING_DAYS):
        """Return only the game_date column for upcoming games — counts only,
        no team/competition detail. Paginates so the count isn't capped at 1k."""
        today = datetime.now(ARIZONA).date().isoformat()
        horizon = (datetime.now(ARIZONA).date() + timedelta(days=days_ahead - 1)).isoformat()
        rows = fetch_all_rows(
            db.table("games")
            .select("game_date")
            .eq("is_excluded", False)
            .gte("game_date", today)
            .lte("game_date", horizon)
            .order("game_date", desc=False)
        )
        return [r["game_date"] for r in rows if r.get("game_date")]

    upcoming_dates = fetch_upcoming_game_dates()
    st.caption(f"{len(upcoming_dates):,} upcoming game(s) in the next {UPCOMING_DAYS} days")

    if upcoming_dates:
        today_date = datetime.now(ARIZONA).date()
        # Full date range so days with zero games still appear as bars.
        all_days = pd.date_range(
            start=today_date,
            end=today_date + timedelta(days=UPCOMING_DAYS - 1),
            freq="D",
        )
        counts = pd.Series(upcoming_dates).value_counts()
        counts.index = pd.to_datetime(counts.index)
        chart_df = pd.DataFrame(
            {
                "date": all_days,
                "games": [int(counts.get(d, 0)) for d in all_days],
                "weekday": [d.strftime("%a") for d in all_days],
                "label": [d.strftime("%a %-m/%-d") if os.name != "nt" else d.strftime("%a %#m/%#d") for d in all_days],
                "is_weekend": [d.weekday() >= 5 for d in all_days],
            }
        )

        bars = (
            alt.Chart(chart_df)
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X(
                    "label:N",
                    sort=list(chart_df["label"]),
                    axis=alt.Axis(title=None, labelAngle=0, labelFontSize=12, labelPadding=6),
                ),
                y=alt.Y(
                    "games:Q",
                    axis=alt.Axis(title="Games", tickMinStep=1, labelFontSize=12, grid=True),
                ),
                color=alt.Color(
                    "is_weekend:N",
                    scale=alt.Scale(domain=[False, True], range=["#4F8AC9", "#F4A261"]),
                    legend=alt.Legend(
                        title=None,
                        labelExpr="datum.value ? 'Weekend' : 'Weekday'",
                        orient="top-right",
                    ),
                ),
                tooltip=[
                    alt.Tooltip("date:T", title="Date", format="%A, %b %-d" if os.name != "nt" else "%A, %b %#d"),
                    alt.Tooltip("games:Q", title="Games"),
                ],
            )
        )
        labels = (
            alt.Chart(chart_df)
            .mark_text(dy=-8, fontSize=12, fontWeight="bold")
            .encode(
                x=alt.X("label:N", sort=list(chart_df["label"])),
                y=alt.Y("games:Q"),
                text=alt.condition("datum.games > 0", alt.Text("games:Q"), alt.value("")),
            )
        )
        chart = (bars + labels).properties(height=320).configure_view(strokeWidth=0)
        st.altair_chart(chart, use_container_width=True)

elif section == "🚫 Game Exclusion Manager":
    st.header("🚫 Game Exclusion Manager")
    st.markdown(
        "**Exclude games from rankings** — find and exclude games for a team within a date range. "
        "The DB propagation trigger automatically excludes perspective duplicates (same game scraped "
        "from different sources)."
    )

    db = get_database()

    if not db:
        st.error("Database connection not configured. Please set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your .env file.")
    else:
        excl_tab1, excl_tab2 = st.tabs(["🔍 Exclude by Team + Date", "📋 Recently Excluded Games"])

        # ==================================================
        # TAB 1: Exclude by Team + Date Range
        # ==================================================
        with excl_tab1:
            st.subheader("Step 1: Find Games to Exclude")

            excl_col1, excl_col2, excl_col3 = st.columns([3, 2, 2])

            with excl_col1:
                excl_team_search = st.text_input(
                    "🔍 Team Name or Team ID",
                    placeholder="e.g., team name or c2f8e0aa-2f96-4c23-b5ae-...",
                    key="excl_team_search"
                )
            with excl_col2:
                excl_start_date = st.date_input(
                    "Start Date",
                    value=datetime.now(ARIZONA).date() - timedelta(days=30),
                    key="excl_start_date"
                )
            with excl_col3:
                excl_end_date = st.date_input(
                    "End Date",
                    value=datetime.now(ARIZONA).date(),
                    key="excl_end_date"
                )

            # Initialize session state
            if 'excl_resolved_team_id' not in st.session_state:
                st.session_state.excl_resolved_team_id = None
            if 'excl_games_found' not in st.session_state:
                st.session_state.excl_games_found = None
            if 'excl_team_name' not in st.session_state:
                st.session_state.excl_team_name = None

            if st.button("🔍 Search Games", type="primary", key="excl_search_btn"):
                if not excl_team_search:
                    st.warning("Please enter a team name or team ID.")
                else:
                    st.session_state.excl_games_found = None
                    st.session_state.excl_resolved_team_id = None
                    st.session_state.excl_team_name = None

                    with st.spinner("Searching..."):
                        try:
                            team_id = None
                            team_display_name = None

                            # Check if input looks like a UUID
                            search_val = excl_team_search.strip()
                            if len(search_val) >= 32 and '-' in search_val:
                                # Treat as team ID
                                team_result = execute_with_retry(
                                    lambda: db.table('teams').select(
                                        'team_id_master, team_name, club_name, age_group, gender'
                                    ).eq('team_id_master', search_val)
                                )
                                if team_result.data:
                                    team_id = team_result.data[0]['team_id_master']
                                    team_display_name = team_result.data[0].get('team_name', search_val)
                                else:
                                    st.error(f"No team found with ID: {search_val}")
                            else:
                                # Search by name
                                team_result = execute_with_retry(
                                    lambda: db.table('teams').select(
                                        'team_id_master, team_name, club_name, age_group, gender, state_code'
                                    ).ilike('team_name', f'%{search_val}%').limit(20)
                                )
                                if team_result.data and len(team_result.data) == 1:
                                    team_id = team_result.data[0]['team_id_master']
                                    team_display_name = team_result.data[0].get('team_name', '')
                                elif team_result.data and len(team_result.data) > 1:
                                    # Multiple matches — let user pick
                                    st.session_state._excl_team_options = team_result.data
                                elif not team_result.data:
                                    st.error(f"No teams found matching: {search_val}")

                            if team_id:
                                st.session_state.excl_resolved_team_id = team_id
                                st.session_state.excl_team_name = team_display_name

                                # Fetch games
                                start_str = excl_start_date.isoformat()
                                end_str = excl_end_date.isoformat()
                                or_filter = (
                                    f'home_team_master_id.eq.{team_id},'
                                    f'away_team_master_id.eq.{team_id}'
                                )
                                games_result = execute_with_retry(
                                    lambda: db.table('games').select(
                                        'id, game_date, game_uid, home_team_master_id, '
                                        'away_team_master_id, home_score, away_score, '
                                        'competition, event_name, is_excluded'
                                    ).or_(or_filter).gte(
                                        'game_date', start_str
                                    ).lte(
                                        'game_date', end_str
                                    ).not_.is_(
                                        'home_score', 'null'
                                    ).not_.is_(
                                        'away_score', 'null'
                                    ).order('game_date', desc=True)
                                )

                                if games_result.data:
                                    # Resolve team names for display
                                    master_ids = set()
                                    for g in games_result.data:
                                        if g.get('home_team_master_id'):
                                            master_ids.add(g['home_team_master_id'])
                                        if g.get('away_team_master_id'):
                                            master_ids.add(g['away_team_master_id'])

                                    team_names = {}
                                    for i in range(0, len(list(master_ids)), 100):
                                        batch = list(master_ids)[i:i + 100]
                                        names_result = execute_with_retry(
                                            lambda b=batch: db.table('teams').select(
                                                'team_id_master, team_name'
                                            ).in_('team_id_master', b)
                                        )
                                        if names_result.data:
                                            for row in names_result.data:
                                                team_names[row['team_id_master']] = row['team_name']

                                    # Enrich games with display names
                                    enriched = []
                                    for g in games_result.data:
                                        home_name = team_names.get(g.get('home_team_master_id'), '?')
                                        away_name = team_names.get(g.get('away_team_master_id'), '?')
                                        enriched.append({
                                            'id': g['id'],
                                            'date': g['game_date'],
                                            'home_team': home_name,
                                            'score': f"{g.get('home_score', '?')}-{g.get('away_score', '?')}",
                                            'away_team': away_name,
                                            'competition': g.get('competition') or g.get('event_name') or '',
                                            'excluded': g.get('is_excluded', False),
                                            'game_uid': g.get('game_uid', ''),
                                        })

                                    st.session_state.excl_games_found = enriched
                                else:
                                    st.info("No games found for this team in the selected date range.")

                        except Exception as e:
                            st.error(f"Search failed: {e}")
                            import traceback
                            with st.expander("View Error Details"):
                                st.code(traceback.format_exc())

            # Show team selector if multiple matches
            if hasattr(st.session_state, '_excl_team_options') and st.session_state._excl_team_options:
                st.markdown("**Multiple teams found — select one:**")
                options = st.session_state._excl_team_options
                for i, team in enumerate(options):
                    label = (
                        f"{team.get('team_name', '?')} | "
                        f"{team.get('club_name', '')} | "
                        f"{team.get('age_group', '')} {team.get('gender', '')} | "
                        f"{team.get('state_code', '')}"
                    )
                    if st.button(label, key=f"excl_pick_team_{i}"):
                        st.session_state.excl_resolved_team_id = team['team_id_master']
                        st.session_state.excl_team_name = team.get('team_name', '')
                        st.session_state._excl_team_options = None
                        st.rerun()

            # Display found games
            if st.session_state.excl_games_found:
                games = st.session_state.excl_games_found
                team_name = st.session_state.excl_team_name or ''

                active_games = [g for g in games if not g['excluded']]
                excluded_games = [g for g in games if g['excluded']]

                st.markdown(f"### Games for **{team_name}**")

                mcol1, mcol2, mcol3 = st.columns(3)
                mcol1.metric("Total Games", len(games))
                mcol2.metric("Active (in rankings)", len(active_games))
                mcol3.metric("Already Excluded", len(excluded_games))

                if active_games:
                    st.markdown("#### Step 2: Select Games to Exclude")
                    st.caption("Check the games you want to exclude from rankings.")

                    # Build dataframe for selection
                    df = pd.DataFrame(active_games)
                    df = df[['date', 'home_team', 'score', 'away_team', 'competition', 'id']]
                    df.columns = ['Date', 'Home Team', 'Score', 'Away Team', 'Competition', 'Game ID']

                    # Use data_editor for checkbox selection
                    df.insert(0, 'Exclude', False)
                    edited_df = st.data_editor(
                        df,
                        column_config={
                            "Exclude": st.column_config.CheckboxColumn("Exclude?", default=False),
                            "Game ID": st.column_config.TextColumn("Game ID", width="small"),
                        },
                        disabled=['Date', 'Home Team', 'Score', 'Away Team', 'Competition', 'Game ID'],
                        use_container_width=True,
                        hide_index=True,
                        key="excl_game_editor"
                    )

                    selected_ids = edited_df[edited_df['Exclude']]['Game ID'].tolist()

                    if selected_ids:
                        st.warning(f"**{len(selected_ids)} game(s) selected for exclusion.**")
                        st.caption(
                            "The DB propagation trigger will automatically exclude "
                            "any perspective duplicates (same game from different scrape sources)."
                        )

                        if st.button(
                            f"🚫 Exclude {len(selected_ids)} Game(s)",
                            type="primary",
                            key="excl_confirm_btn"
                        ):
                            with st.spinner("Excluding games..."):
                                success_count = 0
                                errors = []
                                for game_id in selected_ids:
                                    try:
                                        execute_with_retry(
                                            lambda gid=game_id: db.table('games').update(
                                                {'is_excluded': True}
                                            ).eq('id', gid).eq('is_excluded', False)
                                        )
                                        success_count += 1
                                    except Exception as e:
                                        errors.append(f"Game {game_id[:12]}...: {e}")

                                if success_count > 0:
                                    st.success(
                                        f"Excluded {success_count} game(s). "
                                        f"The propagation trigger will handle perspective duplicates."
                                    )
                                if errors:
                                    st.error(f"Failed to exclude {len(errors)} game(s):")
                                    for err in errors:
                                        st.text(err)

                                # Clear cache to refresh
                                st.session_state.excl_games_found = None
                                st.rerun()
                    else:
                        st.info("Check the 'Exclude?' column to select games for exclusion.")

                if excluded_games:
                    with st.expander(f"Already Excluded Games ({len(excluded_games)})", expanded=False):
                        ex_df = pd.DataFrame(excluded_games)
                        ex_df = ex_df[['date', 'home_team', 'score', 'away_team', 'competition']]
                        ex_df.columns = ['Date', 'Home Team', 'Score', 'Away Team', 'Competition']
                        st.dataframe(ex_df, use_container_width=True, hide_index=True)

                        # Un-exclude option
                        st.caption("Need to restore a game? Enter the game ID below.")
                        restore_id = st.text_input("Game ID to restore", key="excl_restore_id")
                        if restore_id and st.button("✅ Restore Game", key="excl_restore_btn"):
                            try:
                                execute_with_retry(
                                    lambda: db.table('games').update(
                                        {'is_excluded': False}
                                    ).eq('id', restore_id)
                                )
                                st.success(f"Restored game {restore_id[:12]}...")
                                st.session_state.excl_games_found = None
                                st.rerun()
                            except Exception as e:
                                st.error(f"Failed to restore: {e}")

        # ==================================================
        # TAB 2: Recently Excluded Games
        # ==================================================
        with excl_tab2:
            st.subheader("Recently Excluded Games")
            st.caption("Games that have been excluded from rankings (most recent first).")

            excl_limit = st.selectbox("Show", [25, 50, 100], key="excl_recent_limit")

            if st.button("🔄 Load Recently Excluded", key="excl_load_recent"):
                with st.spinner("Loading..."):
                    try:
                        result = execute_with_retry(
                            lambda: db.table('games').select(
                                'id, game_date, game_uid, home_team_master_id, '
                                'away_team_master_id, home_score, away_score, '
                                'competition, event_name'
                            ).eq('is_excluded', True).not_.is_(
                                'home_score', 'null'
                            ).not_.is_(
                                'away_score', 'null'
                            ).order('game_date', desc=True).limit(excl_limit)
                        )

                        if result.data:
                            # Resolve team names
                            master_ids = set()
                            for g in result.data:
                                if g.get('home_team_master_id'):
                                    master_ids.add(g['home_team_master_id'])
                                if g.get('away_team_master_id'):
                                    master_ids.add(g['away_team_master_id'])

                            team_names = {}
                            for i in range(0, len(list(master_ids)), 100):
                                batch = list(master_ids)[i:i + 100]
                                names_result = execute_with_retry(
                                    lambda b=batch: db.table('teams').select(
                                        'team_id_master, team_name'
                                    ).in_('team_id_master', b)
                                )
                                if names_result.data:
                                    for row in names_result.data:
                                        team_names[row['team_id_master']] = row['team_name']

                            rows = []
                            for g in result.data:
                                rows.append({
                                    'Date': g['game_date'],
                                    'Home Team': team_names.get(g.get('home_team_master_id'), '?'),
                                    'Score': f"{g.get('home_score', '?')}-{g.get('away_score', '?')}",
                                    'Away Team': team_names.get(g.get('away_team_master_id'), '?'),
                                    'Competition': g.get('competition') or g.get('event_name') or '',
                                    'Game ID': g['id'][:12] + '...',
                                })

                            st.dataframe(
                                pd.DataFrame(rows),
                                use_container_width=True,
                                hide_index=True
                            )
                            st.caption(f"Showing {len(rows)} excluded game(s).")
                        else:
                            st.info("No excluded games found.")

                    except Exception as e:
                        st.error(f"Failed to load: {e}")
                        import traceback
                        with st.expander("View Error Details"):
                            st.code(traceback.format_exc())

# Footer
st.divider()
st.caption(f"PitchRank Dashboard v2.0.0 | {PROJECT_NAME} v{VERSION}")
st.caption("For more information, see DASHBOARD_README.md")
