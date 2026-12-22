// fake-interop.cs - SYNTHETIC, non-native P36Interop for safe tests.
// Implements the complete production static surface without any real OS
// process, token, handle, or SID API calls. All handles are synthetic integer
// IDs mapped in managed dictionaries; all token buffers are deterministic
// unmanaged fixtures written into caller-allocated HGlobal buffers.
// Scenario configuration comes from the P36_SYNTH_SCENARIO environment
// variable as semicolon-separated key=value pairs.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class P36Interop
{
    public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    public const uint TOKEN_QUERY = 0x0008;
    public const int TokenUser = 1;
    public const int TokenGroups = 2;
    public const int TokenRestrictedSids = 11;
    public const int ProcessProtectionLevelInfoClass = 7;

    [StructLayout(LayoutKind.Sequential)]
    public struct LUID
    {
        public uint LowPart;
        public int HighPart;
    }

    [StructLayout(LayoutKind.Sequential, Size = 4)]
    public struct ProcessProtectionLevelInfo
    {
        public uint Level;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct TOKEN_USER
    {
        public IntPtr User;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct SID_AND_ATTRIBUTES
    {
        public IntPtr Sid;
        public uint Attributes;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct TOKEN_GROUPS_HEADER
    {
        public int GroupCount;
    }

    public sealed class SyntheticUser
    {
        public string Value { get; set; }
    }

    public sealed class SyntheticIdentity
    {
        public string Name { get; set; }
        public SyntheticUser User { get; set; }
    }

    public sealed class SyntheticRuntimeInfo
    {
        public int PsMajor { get; set; }
        public int PsMinor { get; set; }
        public string PsEdition { get; set; }
        public bool Process64Bit { get; set; }
        public bool Os64Bit { get; set; }
        public int ClrMajor { get; set; }
        public int ClrMinor { get; set; }
        public int ClrBuild { get; set; }
        public string RuntimeDirectory { get; set; }
    }

    private sealed class ProcessState
    {
        public int Pid;
        public int ActualPid;
        public long CreationTime;
        public string ImagePath;
        public int Protection;
    }

    private sealed class TokenState
    {
        public bool IsPreflight;
    }

    private sealed class TokenSpec
    {
        public int Required = 8;
        public string Sizing = "normal"; // normal | firstOk | unexpected | zero | negative
        public bool AlwaysFail = false;
        public bool SecondFail = false;
        public bool ReturnedZero = false;
        public bool ReturnedTooLarge = false;
        public int ReturnedOverride = -1;
        public Action<IntPtr, int> Fill;
    }

    private static readonly object Gate = new object();
    private static readonly Dictionary<string, string> CfgMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    private static readonly Dictionary<long, string> SidStrings = new Dictionary<long, string>();
    private static readonly Dictionary<long, ProcessState> Processes = new Dictionary<long, ProcessState>();
    private static readonly Dictionary<long, TokenState> Tokens = new Dictionary<long, TokenState>();
    private static long NextProcessHandle = 0x51000;
    private static long NextTokenHandle = 0x61000;
    private static int LastErrorValue = 0;

    static P36Interop()
    {
        ResetFromEnvironment();
    }

    // Test-only call trace used to prove that invalid configuration is rejected
    // before any native-like interop operation is reached. Writes only the API
    // name to the path in P36_SYNTH_CALL_TRACE; never affects behavior.
    private static void RecordCall(string api)
    {
        try
        {
            string path = Environment.GetEnvironmentVariable("P36_SYNTH_CALL_TRACE");
            if (string.IsNullOrEmpty(path)) return;
            lock (Gate)
            {
                File.AppendAllText(path, api + "\n", new UTF8Encoding(false));
            }
        }
        catch { }
    }

    public static void ResetFromEnvironment()
    {
        lock (Gate)
        {
            CfgMap.Clear();
            SidStrings.Clear();
            Processes.Clear();
            Tokens.Clear();
            NextProcessHandle = 0x51000;
            NextTokenHandle = 0x61000;
            LastErrorValue = 0;
            string raw = Environment.GetEnvironmentVariable("P36_SYNTH_SCENARIO") ?? "";
            foreach (string part in raw.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                int eq = part.IndexOf('=');
                if (eq <= 0) continue;
                string key = part.Substring(0, eq).Trim();
                string val = part.Substring(eq + 1).Trim();
                if (key.Length > 0) CfgMap[key] = val;
            }
        }
    }

    private static string Cfg(string key, string defVal)
    {
        string v;
        return CfgMap.TryGetValue(key, out v) ? v : defVal;
    }

    private static bool Flag(string key)
    {
        return Cfg(key, "0") == "1";
    }

    private static int IntCfg(string key, int defVal)
    {
        int v;
        return int.TryParse(Cfg(key, ""), NumberStyles.Integer, CultureInfo.InvariantCulture, out v) ? v : defVal;
    }

    private static int OptIntCfg(string key, int defVal)
    {
        string raw = Cfg(key, "");
        if (raw.Length == 0) return defVal;
        int v;
        return int.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out v) ? v : defVal;
    }

    // ---- Synthetic identity and error provider ----
    public static SyntheticIdentity GetSyntheticCurrentIdentity()
    {
        return new SyntheticIdentity
        {
            Name = Cfg("identityName", "SYNTH\\p36user"),
            User = new SyntheticUser
            {
                Value = Cfg("identitySid", "S-1-5-21-880000001-880000002-880000003-1001")
            }
        };
    }

    public static IntPtr GetSyntheticCurrentProcessHandle()
    {
        return new IntPtr(0x30000);
    }

    public static int GetSyntheticLastWin32Error()
    {
        lock (Gate) { return LastErrorValue; }
    }

    public static SyntheticRuntimeInfo GetSyntheticRuntimeInfo()
    {
        return new SyntheticRuntimeInfo
        {
            PsMajor = IntCfg("rtPsMajor", 5),
            PsMinor = IntCfg("rtPsMinor", 1),
            PsEdition = Cfg("rtPsEdition", "Desktop"),
            Process64Bit = Cfg("rtProcess64", "1") == "1",
            Os64Bit = Cfg("rtOs64", "1") == "1",
            ClrMajor = IntCfg("rtClrMajor", 4),
            ClrMinor = IntCfg("rtClrMinor", 0),
            ClrBuild = IntCfg("rtClrBuild", 30319),
            RuntimeDirectory = Cfg("rtRuntimeDir", "C:\\Windows\\Microsoft.NET\\Framework64\\v4.0.30319\\")
        };
    }

    // ---- Synthetic process API surface ----
    public static IntPtr OpenProcess(uint desiredAccess, bool inheritHandle, int pid)
    {
        RecordCall("OpenProcess");
        long sleepMs = IntCfg("hangOnOpenProcessMs", 0);
        if (sleepMs > 0) Thread.Sleep((int)Math.Min(sleepMs, 120000L));
        if (Flag("crashOnOpenProcess"))
        {
            throw new InvalidOperationException("SYNTH_CHILD_CRASH");
        }
        lock (Gate)
        {
            if (Flag("openFail"))
            {
                LastErrorValue = IntCfg("openError", 5);
                return IntPtr.Zero;
            }
            int handleId = (int)NextProcessHandle++;
            if (Flag("pidMismatch"))
            {
                // stored below
            }
            string leaf = Cfg("imageLeaf", "synth-p36-target.exe");
            if (Flag("imageMismatch")) leaf = "wrong-synth.exe";
            var ps = new ProcessState
            {
                Pid = pid,
                ActualPid = Flag("pidMismatch") ? pid + 1 : pid,
                CreationTime = Flag("creationAfterBand") ? 9000000000000000000L : 1000L,
                ImagePath = "C:\\Synthetic\\" + leaf,
                Protection = IntCfg("protectionValue", 4)
            };
            Processes[handleId] = ps;
            LastErrorValue = 0;
            return new IntPtr(handleId);
        }
    }

    public static bool CloseHandle(IntPtr hObject)
    {
        RecordCall("CloseHandle");
        lock (Gate)
        {
            long h = hObject.ToInt64();
            ProcessState ps;
            if (Processes.TryGetValue(h, out ps))
            {
                Processes.Remove(h);
                if (Flag("processCloseFail"))
                {
                    LastErrorValue = IntCfg("processCloseError", 6);
                    return false;
                }
                LastErrorValue = 0;
                return true;
            }
            TokenState ts;
            if (Tokens.TryGetValue(h, out ts))
            {
                Tokens.Remove(h);
                if (ts.IsPreflight && Flag("preflightCloseFail"))
                {
                    LastErrorValue = IntCfg("preflightCloseError", 6);
                    return false;
                }
                if (!ts.IsPreflight && Flag("tokenCloseFail"))
                {
                    LastErrorValue = IntCfg("tokenCloseError", 6);
                    return false;
                }
                LastErrorValue = 0;
                return true;
            }
            LastErrorValue = 6;
            return false;
        }
    }

    public static int GetProcessId(IntPtr process)
    {
        RecordCall("GetProcessId");
        lock (Gate)
        {
            ProcessState ps;
            if (!Processes.TryGetValue(process.ToInt64(), out ps))
            {
                LastErrorValue = 6;
                return 0;
            }
            LastErrorValue = 0;
            return ps.ActualPid;
        }
    }

    public static bool GetProcessTimes(IntPtr hProcess, out long creationTime, out long exitTime, out long kernelTime, out long userTime)
    {
        RecordCall("GetProcessTimes");
        creationTime = 0; exitTime = 0; kernelTime = 0; userTime = 0;
        lock (Gate)
        {
            ProcessState ps;
            if (!Processes.TryGetValue(hProcess.ToInt64(), out ps))
            {
                LastErrorValue = 6;
                return false;
            }
            if (Flag("timesFail"))
            {
                LastErrorValue = IntCfg("timesError", 5);
                return false;
            }
            creationTime = ps.CreationTime;
            LastErrorValue = 0;
            return true;
        }
    }

    public static bool QueryFullProcessImageNameW(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref int lpdwSize)
    {
        RecordCall("QueryFullProcessImageNameW");
        lock (Gate)
        {
            ProcessState ps;
            if (!Processes.TryGetValue(hProcess.ToInt64(), out ps))
            {
                LastErrorValue = 6;
                return false;
            }
            if (Flag("imageFail"))
            {
                LastErrorValue = IntCfg("imageError", 5);
                return false;
            }
            if (lpExeName == null)
            {
                LastErrorValue = 87;
                return false;
            }
            lpExeName.Length = 0;
            lpExeName.Append(ps.ImagePath);
            lpdwSize = ps.ImagePath.Length;
            LastErrorValue = 0;
            return true;
        }
    }

    public static bool GetProcessInformation(IntPtr hProcess, int processInformationClass, IntPtr processInformation, int processInformationSize)
    {
        RecordCall("GetProcessInformation");
        lock (Gate)
        {
            ProcessState ps;
            if (!Processes.TryGetValue(hProcess.ToInt64(), out ps))
            {
                LastErrorValue = 6;
                return false;
            }
            if (processInformationClass != ProcessProtectionLevelInfoClass)
            {
                LastErrorValue = 87;
                return false;
            }
            if (Flag("protectionFail"))
            {
                LastErrorValue = IntCfg("protectionError", 5);
                return false;
            }
            if (processInformation == IntPtr.Zero || processInformationSize < 4)
            {
                LastErrorValue = 122;
                return false;
            }
            Marshal.WriteInt32(processInformation, 0, ps.Protection);
            LastErrorValue = 0;
            return true;
        }
    }

    // ---- Synthetic token API surface ----
    public static bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle)
    {
        RecordCall("OpenProcessToken");
        tokenHandle = IntPtr.Zero;
        lock (Gate)
        {
            bool isCurrent = processHandle.ToInt64() == 0x30000;
            if (isCurrent)
            {
                if (Flag("preflightOpenTokenFail"))
                {
                    LastErrorValue = IntCfg("preflightOpenTokenError", 5);
                    return false;
                }
                int preId = (int)NextTokenHandle++;
                Tokens[preId] = new TokenState { IsPreflight = true };
                tokenHandle = new IntPtr(preId);
                LastErrorValue = 0;
                return true;
            }
            ProcessState ps;
            if (!Processes.TryGetValue(processHandle.ToInt64(), out ps))
            {
                LastErrorValue = 6;
                return false;
            }
            if (Flag("tokenOpenFail"))
            {
                LastErrorValue = IntCfg("tokenOpenError", 5);
                return false;
            }
            int id = (int)NextTokenHandle++;
            Tokens[id] = new TokenState { IsPreflight = false };
            tokenHandle = new IntPtr(id);
            LastErrorValue = 0;
            return true;
        }
    }

    public static bool LookupPrivilegeValueW(string lpSystemName, string lpPrivilegeName, out LUID lpLuid)
    {
        RecordCall("LookupPrivilegeValueW");
        lpLuid = new LUID();
        lock (Gate)
        {
            if (Flag("lookupFail"))
            {
                LastErrorValue = IntCfg("lookupError", 5);
                return false;
            }
            lpLuid.LowPart = (uint)IntCfg("debugLuidLow", 20);
            lpLuid.HighPart = IntCfg("debugLuidHigh", 0);
            LastErrorValue = 0;
            return true;
        }
    }

    public static bool ConvertSidToStringSidW(IntPtr sid, out IntPtr stringSid)
    {
        RecordCall("ConvertSidToStringSidW");
        stringSid = IntPtr.Zero;
        return false;
    }

    public static IntPtr LocalFree(IntPtr hMem)
    {
        RecordCall("LocalFree");
        return IntPtr.Zero;
    }

    public static bool GetTokenInformation(IntPtr tokenHandle, int tokenInformationClass, IntPtr tokenInformation, int tokenInformationLength, out int returnLength)
    {
        RecordCall("GetTokenInformation");
        returnLength = 0;
        lock (Gate)
        {
            TokenState ts;
            if (!Tokens.TryGetValue(tokenHandle.ToInt64(), out ts))
            {
                LastErrorValue = 6;
                return false;
            }
            TokenSpec spec = ts.IsPreflight ? BuildPreflightSpec(tokenInformationClass) : BuildTargetSpec(tokenInformationClass);
            if (spec == null)
            {
                LastErrorValue = 87;
                return false;
            }
            if (spec.AlwaysFail)
            {
                LastErrorValue = IntCfg("queryFailError", 5);
                return false;
            }
            if (tokenInformationLength == 0)
            {
                if (spec.Sizing == "firstOk")
                {
                    LastErrorValue = 0;
                    returnLength = spec.Required;
                    return true;
                }
                if (spec.Sizing == "unexpected")
                {
                    LastErrorValue = IntCfg("sizingError", 5);
                    returnLength = 0;
                    return false;
                }
                if (spec.Sizing == "zero")
                {
                    LastErrorValue = 122;
                    returnLength = 0;
                    return false;
                }
                if (spec.Sizing == "negative")
                {
                    LastErrorValue = 122;
                    returnLength = -4;
                    return false;
                }
                LastErrorValue = 122;
                returnLength = spec.Required;
                return false;
            }
            if (spec.SecondFail)
            {
                LastErrorValue = IntCfg("secondError", 5);
                returnLength = spec.Required;
                return false;
            }
            if (tokenInformationLength < spec.Required)
            {
                LastErrorValue = 122;
                returnLength = spec.Required;
                return false;
            }
            if (tokenInformation == IntPtr.Zero)
            {
                LastErrorValue = 6;
                returnLength = 0;
                return false;
            }
            if (spec.Fill != null) spec.Fill(tokenInformation, tokenInformationLength);
            if (spec.ReturnedZero)
            {
                LastErrorValue = 0;
                returnLength = 0;
                return true;
            }
            if (spec.ReturnedTooLarge)
            {
                LastErrorValue = 0;
                returnLength = tokenInformationLength + 8;
                return true;
            }
            if (spec.ReturnedOverride >= 0)
            {
                LastErrorValue = 0;
                returnLength = spec.ReturnedOverride;
                return true;
            }
            LastErrorValue = 0;
            returnLength = spec.Required;
            return true;
        }
    }

    // ---- Synthetic SID buffer helpers ----
    private static byte[] BuildSidBytes(string sid)
    {
        if (string.IsNullOrEmpty(sid)) throw new ArgumentException("empty SID");
        string[] p = sid.Split('-');
        if (p.Length < 4 || p[0] != "S") throw new ArgumentException("invalid SID " + sid);
        ulong authority = ulong.Parse(p[2], NumberStyles.Integer, CultureInfo.InvariantCulture);
        int count = p.Length - 3;
        if (count < 0 || count > 15) throw new ArgumentException("invalid SID sub-authority count");
        byte[] bytes = new byte[8 + 4 * count];
        bytes[0] = 1;
        bytes[1] = (byte)count;
        for (int i = 0; i < 6; i++)
        {
            bytes[2 + i] = (byte)((authority >> (8 * (5 - i))) & 0xFF);
        }
        for (int i = 0; i < count; i++)
        {
            uint sub = uint.Parse(p[3 + i], NumberStyles.Integer, CultureInfo.InvariantCulture);
            byte[] sb = BitConverter.GetBytes(sub);
            Buffer.BlockCopy(sb, 0, bytes, 8 + 4 * i, 4);
        }
        return bytes;
    }

    private static void PutSid(IntPtr buffer, int offset, string sid, bool register, int corruptRevision, int corruptCount)
    {
        byte[] bytes = BuildSidBytes(sid);
        if (corruptRevision >= 0) bytes[0] = (byte)corruptRevision;
        if (corruptCount >= 0) bytes[1] = (byte)corruptCount;
        IntPtr addr = new IntPtr(buffer.ToInt64() + offset);
        Marshal.Copy(bytes, 0, addr, bytes.Length);
        if (register) SidStrings[addr.ToInt64()] = sid;
    }

    public static bool TryGetSidSizeInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr, out int sidOffset, out int sidSize)
    {
        RecordCall("TryGetSidSizeInBuffer");
        sidOffset = 0;
        sidSize = 0;
        if (bufferBase == IntPtr.Zero || sidPtr == IntPtr.Zero || bufferLen <= 0) return false;
        long baseAddress = bufferBase.ToInt64();
        long ptrAddress = sidPtr.ToInt64();
        if (ptrAddress < baseAddress) return false;
        long offset = ptrAddress - baseAddress;
        if (offset < 0 || offset > int.MaxValue) return false;
        if (offset + 8L > (long)bufferLen) return false;
        byte revision;
        byte subAuthCount;
        try
        {
            revision = Marshal.ReadByte(sidPtr, 0);
            subAuthCount = Marshal.ReadByte(sidPtr, 1);
        }
        catch
        {
            return false;
        }
        if (revision != 1) return false;
        if (subAuthCount > 15) return false;
        long size = 8L + ((long)subAuthCount * 4L);
        if (size > int.MaxValue || offset + size > (long)bufferLen) return false;
        sidOffset = (int)offset;
        sidSize = (int)size;
        return true;
    }

    public static bool IsValidSidInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr)
    {
        RecordCall("IsValidSidInBuffer");
        int sidOffset;
        int sidSize;
        return TryGetSidSizeInBuffer(bufferBase, bufferLen, sidPtr, out sidOffset, out sidSize);
    }

    public static bool TryComputeSidArrayLayout(int pointerSize, int count, out int headerOffset, out int stride, out long entriesEnd)
    {
        RecordCall("TryComputeSidArrayLayout");
        headerOffset = 0;
        stride = 0;
        entriesEnd = 0;
        if (pointerSize != 4 && pointerSize != 8) return false;
        if (count < 0 || count > 10000) return false;
        int rawHeader = 4;
        headerOffset = ((rawHeader + pointerSize - 1) / pointerSize) * pointerSize;
        int rawEntry = pointerSize + 4;
        stride = ((rawEntry + pointerSize - 1) / pointerSize) * pointerSize;
        if ((headerOffset % pointerSize) != 0) return false;
        if ((stride % pointerSize) != 0) return false;
        if (stride < pointerSize + 4) return false;
        if (headerOffset < 4) return false;
        long total = (long)headerOffset + ((long)count * (long)stride);
        if (total < 0 || total > int.MaxValue) return false;
        entriesEnd = total;
        return true;
    }

    public static string SidToString(IntPtr sidPtr)
    {
        RecordCall("SidToString");
        if (sidPtr == IntPtr.Zero) return null;
        string s;
        lock (Gate)
        {
            return SidStrings.TryGetValue(sidPtr.ToInt64(), out s) ? s : null;
        }
    }

    public static IntPtr ReadPointer(IntPtr bufferBase, int bufferLen, int offset)
    {
        RecordCall("ReadPointer");
        if (offset < 0 || offset + IntPtr.Size > bufferLen) return IntPtr.Zero;
        return Marshal.ReadIntPtr(bufferBase, offset);
    }

    public static bool TryReadInt32(IntPtr bufferBase, int bufferLen, int offset, out int value)
    {
        RecordCall("TryReadInt32");
        value = 0;
        if (offset < 0 || offset + 4 > bufferLen) return false;
        value = Marshal.ReadInt32(bufferBase, offset);
        return true;
    }

    // ---- Scenario spec builders ----
    private static TokenSpec BuildElevationSpec()
    {
        int value = IntCfg("elevationValue", 2);
        int returned = OptIntCfg("elevationReturned", 4);
        var s = new TokenSpec { Required = 4, ReturnedOverride = returned };
        if (Flag("elevationFail")) s.AlwaysFail = true;
        s.Fill = (buf, cap) =>
        {
            if (cap >= 4) Marshal.WriteInt32(buf, 0, value);
        };
        return s;
    }

    private static TokenSpec BuildIntegritySpec()
    {
        string mode = Cfg("preIntegrityMode", "ok");
        string sid = Cfg("integritySid", "S-1-16-12288");
        if (mode == "sidMismatch") sid = "S-1-16-4096";
        byte[] sidBytes = BuildSidBytes(sid);
        int header = IntPtr.Size;
        int sidOff = header;
        int required = header + sidBytes.Length;
        var s = new TokenSpec { Required = required };
        if (ApplySizingMode(s, mode)) return s;
        if (mode == "ok" || mode == "sidMismatch")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                IntPtr sp = new IntPtr(buf.ToInt64() + sidOff);
                Marshal.WriteIntPtr(buf, 0, sp);
                byte[] bytes = BuildSidBytes(sid);
                Marshal.Copy(bytes, 0, sp, bytes.Length);
                SidStrings[sp.ToInt64()] = sid;
            };
        }
        else if (mode == "invalidSidPtr")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, IntPtr.Zero); };
        }
        else if (mode == "sidOutsideBuffer")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + required + 64)); };
        }
        else if (mode == "badRevision")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                PutSid(buf, sidOff, sid, false, 2, -1);
                Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff));
            };
        }
        else if (mode == "badSubAuthCount")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                PutSid(buf, sidOff, sid, false, -1, 16);
                Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff));
            };
        }
        else if (mode == "sidConversionFail")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                PutSid(buf, sidOff, sid, false, -1, -1);
                Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff));
            };
        }
        else if (mode == "truncatedHeader")
        {
            s.ReturnedOverride = header - 4;
            if (s.ReturnedOverride < 1) s.ReturnedOverride = 2;
            s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff)); };
        }
        else if (mode == "sidTruncatedInBuffer")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + required - 4));
            };
        }
        else
        {
            // Unknown mode: fail closed with normal sizing but malformed pointer.
            s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, IntPtr.Zero); };
        }
        return s;
    }

    private static TokenSpec BuildPrivilegeSpec()
    {
        string mode = Cfg("prePrivMode", "ok");
        var entries = new List<int[]>();
        if (mode == "ok") entries.Add(new[] { 20, 0, 2 });
        else if (mode == "missing") entries.Add(new[] { 99, 0, 2 });
        else if (mode == "disabled") entries.Add(new[] { 20, 0, 0 });
        else if (mode == "zero") { }
        else if (mode == "multi") { entries.Add(new[] { 7, 0, 2 }); entries.Add(new[] { 20, 0, 2 }); entries.Add(new[] { 8, 0, 0 }); }
        else if (mode == "invalidCountNegative") entries.Add(new[] { 20, 0, 2 });
        else if (mode == "invalidCountTooLarge") entries.Add(new[] { 20, 0, 2 });
        else if (mode == "truncatedEntry") entries.Add(new[] { 20, 0, 2 });
        else if (mode == "truncatedHeader") entries.Add(new[] { 20, 0, 2 });
        else entries.Add(new[] { 20, 0, 2 });

        int count = entries.Count;
        int required = 4 + count * 12;
        var s = new TokenSpec { Required = required };
        if (ApplySizingMode(s, mode)) return s;
        if (mode == "truncatedHeader")
        {
            s.ReturnedOverride = 2;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 0); };
            return s;
        }
        if (mode == "invalidCountNegative")
        {
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, -1); };
            return s;
        }
        if (mode == "invalidCountTooLarge")
        {
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 10001); };
            return s;
        }
        if (mode == "truncatedEntry")
        {
            s.Required = 4 + 4;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 1); };
            return s;
        }
        s.Fill = (buf, cap) =>
        {
            if (cap >= 4) Marshal.WriteInt32(buf, 0, count);
            for (int i = 0; i < count; i++)
            {
                int off = 4 + i * 12;
                if (off + 12 > cap) return;
                Marshal.WriteInt32(buf, off, entries[i][0]);
                Marshal.WriteInt32(buf, off + 4, entries[i][1]);
                Marshal.WriteInt32(buf, off + 8, entries[i][2]);
            }
        };
        return s;
    }

    private static TokenSpec BuildTokenUserSpec()
    {
        string mode = Cfg("tuMode", "ok");
        string sid = Cfg("tuSid", "S-1-5-21-770000001-770000002-770000003-2001");
        byte[] sidBytes = BuildSidBytes(sid);
        int header = IntPtr.Size == 8 ? 8 : 4;
        int sidOff = header;
        int required = header + sidBytes.Length;
        var s = new TokenSpec { Required = required };
        if (ApplySizingMode(s, mode)) return s;

        if (mode == "truncatedHeader")
        {
            s.ReturnedOverride = 4;
            s.Fill = (buf, cap) => { if (cap >= header) Marshal.WriteIntPtr(buf, 0, IntPtr.Zero); };
            return s;
        }
        if (mode == "invalidSidPtr")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); if (cap >= header) Marshal.WriteIntPtr(buf, 0, IntPtr.Zero); };
            return s;
        }
        if (mode == "sidOutsideBuffer")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); if (cap >= header) Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + required + 64)); };
            return s;
        }
        if (mode == "sidTruncated")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); if (cap >= header) Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + required - 4)); };
            return s;
        }
        if (mode == "badRevision")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); PutSid(buf, sidOff, sid, false, 2, -1); Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff)); };
            return s;
        }
        if (mode == "badSubAuthCount")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); PutSid(buf, sidOff, sid, false, -1, 16); Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff)); };
            return s;
        }
        if (mode == "sidConversionFail")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); PutSid(buf, sidOff, sid, false, -1, -1); Marshal.WriteIntPtr(buf, 0, new IntPtr(buf.ToInt64() + sidOff)); };
            return s;
        }
        if (mode == "sidPointsToHeader")
        {
            s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, buf); };
            return s;
        }
        if (mode == "ok")
        {
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                IntPtr sp = new IntPtr(buf.ToInt64() + sidOff);
                byte[] bytes = BuildSidBytes(sid);
                Marshal.Copy(bytes, 0, sp, bytes.Length);
                Marshal.WriteIntPtr(buf, 0, sp);
                SidStrings[sp.ToInt64()] = sid;
            };
            return s;
        }
        s.Fill = (buf, cap) => { SidStrings.Clear(); Marshal.WriteIntPtr(buf, 0, IntPtr.Zero); };
        return s;
    }

    private static TokenSpec BuildGroupsSpec(bool preflight)
    {
        string mode = preflight ? Cfg("preGroupsMode", "ok") : Cfg("tgMode", "ok");
        int headerOffset = IntPtr.Size == 8 ? 8 : 4;
        int stride = IntPtr.Size == 8 ? 16 : 8;

        TokenSpec sizingSpec;
        if (ApplySizingMode(new TokenSpec(), mode, out sizingSpec))
        {
            // Recompute a valid default fixture for these modes.
            return BuildSidArraySpec(headerOffset, stride, BuildDefaultGroups(preflight, "ok"), mode);
        }
        return BuildSidArraySpec(headerOffset, stride, BuildDefaultGroups(preflight, mode), mode);
    }

    private static TokenSpec BuildRestrictedSpec()
    {
        string mode = Cfg("trMode", "ok");
        int headerOffset = IntPtr.Size == 8 ? 8 : 4;
        int stride = IntPtr.Size == 8 ? 16 : 8;
        return BuildSidArraySpec(headerOffset, stride, BuildDefaultRestricted(mode), mode);
    }

    private static List<KeyValuePair<string, int>> BuildDefaultGroups(bool preflight, string mode)
    {
        var list = new List<KeyValuePair<string, int>>();
        if (preflight)
        {
            if (mode == "missingAdmin")
            {
                list.Add(new KeyValuePair<string, int>("S-1-5-114", 4));
            }
            else if (mode == "disabledAdmin")
            {
                list.Add(new KeyValuePair<string, int>("S-1-5-32-544", 0));
                list.Add(new KeyValuePair<string, int>("S-1-5-114", 4));
            }
            else if (mode == "missingLocal")
            {
                list.Add(new KeyValuePair<string, int>("S-1-5-32-544", 4));
            }
            else if (mode == "disabledLocal")
            {
                list.Add(new KeyValuePair<string, int>("S-1-5-32-544", 4));
                list.Add(new KeyValuePair<string, int>("S-1-5-114", 0));
            }
            else
            {
                list.Add(new KeyValuePair<string, int>("S-1-5-32-544", 4));
                list.Add(new KeyValuePair<string, int>("S-1-5-114", 4));
            }
            return list;
        }
        int count = 2;
        if (mode == "zero") count = 0;
        else if (mode == "one") count = 1;
        else if (mode == "multi") count = 3;
        string[] defaults = new[]
        {
            Cfg("tgSid1", "S-1-5-21-770000001-770000002-770000003-2101"),
            Cfg("tgSid2", "S-1-5-21-770000001-770000002-770000003-2102"),
            Cfg("tgSid3", "S-1-5-21-770000001-770000002-770000003-2103")
        };
        for (int i = 0; i < count; i++) list.Add(new KeyValuePair<string, int>(defaults[i], 4));
        return list;
    }

    private static List<KeyValuePair<string, int>> BuildDefaultRestricted(string mode)
    {
        int count = 2;
        if (mode == "zero") count = 0;
        else if (mode == "one") count = 1;
        else if (mode == "multi") count = 3;
        string[] defaults = new[]
        {
            Cfg("trSid1", "S-1-5-21-770000001-770000002-770000003-2201"),
            Cfg("trSid2", "S-1-5-21-770000001-770000002-770000003-2202"),
            Cfg("trSid3", "S-1-5-21-770000001-770000002-770000003-2203")
        };
        var list = new List<KeyValuePair<string, int>>();
        for (int i = 0; i < count; i++) list.Add(new KeyValuePair<string, int>(defaults[i], 4));
        return list;
    }

    private static TokenSpec BuildSidArraySpec(int headerOffset, int stride, List<KeyValuePair<string, int>> entries, string mode)
    {
        int count = entries.Count;
        int entriesEnd = headerOffset + count * stride;
        int dataOff = entriesEnd;
        var sidOffsets = new List<int>();
        int total = dataOff;
        foreach (var e in entries)
        {
            byte[] sb = BuildSidBytes(e.Key);
            sidOffsets.Add(total);
            total += sb.Length;
        }
        int required = count == 0 ? headerOffset : total;
        var s = new TokenSpec { Required = required };
        if (ApplySizingMode(s, mode)) return s;

        if (mode == "truncatedHeader")
        {
            s.ReturnedOverride = 2;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 0); };
            return s;
        }
        if (mode == "invalidCountNegative")
        {
            s.Required = headerOffset;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, -1); };
            return s;
        }
        if (mode == "invalidCountTooLarge")
        {
            s.Required = headerOffset;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 10001); };
            return s;
        }
        if (mode == "truncatedEntries" || mode == "truncatedEntry")
        {
            s.Required = headerOffset + 8;
            s.Fill = (buf, cap) => { if (cap >= 4) Marshal.WriteInt32(buf, 0, 1); };
            return s;
        }
        if (mode == "invalidSidPointer" || mode == "sidOutsideBuffer" || mode == "sidTruncatedInBuffer")
        {
            s.Required = headerOffset + stride + 8;
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                if (cap >= 4) Marshal.WriteInt32(buf, 0, 1);
                if (cap < headerOffset + stride) return;
                IntPtr ptr = IntPtr.Zero;
                if (mode == "sidOutsideBuffer") ptr = new IntPtr(buf.ToInt64() + s.Required + 64);
                else if (mode == "sidTruncatedInBuffer") ptr = new IntPtr(buf.ToInt64() + s.Required - 4);
                Marshal.WriteIntPtr(buf, headerOffset, ptr);
                Marshal.WriteInt32(buf, headerOffset + IntPtr.Size, 4);
            };
            return s;
        }
        if (mode == "badRevision" || mode == "badSubAuthCount" || mode == "sidConversionFail")
        {
            string sid = entries.Count > 0 ? entries[0].Key : "S-1-5-21-770000001-770000002-770000003-2201";
            byte[] sb = BuildSidBytes(sid);
            int reqOne = headerOffset + stride + sb.Length;
            s.Required = reqOne;
            int dataOne = headerOffset + stride;
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                if (cap >= 4) Marshal.WriteInt32(buf, 0, 1);
                if (cap < reqOne) return;
                int rev = mode == "badRevision" ? 2 : -1;
                int cnt = mode == "badSubAuthCount" ? 16 : -1;
                bool reg = false;
                PutSid(buf, dataOne, sid, reg, rev, cnt);
                Marshal.WriteIntPtr(buf, headerOffset, new IntPtr(buf.ToInt64() + dataOne));
                Marshal.WriteInt32(buf, headerOffset + IntPtr.Size, 4);
            };
            return s;
        }

        if (mode == "sidPointsToHeader" || mode == "sidPointerToEntries")
        {
            s.Required = headerOffset + stride + 8;
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                if (cap >= 4) Marshal.WriteInt32(buf, 0, 1);
                if (cap < headerOffset + stride) return;
                IntPtr ptr = mode == "sidPointsToHeader" ? buf : new IntPtr(buf.ToInt64() + headerOffset);
                Marshal.WriteIntPtr(buf, headerOffset, ptr);
                Marshal.WriteInt32(buf, headerOffset + IntPtr.Size, 4);
            };
            return s;
        }
        if (mode == "sidAliasing")
        {
            string sid1 = entries.Count > 0 ? entries[0].Key : "S-1-5-21-770000001-770000002-770000003-2201";
            byte[] sb1 = BuildSidBytes(sid1);
            int data1 = headerOffset + 2 * stride;
            s.Required = data1 + sb1.Length;
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                if (cap >= 4) Marshal.WriteInt32(buf, 0, 2);
                if (cap < s.Required) return;
                IntPtr sp = new IntPtr(buf.ToInt64() + data1);
                Marshal.Copy(sb1, 0, sp, sb1.Length);
                SidStrings[sp.ToInt64()] = sid1;
                Marshal.WriteIntPtr(buf, headerOffset, sp);
                Marshal.WriteInt32(buf, headerOffset + IntPtr.Size, 4);
                Marshal.WriteIntPtr(buf, headerOffset + stride, sp);
                Marshal.WriteInt32(buf, headerOffset + stride + IntPtr.Size, 4);
            };
            return s;
        }
        if (mode == "sidOverlap")
        {
            string sid1 = entries.Count > 0 ? entries[0].Key : "S-1-5-21-770000001-770000002-770000003-2201";
            byte[] sb1 = BuildSidBytes(sid1);
            int data1 = headerOffset + 2 * stride;
            int need = sb1.Length >= 20 ? sb1.Length : 20;
            s.Required = data1 + need;
            s.Fill = (buf, cap) =>
            {
                SidStrings.Clear();
                if (cap >= 4) Marshal.WriteInt32(buf, 0, 2);
                if (cap < s.Required) return;
                IntPtr sp1 = new IntPtr(buf.ToInt64() + data1);
                Marshal.Copy(sb1, 0, sp1, sb1.Length);
                SidStrings[sp1.ToInt64()] = sid1;
                // Craft a second structurally valid SID header at data1 + 8,
                // overlapping the first SID's sub-authority bytes.
                IntPtr sp2 = new IntPtr(buf.ToInt64() + data1 + 8);
                Marshal.WriteByte(sp2, 0, 1);
                Marshal.WriteByte(sp2, 1, 1);
                Marshal.WriteIntPtr(buf, headerOffset, sp1);
                Marshal.WriteInt32(buf, headerOffset + IntPtr.Size, 4);
                Marshal.WriteIntPtr(buf, headerOffset + stride, sp2);
                Marshal.WriteInt32(buf, headerOffset + stride + IntPtr.Size, 4);
            };
            return s;
        }

        // Normal valid array fixture (also used as base for sizing override modes).
        s.Fill = (buf, cap) =>
        {
            SidStrings.Clear();
            if (cap >= 4) Marshal.WriteInt32(buf, 0, count);
            for (int i = 0; i < count; i++)
            {
                int entryOff = headerOffset + i * stride;
                int sidOff = sidOffsets[i];
                IntPtr sp = new IntPtr(buf.ToInt64() + sidOff);
                byte[] sb = BuildSidBytes(entries[i].Key);
                Marshal.Copy(sb, 0, sp, sb.Length);
                Marshal.WriteIntPtr(buf, entryOff, sp);
                Marshal.WriteInt32(buf, entryOff + IntPtr.Size, entries[i].Value);
                SidStrings[sp.ToInt64()] = entries[i].Key;
            }
        };
        return s;
    }

    private static bool ApplySizingMode(TokenSpec spec, string mode)
    {
        TokenSpec ignored;
        return ApplySizingMode(spec, mode, out ignored);
    }

    private static bool ApplySizingMode(TokenSpec spec, string mode, out TokenSpec original)
    {
        original = spec;
        if (mode == "sizingFirstOk") { spec.Sizing = "firstOk"; return true; }
        if (mode == "unexpectedSizingError" || mode == "sizingUnexpected") { spec.Sizing = "unexpected"; return true; }
        if (mode == "zeroSize") { spec.Sizing = "zero"; return true; }
        if (mode == "negativeSize") { spec.Sizing = "negative"; return true; }
        if (mode == "secondFail") { spec.SecondFail = true; return true; }
        if (mode == "returnedTooLarge") { spec.ReturnedTooLarge = true; return true; }
        if (mode == "returnedZero") { spec.ReturnedZero = true; return true; }
        return false;
    }

    private static TokenSpec BuildPreflightSpec(int infoClass)
    {
        if (infoClass == 18) return BuildElevationSpec();
        if (infoClass == 25) return BuildIntegritySpec();
        if (infoClass == 3) return BuildPrivilegeSpec();
        if (infoClass == 2) return BuildGroupsSpec(true);
        return null;
    }

    private static TokenSpec BuildTargetSpec(int infoClass)
    {
        if (infoClass == 1) return BuildTokenUserSpec();
        if (infoClass == 2) return BuildGroupsSpec(false);
        if (infoClass == 11) return BuildRestrictedSpec();
        if (infoClass == 3) return BuildPrivilegeSpec();
        return null;
    }
}
