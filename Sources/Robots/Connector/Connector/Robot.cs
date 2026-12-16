using System;
using System.IO;
using System.Diagnostics;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text;
using cAlgo.API;
using cAlgo.API.Internals;

namespace Connector;

/// <summary>Bridge between a cBot and the Python trading system: it launches Python, streams ticks, bars, orders, positions and trades to it as updates, and runs the actions Python answers with.</summary>
public class RobotAPI : IDisposable
{
    /// <summary>Last volume and protections reported for a position, used to tell which attribute a modification changed.</summary>
    private class LastPositionData
    {
        /// <summary>Last reported volume in units.</summary>
        public double LastVolume { get; set; }
        /// <summary>Last reported stop loss price.</summary>
        public double? LastStopLoss { get; set; }
        /// <summary>Last reported take profit price.</summary>
        public double? LastTakeProfit { get; set; }
    }

    /// <summary>Last values reported for a pending order, used to tell which attribute a modification changed.</summary>
    private class LastOrderData
    {
        /// <summary>Last reported volume in units.</summary>
        public double LastVolume { get; set; }
        /// <summary>Last reported target price.</summary>
        public double LastTargetPrice { get; set; }
        /// <summary>Last reported stop-limit range in pips.</summary>
        public double? LastRange { get; set; }
        /// <summary>Last reported expiration time.</summary>
        public DateTime? LastExpiry { get; set; }
        /// <summary>Last reported stop loss price.</summary>
        public double? LastStopLoss { get; set; }
        /// <summary>Last reported take profit price.</summary>
        public double? LastTakeProfit { get; set; }
    }

    /// <summary>Snapshot of the market at one instant: prices, the conversion rates to the account currency and the volume.</summary>
    public class xTick
    {
        /// <summary>Server time of the snapshot.</summary>
        public DateTime Timestamp { get; init; }
        /// <summary>Ask price.</summary>
        public double Ask { get; init; }
        /// <summary>Bid price.</summary>
        public double Bid { get; init; }
        /// <summary>Ask rate that converts the base asset to the account currency.</summary>
        public double AskBaseConversion { get; init; }
        /// <summary>Bid rate that converts the base asset to the account currency.</summary>
        public double BidBaseConversion { get; init; }
        /// <summary>Ask rate that converts the quote asset to the account currency.</summary>
        public double AskQuoteConversion { get; init; }
        /// <summary>Bid rate that converts the quote asset to the account currency.</summary>
        public double BidQuoteConversion { get; init; }
        /// <summary>Number of sides, ask and bid, that changed since the previous tick of the lane.</summary>
        public double Volume { get; init; }
    }

    /// <summary>Bar built from ticks: the gap, open and close ticks and the ticks at the highest and lowest ask, bid and mid prices.</summary>
    public class xBar
    {
        /// <summary>Open time of the bar.</summary>
        public DateTime Timestamp { get; set; }
        /// <summary>Close tick of the previous bar, from which the bar gaps.</summary>
        public xTick GapTick { get; set; }
        /// <summary>First tick of the bar.</summary>
        public xTick OpenTick { get; set; }
        /// <summary>Tick with the highest ask.</summary>
        public xTick HighAskTick { get; set; }
        /// <summary>Tick with the highest bid.</summary>
        public xTick HighBidTick { get; set; }
        /// <summary>Tick with the highest mid price.</summary>
        public xTick HighMidTick { get; set; }
        /// <summary>Tick with the lowest ask.</summary>
        public xTick LowAskTick { get; set; }
        /// <summary>Tick with the lowest bid.</summary>
        public xTick LowBidTick { get; set; }
        /// <summary>Tick with the lowest mid price.</summary>
        public xTick LowMidTick { get; set; }
        /// <summary>Last tick of the bar.</summary>
        public xTick CloseTick { get; set; }
        /// <summary>Tick volume of the bar, set when the bar closes.</summary>
        public double Volume { get; set; }

        /// <summary>Starts a new bar: every extreme and the close take the first tick and the volume resets.</summary>
        /// <param name="timestamp">The open time of the bar.</param>
        /// <param name="tick">The first tick of the bar.</param>
        public void Open(DateTime timestamp, xTick tick)
        {
            Timestamp = timestamp;
            OpenTick = HighAskTick = HighBidTick = HighMidTick = LowAskTick = LowBidTick = LowMidTick = CloseTick = tick;
            Volume = 0.0;
        }
    }

    /// <summary>Context timeframe of a lane: the bars of a timeframe other than the chart's and the bar being built from ticks.</summary>
    private class Feed
    {
        /// <summary>Index of the market, the timeframe, in the strategy's market list.</summary>
        public byte Index { get; init; }
        /// <summary>Bars of the timeframe.</summary>
        public Bars Bars { get; init; }
        /// <summary>Bar under construction.</summary>
        public xBar Bar { get; init; }
    }

    /// <summary>One traded symbol with its chart bars, context feeds, price targets, conversion rates and the records waiting to be sent.</summary>
    private class Lane
    {
        /// <summary>Position of the lane, which identifies the symbol on the wire.</summary>
        public byte Index { get; set; }
        /// <summary>Traded symbol.</summary>
        public Symbol Symbol { get; init; }
        /// <summary>Bars of the chart timeframe.</summary>
        public Bars Bars { get; init; }
        /// <summary>Chart bar under construction.</summary>
        public xBar Bar { get; set; }
        /// <summary>Reads the ask rate from the base asset to the account currency.</summary>
        public Func<double> AskBaseConversion { get; init; }
        /// <summary>Reads the bid rate from the base asset to the account currency.</summary>
        public Func<double> BidBaseConversion { get; init; }
        /// <summary>Reads the ask rate from the quote asset to the account currency.</summary>
        public Func<double> AskQuoteConversion { get; init; }
        /// <summary>Reads the bid rate from the quote asset to the account currency.</summary>
        public Func<double> BidQuoteConversion { get; init; }
        /// <summary>Price at or above which the ask raises an update, or null when not armed.</summary>
        public double? AskAboveTarget { get; set; }
        /// <summary>Price at or below which the ask raises an update, or null when not armed.</summary>
        public double? AskBelowTarget { get; set; }
        /// <summary>Price at or above which the bid raises an update, or null when not armed.</summary>
        public double? BidAboveTarget { get; set; }
        /// <summary>Price at or below which the bid raises an update, or null when not armed.</summary>
        public double? BidBelowTarget { get; set; }
        /// <summary>Ask of the previous tick, used to compute the tick volume.</summary>
        public double LastAsk { get; set; } = double.NaN;
        /// <summary>Bid of the previous tick, used to compute the tick volume.</summary>
        public double LastBid { get; set; } = double.NaN;
        /// <summary>Indexes of the markets that are the chart timeframe.</summary>
        public List<byte> Chart { get; } = new List<byte> { 0 };
        /// <summary>Context feeds of the other timeframes.</summary>
        public List<Feed> Feeds { get; } = new List<Feed>();
        /// <summary>Context bar records waiting for the next chart bar batch.</summary>
        public List<byte[]> Pending { get; } = new List<byte[]>();
        /// <summary>Records of a closed chart bar held back until the next tick, so that late context bars can join them.</summary>
        public List<byte[]> Held { get; } = new List<byte[]>();
        /// <summary>Whether a batch is being held.</summary>
        public bool Holding { get; set; }
        /// <summary>Whether the held batch was released and no tick has arrived since.</summary>
        public bool Released { get; set; }
        /// <summary>Whether the first bar close, which only seeds the gap tick, has passed.</summary>
        public bool Primed { get; set; }
        /// <summary>Whether the lane has started emitting bars.</summary>
        public bool Emitting { get; set; }
    }

    /// <summary>The cBot.</summary>
    private readonly Robot _robot_;
    /// <summary>Logger of the bridge.</summary>
    private readonly Logging _log_;
    /// <summary>Encoder and channel to Python.</summary>
    private readonly SystemAPI _system_;
    /// <summary>Unique identifier of the shared memory channel to Python.</summary>
    private readonly string _channel_;

    /// <summary>Console verbosity passed to Python.</summary>
    private readonly VerboseLevel _console_;
    /// <summary>File verbosity passed to Python.</summary>
    private readonly VerboseLevel _file_;
    /// <summary>Strategy Python runs.</summary>
    private readonly StrategyType _strategy_;

    /// <summary>Conda environment Python runs in.</summary>
    private readonly EnvironmentType _environment_;
    /// <summary>Streams Python is subscribed to; all of them until it changes them.</summary>
    private Stream _streams_ = Stream.Tick | Stream.BarOpened | Stream.BarClosed | Stream.Order | Stream.Position | Stream.Trade;
    /// <summary>Label of the orders and positions of this run; it is the channel until Python sends the run's own.</summary>
    private string _label_;
    /// <summary>Whether the run is reported against benchmarks.</summary>
    private readonly bool _benchmark_;
    /// <summary>Resolved benchmark symbol names.</summary>
    private readonly List<string> _benchmarks_ = new List<string>();
    /// <summary>Whether Python prints the report.</summary>
    private readonly bool _report_;
    /// <summary>Whether Python exports the report.</summary>
    private readonly bool _export_;
    /// <summary>Whether Python plots the results.</summary>
    private readonly bool _plot_;
    /// <summary>Whether Python profiles the run.</summary>
    private readonly bool _profile_;
    /// <summary>Whether Python runs in a visible terminal.</summary>
    private readonly bool _terminal_;
    /// <summary>Free-text description of the run.</summary>
    private readonly string _description_;
    /// <summary>Parameters file or folder handed to Python.</summary>
    private readonly string _parameters_;
    /// <summary>Deployment the run belongs to.</summary>
    private readonly string _deployment_;
    /// <summary>Folder Python runs from.</summary>
    private readonly string _root_;
    /// <summary>Seconds of silence after which either side stops, in live mode.</summary>
    private readonly int _timeout_;
    /// <summary>Seconds Python has to answer the start.</summary>
    private readonly int _handshake_;
    /// <summary>Margin call thresholds in percent, highest first.</summary>
    private readonly List<double> _margin_calls_ = new();
    /// <summary>Margin call thresholds that have not triggered yet.</summary>
    private readonly List<double> _armed_ = new();
    /// <summary>Mode of the Python system that matches the cBot running mode.</summary>
    private readonly SystemMode _system_mode_;

    /// <summary>Last reported state of the positions of this run, by position identifier.</summary>
    private readonly Dictionary<int, LastPositionData> _positions_;
    /// <summary>Last reported state of the pending orders of this run, by order identifier.</summary>
    private readonly Dictionary<int, LastOrderData> _orders_;

