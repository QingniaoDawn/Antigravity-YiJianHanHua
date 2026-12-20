# -*- coding: utf-8 -*-
"""
Antigravity 一键汉化 __VERSION__（Windows / macOS / Linux 三平台）
================================================
用法：
  python localize.py            # 交互菜单
  python localize.py apply      # 直接汉化
  python localize.py restore    # 恢复官方英文原版
  python localize.py status     # 查看状态
  python localize.py chinese-output   # AI 回复中文化（写入全局规则）
  python localize.py update           # 检查更新（查 GitHub Release，只下载不替换）
  可选：--path <安装目录>  --yes（免确认）  --no-kill（仅 Linux：不关进程直接热替换）

  --isolated --path <副本目录>  仅在可写副本上执行 apply/restore/status，跳过进程、插件、联网打包和启动。
  --skip-plugins  跳过用户插件。默认内置打包，--use-npx 允许调用可能联网的 npx。

流程：确认目标、备份、解包、注入、校验后替换主包。另处理可用的标题和插件补丁。
Windows 带证书的标题程序保持原样。菜单 5 检查更新，菜单 4 管理独立回复规则。

跨平台说明：
  本脚本为 Windows / macOS / Linux 三平台共用，按当前系统自动走对应分支。

  三平台共通的差异处理：
    1. 安装路径：按平台各自的常见位置自动探测，找不到时用 --path 指定
    2. 进程管理：三平台都按**可执行文件真实路径**精确匹配，绝不误杀同名进程
       （Windows 比对 exe 路径；macOS 比对 .app 内二进制路径；
        Linux 读 /proc/<pid>/exe 内核符号链接）

  macOS 特有的两处：
    1. 安装路径：/Applications/Antigravity.app/Contents/Resources
    2. 代码签名：改 asar 会使 Apple 签名失效，必须重签，否则 App 打不开
       （Apple Silicon 上直接启动失败）。重签采用 Apple 推荐的分层方式：
       嵌套组件裸签 → 主包带 entitlements 签。
       主包额外用 -r 写入稳定的代码身份（只锚定签名标识），否则 ad-hoc
       默认身份锚定在二进制哈希上，Squirrel 会拒绝官方应用内更新。
       写入失败自动回退普通重签；全程需管理员密码。

  Linux 特有的三处：
    1. 原子热替换：POSIX os.replace() 在同文件系统内是原子的，所以进程没退出
       也能换掉 app.asar，重启一次应用即生效（--no-kill，或在交互提示里选 h）。
       在 Antigravity 内置终端里运行时，脚本会回溯 /proc/<pid>/status 的 PPid
       祖先链，自动识别「杀了就等于杀自己」，直接走热替换。
    2. 系统目录提权：装在 /opt、/usr/lib 这类普通用户无写权限的位置时，
       解包/注入/语法门禁/打包复检全在临时目录完成，只有最后写备份与原子替换
       一步才调 sudo / pkexec。写入权限位沿用目标文件的原有 mode。
    3. 启动方式：剥离 ELECTRON_RUN_AS_NODE 后以独立会话（setsid）后台启动，
       避免 Electron 应用被当成 Node 解释器。
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request

# 控制台编码自适应：Windows 中文版默认代码页 936(GBK)，无法表示部分符号
# （如 ✗ ⚠），若不处理会显示成问号或触发 UnicodeEncodeError。
# 策略：优先用 UTF-8 输出（Windows 10 起支持良好）；若终端明确是 GBK，
# 则把不可表示的符号降级为等价的 ASCII/中文写法，确保任何环境下都不乱码。
def _console_supports(ch):
    enc = (getattr(sys.stdout, "encoding", None) or "utf-8").lower()
    try:
        ch.encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


_GLYPH = {
    # 降级值为纯 ASCII 且不含方括号，避免与外层 [tag] 叠加成 [[OK]]
    "✓": "v",   # ✓ 对勾 → v（checkmark 近似）
    "✗": "x",        # ✗ 叉号 → x
    "△": "!",        # △ 三角 → !
    "·": "-",          # · 间隔号 → -
    "→": "->",         # → 箭头 → ->
    "⚠": "!",        # ⚠ 警告 → !
    "★": "*",          # ★ 星 → *
}


def _fit_glyphs(text):
    """把文本里当前终端无法表示的符号替换为等价写法。
    替换值已是纯 ASCII，因此不会出现重复括号。"""
    out = text
    for ch, alt in _GLYPH.items():
        if ch in out and not _console_supports(ch):
            out = out.replace(ch, alt)
    return out


# ---------------------------------------------------------------------------
# 注意：不要在这里给 stdout 改 encoding。改动前先读完这段。
#
# 曾经尝试过"把 stdout 编码对齐到控制台代码页(cp936)"，结果反而制造了乱码，已回滚。
# 原因：Windows 上 Python 3.6+ 的控制台输出走 _WindowsConsoleIO，内部链路是
#     文本 → encode(utf-8) → 字节 → decode(utf-8) → WriteConsoleW(宽字符)
# 也就是说中文能不能正常显示，跟控制台代码页 936 没有关系，靠的是这套宽字符链路。
#
# 一旦把 encoding 改成 cp936，TextIOWrapper 吐出的就是 GBK 字节，
# _WindowsConsoleIO 仍然按 UTF-8 去解，解出来全是方块——比不改更糟。
# 实测症状：bat 自己 echo 的中文正常，Python 打出来的菜单全是"□□□"。
#
# 结论：不要动 encoding。只允许加 errors="replace"，避免极端字符把程序打崩。
# ---------------------------------------------------------------------------
try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass

# ----------------------------------------------------------------------------
# 常量与内置资源读取（支持源码目录直跑 & 单文件编译版 zipapp 内置读取）
# ----------------------------------------------------------------------------
def _resolve_script_dir():
    f = os.path.abspath(__file__)
    d = os.path.dirname(f)
    if os.path.isdir(d):
        return d
    # 单文件 zipapp / 可执行包：__file__ 形如 /path/to/binary/localize.py
    while d and not os.path.isdir(d):
        d = os.path.dirname(d)
    return d or os.path.dirname(os.path.abspath(sys.argv[0]))


def _find_bundled_archive():
    f = os.path.abspath(__file__)
    d = os.path.dirname(f)
    while d and not os.path.exists(d):
        d = os.path.dirname(d)
    if d and os.path.isfile(d):
        return d
    argv0 = os.path.abspath(sys.argv[0]) if sys.argv else ""
    if argv0 and os.path.isfile(argv0):
        return argv0
    return None


SCRIPT_DIR = _resolve_script_dir()
ENGINE_PATH = os.path.join(SCRIPT_DIR, "engine.js")
DATA_PATH = os.path.join(SCRIPT_DIR, "zh_data.json")


def load_asset_text(filename, disk_path):
    """优先读取同目录下的外部文件（方便用户自定义 zh_data.json）；
    若外部文件不存在且当前为单文件编译版，则从内置归档中读取。"""
    if os.path.isfile(disk_path):
        with open(disk_path, encoding="utf-8") as f:
            return f.read()
    arch = _find_bundled_archive()
    if arch:
        import zipfile
        try:
            if zipfile.is_zipfile(arch):
                with zipfile.ZipFile(arch, "r") as zf:
                    if filename in zf.namelist():
                        return zf.read(filename).decode("utf-8")
        except Exception:
            pass
    return None

ENGINE_START = "// ===== [AGY_ZH_ENGINE_START] Antigravity 一键汉化引擎（整合增强版）====="
ENGINE_END = "// ===== [AGY_ZH_ENGINE_END] ====="
MENU_START = "// ===== [AGY_ZH_MENU_START] 原生菜单翻译 ====="
MENU_END = "// ===== [AGY_ZH_MENU_END] ====="
TRAY_START = "// ===== [AGY_ZH_TRAY_START] 托盘菜单翻译 ====="
TRAY_END = "// ===== [AGY_ZH_TRAY_END] ====="
CTX_START = "// ===== [AGY_ZH_CTXMENU_START] 原生右键菜单翻译 ====="
CTX_END = "// ===== [AGY_ZH_CTXMENU_END] ====="

TOOL_VERSION = "v1.25.6"
TESTED_VERSION = "2.42.0"  # Windows 隔离副本，非真机界面验收
ISOLATED = False
SKIP_PLUGINS = False
USE_NPX = False
EXIT_CANCELLED = 130                # 用户主动中断（Ctrl+C / 输入流断开）。批处理据此区分"取消"和"出错"
MARKER_CHECK = b"AGY_ZH_ENGINE_START"   # 用于字节级判断 asar 是否已被汉化
NODE_OK = False                     # check_env() 探测结果：node 不仅存在，而且实测能跑起来
NODE_BIN = None                     # 可用的 node 绝对路径。node_check 一律用它，不用裸 "node"
NODE_PROBED = False                 # check_env() 是否已执行过（用来区分"主动降级"和"漏调用"）
NODE_INFO = "尚未检测"               # 一句话描述探测结果，写进失败日志供排障

# --- 检查更新（手动触发，另有显式 --use-npx 打包选项）---
UPDATE_REPO = "QingniaoDawn/Antigravity-YiJianHanHua"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_PAGE = f"https://github.com/{UPDATE_REPO}/releases/latest"
UPDATE_TIMEOUT = 6          # 查版本号的超时（秒）：查不到就当没更新，绝不能卡住用户
DOWNLOAD_TIMEOUT = 30       # 下载时单块读取超时（秒）
DL_CHUNK = 65536            # 下载分块大小

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")

WIN_PATHS = [
    os.path.join(os.environ["LOCALAPPDATA"], "Programs", "antigravity") if os.environ.get("LOCALAPPDATA") else None,
    *[os.path.join(os.environ[k], "Antigravity") for k in
      ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)],
    r"C:\Program Files\Antigravity",
    r"C:\Program Files (x86)\Antigravity",
]
# macOS：.app 包结构。Contents/Resources 下才有 app.asar（Electron 官方标准布局）。
# 除标准位置外，还要覆盖 macOS 上真实存在的几种安装方式：
#   - ~/Applications：用户自装
#   - ~/Downloads / ~/Desktop：直接从 dmg 或浏览器下载后未拖入"应用程序"
#   - /Volumes/*：dmg 挂载后直接运行（未安装）
#   - /opt/homebrew/Caskroom、/usr/local/Caskroom：Homebrew cask 安装
MAC_PATHS = [
    "/Applications/Antigravity.app/Contents/Resources",
    os.path.expanduser("~/Applications/Antigravity.app/Contents/Resources"),
    os.path.expanduser("~/Downloads/Antigravity.app/Contents/Resources"),
    os.path.expanduser("~/Desktop/Antigravity.app/Contents/Resources"),
]
# 需要在运行时展开通配的路径（dmg 挂载点、Homebrew 等）
MAC_PATTERNS = [
    "/Volumes/*/Antigravity.app/Contents/Resources",
    "/opt/homebrew/Caskroom/antigravity/*/Antigravity.app/Contents/Resources",
    "/usr/local/Caskroom/antigravity/*/Antigravity.app/Contents/Resources",
    "/Applications/*.app/Contents/Resources",       # 应用名大小写/变体
]
LINUX_PATHS = [
    os.path.expanduser("~/.local/share/antigravity-app/resources"),
    "/opt/antigravity-app/resources",
    "/usr/lib/antigravity-app/resources",
    "/usr/share/antigravity-app/resources",
    "/usr/local/share/antigravity-app/resources",
    os.path.expanduser("~/.local/share/antigravity/resources"),
    os.path.expanduser("~/.local/share/Antigravity/resources"),
    "/opt/Antigravity/resources",
    "/opt/antigravity/resources",
    "/usr/lib/antigravity/resources",
    "/usr/share/antigravity/resources",
    "/usr/local/share/antigravity/resources",
    os.path.expanduser("~/Antigravity/resources"),
    os.path.expanduser("~/antigravity/resources"),
]

PROC_NAMES = ["Antigravity.exe", "language_server.exe"]


def log(msg, ok=False, warn=False):
    """统一日志出口。图标按终端编码能力自适应：
    UTF-8 终端显示 ✓ ·，GBK 等旧终端自动降级为纯 ASCII，任何环境都不乱码。"""
    if ok:
        tag = _fit_glyphs("[✓]")
    elif warn:
        tag = "[!]"
    else:
        tag = _fit_glyphs("[·]")
    print(_fit_glyphs(f"{tag} {msg}"), flush=True)


# 文件名必须是纯 ASCII：中文文件名在英文代码页(437)的控制台里显示成乱码，
# 用户根本找不到这个文件，也就没法发给我们。中文说明写在文件内容里。
FAIL_LOG_NAME = "hanhua_error_log.txt"


def _scrub_identity(text):
    """把日志里的用户名换成占位符。

    失败日志是要给作者看的，用户会连同整段贴到 Issue 里。
    里面原本带着 C:\\Users\\<真实用户名>，等于替用户公开了身份与本机路径结构。
    """
    if not text:
        return text
    try:
        text = re.sub(r"(?i)([A-Z]:[\\/]+Users[\\/]+|/(?:Users|home)/)([^\\/\r\n:;\"'<>|]+)", r"\1<用户>", text)
        text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s@]+@", r"\1<已隐藏>@", text)
        # 凭据可能是带引号的 JSON、含空格的值或请求头。隐藏余下整行，避免泄露后半段。
        text = re.sub(r"""(?i)(\b(?:bearer|basic)[ \t]+|(?:authorization|cookie|token|api[_-]?key|password|secret)["']?[ \t]*[=:])[^\r\n]*""",
                      r"\1<已隐藏>", text)
    except Exception:
        pass
    return text


def _collect_env_snapshot():
    """仅收集排查环境需要的信息。分享前仍需人工检查。"""
    import platform
    lines = []
    try:
        lines.append(f"时间      : {time.strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"工具版本  : {TOOL_VERSION}")
        lines.append(f"系统      : {platform.platform()}")
        lines.append(f"架构      : {platform.machine()} / Python {platform.python_version()}")
        lines.append(f"输出编码  : {getattr(sys.stdout, 'encoding', '?')}")
        lines.append(f"Node探测  : {'可用' if NODE_OK else '不可用' if NODE_PROBED else '未检查'}")
    except Exception as e:
        lines.append(f"(环境快照收集失败: {e})")
    return lines


def _write_fail_log(msg):
    """失败时落一份日志到脚本目录。写不下去就算了，绝不能因为写日志再抛异常。"""
    try:
        body = ["=== Antigravity 一键汉化 · 失败记录 ===", ""]
        body += _collect_env_snapshot()
        body += ["", "--- 错误信息 ---", str(msg), "",
                 "（分享前请再次检查并删除任何敏感内容，只提供排错需要的部分。）", ""]
        text = _scrub_identity("\n".join(body))
        for d in (SCRIPT_DIR, tempfile.gettempdir()):
            try:
                p = os.path.join(d, FAIL_LOG_NAME)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                print(_fit_glyphs(f"[·] 已写入失败日志：{p}"), flush=True)
                return p
            except OSError:
                continue
    except Exception:
        pass
    return None


def die(msg, code=1, log=True):
    """中止程序。

    log=False 用于"预期内的拒绝"：锁冲突（用户重复双击）、用户主动取消、
    检测到进程让用户手动处理。这些都不是故障，不该在目录里留下"失败记录"，
    否则用户看到 hanhua_error_log.txt 会误以为程序坏了。
    """
    print(_fit_glyphs(f"[✗] {msg}"), flush=True)
    if log:
        _write_fail_log(msg)
    sys.exit(code)


# ----------------------------------------------------------------------------
# 并发防护（重复双击/多窗口同时运行时，只有一个实例能执行，其余安全退出）
# ----------------------------------------------------------------------------
LOCK_TIMEOUT = 600  # 只回收超过这个时间且已确认进程退出的锁


def _owner_exited(pid):
    """只有能确认进程不存在时才回收。Windows 上不能用 os.kill(pid, 0)。"""
    if not re.fullmatch(r"[1-9][0-9]{0,9}", pid):
        return False
    number = int(pid)
    if number == os.getpid() or number > 0x7fffffff:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, number)
        if not handle:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER
        kernel.CloseHandle(handle)
        return False
    try:
        os.kill(number, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def acquire_lock():
    lock_path = os.path.join(tempfile.gettempdir(), "antigravity_hanhua.lock")
    if os.path.exists(lock_path):
        age = time.time() - os.path.getmtime(lock_path)
        try:
            with open(lock_path, encoding='utf-8') as f:
                old_pid = f.read(32).strip()
                if not old_pid.isdecimal():
                    old_pid = "?"
        except Exception:
            old_pid = "?"
        if age > LOCK_TIMEOUT and _owner_exited(old_pid):
            print(f"[!] 发现超过 {LOCK_TIMEOUT//60} 分钟的残留锁（上次进程可能被强杀），已自动清除")
            try:
                os.remove(lock_path)
            except OSError:
                pass
        else:
            die(f"另一个汉化程序正在运行（PID {old_pid}，{int(age)} 秒前启动）。\n"
                "  为避免文件冲突，请等它完成后重试；若确认没有其他窗口在跑，\n"
                f"  可删除锁文件：{lock_path}", log=False)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
        return lock_path
    except FileExistsError:
        die("另一个汉化程序刚刚启动，本次退出（重复双击无副作用，稍后重试即可）。",
            log=False)
    except OSError as e:
        die("无法创建运行锁。请检查临时目录的剩余空间与写入权限，未继续操作。", log=False)


def release_lock(lock_path):
    if lock_path and os.path.exists(lock_path):
        try:
            with open(lock_path, encoding='utf-8') as f:
                owner = f.read().strip()
            # 注意：必须先关闭文件再删除（Windows 不允许删除打开中的文件）
            if owner == str(os.getpid()):
                os.remove(lock_path)
        except OSError:
            pass


# ----------------------------------------------------------------------------
# 环境与路径
# ----------------------------------------------------------------------------
def _resources_from_given(cand):
    """把用户给的任意路径解析成 resources 目录。支持四种输入：
       1. 直接就是 resources 目录（含 app.asar）
       2. .app 包（/Applications/Antigravity.app）
       3. .app 里的 Contents 目录（此时不会再往下拼 resources，否则得到
          Contents/resources 这种不存在的路径）
       4. 安装根目录（其下有 resources/ 或 Contents/Resources/）
    返回 None 表示这条路径不成立。返回值统一做 normpath 归一化（去掉尾斜杠）。"""
    if not cand:
        return None
    cand = os.path.normpath(cand)
    # 用户很可能直接把 Antigravity.exe 或 app.asar 拖进来（Windows 上尤其常见）。
    # 此时取它所在目录再继续判断，比直接报"找不到"友好得多。
    if os.path.isfile(cand):
        cand = os.path.dirname(cand)
    # 先判断是否已经是 resources（含 app.asar），命中直接返回
    if os.path.isfile(os.path.join(cand, "app.asar")):
        return cand
    # 若 basename 是 Contents，说明用户指向了 .app 内部结构，
    # 其 Resources 就是同级目录，绝不能再拼一层
    if os.path.basename(os.path.normpath(cand)) == "Contents":
        cont = os.path.join(cand, "Resources")
        if os.path.isfile(os.path.join(cont, "app.asar")):
            return cont
        return None
    for rel in (("Contents", "Resources"), ("resources",)):
        c = os.path.join(cand, *rel)
        if os.path.isfile(os.path.join(c, "app.asar")):
            return c
    return None


def find_resources(override=None, interactive=False):
    """定位 Antigravity 的 resources 目录"""
    if override:
        r = _resources_from_given(override)
        if r:
            return r
        die(f"指定路径下未找到 app.asar：{override}\n"
            "  可以指向：Antigravity 安装目录、resources 目录，\n"
            "            或 Antigravity.exe / app.asar 文件本身。")
    if IS_WIN:
        cands = [os.path.join(p, "resources") for p in WIN_PATHS if p]
    elif IS_MAC:
        cands = list(MAC_PATHS)
        # 固定位置没有时，展开通配（dmg 挂载点 / Homebrew / 应用名变体）
        import glob as _glob
        for pat in MAC_PATTERNS:
            try:
                cands.extend(sorted(_glob.glob(pat)))
            except Exception:
                pass
    else:
        cands = list(LINUX_PATHS)
        # Linux 额外从 PATH / ~/.local/bin/antigravity 及正在运行的进程反推安装目录
        for bin_cand in (
            shutil.which("antigravity"),
            shutil.which("Antigravity"),
            shutil.which("agy"),
            os.path.expanduser("~/.local/bin/antigravity"),
            "/usr/local/bin/antigravity",
            "/usr/bin/antigravity",
            "/usr/bin/antigravity-app",
            "/usr/local/bin/antigravity-app",
            os.path.expanduser("~/.local/bin/antigravity-app"),
            shutil.which("antigravity-app"),
        ):
            if bin_cand and os.path.exists(bin_cand):
                try:
                    real_bin = os.path.realpath(bin_cand)
                    r = _resources_from_given(os.path.dirname(real_bin))
                    if r and r not in cands:
                        cands.insert(0, r)
                except OSError:
                    pass
    matches = []
    for c in cands:
        if os.path.isfile(os.path.join(c, "app.asar")):
            if IS_MAC and c not in MAC_PATHS:
                # /Applications/*.app 可能首先匹配另一个 Electron 应用。
                try:
                    _app_identity(os.path.join(c, "app.asar"))
                except ValueError:
                    continue
            if not (interactive and IS_WIN):
                return c
            if not any(os.path.normcase(os.path.realpath(c)) == os.path.normcase(os.path.realpath(p))
                       for p in matches):
                matches.append(c)
    if IS_WIN and interactive:
        if len(matches) == 1:
            return matches[0]
        print("发现多个安装位置，请选择目标。" if matches else "常用位置没有找到 Antigravity。")
        for i, directory in enumerate(matches, 1):
            print(f"  [{i}] {directory}")
        choice = input("请输入对应序号或粘贴安装目录，直接回车退出：").strip()
        if not choice:
            raise SystemExit(EXIT_CANCELLED)
        if choice.isdecimal() and len(choice) <= 3 and 1 <= int(choice) <= len(matches):
            return matches[int(choice) - 1]
        return find_resources(os.path.expandvars(choice.strip('"')))
    if IS_LINUX and os.path.isdir("/proc"):
        # 从正在运行的 antigravity 进程 /proc/<pid>/exe 自动定位
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                exe = os.path.realpath(f"/proc/{entry}/exe")
                if os.path.basename(exe).lower() in ("antigravity", "antigravity-app"):
                    r = _resources_from_given(os.path.dirname(exe))
                    if r:
                        log(f"已从运行中的进程自动定位到 Antigravity：{r}", ok=True)
                        return r
            except OSError:
                continue
        die("未找到 Antigravity 安装目录。\n"
            "\n"
            "  已自动查找：\n"
            "    - ~/.local/share/antigravity/resources/app.asar\n"
            "    - /opt/Antigravity/resources/app.asar\n"
            "    - /usr/lib/antigravity/resources/app.asar\n"
            "    - PATH 中的 antigravity 可执行文件及运行中进程\n"
            "\n"
            "  请用 --path 参数指定安装路径，例如：\n"
            "    ./一键汉化.sh --path \"/你的安装路径/antigravity\"")
    if IS_MAC:
        # 最后再试一次广搜：常见位置里逐层找 Antigravity.app
        found = _mac_deep_search()
        if found:
            return found
        die("未找到 Antigravity 安装目录。\n"
            "\n"
            "  预期位置：/Applications/Antigravity.app/Contents/Resources/app.asar\n"
            "  已自动查找：应用程序、用户应用程序、下载、桌面、外接磁盘挂载点、\n"
            "            Homebrew 安装目录（均未找到）\n"
            "\n"
            "  可能的原因：\n"
            "    1. Antigravity 还没安装 —— 请先从 antigravity.google 下载安装\n"
            "    2. 装在了特殊位置 —— 请用 --path 指定，例如：\n"
            "         python3 localize.py apply --path \"/路径/Antigravity.app\"\n"
            "    3. 应用名不是 Antigravity —— 请把实际的应用名告诉我")
    die("未找到 Antigravity 安装目录。\n"
        "请用 --path 参数指定安装路径（例如：--path \"%LOCALAPPDATA%\\Programs\\antigravity\"）")


def _mac_deep_search():
    """在常见根目录下逐层查找 Antigravity.app（限深度，避免全盘扫描）。
    返回其 resources 目录，未找到返回 None。"""
    import glob as _glob
    roots = [
        os.path.expanduser("~"),
        "/Applications",
        os.path.expanduser("~/Applications"),
        "/Volumes",
        "/opt/homebrew/Caskroom",
        "/usr/local/Caskroom",
    ]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            hits = _glob.glob(os.path.join(root, "*", "Antigravity.app"))
            hits += _glob.glob(os.path.join(root, "Antigravity.app"))
            hits += _glob.glob(os.path.join(root, "*", "*", "Antigravity.app"))
        except Exception:
            continue
        for app in hits:
            r = _resources_from_given(app)
            if r:
                log(f"已自动定位到 Antigravity：{app}", ok=True)
                return r
    return None


def find_app_bundle(resources_dir):
    """macOS：从 resources 目录反推 .app 包路径（代码签名需要）"""
    if not IS_MAC:
        return None
    # resources = /Applications/Antigravity.app/Contents/Resources
    # 不能沿任意路径向上找到一个 .app 就签名，可能误选容纳副本的其他应用。
    resources = os.path.realpath(resources_dir)
    contents = os.path.dirname(resources)
    bundle = os.path.dirname(contents)
    if (bundle.lower().endswith(".app") and os.path.basename(contents).lower() == "contents"
            and os.path.basename(resources).lower() == "resources"
            and os.path.isfile(os.path.join(contents, "Info.plist"))):
        return bundle
    return None


# npm 缓存不可写时记录原因（None = 一切正常）。cmd_apply 据此决定是否绕开 npx。
NPM_CACHE_PROBLEM = None
_NPM_CACHE_CHECKED = False       # 菜单里反复选 1 时不必每次都起一个 npm 进程


def probe_npm_cache():
    """探测 npm 缓存目录能不能写。

    为什么必须探测：npx 每次运行都要往 npm 缓存里落临时文件，缓存目录不可写时
    （Node 装在 C 盘根目录但只给了管理员权限、整个目录从别的账户拷过来、
    杀软的勒索防护锁住缓存、缓存被指到只读盘……），npx 会在**真正干活之前**
    就以 `EPERM: operation not permitted` 退出，还给用户甩一屏 npm 内部栈。
    更坑的是：解包这步失败会被内置解包器默默兜住，用户以为一切正常，
    直到最后"重新打包"才炸——那时已经跑了半天。

    提前探测有两个作用：
      1. 把英文栈换成人话 + 可直接复制的修复命令；
      2. 直接绕开 npx 走内置工具链，不让整个流程死在这里。

    返回可写的缓存路径（探测不出结论时返回 None，交给 npx 自己报错）。
    """
    global NPM_CACHE_PROBLEM, _NPM_CACHE_CHECKED
    if _NPM_CACHE_CHECKED:
        return None
    _NPM_CACHE_CHECKED = True
    npm = shutil.which("npm")
    if not npm:
        return None                      # 没 npm 就没得查，不是本函数的职责
    try:
        r = subprocess.run([npm, "config", "get", "cache"], capture_output=True,
                           text=True, encoding='utf-8', errors='replace', timeout=20)
        cache = (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:
        return None                      # npm 本身跑不起来，交给后续步骤报错

    if not cache:
        return None

    # 常见坑：在 PowerShell 里执行 cmd 写法时 %LOCALAPPDATA% 不会展开，
    # npm 会把字面量 "%LOCALAPPDATA%\npm-cache" 当路径存下来 —— 同样是坏的。
    if not os.path.isabs(cache) or "%" in cache:
        NPM_CACHE_PROBLEM = f"{cache}（不是有效绝对路径，可能是变量没展开）"
    else:
        # 探针名带 PID：两个实例同时启动时不会互相删掉对方的文件
        probe = os.path.join(cache, f"._agyzh_write_probe_{os.getpid()}")
        try:
            os.makedirs(cache, exist_ok=True)
            with open(probe, "wb") as f:
                f.write(b"ok")
            os.remove(probe)
            return cache
        except OSError as e:
            NPM_CACHE_PROBLEM = f"{cache}（{e.strerror or e}）"

    log(f"npm 缓存目录不可写：{NPM_CACHE_PROBLEM}", warn=True)
    log("这会让 npx 在下载工具之前就报 EPERM 失败。修复办法（在 cmd 里执行一次，不需要管理员）：", warn=True)
    log('    npm config set cache "%LOCALAPPDATA%\\npm-cache"', warn=True)
    log("本次已自动改用内置解包/打包器，不依赖 npx，可以照常继续。", ok=True)
    return None


NODE_PROBE_TIMEOUT = 15     # 实测 node 能不能跑起来时的超时（秒）


def _probe_node(path):
    """实测这个 node 到底能不能跑起来：能就跑一次 --version 返回版本号，不能返回 None。

    为什么不能只靠 shutil.which()：它只证明"PATH 里有个叫 node 的东西"，
    不证明"这个东西能被启动"。Windows 上有两种典型翻车方式——
      1. which 会按 PATHEXT 匹配到 node.CMD / node.BAT 这类包装脚本，
         而 subprocess 走 CreateProcess 只认 .exe，于是每个文件都抛
         [WinError 2] 系统找不到指定的文件；
      2. 商店版 Node 卸载后残留的 %LOCALAPPDATA%\\Microsoft\\WindowsApps\\node.exe
         执行别名——文件还在，但它指向的目标已经没了，报错同样是 WinError 2。
    2026-11-23 有用户正是撞上第 1 种：工具连报 9 次"语法校验失败"后中止，
    观感像汉化包坏了，实际原 app.asar 一个字节都没改。实测一次即可彻底避免。
    """
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True,
                           timeout=NODE_PROBE_TIMEOUT,
                           encoding="utf-8", errors="replace")
    except Exception:
        return None
    if r.returncode != 0:
        return None
    # 正常输出只有一行 "v26.13.1"。但有的包装脚本会先打一行警告再输出版本，
    # 所以扫描所有行、取第一个形如 vX.Y 的，比只认第一行宽容；一个都匹配不上
    # 才判为不可用（保守失败，最坏情况只是降级到结构自检，不影响汉化结果）。
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if re.match(r"^v\d+\.\d+", line):
            return line
    return None


def check_env():
    """检查运行环境：node（打包后语法门禁，可选）+ npx（官方 asar 工具，可选）+ macOS 签名工具。

    关于 node：2026-11-19 起不再强制。原先是硬依赖——"改完的 JS 能不能解析"
    只有 node --check 能可靠回答。但这样把绝大多数不装开发工具的普通用户挡在门外，
    而注入内容本身是固定的、发布前已做过完整语法校验。现在改成：
      有可用的 node  → 照旧跑 node --check（最严格）
      没有 / 跑不起来 → 走 structure_check() 结构自检（注入块配对 / 文件完整性），并明确告知

    "能跑起来"是必须实测的：shutil.which() 只能证明 PATH 里有这个文件。
    v1.19.1 起把判定改成"实测 node --version 成功"——否则 PATH 里一个
    失效的 node.cmd 或商店版残留别名，会让语法门禁把每个文件都判成失败。

    npx 只影响"用哪种方式打包"：npm 缓存不可写时会被自动跳过，改走内置打包器。

    macOS 的 codesign 仍是硬依赖：不签名 App 直接打不开，没有替代方案。"""
    global NODE_OK, NODE_BIN, NODE_PROBED, NODE_INFO
    node = shutil.which("node")
    npx = shutil.which("npx") if USE_NPX and not ISOLATED else None
    NODE_PROBED = True
    # 每次探测都先清空上一次的结果。菜单模式下 [1] 可以被反复点，
    # 不清空的话：第一次成功、第二次失败（用户中途卸载或改了 PATH）时，
    # NODE_OK / NODE_BIN 会留着旧值，语法门禁就会拿一个已失效的路径去跑。
    NODE_OK = False
    NODE_BIN = None
    if node:
        # 关键：which 只说明"PATH 里有个叫 node 的东西"，不等于"它能被启动"。
        # 必须实测一次，否则坏掉的 node 会让后面每个文件都报 WinError 2。
        ver = _probe_node(node)
        if ver and _ver_cmp(_parse_ver(ver), (18, 0, 0)) >= 0:
            NODE_OK = True
            NODE_BIN = node
            NODE_INFO = f"{node} → {ver}（语法级校验已启用）"
        elif ver:
            NODE_INFO = f"{ver} 低于 18，已改用结构自检"
            log("Node.js 版本较旧，跳过语法检查，使用内置结构自检。", warn=True)
            npx = None
        else:
            NODE_INFO = f"{node} → 无法启动，已降级为结构自检"
            npx = None
            log(f"检测到 node（{node}），但它启动不了，本次按「没有 Node.js」处理", warn=True)
            log("  常见原因：PATH 里是失效的 node.cmd / node.bat 包装脚本、商店版 Node", warn=True)
            log("  卸载后残留的执行别名，或版本管理器留下的失效链接。", warn=True)
            log("  这不影响汉化：已改用内置结构自检，翻译内容和结果完全一样。", warn=True)
    else:
        NODE_INFO = "PATH 里没有 node（已降级为结构自检）"
        log("未检测到 Node.js：跳过 node --check，改用内置结构自检", warn=True)
        log("  （汉化本身不需要 Node.js；装上它可获得更严格的语法校验，可选）", warn=True)
    if not NODE_OK:
        npx = None
    if not npx:
        log("使用内置打包器（无需联网获取打包工具）", warn=True)
    else:
        probe_npm_cache()
    if IS_MAC:
        # macOS 特有：改包后必须重签名，缺 codesign 会导致 App 打不开
        missing = [t for t in ("codesign", "xattr") if shutil.which(t) is None]
        if missing:
            die("未检测到 macOS 签名工具：%s\n"
                "\n"
                "  这是汉化的**必要条件**：macOS 会对应用包做代码签名，\n"
                "  我们修改了应用包内容后必须重新签名，否则 Antigravity\n"
                "  会提示「应用已损坏」而无法打开。\n"
                "\n"
                "  解决方法（打开「终端」粘贴执行，需联网，约几分钟）：\n"
                "      xcode-select --install\n"
                "\n"
                "  弹出安装界面后点「安装」，等待完成再重新运行本工具。\n"
                "  若已安装却仍提示缺失，请重启终端后重试。"
                % "、".join(missing))
    return npx


class AsarToolError(Exception):
    """asar 工具执行失败。soft 模式下抛出，交给调用方决定是降级还是中止。"""


def asar_run(npx, *args, timeout=300, soft=False):
    """调用官方 @electron/asar 工具（参数列表形式，无 shell 拼接，防注入）

    soft=True：失败抛 AsarToolError 而不是直接退出，供调用方降级。
    """
    if not npx:
        # 正常流程进不来（builtin_required 会先拦截），纯防御：让降级路径拿到
        # 一个明确的异常，而不是 [None, "--yes", ...] 触发的 TypeError。
        if soft:
            raise AsarToolError("没有可用的 npx")
        die("没有可用的 npx，无法调用官方 asar 工具。")
    cmd = [npx, "--yes", "@electron/asar"] + [str(a) for a in args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding='utf-8', errors='replace')
    except OSError as e:
        # npx 命令"存在"但根本执行不了：npm 目录被删了一半、被杀软拦、
        # 32/64 位错配。不接住会变成 Python traceback，用户看到的是天书。
        if soft:
            raise AsarToolError(f"无法启动 asar 工具：{e}")
        die(f"无法启动 asar 工具（{e}）")
    except subprocess.TimeoutExpired:
        if soft:
            raise AsarToolError("asar 工具执行超时")
        die("asar 工具执行超时（网络下载依赖可能过慢），请重试")
    if r.returncode != 0:
        msg = f"asar 工具执行失败：{' '.join(cmd[:5])}...\n{r.stderr[-800:] or r.stdout[-800:]}"
        if soft:
            raise AsarToolError(msg)
        die(msg)
    return r.stdout


def asar_extract_py(asar_path, out_dir, only_files=None):
    """纯 Python 解包 app.asar（官方工具失败时的回退方案）。

    为什么需要它：@electron/asar 的 extract 是"一个坏条目带走全部"——
    header 里声明为 unpacked、但 app.asar.unpacked 下实际缺少该文件时，
    它会直接抛错退出，前面已解出的内容全部作废。
    Antigravity 2.28.1 就有这种条目（chrome-devtools-mcp 漏了 1 个 .md），
    1085 个条目里坏 1 个，官方包自身的问题，不是汉化造成的。

    这里逐条处理：缺失的外部文件跳过并记录，不阻塞汉化。
    跳过意味着重打包后该条目消失——与官方包"实际读不到"的状态一致，不影响运行。

    only_files 仅用于已完成全量校验的临时包，按正斜杠相对路径取出待复检脚本。
    返回 (解出文件数, 跳过的相对路径列表, 跳过的符号链接列表)
    """
    import struct as _struct
    f = open(asar_path, 'rb')
    try:
        head = f.read(16)
        if len(head) < 16:
            die("app.asar 头部异常，文件可能已损坏")
        # 与 read_asar_header 保持同一套校验：magic 必须是 4。
        # 少了这道校验，把非 asar 文件喂进来会解析出垃圾目录树然后继续跑，
        # 最后在别处以莫名其妙的方式失败。
        #
        # 四个 UInt32 的含义（别搞混，搞混一次就白解包）：
        #   [0:4]  magic（固定 4）  [4:8]  size  [8:12] header_size  [12:16] header_str_size
        # 数据区起点 base = 12 + header_size（用的是**第 3 个**，不是第 2 个）。
        magic, _size, header_size, header_str_size = _struct.unpack('<4I', head)
        if magic != 4:
            die("app.asar 头部 magic 异常（不是标准 asar 文件），已停止解包")
        f.seek(16)
        header = json.loads(f.read(header_str_size).decode('utf-8'))
        base = 12 + header_size
        unpacked_dir = asar_path + ".unpacked"
        counter = [0]
        skipped = []
        links = []

        def walk(node, prefix):
            for name, entry in node.get('files', {}).items():
                rel = os.path.join(prefix, name) if prefix else name
                if 'files' in entry:
                    if only_files is None:
                        os.makedirs(os.path.join(out_dir, rel), exist_ok=True)
                    walk(entry, rel)
                    continue
                if only_files is not None and rel.replace(os.sep, '/') not in only_files:
                    continue
                if 'link' in entry:
                    # 符号链接：Windows 创建需特权，官方包当前不含此类条目。
                    # 不静默丢弃——记下来由调用方提示，否则重打包后链接会无声消失。
                    links.append(rel.replace(os.sep, '/'))
                    continue
                dest = os.path.join(out_dir, rel)
                parent = os.path.dirname(dest)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                if entry.get('unpacked'):
                    # 注意顺序：unpacked 条目在 header 里**没有 offset 字段**
                    # （它们在 asar 里只占一个索引位，真正内容在 .unpacked 目录）。
                    # 所以必须先用 unpacked 分流，再谈 offset，否则会把所有外部文件
                    # 当成"无 offset 异常"全跳掉——这个顺序错过一次，
                    # 表现是只解出 738 个文件、连 package.json 都没有。
                    src = os.path.join(unpacked_dir, rel)
                    if not os.path.isfile(src):
                        skipped.append(rel.replace(os.sep, '/'))
                        continue
                    shutil.copy2(src, dest)
                elif 'offset' in entry:
                    f.seek(base + int(entry['offset']))
                    with open(dest, 'wb') as out:
                        out.write(f.read(entry['size']))
                else:
                    # 既不是目录、链接、unpacked，也没有 offset：未知条目类型。
                    # 记录下来跳过，别让 entry['offset'] 抛 KeyError 把整个流程带崩。
                    skipped.append(rel.replace(os.sep, '/') + '（无 offset 字段）')
                    continue
                counter[0] += 1

        walk(header, '')
        return counter[0], skipped, links
    finally:
        f.close()


# ----------------------------------------------------------------------------
# asar 写入侧：内置打包器 + 自校验（官方 @electron/asar 不可用时的完整回退）
# ----------------------------------------------------------------------------
# 为什么必须自己实现"写"：npx 跑不起来时（npm 缓存 EPERM、公司网络装不上包、
# Node 环境残缺、杀软拦截），官方工具连启动都做不到，而汉化最后一步恰恰是
# "把改好的目录重新打回 app.asar"——只有只读的降级路径等于死路一条。
#
# 二进制格式必须与 @electron/asar 4.x 逐字段对齐，否则 Electron 会按错误的
# 偏移读数据，表现是白屏/启动失败，而且几乎无法反查。实测对照的真实头部：
#   [0:4]   UInt32 固定 4
#   [4:8]   UInt32 sizeBuf 里写的 headerBuf.length = 8 + align4(jsonLen)
#   [8:12]  UInt32 headerPickle 的 payloadSize = 4 + align4(jsonLen)
#   [12:16] UInt32 真实 jsonLen（不带 padding）
#   [16:]   JSON + 补零到 4 字节对齐
#   数据区起点 = 12 + [8:12] = 16 + align4(jsonLen)
ASAR_BLOCK_SIZE = 4 * 1024 * 1024      # 与官方 integrity.js 的 BLOCK_SIZE 一致
ASAR_MAX_FILE = 0xFFFFFFFF             # 官方的 UINT32_MAX 上限（单个文件 4GB）


def _walk_raise(e):
    """os.walk 的错误处理器：默认行为是把权限错误吞掉、静默跳过读不了的目录，
    结果就是「包里悄悄缺文件」和「校验看着一致」同时发生。这里一律抛出。"""
    raise e


def _js_sort_key(s):
    """模拟 JS 默认字符串排序（按 UTF-16 码元逐个比较）。

    Python 的 str 排序按 Unicode 码点比，在增补平面字符（emoji、部分生僻汉字）上
    顺序与 JS 相反：U+1F600 的 UTF-16 首码元是 0xD83D(55357)，小于 U+FF5A(65370)；
    而它的码点 0x1F600(128512) 又大于 0xFF5A。实测两个文件打包后 header 键序颠倒。
    排序只影响 header 键序：功能不受影响，但做不到与官方产物逐字节一致。
    """
    raw = s.encode("utf-16-be", "surrogatepass")
    return tuple(int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2))


def asar_file_integrity(path):
    """按 @electron/asar 的规则算一个文件的完整性记录。

    结构与官方 integrity.js 的 getFileIntegrity() 完全一致：
        {"algorithm":"SHA256", "hash":<整文件 hex>,
         "blockSize":4194304, "blocks":[<每 4MB 一块的 hex>]}

    三个容易踩的点：
      * hash 是**十六进制**字符串，不是 base64（Electron 只认 hex）；
      * 分块按 4MB 累计切，不能按读取批次切（读取 chunk 可以任意大小）；
      * 空文件也必须有一个 block（空内容的 sha256），blocks 留空会让校验失败。

    返回 (integrity 字典, 文件字节数)
    """
    import hashlib
    whole = hashlib.sha256()
    blk = hashlib.sha256()
    blocks = []
    filled = 0
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            whole.update(chunk)
            pos = 0
            while pos < len(chunk):
                take = min(ASAR_BLOCK_SIZE - filled, len(chunk) - pos)
                blk.update(chunk[pos:pos + take])
                filled += take
                pos += take
                if filled == ASAR_BLOCK_SIZE:
                    blocks.append(blk.hexdigest())
                    blk = hashlib.sha256()
                    filled = 0
    if filled > 0 or not blocks:
        blocks.append(blk.hexdigest())
    return ({"algorithm": "SHA256", "hash": whole.hexdigest(),
             "blockSize": ASAR_BLOCK_SIZE, "blocks": blocks}, size)


def asar_pack_py(src_dir, out_asar, unpack_prefixes=None, executable_paths=None,
                 unpacked_paths_exact=None):
    """纯 Python 打包 asar（官方 @electron/asar 不可用时的回退方案）。

    unpack_prefixes：需要外部化到 `<out>.unpacked/` 的路径前缀（'/' 分隔）。
    语义与官方 `--unpack-dir` 一致：文件相对路径等于前缀、或以 "前缀/" 开头即外部化。

    返回 (包内文件数, 外部化文件数, 产物字节数, 实际外部化的路径集合)
    """
    import struct

    src_dir = os.path.abspath(src_dir)
    if not os.path.isdir(src_dir):
        raise RuntimeError(f"待打包目录不存在：{src_dir}")

    prefixes = []
    for p in (unpack_prefixes or []):
        p = str(p).strip().strip("/\\").replace("\\", "/")
        if p and p not in prefixes:
            prefixes.append(p)

    def should_unpack(rel_slash):
        if unpacked_paths_exact is not None:
            return rel_slash in unpacked_paths_exact
        for p in prefixes:
            if rel_slash == p or rel_slash.startswith(p + "/"):
                return True
        return False

    # 1) 收集全部路径并做全局字符串排序。
    #    官方 crawlfs 是 crawled.sort()（JS 默认按 UTF-16 码元排序），这里必须用
    #    _js_sort_key 而不是 Python 默认排序，否则增补平面字符会排错位置。
    dirs_rel, files_rel = [], []
    for root, dnames, fnames in os.walk(src_dir, onerror=_walk_raise):
        rel_root = os.path.relpath(root, src_dir)
        rel_root = "" if rel_root == "." else rel_root
        for d in dnames:
            dirs_rel.append(os.path.join(rel_root, d) if rel_root else d)
        for fn in fnames:
            files_rel.append(os.path.join(rel_root, fn) if rel_root else fn)
    all_rel = sorted(set(dirs_rel) | set(files_rel),
                     key=lambda p: _js_sort_key(p.replace(os.sep, "/")))

    header = {"files": {}}

    def node_for(rel):
        """取（必要时创建）目录链节点。与官方 searchNodeFromDirectory 行为一致。"""
        cur = header
        if not rel:
            return cur
        for part in rel.replace(os.sep, "/").split("/"):
            cur = cur.setdefault("files", {}).setdefault(part, {"files": {}})
        return cur

    packed = unpacked = 0
    offset = 0
    seen_hash = {}          # 官方 4.x 会按内容 hash 复用数据段，这里保持一致，避免体积翻倍
    pending = []            # [(源路径, 相对路径, 是否外部化)]
    unpacked_paths = set()

    for rel in all_rel:
        abs_path = os.path.join(src_dir, rel)
        rel_slash = rel.replace(os.sep, "/")
        parent_node = node_for(os.path.dirname(rel))
        name = os.path.basename(rel)

        if os.path.islink(abs_path):
            # 符号链接在 asar 里是 {"link": 目标} 条目，不是文件内容。
            # 内置打包器不重建它：os.walk 不跟随链接目录，会把链接当成空目录写进
            # header —— 内容凭空消失且校验也查不出来（那种包能启动但功能缺失）。
            # 宁可明确失败，也不能产出这种包。
            raise RuntimeError(
                f"待打包目录里含符号链接，内置打包器不支持：{rel_slash}\n"
                "  请先修复 npm 环境（让 npx 可用）后重试。")

        if os.path.isdir(abs_path):
            node = parent_node["files"].setdefault(name, {})
            # 键序对齐官方 insertDirectory：先 unpacked 再 files。
            # 顺序反了功能一样（Electron 按 key 查），但整包就做不到与官方
            # 产物逐字节一致，日后比对差异会被这个假信号带偏。
            if should_unpack(rel_slash):
                node["unpacked"] = True
            node.setdefault("files", {})
            continue

        if not os.path.isfile(abs_path):
            raise RuntimeError(f"不是普通文件，无法打包：{rel}")

        node = parent_node["files"].setdefault(name, {})
        if executable_paths is not None and rel_slash in executable_paths:
            node["executable"] = True
        integrity, size = asar_file_integrity(abs_path)
        if size > ASAR_MAX_FILE:
            raise RuntimeError(f"单个文件超过 4.2GB，asar 格式不支持：{rel}")
        node["size"] = size
        if should_unpack(rel_slash):
            # 外部文件在 asar 里只留索引，没有 offset（内容在 .unpacked 目录）
            node["unpacked"] = True
            node["integrity"] = integrity
            unpacked += 1
            unpacked_paths.add(rel_slash)
            pending.append((abs_path, rel, True))
        else:
            h = integrity["hash"]
            # 键序对齐官方 storeFileEntry：size → offset → [executable] → integrity
            if h in seen_hash:
                node["offset"] = seen_hash[h]
            else:
                node["offset"] = str(offset)
                seen_hash[h] = str(offset)
                offset += size
                pending.append((abs_path, rel, False))
            if executable_paths is None and not IS_WIN and (os.stat(abs_path).st_mode & 0o100):
                node["executable"] = True
            node["integrity"] = integrity
            packed += 1

    # 2) 序列化 header：与 JSON.stringify 对齐（无空格、不转义非 ASCII）
    #    ensure_ascii=False 不能省：官方 JSON.stringify 直接输出原始 UTF-8 字符，
    #    默认的 True 会把中文/日文文件名转成 \uXXXX，header 变长且与官方产物对不上。
    json_bytes = json.dumps(header, separators=(",", ":"),
                            ensure_ascii=False).encode("utf-8")
    json_len = len(json_bytes)
    padded = (json_len + 3) & ~3
    header_payload = 4 + padded           # Pickle payloadSize = 长度前缀 + 对齐后的 JSON
    head = struct.pack("<4I",
                       4,
                       8 + padded,        # sizeBuf 里写的 headerBuf.length
                       header_payload,    # headerPickle 的 payloadSize
                       json_len)          # 真实 JSON 长度（不带 padding）

    # 3) 落盘：先写 .part 再改名，避免中途失败留下半个"看起来存在"的 asar
    out_unpacked = out_asar + ".unpacked"
    if os.path.isdir(out_unpacked):
        shutil.rmtree(out_unpacked, ignore_errors=True)
    if unpacked:
        os.makedirs(out_unpacked, exist_ok=True)
    part = out_asar + ".part"
    try:
        with open(part, "wb") as f:
            f.write(head)
            f.write(json_bytes)
            f.write(b"\x00" * (padded - json_len))
            for abs_path, rel, is_unpack in pending:
                if is_unpack:
                    dest = os.path.join(out_unpacked, rel)
                    parent = os.path.dirname(dest)
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    shutil.copyfile(abs_path, dest)
                else:
                    with open(abs_path, "rb") as srcf:
                        shutil.copyfileobj(srcf, f, 1024 * 1024)
        os.replace(part, out_asar)
    except Exception:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return packed, unpacked, os.path.getsize(out_asar), unpacked_paths


def asar_verify_archive(asar_path, src_dir, expect_unpacked=None):
    """把刚打好的包原样读回来，逐文件与源目录核对（内置打包器的自证手段）。

    "写进去了"不等于"能读对"：Electron 完全依赖 header 里的 offset/size 定位
    内容，少算 1 个字节就会读出错位的垃圾。所以必须闭环验证——
        源文件 sha256 == header 记录的 hash == 从包内按 offset/size 读回的 sha256
    再核对文件集合与外部化清单。任何一项不符都不允许部署。

    返回问题描述列表（空列表 = 全部通过）。
    """
    import struct
    import hashlib

    problems = []
    src_dir = os.path.abspath(src_dir)
    archive_size = os.path.getsize(asar_path)

    with open(asar_path, "rb") as f:
        head = f.read(16)
        if len(head) < 16:
            return ["产物头部不足 16 字节"]
        magic, _size, header_size, header_str_size = struct.unpack("<4I", head)
        if magic != 4:
            return [f"产物 magic 异常（{magic}）"]
        f.seek(16)
        try:
            header = json.loads(f.read(header_str_size).decode("utf-8"))
        except Exception as e:
            return [f"产物 header 解析失败（{e}）"]
        base = 12 + header_size
        unpacked_dir = asar_path + ".unpacked"
        found = set()

        def walk(node, prefix):
            for name, entry in node.get("files", {}).items():
                rel = f"{prefix}/{name}" if prefix else name
                if "files" in entry:
                    walk(entry, rel)
                    continue
                if "link" in entry:
                    # 链接条目也要计入 found：源目录里它是符号链接（os.walk 会列出），
                    # 不算进来会被反向核对误报成"漏打包"。
                    found.add(rel)
                    continue
                found.add(rel)
                integ = entry.get("integrity") or {}
                want = integ.get("hash")
                src_path = os.path.join(src_dir, rel.replace("/", os.sep))
                if not os.path.isfile(src_path):
                    problems.append(f"{rel}：源目录里没有这个文件")
                    continue
                try:
                    got = _sha256_file(src_path)
                except OSError as e:
                    problems.append(f"{rel}：读源文件失败（{e}）")
                    continue
                if not want:
                    problems.append(f"{rel}：header 缺少 integrity")
                elif got != want:
                    problems.append(f"{rel}：header 记录的 hash 与源文件不符")
                if entry.get("unpacked"):
                    ext = os.path.join(unpacked_dir, rel.replace("/", os.sep))
                    if not os.path.isfile(ext):
                        problems.append(f"{rel}：声明外部化但 .unpacked 下缺文件")
                    elif _sha256_file(ext) != got:
                        problems.append(f"{rel}：.unpacked 里的内容与源文件不符")
                    continue
                off = entry.get("offset")
                if off is None:
                    problems.append(f"{rel}：既没有 offset 也没声明 unpacked")
                    continue
                try:
                    off = int(off)
                    size = int(entry.get("size", -1))
                except (TypeError, ValueError):
                    problems.append(f"{rel}：offset/size 不是整数")
                    continue
                if size != os.path.getsize(src_path):
                    problems.append(f"{rel}：size 与源文件大小不符")
                if off < 0 or base + off + size > archive_size:
                    problems.append(f"{rel}：数据区间越界")
                    continue
                f.seek(base + off)
                data = f.read(size)
                if len(data) != size:
                    problems.append(f"{rel}：按 offset/size 只读到 {len(data)} 字节")
                elif hashlib.sha256(data).hexdigest() != got:
                    problems.append(f"{rel}：包内实际字节与源文件不一致")

        walk(header, "")

        # 反向核对：源目录里每个文件都必须出现在包中（漏打包会静默丢功能）
        for root, _dirs, fnames in os.walk(src_dir, onerror=_walk_raise):
            rel_root = os.path.relpath(root, src_dir)
            rel_root = "" if rel_root == "." else rel_root
            for fn in fnames:
                p = (rel_root + os.sep + fn) if rel_root else fn
                ps = p.replace(os.sep, "/")
                if ps not in found:
                    problems.append(f"{ps}：源目录有、产物里没有（漏打包）")

        if expect_unpacked is not None:
            got_up = get_unpacked_set(asar_path)
            for miss in sorted(set(expect_unpacked) - got_up)[:5]:
                problems.append(f"{miss}：应外部化却没标记 unpacked")
    return problems


def builtin_required(npx):
    """是否必须完全绕开 npx（没有 npx，或 npm 缓存不可写）"""
    return (not npx) or (NPM_CACHE_PROBLEM is not None)


def _report_extract_skips(skipped_unpacked, skipped_links):
    """内置解包器跳过项的统一提示（两类跳过原因完全不同，别合并成一条）"""
    if skipped_unpacked:
        log(f"发现 {len(skipped_unpacked)} 个缺失或异常的条目，请检查安装是否完整。", warn=True)
        for _s in skipped_unpacked[:5]:
            log(f"    {_s}", warn=True)
    if skipped_links:
        log(f"跳过 {len(skipped_links)} 个符号链接（Windows 无法重建，重打包后会消失）：", warn=True)
        for _s in skipped_links[:5]:
            log(f"    {_s}", warn=True)
        log("若汉化后出现异常，请把这段信息反馈给维护者", warn=True)


def extract_any(npx, asar_path, out_dir, quiet=False):
    """解包：能走官方工具就走，走不通自动降级内置解包器。

    返回 (实际使用的工具, 跳过的外部条目, 跳过的符号链接)，工具为 "npx"/"builtin"。
    """
    if builtin_required(npx):
        n_files, skipped, links = asar_extract_py(asar_path, out_dir)
        if not quiet:
            log(f"内置解包器完成：{n_files} 个文件", ok=True)
            _report_extract_skips(skipped, links)
        return "builtin", skipped, links
    try:
        asar_run(npx, "extract", asar_path, out_dir, soft=True)
        return "npx", [], []
    except AsarToolError:
        # 两个来源会导致这里失败：npm 环境坏（缓存不可写等）或官方包自身有坏条目。
        # 两种情况内置解包器都能扛，所以统一降级，不再区分。
        log("官方 asar 工具解包失败，改用内置解包器处理", warn=True)
        n_files, skipped, links = asar_extract_py(asar_path, out_dir)
        if not quiet:
            log(f"内置解包器完成：{n_files} 个文件", ok=True)
            _report_extract_skips(skipped, links)
        return "builtin", skipped, links


def _discard_partial(out_asar):
    """清掉内置打包器的半成品，绝不留下"看起来存在"的残包"""
    for p in (out_asar + ".part", out_asar, out_asar + ".unpacked"):
        try:
            if os.path.isfile(p):
                os.remove(p)
            elif os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def pack_any(npx, src_dir, out_asar, unpack_pattern, unpack_prefixes,
             force_builtin=False, executable_paths=None, unpacked_paths_exact=None):
    """打包：优先官方工具，失败或环境不可用时用内置打包器（带闭环自校验）。

    force_builtin：外部化目录有多处时置 True。官方 `--unpack-dir` 只接受单条
    前缀/模式，多目录只能靠花括号拼 glob，而它对 isUnpackedDir 的 startsWith
    判定无效——结果是外部文件全被塞回包内、结构守卫必然报缺失。这种情况直接
    用支持多前缀的内置打包器，别让它撞上一条注定失败的路径。

    返回 "npx" / "builtin"。内置路径任何失败都转成 AsarToolError 抛出，
    由调用方中止——绝不允许把未经核对的新包替换上去。
    """
    if not (force_builtin or builtin_required(npx)):
        try:
            # soft=True 是降级的前提：不带它会直接 die，下面的 except 永远等不到异常。
            if unpack_pattern:
                asar_run(npx, "pack", src_dir, out_asar,
                         "--unpack-dir", unpack_pattern, soft=True)
            else:
                asar_run(npx, "pack", src_dir, out_asar, soft=True)
            return "npx"
        except AsarToolError:
            log("官方 asar 工具打包失败，改用内置打包器", warn=True)
    elif force_builtin and not builtin_required(npx):
        log(f"外部目录有 {len(unpack_prefixes)} 处，官方 --unpack-dir 只能表达单条前缀，"
            "改用内置打包器", warn=True)

    try:
        packed, unpacked, nbytes, unpacked_paths = asar_pack_py(
              src_dir, out_asar, unpack_prefixes, executable_paths, unpacked_paths_exact)
        log(f"内置打包器完成：{packed} 个文件写入包内、{unpacked} 个外部化，"
            f"产物 {nbytes // 1024} KB", ok=True)
        problems = asar_verify_archive(out_asar, src_dir,
                                       expect_unpacked=unpacked_paths)
    except AsarToolError:
        raise
    except Exception as e:
        # 内置路径的失败五花八门（磁盘满、文件被占用、权限不足、含符号链接、
        # 目录读不了……），调用方只认 AsarToolError。不转就会直接喷 traceback，
        # 用户看到的是 Python 栈而不是"打包失败，原包未改动"。
        _discard_partial(out_asar)
        raise AsarToolError(f"内置打包失败：{e}")
    if problems:
        _discard_partial(out_asar)
        raise AsarToolError("内置打包自校验未通过：" + "；".join(problems[:3]))
    log("内置打包自校验通过：所有文件按 offset 读回后与源文件逐字节一致", ok=True)
    return "builtin"


def node_check(files):
    """语法门禁：对所有被修改的 JS 文件做 node --check 静态校验。
    任何异常都视为"校验不通过"——宁可中止，也不能让未校验的产物部署。
    没有 node 时返回空列表，由 structure_check() 接管（调用方负责提示差异）。"""
    if not NODE_OK:
        # 安全阀：降级只允许发生在 check_env() 已经探测过、并且确认 node 不可用之后。
        # 没探测过就走到这里，说明调用方漏掉了 check_env()——那种情况必须中止，
        # 否则会把最严格的语法校验悄悄关掉。
        if not NODE_PROBED:
            die("内部错误：node 探测未执行（漏调 check_env）。\n"
                "  为避免在未校验的情况下改动程序，已中止，原文件未被修改。\n"
                "  请把这句话反馈给维护者。")
        return []
    bad = []
    for f in files:
        try:
            # 用绝对路径而不是裸 "node"：PATH 里可能有同名干扰项，
            # 而且 CheckEnv 已经验证过这个路径能启动，没必要再赌一次 PATH 解析。
            r = subprocess.run([NODE_BIN, "--check", f], capture_output=True, text=True,
                               encoding='utf-8', errors='replace')
        except Exception as e:
            bad.append((f, f"无法执行 node --check（{NODE_BIN}）：{e}"))
            continue
        if r.returncode != 0:
            bad.append((f, (r.stderr or r.stdout)[-500:]))
    return bad


def _bracket_balance(src):
    """粗略统计未闭合的括号数量（跳过字符串与注释）。

    只作参考：JS 的正则字面量（如 /[{}]/）会被误当成括号，
    因此这个结果**不能**用来阻断流程，只在大幅偏离时提示用户。
    返回未闭合左括号的个数；出现"多余右括号"时返回 -1。
    """
    pairs = {'(': ')', '[': ']', '{': '}'}
    closers = {')': '(', ']': '[', '}': '{'}
    stack = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch == '/' and i + 1 < n and src[i + 1] == '/':
            j = src.find('\n', i)
            if j < 0:
                break
            i = j
            continue
        if ch == '/' and i + 1 < n and src[i + 1] == '*':
            j = src.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        if ch in ('"', "'", '`'):
            quote = ch
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in pairs:
            stack.append(ch)
        elif ch in closers:
            if stack and stack[-1] == closers[ch]:
                stack.pop()
            else:
                return -1
        i += 1
    return len(stack)


def structure_check(files):
    """没有 Node.js 时的替代校验：结构级，不是语法级。

    只覆盖"注入把文件弄坏"的几种典型症状，不能替代 node --check：
      1. 文件能被 UTF-8 解码、非空
      2. 注入块标记成对、顺序正确、不重复
      3. 括号计数没有明显异常（参考项）
    返回 (problems, warnings)；problems 非空即中止。
    """
    problems, warnings = [], []
    # 第三个数字是块内容的最小长度（实测：engine 1,386,048 / menu 2,268 / tray 370 / ctx 1,819）。
    # 取正常值的约 1/4 作下限：既能抓"块被清空/截断到一小截"，又不会误伤正常文件。
    marker_pairs = ((ENGINE_START, ENGINE_END, 300000),
                    (MENU_START, MENU_END, 500),
                    (TRAY_START, TRAY_END, 150),
                    (CTX_START, CTX_END, 400))
    for f in files:
        name = os.path.basename(f)
        try:
            c = Path(f).read_text(encoding='utf-8')
        except UnicodeDecodeError as e:
            problems.append(f"{name}: UTF-8 解码失败（{e}）")
            continue
        except OSError as e:
            problems.append(f"{name}: 读取失败（{e}）")
            continue
        if not c.strip():
            problems.append(f"{name}: 文件为空")
            continue
        if "\x00" in c:
            problems.append(f"{name}: 含 NUL 字节（写入异常）")
            continue
        for s, e, min_len in marker_pairs:
            ns, ne = c.count(s), c.count(e)
            if ns != ne:
                problems.append(f"{name}: 注入标记不成对（{ns} 个 START / {ne} 个 END）")
            elif ns > 1:
                problems.append(f"{name}: 注入标记重复（{ns} 次）")
            elif ns == 1:
                si, ei = c.index(s), c.index(e)
                if si > ei:
                    problems.append(f"{name}: 注入标记顺序颠倒")
                elif ei - si < min_len:
                    problems.append(f"{name}: 注入块内容异常短（{ei - si} 字节，正常应 ≥ {min_len}）")
        bal = _bracket_balance(c)
        # 括号统计仅作兜底提示，阈值放到 200：实测正常文件因正则字面量会有 1~5 的偏移
        # （preload -1、sshArgs 5），逐个报出来只会吓人；真正被整段截断的文件偏移是几百。
        if abs(bal) > 200:
            warnings.append(f"{name}: 括号计数严重异常（{bal}），若界面异常请用「恢复官方原版」")
    return problems, warnings


# ----------------------------------------------------------------------------
# 进程管理
# ----------------------------------------------------------------------------
def _safe_run(cmd, timeout=30):
    """执行命令并忽略一切失败。用于杀进程、启动应用这类
    "失败也不影响主流程"的场景，避免因系统异常中断整个汉化。"""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception:
        return None


def _mac_running_pids(app_bundle=None):
    """macOS：列出 Antigravity 相关进程 (pid, 可执行路径)。
    用 ps -axo pid,comm 拿 PID 与可执行文件全路径，再按路径精确过滤——
    绝不使用 `pkill -f Antigravity` 这种模糊匹配：它会误杀其他目录下的同名程序，
    甚至可能杀掉本脚本自身（脚本路径里就含 Antigravity 字样）。"""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,comm="],
                             capture_output=True, text=True,
                             encoding='utf-8', errors='replace').stdout
    except Exception:
        return []
    marker = os.path.abspath(app_bundle).lower() if app_bundle else ""
    hits = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        pid_s, path = parts
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        low = path.lower()
        base = os.path.basename(low)
        if marker and low.startswith(marker + os.sep):
            hits.append((pid, path))
        elif base in ("antigravity", "language_server", "antigravity helper"):
            # 路径可读但不在预期包内（用户装在非常规位置）——文件名精确匹配才认
            hits.append((pid, path))
    me = os.getpid()
    return [(p, path) for p, path in hits if p != me]


