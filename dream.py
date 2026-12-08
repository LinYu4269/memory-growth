# -*- coding: utf-8 -*-
"""dream.py — 离线巩固例程（mini-dreaming）

设计原则（**2026-12-09 经外部审稿更正后重写**）：

  0. **先分清"借了机制"和"借了个词"**（原来含糊，外审直接点破）：
     | 检测器 | 与 Anthropic 那篇的关系 |
     |---|---|
     | D1 近重复段 | **真对应**——对应 dreaming 的"合并重复"，但只是其中一个子动作 |
     | D4 体量/注入层上限 | **真对应**——对应 injected context 必须是"一小层" |
     | D6 跨层溯源 | **弱实现**——对应"用 transcript 校验 memory notes"，但只查
     |             | "注入层的数字在下层能不能找到"，**不是语义校验，也不触发重写** |
     | D2 绝对句 / D3 数字缺口径 / D5 索引登记 | **与那篇无关**，是我们自己制度的合规检查，
     |                     | **不许当"借鉴博客"讲** |
     ⇒ 原来文件头那句"拿原始日志当真值"是**过度声称**：那篇文章的机制是
       **跨层纠错并重写**（用 transcript 发现笔记错了 → 改掉），
       我们做的是**单层模式检测**。此句已降级，勿再引用旧版。

  1. **只生成候选，不裁决**。固定规则判断"什么值得记"会削弱效果（那篇实测：
     写死"只记录失败"使 Opus 5 增益 −0.234、Opus 4.7 −0.150）。
     本脚本因此**不修改任何记忆文件**，只产出一份候选清单，由人或 agent 审后**加注**。
     ⚠️ 注意一个**自反批评**（外审提出，成立）：我们一边引用"固定规则会削弱效果"，
     一边又用 D2/D3/D5 这三套固定规则去"落实"它。回应是——那三条是**制度合规检查**
     （规则过期/数字口径/索引登记），不是"什么值得记"的显著性判断；
     但**显著性判断这一层我们确实一直缺**，所以才有 D7。

  2. **D7 是"预测"，不是"检测"**。那篇文章把记忆定义成
     "对下一次会话需要什么的预测"。脚本无法替 agent 做这个预测（那正是它的论点），
     因此 D7 只**强制提问**：下一任第一分钟最需要知道哪三行？并列出候选素材。
     **答案必须改 BRIEF，不是写进报告。**

  3. **不重写任何记忆**。发现过期的处理方式是 `★ <日期> 追加：已失效…`，不是删除。
     这一条与那篇不同（它的 dreaming 会重写 memory store）——因为我们要求每个数字都能溯源到原始记录
     可追溯"当时为什么这么写"。**借机制，不借写入方式。**

输出：`工作区根/_dreams/dream_<YYYYMMDD>.md`（候选清单）
用法：
    python dream.py                 # 扫默认清单
    python dream.py --limit 20      # 每类最多列几行

检测项：
  D1 近重复段（跨文件）       —— 同一段话在两处以近似措辞出现
  D2 绝对句                   —— 零余量/只能删/不许/一律/最后手段…（新纪律第 1 条要求必核）
  D3 数字缺口径               —— 形如 "47 条 / 245 词 / 12 页" 而附近无括号或日期
  D4 体量与注入层             —— 各文件行数 vs 阈值；BRIEF 顶部表行数（注入层应"小"）
  D5 未登记的参考页           —— 参考/*.md 未出现在 MOC 里（项目规矩：未登记=未创建）

★ 防告警疲劳（关键机制）：
  每条候选带一个**稳定 id**（内容哈希，不是行号——行号会漂）。
  人裁决过的写进 `_dreams/ack.json`，下次跑直接跳过。
  没有这一步，D2/D3 会每次报同样几十上百条，两轮之后清单就没人看了。
  ⇒ 清单必须**越跑越短**，剩下的才是新的。
"""
import os, re, sys, io, json, hashlib, datetime, itertools

