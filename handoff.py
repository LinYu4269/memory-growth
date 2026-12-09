#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""handoff.py — 三条命令，剩下的它做。

用法:
    python handoff.py init ../我的项目      # 从零到可用（问 2 个问题）
    python handoff.py start                 # 开工（问 2 个问题，30 秒）
    python handoff.py done 小王             # 收工：生成交接件草稿
    python handoff.py check                 # 自检

设计原则:
    有限输入 · 确定输出 · 可读的失败
    只有两个问题必须由人回答：现在卡在哪 / 等谁 —— 其余全给默认值。
"""
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
# 套件资源所在目录：散装套件里就是脚本同级；DSH Skill 布局里在 ../assets
KIT = HERE if (HERE / "AGENTS-mini.md").exists() else HERE.parent / "assets"
BRIEF = Path("MEMORY/BRIEF.md")
AGENTS = Path("AGENTS.md")
LICENSE = Path("LICENSE")
LOG_DIR = Path("工作日志")
HANDOFF_DIR = Path("交接件")
COPY_ITEMS = [
    "README.md", "为什么.md", "AGENTS.md", "交接协议.md", "工作日志模板.md",
    "失败记录.md", "免责与边界.md", "粘贴给客户端的系统提示词.md", "LICENSE", "doctor.py", "handoff.py",
    "MEMORY", "demo",
]
FIELD_NOW = "现在在干什么"
FIELD_BLOCK = "卡在哪 / 等谁"
FIELD_NEXT = "下一步（按序）"


def ask(prompt, default=""):
    """问一个问题；回车＝用默认值；控制台不支持中文输入时也退回默认值。"""
    shown = " [%s]" % default if default else ""
    try:
        ans = input("%s%s: " % (prompt, shown)).strip()
    except (EOFError, UnicodeDecodeError, OSError):
        ans = ""
    return clean(ans or default)


def clean(s):
    """去掉控制台误码产生的孤立代理字符和看不见的零宽字符（BOM/ZWSP），保证能写成 UTF-8。"""
    s = (s or "").replace("\ufeff", "").replace("\u200b", "")
    try:
        return s.encode("utf-8", "replace").decode("utf-8").strip()
    except Exception:
        return ""


def write_atomic(path, text):
    """先写临时文件再替换：中途失败也不会把原文件写坏。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def looks_like_command(s):
    """用户经常把命令或给 agent 的指令粘到"这里填一句话"里 —— 挡一下，别让它写进 BRIEF。"""
    t = (s or "").strip().lower()
    if not t:
        return False
    bad = ("python", "pip", "handoff.py", "doctor.py", "读 ", "read ", "```", "/", "\\")
    return any(b in t for b in bad) or t.startswith(("read", "cd", "python"))


def ask_text(prompt, default=""):
    """要一句话，不要命令。最多重问 3 次，仍不合格就用默认值。"""
    for _ in range(3):
        v = ask(prompt, default)
        if not looks_like_command(v):
            return v
        print("  ⚠ 这看起来是命令或指令，不是一句话。这里只填一个短语（例如「整理三月发票」）。")
        print("    （要给 agent 的指令、要跑的命令，请在 DSH 会话或终端里用，别填在这里。）")
    return clean(default)


def die(msg):
    print("\n✗ " + msg)
    sys.exit(1)


def ok(msg):
    print("✓ " + msg)


# --- 读写 BRIEF（只动表格里那三行的右侧单元格，别的不碰）-------------------

def brief_get():
    if not BRIEF.exists():
        return {}
    text = BRIEF.read_text(encoding="utf-8")
    out = {}
    for key in (FIELD_NOW, FIELD_BLOCK, FIELD_NEXT):
        m = re.search(r"^\|\s*" + re.escape(key) + r"\s*\|(.*)\|\s*$", text, re.MULTILINE)
        if m:
            out[key] = m.group(1).strip()
    return out