    /// <summary>Lanes in wire order; the first is the chart symbol.</summary>
    private readonly List<Lane> _lanes_ = new List<Lane>();
    /// <summary>Lanes by symbol name.</summary>
    private readonly Dictionary<string, Lane> _symbols_ = new Dictionary<string, Lane>();
    /// <summary>Symbols requested besides the chart symbol.</summary>
    private readonly List<string> _requested_ = new List<string>();
    /// <summary>Denial records waiting to be sent when the current batch completes.</summary>
    private readonly List<byte[]> _denied_ = new List<byte[]>();
    /// <summary>Batches raised during an exchange, sent after it.</summary>
    private readonly Queue<List<byte[]>> _deferred_ = new Queue<List<byte[]>>();
    /// <summary>Whether an exchange with Python is in progress.</summary>
    private bool _exchanging_;
    /// <summary>Whether Python answered the handshake.</summary>
    private bool _handshaken_;
    /// <summary>Whether the robot is shutting down.</summary>
    private bool _stopping_;

    /// <summary>Whether Python has been launched and events are being relayed.</summary>
    private bool _active_;

    /// <summary>Number of ticks sent.</summary>
    private long _ticks_sent_;
    /// <summary>Number of bars sent.</summary>
    private long _bars_sent_;
    /// <summary>Number of order updates sent.</summary>
    private long _orders_sent_;
    /// <summary>Number of position updates sent.</summary>
    private long _positions_sent_;
    /// <summary>Number of trade updates sent.</summary>
    private long _trades_sent_;
    /// <summary>Number of actions received.</summary>
    private long _actions_received_;

    /// <summary>Resolves the symbols and settings, subscribes to the platform events and starts Python, at once in live mode or at the first full bar otherwise.</summary>
    /// <param name="algo">The cBot.</param>
    /// <param name="console">The console verbosity.</param>
    /// <param name="file">The file verbosity passed to Python.</param>
    /// <param name="strategy">The strategy Python runs.</param>
    /// <param name="environment">The conda environment Python runs in.</param>
    /// <param name="tickers">The extra symbols or watchlists as text.</param>
    /// <param name="picked">The extra symbols chosen from the list.</param>
    /// <param name="timeframes">The extra timeframes as text.</param>
    /// <param name="timeframes_picked">The extra timeframes chosen from the list.</param>
    /// <param name="benchmark">Whether to report against benchmarks.</param>
    /// <param name="benchmarks">The benchmark symbols or watchlists as text.</param>
    /// <param name="benchmarks_picked">The benchmark symbols chosen from the list.</param>
    /// <param name="report">Whether Python prints the report.</param>
    /// <param name="export">Whether Python exports the report.</param>
    /// <param name="plot">Whether Python plots the results.</param>
    /// <param name="profile">Whether Python profiles the run.</param>
    /// <param name="terminal">Whether Python runs in a visible terminal.</param>
    /// <param name="description">The free-text description of the run.</param>
    /// <param name="parameters">The parameters file or folder.</param>
    /// <param name="margin_calls">The margin call levels as text.</param>
    /// <param name="deployment">The deployment of the run.</param>
    /// <param name="root">The folder Python runs from.</param>
    /// <param name="timeout">The seconds of silence after which either side stops, in live mode.</param>
    /// <param name="handshake">The seconds Python has to answer the start.</param>
    public RobotAPI(Robot algo, VerboseLevel console, VerboseLevel file, StrategyType strategy, EnvironmentType environment, string tickers, Symbol[] picked,
                    string timeframes, TimeFrame[] timeframes_picked, bool benchmark, string benchmarks, Symbol[] benchmarks_picked,
                    bool report, bool export, bool plot, bool profile, bool terminal, string description, string parameters, string margin_calls,
                    string deployment, string root, int timeout, int handshake)
    {
        _robot_ = algo;
        _console_ = console;
        _file_ = file;
        _strategy_ = strategy;

        _log_ = new Logging(_robot_, "Strategy", console);
        _log_.Info("Start Operation: Starting");

        _system_mode_ = ResolveSystemMode(_robot_.RunningMode);
        _environment_ = environment;
        _benchmark_ = benchmark;
        _report_ = report;
        _export_ = export;
        _plot_ = plot;
        _profile_ = profile;
        _terminal_ = terminal;
        _description_ = description;
        _parameters_ = parameters;
        _deployment_ = deployment;
        _root_ = root;
        _timeout_ = timeout;
        _handshake_ = handshake;
        foreach (var level in (margin_calls ?? "").Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            if (double.TryParse(level, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var threshold)) _margin_calls_.Add(threshold);
            else _log_.Warning($"Margin Call Operation: Skipped · {level} is not a level");
        }
        _margin_calls_.Sort((first, second) => second.CompareTo(first));
        _armed_.AddRange(_margin_calls_);

        if (benchmark) _benchmarks_.AddRange(Resolve(benchmarks, benchmarks_picked, new List<string>()));
        if (!RequestTimeframes(timeframes, timeframes_picked) || !RequestTickers(tickers, picked))
        {
            _robot_.Stop();
            return;
        }
        AddLane(CreateLane(_robot_.Symbol, _robot_.Bars));
        foreach (var name in _requested_.Where(name => !_symbols_.ContainsKey(name))) AddLane(CreateLane(_robot_.Symbols.GetSymbol(name), _robot_.MarketData.GetBars(_robot_.TimeFrame, name)));
        _log_.Debug($"Lane Configuration: Requested · {(_requested_.Count > 0 ? string.Join(" · ", _requested_) : "None")} · Chart {_robot_.Symbol.Name}");
        _positions_ = new Dictionary<int, LastPositionData>();
        _orders_ = new Dictionary<int, LastOrderData>();

        _robot_.Positions.Opened += OnPositionOpened;
        _robot_.Positions.Modified += OnPositionModified;
        _robot_.Positions.Closed += OnPositionClosed;
        _robot_.PendingOrders.Created += OnOrderCreated;
        _robot_.PendingOrders.Modified += OnOrderModified;
        _robot_.PendingOrders.Cancelled += OnOrderCancelled;
        _robot_.PendingOrders.Filled += OnOrderFilled;

        _channel_ = Guid.NewGuid().ToString("N");
        _system_ = new SystemAPI(_robot_, console, _channel_);
        _label_ = _channel_;
        if (_system_mode_ == SystemMode.Live && _timeout_ > 0) _system_.Timeout(_timeout_ * 1000L);

        if (_system_mode_ == SystemMode.Live)
        {
            _active_ = true;
            Activate();
        }
        else
        {
            _log_.Info("Activation Operation: Deferred (First Full Bar)");
        }
    }

    /// <summary>Builds the lane of a symbol, with its conversion rates and the first bar, and subscribes to its bar and tick events.</summary>
    /// <param name="symbol">The symbol.</param>
    /// <param name="bars">The bars of the chart timeframe for the symbol.</param>
    /// <returns>The lane, not yet added to the lane list.</returns>
    private Lane CreateLane(Symbol symbol, Bars bars)
    {
        var base_conversions = FindConversions(symbol, symbol.BaseAsset, _robot_.Account.Asset);
        var quote_conversions = FindConversions(symbol, symbol.QuoteAsset, _robot_.Account.Asset);
        var lane = new Lane
        {
            Symbol = symbol,
            Bars = bars,
            AskBaseConversion = base_conversions.Ask,
            BidBaseConversion = base_conversions.Bid,
            AskQuoteConversion = quote_conversions.Ask,
            BidQuoteConversion = quote_conversions.Bid
        };
        var tick = CurrentTick(lane);
        lane.Bar = new xBar { GapTick = tick };
        lane.Bar.Open(bars.LastBar.OpenTime, tick);
        bars.BarClosed += args => OnBarClosed(lane);
        bars.BarOpened += args => OnBarOpened(lane);
        symbol.Tick += args => OnTick(lane);
        return lane;
    }

    /// <summary>Splits a text at commas and semicolons into trimmed, non-empty tokens.</summary>
    /// <param name="text">The text, or null.</param>
    /// <returns>The tokens.</returns>
    private static IEnumerable<string> Split(string text)
    {
        return (text ?? "").Split(',', ';').Select(token => token.Trim()).Where(token => token.Length > 0);
    }