# ---------------------------------------------------------------------------
# 路径配置（2026-12-09 改为可移植）
#
# 原来这里写死了作者本机的绝对路径 ⇒ 别人 clone 下来**一行都跑不了**，
# 而那正是本仓库 `失败记录` 第 11 条承认过的罪（"卖的工具自己没用过"）。
#
# 现在的优先级（从高到低）：
#   1. 命令行  --root <路径>
#   2. 环境变量 DREAM_ROOT
#   3. 本脚本旁边的 dream.json（内容 {"root": "...", "targets": [...], "ref_dir": "..."}）
#   4. 当前工作目录（cwd）
#
# 默认扫描的是**本套件自己的布局**（AGENTS.md / MEMORY/*.md / 交接协议.md / 工作日志/），
# 所以在一个刚 `init` 出来的项目里，直接 `python dream.py` 就能跑。
# ---------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(HERE, 'dream.json')


def _load_cfg():
    """读 dream.json。**读不了要吭声**——静默退回默认值会让人以为配置生效了。"""
    if not os.path.exists(CFG_PATH):
        return {}
    for enc in ('utf-8-sig', 'utf-8', 'gbk'):
        try:
            with io.open(CFG_PATH, encoding=enc) as f:
                d = json.load(f)
            if not isinstance(d, dict):
                print('WARN dream.json 不是对象，已忽略')
                return {}
            return d
        except Exception as e:
            last = e
            continue
    print('WARN dream.json 读不了（%s），按默认布局跑' % last)
    return {}


def _arg_root():
    if '--root' in sys.argv:
        i = sys.argv.index('--root')
        if i + 1 < len(sys.argv):
            return os.path.abspath(sys.argv[i + 1])
        print('WARN --root 后面没给路径，忽略')
    return None


_CFG = _load_cfg()
ROOT = _arg_root() or os.environ.get('DREAM_ROOT') or _CFG.get('root') or os.getcwd()
ROOT = os.path.abspath(ROOT)

# 项目根（铺开布局里它可能是子目录）。默认＝ROOT。
PROJ = os.path.abspath(_CFG.get('project') or ROOT)

# 默认目标：**本套件自己的布局**（刚 init 出来的项目就有这些）
_DEFAULT_TARGETS = [
    'AGENTS.md',
    'MEMORY/BRIEF.md',
    'MEMORY/DETAILED.md',
    'MEMORY/MOC.md',
    '交接协议.md',
    'README.md',
]

_cfg_targets = _CFG.get('targets')
if _cfg_targets:
    TARGETS = [p if os.path.isabs(p) else os.path.join(ROOT, p) for p in _cfg_targets]
else:
    TARGETS = [os.path.join(ROOT, p) for p in _DEFAULT_TARGETS]

REF_DIR = os.path.join(PROJ, _CFG.get('ref_dir') or '参考')


# 体量阈值（超过就提示"该上移/该合并"，不是硬错）
SIZE_WARN = {'MANAGER_DETAILED.md': 3000, 'REVIEW_LEDGER.md': 260, '参考': 240}
BRIEF_TOPTABLE_MAX = 40      # 注入层上限：BRIEF 顶部表行数

ABS_PAT = re.compile(r'零余量|只能删|不许(?!说)|一律|最后手段|永远不要|绝对不')
NUM_PAT = re.compile(r'(?<![A-Za-z0-9_])(\d[\d,]{1,9})\s*(条|次|页|词|行|版|家|个)')
DATEISH = re.compile(r'\d{4}-\d{2}|（|\(|口径|时点|当时|存量|截至|截至')

ACK_PATH = os.path.join(ROOT, '_dreams', 'ack.json')


def load_ack():
    """读已裁决清单。**失败必须说出来**——静默退回 {} 会让 ack 悄悄失效
    （与"pandoc 失败也算成功"同一族陷阱：看起来跑了，其实没生效）。"""
    if not os.path.exists(ACK_PATH):
        return {}
    for enc in ('utf-8-sig', 'utf-8', 'gbk'):
        try:
            d = json.load(io.open(ACK_PATH, encoding=enc))
            if not isinstance(d, dict):
                print('WARN ack.json 不是对象，忽略')
                return {}
            return d
        except Exception as e:
            last = e
            continue
    print('WARN ack.json 读不了（%s），本轮按"无 ack"跑 —— 请修好它，否则清单不会变短' % last)
    return {}


def cid(text):
    """稳定 id：归一化内容的前 12 位 sha1。行号会漂，内容不会。"""
    return hashlib.sha1(normalize(text).encode('utf-8')).hexdigest()[:12]


def read(p):
    try:
        return io.open(p, encoding='utf-8').read()
    except Exception:
        return ''


def lines_of(p):
    return read(p).splitlines()


