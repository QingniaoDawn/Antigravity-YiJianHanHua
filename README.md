# Antigravity 一键汉化

> Google Antigravity（Agentic IDE）**Windows / macOS / Linux** 一键汉化工具
> **23827 个翻译配置项 · 默认本地打包 · Node.js 可选 · 永久免费**

<p align="center">
  <a href="https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/QingniaoDawn/Antigravity-YiJianHanHua?label=release&color=2ea44f"></a>
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-0078d4">
  <img alt="units" src="https://img.shields.io/badge/%E7%BF%BB%E8%AF%91%E5%8D%95%E5%85%83-23827-blue">
</p>

---

## 使用 v1.24.0

> 针对 **Antigravity 2.40.0** 更新。下方链接指向 GitHub 已发布版本，请以下载文件名为准。

| 你的系统 | 下载 | 启动方式 |
|---|---|---|
| **Windows** | **[下载 Windows 版](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/releases/latest)** | 解压 → 双击 `一键汉化.bat` |
| **macOS** | **[下载 macOS 版](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/releases/latest)** | 解压 → 进入 `mac` 文件夹 → 右键 `一键汉化.command` → 选择「打开」 |
| **Linux** | **[下载 Linux 版](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/releases/latest)** | 解压 → 终端执行 `./一键汉化.sh`（已带可执行权限） |

- [历史版本与更新说明](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/releases)。下载后可按同一版本的 `SHA256SUMS.txt` 核对压缩包。
- **v1.24.0** 使用词典 1.25.0，增加 590 条精确译文、41 条动态规则和 25 条定点替换。覆盖内置浏览器、远程连接、组织权限、插件管理和工作区等。
- **注意** Windows 检测到标题程序有数字证书时不再修改它。新标题可能仍为英文。

## 这是什么

