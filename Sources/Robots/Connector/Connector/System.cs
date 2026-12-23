using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Globalization;
using System.Text;
using cAlgo.API;
using cAlgo.API.Internals;

namespace Connector;

/// <summary>Encodes the updates the robot sends to Python in the little-endian binary wire format and sends them through the transport.</summary>
public class SystemAPI : IDisposable
{
    /// <summary>Channel to the Python process.</summary>
    private readonly TransportAPI _transport_;

    /// <summary>Creates the system and its transport.</summary>
    /// <param name="robot">The robot that owns the transport.</param>
    /// <param name="console">The verbosity of the transport log.</param>
    /// <param name="iid">The instance identifier shared with Python.</param>
    public SystemAPI(Robot robot, VerboseLevel console, string iid)
    {
        _transport_ = new TransportAPI(robot, console, iid);
    }

    /// <summary>Whether the Python peer has exited or gone silent.</summary>
    public bool PeerDead => _transport_.PeerDead;

    /// <summary>Tells the transport that the robot is stopping.</summary>
    public void Stopping() => _transport_.Stopping();

    /// <summary>Starts watching the Python process, stopping the robot if it exits.</summary>
    /// <param name="peer">The Python process to watch.</param>
    public void Watchdog(System.Diagnostics.Process peer) => _transport_.Watchdog(peer);

    /// <summary>Writes the robot's heartbeat.</summary>
    public void Beat() => _transport_.Beat();

    /// <summary>Sets the peer silence limit.</summary>
    /// <param name="milliseconds">The silence after which the peer is declared dead; zero disables the check.</param>
    public void Timeout(long milliseconds) => _transport_.Timeout(milliseconds);

    /// <summary>Sets the deadline for the peer to answer the handshake.</summary>
    /// <param name="milliseconds">The time allowed from now; zero or less clears the deadline.</param>
    public void Deadline(long milliseconds) => _transport_.Deadline(milliseconds);

    /// <summary>Sends one record and waits until Python has consumed it.</summary>
    /// <param name="data">The record.</param>
    private void Send(byte[] data) => _transport_.Send(data);

    /// <summary>Blocks until Python sends an action and returns it.</summary>
    /// <returns>The action bytes.</returns>
    public byte[] Receive() => _transport_.Receive();

    /// <summary>Releases the transport.</summary>
    public void Dispose() => _transport_.Dispose();

    /// <summary>Writes a string as a two-byte length followed by its UTF-8 bytes; a null string is written as length zero.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="value">The string, or null.</param>
    private static void WriteString(MemoryStream ms, string value)
    {
        if (value == null)
        {
            ms.Write(BitConverter.GetBytes((ushort)0), 0, 2);
            return;
        }
        byte[] encoded = Encoding.UTF8.GetBytes(value);
        ms.Write(BitConverter.GetBytes((ushort)encoded.Length), 0, 2);
        ms.Write(encoded, 0, encoded.Length);
    }

    /// <summary>Maps a missing value to NaN, which is how the wire format marks an absent price.</summary>
    /// <param name="value">The value, or null.</param>
    /// <returns>The value, or NaN when it is null.</returns>
    private static double NanIfNull(double? value)
    {
        return value ?? double.NaN;
    }

    /// <summary>Reads the position type from the part of a comment before the first bar.</summary>
    /// <param name="comment">The position or trade comment, or null.</param>
    /// <returns>The parsed type, or Normal when the comment is missing or unknown.</returns>
    private static PositionTypeID ParsePositionType(string comment)
    {
        if (comment == null) return PositionTypeID.Normal;
        if (Enum.TryParse<PositionTypeID>(comment.Split('|')[0], out var result)) return result;
        return PositionTypeID.Normal;
    }

    /// <summary>Writes the account fields: number, environment, hedging type, asset, balance, equity, credit, leverage, margin figures, stop-out level and margin calculation type.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="account">The account.</param>
    /// <param name="type">The account type to report.</param>
    private static void WriteAccount(MemoryStream ms, IAccount account, AccountType type)
    {
        // A missing margin level is sent as zero.
        WriteString(ms, account.Number.ToString());
        WriteString(ms, account.IsLive ? "Live" : "Demo");
        ms.WriteByte((byte)type);
        WriteString(ms, account.Asset.Name);
        ms.WriteByte((byte)account.Asset.Digits);
        ms.Write(BitConverter.GetBytes(account.Balance), 0, 8);
        ms.Write(BitConverter.GetBytes(account.Equity), 0, 8);
        ms.Write(BitConverter.GetBytes(account.Credit), 0, 8);
        ms.Write(BitConverter.GetBytes(account.PreciseLeverage), 0, 8);
        ms.Write(BitConverter.GetBytes(account.Margin), 0, 8);
        ms.Write(BitConverter.GetBytes(account.FreeMargin), 0, 8);
        ms.Write(BitConverter.GetBytes(account.MarginLevel ?? 0.0), 0, 8);
        ms.Write(BitConverter.GetBytes(account.StopOutLevel), 0, 8);
        ms.WriteByte((byte)account.TotalMarginCalculationType);
    }

