#!/usr/bin/env python3
"""文档组织规则检查器 —— 强制 docs/RULES.md 里的 R1-R8。

用法:
    python3 scripts/check-docs.py          # 检查，有违规则 exit 1
    python3 scripts/check-docs.py --list   # 只列出规则覆盖情况
    python3 scripts/check-docs.py --health # 月度健康度报告（非阻断，永远 exit 0）

设计原则: **本脚本能查的，和 docs/RULES.md 写的规则必须一一对应。**
规则文档说得比检查器严，规则就是摆设；检查器比文档严，就会误伤。
改任何一边都要同步另一边。

只用标准库（CI 上不装依赖）。
"""
from datetime import date
import json
import pathlib
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from urllib.parse import unquote

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SKIP_DIRS = {".git", ".terraform", ".worktrees", ".private", "node_modules", ".venv", "venv", "__pycache__"}

# 带日期前缀的目录（R2）；其余为常青目录，文件名不得带日期
DATED_DIRS = {"plans", "records"}
# 需要 README 完整索引的目录（R5）
INDEXED = ["reference", "decisions", "runbooks", "guides", "records", "plans"]
# R4 状态标记：状态行必须以其中之一开头，否则无法扫读（后面的措辞不限）
STATUS_MARKERS = ["✅", "🚧", "📐", "⚠️", "❌"]

# ── R8 预算 ────────────────────────────────────────────────────────────────
# 索引行、CHANGELOG、ROADMAP 开放项表格行均不得超过 300 字符：导航不是正文。
INDEX_ROW_MAX = 300
# 根 AGENTS.md 为全局常驻入口，严格控在 8000 B；高频子树局部 AGENTS.md 各 ≤ 3000 B。
ROOT_AGENTS_MAX_BYTES = 8000
SCOPED_AGENTS_MAX_BYTES = 3000
# 项目自有技能壳（.agents/skills/<name>/SKILL.md，非 vendored）只留指针与硬约束，≤ 45 行。
OWN_SKILL_MAX_LINES = 45

# --health 巡检阈值（仅报告，不阻断 CI）
HEALTH_PLAN_MAX_DAYS = 60
HEALTH_DOC_STALE_DAYS = 120
HEALTH_SUBDIR_README_KB = 12

DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})-")
DATE_ANY = re.compile(r"\d{4}-\d{2}-\d{2}|\d{8}")
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
# 非 docs 文件里对 docs/ 的引用（注释里最常见，markdown 链接检查抓不到）
# ⚠️ 前面紧邻 `<字词>/` 的不算本仓库引用（例如别的仓库的路径）。
DOCS_REF = re.compile(r"(?<![\w-]/)docs/[A-Za-z0-9_./-]+\.md")
LAST_UPDATED = re.compile(r"Last updated:\s*(\d{4}-\d{2}-\d{2})")

violations = defaultdict(list)


def load_vendored_skills():
    """从 skills-lock.json 读取第三方 vendored 技能名与解析路径集合。"""
    lock = ROOT / "skills-lock.json"
    if not lock.exists():
        return set(), set()
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), set()
    names = set(data.get("skills", {}).keys())
    paths = {(ROOT / ".agents" / "skills" / name).resolve() for name in names}
    return names, paths


VENDORED_SKILL_NAMES, VENDORED_SKILL_PATHS = load_vendored_skills()


def is_skipped(path):
    """跳过非仓库目录与第三方 vendored 技能包（自有技能不受豁免）。"""
    rel = path.relative_to(ROOT)
    if any(part in SKIP_DIRS for part in rel.parts):
        return True
    res = path.resolve()
    return any(res.is_relative_to(vp) for vp in VENDORED_SKILL_PATHS)


def fail(rule, path, msg, line=None):
    loc = f"{path.relative_to(ROOT)}" + (f":{line}" if line else "")
    violations[rule].append(f"{loc}  {msg}")


def head(text, n=18):
    return "\n".join(text.splitlines()[:n])


