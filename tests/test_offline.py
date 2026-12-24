"""Parser tests against saved responses -- no network."""

import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from puckscrape import _util, edge, eliteprospects as ep, espn, nhl, tsn

FIXTURES = Path(__file__).parent / "fixtures"


def soup(name):
    return BeautifulSoup((FIXTURES / name).read_bytes(), "html.parser")


@pytest.mark.parametrize("raw", [2024, "2024", "2024-25", "2024-2025", "20242025"])
def test_season_spellings(raw):
    assert _util.start_year(raw) == 2024
    assert _util.nhl_season(raw) == "20242025"
    assert _util.ep_season(raw) == "2024-2025"


@pytest.mark.parametrize("bad", ["2024-26", "24-25", "season"])
def test_bad_seasons(bad):
    with pytest.raises(ValueError):
        _util.start_year(bad)


def test_snake():
    assert _util.snake("shootingPctgPercentile") == "shooting_pctg_percentile"
    assert _util.snake("burstsOver20") == "bursts_over20"


# ---- Elite Prospects -----------------------------------------------------

def test_ep_skater_json():
    block = ep._stats_block(soup("ep_skaters_page.html"), "skater")
    assert block["pageInfo"]["hasNextPage"] is True
    rows = ep.parse_stats_json(block, "skater")
    assert len(rows) > 90
    top = rows[0]
    assert top["player"] == "Andrew Poturalski"
    assert top["position"] == "C/RW"
    assert (top["gp"], top["g"], top["a"], top["tp"]) == (59, 30, 43, 73)
    assert top["ppg"] == pytest.approx(1.24)
    assert top["link"].startswith("https://www.eliteprospects.com/player/")


def test_ep_goalie_json_types():
    block = ep._stats_block(soup("ep_goalies_page.html"), "goalie")
    rows = ep.parse_stats_json(block, "goalie")
    g = next(r for r in rows if r["gp"] and r["gp"] > 10)
    assert isinstance(g["sv_pct"], float) and 0.8 < g["sv_pct"] < 1
    assert isinstance(g["gaa"], float)
    assert isinstance(g["toi"], int)


def test_ep_postseason_skips_players_without_playoffs():
    block = ep._stats_block(soup("ep_goalies_page.html"), "goalie")
    assert len(ep.parse_stats_json(block, "goalie", "postseason")) < len(ep.parse_stats_json(block, "goalie"))


def test_ep_table_fallback_matches_json():
    s = soup("ep_skaters_page.html")
    table = ep._find_stats_table(s, "skater")
    assert table is not None and ep._find_stats_table(s, "goalie") is None
    rows = ep.parse_stats_table(table)
    assert rows[0]["team"] == "San Jose Barracuda"
    assert rows[0]["tp"] == "73"
    assert rows[0]["link"].endswith("/player/109632/andrew-poturalski")


def test_ep_player_page_parse():
    payload = {"props": {"pageProps": {"playerData": {
        "player": {"id": "1", "name": "Test Guy", "dateOfBirth": "2005-01-01",
                   "height": {"metrics": 185}, "weight": {"metrics": 88},
                   "nationality": {"name": "Sweden"}, "shoots": "L",
                   "nhlRights": {"team": {"name": "Detroit Red Wings"}, "rights": "Signed"}},
        "playerDraftSelections": {"edges": [{"year": 2023, "round": 1, "overall": 9, "teamName": "Detroit Red Wings"}]},
    }}}}
    html = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script></html>'
    row = ep.parse_player_page(BeautifulSoup(html, "html.parser"), "x")
    assert row["player"] == "Test Guy" and row["nation"] == "Sweden"
    assert row["nhl_rights"] == "Detroit Red Wings" and row["rights_status"] == "Signed"
    assert (row["draft_year"], row["draft_overall"]) == (2023, 9)


def test_ep_draft_rankings_parse():
    rows = ep.parse_draft_rankings(ep._page_props(soup("ep_draft_ranking.html")))
    assert [r["rank"] for r in rows] == [1, 2, 3, None, None]
    top = rows[0]
    assert (top["draft_year"], top["scout"], top["player"]) == (2027, "tsn-craig-button", "Landon DuPont")
    assert (top["league"], top["position"], top["shoots"]) == ("NCAA", "D", "R")
    assert (top["gp"], top["a"], top["tp"]) == (6, 6, 6)
    assert top["height_cm"] > 170 and top["link"].endswith("/player/701503/landon-dupont")
    assert rows[1]["position"] == "C/LW"


