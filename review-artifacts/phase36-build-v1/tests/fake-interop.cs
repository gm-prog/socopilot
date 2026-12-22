// fake-interop.cs — synthetic instrumentation stub for ordering tests.
// Test-only. Proves native token operations are not reached before config
// validation. Never shipped in the launcher package.
using System;
using System.IO;
using System.Security.Principal;
using System.Text;

public class P36AceInfo
{
    public string Sid;
    public int AceType;
    public int AccessMask;
    public int AceFlags;
    public bool IsInherited;
}

public class P36ObjectSecurityResult
{
    public bool Ok;
    public string ErrorCode;
    public string OwnerSid;
    public bool DaclProtected;
    public P36AceInfo[] Aces;
    public string FinalPath;
}

public class P36FileReadResult
{
    public bool Ok;
    public string ErrorCode;
    public string OwnerSid;
    public bool DaclProtected;
    public P36AceInfo[] Aces;
    public string FinalPath;
    public byte[] Data;
}

public static class P36Interop
{
    public static int OpenProcessCalls = 0;
    public static int OpenProcessTokenCalls = 0;
    public static int GetTokenInformationCalls = 0;
    public static string CallLog = "";

    public static void ResetCounters()
    {
        OpenProcessCalls = 0;
        OpenProcessTokenCalls = 0;
        GetTokenInformationCalls = 0;
        CallLog = "";
    }

    private static P36AceInfo[] AllowedAces(bool isDirectory)
    {
        string runtime = WindowsIdentity.GetCurrent().User.Value;
        P36AceInfo a = new P36AceInfo();
        a.Sid = "S-1-5-18"; a.AceType = 0; a.AccessMask = 0x1F01FF; a.AceFlags = 0; a.IsInherited = false;
        P36AceInfo b = new P36AceInfo();
        b.Sid = "S-1-5-32-544"; b.AceType = 0; b.AccessMask = 0x1F01FF; b.AceFlags = 0; b.IsInherited = false;
        P36AceInfo c = new P36AceInfo();
        c.Sid = runtime; c.AceType = 0; c.AccessMask = isDirectory ? 0x1200A9 : 0x120089; c.AceFlags = 0; c.IsInherited = false;
        return new P36AceInfo[] { a, b, c };
    }

    public static P36ObjectSecurityResult GetObjectSecurity(string path, bool isDirectory)
    {
        CallLog += isDirectory ? "GetObjectSecurityDir;" : "GetObjectSecurityFile;";
        P36ObjectSecurityResult r = new P36ObjectSecurityResult();
        bool exists = isDirectory ? Directory.Exists(path) : File.Exists(path);
        if (!exists) { r.Ok = false; r.ErrorCode = "not_found"; return r; }
        r.Ok = true;
        r.ErrorCode = "OK";
        r.OwnerSid = "S-1-5-32-544";
        r.DaclProtected = true;
        r.Aces = AllowedAces(isDirectory);
        return r;
    }

    public static P36FileReadResult SecureReadFile(string path)
    {
        CallLog += "SecureReadFile;";
        P36FileReadResult r = new P36FileReadResult();
        if (!File.Exists(path)) { r.Ok = false; r.ErrorCode = "not_found"; return r; }
        r.Ok = true;
        r.ErrorCode = "OK";
        r.OwnerSid = "S-1-5-32-544";
        r.DaclProtected = true;
        r.Aces = AllowedAces(false);
        r.Data = File.ReadAllBytes(path);
        return r;
    }

    [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Sequential)]
    public struct LUID
    {
        public uint LowPart;
        public int HighPart;
    }

    public static IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId)
    {
        OpenProcessCalls++;
        CallLog += "OpenProcess;";
        return IntPtr.Zero;
    }

    public static bool CloseHandle(IntPtr hObject) { return true; }

    public static bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle)
    {
        OpenProcessTokenCalls++;
        CallLog += "OpenProcessToken;";
        TokenHandle = IntPtr.Zero;
        return false;
    }

    public static bool GetTokenInformation(IntPtr TokenHandle, int TokenInformationClass,
        IntPtr TokenInformation, int TokenInformationLength, out int ReturnLength)
    {
        GetTokenInformationCalls++;
        CallLog += "GetTokenInformation;";
        ReturnLength = 0;
        return false;
    }

    public static bool LookupPrivilegeValueW(string lpSystemName, string lpPrivilegeName, out LUID lpLuid)
    {
        lpLuid = new LUID();
        return true;
    }

    public static string SidToString(IntPtr sidPtr) { return null; }
    public static bool IsValidSidInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr) { return false; }
    public static int GetProcessId(IntPtr Process) { return 0; }
    public static bool GetProcessTimes(IntPtr hProcess, out long a, out long b, out long c, out long d)
    { a = 0; b = 0; c = 0; d = 0; return false; }
    public static bool QueryFullProcessImageNameW(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref int lpdwSize) { return false; }
    public static bool GetProcessInformation(IntPtr hProcess, int c, IntPtr p, int s) { return false; }
    public static bool ConvertSidToStringSidW(IntPtr Sid, out IntPtr StringSid) { StringSid = IntPtr.Zero; return false; }
    public static IntPtr LocalFree(IntPtr hMem) { return IntPtr.Zero; }
}