[Antigravity](https://antigravity.google) 是 Google 出品的智能体编程 IDE，界面默认英文。
本工具把常见菜单、设置、提示和部分内置插件界面翻成简体中文。

- **双击 `一键汉化.bat`（Windows）/ `一键汉化.command`（macOS）/ 运行 `一键汉化.sh`（Linux）**，按数字选功能
- 官方更新后，先查看状态，再按需要重新汉化。
- 需要还原时使用菜单 2。请保留对应版本的备份。

## 直接使用仓库里的文件（不想下载 zip 的话）

仓库根目录就是完整工具，克隆或下载源码后同样能跑：

| 你的系统 | 用哪个 | 启动方式 |
|---|---|---|
| **Windows** | 仓库根目录的 `一键汉化.bat` | 双击即用 |
| **macOS** | [`mac/`](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/tree/main/mac) 目录 | 右键 `一键汉化.command` → 选择「打开」 |
| **Linux** | 仓库根目录的 `一键汉化.sh` 或 [`linux/`](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/tree/main/linux) 目录 | 终端执行 `bash ./一键汉化.sh`（详见 [linux/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/linux/README.md)） |

三个平台共用引擎和词典。安装位置、进程识别、标题处理和签名要求各有差别。
`localize.py` 会自动识别当前系统走对应分支。

> macOS 用户请看 **[mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md)**，里面讲清了代码签名这件事，
> 以及遇到「应用已损坏」怎么办。

## 为什么选这个

| 优势 | 说明 |
|---|---|
| **词典** | 精确译文 23216 条、前缀 92 条、核心词 165 条、动态规则 280 条、菜单映射 74 条。前缀中 90 条达到当前长度要求。配置数不等于实际翻译条数。 |
| **范围** | 主界面、菜单、托盘、向导、权限弹窗及部分内置插件。各版本实际出现的文字有差异。 |
| **备份** | 还原时检查主包身份、版本和汉化标记。插件有独立备份和内容校验记录。 |
| **默认本地打包** | 内置打包器写入临时包后读回核对，再替换主包。 |
| **回复设置** | 菜单 4 可单独管理简体中文回复规则。 |
| **可自己改词典** | 词典是明文 JSON 文件，想补充或修改词条，编辑 `zh_data.json` 后重跑即可 |

## 分发与兼容说明

- 请整包解压到可写目录。Windows 从 `python` 和 `py -3` 中查找可用的 Python 3.8+。在交互窗口内，如果发现多个常用安装位置，或都找不到，可以选择序号或粘贴路径。执行前请核对目标。
- 命令行指定目标可用 `python localize.py status --path "安装目录"`，也可指定 `resources`、`app.asar`、Windows 主程序或 macOS 的 `.app`。路径有空格时请保留双引号。macOS 和 Linux 通常使用 `python3`。
- 遇到备份不匹配、文件被占用或目录只读，先保存工作、退出应用并核实安装版本和目录权限。不要拿其他版本的备份覆盖，也不要把整个工具目录加入杀毒软件例外。
- 新版汉化会在主包内记录原版 `app.asar` 的 SHA-256。还原、再次汉化前会比对备份，并核对外置文件。旧版没有完整校验值时，只能核对版本、清单和可比对的文件。首次升级时请确认 `.bak` 来自当前安装。
- 查看 CSV、笔记本和文档时，工具会跳过已识别的数据区。客户端布局变化或独立 Markdown 仍有误翻可能，核对重要数据请以原文件为准。
- 维护者可在源码根目录运行 `python -I -B tests/test_compat.py`。测试仅使用临时样本，涵盖路径选择、备份和权限分支、可执行标记、插件缺失等。面向普通用户的三个压缩包不附带测试文件。

## 使用方法

### 环境要求

> [!IMPORTANT]
> **Node.js 是可选的，不装也能汉化。**
> v1.17.1 起工具会自动识别：
> - **已安装 Node.js 18+ 且能正常启动** → 对改完的文件逐个跑 `node --check`，做**语法级**校验（最严格）
> - **未安装、版本低于 18 或无法启动** → 自动改用**结构自检**（注入块是否成对、文件是否完整），汉化照常完成
>
> v1.19.1 起「能不能启动」是**实测**的：只确认 PATH 里有这个名字不够——
> 有些机器残留着失效的 `node.cmd` 包装脚本或卸载后的执行别名，旧版会误判成可用，
> 然后**每个被修改的文件都报一次**「语法校验失败」，看着像工具坏了，其实原文件一个字节都没动。
>
> **两种情况下翻译内容完全一样**——Node.js 只负责"改完的代码语法对不对"这一步检查，
> 不参与翻译。区别只在「万一改坏了能不能当场发现」。
> **真正必需的是 Python 3.8+。**

**Windows：**

- Windows + 已安装 Antigravity（默认安装路径自动识别，装在别处可用 `--path` 指定）
- [Python](https://www.python.org/downloads/) 3.8+（安装时勾选 **Add Python to PATH**）—— **必需**
- [Node.js](https://nodejs.org) 18+ —— **可选**。装了会做语法级校验；
  未安装时用结构自检。默认使用内置打包器。

**macOS**（详见 [mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md)）：

- macOS 12+ + 已安装 Antigravity
- Python 3.8+（`brew install python`）—— **必需**
- Node.js 18+（`brew install node`）—— **可选**，同上
- **Xcode 命令行工具**（`xcode-select --install`）——提供 `codesign`/`xattr`，
  没有它汉化后 App 会打不开，主程序会在汉化前明确报错

**Linux**（详见 [linux/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/linux/README.md)）：

- Linux x86_64 + 已安装 Antigravity
- Python 3.8+（多数发行版自带；没有就用包管理器装）—— **必需**
- Node.js 18+ —— **可选**，同上
- 安装在系统目录时，写入备份和部署文件可能需要 `sudo` 或 `pkexec` 授权。

### 操作菜单

Windows 双击 `一键汉化.bat`，macOS 右键 `一键汉化.command` →「打开」，
Linux 在终端执行 `./一键汉化.sh`：

| 选项 | 功能 |
|---|---|
| `1` 一键汉化 | 检查目标、备份、处理进程、注入、校验、部署。标题和插件分别报告，macOS 还需重签。 |
| `2` 恢复英文 | 检查备份并还原。核对各项结果，菜单 4 的规则单独管理。 |
| `3` 查看状态 | 查看主包标记、版本、备份和附加项。不能据此判断所有页面的译文是否正确。 |
| `4` AI 回复中文化 | 创建简体中文回复规则，或移除与内置模板一致的规则。遇到内容不同的同名文件将保留。 |
| `5` 检查更新 | 查 GitHub 上有没有新版本；可选下载到桌面，**不会自动替换你现有的文件** |

也可以命令行调用：`python localize.py apply / restore / status / chinese-output / update`（macOS 用 `python3`）

### 关于「插件界面汉化」（会动 `~/.gemini`，请先看这段）

「智能体集群」这类**内置插件**不是网页界面，而是独立的小应用（sidecar），通过 `plugin://` 在隔离的 iframe 里加载。浏览器的同源策略让主界面的翻译引擎够不到它的文档，所以只能直接改插件自己的界面文件。

| 项目 | 说明 |
|---|---|
| **改哪里** | `~/.gemini/antigravity/builtin/plugins/<插件名>/sidecars/` 下的 HTML 与 JS |
| **备份** | 每个文件旁的 `.agyzhbak` 存放原文，`.agyzhbak.json` 记录原文与译后文件的 SHA-256 校验值。更新时可能保留带校验值后缀的历史备份。 |
| **还原** | 菜单 2 只还原可核对的译后文件。旧版缺少校验记录时，尝试用备份重做翻译并逐字节核对。遇到更新、手工编辑或冲突时保留现场，请查看提示。 |
| **改动** | 替换已知 HTML 和脚本中的界面文案。有可用 Node.js 时检查修改过的 JS 和 MJS 语法。 |

- `python localize.py apply --skip-plugins` 可跳过插件，`restore` 和 `status` 也支持这个参数。
- `--path` 只指定安装目录。普通模式仍会处理所选安装的进程和当前用户插件。
- 开发测试需准备独立、可写的副本，在副本的 `resources` 下放置空文件 `.agy-test-copy`，使用 `python localize.py apply --isolated --path "副本目录"`。这会跳过进程、用户插件、应用启动、联网打包和提权。也支持 `restore` 和 `status`，macOS 仅支持隔离查看状态。请勿在真实安装中创建测试标记。

### 关于「检查更新」

- 默认用内置打包器。菜单 5 会访问 GitHub。显式传入 `--use-npx` 时，打包可能联网获取并执行 npm 工具。
- **只查不换**：请求的是 GitHub Release 元数据（版本号、更新说明、下载链接），
  不下载执行任何远端代码。就算你选了下载，也只是把 zip 存到桌面，
  **解压和替换由你自己决定**，本工具绝不动你现有的文件。
- **下不动有退路**：可以选「只要下载链接」，自己用浏览器或下载工具下。
- **查不到不影响使用**：网络不通、被限流时只会提示一句，不会报错卡住。
- 工具只下载本仓库正式版中与系统、版本对应的压缩包。下载前核对唯一的 SHA-256 记录，下载后核对大小和内容。校验失败不保存成品，遇到同名文件不会覆盖。校验值来自同一发布页，用于核对文件完整性。

> **想让 AI 的回复也是中文？** 选 `4`。界面汉化管不了 AI 生成的内容，
> 正确做法是加一条"用简体中文回复"的全局规则（脚本已内置该功能）。

### 官方更新后怎么办

Antigravity 官方更新后界面会变回英文——这是正常现象，不是坏了。
可用菜单 3 查看状态，然后按需要选 1 重新汉化。请留意版本、备份和跳过项提示。

如果已汉化但原版备份缺失、损坏或版本不符，请通过官方安装包恢复后再操作。不要借用其他版本的备份。汉化或还原期间如检测到主包变化，工具会停止，请等官方更新结束后重新查看状态。

**macOS 特别注意**：Mac 的更新组件在安装新版前会校验「当前 App 的代码身份」，
真正替换文件时还要靠 App 内的 `ShipIt` 安装器。重签时这两处会一并处理，
日志与「查看状态」会如实显示更新能力；如果显示不可用，请从官网下载新版覆盖安装，再重新汉化。
详细机制见 [mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md#q重签名会不会影响我以后更新-antigravity)。

**可以连续操作**：每个操作做完会停一下让你看结果，按回车就回到主菜单，接着选下一项即可
（比如先「查看状态」再「一键汉化」，或者「汉化 → 恢复英文 → 再汉化」）。
窗口不会自己关掉；要关闭请点右上角的 ×，或者选 `0` 退出。
（macOS 上重签名也会一并重新完成）

## 汉化覆盖范围

- **网页界面**：侧边栏、对话流、设置页面、模型与用量、MCP 管理、权限沙盒、插件中心、远程控制、会话历史、IDE 面板（VS Code 侧词条）等
- **原生菜单**：顶部菜单栏（文件/编辑/视图/分屏/WSL 等 74 条）
- **原生右键菜单**：对话列表、消息气泡、选中文字、标签页，以及内置浏览器弹窗的剪切/复制/粘贴/全选/连接信息
- **系统托盘**：右键菜单、智能体运行计数
- **系统弹窗**：退出确认、更新检查、工作区选择、WSL 提示、连接信息安全提示等
- **安装向导**：欢迎页文案
- **权限确认弹窗**：一直允许 / 仅允许一次 / 拒绝 / 跳过 等全套按钮
- **新标题**仅在满足补丁条件时尝试修改生成提示，详见下文。
- **提示文案**：placeholder / title / 悬浮提示（`aria-label` 刻意不翻——宿主拿它当稳定标识，翻了会让「取消」按钮误提交）

> 上表中 WSL 相关的 3 处弹窗是 **Windows 专属**，macOS 与 Linux 版本没有 WSL，
> 因此那几处在 Mac / Linux 上不会命中（脚本会明确说明"属正常现象"，不会报错）。
> 其余词条三平台通用。详见 [mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md#与-windows-版的两点客观差异不是缺陷)。

### 版本适配

| 版本 | 本次核验范围 |
|---|---|
| 2.40.0 | Windows 安装副本的汉化、重新打包、重复运行、还原和插件副本测试。另在 Chrome 和 Edge 测试页面片段。 |
| 2.38.0 | 已解包样本的注入、语法及结构复查，前端样本词典对照。 |
| 其他 | 未在本轮逐版复测。官方界面或文件结构变化可能影响汉化。 |

本次未在真实 Antigravity 窗口完成逐页交互验收，也未实测 macOS 和 Linux 的安装、签名或升级。

### 刻意保留英文的内容（设计共识，不是遗漏）

| 内容 | 原因 |
|---|---|
| 模型名（Gemini、Claude 等） | 产品名，翻译会造成识别混乱 |
| 个别受控下拉选项 | 翻译会导致组件状态失配、界面卡死，以"能用"优先 |
| 代码与代码块 | 程序代码不该被翻译 |
| 输入文字 | 保留编辑内容，输入框的占位提示可以翻译。 |
| 会话标题 / 项目名 / 侧问标签 | 这些是**你自己起的名字**（双击即可改名），翻译等于改你的数据；窗口标题同理，保持你原本写的语言。注意这条只管「翻译」，不管「生成」——模型新生成的标题走另一条路，见下一节 |

### 新标题的处理

- 会话和章节命名有单独的提示词。修改会影响新生成的标题，不会批量修改旧标题。
- Windows 检测到 `resources/bin/language_server.exe` 带证书或无法判断文件格式时，保留原文件。修改签名覆盖的内容会破坏签名，等长替换也一样。若旧工具已经改过，请先检查状态，必要时还原或重新安装官方版。
- 其他适用情况会先备份，再尝试等长替换。备份名是在实际文件名后追加 `.bak`。Windows 和 Linux 还原时核对除提示词之外的内容，遇到不匹配会跳过。macOS 还需重新签名，不能由此恢复 Google 原签名。

## 自定义词典

所有词条都在 **`zh_data.json`** 一个文件里（明文 JSON）。想补充词条、改译法，直接编辑后重跑启动器即可，脚本会剥离旧翻译重新注入，不怕重复。

## 文件说明

| 文件 | 作用 |
|---|---|
| `一键汉化.bat` | Windows 双击入口（自动找 Python） |
| `localize.py` | 主程序：备份/注入/校验（node --check 或结构自检）/打包/部署/恢复/防并发/（macOS）代码签名重签 全流水线 |
| `engine.js` | 界面翻译引擎（注入到 Antigravity 内部运行） |
| `zh_data.json` | 词典数据（**23827 个翻译配置项**，另含 178 条插件规则，含旧版文案；想补充词条改这个文件后重跑即可） |
| `mac/一键汉化.command` | macOS 双击入口（自动找 Python3 / codesign；Node.js 有就用、没有也行） |
| `mac/README.md` | macOS 专属说明与故障排查 |
| `一键汉化.sh` | Linux 终端入口（自动找 Python3；Node.js 有就用、没有也行） |
| `linux/README.md` | Linux 专属说明（路径探测、提权、`--no-kill` 热替换） |
| `赞赏码.jpg` | 打赏码（自愿打赏，不影响任何功能） |

## 注意事项

1. **来源与权限**。本工具会修改安装文件。遇到安全软件告警请先核对来源和内容。
2. **提前保存工作**。汉化和还原可能关闭所选安装的进程。
3. **保留备份**。不要删除 `app.asar.bak`、标题程序备份及插件备份与记录。
4. **更新后复核**。未命中、权限不足或签名检查失败时，请按提示处理。
5. **支持 Windows、macOS 与 Linux**：Linux 版已补齐 `/proc/<pid>/exe` 精确进程识别、POSIX 原子热替换（`--no-kill`）、多安装路径自动探测与 `sudo`/`pkexec` 提权支持（详见 [linux/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/linux/README.md)）。
6. **macOS 额外说明**：Mac 会对 `.app` 做代码签名，改包必然导致签名失效，
   本工具已在汉化/还原后自动重新签名（保留 Electron 运行必需的 entitlements），
   并写入稳定的代码身份，让官方应用内更新不被 Squirrel 拒绝
   （是否写入成功会在日志里明确显示，见 [mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md)）。
   若弹出管理员密码框属正常流程；万一提示"应用已损坏"，见
   [mac/README.md](https://github.com/QingniaoDawn/Antigravity-YiJianHanHua/blob/main/mac/README.md#q汉化完提示应用已损坏无法打开) 的一键修复命令。
7. **本工具属于非官方第三方魔改**：介意"改动软件本体"的用户请勿使用；使用即表示了解并接受这一点。
8. **认准唯一下载渠道**：请只从本仓库 Release 页下载，其他渠道的打包可能被动手脚。
9. **解压路径别太深**：Windows 传统路径上限约 260 个字符，
   若把工具解压到类似 `D:\工作资料\编程工具\汉化\...` 这样的深层目录，
   可能因路径过长无法启动。**建议解压到 `D:\汉化工具\` 或桌面等较浅的位置。**
   这是 Windows 系统的限制，与本工具无关。
10. **双击 `一键汉化.bat` 满屏"不是内部或外部命令"**：这是批处理文件被存成了
   Unix 换行（LF）导致的，cmd 解析不了。v1.8 已把 `.bat` 改成 Windows 换行（CRLF），
   并把所有多行 `if (...)` 块改成单行 `goto`，以后再被编辑器存成 LF 也不会整段崩掉。
   若入口脚本被编辑器改过，请重新解压完整安装包。

## 常见问题

**Q：双击 `一键汉化.bat`，窗口一闪就没了 / 按任意键就闪退？**

v1.12 起的包不会再静默关窗：无论成功、出错还是中途取消，窗口都会停住并写明原因。
如果你手上是旧包，或者新版仍然遇到，按这个顺序查：

1. **先看窗口最底部有没有停住不动**。有，说明脚本已经跑完了，
   窗口是在等你按键确认，不是崩溃——往上翻就能看到它做了什么。
2. 检查 `hanhua_error_log.txt`。分享前请清除账号、路径、密钥及其他敏感信息，仅提供排查需要的部分。
3. **想看完整报错**：在文件夹空白处按住 Shift 右键 →「在此处打开 PowerShell 窗口」，
   执行 `python localize.py`（找不到 python 就换 `py -3 localize.py`）。

> 注意：锁冲突（重复双击）和"你主动取消"不会生成这个日志，别去找它。

最常见的三个原因：

- 没装 Python，或安装时没勾 **Add Python to PATH**；
- Python 版本低于 3.8；
- 杀毒软件拦截了脚本（见「注意事项」第 1 条）。

> **Node.js 不在其中**：从 v1.17.1 起它已经是可选项，缺了不会中止，
> 工具会自动改用内置结构自检继续完成汉化。

> **启动脚本为什么是英文？**
> `一键汉化.bat` 刻意保持纯 ASCII，一行中文都不放。原因是 cmd 会按**控制台代码页**
> 解码 bat 文件：在英文版 Windows（代码页 437）下，GBK 汉字的第二个字节可能正好是
> `|` 或 `^`，cmd 会把它当管道/转义符，把整行截断后把后半截当命令执行——
> 实测会出现一堆 `xxx is not recognized as an internal or external command`。
> 批处理只负责启动，中文提示由 Python 输出。不同终端的字体、重定向和编码会影响显示，遇到乱码可在 Windows 终端中重试。

**Q：双击报 `'xxx' 不是内部或外部命令`？**
批处理文件被换行搞坏了（见「注意事项」第 10 条）。用最新版的包，
别用第三方编辑器改过 bat。

**Q：汉化完了界面还是英文？**
先跑选项 `3` 看状态是不是"已汉化"，再确认完全退出 Antigravity（含托盘图标）后重新打开。
运行时 DOM 翻译依赖界面加载完成，第一次打开稍等 1～2 秒。

**Q：旧版打包时报 npm 权限错误怎么办？**

本版默认使用内置打包器。请先去掉 `--use-npx`，使用默认方式重试。

## 文件与网络范围

- 主包、标题程序、用户目录内的插件和中文回复规则分别处理。主包成功不代表其他项都成功。
- 默认打包不调用 npx。检查更新和显式指定 npx 可能联网。应用本身和系统组件的网络行为由各自控制。
- 程序会使用临时目录、锁文件、备份和错误日志。macOS 还需处理重签及修复脚本。
- 文件替换分步执行。中途中断后先查看状态，必要时使用匹配的备份还原或重新安装官方版。

## 免责声明

1. 本工具为**独立第三方工具**，与 Google、Antigravity 官方没有任何关联，也未经官方认可。
2. 本工具按"现状"提供，**不附带任何明示或默示的担保**。因使用或无法使用本工具导致的任何问题（包括但不限于软件异常、数据丢失、需要重装软件、**账号或服务受限等后果**），均由使用者自行承担。
3. 是否使用由你决定——修改软件本体属于个人学习研究行为，请自行评估风险并遵守当地法律法规及软件服务条款。
4. 请通过本仓库官方 Release 页获取本工具，从其他渠道获取的副本安全性与本作者无关。

## 支持作者

本工具**永久免费**。如果它确实帮到了你，欢迎扫码打赏，金额随意。

**打赏完全是自愿的**——不打赏也能正常使用全部功能，没有任何区别，
不会弹窗、不会提示、不会限制任何功能。

<img src="赞赏码.jpg" alt="赞赏码" width="260" />

## 免费声明

本工具**永久免费**，不设付费版、不设会员，打赏为自愿行为而非使用条件。

**任何收费售卖本工具的行为都是倒卖，请拒绝并向平台举报；不幸付费购买的，可向售卖者要求退款。**

## 版权与授权

Copyright (c) 2026 青鸟（QingniaoDawn）· 详见 [LICENSE](LICENSE)

- 允许个人学习、自用，以及在**完整保留本声明和作者署名**的前提下免费分享原包
- **禁止商用、倒卖、收费分发**，禁止去除署名或冒充原创
