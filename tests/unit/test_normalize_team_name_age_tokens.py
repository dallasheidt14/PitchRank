"""Unit tests for age-token handling in ``scripts.normalize_team_names``.

Pure-function tests — no fixtures, no network. The job runs weekly with
``--all-teams``, so every case here is also asserted to be a fixed point:
normalizing an already-normalized name must return it unchanged, or the table
churns every Monday.

Season-dependent by construction. ``calculate_age_group_from_birth_year`` reads
the wall clock, so the band table below is pinned to the 2026-27 season and these
tests are expected to be re-pinned at the next rollover.
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts"))

from normalize_team_names import _resolve_band, normalize_team_name  # noqa: E402
from src.utils.team_utils import CURRENT_YEAR  # noqa: E402

pytestmark = pytest.mark.skipif(
    CURRENT_YEAR != 2026, reason="band table below is pinned to the 2026-27 season"
)

# The cohort table, as the maintainer states it: U_N = {SEASON+1-N, SEASON-N}.
BAND_TABLE = [
    ("2017/2016", "U10"),
    ("2016/2015", "U11"),
    ("2015/2014", "U12"),
    ("2014/2013", "U13"),
    ("2013/2012", "U14"),
    ("2012/2011", "U15"),
    ("2011/2010", "U16"),
    ("2010/2009", "U17"),
    # The maintainer's table names this band U18, but the codebase has no U18
    # bucket — config/settings.AGE_GROUPS omits it and
    # calculate_age_group_from_birth_year folds 18 into 19 — so both of the
    # oldest bands render U19. Changing that is a schema decision, not a
    # normalizer one.
    ("2009/2008", "U19"),
    ("2008/2007", "U19"),
]


def _normalized_twice(name, club=None, age_group=None, original=None):
    """(first pass, second pass) — the second sees what the first would store."""
    first = normalize_team_name(name, club, age_group, original)
    return first, normalize_team_name(first, club, age_group, original or name)


class TestBandTable:
    @pytest.mark.parametrize("band,expected", BAND_TABLE)
    def test_each_cohort(self, band, expected):
        assert _resolve_band(f"Rush {band} Red")[1] == expected

    def test_u18_folds_into_u19(self):
        # calculate_age_group_from_birth_year merges U18 into U19, so 2009/2008
        # and 2008/2007 both land on U19 in the rendered name.
        assert _resolve_band("Rush 2009/2008 Red")[0] == "Rush U19 Red"


class TestBandForms:
    @pytest.mark.parametrize(
        "name,expected",
        [
            ("13/14B Summer", "U13 Summer"),
            ("B14/15 Silver", "U12 Silver"),
            ("16/17 Girls Blue", "U10 Blue"),
            ("FC Dallas 2014-15 Red", "FC Dallas U12 Red"),
            ("Auburn SC 2013 - 2014 Girls White", "Auburn SC U13 White"),
            ("Diablo 2014G -2015G Wolves", "Diablo U12 Wolves"),
            ("2008/2007 Krush ECNL", "U19 Krush ECNL"),
        ],
    )
    def test_separators_spacing_and_gender_letters(self, name, expected):
        assert normalize_team_name(name, None, "u9") == expected

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("BRAUSA '11/'12 Blue", "BRAUSA U15 Blue"),
            ("Club '11/12 Red", "Club U15 Red"),
            ("Club 2014/'15 Red", "Club U12 Red"),
            ("Club B'11/B'12 Red", "Club U15 Red"),
            ("Club ‘11/‘12 Red", "Club U15 Red"),  # left curly quote
            ("Club ’14–’15", "Club U12"),  # right curly quote
        ],
    )
    def test_an_apostrophe_before_a_two_digit_year(self, name, expected):
        assert _resolve_band(name)[0] == expected

    def test_every_band_in_the_name_is_collapsed(self):
        # Leaving a trailing band means the next run finds it and the name moves
        # again. See "Cape Coral Soccer - 2007/2008 Cyclone RL B07/08".
        assert _resolve_band("Cape Coral 2007/2008 Cyclone RL B07/08")[0] == "Cape Coral U19 Cyclone RL U19"

    @pytest.mark.parametrize("name", ["BUSA 06/07", "Team 2007/2006", "Club G06/07 Red", "Club 06/07 Red 2006/2007"])
    def test_the_aged_out_band_keeps_its_text_and_its_label(self, name):
        # The band above U19.
        assert _resolve_band(name) == (name, "U19")

    def test_a_current_band_beside_an_aged_out_one_is_still_collapsed(self):
        assert _resolve_band("Cape Coral 2006/2007 RL B07/08") == ("Cape Coral 2006/2007 RL U19", "U19")
        # The last band read gives the label.
        assert _resolve_band("Rush B14/15 Red 06/07") == ("Rush U12 Red 06/07", "U19")

    @pytest.mark.parametrize("age_group", ["u19", "u20"])
    @pytest.mark.parametrize(
        "name,expected",
        [
            ("BUSA 06/07 Red", "BUSA 06/07 Red"),
            ("BUSA 06 - 07 Red", "BUSA 06 - 07 Red"),
            ("Club G06 - G07", "Club G06 - G07"),
            ("Club (06/07) Red", "Club 06/07 Red"),  # brackets drop, as they do around any token
            ("Club 2006-07g, Red", "Club 2006-07g, Red"),  # punctuation and a lowercase letter attached
            ("Club 06/07 Red 2006/2007", "Club 06/07 Red 2006/2007"),  # two aged-out bands
            ("OKC Crew '06/'07 19B", "OKC Crew '06/'07 19B"),  # apostrophes, and a later age token
        ],
    )
    def test_the_tidy_up_leaves_an_aged_out_band_as_written(self, name, expected, age_group):
        assert normalize_team_name(name, None, age_group) == expected

    def test_an_aged_out_band_takes_the_age_slot_so_a_later_age_stays_as_written(self):
        assert normalize_team_name("Club Boys 2006/07 19B", None, "u19") == "Club 2006/07 19B"
        assert normalize_team_name("Club Boys 2007/06 Premier RL B06", None, "u19") == "Club 2007/06 Premier RL B06"

    def test_an_aged_out_band_still_stops_the_column_rewriting_a_u_age(self):
        assert normalize_team_name("U17 Stingers 06/07", None, "u19") == "U17 Stingers 06/07"


class TestNotBands:
    @pytest.mark.parametrize(
        "name",
        [
            "Club 10-3 Red",  # a score, not consecutive years
            "1570 FC - 1570 FC G",  # equal years
            "Chaffee County United 07/08/09/10",  # four birth years, not a band
            "Club 11/12' Red",  # an apostrophe after the band
            "Club 11/12’ Red",  # ...a right curly quote after it
            "Club '2014/15",  # an apostrophe before a four-digit year
            "Club ‘2014/15",  # ...a left curly quote before one
            "Club '11/'12/'13",  # three apostrophe years
            "Club '24/'25",  # a season
            # A U-age range, with and without apostrophes.
            "Club U13/14 Red",
            "Club 13/14U Red",
            "Club U-13/14 Red",
            "Club U'13/'14 Red",
            "Club '13/'14U Red",
            "Club GU'18/'19 Red",
            "Club U‘13/‘14 Red",  # left curly quotes
        ],
    )
    def test_left_alone(self, name):
        assert _resolve_band(name) == (name, None)


class TestSpacedUAges:
    @pytest.mark.parametrize(
        "name,expected",
        [
            ("Rush GU 12 Gold", "Rush U12 Gold"),
            ("Rush BU 12 Gold", "Rush U12 Gold"),
            ("Radnor U 17 Girls Black", "Radnor U17 Black"),
            ("Rush Girls u 19", "Rush U19"),
            ("Rush BU 19 Gold", "Rush U19 Gold"),
            ("Rush U 6 Red", "Rush U6 Red"),
            ("Rush U 14G Gold", "Rush U14 Gold"),
        ],
    )
    def test_a_spaced_u_age_is_read_as_a_u_age(self, name, expected):
        assert normalize_team_name(name) == expected

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("MK MU 12 Boys", "MK MU 2012"),
            ("Rush U 5 Red", "Rush U 5 Red"),
            ("Man U 25", "Man U 25"),
        ],
    )
    def test_a_spaced_u_without_an_age_is_left_alone(self, name, expected):
        assert normalize_team_name(name) == expected

    def test_resolve_band_reads_no_band_in_a_spaced_u_age_range(self):
        assert _resolve_band("Club GU 18/19 Red") == ("Club GU18/19 Red", None)

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("Club GU 18/19 Red", "Club GU18/19 Red"),
            ("Club U 13-14 Red", "Club U13-14 Red"),
            ("Fairhope Select U 14/15 Boys White", "Fairhope Select U14/15 White"),
        ],
    )
    def test_a_spaced_u_age_range_is_not_read_as_birth_years(self, name, expected):
        assert normalize_team_name(name, None, "u15") == expected


class TestColumnDrivesOnlyStaleUAges:
    def test_stale_u_age_rolls_from_the_column(self):
        assert normalize_team_name("S5A KENDALL U12 Elite", None, "u13") == "S5A KENDALL U13 Elite"

    def test_a_spaced_stale_u_age_rolls_from_the_column(self):
        assert normalize_team_name("Rush GU 12 Gold", None, "u13") == "Rush U13 Gold"

    def test_u_age_after_a_birth_year_still_rolls(self):
        # The year corroborates the column from inside the same name, which makes
        # these the best-evidenced rewrites in the table.
        assert normalize_team_name("2014 U12 PRE MLS I", None, "u13") == "2014 U13 PRE MLS I"

    def test_lone_birth_year_is_never_overwritten(self):
        # A birth year re-derives its own cohort every Aug 1, so it cannot go
        # stale — and rendering a label over it would delete the only token in
        # the name that can be checked afterwards.
        assert normalize_team_name("2018 Clay", None, "u11") == "2018 Clay"

    def test_contradicting_birth_year_vetoes_the_column(self):
        # 2019 is U8; a u15 column disagrees with the one token that cannot have
        # rotted, so the column is the suspect side and the name is left alone.
        assert normalize_team_name("U08B Cook Inlet SC Navy 2019", None, "u15") == "U8 Cook Inlet SC Navy 2019"

    def test_band_outranks_the_column(self):
        assert normalize_team_name("13/14B Summer", None, "u15") == "U13 Summer"

    def test_club_founding_year_is_not_an_age(self):
        # parse_age_gender's bare-two-digit branch returns U{n} for anything
        # outside 6-18, which turned "Worthington United 94" into "U94".
        assert normalize_team_name("Worthington United 94 2018 Boys Red", None, "u11") == (
            "Worthington United 94 2018 Red"
        )

    def test_unusable_column_leaves_the_age_alone(self):
        assert normalize_team_name("Rush U12 Red", None, "u20") == "Rush U12 Red"


class TestIdempotence:
    @pytest.mark.parametrize(
        "name,age_group",
        [
            ("13/14B Summer", "u15"),
            ("16/17 Girls Blue", "u12"),
            ("FC Dallas 2014-15 Red", "u11"),
            ("Diablo 2014G -2015G Wolves", "u13"),
            ("Cape Coral 2007/2008 Cyclone RL B07/08", "u17"),
            ("S5A KENDALL U12 Elite", "u13"),
            ("2014 U12 PRE MLS I", "u13"),
            ("U08B Cook Inlet SC Navy 2019", "u15"),
            ("Worthington United 94 2018 Boys Red", "u11"),
            ("BUSA 06/07 Red", "u19"),
            ("BRAUSA '11/'12 Blue", "u14"),
            ("OKC Crew '06/'07 19B", "u20"),
        ],
    )
    def test_second_pass_changes_nothing(self, name, age_group):
        first, second = _normalized_twice(name, None, age_group)
        assert second == first

    def test_collapsed_band_is_not_rerolled_to_the_column(self):
        # The regression this suite exists for. Collapsing a band destroys the
        # evidence it was there, so without the original name the U13 reads as an
        # ordinary stale label and the column rolls it to U15 — the band's answer
        # surviving exactly one weekly run.
        first, second = _normalized_twice("13/14B Summer", None, "u15")
        assert first == "U13 Summer"
        assert second == "U13 Summer"

    def test_veto_survives_a_band_that_is_no_longer_in_the_name(self):
        assert normalize_team_name("U13 Summer", None, "u15", "13/14B Summer") == "U13 Summer"
