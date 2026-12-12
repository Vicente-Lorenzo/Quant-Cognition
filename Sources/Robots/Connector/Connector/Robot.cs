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

public class RobotAPI : IDisposable
{
    private class LastPositionData
    {
        public double LastVolume { get; set; }
        public double? LastStopLoss { get; set; }
        public double? LastTakeProfit { get; set; }
    }

    private class LastOrderData
    {
        public double LastVolume { get; set; }
        public double LastTargetPrice { get; set; }
        public double? LastRange { get; set; }
        public DateTime? LastExpiry { get; set; }
        public double? LastStopLoss { get; set; }
        public double? LastTakeProfit { get; set; }
    }

    public class xTick
    {
        public DateTime Timestamp { get; init; }
        public double Ask { get; init; }
        public double Bid { get; init; }
        public double AskBaseConversion { get; init; }
        public double BidBaseConversion { get; init; }
        public double AskQuoteConversion { get; init; }
        public double BidQuoteConversion { get; init; }
        public double Volume { get; init; }
    }

    public class xBar
    {
        public DateTime Timestamp { get; set; }
        public xTick GapTick { get; set; }
        public xTick OpenTick { get; set; }
        public xTick HighAskTick { get; set; }
        public xTick HighBidTick { get; set; }
        public xTick HighMidTick { get; set; }
        public xTick LowAskTick { get; set; }
        public xTick LowBidTick { get; set; }
        public xTick LowMidTick { get; set; }
        public xTick CloseTick { get; set; }
        public double Volume { get; set; }

        public void Open(DateTime timestamp, xTick tick)
        {
            Timestamp = timestamp;
            OpenTick = HighAskTick = HighBidTick = HighMidTick = LowAskTick = LowBidTick = LowMidTick = CloseTick = tick;
            Volume = 0.0;
        }
    }

    private class Feed
    {
        public byte Index { get; init; }
        public Bars Bars { get; init; }
        public xBar Bar { get; init; }
    }

    private class Lane
    {
        public byte Index { get; set; }
        public Symbol Symbol { get; init; }
        public Bars Bars { get; init; }
        public xBar Bar { get; set; }
        public Func<double> AskBaseConversion { get; init; }
        public Func<double> BidBaseConversion { get; init; }
        public Func<double> AskQuoteConversion { get; init; }
        public Func<double> BidQuoteConversion { get; init; }
        public double? AskAboveTarget { get; set; }
        public double? AskBelowTarget { get; set; }
        public double? BidAboveTarget { get; set; }
        public double? BidBelowTarget { get; set; }
        public double LastAsk { get; set; } = double.NaN;
        public double LastBid { get; set; } = double.NaN;
        public List<byte> Chart { get; } = new List<byte> { 0 };
        public List<Feed> Feeds { get; } = new List<Feed>();
        public List<byte[]> Pending { get; } = new List<byte[]>();
        public List<byte[]> Held { get; } = new List<byte[]>();
        public bool Holding { get; set; }
        public bool Released { get; set; }
        public bool Primed { get; set; }
        public bool Emitting { get; set; }
    }

    private readonly Robot _robot_;
    private readonly Logging _log_;
    private readonly SystemAPI _system_;
    private readonly string _channel_;

    private readonly VerboseLevel _console_;
    private readonly VerboseLevel _file_;
    private readonly StrategyType _strategy_;

    private readonly EnvironmentType _environment_;
    private Stream _streams_ = Stream.Tick | Stream.BarOpened | Stream.BarClosed | Stream.Order | Stream.Position | Stream.Trade;
    private string _label_;
    private readonly bool _benchmark_;
    private readonly List<string> _benchmarks_ = new List<string>();
    private readonly bool _report_;
    private readonly bool _export_;
    private readonly bool _plot_;
    private readonly bool _profile_;
    private readonly bool _terminal_;
    private readonly string _description_;
    private readonly string _parameters_;
    private readonly string _deployment_;
    private readonly string _root_;
    private readonly int _timeout_;
    private readonly int _handshake_;
    private readonly List<double> _margin_calls_ = new();
    private readonly List<double> _armed_ = new();
    private readonly SystemMode _system_mode_;