def _same_install_exe(exe_path, resources_dir):
    """进程的可执行文件是否就是本次要改的那份安装里的 Antigravity.exe。

    为什么不能只按文件名认（v1.18 审计发现）：`--path` 指向另一份拷贝时，
    旧逻辑会把**正在运行的那份安装**也一起 taskkill 掉。用户感觉像"工具把我的
    应用关了"，其实只是在改另一份目录。
    用 samefile 而不是字符串比较：Windows 的 8.3 短路径、盘符大小写、符号链接
    都能正确识别成同一个文件；目标文件不存在时返回 False（那份安装本来也没在跑）。
    """
    if not exe_path or not resources_dir:
        return False
    try:
        target = os.path.join(os.path.dirname(os.path.abspath(resources_dir)), "Antigravity.exe")
        return os.path.samefile(exe_path, target)
    except OSError:
        return False


def _linux_ancestor_pids():
    """Linux：获取当前进程的所有祖先 PID 集合（通过 /proc/<pid>/status 的 PPid 链回溯）。
    用于判断汉化工具是否正运行在 Antigravity 自身的内置终端或智能体会话中——
    若是，决不能杀死祖先进程（否则会把汉化脚本自己一起杀掉），而应自动走 POSIX 原子热替换。"""
    ancestors = set()
    cur = os.getpid()
    for _ in range(64):
        if cur <= 1 or cur in ancestors:
            break
        ancestors.add(cur)
        ppid = 0
        try:
            with open(f"/proc/{cur}/status", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("PPid:"):
                        ppid = int(line.split(":", 1)[1].strip())
                        break
        except Exception:
            break
        cur = ppid
    return ancestors


def _linux_running_pids(resources_dir=None):
    """Linux：通过 /proc/<pid>/exe 内核符号链接精确匹配目标安装目录下的进程。
    只匹配可执行文件真实路径位于本次 Antigravity 安装目录（resources 的上级目录）内的进程，
    绝不依赖模糊的进程名子串匹配，彻底杜绝误杀其他编辑器（如 VS Code / Neovim）的 language_server。"""
    if not os.path.isdir("/proc"):
        return []
    install_root = ""
    if resources_dir:
        try:
            install_root = os.path.realpath(os.path.dirname(os.path.abspath(resources_dir)))
        except OSError:
            install_root = os.path.dirname(os.path.abspath(resources_dir))
    me = os.getpid()
    hits = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == me:
            continue
        try:
            exe = os.path.realpath(f"/proc/{pid}/exe")
        except OSError:
            continue
        if not exe:
            continue
        # 剥离内核在二进制被更新后追加的 " (deleted)" 后缀
        if exe.endswith(" (deleted)"):
            exe = exe[:-10]
        if install_root and (exe == install_root or exe.startswith(install_root + os.sep)):
            hits.append((pid, exe))
    return hits


def kill_processes(auto=False, resources_dir=None, no_kill=False):
    """关闭 Antigravity 相关进程。按可执行文件路径过滤，只杀安装目录下的进程——
    其他软件恰好同名（如 language_server）的进程绝不误杀。"""
    if ISOLATED:
        return
    if no_kill:
        log("已启用免关进程模式（--no-kill）：直接进行原子热替换，完成后重启 Antigravity 即可生效", ok=True)
        return
    if IS_MAC:
        app_bundle = find_app_bundle(resources_dir)
        procs = _mac_running_pids(app_bundle)
        if not procs:
            return
        desc = ", ".join(f"{os.path.basename(p)}({pid})" for pid, p in procs[:6])
        if len(procs) > 6:
            desc += f" 等 {len(procs)} 个进程"
        if not auto:
            print(f"[!] 检测到正在运行：{desc}")
            ans = input("    需要关闭它们才能继续，是否关闭？(Y/n)：").strip().lower()
            if ans not in ("", "y", "yes"):
                die("已取消。请手动退出 Antigravity 后重试（菜单栏图标 → 退出）。",
                    log=False)
        log(f"正在关闭进程：{desc}")
        for pid, _ in procs:
            _safe_run(["kill", "-TERM", str(pid)])
        for _ in range(15):
            time.sleep(0.2)
            if not _mac_running_pids(app_bundle):
                log("进程已全部退出", ok=True)
                return
        for pid, _ in _mac_running_pids(app_bundle):
            _safe_run(["kill", "-KILL", str(pid)])
        time.sleep(0.5)
        if _mac_running_pids(app_bundle):
            log("部分进程未退出（若有 Helper 残留，建议重启后再试）", warn=True)
        else:
            log("进程已全部退出", ok=True)
        return

    if not IS_WIN:
        procs = _linux_running_pids(resources_dir)
        if not procs:
            return
        ancestors = _linux_ancestor_pids()
        if any(pid in ancestors for pid, _ in procs):
            log("检测到当前正在 Antigravity 内部终端/会话中运行，自动启用 POSIX 原子热替换（不强杀当前会话）", ok=True)
            log("汉化部署完成后，手动重启一次 Antigravity 即可看到中文界面。", ok=True)
            return
        desc = ", ".join(f"{os.path.basename(p)}({pid})" for pid, p in procs[:6])
        if len(procs) > 6:
            desc += f" 等 {len(procs)} 个进程"
        if not auto:
            print(f"[!] 检测到 Antigravity 正在运行（已按安装路径精确匹配）：{desc}")
            ans = input("    是否关闭它们后继续？(Y=关闭 / h=不关闭直接热替换 / n=取消，默认 Y)：").strip().lower()
            if ans in ("h", "hot"):
                log("已选择热替换模式：保持当前进程运行，汉化完成后重启 Antigravity 即可生效", ok=True)
                return
            if ans not in ("", "y", "yes"):
                die("已取消。请手动退出 Antigravity 后重试。", log=False)
        log(f"正在关闭进程：{desc}")
        for pid, _ in procs:
            _safe_run(["kill", "-TERM", str(pid)])
        for _ in range(15):
            time.sleep(0.2)
            if not _linux_running_pids(resources_dir):
                log("进程已全部退出", ok=True)
                return
        for pid, _ in _linux_running_pids(resources_dir):
            _safe_run(["kill", "-KILL", str(pid)])
        time.sleep(0.5)
        if _linux_running_pids(resources_dir):
            log("部分进程未完全退出，将继续使用 POSIX 原子替换部署（完成后重启即可）", warn=True)
        else:
            log("进程已全部退出", ok=True)
        return

    # Windows：枚举进程的可执行路径，只处理 Antigravity 目录下的
    try:
        out = subprocess.run(
            [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'Antigravity.exe' "
             "-or $_.Name -eq 'language_server.exe' } | "
             "Select-Object Name,ProcessId,ExecutablePath | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, encoding='utf-8', errors='replace').stdout
        procs = json.loads(out) if out.strip() else []
        if isinstance(procs, dict):
            procs = [procs]
    except Exception:
        procs = []
    targets = []
    for p in procs:
        path = p.get("ExecutablePath")
        if not path or not resources_dir:
            continue
        name = (p.get("Name") or "").lower()
        if name == "antigravity.exe" and _same_install_exe(path, resources_dir):
            targets.append(p)
        elif name == "language_server.exe":
            try:
                expected = os.path.join(resources_dir, "bin", "language_server.exe")
                if os.path.samefile(path, expected):
                    targets.append(p)
            except OSError:
                continue

    if not targets:
        return
    desc = ", ".join(f"{p['Name']}({p['ProcessId']})" for p in targets)
    if not auto:
        print(f"[!] 检测到正在运行：{desc}")
        ans = input("    需要关闭它们才能继续，是否关闭？(Y/n)：").strip().lower()
        if ans not in ("", "y", "yes"):
            die("已取消。请手动退出 Antigravity 后重试。", log=False)
    log(f"正在关闭进程：{desc}")
    for p in targets:
        _safe_run(["taskkill", "/F", "/PID", str(p["ProcessId"])])
    for _ in range(20):
        time.sleep(0.3)
        _t = _safe_run(["tasklist"])
        task = (_t.stdout.decode("utf-8", "replace").lower()
                if _t is not None and _t.stdout else "")
        if not any(f"{p['Name'].lower()} " in task or task.endswith(p["Name"].lower()) for p in targets):
            log("进程已全部退出", ok=True)
            return
    log("部分进程未退出，继续尝试（若部署失败请重启电脑后再试）", warn=True)


def launch_app(resources_dir):
    if IS_WIN:
        exe = os.path.join(os.path.dirname(resources_dir), "Antigravity.exe")
        if not os.path.isfile(exe):
            return
        # Windows 启动必须"断干净"，否则会踩三个坑（用户实测反馈）：
        #   1. Antigravity 的日志（DevTools 端口、wsl.exe 报错、自动更新）直接刷在本窗口上，
        #      满屏英文乱码，把菜单提示顶没了；
        #   2. 本窗口和它共享同一个控制台，用户点右上角 X 关窗口时，系统会发 CTRL_CLOSE
        #      给控制台里的所有进程，Antigravity 跟着一起退出；
        #   3. 反过来，程序执行完退出后窗口也不关（控制台还被 Antigravity 占着），
        #      看起来就像"输 0 没反应、关不掉"。
        # 解法：DETACHED_PROCESS 让它彻底脱离当前控制台，三路标准流全部指向 NUL，
        #      再配 CREATE_NEW_PROCESS_GROUP 免得 Ctrl+C 波及到它。
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        # 关键：从 Electron 系终端（VS Code / WorkBuddy / Cursor 等）里运行时，
        # 环境里会带着 ELECTRON_RUN_AS_NODE=1。Antigravity 本身也是 Electron 应用，
        # 继承到这个变量后会被当成 Node 解释器启动：不弹窗、立刻以 0 退出，
        # 看起来就像"汉化把软件搞坏了"。这里必须显式剔除。
        child_env = {k: v for k, v in os.environ.items() if k.upper() != "ELECTRON_RUN_AS_NODE"}
        try:
            p = subprocess.Popen(
                [exe], cwd=os.path.dirname(exe),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True, creationflags=flags, env=child_env)
        except Exception:
            # 极端情况（沙箱/权限拦截）退回老办法：能启动就行，代价是日志会打到本窗口
            try:
                os.startfile(exe)  # noqa
                log("已启动 Antigravity（兼容模式：它的日志可能会刷在本窗口）", ok=True)
            except Exception as e2:
                log(f"启动失败：{e2}（可手动打开）", warn=True)
            return
        time.sleep(0.8)
        if p.poll() is not None:
            log("启动失败：进程立刻退出了（可手动双击 Antigravity 试一次）", warn=True)
            return
        log("已启动 Antigravity（独立进程，关掉本窗口不会影响它）", ok=True)
        return
    if IS_MAC:
        bundle = find_app_bundle(resources_dir) or "/Applications/Antigravity.app"
        if not os.path.isdir(bundle):
            log(f"未找到应用包：{bundle}（可手动打开）", warn=True)
            return
        try:
            r = subprocess.run(["open", bundle], capture_output=True, text=True,
                               encoding='utf-8', errors='replace')
        except Exception as e:
            log(f"启动失败：{e}（可手动从「应用程序」打开）", warn=True)
            return
        if r.returncode == 0:
            log("已启动 Antigravity", ok=True)
        else:
            log(f"启动失败：{(r.stderr or '').strip()[:200]}\n"
                "  若提示「应用已损坏」，请看 README 的「打不开怎么办」一节。", warn=True)
        return
    # Linux：定位可执行文件并以独立会话后台启动（剥离 ELECTRON_RUN_AS_NODE）
    install_root = os.path.dirname(os.path.abspath(resources_dir))
    exe = None
    for cand in (
        os.path.join(install_root, "antigravity-app"),
        os.path.join(install_root, "antigravity"),
        os.path.join(install_root, "Antigravity"),
        os.path.expanduser("~/.local/bin/antigravity-app"),
        shutil.which("antigravity-app"),
        os.path.expanduser("~/.local/bin/antigravity"),
        shutil.which("antigravity"),
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            # 同时装有两个版本时，不能启动另一份安装。
            if os.path.dirname(os.path.realpath(cand)) != os.path.realpath(install_root):
                continue
            exe = cand
            break
    if not exe:
        log("未找到 Antigravity 启动程序（可从应用菜单或终端手动打开）", warn=True)
        return
    child_env = {k: v for k, v in os.environ.items() if k.upper() != "ELECTRON_RUN_AS_NODE"}
    try:
        p = subprocess.Popen(
            [exe], cwd=os.path.dirname(exe),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True, start_new_session=True, env=child_env)
        time.sleep(0.8)
        if p.poll() is not None:
            log("启动失败：进程立刻退出了（可从应用菜单手动打开）", warn=True)
            return
        log(f"已启动 Antigravity（{exe}）", ok=True)
    except Exception as e:
        log(f"启动失败：{e}（可从应用菜单手动打开）", warn=True)


# ----------------------------------------------------------------------------
# macOS 代码签名（Mac 版的关键差异，Windows 无此环节）
# ----------------------------------------------------------------------------
# 为什么必须做：
#   macOS 对 .app 包做整体代码签名。我们替换了 app.asar，就破坏了原有签名，
#   系统会拒绝启动：提示"应用已损坏，无法打开"（Apple Silicon 上更可能直接启动失败）。
#   解法是用 ad-hoc 临时签名（codesign --sign -）重签一遍，无需苹果开发者证书。
#
# 为什么必须保留 entitlements：
#   Electron 运行时需要 JIT 等特殊权限，这些权限记录在 entitlements.plist 里。
#   如果直接裸签（不带 --entitlements），App 签名是有效的，但启动时会因缺少
#   JIT 权限而崩溃。所以流程是：先把原包的 entitlements 导出，再用它重签。

def _codesign_available():
    return shutil.which("codesign") is not None


def _mac_export_entitlements(app_bundle):
    """导出原包的 entitlements 到临时 plist。失败返回 None（后续用通用兜底）。

    注意两个真实存在的坑（都会导致"明明有权限却被丢弃"）：
      1. macOS 12+ 必须加 --xml，否则输出的是人类可读摘要而非 plist；
      2. Xcode 13.3+ 的 --xml 输出末尾会多一个 NUL(\\x00) 字节，
         它会让 plutil -lint 判定失败，必须先剥掉。
    """
    tmp_plist = os.path.join(tempfile.gettempdir(),
                             f"agy_zh_entitlements_{os.getpid()}.plist")
    try:
        r = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", app_bundle],
                           capture_output=True, timeout=60)
        raw = r.stderr or b""
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "replace")
        # 坑2：剥掉尾部 NUL 与空白
        raw = raw.rstrip(b"\x00").rstrip()
        text = raw.decode("utf-8", "replace")
        if "<plist" not in text:
            return None
        # codesign 可能在 plist 之前打印 "Executable=..." 等信息，从 <?xml 或 <plist 起截取
        if "<?xml" in text:
            start = text.index("<?xml")
        else:
            start = text.index("<plist")
        body = text[start:]

        with open(tmp_plist, "w", encoding="utf-8", newline="") as f:
            f.write(body)
        # 用 plutil 校验合法性（陷阱：--lint 成功才算过）
        v = subprocess.run(["plutil", "-lint", tmp_plist], capture_output=True, text=True)
        if v.returncode != 0:
            # 兜底再试一次：让 plutil 直接把 stdin 转成标准 plist 后落盘
            try:
                p2 = subprocess.run(["plutil", "-convert", "xml1", "-o", "-", "-"],
                                    input=body.encode("utf-8"),
                                    capture_output=True, timeout=30)
                if p2.returncode == 0 and b"<plist" in (p2.stdout or b""):
                    with open(tmp_plist, "wb") as f:
                        f.write(p2.stdout.rstrip(b"\x00").rstrip())
                    return tmp_plist
            except Exception:
                pass
            os.remove(tmp_plist)
            return None
        return tmp_plist
    except Exception:
        if os.path.exists(tmp_plist):
            try:
                os.remove(tmp_plist)
            except OSError:
                pass
        return None


def _mac_verify_signature(app_bundle):
    """校验当前签名是否有效。返回 (是否有效, 说明)"""
    try:
        r = subprocess.run(["codesign", "--verify", "--deep", "--strict", app_bundle],
                           capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=120)
        if r.returncode == 0:
            return True, "签名有效"
        return False, _zh_error(r.stderr or r.stdout)
    except Exception as e:
        return False, f"校验异常：{e}"


# ----------------------------------------------------------------------------
# 代码签名身份（designated requirement）
# ----------------------------------------------------------------------------
# 这是 Mac 端「汉化后还能不能更新」的唯一开关，改动前务必读完这段。
#
# 机制：
#   Squirrel.Mac（Electron 的 macOS 更新组件）在安装更新前，会先取**当前正在
#   运行的这个 app** 的 designated requirement（DR，代码身份），再用它去校验
#   下载回来的新包；新包必须满足这条 DR，否则直接拒绝安装。
#
#   默认情况下，`codesign --force --sign -`（ad-hoc 临时签名）生成的 DR 是
#   `cdhash H"..."` —— 也就是「只认这一个人二进制文件的哈希」。
#   官方新版的哈希必然不同，所以 ad-hoc 重签过的 app **永远不可能**通过官方的
#   应用内自动更新。这不是脚本写错，是签名机制本身决定的。
#
# 解法：
#   重签时用 `--requirements` 显式写入一条只锚定 bundle id 的 DR：
#       designated => identifier "com.google.antigravity"
#   这样当前 app 满足自己（identifier 一致，codesign --verify 仍通过），
#   官方新版（Google 签名）也满足（identifier 一致），Squirrel 就会放行。
#
# 代价（必须如实告知用户）：
#   DR 不再校验发布者证书，只校验 bundle id。安全性由更新通道的 HTTPS 与
#   sha512 校验承担。这比 cdhash 宽，但仍然只接受「同一个应用」。
#
# 兼容性：
#   旧版 macOS 或异常环境下 `--requirements` 可能不被接受。因此调用方必须
#   准备好「写入失败 → 回退普通重签」的降级路径，并在重签后回读 DR 确认。

def _mac_bundle_identifier(app_bundle):
    """读取 .app 的 CFBundleIdentifier。失败返回 None。
    优先用 plutil（系统自带，最可靠），再用 plistlib 兜底。"""
    plist = os.path.join(app_bundle, "Contents", "Info.plist")
    if not os.path.isfile(plist):
        return None
    try:
        r = subprocess.run(["plutil", "-extract", "CFBundleIdentifier", "raw", "-o", "-", plist],
                           capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=30)
        if r.returncode == 0:
            bid = (r.stdout or "").strip()
            if re.fullmatch(r"[A-Za-z0-9._-]{1,200}", bid):
                return bid
    except Exception:
        pass
    try:
        import plistlib
        with open(plist, "rb") as f:
            d = plistlib.load(f)
        bid = str(d.get("CFBundleIdentifier") or "").strip()
        if re.fullmatch(r"[A-Za-z0-9._-]{1,200}", bid):
            return bid
    except Exception:
        pass
    return None


def _mac_signing_identifier(app_bundle):
    """读取「当前签名」里的 Identifier（codesign -d --verbose=4 的 Identifier= 行）。
    必须在重签**之前**调用：重签后读到的就是新签名的标识了。

    为什么优先用它而不是 Info.plist 的 CFBundleIdentifier：
    两者通常相同，但官方若显式指定过 --identifier，就可能不同；
    用签名里的真实标识才能保证 DR 同时匹配「当前 app」和「官方新包」。"""
    try:
        r = subprocess.run(["codesign", "-d", "--verbose=4", app_bundle],
                           capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=60)
        text = (r.stderr or "") + (r.stdout or "")
        mm = re.search(r"^Identifier=(.+)$", text, re.M)
        if mm:
            val = mm.group(1).strip()
            if re.fullmatch(r"[A-Za-z0-9._-]{1,200}", val):
                return val
    except Exception:
        pass
    return None


def _mac_update_friendly_requirement(app_bundle):
    """构造稳定 DR（只锚定签名 identifier），返回 codesign -r 的字面量参数。
    拿不到标识时返回 None（调用方回退普通重签）。"""
    ident = _mac_signing_identifier(app_bundle) or _mac_bundle_identifier(app_bundle)
    if not ident:
        return None
    # 只允许安全字符，避免 requirement 语法被畸形标识破坏
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", ident):
        return None
    return f'=designated => identifier "{ident}"'


def _mac_read_designated_requirement(app_bundle):
    """回读当前签名里的 designated requirement 文本。
    codesign 把 DR 打到 stderr；失败返回空串。"""
    try:
        r = subprocess.run(["codesign", "-d", "-r-", app_bundle],
                           capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=60)
        return ((r.stderr or "") + (r.stdout or "")).strip()
    except Exception:
        return ""


def _mac_dr_line(dr_text):
    """从 `codesign -d -r-` 的输出里取出 designated requirement 那一行。

    为什么单独抽出来：codesign 的输出里还会有 Executable= / Identifier= /
    Format= 等行，直接拿最后一行或整体字符串判断都可能误判。
    只认以 `designated =>` 开头的行；没有这一行就返回空（视为「没有可用身份」）。"""
    for ln in (dr_text or "").splitlines():
        s = ln.strip()
        if s.startswith("designated =>"):
            return s
    return ""


def _mac_dr_is_stable(dr_text):
    """DR 是否已经摆脱 cdhash 锚定（即「跨版本稳定」）。
    只看 designated 那一行；ad-hoc 默认生成的 DR 一定含 cdhash。"""
    line = _mac_dr_line(dr_text).lower()
    if not line:
        return False
    return "cdhash" not in line


# Mach-O 魔数（含 32/64 位、大小端与 fat 包）。只读文件头 4 字节即可判断，
# 不依赖 file 命令，也不会被 Resources 里的同名文本文件骗到。
_MACHO_MAGIC = {
    b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf",   # 大端 32/64
    b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",   # 小端 32/64
    b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",   # fat（大端/小端）
}


def _mac_is_macho(path):
    """按魔数判断是否 Mach-O 文件。符号链接、目录、读不了的文件一律返回 False。"""
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return False
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head in _MACHO_MAGIC


def _mac_framework_resource_binaries(version_dir):
    """列出 framework 内 Resources / Libraries 下的 Mach-O。

    背景：codesign 只把 Contents/Frameworks、Contents/PlugIns、Contents/XPCServices、
    Contents/Helpers 这些固定位置当「嵌套代码」递归处理；Resources 里的可执行文件
    只被记一条文件哈希，**不会被重签**。

    Squirrel.framework/Versions/A/Resources/ShipIt 正是这种情况：
    它保持官方签名（hardened runtime、带 Team ID），却要加载被我们改成 ad-hoc 的
    Mantle/ReactiveObjC。库校验发现 Team ID 不同，dyld 直接拒绝加载：
      Library not loaded: @rpath/Mantle.framework/Mantle（different Team IDs）
    后果就是用户点「重启以更新」后主程序退出、ShipIt 起不来，既不安装也不重启。

    这些文件必须**先于 framework 本体**签名：先签本体的话，CodeResources 里记录的
    文件哈希会立刻过期，--verify 会直接报错。
    """
    out = []
    skip_suffix = (".lproj", ".app", ".framework", ".xpc", ".appex")
    for sub in ("Resources", "Libraries"):
        root_dir = os.path.join(version_dir, sub)
        if not os.path.isdir(root_dir):
            continue
        for root, dirs, files in os.walk(root_dir):
            dirs[:] = [d for d in dirs if not d.endswith(skip_suffix)]
            for fn in files:
                p = os.path.join(root, fn)
                if _mac_is_macho(p):
                    out.append(p)
    return out


def _mac_nested_code_items(app_bundle):
    """枚举 .app 内需要签名的嵌套代码（framework / helper app / dylib / 插件）。

    Apple 明确要求：嵌套代码应逐个签名，且**不能带 entitlements**
    （官方文档：不要在签 framework 时包含授权，包含它们会产生无效签名）。
    返回按"由内到外"排序的路径列表。"""
    items = []
    fw = os.path.join(app_bundle, "Contents", "Frameworks")
    if os.path.isdir(fw):
        try:
            for name in sorted(os.listdir(fw)):
                p = os.path.join(fw, name)
                if name.endswith(".framework"):
                    # framework 必须签 Versions/<具体版本>，不能签顶层（符号链接）
                    vers = os.path.join(p, "Versions")
                    if os.path.isdir(vers):
                        subs = [d for d in sorted(os.listdir(vers))
                                if d != "Current"]
                        if subs:
                            for s in subs:
                                vdir = os.path.join(vers, s)
                                # Resources/Libraries 里的 Mach-O 不在 codesign 认可的
                                # 嵌套代码位置上，必须显式先签（Squirrel 的 ShipIt 就是）
                                items.extend(_mac_framework_resource_binaries(vdir))
                                items.append(vdir)
                        else:
                            items.extend(_mac_framework_resource_binaries(p))
                            items.append(p)
                    else:
                        items.extend(_mac_framework_resource_binaries(p))
                        items.append(p)
                elif name.endswith((".app", ".dylib", ".node", ".so")):
                    items.append(p)
                elif os.path.isdir(p) and not name.endswith(".lproj"):
                    items.append(p)
        except OSError:
            pass
    # 顶层 PlugIns / XPCServices / Helpers 里的 appex 与 helper app
    for sub in ("PlugIns", "XPCServices", "Helpers"):
        d = os.path.join(app_bundle, "Contents", sub)
        if not os.path.isdir(d):
            continue
        try:
            for name in sorted(os.listdir(d)):
                p = os.path.join(d, name)
                if os.path.isdir(p) and name.endswith((".app", ".appex")):
                    items.append(p)
        except OSError:
            pass
    # Contents/Resources/bin/ 下的可执行文件（language_server 就在这里）
    #
    # 和上面 framework 的 Resources 是同一个坑：codesign 只把 Frameworks / PlugIns /
    # XPCServices / Helpers 这些固定位置当「嵌套代码」递归处理，Resources 里的 Mach-O
    # 只被记一条资源哈希，**不会被重签**。
    #
    # 但 language_server 自带 LC_CODE_SIGNATURE（v2.35.0 实测 403,536 字节）。
    # 汉化会等字节替换它里面的两段提示词，内容一变，签名里的 CDHash 就对不上，
    # 内核会直接拒绝执行这个子进程（表现为会话、补全全挂）。所以必须单独签。
    rbin = os.path.join(app_bundle, "Contents", "Resources", "bin")
    if os.path.isdir(rbin):
        try:
            for name in sorted(os.listdir(rbin)):
                p = os.path.join(rbin, name)
                if _mac_is_macho(p):
                    items.append(p)
        except OSError:
            pass

    # 深度优先：层级更深（内层）的先签，保证"由内到外"
    items = sorted(set(items), key=lambda x: (-x.count(os.sep), x))
    return items


def _mac_sign_once(target, identity="-", entitlements=None, sudo=False,
                   verbose=False, requirements=None):
    """执行一次 codesign。sudo=True 时走 osascript 弹窗授权。
    返回 (是否成功, 输出信息)。全程参数列表形式，无 shell 拼接。

    requirements: 传给 codesign -r 的字面量（以 = 开头）。仅用于主包，
    用来写入稳定的 designated requirement，保证官方应用内更新不被拒。

    sudo 路径的实现要点（这里刻意不用字符串拼接 + eval）：
      把完整命令写进临时 .sh 脚本，osascript 只执行
      `do shell script "/bin/bash <脚本路径>" with administrator privileges`。
      这样应用路径完全不进入 AppleScript 字符串，
      也就绕开了 AppleScript 与 POSIX 两层转义的坑——
      含空格、单引号、$ 等特殊字符的路径都能正确执行。
    """
    cmd = ["codesign", "--force", "--sign", identity]
    if requirements:
        cmd += ["--requirements", requirements]
    if entitlements:
        cmd += ["--entitlements", entitlements]
    if verbose:
        cmd.append("--verbose")
    cmd.append(target)

    # 路径含控制字符时无法安全写入单行脚本，直接拒绝（macOS 上极罕见）
    for c in cmd:
        if _has_control_chars(c):
            return False, f"路径含控制字符，已拒绝执行：{c!r}"

    if sudo:
        return _mac_sign_via_admin(cmd)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=900)
    except subprocess.TimeoutExpired:
        return False, "签名超时"
    except (FileNotFoundError, PermissionError, OSError) as e:
        # 命令不存在 / 无权限 / 其他系统错误：返回可读原因，不让脚本崩掉
        return False, f"无法执行 codesign：{e}"
    if r.returncode != 0:
        return False, _zh_error(r.stderr or r.stdout)
    return True, ""


def _mac_sign_via_admin(cmd):
    """通过系统密码框以管理员权限执行 codesign。
    做法：命令落盘成临时 shell 脚本，osascript 只执行脚本路径。
    路径不进入 AppleScript 字符串，因此不存在转义/注入风险。"""
    ok = _mac_run_admin(cmd)
    if ok:
        return True, ""
    return False, "管理员授权失败或用户取消了密码输入"


def _mac_cleanup(ent):
    if ent:
        try:
            os.remove(ent)
        except OSError:
            pass


def _mac_cleanup_stale_temp():
    """清理历史遗留的临时文件（上次运行被强杀/中断时的残留）。
    这些文件带 PID，放在系统临时目录里长期累积不干净。"""
    import glob
    import time as _t
    tmp = tempfile.gettempdir()
    cutoff = _t.time() - 3600          # 只清理 1 小时前的，避免误删并发运行的
    for pat in ("agy_zh_entitlements_*.plist", "agy_zh_ent_default_*.plist",
                "agy_zh_sign_*.sh", "agy_zh_admin_*.sh"):
        for p in glob.glob(os.path.join(tmp, pat)):
            try:
                if os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass


def _mac_resign(app_bundle, use_sudo=True, auto_yes=False):
    """执行重签。采用 Apple 推荐方式：内层组件裸签 -> 外层主包带 entitlements 签。
    返回 True 表示签名最终有效。

    为什么不用 `codesign --deep --entitlements ...` 一把梭：
      Apple 官方明确反对 --deep（"Considered Harmful"），因为它把同一份签名选项
      套用到每个嵌套代码项。Electron 的 Helper 进程与主程序权限需求不同
      （Helper 应继承沙盒而非声明 JIT 等主进程权限），混签会生成无效签名，
      表现为 codesign 校验通过但 App 启动即崩。
    """
    if not _codesign_available():
        log("未找到 codesign 命令（需安装 Xcode 命令行工具：xcode-select --install）", warn=True)
        return False

    # 清理历史残留（上次运行被中断时留下的）
    _mac_cleanup_stale_temp()

    # 1) 清扩展属性（quarantine / 资源分叉等，它们会独立导致"已损坏"）
    try:
        subprocess.run(["xattr", "-cr", app_bundle], capture_output=True, timeout=300)
    except Exception:
        pass

    # 2) 导出原 entitlements（保留 Electron 必需的 JIT 等权限）
    ent = _mac_export_entitlements(app_bundle)
    if ent:
        log("已导出原包权限清单（entitlements），重签时将保留", ok=True)
    else:
        ent = _write_default_entitlements()
        if ent:
            log("未能导出原包 entitlements，改用通用 Electron 权限重签", warn=True)
        else:
            log("无法准备 entitlements 文件，将裸签（可能影响启动）", warn=True)

    # 从这里开始，无论成功失败甚至被 Ctrl+C 中断，都必须清理临时文件
    try:
        return _mac_resign_inner(app_bundle, ent, use_sudo)
    finally:
        _mac_cleanup(ent)


def _mac_resign_inner(app_bundle, ent, use_sudo):
    """实际签名流程（由 _mac_resign 包装，确保临时文件一定被清理）"""
    # 3) 先签所有嵌套代码——不带 entitlements（Apple 明确要求）
    nested = _mac_nested_code_items(app_bundle)
    if nested:
        log(f"正在签名 {len(nested)} 个嵌套组件（不带权限清单）...")
    failed_nested = []
    for item in nested:
        ok, err = _mac_sign_once(item, "-", None, sudo=False)
        if not ok:
            ok2, err2 = _mac_sign_once(item, "-", None, sudo=use_sudo and IS_MAC)
            if not ok2:
                failed_nested.append((os.path.basename(item), err2 or err))
    if failed_nested:
        log(f"{len(failed_nested)} 个嵌套组件签名失败："
            + ", ".join(n for n, _ in failed_nested[:3]), warn=True)
    elif nested:
        log("嵌套组件签名完成", ok=True)

    # 4) 最后签主包（带 entitlements + 稳定签名要求）
    #    -r 写入「只锚定签名标识」的 designated requirement，
    #    否则 ad-hoc 默认生成 cdhash 锚定的身份，官方应用内更新必然被拒。
    dr = _mac_update_friendly_requirement(app_bundle)
    log("正在签名主应用包（带权限清单）...")

    # 4a) 先试普通权限。绝大多数情况下 /Applications 已有写权限。
    ok, err = _mac_sign_once(app_bundle, "-", ent, sudo=False, requirements=dr)

    # 4b) 失败 → 先判断是不是权限问题，**保持 DR** 走管理员重试。
    #     这里不能先回退：一旦把 dr 置空，sudo 重试就不带稳定身份了，
    #     结果是「签名成功但更新能力被静默丢掉」。
    if not ok and use_sudo and IS_MAC:
        log("需要管理员权限，正在弹出系统密码框...", warn=True)
        ok, err = _mac_sign_once(app_bundle, "-", ent, sudo=True, requirements=dr)

    # 4c) 带 DR 仍然失败，才判定为「系统不接受 --requirements」，回退普通重签。
    if not ok and dr:
        log(f"稳定签名要求写入失败，回退普通重签（应用内更新将不可用）：{err}", warn=True)
        dr = None
        ok, err = _mac_sign_once(app_bundle, "-", ent, sudo=use_sudo and IS_MAC)

    if not ok:
        log(f"主包签名失败：{err}", warn=True)
        return False

    # 4d) 校验（--deep 在校验场景下是官方认可的用法）
    valid, msg = _mac_verify_signature(app_bundle)
    if not valid and use_sudo and IS_MAC:
        ok2, _ = _mac_sign_once(app_bundle, "-", ent, sudo=True, requirements=dr)
        if ok2:
            valid, msg = _mac_verify_signature(app_bundle)
        if not valid and dr:
            # 带稳定身份仍校验不过：以「能打开」为最高优先级，退回普通重签
            log("带稳定签名要求仍校验失败，回退普通重签", warn=True)
            ok3, _ = _mac_sign_once(app_bundle, "-", ent, sudo=True)
            if ok3:
                dr = None
                valid, msg = _mac_verify_signature(app_bundle)

    # 4e) 回读签名身份（放在最终签名之后，避免报告过期状态）
    dr_text = _mac_read_designated_requirement(app_bundle)
    dr_line = _mac_dr_line(dr_text)
    if _mac_dr_is_stable(dr_text):
        log("签名身份已固定为 bundle id（官方应用内自动更新可用）", ok=True)
        if dr_line:
            log(f"  当前签名身份：{dr_line[:160]}")
    else:
        log("签名身份仍是 ad-hoc 单版本锚定（cdhash）——"
            "官方应用内自动更新会被拒绝，这是可预期的降级", warn=True)
        if dr_line:
            log(f"  当前签名身份：{dr_line[:160]}", warn=True)

    # 临时文件清理由外层 _mac_resign 的 finally 统一负责
    if valid:
        log("代码签名重签完成并校验通过", ok=True)
        return True
    log(f"重签后校验未通过：{msg}", warn=True)
    return False


def _shquote(s):
    """单引号转义，供写入 shell 脚本使用（POSIX 规则）。
    注意：仅在"写入脚本文件后由 bash 直接解析"的场景下有效，
    不可用于 eval（eval 会二次解析导致转义失效）。"""
    return "'" + str(s).replace("'", "'\\''") + "'"


def _has_control_chars(s):
    """路径是否含控制字符（换行/NUL/制表符等）。
    这类字符无法安全地写入单行 shell 脚本，遇到时直接拒绝而非冒险执行。"""
    return any(ord(c) < 32 or ord(c) == 127 for c in str(s))


# macOS 系统命令的报错是英文，这里做常见错误的中文化。
# 未收录的原文保留（便于用户搜索或反馈），前面加「系统提示：」以示区分。
_CODESIGN_ERRORS = [
    ("Permission denied", "权限不足，请重试并输入 Mac 密码"),
    ("Operation not permitted", "权限不足（系统禁止该操作），请确认已允许修改"),
    ("No such file or directory", "文件或目录不存在"),
    ("code object is not signed at all", "目标未被签名（这是正常状态，重签即可）"),
    ("invalid signature", "签名无效"),
    ("signature is invalid", "签名无效"),
    ("bundle format unrecognized, invalid, or unsuitable",
     "应用包格式无法识别（可能不是 Antigravity.app）"),
    ("resource fork, Finder information, or similar detritus not allowed",
     "存在资源分叉或 Finder 附加信息，请先执行：xattr -cr <应用路径>"),
    ("Command line tool invalid", "签名参数无效"),
    ("invalid or unsupported format for signature", "签名格式不受支持"),
    ("The signature was invalidated", "签名已失效"),
    ("Unable to open", "无法打开目标文件"),
    ("No such directory", "目录不存在"),
]


def _zh_error(raw, limit=300):
    """把系统英文报错转为可读中文；未收录则保留原文并标注来源。"""
    s = (raw or "").strip()
    if not s:
        return ""
    low = s.lower()
    for needle, zh in _CODESIGN_ERRORS:
        if needle.lower() in low:
            extra = ""
            # 保留关键英文关键词，方便用户自行搜索
            if needle == "resource fork, Finder information, or similar detritus not allowed":
                extra = ""
            return f"{zh}（系统原文：{s[:limit]}）" if len(s) < 40 else f"{zh}（{s[:limit]}）"
    return f"系统提示：{s[:limit]}"


_DEFAULT_ENTITLEMENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
  <key>com.apple.security.cs.allow-dyld-environment-variables</key><true/>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
  <key>com.apple.security.inherit</key><true/>
</dict>
</plist>
"""


def _write_default_entitlements():
    """兜底 entitlements：Electron 运行时必需的 JIT 等权限"""
    p = os.path.join(tempfile.gettempdir(), f"agy_zh_ent_default_{os.getpid()}.plist")
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write(_DEFAULT_ENTITLEMENTS)
        return p
    except OSError:
        return None


def mac_post_deploy(resources_dir, auto_yes=False):
    """部署完成后调用：清除扩展属性 + 重签 + 校验。
    Windows 下此函数不做任何事（直接返回）。"""
    if not IS_MAC:
        return True
    bundle = find_app_bundle(resources_dir)
    if not bundle:
        log("未能定位 .app 包，无法验证签名。", warn=True)
        return False
    log(f"macOS 签名处理：{bundle}", ok=True)
    ok, msg = _mac_verify_signature(bundle)
    if ok:
        log(f"当前签名状态：{msg}", ok=True)
    else:
        log(f"签名已因改动 app.asar 而失效（预期内）：{msg}", warn=True)
    return _mac_resign(bundle, use_sudo=True, auto_yes=auto_yes)


def _mac_run_admin(argv, timeout=900):
    """以管理员权限执行一个命令（参数列表）。
    做法：命令落盘成临时 shell 脚本，osascript 只执行脚本路径——
    应用路径不进入 AppleScript 字符串，绕开两层转义。
    返回 True 表示执行成功。"""
    if _has_control_chars(" ".join(str(a) for a in argv)):
        return False
    body = "#!/bin/bash\n" + " ".join(_shquote(x) for x in argv) + "\n"
    sh_path = os.path.join(tempfile.gettempdir(),
                           f"agy_zh_admin_{os.getpid()}_{int(time.time() * 1000) % 100000}.sh")
    try:
        with open(sh_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        os.chmod(sh_path, 0o755)
    except OSError:
        return False
    try:
        osa = ('do shell script "/bin/bash \'%s\'" with administrator privileges'
               % sh_path)
        r = subprocess.run(["osascript", "-e", osa], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        try:
            os.remove(sh_path)
        except OSError:
            pass


def _mac_replace_with_admin(src, dst):
    """用管理员权限把 src 覆盖到 dst（同一卷内仍保持原子替换语义）。"""
    if not IS_MAC:
        return False
    if not os.path.isfile(src):
        return False
    return _mac_run_admin(["mv", "-f", src, dst])


def mac_status_extra(resources_dir):
    """macOS 状态检查追加项：签名健康度 + 更新能力"""
    if not IS_MAC:
        return
    # 没装 codesign 时后面所有检查都会失败，先给一条准确的提示，
    # 避免用户把「工具缺失」误读成「汉化坏了」。
    if not _codesign_available():
        log("代码签名：无法检查（未安装 codesign，请执行 xcode-select --install）", warn=True)
        return
    bundle = find_app_bundle(resources_dir)
    if not bundle:
        return
    ok, msg = _mac_verify_signature(bundle)
    if ok:
        log("代码签名：有效", ok=True)
    else:
        log(f"代码签名：已失效（{msg}）", warn=True)
        log("  修复：选 1 重新汉化，或运行同目录下的「修复签名.command」。", warn=True)
    # 签名身份决定「官方应用内更新」能不能用，单独报一行
    dr_text = _mac_read_designated_requirement(bundle)
    if not dr_text:
        log("更新能力：无法读取签名身份（建议重新汉化一次）", warn=True)
    elif _mac_dr_is_stable(dr_text):
        log("更新能力：官方应用内自动更新可用（签名身份已固定）", ok=True)
    else:
        log("更新能力：官方应用内自动更新不可用（签名身份为单版本哈希）", warn=True)
        log("  原因：ad-hoc 签名默认把身份锚定在当前二进制哈希上，"
            "官方新版哈希不同 → Squirrel 拒绝安装。", warn=True)
        log("  处理：重新运行一次汉化（v1.16+ 会写入稳定身份并补签更新安装器）；"
            "若仍不行，请从官网下载新版覆盖安装后再汉化。", warn=True)


_FIX_SH = r"""#!/bin/bash
# ============================================================
# Antigravity 一键汉化 · macOS 签名修复脚本
# ------------------------------------------------------------
# 什么时候需要用它：
#   1) 汉化完成后双击 Antigravity 提示「应用已损坏，无法打开」，
#      说明 app.asar 被改动后代码签名失效了。运行本脚本重新签名即可。
#   2) 点「重启以更新」后应用退出、却既不安装也不重启（安装器 ShipIt 没跟着重签），
#      运行本脚本会把它一并补签。
#
# 用法：双击本文件 → 输入 Mac 密码 → 等待完成
# ============================================================

APP="__APP_BUNDLE__"

if [ ! -d "$APP" ]; then
  echo "[错误] 找不到应用包：$APP"
  echo "请确认 Antigravity 已安装在 /Applications 下。"
  read -r -p "按回车键关闭..." _
  exit 1
fi

echo ""
echo "=============================================================="
echo "  Antigravity 签名修复"
echo "  应用路径：$APP"
echo "=============================================================="
echo ""

# ---- 1. 请关闭 Antigravity ----
if pgrep -f "$APP/Contents/MacOS" >/dev/null 2>&1; then
  echo "[!] 检测到 Antigravity 正在运行，将先关闭它。"
  osascript -e 'quit app "Antigravity"' >/dev/null 2>&1
  sleep 2
  pkill -f "$APP/Contents/MacOS" 2>/dev/null
  sleep 1
fi

# ---- 2. 清除扩展属性（quarantine 会独立导致"已损坏"）----
echo "[1/4] 清除扩展属性..."
xattr -cr "$APP" 2>/dev/null

# ---- 3. 导出原包 entitlements（Electron 运行时必需）----
echo "[2/4] 导出原包权限清单..."
ENT="$(mktemp -t agy_ent).plist"
if codesign -d --entitlements - --xml "$APP" 2>&1 | tr -d '\000' | sed -n '/<?xml/,/<\/plist>/p' > "$ENT" \
   && [ -s "$ENT" ] && plutil -lint "$ENT" >/dev/null 2>&1; then
  echo "      已保留原包权限清单"
else
  cat > "$ENT" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>com.apple.security.cs.allow-jit</key><true/>
  <key>com.apple.security.cs.allow-unsigned-executable-memory</key><true/>
  <key>com.apple.security.cs.allow-dyld-environment-variables</key><true/>
  <key>com.apple.security.cs.disable-library-validation</key><true/>
  <key>com.apple.security.inherit</key><true/>
</dict>
</plist>
PLIST
  echo "      原包无可用清单，改用通用 Electron 权限"
fi

# ---- 4. 分层签名：先签嵌套组件（不带 entitlements），最后签主包（带）----
# Apple 要求：framework 等嵌套代码逐个签名且不得携带 entitlements
echo "[3/4] 重新签名（如提示权限不足，请输入 Mac 密码）..."
FAIL=0

# codesign 只把 Frameworks / PlugIns / XPCServices / Helpers 这些固定位置当「嵌套代码」
# 递归处理；Resources（和 Libraries）里的可执行文件只被记一条文件哈希，不会被重签。
# Squirrel.framework/Versions/A/Resources/ShipIt 正是这种情况：它保持官方签名，
# 却要加载被我们改成 ad-hoc 的 Mantle/ReactiveObjC，库校验会以「Team ID 不同」
# 拒绝加载 —— 表现为点「重启以更新」后主程序退出、ShipIt 起不来，既不安装也不重启。
# 所以先补签这些散落的 Mach-O，再签 framework 本体；顺序不能反，
# 否则先签本体时记录的哈希会立刻过期，--verify 直接报错。
sign_framework() {
  local v="$1" sub bin
  for sub in Resources Libraries; do
    [ -d "$v/$sub" ] || continue
    while IFS= read -r -d '' bin; do
      case "$(file -b "$bin" 2>/dev/null)" in
        *Mach-O*) codesign --force --sign - "$bin" 2>/dev/null || FAIL=$((FAIL+1)) ;;
      esac
    done < <(find -H "$v/$sub" -type f \( -perm -111 -o -name '*.dylib' -o -name '*.so' \) -print0 2>/dev/null)
  done
  codesign --force --sign - "$v" 2>/dev/null || FAIL=$((FAIL+1))
}

