// 从项目根目录执行 node tests/test_engine.cjs。只检查翻译函数，不模拟浏览器页面。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, '..', name), 'utf8');
const dictionary = read('zh_data.json');
const data = JSON.parse(dictionary);
const source = read('engine.js').replace('/*__AGY_ZH_DATA__*/ {}', () => dictionary);
const window = {};
vm.runInNewContext(source, {window, document: {readyState: 'loading', addEventListener() {}}});
const api = window.__AGY_ZH_DEBUG__;
assert.equal(api.stats().regexRules, data.regex.length);
assert.equal(api.version, source.match(/\bv(\d+\.\d+\.\d+)\s*\n/)[1]);
const samples = [
    ["Settings - Voice", "设置 - 语音"],
    ["Settings - Keyboard Shortcuts", "设置 - 快捷键"],
    ["Settings - Models & Usage", "设置 - 模型与用量"],
    ["Settings - Workspace Agent", "设置 - 工作区智能体"],
    ["Gemini 4 Neon Weekly Limit", "Gemini 4 Neon 每周限额"],
    ["The agent always asks for review.", "智能体每次都会请求审核。"],
    ["Introducing Gemini Helium\n\nThe next evolution of Gemini models for efficient, fast tasks.", "Gemini Helium 全新登场\n\n新一代 Gemini 模型，更快、更高效地完成任务。"],
    ["Carbon that may offload routine steps to Helium. Same Carbon-level quality, fewer tokens used", "Carbon 可将常规步骤交给 Helium 执行，在保持 Carbon 输出质量的同时减少 Token 消耗"],
    ["Updated yesterday", "Updated yesterday"],
    ["Gemini Helium", "Gemini Helium"],
    ["Gemini 4 Neon", "Gemini 4 Neon"],
    ["The precursor to Helium for speed and efficiency", "Helium 的前代模型，注重速度和效率"],
    ["Best of N Models", "N 选一模式的候选模型"],
    ["Offloads routine steps to a faster executor. Same quality, fewer tokens used.", "将常规步骤交给更快的执行器，在保持质量的同时减少 Token 消耗。"],
    ["Not available on your plan", "当前套餐不支持"],
    ["Higher limits on AI Pro", "AI Pro 提供更高的用量限额"],
    ["Higher limits on AI Ultra", "AI Ultra 提供更高的用量限额"],
    ["Start paid Pro for Argon & Neon", "开通付费 Pro 即可使用 Argon 和 Neon"],
    ["Upgrade for highest rate limits", "升级以获得最高的请求速率上限"],
    ["For speed and efficiency in execution tasks", "执行任务时注重速度和效率"],
    ["New", "新建"],
    ["Gemini Neon Extra High", "Gemini Neon Extra High"],
    ["The precursor to Helium for speed\nand efficiency", "Helium 的前代模型，注重速度和效率"],
    ["Run commands in sandbox; ask before sensitive operations.", "在沙箱中运行命令，执行敏感操作前询问。"],
    ["No projects", "暂无项目"],
    ["No workspaces", "暂无工作区"],
    ["No open threads", "暂无未关闭的讨论串"],
    ["You’re in control", "当前由你控制"],
    ["No Save projects", "暂无 Save 项目"],
    ["No Demo workspaces", "暂无 Demo 工作区"],
    ["Plugins environment: Save", "插件环境：Save"],
    ["Plugins environment: Beta (Offline)", "插件环境：Beta（离线）"],
    ["Plugins in Save", "“Save”中的插件"],
    ["Share in Demo", "在 Demo 中分享"],
    ["Open in Save", "在 Save 中打开"],
    ["Delete in Demo", "在 Demo 中删除"],
    ["See Help: https://example.com/save", "请参阅 Help：https://example.com/save"],
    ["Commit 9a8be51", "提交 9a8be51"],
    ["0:20 of 1:35", "已播放 0:20，共 1:35"],
    ["Up 2h 3m", "已运行 2h 3m"],
    ["https://example.com says", "https://example.com 提示"],
    [", from Save", "，来自 Save"],
    ["Demo in Save, always on.", "Demo（在 Save 中），始终开启。"],
    ["Demo, always on.", "Demo，始终开启。"],
    ["example:\nnpm ci", "示例：\nnpm ci"],
    ['Generation Steps (12)', '生成步骤（12 步）'],
    ['Live preview unavailable · Connection lost', '实时预览不可用 · 连接已断开'],
    ['Waiting for your input: Demo', '正在等待你输入：Demo'],
    ['Connected to staging.example.com', '已连接到 staging.example.com'],
    ['Required to save: title', '保存所需：标题'],
    ['Required to save: unique title, trigger, Demo', '保存所需：唯一标题、触发方式、Demo'],
    ['From workflow: Deploy', '来自工作流：Deploy'],
    ['Preview unavailable — Network error', '无法预览：网络错误'],
    ['Not referenced by any feature (2)', '未被任何功能引用（2）'],
    ['Choose model for Planning', '为规划模式选择模型'],
    ['Choose model for Test 1m $&', '为“Test 1m $&”选择模型'],
    ['Managed by the Save plugin', '由插件“Save”管理'],
    ['Managed by the Save automation', '由自动化任务“Save”管理'],
    ['Failed to fetch', 'Failed to fetch'],
    ['Precondition check failed', 'Precondition check failed'],
    ['Token', 'Token'],
    ['Model unavailable, retrying in 8s (attempt 2/5)', '模型不可用，8 秒后重试（第 2 次，共 5 次）'],
    ['81% of the context window used', '已使用上下文窗口的 81%'],
    ['Move this conversation to "May 5 $&"?', '要将此对话移至“May 5 $&”吗？'],
    ['Proceed to abc.example (unsafe)', '继续访问 abc.example（不安全）'],
    ['Open video 2 of 8, Save.mp4, 6 more', '打开第 2 个视频，共 8 个，Save.mp4，另有 6 个'],
    ['Checkpoint #7 (Steps 2–4) (Intent Only)', '检查点 #7（步骤 2 至 4）（仅记录意图）'],
    ['Hook will only trigger if the tool name matches Read or Write.', '仅当工具名称匹配 Read 或 Write 时才触发钩子。'],
    ['Restarted "Build May 5-1m".', '已重新启动“Build May 5-1m”。'],
    ['This plugin in May 5 may have looser code review. Review its contents before adding the bundle.',
        'May 5 中的这个插件可能未经过严格的代码审核。添加插件包前，请先检查插件内容。'],
    ['Open May 5-1m.txt', '打开 May 5-1m.txt'],
    ['View Save.pdf', '查看 Save.pdf'],
    ['Remove Ctrl+1m.txt', '移除 Ctrl+1m.txt'],
    ['Command: sleep 1m', '命令：sleep 1m'],
    ['Open https://example.com/1m', '打开 https://example.com/1m'],
    ['27 skills uploaded to Remote', '已向远程环境上传 27 项技能'],
    ['My Skill uploaded to Remote', '已将 My Skill 上传到远程环境'],
    ['Error restarting MCP server: busy', '重启 MCP 服务器出错：busy'],
    ['Are you sure you want to delete the workspace Save?', '确定要删除工作区 Save 吗？'],
    ['Open image preview 1 of 2, 3 more', '打开图片预览（第 1 张，共 2 张），另有 3 张'],
    ['Failed to save project settings: 403', '保存项目设置失败：403'],
    ['An embedded page at https://example.com wants to connect to a USB device', '来自 https://example.com 的嵌入页面请求连接 USB 设备'],
    ['A personal skill named ', '已存在名为 '],
    [' already exists. Replace it with the selected folder?', ' 的个人技能。是否用所选文件夹替换它？'],
    ['Tokens:', 'Tokens：'],
    ['Running for 1m23s', '已运行 1分23秒'],
    ['Select project, current: No Project', '选择项目，当前：无项目'],
    ['Resets in 2d 3h', '将在 2 天 3 小时后重置'],
    ['Resets in <1m', '将在不足 1 分后重置'],
    ['System', '跟随系统'],
    ['Show tool arguments', '显示工具参数'],
    ['Needs review', '待审核'],
    ['Refresh plan and quota', '刷新套餐和配额'],
    ['Device unpaired.', '已取消设备配对。'],
    ['Expires in 3:07', '3:07 后过期'],
    ['10-digit pairing code', '10 位配对码'],
    ['23 remote devices connected to this computer.', '已有 23 台远程设备连接到此电脑。'],
    ['May 5-1m connected to this computer.', 'May 5-1m 已连接到此电脑。'],
    ['Using computer · Task Manager · Thinking (3s)…', '正在使用计算机 · Task Manager · 正在思考（3 秒）…'],
    ['1 auto-updated plugin needs setup', '有 1 个自动更新的插件需要设置'],
    ['Updated 3 plugins', '已更新 3 个插件'],
    ['Requesting permission to run (unsandboxed) build --timeout 1m', '正在请求在沙箱外运行 build --timeout 1m 的权限'],
    ['Zipping May 5 $&…', '正在压缩 May 5 $&…'],
    ['Zoom 125%, reset to fit', '缩放比例 125%，点击恢复适合窗口的大小'],
    ['Admin', 'Admin'],
    ['Member', 'Member'],
    ['https://example.com/privacy', 'https://example.com/privacy'],
    ['example:\nnpm ci && npm run build', '示例：\nnpm ci && npm run build']
];
for (const [input, expected] of samples) {
    assert.equal(api.translate(input), expected);
    assert.equal(api.translate(expected), expected);
}
const menu = api.translateLabel('Open May 5-1m.txt');
assert.equal(menu, '打开 May 5-1m.txt');
assert.equal(api.translateLabel(menu), menu);
assert.equal(api.translateLabel('May 5-1m.txt'), 'May 5-1m.txt');
assert.equal(api.translateLabel('Configure Save'), '配置 Save');
assert.equal(api.translateLabel('Apply May 5-1m.txt'), '应用 May 5-1m.txt');
assert.equal(api.translateLabel('Toggle 设置 DevTools'), 'Toggle 设置 DevTools');
console.log(samples.length, 'translation samples passed');