def brief_set(values):
    if not BRIEF.exists():
        die("找不到 MEMORY/BRIEF.md —— 先运行：python handoff.py init")
    text = BRIEF.read_text(encoding="utf-8")
    hits = 0
    for key, val in values.items():
        if val is None:
            continue
        pat = re.compile(r"^(\|\s*" + re.escape(key) + r"\s*\|)(.*)(\|\s*)$", re.MULTILINE)
        text, n = pat.subn(lambda m: m.group(1) + " " + val.strip() + " " + m.group(3), text)
        hits += n
    if hits < 2:  # 少于 2 行没匹配上 = 表格结构变了，宁可不写
        die("BRIEF 的活数字表结构不对（只匹配到 %d 行），我没有改动任何内容。\n"
            "  请手动确认 MEMORY/BRIEF.md 里有这三行：%s / %s / %s" % (hits, FIELD_NOW, FIELD_BLOCK, FIELD_NEXT))
    if len(text) < len(BRIEF.read_text(encoding="utf-8")) * 0.5:
        die("新内容比原文短了一半以上，像是出错了，我没有改动任何内容。")
    write_atomic(BRIEF, text)
    ok("BRIEF 已更新（%d 行）" % hits)


# --- 四个命令 -------------------------------------------------------------

def cmd_init(argv):
    here = "--here" in argv
    mini = "--mini" in argv
    rest = [a for a in argv if a not in ("--here", "--mini")]
    target = Path(".") if here else Path(clean(rest[0]) if rest else ".")
    if target.resolve() == HERE:
        die("这就是套件目录本身。请给它一个目标目录，例如：python handoff.py init ../我的项目")
    target.mkdir(parents=True, exist_ok=True)
    print("→ 正在把%s套件复制到：%s\n" % ("【小项目版】" if mini else "", target.resolve()))
    if mini:
        # 小项目版：只装能立刻用起来的四件，其余一律不装
        shutil.copy2(KIT / "AGENTS-mini.md", target / "AGENTS.md")
        (target / "MEMORY").mkdir(exist_ok=True)
        write_atomic(target / "MEMORY" / "BRIEF.md", BRIEF_MINI)
        shutil.copy2(KIT / "粘贴给客户端的系统提示词.md", target / "粘贴给客户端的系统提示词.md")
        for tool in ("doctor.py", "handoff.py"):
            src = HERE / tool if (HERE / tool).exists() else KIT / tool
            shutil.copy2(src, target / tool)
    else:
        for item in COPY_ITEMS:
            src = HERE / item
            if not src.exists():
                continue
            dst = target / item
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
    (target / LOG_DIR).mkdir(exist_ok=True)
    (target / HANDOFF_DIR).mkdir(exist_ok=True)

    if mini:
        print("装好了 4 件：AGENTS.md（给 agent 读的一页）、MEMORY/BRIEF.md、handoff.py、doctor.py")
        print("别的都不用管——你的 agent 会按 AGENTS.md 里的『生成协议』自己长出交接件和工作日志。\n")
    else:
        print("两个问题，填完就可以开始（回车＝跳过，以后再改也行）：")
    if not mini:
        who = ask("1/2 谁拍板（你的名字或称呼）", "我")
        what = ask("2/2 这个项目一句话是什么", "（还没想好）")
        for rel, pairs in (
            (AGENTS, [("<<谁拍板>>", who), ("<<一句话>>", what), ("<<agent 的角色名>>", "经理")]),
        ):
            p = target / rel
            if not p.exists():
                continue
            t = p.read_text(encoding="utf-8")
            for a, b in pairs:
                t = t.replace(a, b)
            write_atomic(p, t)
        # 版权行改成用户自己：装出来的项目归他，不继承我们的署名
        lic = target / "LICENSE"
        if lic.exists():
            t = lic.read_text(encoding="utf-8")
            t = re.sub(r"^Copyright \(c\) \d{4} .*$", "Copyright (c) %d %s" % (date.today().year, who),
                       t, count=1, flags=re.MULTILINE)
            write_atomic(lic, t)
    print()
    ok("建好了。下一步照着念：")
    print("    cd %s" % target)
    print("    python handoff.py start     （开工，问两个问题）")


def cmd_start(_argv):
    if not BRIEF.exists():
        die("还没初始化。先运行：python handoff.py init ../我的项目")
    cur = brief_get()
    print("开工。三个框，填最要紧的那部分（**每一问按回车就过，等于用方括号里的默认值**）：\n")
    now = ask_text("1/3 这一轮你在干什么（一句话）", cur.get(FIELD_NOW, "清理待办"))
    block = ask_text("2/3 卡在哪 / 等谁（没人等 ＝ 直接回车）", cur.get(FIELD_BLOCK, "无"))
    nxt = ask_text("3/3 下一步具体动作（一句话，回车 ＝ 待定）", cur.get(FIELD_NEXT, "待定"))
    brief_set({FIELD_NOW: now, FIELD_BLOCK: block, FIELD_NEXT: "① " + nxt})

    LOG_DIR.mkdir(exist_ok=True)
    key = re.sub(r"[\\/:*?\"<>|\s]+", "", now)[:12] or "本轮"
    log = LOG_DIR / ("%s_%s.md" % (date.today().strftime("%Y%m%d"), key))
    if log.exists():
        ok("本轮日志已存在：%s（不覆盖）" % log.as_posix())
    else:
        log.write_text(DRAFT_LOG.format(d=date.today().isoformat(), now=now, key=key),
                       encoding="utf-8", newline="\n")
        ok("日志草稿：%s" % log.as_posix())
    print("\n干完活，回来跑一行：\n    python handoff.py done <接手方名字>")