def status_line(text):
    """取文首那段里的状态行（只认行首字段，不匹配标题里的"无状态"等字样）。"""
    for i, ln in enumerate(text.splitlines()[:18], 1):
        if re.search(r"^\s*>?\s*(状态|Status|Deprecated)\s*[:：]", ln, re.I):
            return i, ln
    return None, None


def check_naming(md, rel):
    """R2 — 带日期的目录用 YYYY-MM-DD- 前缀，常青目录不带日期；全部小写 kebab-case。"""
    if md.name == "README.md" or len(rel.parts) == 1:
        return
    top = rel.parts[0]
    if top in DATED_DIRS:
        if not DATE_PREFIX.match(md.name):
            fail("R2", md, "缺 YYYY-MM-DD- 日期前缀")
    elif top:
        if DATE_ANY.search(md.name):
            fail("R2", md, "常青目录的文件名不应带日期——带日期通常说明它其实是快照，应移进 plans/")
    if md.name != md.name.lower():
        fail("R2", md, "文件名必须全小写")
    if "_" in md.stem:
        fail("R2", md, "用 kebab-case，不要下划线")


def check_h1(md, text):
    """R3 — H1 必须是第一行（banner/warning 放 H1 之后）。"""
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        fail("R3", md, "空文件")
    elif not lines[0].startswith("# "):
        fail("R3", md, f"H1 不在首行（首行是 {lines[0][:40]!r}）")


def check_frontmatter(md, rel, text):
    """R3 — 各目录的文首必填字段（与 docs/RULES.md 一一对应）。"""
    if md.name == "README.md":
        return
    top = rel.parts[0] if len(rel.parts) > 1 else ""
    h = head(text)
    if top == "reference":
        if not re.search(r"Last updated", h):
            fail("R3", md, "reference/ 必须有 `Last updated:`")
        if not re.search(r"Status", h):
            fail("R3", md, "reference/ 必须有 `Status:`")
    elif top == "decisions":
        if not re.search(r"日期|Date", h, re.I):
            fail("R3", md, "ADR 必须有日期")
        if not re.search(r"^\s*>?\s*(状态|Status)\s*[:：]", h, re.I | re.M):
            fail("R3", md, "ADR 必须有状态")
    elif top == "plans":
        if not re.search(r"日期|Date", h, re.I):
            fail("R3", md, "plan 必须在文首写日期")
        if not re.search(r"状态|Status|Deprecated", h, re.I):
            fail("R3", md, "plan 必须在文首写状态")
        if not re.search(r"结论|Conclusion|目标|Goal|Summary|摘要", h, re.I):
            fail("R3", md, "plan 必须在文首写结论/目标")
    elif top == "runbooks":
        if not re.search(r"触发|Trigger|适用|When to [Uu]se|使用场景|Goal|Purpose|目标", text):
            fail("R3", md, "runbook 必须写明触发条件/目标")
        if not re.search(r"成功判定|验收|Success|验证", text, re.I):
            fail("R3", md, "runbook 必须写明成功判定/验证方式")
        if not re.search(r"回滚|Rollback|豁免", text, re.I):
            fail("R3", md, "runbook 必须写明回滚路径（恢复类注明豁免）")
    elif top == "records":
        if not re.search(r"日期|Date|时间", h, re.I):
            fail("R3", md, "record 必须在文首写日期/时间")
        if not re.search(r"影响|Impact|现象", text[:1500], re.I):
            fail("R3", md, "record 必须写明影响/现象")
        if not re.search(r"根因|Root Cause", text, re.I):
            fail("R3", md, "record 必须写明根因")


def check_status_enum(md, rel, text):
    """R4 — plans/decisions 的状态行必须带状态标记 emoji，便于扫读。"""
    top = rel.parts[0] if len(rel.parts) > 1 else ""
    if top not in ("plans", "decisions") or md.name == "README.md":
        return
    ln, line = status_line(text)
    if line is None:
        return  # 缺状态由 R3 报，不重复
    if not any(m in line for m in STATUS_MARKERS):
        fail("R4", md, f"状态行缺状态标记（{'/'.join(STATUS_MARKERS)}）: {line.strip()[:60]}", ln)