def test_ep_draft_rankings_drops_unranked(monkeypatch):
    monkeypatch.setattr(ep, "_draft_page", lambda scout=None: ep._page_props(soup("ep_draft_ranking.html")))
    assert ep.draft_rankings("tsn-craig-button")["rank"].tolist() == [1, 2, 3]
    df = ep.draft_rankings("tsn-craig-button", unranked=True)
    assert len(df) == 5 and df["rank"].isna().sum() == 2
    assert str(df["tp"].dtype) == "Int64"


def test_ep_draft_scouts(monkeypatch):
    monkeypatch.setattr(ep, "_draft_page", lambda scout=None: ep._page_props(soup("ep_draft_ranking.html")))
    df = ep.draft_scouts()
    assert df["scout"].iloc[0] == "consolidated-ranking"
    assert "tsn-craig-button" in set(df["scout"]) and (df["draft_year"] == 2027).all()


# ---- TSN -----------------------------------------------------------------

@pytest.mark.parametrize("text,inches", [("5′11", 71), ("6'1 ¾", 73.75), ("6′0", 72), ("511 ¾", 71.75),
                                         ("6'5 ¼", 77.25), ("", None)])
def test_tsn_height_inches(text, inches):
    assert tsn.height_inches(text) == inches


def test_tsn_ranking_page():
    rows = tsn.parse_ranking_page(soup("tsn_draft_ranking.html"), "https://www.tsn.ca/x")
    assert [r["rank"] for r in rows] == ["1", "2", "3", "12", "20", "29"]   # blank spacer row skipped
    top = rows[0]
    assert (top["player"], top["team"], top["league"], top["position"]) == ("Matthew Schaefer", "Erie", "OHL", "D")
    assert top["height_in"] == 73.75 and (top["gp"], top["g"], top["pts"]) == ("17", "7", "22")
    assert (top["draft_year"], top["published"], top["author"]) == (2025, "2025-06-16", "Brianne Spiker")
    goalie = rows[3]
    assert goalie["position"] == "G" and "g" not in goalie
    assert (goalie["gaa"], goalie["sv_pct"]) == ("3.05", ".903")


def test_tsn_draft_ranking_types(monkeypatch):
    class Resp:
        content = (FIXTURES / "tsn_draft_ranking.html").read_bytes()
    monkeypatch.setattr(tsn._http, "get", lambda *a, **k: Resp)
    df = tsn.draft_ranking("/nhl/some-article")
    assert df["url"].iloc[0] == "https://www.tsn.ca/nhl/some-article"
    assert str(df["rank"].dtype) == "Int64" and str(df["pts"].dtype) == "Int64"
    assert df.loc[df["position"] == "G", "sv_pct"].between(0.8, 1).all()


@pytest.mark.parametrize("published,year", [("2026-09-24", 2027), ("2025-06-16", 2025), ("2026-01-10", 2026), (None, None)])
def test_tsn_draft_year(published, year):
    assert tsn._draft_year(published) == year


# ---- NHL / Edge ----------------------------------------------------------