def _run_dream():
    """交接前的**强制前置**：跑一次离线巩固（dream.py）。

    为什么硬挂在这里（2026-12-09，外部审稿意见）：
      把"每次交接前跑 dream"写在协议里，等于**靠人自觉**——实测共识是自觉不会发生。
      而 `done` 是每次工作结束时**必然发生**的动作，所以挂在它是把"纸面要求"变成
      "流程依赖"。成本几秒（纯标准库、不调模型、不联网）。

    失败**不阻塞**交接（交接件仍然生成），但必须显式报出来——
    宁可让人看见"巩固没成功"，也不要安静跳过。
    """
    script = HERE / "dream.py"
    if not script.exists():
        print("→ 离线巩固：跳过（本套件目录里没有 dream.py）")
        return None
    print("→ 离线巩固（dream）…")
    try:
        r = subprocess.run([sys.executable, str(script)], cwd=str(HERE),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=180)
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
    except Exception as e:
        print("  ! dream 没能跑起来：%s（交接继续，但这一轮没有巩固）" % e)
        return None
    if r.returncode != 0:
        print("  ! dream 返回码 %d（交接继续，但巩固没成功）" % r.returncode)
        if err:
            print("    " + err.splitlines()[-1][:200])
        return None
    print(out)
    try:
        last = HERE.parent / "_dreams" / "last_dream.txt"
        last.parent.mkdir(exist_ok=True)
        last.write_text(date.today().isoformat(), encoding="utf-8")
    except Exception:
        pass
    return out


def cmd_done(argv):
    cur = brief_get()
    if not cur:
        die("找不到 BRIEF 的三行状态。先运行：python handoff.py start")
    _run_dream()
    who = clean(argv[0]) if argv else ask("交给谁（名字）", "下一位")
    last = ask_text("上一句话最后在谈什么（一句话，回车 ＝ 无）", cur.get(FIELD_BLOCK, "无"))
    HANDOFF_DIR.mkdir(exist_ok=True)
    path = HANDOFF_DIR / ("TO_%s.md" % re.sub(r"[\\/:*?\"<>|\s]+", "", who))
    if path.exists():
        path = HANDOFF_DIR / ("TO_%s_%s.md" % (re.sub(r"[\\/:*?<>|\s]+", "", who), date.today().strftime("%Y%m%d")))
    path.write_text(DRAFT_HANDOFF.format(d=date.today().isoformat(), who=who,
                                         now=cur.get(FIELD_NOW, "未载明"),
                                         block=cur.get(FIELD_BLOCK, "未载明"),
                                         nxt=cur.get(FIELD_NEXT, "未载明"),
                                         last=last),
                    encoding="utf-8", newline="\n")
    ok("交接件草稿：%s" % path.as_posix())
    print("    接着做两件事（都在这个文件里改，5 分钟）：")
    print("      1) §2 补上「谁在等什么」   2) §4 写清「哪些线不要碰」")
    print("\n然后自检：\n    python handoff.py check")


def cmd_skill_install(argv):
    """把本套件安装成一枚 DSH Skill：<工作区>/.dsh/skills/handoff-growth/"""
    to = None
    if "--to" in argv:
        i = argv.index("--to")
        to = Path(clean(argv[i + 1])) if len(argv) > i + 1 else None
    root = (to if to else Path.cwd() / ".dsh" / "skills") / "handoff-growth"
    src_skill = HERE / "skill" / "SKILL.md"
    if not src_skill.exists():
        die("找不到 skill/SKILL.md —— 请在套件目录里运行本命令")
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_skill, root / "SKILL.md")
    for tool in ("handoff.py", "doctor.py"):
        shutil.copy2(HERE / tool, root / "scripts" / tool)
    shutil.copy2(HERE / "AGENTS-mini.md", root / "assets" / "AGENTS-mini.md")
    ok("Skill 已安装：%s" % root)
    print("\n装完这样用（在一个项目里）：")
    print("    python %s init --mini <项目目录>" % (root / "scripts" / "handoff.py").as_posix())
    print("之后在 DSH 里说「继续 / 上次做到哪」就会触发这枚 skill。")
    print("\n自检：python %s" % (root / "scripts" / "doctor.py").as_posix())
    return 0


