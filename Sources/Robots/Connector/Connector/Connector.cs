using System;
using cAlgo.API;
using cAlgo.API.Internals;

namespace Connector;

/// <summary>cBot entry point that starts the <see cref="RobotAPI"/> bridge to the Python trading system and relays the cBot events to it.</summary>
[Robot(AccessRights = AccessRights.FullAccess, AddIndicators = true)]
public class Connector : Robot
{
    /// <summary>Python strategy the system runs.</summary>
    [Parameter("Strategy", Group = "Engine Management", DefaultValue = StrategyType.Trend)]
    public StrategyType Strategy { get; set; }

    /// <summary>Symbols or watchlist names to trade, in addition to the chart symbol, separated by commas or semicolons.</summary>
    [Parameter("Symbol (Text)", Group = "Engine Management", DefaultValue = "", Description = "Symbols or watchlist names · separated by , or ; · the chart is always traded")]
    public string SymbolText { get; set; }

    /// <summary>Symbols to trade chosen from the account's list, in addition to the chart symbol.</summary>
    [Parameter("Symbol (Picker)", Group = "Engine Management")]
    public Symbol[] SymbolPicker { get; set; }

    /// <summary>Extra timeframes, separated by commas or semicolons; any timeframe other than the chart's is refused for now.</summary>
    [Parameter("Timeframe (Text)", Group = "Engine Management", DefaultValue = "", Description = "Timeframes · separated by , or ; · the chart's only until the multi-timeframe engine")]
    public string TimeframeText { get; set; }

    /// <summary>Extra timeframes chosen from the list; any timeframe other than the chart's is refused for now.</summary>
    [Parameter("Timeframe (Picker)", Group = "Engine Management")]
    public TimeFrame[] TimeframePicker { get; set; }

    /// <summary>Path of a parameters file, or of a folder with one file per symbol, handed to Python; empty lets Python resolve the overrides.</summary>
    [Parameter("Parameters", Group = "Engine Management", DefaultValue = "", Description = "A parameters file, or a folder of one file per symbol, to run with · empty resolves the overrides")]
    public string Parameters { get; set; }

    /// <summary>Path of the file of a run of several strategies, handed to Python; it names the strategies, the symbols and the timeframes, so those of the cBot are then not used.</summary>
    [Parameter("Portfolio", Group = "Engine Management", DefaultValue = "", Description = "The file of a run of several strategies · names the strategies, symbols and timeframes in place of the fields above")]
    public string Portfolio { get; set; }

    /// <summary>Margin levels in percent at which a margin call is raised as the account margin level falls to them.</summary>
    [Parameter("Margin Calls", Group = "Engine Management", DefaultValue = "", Description = "Margin levels in % that raise a margin call as the account falls to them · separated by , or ;")]
    public string MarginCalls { get; set; }

    /// <summary>Whether Python reports the run against benchmarks.</summary>
    [Parameter("Benchmark", Group = "Benchmark Management", DefaultValue = false)]
    public bool Benchmark { get; set; }

    /// <summary>Benchmark symbols or watchlist names, separated by commas or semicolons.</summary>
    [Parameter("Benchmark (Text)", Group = "Benchmark Management", DefaultValue = "", Description = "Symbols or watchlist names · separated by , or ;")]
    public string BenchmarkText { get; set; }

    /// <summary>Benchmark symbols chosen from the account's list.</summary>
    [Parameter("Benchmark (Picker)", Group = "Benchmark Management")]
    public Symbol[] BenchmarkPicker { get; set; }

    /// <summary>Python conda environment the system runs in.</summary>
    [Parameter("Environment", Group = "Connection Management", DefaultValue = EnvironmentType.Quant)]
    public EnvironmentType Environment { get; set; }

    /// <summary>Verbosity of the console log, for both the cBot and Python.</summary>
    [Parameter("Console Verbosity", Group = "Connection Management", DefaultValue = VerboseLevel.Debug)]
    public VerboseLevel Console { get; set; }

    /// <summary>Verbosity of the Python log file.</summary>
    [Parameter("File Verbosity", Group = "Connection Management", DefaultValue = VerboseLevel.Debug)]
    public VerboseLevel File { get; set; }

