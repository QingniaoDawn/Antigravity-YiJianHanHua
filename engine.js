// =============================================================================
// Antigravity 一键汉化引擎 v1.15.6
// 设计要点：
//   - 纯 Web API（无 require/network），preload 沙箱环境可用
//   - 多级瀑布翻译管道 + O(1) 缓存
//   - 输入框、代码区及对话内容保护
//   - 微任务批量调度 + 防重入锁 + 熔断器（杜绝 CPU 风暴）
//   - Shadow DOM 穿透 + SPA 路由 + 焦点恢复全生命周期兜底
//   - 改写宿主全局 API 的每一处都包 try/catch：引擎自身出错绝不允许外溢成
//     宿主的故障（这是 v1.9 修的关键点，见 attachShadow / title / observer 回调）
// =============================================================================
;(function () {
    'use strict';
    if (typeof window === 'undefined' || typeof document === 'undefined') return;
    if (window.__AGY_ZH_ACTIVE__) return; // 防重复挂载
    window.__AGY_ZH_ACTIVE__ = true;

    // ---------------- 1. 词典数据（由部署脚本注入） ----------------
    var DATA = /*__AGY_ZH_DATA__*/ {};
    var DICT = Object.assign(Object.create(null), DATA.exact || {});
    var PREFIX_RULES = DATA.prefix || {};
    var CORE = DATA.core || {};
    var REGEX_RULES = [];
    // verbatim 规则中的捕获值是原始路径、应用名、编号等，不进行日期、时长或键名转换。
    var literalRules = new Map();
    var literalCount = 0;
    // 短操作词只用于按钮等控件。宽泛的动态文案优先让旧版完整句式匹配。
    var controlRules = new Map(), fallbackRules = new Map();
    var EXEMPT = DATA.exempt || [];
    var MENTION_CATEGORIES = new Set();
    var i, k;
    for (i = 0; i < (DATA.regex || []).length; i++) {
        try {
            var spec = DATA.regex[i];
            var rule = { re: new RegExp(spec.pattern), rp: spec.replacement, contains: spec.contains, shortcut: spec.shortcut };
            if (spec.verbatim) {
                // 只给首字符确定的规则建索引，通用组最后匹配。
                var initial = /^\^([a-zA-Z])/.exec(spec.pattern);
                var group = initial ? initial[1] : '';
                var target = spec.control ? controlRules : spec.fallback ? fallbackRules : literalRules;
                if (!target.has(group)) target.set(group, []);
                target.get(group).push(rule);
                literalCount++;
            } else {
                // 仅过滤能证明首字母固定的规则，含分支、可选首字母的规则留在通用组。
                var fixed = /^\^([a-zA-Z])(?![?*{])/.exec(spec.pattern);
                rule.initial = fixed && !spec.pattern.includes('|') ? fixed[1] : '';
                // 仅对必需的数字捕获组分组，可能为空或有其他分支的规则不动。
                if (spec.pattern.startsWith('^(\\d+)') && !/[?*{]/.test(spec.pattern[6]) &&
                    !spec.pattern.includes('|')) rule.initial = '0';
                REGEX_RULES.push(rule);
            }
        } catch (e) { /* 单条非法不拖垮引擎 */ }
    }
    var rawCats = DATA.mentionCategories || [];
    for (i = 0; i < rawCats.length; i++) MENTION_CATEGORIES.add(rawCats[i]);
    // 含中文的分类名也加入白名单（首次翻译后菜单项会变成中文，需再次命中）
    MENTION_CATEGORIES.forEach(function (c) {
        var zh = DICT[c];
        if (zh) MENTION_CATEGORIES.add(zh);
    });

    // ---------------- 2. 查找索引（预构建，全部 O(1)） ----------------
    // 英文动作词开头的历史混合译文再次扫描时，不要误作新的控件。
    var mixedOutputs = new Set();
    var lowerDict = new Map();
    var normDict = new Map();
    function normalizeSpace(s) { return s.replace(/\s+/g, ' '); }
    for (k in DICT) {
        var lk = k.toLowerCase();
        if (controlRules.has(DICT[k][0]) && /[\u4e00-\u9fff]/.test(DICT[k])) mixedOutputs.add(DICT[k]);
        // 部分界面把链接、名称拆到独立节点，前后空格由 translateString 保留。
        // 只为带边缘空白的旧词条补别名，显式的整词仍然优先。
        if (k !== k.trim() && k.trim() && !DICT[k.trim()]) {
            DICT[k.trim()] = DICT[k].trim();
        }
        if (!lowerDict.has(lk)) lowerDict.set(lk, DICT[k]);
        var nk = normalizeSpace(lk);
        if (!normDict.has(nk)) normDict.set(nk, DICT[k]);
    }
    // 前缀规则：按 key 长度降序（长前缀优先），且只保留足够长的（防误伤）
    var prefixList = [];
    for (k in PREFIX_RULES) {
        if (k.length >= 16) prefixList.push([k, PREFIX_RULES[k]]);
    }
    prefixList.sort(function (a, b) { return b[0].length - a[0].length; });
    // 核心词联合正则（长词优先）
    function escRe(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
    var coreKeys = Object.keys(CORE).sort(function (a, b) { return b.length - a.length; });
    var CORE_UNION = coreKeys.length
        ? new RegExp('\\b(' + coreKeys.map(escRe).join('|') + ')\\b', 'gi') : null;

    var stringCache = new Map();
    var MAX_CACHE = 6000;
    function cacheGet(t) { return stringCache.get(t); }
    function cachePut(t, v) { if (stringCache.size < MAX_CACHE) stringCache.set(t, v); }

    var CJK_RE = /[\u4e00-\u9fff]/;
    var LETTER_RE = /[a-zA-Z]/;
    // 英文月份归一化：译文里残留的英文日期要转成中文日期。
    // v1.10 起支持「完整月份名」与「Month D, YYYY」两种形态——模型公告里
    // 会出现 "starting on November 2, 2026"，只认 Oct 5 这种缩写会漏。
    var MONTH_NUM = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6,
        jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };
    var MONTH_ALT = '(January|February|March|April|May|June|July|August|September|October|November|December' +
        '|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)';
    var DATE_MDY_RE = new RegExp('\\b' + MONTH_ALT + '\\.?\\s+(\\d{1,2}),\\s*(\\d{4})\\b', 'g');
    var DATE_MD_RE = new RegExp('\\b' + MONTH_ALT + '\\.?\\s+(\\d{1,2})\\b', 'g');

    // 时长归一化：配额提示里的 "3h54m47s" 要变成「3小时54分47秒」。
    // 只在「确实被词典翻译过、且已含中文」的短文本里跑（见 translateString 的
    // 恒等短路），避免动到模型正文/代码/标识符。
    //
    // 单字母单位必须**区分大小写**（/i 会带来一条真实事故：模型正文里的
    // 「支持 1M 上下文」被 `(\d+)m` 当成 1 分钟，显示成「支持 1分 上下文」，
    // 网友反馈的「1M 变 1分」就是这条规则。同理 "$5M" 会被改成 "$5分"）。
    var DUR_RULES = [
        // 组合长格式优先：「4 days, 12 hours」→「4 天 12 小时」（顺带吃掉中间的逗号）。
        [/(\d+)\s*days?\s*,\s*(\d+)\s*hours?/gi, function (m, a, b) { return a + '天' + b + '小时'; }],
        [/(\d+)\s*hours?\s*,\s*(\d+)\s*minutes?/gi, function (m, a, b) { return a + '小时' + b + '分'; }],
        [/(\d+)\s*minutes?\s*,\s*(\d+)\s*seconds?/gi, function (m, a, b) { return a + '分' + b + '秒'; }],
        // 长格式单位："4 days, 12 hours" → 「4 天，12 小时」。放最前面，避免被下面的
        // 短格式规则按单字母误判。
        [/(\d+)\s*weeks?\b/gi, function (m, a) { return a + '周'; }],
        [/(\d+)\s*days?\b/gi, function (m, a) { return a + '天'; }],
        [/(\d+)\s*hours?\b/gi, function (m, a) { return a + '小时'; }],
        [/(\d+)\s*minutes?\b/gi, function (m, a) { return a + '分'; }],
        [/(\d+)\s*seconds?\b/gi, function (m, a) { return a + '秒'; }],
        [/(\d+)\s*h\s*(\d+)\s*m\s*(\d+)\s*s/g, function (m, a, b, c) { return a + '小时' + b + '分' + c + '秒'; }],
        [/(\d+)\s*h\s*(\d+)\s*m/g, function (m, a, b) { return a + '小时' + b + '分'; }],
        [/(\d+)\s*m\s*(\d+)\s*s/g, function (m, a, b) { return a + '分' + b + '秒'; }],
        [/(\d+)\s*h(?![A-Za-z])/g, function (m, a) { return a + '小时'; }],
        [/(\d+)\s*m(?![A-Za-z])/g, function (m, a) { return a + '分'; }],
        [/(\d+)\s*s(?![A-Za-z])/g, function (m, a) { return a + '秒'; }]
    ];

    function normalizeDurations(s) {
        if (!s || s.length > 120 || !CJK_RE.test(s)) return s;
        for (var i = 0; i < DUR_RULES.length; i++) {
            s = s.replace(DUR_RULES[i][0], DUR_RULES[i][1]);
        }
        return s;
    }

    function monthNum(name) {
        if (!name) return 0;
        return MONTH_NUM[name.slice(0, 3).toLowerCase()] || 0;
    }

    // 只在「已经含中文」的译文里做归一：英文原文原样保留，避免把正文里的
    // 英文日期（例如代码片段 or 产品名）改坏。
    function normalizeDates(s) {
        if (!s || s.length > 240 || !CJK_RE.test(s) || !LETTER_RE.test(s)) return s;
        s = s.replace(DATE_MDY_RE, function (all, mon, day, year) {
            var n = monthNum(mon);
            return n ? year + '年' + n + '月' + parseInt(day, 10) + '日' : all;
        });
        s = s.replace(DATE_MD_RE, function (all, mon, day) {
            var n = monthNum(mon);
            return n ? n + '月' + parseInt(day, 10) + '日' : all;
        });
        return s;
    }

    // 独立成节点的英文标点 → 中文标点。
    // 为什么需要：页面文案大量由 JSX 分段拼接（如 "…Learn more" + "."），标点会单独成为一个
    // 文本节点；下面的 LETTER_RE 门槛会把纯标点直接放行，于是中文句子里残留英文句号。
    // 用对象查表是 O(1)，不引入正则开销；按键不存在时几乎无成本。
    var PUNCT_MAP = { '.': '。', ',': '，', ';': '；', ':': '：', '?': '？', '!': '！' };

    // ---------------- 3. 翻译管道（多级瀑布，逐级短路） ----------------
    function matchLiteralGroup(t, group, index) {
        var rows = (index || literalRules).get(group);
        if (rows) for (var j = 0; j < rows.length; j++) {
            if (rows[j].contains && !t.includes(rows[j].contains)) continue;
            if (rows[j].re.test(t)) {
                var out = t.replace(rows[j].re, rows[j].rp);
                return rows[j].shortcut ? fixMacKeys(out) : out;
            }
        }
    }

    var fileActions = {
        Open: '打开', View: '查看', Remove: '移除', Cancel: '取消', Preview: '预览',
        Download: '下载', Editing: '正在编辑', Reading: '正在读取', Uploading: '正在上传',
        Before: '更改前', After: '更改后', 'Artifact image': '产物图片',
        'Image:': '图片：', 'Chrome:': 'Chrome:'
    };
    function literalTranslation(t) {
        if (DICT[t] || t.length > 2048 || !literalCount) return;
        for (var j = 0; j < EXEMPT.length; j++) if (t.indexOf(EXEMPT[j]) !== -1) return;
        // 保存提示中的字段来自客户端表单校验，未知字段保留原文。
        if (t.startsWith('Required to save: ')) {
            var fields = t.slice('Required to save: '.length).split(', ');
            return '保存所需：' + fields.map(function (field) {
                return /^(?:title|name|unique title|unique name|trigger|project|model|time)$/.test(field)
                    ? lowerDict.get(field) || field : field;
            }).join('、');
        }
        var direct = matchLiteralGroup(t, t[0]) || matchLiteralGroup(t, '');
        if (direct) return direct;
        // 文件名中的月份、时长、空格、扩展名及快捷键样式均按原文显示。
        var file = /^(Open|View|Remove|Cancel|Preview|Download|Editing|Reading|Uploading|Before|After|Artifact image|Image:|Chrome:) ((?:https?:\/\/\S+|.{1,768}\.[a-zA-Z0-9]{1,16}))$/.exec(t);
        if (file) return fileActions[file[1]] + ' ' + file[2];
    }

    function secondaryTranslation(t, index) {
        if (t.length > 2048 || !index.size || mixedOutputs.has(t)) return;
        return matchLiteralGroup(t, t[0], index) ||
            (CJK_RE.test(t) ? undefined : matchLiteralGroup(t, '', index));
    }

    // 模型服务可把强度和名称放在同一节点。仅在模型界面识别末尾的已知档位。
    var effortWords = {none:'无', minimal:'极低', low:'低', medium:'中', high:'高',
        extra:'超高', 'extra high':'超高', xhigh:'超高', max:'最高'};
    function effortLabel(s) {
        var key = normalizeSpace(s.toLowerCase());
        return Object.prototype.hasOwnProperty.call(effortWords, key) ? effortWords[key] : undefined;
    }
    function modelText(t, el) {
        var id = el.getAttribute('data-testid') || '';
        // 模式按钮显示「模型 · 档位」，输入栏则显示「模式 · 模型」。
        if (t.includes(' · ')) {
            var cut = t.lastIndexOf(' · ');
            if (id === 'model-selector-trigger-label') {
                var mode = /^(Planning|Fast) · (.+)$/.exec(t);
                if (mode) return (mode[1] === 'Planning' ? '规划' : '快速') + ' · ' + mode[2];
            } else if (el.parentElement && el.parentElement.getAttribute('data-testid') === 'model-selector-mode-pill' &&
                       el.classList.contains('truncate') && cut > 0) {
                var level = effortLabel(t.slice(cut + 3));
                if (level) return t.slice(0, cut + 3) + level;
            }
        }
        if (id === 'model-selector-effort-option' || id === 'model-selector-picker-effort-pill' ||
            id === 'orchestrator-picker-effort') return effortLabel(t);
        if (id === 'model-selector-orchestrator-model' ||
            (el.parentElement && el.parentElement.getAttribute('data-testid') === 'model-selector-trigger-label' &&
             el.classList.contains('opacity-70'))) {
            // 保留模型名称、版本和上下文窗口的原文，避免全局替换 High、Max 等名称。
            var part = /^((?:Gemini|Claude|GPT|Grok|DeepSeek|Qwen|OpenAI)[- ][^()\n]{1,120}?)\s+(\(?)(extra\s+high|xhigh|extra|high|medium|low|minimal|none|max)(\)?)(\s+·\s+.+)?$/i.exec(t);
            if (!part && id !== 'model-selector-orchestrator-model') {
                var suffix = /^(extra\s+high|xhigh|extra|high|medium|low|minimal|none|max)(\s+·\s+.+)?$/i.exec(t);
                if (suffix) return effortLabel(suffix[1]) + (suffix[2] || '');
            }
            if (part && !!part[2] === !!part[4]) return part[1] + ' ' + part[2] + effortLabel(part[3]) + part[4] + (part[5] || '');
        }
        if (el.previousElementSibling && el.previousElementSibling.getAttribute('data-testid') === 'model-selector-row-label' &&
            el.closest('[data-testid="model-selector-picker-row"]')) {
            var pair = t.split(/\s*–\s*/);
            if (pair.length === 2 && effortLabel(pair[0]) && effortLabel(pair[1])) {
                return effortLabel(pair[0]) + '至' + effortLabel(pair[1]);
            }
        }
        if (el.parentElement && el.parentElement.getAttribute('data-testid') === 'model-selector-picker-quota') {
            var percent = /^(\d{1,3}(?:[.,]\d+)?)[\s\u202f]*% left$/.exec(t);
            if (percent) return '剩余 ' + percent[1] + '%';
        }
    }

    // 更新通知中的插件名本身可能含有 " to "。仅按页面中能确认的完整名称拆分。
    function pluginAnnouncement(token) {
        var message = token.slice(8);
        var rows = document.querySelectorAll('[data-testid="plugin-updates-row"][data-plugin-name]');
        var name = '';
        for (var i = 0; i < rows.length; i++) {
            var candidate = rows[i].getAttribute('data-plugin-name');
            if (candidate.length > name.length &&
                (message === candidate || message.startsWith(candidate + ' to '))) name = candidate;
        }
        if (!name) return;
        if (message === name) return '已更新 ' + name;
        var version = message.slice(name.length + 4);
        if (/^v?\d[\w.+-]*$/.test(version)) return '已将 ' + name + ' 更新至 ' + version;
    }

    function translateControl(text, element) {
        if (element && element.getAttribute && text.length <= 600) {
            var token = text.trim();
            if (element.id === 'a11y-live-announcer-polite' && token.startsWith('Updated ')) {
                var announcement = pluginAnnouncement(token);
                if (announcement) return text.replace(token, function () { return announcement; });
            }
            if (/^new$/i.test(token) && element.closest('.rounded-full.bg-secondary') &&
                element.closest('[data-testid="model-selector-panel"],[data-testid="model-selector-picker-row"],' +
                    '[data-testid="model-selector-effort-group-row"],[data-testid="model-selector-orchestrator"],' +
                    '[data-testid="model-selector-row-label"]')) return text.replace(token, '新上线');
            if (element.tagName === 'SPAN' && token.length <= 192 &&
                /(?:high|medium|low|minimal|none|extra|max|% left|–| · )/i.test(token)) {
                var label = modelText(token, element);
                if (label !== undefined) return text.replace(token, function () { return label; });
            }
            if (token.startsWith('Page ') && element.classList.contains('scrollbar-markers-popover-subtitle') &&
                /^Page \d+$/.test(token)) return text.replace(token, '第 ' + token.slice(5) + ' 页');
            if (token.startsWith('Reset (') && element.closest('button,[role="button"]')) {
                var reset = /^Reset \((\d+) cleared\)$/.exec(token);
                if (reset) return text.replace(token, '重置（已清除 ' + reset[1] + ' 项）');
            }
            if (token.startsWith('gates ') && element.matches('span.text-muted-foreground.whitespace-pre-wrap') &&
                element.previousElementSibling && element.previousElementSibling.querySelector('span[id] > span.font-mono')) {
                var flags = /^gates (.{1,512}?)(?: \+(\d+) more)?$/.exec(token);
                if (flags) return text.replace(token, function () {
                    return '控制的功能：' + flags[1] + (flags[2] ? '，另有 ' + flags[2] + ' 项' : '');
                });
            }
        }
        // 只有短操作句的外层控件可使用这些规则。与普通文本分开缓存。
        var control = !!(element && controlRules.size && text.includes(' ') && !DICT[text] &&
            element.closest('button,[role="button"],[role="menuitem"],[role="option"],[role="switch"]'));
        return translateString(text, control);
    }

    function translateString(text, control) {
        if (!text || typeof text !== 'string') return text;
        var trimmed = text.trim();
        if (!trimmed) return text;
        var pm = Object.prototype.hasOwnProperty.call(PUNCT_MAP, trimmed) ? PUNCT_MAP[trimmed] : undefined;
        if (pm !== undefined) return text.replace(trimmed, pm);
        if (!LETTER_RE.test(trimmed)) return text; // 纯中文/数字/标点：零开销返回（收敛关键）

        // 这些是词典自身的输出。重复扫描时不再把 Token 当作登录令牌。
        if (trimmed === 'Token (' || trimmed === 'Token)' || trimmed === 'Tokens：') return text;
        // Array.map 等调用方传入的第二参数可能是数字，只有显式 true 才是控件。
        var ck = control === true ? 'C\u0001' + trimmed : trimmed;
        var hit = cacheGet(ck);
        if (hit !== undefined) return text.replace(trimmed, function () { return hit; });

        var literal = literalTranslation(trimmed);
        if (literal !== undefined) {
            cachePut(ck, literal);
            return text.replace(trimmed, function () { return literal; });
        }
        var out = pipeline(trimmed);
        if (out === undefined) {
            var dynamic = secondaryTranslation(trimmed, fallbackRules);
            if (dynamic === undefined && control === true) dynamic = secondaryTranslation(trimmed, controlRules);
            if (dynamic !== undefined) {
                cachePut(ck, dynamic);
                return text.replace(trimmed, function () { return dynamic; });
            }
            out = translateCore(trimmed);
        }
        // 恒等短路：词典根本没翻译这条文本时，**绝不能**再做日期/时长归一化。
        // 2.34.0 之前这里无条件跑 normalizeDurations，于是模型正文里任何含中文的
        // 句子都会被改写（「1M → 1分」「$5M → $5分」）。归一化只服务于我们自己的
        // 译文，原文不该被碰。
        //
        // 但 fixMacKeys 要保留：它只把 Ctrl/Alt/Cmd 换成 Mac 键名，是纯展示层修正，
        // 旧版对未翻译文本也生效（例如模型名旁的「Cmd+Enter」提示）。
        // 去掉它会变成 Mac 上少改一处键名，属于无意的行为回退。
        if (out === trimmed) {
            var same = fixMacKeys(out);
            cachePut(ck, same);
            return same === out ? text : text.replace(trimmed, function () { return same; });
        }
        out = normalizeDates(out);
        out = normalizeDurations(out);
        out = fixMacKeys(out);
        cachePut(ck, out);
        // 用函数形式回填：译文里若含 $& / $1 等字符，字符串替换会被当成占位符
        return text.replace(trimmed, function () { return out; });
    }

    // ---------------- 3.1 原生菜单标签翻译 ----------------
    // 原生右键菜单（Electron Menu）不经过 DOM，界面引擎根本看不到它的文案，
    // 所以由 preload 在送进主进程之前调用这里。与 translateString 的区别：
    //   - 只走「精确 / 大小写 / 空白归一 / 尾部标点 / 正则」五级，**不做核心词逐词替换**
    //   - 单独一个缓存键前缀，避免和正文翻译结果互相污染
    // 代价是极端动态的标签（模型名、文件名等）保持英文——这比半截中文更好读。
    var LABEL_CACHE_PREFIX = 'M\u0001';
    function translateLabel(text) {
        if (!text || typeof text !== 'string') return text;
        var trimmed = text.trim();
        if (!trimmed || !LETTER_RE.test(trimmed)) return text;
        var ck = LABEL_CACHE_PREFIX + trimmed;
        var hit = cacheGet(ck);
        if (hit !== undefined) return text.replace(trimmed, function () { return hit; });
        // 原生菜单可能重复经过翻译。未命中时保留名称中的日期，与正文管道一致。
        var out = literalTranslation(trimmed);
        if (out === undefined) {
            out = pipeline(trimmed);
            if (out === undefined) out = secondaryTranslation(trimmed, fallbackRules) ||
                secondaryTranslation(trimmed, controlRules) || trimmed;
            else if (out !== trimmed) out = normalizeDates(out);
        }
        cachePut(ck, out);
        return text.replace(trimmed, function () { return out; });
    }

    // ---------------- macOS 键位修正 ----------------
    // 词典中的快捷键文案按 Windows 写死（Ctrl+X）。
    // macOS 上 Command 才是对应键，直接照搬会让用户按错键。
    // 这里只在检测到 macOS 时把 Ctrl/Alt 换成 Command/Option，Windows 保持原样。
    var IS_MAC_OS = (function () {
        try {
            if (typeof navigator !== 'undefined' && navigator.platform) {
                return /Mac|iPhone|iPad/i.test(navigator.platform);
            }
            if (typeof process !== 'undefined' && process.platform) {
                return process.platform === 'darwin';
            }
        } catch (e) { /* 忽略 */ }
        return false;
    })();

    // 键位映射：只在 macOS 上把 Ctrl/Alt 换成 Command/Option。
    // Shift/Win/Meta 不动。Cmd/Ctrl 这类跨平台并列写法保留原样。
    var MAC_KEY_MAP = [
        [/\bCtrl\s*\+/g, '⌘'],
        [/\bCtrl\b(?!\+)/g, 'Control'],
        [/\bAlt\s*\+/g, '⌥'],
        [/\bAlt\b(?!\+)/g, 'Option'],
        [/\bCmd\b/g, '⌘']
    ];

    // 这些文本本身在讲平台差异或并列写法，改键名反而误导
    var MAC_KEY_SKIP = [
        /Windows.*(Ctrl|Control)/i,
        /Ctrl.*Windows/i,
        /(Windows|Linux).*(macOS|Mac)/i,
        /Cmd\s*\/\s*Ctrl/i,
        /Ctrl\s*\/\s*Alt/i
    ];

    function fixMacKeys(s) {
        if (!IS_MAC_OS || !s) return s;
        // 仅当译文里含 Windows 键名时才处理，避免无谓开销
        if (!/\b(Ctrl|Alt|Cmd)\b/.test(s)) return s;
        for (var k = 0; k < MAC_KEY_SKIP.length; k++) {
            if (MAC_KEY_SKIP[k].test(s)) return s;
        }
        var out = s;
        for (var i = 0; i < MAC_KEY_MAP.length; i++) {
            out = out.replace(MAC_KEY_MAP[i][0], MAC_KEY_MAP[i][1]);
        }
        return out;
    }

    // 每种开头只筛选一次，保留原先通用规则和专用规则的相对顺序。
    var regularGroups = new Map();
    function regularRulesFor(t) {
        var key = /^[a-zA-Z]/.test(t) ? t[0] : /^[0-9]/.test(t) ? '0' : '';
        if (!regularGroups.has(key)) {
            regularGroups.set(key, REGEX_RULES.filter(function (rule) {
                return !rule.initial || rule.initial === key;
            }));
        }
        return regularGroups.get(key);
    }

    function pipeline(t) {
        var j;
        // 0. 豁免清单（高频时钟等动态文本，翻译反而添乱）
        for (j = 0; j < EXEMPT.length; j++) {
            if (t.indexOf(EXEMPT[j]) !== -1) return t;
        }
        // 1. 精确匹配
        if (DICT[t]) return DICT[t];
        // 2. 正则动态规则（锚定 ^$，处理计数/时间等动态文本）
        var rules = regularRulesFor(t);
        for (j = 0; j < rules.length; j++) {
            var r = rules[j];
            if (r.contains && !t.includes(r.contains)) continue;
            if (r.re.test(t)) {
                var rt = t.replace(r.re, r.rp);
                if (rt !== t) return rt;
            }
        }
        var lt = t.toLowerCase();
        // 3. 大小写不敏感精确匹配
        if (lowerDict.has(lt)) return lowerDict.get(lt);
        // 4. 空白归一化匹配（换行/多空格折叠）
        var nt = normalizeSpace(lt);
        if (normDict.has(nt)) return normDict.get(nt);
        // 5. 尾部标点剥离重建（匹配 "Save" 当文本是 "Save." 时）
        var m = t.match(/^(.*?)([.!?,:;…]+)$/s);
        if (m && m[1]) {
            var body = m[1].trim(), tail = m[2];
            if (DICT[body]) return DICT[body] + zhPunct(tail);
            var lb = body.toLowerCase();
            if (lowerDict.has(lb)) return lowerDict.get(lb) + zhPunct(tail);
        }
        // 6. 前缀规则（截断文本兜底：仅开头命中 + 不含中文）
        if (!CJK_RE.test(t) && t.length <= 500) {
            for (j = 0; j < prefixList.length; j++) {
                if (t.indexOf(prefixList[j][0]) === 0) {
                    return t.replace(prefixList[j][0], prefixList[j][1]);
                }
            }
        }
        return undefined;
    }

    function translateCore(t) {
        // 仅用于非菜单的短文本，完整动态句及控件名称已在上层处理。
        if (!CJK_RE.test(t) && CORE_UNION) {
            var words = t.split(/\s+/);
            if (words.length <= 3) {
                // 技术串保护：无空格且含 URL / 路径 / 标识符特征字符时，放弃逐词替换。
                // 原因：CORE_UNION 用 \b 作词边界，而 \b 在 "/" "." "-" ":" 旁边也算边界，
                // 于是 "https://policies.google.com/privacy" 里的 privacy、"show-more" 里的
                // show 都会被替掉，产出坏 URL 和坏标识符——比不翻更危险。整串原样返回。
                if (words.length === 1 && /[-:/.#_\\@=+]/.test(t)) return t;
                // 多词同理：整串里只要夹着 URL / 文件名 / 锚点，逐词替换会改坏链接本身。
                // 实测 "See [go/jetski-agent-sidecars#trusted-locations](...)" 会把
                // "jetski-agent" 变成 "jetski-智能体"，链接直接失效。整串原样返回。
                if (/\b[a-z][a-z0-9+.-]*:\/\//i.test(t) || /\b[a-z]:[\\/]/i.test(t) ||
                    /\bgo\/[\w-]/i.test(t) ||
                    /#[\w-]{2,}/.test(t) || /[\\/][\w.-]+\.[a-z]{2,4}\b/i.test(t)) return t;
                var rt2 = t.replace(CORE_UNION, function (w) {
                    var v = CORE[w.toLowerCase()];
                    return v || w;
                });
                if (rt2 !== t) return rt2;
            }
        }
        return t; // 未命中：原样返回（缓存为身份映射）
    }

    function zhPunct(tail) {
        var map = { '.': '。', '?': '？', '!': '！', ':': '：', ';': '；', ',': '，', '…': '……' };
        var out = '';
        for (var x = 0; x < tail.length; x++) out += (map[tail[x]] || tail[x]);
        return out;
    }

    // ---------------- 4. 安全防护（物理免疫沙盒） ----------------
    var skipTags = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, KBD: 1, SAMP: 1, VAR: 1, TEXTAREA: 1 };
    var codeClassPattern = /(?:^|[\s_-])(monaco-editor|editor-instance|hljs|shiki|prism|codemirror|line-content|gutter|codeblock|code-block|code-line|view-line)(?:$|[\s_-])/i;
    var THINK_CONTAINER = ['cursor-edit', 'thought-content', 'thinking-content', 'thought-box',
        'thought-container', 'conversation-container', 'chat-message-view', 'prose',
        'stream-markdown-body', 'stream-markdown', 'path-label', 'breadcrumb',
        'workspace-dropdown-item', 'folder-item', 'user-message', 'cursor-text',
        'monaco-editor', 'editor-instance', 'input-area', 'chat-input'];
    var ACTION_PILL_RE = /^(Explored|Ran|Viewed|Edited|Thought|Thinking|Working)$/i;

    // 对话正文隔离选择器（v1.18 新增，修复「连对话也被翻译」）。
    // 背景：老版本靠 THINK_CONTAINER 里的 chat-message-view / prose / stream-markdown-body
    // 这些**类名**兜底，但 2.33/2.34 的官方包里这些类名一个都不存在（全量 grep 计数为 0），
    // 而 data-message-id 也不再出现 —— 于是模型回复整段进了翻译管道：
    //   · 正文里的普通英文单词被词典/核心词逐个替换；
    //   · 含中文时 normalizeDurations 会把 "1M" 当 1 分钟改成「1分」（网友反馈的原句）。
    // 现在用官方稳定的结构标识做物理隔离：data-markdown-root 是 Markdown 渲染根，
    // 只有消息/转录/自动化说明这类**内容**会用到它；界面文案不在这棵树里。
    // 用户可编辑的标题（会话名 / 项目名 / 侧问标签 / 页面大标题）。
    // 官方用一个共享组件渲染这些标题：非编辑态是
    //   <span class="truncate inline-block …">{title}</span>（没有 data-testid）
    // 编辑态是 <input data-testid="inline-edit-input">（输入框本来就不翻）。
    // 这些标题是**用户自己起的名字**，翻了就等于改用户数据——网友反馈「手动改了
    // 英文标题，一刷新被汉化」，根因就在这里。
    var EDITABLE_TITLE_SEL = 'span.truncate.inline-block';

    // 文件选区副本可能丢失原来的 code-line 类。终端、PDF 文字层和语音摘要也属于原文。
    var rawContent = '[data-line-tokens],[data-current-original-line],[data-current-modified-line],' +
        '.xterm,[data-testid="pdf-text-layer"],[data-testid="voice-transcript-summary-lead"],' +
        '[data-testid="voice-transcript-summary-point"]';
    var CONTENT_SEL = [
        rawContent,
        // 授权值、命令、名称与路径来自应用或用户。保留相邻操作按钮和字段标签。
        '[data-testid="permission-mcp-server-header"]',
        '[data-testid="permission-app-header"]',
        '[data-testid="permission-trigger-command"] .font-mono',
        '[data-testid="declared-permissions-arg"][data-arg-key] > label',
        '[data-testid="declared-permissions-arg"] .truncate[title]:not([title=""])',
        // 电脑操作确认框的 dd 是收件人、控件名称、窗口名、站点或即将发送的原文。
        '[data-testid="computer-confirmation-card"] dl dd',
        '[data-testid="permission-download-details"] dd',
        '[data-testid="permission-upload-details"] dd > span.break-all.font-sans',
        '[data-testid="permission-upload-details"] dd:not(:first-of-type):last-of-type',
        '[data-testid="workspace-trust-folder"]',
        '[data-testid="webview-download-filename"]',
        '[data-testid="voice-picker-name"]',
        '[data-testid="user-message-document-chip"]',
        '[data-testid="side-question-tab-header-name"]',
        // 2.42 的文件名可拆成多个 span。标题、路径、设备名及命令参数保持原样。
        '[data-testid="permission-upload-file-label"]',
        '[data-testid="permission-upload-file-stem"]',
        '[data-testid="permission-upload-file-tail"]',
        '[data-testid="permission-upload-file-path"]',
        '[data-testid="computer-app-policy-path"][dir="ltr"]',
        '[data-testid="computer-app-policy-path"] bdi',
        '[data-plugin-name] .text-compact.truncate',
        '[data-testid="computer-app-policy"] > span:first-child .truncate',
        '[data-testid="computer-live-window-tab"] .truncate',
        '[data-testid="computer-subagent-app-group-toggle"] span[id$="-label"]',
        '[data-testid="configure-branches-folder-label"]',
        '[data-testid="custom-mcp-server-url-readonly"]',
        '[data-testid="live-browser-ime-preedit"]',
        '[data-testid="chat-automation-card-open"]',
        '[data-testid="automation-raw-args-text"]',
        '[data-testid="automation-command-text"]',
        '[data-testid="rc-pairing-code"]',
        '[data-testid^="rc-device-row-"] span.truncate.font-medium',
        '[data-testid="markdown-table-modal-scroll"]',
        '[data-testid="plugin-hooks-caution-list"] .font-mono',
        '[data-code],[data-language],[data-line],[data-line-number]',
        // 只隔离文件数据区，保留查看器外层的筛选、清除等界面控件。
        '[data-testid="csv-scroll-viewport"]',
        '[data-testid="file-title-name"]',
        '[data-testid="markdown-frontmatter"]',
        // 2.42 的 Markdown 也能独立渲染。通知、新手引导和表格弹窗外框有界面文案，
        // 表格正文由上面的 markdown-table-modal-scroll 单独保护。保留旧内容区域优先级。
        '[data-markdown-root]:not([data-testid="markdown-table-modal"])' +
            ':not([data-testid="toast-notification"] *):not([data-testid="nux-card"] *)',
        '[data-markdown-scope] [data-markdown-root]',
        '[data-testid="notebook-viewer"] [data-markdown-root]',
        '[data-testid="artifact-view"] [data-markdown-root]',
        '[data-testid="commentable-content"] [data-markdown-root]',
        '[data-testid="conversation-view"] [data-markdown-root]',
        '[data-testid="agent-response"] [data-markdown-root]',
        '[data-testid="user-message"] [data-markdown-root]',
        '[data-testid="live-transcript"] [data-markdown-root]',
        '[data-testid="voice-transcript-card"] [data-markdown-root]',
        '[data-testid="side-question-tab-conversation"] [data-markdown-root]',
        '[data-testid="subagent-tab-conversation"] [data-markdown-root]',
        '[data-testid="automation-instructions-markdown"]',
        // 纯文本形态的内容节点（不走 Markdown 渲染器）
        '[data-testid="user-message-content"]',
        '[data-testid="transcript-line-text"]',
        '[data-testid="transcript-work-line"]',
        // 智能体自己写的计划清单（标题由模型生成，不是界面文案）
        '[data-testid="step-plan"]',
        // 用户可编辑的标题（会话名 / 项目名 / 侧问标签）
        EDITABLE_TITLE_SEL,
        // 会话悬停卡片里的标题（另一套渲染：line-clamp-3 + leading-snug 唯一）
        'div.line-clamp-3.leading-snug'
    ].join(',');

    // 已知标题只在这些"标题会出现的容器"里按文本匹配，避免把同名界面词一起跳过。
    // 反例：把某个会话改名成 "Settings" 后，设置弹窗的标题（role=dialog 里）也必须照常翻。
    var TITLE_SURFACE_SEL = '[role="tooltip"],[role="option"],[role="menuitem"],' +
        '[role="tab"],[role="tabpanel"],[data-radix-popper-content-wrapper]';

    // 记住见过的标题原文，用于封堵**其它渲染面**：标签页、搜索结果、命令面板等
    // 处的标题并不是用上面那个组件渲染的，类名堵不完；但它们的文本与标题完全相同。
    // 上限 300 条，超出丢最旧的。
    var knownTitles = [];
    var knownTitleSet = Object.create(null);

    function recordTitle(el) {
        try {
            var t = (el.textContent || '').trim();
            if (!t || t.length > 120 || knownTitleSet[t]) return;
            knownTitleSet[t] = 1;
            knownTitles.push(t);
            if (knownTitles.length > 300) {
                var old = knownTitles.shift();
                delete knownTitleSet[old];
            }
        } catch (_) {}
    }

    function inTitleSurface(el) {
        try {
            return !!(el && el.closest && el.closest(TITLE_SURFACE_SEL));
        } catch (e) {
            return false;
        }
    }

    // 判定结果按元素缓存：每次全量扫描会对同一个元素问两遍
    //（translateAttrs 一次 + judgeElement 一次），一次 closest 带 12 个后代选择器
    // 在深层 DOM 上并不便宜，缓存后开销减半。
    var contentCache = new WeakMap();

    function inContentRoot(element) {
        // 只缓存 true：正文节点会被反复问到（一次扫描会问两遍），缓存收益大；
        // false 不缓存，避免元素被 React 挪进正文容器后仍用旧结论去翻内容。
        if (contentCache.get(element)) return true;
        var verdict = false;
        try {
            verdict = !!(element.closest && element.closest(CONTENT_SEL));
        } catch (e) {
            verdict = false;
        }
        if (verdict) contentCache.set(element, true);
        return verdict;
    }

    var skipCache = new WeakMap();

    function shouldSkipNode(node) {
        if (!node) return true;
        var element = node.nodeType === 3 ? node.parentElement : node;
        if (!element) return protectedHost(node);

        var cached = skipCache.get(element);
        if (cached !== undefined) return cached;

        var verdict = judgeElement(element);
        skipCache.set(element, verdict);
        return verdict;
    }

    // closest() 不跨 Shadow DOM。独立组件需要继承宿主所在区域的保护。
    function protectedHost(node) {
        var root = node.getRootNode && node.getRootNode();
        return !!(root && root.nodeType === 11 && root.host && shouldSkipNode(root.host));
    }

    // 2.42 的设置页把工作区/项目名也放进 settings-nav-item。只看所在分组，
    // 不能按名字判断。宽侧栏有独立列表，窄抽屉中标题和按钮为同级元素。
    var navGroups = new WeakMap();
    function isNamedSettingsItem(button) {
        var wrapper = button.parentElement;
        if (!wrapper) return false;
        var prev;
        if (wrapper.classList.contains('group/nav-item')) {
            prev = wrapper.parentElement && wrapper.parentElement.previousElementSibling;
        } else {
            prev = button.previousElementSibling;
            while (prev && prev.matches('button[data-testid^="settings-nav-item-"]')) {
                if (navGroups.has(prev)) return navGroups.get(prev);
                prev = prev.previousElementSibling;
            }
        }
        var heading = prev && prev.querySelector('h2');
        return !!heading && /^(?:Workspaces|Projects|工作区列表|项目列表|工作区|项目)$/.test(heading.textContent.trim());
    }

    function judgeElement(element) {
        if (protectedHost(element)) return true;
        // 用户自定义模型名可能恰好是 New 或 Save，只保护名称本身，不影响同行徽标。
        if (element.tagName === 'SPAN' && element.classList.contains('overflow-x-clip') &&
            element.closest('[data-testid="model-selector-custom-item"] [data-testid="model-selector-row-label"]')) return true;
        // 0. 自定义禁区属性（页面可用 data-ag-localization-skip="true" 声明某区域永不翻译）
        if (element.hasAttribute && element.hasAttribute('data-ag-localization-skip')) return true;

        // 1. 脚本/样式标签
        if (skipTags[element.tagName]) return true;

        // 2. 输入框/富文本编辑器（绝对物理免疫）
        if (element.tagName === 'INPUT' || element.tagName === 'TEXTAREA' || element.isContentEditable) return true;
        if (element.getAttribute && (
            element.getAttribute('contenteditable') === 'true' ||
            element.getAttribute('role') === 'textbox' ||
            element.getAttribute('data-lexical-editor') === 'true')) return true;

        // 2.4 对话正文物理隔离（模型输出 / 历史用户消息 / 转录内容）
        if (inContentRoot(element)) return true;

        // 2.5 用户消息操作条放行：时间戳（"19m ago"）和复制/编辑按钮是界面元素，
        //     不是用户输入的内容；但它挂在 user-input-step / data-message-id 子树里，
        //     按下面的规则会被整块跳过，导致这条时间戳长期保持英文。
        //     只放行这一小块，用户正文仍由 user-input-step 保护。
        //     放在输入框判断之后：输入框/富文本的物理免疫不能被这里破例。
        if (element.closest && element.closest('[data-testid="user-message-actions"]')) return false;

        // 3. 斜杠命令与 @提及菜单保护（防止 /boost 等命令词被翻译），
        //    仅白名单分类（Rules/对话/目录 等）放行
        var menuLabel = element.closest && element.closest('[data-testid="menu-option-label"]');
        if (menuLabel) {
            var labelText = (menuLabel.innerText || menuLabel.textContent || '').trim();
            return !MENTION_CATEGORIES.has(labelText);
        }

        // 4. 思考折叠栏标题按钮放行（"Thought for 4.2s" → "思考了 4.2 秒"）
        if (element.closest && element.closest('button[data-testid="thinking-collapsible-trigger"]')) return false;

        // 5. 执行步骤药丸标签放行（Ran/Edited/Viewed 等 ≤25 字符，且不在用户输入/正文内）
        // 只有 CODE 需要区分操作标签。逐个读取其它元素的 innerText 会触发布局计算。
        if (element.tagName === 'CODE') {
            var textContent = (element.innerText || element.textContent || '').trim();
            if (textContent.length > 25 || !ACTION_PILL_RE.test(textContent)) return true;
        }
        if (element.tagName === 'PRE') return true;

        // 7. 向上递归检查祖先（对话内容/代码编辑器/输入区容器）
        var cur = element;
        while (cur && cur !== document.body) {
            if (skipCache.has(cur)) return skipCache.get(cur);
            if (cur.classList) {
                for (var c = 0; c < THINK_CONTAINER.length; c++) {
                    if (cur.classList.contains(THINK_CONTAINER[c])) return true;
                }
                if (codeClassPattern.test(cur.className)) return true;
            }
            if (cur.getAttribute) {
                if (cur.getAttribute('data-message-id')) return true;
                // 用户消息气泡（data-testid 形态，物理隔离方案）
                if (cur.getAttribute('data-testid') === 'user-input-step') return true;
                if (cur.hasAttribute('data-ag-localization-skip') ||
                    cur.getAttribute('data-lexical-editor') === 'true') return true;
                // 局部刷新可能从名称下的文本节点开始，也必须检查祖先按钮。
                if (cur.tagName === 'BUTTON' && (cur.getAttribute('data-testid') || '').startsWith('settings-nav-item-')) {
                    var named = isNamedSettingsItem(cur);
                    navGroups.set(cur, named);
                    if (named) return true;
                }
                var tid = cur.getAttribute('data-testid');
                if (tid === 'thinking-collapsible-content' || tid === 'thought-content' ||
                    tid === 'thinking-content' || tid === 'thought-box') return true;
                if (cur.getAttribute('role') === 'code' ||
                    cur.getAttribute('contenteditable') === 'true' ||
                    cur.getAttribute('role') === 'textbox') return true;
            }
            // 动态修改 code 内部的 span 时，可能没有从 code 本身开始遍历。
            if (cur.tagName === 'PRE' || (cur !== element && cur.tagName === 'CODE')) return true;
            cur = cur.parentElement;
        }
        return false;
    }

    // ---------------- 5. DOM 遍历与属性翻译 ----------------
    // 注意：这里**故意不含 aria-label**。
    // 原因（2.25.0 实测代码）：Antigravity 会把 aria-label 当稳定标识用，例如
    //   input.onBlur 里 `relatedTarget.getAttribute("aria-label")==="Cancel"`
    // 一旦把它翻成「取消」，判断失效，点「取消」反而会提交内容。
    // aria-label 是给读屏软件的标识、不是展示文案，不翻不影响任何可见文字。
    var ATTRS = ['placeholder', 'title', 'data-tooltip', 'data-placeholder'];
    // 只记住节点还在显示的值。移出页面或观察暂停期间的改写没有变更通知。
    var translatedNodes = new WeakMap();

    function isForkSource(button) {
        if (!button || button.tagName !== 'BUTTON' || !button.matches('.inline-flex.shrink[title]')) return false;
        var label = button.previousElementSibling;
        return !!label && label.matches('span.shrink-0.select-none') &&
            /^(?:Forked from|派生自)$/.test(label.textContent.trim());
    }

    // 属性提示文案翻译：placeholder/title/data-tooltip 是纯展示内容，
    // 先排除正文和代码，保留输入框占位提示（ATTRS 不含 value/aria-label）
    function translateAttrs(node) {
        if (!node.hasAttribute) return;
        // 大多数元素没有提示属性，无需在长对话里逐个向上查找容器。
        var first = 0;
        while (first < ATTRS.length && !node.hasAttribute(ATTRS[first])) first++;
        if (first === ATTRS.length || protectedHost(node)) return;
        // 对话正文里的属性（链接 title、图片 alt 等）属于内容，同样不碰
        if (inContentRoot(node)) {
            if (node.matches(markdownButtons)) translateMarkdownControl(node);
            return;
        }
        if (node.matches('[data-testid="computer-live-window-tab"],[data-testid="permission-trigger-command"],' +
            '[data-testid="project-selector-item"][data-project-name] span.truncate[title]')) return;
        if (node.closest && node.closest('[data-ag-localization-skip],pre,code,.cursor-edit,' +
            '.monaco-editor,.cm-editor,[data-testid="thinking-collapsible-content"],' +
            '[data-testid="thought-content"],[data-testid="thinking-content"],[data-testid="thought-box"]')) return;
        // 派生对话按钮的提示和按钮本身包含同一个会话标题，仅翻译外面的操作词。
        if (isForkSource(node)) {
            var title = node.getAttribute('title');
            if (title === 'Open Original conversation') node.setAttribute('title', '打开原对话');
            else if (title.startsWith('Open ')) node.setAttribute('title', '打开 ' + title.slice(5));
            return;
        }
        // 首次扫描遇到正文会整棵跳过。观察器随后可能只收到子节点的 title，
        // 同样要按所在区域判断，输入框的占位说明仍可翻译。
        var protectHint = (node.hasAttribute('title') || node.hasAttribute('data-tooltip')) &&
            node.tagName !== 'INPUT' && node.tagName !== 'TEXTAREA' && shouldSkipNode(node);
        for (var a = first; a < ATTRS.length; a++) {
            var attr = ATTRS[a];
            if (attr === 'title' && node.getAttribute('data-testid') === 'plugin-grant-card') continue;
            if (protectHint && (attr === 'title' || attr === 'data-tooltip')) continue;
            if (node.hasAttribute(attr)) {
                var attrVal = node.getAttribute(attr);
                if (attrVal && LETTER_RE.test(attrVal)) {
                    // 提示文案如果就是某个用户标题（悬停显示完整会话名之类），同样不翻
                    if (knownTitleSet[attrVal.trim()] && inTitleSurface(node)) continue;
                    var attrOut = translateControl(attrVal, node);
                    if (attrVal !== attrOut) node.setAttribute(attr, attrOut);
                }
            }
        }
    }

    // 相邻文本节点整句翻译。
    // 为什么需要：React 的 JSX 经常把一句话拆成多个文本子节点，例如自动化页空状态
    //   `"No ", v1.emptyMessagePlural, " yet"` → DOM 里是三个文本节点。
    // 逐节点翻译只能得到「否 自动化 yet」，整句永远匹配不上词典。
    // 处理方式：节点数量**不变**（译文写进第一个节点，其余置空），React 卸载时
    // 仍能按原索引找到所有节点，不会出 removeChild 之类的错误。
    // 只保存已合并短句的原始片段。宿主常单独更新数字，不能把新值接到旧译文后。
    var textRuns = new WeakMap();
    var pendingRuns = new Set();
    function refreshTextRun(el) {
        var run = textRuns.get(el);
        if (!run || !el.isConnected) return;
        var changed = run.length + (run.icon ? 1 : 0) !== el.childNodes.length ||
            (run.icon && (run.icon !== el.lastChild || run.icon.hasChildNodes()));
        for (var i = 0; i < run.length; i++) {
            var part = run[i];
            if (part.node !== el.childNodes[i] || part.node.nodeValue !== part.output) changed = true;
        }
        if (!changed) return; // 忽略引擎自己的写入通知
        textRuns.delete(el);
        for (var j = 0; j < run.length; j++) {
            var old = run[j];
            if (old.node.parentNode !== el) continue;
            translatedNodes.delete(old.node);
            if (old.node.nodeValue === old.output && old.output !== old.input) {
                old.node.nodeValue = old.input;
            }
        }
        // 复用首次扫描的正文、代码和标题保护。重建前先保留宿主刚改的节点。
        if (el.childNodes.length <= 8) translateNode(el);
    }
    function translateTextRun(el) {
        if (textRuns.has(el)) {
            refreshTextRun(el);
            return true;
        }
        var kids = el.childNodes;
        if (!kids || kids.length < 2 || kids.length > 8) return false;
        var end = kids.length, icon = el.lastChild;
        if (icon.nodeType === 1 && icon.matches('i,svg') && !icon.hasChildNodes()) end--;
        if (end < 2) return false;
        var total = '';
        for (var i = 0; i < end; i++) {
            if (kids[i].nodeType !== 3) return false;
            total += kids[i].nodeValue || '';
        }
        // 项目名可能由多个文本片段组成，沿用单节点保护，仍遍历单独的后缀元素。
        if (el.matches('span.truncate') && isForkSource(el.parentElement)) return false;
        if (el.matches('span.truncate[title]') &&
            el.closest('[data-testid="project-selector-item"][data-project-name]')) return false;
        var trimmed = total.trim();
        if (!trimmed || trimmed.length > 140) return false;
        if (trimmed.indexOf(' ') < 0) return false;      // 单词无需整句处理
        if (!LETTER_RE.test(trimmed)) return false;
        if (knownTitleSet[trimmed] && inTitleSurface(el)) return false;
        var out = translateControl(total, el);
        if (out === total) return false;
        var run = [];
        if (end !== kids.length) run.icon = icon;
        for (var j = 0; j < end; j++) {
            var output = j === 0 ? out : '';
            run.push({ node: kids[j], input: kids[j].nodeValue, output: output });
            if (kids[j].nodeValue !== output) kids[j].nodeValue = output;
            translatedNodes.set(kids[j], output);
        }
        textRuns.set(el, run);
        if (run.icon) translateNode(run.icon);
        return true;
    }

    // 聊天中的卡片和表格按钮位于 Markdown 正文内部。只处理已知控件的固定文案，
    // 不翻卡片标题、表格内容、代码示例、用户消息或用作操作标识的 aria-label。
    var markdownControls = {
        'chat-automation-card-enable': ['Enable'],
        'markdown-table-expand': ['Expand table'],
        'markdown-table-menu': ['Table options'],
        'markdown-table-copy-markdown': ['Copy as Markdown', 'Copied to clipboard'],
        'markdown-table-width-toggle': ['Maximize Width', 'Minimize Width'],
        'markdown-table-modal-copy': ['Copy as Markdown', 'Copied to clipboard'],
        'markdown-table-modal-close': ['Close (Esc)']
    };
    var markdownButtons = Object.keys(markdownControls).map(function (id) {
        return '[data-testid="' + id + '"]';
    }).join(',');
    var markdownExcluded = rawContent + ',pre,code,[data-code],[data-language],[data-line],[data-line-number],' +
        '[data-ag-localization-skip],[contenteditable],[data-lexical-editor="true"],[role="textbox"],' +
        '[data-testid="user-input-step"],[data-testid="user-message-content"]';
    function translateMarkdownControl(el) {
        if (!el || !el.closest) return;
        var control = el.closest(markdownButtons);
        if (!control || !control.closest('[data-markdown-root]') || protectedHost(control) ||
            control.closest(markdownExcluded)) return;
        var allowed = markdownControls[control.getAttribute('data-testid')];
        for (var n = 0; n < ATTRS.length; n++) {
            var label = control.getAttribute(ATTRS[n]);
            if (allowed.includes(label)) control.setAttribute(ATTRS[n], translateString(label));
        }
        var walk = document.createTreeWalker(control, 4);
        var text;
        while ((text = walk.nextNode())) {
            if (allowed.includes(text.nodeValue.trim()) && !text.parentElement.closest(markdownExcluded)) {
                var result = translateString(text.nodeValue);
                if (text.nodeValue !== result) text.nodeValue = result;
            }
        }
    }

    // 自定义排期中 T、S 各有两种含义。只读按钮的完整星期名，不改标识和选中值。
    var weekdayLabels = new Map([
        ['Monday', '一'], ['Tuesday', '二'], ['Wednesday', '三'], ['Thursday', '四'],
        ['Friday', '五'], ['Saturday', '六'], ['Sunday', '日']
    ]);

    function translateNode(node) {
        if (!node) return;
        if (node.nodeType === 3) { // 文本节点
            if (translatedNodes.get(node) === node.nodeValue) return;
            var original = node.nodeValue;
            if (!original || !original.trim()) return;
            // 用户标题原文出现在标题类容器（标签页/搜索结果/悬浮卡）里时不翻；
            // 其它地方的同名界面词照常翻（避免出现「设置页标题叫 Settings 就不翻了」）
            if (knownTitleSet[original.trim()] && inTitleSurface(node.parentElement)) {
                translatedNodes.set(node, node.nodeValue);
                return;
            }
            if (shouldSkipNode(node)) {
                if (node.parentElement && node.parentElement.closest(markdownButtons)) translateMarkdownControl(node.parentElement);
                translatedNodes.set(node, node.nodeValue);
                return;
            }
            // 两个列表里的角色徽标和用户名相邻，不能对同名用户作全局替换。
            var roleBadge = (original === 'Admin' || original === 'Member') &&
                node.parentElement && node.parentElement.matches('span.rounded-full.border.text-xs') &&
                node.parentElement.closest('[data-testid="project-invites-list"],[data-testid="new-team-agents-list"]');
            var parent = node.parentElement;
            var translated;
            // 同一个项目元素还可能显示远程位置后缀，只有名称本身需要跳过。
            if (parent && parent.tagName === 'SPAN' && parent.classList.contains('truncate')) {
                if (parent.hasAttribute('title') &&
                    parent.closest('[data-testid="project-selector-item"][data-project-name]')) return;
                if (isForkSource(parent.parentElement) && original !== 'Original conversation') return;
            }
            // 官方把引导链接和提醒时间拆成多个节点。只改相邻的界面文字，保留链接和时间。
            var token = original.trim(), grant, request;
            if (token === 'URL' && node.previousSibling && node.previousSibling.nodeName === 'A' &&
                /^(?:Workforce Identity Federation|员工身份联合)$/.test(node.previousSibling.textContent.trim())) {
                translated = '网址，请选择此选项';
            } else if (parent && (token === 'on' || token === 'around') && node.previousSibling && node.nextSibling &&
                node.previousSibling.nodeName === 'SPAN' && node.nextSibling.nodeName === 'SPAN' &&
                node.previousSibling.classList.contains('font-semibold') &&
                node.nextSibling.classList.contains('font-semibold') &&
                /^(?:Weekly|Daily|Weekdays|每周|每天|工作日)$/.test(parent.firstElementChild.textContent.trim())) {
                translated = token === 'on' ? ' ' : ' 约 ';
            // 仅在插件授权卡和权限标题中处理动作描述。不要改写插件名、命令和原始 grant。
            } else if (original.includes(' can now ') && parent &&
                parent.matches('[data-testid="plugin-grant-card"] span.text-sm.text-foreground') &&
                (grant = /^(.{1,512}?) can now (.{1,1024})$/.exec(original))) {
                translated = grant[1] + ' 现在可以执行以下操作：' + grant[2];
            } else if (original.startsWith('Allow the ') && parent &&
                parent.matches('[data-testid="permission-title"]') && !DICT[original] &&
                (request = /^Allow the (.{1,512}?plugin) to (.{1,1024})\?$/i.exec(original)) &&
                !request[1].endsWith(' plugin')) {
                translated = '是否允许 ' + request[1] + ' 执行以下操作：' + request[2] + '？';
            } else if (roleBadge) translated = original === 'Admin' ? '管理员' : '成员';
            else if ((original === 'To' || original === 'In' || original === 'Control') &&
                parent && parent.matches('[data-testid="computer-confirmation-card"] dl dt')) {
                translated = original === 'To' ? '收件人' : original === 'In' ? '位于' : '控件';
            } else if (original === 'To' && parent &&
                parent.matches('[data-testid="permission-upload-details"] dt')) {
                translated = '目标';
            } else if (original.length === 1 && parent && parent.tagName === 'BUTTON' &&
                (parent.getAttribute('aria-label') || '').startsWith(original) &&
                weekdayLabels.has(parent.getAttribute('aria-label')) &&
                parent.closest('[data-testid="schedule-custom"] [data-slot="toggle-group"]')) {
                translated = weekdayLabels.get(parent.getAttribute('aria-label'));
            } else if (original === 'on the' && parent &&
                parent.matches('[data-testid="automation-schedule-editor"] span.select-none')) {
                translated = '的';
            } else if (/^(?:[1-9]|1[0-9]|2[0-8])(?:st|nd|rd|th)$/.test(original) && parent &&
                parent.closest('[data-testid="schedule-day-of-month"],[data-testid="schedule-day-of-month-option"]')) {
                translated = parseInt(original, 10) + ' 日';
            } else if (original === 'System' && parent && parent.matches(
                '[data-testid="settings-sidebar"] h2, h2.text-muted-foreground.select-none')) {
                translated = '系统';
            } else if (original === 'New code' && parent && parent.closest('[data-testid="rc-pairing-new-code-button"]')) {
                translated = '更换配对码';
            } else translated = translateControl(original, parent);
            if (original !== translated) {
                node.nodeValue = translated;
                translatedNodes.set(node, node.nodeValue);
            } else if (!LETTER_RE.test(original)) {
                translatedNodes.set(node, node.nodeValue);
            }
        } else if (node.nodeType === 1) { // 元素节点
            translateAttrs(node); // 提示属性单独判断保护范围
            if (shouldSkipNode(node)) {
                if (node.hasAttribute('data-markdown-root') || node.closest('[data-markdown-root]')) {
                    translateMarkdownControl(node);
                    if (node.childElementCount && !node.matches('pre,code')) {
                        node.querySelectorAll(markdownButtons).forEach(translateMarkdownControl);
                    }
                }
                // 标题 span 在这里被跳过，顺手把原文记进标题表，供其它渲染面复用
                try {
                    if (node.matches && node.matches(EDITABLE_TITLE_SEL)) recordTitle(node);
                } catch (_) {}
                // 用户消息整棵子树默认跳过（保护用户原文），但右上角那条操作条
                //（时间戳 / 复制 / 编辑）属于界面元素。剪枝发生在 user-input-step 这一层，
                // 子节点的白名单没机会执行，所以在这里单独把操作条捞出来翻。
                try {
                    if (node.getAttribute && node.getAttribute('data-testid') === 'user-input-step') {
                        var bar = node.querySelector('[data-testid="user-message-actions"]');
                        if (bar) translateNode(bar);
                    }
                } catch (_) {}
                return;
            }
            if (node.shadowRoot) {
                observeRoot(node.shadowRoot);
                translateNode(node.shadowRoot);
            }
            try { if (translateTextRun(node)) return; } catch (_) {}
            for (var c2 = 0; c2 < node.childNodes.length; c2++) {
                translateNode(node.childNodes[c2]);
            }
        } else if (node.nodeType === 11) { // 文档片段
            for (var c3 = 0; c3 < node.childNodes.length; c3++) {
                translateNode(node.childNodes[c3]);
            }
        }
    }

    // ---------------- 6. 批量调度器（微任务聚合 + 防重入 + 熔断） ----------------
    var pendingAdded = new Set();
    var pendingText = new Set();
    var pendingAttrs = new Map();
    var isTranslating = false;
    var batchScheduled = false;
    var burstCount = 0, burstWindowStart = 0;
    var BURST_LIMIT = 400, BURST_WINDOW = 3000, COOLDOWN = 800;
    var observers = [];

    function scheduleBatch() {
        if (batchScheduled) return;
        batchScheduled = true;
        var run = function () { batchScheduled = false; processBatch(); };
        if (typeof queueMicrotask === 'function') queueMicrotask(run);
        else if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run);
        else setTimeout(run, 0);
    }

    function processBatch() {
        if (isTranslating) return;
        // 熔断器：3 秒窗口内批次数超限 → 暂停观察，冷却后重连（防理论性风暴）
        var now = Date.now();
        if (now - burstWindowStart > BURST_WINDOW) { burstWindowStart = now; burstCount = 0; }
        if (++burstCount > BURST_LIMIT) {
            // 重扫会以当前页面为准，丢弃旧批次，避免长期引用已卸载的页面。
            pendingAdded.clear();
            pendingText.clear();
            pendingAttrs.clear();
            pendingRuns.clear();
            disconnectAll();
            setTimeout(function () { reconnectAll(); safeScan(); }, COOLDOWN);
            burstCount = 0;
            return;
        }
        isTranslating = true;
        try {
            // React 会移动、复用节点。跨批次复用旧的祖先判断，可能把消息当界面翻译。
            skipCache = new WeakMap();
            contentCache = new WeakMap();
            navGroups = new WeakMap();
            // 属性变更（复用首次扫描的保护判断）
            if (pendingAttrs.size) {
                pendingAttrs.forEach(function (_, target) {
                    if (target.isConnected) translateAttrs(target);
                });
                pendingAttrs.clear();
            }
            if (pendingRuns.size) {
                pendingRuns.forEach(refreshTextRun);
                pendingRuns.clear();
            }
            // 原地文本变更（characterData）
            if (pendingText.size) {
                pendingText.forEach(function (node) {
                    if (!node.isConnected) return;
                    var parent = node.parentElement;
                    if (textRuns.has(parent)) return;
                    translatedNodes.delete(node);
                    if (parent && parent.matches(EDITABLE_TITLE_SEL)) recordTitle(parent);
                    translateNode(node);
                });
                pendingText.clear();
            }
            // 新增节点（祖先剪枝：只处理最外层，消灭 O(N²)）
            if (pendingAdded.size) {
                var roots = [];
                pendingAdded.forEach(function (node) {
                    var p = node.parentElement, covered = false;
                    while (p) { if (pendingAdded.has(p)) { covered = true; break; } p = p.parentElement; }
                    if (!covered) roots.push(node);
                });
                pendingAdded.clear();
                for (var r = 0; r < roots.length; r++) {
                    var node = roots[r];
                    if (!node.isConnected) continue;
                    if (node.shadowRoot) observeRoot(node.shadowRoot);
                    // 已挂载控件也可能一次追加多个文本片段，优先按完整句匹配。
                    if (node.nodeType === 3 && node.parentElement) {
                        var container = node.parentElement;
                        if (textRuns.has(container)) continue;
                        if (container.childNodes.length > 1 && container.childNodes.length <= 8 &&
                            !shouldSkipNode(container) && translateTextRun(container)) continue;
                    }
                    translateNode(node);
                }
            }
        } catch (e) {
            try { console.warn('[Antigravity汉化] 批处理异常（已恢复）:', e); } catch (_) {}
        } finally {
            isTranslating = false;
        }
    }

    var OBSERVER_CONFIG = {
        childList: true, subtree: true, characterData: true, attributes: true,
        attributeFilter: ATTRS
    };
    var observedRoots = new WeakSet();

    function makeObserver() {
        return new MutationObserver(function (mutations) {
            var need = false;
            for (var x = 0; x < mutations.length; x++) {
                var mu = mutations[x];
                if (mu.type === 'childList') {
                    if (textRuns.has(mu.target)) {
                        pendingRuns.add(mu.target);
                        need = true;
                    }
                    var added = mu.addedNodes;
                    for (var y = 0; y < added.length; y++) {
                        var n = added[y];
                        if (n.nodeType === 1 && n.shadowRoot) observeRoot(n.shadowRoot);
                        pendingAdded.add(n);
                        need = true;
                    }
                } else if (mu.type === 'characterData') {
                    if (textRuns.has(mu.target.parentElement)) pendingRuns.add(mu.target.parentElement);
                    pendingText.add(mu.target);
                    need = true;
                } else if (mu.type === 'attributes') {
                    var set = pendingAttrs.get(mu.target);
                    if (!set) { set = new Set(); pendingAttrs.set(mu.target, set); }
                    set.add(mu.attributeName);
                    need = true;
                }
            }
            if (need) scheduleBatch();
        });
    }

    // 观察器挂载。**内部整体包 try/catch**：本函数有 6 个调用点，
    // 其中 attachShadow 包装和 MutationObserver 回调都在宿主关键路径上，
    // 一旦 observe 抛异常（root 异常、配额耗尽等）会外溢成宿主故障。
    // 在这里一次性兜住，比逐个调用点加保护更可靠。
    function observeRoot(root) {
        try {
            if (!root || observedRoots.has(root)) return;
            var ob = makeObserver();
            ob.observe(root, OBSERVER_CONFIG);
            observedRoots.add(root);
            observers.push({ ob: ob, root: root });
            // 主体保留在可暂停的列表里。其他活动的 ShadowRoot 继续由浏览器监听。
            if (observers.length > 60) observers.splice(observers[0].root === document.body ? 1 : 0, 1);
        } catch (_) { /* 观察失败只影响汉化覆盖度，不影响宿主 */ }
    }

    function disconnectAll() {
        for (var x = 0; x < observers.length; x++) { try { observers[x].ob.disconnect(); } catch (_) {} }
    }
    function reconnectAll() {
        for (var x = 0; x < observers.length; x++) {
            try { observers[x].ob.observe(observers[x].root, OBSERVER_CONFIG); } catch (_) {}
        }
    }

    // ---------------- 7. 全生命周期兜底 ----------------
    function safeScan() {
        if (document.body) {
            skipCache = new WeakMap();
            contentCache = new WeakMap();
            navGroups = new WeakMap();
            try { translateNode(document.body); } catch (e) {}
            observeRoot(document.body);
        }
    }

    // Shadow DOM 穿透：未来新建的 shadow root 自动纳管。
    // 这是**宿主关键路径**：attachShadow 被 React 等框架大量调用，
    // 一旦 observeRoot 抛异常，异常会替代正常返回值冒到调用方，
    // 导致组件渲染失败（表现为白屏或局部功能失灵）。
    // 所以这里必须吞掉自身异常，绝不能让汉化把宿主带崩。
    try {
        var origAttachShadow = Element.prototype.attachShadow;
        Element.prototype.attachShadow = function () {
            var sr = origAttachShadow.apply(this, arguments);
            try { observeRoot(sr); } catch (_) { /* 引擎故障不外溢 */ }
            return sr;
        };
    } catch (_) {}

    // 窗口标题：**故意不翻译**（v1.18.1）。
    // 官方拼接规则是 `${会话名} - ${项目} - ${工作区} - Antigravity`，前几段全是
    // 用户可以双击改名的内容。旧版在这里套了一层 translateString，实测
    // "Settings - Antigravity" 会被前缀规则改写成「设置 - Antigravity」——
    // 用户把会话重命名成英文后，窗口标题/任务栏也跟着变中文，正是网友反馈的现象。
    // 窗口标题里真正属于界面词的只有极少数状态，收益远小于「改坏用户数据」的风险，
    // 所以这一层直接去掉：宿主怎么设，就怎么显示。

    // 只看 document 和 html 的直接子节点。替换整页时旧 body 的观察器不会迁移。
    function watchBody() {
        var html, body;
        var watcher = new MutationObserver(function () {
            try { bind(); } catch (_) {}
        });
        function bind() {
            if (html !== document.documentElement || html === undefined) {
                html = document.documentElement;
                watcher.disconnect();
                watcher.observe(document, { childList: true });
                if (html) watcher.observe(html, { childList: true });
            }
            if (body === document.body) return;
            for (var i = observers.length - 1; i >= 0; i--) {
                if (observers[i].root !== body) continue;
                observers[i].ob.disconnect();
                observers.splice(i, 1);
                observedRoots.delete(body);
            }
            var initial = body === undefined;
            body = document.body;
            if (!initial && body) safeScan();
        }
        bind();
    }

    function startObserver() {
        safeScan();
        try { watchBody(); } catch (_) {}
        // 渐进式多阶挂载兜底（托盘唤醒/异步组件挂载延迟）
        var delays = [50, 150, 400, 1000, 2500];
        for (var d = 0; d < delays.length; d++) setTimeout(safeScan, delays[d]);
        // 焦点/可见性恢复
        window.addEventListener('focus', safeScan);
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') safeScan();
        });
        // SPA 路由切换
        try {
            var origPush = history.pushState;
            history.pushState = function () {
                var r = origPush.apply(this, arguments);
                setTimeout(safeScan, 50);
                return r;
            };
            var origReplace = history.replaceState;
            history.replaceState = function () {
                var r = origReplace.apply(this, arguments);
                setTimeout(safeScan, 50);
                return r;
            };
            window.addEventListener('popstate', function () { setTimeout(safeScan, 50); });
        } catch (_) {}
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startObserver);
    } else {
        startObserver();
    }

    // 原生菜单翻译入口：localize.py 注入的 preload 钩子会调用它。
    // 用 try/catch 兜底——引擎就算初始化异常，也不能让宿主失去右键菜单。
    try { window.__AGY_ZH_MENU_LABEL__ = translateLabel; } catch (_) {}

    // 调试句柄（F12 控制台可用 window.__AGY_ZH_DEBUG__.stats() 查看运行状态）
    window.__AGY_ZH_DEBUG__ = {
        version: '1.15.6',
        stats: function () {
            return {
                active: true,
                dictSize: Object.keys(DATA.exact || {}).length,
                cacheSize: stringCache.size,
                prefixRules: prefixList.length,
                regexRules: REGEX_RULES.length + literalCount,
                observers: observers.length
            };
        },
        rescan: safeScan,
        translate: translateString,
        translateLabel: translateLabel,
        // 供离线回归使用：判断某个元素是否会被跳过（不产生副作用）
        shouldSkip: function (el) { return judgeElement(el); },
        translateNode: translateNode
    };
})();
