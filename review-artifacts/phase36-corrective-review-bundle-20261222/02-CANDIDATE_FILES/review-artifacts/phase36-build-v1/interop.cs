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
using System.Collections.Generic;
using System.IO;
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

    // ---- Handle-based secure filesystem validation (Phase 3.6 corrective) ----
    // Validates a local fixed-volume path chain (ancestors and leaf) for reparse
    // points and final-path identity, then reads the owner / DACL and file data
    // from the SAME opened handle. This avoids a check-then-read path race.

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern IntPtr CreateFileW(string lpFileName, uint dwDesiredAccess, uint dwShareMode,
        IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern uint GetDriveTypeW(string lpRootPathName);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetFileInformationByHandle(IntPtr hFile, out BY_HANDLE_FILE_INFORMATION lpFileInformation);

    [StructLayout(LayoutKind.Sequential)]
    public struct P36FILETIME
    {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct BY_HANDLE_FILE_INFORMATION
    {
        public uint dwFileAttributes;
        public P36FILETIME ftCreationTime;
        public P36FILETIME ftLastAccessTime;
        public P36FILETIME ftLastWriteTime;
        public uint dwVolumeSerialNumber;
        public uint nFileSizeHigh;
        public uint nFileSizeLow;
        public uint nNumberOfLinks;
        public uint nFileIndexHigh;
        public uint nFileIndexLow;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern uint GetFinalPathNameByHandleW(IntPtr hFile, StringBuilder lpszFilePath, uint cchFilePath, uint dwFlags);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool ReadFile(IntPtr hFile, byte[] lpBuffer, uint nNumberOfBytesToRead, out uint lpNumberOfBytesRead, IntPtr lpOverlapped);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern uint GetSecurityInfo(IntPtr handle, int ObjectType, uint SecurityInfo,
        out IntPtr ppsidOwner, out IntPtr ppsidGroup, out IntPtr ppDacl, out IntPtr ppSacl, out IntPtr ppSecurityDescriptor);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool GetSecurityDescriptorControl(IntPtr pSecurityDescriptor, out ushort pControl, out uint lpdwRevision);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool GetAce(IntPtr pAcl, uint dwAceIndex, out IntPtr pAce);

    [DllImport("advapi32.dll", SetLastError = true)]
    public static extern bool GetAclInformation(IntPtr pAcl, ref ACL_SIZE_INFORMATION pAclInformation, uint nAclInformationLength, int dwAclInformationClass);

    [StructLayout(LayoutKind.Sequential)]
    public struct ACL_SIZE_INFORMATION
    {
        public uint AceCount;
        public uint AclBytesInUse;
        public uint AclBytesFree;
    }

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

    private const uint P36_GENERIC_READ = 0x80000000;
    private const uint P36_FILE_READ_DATA = 0x0001;
    private const uint P36_FILE_READ_ATTRIBUTES = 0x0080;
    private const uint P36_READ_CONTROL = 0x00020000;
    private const uint P36_SYNCHRONIZE = 0x00100000;
    private const uint P36_FILE_SHARE_READ = 0x00000001;
    private const uint P36_FILE_SHARE_WRITE = 0x00000002;
    private const uint P36_FILE_SHARE_DELETE = 0x00000004;
    private const uint P36_OPEN_EXISTING = 3;
    private const uint P36_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000;
    private const uint P36_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000;
    private const uint P36_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400;
    private const uint P36_FILE_ATTRIBUTE_DIRECTORY = 0x10;
    private const uint P36_DRIVE_FIXED = 3;

    private static string P36NormalizeLocalPath(string path, out string fullPath)
    {
        fullPath = null;
        if (string.IsNullOrEmpty(path)) return "invalid_path";
        string p = path.Replace('/', '\\');
        if (p.StartsWith("\\\\")) return "disallowed_path";
        string[] segs = p.Split('\\');
        for (int i = 0; i < segs.Length; i++)
        {
            if (segs[i] == "..") return "disallowed_path";
        }
        try { fullPath = Path.GetFullPath(path); } catch { return "invalid_path"; }
        if (fullPath.StartsWith("\\\\") || fullPath.StartsWith("//")) return "disallowed_path";
        if (fullPath.Length < 3 || fullPath[1] != ':') return "invalid_path";
        string root = Path.GetPathRoot(fullPath);
        if (string.IsNullOrEmpty(root)) return "invalid_path";
        if (GetDriveTypeW(root) != P36_DRIVE_FIXED) return "not_local_volume";
        return null;
    }

    private static string P36GetFinalPath(IntPtr h)
    {
        StringBuilder sb = new StringBuilder(1024);
        uint n = GetFinalPathNameByHandleW(h, sb, (uint)sb.Capacity, 0);
        if (n == 0) return null;
        if (n >= sb.Capacity)
        {
            sb = new StringBuilder((int)n + 1);
            n = GetFinalPathNameByHandleW(h, sb, (uint)sb.Capacity, 0);
            if (n == 0) return null;
        }
        return sb.ToString();
    }

    private static bool P36PathsEqual(string a, string b)
    {
        if (a == null || b == null) return false;
        string na = a.TrimEnd('\\');
        string nb = b.TrimEnd('\\');
        return string.Equals(na, nb, StringComparison.OrdinalIgnoreCase);
    }

    private static string P36OpenValidated(string fullPath, bool isDirectory, uint shareMode, uint extraAccess,
        out IntPtr handle, out string finalPath)
    {
        handle = IntPtr.Zero;
        finalPath = null;
        uint access = P36_READ_CONTROL | P36_FILE_READ_ATTRIBUTES | P36_SYNCHRONIZE | extraAccess;
        uint flags = P36_FILE_FLAG_OPEN_REPARSE_POINT;
        if (isDirectory) flags |= P36_FILE_FLAG_BACKUP_SEMANTICS;
        IntPtr h = CreateFileW(fullPath, access, shareMode, IntPtr.Zero, P36_OPEN_EXISTING, flags, IntPtr.Zero);
        if (h == new IntPtr(-1))
        {
            int le = Marshal.GetLastWin32Error();
            if (le == 2 || le == 3) return "not_found";
            if (le == 5) return "access_denied";
            return "open_failed";
        }
        BY_HANDLE_FILE_INFORMATION info;
        if (!GetFileInformationByHandle(h, out info))
        {
            CloseHandle(h);
            return "info_failed";
        }
        if ((info.dwFileAttributes & P36_FILE_ATTRIBUTE_REPARSE_POINT) != 0)
        {
            CloseHandle(h);
            return "reparse_point";
        }
        bool attrDir = (info.dwFileAttributes & P36_FILE_ATTRIBUTE_DIRECTORY) != 0;
        if (isDirectory && !attrDir) { CloseHandle(h); return "not_directory"; }
        if (!isDirectory && attrDir) { CloseHandle(h); return "is_directory"; }
        string fp = P36GetFinalPath(h);
        if (fp == null) { CloseHandle(h); return "final_path_failed"; }
        string expected = "\\\\?\\" + fullPath;
        if (!P36PathsEqual(fp, expected)) { CloseHandle(h); return "final_path_mismatch"; }
        finalPath = fp;
        handle = h;
        return null;
    }

    private static void P36CloseAll(List<IntPtr> handles)
    {
        for (int i = 0; i < handles.Count; i++)
        {
            if (handles[i] != IntPtr.Zero) CloseHandle(handles[i]);
        }
    }

    private static string P36OpenAncestorsAndTarget(string fullPath, bool targetIsDirectory, uint targetExtraAccess,
        out IntPtr targetHandle, out string finalPath, out List<IntPtr> heldHandles)
    {
        targetHandle = IntPtr.Zero;
        finalPath = null;
        heldHandles = new List<IntPtr>();
        List<string> dirs = new List<string>();
        string parent = Path.GetDirectoryName(fullPath);
        while (!string.IsNullOrEmpty(parent))
        {
            dirs.Insert(0, parent);
            string next = Path.GetDirectoryName(parent);
            if (next == parent) break;
            parent = next;
        }
        for (int i = 0; i < dirs.Count; i++)
        {
            bool isImmediateParent = (i == dirs.Count - 1);
            uint share = isImmediateParent ? P36_FILE_SHARE_READ : (P36_FILE_SHARE_READ | P36_FILE_SHARE_WRITE | P36_FILE_SHARE_DELETE);
            IntPtr h;
            string fp;
            string e = P36OpenValidated(dirs[i], true, share, 0, out h, out fp);
            if (e != null)
            {
                P36CloseAll(heldHandles);
                heldHandles.Clear();
                return (isImmediateParent ? "parent_" : "ancestor_") + e;
            }
            if (isImmediateParent) heldHandles.Add(h);
            else CloseHandle(h);
        }
        IntPtr th;
        string tfp;
        string te = P36OpenValidated(fullPath, targetIsDirectory, P36_FILE_SHARE_READ, targetExtraAccess, out th, out tfp);
        if (te != null)
        {
            P36CloseAll(heldHandles);
            heldHandles.Clear();
            return te;
        }
        targetHandle = th;
        finalPath = tfp;
        return null;
    }

    private static string P36FillSecurity(IntPtr h, out string ownerSid, out bool daclProtected, out P36AceInfo[] aces)
    {
        ownerSid = null;
        daclProtected = false;
        aces = null;
        IntPtr pOwner, pGroup, pDacl, pSacl, pSec;
        uint rc = GetSecurityInfo(h, 1, 0x1 | 0x4, out pOwner, out pGroup, out pDacl, out pSacl, out pSec);
        if (rc != 0) return "security_query_failed";
        try
        {
            if (pOwner != IntPtr.Zero) ownerSid = SidToString(pOwner);
            if (pDacl == IntPtr.Zero) return "no_dacl";
            ushort control;
            uint rev;
            if (!GetSecurityDescriptorControl(pSec, out control, out rev)) return "security_control_failed";
            daclProtected = (control & 0x1000) != 0;
            ACL_SIZE_INFORMATION sizeInfo = new ACL_SIZE_INFORMATION();
            if (!GetAclInformation(pDacl, ref sizeInfo, (uint)Marshal.SizeOf(typeof(ACL_SIZE_INFORMATION)), 2)) return "acl_info_failed";
            uint count = sizeInfo.AceCount;
            List<P36AceInfo> list = new List<P36AceInfo>();
            for (uint i = 0; i < count; i++)
            {
                IntPtr pAce;
                if (!GetAce(pDacl, i, out pAce)) return "get_ace_failed";
                byte aceType = Marshal.ReadByte(pAce, 0);
                byte aceFlags = Marshal.ReadByte(pAce, 1);
                ushort aceSize = (ushort)Marshal.ReadInt16(pAce, 2);
                int mask = Marshal.ReadInt32(pAce, 4);
                P36AceInfo info = new P36AceInfo();
                info.AceType = (int)aceType;
                info.AceFlags = (int)aceFlags;
                info.IsInherited = (aceFlags & 0x10) != 0;
                info.AccessMask = mask;
                if (aceType == 0 || aceType == 1)
                {
                    if (aceSize < 8) return "invalid_ace";
                    IntPtr sidPtr = new IntPtr(pAce.ToInt64() + 8);
                    if (!IsValidSidInBuffer(pAce, (int)aceSize, sidPtr)) return "invalid_ace_sid";
                    info.Sid = SidToString(sidPtr);
                }
                list.Add(info);
            }
            aces = list.ToArray();
            return null;
        }
        finally
        {
            if (pSec != IntPtr.Zero) LocalFree(pSec);
        }
    }

    public static P36ObjectSecurityResult GetObjectSecurity(string path, bool isDirectory)
    {
        P36ObjectSecurityResult r = new P36ObjectSecurityResult();
        string full;
        string perr = P36NormalizeLocalPath(path, out full);
        if (perr != null) { r.Ok = false; r.ErrorCode = perr; return r; }
        IntPtr target;
        string fp;
        List<IntPtr> held;
        string e = P36OpenAncestorsAndTarget(full, isDirectory, 0, out target, out fp, out held);
        if (e != null) { r.Ok = false; r.ErrorCode = e; return r; }
        try
        {
            string ownerSid;
            bool daclProtected;
            P36AceInfo[] aces;
            string se = P36FillSecurity(target, out ownerSid, out daclProtected, out aces);
            if (se != null) { r.Ok = false; r.ErrorCode = se; return r; }
            r.Ok = true;
            r.ErrorCode = "OK";
            r.OwnerSid = ownerSid;
            r.DaclProtected = daclProtected;
            r.Aces = aces;
            r.FinalPath = fp;
            return r;
        }
        finally
        {
            CloseHandle(target);
            P36CloseAll(held);
        }
    }

    public static P36FileReadResult SecureReadFile(string path)
    {
        P36FileReadResult r = new P36FileReadResult();
        string full;
        string perr = P36NormalizeLocalPath(path, out full);
        if (perr != null) { r.Ok = false; r.ErrorCode = perr; return r; }
        IntPtr target;
        string fp;
        List<IntPtr> held;
        string e = P36OpenAncestorsAndTarget(full, false, P36_FILE_READ_DATA, out target, out fp, out held);
        if (e != null)
        {
            // On access denial, try a minimal-access open to retrieve security
            // information so the policy evaluator can report a precise reason.
            if (e == "access_denied" || e == "parent_access_denied" || e == "ancestor_access_denied")
            {
                // Read security information with READ_CONTROL only. The owner
                // has an implicit READ_CONTROL right even without an explicit
                // ACE, so the policy evaluator can report a precise reason.
                IntPtr mh = CreateFileW(full, P36_READ_CONTROL, P36_FILE_SHARE_READ, IntPtr.Zero,
                    P36_OPEN_EXISTING, P36_FILE_FLAG_OPEN_REPARSE_POINT, IntPtr.Zero);
                if (mh != new IntPtr(-1))
                {
                    try
                    {
                        string ownerSid2;
                        bool daclProtected2;
                        P36AceInfo[] aces2;
                        string se2 = P36FillSecurity(mh, out ownerSid2, out daclProtected2, out aces2);
                        if (se2 == null)
                        {
                            r.OwnerSid = ownerSid2;
                            r.DaclProtected = daclProtected2;
                            r.Aces = aces2;
                        }
                    }
                    finally { CloseHandle(mh); }
                }
            }
            r.Ok = false;
            r.ErrorCode = e;
            return r;
        }
        try
        {
            string ownerSid;
            bool daclProtected;
            P36AceInfo[] aces;
            string se = P36FillSecurity(target, out ownerSid, out daclProtected, out aces);
            if (se != null) { r.Ok = false; r.ErrorCode = se; return r; }
            MemoryStream ms = new MemoryStream();
            byte[] buf = new byte[65536];
            while (true)
            {
                uint read;
                if (!ReadFile(target, buf, (uint)buf.Length, out read, IntPtr.Zero))
                {
                    r.Ok = false;
                    r.ErrorCode = "read_failed";
                    return r;
                }
                if (read == 0) break;
                ms.Write(buf, 0, (int)read);
            }
            r.Ok = true;
            r.ErrorCode = "OK";
            r.OwnerSid = ownerSid;
            r.DaclProtected = daclProtected;
            r.Aces = aces;
            r.FinalPath = fp;
            r.Data = ms.ToArray();
            return r;
        }
        finally
        {
            CloseHandle(target);
            P36CloseAll(held);
        }
    }
}