def is_item_cont(line, cur):
    """列表项的续行（缩进且非空）才并进来；表格行没有续行。"""
    return cur.startswith("- [") and line.startswith("  ") and line.strip()


def check_index_rows():
    """R8 — 目录 README 的索引行不得超过 INDEX_ROW_MAX 字符。"""
    for d in INDEXED:
        idx = DOCS / d / "README.md"
        if not idx.exists():
            continue
        rows, start, cur = [], 0, None
        for i, ln in enumerate(idx.read_text(encoding="utf-8").splitlines(), 1):
            is_row = ln.startswith("| ") and not ln.startswith("|---")
            is_item = ln.startswith("- [")
            if is_row or is_item:
                if cur is not None:
                    rows.append((start, cur))
                start, cur = i, ln
            elif cur is not None and is_item_cont(ln, cur):
                cur += " " + ln.strip()
            elif cur is not None:
                rows.append((start, cur))
                cur = None
        if cur is not None:
            rows.append((start, cur))
        for ln_no, row in rows:
            if len(row) > INDEX_ROW_MAX:
                fail("R8", idx,
                     f"索引行 {len(row)} 字符 > {INDEX_ROW_MAX}——索引是导航不是文档，"
                     f"细节留在正文里: {row[:60]}…", ln_no)


def check_table_row_budget(path, label):
    """R8 — CHANGELOG 与 ROADMAP 表格行不得超过 INDEX_ROW_MAX 字符。"""
    if not path.exists():
        return
    for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if ln.startswith("| ") and not ln.startswith("|---") and len(ln) > INDEX_ROW_MAX:
            fail("R8", path,
                 f"{label} 行 {len(ln)} 字符 > {INDEX_ROW_MAX}——一行只写要点与链接，"
                 f"展开细节进 plans/reference: {ln[:60]}…", i)


def check_agents_budget():
    """R8 — 根 AGENTS.md ≤ 8000 B；各子树局部 AGENTS.md ≤ 3000 B；根软链完整。"""
    root_agents = ROOT / "AGENTS.md"
    if not root_agents.exists() or root_agents.is_symlink():
        fail("R8", root_agents, "仓库根 AGENTS.md 必须是实体文件（其余入口软链到此）")
    else:
        n = len(root_agents.read_bytes())
        if n > ROOT_AGENTS_MAX_BYTES:
            fail("R8", root_agents,
                 f"{n} 字节 > 预算 {ROOT_AGENTS_MAX_BYTES}——全局常驻上下文越长越稀释，"
                 "把子树细节下沉到局部 AGENTS.md 或 docs/reference/")

    for p in sorted(ROOT.rglob("AGENTS.md")):
        if p == root_agents or p.is_symlink() or is_skipped(p):
            continue
        n = len(p.read_bytes())
        if n > SCOPED_AGENTS_MAX_BYTES:
            fail("R8", p,
                 f"局部 AGENTS.md {n} 字节 > 预算 {SCOPED_AGENTS_MAX_BYTES}——只放本子树硬约束与指针")

    # 根工具入口软链必须指向根 AGENTS.md，防第二份真相源
    for link_rel in ("CLAUDE.md", ".gemini.md", ".github/copilot-instructions.md"):
        lp = ROOT / link_rel
        if not lp.exists() or not lp.is_symlink() or lp.resolve() != root_agents.resolve():
            fail("R8", lp, "必须是指向仓库根 AGENTS.md 的软链")


