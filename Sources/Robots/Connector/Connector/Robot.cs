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
        /// <summary>Number of sides, ask and bid, that changed since the previous tick of the product.</summary>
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

    /// <summary>One timeframe of a product: the platform's bars and the bar being built from ticks, or every tick of the product when the platform has no such bars.</summary>
    private class Feed
    {
        /// <summary>Timeframe of the bars, or null for every tick.</summary>
        public TimeFrame TimeFrame { get; init; }
        /// <summary>Bars of the timeframe, or null for every tick.</summary>
        public Bars Bars { get; init; }
        /// <summary>Bar under construction; for every tick, the last one.</summary>
        public xBar Bar { get; init; }
        /// <summary>Mandates that hear the bars, each with the index of the market they are to it.</summary>
        public List<(Mandate Mandate, byte Index)> Listeners { get; } = new List<(Mandate Mandate, byte Index)>();
    }

    /// <summary>One symbol of the run, traded or only read, with its conversion rates, its feeds and the bars waiting for the tick of their instant.</summary>
    private class Product
    {
        /// <summary>Symbol.</summary>
        public Symbol Symbol { get; init; }
        /// <summary>Reads the ask rate from the base asset to the account currency.</summary>
        public Func<double> AskBaseConversion { get; init; }
        /// <summary>Reads the bid rate from the base asset to the account currency.</summary>
        public Func<double> BidBaseConversion { get; init; }
        /// <summary>Reads the ask rate from the quote asset to the account currency.</summary>
        public Func<double> AskQuoteConversion { get; init; }
        /// <summary>Reads the bid rate from the quote asset to the account currency.</summary>
        public Func<double> BidQuoteConversion { get; init; }
        /// <summary>Ask of the previous tick, used to compute the tick volume.</summary>
        public double LastAsk { get; set; } = double.NaN;
        /// <summary>Bid of the previous tick, used to compute the tick volume.</summary>
        public double LastBid { get; set; } = double.NaN;
        /// <summary>Server time of the previous tick, or of the start when none came yet.</summary>
        public DateTime LastTime { get; set; }
        /// <summary>Feeds of the symbol, one for each timeframe.</summary>
        public List<Feed> Feeds { get; } = new List<Feed>();
        /// <summary>Mandates concerned by the symbol, in the order they are told: those that only read it, then those that trade it, each in the run's order.</summary>
        public List<Mandate> Mandates { get; } = new List<Mandate>();
        /// <summary>Whether its bars wait for the tick, so that those of one instant leave together and in order.</summary>
        public bool Together { get; set; }
        /// <summary>Bar records waiting for the tick, each with the mandate it goes to.</summary>
        public List<(Mandate Mandate, byte[] Record)> Waiting { get; } = new List<(Mandate Mandate, byte[] Record)>();
    }

    /// <summary>Open result at which a loss limit of the run or of one mandate acts, armed by Python.</summary>
    private class LossTarget
    {
        /// <summary>Result at or below which Python is told; minus infinity is never reached and infinity always.</summary>
        public double Result { get; set; } = double.NegativeInfinity;
        /// <summary>End of the day of a daily loss, from which Python is told whatever the result, or null without one.</summary>
        public DateTime? Until { get; set; }
    }

    /// <summary>One strategy of the run on the product it trades, with the markets it hears, its streams and its price targets. The portfolio's own markets stand as one more, without a product.</summary>
    private class Mandate
    {
        /// <summary>Position in the run, which identifies the mandate on the wire.</summary>
        public byte Index { get; init; }
        /// <summary>Name, which its orders carry when it is not the symbol's.</summary>
        public string Name { get; init; }
        /// <summary>Product it trades, or null for the portfolio.</summary>
        public Product Product { get; init; }
        /// <summary>Feeds it hears, by the index of their market; the first is the one its orders and positions are told with.</summary>
        public List<Feed> Markets { get; } = new List<Feed>();
        /// <summary>Streams it is subscribed to; all of them until Python changes them.</summary>
        public Stream Streams { get; set; } = Stream.Tick | Stream.BarOpened | Stream.BarClosed | Stream.Order | Stream.Position | Stream.Trade;
        /// <summary>Price at or above which the ask raises an update, or null when not armed.</summary>
        public double? AskAboveTarget { get; set; }
        /// <summary>Price at or below which the ask raises an update, or null when not armed.</summary>
        public double? AskBelowTarget { get; set; }
        /// <summary>Price at or above which the bid raises an update, or null when not armed.</summary>
        public double? BidAboveTarget { get; set; }
        /// <summary>Price at or below which the bid raises an update, or null when not armed.</summary>
        public double? BidBelowTarget { get; set; }
        /// <summary>Its own open result at which a loss limit acts.</summary>
        public LossTarget Loss { get; } = new LossTarget();

        /// <summary>Whether the mandate is subscribed to a stream.</summary>
        /// <param name="stream">The stream.</param>
        /// <returns>True when it is.</returns>
        public bool Hears(Stream stream) => (Streams & stream) != 0;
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
    /// <summary>File of a run of several strategies handed to Python; empty for a run of the strategy chosen here.</summary>
    private readonly string _plan_;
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
    /// <summary>Open result of the whole run at which a loss limit acts.</summary>
    private readonly LossTarget _loss_ = new LossTarget();
    /// <summary>Widest spread in pips at which an order that raises exposure may leave, or null.</summary>
    private double? _widest_;
    /// <summary>Oldest quote in seconds at which one may leave, or null.</summary>
    private double? _oldest_;

    /// <summary>Last reported state of the positions of this run, by position identifier.</summary>
    private readonly Dictionary<int, LastPositionData> _positions_;
    /// <summary>Last reported state of the pending orders of this run, by order identifier.</summary>
    private readonly Dictionary<int, LastOrderData> _orders_;

    /// <summary>Products by symbol name.</summary>
    private readonly Dictionary<string, Product> _products_ = new Dictionary<string, Product>();
    /// <summary>Mandates in wire order, known once Python has answered the handshake.</summary>
    private readonly List<Mandate> _mandates_ = new List<Mandate>();
    /// <summary>The portfolio when it has markets of its own, its index the one after the last mandate's.</summary>
    private Mandate _portfolio_;
    /// <summary>Feed of the chart, whose bars start Python in a backtest.</summary>
    private readonly Feed _chart_;
    /// <summary>Whether the chart's first bar close, that of a bar seen from its middle, has passed.</summary>
    private bool _primed_;
    /// <summary>Symbols requested besides the chart symbol.</summary>
    private readonly List<string> _requested_ = new List<string>();
    /// <summary>Denial records waiting to be sent when the current batch completes.</summary>
    private readonly List<byte[]> _denied_ = new List<byte[]>();
    /// <summary>Batches raised during an exchange, sent after it.</summary>
    private readonly Queue<List<byte[]>> _deferred_ = new Queue<List<byte[]>>();
    /// <summary>The results of the trades Python has not been told of yet, by the record that tells each.</summary>
    private readonly Dictionary<byte[], (Mandate Mandate, double Result)> _untold_ = new Dictionary<byte[], (Mandate Mandate, double Result)>();
    /// <summary>Whether Python asked for one more turn, after everything its last answer causes.</summary>
    private bool _again_;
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
    /// <param name="plan">The file of a run of several strategies.</param>
    /// <param name="margin_calls">The margin call levels as text.</param>
    /// <param name="deployment">The deployment of the run.</param>
    /// <param name="root">The folder Python runs from.</param>
    /// <param name="timeout">The seconds of silence after which either side stops, in live mode.</param>
    /// <param name="handshake">The seconds Python has to answer the start.</param>
    public RobotAPI(Robot algo, VerboseLevel console, VerboseLevel file, StrategyType strategy, EnvironmentType environment, string tickers, Symbol[] picked,
                    string timeframes, TimeFrame[] timeframes_picked, bool benchmark, string benchmarks, Symbol[] benchmarks_picked,
                    bool report, bool export, bool plot, bool profile, bool terminal, string description, string parameters, string plan, string margin_calls,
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
        _plan_ = plan == null ? "" : plan.Trim();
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
        _chart_ = OpenFeed(OpenProduct(_robot_.Symbol.Name), _robot_.TimeFrame, _robot_.Bars);
        foreach (var name in _requested_) OpenFeed(OpenProduct(name), _robot_.TimeFrame);
        _log_.Debug($"Mandate Configuration: Requested · {(_requested_.Count > 0 ? string.Join(" · ", _requested_) : "None")} · Chart {_robot_.Symbol.Name}");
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

    /// <summary>Gives the product of a symbol, built with its conversion rates and subscribed to its ticks the first time.</summary>
    /// <param name="text">The symbol name, in any case and spacing.</param>
    /// <returns>The product, or null when the account has no such symbol.</returns>
    private Product OpenProduct(string text)
    {
        var name = FindSymbol(text);
        if (name == null) return null;
        if (_products_.TryGetValue(name, out var known)) return known;
        var symbol = name == _robot_.Symbol.Name ? _robot_.Symbol : _robot_.Symbols.GetSymbol(name);
        var base_conversions = FindConversions(symbol, symbol.BaseAsset, _robot_.Account.Asset);
        var quote_conversions = FindConversions(symbol, symbol.QuoteAsset, _robot_.Account.Asset);
        var product = new Product
        {
            Symbol = symbol,
            AskBaseConversion = base_conversions.Ask,
            BidBaseConversion = base_conversions.Bid,
            AskQuoteConversion = quote_conversions.Ask,
            BidQuoteConversion = quote_conversions.Bid,
            LastTime = _robot_.Server.Time
        };
        _products_[name] = product;
        symbol.Tick += args => OnTick(product);
        return product;
    }

    /// <summary>Gives the feed of a timeframe of a product, opened and subscribed to its bars the first time.</summary>
    /// <param name="product">The product.</param>
    /// <param name="timeframe">The timeframe, or null for every tick.</param>
    /// <param name="bars">The bars, when the platform already gave them.</param>
    /// <returns>The feed.</returns>
    private Feed OpenFeed(Product product, TimeFrame timeframe, Bars bars = null)
    {
        var feed = product.Feeds.FirstOrDefault(each => Equals(each.TimeFrame, timeframe));
        if (feed != null) return feed;
        // A bar created here is seen from its middle: its gap tick is its first one, which tells Python so
        var tick = CurrentTick(product);
        if (timeframe != null) bars ??= _robot_.MarketData.GetBars(timeframe, product.Symbol.Name);
        feed = new Feed { TimeFrame = timeframe, Bars = bars, Bar = new xBar { GapTick = tick } };
        feed.Bar.Open(bars?.LastBar.OpenTime ?? tick.Timestamp, tick);
        product.Feeds.Add(feed);
        if (bars == null) return feed;
        bars.BarClosed += args => OnBarClosed(product, feed);
        bars.BarOpened += args => OnBarOpened(product, feed);
        return feed;
    }

    /// <summary>Splits a text at commas and semicolons into trimmed, non-empty tokens.</summary>
    /// <param name="text">The text, or null.</param>
    /// <returns>The tokens.</returns>
    private static IEnumerable<string> Split(string text)
    {
        return (text ?? "").Split(',', ';').Select(token => token.Trim()).Where(token => token.Length > 0);
    }

    /// <summary>Finds a symbol of the account by name, preferring an exact match over one that differs in case, and that over one that also differs in spaces.</summary>
    /// <param name="name">The name.</param>
    /// <returns>The symbol name, or null when there is none.</returns>
    private string FindSymbol(string name)
    {
        return _robot_.Symbols.FirstOrDefault(each => each == name)
            ?? _robot_.Symbols.FirstOrDefault(each => string.Equals(each, name, StringComparison.OrdinalIgnoreCase))
            ?? _robot_.Symbols.FirstOrDefault(each => string.Equals(each.Replace(" ", ""), name.Replace(" ", ""), StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>Finds a watchlist by name, ignoring case and surrounding spaces.</summary>
    /// <param name="name">The name.</param>
    /// <returns>The watchlist, or null when there is none or the watchlists are unavailable.</returns>
    private Watchlist FindWatchlist(string name)
    {
        try { return _robot_.Watchlists.FirstOrDefault(each => string.Equals(each.Name.Trim(), name, StringComparison.OrdinalIgnoreCase)); }
        catch (Exception e)
        {
            _log_.Warning($"Mandate Configuration: Failed · Watchlists Unavailable · {e.Message}");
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
            _log_.Error($"Mandate Configuration: Refused · Neither A Symbol Nor A Watchlist ({string.Join(" · ", unknown)})");
            return false;
        }
        var missing = _requested_.Where(name => !_robot_.Symbols.Exists(name)).ToList();
        if (missing.Count == 0) return true;
        _log_.Error($"Mandate Configuration: Refused · Not A Symbol Of This Account ({string.Join(" · ", missing)})");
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

    /// <summary>Lays out the run as Python declares it, opening the products and feeds that are missing.</summary>
    /// <param name="mandates">A line for each mandate: its name when that is not the symbol's, the symbol it trades and its markets, joined by bars, each market a symbol and a timeframe; the line without a symbol holds the portfolio's own markets.</param>
    /// <returns>True when configured; false, with the robot stopped, when Python names a symbol the account does not have or leaves out a requested one.</returns>
    private bool Configure(string mandates)
    {
        foreach (var line in mandates.Split('\n'))
        {
            var fields = line.Split('|');
            var traded = fields[1].Length > 0 ? OpenProduct(fields[1]) : null;
            if (traded == null && fields[1].Length > 0) return Refuse($"Not A Symbol Of This Account ({fields[1]})");
            var mandate = new Mandate { Index = (byte)_mandates_.Count, Name = fields[0].Length > 0 ? fields[0] : traded?.Symbol.Name, Product = traded };
            foreach (var market in fields.Skip(2))
            {
                var split = market.LastIndexOf(' ');
                var product = OpenProduct(market.Substring(0, split));
                if (product == null) return Refuse($"Not A Symbol Of This Account ({market.Substring(0, split)})");
                var feed = OpenFeed(product, ParseTimeFrame(market.Substring(split + 1)));
                feed.Listeners.Add((mandate, (byte)mandate.Markets.Count));
                mandate.Markets.Add(feed);
            }
            if (traded == null) _portfolio_ = mandate;
            else _mandates_.Add(mandate);
        }
        foreach (var product in _products_.Values)
        {
            var heard = product.Feeds.Where(feed => feed.Listeners.Count > 0).ToList();
            var listeners = heard.SelectMany(feed => feed.Listeners).Select(each => each.Mandate).Distinct().ToList();
            product.Mandates.AddRange(_mandates_.Where(mandate => mandate.Product != product && listeners.Contains(mandate)));
            product.Mandates.AddRange(_mandates_.Where(mandate => mandate.Product == product));
            product.Together = heard.Count > 1 || listeners.Count > 1;
        }
        var dropped = _requested_.Prepend(_robot_.Symbol.Name).Where(name => _products_[name].Mandates.Count == 0).ToList();
        if (dropped.Count > 0) return Refuse($"Dropped By Python ({string.Join(" · ", dropped)})");
        _log_.Info($"Mandate Configuration: Completed · {mandates.Replace("\n", " · ").Replace('|', ' ')}");
        return true;
    }

    /// <summary>Stops the robot because the run Python declares cannot be laid out.</summary>
    /// <param name="reason">The reason.</param>
    /// <returns>False.</returns>
    private bool Refuse(string reason)
    {
        _log_.Error($"Mandate Configuration: Failed · {reason}");
        _robot_.Stop();
        return false;
    }

    /// <summary>Releases the channel to Python.</summary>
    public void Dispose()
    {
        _system_?.Dispose();
    }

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
        // The file names the strategies, the symbols and the timeframes; symbols chosen here beside it are passed on so that Python refuses them
        var traded = _plan_.Length > 0
            ? $" --portfolio \"{_plan_}\"" + (tickers.Length > 0 ? $" --ticker=\"{tickers}\"" : "")
            : $" --strategy \"{_strategy_}\" --chart \"{_robot_.Symbol.Name}\" --ticker=\"{tickers}\" --timeframe \"{_robot_.TimeFrame.Name}\"";
        var broker = _robot_.Account.BrokerName;
        var provider_arg = string.IsNullOrWhiteSpace(broker) ? "" : $" --provider \"{broker}\"";
        var deployment = _deployment_ == null ? "" : _deployment_.Trim();
        var deployment_arg = deployment.Length == 0 ? "" : $" --deployment \"{deployment}\"";
        var timeout_arg = _system_mode_ == SystemMode.Live && _timeout_ > 0 ? $" --timeout {_timeout_}" : "";
        var script_args = $"{_system_mode_} --console \"{_console_}\" --file \"{_file_}\"{traded}{provider_arg} --iid \"{_channel_}\"{benchmark_arg}{report_arg}{export_arg}{plot_arg}{profile_arg}{description_arg}{parameters_arg}{deployment_arg}{timeout_arg}";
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
                Complete();
                _log_.Debug("Handshake Operation: Sent · Awaiting Python Actions");
                ReceiveAndProcessActions();
                _system_.Deadline(0);
                if (!_handshaken_) return;
                foreach (var mandate in _mandates_) _system_.SendUpdateSymbol(mandate.Index, mandate.Product.Symbol);
                Complete();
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

    /// <summary>Gives the open result of a position with the commission paid so far, as the broker's server and the backtest count it; the platform's own net also takes off the commission of closing.</summary>
    /// <param name="position">The position.</param>
    /// <returns>The result in the account's asset.</returns>
    internal static double NetOf(Position position) => position.GrossProfit + position.Commissions + position.Swap;

    /// <summary>Gives what mandates have won or lost beyond the balance Python knows: the result of each open position, and of each trade it has not been told of yet.</summary>
    /// <returns>The mandate and the amount of each.</returns>
    private List<(Mandate Mandate, double Result)> Results()
    {
        var results = _untold_.Values.ToList();
        if (_positions_.Count > 0)
        {
            var positions = FindPositions().ToDictionary(position => position.Id);
            results.AddRange(positions.Values.Select(position => (MandateOf(position.SymbolName, position.Comment), NetOf(position))));
            // The platform may raise the event of a close only after the handler that ordered it: until then the trade is found by the volume that is gone
            foreach (var (id, known) in _positions_)
            {
                var gone = known.LastVolume - (positions.TryGetValue(id, out var position) ? position.VolumeInUnits : 0.0);
                if (gone <= double.Epsilon) continue;
                foreach (var trade in FindTrades().Where(trade => trade.PositionId == id).OrderByDescending(trade => trade.ClosingTime))
                {
                    if (gone <= double.Epsilon) break;
                    results.Add((MandateOf(trade.SymbolName, trade.Comment), trade.NetProfit));
                    gone -= trade.VolumeInUnits;
                }
            }
        }
        return results.Where(each => each.Mandate != null).ToList();
    }

    /// <summary>Ends a batch of records with the platform's time and, for each mandate that holds a position or closed one Python has not been told of, their result and its product's quote.</summary>
    private void Complete()
    {
        var held = new List<(byte Index, double Result, xTick Tick)>();
        foreach (var group in Results().GroupBy(each => each.Mandate)) held.Add((group.Key.Index, group.Sum(each => each.Result), CurrentTick(group.Key.Product)));
        _system_.SendUpdateComplete(_robot_.Server.Time, held);
    }

    /// <summary>Sends a batch of records followed by complete and processes the actions Python answers with.</summary>
    /// <param name="records">The records.</param>
    private void Transact(List<byte[]> records)
    {
        foreach (var record in records)
        {
            _system_.SendRecord(record);
            _untold_.Remove(record);
        }
        Complete();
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
            while (_deferred_.Count > 0 || _again_)
            {
                if (_deferred_.Count > 0)
                {
                    Transact(_deferred_.Dequeue());
                    continue;
                }
                _again_ = false;
                Transact(new List<byte[]>());
            }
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
            _log_.Debug($"Exchange Operation: Deferred ({(UpdateID)records[0][0]} · {(records[0][1] < _mandates_.Count ? _mandates_[records[0][1]].Name : "Portfolio")}) · During Another Exchange");
            return;
        }
        Exchange(() => Transact(records));
    }

    /// <summary>Sends what one instant of a product tells, each mandate its own and in the order of a backtest: first those that only read the product, then those that trade it, each with its bars, its tick and its price targets. The portfolio's bars go with the first of them.</summary>
    /// <param name="product">The product.</param>
    /// <param name="tick">The tick, or null when a bar event is told at once.</param>
    private void Publish(Product product, xTick tick)
    {
        var bars = new List<(Mandate Mandate, byte[] Record)>(product.Waiting);
        product.Waiting.Clear();
        if (tick != null)
            foreach (var feed in product.Feeds)
                if (feed.Bars == null)
                    foreach (var (mandate, index) in feed.Listeners)
                        if (mandate.Hears(Stream.BarClosed) || mandate.Hears(Stream.BarOpened)) bars.Add((mandate, _system_.BuildUpdateTickBar(mandate.Index, index, tick)));
        var shared = bars.Where(each => each.Mandate == _portfolio_).Select(each => each.Record).ToList();
        foreach (var mandate in product.Mandates)
        {
            if (bars.Count > 0)
            {
                var records = bars.Where(each => each.Mandate == mandate).Select(each => each.Record).ToList();
                var closes = records.Where(record => record[0] == (byte)UpdateID.BarClosed).ToList();
                var opens = records.Where(record => record[0] != (byte)UpdateID.BarClosed).ToList();
                // With one market what the closes order is carried out before the open is told; several share one batch, closes first
                if (mandate.Markets.Distinct().Count() > 1) Send(shared, closes.Concat(opens).ToList());
                else
                {
                    Send(shared, closes);
                    Send(shared, opens);
                }
            }
            if (tick == null || mandate.Product != product) continue;
            CheckLosses(shared, mandate);
            if (mandate.Hears(Stream.Tick)) Send(shared, UpdateID.Tick, mandate, tick);
            if (mandate.AskAboveTarget != null && tick.Ask >= mandate.AskAboveTarget) Send(shared, UpdateID.AskAboveTarget, mandate, tick);
            if (mandate.AskBelowTarget != null && tick.Ask <= mandate.AskBelowTarget) Send(shared, UpdateID.AskBelowTarget, mandate, tick);
            if (mandate.BidAboveTarget != null && tick.Bid >= mandate.BidAboveTarget) Send(shared, UpdateID.BidAboveTarget, mandate, tick);
            if (mandate.BidBelowTarget != null && tick.Bid <= mandate.BidBelowTarget) Send(shared, UpdateID.BidBelowTarget, mandate, tick);
        }
        if (shared.Count > 0) EmitBatch(shared);
    }

    /// <summary>Tells Python, at a tick of a mandate that holds something, that the open result has fallen to where a loss limit acts, or that the limit's day has ended: the run's first, then the mandate's own.</summary>
    /// <param name="shared">The portfolio's records that still wait for a batch, which are taken.</param>
    /// <param name="mandate">The mandate.</param>
    private void CheckLosses(List<byte[]> shared, Mandate mandate)
    {
        foreach (var target in new[] { _loss_, mandate.Loss })
        {
            if (double.IsNegativeInfinity(target.Result) && target.Until == null) continue;
            // Looked up for each target, since the answer to the run's may have closed what the mandate held
            var results = Results();
            if (results.All(each => each.Mandate != mandate) && !_robot_.PendingOrders.Any(order => IsOrderFromRobot(order) && MandateOf(order.SymbolName, order.Comment) == mandate)) return;
            var result = results.Where(each => target == _loss_ || each.Mandate == mandate).Sum(each => each.Result);
            if (result > target.Result && !(_robot_.Server.Time >= target.Until)) continue;
            Send(shared, new List<byte[]> { _system_.BuildUpdateLoss(mandate.Index) });
        }
    }

    /// <summary>Sends the records of a mandate, with those of the portfolio that still wait for a batch.</summary>
    /// <param name="shared">The portfolio's records, which are taken.</param>
    /// <param name="records">The mandate's records; nothing is sent without one.</param>
    private void Send(List<byte[]> shared, List<byte[]> records)
    {
        if (records.Count == 0) return;
        records.InsertRange(0, shared);
        shared.Clear();
        EmitBatch(records);
    }

    /// <summary>Sends a tick update of a mandate.</summary>
    /// <param name="shared">The portfolio's records that still wait for a batch, which are taken.</param>
    /// <param name="update_id">The kind of tick update.</param>
    /// <param name="mandate">The mandate.</param>
    /// <param name="tick">The tick.</param>
    private void Send(List<byte[]> shared, UpdateID update_id, Mandate mandate, xTick tick)
    {
        _ticks_sent_++;
        Send(shared, new List<byte[]> { _system_.BuildUpdateTick(update_id, mandate.Index, tick) });
    }

    /// <summary>Maps a timeframe name such as M5, H1, D1, W1 or MN1 to the platform's timeframe.</summary>
    /// <param name="name">The timeframe name.</param>
    /// <returns>The timeframe, or null for T1, which is every tick.</returns>
    /// <exception cref="ArgumentException">The name is not a known timeframe.</exception>
    private static TimeFrame ParseTimeFrame(string name)
    {
        if (name == "T1") return null;
        string field;
        if (name.StartsWith("MN")) field = "Monthly";
        else
        {
            var value = int.Parse(name.Substring(1));
            field = name.Substring(0, 1) switch
            {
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

    /// <summary>Reads the current prices and conversion rates of a product at the server time.</summary>
    /// <param name="product">The product.</param>
    /// <returns>The tick.</returns>
    private xTick CurrentTick(Product product)
    {
        var ask = product.Symbol.Ask;
        var bid = product.Symbol.Bid;
        return new xTick
        {
            Timestamp = _robot_.Server.Time,
            Ask = ask,
            Bid = bid,
            AskBaseConversion = product.AskBaseConversion(),
            BidBaseConversion = product.BidBaseConversion(),
            AskQuoteConversion = product.AskQuoteConversion(),
            BidQuoteConversion = product.BidQuoteConversion(),
            Volume = (ask != product.LastAsk ? 1.0 : 0.0) + (bid != product.LastBid ? 1.0 : 0.0)
        };
    }

    /// <summary>Finds the mandate a position or an order belongs to: the one its comment names, else the first that trades its symbol.</summary>
    /// <param name="symbol_name">The symbol name, or null.</param>
    /// <param name="comment">The comment, or null.</param>
    /// <returns>The mandate, or null when the run has none.</returns>
    private Mandate MandateOf(string symbol_name, string comment)
    {
        var fields = (comment ?? "").Split('|');
        return _mandates_.FirstOrDefault(mandate => mandate.Product.Symbol.Name == symbol_name && (fields.Length < 3 || mandate.Name == fields[2]));
    }

    /// <summary>Writes the comment of an order or position, from which a restart recognizes it.</summary>
    /// <param name="mandate">The mandate.</param>
    /// <param name="type">The position type, or null for an order, whose position is a normal one.</param>
    /// <param name="reference">The reference, or null.</param>
    /// <returns>The type and the reference and, when it is not the symbol's, the mandate's name.</returns>
    private static string Comment(Mandate mandate, string type, string reference)
    {
        if (mandate.Name != mandate.Product.Symbol.Name) return $"{type ?? nameof(PositionTypeID.Normal)}|{reference}|{mandate.Name}";
        return type == null ? reference : reference == null ? type : $"{type}|{reference}";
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
        var mandate = MandateOf(args.PendingOrder.SymbolName, args.PendingOrder.Comment);
        if (mandate == null) return;
        var order_data = new LastOrderData { LastVolume = args.PendingOrder.VolumeInUnits, LastTargetPrice = args.PendingOrder.TargetPrice, LastRange = args.PendingOrder.StopLimitRangePips, LastExpiry = args.PendingOrder.ExpirationTime, LastStopLoss = args.PendingOrder.StopLoss, LastTakeProfit = args.PendingOrder.TakeProfit };
        _orders_.Add(args.PendingOrder.Id, order_data);
        if (!mandate.Hears(Stream.Order)) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "Opened"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
    }

    /// <summary>Relays the first changed attribute of a pending order, in the order volume, target price, range, expiry, stop loss and take profit.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderModified(PendingOrderModifiedEventArgs args)
    {
        // One modification event can change several attributes; only one update is sent for volume, price, range or expiry, while stop loss and take profit are checked after it.
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.PendingOrder.SymbolName, args.PendingOrder.Comment);
        if (mandate == null) return;
        var order_data = _orders_[args.PendingOrder.Id];
        if (Math.Abs(args.PendingOrder.VolumeInUnits - order_data.LastVolume) > double.Epsilon)
        {
            order_data.LastVolume = args.PendingOrder.VolumeInUnits;
            if (!mandate.Hears(Stream.Order)) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedVolume"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
            return;
        }
        if (Math.Abs(args.PendingOrder.TargetPrice - order_data.LastTargetPrice) > double.Epsilon)
        {
            order_data.LastTargetPrice = args.PendingOrder.TargetPrice;
            if (!mandate.Hears(Stream.Order)) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedTargetPrice"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
            return;
        }
        if (Math.Abs((args.PendingOrder.StopLimitRangePips ?? 0.0) - (order_data.LastRange ?? 0.0)) > 1e-9)
        {
            order_data.LastRange = args.PendingOrder.StopLimitRangePips;
            if (!mandate.Hears(Stream.Order)) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedLimitPrice"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
            return;
        }
        if (args.PendingOrder.ExpirationTime != order_data.LastExpiry)
        {
            order_data.LastExpiry = args.PendingOrder.ExpirationTime;
            if (!mandate.Hears(Stream.Order)) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedExpiry"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
            return;
        }
        if (Moved(mandate.Product.Symbol, order_data.LastStopLoss, args.PendingOrder.StopLoss))
        {
            order_data.LastStopLoss = args.PendingOrder.StopLoss;
            if (mandate.Hears(Stream.Order))
            {
                _orders_sent_++;
                Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedStopLoss"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
            }
        }
        if (Moved(mandate.Product.Symbol, order_data.LastTakeProfit, args.PendingOrder.TakeProfit))
        {
            order_data.LastTakeProfit = args.PendingOrder.TakeProfit;
            if (!mandate.Hears(Stream.Order)) return;
            _orders_sent_++;
            Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "ModifiedTakeProfit"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
        }
    }

    /// <summary>Relays the cancellation or expiration of a pending order to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderCancelled(PendingOrderCancelledEventArgs args)
    {
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.PendingOrder.SymbolName, args.PendingOrder.Comment);
        if (mandate == null) return;
        _orders_.Remove(args.PendingOrder.Id);
        if (!mandate.Hears(Stream.Order)) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, args.Reason == PendingOrderCancellationReason.Expired ? "Expired" : "Closed"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
    }

    /// <summary>Relays the fill of a pending order to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnOrderFilled(PendingOrderFilledEventArgs args)
    {
        if (!IsOrderFromRobot(args.PendingOrder)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.PendingOrder.SymbolName, args.PendingOrder.Comment);
        if (mandate == null) return;
        _orders_.Remove(args.PendingOrder.Id);
        if (!mandate.Hears(Stream.Order)) return;
        _orders_sent_++;
        Emit(_system_.BuildUpdateOrder(ResolveOrderUpdateID(args.PendingOrder, "Filled"), mandate.Index, mandate.Markets[0].Bar, args.PendingOrder));
    }

    /// <summary>Converts the distance between a limit and a stop price into the stop-limit range in pips.</summary>
    /// <param name="symbol">The symbol.</param>
    /// <param name="limit_price">The limit price.</param>
    /// <param name="stop_price">The stop price.</param>
    /// <returns>The range in pips.</returns>
    private static double RangePips(Symbol symbol, double limit_price, double stop_price)
    {
        return Math.Round(Math.Abs(limit_price - stop_price) / symbol.TickSize) / Math.Round(symbol.PipSize / symbol.TickSize);
    }

    /// <summary>Whether a protection price changed by more than half a tick, or was set or cleared.</summary>
    /// <param name="symbol">The symbol.</param>
    /// <param name="last">The last reported price.</param>
    /// <param name="current">The current price.</param>
    /// <returns>True when it moved.</returns>
    private static bool Moved(Symbol symbol, double? last, double? current)
    {
        if (last == null || current == null) return last != current;
        return Math.Abs((double)current - (double)last) > symbol.TickSize / 2;
    }

    /// <summary>Relays a new position of this run to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionOpened(PositionOpenedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.Position.SymbolName, args.Position.Comment);
        if (mandate == null) return;
        var position_data = new LastPositionData { LastVolume = args.Position.VolumeInUnits, LastStopLoss = args.Position.StopLoss, LastTakeProfit = args.Position.TakeProfit };
        _positions_.Add(args.Position.Id, position_data);
        if (!mandate.Hears(Stream.Position)) return;
        UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.OpenedBuyPosition : UpdateID.OpenedSellPosition;
        _positions_sent_++;
        Emit(_system_.BuildUpdatePosition(update_id, mandate.Index, mandate.Markets[0].Bar, args.Position, _robot_.Account.Margin));
    }

    /// <summary>Relays a position change to Python: a volume increase, a volume decrease with its trade, or a moved stop loss or take profit.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionModified(PositionModifiedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.Position.SymbolName, args.Position.Comment);
        if (mandate == null) return;
        var position_data = _positions_[args.Position.Id];
        if (Math.Abs(args.Position.VolumeInUnits - position_data.LastVolume) > double.Epsilon)
        {
            bool increased = args.Position.VolumeInUnits > position_data.LastVolume;
            position_data.LastVolume = args.Position.VolumeInUnits;
            position_data.LastStopLoss = args.Position.StopLoss;
            position_data.LastTakeProfit = args.Position.TakeProfit;
            if (increased)
            {
                if (!mandate.Hears(Stream.Position)) return;
                UpdateID increase_id = args.Position.TradeType == TradeType.Buy ? UpdateID.IncreasedBuyPositionVolume : UpdateID.IncreasedSellPositionVolume;
                _positions_sent_++;
                Emit(_system_.BuildUpdatePosition(increase_id, mandate.Index, mandate.Markets[0].Bar, args.Position, _robot_.Account.Margin));
                return;
            }
            if (!mandate.Hears(Stream.Trade)) return;
            EmitTrade(args.Position.TradeType == TradeType.Buy ? UpdateID.DecreasedBuyPositionVolume : UpdateID.DecreasedSellPositionVolume, mandate, args.Position);
            return;
        }
        if (Moved(mandate.Product.Symbol, position_data.LastStopLoss, args.Position.StopLoss))
        {
            position_data.LastStopLoss = args.Position.StopLoss;
            if (mandate.Hears(Stream.Position))
            {
                UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.ModifiedBuyPositionStopLoss : UpdateID.ModifiedSellPositionStopLoss;
                _positions_sent_++;
                Emit(_system_.BuildUpdatePosition(update_id, mandate.Index, mandate.Markets[0].Bar, args.Position, _robot_.Account.Margin));
            }
        }
        if (Moved(mandate.Product.Symbol, position_data.LastTakeProfit, args.Position.TakeProfit))
        {
            position_data.LastTakeProfit = args.Position.TakeProfit;
            if (!mandate.Hears(Stream.Position)) return;
            UpdateID update_id = args.Position.TradeType == TradeType.Buy ? UpdateID.ModifiedBuyPositionTakeProfit : UpdateID.ModifiedSellPositionTakeProfit;
            _positions_sent_++;
            Emit(_system_.BuildUpdatePosition(update_id, mandate.Index, mandate.Markets[0].Bar, args.Position, _robot_.Account.Margin));
        }
    }

    /// <summary>Relays the close of a position, with its trade, to Python.</summary>
    /// <param name="args">The event arguments.</param>
    private void OnPositionClosed(PositionClosedEventArgs args)
    {
        if (!IsPositionFromRobot(args.Position)) return;
        if (!_active_) return;
        var mandate = MandateOf(args.Position.SymbolName, args.Position.Comment);
        if (mandate == null) return;
        _positions_.Remove(args.Position.Id);
        if (!mandate.Hears(Stream.Trade)) return;
        EmitTrade(ResolvePositionCloseUpdateID(args.Position, args.Reason), mandate, args.Position);
    }

    /// <summary>Relays a position that closed, whole or in part, with its trade. Its result counts as open until the record is sent, since it is in the platform's balance and not yet in Python's.</summary>
    /// <param name="update_id">The update.</param>
    /// <param name="mandate">The mandate.</param>
    /// <param name="position">The position.</param>
    private void EmitTrade(UpdateID update_id, Mandate mandate, Position position)
    {
        var trade = FindTrade(position.Id);
        var record = _system_.BuildUpdatePositionTrade(update_id, mandate.Index, mandate.Markets[0].Bar, position, trade, _robot_.Account.Margin);
        if (trade != null) _untold_[record] = (mandate, trade.NetProfit);
        _trades_sent_++;
        Emit(record);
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

    /// <summary>Extends the bars of a product with its tick, then sends what the instant tells and the margin calls.</summary>
    /// <param name="product">The product.</param>
    private void OnTick(Product product)
    {
        // Bars are extended even before activation so that the first bar sent is complete.
        var tick = CurrentTick(product);
        product.LastAsk = tick.Ask;
        product.LastBid = tick.Bid;
        product.LastTime = tick.Timestamp;
        foreach (var feed in product.Feeds)
        {
            if (feed.Bars == null) feed.Bar.Open(tick.Timestamp, tick);
            else Extend(feed.Bar, tick);
        }
        if (!_active_) return;
        Publish(product, tick);
        if (_armed_.Count > 0) CallMargin(product);
    }

    /// <summary>Raises a margin call for every armed threshold the margin level has fallen to, each one once.</summary>
    /// <param name="product">The product that was ticking.</param>
    private void CallMargin(Product product)
    {
        var level = _robot_.Account.MarginLevel;
        if (level == null) return;
        foreach (var threshold in _armed_.Where(threshold => level.Value <= threshold).ToList())
        {
            _armed_.Remove(threshold);
            _log_.Warning($"Margin Call Operation: Triggered · Level {level.Value:F2}% · Threshold {threshold}%");
            Emit(_system_.BuildUpdateMarginCall(_mandates_.FirstOrDefault(mandate => mandate.Product == product)?.Index ?? 0, level.Value, threshold));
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

    /// <summary>Starts a new bar and tells its open, with the closes of its instant while they wait for the tick.</summary>
    /// <param name="product">The product.</param>
    /// <param name="feed">The feed.</param>
    private void OnBarOpened(Product product, Feed feed)
    {
        feed.Bar.Open(feed.Bars.LastBar.OpenTime, CurrentTick(product));
        if (!_active_) return;
        var alone = product.Waiting.Count == 0;
        foreach (var (mandate, index) in feed.Listeners.Where(each => each.Mandate != _portfolio_ && each.Mandate.Hears(Stream.BarOpened)))
        {
            _bars_sent_++;
            product.Waiting.Add((mandate, _system_.BuildUpdateBar(UpdateID.BarOpened, mandate.Index, index, feed.Bar)));
        }
        if (alone) Publish(product, null);
    }

    /// <summary>Finishes a bar and tells its close, at once or with the tick; the chart's second one starts Python when it is not yet running.</summary>
    /// <param name="product">The product.</param>
    /// <param name="feed">The feed.</param>
    private void OnBarClosed(Product product, Feed feed)
    {
        var last_bar = feed.Bars.LastBar;
        feed.Bar.Volume = last_bar.TickVolume;
        feed.Bar.Timestamp = last_bar.OpenTime;
        if (!_active_ && feed == _chart_)
        {
            // Of the chart's first bar only its end was seen, so the run starts at the second
            _active_ = _primed_;
            _primed_ = true;
            if (_active_) Activate();
        }
        if (_active_)
        {
            RearmMargin();
            foreach (var (mandate, index) in feed.Listeners.Where(each => each.Mandate.Hears(Stream.BarClosed)))
            {
                _ticks_sent_ += 9;
                _bars_sent_++;
                product.Waiting.Add((mandate, _system_.BuildUpdateBar(UpdateID.BarClosed, mandate.Index, index, feed.Bar)));
            }
            if (!product.Together) Publish(product, null);
        }
        feed.Bar.GapTick = feed.Bar.CloseTick;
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
                foreach (var product in _products_.Values) Publish(product, null);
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
    /// <param name="mandate">The mandate of the action.</param>
    /// <param name="action_id">The action.</param>
    /// <param name="result">The result of the trade operation, or null.</param>
    private void Deny(Mandate mandate, ActionID action_id, TradeResult result)
    {
        if (result != null && !result.IsSuccessful) Deny(mandate, action_id, result.Error.ToString());
    }

    /// <summary>Queues a denial record for Python.</summary>
    /// <param name="mandate">The mandate of the action.</param>
    /// <param name="action_id">The action.</param>
    /// <param name="reason">The reason.</param>
    private void Deny(Mandate mandate, ActionID action_id, string reason)
    {
        _log_.Warning($"Execution Operation: Denied · {action_id} · {mandate.Name} · {reason}");
        _denied_.Add(_system_.BuildUpdateDenied(mandate.Index, action_id, reason));
    }

    /// <summary>Whether an action raises what the mandate holds at this moment: it opens, or sets a volume above the one held.</summary>
    /// <param name="mandate">The mandate.</param>
    /// <param name="action_id">The action.</param>
    /// <param name="data">The record.</param>
    /// <returns>True when it raises exposure.</returns>
    private bool Raises(Mandate mandate, ActionID action_id, byte[] data)
    {
        switch (action_id)
        {
            case ActionID.OpenBuyPosition:
            case ActionID.OpenSellPosition:
                if (_system_mode_ != SystemMode.Live || _robot_.Account.AccountType != AccountType.Netted) return true;
                // Against the position a netted account holds, only what goes beyond it is new
                int offset = 2;
                ReadString(data, ref offset);
                var side = action_id == ActionID.OpenBuyPosition ? TradeType.Buy : TradeType.Sell;
                return FindPositions().Where(position => position.SymbolName == mandate.Product.Symbol.Name && position.TradeType != side).Sum(position => position.VolumeInUnits) < ReadDouble(data, offset);
            case ActionID.OpenBuyStopOrder:
            case ActionID.OpenSellStopOrder:
            case ActionID.OpenBuyLimitOrder:
            case ActionID.OpenSellLimitOrder:
            case ActionID.OpenBuyStopLimitOrder:
            case ActionID.OpenSellStopLimitOrder:
                return true;
            case ActionID.IncreaseBuyPositionVolume:
            case ActionID.IncreaseSellPositionVolume:
            case ActionID.ModifyBuyPositionVolume:
            case ActionID.ModifySellPositionVolume:
                return ReadDouble(data, 6) > (FindPosition(ReadInt32(data, 2))?.VolumeInUnits ?? double.MaxValue);
            case ActionID.ModifyBuyStopOrderVolume:
            case ActionID.ModifySellStopOrderVolume:
            case ActionID.ModifyBuyLimitOrderVolume:
            case ActionID.ModifySellLimitOrderVolume:
            case ActionID.ModifyBuyStopLimitOrderVolume:
            case ActionID.ModifySellStopLimitOrderVolume:
                return ReadDouble(data, 6) > (FindOrder(ReadInt32(data, 2))?.VolumeInUnits ?? double.MaxValue);
            default: return false;
        }
    }

    /// <summary>Checks the quote an order is about to leave on, which may have changed since Python decided it.</summary>
    /// <param name="product">The product.</param>
    /// <returns>The reason it may not leave, as Python words it, or null.</returns>
    private string Worsened(Product product)
    {
        var symbol = product.Symbol;
        // A bar event comes before the tick that raised it, whose price is already here
        var fresh = !double.IsNaN(product.LastAsk) && (symbol.Ask != product.LastAsk || symbol.Bid != product.LastBid);
        var age = fresh ? 0.0 : (_robot_.Server.Time - product.LastTime).TotalSeconds;
        if (age > _oldest_) return FormattableString.Invariant($"Quote Age {age:F0}s above {_oldest_}s");
        var spread = (symbol.Ask - symbol.Bid) / symbol.PipSize;
        return spread > _widest_ + 1e-6 ? FormattableString.Invariant($"Spread {spread:G3} above {_widest_}") : null;
    }

    /// <summary>Reads the optional string at the end of an action, which is the reference.</summary>
    /// <param name="data">The record.</param>
    /// <param name="offset">The position where the string would start.</param>
    /// <returns>The string, or null when the record ends first or the string is empty.</returns>
    private static string Trailer(byte[] data, int offset) => offset < data.Length ? ReadString(data, ref offset) : null;

    /// <summary>Opens a market position carrying the run's label.</summary>
    /// <param name="mandate">The mandate.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="pos_type">The position type name, kept in the comment.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="sl_pips">The stop loss in pips, or null.</param>
    /// <param name="tp_pips">The take profit in pips, or null.</param>
    /// <param name="trailing">Whether the stop loss trails.</param>
    /// <param name="reference">An optional reference appended to the comment after the type.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenPosition(Mandate mandate, TradeType trade_type, string pos_type, double volume, double? sl_pips, double? tp_pips, bool trailing, string reference)
    {
        return _robot_.ExecuteMarketOrder(trade_type, mandate.Product.Symbol.Name, volume, _label_, sl_pips, tp_pips, Comment(mandate, pos_type, reference), trailing, StopTriggerMethod.Trade);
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
    /// <param name="mandate">The mandate.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="target_price">The stop price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenStopOrder(Mandate mandate, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceStopOrder(trade_type, mandate.Product.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: Comment(mandate, null, reference));
    }

    /// <summary>Places a limit order carrying the run's label.</summary>
    /// <param name="mandate">The mandate.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="target_price">The limit price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenLimitOrder(Mandate mandate, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceLimitOrder(trade_type, mandate.Product.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: Comment(mandate, null, reference));
    }

    /// <summary>Places a stop-limit order carrying the run's label, converting the limit price into the platform's range in pips.</summary>
    /// <param name="mandate">The mandate.</param>
    /// <param name="trade_type">The side.</param>
    /// <param name="volume">The volume in units.</param>
    /// <param name="stop_price">The stop price.</param>
    /// <param name="limit_price">The limit price.</param>
    /// <param name="sl_price">The stop loss price, or null.</param>
    /// <param name="tp_price">The take profit price, or null.</param>
    /// <param name="expiry">The expiration time, or null.</param>
    /// <param name="reference">An optional reference, kept in the comment.</param>
    /// <returns>The trade result.</returns>
    private TradeResult ProcessActionOpenStopLimitOrder(Mandate mandate, TradeType trade_type, double volume, double stop_price, double limit_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        double range_pips = RangePips(mandate.Product.Symbol, limit_price, stop_price);
        return _robot_.PlaceStopLimitOrder(trade_type, mandate.Product.Symbol.Name, volume, stop_price, range_pips, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: Comment(mandate, null, reference));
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
    /// <param name="mandate">The mandate.</param>
    /// <param name="order_id">The order identifier.</param>
    /// <param name="limit_price">The new limit price.</param>
    /// <returns>The trade result, or null when the order is not found.</returns>
    private TradeResult ProcessActionModifyOrderLimitPrice(Mandate mandate, int order_id, double limit_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Limit Price Operation: Failed · Order Not Found"); return null; }
        double range_pips = RangePips(mandate.Product.Symbol, limit_price, order.TargetPrice);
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
    /// <exception cref="ArgumentOutOfRangeException">An action names a mandate that does not exist or an action identifier that is not valid.</exception>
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
            // The run's own actions name mandate 0, which exists once the first of them has laid out the run
            if (data[1] >= Math.Max(_mandates_.Count, 1))
            {
                _log_.Exception($"Receive Operation: Failed · Mandate {data[1]} Beyond {_mandates_.Count}");
                throw new ArgumentOutOfRangeException();
            }
            var mandate = _mandates_.Count > 0 ? _mandates_[data[1]] : null;
            if (action_id != ActionID.Complete) _actions_received_++;
            if ((_widest_ != null || _oldest_ != null) && Raises(mandate, action_id, data) && Worsened(mandate.Product) is string reason)
            {
                Deny(mandate, action_id, reason);
                continue;
            }
            switch (action_id)
            {
                case ActionID.Complete: _again_ = data.Length > 2 && data[2] != 0; break;
                case ActionID.Shutdown: if (!_stopping_) _robot_.Stop(); break;
                // The execution action means Python has warmed up; trading is enabled once its batch completes.
                case ActionID.Execution: go_live = true; break;
                case ActionID.Subscribe: mandate.Streams |= (Stream)data[2]; break;
                case ActionID.Unsubscribe: mandate.Streams &= ~(Stream)data[2]; break;
                // The init action carries Python's process id, the run's label and its mandates.
                case ActionID.Init:
                    int python_pid = ReadInt32(data, 2);
                    _handshaken_ = true;
                    int label_offset = 6;
                    _label_ = ReadString(data, ref label_offset) ?? _channel_;
                    if (!Configure(ReadString(data, ref label_offset)))
                    {
                        _handshaken_ = false;
                        return;
                    }
                    _widest_ = NullIfNan(ReadDouble(data, label_offset));
                    _oldest_ = NullIfNan(ReadDouble(data, label_offset + 8));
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
                    Deny(mandate, action_id, ProcessActionOpenPosition(mandate, action_id == ActionID.OpenBuyPosition ? TradeType.Buy : TradeType.Sell, posType, vol, sl, tp, trailing, Trailer(data, offset + 25)));
                    break;
                case ActionID.IncreaseBuyPositionVolume:
                case ActionID.IncreaseSellPositionVolume:
                    Deny(mandate, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), 1));
                    break;
                case ActionID.DecreaseBuyPositionVolume:
                case ActionID.DecreaseSellPositionVolume:
                    Deny(mandate, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), -1));
                    break;
                case ActionID.ModifyBuyPositionVolume:
                case ActionID.ModifySellPositionVolume:
                    Deny(mandate, action_id, ProcessActionModifyVolume(ReadInt32(data, 2), ReadDouble(data, 6), 0));
                    break;
                case ActionID.ModifyBuyPositionStopLoss:
                case ActionID.ModifySellPositionStopLoss:
                    Deny(mandate, action_id, ProcessActionModifyStopLoss(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.ModifyBuyPositionTakeProfit:
                case ActionID.ModifySellPositionTakeProfit:
                    Deny(mandate, action_id, ProcessActionModifyTakeProfit(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.CloseBuyPosition:
                case ActionID.CloseSellPosition:
                    Deny(mandate, action_id, ProcessActionClosePosition(ReadInt32(data, 2)));
                    break;
                case ActionID.OpenBuyStopOrder:
                case ActionID.OpenSellStopOrder:
                    Deny(mandate, action_id, ProcessActionOpenStopOrder(mandate, action_id == ActionID.OpenBuyStopOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), NullIfNan(ReadDouble(data, 18)), NullIfNan(ReadDouble(data, 26)), ReadExpiry(data, 34), Trailer(data, 42)));
                    break;
                case ActionID.OpenBuyLimitOrder:
                case ActionID.OpenSellLimitOrder:
                    Deny(mandate, action_id, ProcessActionOpenLimitOrder(mandate, action_id == ActionID.OpenBuyLimitOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), NullIfNan(ReadDouble(data, 18)), NullIfNan(ReadDouble(data, 26)), ReadExpiry(data, 34), Trailer(data, 42)));
                    break;
                case ActionID.OpenBuyStopLimitOrder:
                case ActionID.OpenSellStopLimitOrder:
                    Deny(mandate, action_id, ProcessActionOpenStopLimitOrder(mandate, action_id == ActionID.OpenBuyStopLimitOrder ? TradeType.Buy : TradeType.Sell, ReadDouble(data, 2), ReadDouble(data, 10), ReadDouble(data, 18), NullIfNan(ReadDouble(data, 26)), NullIfNan(ReadDouble(data, 34)), ReadExpiry(data, 42), Trailer(data, 50)));
                    break;
                case ActionID.ModifyBuyStopOrderVolume:
                case ActionID.ModifySellStopOrderVolume:
                case ActionID.ModifyBuyLimitOrderVolume:
                case ActionID.ModifySellLimitOrderVolume:
                case ActionID.ModifyBuyStopLimitOrderVolume:
                case ActionID.ModifySellStopLimitOrderVolume:
                    Deny(mandate, action_id, ProcessActionModifyOrderVolume(ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderStopPrice:
                case ActionID.ModifySellStopOrderStopPrice:
                case ActionID.ModifyBuyLimitOrderLimitPrice:
                case ActionID.ModifySellLimitOrderLimitPrice:
                case ActionID.ModifyBuyStopLimitOrderStopPrice:
                case ActionID.ModifySellStopLimitOrderStopPrice:
                    Deny(mandate, action_id, ProcessActionModifyOrderPrice(ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopLimitOrderLimitPrice:
                case ActionID.ModifySellStopLimitOrderLimitPrice:
                    Deny(mandate, action_id, ProcessActionModifyOrderLimitPrice(mandate, ReadInt32(data, 2), ReadDouble(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderExpiry:
                case ActionID.ModifySellStopOrderExpiry:
                case ActionID.ModifyBuyLimitOrderExpiry:
                case ActionID.ModifySellLimitOrderExpiry:
                case ActionID.ModifyBuyStopLimitOrderExpiry:
                case ActionID.ModifySellStopLimitOrderExpiry:
                    Deny(mandate, action_id, ProcessActionModifyOrderExpiry(ReadInt32(data, 2), ReadExpiry(data, 6)));
                    break;
                case ActionID.ModifyBuyStopOrderStopLoss:
                case ActionID.ModifySellStopOrderStopLoss:
                case ActionID.ModifyBuyLimitOrderStopLoss:
                case ActionID.ModifySellLimitOrderStopLoss:
                case ActionID.ModifyBuyStopLimitOrderStopLoss:
                case ActionID.ModifySellStopLimitOrderStopLoss:
                    Deny(mandate, action_id, ProcessActionModifyOrderStopLoss(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.ModifyBuyStopOrderTakeProfit:
                case ActionID.ModifySellStopOrderTakeProfit:
                case ActionID.ModifyBuyLimitOrderTakeProfit:
                case ActionID.ModifySellLimitOrderTakeProfit:
                case ActionID.ModifyBuyStopLimitOrderTakeProfit:
                case ActionID.ModifySellStopLimitOrderTakeProfit:
                    Deny(mandate, action_id, ProcessActionModifyOrderTakeProfit(ReadInt32(data, 2), NullIfNan(ReadDouble(data, 6))));
                    break;
                case ActionID.CloseBuyStopOrder:
                case ActionID.CloseSellStopOrder:
                case ActionID.CloseBuyLimitOrder:
                case ActionID.CloseSellLimitOrder:
                case ActionID.CloseBuyStopLimitOrder:
                case ActionID.CloseSellStopLimitOrder:
                    Deny(mandate, action_id, ProcessActionCloseOrder(ReadInt32(data, 2)));
                    break;
                case ActionID.AskAboveTarget: mandate.AskAboveTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.AskBelowTarget: mandate.AskBelowTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.BidAboveTarget: mandate.BidAboveTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.BidBelowTarget: mandate.BidBelowTarget = NullIfNan(ReadDouble(data, 2)); break;
                case ActionID.EquityBelowTarget:
                    var target = data[2] != 0 ? mandate.Loss : _loss_;
                    target.Result = ReadDouble(data, 3);
                    target.Until = ReadExpiry(data, 11);
                    break;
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
            Complete();
            _log_.Info("Execution Operation: Trading Enabled · Python Warmed Up");
            ReceiveAndProcessActions();
        }
    }
}