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
    /// Validates a SID pointer resides inside [bufferBase, bufferBase + bufferLen),
    /// has revision 1, at most 15 sub-authorities, and that its complete structure
    /// fits inside the buffer. Offset/size arithmetic is done in 64-bit.
    /// </summary>
    public static bool TryGetSidSizeInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr, out int sidOffset, out int sidSize)
    {
        sidOffset = 0;
        sidSize = 0;
        if (bufferBase == IntPtr.Zero || sidPtr == IntPtr.Zero || bufferLen <= 0)
            return false;
        long baseAddress = bufferBase.ToInt64();
        long ptrAddress = sidPtr.ToInt64();
        if (ptrAddress < baseAddress)
            return false;
        long offset = ptrAddress - baseAddress;
        if (offset < 0 || offset > int.MaxValue)
            return false;
        if (offset + 8L > (long)bufferLen)
            return false;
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
        if (revision != 1)
            return false;
        if (subAuthCount > 15)
            return false;
        long size = 8L + ((long)subAuthCount * 4L);
        if (size > int.MaxValue || offset + size > (long)bufferLen)
            return false;
        sidOffset = (int)offset;
        sidSize = (int)size;
        return true;
    }

    /// <summary>
    /// Validates that a SID structure lies completely inside a buffer.
    /// </summary>
    public static bool IsValidSidInBuffer(IntPtr bufferBase, int bufferLen, IntPtr sidPtr)
    {
        int sidOffset;
        int sidSize;
        return TryGetSidSizeInBuffer(bufferBase, bufferLen, sidPtr, out sidOffset, out sidSize);
    }

    /// <summary>
    /// Computes the architecture-correct TOKEN_GROUPS / TOKEN_RESTRICTED_SIDS
    /// layout for a pointer size (4 or 8 bytes) and entry count. The header is a
    /// 4-byte count padded to pointer alignment; each entry is pointer + 4-byte
    /// attributes padded to pointer alignment. Returns false for unsupported
    /// pointer sizes, out-of-range counts, misaligned/non-canonical layout, or
    /// arithmetic overflow.
    /// </summary>
    public static bool TryComputeSidArrayLayout(int pointerSize, int count, out int headerOffset, out int stride, out long entriesEnd)
    {
        headerOffset = 0;
        stride = 0;
        entriesEnd = 0;
        if (pointerSize != 4 && pointerSize != 8)
            return false;
        if (count < 0 || count > 10000)
            return false;
        int rawHeader = 4;
        headerOffset = ((rawHeader + pointerSize - 1) / pointerSize) * pointerSize;
        int rawEntry = pointerSize + 4;
        stride = ((rawEntry + pointerSize - 1) / pointerSize) * pointerSize;
        if ((headerOffset % pointerSize) != 0)
            return false;
        if ((stride % pointerSize) != 0)
            return false;
        if (stride < pointerSize + 4)
            return false;
        if (headerOffset < 4)
            return false;
        long total = (long)headerOffset + ((long)count * (long)stride);
        if (total < 0 || total > int.MaxValue)
            return false;
        entriesEnd = total;
        return true;
    }

    /// <summary>
    /// Safely reads a pointer from a buffer at the given offset.
    /// Returns IntPtr.Zero if the offset is out of range.
    /// </summary>
    public static IntPtr ReadPointer(IntPtr bufferBase, int bufferLen, int offset)
    {
        if (bufferBase == IntPtr.Zero || offset < 0 || bufferLen <= 0)
            return IntPtr.Zero;
        if ((long)offset + (long)IntPtr.Size > (long)bufferLen)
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
        if (bufferBase == IntPtr.Zero || offset < 0 || bufferLen <= 0)
            return false;
        if ((long)offset + 4L > (long)bufferLen)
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
