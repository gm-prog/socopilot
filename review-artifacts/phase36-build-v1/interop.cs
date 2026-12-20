// interop.cs - C# P/Invoke declarations and safe buffer-parsing helpers
// for the Phase 3.6 read-only process-token census.
//
// Architecture: x64 (Windows 11 Home, 64-bit). Structure offsets use
// IntPtr.Size for portability; the deployment target is x64.
//
// SAFETY CONTRACT:
// - No native API is invoked against a real process or token during
//   development or testing. All P/Invoke signatures are compile-only validated.
// - Every buffer is bounded by the actual ReturnLength from GetTokenInformation.
// - All SID pointers are validated to lie completely inside the returned buffer.
// - All arithmetic is checked for overflow.
// - Handles are closed exactly once on every path.

using System;
using System.Runtime.InteropServices;
using System.Text;

public static class P36Interop
{
    // ---- Constants ----
    public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    public const uint TOKEN_QUERY = 0x0008;
    // LookupPrivilegeValueW retrieves the LUID for a named privilege
    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool LookupPrivilegeValueW(string lpSystemName, string lpPrivilegeName, out LUID lpLuid);

    // LUID structure
    [StructLayout(LayoutKind.Sequential)]
    public struct LUID
    {
        public uint LowPart;
        public int HighPart;
    }


    // Token information classes
    public const int TokenUser = 1;
    public const int TokenGroups = 2;
    public const int TokenRestrictedSids = 11;

    // Process information class
    public const int ProcessProtectionLevelInfoClass = 7;

    // ---- Kernel32 ----
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessTimes(IntPtr hProcess,
        out long lpCreationTime, out long lpExitTime,
        out long lpKernelTime, out long lpUserTime);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool QueryFullProcessImageNameW(IntPtr hProcess, uint dwFlags,
        StringBuilder lpExeName, ref int lpdwSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern int GetProcessId(IntPtr Process);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetProcessInformation(IntPtr hProcess, int ProcessInformationClass,
        IntPtr ProcessInformation, int ProcessInformationSize);

    // ---- Advapi32 ----
    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool OpenProcessToken(IntPtr ProcessHandle, uint DesiredAccess, out IntPtr TokenHandle);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool GetTokenInformation(IntPtr TokenHandle, int TokenInformationClass,
        IntPtr TokenInformation, int TokenInformationLength, out int ReturnLength);

    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool ConvertSidToStringSidW(IntPtr Sid, out IntPtr StringSid);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr LocalFree(IntPtr hMem);

    // ---- Safe buffer helpers ----

    /// <summary>
    /// Safely converts a native SID pointer to a string.
    /// Returns null if the pointer is null, invalid, or conversion fails.
    /// The caller must ensure the SID pointer lies inside the returned buffer.
    /// </summary>
    public static string SidToString(IntPtr sidPtr)
    {
        if (sidPtr == IntPtr.Zero)
            return null;
        IntPtr strPtr;
        if (!ConvertSidToStringSidW(sidPtr, out strPtr))
            return null;
        try
        {
            string result = Marshal.PtrToStringUni(strPtr);
            return result;
        }
        finally
        {
            LocalFree(strPtr);
        }
    }

    /// <summary>
    /// Validates that a SID structure lies completely inside a buffer.
    /// Checks the revision, sub-authority count, and that all bytes of the
    /// SID (including all sub-authorities) fit within [bufferBase, bufferBase+bufferLen).
    /// </summary>
    public static bool IsValidSidInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr)
    {
        if (sidPtr == IntPtr.Zero)
            return false;

        // Check that the SID pointer is inside the buffer
        long offset = sidPtr.ToInt64() - bufferBase.ToInt64();
        if (offset < 0 || offset >= bufferLen)
            return false;

        // SID structure: Revision (1 byte), SubAuthorityCount (1 byte),
        // IdentifierAuthority (6 bytes), then SubAuthorityCount * 4 bytes.
        // Minimum SID size = 8 bytes (revision + count + 6-byte authority, 0 sub-auths)
        if (offset + 8 > bufferLen)
            return false;

        byte revision = Marshal.ReadByte(sidPtr, 0);
        if (revision != 1)
            return false;

        byte subAuthCount = Marshal.ReadByte(sidPtr, 1);
        // Sanity: max 15 sub-authorities (SID_MAX_SUB_AUTHORITIES)
        if (subAuthCount > 15)
            return false;

        // Total SID size = 8 + subAuthCount * 4
        int sidSize;
        try
        {
            sidSize = checked(8 + subAuthCount * 4);
        }
        catch (OverflowException)
        {
            return false;
        }

        if (offset + sidSize > bufferLen)
            return false;

        return true;
    }

    /// <summary>
    /// Safely reads a pointer from a buffer at the given offset.
    /// Returns IntPtr.Zero if the offset is out of range.
    /// </summary>
    public static IntPtr ReadPointer(IntPtr bufferBase, int bufferLen, int offset)
    {
        if (offset < 0 || offset + IntPtr.Size > bufferLen)
            return IntPtr.Zero;
        try
        {
            return Marshal.ReadIntPtr(bufferBase, offset);
        }
        catch
        {
            return IntPtr.Zero;
        }
    }

    /// <summary>
    /// Safely reads a 32-bit integer from a buffer at the given offset.
    /// Returns false if out of range.
    /// </summary>
    public static bool TryReadInt32(IntPtr bufferBase, int bufferLen, int offset, out int value)
    {
        value = 0;
        if (offset < 0 || offset + 4 > bufferLen)
            return false;
        try
        {
            value = Marshal.ReadInt32(bufferBase, offset);
            return true;
        }
        catch
        {
            return false;
        }
    }

    /// <summary>
    /// Structure for ProcessProtectionLevelInfo (class 7).
    /// Four-byte result containing the raw protection DWORD.
    /// </summary>
    [StructLayout(LayoutKind.Sequential, Size = 4)]
    public struct ProcessProtectionLevelInfo
    {
        public uint Level;
    }

    /// <summary>
    /// TOKEN_USER structure: contains a single SID pointer.
    /// </summary>
    [StructLayout(LayoutKind.Sequential)]
    public struct TOKEN_USER
    {
        public IntPtr User; // SID pointer
    }

    /// <summary>
    /// SID_AND_ATTRIBUTES structure.
    /// Size is architecture-dependent: pointer + uint + padding.
    /// </summary>
    [StructLayout(LayoutKind.Sequential)]
    public struct SID_AND_ATTRIBUTES
    {
        public IntPtr Sid;
        public uint Attributes;
    }

    /// <summary>
    /// TOKEN_GROUPS structure header: GroupCount followed by
    /// an array of SID_AND_ATTRIBUTES.
    /// On x64: GroupCount at offset 0 (4 bytes), then padding to 8,
    /// array starts at offset 8, stride 16.
    /// On x86: GroupCount at offset 0 (4 bytes), array starts at
    /// offset 4, stride 8.
    /// </summary>
    [StructLayout(LayoutKind.Sequential)]
    public struct TOKEN_GROUPS_HEADER
    {
        public int GroupCount;
    }
}
