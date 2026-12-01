#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""doctor.py — agent-handoff-kit 通用自检

用法:
    python doctor.py            自检（有 BAD 则退出码 1）
    python doctor.py --update   有意改动行数后，更新行数基线

检查项:
    1. 必需文件存在
    2. 编码与行尾（无 BOM / 无裸 CR / 末尾有换行）
    3. MOC 登记（未登记 = 未创建）
    4. 工作日志字段完整
    5. 行数突变（骤减 = 疑似整篇被脚本重写）
    6. BRIEF 行数上限
    7. 未填的 <<占位符>> 残留

设计原则: 只查"文件是不是还是那个文件"这类结构问题——这类问题自检最容易漏。
"""
import json
import sys
from pathlib import Path

try:  # Windows 控制台默认不是 UTF-8，别让打印把脚本搞崩
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".doctor_state.json"
LOG_DIR_NAME = "工作日志"
BRIEF = ROOT / "MEMORY" / "BRIEF.md"
MOC = ROOT / "MEMORY" / "MOC.md"
BRIEF_MAX_LINES = 150
SHRINK_RATIO = 0.7          # 行数掉到 70% 以下 ⇒ BAD
GROW_FACTOR = 2.0           # 行数翻倍以上且原文件 >20 行 ⇒ WARN

REQUIRED = [
    "MEMORY/BRIEF.md",          # 两种装法都必须有
]
REQUIRED_AGENT = ["AGENTS.md", "AGENTS-mini.md"]   # 二者有其一即可
OPTIONAL = [                  # 有就检查，没有不报错（小项目版不需要）
    "README.md", "为什么.md", "交接协议.md", "工作日志模板.md",
    "MEMORY/MOC.md", "MEMORY/DETAILED.md",
    "失败记录.md", "免责与边界.md", "LICENSE", "handoff.py", "doctor.py",
]
# 这几份是套件自身的元文件，不要求在 MOC 登记
REGISTER_EXEMPT = {"README.md", "MEMORY/MOC.md", "免责与边界.md", "为什么.md"}
# 这两个目录是"生成物"：每跑一次就多一份，不可能逐个登记（目录本身在 MOC 里登记了）
REGISTER_EXEMPT_DIRS = {"工作日志", "交接件"}
CORE_LOG_FIELDS = ["我做了什么", "我判错的地方"]          # 缺了就 BAD
FULL_LOG_FIELDS = ["异议保留", "只存在于对话的判断", "未决 / 给下一任"]  # 缺了只 WARN（小项目可省）

ok, warn, bad = [], [], []


def add(kind, msg, detail=""):
    {"ok": ok, "warn": warn, "bad": bad}[kind].append((msg, detail))


def read_text(p):
    return p.read_bytes()


def md_files():
    return sorted(p for p in ROOT.rglob("*.md") if p.is_file())


def check_required():
    missing = [r for r in REQUIRED if not (ROOT / r).exists()]
    if missing:
        add("bad", "缺少必需文件", ", ".join(missing))
    if not any((ROOT / a).exists() for a in REQUIRED_AGENT):
        add("bad", "缺少 AGENTS 文件（%s 任一）" % " / ".join(REQUIRED_AGENT), "")
    if not missing and any((ROOT / a).exists() for a in REQUIRED_AGENT):
        add("ok", "必需文件齐全", "（%d 项 + AGENTS）" % len(REQUIRED))
    have = [o for o in OPTIONAL if (ROOT / o).exists()]
    if have:
        add("ok", "可选文件在位", "%d / %d（小项目版可缺）" % (len(have), len(OPTIONAL)))


def check_encoding():
    problems = []
    mixed = []
    for p in md_files():
        raw = read_text(p)
        rel = p.relative_to(ROOT).as_posix()
        if raw.startswith(b"\xef\xbb\xbf"):
            problems.append((rel, "UTF-8 BOM"))
        if raw and not raw.endswith(b"\n"):
            problems.append((rel, "末尾缺换行"))
        # 行尾：全 CRLF 或全 LF 都算合格（不同系统检出不同）；混合才报错
        crlf = raw.count(b"\r\n")
        lf_only = raw.count(b"\n") - crlf
        if crlf and lf_only:
            mixed.append((rel, "CRLF %d 行 / LF %d 行 混用" % (crlf, lf_only)))
    for rel, why in problems:
        add("bad", "编码/行尾问题", rel + ": " + why)
    for rel, why in mixed:
        add("bad", "行尾混用（同文件里 CRLF 与 LF 都有）", rel + ": " + why)
    if not problems and not mixed:
        add("ok", "编码与行尾干净（无 BOM / 行尾一致 / 末尾有换行）")


def check_moc():
    if not MOC.exists():
        return add("warn", "没有 MEMORY/MOC.md（小项目版可以不建；文件多起来再建）", "")
    text = MOC.read_text(encoding="utf-8", errors="replace")
    unregistered = []
    for p in md_files():
        rel = p.relative_to(ROOT).as_posix()
        if rel in REGISTER_EXEMPT:
            continue
        if rel.split("/")[0] in REGISTER_EXEMPT_DIRS:
            continue
        if p.name in text or rel in text:
            continue
        unregistered.append(rel)
    if unregistered:
        add("bad", "未在 MEMORY/MOC.md 登记（未登记 = 未创建）", ", ".join(unregistered))
    else:
        add("ok", "所有 md 已在 MOC 登记", "")


def check_logs():
    log_dir = ROOT / LOG_DIR_NAME
    if not log_dir.is_dir():
        return add("bad", "日志目录不存在", LOG_DIR_NAME)
    files = [p for p in sorted(log_dir.rglob("*.md")) if "模板" not in p.name]
    if not files:
        return add("warn", "日志目录里还没有任何日志", "")
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        missing = [f for f in CORE_LOG_FIELDS if f not in text]
        if missing:
            add("bad", "日志字段不全", p.name + " 缺：" + "、".join(missing))
        else:
            add("ok", "日志字段完整", p.name)
        soft = [f for f in FULL_LOG_FIELDS if f not in text]
        if soft:
            add("warn", "日志可选字段缺失（小项目可省）", p.name + " 缺：" + "、".join(soft))


def line_counts():
    out = {}
    for p in md_files():
        try:
            out[p.relative_to(ROOT).as_posix()] = len(
                p.read_text(encoding="utf-8", errors="replace").splitlines()
            )
        except Exception:
            pass
    return out


def check_line_drift(update=False):
    cur = line_counts()
    if not STATE.exists():
        STATE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return add("ok", "建立行数基线（首次运行）", str(STATE.name))
    try:
        prev = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        STATE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return add("warn", "基线文件损坏，已重建", STATE.name)

    if update:
        STATE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return add("ok", "行数基线已更新", "%d 个文件" % len(cur))

    for rel, n in cur.items():
        old = prev.get(rel)
        if old is None:
            add("warn", "新文件未进基线", "%s（%d 行）" % (rel, n))
        elif old and n < old * SHRINK_RATIO:
            add("bad", "行数骤减，疑似整篇被脚本重写", "%s: %d → %d 行" % (rel, old, n))
        elif old > 20 and n > old * GROW_FACTOR:
            add("warn", "体积翻倍（BRIEF 类文件请分拣）", "%s: %d → %d 行" % (rel, old, n))
    gone = [r for r in prev if r not in cur]
    if gone:
        add("warn", "基线里的文件不见了", ", ".join(gone))
    if not bad:
        add("ok", "行数无异常突变", "%d 个文件对比基线" % len(cur))


def check_brief_size():
    if not BRIEF.exists():
        return
    n = len(BRIEF.read_text(encoding="utf-8", errors="replace").splitlines())
    if n > BRIEF_MAX_LINES:
        add("bad", "BRIEF 超过行数上限（该分拣了）", "%d 行 > %d 行" % (n, BRIEF_MAX_LINES))
    else:
        add("ok", "BRIEF 行数合规", "%d / %d 行" % (n, BRIEF_MAX_LINES))


def check_placeholders():
    total = 0
    hits = []
    for p in md_files():
        c = p.read_text(encoding="utf-8", errors="replace").count("<<")
        if c:
            total += c
            hits.append("%s(%d)" % (p.relative_to(ROOT).as_posix(), c))
    if total:
        add("warn", "仍有 <<占位符>> 未填", "%d 处：%s" % (total, "、".join(hits[:6])))
    else:
        add("ok", "无占位符残留", "")


def main():
    update = "--update" in sys.argv[1:]
    print("== 1. 必需文件 ==");            check_required()
    print("== 2. 编码与行尾 ==");          check_encoding()
    print("== 3. MOC 登记 ==");            check_moc()
    print("== 4. 日志字段 ==");            check_logs()
    print("== 5. 行数突变 ==");            check_line_drift(update)
    print("== 6. BRIEF 行数 ==");          check_brief_size()
    print("== 7. 占位符 ==");              check_placeholders()

    print("\n------ 结果 ------")
    for name, items in (("OK  ", ok), ("WARN", warn), ("BAD ", bad)):
        for msg, detail in items:
            print("  %s %s%s" % (name, msg, ("  · " + detail) if detail else ""))
    print("\n小结：%d OK / %d WARN / %d BAD" % (len(ok), len(warn), len(bad)))
    if update:
        print("（本次为 --update：行数基线已刷新）")
    print("结论：%s" % ("存在 BAD，不得交接" if bad else ("有 WARN，可交接但请看一眼" if warn else "全部通过")))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