def normalize(t):
    t = re.sub(r'[`*_>#|]', '', t)
    t = re.sub(r'\s+', '', t)
    return t


def paras(text, minlen=60):
    out = []
    for p in re.split(r'\n\s*\n', text):
        n = normalize(p)
        if len(n) >= minlen:
            out.append((n, p.strip().replace('\n', ' ')[:110]))
    return out


def jacc(a, b):
    A, B = set(a), set(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def main():
    limit = 20
    if '--limit' in sys.argv:
        limit = int(sys.argv[sys.argv.index('--limit') + 1])

    # 12-09 修：新项目里还没有 _dreams/，下面 D8 那句 os.listdir 会直接崩。
    # 这个 bug 只在"拿一个刚 init 出来的项目跑"时才出现——**给新用户跑一次才能发现**。
    # 教训：可移植性不是"把路径改成变量"，是"在一台干净的布局上真的跑一遍"。
    os.makedirs(os.path.join(ROOT, '_dreams'), exist_ok=True)

    rep = []
    stat = []
    ack = load_ack()
    n_ack_hit = [0]

    def ack_skip(kind, text):
        """已裁决过就跳过，并计数。"""
        if cid(text) in ack.get(kind, []):
            n_ack_hit[0] += 1
            return True
        return False

    # ---------- D1 近重复段（跨文件） ----------
    pool = []
    for p in TARGETS:
        for n, prev in paras(read(p)):
            pool.append((os.path.basename(p), n, prev))
    d1 = []
    seen = set()
    for (fa, na, pa), (fb, nb, pb) in itertools.combinations(pool, 2):
        if fa == fb:
            continue
        if abs(len(na) - len(nb)) > max(len(na), len(nb)) * 0.4:
            continue
        j = jacc(na, nb)
        if j >= 0.85:
            key = (min(na, nb)[:40])
            if key in seen:
                continue
            seen.add(key)
            if ack_skip('D1', pa):
                continue
            d1.append((j, fa, pa, fb, pb, cid(pa)))
    d1.sort(reverse=True)
    stat.append('D1 近重复段：%d 对' % len(d1))

    # ---------- D2 绝对句 ----------
    d2 = []
    for p in TARGETS:
        for i, ln in enumerate(lines_of(p), 1):
            if ABS_PAT.search(ln):
                if ack_skip('D2', ln.strip()):
                    continue
                d2.append((os.path.basename(p), i, ln.strip()[:120], cid(ln.strip())))
    stat.append('D2 绝对句：%d 处' % len(d2))

    # ---------- D3 数字缺口径 ----------
    # 2026-12-09 两次修正，记录在此以免后人重踩：
    #   ① 原版只看同行 ±40 字符 → 把"日期写在小节标题里"的条目全报成缺口径（155 条）。
    #   ② 加了小节标题日期过滤后仍有 48 条，绝大多数是**表格单元格里的计数**
    #      （`52 条 subtype`、`87 条 noop`）。它们已经点名了自己在数什么 ⇒ **那本身就是口径**。
    #   ⇒ **"口径"≠"附近有日期"**。口径可以是"在数什么东西 / 哪个版本 / 哪一轮"。
    #   ⇒ 因此把 D3 的射程缩到**注入层与制度文件**（那几个文件里的裸数字才会误导人）；
    #      DETAILED／台账是证据日志，数字天然挂在带日期的小节下，不扫。
    HEAD_PAT = re.compile(r'^#{1,4}\s|^\*\*[★\s]*[0-9]{1,2}-[0-9]{1,2}|^### ')
    SECTION_DATE = re.compile(r'[0-9]{1,2}-[0-9]{1,2}|[0-9]{4}-[0-9]{2}|11-[0-9]{2}|12-[0-9]{2}')
    D3_NAMES = ('MANAGER_BRIEF.md', 'AGENTS.md', 'MOC.md', 'TO_MANAGER_11.md',
                'README.md', '素材索引.md', '长期目标与选题口径.md')
    D3_TARGETS = [p for p in TARGETS if os.path.basename(p) in D3_NAMES]
    d3 = []
    for p in D3_TARGETS:
        cur_head = ''
        for i, ln in enumerate(lines_of(p), 1):
            if HEAD_PAT.match(ln):
                cur_head = ln.strip()[:90]
            for m in NUM_PAT.finditer(ln):
                s, e = m.start(), m.end()
                ctx = ln[max(0, s - 40):min(len(ln), e + 40)]
                if DATEISH.search(ctx):
                    continue
                if cur_head and SECTION_DATE.search(cur_head):
                    continue
                if ack_skip('D3', ln.strip()):
                    break
                d3.append((os.path.basename(p), i, m.group(0).strip(), ln.strip()[:100], cid(ln.strip()),
                           cur_head))
                break
    stat.append('D3 注入层/制度文件里的裸数字：%d 处（射程已收窄，见脚本注释）' % len(d3))

    # ---------- D4 体量与注入层 ----------
    d4 = []
    for p in TARGETS + [REF_DIR]:
        name = os.path.basename(p) or '参考'
        if os.path.isdir(p):
            fs = [f for f in os.listdir(p) if f.endswith('.md')]
            n = len(fs)
            if n > SIZE_WARN.get('参考', 10**9):
                d4.append(('参考/', '%d 个 md' % n, '超过 %d → 考虑合并/建主题页' % SIZE_WARN['参考']))
            continue
        n = len(lines_of(p))
        lim = SIZE_WARN.get(name)
        if lim and n > lim:
            d4.append((name, '%d 行' % n, '超过 %d → 该上移/合并' % lim))
    # BRIEF 顶部表行数
    brief = lines_of(TARGETS[0])
    top = 0
    for ln in brief:
        if ln.startswith('|'):
            top += 1
        elif top > 0 and ln.strip() == '':
            continue
        elif top > 0:
            break
    if top > BRIEF_TOPTABLE_MAX:
        d4.append(('MANAGER_BRIEF.md', '顶部表 %d 行' % top, '注入层上限 %d → 该瘦身（超出的上移、只留指针）' % BRIEF_TOPTABLE_MAX))
    # 表征/语料比（12-09 加，依据：那篇文章 Figure 12 —— wiki 长到语料的 1.77 倍，等于没抽象）
    try:
        ref_bytes = sum(os.path.getsize(os.path.join(REF_DIR, f))
                        for f in os.listdir(REF_DIR) if f.endswith('.md'))
        det_bytes = os.path.getsize(os.path.join(PROJ, 'MANAGER_DETAILED.md'))
        ratio = ref_bytes / float(det_bytes) if det_bytes else 0
        if ratio > 1.0:
            d4.append(('参考/ 表征层', '%.2f× DETAILED' % ratio,
                       '表征比语料还大 ⇒ 没抽象（他们 1.77× 翻车）；该合并/删冗余'))
        stat.append('表征/语料比：参考/ %d KB ÷ DETAILED %d KB = **%.2f×**（>1.0 会告警）'
                    % (ref_bytes / 1024, det_bytes / 1024, ratio))
    except Exception:
        pass
    stat.append('D4 体量告警：%d 条（BRIEF 顶部表 %d 行 / 上限 %d）' % (len(d4), top, BRIEF_TOPTABLE_MAX))

    # ---------- D5 未登记的参考页 ----------
    moc = read(os.path.join(PROJ, 'MOC.md'))
    d5 = []
    if os.path.isdir(REF_DIR):
        for f in sorted(os.listdir(REF_DIR)):
            if not f.endswith('.md'):
                continue
            stem = os.path.splitext(f)[0]
            if stem not in moc:
                d5.append(f)
    stat.append('D5 未在 MOC 登记的参考页：%d 个' % len(d5))

    # ---------- D8 跨会话模式发现（12-09 加） ----------
    # 依据：那篇文章第 18 页 ——「只在单个会话里写笔记，看不到跨会话的共同错误；
    #       dreaming 能跨多个会话找共同模式」。我们的 dream.py 原来只看**当次快照**，
    #       等于每轮从零开始。D8 读历次报告，找出**反复出现**的同一类候选。
    d8 = []
    try:
        dream_dir = os.path.join(ROOT, '_dreams')
        today_name = 'dream_%s.md' % datetime.date.today().strftime('%Y%m%d')
        hist = sorted(f for f in os.listdir(dream_dir)
                      if f.startswith('dream_') and f.endswith('.md') and f != today_name)
        from collections import Counter
        cnt = Counter()
        sample = {}
        for f in hist[-8:]:                     # 只看最近 8 份，避免越跑越慢
            for ln in lines_of(os.path.join(dream_dir, f)):
                m = re.match(r'^- `([^`:]+):\d+`(?: `id=\w{12}`)? \*\*(.+?)\*\*', ln)
                if m:
                    key = (m.group(1), m.group(2))
                    cnt[key] += 1
                    sample.setdefault(key, ln.strip()[:110])
        d8 = [(k, c, sample[k]) for k, c in cnt.items() if c >= 2]
        d8.sort(key=lambda x: -x[1])
    except Exception as e:
        d8 = [(('读取失败', str(e)[:50]), 0, '')]
    stat.append('D8 跨会话反复出现的候选：%d 类（历史报告 %d 份）'
                % (len(d8), len([f for f in os.listdir(os.path.join(ROOT, '_dreams'))
                                 if f.startswith('dream_') and f.endswith('.md')])))

    # ---------- D6 跨层溯源：BRIEF 里的数字，能不能在 DETAILED 找到出处 ----------
    # 这是补外审指出的最大缺口：原来 dream.py 只做"单层模式检测"，
    # 没有"用下层（transcript）校验上层（注入层）的陈述"。此检测器做最便宜的那一版。
    d6 = []
    try:
        brief_txt = read(TARGETS[0])
        detail_txt = normalize(read(os.path.join(PROJ, 'MANAGER_DETAILED.md')))
        ledger_txt = normalize(read(os.path.join(PROJ, 'REVIEW_LEDGER.md')))
        pool_txt = detail_txt + ledger_txt
        seen_tok = set()
        for m in re.finditer(r'(\d[\d,]{2,})\s*(词|条|行|页|次|版|个|%)?', brief_txt):
            tok = m.group(1)
            if tok in seen_tok:
                continue
            seen_tok.add(tok)
            if normalize(tok) not in pool_txt:
                ctx = brief_txt[max(0, m.start() - 45):m.end() + 30].replace('\n', ' ')
                d6.append((tok, ctx.strip()[:110]))
    except Exception as e:
        d6.append(('读取失败', str(e)[:80]))
    stat.append('D6 BRIEF 数字在下层找不到出处：%d 个（**跨层校验**，必须人判）' % len(d6))

    # ---------- D7 晋升（必须由 agent 回答，脚本不替它猜） ----------
    # 外审指出：我们做了"检测"，没做"预测"——没有环节要求回答
    # "下一次会话开始的那一刻，最需要知道的是什么"，据此决定晋升什么进注入层。
    # 这一项无法机械化（那正是博客的论点），所以脚本只**强制提问**并列出候选素材。
    promo = []
    try:
        recent = []
        det_lines = lines_of(os.path.join(PROJ, 'MANAGER_DETAILED.md'))
        for i, ln in enumerate(det_lines, 1):
            if '★' in ln and len(ln.strip()) > 20:
                recent.append((i, ln.strip()[:150]))
        brief_txt2 = read(TARGETS[0])
        for i, ln in recent[-40:]:
            head = ln[:28]
            if head and head not in brief_txt2:
                promo.append((i, ln))
    except Exception:
        pass

    # ---------- 写报告 ----------
    today = datetime.date.today().strftime('%Y%m%d')
    outdir = os.path.join(ROOT, '_dreams')
    os.makedirs(outdir, exist_ok=True)
    out = os.path.join(outdir, 'dream_%s.md' % today)
    w = []
    w.append('# dream_%s · 离线巩固候选清单\n' % today)
    w.append('> **本文件只列候选，不做裁决、不改任何文件。**')
    w.append('> 处理方式：逐条判断 → 该改的改**源文件** → 需要留痕的**加注**（`★ <日期> 追加：…`），**不要删历史**。')
    w.append('> 设计依据：Anthropic《The components of agent memory》2026-11-06（固定规则判断显著性会削弱效果，故本脚本只给候选）。\n')
    w.append('## 0 汇总\n')
    for s in stat:
        w.append('- ' + s)
    w.append('- **已裁决跳过：%d 条**（`_dreams/ack.json`）' % n_ack_hit[0])
    w.append('')
    w.append('### 怎么裁决（重要）\n')
    w.append('- 判断「这条**是对的**，不用改」 ⇒ 把它的 `id` 加进 `_dreams/ack.json` 对应的 `D1/D2/D3` 数组，**以后不再报**。')
    w.append('- 判断「这条**该改**」 ⇒ 改**源文件**；需要留痕的加注 `★ <日期> 追加：…`，**不要删历史**。')
    w.append('- 清单必须**越跑越短**。若连续两轮都是几十上百条，说明没人裁决 —— 那 dream 就等于没做。\n')

    if d1:
        w.append('## D1 近重复段（跨文件，Jaccard ≥ 0.85）\n')
        for j, fa, pa, fb, pb, k in d1[:limit]:
            w.append('- **%.2f** `%s` ↔ `%s`  `id=%s`' % (j, fa, fb, k))
            w.append('    - %s' % pa)
            w.append('    - %s' % pb)
        w.append('')
    if d2:
        w.append('## D2 绝对句（新纪律第 1 条：必核"这条在防谁"）\n')
        for fa, i, ln, k in d2[:limit]:
            w.append('- `%s:%d` `id=%s` %s' % (fa, i, k, ln))
        w.append('')
    if d3:
        w.append('## D3 数字缺口径（候选，噪声高）\n')
        w.append('> 判断标准：这个数字**有没有写明"什么口径、什么时候的"**。写着的不动。\n')
        for fa, i, tok, ln, k, head in d3[:limit]:
            w.append('- `%s:%d` `id=%s` **%s** — %s' % (fa, i, k, tok, ln))
            if head:
                w.append('    - 所在小节：%s' % head)
        w.append('')
    if d4:
        w.append('## D4 体量与注入层\n')
        for name, val, hint in d4:
            w.append('- `%s` %s —— %s' % (name, val, hint))
        w.append('')
    if d5:
        w.append('## D5 未在 MOC 登记的参考页（项目规矩：未登记 = 未创建）\n')
        for f in d5[:limit]:
            w.append('- `参考/%s`' % f)
        w.append('')

    if d8:
        w.append('## D8 跨会话反复出现的候选（**这些才是系统性问题，不是一次性噪音**）\n')
        w.append('> 依据：那篇文章第 18 页——只在单次会话里看，看不见跨会话的共同错误；'
                 'dreaming 能跨多个会话找共同模式。下面每一类都在**≥2 份历史报告**里出现过。\n')
        for (fa, tok), c, sm in d8[:limit]:
            w.append('- **%s ×%d 次**（`%s`）' % (tok, c, fa))
            w.append('    - 样例：%s' % sm)
        w.append('')

    if d6:
        w.append('## D6 跨层溯源（**注入层 → 原始日志**：BRIEF 里的数字在下层找不到出处）\n')
        w.append('> 这是"拿原始日志当真值校验上层记忆"的最便宜版本。'
                 '命中的**不一定是错的**——也可能是下层本就不必写这个数；但每一条都要人判一次。\n')
        for tok, ctx in d6[:limit]:
            w.append('- **%s** —— %s' % (tok, ctx))
        w.append('')

    w.append('## D7 晋升工作表（**必须由 agent 亲手回答，脚本不代猜**）\n')
    w.append('> 外审意见：我们只做了"检测"，没做"预测"——没有任何环节要求回答')
    w.append('> **"下一次会话开始的那一刻，最需要知道的是什么"**，并据此决定晋升什么进注入层（BRIEF）。\n')
    w.append('**请回答这三问，答案直接改 `MANAGER_BRIEF.md`（不是写在这里）：**\n')
    w.append('1. 下一任**第一分钟**最需要知道的是哪 **3 行**？现在它在 BRIEF 里吗？不在 ⇒ 晋升进去。')
    w.append('2. BRIEF 顶部表里有哪些行**已经不再影响任何现行决定**？⇒ 降级/删除（只留指针）。')
    w.append('3. 这一轮里哪个判断**只存在于对话、不在任何文件里**？⇒ 落盘。\n')
    if promo:
        w.append('**候选素材（DETAILED 里带 ★ 且 BRIEF 未提及的近期条目，共 %d 条，列前 %d）：**\n'
                 % (len(promo), min(limit, len(promo))))
        for i, ln in promo[-limit:]:
            w.append('- `DETAILED:%d` %s' % (i, ln))
        w.append('')
    else:
        w.append('（DETAILED 里没有"带 ★ 且 BRIEF 未提及"的条目）\n')

    io.open(out, 'w', encoding='utf-8').write('\n'.join(w) + '\n')
    print('dream -> %s' % out)
    for s in stat:
        print('  ' + s)


if __name__ == '__main__':
    main()