    /// <summary>Finds a symbol of the account by name, preferring an exact match over a case-insensitive one.</summary>
    /// <param name="name">The name.</param>
    /// <returns>The symbol name, or null when there is none.</returns>
    private string FindSymbol(string name)
    {
        return _robot_.Symbols.FirstOrDefault(each => each == name) ?? _robot_.Symbols.FirstOrDefault(each => string.Equals(each, name, StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>Finds a watchlist by name, ignoring case and surrounding spaces.</summary>
    /// <param name="name">The name.</param>
    /// <returns>The watchlist, or null when there is none or the watchlists are unavailable.</returns>
    private Watchlist FindWatchlist(string name)
    {
        try { return _robot_.Watchlists.FirstOrDefault(each => string.Equals(each.Name.Trim(), name, StringComparison.OrdinalIgnoreCase)); }
        catch (Exception e)
        {
            _log_.Warning($"Lane Configuration: Failed · Watchlists Unavailable · {e.Message}");
            return null;
        }
    }

    /// <summary>Turns a text of symbols and watchlists, plus the picked symbols, into distinct symbol names.</summary>
    /// <param name="text">The symbol and watchlist names.</param>
    /// <param name="picked">The symbols chosen from the list.</param>
    /// <param name="unknown">Receives the tokens that are neither a symbol nor a watchlist; they are also kept in the result.</param>
    /// <returns>The distinct symbol names.</returns>
    private List<string> Resolve(string text, Symbol[] picked, List<string> unknown)
    {
        var names = new List<string>();
        foreach (var token in Split(text))
        {
            var name = FindSymbol(token);
            if (name != null)
            {
                names.Add(name);
                continue;
            }
            var watchlist = FindWatchlist(token);
            if (watchlist == null)
            {
                unknown.Add(token);
                names.Add(token);
                continue;
            }
            _log_.Debug($"Symbol Resolution: Watchlist ({watchlist.Name} · {string.Join(" · ", watchlist.SymbolNames)})");
            names.AddRange(watchlist.SymbolNames);
        }
        names.AddRange((picked ?? Array.Empty<Symbol>()).Where(symbol => symbol != null).Select(symbol => symbol.Name));
        return names.Distinct().ToList();
    }

    /// <summary>Resolves the extra symbols and checks that all of them exist on the account.</summary>
    /// <param name="tickers">The symbols or watchlists as text.</param>
    /// <param name="picked">The symbols chosen from the list.</param>
    /// <returns>True when all of them can be traded, false after logging the refusal.</returns>
    private bool RequestTickers(string tickers, Symbol[] picked)
    {
        var unknown = new List<string>();
        _requested_.AddRange(Resolve(tickers, picked, unknown));
        if (unknown.Count > 0)
        {
            _log_.Error($"Lane Configuration: Refused · Neither A Symbol Nor A Watchlist ({string.Join(" · ", unknown)})");
            return false;
        }
        var missing = _requested_.Where(name => !_robot_.Symbols.Exists(name)).ToList();
        if (missing.Count == 0) return true;
        _log_.Error($"Lane Configuration: Refused · Not A Symbol Of This Account ({string.Join(" · ", missing)})");
        return false;
    }

    /// <summary>Checks the requested timeframes, which may be no more than the chart's.</summary>
    /// <param name="timeframes">The timeframes as text.</param>
    /// <param name="picked">The timeframes chosen from the list.</param>
    /// <returns>True when no timeframe other than the chart's is requested, false after logging the refusal.</returns>
    private bool RequestTimeframes(string timeframes, TimeFrame[] picked)
    {
        var chart = _robot_.TimeFrame;
        var others = Split(timeframes)
            .Concat((picked ?? Array.Empty<TimeFrame>()).Where(timeframe => timeframe != null).Select(timeframe => timeframe.Name))
            .Where(name => !string.Equals(name, chart.Name, StringComparison.OrdinalIgnoreCase) && !string.Equals(name, chart.ShortName, StringComparison.OrdinalIgnoreCase))
            .Distinct(StringComparer.OrdinalIgnoreCase).ToList();
        if (others.Count == 0) return true;
        _log_.Error($"Timeframe Configuration: Refused · Only The Chart's Until The Multi-Timeframe Engine ({string.Join(" · ", others)})");
        return false;
    }

    /// <summary>Appends a lane, giving it the next index.</summary>
    /// <param name="lane">The lane.</param>
    private void AddLane(Lane lane)
    {
        lane.Index = (byte)_lanes_.Count;
        _lanes_.Add(lane);
        _symbols_[lane.Symbol.Name] = lane;
    }

    /// <summary>Rebuilds the lane list in the order Python declared, creating the lanes Python added.</summary>
    /// <param name="tickers">The symbol names Python wants, joined by bars; empty keeps the current lanes.</param>
    /// <returns>True when configured; false, with the robot stopped, when Python names an unknown symbol or drops a requested lane.</returns>
    private bool ConfigureLanes(string tickers)
    {
        if (string.IsNullOrEmpty(tickers)) return true;
        var lanes = new List<Lane>();
        foreach (var name in tickers.Split('|'))
        {
            var lane = _lanes_.FirstOrDefault(each => each.Symbol.Name == name);
            if (lane == null)
            {
                var symbol = _robot_.Symbols.GetSymbol(name);
                if (symbol == null)
                {
                    _log_.Error($"Lane Configuration: Failed · Not A Symbol Of This Account ({name})");
                    _robot_.Stop();
                    return false;
                }
                lane = CreateLane(symbol, _robot_.MarketData.GetBars(_robot_.TimeFrame, name));
            }
            lanes.Add(lane);
        }
        var dropped = _lanes_.Where(each => !lanes.Contains(each)).Select(each => each.Symbol.Name).ToList();
        if (dropped.Count > 0)
        {
            _log_.Error($"Lane Configuration: Failed · Dropped By Python ({string.Join(" · ", dropped)})");
            _robot_.Stop();
            return false;
        }
        _lanes_.Clear();
        _symbols_.Clear();
        foreach (var lane in lanes) AddLane(lane);
        _log_.Info($"Lane Configuration: Completed · {string.Join(" · ", _lanes_.Select(lane => lane.Symbol.Name))}");
        return true;
    }

    /// <summary>Releases the channel to Python.</summary>
    public void Dispose()
    {
        _system_?.Dispose();
    }

    /// <summary>Whether Python is subscribed to ticks.</summary>
    private bool EmitTick => (_streams_ & Stream.Tick) != 0;

    /// <summary>Whether Python is subscribed to bar opens.</summary>
    private bool EmitBarOpened => (_streams_ & Stream.BarOpened) != 0;

    /// <summary>Whether Python is subscribed to bar closes.</summary>
    private bool EmitBarClosed => (_streams_ & Stream.BarClosed) != 0;

    /// <summary>Whether Python is subscribed to order updates.</summary>
    private bool EmitOrder => (_streams_ & Stream.Order) != 0;

    /// <summary>Whether Python is subscribed to position updates.</summary>
    private bool EmitPosition => (_streams_ & Stream.Position) != 0;

    /// <summary>Whether Python is subscribed to trade updates.</summary>
    private bool EmitTrade => (_streams_ & Stream.Trade) != 0;

    /// <summary>Maps the cBot running mode to the Python system mode.</summary>
    /// <param name="mode">The cBot running mode.</param>
    /// <returns>Live for real time, Simulation for both backtests and Testing for optimization.</returns>
    /// <exception cref="ArgumentOutOfRangeException">The running mode is not supported.</exception>
    private static SystemMode ResolveSystemMode(RunningMode mode)
    {
        switch (mode)
        {
            case RunningMode.RealTime: return SystemMode.Live;
            case RunningMode.VisualBacktesting: return SystemMode.Simulation;
            case RunningMode.SilentBacktesting: return SystemMode.Simulation;
            case RunningMode.Optimization: return SystemMode.Testing;
            default: throw new ArgumentOutOfRangeException($"Unsupported RunningMode: {mode}");
        }
    }

    /// <summary>Launches Python with the run's settings and performs the handshake: init, account and complete, then the symbols after Python accepts.</summary>
    private void Activate()
    {
        // The handshake deadline only covers Python's first answer and is cleared right after it.
        var base_directory = string.IsNullOrWhiteSpace(_root_) ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "cAlgo") : _root_.Trim();
        var benchmarks = string.Join(",", _benchmarks_);
        var benchmark_arg = !_benchmark_ ? "" : benchmarks.Length == 0 ? " --benchmark" : $" --benchmark \"{benchmarks}\"";
        var report_arg = _report_ ? " --report" : "";
        var export_arg = _export_ ? " --export" : "";
        var plot_arg = _plot_ ? " --plot" : "";
        var profile_arg = _profile_ ? " --profile" : "";
        var description = _description_ == null ? "" : _description_.Trim();
        var description_arg = description.Length == 0 ? "" : $" --description \"{description}\"";
        var parameters = _parameters_ == null ? "" : _parameters_.Trim();
        var parameters_arg = parameters.Length == 0 ? "" : $" --parameters \"{parameters}\"";
        var tickers = string.Join(",", _requested_);
        var broker = _robot_.Account.BrokerName;
        var provider_arg = string.IsNullOrWhiteSpace(broker) ? "" : $" --provider \"{broker}\"";
        var deployment = _deployment_ == null ? "" : _deployment_.Trim();
        var deployment_arg = deployment.Length == 0 ? "" : $" --deployment \"{deployment}\"";
        var timeout_arg = _system_mode_ == SystemMode.Live && _timeout_ > 0 ? $" --timeout {_timeout_}" : "";
        var script_args = $"{_system_mode_} --console \"{_console_}\" --file \"{_file_}\" --strategy \"{_strategy_}\"{provider_arg} --chart \"{_robot_.Symbol.Name}\" --ticker=\"{tickers}\" --timeframe \"{_robot_.TimeFrame.Name}\" --iid \"{_channel_}\"{benchmark_arg}{report_arg}{export_arg}{plot_arg}{profile_arg}{description_arg}{parameters_arg}{deployment_arg}{timeout_arg}";
        var inner_cmd = $"cd /d \"{base_directory}\" && conda run --no-capture-output -n {_environment_} python -m Library.System.Main {script_args}";
        _log_.Debug($"Activation Operation: Launching Python · {_environment_} · {script_args}");
        if (_terminal_) SpawnTerminal(inner_cmd);
        else _system_.Watchdog(SpawnWindowless(inner_cmd));
        if (_handshake_ > 0) _system_.Deadline(_handshake_ * 1000L);
        try
        {
            Exchange(() =>
            {
                _system_.SendUpdateInit(Process.GetCurrentProcess().Id);
                _system_.SendUpdateAccount(_robot_.Account, _system_mode_ == SystemMode.Live ? _robot_.Account.AccountType : AccountType.Hedged);
                _system_.SendUpdateComplete();
                _log_.Debug("Handshake Operation: Sent · Awaiting Python Actions");
                ReceiveAndProcessActions();
                _system_.Deadline(0);
                if (!_handshaken_) return;
                foreach (var lane in _lanes_) _system_.SendUpdateSymbol(lane.Index, lane.Symbol);
                _system_.SendUpdateComplete();
                ReceiveAndProcessActions();
            });
            if (_handshaken_) _log_.Info("Activation Operation: Activated · Python Ready");
            else _log_.Error("Activation Operation: Refused · The Reason Is In Python's Console");
        }
        catch (Exception e)
        {
            _log_.Exception($"Activation Operation: Failed · {e.Message}");
            _robot_.Stop();
        }
    }

    /// <summary>Sends a batch of records followed by complete and processes the actions Python answers with.</summary>
    /// <param name="records">The records.</param>
    private void Transact(List<byte[]> records)
    {
        foreach (var record in records) _system_.SendRecord(record);
        _system_.SendUpdateComplete();
        ReceiveAndProcessActions();
    }

    /// <summary>Runs an exchange with Python, then sends the batches that were raised meanwhile; a vanished peer stops the robot.</summary>
    /// <param name="exchange">The exchange.</param>
    private void Exchange(Action exchange)
    {
        // Events raised during an exchange are queued and sent once it ends, so records are never interleaved.
        _exchanging_ = true;
        try
        {
            exchange();
            while (_deferred_.Count > 0) Transact(_deferred_.Dequeue());
        }
        catch (PeerExitException) { _robot_.Stop(); }
        finally { _exchanging_ = false; }
    }

    /// <summary>Sends a batch of records, or queues it when an exchange is in progress.</summary>
    /// <param name="records">The records, which must not be empty.</param>
    private void EmitBatch(List<byte[]> records)
    {
        if (_exchanging_)
        {
            _deferred_.Enqueue(records);
            _log_.Debug($"Exchange Operation: Deferred ({(UpdateID)records[0][0]} · {_lanes_[records[0][1]].Symbol.Name}) · During Another Exchange");
            return;
        }
        Exchange(() => Transact(records));
    }

    /// <summary>Sends the context bar records that arrived after their chart bar was sent, which is logged as late.</summary>
    /// <param name="lane">The lane.</param>
    private void Flush(Lane lane)
    {
        if (lane.Pending.Count == 0) return;
        var records = new List<byte[]>(lane.Pending);
        lane.Pending.Clear();
        _log_.Warning($"Market Batch: Late · {records.Count} Context Bars After The Chart Bar · {lane.Symbol.Name}");
        EmitBatch(records);
    }

    /// <summary>Sends the held batch of a lane, bar closes first.</summary>
    /// <param name="lane">The lane.</param>
    private void Release(Lane lane)
    {
        // Bar closes go first, ahead of the bar opens held with them.
        lane.Holding = false;
        lane.Released = true;
        var records = lane.Held.Where(record => record[0] == (byte)UpdateID.BarClosed).Concat(lane.Held.Where(record => record[0] != (byte)UpdateID.BarClosed)).ToList();
        lane.Held.Clear();
        EmitBatch(records);
    }

    /// <summary>Maps a timeframe name such as M5, H1, D1, W1 or MN1 to the platform's timeframe.</summary>
    /// <param name="name">The timeframe name.</param>
    /// <returns>The timeframe.</returns>
    /// <exception cref="ArgumentException">The name is not a known timeframe.</exception>
    private static TimeFrame ParseTimeFrame(string name)
    {
        string field;
        if (name.StartsWith("MN")) field = "Monthly";
        else
        {
            var value = int.Parse(name.Substring(1));
            field = name.Substring(0, 1) switch
            {
                "T" => value == 1 ? "Tick" : $"Tick{value}",
                "M" => value == 1 ? "Minute" : $"Minute{value}",
                "H" => value == 1 ? "Hour" : $"Hour{value}",
                "D" => value == 1 ? "Daily" : $"Day{value}",
                "W" => "Weekly",
                _ => throw new ArgumentException($"Unknown timeframe {name}")
            };
        }
        var member = typeof(TimeFrame).GetField(field, BindingFlags.Public | BindingFlags.Static)?.GetValue(null) ?? typeof(TimeFrame).GetProperty(field, BindingFlags.Public | BindingFlags.Static)?.GetValue(null);
        return member as TimeFrame ?? throw new ArgumentException($"Unknown timeframe {name}");
    }

    /// <summary>Builds the context feeds of every lane from the timeframes Python declared, marking the chart's own timeframe.</summary>
    /// <param name="markets">The timeframe names, joined by bars; empty keeps the chart only.</param>
    private void ConfigureMarkets(string markets)
    {
        if (string.IsNullOrEmpty(markets)) return;
        var names = markets.Split('|');
        foreach (var lane in _lanes_)
        {
            var tick = CurrentTick(lane);
            lane.Chart.Clear();
            for (int index = 0; index < names.Length; index++)
            {
                var timeframe = ParseTimeFrame(names[index]);
                if (timeframe.Equals(_robot_.TimeFrame)) { lane.Chart.Add((byte)index); continue; }
                var feed = new Feed { Index = (byte)index, Bars = _robot_.MarketData.GetBars(timeframe, lane.Symbol.Name), Bar = new xBar { GapTick = tick } };
                feed.Bar.Open(feed.Bars.LastBar.OpenTime, tick);
                feed.Bars.BarClosed += args => OnContextClosed(lane, feed);
                feed.Bars.BarOpened += args => OnContextOpened(lane, feed);
                lane.Feeds.Add(feed);
            }
            if (lane.Chart.Count == 0)
            {
                _log_.Error($"Market Configuration: Failed · The chart's timeframe {_robot_.TimeFrame} is none of the declared markets ({markets})");
                _robot_.Stop();
                return;
            }
        }
        _log_.Info($"Market Configuration: Completed · {markets} · Chart {_robot_.TimeFrame}");
    }

    /// <summary>Sends a single record as a batch.</summary>
    /// <param name="record">The record.</param>
    private void Emit(byte[] record)
    {
        EmitBatch(new List<byte[]> { record });
    }

    /// <summary>Starts the Python command without a window.</summary>
    /// <param name="inner_cmd">The command line.</param>
    /// <returns>The started process, which the watchdog follows.</returns>
    private static Process SpawnWindowless(string inner_cmd)
    {
        return Process.Start(new ProcessStartInfo
        {
            FileName = "cmd.exe",
            Arguments = $"/c \"{inner_cmd}\"",
            UseShellExecute = false,
            CreateNoWindow = true
        });
    }

    /// <summary>Starts the Python command in a Windows Terminal tab, or in a plain console when it is not available.</summary>
    /// <param name="inner_cmd">The command line.</param>
    private void SpawnTerminal(string inner_cmd)
    {
        var escaped_cmd = inner_cmd.Replace("\"", "\\\"");
        try
        {
            var wt_info = new ProcessStartInfo
            {
                FileName = "wt.exe",
                Arguments = $"-w cAlgo new-tab --title \"{_system_mode_} {_robot_.InstanceId}\" cmd.exe /k \"{escaped_cmd}\"",
                UseShellExecute = true
            };
            Process.Start(wt_info);
        }
        catch (Exception)
        {
            var cmd_info = new ProcessStartInfo
            {
                FileName = "cmd.exe",
                Arguments = $"/k \"{inner_cmd}\"",
                UseShellExecute = true
            };
            Process.Start(cmd_info);
        }
    }

    /// <summary>Finds an intermediate asset that links two assets through two symbols.</summary>
    /// <param name="names">The symbol names of the account.</param>
    /// <param name="from_asset">The asset to convert from.</param>
    /// <param name="to_asset">The asset to convert to.</param>
    /// <returns>The intermediate asset, or null.</returns>
    private Asset FindBridge(HashSet<string> names, Asset from_asset, Asset to_asset)
    {
        var candidates = new SortedDictionary<string, string>(StringComparer.Ordinal);
        foreach (var name in names)
        {
            var other = name.StartsWith(from_asset.Name, StringComparison.Ordinal) ? name.Substring(from_asset.Name.Length) : name.EndsWith(from_asset.Name, StringComparison.Ordinal) ? name.Substring(0, name.Length - from_asset.Name.Length) : null;
            if (string.IsNullOrEmpty(other) || other == to_asset.Name || candidates.ContainsKey(other)) continue;
            if (names.Contains($"{other}{to_asset.Name}") || names.Contains($"{to_asset.Name}{other}")) candidates[other] = name;
        }
        foreach (var candidate in candidates)
        {
            try
            {
                var leg = _robot_.Symbols.GetSymbol(candidate.Value);
                if (leg?.BaseAsset == null || leg.QuoteAsset == null) continue;
                var asset = leg.BaseAsset == from_asset ? leg.QuoteAsset : leg.QuoteAsset == from_asset ? leg.BaseAsset : null;
                if (asset != null && asset.Name == candidate.Key) return asset;
            }
            catch (Exception e) { _log_.Debug($"Conversion Probe: Skipped · {candidate.Value} · {e.Message}"); }
        }
        return null;
    }

    /// <summary>Finds how to convert an asset to the account currency: directly, inversely, through a bridge asset or through the symbol's own quote.</summary>
    /// <param name="primary">The symbol being traded.</param>
    /// <param name="from_asset">The asset to convert from.</param>
    /// <param name="to_asset">The asset to convert to.</param>
    /// <returns>Readers of the ask and bid rates, which are 1.0 when no conversion is found.</returns>
    private (Func<double> Ask, Func<double> Bid) FindConversions(Symbol primary, Asset from_asset, Asset to_asset)
    {
        if (from_asset == to_asset) return (Ask: () => 1.0, Bid: () => 1.0);
        if (primary.BaseAsset == from_asset && primary.QuoteAsset == to_asset) return (Ask: () => primary.Ask, Bid: () => primary.Bid);
        if (primary.QuoteAsset == from_asset && primary.BaseAsset == to_asset) return (Ask: () => 1.0 / primary.Bid, Bid: () => 1.0 / primary.Ask);
        var names = new HashSet<string>(_robot_.Symbols);
        foreach (var name in new[] { $"{from_asset.Name}{to_asset.Name}", $"{to_asset.Name}{from_asset.Name}" })
        {
            if (!names.Contains(name)) continue;
            try
            {
                var symbol = _robot_.Symbols.GetSymbol(name);
                if (symbol?.BaseAsset == null || symbol.QuoteAsset == null) continue;
                if (symbol.BaseAsset == from_asset && symbol.QuoteAsset == to_asset) return (Ask: () => symbol.Ask, Bid: () => symbol.Bid);
                if (symbol.QuoteAsset == from_asset && symbol.BaseAsset == to_asset) return (Ask: () => 1.0 / symbol.Bid, Bid: () => 1.0 / symbol.Ask);
            }
            catch (Exception e) { _log_.Debug($"Conversion Probe: Skipped · {name} · {e.Message}"); }
        }
        var bridge = FindBridge(names, from_asset, to_asset);
        if (bridge != null)
        {
            var first = FindConversions(primary, from_asset, bridge);
            var second = FindConversions(primary, bridge, to_asset);
            _log_.Debug($"Conversion Operation: Through {bridge.Name} · {from_asset.Name} → {to_asset.Name}");
            return (Ask: () => first.Ask() * second.Ask(), Bid: () => first.Bid() * second.Bid());
        }
        if (from_asset == primary.BaseAsset)
        {
            var quote = FindConversions(primary, primary.QuoteAsset, to_asset);
            _log_.Debug($"Conversion Operation: Through {primary.Name} · {from_asset.Name} → {to_asset.Name}");
            return (Ask: () => primary.Ask * quote.Ask(), Bid: () => primary.Bid * quote.Bid());
        }
        _log_.Warning($"Conversion Operation: Unavailable · {from_asset.Name} → {to_asset.Name} · Defaulting to 1.0");
        return (Ask: () => 1.0, Bid: () => 1.0);
    }

    /// <summary>Reads the current prices and conversion rates of a lane at the server time.</summary>
    /// <param name="lane">The lane.</param>
    /// <returns>The tick.</returns>
    private xTick CurrentTick(Lane lane)
    {
        var ask = lane.Symbol.Ask;
        var bid = lane.Symbol.Bid;
        return new xTick
        {
            Timestamp = _robot_.Server.Time,
            Ask = ask,
            Bid = bid,
            AskBaseConversion = lane.AskBaseConversion(),
            BidBaseConversion = lane.BidBaseConversion(),
            AskQuoteConversion = lane.AskQuoteConversion(),
            BidQuoteConversion = lane.BidQuoteConversion(),
            Volume = (ask != lane.LastAsk ? 1.0 : 0.0) + (bid != lane.LastBid ? 1.0 : 0.0)
        };
    }

    /// <summary>Finds the lane of a symbol.</summary>
    /// <param name="symbol_name">The symbol name, or null.</param>
    /// <returns>The lane, or null when the symbol is not traded.</returns>
    private Lane LaneOf(string symbol_name)
    {
        return symbol_name != null && _symbols_.TryGetValue(symbol_name, out var lane) ? lane : null;
    }

    /// <summary>Whether the position carries this run's label.</summary>
    /// <param name="position">The position.</param>
    /// <returns>True when it belongs to this run.</returns>
    private bool IsPositionFromRobot(Position position)
    {
        return string.Equals(position.Label, _label_);
    }

    /// <summary>Takes over the positions and pending orders that already carry this run's label, so that a restart continues them.</summary>
    private void Adopt()
    {
        foreach (var position in FindPositions())
            if (!_positions_.ContainsKey(position.Id)) _positions_[position.Id] = new LastPositionData { LastVolume = position.VolumeInUnits, LastStopLoss = position.StopLoss, LastTakeProfit = position.TakeProfit };
        foreach (var order in _robot_.PendingOrders.Where(IsOrderFromRobot))
            if (!_orders_.ContainsKey(order.Id)) _orders_[order.Id] = new LastOrderData { LastVolume = order.VolumeInUnits, LastTargetPrice = order.TargetPrice, LastRange = order.StopLimitRangePips, LastExpiry = order.ExpirationTime, LastStopLoss = order.StopLoss, LastTakeProfit = order.TakeProfit };
        if (_positions_.Count + _orders_.Count > 0) _log_.Info($"Handshake Operation: Adopted · {_positions_.Count} Positions · {_orders_.Count} Orders");
    }

    /// <summary>Finds the open positions of this run.</summary>
    /// <returns>The positions.</returns>
    private Position[] FindPositions()
    {
        return _robot_.Positions.FindAll(_label_);
    }

    /// <summary>Finds an open position of this run.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <returns>The position, or null.</returns>
    private Position FindPosition(int position_id)
    {
        return FindPositions().FirstOrDefault(p => p.Id == position_id);
    }

    /// <summary>Finds the historical trades of this run.</summary>
    /// <returns>The trades.</returns>
    private HistoricalTrade[] FindTrades()
    {
        return _robot_.History.FindAll(_label_);
    }

    /// <summary>Finds the latest historical trade of a position.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <returns>The trade with the latest closing time, or null.</returns>
    private HistoricalTrade FindTrade(int position_id)
    {
        return FindTrades().Where(t => t.PositionId == position_id).OrderByDescending(t => t.ClosingTime).FirstOrDefault();
    }

    /// <summary>Whether the pending order carries this run's label.</summary>
    /// <param name="order">The pending order.</param>
    /// <returns>True when it belongs to this run.</returns>
    private bool IsOrderFromRobot(PendingOrder order)
    {
        return string.Equals(order.Label, _label_);
    }

    /// <summary>Finds a pending order by identifier.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <returns>The pending order, or null.</returns>
    private PendingOrder FindOrder(int order_id)
    {
        return _robot_.PendingOrders.FirstOrDefault(o => o.Id == order_id);
    }

    /// <summary>Maps a pending order and the change that happened to it to its update identifier.</summary>
    /// <param name="order">The pending order.</param>
    /// <param name="action">The change: Opened, ModifiedVolume, ModifiedTargetPrice, ModifiedLimitPrice, ModifiedExpiry, ModifiedStopLoss, ModifiedTakeProfit, Closed, Filled or Expired.</param>
    /// <returns>The update identifier.</returns>
    /// <exception cref="ArgumentException">The change is unknown for the order type.</exception>
    private UpdateID ResolveOrderUpdateID(PendingOrder order, string action)
    {
        bool isBuy = order.TradeType == TradeType.Buy;
        switch (order.OrderType)
        {
            case PendingOrderType.Stop:
                if (action == "Opened") return isBuy ? UpdateID.OpenedBuyStopOrder : UpdateID.OpenedSellStopOrder;
                if (action == "ModifiedVolume") return isBuy ? UpdateID.ModifiedBuyStopOrderVolume : UpdateID.ModifiedSellStopOrderVolume;
                if (action == "ModifiedTargetPrice") return isBuy ? UpdateID.ModifiedBuyStopOrderStopPrice : UpdateID.ModifiedSellStopOrderStopPrice;
                if (action == "ModifiedExpiry") return isBuy ? UpdateID.ModifiedBuyStopOrderExpiry : UpdateID.ModifiedSellStopOrderExpiry;
                if (action == "ModifiedStopLoss") return isBuy ? UpdateID.ModifiedBuyStopOrderStopLoss : UpdateID.ModifiedSellStopOrderStopLoss;
                if (action == "ModifiedTakeProfit") return isBuy ? UpdateID.ModifiedBuyStopOrderTakeProfit : UpdateID.ModifiedSellStopOrderTakeProfit;
                if (action == "Closed") return isBuy ? UpdateID.ClosedBuyStopOrder : UpdateID.ClosedSellStopOrder;
                if (action == "Filled") return isBuy ? UpdateID.FilledBuyStopOrder : UpdateID.FilledSellStopOrder;
                if (action == "Expired") return isBuy ? UpdateID.ExpiredBuyStopOrder : UpdateID.ExpiredSellStopOrder;
                break;
            case PendingOrderType.Limit:
                if (action == "Opened") return isBuy ? UpdateID.OpenedBuyLimitOrder : UpdateID.OpenedSellLimitOrder;
                if (action == "ModifiedVolume") return isBuy ? UpdateID.ModifiedBuyLimitOrderVolume : UpdateID.ModifiedSellLimitOrderVolume;
                if (action == "ModifiedTargetPrice") return isBuy ? UpdateID.ModifiedBuyLimitOrderLimitPrice : UpdateID.ModifiedSellLimitOrderLimitPrice;
                if (action == "ModifiedExpiry") return isBuy ? UpdateID.ModifiedBuyLimitOrderExpiry : UpdateID.ModifiedSellLimitOrderExpiry;
                if (action == "ModifiedStopLoss") return isBuy ? UpdateID.ModifiedBuyLimitOrderStopLoss : UpdateID.ModifiedSellLimitOrderStopLoss;
                if (action == "ModifiedTakeProfit") return isBuy ? UpdateID.ModifiedBuyLimitOrderTakeProfit : UpdateID.ModifiedSellLimitOrderTakeProfit;
                if (action == "Closed") return isBuy ? UpdateID.ClosedBuyLimitOrder : UpdateID.ClosedSellLimitOrder;
                if (action == "Filled") return isBuy ? UpdateID.FilledBuyLimitOrder : UpdateID.FilledSellLimitOrder;
                if (action == "Expired") return isBuy ? UpdateID.ExpiredBuyLimitOrder : UpdateID.ExpiredSellLimitOrder;
                break;
            case PendingOrderType.StopLimit:
                if (action == "Opened") return isBuy ? UpdateID.OpenedBuyStopLimitOrder : UpdateID.OpenedSellStopLimitOrder;
                if (action == "ModifiedVolume") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderVolume : UpdateID.ModifiedSellStopLimitOrderVolume;
                if (action == "ModifiedTargetPrice") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderStopPrice : UpdateID.ModifiedSellStopLimitOrderStopPrice;
                if (action == "ModifiedLimitPrice") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderLimitPrice : UpdateID.ModifiedSellStopLimitOrderLimitPrice;
                if (action == "ModifiedExpiry") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderExpiry : UpdateID.ModifiedSellStopLimitOrderExpiry;
                if (action == "ModifiedStopLoss") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderStopLoss : UpdateID.ModifiedSellStopLimitOrderStopLoss;
                if (action == "ModifiedTakeProfit") return isBuy ? UpdateID.ModifiedBuyStopLimitOrderTakeProfit : UpdateID.ModifiedSellStopLimitOrderTakeProfit;
                if (action == "Closed") return isBuy ? UpdateID.ClosedBuyStopLimitOrder : UpdateID.ClosedSellStopLimitOrder;
                if (action == "Filled") return isBuy ? UpdateID.FilledBuyStopLimitOrder : UpdateID.FilledSellStopLimitOrder;
                if (action == "Expired") return isBuy ? UpdateID.ExpiredBuyStopLimitOrder : UpdateID.ExpiredSellStopLimitOrder;
                break;
        }
        throw new ArgumentException($"Unknown action {action} for {order.OrderType}");
    }

    /// <summary>Maps the reason a position closed to its update identifier.</summary>
    /// <param name="position">The position.</param>
    /// <param name="reason">The close reason.</param>
    /// <returns>The stop loss, take profit or stop out update, or the plain close update for any other reason.</returns>
    private static UpdateID ResolvePositionCloseUpdateID(Position position, PositionCloseReason reason)
    {
        bool isBuy = position.TradeType == TradeType.Buy;
        switch (reason)
        {
            case PositionCloseReason.StopLoss: return isBuy ? UpdateID.StopLossBuyPosition : UpdateID.StopLossSellPosition;
            case PositionCloseReason.TakeProfit: return isBuy ? UpdateID.TakeProfitBuyPosition : UpdateID.TakeProfitSellPosition;
            case PositionCloseReason.StopOut: return isBuy ? UpdateID.MarginCallBuyPosition : UpdateID.MarginCallSellPosition;
            default: return isBuy ? UpdateID.ClosedBuyPosition : UpdateID.ClosedSellPosition;
        }
    }

    /// <summary>Relays a new pending order of this run to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderCreated(PendingOrderCreatedEventArgs args)
    {
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var lane = LaneOf(args.PendingOrder.SymbolName);
        if (lane == null) return;
        var order_data = new LastOrderData { LastVolume = args.PendingOrder.VolumeInUnits, LastTargetPrice = args.PendingOrder.TargetPrice, LastRange = args.PendingOrder.StopLimitRangePips, LastExpiry = args.PendingOrder.ExpirationTime, LastStopLoss = args.PendingOrder.StopLoss, LastTakeProfit = args.PendingOrder.TakeProfit };
        _orders_.Add(args.PendingOrder.Id, order_data);
        if (!EmitOrder) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "Opened"), lane.Index, lane.Bar, args.PendingOrder));
    }

    /// <summary>Relays the first changed attribute of a pending order, in the order volume, target price, range, expiry, stop loss and take profit.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderModified(PendingOrderModifiedEventArgs args)
    {
        // One modification event can change several attributes; only one update is sent for volume, price, range or expiry, while stop loss and take profit are checked after it.
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var lane = LaneOf(args.PendingOrder.SymbolName);
        if (lane == null) return;
        var order_data = _orders_[args.PendingOrder.Id];
        if (Math.Abs(args.PendingOrder.VolumeInUnits - order_data.LastVolume) > double.Epsilon)
        {
            order_data.LastVolume = args.PendingOrder.VolumeInUnits;
            if (!EmitOrder) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedVolume"), lane.Index, lane.Bar, args.PendingOrder));
            return;
        }
        if (Math.Abs(args.PendingOrder.TargetPrice - order_data.LastTargetPrice) > double.Epsilon)
        {
            order_data.LastTargetPrice = args.PendingOrder.TargetPrice;
            if (!EmitOrder) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedTargetPrice"), lane.Index, lane.Bar, args.PendingOrder));
            return;
        }
        if (Math.Abs((args.PendingOrder.StopLimitRangePips ?? 0.0) - (order_data.LastRange ?? 0.0)) > 1e-9)
        {
            order_data.LastRange = args.PendingOrder.StopLimitRangePips;
            if (!EmitOrder) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedLimitPrice"), lane.Index, lane.Bar, args.PendingOrder));
            return;
        }
        if (args.PendingOrder.ExpirationTime != order_data.LastExpiry)
        {
            order_data.LastExpiry = args.PendingOrder.ExpirationTime;
            if (!EmitOrder) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedExpiry"), lane.Index, lane.Bar, args.PendingOrder));
            return;
        }
        if (Moved(lane, order_data.LastStopLoss, args.PendingOrder.StopLoss))
        {
            order_data.LastStopLoss = args.PendingOrder.StopLoss;
            if (EmitOrder)
            {
                _orders_sent_++;
                Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedStopLoss"), lane.Index, lane.Bar, args.PendingOrder));
            }
        }
        if (Moved(lane, order_data.LastTakeProfit, args.PendingOrder.TakeProfit))
        {
            order_data.LastTakeProfit = args.PendingOrder.TakeProfit;
            if (!EmitOrder) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedTakeProfit"), lane.Index, lane.Bar, args.PendingOrder));
        }
    }

    /// <summary>Relays the cancellation or expiration of a pending order to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderCancelled(PendingOrderCancelledEventArgs args)
    {
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var lane = LaneOf(args.PendingOrder.SymbolName);
        if (lane == null) return;
        _orders_.Remove(args.PendingOrder.Id);
        if (!EmitOrder) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, args.Reason == PendingOrderCancellationReason.Expired ? "Expired" : "Closed"), lane.Index, lane.Bar, args.PendingOrder));
    }

    /// <summary>Relays the fill of a pending order to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderFilled(PendingOrderFilledEventArgs args)
    {
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var lane = LaneOf(args.PendingOrder.SymbolName);
        if (lane == null) return;
        _orders_.Remove(args.PendingOrder.Id);
        if (!EmitOrder) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "Filled"), lane.Index, lane.Bar, args.PendingOrder));
    }

    /// <summary>Converts the distance between a limit and a stop price into the stop-limit range in pips.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="limit_price">The limit price.</param>
    /// <param name="stop_price">The stop price.</param>
    /// <returns>The range in pips.</returns>
    private static double RangePips(Lane lane, double limit_price, double stop_price)
    {
        return Math.Round(Math.Abs(limit_price - stop_price) / lane.Symbol.TickSize) / Math.Round(lane.Symbol.PipSize / lane.Symbol.TickSize);
    }

    /// <summary>Whether a protection price changed by more than half a tick, or was set or cleared.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="last">The last reported price.</param>
    /// <param name="current">The current price.</param>
    /// <returns>True when it moved.</returns>
    private static bool Moved(Lane lane, double? last, double? current)
    {
        if (last == null || current == null) return last != current;
        return Math.Abs((double)current - (double)last) > lane.Symbol.TickSize / 2;
    }

    /// <summary>Relays a new position of this run to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionOpened(PositionOpenedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var lane = LaneOf(args.Position.SymbolName);
        if (lane == null) return;
        var position_data = new LastPositionData { LastVolume = args.Position.VolumeInUnits, LastStopLoss = args.Position.StopLoss, LastTakeProfit = args.Position.TakeProfit };
        _positions_.Add(args.Position.Id, position_data);
        if (!EmitPosition) return;
        UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.OpenedBuyPosition : UpdateID.OpenedSellPosition;
        _positions_sent_++;
        Emit(_system_.BuildUpdatePosition(update_id, lane.Index, lane.Bar, args.Position, _robot_.Account.Margin));
    }

    /// <summary>Relays a position change to Python: a volume increase, a volume decrease with its trade, or a moved stop loss or take profit.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionModified(PositionModifiedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var lane = LaneOf(args.Position.SymbolName);
        if (lane == null) return;
        var position_data = _positions_[args.Position.Id];
        if (Math.Abs(args.Position.VolumeInUnits - position_data.LastVolume) > double.Epsilon)
        {
            bool increased = args.Position.VolumeInUnits > position_data.LastVolume;
            position_data.LastVolume = args.Position.VolumeInUnits;
            position_data.LastStopLoss = args.Position.StopLoss;
            position_data.LastTakeProfit = args.Position.TakeProfit;
            if (increased)
            {
                if (!EmitPosition) return;
                UpdateID increase_id = args.Position.TradeType == TradeType.Buy ? UpdateID.IncreasedBuyPositionVolume : UpdateID.IncreasedSellPositionVolume;
                _positions_sent_++;
                Emit(_system_.BuildUpdatePosition(increase_id, lane.Index, lane.Bar, args.Position, _robot_.Account.Margin));
                return;
            }
            if (!EmitTrade) return;
            var trade = FindTrade(args.Position.Id);
            UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.DecreasedBuyPositionVolume : UpdateID.DecreasedSellPositionVolume;
            _trades_sent_++;
            Emit(_system_.BuildUpdatePositionTrade(update_id, lane.Index, lane.Bar, args.Position, trade, _robot_.Account.Margin));
            return;
        }
        if (Moved(lane, position_data.LastStopLoss, args.Position.StopLoss))
        {
            position_data.LastStopLoss = args.Position.StopLoss;
            if (EmitPosition)
            {
                UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.ModifiedBuyPositionStopLoss : UpdateID.ModifiedSellPositionStopLoss;
                _positions_sent_++;
                Emit(_system_.BuildUpdatePosition(update_id, lane.Index, lane.Bar, args.Position, _robot_.Account.Margin));
            }
        }
        if (Moved(lane, position_data.LastTakeProfit, args.Position.TakeProfit))
        {
            position_data.LastTakeProfit = args.Position.TakeProfit;
            if (!EmitPosition) return;
            UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.ModifiedBuyPositionTakeProfit : UpdateID.ModifiedSellPositionTakeProfit;
            _positions_sent_++;
            Emit(_system_.BuildUpdatePosition(update_id, lane.Index, lane.Bar, args.Position, _robot_.Account.Margin));
        }
    }

    /// <summary>Relays the close of a position, with its trade, to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionClosed(PositionClosedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var lane = LaneOf(args.Position.SymbolName);
        if (lane == null) return;
        _positions_.Remove(args.Position.Id);
        if (!EmitTrade) return;
        var trade = FindTrade(args.Position.Id);
        UpdateID update_id = ResolvePositionCloseUpdateID(args.Position, args.Reason);
        _trades_sent_++;
        Emit(_system_.BuildUpdatePositionTrade(update_id, lane.Index, lane.Bar, args.Position, trade, _robot_.Account.Margin));
    }

    /// <summary>Updates a bar with a tick: the extremes and the close.</summary>
    /// <param name="bar">The bar.</param>
    /// <param name="tick">The tick.</param>
    private static void Extend(xBar bar, xTick tick)
    {
        if (tick.Ask > bar.HighAskTick.Ask) bar.HighAskTick = tick;
        if (tick.Bid > bar.HighBidTick.Bid) bar.HighBidTick = tick;
        if (tick.Ask + tick.Bid > bar.HighMidTick.Ask + bar.HighMidTick.Bid) bar.HighMidTick = tick;
        if (tick.Ask < bar.LowAskTick.Ask) bar.LowAskTick = tick;
        if (tick.Bid < bar.LowBidTick.Bid) bar.LowBidTick = tick;
        if (tick.Ask + tick.Bid < bar.LowMidTick.Ask + bar.LowMidTick.Bid) bar.LowMidTick = tick;
        bar.CloseTick = tick;
    }

    /// <summary>Extends the bars of the lane, releases or flushes what was held, and sends the tick, the price target hits and the margin calls.</summary>
    /// <param name="lane">The lane.</param>
    private void OnTick(Lane lane)
    {
        // Bars are extended even before activation so that the first bar sent is complete.
        var tick = CurrentTick(lane);
        lane.LastAsk = tick.Ask;
        lane.LastBid = tick.Bid;
        Extend(lane.Bar, tick);
        foreach (var feed in lane.Feeds) Extend(feed.Bar, tick);
        if (!_active_) return;
        lane.Released = false;
        if (lane.Holding) Release(lane);
        else Flush(lane);
        if (EmitTick)
        {
            _ticks_sent_++;
            Emit(_system_.BuildUpdateTick(UpdateID.Tick, lane.Index, tick));
        }
        if (lane.AskAboveTarget != null && tick.Ask >= lane.AskAboveTarget)
        {
            _ticks_sent_++;
            Emit(_system_.BuildUpdateTick(UpdateID.AskAboveTarget, lane.Index, tick));
        }
        if (lane.AskBelowTarget != null && tick.Ask <= lane.AskBelowTarget)
        {
            _ticks_sent_++;
            Emit(_system_.BuildUpdateTick(UpdateID.AskBelowTarget, lane.Index, tick));
        }
        if (lane.BidAboveTarget != null && tick.Bid >= lane.BidAboveTarget)
        {
            _ticks_sent_++;
            Emit(_system_.BuildUpdateTick(UpdateID.BidAboveTarget, lane.Index, tick));
        }
        if (lane.BidBelowTarget != null && tick.Bid <= lane.BidBelowTarget)
        {
            _ticks_sent_++;
            Emit(_system_.BuildUpdateTick(UpdateID.BidBelowTarget, lane.Index, tick));
        }
        if (_armed_.Count > 0) CallMargin(lane);
    }

    /// <summary>Raises a margin call for every armed threshold the margin level has fallen to, each one once.</summary>
    /// <param name="lane">The lane that was ticking.</param>
    private void CallMargin(Lane lane)
    {
        var level = _robot_.Account.MarginLevel;
        if (level == null) return;
        foreach (var threshold in _armed_.Where(threshold => level.Value <= threshold).ToList())
        {
            _armed_.Remove(threshold);
            _log_.Warning($"Margin Call Operation: Triggered · Level {level.Value:F2}% · Threshold {threshold}%");
            Emit(_system_.BuildUpdateMarginCall(lane.Index, level.Value, threshold));
        }
    }

    /// <summary>Arms again the thresholds the margin level has risen above.</summary>
    private void RearmMargin()
    {
        if (_armed_.Count == _margin_calls_.Count) return;
        var level = _robot_.Account.MarginLevel ?? double.PositiveInfinity;
        _armed_.AddRange(_margin_calls_.Where(threshold => !_armed_.Contains(threshold) && level > threshold));
        _armed_.Sort((first, second) => second.CompareTo(first));
    }

    /// <summary>Starts a new chart bar and sends its open, or holds it while a batch is held.</summary>
    /// <param name="lane">The lane.</param>
    private void OnBarOpened(Lane lane)
    {
        lane.Bar.Open(lane.Bars.LastBar.OpenTime, CurrentTick(lane));
        if (!_active_) return;
        if (!EmitBarOpened) return;
        _bars_sent_++;
        var records = lane.Chart.Select(index => _system_.BuildUpdateBar(UpdateID.BarOpened, lane.Index, index, lane.Bar)).ToList();
        if (lane.Holding) lane.Held.AddRange(records);
        else EmitBatch(records);
    }

    /// <summary>Starts a new context bar and sends its open, or queues it until the chart bar batch.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="feed">The context feed.</param>
    private void OnContextOpened(Lane lane, Feed feed)
    {
        feed.Bar.Open(feed.Bars.LastBar.OpenTime, CurrentTick(lane));
        if (!_active_ || !lane.Emitting || !EmitBarOpened) return;
        _bars_sent_++;
        var record = _system_.BuildUpdateBar(UpdateID.BarOpened, lane.Index, feed.Index, feed.Bar);
        if (lane.Holding) lane.Held.Add(record);
        else if (lane.Released) EmitBatch(new List<byte[]> { record });
        else lane.Pending.Add(record);
    }

    /// <summary>Finishes a context bar and queues its close for the chart bar batch.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="feed">The context feed.</param>
    private void OnContextClosed(Lane lane, Feed feed)
    {
        var last_bar = feed.Bars.LastBar;
        feed.Bar.Volume = last_bar.TickVolume;
        feed.Bar.Timestamp = last_bar.OpenTime;
        if (_active_ && lane.Emitting && EmitBarClosed)
        {
            _ticks_sent_ += 9;
            _bars_sent_++;
            var record = _system_.BuildUpdateBar(UpdateID.BarClosed, lane.Index, feed.Index, feed.Bar);
            if (lane.Holding) lane.Held.Add(record);
            else lane.Pending.Add(record);
        }
        feed.Bar.GapTick = feed.Bar.CloseTick;
    }

    /// <summary>Finishes a chart bar: the first one only seeds the gap, a later one starts Python when still inactive and then sends the bar close with the waiting context closes.</summary>
    /// <param name="lane">The lane.</param>
    private void OnBarClosed(Lane lane)
    {
        // Python starts on the first bar close after the seed bar, and only the chart lane triggers it.
        var last_bar = lane.Bars.LastBar;
        lane.Bar.Volume = last_bar.TickVolume;
        lane.Bar.Timestamp = last_bar.OpenTime;
        if (!lane.Primed)
        {
            lane.Primed = true;
            lane.Bar.GapTick = lane.Bar.CloseTick;
            return;
        }
        if (!_active_)
        {
            if (lane.Index != 0)
            {
                lane.Bar.GapTick = lane.Bar.CloseTick;
                return;
            }
            _active_ = true;
            Activate();
        }
        lane.Emitting = true;
        RearmMargin();
        if (EmitBarClosed)
        {
            _ticks_sent_ += 9;
            _bars_sent_++;
            var records = lane.Chart.Select(index => _system_.BuildUpdateBar(UpdateID.BarClosed, lane.Index, index, lane.Bar)).ToList();
            records.AddRange(lane.Pending);
            lane.Pending.Clear();
            if (lane.Feeds.Count == 0) EmitBatch(records);
            else
            {
                lane.Held.AddRange(records);
                lane.Holding = true;
            }
        }
        lane.Bar.GapTick = lane.Bar.CloseTick;
    }

    /// <summary>Writes the heartbeat to Python.</summary>
    public void Beat() => _system_?.Beat();

    /// <summary>Logs a platform error.</summary>
    /// <param name="error">The error.</param>
    public void OnError(Error error)
    {
        _log_.Error($"Execution Operation: Failed · Unexpected Error · {error.TradeResult}");
    }

    /// <summary>Logs an unhandled exception and stops the robot.</summary>
    /// <param name="exception">The exception.</param>
    public void OnException(Exception exception)
    {
        _log_.Exception($"Execution Operation: Failed · {exception.Message}");
        _log_.Exception($"Execution Operation: Failed · {exception}");
        _robot_.Stop();
    }

    /// <summary>Logs the summary, releases the held batches and tells Python to shut down.</summary>
    public void OnShutdown()
    {
        _stopping_ = true;
        _system_?.Stopping();
        _log_.Info("Shutdown Operation: Safely Terminating");
        _log_.Info($"Summary: Ticks {_ticks_sent_} · Bars {_bars_sent_} · Orders {_orders_sent_} · Positions {_positions_sent_} · Trades {_trades_sent_} · Actions {_actions_received_}");
        try
        {
            if (_active_ && _handshaken_)
            {
                foreach (var lane in _lanes_.Where(lane => lane.Holding)) Release(lane);
                _system_.SendUpdateShutdown();
                ReceiveAndProcessActions();
            }
        }
        catch (Exception e) { _log_.Warning($"Shutdown Operation: Failed · {e.Message}"); }
    }

    /// <summary>Maps NaN, which is how the wire format marks an absent value, to null.</summary>
    /// <param name="value">The value.</param>
    /// <returns>The value, or null when it is NaN.</returns>
    private static double? NullIfNan(double value)
    {
        return double.IsNaN(value) ? null : value;
    }

    /// <summary>Reads a little-endian 32-bit integer.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position of the value.</param>
    /// <returns>The value.</returns>
    private static int ReadInt32(byte[] data, int offset)
    {
        return BitConverter.ToInt32(data, offset);
    }

    /// <summary>Reads a little-endian 64-bit float.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position of the value.</param>
    /// <returns>The value.</returns>
    private static double ReadDouble(byte[] data, int offset)
    {
        return BitConverter.ToDouble(data, offset);
    }

    /// <summary>Reads an expiration time sent as Unix milliseconds.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position of the value.</param>
    /// <returns>The UTC time, or null when the value is zero or negative.</returns>
    private static DateTime? ReadExpiry(byte[] data, int offset)
    {
        long milliseconds = BitConverter.ToInt64(data, offset);
        return milliseconds > 0 ? DateTimeOffset.FromUnixTimeMilliseconds(milliseconds).UtcDateTime : null;
    }

    /// <summary>Reads a string written as a two-byte length and UTF-8 bytes, and advances the offset past it.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position of the string; it is moved to the end of the string.</param>
    /// <returns>The string, or null when its length is zero.</returns>
    private static string ReadString(byte[] data, ref int offset)
    {
        ushort len = BitConverter.ToUInt16(data, offset);
        offset += 2;
        if (len == 0) return null;
        string s = Encoding.UTF8.GetString(data, offset, len);
        offset += len;
        return s;
    }

    /// <summary>Queues a denial record for Python when the broker refused an action.</summary>
    /// <param name="lane">The lane of the action.</param>
    /// <param name="action_id">The action.</param>
    /// <param name="result">The result of the trade operation, or null.</param>
    private void Deny(Lane lane, ActionID action_id, TradeResult result)
    {
        if (result == null || result.IsSuccessful) return;
        _log_.Warning($"Execution Operation: Denied · {action_id} · {lane.Symbol.Name} · {result.Error}");
        _denied_.Add(_system_.BuildUpdateDenied(lane.Index, action_id, result.Error.ToString()));
    }

    /// <summary>Reads the optional string at the end of an action, which is the reference.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position where the string would start.</param>
    /// <returns>The string, or null when the record ends first or the string is empty.</returns>
    private static string Trailer(byte[] data, int offset) => offset < data.Length ? ReadString(data, ref offset) : null;

    /// <summary>Opens a market position carrying the run's label.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="pos_type">The position type name, kept in the comment.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="sl_pips">The stop loss in pips, or null.</param>
    /// <param name="tp_pips">The take profit in pips, or null.</param>
    /// <param name="trailing">Whether the stop loss trails.</param>
    /// <param name="reference">An optional reference appended to the comment after the type.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenPosition(Lane lane, TradeType trade_type, string pos_type, double volume, double? sl_pips, double? tp_pips, bool trailing, string reference)
    {
        return _robot_.ExecuteMarketOrder(trade_type, lane.Symbol.Name, volume, _label_, sl_pips, tp_pips, reference == null ? pos_type : $"{pos_type}|{reference}", trailing, StopTriggerMethod.Trade);
    }

    /// <summary>Sets the volume of a position to the target, closing it when the target is zero.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <param name="volume">The target volume in units.</param>
    /// <param name="intent">Positive to increase, negative to decrease and zero to set; a target on the wrong side is refused.</param>
    /// <returns>The trade result, or null when nothing was done.</returns>
    private TradeResult ProcessActionModifyVolume(int position_id, double volume, int intent)
    {
        var operation = intent > 0 ? "Increase Volume" : intent < 0 ? "Decrease Volume" : "Modify Volume";
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning($"{operation} Operation: Failed · Position Not Found"); return null; }
        double current = position.VolumeInUnits;
        if (Math.Abs(volume - current) <= double.Epsilon) return null;
        if (intent > 0 && volume < current) { _log_.Warning($"{operation} Operation: Failed · Target Below Current ({volume} < {current})"); return null; }
        if (intent < 0 && volume > current) { _log_.Warning($"{operation} Operation: Failed · Target Above Current ({volume} > {current})"); return null; }
        if (volume <= 0.0) return _robot_.ClosePosition(position);
        return position.ModifyVolume(volume);
    }

    /// <summary>Moves the stop loss of a position.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <param name="sl_price">The new stop loss price, or null to remove it.</param>
    /// <returns>The trade result, or null when the position is not found.</returns>
    private TradeResult ProcessActionModifyStopLoss(int position_id, double? sl_price)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Modify Stop Loss Operation: Failed · Position Not Found"); return null; }
        return position.ModifyStopLossPrice(sl_price);
    }

    /// <summary>Moves the take profit of a position.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <param name="tp_price">The new take profit price, or null to remove it.</param>
    /// <returns>The trade result, or null when the position is not found.</returns>
    private TradeResult ProcessActionModifyTakeProfit(int position_id, double? tp_price)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Modify Take Profit Operation: Failed · Position Not Found"); return null; }
        return position.ModifyTakeProfitPrice(tp_price);
    }

    /// <summary>Closes a position.</summary>
    /// <param name="position_id">The position identifier.</param>
    /// <returns>The trade result, or null when the position is not found.</returns>
    private TradeResult ProcessActionClosePosition(int position_id)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Close Position Operation: Failed · Position Not Found"); return null; }
        return _robot_.ClosePosition(position);
    }

    /// <summary>Places a stop order carrying the run's label.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="target_price">The stop price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenStopOrder(Lane lane, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceStopOrder(trade_type, lane.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    /// <summary>Places a limit order carrying the run's label.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="target_price">The limit price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenLimitOrder(Lane lane, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceLimitOrder(trade_type, lane.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    /// <summary>Places a stop-limit order carrying the run's label, converting the limit price into the platform's range in pips.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="stop_price">The stop price.</param>
    /// <param name="limit_price">The limit price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenStopLimitOrder(Lane lane, TradeType trade_type, double volume, double stop_price, double limit_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        double range_pips = RangePips(lane, limit_price, stop_price);
        return _robot_.PlaceStopLimitOrder(trade_type, lane.Symbol.Name, volume, stop_price, range_pips, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    /// <summary>Changes the volume of a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="volume">The new volume in units.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderVolume(int order_id, double volume)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Volume Operation: Failed · Order Not Found"); return null; }
        return order.ModifyVolume(volume);
    }

    /// <summary>Changes the target price of a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="price">The new target price.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderPrice(int order_id, double price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Price Operation: Failed · Order Not Found"); return null; }
        return order.ModifyTargetPrice(price);
    }

    /// <summary>Changes the limit price of a stop-limit order by changing its range.</summary>
    /// <param name="lane">The lane.</param>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="limit_price">The new limit price.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderLimitPrice(Lane lane, int order_id, double limit_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Limit Price Operation: Failed · Order Not Found"); return null; }
        double range_pips = RangePips(lane, limit_price, order.TargetPrice);
        return order.ModifyStopLimitRange(range_pips);
    }

    /// <summary>Changes the expiration time of a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="expiry">The new expiration time, or null to remove it.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderExpiry(int order_id, DateTime? expiry)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Expiry Operation: Failed · Order Not Found"); return null; }
        return order.ModifyExpirationTime(expiry);
    }

    /// <summary>Moves the stop loss of a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="sl_price">The new stop loss price, or null to remove it.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderStopLoss(int order_id, double? sl_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Stop Loss Operation: Failed · Order Not Found"); return null; }
        return order.ModifyStopLossPrice(sl_price);
    }

    /// <summary>Moves the take profit of a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="tp_price">The new take profit price, or null to remove it.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderTakeProfit(int order_id, double? tp_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Take Profit Operation: Failed · Order Not Found"); return null; }
        return order.ModifyTakeProfitPrice(tp_price);
    }

    /// <summary>Cancels a pending order.</summary>
    /// <param name="order_id">The order identifier.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionCloseOrder(int order_id)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Close Order Operation: Failed · Order Not Found"); return null; }
        return _robot_.CancelPendingOrder(order);
    }

    /// <summary>Reads and runs the actions Python sends until it completes or shuts down, then sends the denials, and, if Python asked for execution, enables trading and waits for its actions again.</summary>
    /// <exception cref="ArgumentOutOfRangeException">An action names a lane that does not exist or an action identifier that is not valid.</exception>
    private void ReceiveAndProcessActions()
    {
        ActionID action_id;
        var go_live = false;
        do
        {
            byte[] data;
            try { data = _system_.Receive(); }
            catch (PeerExitException)
            {
                if (!_stopping_) _robot_.Stop();
                return;
            }
            catch (Exception e)
            {
                _log_.Exception($"Receive Operation: Failed · {e.Message}");
                _robot_.Stop();
                return;
            }
            action_id = (ActionID)data[0];
            if (data[1] >= _lanes_.Count)
            {
                _log_.Exception($"Receive Operation: Failed · Lane {data[1]} Beyond {_lanes_.Count} Symbols");
                throw new ArgumentOutOfRangeException();
            }
            var lane = _lanes_[data[1]];
            if (action_id != ActionID.Complete) _actions_received_++;
            switch (action_id)
            {
                case ActionID.Complete: break;
                case ActionID.Shutdown: if (!_stopping_) _robot_.Stop(); break;
                // The execution action means Python has warmed up; trading is enabled once its batch completes.
                case ActionID.Execution: go_live = true; break;
                case ActionID.Subscribe: _streams_ |= (Stream)data[2]; break;
                case ActionID.Unsubscribe: _streams_ &= ~(Stream)data[2]; break;
                // The init action carries Python's process id, the run label, the declared timeframes and the lanes, each optional after the pid.
                case ActionID.Init:
                    int python_pid = ReadInt32(data, 2);
                    _handshaken_ = true;
                    int label_offset = 6;
                    _label_ = ReadString(data, ref label_offset) ?? _channel_;
                    var markets = label_offset < data.Length ? ReadString(data, ref label_offset) : null;
                    if (!ConfigureLanes(label_offset < data.Length ? ReadString(data, ref label_offset) : null))
                    {
                        _handshaken_ = false;
                        return;
                    }
                    ConfigureMarkets(markets);
                    _log_.Debug($"Handshake Operation: Completed (pid {python_pid} · label {_label_})");
                    Adopt();
                    try { _system_.Watchdog(Process.GetProcessById(python_pid)); }
                    catch (Exception e) { _log_.Warning($"Handshake Operation: Failed · Could Not Open Python Process {python_pid} · {e.Message}"); }
                    break;
                case ActionID.OpenBuyPosition:
                case ActionID.OpenSellPosition:
                    int offset = 2;
                    string posType = ReadString(data, ref offset);
                    double vol = ReadDouble(data, offset);
                    double? sl = NullIfNan(ReadDouble(data, offset + 8));
                    double? tp = NullIfNan(ReadDouble(data, offset + 16));
                    bool trailing = data[offset + 24] != 0;
                    Deny(lane, action_id, ProcessActionOpenPosition(lane, action_id == ActionID.OpenBuyPosition ? TradeType.Buy : TradeType.Sell, posType, vol, sl, tp, trailing, Trailer(data, offset + 25)));
                    break;
                case ActionID.IncreaseBuyPositionVolume:
                case ActionID.IncreaseSellPositionVolume:
                    Deny(lane, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), 1));
                    break;
                case ActionID.DecreaseBuyPositionVolume:
                case ActionID.DecreaseSellPositionVolume:
                    Deny(lane, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), -1));
                    break;
                case ActionID.ModifyBuyPositionVolume:
                case ActionID.ModifySellPositionVolume:
                    Deny(lane, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), 0));
                    break;
                case ActionID.ModifyBuyPositionStopLoss:
                case ActionID.ModifySellPositionStopLoss:
                    Deny(lane, action_id, ProcessActionModifyStopLoss(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.ModifyBuyPositionTakeProfit:
                case ActionID.ModifySellPositionTakeProfit:
                    Deny(lane, action_id, ProcessActionModifyTakeProfit(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.CloseBuyPosition:
                case ActionID.CloseSellPosition:
                    Deny(lane, action_id, ProcessActionClosePosition(ReadInt32(data, 2)));
                    break;
                case ActionID.OpenBuyStopOrder:
                case ActionID.OpenSellStopOrder:
                    Deny(lane, action_id, ProcessActionOpenStopOrder(lane, action_id == ActionID.OpenBuyStopOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), NullIfNan(ReadDouble(data, 18)), NullIfNan(ReadDouble(data, 26)), ReadExpiry(data, 34), Trailer(data, 42)));
                    break;
                case ActionID.OpenBuyLimitOrder:
                case ActionID.OpenSellLimitOrder:
                    Deny(lane, action_id, ProcessActionOpenLimitOrder(lane, action_id == ActionID.OpenBuyLimitOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), NullIfNan(ReadDouble(data, 18)), NullIfNan(ReadDouble(data, 26)), ReadExpiry(data, 34), Trailer(data, 42)));
                    break;
                case ActionID.OpenBuyStopLimitOrder:
                case ActionID.OpenSellStopLimitOrder:
                    Deny(lane, action_id, ProcessActionOpenStopLimitOrder(lane, action_id == ActionID.OpenBuyStopLimitOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), ReadDouble(data, 18), NullIfNan(ReadDouble(data, 26)), NullIfNan(ReadDouble(data, 34)), ReadExpiry(data, 42), Trailer(data, 50)));
                    break;
                case ActionID.ModifyBuyStopOrderVolume:
                case ActionID.ModifySellStopOrderVolume:
                case ActionID.ModifyBuyLimitOrderVolume:
                case ActionID.ModifySellLimitOrderVolume:
                case ActionID.ModifyBuyStopLimitOrderVolume:
                case ActionID.ModifySellStopLimitOrderVolume:
                    Deny(lane, action_id, ProcessActionModifyOrderVolume(ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderStopPrice:
                case ActionID.ModifySellStopOrderStopPrice:
                case ActionID.ModifyBuyLimitOrderLimitPrice:
                case ActionID.ModifySellLimitOrderLimitPrice:
                case ActionID.ModifyBuyStopLimitOrderStopPrice:
                case ActionID.ModifySellStopLimitOrderStopPrice:
                    Deny(lane, action_id, ProcessActionModifyOrderPrice(ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopLimitOrderLimitPrice:
                case ActionID.ModifySellStopLimitOrderLimitPrice:
                    Deny(lane, action_id, ProcessActionModifyOrderLimitPrice(lane, ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderExpiry:
                case ActionID.ModifySellStopOrderExpiry:
                case ActionID.ModifyBuyLimitOrderExpiry:
                case ActionID.ModifySellLimitOrderExpiry:
                case ActionID.ModifyBuyStopLimitOrderExpiry:
                case ActionID.ModifySellStopLimitOrderExpiry:
                    Deny(lane, action_id, ProcessActionModifyOrderExpiry(ReadInt32(data, 2), ReadExpiry(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderStopLoss:
                case ActionID.ModifySellStopOrderStopLoss:
                case ActionID.ModifyBuyLimitOrderStopLoss:
                case ActionID.ModifySellLimitOrderStopLoss:
                case ActionID.ModifyBuyStopLimitOrderStopLoss:
                case ActionID.ModifySellStopLimitOrderStopLoss:
                    Deny(lane, action_id, ProcessActionModifyOrderStopLoss(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.ModifyBuyStopOrderTakeProfit:
                case ActionID.ModifySellStopOrderTakeProfit:
                case ActionID.ModifyBuyLimitOrderTakeProfit:
                case ActionID.ModifySellLimitOrderTakeProfit:
                case ActionID.ModifyBuyStopLimitOrderTakeProfit:
                case ActionID.ModifySellStopLimitOrderTakeProfit:
                    Deny(lane, action_id, ProcessActionModifyOrderTakeProfit(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.CloseBuyStopOrder:
                case ActionID.CloseSellStopOrder:
                case ActionID.CloseBuyLimitOrder:
                case ActionID.CloseSellLimitOrder:
                case ActionID.CloseBuyStopLimitOrder:
                case ActionID.CloseSellStopLimitOrder:
                    Deny(lane, action_id, ProcessActionCloseOrder(ReadInt32(data, 2)));
                    break;
                case ActionID.AskAboveTarget: lane.AskAboveTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.AskBelowTarget: lane.AskBelowTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.BidAboveTarget: lane.BidAboveTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.BidBelowTarget: lane.BidBelowTarget = NullIfNan(ReadDouble(data, 2)); break;
                default: _log_.Exception($"Receive Operation: Failed · Invalid Action ID {action_id}"); throw new ArgumentOutOfRangeException();
            }
        } while (action_id != ActionID.Complete && action_id != ActionID.Shutdown);
        if (_denied_.Count > 0 && action_id == ActionID.Complete)
        {
            var denied = new List<byte[]>(_denied_);
            _denied_.Clear();
            Transact(denied);
        }
        if (go_live)
        {
            _system_.SendUpdateExecution();
            _system_.SendUpdateComplete();
            _log_.Info("Execution Operation: Trading Enabled · Python Warmed Up");
            ReceiveAndProcessActions();
        }
    }
}