"""Tests of the workspace specs, the equity-curve series and the compositions: payloads, thinning, formatting, search views and run comparison.

The `_*_` constants are the expected baseline output of the point helpers over `BARS` and `SERIES`.
"""
import random
from datetime import datetime, timedelta

from Library.Statistic import (
    BENCHMARK_BETA,
    BENCHMARK_CORRELATION,
    BENCHMARK_LABEL,
    NET_TOTAL_AGGREGATED,
    NET_TOTAL_INDIVIDUAL,
    PROFITFACTOR,
    SHARPERATIOANN,
    STATISTICS_METRICS_LABEL,
    TOTALTRADESVALUE,
    backtest,
    compare,
    covariant,
    distribution,
    diurnal,
    excursion,
    headline,
    overwater,
    periodic,
    rolling,
    stitch,
    tabulate,
    trace,
    transpose,
    underwater,
    walkforward
)
from Library.Statistic.Workspace import (
    SeriesType,
    AxisType,
    FormatType,
    AlignType,
    PointAPI,
    MarkerAPI,
    LineAPI,
    SpanAPI,
    DealAPI,
    SeriesAPI,
    PaneAPI,
    ColumnAPI,
    SheetAPI,
    WorkspaceAPI
)

BARS = [(datetime(2024, 1, 1, hour), 1.0 + hour / 100, 1.02 + hour / 100, 0.99 + hour / 100, 1.01 + hour / 100) for hour in range(12)]
SERIES = [(datetime(2024, 1, 1, hour), float(hour)) for hour in range(12)]
_EPOCHS_ = [1704067200, 1704070800, 1704074400, 1704078000, 1704081600, 1704085200, 1704088800, 1704092400, 1704096000, 1704099600, 1704103200, 1704106800]
_COMPACT_ = {'a': 1.123457, 'b': [2.987654, {'c': 3.141593}], 'd': 'text', 'e': True, 'f': 7}
_ROWS_ = [{"UID": "a", "Name": "Alpha", "Score": 1}, {"UID": "b", "Name": BENCHMARK_BETA, "Score": 2}]
_UNIQUE_ = [{'time': 1, 'value': 2.0}, {'time': 2, 'value': 3.0}, {'time': 3, 'value': 9.0}]
_CANDLES_ = [{'time': 1704067200, 'open': 1.0, 'high': 1.02, 'low': 0.99, 'close': 1.01}, {'time': 1704070800, 'open': 1.01, 'high': 1.03, 'low': 1.0, 'close': 1.02}, {'time': 1704074400, 'open': 1.02, 'high': 1.04, 'low': 1.01, 'close': 1.03}, {'time': 1704078000, 'open': 1.03, 'high': 1.05, 'low': 1.02, 'close': 1.04}, {'time': 1704081600, 'open': 1.04, 'high': 1.06, 'low': 1.03, 'close': 1.05}, {'time': 1704085200, 'open': 1.05, 'high': 1.07, 'low': 1.04, 'close': 1.06}, {'time': 1704088800, 'open': 1.06, 'high': 1.08, 'low': 1.05, 'close': 1.07}, {'time': 1704092400, 'open': 1.07, 'high': 1.09, 'low': 1.06, 'close': 1.08}, {'time': 1704096000, 'open': 1.08, 'high': 1.1, 'low': 1.07, 'close': 1.09}, {'time': 1704099600, 'open': 1.09, 'high': 1.11, 'low': 1.08, 'close': 1.1}, {'time': 1704103200, 'open': 1.1, 'high': 1.12, 'low': 1.09, 'close': 1.11}, {'time': 1704106800, 'open': 1.11, 'high': 1.1300000000000001, 'low': 1.1, 'close': 1.12}]
_LINE_ = [{'time': 1704067200, 'value': 0.0}, {'time': 1704070800, 'value': 1.0}, {'time': 1704074400, 'value': 2.0}, {'time': 1704078000, 'value': 3.0}, {'time': 1704081600, 'value': 4.0}, {'time': 1704085200, 'value': 5.0}, {'time': 1704088800, 'value': 6.0}, {'time': 1704092400, 'value': 7.0}, {'time': 1704096000, 'value': 8.0}, {'time': 1704099600, 'value': 9.0}, {'time': 1704103200, 'value': 10.0}, {'time': 1704106800, 'value': 11.0}]
_CONFORM_ = [(datetime(2024, 1, 1, 0, 0), 0.0), (datetime(2024, 1, 1, 1, 0), 0.0), (datetime(2024, 1, 1, 2, 0), 0.0), (datetime(2024, 1, 1, 3, 0), 0.0), (datetime(2024, 1, 1, 4, 0), 0.0), (datetime(2024, 1, 1, 5, 0), 5.0), (datetime(2024, 1, 1, 6, 0), 5.0), (datetime(2024, 1, 1, 7, 0), 5.0), (datetime(2024, 1, 1, 8, 0), 5.0), (datetime(2024, 1, 1, 9, 0), 9.0), (datetime(2024, 1, 1, 10, 0), 9.0), (datetime(2024, 1, 1, 11, 0), 9.0)]
_REBASE_ = [(datetime(2024, 1, 1, 0, 0), None), (datetime(2024, 1, 1, 1, 0), 100.0), (datetime(2024, 1, 1, 2, 0), 200.0), (datetime(2024, 1, 1, 3, 0), 300.0), (datetime(2024, 1, 1, 4, 0), 400.0), (datetime(2024, 1, 1, 5, 0), 500.0), (datetime(2024, 1, 1, 6, 0), 600.0), (datetime(2024, 1, 1, 7, 0), 700.0), (datetime(2024, 1, 1, 8, 0), 800.0), (datetime(2024, 1, 1, 9, 0), 900.0), (datetime(2024, 1, 1, 10, 0), 1000.0), (datetime(2024, 1, 1, 11, 0), 1100.0)]
_BOUND_ = 20.0
_CELLS_ = ['', 'Yes', 'No', '12.5', '1,200', 'text', '1 · 2 · 3']

