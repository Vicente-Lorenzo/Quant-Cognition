#pragma warning disable CA1416

using System;
using System.IO.MemoryMappedFiles;
using System.Threading;
using cAlgo.API;

namespace Connector;

/// <summary>Raised when the Python peer has exited or gone silent, to unblock a transport call.</summary>
public class PeerExitException : Exception
{
    /// <summary>Creates the exception.</summary>
    /// <param name="message">The reason the peer is gone.</param>
    public PeerExitException(string message) : base(message) { }
}

/// <summary>Shared-memory channel to the Python process: one buffer per direction, paired events for the handshake of each message, and a heartbeat in both directions.</summary>
public class TransportAPI : IDisposable
{
    /// <summary>Robot stopped when the peer exits or requests a stop.</summary>
    private readonly Robot _robot_;
    /// <summary>Logger of the transport.</summary>
    private readonly Logging _console_;
    /// <summary>Whether the transport has been disposed.</summary>
    private volatile bool _disposed_;
    /// <summary>Whether the Python peer has exited or gone silent.</summary>
    private volatile bool _peer_dead_;
    /// <summary>Whether the robot is already stopping, so a peer exit is expected.</summary>
    private volatile bool _stopping_;

    /// <summary>Buffer carrying the updates from the robot to Python.</summary>
    private readonly MemoryMappedFile _update_mmf_;
    /// <summary>Buffer carrying the actions from Python to the robot.</summary>
    private readonly MemoryMappedFile _action_mmf_;
    /// <summary>View over the update buffer.</summary>
    private readonly MemoryMappedViewAccessor _update_view_;
    /// <summary>View over the action buffer.</summary>
    private readonly MemoryMappedViewAccessor _action_view_;
    /// <summary>Signaled when an update is ready to be read by Python.</summary>
    private readonly EventWaitHandle _ur_;
    /// <summary>Signaled when Python has consumed the update.</summary>
    private readonly EventWaitHandle _uc_;
    /// <summary>Signaled when an action is ready to be read by the robot.</summary>
    private readonly EventWaitHandle _ar_;
    /// <summary>Signaled when the robot has consumed the action.</summary>
    private readonly EventWaitHandle _ac_;
    /// <summary>Manual-reset event that Python sets to ask the robot to stop, and the robot sets when it disposes.</summary>
    private readonly EventWaitHandle _stop_;
    /// <summary>Buffer of the two heartbeats: the robot's at offset 0 and Python's at offset 8.</summary>
    private readonly MemoryMappedFile _beat_mmf_;
    /// <summary>View over the heartbeat buffer.</summary>
    private readonly MemoryMappedViewAccessor _beat_view_;
    /// <summary>Milliseconds of peer silence after which the peer is declared dead; zero disables it.</summary>
    private long _timeout_;
    /// <summary>Tick count after which an unanswered handshake fails; zero means no deadline.</summary>
    private long _deadline_;

    /// <summary>Size in bytes of each message buffer: a four-byte length followed by the payload.</summary>
    private const int BUF_SIZE = 4096;
    /// <summary>Size in bytes of the heartbeat buffer.</summary>
    private const int BEAT_SIZE = 16;
    /// <summary>Milliseconds between the checks made while waiting for the peer.</summary>
    private const int POLL_MS = 500;

    /// <summary>Creates or opens the shared memory and the events named after the instance identifier and starts listening for the stop event.</summary>
    /// <param name="robot">The robot that is stopped when the peer exits or requests a stop.</param>
    /// <param name="console">The verbosity of the transport log.</param>
    /// <param name="iid">The instance identifier shared with Python, used to name the shared objects.</param>
    public TransportAPI(Robot robot, VerboseLevel console, string iid)
    {
        _robot_ = robot;
        _console_ = new Logging(robot, "Transport", console);
        var prefix = $"cAlgo_{iid}";
        _update_mmf_ = MemoryMappedFile.CreateOrOpen($"{prefix}_update", BUF_SIZE);
        _action_mmf_ = MemoryMappedFile.CreateOrOpen($"{prefix}_action", BUF_SIZE);
        _update_view_ = _update_mmf_.CreateViewAccessor();
        _action_view_ = _action_mmf_.CreateViewAccessor();
        _ur_ = new EventWaitHandle(false, EventResetMode.AutoReset, $"{prefix}_ur");
        _uc_ = new EventWaitHandle(false, EventResetMode.AutoReset, $"{prefix}_uc");
        _ar_ = new EventWaitHandle(false, EventResetMode.AutoReset, $"{prefix}_ar");
        _ac_ = new EventWaitHandle(false, EventResetMode.AutoReset, $"{prefix}_ac");
        _stop_ = new EventWaitHandle(false, EventResetMode.ManualReset, $"{prefix}_stop");
        _beat_mmf_ = MemoryMappedFile.CreateOrOpen($"{prefix}_beat", BEAT_SIZE);
        _beat_view_ = _beat_mmf_.CreateViewAccessor();
        _console_.Debug($"Connect Operation: Created Shared Memory (iid {iid})");
        Listen();
    }

    /// <summary>Waits on a background task for the stop event and stops the robot when Python sets it.</summary>
    private void Listen()
    {
        System.Threading.Tasks.Task.Run(() =>
        {
            try
            {
                _stop_.WaitOne();
                if (_disposed_ || _stopping_) return;
                _console_.Info("Stop Operation: Requested · Stop Event");
                _robot_.Stop();
            }
            catch (Exception e)
            {
                _console_.Warning($"Stop Operation: Failed · {e.Message}");
            }
        });
    }

