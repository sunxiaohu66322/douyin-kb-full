# -*- coding: utf-8 -*-
"""在高完整性父进程里，用「真正的中完整性令牌」启动子进程。

为什么必须这么干（2026-11-04 取证，原文）：
  ego lite 主动断开高完整性客户端：
    ego lite closed the connection because ego-browser is running as administrator.
    Run ego-browser from a terminal that is not elevated.
  而 9123 面板服务由 services → svchost → pythonw 启动，令牌是 SYSTEM，
  它 fork 出来的 ego-browser 必然连不上 → 退回早已不存在的 Tabbit(9222) → 整批熔断。

三条路，前两条在本机实测无效：
  runas /trustlevel:0x20000          → 仍是 High
  schtasks /ru INTERACTIVE /rl LIMITED → 仍是 High（UAC 策略把 LeastPrivilege 抬回 High）
  WTSQueryUserToken                  → 也返回 High（会话令牌本身是高的）
唯一可靠：**复制 explorer.exe 的令牌**（桌面进程是会话里真正的中完整性进程）
→ DuplicateTokenEx 成主令牌 → CreateProcessAsUser。
"""
from __future__ import annotations

import os

import win32api
import win32con
import win32event
import win32process
import win32profile
import win32security
import win32ts

RID_MEDIUM = 0x2000
RID_HIGH = 0x3000
RID_SYSTEM = 0x4000
RID_LOW = 0x1000


def _enable(priv_name):
    """打开当前进程令牌里的特权（SYSTEM 自带 SeTcb/SeDebug，但默认 disabled）。"""
    try:
        h = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
        luid = win32security.LookupPrivilegeValue(None, priv_name)
        win32security.AdjustTokenPrivileges(
            h, False, [(luid, win32con.SE_PRIVILEGE_ENABLED)])
        win32api.CloseHandle(h)
        return True
    except Exception:                                     # noqa: BLE001
        return False


def _rid(tok) -> int:
    """令牌的完整性级别 RID（0x2000 中 / 0x3000 高 / 0x4000 系统）。"""
    try:
        v = win32security.GetTokenInformation(tok, win32security.TokenIntegrityLevel)
        # pywin32 返回 (PySID, attributes) 二元组 —— 早期实现只按 SID 用，取到 -1
        sid = v[0] if isinstance(v, tuple) else v
        return int(sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1))
    except Exception:                                     # noqa: BLE001
        return -1


def integrity_of_process(pid: int) -> int:
    try:
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION, False, pid)
    except Exception:                                     # noqa: BLE001
        return -1
    try:
        tok = win32security.OpenProcessToken(h, win32con.TOKEN_QUERY)
        try:
            return _rid(tok)
        finally:
            win32api.CloseHandle(tok)
    except Exception:                                     # noqa: BLE001
        return -1
    finally:
        win32api.CloseHandle(h)


def my_integrity() -> str:
    """当前进程的完整性级别（给 ego_取播放 判「要不要降权」用）。"""
    try:
        tok = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            r = _rid(tok)
        finally:
            win32api.CloseHandle(tok)
    except Exception:                                     # noqa: BLE001
        return "unknown"
    return {RID_LOW: "low", RID_MEDIUM: "medium",
            RID_HIGH: "high", RID_SYSTEM: "system"}.get(r, str(r))