def check_skills():
    """R8 + SKILL — 所有技能实体在 .agents/skills/，.claude/skills/ 单向软链；自有技能壳 ≤ 45 行。"""
    agents_skills = ROOT / ".agents" / "skills"
    claude_skills = ROOT / ".claude" / "skills"
    if not agents_skills.is_dir():
        return

    expected = set()
    for entry in sorted(agents_skills.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_symlink():
            fail("SKILL", entry, "技能实体必须落在 .agents/skills/，禁止反向软链")
            continue
        if not entry.is_dir():
            continue
        expected.add(entry.name)
        skill_md = entry / "SKILL.md"
        if not skill_md.exists():
            fail("SKILL", entry, "缺少 SKILL.md")
            continue
        if entry.name not in VENDORED_SKILL_NAMES:
            lines = skill_md.read_text(encoding="utf-8").splitlines()
            if len(lines) > OWN_SKILL_MAX_LINES:
                fail("R8", skill_md,
                     f"自有技能壳 {len(lines)} 行 > {OWN_SKILL_MAX_LINES}——流程真相源必须留在 docs/，壳只留指针与硬约束")

        link = claude_skills / entry.name
        if not link.is_symlink() or link.resolve() != entry.resolve():
            fail("SKILL", link, f"缺少指向 .agents/skills/{entry.name} 的单向软链")

    if claude_skills.is_dir():
        for entry in sorted(claude_skills.iterdir()):
            if entry.name.startswith("."):
                continue
            if not entry.is_symlink():
                fail("SKILL", entry, ".claude/skills/ 只放指向 .agents/skills/ 的软链，不放实体目录")
            elif not entry.exists() or entry.name not in expected:
                fail("SKILL", entry, "悬空或未登记在 .agents/skills/ 的软链")


def check_indexes():
    """R5 — 每个目录的 README 列出本目录全部文档，且不含已不存在的条目。"""
    for d in [DOCS / name for name in INDEXED]:
        if not d.is_dir():
            continue
        idx = d / "README.md"
        if not idx.exists():
            fail("R5", d, "缺 README.md 索引")
            continue
        body = idx.read_text(encoding="utf-8")
        present = {f.name for f in d.glob("*.md")} - {"README.md"}
        for name in sorted(present):
            if name not in body:
                fail("R5", idx, f"未收录 {name}")
        for target in MD_LINK.findall(body):
            t = target.split("#")[0]
            if not t or t.startswith(("http", "mailto:")) or "/" in t:
                continue
            if t.endswith(".md") and t not in present and t != "README.md":
                fail("R5", idx, f"索引指向已不存在的 {t}")


def check_readme_trees():
    """非 docs 的 README 里，目录树画出的第一层子目录必须真实存在。"""
    entry = re.compile(r"^[├└]── ([^\s#]+)/")
    for p in sorted(ROOT.rglob("README.md")):
        rel = p.relative_to(ROOT)
        if rel.parts[0] == "docs" or is_skipped(p) or p.is_symlink():
            continue
        base, in_fence = None, False
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("```"):
                in_fence = not in_fence
                if not in_fence:
                    base = None
                continue
            if not in_fence:
                continue
            if base is None:
                root_line = line.strip()
                if root_line.endswith("/") and (ROOT / root_line).is_dir():
                    base = ROOT / root_line
                continue
            m = entry.match(line)
            if m and not (base / m.group(1)).is_dir():
                fail("TREE", p, f"目录树画了不存在的 {m.group(1)}/", i)


def gh_slug(heading):
    """GitHub 给标题生成的锚点（github-slugger 规则）。"""
    h = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    h = re.sub(r"<[^>]+>", "", h).replace("`", "").replace("*", "")
    out = []
    for ch in h.strip().lower():
        cat = unicodedata.category(ch)
        if ch in " -" or cat[0] in "LMN" or cat == "Pc":
            out.append("-" if ch == " " else ch)
    return "".join(out)


_anchor_cache = {}


def anchors_in(path):
    """一篇 markdown 能被链接到的全部锚点：标题（重名加 -1、-2）+ 显式 <a id/name>。"""
    key = path.resolve()
    if key not in _anchor_cache:
        seen, found, fence = defaultdict(int), set(), False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("```"):
                fence = not fence
                continue
            if fence:
                continue
            m = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
            if m:
                s = gh_slug(m.group(1))
                found.add(s if seen[s] == 0 else f"{s}-{seen[s]}")
                seen[s] += 1
            found.update(re.findall(r'<a\s+(?:id|name)="([^"]+)"', line))
        _anchor_cache[key] = found
    return _anchor_cache[key]


def check_links(md, text):
    """全仓非 vendored markdown 内的相对链接与 `#锚点` 必须解析得到。"""
    for i, line in enumerate(text.splitlines(), 1):
        for target in MD_LINK.findall(line):
            if target.startswith(("http", "mailto:")):
                continue
            path_part, _, anchor = target.partition("#")
            dest = md if not path_part else (md.parent / path_part).resolve()
            if path_part and not dest.exists():
                fail("LINK", md, f"死链 -> {target}", i)
                continue
            if anchor and dest.suffix == ".md" and dest.is_file():
                if unquote(anchor).lower() not in anchors_in(dest):
                    fail("ANCHOR", md, f"锚点不存在 -> {target}（目标文档里没有这个标题，多半是标题改过名）", i)


# ── JUST ──────────────────────────────────────────────────────────────────
JUST_EXEMPT = "just-ok:"
JUST_HISTORY = ("records", "decisions", "changelog")
JUST_CMD = re.compile(r"(?:^|[\s`(;|&$])just\s+((?:-[\w-]+(?:=\S+)?\s+)*)([\w][\w-]*)(?:\s+([\w][\w-]*))?")
RECIPE_LINE = re.compile(r"^@?([A-Za-z_][\w-]*)(?:\s[^\n]*)?:(?!=)")


def justfile_recipes(jf):
    """一个 justfile 里的配方名与 alias（纯文本解析，CI 不需装 just）。"""
    names = set()
    for line in jf.read_text(encoding="utf-8").splitlines():
        if not line or line[0] in " \t#[" or re.match(r"^(set|mod|export)\b|^import\??\s+['\"]", line):
            continue
        m = re.match(r"^alias\s+([\w-]+)\s*:=", line)
        if m:
            names.add(m.group(1))
            continue
        if re.match(r"^[\w-]+\s*:=", line):
            continue
        m = RECIPE_LINE.match(line)
        if m:
            names.add(m.group(1))
    return names


def load_recipes():
    """(全部配方名, {模块名: 该模块的配方})。"""
    every = set()
    for jf in ROOT.rglob("justfile"):
        if is_skipped(jf):
            continue
        every |= justfile_recipes(jf)
    modules = {}
    root_jf = ROOT / "justfile"
    if root_jf.exists():
        for m in re.finditer(r"^mod\??\s+([\w-]+)(?:\s+'([^']+)')?", root_jf.read_text(encoding="utf-8"), re.M):
            p = ROOT / (m.group(2) or m.group(1))
            jf = p if p.is_file() else p / "justfile"
            if jf.exists():
                modules[m.group(1)] = justfile_recipes(jf)
    return every, modules


def code_spans(text):
    """(行号, 代码文本, 整行)：代码块整行 + 行内反引号片段。"""
    fence = False
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence:
            yield i, line, line
        else:
            for span in re.findall(r"`([^`\n]+)`", line):
                yield i, span, line


def check_just_refs(recipes):
    every, modules = recipes
    for md in sorted(ROOT.rglob("*.md")):
        if md.is_symlink() or is_skipped(md):
            continue
        rel = md.relative_to(ROOT)
        if rel.parts[0] == "docs":
            if len(rel.parts) > 1 and rel.parts[1] in JUST_HISTORY:
                continue
            if md.name == "CHANGELOG.md":
                continue
        for i, code, full in code_spans(md.read_text(encoding="utf-8")):
            if JUST_EXEMPT in full:
                continue
            if code is full and "#" in code:
                code = re.split(r"(?:^|\s)#", code, maxsplit=1)[0]
            for m in JUST_CMD.finditer(code):
                first, second = m.group(2), m.group(3)
                nxt = code[m.end(2):m.end(2) + 1]
                if nxt in ("*", "<", "{", "…", "[") or re.search(r"[A-Z]", first):
                    continue
                if first in modules:
                    if second and second not in modules[first]:
                        fail("JUST", md, f"`just {first} {second}`：模块 {first} 里没有这个配方", i)
                elif first not in every:
                    fail("JUST", md, f"`just {first}`：仓库里没有任何 justfile 定义这个配方（改名/误删？计划中的写 `{JUST_EXEMPT} 理由`）", i)


def check_external_refs():
    """非 docs 文件（yaml/sh/py/tf/md/justfile）里对 docs/ 的引用必须解析得到。"""
    exts = {".md", ".yaml", ".yml", ".sh", ".tf", ".py"}
    self_path = pathlib.Path(__file__).resolve()
    for p in ROOT.rglob("*"):
        if not p.is_file() or p.is_symlink() or is_skipped(p):
            continue
        if p.resolve() == self_path:
            continue
        rel = p.relative_to(ROOT)
        if rel.parts[0] == "docs":
            continue
        if p.suffix not in exts and p.name != "justfile":
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for m in DOCS_REF.findall(line):
                if "://" in line.split(m)[0][-80:]:
                    continue
                if not (ROOT / m).exists():
                    fail("LINK", p, f"引用了不存在的 {m}", i)


def check_reconciliations():
    """SYNC — 代码/清单与对应清单文档的机械对账。"""
    # 1. argocd/applications/*.yaml <-> docs/reference/argocd-app-patterns.md
    apps_dir = ROOT / "argocd" / "applications"
    app_doc = DOCS / "reference" / "argocd-app-patterns.md"
    if apps_dir.is_dir() and app_doc.exists():
        live_apps = {p.stem for p in apps_dir.glob("*.yaml")}
        doc_text = app_doc.read_text(encoding="utf-8")
        sec = re.search(r"## Application 清单.*?(?=\n## |\Z)", doc_text, re.S)
        if sec:
            # 提取 **project `...`**: 后的清单段落
            listed = set()
            in_proj = False
            for ln in sec.group(0).splitlines():
                if ln.startswith("**project "):
                    in_proj = True
                    # 同一行上可能有冒号后的 App 名（如 default 行）
                    after = ln.partition(":")[2]
                    listed.update(t for t in re.findall(r"`([a-z0-9-]+)`", after) if t != "argocd")
                    continue
                if in_proj:
                    if not ln.strip():
                        in_proj = False
                        continue
                    listed.update(re.findall(r"`([a-z0-9-]+)`", ln))
            for app in sorted(live_apps - listed):
                fail("SYNC", app_doc, f"Application 清单遗漏 `argocd/applications/{app}.yaml`")
            for app in sorted(listed - live_apps):
                fail("SYNC", app_doc, f"Application 清单列出已不存在的 `{app}`")

    # 2. scripts/*.{py,sh} <-> scripts/README.md
    scripts_dir = ROOT / "scripts"
    scripts_readme = scripts_dir / "README.md"
    if scripts_dir.is_dir() and scripts_readme.exists():
        body = scripts_readme.read_text(encoding="utf-8")
        live_scripts = {p.name for p in scripts_dir.iterdir()
                        if p.is_file() and p.suffix in (".py", ".sh")}
        for name in sorted(live_scripts):
            if name not in body:
                fail("SYNC", scripts_readme, f"未收录脚本 `{name}`")


def git(*args):
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def patch_has_content_change(patch):
    changed = [l for l in patch.splitlines()
               if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    return any(not LAST_UPDATED.search(l) for l in changed)


def last_content_commit(rel, limit=10):
    """该文件最后一次内容提交的日期（只改 Last updated 那一行的提交不算）。"""
    log = git("log", f"-{limit}", "--follow", "--format=%H %as", "--", rel)
    if not log:
        return None
    for line in log.splitlines():
        sha, _, dt = line.partition(" ")
        patch = git("show", "--format=", "--unified=0", sha, "--", rel)
        if patch is None:
            return dt.strip()
        if patch_has_content_change(patch):
            return dt.strip()
    return None


def check_last_updated():
    """R3 时效 — Last updated 不得早于最后一次内容提交，且工作区有未提交内容改动时须更新为今天。"""
    if git("rev-parse", "--git-dir") is None:
        return
    shallow = (git("rev-parse", "--is-shallow-repository") or "").strip() == "true"
    today = date.today().isoformat()
    for md in sorted(DOCS.rglob("*.md")):
        m = LAST_UPDATED.search(head(md.read_text(encoding="utf-8"), 12))
        if not m:
            continue
        rel = md.relative_to(ROOT).as_posix()
        # 1. 工作区/暂存区预检（消灭「commit 前假绿、push 才红」）
        wt_patch = git("diff", "HEAD", "--unified=0", "--", rel)
        if wt_patch and patch_has_content_change(wt_patch) and m.group(1) < today:
            fail("STAMP", md,
                 f"Last updated 写 {m.group(1)}，但工作区有未提交内容改动——顺手改成 {today}")
            continue
        # 2. 历史提交检查（浅克隆时跳过）
        if shallow:
            continue
        actual = last_content_commit(rel)
        if actual and m.group(1) < actual:
            fail("STAMP", md,
                 f"Last updated 写 {m.group(1)}，但内容最后一次提交是 {actual}——改了内容就得改这行")


def run_health():
    """月度文档健康度报告（非阻断，永远 exit 0）。"""
    today = date.today()
    print(f"=== Homelab 文档健康度报告（{today.isoformat()}）===\n")

    # 1. 超过阈值的 plans
    old_plans = []
    for p in sorted((DOCS / "plans").glob("*.md")):
        if p.name == "README.md":
            continue
        m = DATE_PREFIX.match(p.name)
        age = (today - date.fromisoformat(m.group(1))).days if m else 0
        _, st = status_line(p.read_text(encoding="utf-8"))
        st_s = st.strip()[:70] if st else ""
        if age >= HEALTH_PLAN_MAX_DAYS or "🚧" in st_s:
            old_plans.append((age, p.name, st_s))
    print(f"1. 在办 / 超 {HEALTH_PLAN_MAX_DAYS} 天未结项的 plans（{len(old_plans)} 份）：")
    for age, name, st_s in sorted(old_plans, reverse=True):
        tag = f"{age:3d}d"
        print(f"   [{tag}] docs/plans/{name}  {st_s}")

    # 2. 待重评表中的 ⏳
    roadmap = DOCS / "ROADMAP.md"
    pending_re = []
    if roadmap.exists():
        for i, ln in enumerate(roadmap.read_text(encoding="utf-8").splitlines(), 1):
            if "⏳" in ln and ln.startswith("|"):
                pending_re.append((i, ln.strip()[:120]))
    print(f"\n2. ROADMAP 待重评表里挂起的 ⏳（{len(pending_re)} 项）：")
    for i, ln in pending_re:
        print(f"   docs/ROADMAP.md:{i}  {ln}")

    # 3. 久未更新的 reference / runbooks
    stale = []
    for folder in ("reference", "runbooks"):
        for p in sorted((DOCS / folder).glob("*.md")):
            if p.name == "README.md":
                continue
            m = LAST_UPDATED.search(head(p.read_text(encoding="utf-8"), 12))
            if m:
                age = (today - date.fromisoformat(m.group(1))).days
                if age >= HEALTH_DOC_STALE_DAYS:
                    stale.append((age, p.relative_to(ROOT).as_posix(), m.group(1)))
    print(f"\n3. 超过 {HEALTH_DOC_STALE_DAYS} 天未更新的 reference / runbooks（{len(stale)} 篇）：")
    for age, rel, dt in sorted(stale, reverse=True):
        print(f"   [{age:3d}d] {rel}  (Last updated: {dt})")

    # 4. 偏大的非 docs 子目录 README（影子参考文档预警）
    big_readmes = []
    for p in sorted(ROOT.rglob("README.md")):
        if p.is_symlink() or is_skipped(p) or p.relative_to(ROOT).parts[0] == "docs":
            continue
        kb = p.stat().st_size / 1024
        if kb >= HEALTH_SUBDIR_README_KB:
            big_readmes.append((kb, p.relative_to(ROOT).as_posix()))
    print(f"\n4. 超过 {HEALTH_SUBDIR_README_KB} KB 的非 docs README（考虑拆入 docs/reference/，{len(big_readmes)} 份）：")
    for kb, rel in sorted(big_readmes, reverse=True):
        print(f"   [{kb:5.1f} KB] {rel}")

    print("\n提示：--health 只作月度盘点提示，不阻断 CI。")
    return 0


RULES_COVERED = [
    ("R2", "命名（日期前缀 / 常青不带日期 / 小写 kebab-case）", "✅ 自动"),
    ("R3", "H1 在首行 + 各目录文首必填字段（含 records / runbooks / plans）", "✅ 自动"),
    ("R4", "plans/decisions 状态带枚举标记", "✅ 自动"),
    ("R5", "目录 README 索引双向完整", "✅ 自动"),
    ("R8", f"索引/ROADMAP/CHANGELOG 行 ≤{INDEX_ROW_MAX} 字 + 根 AGENTS ≤{ROOT_AGENTS_MAX_BYTES} B + 局部 AGENTS ≤{SCOPED_AGENTS_MAX_BYTES} B + 自有技能壳 ≤{OWN_SKILL_MAX_LINES} 行", "✅ 自动"),
    ("SKILL", "技能统一落点 .agents/skills/ + .claude/skills/ 单向软链", "✅ 自动"),
    ("SYNC", "argocd/applications/ ↔ argocd-app-patterns.md · scripts/ ↔ scripts/README.md", "✅ 自动"),
    ("--", "全仓非 vendored Markdown 相对链接与 `#锚点` + 非 docs 文件（含 .py）对 docs/ 的引用", "✅ 自动"),
    ("--", "现状文档与 README 里写成代码的 `just <配方>` 真实存在", "✅ 自动"),
    ("--", "非 docs README 的目录树只画真实存在的子目录", "✅ 自动"),
    ("--", "`Last updated:` 工作区未提交改动预检 + 不早于最后一次内容提交", "✅ 自动"),
    ("R1", "目录归属（这份文档该放哪）", "⚠️ 需人判断"),
    ("R6", "唯一真相源（同一事实只维护一处，除 SYNC 机械对账外）", "⚠️ 需人判断"),
    ("R7", "命令带执行上下文", "⚠️ 需人判断"),
]


def main():
    if "--list" in sys.argv:
        print("规则覆盖情况:\n")
        for rid, desc, cov in RULES_COVERED:
            print(f"  {cov}  {rid:5} {desc}")
        print("\n⚠️ 标记的三条是判断题，脚本查不了；月度盘点跑 `python3 scripts/check-docs.py --health`。")
        return 0
    if "--health" in sys.argv:
        return run_health()

    for md in sorted(DOCS.rglob("*.md")):
        rel = md.relative_to(DOCS)
        text = md.read_text(encoding="utf-8")
        check_naming(md, rel)
        check_h1(md, text)
        check_frontmatter(md, rel, text)
        check_status_enum(md, rel, text)

    for md in sorted(ROOT.rglob("*.md")):
        if md.is_symlink() or is_skipped(md):
            continue
        check_links(md, md.read_text(encoding="utf-8"))

    check_indexes()
    check_index_rows()
    check_table_row_budget(DOCS / "CHANGELOG.md", "CHANGELOG")
    check_table_row_budget(DOCS / "ROADMAP.md", "ROADMAP")
    check_agents_budget()
    check_skills()
    check_readme_trees()
    check_external_refs()
    check_just_refs(load_recipes())
    check_reconciliations()
    check_last_updated()

    total = sum(len(v) for v in violations.values())
    n_docs = len(list(DOCS.rglob("*.md")))
    if not total:
        print(f"✅ {n_docs} 篇 docs 文档 + 全仓链接/技能/对账，0 违规")
        print("   注意：结构合规 ≠ 内容正确。文档与集群是否漂移，只能实测。")
        return 0

    print(f"❌ {n_docs} 篇文档，{total} 项违规\n")
    for rule in sorted(violations):
        print(f"[{rule}]")
        for v in violations[rule]:
            print(f"  {v}")
        print()
    print("规则全文见 docs/RULES.md。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
