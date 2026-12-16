using System;
using cAlgo.API;
using cAlgo.API.Collections;
using cAlgo.API.Indicators;
using cAlgo.API.Internals;

namespace cAlgo.Indicators;

/// <summary>Placeholder indicator that only prints its message at start and calculates nothing.</summary>
[Indicator(AccessRights = AccessRights.None)]
public class Connector : Indicator
{
    /// <summary>Text printed to the log when the indicator initializes.</summary>
    [Parameter(DefaultValue = "Hello world!")]
    public string Message { get; set; }

    /// <summary>Main output series; it is never written.</summary>
    [Output("Main")]
    public IndicatorDataSeries Result { get; set; }

    /// <summary>Prints the message parameter once, when the indicator starts.</summary>
    protected override void Initialize()
    {
        // To learn more about cTrader Algo visit our Help Center:
        // https://help.ctrader.com/ctrader-algo/

        Print(Message);
    }

    /// <summary>Calculates the indicator value at a bar; empty because the indicator has no output logic.</summary>
    /// <param name="index">The index of the bar to calculate.</param>
    public override void Calculate(int index)
    {
        // Calculate value at specified index
        // Result[index] =
    }
}