def _proc_name(pid: int) -> str:
    try:
        h = win32api.OpenProcess(
            win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:                                     # noqa: BLE001
        return ""
    try:
        return os.path.basename(win32process.GetModuleFileNameEx(h, 0)).lower()
    except Exception:                                     # noqa: BLE001
        return ""
    finally:
        win32api.CloseHandle(h)


def _dup_primary(tok):
    """把进程令牌复制成**主令牌**，返回 int 句柄。

    ★为什么不用 win32security.DuplicateTokenEx（2026-11-04 实测定案）：
      本机 Python 上 pywin32 这个包装是坏的，三种写法全报错：
        DuplicateTokenEx(tok, TOKEN_ALL_ACCESS, None, …)
            → TypeError: argument 3 must be int, not None
        DuplicateTokenEx(tok, TOKEN_ALL_ACCESS, SECURITY_ATTRIBUTES(), …)
            → TypeError: argument 3 must be int, not PySECURITY_ATTRIBUTES
        DuplicateTokenEx(tok, TOKEN_ALL_ACCESS, 0, …)
            → TypeError: The object is not a PySECURITY_ATTRIBUTES object
      **这条坑让「中完整性启动」从上线起就没成功过一次** —— SYSTEM 下永远拿不到
      中完整性令牌，于是每次都退回「开一个可见的 CDP 标签页」，也就是主人看见的
      「抢浏览器窗口」。改成直接调 advapi32（实测 SYSTEM 下 OK，子进程完整性 8192=Medium）。
    """
    import ctypes
    import ctypes.wintypes as _w
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.DuplicateTokenEx.argtypes = [_w.HANDLE, _w.DWORD, ctypes.c_void_p,
                                     ctypes.c_int, ctypes.c_int,
                                     ctypes.POINTER(_w.HANDLE)]
    adv.DuplicateTokenEx.restype = _w.BOOL
    dup = _w.HANDLE()
    ok = adv.DuplicateTokenEx(
        _w.HANDLE(int(tok)), 0x02000000,            # MAXIMUM_ALLOWED
        None, 2, 1,                                 # SecurityImpersonation, TokenPrimary
        ctypes.byref(dup))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(dup.value)


def _explorer_token():
    """拿会话里 explorer.exe 的主令牌（中完整性）。找不到返回 None。

    ★必须先开 SeDebugPrivilege：SYSTEM 令牌默认不启用它，不启用时连
      explorer 的进程令牌都打不开（实测 OpenProcessToken 失败 → 拿不到 中完整性令牌）。
    """
    _enable(win32security.SE_DEBUG_NAME)
    best = None
    for pid in win32process.EnumProcesses():
        if pid <= 4:
            continue
        if _proc_name(pid) != "explorer.exe":
            continue
        rid = integrity_of_process(pid)
        if rid != RID_MEDIUM:
            continue
        try:
            h = win32api.OpenProcess(
                win32con.PROCESS_QUERY_INFORMATION, False, pid)
            tok = win32security.OpenProcessToken(
                h, win32con.TOKEN_DUPLICATE | win32con.TOKEN_QUERY)
            prim = _dup_primary(tok)
            win32api.CloseHandle(tok)
            win32api.CloseHandle(h)
            best = prim
            break
        except Exception:                                 # noqa: BLE001
            continue
    return best


def _medium_token():
    """会话里任意一个**中完整性进程**的主令牌（优先 ego.exe / explorer.exe）。

    为什么用"任意中等进程"：本机 explorer.exe 在 SYSTEM 会话里枚举不到，
    但 ego lite 自己的进程一定是中完整性 —— 拿它自己的令牌最稳。
    """
    _enable(win32security.SE_DEBUG_NAME)
    cands = []
    for pid in win32process.EnumProcesses():
        if pid <= 4:
            continue
        if integrity_of_process(pid) != RID_MEDIUM:
            continue
        nm = _proc_name(pid)
        cands.append((0 if nm in ("ego.exe", "explorer.exe") else 1, pid, nm))
    cands.sort()
    for _pri, pid, _nm in cands:
        try:
            h = win32api.OpenProcess(
                win32con.PROCESS_QUERY_INFORMATION, False, pid)
            tok = win32security.OpenProcessToken(
                h, win32con.TOKEN_DUPLICATE | win32con.TOKEN_QUERY)
            prim = _dup_primary(tok)
            win32api.CloseHandle(tok)
            win32api.CloseHandle(h)
            return prim
        except Exception:                                 # noqa: BLE001
            continue
    return None


def _env_block(tok):
    """用令牌造环境块（否则中完整性子进程继承的是 SYSTEM 的环境，
    `%LOCALAPPDATA%` 会指到 SYSTEM 的目录，ego 就找不到主人的浏览器配置档）。"""
    import ctypes
    import ctypes.wintypes as _w
    ue = ctypes.WinDLL("userenv", use_last_error=True)
    ue.CreateEnvironmentBlock.argtypes = [ctypes.POINTER(ctypes.c_void_p),
                                          _w.HANDLE, _w.BOOL]
    ue.CreateEnvironmentBlock.restype = _w.BOOL
    blk = ctypes.c_void_p()
    if not ue.CreateEnvironmentBlock(ctypes.byref(blk), _w.HANDLE(int(tok)), False):
        raise ctypes.WinError(ctypes.get_last_error())
    return blk, ue


def run_medium(cmdline: str, cwd: str = None, timeout: int = 300) -> tuple:
    """用中完整性令牌启动 cmdline（隐藏窗口，投到交互桌面），等结束，返回 (exit_code, pid)。

    token 选取顺序：任意中完整性进程（ego.exe / explorer.exe 优先）→ 会话令牌（仅当它确是 Medium）。
    两者都拿不到时抛 RuntimeError，由调用方如实报错，绝不静默退化成高完整性。

    ★两个必须（2026-11-04 实测，缺一个就 ERROR_INVALID_PARAMETER 87）：
      ① 复制令牌走 ctypes（pywin32 的 DuplicateTokenEx 在本机是坏的，见 _dup_primary）
      ② STARTUPINFO.lpDesktop 必须写 `winsta0\\default` —— 这是**跨会话创建**，
         SYSTEM 在 session 0、主人在 session 1，不给桌面名直接 87。
    """
    import ctypes
    import ctypes.wintypes as _w

    class SI(ctypes.Structure):
        _fields_ = [("cb", _w.DWORD), ("lpReserved", _w.LPWSTR),
                    ("lpDesktop", _w.LPWSTR), ("lpTitle", _w.LPWSTR),
                    ("dwX", _w.DWORD), ("dwY", _w.DWORD),
                    ("dwXSize", _w.DWORD), ("dwYSize", _w.DWORD),
                    ("dwXCountChars", _w.DWORD), ("dwYCountChars", _w.DWORD),
                    ("dwFillAttribute", _w.DWORD), ("dwFlags", _w.DWORD),
                    ("wShowWindow", _w.WORD), ("cbReserved2", _w.WORD),
                    ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", _w.HANDLE), ("hStdOutput", _w.HANDLE),
                    ("hStdError", _w.HANDLE)]

    class PI(ctypes.Structure):
        _fields_ = [("hProcess", _w.HANDLE), ("hThread", _w.HANDLE),
                    ("dwProcessId", _w.DWORD), ("dwThreadId", _w.DWORD)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv.CreateProcessAsUserW.argtypes = [_w.HANDLE, _w.LPCWSTR, _w.LPWSTR,
                                         ctypes.c_void_p, ctypes.c_void_p,
                                         _w.BOOL, _w.DWORD, ctypes.c_void_p,
                                         _w.LPCWSTR, ctypes.POINTER(SI),
                                         ctypes.POINTER(PI)]
    adv.CreateProcessAsUserW.restype = _w.BOOL
    k32.WaitForSingleObject.argtypes = [_w.HANDLE, _w.DWORD]
    k32.WaitForSingleObject.restype = _w.DWORD
    k32.GetExitCodeProcess.argtypes = [_w.HANDLE, ctypes.POINTER(_w.DWORD)]
    k32.GetExitCodeProcess.restype = _w.BOOL
    k32.CloseHandle.argtypes = [_w.HANDLE]

    tok = _medium_token()
    if tok is None:
        tok = _explorer_token()
    if tok is None:
        sid = win32ts.WTSGetActiveConsoleSessionId()
        t2 = win32ts.WTSQueryUserToken(sid)
        try:
            if _rid(t2) == RID_MEDIUM:
                tok = int(t2)
            else:
                raise RuntimeError(
                    "拿不到中完整性令牌（会话令牌也是 %s，也没有中完整性进程可选）"
                    % my_integrity())
        finally:
            win32api.CloseHandle(t2)

    blk = ue = None
    try:
        blk, ue = _env_block(tok)
        si = SI()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PI()
        flags = 0x08000000 | 0x00000400     # CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT
        ok = adv.CreateProcessAsUserW(
            _w.HANDLE(tok), None, cmdline, None, None, False, flags,
            blk, cwd or None, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        if blk is not None:
            try:
                ue.DestroyEnvironmentBlock(blk)
            except Exception:                             # noqa: BLE001
                pass
        try:
            k32.CloseHandle(_w.HANDLE(tok))
        except Exception:                                 # noqa: BLE001
            pass

    code = -1
    try:
        k32.WaitForSingleObject(pi.hProcess, int(max(1, timeout) * 1000))
        buf = _w.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(buf))
        code = int(buf.value)
    finally:
        try:
            k32.CloseHandle(pi.hProcess)
            k32.CloseHandle(pi.hThread)
        except Exception:                                 # noqa: BLE001
            pass
    return code, int(pi.dwProcessId)