def test_play_by_play(monkeypatch):
    data = json.loads((FIXTURES / "pbp_2024020001.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(nhl._http, "get_json", lambda *a, **k: data)
    df = nhl.play_by_play(2024020001)
    assert {"event_type", "period", "game_seconds", "event_team", "shooting_player_name"} <= set(df.columns)
    assert not df.columns.duplicated().any()
    assert (df["home_team"] == "BUF").all() and (df["away_team"] == "NJD").all()
    goals = df[df["event_type"] == "goal"]
    assert len(goals) == data["awayTeam"]["score"] + data["homeTeam"]["score"]
    assert goals["scoring_player_name"].notna().all()
    assert df["game_seconds"].is_monotonic_increasing


def test_edge_flatten_drops_noise():
    data = json.loads((FIXTURES / "edge_skater_detail.json").read_text(encoding="utf-8"))
    flat = edge._flatten(data)
    assert flat["player_last_name"] == "McDavid"
    assert flat["skating_speed_speed_max_imperial"] == pytest.approx(23.969)
    assert not any("overlay" in k or "logo" in k for k in flat)


# ---- ESPN ----------------------------------------------------------------

def espn_fixture(name):
    return json.loads((FIXTURES / f"espn_{name}.json").read_text(encoding="utf-8"))


def fake_espn(monkeypatch, name):
    data = espn_fixture(name)
    monkeypatch.setattr(espn._http, "get_json", lambda *a, **k: data)


def test_espn_season_is_end_year():
    assert espn.espn_season("2024-25") == espn.espn_season(2024) == 2025


def test_espn_scoreboard_and_schedule_shapes(monkeypatch):
    # The scoreboard sends scores as strings, team schedules as {"value": ...} dicts.
    fake_espn(monkeypatch, "scoreboard")
    sb = espn.scoreboard("2025-04-15")
    g = sb[sb["game_id"] == 401688890].iloc[0]
    assert (g["away_team"], g["home_team"], g["home_score"]) == ("NJ", "BOS", 4)
    assert g["status"] == "Final/OT" and g["completed"]

    fake_espn(monkeypatch, "team_schedule")
    ts = espn.team_schedule("det", 2024)
    assert len(ts) == 3 and ts["home_score"].notna().all() and (ts["season"] == 2025).all()


def test_espn_standings():
    rows = espn.parse_standings(espn_fixture("standings"))
    assert len(rows) == 32
    assert {r["division"] for r in rows} == {"Atlantic Division", "Metropolitan Division",
                                             "Central Division", "Pacific Division"}
    wsh = next(r for r in rows if r["abbreviation"] == "WSH")
    assert (wsh["wins"], wsh["points"], wsh["clincher"], wsh["home"]) == (51, 111, "z", "26-9-6")


def test_espn_boxscore_and_plays():
    summary = espn_fixture("summary_401688578")
    box = espn.parse_boxscore(summary, 401688578)
    groups = {r["group"] for r in box}
    assert {"forwards", "defenses", "goalies"} <= groups
    bastian = next(r for r in box if r["player"] == "Nathan Bastian")
    assert bastian["time_on_ice"] == "10:04" and bastian["shifts"] == "17"
    goalie = next(r for r in box if r["group"] == "goalies")
    assert "saves" in goalie and "hits" not in goalie

    plays = espn.parse_plays(summary, 401688578)
    goals = [p for p in plays if p["event"] == "Goal"]
    assert len(goals) == 7
    assert goals[0]["player1"] == "Wyatt Johnston" and goals[0]["player1_role"] == "scorer"
    assert (goals[0]["x"], goals[0]["y"]) == (-72, 7)


def test_espn_play_by_play_clock_is_elapsed(monkeypatch):
    fake_espn(monkeypatch, "summary_401688578")
    df = espn.play_by_play(401688578)
    ends = df[df["event"] == "Period End"]
    assert (ends["period_seconds"] == 1200).all()


def test_espn_player_stats():
    rows = espn.parse_player_stats(espn_fixture("byathlete"))  # 2024-25 playoffs
    leon = next(r for r in rows if r["player"] == "Leon Draisaitl")
    assert (leon["goals"], leon["points"], leon["team"]) == (11, 33, "EDM")
    assert "save_pct" in leon


def test_espn_game_log():
    rows = espn.parse_game_log(espn_fixture("gamelog"), 3114727)
    assert len(rows) == 93 and len({r["game_id"] for r in rows}) == 93
    assert {r["season_type"] for r in rows} == {"2024-25 Regular Season", "2024-25 Postseason"}
    assert all("goals" in r and "time_on_ice_per_game" in r for r in rows)


def test_espn_roster_and_injuries():
    roster = espn.parse_roster(espn_fixture("roster"))
    assert roster and all(r["team"] == "DET" and r["player_id"] for r in roster)
    injuries = espn.parse_injuries(espn_fixture("injuries"))
    assert injuries and all(r["player_id"] and r["status"] for r in injuries)


def test_espn_nhl_abbrev():
    assert [espn.nhl_abbrev(a) for a in ("NJ", "TB", "UTAH", "TOR", None)] == ["NJD", "TBL", "UTA", "TOR", None]


def test_espn_match_players():
    import pandas as pd

    espn_players = pd.DataFrame([
        {"player_id": 1, "player": "Sebastian Aho", "position": "C", "team": "CAR", "games": 80},
        {"player_id": 2, "player": "Sebastian Aho", "position": "D", "team": "NYI", "games": 70},
        {"player_id": 3, "player": "Mitch Marner", "position": "RW", "team": "TOR", "games": 81},
        {"player_id": 4, "player": "Tim Stützle", "position": "C", "team": "OTT", "games": 82},
        {"player_id": 5, "player": "Matt Benning", "position": "D", "team": "TOR", "games": 7},  # traded
        {"player_id": 6, "player": "Nobody Here", "position": "G", "team": "SJ", "games": 1},
    ])
    nhl_players = pd.DataFrame([
        {"player_id": 10, "player": "Sebastian Aho", "team_abbrevs": "NYI", "games_played": 70, "goalie": False},
        {"player_id": 11, "player": "Sebastian Aho", "team_abbrevs": "CAR", "games_played": 80, "goalie": False},
        {"player_id": 12, "player": "Mitchell Marner", "team_abbrevs": "TOR", "games_played": 81, "goalie": False},
        {"player_id": 13, "player": "Tim Stutzle", "team_abbrevs": "OTT", "games_played": 82, "goalie": False},
        {"player_id": 14, "player": "Matthew Benning", "team_abbrevs": "SJS", "games_played": 7, "goalie": False},
    ])
    out = espn.match_players(espn_players, nhl_players).set_index("espn_player_id")
    assert out["nhl_player_id"].dropna().to_dict() == {1: 11, 2: 10, 3: 12, 4: 13, 5: 14}
    assert pd.isna(out.loc[6, "nhl_player_id"])
    assert out.loc[1, "match"] == "name+team" and out.loc[3, "match"] == "last name"


def test_hockeydb_team_table():
    from bs4 import BeautifulSoup
    import pandas as pd

    from puckscrape import hockeydb

    soup = BeautifulSoup((FIXTURES / "hockeydb_team.html").read_bytes(), "html.parser")
    rows = hockeydb._team_table(soup)
    assert len(rows) == 5
    k = rows[0]
    assert (k["pid"], k["player"], k["pos"], k["gp"], k["pts"], k["po_pts"], k["age"]) == \
        (56745, "Ilya Kovalchuk", "L", 53, 63, 10, 34)
    assert rows[-2]["po_gp"] is pd.NA        # "--" (no playoffs) is missing, not 0
    assert rows[-1]["pos"] == "G"


def test_stats_report_pages_past_the_api_cap(monkeypatch):
    """The stats API returns at most 100 rows per request, so every report must be paged."""
    from puckscrape import nhl
    rows = [{"playerId": i} for i in range(250)]

    def fake(url, params=None, **kw):
        assert params.get("sort"), "unsorted pages overlap on the live API"
        # the live API 400s on anything but this shape: required flags, compact JSON sort, terms in this order
        assert list(params) == ["isAggregate", "isGame", "sort", "start", "limit", "cayenneExp"]
        assert params["sort"] == '[{"property":"playerId","direction":"ASC"}]'
        assert params["cayenneExp"] == "gameTypeId=2 and seasonId<=20262027 and seasonId>=20262027"
        s = params["start"]
        return {"data": rows[s:s + 100], "total": len(rows)}

    monkeypatch.setattr(nhl._http, "get_json", fake)
    assert len(nhl.skater_stats(2026, report="bios")) == 250


def _toi_report(number, name, rows):
    shifts = "".join(f'<tr class="oddColor">{"".join(f"<td>{c}</td>" for c in r)}</tr>' for r in rows)
    return (f'<table><tr><td class="playerHeading + border" colspan="8">{number} {name}</td></tr>{shifts}'
            '<tr><td>1</td><td>20</td><td>00:45</td><td>15:02</td><td>10:00</td><td>01:00</td></tr></table>').encode()


def test_shifts_fall_back_to_the_html_reports(monkeypatch):
    # The shift charts endpoint answers with no rows for whole blocks of finished games.
    game = {"awayTeam": {"id": 1, "abbrev": "AAA"}, "homeTeam": {"id": 2, "abbrev": "HHH"},
            "rosterSpots": [{"teamId": t, "playerId": p, "sweaterNumber": 9, "firstName": {"default": "A"},
                             "lastName": {"default": n}} for t, p, n in ((1, 100, "Away"), (2, 200, "Home"))]}
    reports = {"TV": _toi_report(9, "AWAY, A", [("1", "1", "0:10 / 19:50", "0:55 / 19:05", "00:45", "&nbsp;"),
                                               ("2", "OT", "1:00 / 4:00", "1:30 / 3:30", "00:30", "G")]),
               "TH": _toi_report(9, "HOME, A", [("1", "2", "0:00 / 20:00", "1:00 / 19:00", "01:00", "&nbsp;")])}
    monkeypatch.setattr(nhl._http, "get_json", lambda url, **k: {"data": [], "total": 0} if "shiftcharts" in url else game)
    monkeypatch.setattr(nhl._http, "get", lambda url, **k: type("R", (), {"content": reports[url.split("/")[-1][:2]]}))
    df = nhl.shifts(2026020154)
    assert list(zip(df.player_id, df.team_abbrev, df.period, df.start_seconds, df.end_seconds)) == [
        (100, "AAA", 1, 10, 55), (200, "HHH", 2, 0, 60), (100, "AAA", 4, 60, 90)]