    /// <summary>Writes the symbol's identifier, assets, trading rules, commission and swap terms, trading mode and dynamic leverage tiers.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="symbol">The symbol.</param>
    private static void WriteSymbol(MemoryStream ms, Symbol symbol)
    {
        // The dynamic leverage tiers travel as one string of volume:leverage pairs joined by bars.
        ms.Write(BitConverter.GetBytes(symbol.Id), 0, 8);
        WriteString(ms, symbol.BaseAsset.Name);
        WriteString(ms, symbol.QuoteAsset.Name);
        WriteString(ms, symbol.Description);
        ms.Write(BitConverter.GetBytes(symbol.Digits), 0, 4);
        ms.Write(BitConverter.GetBytes(symbol.TickSize), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.PipSize), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.LotSize), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.VolumeInUnitsMin), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.VolumeInUnitsMax), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.VolumeInUnitsStep), 0, 8);
        ms.WriteByte((byte)symbol.CommissionType);
        ms.Write(BitConverter.GetBytes(symbol.Commission), 0, 8);
        ms.WriteByte((byte)symbol.SwapCalculationType);
        ms.Write(BitConverter.GetBytes(symbol.SwapLong), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.SwapShort), 0, 8);
        ms.Write(BitConverter.GetBytes(symbol.Swap3DaysRollover.HasValue ? (int)symbol.Swap3DaysRollover.Value : -1), 0, 4);
        ms.WriteByte((byte)symbol.TradingMode);
        WriteString(ms, string.Join("|", symbol.DynamicLeverage.Select(tier => $"{tier.Volume.ToString(CultureInfo.InvariantCulture)}:{tier.Leverage.ToString(CultureInfo.InvariantCulture)}")));
    }

    /// <summary>Writes a tick as its time in Unix milliseconds followed by ask, bid, the four conversion rates and volume.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="tick">The tick.</param>
    private static void WriteTick(MemoryStream ms, RobotAPI.xTick tick)
    {
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)tick.Timestamp).ToUnixTimeMilliseconds()), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.Ask), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.Bid), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.AskBaseConversion), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.BidBaseConversion), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.AskQuoteConversion), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.BidQuoteConversion), 0, 8);
        ms.Write(BitConverter.GetBytes(tick.Volume), 0, 8);
    }

    /// <summary>Writes a bar as its time, the gap, open, high, low and close ticks, and its volume.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="bar">The bar.</param>
    private static void WriteBar(MemoryStream ms, RobotAPI.xBar bar)
    {
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)bar.Timestamp).ToUnixTimeMilliseconds()), 0, 8);
        WriteTick(ms, bar.GapTick);
        WriteTick(ms, bar.OpenTick);
        WriteTick(ms, bar.HighAskTick);
        WriteTick(ms, bar.HighBidTick);
        WriteTick(ms, bar.HighMidTick);
        WriteTick(ms, bar.LowAskTick);
        WriteTick(ms, bar.LowBidTick);
        WriteTick(ms, bar.LowMidTick);
        WriteTick(ms, bar.CloseTick);
        ms.Write(BitConverter.GetBytes(bar.Volume), 0, 8);
    }

    /// <summary>Writes a pending order: identifier, types, volume, target price, protections, stop-limit range, expiration and label.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="order">The pending order.</param>
    private static void WriteOrder(MemoryStream ms, PendingOrder order)
    {
        // Missing protections and range are sent as NaN and a missing expiration as zero.
        ms.Write(BitConverter.GetBytes(order.Id), 0, 4);
        ms.WriteByte((byte)order.OrderType);
        ms.WriteByte((byte)order.TradeType);
        ms.Write(BitConverter.GetBytes(order.VolumeInUnits), 0, 8);
        ms.Write(BitConverter.GetBytes(order.TargetPrice), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(order.StopLoss)), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(order.TakeProfit)), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(order.StopLimitRangePips)), 0, 8);
        long expMs = order.ExpirationTime.HasValue ? ((DateTimeOffset)order.ExpirationTime.Value).ToUnixTimeMilliseconds() : 0L;
        ms.Write(BitConverter.GetBytes(expMs), 0, 8);
        WriteString(ms, order.Label);
    }

    /// <summary>Writes a position: identifier, type, side, entry, volume, profit figures, margins, protections and label.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="position">The position.</param>
    /// <param name="margin">The used margin of the account, written after the position's own margin.</param>
    private static void WritePosition(MemoryStream ms, Position position, double margin)
    {
        ms.Write(BitConverter.GetBytes(position.Id), 0, 4);
        ms.WriteByte((byte)ParsePositionType(position.Comment));
        ms.WriteByte((byte)position.TradeType);
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)position.EntryTime).ToUnixTimeMilliseconds()), 0, 8);
        ms.Write(BitConverter.GetBytes(position.EntryPrice), 0, 8);
        ms.Write(BitConverter.GetBytes(position.VolumeInUnits), 0, 8);
        ms.Write(BitConverter.GetBytes(position.Quantity), 0, 8);
        ms.Write(BitConverter.GetBytes(position.GrossProfit), 0, 8);
        ms.Write(BitConverter.GetBytes(position.Commissions), 0, 8);
        ms.Write(BitConverter.GetBytes(position.Swap), 0, 8);
        ms.Write(BitConverter.GetBytes(RobotAPI.NetOf(position)), 0, 8);
        ms.Write(BitConverter.GetBytes(position.Margin), 0, 8);
        ms.Write(BitConverter.GetBytes(margin), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(position.StopLoss)), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(position.TakeProfit)), 0, 8);
        WriteString(ms, position.Label);
    }

    /// <summary>Writes a historical trade: closing deal and position identifiers, type, side, entry and closing times and prices, volume, profit figures and label.</summary>
    /// <param name="ms">The stream to write to.</param>
    /// <param name="trade">The historical trade.</param>
    private static void WriteTrade(MemoryStream ms, HistoricalTrade trade)
    {
        ms.Write(BitConverter.GetBytes(trade.ClosingDealId), 0, 4);
        ms.Write(BitConverter.GetBytes(trade.PositionId), 0, 4);
        ms.WriteByte((byte)ParsePositionType(trade.Comment));
        ms.WriteByte((byte)trade.TradeType);
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)trade.EntryTime).ToUnixTimeMilliseconds()), 0, 8);
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)trade.ClosingTime).ToUnixTimeMilliseconds()), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.EntryPrice), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.ClosingPrice), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.VolumeInUnits), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.Quantity), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.GrossProfit), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.Commissions), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.Swap), 0, 8);
        ms.Write(BitConverter.GetBytes(trade.NetProfit), 0, 8);
        WriteString(ms, trade.Label);
    }

    /// <summary>Starts a record with its update identifier and mandate.</summary>
    /// <param name="update_id">The kind of update.</param>
    /// <param name="mandate">The index of the mandate the update belongs to.</param>
    /// <returns>A stream positioned after the two header bytes.</returns>
    private static MemoryStream Header(UpdateID update_id, byte mandate)
    {
        var ms = new MemoryStream();
        ms.WriteByte((byte)update_id);
        ms.WriteByte(mandate);
        return ms;
    }

    /// <summary>Sends the init update that carries the process identifier of the cBot.</summary>
    /// <param name="pid">The process identifier.</param>
    public void SendUpdateInit(int pid)
    {
        using var ms = Header(UpdateID.Init, 0);
        ms.Write(BitConverter.GetBytes(pid), 0, 4);
        Send(ms.ToArray());
    }

    /// <summary>Sends the complete update, which closes a batch of records.</summary>
    /// <param name="time">The platform's time.</param>
    /// <param name="held">For each mandate that holds a position, its index, the open result of what it holds and the quote of its product.</param>
    public void SendUpdateComplete(DateTime time, List<(byte Index, double Result, RobotAPI.xTick Tick)> held)
    {
        using var ms = Header(UpdateID.Complete, 0);
        ms.Write(BitConverter.GetBytes(((DateTimeOffset)time).ToUnixTimeMilliseconds()), 0, 8);
        foreach (var (index, result, tick) in held)
        {
            ms.WriteByte(index);
            ms.Write(BitConverter.GetBytes(result), 0, 8);
            WriteTick(ms, tick);
        }
        Send(ms.ToArray());
    }

    /// <summary>Sends the execution update, which tells Python that trading is enabled.</summary>
    public void SendUpdateExecution()
    {
        Send(new[] { (byte)UpdateID.Execution, (byte)0 });
    }

    /// <summary>Sends the shutdown update.</summary>
    public void SendUpdateShutdown()
    {
        Send(new[] { (byte)UpdateID.Shutdown, (byte)0 });
    }

    /// <summary>Sends the account update.</summary>
    /// <param name="account">The account.</param>
    /// <param name="type">The account type to report.</param>
    public void SendUpdateAccount(IAccount account, AccountType type)
    {
        using var ms = Header(UpdateID.Account, 0);
        WriteAccount(ms, account, type);
        Send(ms.ToArray());
    }

    /// <summary>Sends the security update of a mandate.</summary>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="symbol">The symbol it trades.</param>
    public void SendUpdateSymbol(byte mandate, Symbol symbol)
    {
        using var ms = Header(UpdateID.Security, mandate);
        WriteSymbol(ms, symbol);
        Send(ms.ToArray());
    }

    /// <summary>Builds a tick update without sending it.</summary>
    /// <param name="update_id">The kind of tick update.</param>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="tick">The tick.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateTick(UpdateID update_id, byte mandate, RobotAPI.xTick tick)
    {
        using var ms = Header(update_id, mandate);
        WriteTick(ms, tick);
        return ms.ToArray();
    }

    /// <summary>Builds the update of an open result that has fallen to where a loss limit acts, without sending it.</summary>
    /// <param name="mandate">The index of the mandate whose product was ticking.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateLoss(byte mandate)
    {
        using var ms = Header(UpdateID.EquityBelowTarget, mandate);
        return ms.ToArray();
    }

    /// <summary>Builds a bar update without sending it.</summary>
    /// <param name="update_id">The kind of bar update.</param>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="market">The index of the market, the timeframe, the bar belongs to.</param>
    /// <param name="bar">The bar.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateBar(UpdateID update_id, byte mandate, byte market, RobotAPI.xBar bar)
    {
        using var ms = Header(update_id, mandate);
        ms.WriteByte(market);
        WriteBar(ms, bar);
        return ms.ToArray();
    }

    /// <summary>Builds the update of a market that hears every tick: in place of a closed bar, the tick alone, from which Python builds the bars.</summary>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="market">The index of the market.</param>
    /// <param name="tick">The tick.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateTickBar(byte mandate, byte market, RobotAPI.xTick tick)
    {
        using var ms = Header(UpdateID.BarClosed, mandate);
        ms.WriteByte(market);
        WriteTick(ms, tick);
        return ms.ToArray();
    }

    /// <summary>Builds an order update, carrying the mandate's bar, without sending it.</summary>
    /// <param name="update_id">The kind of order update.</param>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="bar">The current bar of the mandate's first market.</param>
    /// <param name="order">The pending order.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateOrder(UpdateID update_id, byte mandate, RobotAPI.xBar bar, PendingOrder order)
    {
        using var ms = Header(update_id, mandate);
        WriteBar(ms, bar);
        WriteOrder(ms, order);
        return ms.ToArray();
    }

    /// <summary>Builds a position update, carrying the mandate's bar, without sending it.</summary>
    /// <param name="update_id">The kind of position update.</param>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="bar">The current bar of the mandate's first market.</param>
    /// <param name="position">The position.</param>
    /// <param name="margin">The used margin of the account.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdatePosition(UpdateID update_id, byte mandate, RobotAPI.xBar bar, Position position, double margin)
    {
        using var ms = Header(update_id, mandate);
        WriteBar(ms, bar);
        WritePosition(ms, position, margin);
        return ms.ToArray();
    }

    /// <summary>Builds an update that carries a position and the trade it produced, without sending it.</summary>
    /// <param name="update_id">The kind of update.</param>
    /// <param name="mandate">The index of the mandate.</param>
    /// <param name="bar">The current bar of the mandate's first market.</param>
    /// <param name="position">The position.</param>
    /// <param name="trade">The historical trade.</param>
    /// <param name="margin">The used margin of the account.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdatePositionTrade(UpdateID update_id, byte mandate, RobotAPI.xBar bar, Position position, HistoricalTrade trade, double margin)
    {
        using var ms = Header(update_id, mandate);
        WriteBar(ms, bar);
        WritePosition(ms, position, margin);
        WriteTrade(ms, trade);
        return ms.ToArray();
    }

    /// <summary>Builds a margin call update without sending it.</summary>
    /// <param name="mandate">The index of a mandate of the product that was ticking.</param>
    /// <param name="level">The margin level of the account in percent.</param>
    /// <param name="threshold">The margin call threshold that was reached.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateMarginCall(byte mandate, double level, double threshold)
    {
        using var ms = Header(UpdateID.MarginCallTrigger, mandate);
        ms.Write(BitConverter.GetBytes(level), 0, 8);
        ms.Write(BitConverter.GetBytes(threshold), 0, 8);
        return ms.ToArray();
    }

    /// <summary>Builds an update that reports an action the broker refused, without sending it.</summary>
    /// <param name="mandate">The index of the mandate of the action.</param>
    /// <param name="action_id">The action that was denied.</param>
    /// <param name="reason">The reason of the refusal.</param>
    /// <returns>The record.</returns>
    public byte[] BuildUpdateDenied(byte mandate, ActionID action_id, string reason)
    {
        using var ms = Header(UpdateID.Denied, mandate);
        ms.WriteByte((byte)action_id);
        WriteString(ms, reason);
        return ms.ToArray();
    }

    /// <summary>Sends a record built earlier.</summary>
    /// <param name="record">The record.</param>
    public void SendRecord(byte[] record)
    {
        Send(record);
    }
}