def cmd_check(_argv):
    doc = Path("doctor.py")
    if not doc.exists():
        die("找不到 doctor.py")
    print("→ 跑自检…\n")
    code = subprocess.run([sys.executable, str(doc)], cwd=".").returncode
    print("\n%s" % ("✗ 有 BAD：照上面提示改那一行，改完再跑一次。" if code else "✓ 通过。可以交接了。"))
    return code


DRAFT_LOG = """# {d}_第N轮_{key}

- 身份：第 N 轮（一句话：{now}）
- 触发：（这一轮是被谁/什么触发的？原话最好——待补）
- 我做了什么：3–7 条，每条附【证据：文件路径或命令】；没做完写"未完成"
- 我判错的地方：【错在哪 + 当时凭什么这么判 + 谁发现】；没有写"无"
- 异议保留：我不同意但被否的判断 + 我当时的理由（≤1 句）+ 谁拍板的；无则"无"
- 本任内没做的标准手段：无
- 我做的承诺：【承诺 / 到件条件（谁·什么件·到期日）/ 落点 / 下一任是否已接】；无则"无"
- 决策者的重要方向：原话 1–3 句 + "我的解读：≤1 句"
- 本期间阶段/口径是否变化：无
- 只存在于对话的判断：无
- 未决 / 给下一任：1–3 条
- 不确定清单：未载明

页脚：{d} / handoff.py 生成
"""

DRAFT_HANDOFF = """# TO_{who}（{d}）

## §0 断点：上一次对话最后在谈什么
{last}

> 下一步谁开口：（待填）

## §1 一句话现状
{now}｜卡在：{block}｜下一步：{nxt}
（活数字只在 `MEMORY/BRIEF.md` 顶部表，这里不抄）

## §2 开放线程
| # | 线程 | 状态 | 等谁 | 下一步 | 触发条件 |
|---|---|---|---|---|---|
| T1 | （待填） | 进行中 | （待填） | （待填） | （待填） |

## §3 闸门（不满足就停手）
- （治的伤：哪一次——待填）

## §4 意愿
- 想推：（待填）
- 明确不做 / 不做现在：（待填）
- 忌：①（待填） ②（待填）

## 接手方第一步
只读本文件 §0/§2 + `MEMORY/BRIEF.md` 顶部表，然后回一句"我先接 T1"。
"""

BRIEF_MINI = """# MEMORY/BRIEF.md · 活状态（只装"当下"，别往里塞历史）

> 规则：**开工读、收工写**；就三行，别加长。上限 150 行。

## ★ 活数字表（只信这张表）

| 项 | 当前值 |
|---|---|
| 现在在干什么 | （还没开始） |
| 卡在哪 / 等谁 | 无 |
| 下一步（按序） | （待定） |

## ⚠ 避坑（**≤3 行**，只放"再犯一次就出事"的）

> 这一节是给**下一次开局的你**看的。`失败记录.md` 会越来越长，**没人会去读它**；
> 所以每次收工，从里面挑**最会咬人的一条**搬到这儿，写一句话，换掉旧的。

- `<<例：改带复选框的清单前，先数一遍 '^- [ ]' 有几条——上次有一项被挤进标题行，工具看不见，人眼也漏了>>`
- `<<例：读"活数字"要锁定到那一行，不能全文搜第一个匹配——上次抓到的是两周前的旧值>>`

## 指针

- 上次交接（四句话：谈到哪 / 卡在哪 / 下一步 / 不要碰什么）→ `交接件/`
- 这一轮做了什么、判错在哪 → `工作日志/`
- 项目变大了、文件多到记不住 → 那时再建索引（`MOC`）与证据层（`DETAILED`）
"""

COMMANDS = {"init": cmd_init, "start": cmd_start, "done": cmd_done,
            "check": cmd_check, "skill-install": cmd_skill_install}


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    fn = COMMANDS.get(sys.argv[1])
    if not fn:
        print(__doc__)
        return 2
    return fn(sys.argv[2:]) or 0


if __name__ == "__main__":
    sys.exit(main())
