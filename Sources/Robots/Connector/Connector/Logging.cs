using cAlgo.API.Internals;

namespace Connector;

/// <summary>Writes cBot log lines as <c>LEVEL - Category - message</c>, dropping those above the configured verbosity.</summary>
public class Logging
{
    /// <summary>Algo whose log receives the lines.</summary>
    private readonly Algo _algo_;
    /// <summary>Most verbose level that is still written.</summary>
    private readonly VerboseLevel _verbose_;
    /// <summary>Category printed in every line.</summary>
    private readonly string _cname_;

    /// <summary>Label of exception lines.</summary>
    private const string _DEFAULT_EXCEPTION_LOG_ = "EXCEPTION";
    /// <summary>Label of error lines.</summary>
    private const string _DEFAULT_ERROR_LOG_ = "ERROR";
    /// <summary>Label of warning lines.</summary>
    private const string _DEFAULT_WARNING_LOG_ = "WARNING";
    /// <summary>Label of info lines.</summary>
    private const string _DEFAULT_INFO_LOG_ = "INFO";
    /// <summary>Label of debug lines.</summary>
    private const string _DEFAULT_DEBUG_LOG_ = "DEBUG";
    /// <summary>Label of alert lines.</summary>
    private const string _DEFAULT_ALERT_LOG_ = "ALERT";

    /// <summary>Creates a logger for one category.</summary>
    /// <param name="algo">The algo whose log receives the lines.</param>
    /// <param name="cname">The category printed in every line.</param>
    /// <param name="verbose">The most verbose level that is still written.</param>
    public Logging(Algo algo, string cname, VerboseLevel verbose)
    {
        _algo_ = algo;
        _cname_ = cname;
        _verbose_ = verbose;
    }

    /// <summary>Prints a line unless its level is more verbose than the configured one.</summary>
    /// <param name="verbose">The level of the line.</param>
    /// <param name="default_log">The label printed first.</param>
    /// <param name="message">The text of the line.</param>
    private void LogMessage(VerboseLevel verbose, string default_log, string message)
    {
        if (_verbose_ < verbose) return;
        var log_message = $"{default_log} - {_cname_} - {message}";
        _algo_.Print(log_message);
    }

    /// <summary>Logs an exception line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Exception(string message) => LogMessage(VerboseLevel.Exception, _DEFAULT_EXCEPTION_LOG_, message);
    /// <summary>Logs an error line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Error(string message) => LogMessage(VerboseLevel.Error, _DEFAULT_ERROR_LOG_, message);
    /// <summary>Logs a warning line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Warning(string message) => LogMessage(VerboseLevel.Warning, _DEFAULT_WARNING_LOG_, message);
    /// <summary>Logs an alert line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Alert(string message) => LogMessage(VerboseLevel.Alert, _DEFAULT_ALERT_LOG_, message);
    /// <summary>Logs an info line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Info(string message) => LogMessage(VerboseLevel.Info, _DEFAULT_INFO_LOG_, message);
    /// <summary>Logs a debug line.</summary>
    /// <param name="message">The text of the line.</param>
    public void Debug(string message) => LogMessage(VerboseLevel.Debug, _DEFAULT_DEBUG_LOG_, message);
}