def test_epoch_matches_baseline():
    """Epoch converts numbers, datetimes and dates to the baseline seconds."""
    assert [PointAPI.epoch(stamp) for stamp, *_ in BARS] == _EPOCHS_

def test_compact_matches_baseline():
    """Compact matches baseline."""
    payload = {"a": 1.123456789, "b": [2.987654321, {"c": 3.14159265358979}], "d": "text", "e": True, "f": 7}
    assert PointAPI.compact(payload) == _COMPACT_

def test_unique_matches_baseline():
    """Unique matches baseline."""
    points = [{"time": 3, "value": 1.0}, {"time": 1, "value": 2.0}, {"time": 3, "value": 9.0}, {"time": 2, "value": 3.0}]
    assert PointAPI.unique(points) == _UNIQUE_

def test_candles_and_line_match_baseline():
    """Candles and line match baseline."""
    assert PointAPI.candles(BARS) == _CANDLES_
    assert PointAPI.line(SERIES) == _LINE_

def test_conform_matches_baseline():
    """Conform matches baseline."""
    spine = [bar[0] for bar in BARS]
    sparse = [SERIES[0], SERIES[5], SERIES[9]]
    assert PointAPI.conform(sparse, spine) == _CONFORM_

def test_rebase_matches_baseline():
    """Rebase matches baseline."""
    assert PointAPI.rebase(SERIES) == _REBASE_

def test_bound_matches_baseline():
    """Bound matches baseline."""
    points = PointAPI.line(SERIES)
    assert PointAPI.bound(points, [{"price": 20.0}]) == _BOUND_
    assert PointAPI.bound(points, [LineAPI(price=20.0)]) == _BOUND_

def test_cell_matches_baseline():
    """Cell matches baseline."""
    assert [PointAPI.cell(value) for value in (None, True, False, 12.5, 1200, "text", [1, 2, 3])] == _CELLS_

def test_cell_formats_timestamps():
    """Cell formats timestamps."""
    assert PointAPI.cell(datetime(2024, 5, 4, 13, 30, 15)) == "2024-05-04 13:30:15"

def _walk_(count: int) -> list:
    """Builds a random walk, one value a minute.

    Args:
        count: The number of values.
    """
    chance, value, walk = random.Random(7), 0.0, []
    for index in range(count):
        value += chance.gauss(0.0, 1.0)
        walk.append((index * 60, value))
    return walk

def _candled_(count: int) -> list:
    """Builds bar rows `(time, open, high, low, close, open time, volume)` around a random walk.

    Args:
        count: The number of bars.
    """
    walk = _walk_(count + 1)
    return [(stamp, value, max(value, following) + 0.5, min(value, following) - 0.5, following, stamp, 10 + stamp % 7) for (stamp, value), (_, following) in zip(walk, walk[1:])]