if [ -d "$APP/Contents/Frameworks" ]; then
  for item in "$APP/Contents/Frameworks"/*.framework; do
    [ -e "$item" ] || continue
    if [ -d "$item/Versions" ]; then
      for v in "$item/Versions"/*; do
        [ -e "$v" ] || continue
        [ "$(basename "$v")" = "Current" ] && continue
        sign_framework "$v"
      done
    else
      sign_framework "$item"
    fi
  done
  for item in "$APP/Contents/Frameworks"/*.app "$APP/Contents/Frameworks"/*.dylib; do
    [ -e "$item" ] || continue
    codesign --force --sign - "$item" 2>/dev/null || FAIL=$((FAIL+1))
  done
fi

# Contents/Resources/bin 下的可执行文件（language_server 就在这里）。
# 和上面 framework 的 Resources 是同一个坑：codesign 不把它当嵌套代码，
# 主包重签只更新它的资源哈希、**不会重签它本身**。汉化会等字节替换它里面的
# 两段提示词，如果它自身签名失效，--deep 校验会一直失败，修复永远不成功。
# 所以这里一并补签，覆盖范围与 localize.py 的 _mac_nested_code_items 保持一致。
if [ -d "$APP/Contents/Resources/bin" ]; then
  while IFS= read -r -d '' bin; do
    case "$(file -b "$bin" 2>/dev/null)" in
      *Mach-O*) codesign --force --sign - "$bin" 2>/dev/null || FAIL=$((FAIL+1)) ;;
    esac
  done < <(find -H "$APP/Contents/Resources/bin" -type f -perm -111 -print0 2>/dev/null)
fi

# 主包：优先写入「只锚定 bundle id」的签名身份，让官方应用内更新不被拒绝；
# 写入失败则回退普通重签（App 能打开优先于能更新）
BID="$(plutil -extract CFBundleIdentifier raw -o - "$APP/Contents/Info.plist" 2>/dev/null)"
SIGN_OK=0
if [ -n "$BID" ]; then
  if codesign --force --sign - --requirements "=designated => identifier \"$BID\"" \
       --entitlements "$ENT" "$APP" 2>/dev/null; then
    SIGN_OK=1
  fi
fi
if [ "$SIGN_OK" -eq 0 ]; then
  codesign --force --sign - --entitlements "$ENT" "$APP" || FAIL=$((FAIL+1))
fi

# ---- 5. 校验 ----
# 注意：$ENT 必须留到校验之后。带稳定身份签完若校验不过，
# 还要用它回退普通重签；提前删掉会让回退变成裸签。
echo "[4/4] 校验签名..."
VERIFY_OK=0
if codesign --verify --deep --strict "$APP" 2>/dev/null; then
  VERIFY_OK=1
elif [ "$SIGN_OK" -eq 1 ]; then
  echo "  [!] 带稳定身份校验未通过，回退普通重签..."
  if codesign --force --sign - --entitlements "$ENT" "$APP" 2>/dev/null \
     && codesign --verify --deep --strict "$APP" 2>/dev/null; then
    VERIFY_OK=1
  fi
fi
rm -f "$ENT"

if [ "$VERIFY_OK" -eq 1 ]; then
  DR="$(codesign -d -r- "$APP" 2>&1 | tr -d '\000')"
  echo ""
  echo "=============================================================="
  echo "  修复成功！现在可以正常打开 Antigravity 了。"
  case "$DR" in
    *cdhash*)
      echo "  注意：签名身份为单版本哈希，官方「应用内自动更新」会被拒绝。"
      echo "        更新请从官网下载新版覆盖安装，再重新汉化。"
      ;;
    *)
      echo "  签名身份已固定，官方「应用内自动更新」可用。"
      echo "        （更新后界面会变回英文，重新汉化即可）"
      ;;
  esac
  echo "=============================================================="
  echo ""
  open "$APP" 2>/dev/null
  read -r -p "按回车键关闭窗口..." _
  exit 0
else
  echo ""
  echo "  [!] 签名校验仍未通过。"
  echo "      请先重新运行一次「一键汉化」——它会重新导出原包权限清单再签，"
  echo "      比手动裸签安全（裸签会丢 entitlements，App 可能启动即崩）。"
  echo "      若仍失败，可打开「终端」手动执行排查："
  echo "      sudo xattr -cr \"$APP\""
  echo "      codesign -d --entitlements - --xml \"$APP\"   # 确认权限清单是否还在"
  echo ""
  read -r -p "按回车键关闭窗口..." _
  exit 1
fi
"""


def _mac_write_fix_script(resources_dir):
    """生成「修复签名.command」到脚本所在目录，返回路径（失败返回 None）。
    用占位符替换而非 str.format，避免 shell 脚本里的 { } 引发 KeyError。"""
    bundle = find_app_bundle(resources_dir)
    if not bundle:
        return None
    if _has_control_chars(bundle):
        log(f"应用路径含控制字符，无法生成修复脚本：{bundle!r}", warn=True)
        return None
    path = os.path.join(SCRIPT_DIR, "修复签名.command")
    try:
        # 防注入：应用路径里的引号在 bash 双引号中需转义
        safe = bundle.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(_FIX_SH.replace("__APP_BUNDLE__", safe))
        os.chmod(path, 0o755)
        return path
    except OSError as e:
        log(f"生成修复脚本失败：{e}", warn=True)
        return None


# ----------------------------------------------------------------------------
# 注入逻辑（全部幂等：先剥离旧注入/还原锚点，再重新注入）
# ----------------------------------------------------------------------------
def strip_block(content, start_marker, end_marker):
    """移除标记之间的注入块（含标记行）"""
    if start_marker not in content:
        return content
    s = content.index(start_marker)
    e = content.find(end_marker, s)
    if e == -1:  # 有头无尾（异常态）：删到文件尾
        return content[:s]
    e += len(end_marker)
    # 吃掉尾部换行
    while e < len(content) and content[e] in "\r\n":
        e += 1
    return content[:s] + content[e:]


def revert_replaces(content, pairs):
    """把锚点替换还原为官方原文（幂等重入的关键）"""
    for hooked, original in pairs:
        if hooked in content:
            content = content.replace(hooked, original)
    return content


def apply_anchor_replace(content, find, replace, label, report, alt=None):
    """锚点替换：原文在→替换；替换结果已在→跳过；都不在→记录未命中

    alt：跨版本兼容备选锚点，形如 [{"find": ..., "replace": ...}, ...]。
    官方在新版里改了文案（例如 2.34.0 把 HUD 的 Resume 改成 Allow again）时，
    旧锚点必然找不到；直接报「未命中」会让用户看到一条其实已经处理好的告警。
    这里按「主锚点 → 备选锚点 → 译文是否已在位」的顺序判定，任一命中都不算失败。
    """
    if find in content:
        report.append(("替换", label, True))
        return content.replace(find, replace)
    for a in (alt or []):
        af, ar = a.get("find"), a.get("replace")
        if af and ar and af in content:
            report.append(("替换", f"{label}（旧版文案）", True))
            return content.replace(af, ar)
    probe = replace if len(replace) < 200 else replace[:200]
    if probe in content:
        report.append(("已生效", label, True))
        return content
    for a in (alt or []):
        ar = a.get("replace") or ""
        ap = ar if len(ar) < 200 else ar[:200]
        if ap and ap in content:
            report.append(("已生效", label, True))
            return content
    report.append(("未命中", label, False))
    return content


def inject_engine(content, engine_code, data_json):
    """把引擎追加到 preload 类文件末尾"""
    content = strip_block(content, ENGINE_START, ENGINE_END)
    block = (f"\n{ENGINE_START}\n"
             f"// 由 localize.py 于部署时生成，词典已内联。恢复英文请运行 restore。\n"
             f"{engine_code}\n"
             f"{ENGINE_END}\n")
    return content.rstrip("\n") + "\n" + block


def build_menu_block(data):
    menu_map = data.get("menuMap", {})
    return (f"\n{MENU_START}\n"
            f"const __AGY_ZH_MENU_MAP__ = {json.dumps(menu_map, ensure_ascii=False)};\n"
            f"function __AGY_ZH_MENU_TRANSLATE__(mi) {{\n"
            f"    if (mi && mi.label && __AGY_ZH_MENU_MAP__[mi.label]) {{\n"
            f"        if (mi.__agyZhOrigLabel === undefined) mi.__agyZhOrigLabel = mi.label;\n"
            f"        mi.label = __AGY_ZH_MENU_MAP__[mi.label];\n"
            f"    }}\n"
            f"    if (mi && mi.submenu) {{\n"
            f"        if (mi.submenu.items) mi.submenu.items.forEach(__AGY_ZH_MENU_TRANSLATE__);\n"
            f"        else if (Array.isArray(mi.submenu)) mi.submenu.forEach(__AGY_ZH_MENU_TRANSLATE__);\n"
            f"    }}\n"
            f"}}\n"
            f"{MENU_END}\n")


def build_tray_block():
    return (f"\n{TRAY_START}\n"
            f"function __AGY_ZH_TRAY_ACTIONS__(actions) {{\n"
            f"    const M = {{ 'No agents running': '没有智能体在运行', 'Quit': '退出' }};\n"
            f"    return actions.map(a => {{\n"
            f"        if (a && a.label) {{\n"
            f"            if (M[a.label]) a.label = M[a.label];\n"
            f"            else if (/^Open /.test(a.label)) a.label = '打开 Antigravity';\n"
            f"        }}\n"
            f"        return a;\n"
            f"    }});\n"
            f"}}\n"
            f"{TRAY_END}\n")


# ----------------------------------------------------------------------------
# 原生右键菜单（Electron Menu）
# ----------------------------------------------------------------------------
# 背景：Antigravity 2.31.x 的右键菜单走 `window.electronNative.showContextMenu(items)`
# → 主进程 `Menu.buildFromTemplate` → OS 原生弹窗。它不产生任何 DOM 节点，
# DOM 引擎（preload 里的 MutationObserver）根本看不到，所以整块菜单保持英文。
# 2.31.2 实测：右键会话行后 DOM 中 .agy-overlay 数量为 0，而屏幕上确实弹出菜单，
# 且菜单项无图标、快捷键右对齐 —— 与 renderer 侧 `xYa()` 把项目压成
# {id,label,type,checked,disabled,accelerator}（**丢掉 icon**）后再 IPC 完全吻合。
#
# 修法：在 preload 暴露 `electronNative` 之前包一层，只翻译 label，
# id / disabled / 点击回调 / 快捷键一律原样透传（主进程正是用 id 回传选中的项）。
CTX_ORIG_EXPOSE = "electron_1.contextBridge.exposeInMainWorld('electronNative', electronNativeAPI);"
CTX_HOOKED_EXPOSE = ("electron_1.contextBridge.exposeInMainWorld('electronNative', "
                     "(typeof __AGY_ZH_WRAP_NATIVE__ === 'function' "
                     "? __AGY_ZH_WRAP_NATIVE__(electronNativeAPI) : electronNativeAPI));")
# 2.33.0 起 preload 多了 isRemoteWindow 分支：它手工把 electronNativeAPI 的字段拷成
# remoteNative 再暴露，showContextMenu 拿的是**未包装**的原函数。不单独挂钩的话，
# SSH 远程窗口里的右键菜单永远保持英文（本地窗口正常）。
CTX_REMOTE_ORIG = "electron_1.contextBridge.exposeInMainWorld('electronNative', remoteNative);"
CTX_REMOTE_HOOKED = ("electron_1.contextBridge.exposeInMainWorld('electronNative', "
                     "(typeof __AGY_ZH_WRAP_NATIVE__ === 'function' "
                     "? __AGY_ZH_WRAP_NATIVE__(remoteNative) : remoteNative));")


def build_ctxmenu_block():
    # 注意：这里必须用 function 声明。注入块在文件末尾，而 expose 调用在文件前面，
    # 只有声明才会被提升；写成 const/var 会在 expose 时拿到 undefined。
    return f"""
{CTX_START}
// 把菜单项的 label 过一遍词典；失败一律返回原值，绝不让汉化弄坏右键菜单。
function __AGY_ZH_CTX_LABEL__(label) {{
    try {{
        if (typeof window !== 'undefined' && typeof window.__AGY_ZH_MENU_LABEL__ === 'function') {{
            var out = window.__AGY_ZH_MENU_LABEL__(label);
            return typeof out === 'string' ? out : label;
        }}
    }} catch (e) {{ /* 翻译失败保留英文 */ }}
    return label;
}}
// 深拷贝一层：只换 label，其余字段（含函数、React 元素、子菜单）原样保留。
// 不原地改的原因：同一份 items 数组还可能被网页版菜单复用，改原对象会污染调用方。
function __AGY_ZH_CTX_ITEMS__(items) {{
    if (!Array.isArray(items)) return items;
    var out = [];
    for (var i = 0; i < items.length; i++) {{
        var it = items[i];
        if (!it || typeof it !== 'object') {{ out.push(it); continue; }}
        var copy = {{}};
        for (var k in it) {{
            if (Object.prototype.hasOwnProperty.call(it, k)) copy[k] = it[k];
        }}
        if (typeof it.label === 'string' && it.label) copy.label = __AGY_ZH_CTX_LABEL__(it.label);
        if (Array.isArray(it.items)) copy.items = __AGY_ZH_CTX_ITEMS__(it.items);
        if (Array.isArray(it.submenu)) copy.submenu = __AGY_ZH_CTX_ITEMS__(it.submenu);
        out.push(copy);
    }}
    return out;
}}
function __AGY_ZH_WRAP_NATIVE__(api) {{
    try {{
        if (!api || typeof api !== 'object' || typeof api.showContextMenu !== 'function') return api;
        var wrapped = {{}};
        for (var k in api) {{
            if (Object.prototype.hasOwnProperty.call(api, k)) wrapped[k] = api[k];
        }}
        wrapped.showContextMenu = function (items) {{
            var payload = items;
            try {{ payload = __AGY_ZH_CTX_ITEMS__(items); }} catch (e) {{ payload = items; }}
            return api.showContextMenu(payload);
        }};
        return wrapped;
    }} catch (e) {{
        return api;
    }}
}}
{CTX_END}
"""


def patch_ctx_menu(path, report):
    """给 preload 挂上原生右键菜单翻译钩子（幂等）"""
    c = Path(path).read_text(encoding='utf-8')
    c = strip_block(c, CTX_START, CTX_END)
    if CTX_HOOKED_EXPOSE in c:
        report.append(("已生效", "preload.js 原生右键菜单挂钩", True))
    elif CTX_ORIG_EXPOSE in c:
        c = c.replace(CTX_ORIG_EXPOSE, CTX_HOOKED_EXPOSE)
        report.append(("替换", "preload.js 原生右键菜单挂钩（electronNative 暴露点）", True))
    else:
        report.append(("未命中", "preload.js 原生右键菜单挂钩（官方结构变动，右键菜单可能保持英文）", False))
    # 远程窗口分支（2.33.0+）：单独包一层，否则 SSH 窗口的右键菜单保持英文
    if CTX_REMOTE_HOOKED in c:
        report.append(("已生效", "preload.js 远程窗口右键菜单挂钩", True))
    elif CTX_REMOTE_ORIG in c:
        c = c.replace(CTX_REMOTE_ORIG, CTX_REMOTE_HOOKED)
        report.append(("替换", "preload.js 远程窗口右键菜单挂钩（remoteNative 暴露点）", True))
    else:
        # 2.31.x 及更早没有 isRemoteWindow 分支，属正常
        report.append(("跳过", "preload.js 远程窗口右键菜单挂钩（当前版本无远程窗口）", True))
    c = c.rstrip("\n") + "\n" + build_ctxmenu_block()
    Path(path).write_bytes(c.encode('utf-8'))



# 菜单挂钩点（hooked → original 成对，用于幂等还原）
def menu_hook_pairs():
    set_hooked = ("{ if (typeof __AGY_ZH_MENU_TRANSLATE__ === 'function') "
                  "{ try { menu.items.forEach(__AGY_ZH_MENU_TRANSLATE__); } catch (e) {} } "
                  "electron_1.Menu.setApplicationMenu(menu); }")
    set_orig = "electron_1.Menu.setApplicationMenu(menu);"
    find_hooked = ("const submenuItem = appMenu.items.find((item) => item.label === submenuLabel || "
                   "(typeof __AGY_ZH_MENU_MAP__ !== 'undefined' && item.label === __AGY_ZH_MENU_MAP__[submenuLabel]));")
    find_orig = "const submenuItem = appMenu.items.find((item) => item.label === submenuLabel);"
    tray_hooked = "electron_1.Menu.buildFromTemplate(__AGY_ZH_TRAY_ACTIONS__(actions));"
    tray_orig = "electron_1.Menu.buildFromTemplate(actions);"
    # 更新菜单项的点击处理用 menuItem.label 查动作表（updateActions 的键是英文枚举）。
    # 标签被翻成中文后查不到 → 点击静默无效。加一条回退到原始英文标签。
    upd_click_orig = "const action = updater_1.updateActions[menuItem.label];"
    upd_click_hooked = ("const action = updater_1.updateActions[menuItem.label] || "
                        "updater_1.updateActions[menuItem.__agyZhOrigLabel];")
    return [(set_hooked, set_orig), (find_hooked, find_orig), (tray_hooked, tray_orig),
            (upd_click_hooked, upd_click_orig)]


def patch_all(extract_dir, engine_code, data, report, original_sha=None):
    """对解包目录执行全部注入，返回被修改文件列表"""
    modified = []

    def rd(p):
        return Path(p).read_text(encoding='utf-8')

    def wr(p, s):
        Path(p).write_bytes(s.encode('utf-8'))
        # 同一个文件可能被注入多次（menu.js 挂钩 + 子菜单 + 更新菜单；tray.js 挂钩 + 注入），
        # 这里去重：对外报的应该是「被改动的文件数」，不是「写盘次数」。
        if p not in modified:
            modified.append(p)

    data_json = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    # engine.js 中的占位符替换为真实词典
    engine_final = engine_code.replace("/*__AGY_ZH_DATA__*/ {}",
                                       "__AGY_ZH_DATA__JSON__").replace(
                                           "__AGY_ZH_DATA__JSON__", data_json)

    # ---- 1. dist/preload.js：DOM 翻译引擎 + 原生右键菜单 ----
    p = os.path.join(extract_dir, "dist", "preload.js")
    if os.path.isfile(p):
        stamp = ""
        if original_sha is not None:
            if not re.fullmatch("[0-9a-f]{64}", original_sha):
                raise ValueError("原版主包校验值无效")
            stamp = "// AGY_ZH_ORIGINAL_SHA256=" + original_sha + "\n"
        wr(p, inject_engine(rd(p), stamp + engine_final, data_json))
        report.append(("注入", "dist/preload.js 界面翻译引擎", True))
        # 引擎块之后追加右键菜单钩子；两者在同一文件，钩子里的函数声明会被提升，
        # 所以 exposeInMainWorld 那行在文件更前面也能取到。
        patch_ctx_menu(p, report)
        if p not in modified:
            modified.append(p)

    # ---- 2. dist/ideInstall/wizardPreload.js：安装向导 ----
    p = os.path.join(extract_dir, "dist", "ideInstall", "wizardPreload.js")
    if os.path.isfile(p):
        wr(p, inject_engine(rd(p), engine_final, data_json))
        report.append(("注入", "dist/ideInstall/wizardPreload.js 向导翻译", True))

    # ---- 3. dist/menu.js：原生菜单 ----
    p = os.path.join(extract_dir, "dist", "menu.js")
    if os.path.isfile(p):
        c = rd(p)
        c = strip_block(c, MENU_START, MENU_END)
        c = revert_replaces(c, menu_hook_pairs())
        # 先挂钩点，再追加定义（函数声明提升，使用点在前也安全）
        set_hooked, set_orig = menu_hook_pairs()[0]
        if set_orig in c:
            c = c.replace(set_orig, set_hooked)
            report.append(("替换", "menu.js 菜单注册挂钩（setApplicationMenu）", True))
        elif set_hooked in c:
            report.append(("已生效", "menu.js 菜单注册挂钩", True))
        else:
            report.append(("未命中", "menu.js 菜单注册挂钩（官方结构变动，菜单可能保持英文）", False))
        find_hooked, find_orig = menu_hook_pairs()[1]
        if find_orig in c:
            c = c.replace(find_orig, find_hooked)
            report.append(("替换", "menu.js 子菜单双语查找兼容", True))
        elif find_hooked in c:
            report.append(("已生效", "menu.js 子菜单双语查找兼容", True))
        else:
            report.append(("未命中", "menu.js 子菜单双语查找兼容", False))
        # 更新菜单项点击：翻译后 label 变中文，updateActions 查不到 → 回退原始 label
        upd_hooked, upd_orig = menu_hook_pairs()[3]
        if upd_orig in c:
            c = c.replace(upd_orig, upd_hooked)
            report.append(("替换", "menu.js 更新菜单点击兼容翻译", True))
        elif upd_hooked in c:
            report.append(("已生效", "menu.js 更新菜单点击兼容", True))
        else:
            report.append(("未命中", "menu.js 更新菜单点击兼容（官方结构变动，菜单项可能失效）", False))
        c = c.rstrip("\n") + "\n" + build_menu_block(data)
        wr(p, c)
        report.append(("注入", "dist/menu.js 菜单翻译映射", True))

    # ---- 4. dist/tray.js：托盘 ----
    p = os.path.join(extract_dir, "dist", "tray.js")
    if os.path.isfile(p):
        c = rd(p)
        c = strip_block(c, TRAY_START, TRAY_END)
        tray_hooked, tray_orig = menu_hook_pairs()[2]
        if tray_orig in c:
            c = c.replace(tray_orig, tray_hooked)
            report.append(("替换", "tray.js 托盘菜单挂钩", True))
        elif tray_hooked in c:
            report.append(("已生效", "tray.js 托盘菜单挂钩", True))
        else:
            report.append(("未命中", "tray.js 托盘菜单挂钩", False))
        c = c.rstrip("\n") + "\n" + build_tray_block()
        wr(p, c)
        report.append(("注入", "dist/tray.js 托盘翻译", True))

    # ---- 5. 静态锚点替换（对话框/向导文案，来自 zh_data.json，均位于 dist/ 下） ----
    version = _parse_ver(get_asar_version(extract_dir))
    for rel, patches in data.get("staticPatches", {}).items():
        rel_norm = rel.replace("/", os.sep)
        if not rel_norm.startswith("dist" + os.sep):
            rel_norm = os.path.join("dist", rel_norm)
        p = os.path.join(extract_dir, rel_norm)
        if not os.path.isfile(p):
            report.append(("跳过", f"{rel}（当前版本无此文件）", True))
            continue
        c = rd(p)
        changed = False
        for patch in patches:
            since = _parse_ver(patch.get("since", ""))
            if (version and since and _ver_cmp(version, since) < 0
                    and patch["find"] not in c and patch["replace"] not in c):
                report.append(("跳过", f"{rel}（旧版无需该项）", True))
                continue
            removed = patch.get("removedWhen")
            if removed and removed in c and patch["find"] not in c:
                report.append(("跳过", f"{rel}（新版改用自动升级）", True))
                continue
            new = apply_anchor_replace(c, patch["find"], patch["replace"],
                                       f"{rel}: {patch['find'][:30]}", report,
                                       patch.get("alt"))
            changed = changed or new != c
            c = new
        if changed:
            wr(p, c)

    # ---- 6. dist/updater.js：更新菜单项译文兼容 ----
    # updateMenuState() 里 `item.label = step` 会把译文覆盖回英文；
    # 同时该 label 又被 updateActions 当键用。这里保留英文原值到 __agyZhOrigLabel，
    # 显示层用译文，查表仍用英文原值。
    p = os.path.join(extract_dir, "dist", "updater.js")
    if os.path.isfile(p):
        c = rd(p)
        find_orig = ("            item.label = step;\n"
                     "            item.enabled = exports.updateActions[step] !== undefined;")
        step_map = {k: v for k, v in data.get("menuMap", {}).items()
                    if k in ("Check for Updates", "Checking for Updates...",
                             "Downloading Update...", "Restart to Update")}
        find_hooked = ("            item.__agyZhOrigLabel = step;\n"
                       f"            item.label = {json.dumps(step_map, ensure_ascii=False)}[step] || step;\n"
                       "            item.enabled = exports.updateActions[step] !== undefined;")
        if find_orig in c:
            c = c.replace(find_orig, find_hooked)
            wr(p, c)
            report.append(("替换", "updater.js 更新菜单项译文兼容", True))
        elif find_hooked in c:
            report.append(("已生效", "updater.js 更新菜单项译文兼容", True))
        else:
            report.append(("未命中", "updater.js 更新菜单项译文兼容（官方结构变动）", False))

    return modified


# ----------------------------------------------------------------------------
# 备份策略（修复业界通病：官方更新后还原即降级）
# ----------------------------------------------------------------------------
def asar_is_localized(asar_path):
    """字节级检测 asar 是否包含汉化注入标记"""
    try:
        with open(asar_path, "rb") as f:
            chunk_size = 8 * 1024 * 1024
            tail = b""
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return False
                chunk = tail + chunk
                tail = chunk[-(len(MARKER_CHECK)-1):]
                if MARKER_CHECK in chunk:
                    return True
    except OSError as exc:
        raise OSError("无法读取程序包的汉化标记，请检查文件和权限") from exc


def read_asar_header(asar_path):
    """读取 asar 头部 JSON 目录树（Pickle 头：4+4+4+4 字节后是 JSON）"""
    import struct
    with open(asar_path, "rb") as f:
        magic, size, _u, hs = struct.unpack("<4I", f.read(16))
        if magic != 4:
            raise ValueError("非标准 asar 头")
        return json.loads(f.read(hs).decode("utf-8"))


def _asar_paths_with_flag(asar_path, flag):
    """读取原始文件标记。不能通过临时目录所在系统的权限推断原包标记。"""
    header = read_asar_header(asar_path)
    out = set()

    def walk(node, prefix):
        for name, info in node.get("files", {}).items():
            p = f"{prefix}/{name}" if prefix else name
            if "files" in info:
                walk(info, p)
            elif info.get(flag):
                out.add(p)

    walk(header, "")
    return out


def get_unpacked_set(asar_path):
    return _asar_paths_with_flag(asar_path, "unpacked")


def derive_unpack_pattern(asar_path):
    """从官方 asar 自动推导 --unpack-dir 模式（花括号组合），
    取代硬编码的 chrome-devtools-mcp——未来官方往 unpacked 加新内容也能自动适配"""
    entries = get_unpacked_set(asar_path)
    if not entries:
        return None, entries
    dirs = set()
    for p in entries:
        parts = p.split("/")
        # 取两级目录（node_modules/<包名> 粒度）；根级文件单独处理
        dirs.add("/".join(parts[:2]) if len(parts) >= 2 else parts[0])
    # 花括号组合成单条 glob（@electron/asar 的 minimatch 支持花括号展开）
    items = sorted(dirs)
    if len(items) == 1:
        return items[0], entries
    return "{" + ",".join(items) + "}", entries


def _linux_replace_with_admin(src, dst):
    """Linux：当安装目录位于 /opt 或 /usr/lib 等需 root 权限的位置时，通过 sudo 或 pkexec 完成原子替换。

    权限位沿用目标文件原有的 mode（目标不存在时才用 0644）——不能硬编码 644，
    否则会把用户自定义的权限（比如为了共享刻意设的 664）悄悄改掉。"""
    if ISOLATED or not IS_LINUX or not os.path.isfile(src):
        return False
    try:
        mode = "%o" % (os.stat(dst).st_mode & 0o7777)
    except OSError:
        mode = "644"
    dst_tmp = dst + f".agyzh.{os.getpid()}.admintmp"
    script = (f"cp -f {_shquote(src)} {_shquote(dst_tmp)}"
              f" && chmod {mode} {_shquote(dst_tmp)}"
              f" && mv -f {_shquote(dst_tmp)} {_shquote(dst)}")
    for tool in ("sudo", "pkexec"):
        if shutil.which(tool):
            try:
                r = subprocess.run([tool, "/bin/sh", "-c", script], timeout=120)
                if r.returncode == 0:
                    return True
            except Exception:
                continue
    return False


def _app_identity(path, manifest=None):
    """在备份、关闭进程和还原前读取包内 package.json，不运行目标程序。"""
    import struct
    try:
        with open(path, "rb") as f:
            magic, size, payload, length = struct.unpack("<4I", f.read(16))
            if magic != 4 or size != payload + 4 or length > min(payload - 4, 64 << 20):
                raise ValueError
            header = json.loads(f.read(length))
            total = os.fstat(f.fileno()).st_size
            stack = [("", header)]
            while stack:
                prefix, folder = stack.pop()
                for name, entry in folder["files"].items():
                    if name in ("", ".", "..") or any(c in name for c in "/\\\x00") or (IS_WIN and ":" in name):
                        raise ValueError
                    rel = prefix + name
                    if "files" in entry:
                        stack.append((rel + "/", entry))
                        continue
                    if manifest is not None:
                        integrity = entry.get("integrity") or {}
                        digest = integrity["hash"].lower() if integrity.get("algorithm") == "SHA256" else None
                        if "link" in entry or int(entry["size"]) < 0 or (digest is not None and
                                not re.fullmatch("[0-9a-f]{64}", digest)):
                            raise ValueError
                        manifest[rel] = (int(entry["size"]), digest, bool(entry.get("unpacked")))
                    if "offset" in entry:
                        offset, size = int(entry["offset"]), int(entry["size"])
                        if min(offset, size) < 0 or 12 + payload + offset + size > total:
                            raise ValueError
                        check = entry.get("integrity") or {}
                        if check.get("algorithm") == "SHA256":
                            f.seek(12 + payload + offset)
                            h = hashlib.sha256()
                            while size:
                                part = f.read(min(size, 1 << 20))
                                if not part:
                                    raise ValueError
                                h.update(part)
                                size -= len(part)
                            if h.hexdigest() != check["hash"].lower():
                                raise ValueError
                    elif not (entry.get("unpacked") or "link" in entry):
                        raise ValueError
            pkg = header["files"]["package.json"]
            if not 0 < pkg["size"] <= 4 << 20:
                raise ValueError
            f.seek(12 + payload + int(pkg["offset"]))
            info = json.loads(f.read(pkg["size"]))
            if str(info.get("name") or info.get("productName")).strip().lower() != "antigravity":
                raise ValueError
            version = info["version"]
            if not isinstance(version, str) or not version:
                raise ValueError
            return version
    except (OSError, KeyError, TypeError, ValueError, AttributeError, struct.error):
        raise ValueError("无法确认这是完整的 Antigravity 程序包，请检查目标或备份。") from None


def _backup_bound(asar, backup_sha):
    """检查本工具在 preload 注入块里记录的原版校验值。旧版无记录时返回 False。"""
    import mmap
    import struct
    key = b"\n// AGY_ZH_ORIGINAL_SHA256="
    with open(asar, "rb") as f:
        _, _, payload, length = struct.unpack("<4I", f.read(16))
        if length > min(payload - 4, 64 << 20):
            raise ValueError("主包目录异常")
        files = json.loads(f.read(length))["files"]
        preload = files.get("dist", {}).get("files", {}).get("preload.js")
        if not preload or "offset" not in preload:
            return False
        start = 12 + payload + int(preload["offset"])
        end = start + int(preload["size"])
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            anchor = data.find(ENGINE_START.encode("utf-8"), start, end)
            if anchor < 0:
                return False
            pos = data.find(key, anchor, min(end, anchor + 512))
            if pos < 0:
                return False
            pos += len(key)
            if data[pos:pos+65] != backup_sha.encode("ascii") + b"\n":
                raise ValueError("原版备份与汉化时记录的 SHA-256 不符，请恢复对应原版。")
    return True


def _verify_resources(asar, version, current, original=None):
    """兼容旧工具重打包丢失的权限标记，但不接受错构建或损坏的外置文件。"""
    reference = original if original is not None else current
    legacy = _ver_cmp(_parse_ver(version) or (), (2, 40)) < 0
    if original is not None:
        for name in current.keys() | original.keys():
            if name not in current or name not in original:
                # 2.28 等旧包曾声明不存在的外部说明文档，旧工具重打包时会省略。
                if (legacy and name not in current and original[name][2]
                        and name.lower().endswith(".md")):
                    continue
                raise ValueError("主包与备份的文件清单不一致，请核对安装来源。")
            if name == "package.json" or name.startswith("node_modules/"):
                size, digest, _ = current[name]
                old_size, old_digest, _ = original[name]
                if size != old_size or (digest and old_digest and digest != old_digest):
                    raise ValueError("主包与备份的应用信息或依赖文件不同，请恢复同一构建的原版。")
    for name, (size, digest, external) in reference.items():
        if not external:
            continue
        path = os.path.join(os.fspath(asar) + ".unpacked", *name.split("/"))
        if legacy and name.lower().endswith(".md") and not os.path.exists(path):
            continue
        try:
            if (not os.path.isfile(path) or os.path.getsize(path) != size
                    or (digest and _sha256_file(path) != digest)):
                raise ValueError("安装外置文件缺失或校验不符，请先修复原版安装。")
        except OSError:
            raise ValueError("无法读取安装外置文件，请检查权限和更新状态。") from None


def _mac_copy_with_admin(src, dst):
    """管理员替换函数会移动源文件，备份和还原只能向它提供独立副本。"""
    if not IS_MAC or ISOLATED:
        return False
    with tempfile.TemporaryDirectory(prefix="agy_copy_") as d:
        tmp = os.path.join(d, "copy")
        shutil.copy2(src, tmp)
        return _mac_replace_with_admin(tmp, dst) and _sha256_file(src) == _sha256_file(dst)


def _mac_preflight(resources):
    if IS_MAC and (not find_app_bundle(resources) or not _codesign_available()
                   or not shutil.which("xattr")):
        die("需要完整的 .app 安装目录和 codesign、xattr 工具。未修改安装文件。", log=False)


def _check_unchanged(path, expected):
    if not os.path.isfile(path) or _sha256_file(path) != expected:
        die("操作期间文件发生变化，已停止。请等应用更新结束后重新检查状态。", log=False)


def ensure_backup(asar_path, expected=None):
    """当前 asar 未检测到汉化标记时（重新）生成备份；已汉化时不动备份。
    这样官方更新后再次汉化，备份会自动刷新为新版英文，还原永不降级。"""
    bak = asar_path + ".bak"
    if asar_is_localized(asar_path):
        if os.path.isfile(bak):
            return bak, False
        return None, False  # 已汉化但无备份（异常态，调用方负责警告）
    # 当前是官方英文 → 刷新备份
    expected = expected or _sha256_file(asar_path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(bak), prefix="agy_backup_", delete=False) as f:
            tmp = f.name
        shutil.copy2(asar_path, tmp)
        _check_unchanged(tmp, expected)
        _check_unchanged(asar_path, expected)
        os.replace(tmp, bak)
    except PermissionError:
        _check_unchanged(asar_path, expected)
        if IS_MAC and _mac_copy_with_admin(asar_path, bak):
            return bak, True
        if IS_LINUX:
            log("目标目录需要 root 权限写入备份，正在请求 sudo/pkexec 授权...", warn=True)
            if _linux_replace_with_admin(asar_path, bak):
                return bak, True
        raise
    finally:
        if tmp:
            _discard(tmp)
    return bak, True


# ----------------------------------------------------------------------------
# language_server 对话标题 / 章节标题提示词汉化（严格等字节长度替换）
# ----------------------------------------------------------------------------
# 背景：
#   Antigravity 左侧会话列表的「对话名称」和长对话的「章节标题」由后台
#   resources/bin/language_server（Go 程序）调用云端模型总结生成。这个内部请求用的是
#   自己硬编码的系统提示词，不加载 ~/.gemini/config/rules/ 下的用户规则，而且原文把
#   英文输出写死在里面：
#     对话标题 "Respond with ONLY a short conversation title (3-5 words, title-cased, no prefix)"
#     章节标题 "Reply with only a plain 3 to 6 word title in sentence case, ..."
#   所以用户全程用中文提问，生成出来的标题照样是英文 Title Case。
#
# 解法：
#   对这两段提示词做**字节数严格相等**的替换，改成要求输出简体中文标题。
#   为什么必须等长：Go 二进制里字符串的「数据指针 + 长度」固定在 .rdata 与代码段，
#   只要替换前后字节数一致，段偏移、符号表、长度立即数就全部保持原样，零运行时开销，
#   也不会移动 PE 段表与任何后续字节。
#   实测基准（Windows v2.34.0 language_server.exe，207,245,312 字节）：替换后文件大小
#   不变、段表不变、--help 与 --stamp 输出逐字节一致。该二进制**本身没有 Authenticode
#   签名**（PE 安全目录 size=0），所以不存在「改完签名失效」的问题；官方哪天给它签名了，
#   这个补丁需要重新评估，不能照搬。
#   Linux 版已由社区贡献者（PR #2）在 v2.33.0 真机验证：替换前后文件大小与权限位一致、
#   补丁后进程正常启动、会话与代码补全不受影响、restore 后与官方原版逐字节一致。
#
# 平台边界：
#   Windows / Linux 直接生效。macOS 也能改，但必须额外处理签名：
#   language_server 在 .app 包内属于嵌套二进制，自带 LC_CODE_SIGNATURE（约 400 KB），
#   内容一改签名即失效、内核会拒绝执行，所以改完要立刻 codesign 重签并验签，
#   签不上就自动回滚。这一步已写进 _mac_nested_code_items + patch_language_server，
#   但整条链路尚未在 Mac 真机上跑过（见 mac/README.md）。
#
# 安全底线：
#   备份没做成（磁盘不足 / 权限不足 / 复制失败）就**放弃打补丁**。宁可标题保持英文，
#   也绝不出现「改了却还原不回去」的状态。
LS_TITLE_PATCHES = [
    (
        "对话标题提示词",
        b"Respond with ONLY a short conversation title (3-5 words, title-cased, no prefix) "
        b"describing the USER's intent. Keep abbreviations and acronyms from the USER's "
        b"request as-is rather than guessing what they stand for.",
        "Respond with ONLY a short conversation title in Simplified Chinese "
        "(简体中文, 4-12字, 无前缀) describing the USER's intent. Keep abbreviations "
        "and acronyms from the USER's request as-is; do not expand them.".encode("utf-8"),
    ),
    (
        "章节标题提示词",
        b"Reply with only a plain 3 to 6 word title in sentence case, with no quotes or "
        b"trailing period, naming what the USER worked on; use the replies only as context. "
        b"For example: Fixing the login redirect bug, or Planning the websocket rollout.",
        "Reply with only a plain Simplified Chinese title (简体中文, 4-14 characters), "
        "with no quotes or trailing period, naming what the USER worked on; use the replies "
        "only as context. E.g. 修复登录重定向问题, 或规划部署方案.".encode("utf-8"),
    ),
]

LS_BAK_SUFFIX = ".bak"


def find_language_server(resources_dir):
    """定位 resources/bin 下的 language_server 二进制（不存在返回 None）。

    符号链接一律跳过，不返回。原因有两条，都是实测确认的：
      1. `os.replace(tmp, link)` 替换的是**链接本身**，不是它指向的真实文件——
         结果真实文件一个字节没改，链接却被一个普通文件顶替，等于凭空多出来
         一个孤儿文件，用户还原时分不清谁是谁；
      2. macOS 的签名扫描（`_mac_is_macho`）本来就会跳过符号链接，真改到目标
         也会因为没重签而被内核拒绝执行。
    官方安装里这两个文件都是实体文件；真遇到链接属于非常规结构，
    交给 `patch_language_server` 明确报告，而不是硬改。
    """
    bin_dir = os.path.join(resources_dir, "bin")
    if not os.path.isdir(bin_dir):
        return None
    for name in ("language_server", "language_server.exe"):
        p = os.path.join(bin_dir, name)
        if os.path.islink(p):
            continue
        if os.path.isfile(p):
            return p
    return None


def ls_patch_hits(raw):
    """逐条判定补丁状态，返回 [(label, state, orig_len)]，state ∈ {patched, orig, missing}。
    先判 rep 再判 orig：打完补丁后原文已不存在，顺序反了会把已生效误判成未处理。"""
    out = []
    for label, orig_b, rep_b in LS_TITLE_PATCHES:
        if rep_b in raw:
            out.append((label, "patched", len(orig_b)))
        elif orig_b in raw:
            out.append((label, "orig", len(orig_b)))
        else:
            out.append((label, "missing", len(orig_b)))
    return out


def _ls_brief_err(e):
    """把文件操作异常压成一句用户能看懂的话。

    直接 str(e) 会把整条绝对路径塞进报告（Windows 上尤其长，
    一个 WinError 就能占满两行终端），对用户判断问题毫无帮助。"""
    if isinstance(e, PermissionError):
        return "拒绝访问（文件被占用，或被设成了只读）"
    import errno as _errno
    if getattr(e, "errno", None) == _errno.ENOSPC:
        return "磁盘空间不足"
    s = str(e)
    return (s[:100] + "…") if len(s) > 100 else s


def _ls_scan(path):
    """分块扫描 language_server：返回 (是否已含中文补丁文本, sha256 十六进制)。

    为什么分块：这个文件 188~207 MB，只为判个状态就整个读进内存太浪费
    （`status` 一次要判两个文件，原来会占掉 400 MB）。补丁文本可能正好
    跨 1 MB 块边界，所以用 tail 保留上一块末尾做重叠窗口，不会漏检。
    """
    h = hashlib.sha256()
    patched = False
    maxpat = max(len(r) for _, _, r in LS_TITLE_PATCHES)
    tail = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            if not patched:
                window = tail + chunk
                if any(rep in window for _, _, rep in LS_TITLE_PATCHES):
                    patched = True
                tail = window[-maxpat:]
    return patched, h.hexdigest()


def ls_is_localized(ls_path):
    """二进制里是否已经含中文标题提示词（任一条命中即视为已打补丁）。
    用于 cmd_status 展示与 restore 前的必要性判断，不用于完整性验收。
    分块扫描，不把整个文件读进内存。"""
    if not ls_path or not os.path.isfile(ls_path):
        return False
    try:
        return _ls_scan(ls_path)[0]
    except OSError:
        return False


def _ls_backup_usable(bak, cur_sha):
    """已有备份能否直接复用：内容与当前官方文件完全一致、且自身没被补丁污染。

    **只比尺寸不够**——官方换版时二进制大小可能碰巧相同（asar 那边就吃过
    这个亏）。复用旧备份会在 restore 时把旧版塞进新版安装，造成版本错配、
    应用直接起不来。这里比哈希；当前文件的哈希由调用方顺带算出，
    所以只需要多读备份这一个文件。"""
    try:
        if not os.path.isfile(bak):
            return False
    except OSError:
        return False
    try:
        bak_patched, bak_sha = _ls_scan(bak)
    except OSError:
        return False
    return (not bak_patched) and bak_sha == cur_sha


def _ls_make_backup(ls_path, bak, work_dir):
    """原子地写官方原版备份。返回 True 才算备份成功——失败时调用方必须放弃打补丁。

    要处理两种真实情况，缺一种就会在系统目录下彻底失败：
      1. 目标目录不可写（macOS 的 /Applications、Linux 的 /opt）→ 按平台提权；
      2. 临时文件落在别的卷（work_dir 通常是 /var/folders 或 /tmp）→ 先就地复制再 rename。
    注意不能只 catch PermissionError：EXDEV 是普通 OSError（errno 18），
    会被 `except OSError` 直接吞掉，连提权机会都没有。
    """
    bin_dir = os.path.dirname(ls_path)
    tmp_dir = bin_dir if os.access(bin_dir, os.W_OK) else work_dir
    tmp = os.path.join(tmp_dir, f"language_server.agyzh.bak.{os.getpid()}.tmp")
    try:
        shutil.copy2(ls_path, tmp)
        for attempt in range(4):
            try:
                os.replace(tmp, bak)
                return True
            except OSError as e:
                import errno as _errno
                crossed_volume = getattr(e, "errno", None) == _errno.EXDEV
                if isinstance(e, PermissionError) or crossed_volume:
                    if IS_LINUX and _linux_replace_with_admin(tmp, bak):
                        return True
                    if IS_MAC and _mac_replace_with_admin(tmp, bak):
                        return True
                    if not IS_WIN:
                        return False      # Linux/macOS 提权失败就别反复弹密码框了
                    # Windows 没有提权这条路：文件可能只是被 Defender 短暂占用，继续重试
                if attempt >= 3:
                    return False
                time.sleep(0.2)
        return False
    except OSError:
        return False
    finally:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _ls_rollback(ls_path, bak, expected):
    """把官方备份写回目标位置。签名失败 / 被 Ctrl+C 打断时的最后一道保险。
    返回 True 表示回滚成功。"""
    tmp = None
    try:
        if _sha256_file(bak) != expected or not ls_is_localized(ls_path):
            return False
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(ls_path), delete=False) as f:
            tmp = f.name
        shutil.copy2(bak, tmp)
        if _sha256_file(tmp) != expected:
            return False
        os.replace(tmp, ls_path)
        tmp = None
        return True
    except OSError:
        try:
            return (IS_MAC and _sha256_file(bak) == expected and ls_is_localized(ls_path)
                    and _mac_copy_with_admin(bak, ls_path))
        except OSError:
            return False
    finally:
        if tmp:
            _discard(tmp)


def _windows_certificate(path):
    """仅允许确认没有证书表的 Windows PE 文件。未知格式同样跳过。"""
    if not IS_WIN:
        return False
    import struct
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"MZ":
                return True
            f.seek(60)
            start = struct.unpack("<I", f.read(4))[0]
            f.seek(start)
            if f.read(4) != b"PE\0\0":
                return True
            f.seek(start + 20)
            size = struct.unpack("<H", f.read(2))[0]
            f.seek(start + 24)
            header = f.read(size)
            offset = {0x10b: 96, 0x20b: 112}[struct.unpack_from("<H", header)[0]]
            if struct.unpack_from("<I", header, offset - 4)[0] < 5:
                return True
            return any(struct.unpack_from("<II", header, offset + 32))
    except (KeyError, OSError, struct.error):
        return True


def patch_language_server(resources_dir, work_dir, report):
    """把 language_server 里两条标题提示词换成简体中文版（等字节长度，零偏移变化）。

    report 沿用主流程的三元组格式 (kind, label, ok)。

    macOS：这个二进制自带 LC_CODE_SIGNATURE，改完签名立即失效，内核会拒绝执行
    （表现为会话与补全全挂）。所以这里改完必须马上重签并当场验证，签不上就回滚。
    codesign 都找不到的环境直接跳过——宁可标题是英文，也不能让语言服务器起不来。

    任何一步不满足安全条件都只跳过，绝不影响界面汉化主流程。"""
    if IS_MAC and not _codesign_available():
        report.append(("跳过",
                       "language_server 标题提示词（未找到 codesign，无法重签，标题保持英文）",
                       False))
        return
    ls_path = find_language_server(resources_dir)
    if not ls_path:
        # 区分「根本没有这个文件」和「它是符号链接」：后者必须告诉用户，
        # 否则用户会以为工具漏做了，实际是我们主动不碰。
        bin_dir = os.path.join(resources_dir, "bin")
        for _name in ("language_server", "language_server.exe"):
            _cand = os.path.join(bin_dir, _name)
            if os.path.islink(_cand):
                try:
                    _target = os.path.realpath(_cand)
                except OSError:
                    _target = "?"
                report.append(("跳过",
                               f"language_server 是符号链接（→ {_target}），"
                               "替换会打断链接且真实文件不会被改到，已跳过，标题保持英文",
                               False))
                return
        return

    if _windows_certificate(ls_path):
        if ls_is_localized(ls_path):
            report.append(("跳过", "标题程序已有旧补丁，数字签名可能失效。请用菜单 2 还原后再汉化，无法还原时请重装官方版。", False))
            return
        report.append(("跳过", "language_server 带有数字证书或格式未确认，保留原文件，不改标题生成语言", True))
        return
    try:
        with open(ls_path, "rb") as f:
            raw = f.read()
    except OSError as e:
        report.append(("跳过", f"language_server 标题提示词（读取失败：{_ls_brief_err(e)}）", False))
        return

    # 防御性自检：常量长度不等就不要动文件，任何变长替换都会移动后续所有字节
    if any(len(o) != len(r) for _, o, r in LS_TITLE_PATCHES):
        report.append(("跳过", "language_server 标题提示词（补丁常量长度不一致，安全跳过）", False))
        return

    hits = ls_patch_hits(raw)
    todo = [(lab, o, r) for (lab, o, r), (_, st, _) in zip(LS_TITLE_PATCHES, hits) if st == "orig"]
    already = [h for h in hits if h[1] == "patched"]
    missing = [h[0] for h in hits if h[1] == "missing"]

    if todo and already:
        report.append(("跳过", "language_server 仅部分打过补丁，先还原再重试，保留原备份", False))
        return
    if not todo:
        if already:
            # 已经是中文版了。但用户可能手动删过 .bak——那样就还原不回去，必须说清楚，
            # 否则「查看状态」看着正常、真要还原时才发现没备份。
            bak = ls_path + LS_BAK_SUFFIX
            if os.path.isfile(bak) and not ls_is_localized(bak):
                report.append(("已生效", "language_server 对话/章节标题中文提示词", True))
            else:
                report.append(("已生效",
                               "language_server 对话/章节标题中文提示词（注意：原版备份缺失或已损坏，"
                               "这一项无法一键还原）", False))
        else:
            report.append(("未命中", "language_server 标题提示词（官方文案已变动，标题将保持英文）", False))
        return

    # 磁盘空间预检
    # 算两笔账：备份要占一整份，随后写临时文件还要再来一份（跨卷时会先在 bin 目录
    # 落一个 local_tmp）。只按一份算的话，空间刚好卡线时会先白扔 197 MB 备份再失败。
    bak = ls_path + LS_BAK_SUFFIX
    if any(raw.count(o) != 1 for _, o, _ in todo):
        report.append(("跳过", "标题程序存在重复的替换位置，未修改。", False))
        return
    raw_sha = hashlib.sha256(raw).hexdigest()
    need_backup = not _ls_backup_usable(bak, raw_sha)
    need_bytes = len(raw) * (2 if need_backup else 1) + 32 * 1024 * 1024
    try:
        free = shutil.disk_usage(os.path.dirname(ls_path)).free
    except OSError:
        free = None
    if free is not None and free < need_bytes:
        report.append(("跳过",
                       f"language_server 标题提示词（磁盘剩余 {free // 1048576} MB，"
                       f"不足本次所需的约 {need_bytes // 1048576} MB，标题保持英文）", False))
        return
    if _sha256_file(ls_path) != raw_sha:
        report.append(("跳过", "标题程序在备份前已更新，未修改。", False))
        return
    if need_backup and not _ls_make_backup(ls_path, bak, work_dir):
        report.append(("跳过",
                       "language_server 标题提示词（原版备份创建失败，"
                       "为保留还原能力已跳过，标题保持英文）", False))
        return

    def still_original():
        return _sha256_file(ls_path) == raw_sha and _sha256_file(bak) == raw_sha

    orig_len = len(raw)
    new_raw = raw
    applied = []
    for label, orig_b, rep_b in todo:
        if orig_b in new_raw:
            new_raw = new_raw.replace(orig_b, rep_b, 1)
            applied.append((label, rep_b))
    if not applied:
        return
    if len(new_raw) != orig_len:
        report.append(("跳过", "language_server 标题提示词（替换后长度异常，已放弃）", False))
        return

    # 落盘：沿用原文件权限位；跨分区或权限不足时按平台兜底
    try:
        st_mode = os.stat(ls_path).st_mode & 0o7777
    except OSError:
        st_mode = 0o755
    bin_dir = os.path.dirname(ls_path)
    temp_dir = bin_dir if os.access(bin_dir, os.W_OK) else work_dir
    temp_ls = os.path.join(temp_dir, f"language_server.agyzh.{os.getpid()}.tmp")
    deployed = False
    last_err = ""
    try:
        with open(temp_ls, "wb") as f:
            f.write(new_raw)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        try:
            os.chmod(temp_ls, st_mode)
        except OSError:
            pass
        for attempt in range(6):
            if not still_original():
                last_err = "标题程序或备份已经变化，停止写入"
                break
            try:
                os.replace(temp_ls, ls_path)
                deployed = True
                break
            except OSError as e:
                last_err = _ls_brief_err(e)
                import errno as _errno
                crossed_volume = getattr(e, "errno", None) == _errno.EXDEV

                # 跨卷：临时文件先就地复制到目标目录，再在同卷内 rename
                if crossed_volume:
                    local_tmp = os.path.join(bin_dir, f"language_server.agyzh.{os.getpid()}.tmp")
                    try:
                        shutil.copy2(temp_ls, local_tmp)
                        try:
                            os.chmod(local_tmp, st_mode)
                        except OSError:
                            pass
                        if not still_original():
                            _discard(local_tmp)
                            last_err = "跨卷复制时标题程序或备份发生变化"
                            break
                        os.replace(local_tmp, ls_path)
                        deployed = True
                        break
                    except OSError as e2:
                        last_err = _ls_brief_err(e2)
                        try:
                            if os.path.isfile(local_tmp):
                                os.remove(local_tmp)
                        except OSError:
                            pass

                # 权限不足或跨卷都提权兜底：Linux 走 sudo/pkexec，macOS 走 osascript 授权
                if isinstance(e, PermissionError) or crossed_volume:
                    if not still_original():
                        last_err = "标题程序或备份已经变化，取消授权替换"
                        break
                    if IS_LINUX and _linux_replace_with_admin(temp_ls, ls_path):
                        deployed = True
                        break
                    if IS_MAC and _mac_replace_with_admin(temp_ls, ls_path):
                        deployed = True
                        break
                    if not IS_WIN:
                        break          # Linux/macOS 提权失败，重试只会反复弹密码框
                    # Windows 没有提权路径：保持原有重试，等 Defender / 索引释放句柄
                if attempt < 5:
                    time.sleep(0.25)
    except OSError as e:
        last_err = _ls_brief_err(e)
    finally:
        try:
            if os.path.isfile(temp_ls):
                os.remove(temp_ls)
        except OSError:
            pass

    # macOS：改完必须立刻重签这个二进制并当场验证。
    # 签名失效的 Mach-O 会被内核直接拒绝执行，语言服务器起不来 = 会话和补全全挂，
    # 比标题显示英文严重得多。所以签不上就无条件回滚，不留中间态。
    if deployed and IS_MAC:
        need_admin = not os.access(bin_dir, os.W_OK)
        try:
            ok_sign, sign_err = _mac_sign_once(ls_path, "-", None, sudo=need_admin)
            if not ok_sign and not need_admin:
                ok_sign, sign_err = _mac_sign_once(ls_path, "-", None, sudo=True)
        except BaseException:
            # 被 Ctrl+C（或任何中断）打断时，文件已经是补丁态、却还没签上名。
            # macOS 内核对签名不符的 Mach-O 直接拒绝执行，语言服务器就再也起不来。
            # 先无条件回滚，再把中断原样抛出去，绝不留下这个中间态。
            log("签名被中断，正在回滚 language_server 以免其无法执行…", warn=True)
            if not _ls_rollback(ls_path, bak, raw_sha):
                log("回滚失败。请用菜单 2 重新还原，或重装 Antigravity 恢复语言服务器。", warn=True)
            raise
        if not ok_sign:
            log(f"language_server 重签失败（{sign_err}），正在回滚以免拖垮语言服务器…", warn=True)
            rollback_ok = _ls_rollback(ls_path, bak, raw_sha)
            deployed = False
            last_err = ("重签失败，" + ("已回滚到官方原版" if rollback_ok
                                      else "回滚也失败，请重装 Antigravity"))

    # 落盘后读回校验：确认真写进去了，而不是「看起来成功」
    # 先释放两份 200 MB 副本再读回，避免三个大 bytes 同时驻留内存。
    del raw, new_raw
    if deployed:
        try:
            with open(ls_path, "rb") as f:
                check = f.read()
            if not IS_MAC and len(check) != orig_len:
                deployed = False
                last_err = f"落盘后文件大小异常（{len(check)} != {orig_len}）"
            elif not all(rep in check for _, rep in applied):
                deployed = False
                last_err = "落盘后读回校验未通过"
        except OSError as e:
            deployed = False
            last_err = _ls_brief_err(e)

    if deployed:
        names = "、".join(lab for lab, _ in applied)
        extra = f"；另有 {len(missing)} 条官方文案已变动未处理" if missing else ""
        if already:
            extra += f"；另有 {len(already)} 条此前已生效"
        report.append(("替换",
                       f"language_server {names}（{sum(len(o) for _, o, _ in todo)} 字节等长替换，"
                       f"原版备份 language_server{LS_BAK_SUFFIX}{extra}）", True))
    else:
        report.append(("跳过",
                       f"language_server 标题提示词（写入失败：{last_err}；标题保持英文）", False))


def _ls_original_matches(current, backup, signed_region=False):
    """优先核对全部非补丁字节。Mac 重签后允许单独核对包含提示词的连续区间。"""
    import mmap
    if signed_region and not (IS_MAC and _mac_is_macho(current) and _mac_is_macho(backup)):
        return False
    try:
        with open(current, "rb") as src, open(backup, "rb") as bak:
            if not signed_region and os.fstat(src.fileno()).st_size != os.fstat(bak.fileno()).st_size:
                return False
            with mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ) as data:
                edits = []
                for _, orig, rep in LS_TITLE_PATCHES:
                    pos = data.find(rep)
                    if pos >= 0:
                        if len(orig) != len(rep) or data.find(rep, pos + 1) >= 0:
                            return False
                        edits.append((pos, orig))
                if not edits:
                    return False
                edits.sort()
                start, limit = 0, len(data)
                if signed_region:
                    # 旧 Mac 包可能因重签而改变头尾或长度。要求补丁位置及周围字节匹配。
                    start = edits[0][0] - 4096
                    limit = edits[-1][0] + len(edits[-1][1]) + 4096
                    if start < 0 or limit > len(data):
                        return False
                    bak.seek(start)
                for end, expected in edits + [(limit, b"")]:
                    if start > end:
                        return False
                    while start < end:
                        stop = min(start + (1 << 20), end)
                        if data[start:stop] != bak.read(stop - start):
                            return False
                        start = stop
                    if bak.read(len(expected)) != expected:
                        return False
                    start += len(expected)
                return True
    except (OSError, ValueError, OverflowError):
        return False


def restore_language_server(resources_dir):
    """把 language_server 还原成官方原版。返回 True 表示确实做了还原。
    备份缺失或被污染时拒绝执行——宁可留着汉化版，也不能塞一个来路不明的二进制。"""
    ls_path = find_language_server(resources_dir)
    if not ls_path:
        return False
    try:
        localized, source_sha = _ls_scan(ls_path)
    except OSError:
        log("无法读取标题程序，未还原。", warn=True)
        return False
    if not localized:
        return False
    bak = ls_path + LS_BAK_SUFFIX
    if not os.path.isfile(bak):
        log("未找到 language_server.bak，标题生成器保持当前状态"
            "（重装 Antigravity 可恢复官方版本）", warn=True)
        return False
    if ls_is_localized(bak):
        log("language_server.bak 已被污染（不是官方原版），拒绝还原以免损坏", warn=True)
        return False

    try:
        st_mode = os.stat(ls_path).st_mode & 0o7777
    except OSError:
        st_mode = 0o755
    bin_dir = os.path.dirname(ls_path)
    tmp_dir = bin_dir if os.access(bin_dir, os.W_OK) else tempfile.gettempdir()
    tmp = os.path.join(tmp_dir, f"language_server.agyzh.restore.{os.getpid()}.tmp")
    try:
        shutil.copy2(bak, tmp)
        if not (_ls_original_matches(ls_path, tmp) or
                (IS_MAC and _ls_original_matches(ls_path, tmp, signed_region=True))):
            log("标题程序与备份不匹配，未覆盖。请用官方安装程序恢复。", warn=True)
            return False
        try:
            os.chmod(tmp, st_mode)
        except OSError:
            pass
        backup_sha = _sha256_file(tmp)
        for attempt in range(6):
            if _sha256_file(ls_path) != source_sha or _sha256_file(bak) != backup_sha:
                log("还原期间标题程序或备份已变化，未覆盖。", warn=True)
                return False
            try:
                os.replace(tmp, ls_path)
                log("已恢复 language_server 官方原版", ok=True)
                return True
            except OSError as e:
                import errno as _errno
                crossed_volume = getattr(e, "errno", None) == _errno.EXDEV
                if isinstance(e, PermissionError) or crossed_volume:
                    if _sha256_file(ls_path) != source_sha or _sha256_file(bak) != backup_sha:
                        log("标题程序或备份已变化，未授权替换。", warn=True)
                        return False
                    if IS_LINUX and _linux_replace_with_admin(tmp, ls_path):
                        log("已通过提权恢复 language_server 官方原版", ok=True)
                        return True
                    if IS_MAC and _mac_replace_with_admin(tmp, ls_path):
                        log("已通过管理员授权恢复 language_server 官方原版", ok=True)
                        return True
                    log(f"恢复 language_server 失败：{e}", warn=True)
                    break
                if attempt >= 5:
                    log(f"恢复 language_server 失败：{e}（文件可能仍被占用，"
                        "请完全退出 Antigravity 后重试）", warn=True)
                    break
                time.sleep(0.25)
    except OSError as e:
        log(f"恢复 language_server 失败：{e}", warn=True)
    finally:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return False


def get_asar_version(extract_dir):
    try:
        pkg = json.loads(Path(extract_dir, "package.json").read_text(encoding="utf-8"))
        return pkg.get("version", "?")
    except Exception:
        return "?"


# ----------------------------------------------------------------------------
# 主管线
# ----------------------------------------------------------------------------
def _report_failures(report):
    """打印失败项摘要（从 cmd_apply 抽出，便于单测覆盖）。

    分三类，措辞绝不能混：
      1. 界面锚点未命中 —— 官方改版导致，对应位置保持英文；
      2. Windows 专属弹窗 —— 在 macOS / Linux 上本来就不存在，属正常现象；
      3. 语言服务器补丁未启用 —— 附加功能，界面汉化完全不受影响。
    第 3 类若混进第 1 类的措辞，用户会误以为整个汉化不完整。
    """
    fails = [r for r in report if not r[2]]
    if not fails:
        return
    ls_fails = [r for r in fails if r[1].startswith("language_server")]
    plugin_fails = [r for r in fails if r[1].startswith("插件")]
    if plugin_fails:
        print(f"[!] {len(plugin_fails)} 个插件文件未能处理，请查看上方明细。")
    anchors = [r for r in fails if r not in ls_fails and r not in plugin_fails]
    win_only = [r for r in anchors
                if any(k in r[1] for k in ("WSL", "Windows", "windows filesystem"))]
    real = [r for r in anchors if r not in win_only]
    if (IS_MAC or IS_LINUX) and win_only:
        plat_label = "Mac" if IS_MAC else "Linux"
        print(f"\n[·] {len(win_only)} 处为 Windows 专属弹窗（WSL 等），"
              f"{plat_label} 版本就没有这些界面，属正常现象")
    if real:
        print(f"[!] 有 {len(real)} 处锚点未命中（官方版本变动所致，"
              "对应位置保持英文，不影响其他功能）")
    if ls_fails:
        print(f"\n[·] 对话标题中文化未启用（{len(ls_fails)} 项），"
              "界面汉化不受影响，标题会保持英文；原因见上方对应条目。")
    if not real and not ls_fails and not plugin_fails and not ((IS_MAC or IS_LINUX) and win_only):
        print("\n[!] 有锚点未命中，请查看上方明细")


# ---------------- 插件界面（sidecar）汉化 ----------------
# 为什么单独处理：内置插件（如「智能体集群」）的界面是一个独立的 sidecar 应用，
# 通过 plugin:// 协议在跨源 iframe 里加载。它是另一个源，主 preload 的 DOM 引擎
# 访问不到它的文档，所以只能直接改插件自己的 HTML/JS 文案。
# 影响范围：仅 ~/.gemini/antigravity/builtin/plugins 下的界面文件；
# 每个文件首次修改前会留一份 .agyzhbak 备份，「恢复官方原版」时自动还原。
# 官方更新插件会覆盖这些文件（文案变回英文），重跑一次汉化即可恢复。
PLUGIN_UI_SUFFIX = ".agyzhbak"
PLUGIN_UI_TMP = ".agyzh.tmp"


def _plugin_inputs_unchanged(expected):
    # None 表示初次检查时尚不存在。不能覆盖等待期间新出现的备份或记录。
    return all(_plugin_record_digest(path) == digest for path, digest in expected.items())


def _plugin_atomic_write_text(path, text, expected=None):
    """同目录写临时文件再 os.replace，避免中途失败留下半截文件。

    插件文件一旦被截断，插件面板会直接白屏，所以这里必须原子。
    """
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                         dir=os.path.dirname(path), suffix=PLUGIN_UI_TMP,
                                         delete=False) as f:
            tmp = f.name
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        if os.path.isfile(path) and not IS_WIN:
            shutil.copymode(path, tmp)
        if _sha256_file(tmp) != hashlib.sha256(text.encode("utf-8")).hexdigest():
            raise OSError("插件临时文件写入不完整")
        if expected and not _plugin_inputs_unchanged(expected):
            raise OSError("插件原件、备份或记录有变化")
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def _plugin_atomic_backup(src, bak, expected=None):
    """独立创建同目录临时文件，逐字节校验后再改名为备份。"""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(bak), suffix=PLUGIN_UI_TMP,
                                         delete=False) as f:
            tmp = f.name
        shutil.copy2(src, tmp)
        if _sha256_file(tmp) != _sha256_file(src):
            raise OSError("备份与源文件不一致")
        if expected and not _plugin_inputs_unchanged(expected):
            raise OSError("插件备份期间原件或记录发生变化")
        os.replace(tmp, bak)
        return True
    except OSError:
        try:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def plugin_asset_roots():
    """返回存在的插件资源根目录（去重、绝对路径）"""
    if ISOLATED or SKIP_PLUGINS:
        return []
    cands = []
    home = os.path.expanduser("~")
    if home and home != "~":
        cands.append(os.path.join(home, ".gemini", "antigravity", "builtin", "plugins"))
    up = os.environ.get("USERPROFILE")
    if up:
        cands.append(os.path.join(up, ".gemini", "antigravity", "builtin", "plugins"))
    if IS_MAC or IS_LINUX:
        cands.append(os.path.expanduser("~/.gemini/antigravity/builtin/plugins"))
    out = []
    for c in cands:
        try:
            c = os.path.abspath(os.path.expandvars(c))
        except Exception:
            continue
        if os.path.isdir(c) and c not in out:
            out.append(c)
    return out


def _plugin_files(roots, patches):
    for root in roots:
        root = os.path.realpath(root)
        for rel, rows in patches.items():
            parts = rel.split("/")
            if any(not x or x in (".", "..") or "\\" in x or ":" in x for x in parts):
                continue
            path = os.path.join(root, *parts)
            bak = path + PLUGIN_UI_SUFFIX
            meta = bak + ".json"
            if any(os.path.islink(p) or os.path.realpath(p) != p
                   for p in (path, bak, meta, path + PLUGIN_UI_TMP, bak + PLUGIN_UI_TMP,
                             meta + PLUGIN_UI_TMP)):
                continue
            if os.path.isfile(path):
                yield path, bak, meta, rows


def _plugin_render(raw, rows):
    out, hits = raw, 0
    for row in rows:
        find, repl = row.get("f"), row.get("r")
        if not find or repl is None:
            continue
        if row.get("t") == "js":
            hits += out.count(find)
            out = out.replace(find, repl)
        else:
            out, n = re.subn(r"(?<=>)" + re.escape(find) + r"(?=\s*<)", lambda _: repl, out)
            hits += n
    return out, hits


def _plugin_pair(path, bak, meta, rows):
    """仅确认本工具能证明归属的文件。新版按两端哈希，旧版用备份重放翻译。"""
    with open(path, "rb") as f:
        raw = f.read()
    cur = hashlib.sha256(raw).hexdigest()
    if not os.path.isfile(bak):
        return ("conflict" if os.path.exists(meta) else "new"), raw, cur
    with open(bak, "rb") as f:
        original = f.read()
    sha = hashlib.sha256(original).hexdigest()
    if raw == original:
        return "clean", raw, cur
    if os.path.exists(meta):
        with open(meta, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict) or state.get("original") != sha:
            return "conflict", raw, cur
        # 更新写入被中断时，已确认的旧译文和待写入的新译文都可由同一原件还原。
        if state.get("translated") == cur or state.get("previousTranslated") == cur:
            return "ours", original, cur
    else:
        # 旧版按文本模式读入，CRLF 会变成 LF。
        text = original.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        # 没有校验记录的旧版只使用当时已有的规则。必须完整重现当前文件才能还原。
        legacy = [row for row in rows if not row.get("since")]
        for version_rows in ([rows, legacy] if len(legacy) != len(rows) else [rows]):
            replay, hits = _plugin_render(text, version_rows)
            if hits and replay.encode("utf-8") == raw:
                return "ours", original, cur
    return "changed", raw, cur


def _plugin_patches():
    return json.loads(load_asset_text("zh_data.json", DATA_PATH) or "{}").get("pluginPatches", {})


def patch_plugin_ui(data, report, roots=None):
    patches = data.get("pluginPatches") or {}
    roots = plugin_asset_roots() if roots is None else roots
    if not roots:
        report.append(("跳过", "插件界面文案（未发现插件目录或已隔离）", True))
        return 0
    total = files = failures = 0
    for path, bak, meta, rows in _plugin_files(roots, patches):
        try:
            prior_meta = _plugin_record_digest(meta)
            prior_bak = _plugin_record_digest(bak)
            state, src, cur = _plugin_pair(path, bak, meta, rows)
            raw = src.decode("utf-8")
            if state == "conflict":
                raise ValueError("备份与记录不一致，已保留现场")
            if state in ("changed", "new") and any(
                    r.get("r") and re.search(r"[\u4e00-\u9fff]", r["r"]) and r["r"] in raw for r in rows):
                raise ValueError("存在未知来源的译文，已保留现状及备份")
            out, hits = _plugin_render(raw, rows)
            new_sha = hashlib.sha256(out.encode("utf-8")).hexdigest()
            if not hits or out == raw or new_sha == cur:
                continue
            if NODE_OK and path.endswith((".js", ".mjs")):
                mode = "module" if path.endswith(".mjs") else "commonjs"
                result = subprocess.run([NODE_BIN, "--check", "--input-type=" + mode],
                                        input=out.encode("utf-8"), capture_output=True, timeout=30)
                if result.returncode:
                    raise ValueError("脚本语法检查失败")
            before = {path: cur, bak: prior_bak, meta: prior_meta}
            if not _plugin_inputs_unchanged(before):
                raise ValueError("插件正在更新")
            if state == "changed":
                # 保留上一版备份，不把它写回新版插件。先归档再刷新。
                saved = bak + "." + prior_bak
                if not os.path.exists(saved):
                    with open(bak, "rb") as f, open(saved, "xb") as dst:
                        shutil.copyfileobj(f, dst)
                if os.path.islink(saved) or _sha256_file(saved) != prior_bak:
                    raise ValueError("旧备份归档校验失败")
            if state in ("new", "changed") and not _plugin_atomic_backup(path, bak, before):
                raise OSError("无法备份插件")
            original = hashlib.sha256(src).hexdigest()
            if _sha256_file(bak) != original or _sha256_file(path) != cur:
                raise ValueError("备份或原件已变化")
            # 先登记两端，再换文件。若在两次替换之间退出，仍可验证并还原旧译文。
            final = {"original": original, "translated": new_sha}
            pending = dict(final)
            if state == "ours":
                pending["previousTranslated"] = cur
            record = json.dumps(pending)
            before[bak] = original
            if not _plugin_atomic_write_text(meta, record, before):
                raise OSError("插件或备份已变化，或无法保存校验记录")
            expected = {path: cur, bak: original, meta: hashlib.sha256(record.encode("utf-8")).hexdigest()}
            if not _plugin_atomic_write_text(path, out, expected):
                raise OSError("插件原件、备份或校验记录发生变化，或写入失败")
            if state == "ours":
                expected[path] = new_sha
                if not _plugin_atomic_write_text(meta, json.dumps(final), expected):
                    report.append(("提示", f"插件 {os.path.basename(path)}：未能清理过渡记录，请检查插件状态", False))
            files += 1
            total += hits
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failures += 1
            report.append(("跳过", f"插件界面 {os.path.basename(path)}：{_scrub_identity(str(exc))}", False))
    if files or not failures:
        report.append(("替换" if files else "跳过",
                       f"插件界面文案：本次修改 {files} 个文件 / {total} 处", True))
    return files


def _plugin_record_digest(meta):
    return _sha256_file(meta) if os.path.lexists(meta) else None


def restore_plugin_ui(report, roots=None):
    roots = plugin_asset_roots() if roots is None else roots
    if not roots:
        return 0
    restored = 0
    for path, bak, meta, rows in _plugin_files(roots, _plugin_patches()):
        if not os.path.isfile(bak):
            continue
        try:
            record = _plugin_record_digest(meta)
            state, src, cur = _plugin_pair(path, bak, meta, rows)
            if state == "clean":
                continue
            if (state != "ours" or _sha256_file(path) != cur
                    or _sha256_file(bak) != hashlib.sha256(src).hexdigest()):
                raise ValueError("文件已更新、被编辑或备份不匹配，未覆盖")
            for attempt in range(3):
                try:
                    if (_sha256_file(path) != cur or _sha256_file(bak) != hashlib.sha256(src).hexdigest()
                            or _plugin_record_digest(meta) != record):
                        raise ValueError("文件、备份或校验记录已变化")
                    os.replace(bak, path)
                    break
                except OSError:
                    if not IS_WIN or attempt == 2:
                        raise
                    time.sleep(0.3)
            restored += 1
            if record is not None and _plugin_record_digest(meta) == record:
                os.remove(meta)
        except (OSError, ValueError) as exc:
            msg = f"插件 {os.path.basename(path)}：{_scrub_identity(str(exc))}"
            log(msg, warn=True)
            report.append(("跳过", msg, False))
    if restored:
        report.append(("还原", f"插件界面文案：{restored} 个文件", True))
    return restored


def plugin_ui_state(conflicts=None):
    roots = plugin_asset_roots()
    if not roots:
        return 0
    count = 0
    for path, bak, meta, rows in _plugin_files(roots, _plugin_patches()):
        try:
            state = _plugin_pair(path, bak, meta, rows)[0]
            if state == "ours":
                count += 1
            elif state in ("changed", "conflict") and conflicts is not None:
                conflicts.append(os.path.basename(path))
        except (ValueError, OSError):
            if conflicts is not None:
                conflicts.append(os.path.basename(path))
    return count



def _validate_translation_data(data):
    """在操作安装目录之前，检查引擎、主包和插件会读取的词典结构。"""
    if not isinstance(data, dict):
        raise ValueError
    for name in ("exact", "menuMap", "core", "prefix"):
        words = data.get(name, {})
        if not isinstance(words, dict) or (name in ("exact", "menuMap") and not words):
            raise ValueError
        if any(not key or not isinstance(value, str) for key, value in words.items()):
            raise ValueError
    for name in ("mentionCategories", "exempt"):
        items = data.get(name, [])
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            raise ValueError
    if not isinstance(data.get("regex"), list):
        raise ValueError
    for row in data["regex"]:
        if (not isinstance(row, dict) or not isinstance(row.get("pattern"), str)
                or not row["pattern"] or not isinstance(row.get("replacement"), str)
                or not isinstance(row.get("contains", ""), str)):
            raise ValueError
    for section, source, target in (("staticPatches", "find", "replace"), ("pluginPatches", "f", "r")):
        files = data.get(section, {})
        if not isinstance(files, dict):
            raise ValueError
        for path, rows in files.items():
            if (not isinstance(rows, list) or any(x in ("", ".", "..") or ":" in x or "\\" in x
                                                  or "\x00" in x for x in path.split("/"))):
                raise ValueError
            for entry in rows:
                if not isinstance(entry, dict) or not isinstance(entry.get("alt", []), list):
                    raise ValueError
                for pair in [entry] + entry.get("alt", []):
                    if (not isinstance(pair, dict) or not isinstance(pair.get(source), str)
                            or not pair[source] or not isinstance(pair.get(target), str)):
                        raise ValueError


def cmd_apply(resources, npx, auto_yes=False, no_kill=False):
    asar = os.path.join(resources, "app.asar")
    if not os.path.isfile(asar):
        die(f"未找到 {asar}")

    print("=" * 62)
    print(f"  Antigravity 一键汉化 {TOOL_VERSION}（Windows / macOS / Linux 三平台）")
    print("=" * 62)
    log(f"目标：{asar}")

    # 0. 引擎与词典自检（支持同目录外部文件 & 单文件编译版内置归档）
    engine_code = load_asset_text("engine.js", ENGINE_PATH)
    if not engine_code:
        die(f"缺少引擎文件：{ENGINE_PATH}")
    data_text = load_asset_text("zh_data.json", DATA_PATH)
    if not data_text:
        die(f"缺少词典文件：{DATA_PATH}")
    if engine_code.count("/*__AGY_ZH_DATA__*/ {}") != 1:
        die("引擎缺少唯一的词典插入位置。请重新解压同一版本的完整汉化包。", log=False)
    try:
        data = json.loads(data_text)
        _validate_translation_data(data)
    except ValueError:
        die("词典格式错误或缺少翻译数据。请核对 zh_data.json。", log=False)
    log(f"词典装载：主词典 {len(data.get('exact', {}))} 条 / 正则 {len(data.get('regex', []))} 条 "
        f"/ 菜单 {len(data.get('menuMap', {}))} 条", ok=True)

    _mac_preflight(resources)
    source_sha = _sha256_file(asar)
    try:
        manifest, original = {}, None
        version = _app_identity(asar, manifest)
        existing = asar + ".bak"
        if asar_is_localized(asar) and os.path.isfile(existing):
            original = {}
            existing_sha = _sha256_file(existing)
            if asar_is_localized(existing) or _app_identity(existing, original) != version:
                die("现有备份与当前汉化包不匹配，未继续修改。请先恢复同版本官方文件。", log=False)
            if not _backup_bound(asar, existing_sha):
                log("旧版未记录原版校验值，将按版本、清单和可核对的文件检查备份。", warn=True)
        _verify_resources(asar, version, manifest, original)
    except ValueError as exc:
        die(str(exc), log=False)
    _check_unchanged(asar, source_sha)
    if _asar_paths_with_flag(asar, "link"):
        die("此版本主包包含暂不支持的链接，已停止以免重打包丢失文件。", log=False)
    # 1. 备份（防降级策略）
    bak, refreshed = ensure_backup(asar, source_sha)
    if refreshed and _sha256_file(bak) != source_sha:
        die("原版备份与读取到的安装包不一致，可能正在更新。请稍后重试。", log=False)
    if bak:
        backup_sha = _sha256_file(bak)
        if not refreshed and (original is None or backup_sha != existing_sha):
            die("原版备份在检查期间发生变化，已停止。", log=False)
        log(f"官方原版备份：{bak}" + ("（已刷新为当前官方版本）" if refreshed else ""), ok=True)
    else:
        die("当前主包已有汉化标记但缺少原版备份。请先恢复同版本官方文件。", log=False)

    # 2. 关闭进程（按路径过滤，只杀 Antigravity 自己的）
    kill_processes(auto=auto_yes, resources_dir=resources, no_kill=no_kill)
    _check_unchanged(asar, source_sha)
    _check_unchanged(bak, backup_sha)

    # 3. 解包
    work = tempfile.mkdtemp(prefix="agy_zh_")
    # 用 atexit 兜底：即使用户 Ctrl+C 强杀，进程退出时也会清理工作目录，
    # 避免在系统临时目录里留下几十 MB 的残留
    import atexit
    _work_ref = [work]

    def _cleanup_work():
        w = _work_ref[0]
        if w and os.path.isdir(w):
            shutil.rmtree(w, ignore_errors=True)

    atexit.register(_cleanup_work)
    extract_dir = os.path.join(work, "x")
    log("正在解包 app.asar ...")
    extract_any(npx, asar, extract_dir)
    ver = get_asar_version(extract_dir)
    log(f"检测到 Antigravity 版本：v{ver}", ok=True)
    # 身份守卫：确认这是 Antigravity 的程序包（防止 --path 指错目录误伤其他软件）
    try:
        pkg = json.loads(Path(extract_dir, "package.json").read_text(encoding="utf-8"))
        pkg_name = (pkg.get("name") or pkg.get("productName") or "").strip().lower()
    except Exception:
        pkg_name = ""
    if pkg_name != "antigravity":
        die(f"目标程序包的身份是「{pkg_name or '未知'}」，不是 Antigravity。\n"
            "  为避免影响其他软件，已中止。请检查安装路径是否指向 Antigravity。")
    if ver != TESTED_VERSION:
        log(f"注意：深度适配版本为 v{TESTED_VERSION}，当前为 v{ver}。", warn=True)
        log("当前版本可能有差异，请检查未命中和跳过项。", warn=True)

    # 4. 注入
    report = []
    modified = patch_all(extract_dir, engine_code, data, report, original_sha=backup_sha)
    log(f"注入完成，共修改 {len(modified)} 个文件", ok=True)

    # 5. 语法门禁（有 node 用 node --check；没有则走结构自检）
    if NODE_OK:
        bad = node_check(modified)
        if bad:
            for f, err in bad:
                print(_fit_glyphs(f"[✗] 语法校验失败：{os.path.basename(f)}\n{err}"))
            cleanup_temp(resources, work)
            die("语法门禁未通过，已中止（原 app.asar 未被修改，软件不受影响）。")
        log(f"语法门禁：{len(modified)} 个文件全部通过 node --check", ok=True)
    else:
        problems, warns = structure_check(modified)
        for w in warns:
            log("  " + w, warn=True)
        if problems:
            for p in problems:
                print(_fit_glyphs(f"[✗] 结构自检失败：{p}"))
            cleanup_temp(resources, work)
            die("结构自检未通过，已中止（原 app.asar 未被修改，软件不受影响）。")
        log(f"结构自检：{len(modified)} 个文件通过（未装 Node.js，跳过 node --check）", warn=True)

    # 6. 打包（排除目录自动从 asar 推导，未来版本新增 unpacked 内容也能适配；
    #    临时文件名带 PID：即使极端情况下并发执行也不会互相覆盖）
    #    Linux 下若安装目录（如 /opt/Antigravity/resources）普通用户不可写，则先打到临时目录 work 再提权部署
    temp_dir = resources if os.access(resources, os.W_OK) else work
    temp_asar = os.path.join(temp_dir, f"app.asar.agyzh.{os.getpid()}.tmp")
    # 结构参照：优先用干净的官方备份（当前部署包本身可能带历史布局偏差）
    bak = asar + ".bak"
    ref_asar = bak if (os.path.isfile(bak) and not asar_is_localized(bak)) else asar
    try:
        official_unpacked = get_unpacked_set(ref_asar)
    except Exception as e:
        # 备份文件损坏（磁盘错误、被半截写入）时会解析失败。直接抛就是 Python 栈，
        # 用户完全看不懂。退一步用当前包当参照：结构守卫照样生效，只是参照对象换了。
        log(f"参照包头部解析失败（{e}），改用当前包作为结构参照", warn=True)
        ref_asar = asar
        official_unpacked = get_unpacked_set(ref_asar)
    # 参照包里「索引声明为 unpacked、但外部文件实际不存在」的条目，本来就读不到，
    # 不能算成打包遗漏——否则 2.28.1 那种官方漏文件会让结构守卫误报中止。
    #
    # 两个坑（都实测踩过，别改回去）：
    # 1) 外部文件统一放在**当前** asar 的 .unpacked 目录里，`.bak` 没有配套的
    #    `app.asar.bak.unpacked`。所以判断实际存在性必须用 asar + ".unpacked"，
    #    不能拿 ref_asar 拼路径，否则会全部判为"缺失"、把守卫变成空壳。
    # 2) 不能只依赖 skipped_unpacked：从「已汉化 asar」出发时，包本身不含坏条目，
    #    官方工具能正常解包，skipped_unpacked 为空，但参照包（.bak 官方原版）里
    #    仍然有那条缺失项 → 守卫误报。必须独立按实际文件存在性判定。
    _udir = asar + ".unpacked"
    if official_unpacked and os.path.isdir(_udir):
        absent = {p for p in official_unpacked
                  if not os.path.isfile(os.path.join(_udir, p.replace('/', os.sep)))}
        if absent:
            official_unpacked -= absent
            log(f"参照包有 {len(absent)} 个外部文件实际不存在（官方包自身问题），已从结构守卫排除", warn=True)
    # 内置打包器使用准确的逐文件清单。前缀仅用于可选的 npx 打包和旧接口。
    unpack_pattern, all_unpacked_entries = derive_unpack_pattern(ref_asar)
    unpack_prefixes = []
    for _p in sorted(all_unpacked_entries):
        _parts = _p.split("/")
        _pref = "/".join(_parts[:2]) if len(_parts) >= 2 else _parts[0]
        if _pref not in unpack_prefixes:
            unpack_prefixes.append(_pref)
    log("正在重新打包 app.asar ..."
        + (f"（外部目录模式：{unpack_pattern}）" if unpack_pattern else "（无外部目录）"))
    try:
        executable_paths = _asar_paths_with_flag(ref_asar, "executable")
        packer = pack_any(npx, extract_dir, temp_asar, unpack_pattern, unpack_prefixes,
                          force_builtin=len(unpack_prefixes) > 1,
                          executable_paths=executable_paths, unpacked_paths_exact=official_unpacked)
    except AsarToolError as e:
        cleanup_temp(resources, work)
        die(f"打包失败，已中止（原 app.asar 未被修改）。\n  {e}")
    if not os.path.isfile(temp_asar):
        cleanup_temp(resources, work)
        die("打包产物缺失，已中止。")

    # 6b. 外置清单和可执行标记须与参照包一致。
    try:
        # 后面做回读、语法检查及被占用时的重试。每次替换前确认仍是这一份。
        staged_sha = _sha256_file(temp_asar)
        new_unpacked = get_unpacked_set(temp_asar)
        if _asar_paths_with_flag(temp_asar, "executable") != executable_paths:
            cleanup_temp(resources, work)
            die("新包的可执行文件标记发生变化，已停止。请使用默认内置打包器。")
    except Exception as e:
        cleanup_temp(resources, work)
        die(f"打包产物头部解析失败（{e}），已中止。原文件未被修改。")
    missing = official_unpacked - new_unpacked
    if missing:
        cleanup_temp(resources, work)
        die("打包产物缺少官方外部文件，已中止（原文件未被修改）。\n"
            f"  缺失 {len(missing)} 项，示例：{sorted(missing)[:3]}\n"
            "  这通常意味着打包结构发生变化，请把此信息反馈给维护者。")
    extra = new_unpacked - official_unpacked
    if extra:
        cleanup_temp(resources, work)
        die(f"新包意外多出 {len(extra)} 个外置文件，已停止。请使用默认内置打包器。")

    # 7. 部署前回读检查：解包临时产物，验证标记与语法
    verify_dir = os.path.join(work, "v")
    marker_checks = [
        (os.path.join(verify_dir, "dist", "preload.js"), ENGINE_START),
        # 右键菜单块与引擎同在一个 preload.js，之前只查了引擎标记，
        # 万一右键块注入失败（函数名冲突等）复检发现不了，这里补上。
        (os.path.join(verify_dir, "dist", "preload.js"), CTX_START),
        (os.path.join(verify_dir, "dist", "menu.js"), MENU_START),
        (os.path.join(verify_dir, "dist", "tray.js"), TRAY_START),
    ]
    # 内置打包已用 asar_verify_archive 逐文件比对源文件、包内数据与外置副本。
    # 再读一遍包内完整性记录，但只将下一步做标记与语法复检的文件写到磁盘。
    # npx 未走上述校验，保留它原有的完整解包流程。
    if packer == "builtin":
        needed = {os.path.relpath(p, verify_dir).replace(os.sep, "/") for p, _ in marker_checks}
        try:
            if _app_identity(temp_asar) != version:
                raise ValueError("版本不匹配")
            count, skipped, links = asar_extract_py(temp_asar, verify_dir, only_files=needed)
            if count != len(needed) or skipped or links:
                raise ValueError("待复检文件不完整")
        except (OSError, ValueError) as exc:
            cleanup_temp(resources, work)
            die(f"部署前回读失败，未替换主包。{exc}", log=False)
    else:
        extract_any(npx, temp_asar, verify_dir, quiet=True)
    missing = [p for p, mk in marker_checks
               if not os.path.isfile(p) or mk not in Path(p).read_text(encoding='utf-8', errors='replace')]
    if missing:
        cleanup_temp(resources, work)
        die(f"部署前回读检查失败（标记缺失：{missing}），已中止。原文件未被修改。")
    # preload.js 在校验清单里出现两次（引擎块 + 右键块），去重后再交给门禁，
    # 否则同一个文件会被 node --check / 结构自检 跑两遍，问题也会重复报。
    try:
        if not _backup_bound(temp_asar, backup_sha):
            raise ValueError("未找到原版校验值")
    except (OSError, ValueError) as exc:
        cleanup_temp(resources, work)
        die(f"部署前备份绑定检查失败，未替换主包。{exc}", log=False)
    verify_files = sorted({p for p, _ in marker_checks})
    if NODE_OK:
        bad = node_check(verify_files)
        if bad:
            cleanup_temp(resources, work)
            die("打包产物语法校验失败，已中止。原文件未被修改。")
        log("部署前回读检查：注入标记与语法全部验证通过", ok=True)
    else:
        problems, warns = structure_check(verify_files)
        for w in warns:
            log("  " + w, warn=True)
        if problems:
            cleanup_temp(resources, work)
            die("打包产物结构自检失败，已中止。原文件未被修改。\n  " + "\n  ".join(problems))
        log("部署前回读检查：注入标记与结构全部通过（未装 Node.js，未做语法级校验）", warn=True)

    # 8. 原子替换（同卷 os.replace）
    #先做磁盘空间预检：备份 + 新包会同时存在，空间不足会中途失败留下垃圾
    try:
        need = os.path.getsize(temp_asar) + os.path.getsize(asar)
        free = shutil.disk_usage(resources).free
        if free < need + 50 * 1024 * 1024:
            cleanup_temp(resources, work)
            die(f"磁盘空间不足：本次汉化约需 {need // 1048576} MB 可用空间，"
                f"当前仅剩 {free // 1048576} MB。\n"
                "  请清理磁盘空间后重试。")
    except AttributeError:
        pass          # 极老的Python 没有 disk_usage，跳过检查
    except OSError:
        pass

    def verify_deploy_inputs(candidate=temp_asar):
        # 文件被短暂占用时，等待期间可能恰好完成官方更新。
        try:
            unchanged = (_sha256_file(asar) == source_sha and _sha256_file(bak) == backup_sha)
            if unchanged:
                _verify_resources(asar, version, manifest, original)
                unchanged = _sha256_file(candidate) == staged_sha
        except (OSError, ValueError):
            unchanged = False
        if not unchanged:
            cleanup_temp(resources, work)
            die("无法确认主包、临时包、备份和外置文件仍与检查时一致，已停止。请等更新完成并解除占用后重试。", log=False)
    replaced = False
    try:
        # Windows：杀进程之后文件仍可能被 Defender / 搜索索引短暂占用，
        # 单次 os.replace 会直接把一次正常汉化判成"文件被占用"。
        # 重试 6 次（约 1.5 秒），真的占用才报错。macOS 不重试（权限问题重试无意义）。
        for _try in range(1 if (IS_MAC or IS_LINUX) else 6):
            verify_deploy_inputs()
            try:
                os.replace(temp_asar, asar)
                replaced = True
                break
            except (PermissionError, OSError) as e:
                # 跨分区 temp_dir -> resources 时 os.replace 会抛 EXDEV (errno 18)
                import errno as _errno
                if isinstance(e, OSError) and getattr(e, "errno", None) == _errno.EXDEV:
                    if os.access(resources, os.W_OK):
                        local_tmp = os.path.join(resources, f"app.asar.agyzh.{os.getpid()}.tmp")
                        shutil.copy2(temp_asar, local_tmp)
                        verify_deploy_inputs(local_tmp)
                        os.replace(local_tmp, asar)
                        replaced = True
                        break
                    raise PermissionError(str(e))
                if IS_MAC or IS_LINUX or _try >= 5:
                    raise
                time.sleep(0.25)
    except PermissionError:
        # macOS：/Applications 权限不足时用管理员密码重试
        verify_deploy_inputs()
        if IS_MAC:
            log("权限不足，正在弹出系统密码框以完成替换...", warn=True)
            if _mac_replace_with_admin(temp_asar, asar):
                replaced = True
            else:
                cleanup_temp(resources, work)
                die("替换 app.asar 时权限不足，且管理员授权未完成。\n"
                    "  请在「系统设置 → 隐私与安全性」中允许本工具访问"
                    "「应用程序」文件夹后重试。")
        elif IS_LINUX:
            log("安装目录需要 root 权限，正在通过 sudo/pkexec 完成替换...", warn=True)
            if _linux_replace_with_admin(temp_asar, asar):
                replaced = True
            else:
                cleanup_temp(resources, work)
                die("替换 app.asar 时权限不足，且 sudo/pkexec 提权未完成。\n"
                    "  请使用 sudo 运行本工具，或检查安装目录权限。")
        else:
            cleanup_temp(resources, work)
            die("替换 app.asar 时被拒绝（文件仍被占用）。"
                "请完全退出 Antigravity（含托盘）后重试。\n"
                "  若已退出仍报此错，通常是杀毒软件/搜索索引正在扫描该文件，等十几秒再试。")
    if not replaced:
        cleanup_temp(resources, work)
        die("替换 app.asar 失败，已中止（原文件未被修改）。")
    # 8a-2. 对话标题 / 章节标题生成提示词汉化（resources/bin/language_server 等字节替换）
    # 放在 asar 落盘之后：主界面汉化已经生效，这一步失败也只是「标题保持英文」，
    # 不会回滚已完成的注入。函数内部已逐项捕获，这里再兜一层——
    # 连 MemoryError 这类意外都不该把整个流程带崩，更不能影响已经装好的界面汉化。
    try:
        patch_language_server(resources, work, report)
    except Exception as e:
        report.append(("跳过",
                       f"language_server 标题提示词（意外错误：{type(e).__name__}: {e}）", False))
    # 8a-3. 内置插件 sidecar 的界面文案（跨源 iframe，DOM 引擎覆盖不到，只能改它自己的文件）
    # 同样放在最后并整体兜底：插件没装、目录不存在、文件被占用，都只是「这部分保持英文」。
    try:
        patch_plugin_ui(data, report)
    except Exception as e:
        report.append(("跳过",
                       f"插件界面文案（意外错误：{type(e).__name__}: {e}）", False))
    # unpacked 目录：内容与官方完全一致（我们只改 dist/），无需变动；
    # 打包产生的临时 unpacked 目录清理掉
    cleanup_temp(resources, work)
    log("部署完成：app.asar 已替换" + ("（备份 app.asar.bak）" if os.path.isfile(bak) else "（没有原版备份）"), ok=True)

    # 8b. macOS：重签（Windows 下自动跳过）
    signed = mac_post_deploy(resources, auto_yes=auto_yes)
    # 无论本次签名成功与否，都把「修复签名.command」刷新成当前版本。
    # 旧版（v1.14 及更早）留下的脚本不会写入稳定身份，用户以后运行它
    # 会把更新能力悄悄退回 cdhash 状态——必须覆盖掉。
    fix = _mac_write_fix_script(resources) if IS_MAC else None
    if IS_MAC and not signed:
        print()
        print("  [!] 汉化内容已成功写入，但代码签名重签未完成。")
        print("      在此状态下 Antigravity 可能提示「应用已损坏」而无法打开。")
        if fix:
            print("      已为你生成修复脚本，双击运行即可（会弹窗索要 Mac 密码）：")
            print(f"        {fix}")
            print("      运行完成后重新双击 Antigravity 就能正常打开。")
        else:
            print("      自动修复脚本生成失败，请查看 mac/README.md 的「打不开怎么办」一节。")
        die("签名未完成，已取消启动。请先修复签名。", log=False)

    # 9. 结果报告
    print("-" * 62)
    for kind, label, ok_ in report:
        mark = _fit_glyphs("✓") if ok_ else _fit_glyphs("△")
        print(_fit_glyphs(f"  {mark} [{kind}] {label}"))
    _report_failures(report)
    print("-" * 62)

    # 10. 启动
    if not auto_yes and not ISOLATED:
        # 若在 Linux 下当前 Antigravity 仍在运行（热替换模式），提示用户重启即可
        if IS_LINUX and _linux_running_pids(resources):
            print("\n[✓] 汉化包已热替换完成！由于 Antigravity 当前正在运行，请手动重启一次 Antigravity 即可生效。")
        elif input("是否立即启动 Antigravity？(Y/n)：").strip().lower() in ("", "y", "yes"):
            launch_app(resources)
    print("\n主包汉化完成！请核对上方跳过项。界面漏词可编辑 zh_data.json 后重跑。")


def cleanup_temp(resources, work):
    # 仅清理本次 PID 的临时产物，避免碰到其他用户正在使用的副本。
    #   resources/      下：app.asar.agyzh.*
    #   resources/bin/  下：language_server.agyzh.*（打提示词补丁时的中间文件）
    # 只认「带 agyzh 前缀 + .tmp 结尾」的名字，所以 app.asar.bak / language_server.bak
    # 这两个正式备份不会被误删。
    # .tmp.part 是内置打包器的写入中间态：进程被强杀时会残留，
    # 不认它就会在 resources 里留一个几十 MB 的垃圾文件。
    for d in (resources, os.path.join(resources, "bin")):
        if not os.path.isdir(d):
            continue
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if not re.fullmatch(r"(?:app\.asar|language_server)\.agyzh\.(?:bak\.|restore\.)?"
                                + str(os.getpid()) + r"\.tmp(?:\.unpacked|\.part)?", name):
                continue
            p = os.path.join(d, name)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
            elif os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)


def cmd_restore(resources, auto_yes=False, no_kill=False):
    asar = os.path.join(resources, "app.asar")
    bak = asar + ".bak"
    print("=" * 62)
    print("  恢复官方英文原版")
    print("=" * 62)
    source_sha = _sha256_file(asar)
    try:
        manifest, original = {}, {}
        version = _app_identity(asar, manifest)
        localized = asar_is_localized(asar)
        if localized:
            backup_sha = _sha256_file(bak) if os.path.isfile(bak) else None
            if not backup_sha or asar_is_localized(bak) or _app_identity(bak, original) != version:
                die("主包备份缺失、已汉化或版本不一致，未执行还原。", log=False)
            if not _backup_bound(asar, backup_sha):
                log("旧版未记录原版校验值，无法完整确认备份来源。将按版本和文件清单核对。", warn=True)
            _verify_resources(asar, version, manifest, original)
    except ValueError as exc:
        die(str(exc), log=False)
    # 在可能取消的关闭进程确认之后才允许改动插件。
    if localized or ls_is_localized(find_language_server(resources)):
        _mac_preflight(resources)
        kill_processes(auto=auto_yes, resources_dir=resources, no_kill=no_kill)
    _check_unchanged(asar, source_sha)
    if localized:
        _check_unchanged(bak, backup_sha)

    def restore_plugins():
        try:
            n_plugin = restore_plugin_ui([])
            if n_plugin:
                log(f"插件界面文案：已还原 {n_plugin} 个文件", ok=True)
        except Exception as e:
            log(f"插件界面文案还原失败（不影响主界面）：{type(e).__name__}", warn=True)
    # 关键：当前 asar 已是官方英文时必须直接返回。
    # 否则会拿旧备份覆盖新版本 —— 例如用户汉化过 2.31.2、官方自动升级到 2.33.0 后
    # 再点「恢复原版」，旧备份会把 2.31.2 的 asar 塞进 2.33.0 的安装目录，
    # 造成 asar 与 exe 版本错配，应用直接起不来。
    if not localized:
        if ls_is_localized(find_language_server(resources)):
            if restore_language_server(resources) and IS_MAC:
                if not mac_post_deploy(resources, auto_yes=auto_yes):
                    die("标题程序已还原，但应用重签失败。请先修复签名。", log=False)
        restore_plugins()
        log("主界面未检测到汉化标记，无需恢复主包。", ok=True)
        if os.path.isfile(bak):
            log("（检测到旧备份，但它可能是更早的版本，已保留未动）", warn=True)
        return
    if not os.path.isfile(bak):
        die(f"未找到备份文件 {bak}，无法恢复。\n"
            "（当前 asar 已汉化且无备份。可重装 Antigravity 恢复英文。）")
    if asar_is_localized(bak):
        die("备份文件本身已被汉化污染（非官方原版），拒绝执行恢复以免损坏。\n"
            "请重装 Antigravity 获取官方原版。")
    def verify_restore_inputs():
        try:
            _verify_resources(asar, version, manifest, original)
        except ValueError as exc:
            die(str(exc), log=False)
        _check_unchanged(asar, source_sha)
        _check_unchanged(bak, backup_sha)

    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=resources, prefix="agy_restore_", delete=False) as f:
            tmp = f.name
        shutil.copy2(bak, tmp)
        _check_unchanged(tmp, backup_sha)
        verify_restore_inputs()
        os.replace(tmp, asar)
    except PermissionError:
        verify_restore_inputs()
        if IS_LINUX and _linux_replace_with_admin(bak, asar):
            pass
        elif IS_MAC and _mac_copy_with_admin(bak, asar):
            pass
        else:
            raise
    finally:
        if tmp:
            _discard(tmp)
    _check_unchanged(asar, backup_sha)
    # 标题提示词补丁一并回滚。失败只在日志里提示，不影响 asar 已完成的还原。
    # 但「已恢复官方英文原版」这句不能无条件打：本来有补丁却还原失败时，
    # 用户看到的应该是「asar 恢复好了、语言服务器没恢复」，不能含糊过去。
    ls_was_patched = ls_is_localized(find_language_server(resources))
    if ls_was_patched and not restore_language_server(resources):
        log("注意：language_server 未能还原，标题生成器仍是中文版（详见上方提示）", warn=True)
    log("主界面程序包已还原", ok=True)
    restore_plugins()

    # macOS：还原 asar 同样破坏了签名，必须重签，否则还原后反而打不开
    if IS_MAC:
        signed = mac_post_deploy(resources, auto_yes=auto_yes)
        _mac_write_fix_script(resources)
        if not signed:
            die("主包已还原，但应用重签失败。请先修复签名。", log=False)

    if not auto_yes and not ISOLATED:
        if input("是否立即启动 Antigravity？(Y/n)：").strip().lower() in ("", "y", "yes"):
            launch_app(resources)


def cmd_status(resources):
    asar = os.path.join(resources, "app.asar")
    bak = asar + ".bak"
    print("=" * 62)
    print("  状态检查")
    print("=" * 62)
    log(f"安装目录：{resources}")
    if not os.path.isfile(asar):
        die("未找到 app.asar")
    loc = asar_is_localized(asar)
    try:
        manifest = {}
        version = _app_identity(asar, manifest)
    except ValueError as exc:
        die(str(exc), log=False)
    log(f"当前状态：{'已汉化' if loc else '未检测到本工具汉化标记'}（v{version}）", ok=True)
    try:
        _verify_resources(asar, version, manifest)
    except ValueError as exc:
        log(str(exc), warn=True)
    if os.path.isfile(bak):
        try:
            original = {}
            usable = not asar_is_localized(bak) and _app_identity(bak, original) == version
            if usable:
                _verify_resources(asar, version, manifest, original)
                if loc:
                    if _backup_bound(asar, _sha256_file(bak)):
                        log("备份 SHA-256 与汉化时的记录一致", ok=True)
                    else:
                        log("旧版未保存原版校验值，无法完整确认备份来源。", warn=True)
        except (ValueError, OSError):
            usable = False
        log("原版备份：" + ("版本及清单匹配且无汉化标记" if usable else "版本、清单、校验值或外置文件异常，或备份已汉化"),
            ok=usable, warn=not usable)
    else:
        log("原版备份：不存在" + ("（已汉化状态无备份，无法还原英文！）" if loc else ""), warn=loc)
    try:
        log(f"app.asar 大小：{os.path.getsize(asar) / 1048576:.2f} MB")
    except OSError:
        pass
    # 对话标题生成器状态（三平台同一套补丁；macOS 额外依赖重签，见 mac/README.md）
    ls_path = find_language_server(resources)
    if ls_path:
        if ls_is_localized(ls_path):
            if _windows_certificate(ls_path):
                log("标题程序已有旧补丁，签名可能失效。请先还原或重装官方版。", warn=True)
            else:
                log("对话标题生成：检测到中文提示词")
        else:
            if _windows_certificate(ls_path):
                log("对话标题生成：检测到证书或无法确认格式，保留原程序，语言由应用决定")
            else:
                log("对话标题生成：未检测到本工具的中文提示词", warn=True)
        ls_bak = ls_path + LS_BAK_SUFFIX
        if os.path.isfile(ls_bak):
            bad = ls_is_localized(ls_bak)
            try:
                mb = os.path.getsize(ls_bak) / 1048576
                log(f"标题提示词备份：{mb:.0f} MB（{'警告：已被污染' if bad else '未检测到中文补丁'}）",
                    ok=not bad)
            except OSError:
                log(f"标题提示词备份：存在（{'警告：已被污染' if bad else '未检测到中文补丁'}）", ok=not bad)
    # 插件界面文案状态（内置插件的 sidecar 是跨源 iframe，走静态文案替换）
    try:
        conflicts = []
        n_plugin = plugin_ui_state(conflicts)
        if n_plugin:
            log(f"插件界面文案：已汉化（{n_plugin} 个文件）", ok=True)
        elif plugin_asset_roots():
            log("插件界面文案：未检测到可核实的汉化文件", warn=True)
        else:
            log("插件界面文案：已隔离或未检测到内置插件目录（跳过）")
        if conflicts:
            log("以下插件文件与备份不符或无法核对，还原时会跳过：" + "、".join(conflicts), warn=True)
    except Exception as exc:
        log(f"插件界面状态无法核实（{type(exc).__name__}）", warn=True)
    # macOS 追加：签名健康度（这是 Mac 上最常见的故障点）
    mac_status_extra(resources)


RULE_NAME = "chinese-replies.md"
RULE_BODY = """# 全局规则：始终使用简体中文回复