    /// <summary>Whether the Python peer has exited or gone silent.</summary>
    public bool PeerDead => _peer_dead_;

    /// <summary>Marks the robot as stopping, so a peer exit is no longer reported as a failure.</summary>
    public void Stopping() => _stopping_ = true;

    /// <summary>Writes the robot's heartbeat, the current tick count, into the heartbeat buffer.</summary>
    public void Beat()
    {
        if (!_disposed_) _beat_view_.Write(0, Environment.TickCount64);
    }

    /// <summary>Sets the peer silence limit.</summary>
    /// <param name="milliseconds">The silence after which the peer is declared dead; zero disables the check.</param>
    public void Timeout(long milliseconds) => _timeout_ = milliseconds;

    /// <summary>Sets the deadline for the peer to answer the handshake.</summary>
    /// <param name="milliseconds">The time allowed from now; zero or less clears the deadline.</param>
    public void Deadline(long milliseconds) => _deadline_ = milliseconds > 0 ? Environment.TickCount64 + milliseconds : 0;

    /// <summary>Marks the peer as dead and unblocks the caller with an exception.</summary>
    /// <param name="reason">The reason, logged and carried by the exception.</param>
    /// <exception cref="PeerExitException">Always.</exception>
    private void Silenced(string reason)
    {
        _peer_dead_ = true;
        _console_.Warning($"Watchdog Operation: Python {reason} · Transport Will Unblock");
        throw new PeerExitException(reason);
    }

    /// <summary>Watches the Python process on a background task and stops the robot when it exits.</summary>
    /// <param name="peer">The Python process to watch; nothing is watched when it is null.</param>
    public void Watchdog(System.Diagnostics.Process peer)
    {
        if (peer == null) return;
        System.Threading.Tasks.Task.Run(() =>
        {
            try
            {
                peer.WaitForExit();
                _peer_dead_ = true;
                if (_disposed_ || _stopping_) return;
                int? exitCode = null;
                try { exitCode = peer.ExitCode; } catch (Exception) { }
                _console_.Warning($"Watchdog Operation: Python Process Exited (code {exitCode?.ToString() ?? "N/A"}) · Transport Will Unblock");
                _robot_.Stop();
            }
            catch (Exception e)
            {
                _console_.Warning($"Watchdog Operation: Failed · {e.Message}");
            }
        });
    }

    /// <summary>Writes a message into the update buffer, preceded by its length.</summary>
    /// <param name="data">The message.</param>
    private void WriteBuffer(byte[] data)
    {
        _update_view_.Write(0, (uint)data.Length);
        _update_view_.WriteArray(4, data, 0, data.Length);
    }

    /// <summary>Reads the message that Python left in the action buffer.</summary>
    /// <returns>The message bytes.</returns>
    private byte[] ReadBuffer()
    {
        uint size = _action_view_.ReadUInt32(0);
        byte[] data = new byte[size];
        _action_view_.ReadArray(4, data, 0, (int)size);
        return data;
    }

    /// <summary>Blocks until the event is signaled, beating the heartbeat and checking the peer at each poll.</summary>
    /// <param name="handle">The event to wait for.</param>
    /// <exception cref="PeerExitException">The peer has exited, missed the handshake deadline or stayed silent for longer than the timeout.</exception>
    private void WaitFor(EventWaitHandle handle)
    {
        // Polling instead of one long wait lets a dead or silent peer be detected, since the event would never be set again.
        while (true)
        {
            if (_peer_dead_) throw new PeerExitException("Python process exited");
            Beat();
            if (handle.WaitOne(POLL_MS)) return;
            var now = Environment.TickCount64;
            if (_deadline_ > 0 && now > _deadline_) Silenced("Did Not Answer The Handshake In Time");
            var peer = _beat_view_.ReadInt64(8);
            if (_timeout_ > 0 && peer > 0 && now - peer > _timeout_) Silenced($"Silent For {(now - peer) / 1000}s");
        }
    }

    /// <summary>Sends an update to Python and blocks until Python has consumed it.</summary>
    /// <param name="data">The update.</param>
    /// <exception cref="PeerExitException">The peer has exited or stopped answering.</exception>
    public void Send(byte[] data)
    {
        if (_peer_dead_) throw new PeerExitException("Python process exited");
        WriteBuffer(data);
        _ur_.Set();
        WaitFor(_uc_);
    }

    /// <summary>Blocks until Python sends an action and returns it.</summary>
    /// <returns>The action bytes.</returns>
    /// <exception cref="PeerExitException">The peer has exited or stopped answering.</exception>
    public byte[] Receive()
    {
        WaitFor(_ar_);
        byte[] data = ReadBuffer();
        _ac_.Set();
        return data;
    }

    /// <summary>Releases the shared memory and the events and sets the stop event, once.</summary>
    public void Dispose()
    {
        if (_disposed_) return;
        _disposed_ = true;
        _update_view_?.Dispose();
        _action_view_?.Dispose();
        _update_mmf_?.Dispose();
        _action_mmf_?.Dispose();
        _ur_?.Dispose();
        _uc_?.Dispose();
        _ar_?.Dispose();
        _ac_?.Dispose();
        _beat_view_?.Dispose();
        _beat_mmf_?.Dispose();
        _stop_?.Set();
        _stop_?.Dispose();
        _console_.Debug("Disconnect Operation: Disposed Transport");
    }
}