    private readonly Dictionary<int, LastPositionData> _positions_;
    private readonly Dictionary<int, LastOrderData> _orders_;

    private readonly List<Lane> _lanes_ = new List<Lane>();
    private readonly Dictionary<string, Lane> _symbols_ = new Dictionary<string, Lane>();
    private readonly List<string> _requested_ = new List<string>();
    private readonly List<byte[]> _denied_ = new List<byte[]>();
    private readonly Queue<List<byte[]>> _deferred_ = new Queue<List<byte[]>>();
    private bool _exchanging_;
    private bool _handshaken_;
    private bool _stopping_;

    private bool _active_;

    private long _ticks_sent_;
    private long _bars_sent_;
    private long _orders_sent_;
    private long _positions_sent_;
    private long _trades_sent_;
    private long _actions_received_;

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

    private static IEnumerable<string> Split(string text)
    {
        return (text ?? "").Split(',', ';').Select(token => token.Trim()).Where(token => token.Length > 0);
    }

    private string FindSymbol(string name)
    {
        return _robot_.Symbols.FirstOrDefault(each => each == name) ?? _robot_.Symbols.FirstOrDefault(each => string.Equals(each, name, StringComparison.OrdinalIgnoreCase));
    }

    private Watchlist FindWatchlist(string name)
    {
        try { return _robot_.Watchlists.FirstOrDefault(each => string.Equals(each.Name.Trim(), name, StringComparison.OrdinalIgnoreCase)); }
        catch (Exception e)
        {
            _log_.Warning($"Lane Configuration: Failed · Watchlists Unavailable · {e.Message}");
            return null;
        }
    }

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

    private void AddLane(Lane lane)
    {
        lane.Index = (byte)_lanes_.Count;
        _lanes_.Add(lane);
        _symbols_[lane.Symbol.Name] = lane;
    }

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

    public void Dispose()
    {
        _system_?.Dispose();
    }

    private bool EmitTick => (_streams_ & Stream.Tick) != 0;

    private bool EmitBarOpened => (_streams_ & Stream.BarOpened) != 0;

    private bool EmitBarClosed => (_streams_ & Stream.BarClosed) != 0;

    private bool EmitOrder => (_streams_ & Stream.Order) != 0;

    private bool EmitPosition => (_streams_ & Stream.Position) != 0;

    private bool EmitTrade => (_streams_ & Stream.Trade) != 0;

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