- 无论用户使用什么语言提问，你的**最终回复**必须使用简体中文。
- 思考过程（Thinking）与内部推理可以用英文，但展示给用户的正文、总结、
  计划、步骤说明一律使用简体中文。
- 代码、命令、文件路径、错误信息原文、专有名词（如 Gemini、MCP、Git）保持原文，
  不强行翻译；代码注释遵循用户现有注释语言。
- 与用户交流时语言自然简洁，不逐字直译。
"""

def rules_dir():
    base = os.path.join(os.path.expanduser("~"), ".gemini", "config", "rules")
    return base

def cmd_chinese_output(auto_yes=False):
    """写入/移除"AI 用中文回复"的全局规则（输出汉化的正解：让模型自己说中文）"""
    rd = rules_dir()
    path = os.path.join(rd, RULE_NAME)
    print("=" * 62)
    print("  AI 回复中文化（全局规则）")
    print("=" * 62)
    def matches_template():
        if os.path.islink(path) or not os.path.isfile(path):
            return False
        try:
            with open(path, encoding="utf-8-sig") as f:
                return f.read(len(RULE_BODY) + 1) == RULE_BODY
        except (OSError, UnicodeError):
            return False

    if os.path.lexists(path):
        if not matches_template():
            log("同名规则与内置内容不同或不可读取。已保留，不覆盖、不移除。请自行核对 " + path, warn=True)
            return
        print(_fit_glyphs("[✓] 现有规则与内置模板一致"))
        print("-" * 62)
        print(RULE_BODY)
        ans = "1" if auto_yes else input("输入 1=保留 / 2=移除该规则 / 回车=取消：").strip()
        if ans == "2":
            if not matches_template():
                log("文件已变化，取消移除。", warn=True)
                return
            os.remove(path)
            log("已移除本工具的中文回复规则。", ok=True)
            return
        print("已保留。")
        return
    else:
        print("说明：界面汉化管不了 AI 生成的回复内容——正确的做法是加一条全局规则，")
        print("要求模型用简体中文回复。")
        print("-" * 62)
        print("将写入以下规则到：" + path)
        print(RULE_BODY)
        ans = "y" if auto_yes else input("是否写入？(Y/n)：").strip().lower()
        if ans not in ("", "y", "yes"):
            print("已取消。")
            return
    os.makedirs(rd, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(RULE_BODY)
    except FileExistsError:
        log("同名文件已出现，取消写入。", warn=True)
        return
    log(f"规则已写入：{path}", ok=True)
    print("提示：规则对新对话生效；已在进行的对话可能需要新开一轮才受影响。")


# ----------------------------------------------------------------------------
# 检查更新
# ----------------------------------------------------------------------------
# 设计边界（改这里前请先读）：
#   1. 此处是手动检查更新入口。另可显式选择 --use-npx 在线获取打包工具。
#   2. 只读取 Release 元数据，不下载执行任何远端代码；
#      下载也只落一个 zip 到桌面，绝不自动替换自身文件。
#   3. 任何网络异常都必须静默降级成一句话，绝不能甩堆栈、绝不能卡住主流程。
def _safe_text(s):
    """远端文本可能带 emoji，GBK 终端直接打印会崩；这里按终端能力降级。"""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return s.encode(enc, "replace").decode(enc, "replace")
    except (UnicodeEncodeError, LookupError, UnicodeDecodeError):
        return "".join(ch if ord(ch) < 128 else "?" for ch in s)


def _parse_ver(tag):
    """'v1.9.2' / '1.10.0-rc1' -> (1, 9, 2)；解析不了返回 None。"""
    s = (tag or "").strip().lstrip("vV")
    if not s:
        return None
    out = []
    for seg in s.split("."):
        m = re.match(r"^\d+", seg)
        if not m:
            return None
        out.append(int(m.group(0)))
    return tuple(out) if out else None


def _ver_cmp(a, b):
    """逐位比数字段，位数不同补 0。必须这么比：字符串比会让 1.10 < 1.9。"""
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return (a > b) - (a < b)


def _brief_err(e):
    """把网络异常压成一句人话"""
    if isinstance(e, urllib.error.HTTPError):
        code = getattr(e, "code", "?")
        if code == 403:
            return "GitHub 接口限流了（同一网络一小时最多 60 次）"
        return f"GitHub 返回 {code}"
    if isinstance(e, urllib.error.URLError):
        return f"连不上 GitHub（{e.reason}）"
    low = str(e).lower()
    if "timed out" in low or "timeout" in low:
        return "连接超时"
    return type(e).__name__


def _http_get(url, timeout, binary=False):
    """发一个 GET，不带任何本机信息（只有 UA，用于满足 GitHub 的接口要求）"""
    req = urllib.request.Request(url, headers={
        "User-Agent": f"Antigravity-YiJianHanHua/{TOOL_VERSION}",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("发布信息过大")
    return raw if binary else json.loads(raw.decode("utf-8", "replace"))


def _release_asset(assets, tag, filename):
    """仅接受本仓库、本次发布和对应文件名的唯一下载项。"""
    if not isinstance(assets, list) or not re.fullmatch(r"v[0-9]{1,8}(?:\.[0-9]{1,8}){1,2}", tag):
        return None
    base = f"https://github.com/{UPDATE_REPO}/releases/download/{tag}/"
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == filename]
    if len(matches) != 1 or matches[0].get("browser_download_url") != base + filename:
        return None
    return matches[0]


def _pick_zip(assets, tag=TOOL_VERSION):
    key = "mac" if IS_MAC else ("windows" if IS_WIN else "linux")
    name = f"Antigravity-YiJianHanHua-{key}-{tag}.zip"
    return _release_asset(assets, tag, name)


def _expected_checksum(raw, name):
    matches = []
    for line in raw.decode("utf-8-sig").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip().lstrip("*") == name:
            matches.append(parts[0].lower())
    if len(matches) != 1 or not re.fullmatch("[0-9a-f]{64}", matches[0]):
        raise ValueError("校验记录缺失、重复或格式不正确")
    return matches[0]


def _desktop_dir():
    """找桌面目录，找不到返回 None（调用方回退到脚本目录）"""
    home = os.path.expanduser("~")
    cands = []
    if IS_LINUX:
        try:
            r = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=3)
            if r.returncode == 0 and r.stdout.strip():
                cands.append(r.stdout.strip())
        except Exception:
            pass
        cands.append(os.path.join(home, "桌面"))
    cands.append(os.path.join(home, "Desktop"))
    if IS_WIN:
        cands.append(os.path.join(os.environ.get("USERPROFILE", home), "Desktop"))
        cands.append(os.path.join(home, "OneDrive", "Desktop"))
    for p in cands:
        if os.path.isdir(p):
            return p
    return None


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _discard(tmp):
    try:
        if os.path.isfile(tmp):
            os.remove(tmp)
    except OSError:
        pass


def _unique_path(path):
    """选择未占用的名字，提交下载时还要防止同时下载抢占同一文件。"""
    base, ext = os.path.splitext(path)
    for i in range(10000):
        candidate = path if not i else f"{base}({i}){ext}"
        if not os.path.lexists(candidate):
            return candidate
    raise FileExistsError("同名文件过多，请清理下载目录后重试")


def _download_to(url, dest, expect_size, expected_sha=None):
    """独立临时文件。验证通过后才以不覆盖的方式交付给用户。"""
    tmp = None
    try:
        if type(expect_size) is not int or not 0 < expect_size <= 128 * 1024 * 1024:
            return False, "发布包大小异常"
        req = urllib.request.Request(url, headers={
            "User-Agent": f"Antigravity-YiJianHanHua/{TOOL_VERSION}",
        })
        got = 0
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(dest), suffix=".part", delete=False) as f:
            tmp = f.name
            with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp:
                while True:
                    chunk = resp.read(DL_CHUNK)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > expect_size:
                        return False, "下载内容超过发布大小"
                    f.write(chunk)
                    print(f"\r  下载中 {got * 100 // expect_size}%   ", end="", flush=True)
        print("", flush=True)
        if got != expect_size:
            return False, "文件下载不完整"
        if not expected_sha or _sha256_file(tmp) != expected_sha:
            return False, "SHA256 校验不通过，未保存安装包"
        if IS_WIN:
            os.rename(tmp, dest)  # Windows 已存在同名文件时拒绝覆盖
            tmp = None
        else:
            os.link(tmp, dest)
        return True, None
    except FileExistsError:
        return False, "文件已被其他下载占用，请重试"
    except KeyboardInterrupt:
        return False, "已取消"
    except Exception as e:
        return False, _brief_err(e)
    finally:
        if tmp:
            _discard(tmp)


def cmd_check_update(auto_yes=False):
    """检查 GitHub 上的最新版本；只提示 / 下载到桌面，绝不自动替换自身文件。"""
    print("=" * 62)
    print("  检查更新")
    print("=" * 62)
    print(f"  当前版本：{TOOL_VERSION}")
    print(f"  正在查询 GitHub Release（连接超时 {UPDATE_TIMEOUT} 秒）...")
    try:
        data = _http_get(UPDATE_API, UPDATE_TIMEOUT)
    except Exception as e:
        log(f"暂时没查到：{_brief_err(e)}", warn=True)
        print("-" * 62)
        print("  这不影响汉化功能。你也可以自己打开这里看最新版：")
        print(f"  {UPDATE_PAGE}")
        return

    tag = data.get("tag_name") if isinstance(data, dict) else None
    if (not isinstance(tag, str) or not re.fullmatch(r"v[0-9]{1,8}(?:\.[0-9]{1,8}){1,2}", tag)
            or data.get("draft") or data.get("prerelease")):
        log("未获得可核对的正式版本信息，请到发布页查看。", warn=True)
        print(UPDATE_PAGE)
        return
    page = f"https://github.com/{UPDATE_REPO}/releases/tag/{tag}"
    cmp = _ver_cmp(_parse_ver(tag), _parse_ver(TOOL_VERSION))
    if cmp <= 0:
        log(f"已是最新版本（{TOOL_VERSION}）" if cmp == 0 else
            f"当前版本 {TOOL_VERSION} 高于已发布版本 {tag}，无需更新。", ok=True)
        return

    assets = data.get("assets") or []
    zip_asset = _pick_zip(assets, tag)
    if zip_asset and (type(zip_asset.get("size")) is not int or
                      not 0 < zip_asset["size"] <= 128 * 1024 * 1024):
        zip_asset = None
    print("-" * 62)
    log(f"发现新版本：{tag}（当前 {TOOL_VERSION}）", ok=True)
    pub = str(data.get("published_at") or "")[:10]
    if pub:
        print(f"  发布时间：{pub}")
    if zip_asset:
        print(f"  适用包：{_safe_text(zip_asset['name'])}"
              f"（{(zip_asset.get('size') or 0) / 1048576:.2f} MB）")
    print("-" * 62)

    body = str(data.get("body") or "").strip()
    if body:
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        print("  更新说明（摘要）：")
        for ln in lines[:12]:
            t = _safe_text(ln)
            print("    " + (t[:70] + "..." if len(t) > 70 else t))
        if len(lines) > 12:
            print(f"    ...（共 {len(lines)} 行，完整内容见发布页）")
    print("-" * 62)
    print("  本工具不会自动替换自己的文件 —— 下载后由你决定怎么换。")

    if not zip_asset:
        print("  没找到适用于当前系统的安装包，请到发布页手动选择：")
        print(f"  {page}")
        return

    print("  [1] 下载到桌面（下载完你自己解压替换）")
    print("  [2] 只要下载链接（自己用浏览器或下载工具下）")
    print("  [0] 取消")
    if auto_yes:
        ans = "1"
    else:
        try:
            ans = input("请选择：").strip()
        except (EOFError, KeyboardInterrupt):
            return
    if ans == "0":
        print("已取消。")
        return
    if ans == "2":
        print(f"  下载链接：{zip_asset['browser_download_url']}")
        print(f"  发布页：{page}")
        return
    if ans != "1":
        print("  输入无效，已取消。")
        return

    sums = _release_asset(assets, tag, "SHA256SUMS.txt")
    if not sums:
        log("缺少可核对的 SHA256SUMS.txt，未下载。请在发布页核实。", warn=True)
        print(page)
        return
    try:
        txt = _http_get(sums["browser_download_url"], UPDATE_TIMEOUT, binary=True)
        expected = _expected_checksum(txt, zip_asset["name"])
    except Exception as e:
        log(f"无法确认安装包校验值（{_brief_err(e)}），未下载。", warn=True)
        print(page)
        return
    try:
        dest = _unique_path(os.path.join(_desktop_dir() or SCRIPT_DIR, zip_asset["name"]))
    except OSError:
        log("无法选择下载文件名，请检查下载目录。", warn=True)
        return
    print(f"  下载到：{dest}")
    ok, err = _download_to(zip_asset["browser_download_url"], dest, zip_asset["size"], expected)
    if not ok:
        log(f"下载未完成：{err}", warn=True)
        print(f"  发布页：{page}")
        return
    log(f"下载完成，SHA256 校验通过：{expected}", ok=True)

    print("-" * 62)
    print(f"  已保存到：{dest}")
    print("  下一步：先退出本程序，再将这个 zip 完整解压到新目录，")
    print("  然后重新运行。请保留旧目录，核对新版启动正常后再自行处理。")


# ----------------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------------
def _say_goodbye():
    """明确告诉用户这是正常结束，不是崩溃。

    网友反馈里最常见的误判就是"按了个键，窗口就没了=闪退"。窗口确实会在按键后
    关闭（Windows 的 pause 就是这么设计的），但必须让人看懂这是正常收尾。
    bat 那边因为编码限制只能写英文，所以这句中文在这里补上。
    """
    launcher = "一键汉化.command" if IS_MAC else ("一键汉化.bat" if IS_WIN else "一键汉化.sh")
    print("\n  已退出。窗口会在你按任意键后关闭——这是正常结束，不是闪退。")
    print(f"  想再操作一次，重新运行 {launcher} 即可。")


def menu_pause():
    """操作结束后停一下让用户看结果；回车回主菜单，输入 0 直接退出本程序。

    注意：这里以前只把输入丢掉、不判断内容，导致提示写着"输入 0 可退出"但输 0 照样
    回主菜单，用户以为程序卡住了。现在真按提示执行。

    另外，Ctrl+C / 输入流断开时**不能静默返回 0**：批处理看到 0 会当成"全部成功"
    直接关窗，用户什么都没看清就闪退。这里统一用 130 表示"用户主动中断"，
    由 .bat 单独识别并给出说明。
    """
    try:
        ans = input("\n  按回车返回主菜单（输入 0 直接退出）...").strip()
    except (EOFError, KeyboardInterrupt):
        # 这里操作本身已经做完了，只是"回菜单"这一步被打断，说"已退出"即可，
        # 不要吓唬成"中断"，免得用户以为刚才的汉化没成功。
        print("\n  已退出。")
        raise SystemExit(EXIT_CANCELLED)
    if ans == "0":
        _say_goodbye()
        raise SystemExit(0)


def main():
    global ISOLATED, SKIP_PLUGINS, USE_NPX
    args = sys.argv[1:]
    ISOLATED = "--isolated" in args
    SKIP_PLUGINS = "--skip-plugins" in args
    USE_NPX = "--use-npx" in args and not ISOLATED
    args = [a for a in args if a not in ("--isolated", "--skip-plugins", "--use-npx")]
    auto_yes = "--yes" in args or "/y" in args
    no_kill = "--no-kill" in args
    if no_kill and not IS_LINUX:
        # 这个参数依赖 POSIX 的 os.replace() 原子性：进程还开着也能换掉 app.asar。
        # Windows 上文件被占用时替换必然失败，macOS 上签名会失效，都不能免关进程。
        # 与其让用户撞上"文件被占用"的报错，不如在这里明确忽略并说明原因。
        log("--no-kill 仅在 Linux 上生效（Windows/macOS 必须先关闭应用才能替换 app.asar），本次已忽略该参数", warn=True)
        no_kill = False
    args = [a for a in args if a not in ("--yes", "/y", "--no-kill")]
    path_override = None
    if "--path" in args:
        i = args.index("--path")
        if i + 1 >= len(args) or not args[i + 1].strip() or args[i + 1].startswith("--"):
            die("--path 后必须指定目标路径，已取消。", log=False)
        path_override = args[i + 1]
        del args[i:i+2]

    cmd = args[0] if args else ""
    if len(args) > 1 or cmd.startswith("-"):
        die("无法识别命令参数。请核对命令，含空格的路径需要加双引号。", log=False)
    if ISOLATED and (not path_override or cmd not in ("apply", "restore", "status")):
        die("隔离检查需要 apply、restore 或 status，并用 --path 指向可写的测试副本。", log=False)
    # 检查更新不依赖 Antigravity 是否安装：没装软件的人也要能查新版本
    if cmd in ("update", "check-update", "u", "5"):
        cmd_check_update(auto_yes)
        return

    resources = find_resources(path_override, interactive=not cmd and sys.stdin.isatty())
    if ISOLATED:
        if IS_MAC and cmd != "status":
            die("Mac 隔离检查仅支持 status，以免对应用重新签名。", log=False)
        if not os.access(resources, os.W_OK) or not os.path.isfile(os.path.join(resources, ".agy-test-copy")):
            die("隔离模式需要可写副本，请在副本 resources 下创建 .agy-test-copy 标记。", log=False)
        log("隔离模式：仅处理指定副本，跳过用户插件、启动和进程管理。")
    elif path_override and not SKIP_PLUGINS:
        log("--path 只选择安装目录，仍会处理当前用户的插件。可加 --skip-plugins 跳过。", warn=True)

    if cmd in ("apply", "a", "1"):
        npx = check_env()
        lock = acquire_lock()
        try:
            cmd_apply(resources, npx, auto_yes, no_kill=no_kill)
        finally:
            release_lock(lock)
    elif cmd in ("restore", "r", "2"):
        lock = acquire_lock()
        try:
            cmd_restore(resources, auto_yes, no_kill=no_kill)
        finally:
            release_lock(lock)
    elif cmd in ("status", "s", "3"):
        cmd_status(resources)
    elif cmd in ("chinese-output", "chinese", "cn-output", "4"):
        cmd_chinese_output(auto_yes)
    elif cmd == "":
        while True:
            plat = "macOS" if IS_MAC else ("Windows" if IS_WIN else "Linux")
            print("=" * 62)
            print(f"  Antigravity 一键汉化 {TOOL_VERSION}（当前系统：{plat}）")
            print(f"  目标目录：{resources}")
            print("=" * 62)
            print("  [1] 一键汉化（官方更新后重新运行即可）")
            print("  [2] 恢复官方英文原版")
            print("  [3] 查看状态")
            print("  [4] AI 回复中文化（让 AI 用中文回答，可开可关）")
            print("  [5] 检查更新（查 GitHub 上有没有新版本）")

            print("  [0] 退出")
            print("  （每个操作做完会回到本菜单，可以接着做下一件事）")
            if IS_MAC:
                print("  提示：Mac 上如提示「应用已损坏」，选3 查看状态里的签名项")
            try:
                c = input("请选择：").strip()
            except (EOFError, KeyboardInterrupt):
                # 不能直接 return：退出码 0 会让 .bat 判定"全部成功"立刻关窗，
                # 用户看到的就是"随便按一下窗口就没了"。统一按中断处理。
                print("\n  已中断（Ctrl+C 或输入已关闭）。请根据上方记录或菜单 3 核对已完成的操作。")
                raise SystemExit(EXIT_CANCELLED)
            if c == "1":
                npx = check_env()
                lock = acquire_lock()
                try:
                    cmd_apply(resources, npx, auto_yes=False, no_kill=no_kill)
                finally:
                    release_lock(lock)
                menu_pause()
                continue
            if c == "2":
                lock = acquire_lock()
                try:
                    cmd_restore(resources, no_kill=no_kill)
                finally:
                    release_lock(lock)
                menu_pause()
                continue
            if c == "3":
                cmd_status(resources)
                menu_pause()
                continue
            if c == "4":
                cmd_chinese_output()
                menu_pause()
                continue
            if c == "5":
                cmd_check_update()
                menu_pause()
                continue
            if c == "0":
                _say_goodbye()
                return
            print("\n  输入无效，请重新选择（1 / 2 / 3 / 4 / 5 / 0）。")
    else:
        print(__doc__.replace("__VERSION__", TOOL_VERSION))


if __name__ == "__main__":
    # 统一兜底：用户在哪一步按 Ctrl+C、或出现没预料到的异常，
    # 都不许把 Python traceback 甩到用户脸上（那是"闪退/坏了"观感的最大来源）。
    # 一律翻译成一句人话 + 一份失败日志 + 明确的退出码。
    try:
        main()
    except SystemExit:
        raise
    except (KeyboardInterrupt, EOFError):
        print("\n  已中断（Ctrl+C 或输入已关闭）。请根据上方记录或菜单 3 核对已完成的操作。")
        sys.exit(EXIT_CANCELLED)
    except Exception as e:
        # 把最常见的 Windows 文件错误翻译成人话。技术细节仍然完整写进日志，
        # 但屏幕上不能甩 "WinError 32" 这种术语——网友看不懂，只会觉得程序坏了。
        winerr = getattr(e, "winerror", None)
        human = None
        if winerr == 32:
            human = ("文件正被其他程序占用（最常见：Antigravity 没完全退出，或杀毒软件正在扫描）。\n"
                     "  请彻底退出 Antigravity（包括右下角托盘图标）后重新运行本程序；\n"
                     "  若装了杀毒软件，等十几秒再试一次。\n"
                     "  请先用菜单 3 核对当前状态后再重试。")
        elif winerr == 5:
            human = ("没有权限修改 Antigravity 的安装目录。\n"
                     "  请右键本程序 → 选择「以管理员身份运行」，然后重试。\n"
                     "  请先用菜单 3 核对当前状态后再重试。")
        msg = human or f"程序异常终止：{type(e).__name__}: {e}"
        print(_fit_glyphs(f"[✗] {msg}"))
        _write_fail_log(traceback.format_exc())
        sys.exit(1)