def test_a_thinned_chart_keeps_every_peak_and_trough():
    """A million points thinned to the budget keep both ends, the highest and the lowest value, and the two extremes of every stretch between the ends."""
    walk = _walk_(1_000_000)
    thinned = PointAPI.thin(walk, 20_000)
    assert len(thinned) == 20_000 and thinned[0] == walk[0] and thinned[-1] == walk[-1]
    stamps, values = [stamp for stamp, _ in thinned], [value for _, value in thinned]
    assert stamps == sorted(set(stamps)) and max(values) == max(value for _, value in walk) and min(values) == min(value for _, value in walk)
    for first, second, following in list(zip(thinned[1::2], thinned[2::2], [*thinned[3::2]]))[::997]:
        stretch = [value for _, value in walk[first[0] // 60:following[0] // 60]]
        assert sorted((first[1], second[1])) == [min(stretch), max(stretch)]

def test_thinned_bars_are_the_bars_of_the_minutes_they_cover():
    """Thinned bars open with the first, close with the last, reach the highest and the lowest, and add up the volume of the bars they cover."""
    bars = _candled_(1_000)
    thinned = PointAPI.bunch(bars, 100)
    assert len(thinned) == 100 and thinned[0] == bars[0] and thinned[-1] == bars[-1]
    assert sum(bar[6] for bar in thinned) == sum(bar[6] for bar in bars)
    for bar, following in zip(thinned, thinned[1:]):
        covered = bars[bar[0] // 60:following[0] // 60]
        assert bar == (covered[0][0], covered[0][1], max(row[2] for row in covered), min(row[3] for row in covered), covered[-1][4], covered[0][5], sum(row[6] for row in covered))

def test_a_series_within_the_budget_is_left_as_it_is():
    """A series and bars no longer than the budget are returned unchanged."""
    walk, bars = _walk_(100), _candled_(100)
    assert PointAPI.thin(walk, 100) is walk and PointAPI.bunch(bars, 100) is bars and PointAPI.thin([], 100) == []

def test_a_stretch_without_a_value_stays_empty():
    """The moments before a series begins have no value once thinned, so the line begins where the series does."""
    rows = [(stamp, None if index < 500 else value) for index, (stamp, value) in enumerate(_walk_(1_000))]
    thinned = PointAPI.thin(rows, 100)
    assert all(value is None for stamp, value in thinned if stamp < 480 * 60) and all(value is not None for stamp, value in thinned if stamp >= 500 * 60)

def test_a_backtest_draws_every_pane_on_the_same_moments_and_keeps_its_tables_whole():
    """A long backtest draws at most the given number of moments, the same ones in every pane, while its tables count every trade."""
    bars = [(datetime(2024, 1, 1) + timedelta(seconds=bar[0]), *bar[1:5], datetime(2024, 1, 1) + timedelta(seconds=bar[0]), bar[6]) for bar in _candled_(5_000)]
    equity = [(bar[0], 10_000.0 + bar[4]) for bar in bars]
    trades = [(index, "Buy", bars[index * 10][0], bars[index * 10 + 5][0], 1.0, 2.0, 1.0) for index in range(450)]
    drawn = backtest(title="T", bars=bars, equity=equity, balance=equity[:1], trades=trades, points=200)
    series = {each.key: each.data for pane in drawn.panes for each in pane.series}
    moments = {point["time"] for point in series["candles"]}
    assert len(moments) == 200 and {"candles", "close", "traded", "balance", "equity", "underwater", "strategy", "rsharpe"} <= set(series)
    assert all({point["time"] for point in data} <= moments for data in series.values())
    assert max(point["value"] for point in series["equity"]) == max(value for _, value in equity) and min(point["value"] for point in series["equity"]) == min(value for _, value in equity)
    assert next(sheet for sheet in drawn.sheets if sheet.name == "Excursion").height == 450

def test_series_payload_resolves_enums():
    """Series payload resolves enums."""
    series = SeriesAPI(key="c", name="Candles", kind=SeriesType.Candlestick, axis=AxisType.Left, data=[], toggle=False)
    payload = series.payload()
    assert payload["type"] == "candlestick"
    assert payload["axis"] == "left"
    assert "toggle" not in payload

def test_series_accepts_string_enums():
    """Series accepts string enums."""
    assert SeriesAPI(key="a", name="A", kind="Histogram", axis="Right").payload()["type"] == "histogram"

def test_pane_payload_prunes_optionals():
    """Pane payload prunes optionals."""
    payload = PaneAPI(id="price", title="Price", format=FormatType.Price).payload()
    assert payload["format"] == "price"
    assert "bound" not in payload and "datum" not in payload

def test_marker_line_glyph_deal_span_payloads():
    """The marker, line, deal and span payloads render their fields."""
    stamp = datetime(2024, 1, 1)
    assert MarkerAPI(time=stamp, uid=7).payload()["time"] == PointAPI.epoch(stamp)
    assert LineAPI(price=1.5, title="Cap").payload() == {"price": 1.5, "title": "Cap", "color": "band", "style": 2}
    assert DealAPI(uid=3, points=[]).payload()["uid"] == "3"
    span = SpanAPI(entry=stamp, exit=None, direction="Buy").payload()
    assert span["entry"] == PointAPI.epoch(stamp) and span["exit"] is None

def test_column_payload_defaults_label():
    """Column payload defaults label."""
    assert ColumnAPI(name="UID").payload() == {"name": "UID", "label": "UID"}
    assert ColumnAPI(name="Net", label="Net PnL", align=AlignType.Right).payload()["align"] == "right"

def test_sheet_frame_builds_rows_and_keys():
    """Sheet frame builds rows and keys."""
    rows = [{"UID": 1, "Net": 12.5}, {"UID": [2, 3], "Net": None}]
    sheet = SheetAPI.frame("Trades", ["UID", "Net"], rows).payload()
    assert sheet["rows"] == [["1", "12.5"], ["2 · 3", ""]]
    assert sheet["keys"] == [["1"], ["2", "3"]]
    assert sheet["height"] == 2 and sheet["shown"] == 2

def test_sheet_frame_marks_markdown_columns():
    """Sheet frame marks markdown columns."""
    sheet = SheetAPI.frame("T", ["UID", "Status"], [{"UID": 1, "Status": "<b>ok</b>"}], markdown={"Status"}).payload()
    assert sheet["columns"][1]["markdown"] is True
    assert "markdown" not in sheet["columns"][0]

def test_sheet_frame_without_key_column():
    """Sheet frame without key column."""
    assert SheetAPI.frame("T", ["Name"], [{"Name": "a"}]).payload()["keys"] == []

def test_workspace_payload_flags_last_pane():
    """Workspace payload flags last pane."""
    workspace = WorkspaceAPI(title="W", panes=[PaneAPI(id="a"), PaneAPI(id="b")])
    panes = workspace.payload()["panes"]
    assert panes[0]["last"] is False and panes[1]["last"] is True

def test_workspace_payload_defaults_and_prune():
    """Workspace payload defaults and prune."""
    payload = WorkspaceAPI(title="W", markers=True, dealmap=False).payload()
    assert payload["defaults"] == {"markers": True, "deals": False}
    assert "theme" not in payload and "outbound" not in payload and "navigation" not in payload

def test_workspace_timeline_is_sorted_union():
    """Workspace timeline is sorted union."""
    workspace = WorkspaceAPI(panes=[
        PaneAPI(id="a", series=[SeriesAPI(key="x", name="X", data=[{"time": 30, "value": 1.0}, {"time": 10, "value": 2.0}])]),
        PaneAPI(id="b", series=[SeriesAPI(key="y", name="Y", data=[{"time": 20, "value": 3.0}, {"time": 10, "value": 4.0}])])])
    assert workspace.payload()["timeline"] == [{"time": 10}, {"time": 20}, {"time": 30}]

def test_workspace_encode_is_json():
    """Workspace encode is JSON."""
    import json
    workspace = WorkspaceAPI(title="W", panes=[PaneAPI(id="a")])
    assert json.loads(workspace.encode())["title"] == "W"

def test_workspace_document_embeds_assets():
    """Workspace document embeds assets."""
    document = WorkspaceAPI(title="Doc", panes=[PaneAPI(id="a")]).document()
    assert "LightweightCharts" in document
    assert "lightweight-payload" in document
    assert '"title":"Doc"' in document
    assert "__PAYLOAD__" not in document and "__LIBRARY__" not in document and "__STYLES__" not in document and "__RUNTIME__" not in document

def test_sheet_marks_editable_columns_and_spares_the_key():
    """Sheet marks editable columns and spares the key."""
    sheet = SheetAPI.frame("Rows", ["UID", "Name", "Score"], _ROWS_, editable=("UID", "Name", "Score"))
    assert [column.editable for column in sheet.columns] == [False, True, True]

def test_sheet_without_editable_marks_nothing():
    """Sheet without editable marks nothing."""
    sheet = SheetAPI.frame("Rows", ["UID", "Name", "Score"], _ROWS_)
    assert not any(column.editable for column in sheet.columns)

def test_column_payload_carries_editable_only_when_set():
    """Column payload carries editable only when set."""
    assert "editable" not in ColumnAPI(name="Name").payload()
    assert ColumnAPI(name="Name", editable=True).payload()["editable"] is True

def test_workspace_payload_carries_the_edit_channel():
    """Workspace payload carries the edit channel."""
    import json
    payload = json.loads(WorkspaceAPI(title="T", sheets=[], edition={"name": "edit"}).encode())
    assert payload["edition"] == {"name": "edit"}

def test_workspace_without_edition_omits_the_channel():
    """Workspace without edition omits the channel."""
    import json
    assert "edition" not in json.loads(WorkspaceAPI(title="T", sheets=[]).encode())

def test_underwater_measures_depth_from_the_running_peak():
    """Underwater measures depth from the running peak."""
    series = underwater([(1, 100.0), (2, 110.0), (3, 88.0), (4, 120.0)])
    assert [round(value, 6) for _, value in series] == [0.0, 0.0, -20.0, 0.0]

def test_underwater_skips_missing_values():
    """Underwater skips missing values."""
    assert [stamp for stamp, _ in underwater([(1, 100.0), (2, None), (3, 90.0)])] == [1, 3]

def test_periodic_compounds_months_into_a_year_total():
    """Periodic compounds months into a year total."""
    rows = periodic([(datetime(2024, 1, 31), 100.0), (datetime(2024, 2, 29), 110.0), (datetime(2024, 3, 31), 99.0)])
    assert len(rows) == 1
    assert rows[0]["Year"] == "2024"
    assert (rows[0]["Jan"], rows[0]["Feb"], rows[0]["Mar"]) == (0.0, 10.0, -10.0)
    assert rows[0]["Apr"] is None
    assert rows[0]["Year Total"] == -1.0

def test_periodic_returns_nothing_without_timestamps():
    """Periodic returns nothing without timestamps."""
    assert periodic([(1, 100.0), (2, 110.0)]) == []

def test_rolling_reports_annualized_sharpe_and_volatility():
    """Rolling reports annualized Sharpe and volatility."""
    sharpes, volatilities = rolling([(1, 100.0), (2, 110.0), (3, 99.0), (4, 108.9)], window=2, periods=4.0)
    assert [stamp for stamp, _ in sharpes] == [3, 4]
    assert [round(value, 6) for _, value in sharpes] == [0.0, 0.0]
    assert [round(value, 4) for _, value in volatilities] == [28.2843, 28.2843]

def test_rolling_needs_more_samples_than_the_window():
    """Rolling needs more samples than the window."""
    assert rolling([(1, 100.0), (2, 110.0)], window=2) == ([], [])

def test_covariant_recovers_unit_beta_from_a_proportional_benchmark():
    """Covariant recovers unit beta from a proportional benchmark."""
    betas = covariant([(1, 100.0), (2, 110.0), (3, 99.0), (4, 108.9)], [(1, 50.0), (2, 55.0), (3, 49.5), (4, 54.45)], window=2)
    assert [stamp for stamp, _ in betas] == [3, 4]
    assert [round(value, 6) for _, value in betas] == [1.0, 1.0]

def test_covariant_pairs_only_shared_timestamps():
    """Covariant pairs only shared timestamps."""
    assert covariant([(1, 100.0), (2, 110.0)], [(3, 50.0), (4, 55.0)], window=1) == []

def test_distribution_buckets_returns():
    """Distribution buckets returns."""
    assert [(round(edge, 6), count) for edge, count in distribution([(1, 100.0), (2, 110.0), (3, 99.0), (4, 108.9)], buckets=2)] == [(-5.0, 1), (5.0, 2)]

def test_distribution_needs_one_return_per_bucket():
    """Distribution needs one return per bucket."""
    assert distribution([(1, 100.0), (2, 110.0)], buckets=41) == []

def test_excursion_measures_both_extremes_within_the_holding_window():
    """Excursion measures both extremes within the holding window."""
    bars = [(datetime(2024, 1, day), 100.0, 102.0 + day, 98.0 - day, 100.0 + day) for day in range(1, 6)]
    rows = excursion(bars, [(1, "Buy", datetime(2024, 1, 1), datetime(2024, 1, 5), 100.0, 104.0, 40.0)])
    assert rows[0]["MFE (%)"] == 7.0 and rows[0]["MAE (%)"] == 7.0
    assert rows[0]["Result (%)"] == 4.0 and rows[0]["Efficiency (%)"] == 57.14

def test_excursion_mirrors_the_extremes_for_a_short():
    """Excursion mirrors the extremes for a short."""
    bars = [(datetime(2024, 1, day), 100.0, 102.0 + day, 98.0 - day, 100.0 + day) for day in range(1, 6)]
    rows = excursion(bars, [(2, "Sell", datetime(2024, 1, 2), datetime(2024, 1, 4), 100.0, 97.0, 30.0)])
    assert rows[0]["MFE (%)"] == 6.0 and rows[0]["MAE (%)"] == 6.0
    assert rows[0]["Result (%)"] == 3.0 and rows[0]["Efficiency (%)"] == 50.0

def test_excursion_runs_an_open_trade_to_the_last_bar():
    """Excursion runs an open trade to the last bar."""
    bars = [(datetime(2024, 1, day), 100.0, 102.0 + day, 98.0 - day, 100.0 + day) for day in range(1, 6)]
    rows = excursion(bars, [(3, "Buy", datetime(2024, 1, 1), None, 100.0, None, None)])
    assert rows[0]["MFE (%)"] == 7.0 and rows[0]["Result (%)"] is None and rows[0]["Efficiency (%)"] is None

def test_excursion_ignores_trades_without_an_entry_price():
    """Excursion ignores trades without an entry price."""
    bars = [(datetime(2024, 1, 1), 100.0, 101.0, 99.0, 100.0)]
    assert excursion(bars, [(1, "Buy", datetime(2024, 1, 1), None, None, None, None)]) == []

def _payload_(name, points, metrics):
    """Builds a minimal stored payload with one growth series and a net sheet.

    Args:
        name: The series name.
        points: The series points.
        metrics: Rows of label, individual value and aggregated value.
    """
    return {"panes": [{"id": "growth", "series": [{"key": "strategy", "name": name, "data": points}]}],
            "sheets": [{"name": "Net", "columns": [{"name": STATISTICS_METRICS_LABEL}, {"name": NET_TOTAL_INDIVIDUAL}, {"name": NET_TOTAL_AGGREGATED}],
                        "rows": [[label, individual, aggregated] for label, individual, aggregated in metrics]}]}

def test_diurnal_keeps_the_last_value_of_each_day():
    """Diurnal keeps the last value of each day."""
    points = [{"time": 86400 + 3600, "value": 1.0}, {"time": 86400 + 7200, "value": 2.0}, {"time": 172800, "value": 3.0}]
    assert diurnal(points) == [{"time": 86400, "value": 2.0}, {"time": 172800, "value": 3.0}]

def test_diurnal_drops_empty_values():
    """Diurnal drops empty values."""
    assert diurnal([{"time": 0, "value": None}, {"time": 0, "value": 5.0}]) == [{"time": 0, "value": 5.0}]

def test_tabulate_reads_the_named_column_not_the_last():
    """Tabulate reads the named column not the last."""
    payload = _payload_("A", [], [(TOTALTRADESVALUE, "37", "25")])
    assert tabulate(payload, "Net", NET_TOTAL_INDIVIDUAL) == {TOTALTRADESVALUE: "37"}
    assert tabulate(payload, "Net") == {TOTALTRADESVALUE: "25"}

def test_tabulate_falls_back_to_the_last_column_when_the_name_is_absent():
    """Tabulate falls back to the last column when the name is absent."""
    payload = _payload_("A", [], [(PROFITFACTOR, "1.1", "1.2")])
    assert tabulate(payload, "Net", "Missing Column") == {PROFITFACTOR: "1.2"}

def test_trace_finds_a_series_and_tolerates_absence():
    """Trace finds a series and tolerates absence."""
    payload = _payload_("A", [{"time": 0, "value": 100.0}], [])
    assert trace(payload, "growth", "strategy") == [{"time": 0, "value": 100.0}]
    assert trace(payload, "growth", "missing") == []
    assert trace(payload, "missing", "strategy") == []

def test_compare_builds_one_series_per_run_and_a_metric_row():
    """Compare builds one series per run and a metric row."""
    first = _payload_("A", [{"time": 0, "value": 100.0}, {"time": 86400, "value": 110.0}], [(PROFITFACTOR, "1.1", "9.9")])
    second = _payload_("B", [{"time": 0, "value": 100.0}, {"time": 86400, "value": 90.0}], [(PROFITFACTOR, "0.8", "9.9")])
    space = compare([("Run A", first), ("Run B", second)])
    assert [series.name for series in space.panes[0].series] == ["Run A", "Run B"]
    sheet = space.sheets[0]
    assert [column.name for column in sheet.columns] == ["Metric", "Run A", "Run B"]
    assert sheet.rows == [[PROFITFACTOR, "1.1", "0.8"]]

def test_compare_skips_runs_without_a_curve():
    """Compare skips runs without a curve."""
    payload = _payload_("A", [{"time": 0, "value": 100.0}], [])
    space = compare([("Run A", payload), ("Run B", {"panes": [], "sheets": []})])
    assert [series.name for series in space.panes[0].series] == ["Run A"]

def test_compare_names_the_basis_only_when_the_runs_disagree():
    """Compare names the basis only when the runs disagree."""
    backtested = _payload_("A", [{"time": 0, "value": 100.0}, {"time": 86400, "value": 110.0}], [])
    searched = _payload_("A", [{"time": 0, "value": 100.0}, {"time": 86400, "value": 105.0}], [])
    searched["headline"] = "walkforward"
    searched["panes"].append({"id": "walkforward", "series": [{"key": "rolling", "data": [{"time": 0, "value": 100.0}, {"time": 86400, "value": 104.0}]}]})
    space = compare([("Run A", backtested), ("Run B", searched)])
    assert [series.name for series in space.panes[0].series] == ["Run A · Growth", "Run B · Walk-Forward"]
    assert space.sheets[0].rows[0] == ["Curve", "Growth", "Walk-Forward"]

def test_compare_prefers_the_walk_forward_curve_of_a_searched_run():
    """Compare prefers the walk-forward curve of a searched run."""
    searched = _payload_("A", [{"time": 0, "value": 100.0}, {"time": 86400, "value": 110.0}], [])
    searched["headline"] = "walkforward"
    searched["panes"].append({"id": "walkforward", "series": [{"key": "rolling", "data": [{"time": 0, "value": 100.0}, {"time": 86400, "value": 104.0}]}]})
    other = dict(searched)
    space = compare([("Run A", searched), ("Run B", other)])
    assert space.panes[0].series[0].data[-1]["value"] == 104.0
    assert [series.name for series in space.panes[0].series] == ["Run A", "Run B"]

def test_compare_without_any_curve_yields_an_empty_workspace():
    """Compare without any curve yields an empty workspace."""
    space = compare([("Run A", {"panes": [], "sheets": []})])
    assert space.panes == [] and space.sheets == []

def test_cell_keeps_large_values_out_of_scientific_notation():
    """Cell keeps large values out of scientific notation."""
    assert PointAPI.cell(10000000.0) == "10,000,000"
    assert PointAPI.cell(12345678.9) == "12,345,679"
    assert PointAPI.cell(9863.456) == "9,863.456"

def test_cell_keeps_seven_significant_digits_below_one():
    """Cell keeps seven significant digits below one."""
    assert PointAPI.cell(-0.0008794785) == "-0.0008794785"
    assert PointAPI.cell(0.5) == "0.5"
    assert PointAPI.cell(0.0) == "0"

def test_cell_falls_back_to_exponent_at_the_extremes():
    """Cell falls back to exponent at the extremes."""
    assert PointAPI.cell(1e-05) == "1e-05"
    assert PointAPI.cell(1e16) == "1e+16"

def test_transpose_reads_a_row_per_entity_sheet():
    """Transpose reads a row per entity sheet."""
    payload = {"sheets": [{"name": BENCHMARK_LABEL,
                           "columns": [{"name": BENCHMARK_LABEL}, {"name": BENCHMARK_BETA}, {"name": BENCHMARK_CORRELATION}],
                           "rows": [["Strategy", "", ""], ["Buy & Hold", "0.13", "0.55"]]}]}
    assert transpose(payload, BENCHMARK_LABEL) == {BENCHMARK_BETA: "0.13", BENCHMARK_CORRELATION: "0.55"}

def test_transpose_returns_nothing_when_only_the_skipped_row_exists():
    """Transpose returns nothing when only the skipped row exists."""
    payload = {"sheets": [{"name": BENCHMARK_LABEL, "columns": [{"name": BENCHMARK_LABEL}, {"name": BENCHMARK_BETA}],
                           "rows": [["Strategy", ""]]}]}
    assert transpose(payload, BENCHMARK_LABEL) == {}
    assert transpose(payload, "Missing") == {}

def test_overwater_measures_recovery_since_the_last_peak():
    """Overwater measures recovery since the last peak."""
    series = overwater([(1, 100.0), (2, 110.0), (3, 88.0), (4, 99.0), (5, 120.0), (6, 114.0)])
    assert [round(value, 4) for _, value in series] == [0.0, 0.0, 0.0, 12.5, 0.0, 0.0]

def test_overwater_and_underwater_both_reset_at_every_new_peak():
    """Overwater and underwater both reset at every new peak."""
    equity = [(1, 100.0), (2, 110.0), (3, 88.0), (4, 99.0), (5, 120.0), (6, 114.0)]
    depths = dict(underwater(equity))
    rises = dict(overwater(equity))
    for stamp in (2, 5):
        assert depths[stamp] == 0.0 and rises[stamp] == 0.0

def test_overwater_skips_missing_values():
    """Overwater skips missing values."""
    assert [stamp for stamp, _ in overwater([(1, 100.0), (2, None), (3, 90.0)])] == [1, 3]

def test_compare_prefers_net_metrics_over_a_benchmark_of_the_same_name():
    """Compare prefers net metrics over a benchmark of the same name."""
    payload = {"panes": [{"id": "growth", "series": [{"key": "strategy", "name": "A",
                                                      "data": [{"time": 0, "value": 100.0}]}]}],
               "sheets": [{"name": "Net",
                           "columns": [{"name": STATISTICS_METRICS_LABEL}, {"name": NET_TOTAL_INDIVIDUAL}],
                           "rows": [[SHARPERATIOANN, "0.9"]]},
                          {"name": BENCHMARK_LABEL,
                           "columns": [{"name": BENCHMARK_LABEL}, {"name": SHARPERATIOANN}, {"name": BENCHMARK_BETA}],
                           "rows": [["Strategy", "", ""], ["Buy & Hold", "-0.3", "0.13"]]}]}
    sheet = compare([("Run A", payload)]).sheets[0]
    values = {row[0]: row[1] for row in sheet.rows}
    assert values[SHARPERATIOANN] == "0.9"
    assert values[BENCHMARK_BETA] == "0.13"

def _fold_(index: int, opening: float, closing: float, month: int) -> dict:
    """Builds a walk-forward fold record with a two-point equity curve.

    Args:
        index: The fold number.
        opening: The equity at the fold's start.
        closing: The equity at the fold's end.
        month: The month the fold starts, three months long.
    """
    return {"Fold": index, "Parameters": f"Baseline=EMA/{index}", "Start": datetime(2020, month, 1),
            "Stop": datetime(2020, month + 3, 1), "Training": float(index), "Validation": float(index) / 2,
            "Settings": {"Baseline": f"EMA/{index}"},
            "Equity": [(datetime(2020, month, 1), opening), (datetime(2020, month + 3, 1), closing)]}

def test_stitch_compounds_each_fold_onto_the_previous_level():
    """Stitch compounds each fold onto the previous level."""
    curve, marks = stitch([_fold_(1, 10000.0, 11000.0, 1), _fold_(2, 12000.0, 10800.0, 4)])
    assert [round(value, 4) for _, value in curve] == [100.0, 110.0, 110.0, 99.0]
    assert [mark["Return (%)"] for mark in marks] == [10.0, -10.0]
    assert [mark["Opening"] for mark in marks] == [100.0, 110.0]

def test_stitch_starts_every_run_at_one_hundred():
    """Stitch starts every run at one hundred."""
    curve, _ = stitch([_fold_(1, 47.5, 47.5, 1)])
    assert curve[0][1] == 100.0

def test_stitch_ignores_a_fold_that_never_traded():
    """Stitch ignores a fold that never traded."""
    curve, marks = stitch([{"Fold": 1, "Equity": []}, _fold_(2, 100.0, 110.0, 1)])
    assert len(marks) == 1 and round(curve[-1][1], 4) == 110.0

def test_stitch_ignores_a_fold_opening_at_zero():
    """Stitch ignores a fold opening at zero."""
    assert stitch([{"Fold": 1, "Equity": [(datetime(2020, 1, 1), 0.0)]}]) == ([], [])

def test_stitch_of_nothing_is_empty():
    """Stitch of nothing is empty."""
    assert stitch([]) == ([], [])

def test_walkforward_builds_one_pane_and_one_sheet():
    """Walk-forward builds one pane and one sheet."""
    panes, sheets = walkforward([_fold_(1, 10000.0, 11000.0, 1)])
    assert [pane.id for pane in panes] == ["walkforward"]
    assert [series.key for series in panes[0].series] == ["rolling"]
    assert [sheet.name for sheet in sheets] == ["Folds"]
    assert [column.name for column in sheets[0].columns] == ["Fold", "Parameters", "Start", "Stop", "Training", "Validation", "Opening", "Return (%)"]

def test_walkforward_overlays_an_elected_curve_that_covers_the_folds():
    """Walk-forward overlays an elected curve that covers the folds."""
    folds = [_fold_(1, 10000.0, 11000.0, 1)]
    elected = [(datetime(2020, 1, 1), 10000.0), (datetime(2020, 4, 1), 10500.0)]
    panes, _ = walkforward(folds, elected)
    assert [series.key for series in panes[0].series] == ["rolling", "elected"]
    assert panes[0].series[1].data[0]["value"] == 100.0

def test_walkforward_drops_an_elected_curve_outside_the_folds():
    """Walk-forward drops an elected curve outside the folds."""
    folds = [_fold_(1, 10000.0, 11000.0, 1)]
    elected = [(datetime(2024, 7, 1), 10000.0), (datetime(2024, 12, 1), 10500.0)]
    panes, _ = walkforward(folds, elected)
    assert [series.key for series in panes[0].series] == ["rolling"]

def test_walkforward_of_nothing_is_empty():
    """Walk-forward of nothing is empty."""
    assert walkforward([]) == ([], [])

def test_rolling_statistics_recover_after_an_extreme_return():
    """Rolling statistics recover after an extreme return."""
    import math
    import random
    generator = random.Random(3)
    equity = [(index, 0.01 if index == 100 else 10000.0 * (1.0 + generator.gauss(0.0, 0.001))) for index in range(400)]
    _, volatilities = rolling(equity, window=63, periods=4.0)
    closes = [value for _, value in equity]
    returns = [closes[index] / closes[index - 1] - 1.0 for index in range(1, len(closes))][-63:]
    mean = sum(returns) / 63
    direct = math.sqrt(sum((value - mean) ** 2 for value in returns) / 62) * 2.0 * 100.0
    assert abs(volatilities[-1][1] - direct) < 1e-9 * direct