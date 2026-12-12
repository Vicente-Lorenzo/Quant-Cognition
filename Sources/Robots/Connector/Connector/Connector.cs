using System;
using cAlgo.API;
using cAlgo.API.Internals;

namespace Connector;

[Robot(AccessRights = AccessRights.FullAccess, AddIndicators = true)]
public class Connector : Robot
{
    [Parameter("Strategy", Group = "Engine Management", DefaultValue = StrategyType.Trend)]
    public StrategyType Strategy { get; set; }

    [Parameter("Symbol (Text)", Group = "Engine Management", DefaultValue = "", Description = "Symbols or watchlist names · separated by , or ; · the chart is always traded")]
    public string SymbolText { get; set; }

    [Parameter("Symbol (Picker)", Group = "Engine Management")]
    public Symbol[] SymbolPicker { get; set; }

    [Parameter("Timeframe (Text)", Group = "Engine Management", DefaultValue = "", Description = "Timeframes · separated by , or ; · the chart's only until the multi-timeframe engine")]
    public string TimeframeText { get; set; }

    [Parameter("Timeframe (Picker)", Group = "Engine Management")]
    public TimeFrame[] TimeframePicker { get; set; }

    [Parameter("Parameters", Group = "Engine Management", DefaultValue = "", Description = "A parameters file, or a folder of one file per symbol, to run with · empty resolves the overrides")]
    public string Parameters { get; set; }

    [Parameter("Margin Calls", Group = "Engine Management", DefaultValue = "", Description = "Margin levels in % that raise a margin call as the account falls to them · separated by , or ;")]
    public string MarginCalls { get; set; }

    [Parameter("Benchmark", Group = "Benchmark Management", DefaultValue = false)]
    public bool Benchmark { get; set; }

    [Parameter("Benchmark (Text)", Group = "Benchmark Management", DefaultValue = "", Description = "Symbols or watchlist names · separated by , or ;")]
    public string BenchmarkText { get; set; }

    [Parameter("Benchmark (Picker)", Group = "Benchmark Management")]
    public Symbol[] BenchmarkPicker { get; set; }

    [Parameter("Environment", Group = "Connection Management", DefaultValue = EnvironmentType.Quant)]
    public EnvironmentType Environment { get; set; }

    [Parameter("Console Verbosity", Group = "Connection Management", DefaultValue = VerboseLevel.Debug)]
    public VerboseLevel Console { get; set; }

    [Parameter("File Verbosity", Group = "Connection Management", DefaultValue = VerboseLevel.Debug)]
    public VerboseLevel File { get; set; }

    [Parameter("Profile", Group = "Connection Management", DefaultValue = false)]
    public bool Profile { get; set; }

    [Parameter("Terminal", Group = "Connection Management", DefaultValue = true, Description = "Opens a terminal for Python · off starts it without a window")]
    public bool Terminal { get; set; }

    [Parameter("Deployment", Group = "Connection Management", DefaultValue = "", Description = "The deployment this run belongs to · its orders carry its label so a restart finds them")]
    public string Deployment { get; set; }

    [Parameter("Root", Group = "Connection Management", DefaultValue = "", Description = "The folder Python runs from · empty is Documents\\cAlgo")]
    public string Root { get; set; }

    [Parameter("Timeout", Group = "Connection Management", DefaultValue = 300, MinValue = 0, Description = "Seconds of silence after which either side stops · live only · 0 never")]
    public int Timeout { get; set; }

    [Parameter("Handshake", Group = "Connection Management", DefaultValue = 180, MinValue = 0, Description = "Seconds Python has to answer the start · 0 waits forever")]
    public int Handshake { get; set; }

    [Parameter("Description", Group = "Report Management", DefaultValue = "")]
    public string Description { get; set; }

    [Parameter("Report", Group = "Report Management", DefaultValue = true)]
    public bool Report { get; set; }

    [Parameter("Export", Group = "Report Management", DefaultValue = true)]
    public bool Export { get; set; }

    [Parameter("Plot", Group = "Report Management", DefaultValue = false)]
    public bool Plot { get; set; }

    private RobotAPI _robot_api_;

    protected override void OnStart()
    {
        _robot_api_ = new RobotAPI(this, Console, File, Strategy, Environment, SymbolText, SymbolPicker, TimeframeText, TimeframePicker, Benchmark, BenchmarkText, BenchmarkPicker, Report, Export, Plot, Profile, Terminal, Description, Parameters, MarginCalls, Deployment, Root, Timeout, Handshake);
        if (RunningMode == RunningMode.RealTime && Timeout > 0) Timer.Start(TimeSpan.FromSeconds(1));
    }

    protected override void OnTimer()
    {
        _robot_api_?.Beat();
    }

    protected override void OnStop()
    {
        _robot_api_?.OnShutdown();
        _robot_api_?.Dispose();
    }

    protected override void OnException(Exception exception)
    {
        _robot_api_?.OnException(exception);
        base.OnException(exception);
    }

    protected override void OnError(Error error)
    {
        _robot_api_?.OnError(error);
    }
}