    private void Activate()
    {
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

    private void Transact(List<byte[]> records)
    {
        foreach (var record in records) _system_.SendRecord(record);
        _system_.SendUpdateComplete();
        ReceiveAndProcessActions();
    }

    private void Exchange(Action exchange)
    {
        _exchanging_ = true;
        try
        {
            exchange();
            while (_deferred_.Count > 0) Transact(_deferred_.Dequeue());
        }
        catch (PeerExitException) { _robot_.Stop(); }
        finally { _exchanging_ = false; }
    }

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

    private void Flush(Lane lane)
    {
        if (lane.Pending.Count == 0) return;
        var records = new List<byte[]>(lane.Pending);
        lane.Pending.Clear();
        _log_.Warning($"Market Batch: Late · {records.Count} Context Bars After The Chart Bar · {lane.Symbol.Name}");
        EmitBatch(records);
    }

    private void Release(Lane lane)
    {
        lane.Holding = false;
        lane.Released = true;
        var records = lane.Held.Where(record => record[0] == (byte)UpdateID.BarClosed).Concat(lane.Held.Where(record => record[0] != (byte)UpdateID.BarClosed)).ToList();
        lane.Held.Clear();
        EmitBatch(records);
    }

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

    private void Emit(byte[] record)
    {
        EmitBatch(new List<byte[]> { record });
    }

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

    private Lane LaneOf(string symbol_name)
    {
        return symbol_name != null && _symbols_.TryGetValue(symbol_name, out var lane) ? lane : null;
    }

    private bool IsPositionFromRobot(Position position)
    {
        return string.Equals(position.Label, _label_);
    }

    private void Adopt()
    {
        foreach (var position in FindPositions())
            if (!_positions_.ContainsKey(position.Id)) _positions_[position.Id] = new LastPositionData { LastVolume = position.VolumeInUnits, LastStopLoss = position.StopLoss, LastTakeProfit = position.TakeProfit };
        foreach (var order in _robot_.PendingOrders.Where(IsOrderFromRobot))
            if (!_orders_.ContainsKey(order.Id)) _orders_[order.Id] = new LastOrderData { LastVolume = order.VolumeInUnits, LastTargetPrice = order.TargetPrice, LastRange = order.StopLimitRangePips, LastExpiry = order.ExpirationTime, LastStopLoss = order.StopLoss, LastTakeProfit = order.TakeProfit };
        if (_positions_.Count + _orders_.Count > 0) _log_.Info($"Handshake Operation: Adopted · {_positions_.Count} Positions · {_orders_.Count} Orders");
    }

    private Position[] FindPositions()
    {
        return _robot_.Positions.FindAll(_label_);
    }

    private Position FindPosition(int position_id)
    {
        return FindPositions().FirstOrDefault(p => p.Id == position_id);
    }

    private HistoricalTrade[] FindTrades()
    {
        return _robot_.History.FindAll(_label_);
    }

    private HistoricalTrade FindTrade(int position_id)
    {
        return FindTrades().Where(t => t.PositionId == position_id).OrderByDescending(t => t.ClosingTime).FirstOrDefault();
    }

    private bool IsOrderFromRobot(PendingOrder order)
    {
        return string.Equals(order.Label, _label_);
    }

    private PendingOrder FindOrder(int order_id)
    {
        return _robot_.PendingOrders.FirstOrDefault(o => o.Id == order_id);
    }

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

    private void OnOrderModified(PendingOrderModifiedEventArgs args)
    {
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

    private static double RangePips(Lane lane, double limit_price, double stop_price)
    {
        return Math.Round(Math.Abs(limit_price - stop_price) / lane.Symbol.TickSize) / Math.Round(lane.Symbol.PipSize / lane.Symbol.TickSize);
    }

    private static bool Moved(Lane lane, double? last, double? current)
    {
        if (last == null || current == null) return last != current;
        return Math.Abs((double)current - (double)last) > lane.Symbol.TickSize / 2;
    }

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

    private void OnTick(Lane lane)
    {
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

    private void RearmMargin()
    {
        if (_armed_.Count == _margin_calls_.Count) return;
        var level = _robot_.Account.MarginLevel ?? double.PositiveInfinity;
        _armed_.AddRange(_margin_calls_.Where(threshold => !_armed_.Contains(threshold) && level > threshold));
        _armed_.Sort((first, second) => second.CompareTo(first));
    }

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

    private void OnBarClosed(Lane lane)
    {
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

    public void Beat() => _system_?.Beat();

    public void OnError(Error error)
    {
        _log_.Error($"Execution Operation: Failed · Unexpected Error · {error.TradeResult}");
    }

    public void OnException(Exception exception)
    {
        _log_.Exception($"Execution Operation: Failed · {exception.Message}");
        _log_.Exception($"Execution Operation: Failed · {exception}");
        _robot_.Stop();
    }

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

    private static double? NullIfNan(double value)
    {
        return double.IsNaN(value) ? null : value;
    }

    private static int ReadInt32(byte[] data, int offset)
    {
        return BitConverter.ToInt32(data, offset);
    }

    private static double ReadDouble(byte[] data, int offset)
    {
        return BitConverter.ToDouble(data, offset);
    }

    private static DateTime? ReadExpiry(byte[] data, int offset)
    {
        long milliseconds = BitConverter.ToInt64(data, offset);
        return milliseconds > 0 ? DateTimeOffset.FromUnixTimeMilliseconds(milliseconds).UtcDateTime : null;
    }

    private static string ReadString(byte[] data, ref int offset)
    {
        ushort len = BitConverter.ToUInt16(data, offset);
        offset += 2;
        if (len == 0) return null;
        string s = Encoding.UTF8.GetString(data, offset, len);
        offset += len;
        return s;
    }

    private void Deny(Lane lane, ActionID action_id, TradeResult result)
    {
        if (result == null || result.IsSuccessful) return;
        _log_.Warning($"Execution Operation: Denied · {action_id} · {lane.Symbol.Name} · {result.Error}");
        _denied_.Add(_system_.BuildUpdateDenied(lane.Index, action_id, result.Error.ToString()));
    }

    private static string Trailer(byte[] data, int offset) => offset < data.Length ? ReadString(data, ref offset) : null;

    private TradeResult ProcessActionOpenPosition(Lane lane, TradeType trade_type, string pos_type, double volume, double? sl_pips, double? tp_pips, bool trailing, string reference)
    {
        return _robot_.ExecuteMarketOrder(trade_type, lane.Symbol.Name, volume, _label_, sl_pips, tp_pips, reference == null ? pos_type : $"{pos_type}|{reference}", trailing, StopTriggerMethod.Trade);
    }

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

    private TradeResult ProcessActionModifyStopLoss(int position_id, double? sl_price)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Modify Stop Loss Operation: Failed · Position Not Found"); return null; }
        return position.ModifyStopLossPrice(sl_price);
    }

    private TradeResult ProcessActionModifyTakeProfit(int position_id, double? tp_price)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Modify Take Profit Operation: Failed · Position Not Found"); return null; }
        return position.ModifyTakeProfitPrice(tp_price);
    }

    private TradeResult ProcessActionClosePosition(int position_id)
    {
        var position = FindPosition(position_id);
        if (position == null) { _log_.Warning("Close Position Operation: Failed · Position Not Found"); return null; }
        return _robot_.ClosePosition(position);
    }

    private TradeResult ProcessActionOpenStopOrder(Lane lane, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceStopOrder(trade_type, lane.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    private TradeResult ProcessActionOpenLimitOrder(Lane lane, TradeType trade_type, double volume, double target_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        return _robot_.PlaceLimitOrder(trade_type, lane.Symbol.Name, volume, target_price, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    private TradeResult ProcessActionOpenStopLimitOrder(Lane lane, TradeType trade_type, double volume, double stop_price, double limit_price, double? sl_price, double? tp_price, DateTime? expiry, string reference)
    {
        double range_pips = RangePips(lane, limit_price, stop_price);
        return _robot_.PlaceStopLimitOrder(trade_type, lane.Symbol.Name, volume, stop_price, range_pips, _label_, stopLoss: sl_price, takeProfit: tp_price, protectionType: ProtectionType.Absolute, expiration: expiry, comment: reference);
    }

    private TradeResult ProcessActionModifyOrderVolume(int order_id, double volume)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Volume Operation: Failed · Order Not Found"); return null; }
        return order.ModifyVolume(volume);
    }

    private TradeResult ProcessActionModifyOrderPrice(int order_id, double price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Price Operation: Failed · Order Not Found"); return null; }
        return order.ModifyTargetPrice(price);
    }

    private TradeResult ProcessActionModifyOrderLimitPrice(Lane lane, int order_id, double limit_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Limit Price Operation: Failed · Order Not Found"); return null; }
        double range_pips = RangePips(lane, limit_price, order.TargetPrice);
        return order.ModifyStopLimitRange(range_pips);
    }

    private TradeResult ProcessActionModifyOrderExpiry(int order_id, DateTime? expiry)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Expiry Operation: Failed · Order Not Found"); return null; }
        return order.ModifyExpirationTime(expiry);
    }

    private TradeResult ProcessActionModifyOrderStopLoss(int order_id, double? sl_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Stop Loss Operation: Failed · Order Not Found"); return null; }
        return order.ModifyStopLossPrice(sl_price);
    }

    private TradeResult ProcessActionModifyOrderTakeProfit(int order_id, double? tp_price)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Modify Order Take Profit Operation: Failed · Order Not Found"); return null; }
        return order.ModifyTakeProfitPrice(tp_price);
    }

    private TradeResult ProcessActionCloseOrder(int order_id)
    {
        var order = FindOrder(order_id);
        if (order == null) { _log_.Warning("Close Order Operation: Failed · Order Not Found"); return null; }
        return _robot_.CancelPendingOrder(order);
    }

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
                case ActionID.Execution: go_live = true; break;
                case ActionID.Subscribe: _streams_ |= (Stream)data[2]; break;
                case ActionID.Unsubscribe: _streams_ &= ~(Stream)data[2]; break;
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