    /// <summary>Whether Python profiles the run.</summary>
    [Parameter("Profile", Group = "Connection Management", DefaultValue = false)]
    public bool Profile { get; set; }

    /// <summary>Whether Python runs in a visible terminal window; off starts it without a window.</summary>
    [Parameter("Terminal", Group = "Connection Management", DefaultValue = true, Description = "Opens a terminal for Python · off starts it without a window")]
    public bool Terminal { get; set; }

    /// <summary>Deployment the run belongs to; its orders carry its label so that a restart finds them.</summary>
    [Parameter("Deployment", Group = "Connection Management", DefaultValue = "", Description = "The deployment this run belongs to · its orders carry its label so a restart finds them")]
    public string Deployment { get; set; }

    /// <summary>Folder Python runs from; empty means the cAlgo folder in the user's Documents.</summary>
    [Parameter("Root", Group = "Connection Management", DefaultValue = "", Description = "The folder Python runs from · empty is Documents\\cAlgo")]
    public string Root { get; set; }

    /// <summary>Seconds of silence after which either side stops, in live mode only; zero disables it.</summary>
    [Parameter("Timeout", Group = "Connection Management", DefaultValue = 300, MinValue = 0, Description = "Seconds of silence after which either side stops · live only · 0 never")]
    public int Timeout { get; set; }

    /// <summary>Seconds Python has to answer the start before the cBot gives up; zero waits forever.</summary>
    [Parameter("Handshake", Group = "Connection Management", DefaultValue = 180, MinValue = 0, Description = "Seconds Python has to answer the start · 0 waits forever")]
    public int Handshake { get; set; }

    /// <summary>Free-text description of the run, passed to Python.</summary>
    [Parameter("Description", Group = "Report Management", DefaultValue = "")]
    public string Description { get; set; }

    /// <summary>Whether Python prints the report at the end of the run.</summary>
    [Parameter("Report", Group = "Report Management", DefaultValue = true)]
    public bool Report { get; set; }

    /// <summary>Whether Python exports the report files at the end of the run.</summary>
    [Parameter("Export", Group = "Report Management", DefaultValue = true)]
    public bool Export { get; set; }

    /// <summary>Whether Python plots the results at the end of the run.</summary>
    [Parameter("Plot", Group = "Report Management", DefaultValue = false)]
    public bool Plot { get; set; }

    /// <summary>Bridge to Python, created at start and disposed at stop.</summary>
    private RobotAPI _robot_api_;

    /// <summary>Creates the bridge from the parameters and, in live mode with a timeout, starts the one-second timer that beats the heartbeat.</summary>
    protected override void OnStart()
    {
        _robot_api_ = new RobotAPI(this, Console, File, Strategy, Environment, SymbolText, SymbolPicker, TimeframeText, TimeframePicker, Benchmark, BenchmarkText, BenchmarkPicker, Report, Export, Plot, Profile, Terminal, Description, Parameters, Portfolio, MarginCalls, Deployment, Root, Timeout, Handshake);
        if (RunningMode == RunningMode.RealTime && Timeout > 0) Timer.Start(TimeSpan.FromSeconds(1));
    }

    /// <summary>Writes the heartbeat that tells Python the cBot is alive.</summary>
    protected override void OnTimer()
    {
        _robot_api_?.Beat();
    }

    /// <summary>Shuts the bridge down and releases it.</summary>
    protected override void OnStop()
    {
        _robot_api_?.OnShutdown();
        _robot_api_?.Dispose();
    }

    /// <summary>Reports an unhandled exception to the bridge, then lets the base class handle it.</summary>
    /// <param name="exception">The unhandled exception.</param>
    protected override void OnException(Exception exception)
    {
        _robot_api_?.OnException(exception);
        base.OnException(exception);
    }

    /// <summary>Reports a platform error to the bridge.</summary>
    /// <param name="error">The error raised by the platform.</param>
    protected override void OnError(Error error)
    {
        _robot_api_?.OnError(error);
    }
}