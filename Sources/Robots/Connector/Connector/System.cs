using System;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Text;
using cAlgo.API;
using cAlgo.API.Internals;

namespace Connector;

public class SystemAPI : IDisposable
{
    private readonly TransportAPI _transport_;

    public SystemAPI(Robot robot, VerboseLevel console, string iid)
    {
        _transport_ = new TransportAPI(robot, console, iid);
    }

    public bool PeerDead => _transport_.PeerDead;

    public void Stopping() => _transport_.Stopping();

    public void Watchdog(System.Diagnostics.Process peer) => _transport_.Watchdog(peer);

    public void Beat() => _transport_.Beat();

    public void Timeout(long milliseconds) => _transport_.Timeout(milliseconds);

    public void Deadline(long milliseconds) => _transport_.Deadline(milliseconds);

    private void Send(byte[] data) => _transport_.Send(data);

    public byte[] Receive() => _transport_.Receive();

    public void Dispose() => _transport_.Dispose();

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

    private static double NanIfNull(double? value)
    {
        return value ?? double.NaN;
    }

    private static PositionTypeID ParsePositionType(string comment)
    {
        if (comment == null) return PositionTypeID.Normal;
        if (Enum.TryParse<PositionTypeID>(comment.Split('|')[0], out var result)) return result;
        return PositionTypeID.Normal;
    }

    private static void WriteAccount(MemoryStream ms, IAccount account, AccountType type)
    {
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

    private static void WriteSymbol(MemoryStream ms, Symbol symbol)
    {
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

    private static void WriteOrder(MemoryStream ms, PendingOrder order)
    {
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
        ms.Write(BitConverter.GetBytes(position.NetProfit), 0, 8);
        ms.Write(BitConverter.GetBytes(position.Margin), 0, 8);
        ms.Write(BitConverter.GetBytes(margin), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(position.StopLoss)), 0, 8);
        ms.Write(BitConverter.GetBytes(NanIfNull(position.TakeProfit)), 0, 8);
        WriteString(ms, position.Label);
    }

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

    private static MemoryStream Header(UpdateID update_id, byte lane)
    {
        var ms = new MemoryStream();
        ms.WriteByte((byte)update_id);
        ms.WriteByte(lane);
        return ms;
    }

    public void SendUpdateInit(int pid)
    {
        using var ms = Header(UpdateID.Init, 0);
        ms.Write(BitConverter.GetBytes(pid), 0, 4);
        Send(ms.ToArray());
    }

    public void SendUpdateComplete()
    {
        Send(new[] { (byte)UpdateID.Complete, (byte)0 });
    }

    public void SendUpdateExecution()
    {
        Send(new[] { (byte)UpdateID.Execution, (byte)0 });
    }

    public void SendUpdateShutdown()
    {
        Send(new[] { (byte)UpdateID.Shutdown, (byte)0 });
    }

    public void SendUpdateAccount(IAccount account, AccountType type)
    {
        using var ms = Header(UpdateID.Account, 0);
        WriteAccount(ms, account, type);
        Send(ms.ToArray());
    }

    public void SendUpdateSymbol(byte lane, Symbol symbol)
    {
        using var ms = Header(UpdateID.Security, lane);
        WriteSymbol(ms, symbol);
        Send(ms.ToArray());
    }

    public byte[] BuildUpdateTick(UpdateID update_id, byte lane, RobotAPI.xTick tick)
    {
        using var ms = Header(update_id, lane);
        WriteTick(ms, tick);
        return ms.ToArray();
    }

    public byte[] BuildUpdateBar(UpdateID update_id, byte lane, byte market, RobotAPI.xBar bar)
    {
        using var ms = Header(update_id, lane);
        ms.WriteByte(market);
        WriteBar(ms, bar);
        return ms.ToArray();
    }

    public byte[] BuildUpdateOrder(UpdateID update_id, byte lane, RobotAPI.xBar bar, PendingOrder order)
    {
        using var ms = Header(update_id, lane);
        WriteBar(ms, bar);
        WriteOrder(ms, order);
        return ms.ToArray();
    }

    public byte[] BuildUpdatePosition(UpdateID update_id, byte lane, RobotAPI.xBar bar, Position position, double margin)
    {
        using var ms = Header(update_id, lane);
        WriteBar(ms, bar);
        WritePosition(ms, position, margin);
        return ms.ToArray();
    }

    public byte[] BuildUpdatePositionTrade(UpdateID update_id, byte lane, RobotAPI.xBar bar, Position position, HistoricalTrade trade, double margin)
    {
        using var ms = Header(update_id, lane);
        WriteBar(ms, bar);
        WritePosition(ms, position, margin);
        WriteTrade(ms, trade);
        return ms.ToArray();
    }

    public byte[] BuildUpdateMarginCall(byte lane, double level, double threshold)
    {
        using var ms = Header(UpdateID.MarginCallTrigger, lane);
        ms.Write(BitConverter.GetBytes(level), 0, 8);
        ms.Write(BitConverter.GetBytes(threshold), 0, 8);
        return ms.ToArray();
    }

    public byte[] BuildUpdateDenied(byte lane, ActionID action_id, string reason)
    {
        using var ms = Header(UpdateID.Denied, lane);
        ms.WriteByte((byte)action_id);
        WriteString(ms, reason);
        return ms.ToArray();
    }

    public void SendRecord(byte[] record)
    {
        Send(record);
    }
}