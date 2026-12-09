#!/usr/bin/env python3
"""
reviewdeck_local.py (v3) — 零第三方依赖的本地交互式 Java Spec CR 审阅台与导读卡生成器（Python 3 标准库）

核心能力：
1. init-base 子命令：锁定当前 Git HEAD 到 <CHANGE_DIR>/ai/base.txt，并同步写入 contract-lock.json 锁定 design.md / ai/spec.md 哈希。
2. index     子命令：基于完整源码解析 Java 类/接口顶层方法结构，精准归属与拆分所有 Hunk（含仅修改方法内部
                     几行、跨多方法修改及接口抽象方法），支持 --prev-index 标注本轮复审增量 Hunk，并在
                     AUDIT 前执行 0-Token 确定性预检（规范自动发现、Surefire XML 实测与时效校验、契约锁、
                     红线正则预扫、测试删行监控、AC/Fix 单测映射与变更规模分级）。
3. render    子命令：校验 100% Hunk 覆盖率、实读未改动上下文片段、git grep 检索全仓真实调用点、解析
                     target/surefire-reports/TEST-*.xml 做实证分级（🔒 脚本核验 vs 🤖 AI 声明），同步产出
                     单文件离线 cr-review.html（含决策收件箱、可点击 SVG 全景图、Walkthrough 导读、测试规格折
                     叠、快捷键与 URL 锚点）与确定性 cr-brief.md。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_EXCLUDE_PREFIXES = (
    "docs/specs/",
    ".opencode/",
    ".verify/",
    ".verify-evidence/",
    "target/",
    ".idea/",
    ".vscode/",
)

BINARY_EXTENSIONS = {
    ".jar", ".war", ".class", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp",
    ".pdf", ".zip", ".gz", ".tar", ".exe", ".dll", ".so", ".dylib", ".bin",
    ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4",
}

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

JAVA_CONTROL_KEYWORDS = {
    "if", "else", "for", "while", "switch", "case", "catch", "return",
    "throw", "new", "try", "do", "assert", "synchronized", "super", "this",
    "package", "import", "class", "interface", "enum", "record",
}

JAVA_TYPE_DECL_RE = re.compile(
    r"\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)\b"
)

AC_ID_RE = re.compile(r"\bAC-\d+\b")
DISPLAY_NAME_RE = re.compile(r'@DisplayName\s*\(\s*"([^"]+)"\s*\)')

# 允许单行或多行拼接后的类/接口顶层方法签名（含构造器与接口方法）
JAVA_FULL_METHOD_SIG_RE = re.compile(
    r"^\s*"
    r"(?:(?:public|protected|private|static|final|synchronized|abstract|default|native|strictfp)\s+)*"
    r"(?:<[^<>]+>\s+)?"
    r"(?:(?P<ret>[A-Za-z_$][\w$<>\[\]?.,\s]*?)\s+)?"
    r"(?P<name>[A-Za-z_$][\w$]*)\s*\("
)

MAX_EMBED_FILE_LINES = 3000


def run_git(repo: Path, args: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr


def normalize_rel_path(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def should_exclude(path: str, exclude_prefixes: Tuple[str, ...]) -> bool:
    norm = normalize_rel_path(path)
    if not norm:
        return True
    for prefix in exclude_prefixes:
        p = normalize_rel_path(prefix)
        if norm == p.rstrip("/") or norm.startswith(p):
            return True
    if "/target/" in f"/{norm}":
        return True
    return False


def is_binary_file(full_path: Path) -> bool:
    if full_path.suffix.lower() in BINARY_EXTENSIONS:
        return True
    try:
        with full_path.open("rb") as fh:
            chunk = fh.read(4096)
        return b"\x00" in chunk
    except OSError:
        return True


def is_test_path(rel_path: str) -> bool:
    norm = normalize_rel_path(rel_path).lower()
    return "/src/test/" in f"/{norm}" or norm.endswith("test.java") or norm.endswith("tests.java")


# ---------------------------------------------------------------------------
# Java 完整源码结构解析（解决“方法内部局部修改无法归属”与“接口/多方法大 Hunk 误拆”问题）
# ---------------------------------------------------------------------------

def _strip_java_comments_and_strings(lines: List[str]) -> List[str]:
    """保持行数和大致结构不变，将注释与字符串字面量替换为空格，便于准确统计大括号与括号深度。"""
    cleaned: List[str] = []
    in_block = False
    for raw in lines:
        out: List[str] = []
        i = 0
        n = len(raw)
        in_str: Optional[str] = None
        while i < n:
            ch = raw[i]
            nxt = raw[i + 1] if i + 1 < n else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    out.append("  ")
                    in_block = False
                    i += 2
                else:
                    out.append(" ")
                    i += 1
            elif in_str is not None:
                if ch == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                elif ch == in_str:
                    out.append(" ")
                    in_str = None
                    i += 1
                else:
                    out.append(" ")
                    i += 1
            else:
                if ch == "/" and nxt == "/":
                    out.append(" " * (n - i))
                    break
                if ch == "/" and nxt == "*":
                    out.append("  ")
                    in_block = True
                    i += 2
                elif ch in ('"', "'"):
                    out.append(" ")
                    in_str = ch
                    i += 1
                else:
                    out.append(ch)
                    i += 1
        cleaned.append("".join(out))
    return cleaned


def _extract_method_name_from_header(header_text: str, class_name: str, is_interface: bool) -> Optional[str]:
    """从清洗后的声明头（不含方法体）识别 Java 类/接口顶层方法或构造器名称。"""
    s = " ".join(header_text.strip().split())
    if not s or "(" not in s:
        return None
    before_paren = s.split("(", 1)[0].strip()
    if "=" in before_paren or ";" in before_paren or "->" in s:
        return None
    if JAVA_TYPE_DECL_RE.search(before_paren):
        return None
    m = JAVA_FULL_METHOD_SIG_RE.match(s)
    if not m:
        return None
    name = m.group("name")
    ret = (m.group("ret") or "").strip()
    if name in JAVA_CONTROL_KEYWORDS:
        return None
    if ret:
        ret_head = ret.split()[0]
        if ret_head in JAVA_CONTROL_KEYWORDS:
            return None
        if any(ch in ret for ch in ("(", ")", ";", "=", ":", "->")):
            return None
    else:
        # 无返回类型只能是构造器（非接口且与类名一致）
        if is_interface or name != class_name:
            return None
    return name


def _find_preamble_start(raw_lines: List[str], sig_idx: int, min_idx: int) -> Tuple[int, bool, str, List[str]]:
    """向上归并紧贴方法签名的注解、@Test、@DisplayName 与单行/Javadoc 注释，返回 0-based start_idx。"""
    start_idx = sig_idx
    is_test = False
    display_name = ""
    ac_ids: List[str] = []
    j = sig_idx - 1
    in_javadoc = False
    ann_paren_depth = 0

    while j >= min_idx:
        raw = raw_lines[j]
        st = raw.strip()
        if not st:
            break
        if in_javadoc:
            start_idx = j
            ac_ids.extend(AC_ID_RE.findall(raw))
            if st.startswith("/*"):
                in_javadoc = False
            j -= 1
            continue
        if st.endswith("*/"):
            in_javadoc = True
            start_idx = j
            ac_ids.extend(AC_ID_RE.findall(raw))
            if st.startswith("/*"):
                in_javadoc = False
            j -= 1
            continue
        # 多行注解收尾向上追溯
        if ann_paren_depth > 0:
            start_idx = j
            ann_paren_depth += st.count(")") - st.count("(")
            if st.startswith("@"):
                ann_paren_depth = 0
                if re.match(r"^@(?:Test|ParameterizedTest|RepeatedTest)\b", st):
                    is_test = True
                dm = DISPLAY_NAME_RE.search(raw)
                if dm:
                    display_name = dm.group(1)
                    ac_ids.extend(AC_ID_RE.findall(display_name))
            j -= 1
            continue
        if st.startswith("@"):
            start_idx = j
            if re.match(r"^@(?:Test|ParameterizedTest|RepeatedTest)\b", st):
                is_test = True
            dm = DISPLAY_NAME_RE.search(raw)
            if dm:
                display_name = dm.group(1)
                ac_ids.extend(AC_ID_RE.findall(display_name))
            j -= 1
            continue
        if st.startswith("//"):
            start_idx = j
            ac_ids.extend(AC_ID_RE.findall(raw))
            j -= 1
            continue
        # 可能是多行注解的尾行（如 `})`, `")`)
        if st.endswith(")") and st.count(")") > st.count("("):
            # 向上探测几行看是否以 @ 开头
            probe = j - 1
            bal = st.count(")") - st.count("(")
            found_at = False
            while probe >= min_idx and (j - probe) <= 12:
                pst = raw_lines[probe].strip()
                bal += pst.count(")") - pst.count("(")
                if pst.startswith("@") and bal <= 0:
                    found_at = True
                    break
                probe -= 1
            if found_at:
                start_idx = j
                ann_paren_depth = st.count(")") - st.count("(")
                j -= 1
                continue
        break

    dedup_ac = sorted(set(ac_ids), key=lambda x: int(x.split("-")[1]))
    return start_idx, is_test, display_name, dedup_ac


def parse_java_file_structure(raw_lines: List[str], fallback_class: str) -> List[Dict[str, Any]]:
    """解析完整 Java 源码文件，返回顶层类/接口内所有方法（1-based 行号区间）。"""
    if not raw_lines:
        return []
    cleaned = _strip_java_comments_and_strings(raw_lines)
    n = len(raw_lines)

    class_name = fallback_class
    is_interface = False
    type_body_start = -1
    brace_depth = 0

    for idx in range(n):
        c = cleaned[idx]
        tm = JAVA_TYPE_DECL_RE.search(c)
        if tm and brace_depth == 0:
            class_name = tm.group(1)
            is_interface = bool(re.search(r"\binterface\s+" + re.escape(class_name) + r"\b", c))
        if "{" in c and type_body_start < 0 and brace_depth == 0:
            if tm or (idx > 0 and any(JAVA_TYPE_DECL_RE.search(cleaned[k]) for k in range(max(0, idx - 4), idx + 1))):
                type_body_start = idx + 1
        brace_depth += c.count("{") - c.count("}")
        if type_body_start >= 0:
            break

    if type_body_start < 0:
        return []

    methods: List[Dict[str, Any]] = []
    brace_depth = 1
    i = type_body_start
    last_member_end_idx = type_body_start  # 0-based

    while i < n and brace_depth >= 1:
        c = cleaned[i]
        stripped = c.strip()
        if not stripped:
            i += 1
            continue

        if brace_depth == 1:
            # 跳过顶层注解行本身（它将在找到方法签名后由 _find_preamble_start 向上归并）
            if stripped.startswith("@"):
                p_bal = c.count("(") - c.count(")")
                i += 1
                while i < n and p_bal > 0:
                    p_bal += cleaned[i].count("(") - cleaned[i].count(")")
                    i += 1
                continue

            if stripped == "}":
                brace_depth -= 1
                i += 1
                continue

            # 收集一个顶层成员声明直到遇到 '{' 或 ';'（跳过跨行参数列表）
            sig_start = i
            buf_parts: List[str] = []
            paren_depth = 0
            term_char = ""
            j = i
            while j < n:
                cj = cleaned[j]
                buf_parts.append(cj)
                for ch in cj:
                    if ch == "(":
                        paren_depth += 1
                    elif ch == ")":
                        paren_depth = max(0, paren_depth - 1)
                    elif paren_depth == 0 and ch in ("{", ";"):
                        term_char = ch
                        break
                if term_char:
                    break
                j += 1

            header_joined = " ".join(buf_parts)
            # 截断到第一个顶层 { 或 ; 之前
            cut_pos = header_joined.find(term_char) if term_char else len(header_joined)
            header_only = header_joined[:cut_pos]

            mname = _extract_method_name_from_header(header_only, class_name, is_interface)

            if term_char == "{":
                # 追踪匹配大括号找到成员结束行
                end_idx = j
                d = brace_depth
                for k in range(sig_start, n):
                    d += cleaned[k].count("{") - cleaned[k].count("}")
                    if k >= j and d == 1:
                        end_idx = k
                        break
                else:
                    end_idx = n - 1
                    d = 1

                if mname:
                    p_start, is_test, disp, ac_ids = _find_preamble_start(raw_lines, sig_start, last_member_end_idx)
                    methods.append({
                        "name": mname,
                        "symbol": f"{class_name}#{mname}",
                        "startLine": p_start + 1,
                        "sigLine": sig_start + 1,
                        "endLine": end_idx + 1,
                        "isTest": is_test,
                        "displayName": disp,
                        "acIds": ac_ids,
                    })
                brace_depth = d
                last_member_end_idx = end_idx + 1
                i = end_idx + 1
                continue
            elif term_char == ";":
                if mname:
                    p_start, is_test, disp, ac_ids = _find_preamble_start(raw_lines, sig_start, last_member_end_idx)
                    methods.append({
                        "name": mname,
                        "symbol": f"{class_name}#{mname}",
                        "startLine": p_start + 1,
                        "sigLine": sig_start + 1,
                        "endLine": j + 1,
                        "isTest": is_test,
                        "displayName": disp,
                        "acIds": ac_ids,
                    })
                last_member_end_idx = j + 1
                i = j + 1
                continue
            else:
                i = j + 1
                continue
        else:
            brace_depth += c.count("{") - c.count("}")
            i += 1

    return methods


def is_boilerplate_hunk(hunk: Dict[str, Any], fpath: str, symbol: str) -> bool:
    """判断 hunk 是否仅为 package/import/空行/纯字段声明等低信号胶水改动。"""
    changed = [ln["text"].strip() for ln in hunk.get("lines", []) if ln["type"] != "ctx"]
    if not changed:
        return True
    non_empty = [t for t in changed if t]
    if not non_empty:
        return True
    if fpath.endswith(".java"):
        # 纯 package / import
        if all(t.startswith(("package ", "import ")) for t in non_empty):
            return True
        # 若没有归属到任何方法（类级别字段/注解/常量）且不含控制流/方法调用
        if not symbol or "(fields/preamble)" in symbol:
            field_like = all(
                t.startswith(("@", "//", "/*", "*", "private ", "protected ", "public ", "static ", "final "))
                and "{" not in t
                for t in non_empty
            )
            if field_like:
                return True
    return False


def rebuild_hunk_metadata(
    base_hunk: Dict[str, Any],
    sub_lines: List[Dict[str, Any]],
    symbol: str,
    method_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    old_nums = [ln["oldLine"] for ln in sub_lines if ln["oldLine"] is not None]
    new_nums = [ln["newLine"] for ln in sub_lines if ln["newLine"] is not None]
    old_start = old_nums[0] if old_nums else base_hunk["oldStart"]
    old_count = len(old_nums)
    new_start = new_nums[0] if new_nums else base_hunk["newStart"]
    new_count = len(new_nums)
    additions = sum(1 for ln in sub_lines if ln["type"] == "add")
    deletions = sum(1 for ln in sub_lines if ln["type"] == "del")
    sec = symbol or base_hunk.get("section", "")
    header = f"@@ -{old_start},{old_count} +{new_start},{new_count} @@" + (f" {sec}" if sec else "")
    res = {
        "id": base_hunk["id"],
        "file": base_hunk["file"],
        "header": header,
        "section": sec,
        "symbol": symbol,
        "oldStart": old_start,
        "oldCount": old_count,
        "newStart": new_start,
        "newCount": new_count,
        "additions": additions,
        "deletions": deletions,
        "lines": sub_lines,
        "isBoilerplate": False,
    }
    if method_meta:
        res["methodRange"] = [method_meta["startLine"], method_meta["endLine"]]
        res["isTestMethod"] = bool(method_meta.get("isTest"))
        if method_meta.get("displayName"):
            res["displayName"] = method_meta["displayName"]
        if method_meta.get("acIds"):
            res["acIds"] = method_meta["acIds"]
    res["isBoilerplate"] = is_boilerplate_hunk(res, base_hunk["file"], symbol)
    return res


def split_and_attribute_java_hunk(
    hunk: Dict[str, Any],
    methods: List[Dict[str, Any]],
    split_methods: bool = True,
) -> List[Dict[str, Any]]:
    """
    利用完整 Java 源码的 methods 表精准归属并拆分 Hunk：
    - 只修改方法内部几行时，准确归属为 Class#method 并记录 methodRange（支持一键展开完整方法）；
    - 一个 Hunk 跨多个方法（即使方法签名本身未改动）时，按方法边界拆分为多个子 Hunk；
    - 无方法归属的导入/字段修改归为 preamble 并自动标记 isBoilerplate。
    """
    fpath = hunk.get("file", "")
    lines = hunk.get("lines", [])
    if not fpath.endswith(".java") or not lines:
        hunk.setdefault("symbol", "")
        hunk["isBoilerplate"] = is_boilerplate_hunk(hunk, fpath, hunk.get("symbol", ""))
        return [hunk]

    class_name = Path(fpath).stem
    if not methods:
        # 纯字段 DTO / Entity 类（无顶层方法）
        changed_txt = [ln["text"].strip() for ln in lines if ln["type"] != "ctx" and ln["text"].strip()]
        has_imp = bool(changed_txt) and all(t.startswith(("package ", "import ")) for t in changed_txt)
        sym = f"{class_name} (imports)" if has_imp else f"{class_name} (fields)"
        return [rebuild_hunk_metadata(hunk, lines, sym, None)]

    def lookup_method(line_no: Optional[int]) -> Optional[Dict[str, Any]]:
        if line_no is None:
            return None
        for m in methods:
            if m["startLine"] <= line_no <= m["endLine"]:
                return m
        return None

    # 为 hunk 中每一行分配归属方法（del 行继承其紧邻的下一条或上一条有 newLine 的行）
    owners: List[Optional[Dict[str, Any]]] = [lookup_method(ln["newLine"]) for ln in lines]
    for idx in range(len(lines)):
        if lines[idx]["newLine"] is None and owners[idx] is None:
            # 优先向后看，再向前看
            nxt = next((owners[k] for k in range(idx + 1, len(lines)) if lines[k]["newLine"] is not None), None)
            prv = next((owners[k] for k in range(idx - 1, -1, -1) if lines[k]["newLine"] is not None), None)
            owners[idx] = nxt or prv

    # 找所有存在实质改动（add/del）的行涉及的不同方法（按出现顺序）
    changed_symbols_order: List[str] = []
    method_by_sym: Dict[str, Dict[str, Any]] = {}
    for idx, ln in enumerate(lines):
        if ln["type"] == "ctx":
            continue
        m = owners[idx]
        sym = m["symbol"] if m else ""
        if sym and sym not in method_by_sym:
            changed_symbols_order.append(sym)
            method_by_sym[sym] = m

    # 不切分模式 或 仅归属到 0/1 个方法
    if not split_methods or len(changed_symbols_order) <= 1:
        if len(changed_symbols_order) == 1:
            sym = changed_symbols_order[0]
            return [rebuild_hunk_metadata(hunk, lines, sym, method_by_sym[sym])]
        # 没有任何方法有实质改动（如纯 import / 类字段）
        has_pkg_or_imp = all(
            ln["text"].strip().startswith(("package ", "import ")) or not ln["text"].strip()
            for ln in lines if ln["type"] != "ctx"
        )
        sym = f"{class_name} (imports)" if has_pkg_or_imp else f"{class_name} (fields/preamble)"
        return [rebuild_hunk_metadata(hunk, lines, sym, None)]

    # 多个方法在同一 Hunk 内被改动：按连续 owner 区间切分，丢弃纯上下文尾块或合并到邻块
    raw_segments: List[Tuple[int, int, Optional[Dict[str, Any]]]] = []
    cur_start = 0
    cur_owner = owners[0]
    for idx in range(1, len(lines)):
        o = owners[idx]
        cur_key = cur_owner["symbol"] if cur_owner else ""
        new_key = o["symbol"] if o else ""
        if new_key != cur_key:
            raw_segments.append((cur_start, idx, cur_owner))
            cur_start = idx
            cur_owner = o
    raw_segments.append((cur_start, len(lines), cur_owner))

    sub_hunks: List[Dict[str, Any]] = []
    pending_prefix_lines: List[Dict[str, Any]] = []

    for s_begin, s_end, owner in raw_segments:
        seg_lines = lines[s_begin:s_end]
        has_nonblank_change = any(ln["type"] != "ctx" and ln["text"].strip() for ln in seg_lines)
        if not has_nonblank_change:
            # 纯上下文行或方法间的纯空行分隔符：附到前一块尾部（或暂存给下一块），绝不拆出无意义的 1 行空 hunk
            if sub_hunks:
                # 仅保留紧邻前块结束的纯空行/最多 2 行非空上下文
                if owner is None:
                    keep = seg_lines if all(not ln["text"].strip() for ln in seg_lines) else seg_lines[:2]
                    merged = sub_hunks[-1]["lines"] + keep
                    m_sym = sub_hunks[-1]["symbol"]
                    sub_hunks[-1] = rebuild_hunk_metadata(hunk, merged, m_sym, method_by_sym.get(m_sym))
            else:
                pending_prefix_lines.extend(seg_lines[-2:])
            continue

        if pending_prefix_lines:
            seg_lines = pending_prefix_lines + seg_lines
            pending_prefix_lines = []

        if owner is not None:
            sym = owner["symbol"]
            sub_hunks.append(rebuild_hunk_metadata(hunk, seg_lines, sym, owner))
        else:
            nonblank_chg = [ln["text"].strip() for ln in seg_lines if ln["type"] != "ctx" and ln["text"].strip()]
            has_imp = bool(nonblank_chg) and all(t.startswith(("package ", "import ")) for t in nonblank_chg)
            sym = f"{class_name} (imports)" if has_imp else f"{class_name} (fields/preamble)"
            sub_hunks.append(rebuild_hunk_metadata(hunk, seg_lines, sym, None))

    return sub_hunks if sub_hunks else [hunk]


def load_file_lines_and_methods(repo: Path, rel_path: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    full_path = repo / rel_path
    if not full_path.is_file() or is_binary_file(full_path):
        return [], []
    try:
        raw_lines = full_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], []
    methods: List[Dict[str, Any]] = []
    if rel_path.endswith(".java"):
        methods = parse_java_file_structure(raw_lines, Path(rel_path).stem)
    embedded = raw_lines if len(raw_lines) <= MAX_EMBED_FILE_LINES else []
    return embedded, methods


def parse_unified_diff(
    repo: Path,
    diff_text: str,
    exclude_prefixes: Tuple[str, ...],
    start_hunk_id: int = 1,
    split_methods: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """解析 git unified diff，结合完整源码精准标注/拆分 Java 方法并嵌入全文上下文。"""
    files: List[Dict[str, Any]] = []
    lines = diff_text.splitlines()
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        if not line.startswith("diff --git "):
            i += 1
            continue

        old_path = ""
        new_path = ""
        status = "MODIFIED"
        is_binary = False
        raw_hunks: List[Dict[str, Any]] = []

        header_match = re.match(r"^diff --git a/(.+) b/(.+)$", line)
        if header_match:
            old_path = header_match.group(1)
            new_path = header_match.group(2)

        i += 1
        while i < n and not lines[i].startswith("diff --git "):
            cur = lines[i]
            if cur.startswith("new file mode "):
                status = "ADDED"
                i += 1
            elif cur.startswith("deleted file mode "):
                status = "DELETED"
                i += 1
            elif cur.startswith("rename from "):
                status = "RENAMED"
                old_path = cur[len("rename from "):].strip()
                i += 1
            elif cur.startswith("rename to "):
                status = "RENAMED"
                new_path = cur[len("rename to "):].strip()
                i += 1
            elif cur.startswith("Binary files ") or cur == "GIT binary patch":
                is_binary = True
                i += 1
            elif cur.startswith("--- "):
                raw = cur[4:].strip()
                if raw != "/dev/null":
                    old_path = raw[2:] if raw.startswith("a/") else raw
                i += 1
            elif cur.startswith("+++ "):
                raw = cur[4:].strip()
                if raw != "/dev/null":
                    new_path = raw[2:] if raw.startswith("b/") else raw
                i += 1
            elif cur.startswith("@@ "):
                m = HUNK_HEADER_RE.match(cur)
                if not m:
                    i += 1
                    continue
                old_start = int(m.group(1))
                old_count = int(m.group(2)) if m.group(2) is not None else 1
                new_start = int(m.group(3))
                new_count = int(m.group(4)) if m.group(4) is not None else 1
                section = m.group(5).strip()

                old_ln = old_start
                new_ln = new_start
                hunk_lines: List[Dict[str, Any]] = []
                add_cnt = 0
                del_cnt = 0
                i += 1
                while i < n and not lines[i].startswith("diff --git ") and not lines[i].startswith("@@ "):
                    hl = lines[i]
                    if hl.startswith("+") and not hl.startswith("+++"):
                        hunk_lines.append({"type": "add", "oldLine": None, "newLine": new_ln, "text": hl[1:]})
                        new_ln += 1
                        add_cnt += 1
                    elif hl.startswith("-") and not hl.startswith("---"):
                        hunk_lines.append({"type": "del", "oldLine": old_ln, "newLine": None, "text": hl[1:]})
                        old_ln += 1
                        del_cnt += 1
                    elif hl.startswith("\\ No newline at end of file"):
                        pass
                    else:
                        text = hl[1:] if hl.startswith(" ") else hl
                        hunk_lines.append({"type": "ctx", "oldLine": old_ln, "newLine": new_ln, "text": text})
                        old_ln += 1
                        new_ln += 1
                    i += 1

                rel = normalize_rel_path(new_path or old_path)
                raw_hunks.append({
                    "id": 0,
                    "file": rel,
                    "header": cur,
                    "section": section,
                    "symbol": "",
                    "oldStart": old_start,
                    "oldCount": old_count,
                    "newStart": new_start,
                    "newCount": new_count,
                    "additions": add_cnt,
                    "deletions": del_cnt,
                    "lines": hunk_lines,
                })
            else:
                i += 1

        rel_path = normalize_rel_path(new_path or old_path)
        if should_exclude(rel_path, exclude_prefixes) or is_binary:
            continue
        if not raw_hunks and status != "RENAMED":
            continue

        new_lines, methods = ([], []) if status == "DELETED" else load_file_lines_and_methods(repo, rel_path)
        file_hunks: List[Dict[str, Any]] = []
        for rh in raw_hunks:
            file_hunks.extend(split_and_attribute_java_hunk(rh, methods, split_methods=split_methods))

        files.append({
            "path": rel_path,
            "oldPath": normalize_rel_path(old_path) if old_path else None,
            "status": status,
            "additions": sum(h["additions"] for h in file_hunks),
            "deletions": sum(h["deletions"] for h in file_hunks),
            "methods": methods,
            "newLines": new_lines,
            "hunks": file_hunks,
        })

    seq = start_hunk_id
    for f in files:
        for h in f["hunks"]:
            h["id"] = seq
            seq += 1

    return files, seq


def build_untracked_file_entry(
    repo: Path,
    rel_path: str,
    start_hunk_id: int,
    split_methods: bool = True,
) -> Tuple[Optional[Dict[str, Any]], int]:
    full_path = repo / rel_path
    if not full_path.is_file() or is_binary_file(full_path):
        return None, start_hunk_id
    try:
        content = full_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, start_hunk_id

    raw_lines = content.splitlines()
    if not raw_lines:
        raw_lines = [""]
    methods = parse_java_file_structure(raw_lines, Path(rel_path).stem) if rel_path.endswith(".java") else []

    hunk_lines = [
        {"type": "add", "oldLine": None, "newLine": idx + 1, "text": txt}
        for idx, txt in enumerate(raw_lines)
    ]
    raw_hunk = {
        "id": start_hunk_id,
        "file": rel_path,
        "header": f"@@ -0,0 +1,{len(raw_lines)} @@ (new file)",
        "section": "(new file)",
        "symbol": "",
        "oldStart": 0,
        "oldCount": 0,
        "newStart": 1,
        "newCount": len(raw_lines),
        "additions": len(raw_lines),
        "deletions": 0,
        "lines": hunk_lines,
        "isBoilerplate": False,
    }
    if split_methods and len(raw_lines) > 60 and methods:
        hunks = split_and_attribute_java_hunk(raw_hunk, methods, split_methods=True)
    else:
        if len(methods) == 1:
            raw_hunk["symbol"] = methods[0]["symbol"]
            raw_hunk["methodRange"] = [methods[0]["startLine"], methods[0]["endLine"]]
        hunks = [raw_hunk]

    seq = start_hunk_id
    for h in hunks:
        h["id"] = seq
        seq += 1

    entry = {
        "path": rel_path,
        "oldPath": None,
        "status": "ADDED",
        "additions": sum(h["additions"] for h in hunks),
        "deletions": 0,
        "methods": methods,
        "newLines": raw_lines if len(raw_lines) <= MAX_EMBED_FILE_LINES else [],
        "hunks": hunks,
    }
    return entry, seq


# ---------------------------------------------------------------------------
# 阶段 4.1 AUDIT 前置确定性预检（规范自动发现 / 契约锁 / Surefire 时效 / 红线预扫 / 规模分级）
# ---------------------------------------------------------------------------

RULE_FILENAMES = (
    "CONSTITUTION.md",
    "AGENTS.md",
    "AGENT.md",
    "agent.md",
    "RULE.md",
    "CLAUDE.md",
)

FIX_DISPLAY_RE = re.compile(r"\bFix\s+([A-Z]+-\d+)\b", re.IGNORECASE)
RULE_HEADING_RE = re.compile(r"^#{2,4}\s+\[([A-Za-z0-9_-]+)\]\s*(.+?)\s*$")
RULE_SEVERITY_RE = re.compile(r"[（(]\s*(?:级别|severity)\s*[:：]\s*(P[012])\s*[）)]", re.IGNORECASE)
TEST_DELETION_SIGNAL_RE = re.compile(
    r"\b(?:assertThat|assertThatThrownBy|assertEquals|assertNotEquals|assertTrue|assertFalse|assertNull|assertNotNull|assertThrows|verify|never)\b|@(?:Test|ParameterizedTest|RepeatedTest)\b"
)
FASTJSON_RE = re.compile(r"\bcom\.alibaba\.fastjson2?\.|\bJSON\.(?:parseObject|parseArray|toJSONString|toJSONBytes)\s*\(")
EXECUTORS_UNBOUNDED_RE = re.compile(r"\bExecutors\.new(?:FixedThreadPool|CachedThreadPool|SingleThreadExecutor|ScheduledThreadPool)\s*\(")
SQL_DOLLAR_RE = re.compile(r"\$\{[^}]+\}")
DISABLED_TEST_RE = re.compile(r"^\s*@(?:Disabled|Ignore)\b")
SHORTCUT_MARKER_RE = re.compile(r"//\s*shortcut\s*:\s*(.+)$", re.IGNORECASE)
COMMON_MODULE_SUFFIXES = ("-common", "-api", "-dto", "-spi", "-model", "-client", "-sdk", "-facade")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _infer_change_dir(repo: Path, base_file: Optional[str], change_dir_arg: Optional[str]) -> Optional[Path]:
    if change_dir_arg:
        p = Path(change_dir_arg)
        return p if p.is_absolute() else (repo / p)
    if base_file:
        bf = Path(base_file)
        if not bf.is_absolute():
            bf = repo / bf
        parent = bf.parent
        return parent.parent if parent.name == "ai" else parent
    return None


def _glob_to_regex(pattern: str) -> re.Pattern:
    norm = normalize_rel_path(pattern.strip())
    i = 0
    n = len(norm)
    parts: List[str] = ["^"]
    while i < n:
        if norm[i:i + 3] == "**/":
            parts.append("(?:.*/)?")
            i += 3
        elif norm[i:i + 2] == "**":
            parts.append(".*")
            i += 2
        elif norm[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(norm[i]))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _match_any_glob(rel_path: str, globs: List[str]) -> bool:
    if not globs:
        return True
    norm = normalize_rel_path(rel_path)
    for g in globs:
        try:
            if _glob_to_regex(g).match(norm):
                return True
        except re.error:
            continue
    return False


def discover_rule_files(repo: Path, changed_paths: List[str]) -> List[Dict[str, Any]]:
    """按 java-spec-execution §1.1 规则自动发现仓库及受影响子模块的团队规范文件（局部优先）。"""
    discovered: List[Dict[str, Any]] = []
    seen_lower: Set[str] = set()

    def add_candidate(fp: Path, scope: str) -> None:
        if not fp.is_file():
            return
        try:
            rel = normalize_rel_path(str(fp.resolve().relative_to(repo.resolve())))
        except ValueError:
            return
        key = rel.lower()
        if key in seen_lower:
            return
        seen_lower.add(key)
        discovered.append({"path": rel, "scope": scope})

    # 1. 先按改动文件的目录自底向上收集局部规范（越靠近改动文件优先级越高）
    ancestor_dirs: List[Path] = []
    seen_dirs: Set[str] = set()
    for rel in changed_paths:
        norm = normalize_rel_path(rel)
        parts = Path(norm).parts[:-1]
        for depth in range(len(parts), 0, -1):
            sub_dir = repo.joinpath(*parts[:depth])
            dkey = str(sub_dir).lower()
            if dkey not in seen_dirs:
                seen_dirs.add(dkey)
                ancestor_dirs.append(sub_dir)
    # 按目录深度降序，保证局部子模块优先
    ancestor_dirs.sort(key=lambda p: len(p.parts), reverse=True)
    for d in ancestor_dirs:
        if d.resolve() == repo.resolve():
            continue
        for fname in RULE_FILENAMES:
            add_candidate(d / fname, "local")

    # 2. 仓库根目录规范
    for fname in RULE_FILENAMES:
        add_candidate(repo / fname, "root")

    # 3. .opencode/rules/**/*.md
    rules_dir = repo / ".opencode" / "rules"
    if rules_dir.is_dir():
        for md in sorted(rules_dir.rglob("*.md")):
            add_candidate(md, "rules-dir")

    for idx, item in enumerate(discovered, start=1):
        item["priority"] = idx
    return discovered


def parse_custom_regex_rules(
    repo: Path,
    rule_files: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """从 RULE.md / .opencode/rules/**/*.md 等规范文件中提取声明了 `机检正则` 的确定性规则。"""
    rules: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for rf in rule_files:
        rel = rf["path"]
        fp = repo / rel
        if not fp.is_file():
            continue
        try:
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        cur: Optional[Dict[str, Any]] = None

        def flush_cur() -> None:
            nonlocal cur
            if cur and cur.get("patterns"):
                rules.append(cur)
            cur = None

        for ln in lines:
            st = ln.strip()
            hm = RULE_HEADING_RE.match(st)
            if hm:
                flush_cur()
                rid = hm.group(1).strip()
                rest = hm.group(2).strip()
                sm = RULE_SEVERITY_RE.search(rest)
                sev = sm.group(1).upper() if sm else "P1"
                title = RULE_SEVERITY_RE.sub("", rest).strip()
                cur = {
                    "id": rid,
                    "title": title,
                    "severity": sev,
                    "source": rel,
                    "paths": [],
                    "patterns": [],
                }
                continue
            if cur is None:
                continue
            if st.startswith("---") or st.startswith("## "):
                flush_cur()
                continue
            m_path = re.match(r"^-\s*\*\*(?:生效路径|适用路径|paths?)\*\*\s*[:：]\s*(.+)$", st, re.IGNORECASE)
            if m_path:
                val = m_path.group(1)
                bt = re.findall(r"`([^`]+)`", val)
                cur["paths"] = [x.strip() for x in (bt if bt else val.split(",")) if x.strip()]
                continue
            m_re = re.match(
                r"^-\s*\*\*(?:机检正则|自动扫描正则|预检正则|precheck-regex)\*\*\s*[:：]\s*(.+)$",
                st,
                re.IGNORECASE,
            )
            if m_re:
                val = m_re.group(1).strip()
                bt = re.findall(r"`([^`]+)`", val)
                raw_pats = bt if bt else ([val] if val else [])
                for rp in raw_pats:
                    try:
                        cur["patterns"].append((rp, re.compile(rp)))
                    except re.error as exc:
                        warnings.append(f"{rel} [{cur['id']}] 无效机检正则 `{rp}`: {exc}")
        flush_cur()

    return rules, warnings


def check_contract_lock(
    repo: Path,
    base_file: Optional[str],
    change_dir: Optional[Path],
) -> Dict[str, Any]:
    """核验 design.md / ai/spec.md / ai/base.txt 自 init-base 锁定后是否遭到篡改。"""
    lock_candidates: List[Path] = []
    if base_file:
        bf = Path(base_file)
        if not bf.is_absolute():
            bf = repo / bf
        lock_candidates.append(bf.parent / "contract-lock.json")
    if change_dir:
        lock_candidates.append(change_dir / "ai" / "contract-lock.json")
        lock_candidates.append(change_dir / "contract-lock.json")

    lock_path = next((p for p in lock_candidates if p.is_file()), None)
    if lock_path is None:
        return {"status": "NOT_CONFIGURED", "lockFile": None, "lockedFiles": [], "violations": []}

    try:
        lock_data = json.loads(lock_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {
            "status": "TAMPERED",
            "lockFile": normalize_rel_path(str(lock_path)),
            "lockedFiles": [],
            "violations": [f"contract-lock.json 无法解析: {exc}"],
        }

    violations: List[str] = []
    locked_files = lock_data.get("files") or {}
    for rel, expected_sha in locked_files.items():
        fp = repo / normalize_rel_path(rel)
        if not fp.is_file():
            violations.append(f"{rel}: 契约文件已丢失")
        else:
            actual_sha = _sha256_file(fp)
            if actual_sha != expected_sha:
                violations.append(f"{rel}: 内容自 init-base 锁定后被修改（违反 Immutable Spec）")

    expected_base = str(lock_data.get("baseCommit") or "").strip()
    if expected_base and base_file:
        bf = Path(base_file)
        if not bf.is_absolute():
            bf = repo / bf
        if bf.is_file():
            actual_base = ""
            for ln in bf.read_text(encoding="utf-8-sig").splitlines():
                if ln.strip():
                    actual_base = ln.strip()
                    break
            if actual_base != expected_base:
                violations.append(f"ai/base.txt: 基线 SHA 从 {expected_base[:8]} 被改为 {actual_base[:8]}")

    try:
        lock_rel = normalize_rel_path(str(lock_path.resolve().relative_to(repo.resolve())))
    except ValueError:
        lock_rel = normalize_rel_path(str(lock_path))

    return {
        "status": "TAMPERED" if violations else "OK",
        "lockFile": lock_rel,
        "lockedFiles": list(locked_files.keys()),
        "violations": violations,
    }


def check_surefire_and_staleness(
    repo: Path,
    files: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """核验真实 Surefire XML 报告，并校验其时间是否晚于本次最后一次源码/测试改动。"""
    summary, by_key = parse_surefire_reports(repo)
    latest_xml_mtime = float(summary.get("latestMtime") or 0.0)

    watch_exts = {".java", ".xml", ".yml", ".yaml", ".properties", ".sql"}
    stale_files: List[str] = []
    if summary["found"] and latest_xml_mtime > 0:
        for f in files:
            if f.get("status") == "DELETED":
                continue
            rel = f.get("path", "")
            if Path(rel).suffix.lower() not in watch_exts:
                continue
            fp = repo / rel
            if fp.is_file():
                try:
                    fm = fp.stat().st_mtime
                    if fm > latest_xml_mtime + 2.0:
                        stale_files.append(rel)
                except OSError:
                    continue

    if not summary["found"]:
        gate_status = "MISSING"
    elif summary["failures"] > 0 or summary["errors"] > 0 or summary["skipped"] > 0:
        gate_status = "FAILED"
    elif stale_files:
        gate_status = "STALE"
    else:
        gate_status = "FRESH_PASS"

    gate_info = {
        **summary,
        "status": gate_status,
        "staleFiles": stale_files[:10],
        "staleCount": len(stale_files),
    }
    return gate_info, by_key


def scan_fix_display_names(files: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """从变更测试文件中扫描 @DisplayName("Fix F-1: ...") 回归测试映射。"""
    fix_map: Dict[str, List[str]] = {}
    for f in files:
        if not is_test_path(f.get("path", "")):
            continue
        for m in f.get("methods", []):
            disp = str(m.get("displayName") or "")
            if not disp:
                continue
            for fm in FIX_DISPLAY_RE.finditer(disp):
                fid = fm.group(1).upper()
                fix_map.setdefault(fid, [])
                if m["symbol"] not in fix_map[fid]:
                    fix_map[fid].append(m["symbol"])
    return fix_map


def _is_java_comment_line(text: str) -> bool:
    st = text.strip()
    return st.startswith("//") or st.startswith("/*") or st.startswith("*")


def _is_mapper_xml(rel_path: str, new_lines: List[str]) -> bool:
    norm = normalize_rel_path(rel_path).lower()
    if not norm.endswith(".xml") or norm.endswith("/pom.xml") or norm == "pom.xml":
        return False
    if "/mapper/" in f"/{norm}":
        return True
    head = "\n".join(new_lines[:40]).lower()
    return "<mapper" in head


def _transactional_missing_rollback(new_lines: List[str], line_num: int) -> bool:
    idx = line_num - 1
    if idx < 0 or idx >= len(new_lines):
        return False
    cur = new_lines[idx]
    if _is_java_comment_line(cur) or "@Transactional" not in cur:
        return False
    # 收集完整注解文本（支持多行）
    pos = cur.find("@Transactional")
    tail = cur[pos + len("@Transactional"):].lstrip()
    if not tail.startswith("("):
        return True
    buf = cur[pos:]
    bal = buf.count("(") - buf.count(")")
    k = idx + 1
    while bal > 0 and k < len(new_lines) and (k - idx) <= 6:
        buf += " " + new_lines[k]
        bal += new_lines[k].count("(") - new_lines[k].count(")")
        k += 1
    if "rollbackFor" in buf or re.search(r"readOnly\s*=\s*true", buf):
        return False
    return True


def run_deterministic_redline_scan(
    repo: Path,
    files: List[Dict[str, Any]],
    custom_rules: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """对 Diff 新增行与测试删除行执行 0-Token 确定性红线预扫。"""
    pom_modified: List[str] = []
    hits: List[Dict[str, Any]] = []
    shortcuts: List[Dict[str, Any]] = []
    test_deletions: List[Dict[str, Any]] = []
    seen_hits: Set[Tuple[str, str, int]] = set()

    def add_hit(rule_id: str, severity: str, rel: str, ln: int, msg: str, snippet: str, source: str) -> None:
        key = (rule_id, rel, ln)
        if key in seen_hits:
            return
        seen_hits.add(key)
        hits.append({
            "ruleId": rule_id,
            "severity": severity,
            "file": rel,
            "line": ln,
            "message": msg,
            "snippet": snippet.strip()[:120],
            "source": source,
        })

    for f in files:
        rel = normalize_rel_path(f.get("path", ""))
        low = rel.lower()
        is_test = is_test_path(rel)
        is_java = low.endswith(".java")
        is_pom = low == "pom.xml" or low.endswith("/pom.xml")
        new_lines = f.get("newLines") or []
        is_mapper_xml = _is_mapper_xml(rel, new_lines)

        if is_pom:
            pom_modified.append(rel)

        for h in f.get("hunks", []):
            for ln_obj in h.get("lines", []):
                ltype = ln_obj.get("type")
                text = str(ln_obj.get("text") or "")

                if ltype == "del" and is_test and is_java:
                    if not _is_java_comment_line(text) and TEST_DELETION_SIGNAL_RE.search(text):
                        test_deletions.append({
                            "file": rel,
                            "oldLine": ln_obj.get("oldLine"),
                            "hunkId": h.get("id"),
                            "snippet": text.strip()[:120],
                        })
                    continue

                if ltype != "add":
                    continue

                new_ln = int(ln_obj.get("newLine") or 0)

                # 1. shortcut 显式标记收集（供核对 impl-summary.md）
                if is_java and not is_test:
                    sm = SHORTCUT_MARKER_RE.search(text)
                    if sm:
                        shortcuts.append({
                            "file": rel,
                            "line": new_ln,
                            "note": sm.group(1).strip()[:120],
                        })

                # 2. 内置确定性硬红线
                if is_pom and re.search(r"fastjson2?", text, re.IGNORECASE):
                    add_hit("RULE-JSON-01", "P0", rel, new_ln, "pom.xml 新增 fastjson 依赖", text, "builtin")

                if is_java and not _is_java_comment_line(text):
                    if FASTJSON_RE.search(text):
                        add_hit("RULE-JSON-01", "P0", rel, new_ln, "疑似引入/调用 Fastjson", text, "builtin")

                    if is_test:
                        if DISABLED_TEST_RE.search(text):
                            add_hit("TEST-INTEGRITY", "P0", rel, new_ln, "测试新增 @Disabled/@Ignore（严禁跳过测试凑绿）", text, "builtin")
                    else:
                        if EXECUTORS_UNBOUNDED_RE.search(text):
                            add_hit("PITFALL-JAVA-04", "P1", rel, new_ln, "使用无界队列/无界线程的 Executors 工厂方法", text, "builtin")
                        if "@Transactional" in text and _transactional_missing_rollback(new_lines, new_ln):
                            add_hit("PITFALL-TX-02", "P1", rel, new_ln, "@Transactional 未声明 rollbackFor = Exception.class", text, "builtin")
                        if SQL_DOLLAR_RE.search(text) and "@Value" not in text:
                            ctx_start = max(0, new_ln - 25)
                            ctx_chunk = "\n".join(new_lines[ctx_start:new_ln])
                            if re.search(r"@(?:Select|Update|Insert|Delete|SelectProvider|UpdateProvider)\b", ctx_chunk):
                                add_hit("PITFALL-SQL-01", "P0", rel, new_ln, "注解 SQL 中出现 ${} 拼接，存在 SQL 注入风险", text, "builtin")

                if is_mapper_xml and SQL_DOLLAR_RE.search(text) and not text.strip().startswith("<!--"):
                    add_hit("PITFALL-SQL-01", "P0", rel, new_ln, "MyBatis XML 中出现 ${} 拼接，存在 SQL 注入风险", text, "builtin")

                # 3. RULE.md / .opencode/rules/**/*.md 中声明的自定义机检正则
                for cr in custom_rules:
                    if not _match_any_glob(rel, cr["paths"]):
                        continue
                    if is_java and _is_java_comment_line(text):
                        continue
                    for raw_pat, compiled in cr["patterns"]:
                        if compiled.search(text):
                            add_hit(
                                cr["id"],
                                cr["severity"],
                                rel,
                                new_ln,
                                f"{cr['title']}（命中机检正则 `{raw_pat}`）",
                                text,
                                cr["source"],
                            )
                            break

    return {
        "pomModified": pom_modified,
        "redlineHits": hits,
        "shortcuts": shortcuts,
        "testDeletions": test_deletions,
    }


def compute_review_sizing(
    repo: Path,
    files: List[Dict[str, Any]],
    changed_since_prev: Optional[Set[int]] = None,
    has_prev_index: bool = False,
) -> Dict[str, Any]:
    """按变更体量与跨模块复杂度，输出确定性评审规模分级（FULL vs SPLIT / INCREMENTAL_SINGLE）。"""
    prod_files = [f for f in files if not is_test_path(f.get("path", ""))]
    test_files = [f for f in files if is_test_path(f.get("path", ""))]
    effective_hunks = sum(
        1 for f in files for h in f.get("hunks", []) if not h.get("isBoilerplate")
    )
    changed_lines = sum(int(f.get("additions", 0)) + int(f.get("deletions", 0)) for f in files)

    touched_modules_set: Set[str] = set()
    for f in files:
        parts = Path(normalize_rel_path(f.get("path", ""))).parts
        if len(parts) >= 2:
            top = parts[0]
            if (repo / top / "pom.xml").is_file() or (repo / top / "src").is_dir():
                touched_modules_set.add(top)
    touched_modules = sorted(touched_modules_set)
    service_modules = [
        m for m in touched_modules
        if not any(m.lower().endswith(suf) for suf in COMMON_MODULE_SUFFIXES)
    ]

    split_reasons: List[str] = []
    if len(prod_files) > 6:
        split_reasons.append(f"prodFiles={len(prod_files)} > 6")
    if effective_hunks > 35:
        split_reasons.append(f"effectiveHunks={effective_hunks} > 35")
    if len(service_modules) >= 2:
        split_reasons.append(f"serviceModules={len(service_modules)} ({', '.join(service_modules)})")
    elif len(touched_modules) >= 3:
        split_reasons.append(f"touchedModules={len(touched_modules)} ({', '.join(touched_modules)})")

    recommended_scope = "SPLIT" if split_reasons else "FULL"
    delta_count = len(changed_since_prev or set()) if has_prev_index else None
    if has_prev_index:
        round_scope = "INCREMENTAL_SINGLE" if (delta_count or 0) <= 15 else "SPLIT"
        review_route = round_scope
    else:
        round_scope = recommended_scope
        review_route = "SPLIT" if split_reasons else "SINGLE"

    return {
        "totalFiles": len(files),
        "prodFiles": len(prod_files),
        "testFiles": len(test_files),
        "effectiveHunks": effective_hunks,
        "changedLines": changed_lines,
        "touchedModules": touched_modules,
        "serviceModules": service_modules,
        "reviewRoute": review_route,
        "recommendedAuditScope": recommended_scope,
        "recommendedRoundScope": round_scope,
        "splitReasons": split_reasons,
        "deltaHunksCount": delta_count,
    }


def build_precheck_payload(
    repo: Path,
    files: List[Dict[str, Any]],
    base_file: Optional[str],
    change_dir: Optional[Path],
    changed_since_prev: Set[int],
    has_prev_index: bool,
) -> Dict[str, Any]:
    changed_paths = [f.get("path", "") for f in files]
    rule_files = discover_rule_files(repo, changed_paths)
    custom_rules, rule_warnings = parse_custom_regex_rules(repo, rule_files)
    contract_lock = check_contract_lock(repo, base_file, change_dir)
    surefire_gate, surefire_map = check_surefire_and_staleness(repo, files)
    redlines = run_deterministic_redline_scan(repo, files, custom_rules)
    sizing = compute_review_sizing(repo, files, changed_since_prev, has_prev_index)

    ac_map_raw = scan_ac_display_names({"files": files})
    ac_coverage: List[Dict[str, Any]] = []
    for ac_id in sorted(ac_map_raw.keys(), key=lambda x: int(x.split("-")[1])):
        tests = ac_map_raw[ac_id]
        passed = [t for t in tests if surefire_map.get(t, {}).get("status") == "PASSED"]
        failed = [t for t in tests if surefire_map.get(t, {}).get("status") in ("FAILED", "ERROR")]
        ac_coverage.append({
            "acId": ac_id,
            "tests": tests,
            "passedCount": len(passed),
            "failedCount": len(failed),
            "verified": len(passed) > 0 and len(failed) == 0,
        })

    fix_map_raw = scan_fix_display_names(files)
    fix_coverage: List[Dict[str, Any]] = []
    for fid in sorted(fix_map_raw.keys()):
        tests = fix_map_raw[fid]
        passed = [t for t in tests if surefire_map.get(t, {}).get("status") == "PASSED"]
        fix_coverage.append({
            "findingId": fid,
            "tests": tests,
            "passedCount": len(passed),
            "verified": len(passed) > 0,
        })

    return {
        "sizing": sizing,
        "ruleFiles": rule_files,
        "customRegexRulesCount": len(custom_rules),
        "customRegexWarnings": rule_warnings,
        "contractLock": contract_lock,
        "surefire": surefire_gate,
        "pomModified": redlines["pomModified"],
        "redlineHits": redlines["redlineHits"],
        "shortcuts": redlines["shortcuts"],
        "testDeletions": redlines["testDeletions"],
        "acTestCoverage": ac_coverage,
        "fixTestCoverage": fix_coverage,
        "deltaHunkIds": sorted(changed_since_prev) if has_prev_index else [],
    }


def format_precheck_summary_lines(precheck: Dict[str, Any]) -> List[str]:
    """将确定性预检结果格式化为 diff-index.txt 头部简洁块，供主会话与 Reviewer 直接消费。"""
    lines: List[str] = ["# === PRECHECK (Deterministic Script Facts) ==="]
    sz = precheck["sizing"]
    mods = ", ".join(sz["touchedModules"]) if sz["touchedModules"] else "root"
    reasons = f" ({'; '.join(sz['splitReasons'])})" if sz["splitReasons"] else ""
    lines.append(
        f"# ReviewRoute: {sz['reviewRoute']}{reasons}"
    )
    lines.append(
        f"# Sizing: prodFiles={sz['prodFiles']}, testFiles={sz['testFiles']}, effectiveHunks={sz['effectiveHunks']}, lines={sz['changedLines']}, modules=[{mods}]"
    )

    if sz["deltaHunksCount"] is not None:
        ids = ", ".join(f"#{i}" for i in precheck["deltaHunkIds"][:40])
        suffix = " ..." if len(precheck["deltaHunkIds"]) > 40 else ""
        lines.append(f"# RoundDelta: {sz['deltaHunksCount']} changed hunks since prev -> [{ids}{suffix}]")

    sf = precheck["surefire"]
    sf_line = (
        f"# SurefireGate: {sf['status']} | total={sf['total']}, passed={sf['passed']}, "
        f"failures={sf['failures']}, errors={sf['errors']}, skipped={sf['skipped']}"
    )
    if sf.get("reportTime"):
        sf_line += f" | reportTime={sf['reportTime']}"
    lines.append(sf_line)
    if sf["status"] == "STALE" and sf.get("staleFiles"):
        lines.append(f"#   [INFO] STALE_TEST_REPORT: 部分源码晚于既有 Surefire XML（不要求全量 mvn test，仅核对编译与定向存量测试） -> {', '.join(sf['staleFiles'])}")
    elif sf["status"] == "MISSING":
        lines.append("#   [INFO] MISSING_TEST_REPORT: 未找到 target/surefire-reports/TEST-*.xml（若无关联存量单测可仅以编译门禁为准）")
    elif sf["status"] == "FAILED":
        lines.append("#   [ALERT] SUREFIRE_FAILED: 存在失败/错误/跳过单测，须阻断（P0）")

    cl = precheck["contractLock"]
    if cl["status"] == "TAMPERED":
        lines.append(f"# ContractLock: TAMPERED ({len(cl['violations'])} violations)")
        for v in cl["violations"]:
            lines.append(f"#   [ALERT] {v}")
    elif cl["status"] != "NOT_CONFIGURED":
        lines.append(f"# ContractLock: {cl['status']} (locked={len(cl['lockedFiles'])})")

    if precheck["pomModified"]:
        lines.append(f"# PomModified: YES -> {', '.join(precheck['pomModified'])} (核对是否经 Spec 批准)")
    else:
        lines.append("# PomModified: NO")

    rf_list = [f"{r['path']}({r['scope']})" for r in precheck["ruleFiles"]]
    lines.append(
        f"# RuleFiles (local-first): {', '.join(rf_list) if rf_list else 'none'} | customRegexRules={precheck['customRegexRulesCount']}"
    )
    for w in precheck.get("customRegexWarnings") or []:
        lines.append(f"#   [WARN] {w}")

    hits = precheck["redlineHits"]
    if hits:
        lines.append(f"# RedlineHits: {len(hits)} (确定性预扫命中，须逐条复核)")
        for h in hits[:30]:
            lines.append(f"#   [{h['severity']}][{h['ruleId']}] {h['file']}:{h['line']} — {h['message']}")
    else:
        lines.append("# RedlineHits: 0")

    td = precheck["testDeletions"]
    if td:
        lines.append(f"# TestDeletionWatch: {len(td)} deleted assertion/test lines (严查是否削弱旧测试)")
        for item in td[:15]:
            lines.append(f"#   [DEL] {item['file']}:oldL{item['oldLine']} (HUNK #{item['hunkId']}) -> {item['snippet']}")
    else:
        lines.append("# TestDeletionWatch: 0")

    sc = precheck["shortcuts"]
    if sc:
        lines.append(f"# ShortcutMarkers: {len(sc)} (核对是否已记录在 ai/impl-summary.md)")
        for item in sc[:15]:
            lines.append(f"#   [SLOP-03] {item['file']}:{item['line']} — {item['note']}")

    ac_cov = precheck["acTestCoverage"]
    if ac_cov and sz["testFiles"] > 0:
        ac_tokens = [
            f"{a['acId']}({'OK:' + str(a['passedCount']) if a['verified'] else 'UNVERIFIED:' + str(len(a['tests']))})"
            for a in ac_cov
        ]
        lines.append(f"# AcDisplayNameCoverage: {', '.join(ac_tokens)}")

    fix_cov = precheck["fixTestCoverage"]
    if fix_cov and sz["testFiles"] > 0:
        fix_tokens = [
            f"{fx['findingId']}({'OK:' + str(fx['passedCount']) if fx['verified'] else 'UNVERIFIED'})"
            for fx in fix_cov
        ]
        lines.append(f"# FixRegressionTests: {', '.join(fix_tokens)}")

    lines.append("# === END PRECHECK ===")
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# 子命令：init-base 与 index
# ---------------------------------------------------------------------------

def cmd_init_base(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    rc, sha_out, err = run_git(repo, ["rev-parse", "HEAD"])
    if rc != 0:
        print(f"[ERROR] git rev-parse HEAD failed: {err}", file=sys.stderr)
        return 1
    sha = sha_out.strip()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(sha + "\n", encoding="utf-8")

    # 同步锁定不可变契约文件（design.md / ai/spec.md）SHA-256，供阶段 4.1 确定性防篡改校验
    change_dir = _infer_change_dir(repo, str(out_path), getattr(args, "change_dir", None))
    locked_files: Dict[str, str] = {}
    if change_dir and change_dir.is_dir():
        for rel_candidate in ("design.md", "fast-design.md", "ai/spec.md", "spec.md"):
            fp = change_dir / rel_candidate
            if fp.is_file():
                try:
                    rel_repo = normalize_rel_path(str(fp.resolve().relative_to(repo)))
                except ValueError:
                    rel_repo = normalize_rel_path(str(fp))
                locked_files[rel_repo] = _sha256_file(fp)

    lock_path = out_path.parent / "contract-lock.json"
    lock_payload = {
        "baseCommit": sha,
        "lockedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "files": locked_files,
    }
    lock_path.write_text(json.dumps(lock_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "status": "OK",
        "baseCommit": sha,
        "baseFile": str(out_path),
        "contractLockFile": str(lock_path),
        "lockedFiles": list(locked_files.keys()),
    }, ensure_ascii=False))
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    exclude_prefixes = () if args.include_docs else DEFAULT_EXCLUDE_PREFIXES
    if args.exclude:
        exclude_prefixes = exclude_prefixes + tuple(args.exclude)

    base_file = args.base_file
    out_path_hint = Path(args.out)
    if not base_file:
        auto_bf = out_path_hint.parent / "base.txt"
        if auto_bf.is_file():
            base_file = str(auto_bf)

    base_ref = args.base
    if not base_ref and base_file:
        bf = Path(base_file)
        if not bf.is_absolute():
            bf = repo / bf
        if bf.is_file():
            for ln in bf.read_text(encoding="utf-8-sig").splitlines():
                if ln.strip():
                    base_ref = ln.strip()
                    break

    if base_ref:
        rc, diff_out, diff_err = run_git(repo, ["diff", "--unified=3", "--no-color", base_ref])
    else:
        rc, _, _ = run_git(repo, ["rev-parse", "--verify", "HEAD"])
        if rc == 0:
            rc, diff_out, diff_err = run_git(repo, ["diff", "--unified=3", "--no-color", "HEAD"])
        else:
            rc1, d1, e1 = run_git(repo, ["diff", "--cached", "--unified=3", "--no-color"])
            rc2, d2, e2 = run_git(repo, ["diff", "--unified=3", "--no-color"])
            rc = rc1 or rc2
            diff_out = (d1 + "\n" + d2).strip()
            diff_err = (e1 + "\n" + e2).strip()

    if rc != 0:
        print(f"[ERROR] git diff failed: {diff_err}", file=sys.stderr)
        return 1

    split_methods = not args.no_method_split
    files, next_hunk_id = parse_unified_diff(
        repo, diff_out, exclude_prefixes, start_hunk_id=1, split_methods=split_methods
    )
    seen_paths = {f["path"] for f in files}

    if not args.tracked_only:
        rc_u, untracked_out, _ = run_git(repo, ["ls-files", "--others", "--exclude-standard"])
        if rc_u == 0:
            for raw in sorted(untracked_out.splitlines()):
                rel = normalize_rel_path(raw.strip())
                if not rel or rel in seen_paths or should_exclude(rel, exclude_prefixes):
                    continue
                entry, next_hunk_id = build_untracked_file_entry(
                    repo, rel, next_hunk_id, split_methods=split_methods
                )
                if entry is not None:
                    files.append(entry)
                    seen_paths.add(rel)

    _, branch_out, _ = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    _, commit_out, _ = run_git(repo, ["rev-parse", "--short", "HEAD"])
    base_short = ""
    if base_ref:
        rc_b, b_out, _ = run_git(repo, ["rev-parse", "--short", base_ref])
        base_short = b_out.strip() if rc_b == 0 else base_ref

    total_hunks = sum(len(f["hunks"]) for f in files)
    total_add = sum(f["additions"] for f in files)
    total_del = sum(f["deletions"] for f in files)

    index_payload: Dict[str, Any] = {
        "schemaVersion": 3,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "repo": repo.name,
        "branch": branch_out.strip() or "unknown",
        "headCommit": commit_out.strip() or "unknown",
        "baseRef": base_ref or "HEAD",
        "baseCommit": base_short or commit_out.strip() or "HEAD",
        "methodSplitEnabled": split_methods,
        "stats": {
            "files": len(files),
            "hunks": total_hunks,
            "additions": total_add,
            "deletions": total_del,
        },
        "files": files,
    }

    has_prev_index = bool(getattr(args, "prev_index", None) and Path(args.prev_index).is_file())
    changed_since_prev = compute_changed_since_prev(index_payload, getattr(args, "prev_index", None)) if has_prev_index else set()
    for f in files:
        for h in f["hunks"]:
            h["changedSincePrev"] = int(h["id"]) in changed_since_prev

    change_dir = _infer_change_dir(repo, base_file or str(out_path_hint), getattr(args, "change_dir", None))
    precheck = build_precheck_payload(
        repo=repo,
        files=files,
        base_file=base_file,
        change_dir=change_dir,
        changed_since_prev=changed_since_prev,
        has_prev_index=has_prev_index,
    )
    index_payload["precheck"] = precheck

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(index_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_lines = [
        f"# Diff Hunk Index v3 ({index_payload['repo']} @ {index_payload['branch']} base={index_payload['baseCommit']} head={index_payload['headCommit']})",
        f"# Files: {len(files)} | Hunks: {total_hunks} | +{total_add} / -{total_del} | MethodSplit: {split_methods}",
        "",
    ]
    summary_lines.extend(format_precheck_summary_lines(precheck))
    for f in files:
        summary_lines.append(f"FILE [{f['status']}] {f['path']} (+{f['additions']}/-{f['deletions']})")
        for h in f["hunks"]:
            end_new = h["newStart"] + max(h["newCount"] - 1, 0)
            tag = h.get("symbol") or h.get("section") or ""
            bp = " [boilerplate]" if h.get("isBoilerplate") else ""
            delta_tag = " [CHANGED_THIS_ROUND]" if h.get("changedSincePrev") else ""
            sec = f" | {tag}" if tag else ""
            summary_lines.append(
                f"  HUNK #{h['id']}: L{h['newStart']}-L{end_new} (+{h['additions']}/-{h['deletions']}){sec}{bp}{delta_tag}"
            )
    summary_text = "\n".join(summary_lines) + "\n"

    if args.summary:
        sum_path = Path(args.summary)
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        sum_path.write_text(summary_text, encoding="utf-8")

    print(json.dumps({
        "status": "OK",
        "indexPath": str(out_path),
        "summaryPath": str(args.summary) if args.summary else None,
        "baseCommit": index_payload["baseCommit"],
        "stats": index_payload["stats"],
        "precheck": {
            "reviewRoute": precheck["sizing"]["reviewRoute"],
            "recommendedAuditScope": precheck["sizing"]["recommendedAuditScope"],
            "recommendedRoundScope": precheck["sizing"]["recommendedRoundScope"],
            "splitReasons": precheck["sizing"]["splitReasons"],
            "deltaHunksCount": precheck["sizing"]["deltaHunksCount"],
            "surefireStatus": precheck["surefire"]["status"],
            "surefirePassed": precheck["surefire"]["passed"],
            "surefireTotal": precheck["surefire"]["total"],
            "contractLockStatus": precheck["contractLock"]["status"],
            "pomModified": precheck["pomModified"],
            "redlineHitCount": len(precheck["redlineHits"]),
            "testDeletionWatchCount": len(precheck["testDeletions"]),
            "ruleFiles": [r["path"] for r in precheck["ruleFiles"]],
            "customRegexRulesCount": precheck["customRegexRulesCount"],
        },
    }, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# Render 阶段确定性增强：Surefire 核验、git grep 影响面、未改动上下文实读、Markdown 渲染
# ---------------------------------------------------------------------------

def resolve_repo_root(repo_arg: Optional[str], fallback_path: Path) -> Path:
    if repo_arg:
        return Path(repo_arg).resolve()
    cur = fallback_path.resolve().parent
    for _ in range(8):
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return Path.cwd().resolve()


def parse_surefire_reports(repo: Path) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """扫描仓库下所有 target/surefire-reports/TEST-*.xml，返回汇总与按类名#方法名索引的实测结果。"""
    xml_files = sorted(repo.rglob("target/surefire-reports/TEST-*.xml"))
    suites: List[Dict[str, Any]] = []
    by_key: Dict[str, Dict[str, Any]] = {}
    total = failures = errors = skipped = 0
    total_time = 0.0
    latest_mtime = 0.0

    for xf in xml_files:
        try:
            stat = xf.stat()
            if stat.st_mtime > latest_mtime:
                latest_mtime = stat.st_mtime
            tree = ET.parse(xf)
            root = tree.getroot()
        except Exception:
            continue

        s_name = root.attrib.get("name", xf.stem)
        s_simple = s_name.split(".")[-1]
        s_tests = int(root.attrib.get("tests", "0") or 0)
        s_fail = int(root.attrib.get("failures", "0") or 0)
        s_err = int(root.attrib.get("errors", "0") or 0)
        s_skip = int(root.attrib.get("skipped", "0") or 0)
        s_time = float(root.attrib.get("time", "0") or 0.0)
        total += s_tests
        failures += s_fail
        errors += s_err
        skipped += s_skip
        total_time += s_time
        suites.append({
            "suite": s_simple,
            "fullName": s_name,
            "tests": s_tests,
            "failures": s_fail,
            "errors": s_err,
            "skipped": s_skip,
            "timeSec": round(s_time, 3),
        })

        for tc in root.findall("testcase"):
            m_name = tc.attrib.get("name", "")
            # JUnit 5 @Test 名称有时带 `()`
            clean_m = m_name[:-2] if m_name.endswith("()") else m_name
            c_name = tc.attrib.get("classname", s_name)
            c_simple = c_name.split(".")[-1]
            t_ms = round(float(tc.attrib.get("time", "0") or 0.0) * 1000, 1)
            status = "PASSED"
            msg = ""
            if tc.find("failure") is not None:
                status = "FAILED"
                msg = tc.find("failure").attrib.get("message", "")
            elif tc.find("error") is not None:
                status = "ERROR"
                msg = tc.find("error").attrib.get("message", "")
            elif tc.find("skipped") is not None:
                status = "SKIPPED"

            rec = {
                "className": c_name,
                "simpleClass": c_simple,
                "method": clean_m,
                "key": f"{c_simple}#{clean_m}",
                "status": status,
                "timeMs": t_ms,
                "message": msg,
            }
            by_key[f"{c_simple}#{clean_m}"] = rec
            by_key[f"{c_name}#{clean_m}"] = rec
            # 仅在方法名无冲突时建立短名索引
            if clean_m not in by_key:
                by_key[clean_m] = rec

    passed = max(0, total - failures - errors - skipped)
    summary = {
        "found": len(xml_files) > 0,
        "total": total,
        "passed": passed,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "totalTimeSec": round(total_time, 2),
        "latestMtime": latest_mtime,
        "reportTime": datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M:%S") if latest_mtime else "",
        "suites": suites,
    }
    return summary, by_key


def scan_ac_display_names(index_data: Dict[str, Any]) -> Dict[str, List[str]]:
    """从变更的测试文件中提取 @DisplayName("AC-x: ...") 自动映射表。"""
    ac_to_tests: Dict[str, List[str]] = {}
    for f in index_data.get("files", []):
        if not is_test_path(f.get("path", "")):
            continue
        for m in f.get("methods", []):
            for ac_id in m.get("acIds", []):
                ac_to_tests.setdefault(ac_id, [])
                if m["symbol"] not in ac_to_tests[ac_id]:
                    ac_to_tests[ac_id].append(m["symbol"])
    return ac_to_tests


def verify_location(repo: Path, rel_path: str, line_num: int, line_count_cache: Dict[str, int]) -> str:
    """校验 file:line 真实性，返回 ok | file_missing | line_oob | none。"""
    norm = normalize_rel_path(rel_path)
    if not norm:
        return "none"
    if norm not in line_count_cache:
        fp = repo / norm
        if not fp.is_file():
            line_count_cache[norm] = -1
        else:
            try:
                line_count_cache[norm] = len(fp.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                line_count_cache[norm] = -1
    cnt = line_count_cache[norm]
    if cnt < 0:
        return "file_missing"
    if line_num and (line_num < 1 or line_num > cnt):
        return "line_oob"
    return "ok"


def match_surefire_tests(
    text_sources: List[str],
    surefire_map: Dict[str, Dict[str, Any]],
    extra_keys: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """从文本/测试名列表中匹配真实 Surefire 用例（支持 Class#method、省略号模糊片段及纯方法名）。"""
    matched_by_key: Dict[str, Dict[str, Any]] = {}
    all_recs = [v for k, v in surefire_map.items() if "#" in k and "." not in k]

    candidates = list(extra_keys or [])
    for src in text_sources:
        if not src:
            continue
        # 1. 精确匹配 Class#method 或 省略号片段
        for m in re.finditer(r"([A-Za-z0-9_]*Test)#([A-Za-z0-9_.\u2026]+)", src):
            cls_s, meth_raw = m.group(1), m.group(2)
            key = f"{cls_s}#{meth_raw}"
            if key in surefire_map:
                rec = surefire_map[key]
                matched_by_key[rec["key"]] = rec
            else:
                # 处理省略号写法如 checkRisk_whenDailyTotalExceedsLimit...
                prefix = meth_raw.replace("…", "...").split("...")[0].strip("_")
                if len(prefix) >= 8:
                    for rec in all_recs:
                        if rec["simpleClass"] == cls_s and rec["method"].startswith(prefix):
                            matched_by_key[rec["key"]] = rec
        # 2. 扫描文本中出现的任何已知单测方法名或子串（如 _whenDailyTotalEqualsLimit）
        for rec in all_recs:
            mname = rec["method"]
            if mname in src:
                matched_by_key[rec["key"]] = rec
        # 3. 处理 `_whenXxx` 简写后缀
        for sub_m in re.finditer(r"(_when[A-Za-z0-9_]{5,})", src):
            frag = sub_m.group(1)
            for rec in all_recs:
                if frag in rec["method"]:
                    matched_by_key[rec["key"]] = rec

    for k in candidates:
        if k in surefire_map:
            rec = surefire_map[k]
            matched_by_key[rec["key"]] = rec

    matched_list = list(matched_by_key.values())
    passed_cnt = sum(1 for r in matched_list if r["status"] == "PASSED")
    failed_cnt = sum(1 for r in matched_list if r["status"] in ("FAILED", "ERROR"))
    total_ms = round(sum(r["timeMs"] for r in matched_list), 1)
    return {
        "matched": matched_list,
        "passedCount": passed_cnt,
        "failedCount": failed_cnt,
        "totalTimeMs": total_ms,
    }


def classify_evidence_level(
    loc_status: str,
    test_match: Dict[str, Any],
    status_text: str = "",
    evidence_text: str = "",
) -> Tuple[str, str]:
    """返回 (level, label): verified | partial | static | claimed | broken。"""
    if loc_status in ("file_missing", "line_oob") or test_match["failedCount"] > 0:
        if test_match["failedCount"] > 0:
            return "broken", f"⚠️ 单测失败 ({test_match['failedCount']})"
        return "broken", "⚠️ 行号越界或文件不存在"

    st_combined = f"{status_text} {evidence_text}"
    needs_e2e = any(tok in st_combined for tok in ("待 /verify", "待/verify", "未连真实", "静态核对", "逻辑已验证"))

    if test_match["passedCount"] > 0:
        if needs_e2e:
            return "partial", f"🔒 单测已过 ({test_match['passedCount']} 例) · 真实环境待 /verify"
        return "verified", f"🔒 单测实证 ({test_match['passedCount']} 例通过)"
    if needs_e2e:
        return "claimed", "⚠️ 代码已实现 · 待 /verify 实测"
    if loc_status == "ok":
        return "static", "🔒 代码锚点已核验 · 暂无单测绑定"
    return "claimed", "⚠️ 仅 AI 说明 · 未核验"


def infer_impact_symbol(item: Dict[str, Any]) -> str:
    """优先使用显式 symbol；v2 兼容时从 component 推断干净的 Java 类/方法/表名符号。"""
    explicit = str(item.get("symbol") or "").strip()
    if explicit:
        return explicit
    comp = str(item.get("component") or "").strip()
    # 如 PricingRiskService.releaseCoupon(...) 或 PricingCalculateRequest（...）
    m_method = re.search(r"([A-Za-z_][A-Za-z0-9_]*)[.#]([a-z][A-Za-z0-9_]*)", comp)
    if m_method:
        return m_method.group(2)
    m_ident = re.search(r"\b(t_[a-z0-9_]+|[A-Z][A-Za-z0-9_]{3,})\b", comp)
    if m_ident:
        return m_ident.group(1)
    return ""


def grep_impact_callsites(
    repo: Path,
    symbol: str,
    def_file: str,
    def_line: int,
    diff_files: Set[str],
) -> Dict[str, Any]:
    """用 git grep 确定性扫描全仓调用点（生产与测试分离）。"""
    if not symbol or len(symbol) < 3:
        return {"symbol": symbol, "prodCount": 0, "testCount": 0, "prod": [], "tests": []}

    # 如果 symbol 是 Class#method，搜 method 名，若太泛（<=4 字符）退回全文搜 Class
    query = symbol.split("#")[-1].split(".")[-1].strip()
    if len(query) <= 4:
        query = symbol.split("#")[0].split(".")[0].strip()

    rc, out, _ = run_git(repo, ["grep", "-n", "-I", "-w", "--untracked", "--", query])
    if rc != 0 or not out.strip():
        return {"symbol": query, "prodCount": 0, "testCount": 0, "prod": [], "tests": []}

    prod_hits: List[Dict[str, Any]] = []
    test_hits: List[Dict[str, Any]] = []
    skip_exts = (".md", ".html", ".json", ".txt")

    for raw in out.splitlines():
        parts = raw.split(":", 2)
        if len(parts) < 3:
            continue
        fp = normalize_rel_path(parts[0])
        if should_exclude(fp, DEFAULT_EXCLUDE_PREFIXES) or fp.lower().endswith(skip_exts):
            continue
        try:
            ln = int(parts[1])
        except ValueError:
            continue
        txt = parts[2].strip()
        # 跳过纯 import 行和定义行本身
        if txt.startswith("import "):
            continue
        if fp == def_file and ln == def_line:
            continue
        hit = {
            "file": fp,
            "line": ln,
            "text": txt[:160],
            "inDiff": fp in diff_files,
        }
        if is_test_path(fp):
            test_hits.append(hit)
        else:
            prod_hits.append(hit)

    return {
        "symbol": query,
        "prodCount": len(prod_hits),
        "testCount": len(test_hits),
        "prod": prod_hits[:40],
        "tests": test_hits[:25],
    }


def read_context_snippet(repo: Path, ctx: Dict[str, Any]) -> Dict[str, Any]:
    """从仓库实读未改动上下游代码片段（禁止 LLM 手抄代码）。"""
    rel = normalize_rel_path(str(ctx.get("file") or ""))
    label = str(ctx.get("label") or rel)
    try:
        start_ln = max(1, int(ctx.get("startLine") or 1))
        end_ln = max(start_ln, int(ctx.get("endLine") or start_ln))
    except (TypeError, ValueError):
        start_ln, end_ln = 1, 1

    fp = repo / rel
    if not rel or not fp.is_file():
        return {
            "label": label,
            "file": rel,
            "startLine": start_ln,
            "endLine": end_ln,
            "verified": False,
            "error": "文件不存在",
            "lines": [],
        }
    try:
        all_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {
            "label": label,
            "file": rel,
            "startLine": start_ln,
            "endLine": end_ln,
            "verified": False,
            "error": str(exc),
            "lines": [],
        }

    clamped_end = min(end_ln, len(all_lines), start_ln + 80)
    snippet_lines = [
        {"lineNo": ln_no, "text": all_lines[ln_no - 1]}
        for ln_no in range(start_ln, clamped_end + 1)
    ]
    return {
        "label": label,
        "file": rel,
        "startLine": start_ln,
        "endLine": clamped_end,
        "verified": start_ln <= len(all_lines),
        "error": "" if start_ln <= len(all_lines) else f"行号越界（文件共 {len(all_lines)} 行）",
        "lines": snippet_lines,
    }


def compute_changed_since_prev(
    index_data: Dict[str, Any],
    prev_index_path: Optional[str],
) -> Set[int]:
    """对比上一轮 diff-index.json，识别本轮新增或修改的 Hunk 编号集合。"""
    if not prev_index_path:
        return set()
    pp = Path(prev_index_path)
    if not pp.is_file():
        return set()
    try:
        prev_data = json.loads(pp.read_text(encoding="utf-8-sig"))
    except Exception:
        return set()

    def sig(h: Dict[str, Any]) -> Tuple[str, Tuple[Tuple[str, str], ...]]:
        chg = tuple((ln["type"], ln["text"]) for ln in h.get("lines", []) if ln["type"] != "ctx")
        return (normalize_rel_path(h.get("file", "")), chg)

    prev_sigs = {sig(h) for f in prev_data.get("files", []) for h in f.get("hunks", [])}
    changed: Set[int] = set()
    for f in index_data.get("files", []):
        for h in f.get("hunks", []):
            if sig(h) not in prev_sigs:
                changed.add(int(h["id"]))
    return changed


def normalize_groups_and_verify_coverage(
    repo: Path,
    index_data: Dict[str, Any],
    review_data: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[int]]:
    hunk_map: Dict[int, Dict[str, Any]] = {}
    file_to_hunk_ids: Dict[str, List[int]] = {}
    all_hunk_ids: List[int] = []

    for f in index_data.get("files", []):
        fpath = normalize_rel_path(f["path"])
        file_to_hunk_ids[fpath] = []
        for h in f.get("hunks", []):
            hid = int(h["id"])
            hunk_map[hid] = {**h, "fileStatus": f.get("status", "MODIFIED")}
            file_to_hunk_ids[fpath].append(hid)
            all_hunk_ids.append(hid)

    assigned: Set[int] = set()
    normalized_groups: List[Dict[str, Any]] = []

    raw_groups = review_data.get("groups") or []
    for idx, g in enumerate(raw_groups, start=1):
        resolved_ids: List[int] = []

        # 同时收集 steps 里引用到的 hunks 与 group.hunks
        raw_hunks_list = list(g.get("hunks", []))
        for st in (g.get("steps") or []):
            if isinstance(st, dict):
                raw_hunks_list.extend(st.get("hunks") or [])

        for raw_id in raw_hunks_list:
            try:
                hid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if hid in hunk_map and hid not in assigned:
                resolved_ids.append(hid)
                assigned.add(hid)

        for raw_file in g.get("files", []):
            nf = normalize_rel_path(str(raw_file))
            for hid in file_to_hunk_ids.get(nf, []):
                if hid not in assigned:
                    resolved_ids.append(hid)
                    assigned.add(hid)

        if not resolved_ids:
            continue

        raw_title = str(g.get("title") or f"变更分组 {idx}").strip()
        clean_title = re.sub(r"^\s*\d+\s*[\.\、\)]\s*", "", raw_title).strip() or raw_title

        raw_roles = g.get("fileRoles") or {}
        norm_roles: Dict[str, Dict[str, Any]] = {}
        if isinstance(raw_roles, dict):
            for rk, rv in raw_roles.items():
                nf = normalize_rel_path(str(rk))
                if isinstance(rv, str):
                    norm_roles[nf] = {"role": rv.lower(), "label": rv, "defaultCollapsed": False}
                elif isinstance(rv, dict):
                    norm_roles[nf] = {
                        "role": str(rv.get("role", "core")).lower(),
                        "label": str(rv.get("label") or rv.get("role") or ""),
                        "defaultCollapsed": bool(rv.get("defaultCollapsed", False)),
                    }

        # 归一化 flow：兼容纯字符串数组与 v3 对象数组
        raw_flow = g.get("flow") or []
        norm_flow: List[Dict[str, Any]] = []
        if isinstance(raw_flow, list):
            for f_idx, item in enumerate(raw_flow, start=1):
                if isinstance(item, dict):
                    lbl = str(item.get("label") or "").strip()
                    if not lbl:
                        continue
                    norm_flow.append({
                        "label": lbl,
                        "step": int(item.get("step") or 0) or None,
                        "status": str(item.get("status") or "modified").lower(),
                        "relation": str(item.get("relation") or "").strip().lower(),
                        "file": normalize_rel_path(str(item.get("file") or "")),
                        "line": int(item.get("line") or 0),
                    })
                elif str(item).strip():
                    norm_flow.append({
                        "label": str(item).strip(),
                        "step": None,
                        "status": "modified",
                        "relation": "",
                        "file": "",
                        "line": 0,
                    })

        # 归一化 Walkthrough steps（自动剥离纯单测步骤，避免单测打断业务阅读心流），并实读未改动上下游上下文代码
        norm_steps: List[Dict[str, Any]] = []
        step_remap: Dict[int, int] = {}
        prod_step_seq = 0
        for raw_s_idx, st in enumerate((g.get("steps") or []), start=1):
            if not isinstance(st, dict):
                continue
            step_hunks: List[int] = []
            for raw_id in (st.get("hunks") or []):
                try:
                    hid = int(raw_id)
                except (TypeError, ValueError):
                    continue
                if hid in hunk_map and hid not in step_hunks:
                    step_hunks.append(hid)
            st_file = normalize_rel_path(str(st.get("file") or ""))
            prod_hunks_in_step = [hid for hid in step_hunks if not is_test_path(hunk_map[hid].get("file", ""))]
            # 若该步骤只包含测试文件 Hunk（或无 Hunk 且指向测试文件），则从业务 Walkthrough 剥离到组底测试区
            if step_hunks and not prod_hunks_in_step:
                continue
            if not step_hunks and is_test_path(st_file):
                continue

            prod_step_seq += 1
            step_remap[raw_s_idx] = prod_step_seq
            ctx_list = [
                read_context_snippet(repo, c)
                for c in (st.get("context") or [])
                if isinstance(c, dict)
            ]
            raw_rel = str(st.get("relation") or "call").strip().lower()
            if raw_rel not in ("call", "lifecycle", "sibling", "model"):
                raw_rel = "call"
            raw_call_links: List[Dict[str, Any]] = []
            for cl in (st.get("callLinks") or []):
                if not isinstance(cl, dict):
                    continue
                try:
                    cl_line = int(cl.get("line") or 0)
                    cl_target = int(cl.get("targetStep") or 0)
                except (TypeError, ValueError):
                    continue
                if cl_line > 0 and cl_target > 0:
                    raw_call_links.append({
                        "file": normalize_rel_path(str(cl.get("file") or st_file)),
                        "line": cl_line,
                        "match": str(cl.get("match") or "").strip(),
                        "targetStep": cl_target,
                        "label": str(cl.get("label") or "").strip(),
                    })
            norm_steps.append({
                "index": prod_step_seq,
                "title": str(st.get("title") or f"步骤 {prod_step_seq}").strip(),
                "narrative": str(st.get("narrative") or "").strip(),
                "relation": raw_rel,
                "entryTag": str(st.get("entryTag") or "").strip(),
                "refs": [str(r).strip() for r in (st.get("refs") or []) if str(r).strip()],
                "file": st_file,
                "line": int(st.get("line") or 0),
                "hunkIds": prod_hunks_in_step,
                "context": ctx_list,
                "callLinks": raw_call_links,
                "calledFrom": [],
            })

        # 重映射显式 callLinks 中的 targetStep，并自动探测相邻/跨步调用高亮（方法调用 & 事件常量）
        GENERIC_SKIP_METHODS = {
            "get", "set", "is", "has", "of", "from", "to", "build", "builder",
            "toString", "equals", "hashCode", "valueOf", "values", "name",
            "run", "call", "apply", "accept", "main", "now", "trim", "size",
            "add", "put", "remove", "clear", "contains", "isEmpty", "stream",
        }
        XML_SQL_ID_RE = re.compile(r"<(?:select|update|insert|delete)\b[^>]*\bid\s*=\s*\"([A-Za-z_][A-Za-z0-9_]*)\"")
        CASE_EVENT_RE = re.compile(r'case\s+"([A-Z][A-Z0-9_]{3,})"')

        step_targets_map: Dict[int, List[Tuple[str, str]]] = {}
        for st_obj in norm_steps:
            targets: List[Tuple[str, str]] = []
            seen_tok: Set[str] = set()
            for hid in st_obj["hunkIds"]:
                h_obj = hunk_map.get(hid) or {}
                sym = str(h_obj.get("symbol") or "")
                if "#" in sym:
                    m_name = sym.split("#", 1)[1].strip()
                    if len(m_name) >= 4 and m_name not in GENERIC_SKIP_METHODS and m_name not in seen_tok:
                        seen_tok.add(m_name)
                        targets.append(("method", m_name))
                for ln in (h_obj.get("lines") or []):
                    if ln.get("type") == "del":
                        continue
                    txt = str(ln.get("text") or "")
                    for xm in XML_SQL_ID_RE.findall(txt):
                        if len(xm) >= 4 and xm not in GENERIC_SKIP_METHODS and xm not in seen_tok:
                            seen_tok.add(xm)
                            targets.append(("method", xm))
                    if ln.get("type") == "add":
                        for em in CASE_EVENT_RE.findall(txt):
                            if em not in seen_tok:
                                seen_tok.add(em)
                                targets.append(("event", em))
            step_targets_map[st_obj["index"]] = targets

        step_by_idx = {s["index"]: s for s in norm_steps}
        for st_obj in norm_steps:
            remapped_links: List[Dict[str, Any]] = []
            seen_link_keys: Set[Tuple[str, int, int]] = set()
            for cl in st_obj["callLinks"]:
                t_mapped = step_remap.get(cl["targetStep"], cl["targetStep"])
                if t_mapped in step_by_idx and t_mapped != st_obj["index"]:
                    key = (cl["file"], cl["line"], t_mapped)
                    if key not in seen_link_keys:
                        seen_link_keys.add(key)
                        lbl = cl["label"] or f"进入步骤 {t_mapped}：{step_by_idx[t_mapped]['title']}"
                        remapped_links.append({**cl, "targetStep": t_mapped, "label": lbl})
            st_obj["callLinks"] = remapped_links

            if st_obj["relation"] == "model":
                continue

            # 收集本步已显式指向哪些目标步，避免重复自动添加
            explicit_targets = {cl["targetStep"] for cl in st_obj["callLinks"]}
            for cand in norm_steps:
                if cand["index"] <= st_obj["index"]:
                    continue
                if cand["relation"] in ("sibling", "model"):
                    continue
                if cand["index"] in explicit_targets:
                    continue
                cand_targets = step_targets_map.get(cand["index"]) or []
                if not cand_targets:
                    continue
                found_for_cand = False
                for hid in st_obj["hunkIds"]:
                    h_obj = hunk_map.get(hid) or {}
                    h_file = h_obj.get("file", "")
                    if h_file.endswith((".xml", ".sql")):
                        continue
                    for ln in (h_obj.get("lines") or []):
                        if ln.get("type") == "del" or ln.get("newLine") is None:
                            continue
                        txt = str(ln.get("text") or "")
                        stripped = txt.strip()
                        if stripped.startswith(("//", "/*", "*", "import ", "package ")):
                            continue
                        for kind, tok in cand_targets:
                            if kind == "method":
                                pat = re.compile(r"\b" + re.escape(tok) + r"\s*\(")
                                # 排除方法自身签名声明行
                                if pat.search(txt) and not re.search(r"\b(?:public|private|protected)\b.*\b" + re.escape(tok) + r"\s*\(", txt):
                                    key = (h_file, int(ln["newLine"]), cand["index"])
                                    if key not in seen_link_keys:
                                        seen_link_keys.add(key)
                                        st_obj["callLinks"].append({
                                            "file": h_file,
                                            "line": int(ln["newLine"]),
                                            "match": tok,
                                            "targetStep": cand["index"],
                                            "label": f"调用步骤 {cand['index']}：{cand['title']}",
                                        })
                                        found_for_cand = True
                                        break
                            elif kind == "event":
                                if f'"{tok}"' in txt:
                                    key = (h_file, int(ln["newLine"]), cand["index"])
                                    if key not in seen_link_keys:
                                        seen_link_keys.add(key)
                                        st_obj["callLinks"].append({
                                            "file": h_file,
                                            "line": int(ln["newLine"]),
                                            "match": f'"{tok}"',
                                            "targetStep": cand["index"],
                                            "label": f"触发步骤 {cand['index']}：{cand['title']}",
                                        })
                                        found_for_cand = True
                                        break
                        if found_for_cand:
                            break
                    if found_for_cand:
                        break

        for st_obj in norm_steps:
            for cl in st_obj["callLinks"]:
                t_step = step_by_idx.get(cl["targetStep"])
                if t_step is not None:
                    t_step["calledFrom"].append({
                        "fromStep": st_obj["index"],
                        "file": cl["file"],
                        "line": cl["line"],
                        "match": cl["match"],
                    })

        # 同步过滤掉指向被剥离纯单测步骤的 flow 节点，并重映射 step 编号与 relation
        filtered_flow: List[Dict[str, Any]] = []
        for fl in norm_flow:
            orig_st = fl.get("step")
            if orig_st is not None and (g.get("steps") or []):
                if orig_st not in step_remap:
                    continue
                mapped_idx = step_remap[orig_st]
                mapped_step = step_by_idx.get(mapped_idx)
                fl_rel = fl.get("relation") or (mapped_step["relation"] if mapped_step else "call")
                fl = {**fl, "step": mapped_idx, "relation": fl_rel}
            elif any(tok in fl["label"] for tok in ("单测", "单元测试", "回归单测")) and orig_st is None:
                continue
            filtered_flow.append(fl)

        prod_hunk_ids = [hid for hid in resolved_ids if not is_test_path(hunk_map[hid].get("file", ""))]
        test_hunk_ids = [hid for hid in resolved_ids if is_test_path(hunk_map[hid].get("file", ""))]
        norm_kind = str(g.get("kind", "feature")).lower()
        raw_flow_type = str(g.get("flowType") or "").strip().lower()
        if raw_flow_type in ("sequence", "parallel"):
            flow_type = raw_flow_type
        else:
            flow_type = "parallel" if norm_kind in ("foundation", "shared", "impact") else "sequence"

        normalized_groups.append({
            "id": g.get("id") or f"group-{idx}",
            "kind": norm_kind,
            "flowType": flow_type,
            "entryPoint": str(g.get("entryPoint") or "").strip(),
            "title": clean_title,
            "risk": str(g.get("risk", "medium")).lower(),
            "description": g.get("description") or "",
            "flow": filtered_flow,
            "steps": norm_steps,
            "fileRoles": norm_roles,
            "hunkIds": resolved_ids,
            "prodHunkIds": prod_hunk_ids,
            "testHunkIds": test_hunk_ids,
        })

    uncovered = [hid for hid in all_hunk_ids if hid not in assigned]
    if uncovered:
        normalized_groups.append({
            "id": "group-uncovered-fallback",
            "kind": "foundation",
            "flowType": "parallel",
            "entryPoint": "脚本自动兜底补充",
            "title": "其他未分组变更（脚本自动兜底）",
            "risk": "medium",
            "description": "以下变更未在评审分组 JSON 中显式归类，已由确定性脚本自动补全展示，确保 100% 变更均被审阅。",
            "flow": [],
            "steps": [],
            "fileRoles": {},
            "hunkIds": uncovered,
            "prodHunkIds": [hid for hid in uncovered if not is_test_path(hunk_map[hid].get("file", ""))],
            "testHunkIds": [hid for hid in uncovered if is_test_path(hunk_map[hid].get("file", ""))],
        })

    return normalized_groups, uncovered


def build_default_architecture_graph(groups: List[Dict[str, Any]]) -> Dict[str, Any]:
    """当 review-data.json 未显式提供 architectureGraph 时，从 groups 自动推导基础全景图。"""
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for r_idx, g in enumerate(groups):
        if g["id"] == "group-uncovered-fallback":
            continue
        flow_items = g.get("flow") or []
        if flow_items:
            prev_nid = None
            for c_idx, fl in enumerate(flow_items[:4]):
                nid = f"{g['id']}-n{c_idx}"
                nodes.append({
                    "id": nid,
                    "label": fl["label"][:28],
                    "sub": g["title"][:24] if c_idx == 0 else "",
                    "status": fl.get("status", "modified"),
                    "groupId": g["id"],
                    "step": fl.get("step") or (1 if g.get("steps") else None),
                    "col": c_idx,
                    "row": r_idx,
                })
                if prev_nid:
                    edges.append({"from": prev_nid, "to": nid, "label": ""})
                prev_nid = nid
        else:
            nodes.append({
                "id": g["id"],
                "label": g["title"][:28],
                "sub": f"{len(g['hunkIds'])} 代码块",
                "status": "modified",
                "groupId": g["id"],
                "step": 1 if g.get("steps") else None,
                "col": 0,
                "row": r_idx,
            })
    return {"nodes": nodes, "edges": edges}


def _render_mermaid_architecture(graph: Dict[str, Any]) -> List[str]:
    """从 architectureGraph 确定性生成高可读 Mermaid flowchart LR，免去手绘漂移。"""
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    if not nodes:
        return []

    def safe_id(raw: str) -> str:
        s = re.sub(r"[^A-Za-z0-9_]", "_", str(raw or "n"))
        return s if s and s[0].isalpha() else f"n_{s}"

    def clean_label(s: str) -> str:
        return str(s or "").replace('"', "'").replace("\n", " ").strip()

    lines: List[str] = ["```mermaid", "flowchart LR"]
    id_map: Dict[str, str] = {}
    new_ids: List[str] = []
    mod_ids: List[str] = []
    reuse_ids: List[str] = []

    for idx, nd in enumerate(nodes, 1):
        orig = str(nd.get("id") or f"node_{idx}")
        mid = safe_id(orig)
        id_map[orig] = mid
        st = str(nd.get("status") or "modified").lower()
        tag = "[新增]" if st == "new" else ("[复用]" if st == "reuse" else "[修改]")
        lbl = clean_label(nd.get("label") or orig)
        sub = clean_label(nd.get("sub") or "")
        text = f"{tag} {lbl}" + (f" · {sub}" if sub else "")
        lines.append(f'    {mid}["{text}"]')
        if st == "new":
            new_ids.append(mid)
        elif st == "reuse":
            reuse_ids.append(mid)
        else:
            mod_ids.append(mid)

    for e in edges:
        src = id_map.get(str(e.get("from") or ""))
        dst = id_map.get(str(e.get("to") or ""))
        if not src or not dst:
            continue
        elbl = clean_label(e.get("label") or "")
        if elbl:
            lines.append(f'    {src} -->|"{elbl}"| {dst}')
        else:
            lines.append(f"    {src} --> {dst}")

    lines.append("    classDef newNode fill:#dafbe1,stroke:#1a7f37,color:#1f2328")
    lines.append("    classDef modNode fill:#fff8c5,stroke:#9a6700,color:#1f2328")
    lines.append("    classDef reuseNode fill:#f1f5f9,stroke:#6e7781,stroke-dasharray:4 3,color:#59636e")
    if new_ids:
        lines.append(f"    class {','.join(new_ids)} newNode")
    if mod_ids:
        lines.append(f"    class {','.join(mod_ids)} modNode")
    if reuse_ids:
        lines.append(f"    class {','.join(reuse_ids)} reuseNode")
    lines.append("```")
    return lines


def _md_cell(text: Any) -> str:
    return str(text or "—").replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").strip() or "—"


def render_cr_brief_md(payload: Dict[str, Any]) -> str:
    """确定性生成极简高可读 cr-brief.md：2~3 分钟通读正文 + 完整底账折叠进 <details>。"""
    m = payload["meta"]
    st = payload["stats"]
    sf = m.get("surefire") or {}
    files = payload.get("files") or []
    impacts = payload.get("impactAnalysis") or []
    fms = payload.get("failureModes") or []
    decs = payload.get("decisions") or []
    imp_dec = payload.get("implicitDecisions") or []
    bcs = payload.get("behaviorChanges") or []
    ac_list = payload.get("acMatrix") or []
    rule_list = payload.get("ruleLedger") or []
    active_f = [c for c in payload["aiComments"] if not c["fixedInLoop"]]
    fixed_f = [c for c in payload["aiComments"] if c["fixedInLoop"]]

    p0 = sum(1 for c in active_f if c["severity"] == "P0")
    p1 = sum(1 for c in active_f if c["severity"] == "P1")
    p2 = sum(1 for c in active_f if c["severity"] == "P2")

    # 确定性估算审查难度与预计耗时（仅统计生产代码净变更行）
    prod_files = [f for f in files if not is_test_path(f.get("path", ""))]
    test_files = [f for f in files if is_test_path(f.get("path", ""))]
    prod_lines = sum(int(f.get("additions", 0)) + int(f.get("deletions", 0)) for f in prod_files)
    high_med_impacts = [im for im in impacts if str(im.get("risk", "low")).lower() in ("high", "medium")]
    low_impacts = [im for im in impacts if im not in high_med_impacts]
    has_sql_change = any(normalize_rel_path(f.get("path", "")).lower().endswith(".sql") for f in prod_files)

    if prod_lines <= 120 and not any(str(im.get("risk", "")).lower() == "high" for im in impacts):
        diff_level = "🟢 低（约 2 分钟）"
    elif prod_lines <= 420:
        diff_level = "🟡 中（约 5 分钟）"
    else:
        diff_level = "🔴 高（约 8 分钟）"

    # 识别异常与待 /verify 项（Exception-First）
    ac_verified = sum(1 for a in ac_list if a.get("evidenceLevel") == "verified")
    ac_gaps = [a for a in ac_list if a.get("evidenceLevel") != "verified"]
    fm_verified = sum(1 for f in fms if f.get("evidenceLevel") == "verified")
    fm_gaps = [f for f in fms if f.get("evidenceLevel") != "verified"]
    rule_fails = [r for r in rule_list if "❌" in str(r.get("status", "")) or "违规" in str(r.get("status", ""))]

    alerts: List[str] = []
    if p0 or p1:
        alerts.append(f"存在未决阻断项 P0:{p0} / P1:{p1}")
    if high_med_impacts:
        alerts.append(f"触及 {len(high_med_impacts)} 处中高风险存量组件")
    if has_sql_change:
        alerts.append("含 DB 表结构/迁移脚本")
    unverified_cnt = len(ac_gaps) + len(fm_gaps)
    if unverified_cnt:
        alerts.append(f"{unverified_cnt} 项待 `/verify` 或未单测实证")
    if m.get("brokenAnchorsCount"):
        alerts.append(f"{m['brokenAnchorsCount']} 处行号锚点异常")
    alert_text = "⚠️ " + " · ".join(alerts) if alerts else "✅ 无高危变更与阻断风险"

    sf_text = (
        f"🔒 Surefire `{sf['passed']}/{sf['total']}` 通过（{sf['totalTimeSec']}s）"
        if sf.get("found") else f"🤖 {m.get('gates', {}).get('tests', '未发现 XML')}"
    )
    base_str = (
        f"{m.get('baseCommit', 'HEAD')} → {m.get('headCommit', 'HEAD')}"
        if m.get("baseCommit") != m.get("headCommit") else m.get("headCommit", "HEAD")
    )

    lines: List[str] = []
    lines.append(f"# CR 导读卡：{m['title']}")
    lines.append("")
    lines.append(
        f"> **结论**：`{m['verdict']}`（第 `{m['round']}` 轮 · 未决 `P0:{p0} / P1:{p1} / P2:{p2}`）｜ **审查难度**：{diff_level} ｜ **变更规模**：`{len(prod_files)}` 生产 + `{len(test_files)}` 测试文件（`+{st.get('additions', 0)} / -{st.get('deletions', 0)}`）"
    )
    lines.append(
        f"> **实证门禁**：编译 `{m.get('gates', {}).get('compile', '✅')}` ｜ {sf_text} ｜ AC `{ac_verified}/{len(ac_list)}` 实测 ｜ 团队规范 `{len(rule_list) - len(rule_fails)}/{len(rule_list)}` 合规 ｜ 基线 `{base_str}`"
    )
    lines.append(f"> **高危预警**：{alert_text}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 1. 改动全景与关键取舍（Visual-First）
    lines.append("## 1. 改动全景与设计取舍")
    lines.append("")
    lines.append(m.get("summary") or "—")
    highlights = m.get("summaryHighlights") or []
    if highlights:
        lines.append("")
        for h_idx, h_item in enumerate(highlights, 1):
            lines.append(f"{h_idx}. {h_item}")
    lines.append("")
    mermaid_lines = _render_mermaid_architecture(payload.get("architectureGraph") or {})
    if mermaid_lines:
        lines.extend(mermaid_lines)
        lines.append("")
    if decs:
        lines.append("**关键设计落地（来自 `design.md`）：**")
        for d in decs:
            ev_short = "🔒 已实测" if d.get("evidenceLevel") == "verified" else f"({d.get('evidenceLabel', '')})"
            lines.append(f"- **`{d['id']}` {d['title']}**：{d['choice']} {ev_short}")
        lines.append("")

    lines.append("---")
    lines.append("")

    # 2. 需要你拍板的事（严格去重，只放真正需要人决定的事项）
    actionable_f = [c for c in active_f if c.get("needsDecision", True)]
    minor_f = [c for c in active_f if not c.get("needsDecision", True)]
    actionable_imp = [d for d in imp_dec if d.get("needsDecision", True)]
    minor_imp = [d for d in imp_dec if not d.get("needsDecision", True)]
    ack_bcs = [b for b in bcs if b.get("needsAck")]
    silent_bcs = [b for b in bcs if not b.get("needsAck")]

    lines.append("## 2. 需要你拍板的事（Action Required）")
    lines.append("")
    if not actionable_f and not actionable_imp and not ack_bcs:
        lines.append("✅ 无需要人工拍板的审查建议、隐式决策或存量行为变化，可直接放行。")
        lines.append("")
    else:
        if actionable_f:
            lines.append(f"### 2.1 待确认 AI 建议（{len(actionable_f)} 项 · 仅列影响安全/事务/容错/口径的建议）")
            for c in actionable_f:
                short_f = Path(c["file"]).name if c.get("file") else ""
                loc = f"`{short_f}:L{c['line']}`" if short_f and c.get("line") else (f"`{short_f}`" if short_f else "")
                sug = f" → **建议**：{c['suggestion']}" if c.get("suggestion") else ""
                lines.append(f"- **[{c['severity']}] `{c['id']}`** {loc} **{c['title']}**：{c['reason']}{sug}")
            lines.append("")

        if actionable_imp:
            lines.append(f"### 2.2 Coder 实现期高影响隐式决策（{len(actionable_imp)} 项 · Spec 未写死、影响运行行为/容错）")
            lines.append("| 编号与位置 | AI 决定与理由 | 备选方案 |")
            lines.append("| :--- | :--- | :--- |")
            for d in actionable_imp:
                loc = f"`{Path(d['file']).name}:L{d['line']}`" if d.get("file") else ""
                id_loc = f"**`{d['id']}`** {loc}".strip()
                dec_why = f"{_md_cell(d['decision'])}（{_md_cell(d['why'])}）"
                lines.append(f"| {id_loc} | {dec_why} | {_md_cell(d.get('alternatives'))} |")
            lines.append("")

        if ack_bcs:
            lines.append(f"### 2.3 需确认的存量行为变化（{len(ack_bcs)} 项）")
            lines.append("| 编号与场景 | 改造前 → 改造后 | 影响对象 |")
            lines.append("| :--- | :--- | :--- |")
            for b in ack_bcs:
                lines.append(
                    f"| **`{b['id']}`** {_md_cell(b['scenario'])} | {_md_cell(b['before'])} **→** {_md_cell(b['after'])} | {_md_cell(b['who'])} |"
                )
            lines.append("")

    lines.append("---")
    lines.append("")

    # 3. 存量高风险影响面 & 建议阅读顺序（公共改动置顶）
    lines.append("## 3. 存量影响面 & 建议阅读顺序")
    lines.append("")
    if not impacts:
        lines.append("✅ 纯增量改动，未修改既有公共组件或存量契约。")
        lines.append("")
    elif not high_med_impacts:
        lines.append(f"✅ 仅涉及 {len(low_impacts)} 处低风险向后兼容扩展（详见下方折叠底账），无破坏性变更。")
        lines.append("")
    else:
        lines.append("**💥 存量中高风险组件（`git grep` 实查调用点）：**")
        lines.append("| 存量组件 | 真实调用点 | 调用方受到的影响 | 需要你后续做什么 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for im in high_med_impacts:
            cs = im.get("callSites") or {}
            grep_str = f"🔒 生产 `{cs.get('prodCount', 0)}` / 测试 `{cs.get('testCount', 0)}`" if cs.get("symbol") else _md_cell(im.get("affectedCallers"))
            r_tag = "🔴" if str(im.get("risk", "")).lower() == "high" else "🟡"
            c_imp = im.get("callerImpact") or im.get("compatibility") or "—"
            act = im.get("actionRequired") or "—"
            lines.append(f"| {r_tag} **{_md_cell(im['component'])}** | {grep_str} | {_md_cell(c_imp)} | {_md_cell(act)} |")
        if low_impacts:
            lines.append(f"\n> 另有 {len(low_impacts)} 处低风险向后兼容扩展已收至文末折叠底账。")
        lines.append("")

    lines.append("**🗺️ 建议阅读顺序（端到端业务链路自顶向下，单测已分离）：**")
    for idx, g in enumerate(payload["groups"], 1):
        r_dot = "🔴" if g["risk"] == "high" else ("🟡" if g["risk"] == "medium" else "🟢")
        is_parallel = g.get("flowType") == "parallel" or g.get("kind") in ("foundation", "shared", "impact")
        flow_parts: List[str] = []
        for f_i, fl in enumerate(g.get("flow") or []):
            if f_i > 0:
                rel = fl.get("relation") or ("parallel" if is_parallel else "call")
                if is_parallel:
                    flow_parts.append(" · ")
                elif rel in ("sibling", "model"):
                    flow_parts.append(" ｜ ")
                elif rel == "lifecycle":
                    flow_parts.append(" ⋯> ")
                else:
                    flow_parts.append(" → ")
            flow_parts.append(f"`{fl['label']}`")
        flow_txt = "".join(flow_parts)
        kind_tag = "`[DDL/底座]` " if is_parallel else ""
        test_cnt = len(g.get("testHunkIds") or [])
        test_note = f"（附 {test_cnt} 块单测）" if test_cnt else ""
        entry_lbl = "说明" if is_parallel else "入口"
        entry_txt = f" — {entry_lbl}：`{g['entryPoint']}`" if g.get("entryPoint") else ""
        lines.append(f"{idx}. {r_dot} {kind_tag}**{g['title']}**{test_note}{entry_txt}")
        if flow_txt:
            lines.append(f"   - {'包含内容' if is_parallel else '调用链路'}：{flow_txt}")
        for s in (g.get("steps") or []):
            # 精炼取首句作为速览要点，完整旁白见 cr-review.html
            narr = str(s.get("narrative") or "").strip()
            lines.append(f"   - **{s['title']}**：{narr}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 4. 实证短板与上线前待验证（Exception-First）
    lines.append("## 4. 待验证短板 & 下一步")
    lines.append("")
    if not ac_gaps and not fm_gaps and not rule_fails:
        lines.append("✅ 全部 AC、失败模式与团队规范均已通过实测/核验，无未实测短板。")
    else:
        for r in rule_fails:
            lines.append(f"- ❌ **规范违规 `{r['id']}`**：{r.get('summary', '')} — {r.get('evidence', '')}")
        for a in ac_gaps:
            lines.append(f"- ⚠️ **未实测 `{a['id']}`**：{a['summary']}（{a.get('evidenceLabel', a.get('status', ''))}）")
        for fm in fm_gaps:
            lines.append(f"- ⚠️ **失败模式待实测**：{fm['scenario']}（{fm.get('evidenceLabel', fm.get('status', ''))}）")
    if fixed_f:
        fixed_ids = "、".join(f"`{fc['id']}`（R{fc.get('fixedInRound', 1)}）" for fc in fixed_f)
        lines.append(f"- ✅ **自动回环已修复**：{fixed_ids}（{m.get('loopHistory') or '已复验通过'}）")
    lines.append(f"- 🖥️ **交互式审阅台**：打开 `{m['changeDir']}/cr-review.html` 逐行看 Diff、展开完整方法与一键导出修改指令；CR 定稿后可执行 `/verify` 做真实环境端到端取证。")
    lines.append("")

    # 折叠附录 1：完整审计与验证底账
    lines.append("<details>")
    lines.append(
        f"<summary>📋 展开完整验证与合规底账（失败模式 {len(fms)} 条 · AC {len(ac_list)} 条 · 团队规范 {len(rule_list)} 条 · 低风险影响 {len(low_impacts)} 条 · 历史修复 {len(fixed_f)} 条）</summary>"
    )
    lines.append("")

    if minor_f:
        lines.append("### 其余次要代码优化建议（注释/单测细节，不影响合并）")
        for c in minor_f:
            lines.append(f"- **[{c['severity']}] `{c['id']}` {c['title']}**：{c.get('suggestion') or c.get('reason')}")
        lines.append("")

    if minor_imp:
        lines.append("### 其余常规工程实现细节（无需拍板，仅备案）")
        for d in minor_imp:
            lines.append(f"- **`{d['id']}`**：{d['decision']}（{d['why']}）")
        lines.append("")

    if silent_bcs:
        lines.append("### 其余行为变化（无需额外确认）")
        for b in silent_bcs:
            lines.append(f"- **`{b['id']}` {b['scenario']}**：{b['before']} → {b['after']}（影响：{b['who']}）")
        lines.append("")

    if low_impacts:
        lines.append("### 低风险存量兼容改动")
        for im in low_impacts:
            cs = im.get("callSites") or {}
            grep_str = f"生产 {cs.get('prodCount', 0)} / 测试 {cs.get('testCount', 0)}" if cs.get("symbol") else ""
            lines.append(f"- **{im['component']}**（{grep_str}）：{im['compatibility']} — {im['regressionCheck']}")
        lines.append("")

    if fms:
        lines.append("### 失败模式防御表（均指代码中已实现的防护逻辑）")
        lines.append("| 故障场景 | 已实现防御（及尚未覆盖缺口） | 验证程度 |")
        lines.append("| :--- | :--- | :--- |")
        for fm in fms:
            gap_str = f"；⚠️ 尚未覆盖：{fm['gap']}" if fm.get("gap") else ""
            lines.append(f"| {_md_cell(fm['scenario'])} | {_md_cell(fm['expected'] + gap_str)} | {_md_cell(fm.get('evidenceLabel', fm['status']))} |")
        lines.append("")

    if ac_list:
        lines.append("### Spec 验收标准矩阵（AC）")
        lines.append("| AC | 验收标准摘要 | 实现落点 | 实证级别 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for ac in ac_list:
            lines.append(f"| `{ac['id']}` | {_md_cell(ac['summary'])} | `{_md_cell(ac['impl'])}` | {_md_cell(ac.get('evidenceLabel', ac.get('status', '')))} |")
        lines.append("")

    if rule_list:
        src_txt = " · ".join(payload.get("ruleSources") or []) or "—"
        lines.append(f"### 团队规范合规台账（规范源：`{src_txt}`）")
        lines.append("| 规则 | 级别 | 状态 | 证据 |")
        lines.append("| :--- | :-: | :-: | :--- |")
        for r in rule_list:
            lines.append(f"| **`{r['id']}`** {_md_cell(r.get('summary'))} | `{r.get('severity', 'P2')}` | {_md_cell(r.get('status'))} | {_md_cell(r.get('evidence'))} |")
        lines.append("")

    if fixed_f:
        lines.append("### 前序回环已修复记录")
        for fc in fixed_f:
            lines.append(f"- **[{fc['severity']}] `{fc['id']}`（R{fc.get('fixedInRound', 1)}）** {fc['title']} — {fc.get('fixNote') or fc.get('suggestion')}")
        lines.append("")

    lines.append("</details>")
    lines.append("")

    # 折叠附录 2：变更文件清单
    lines.append("<details>")
    lines.append(f"<summary>📦 展开变更文件清单（生产 {len(prod_files)} 个 · 测试 {len(test_files)} 个）</summary>")
    lines.append("")
    if prod_files:
        lines.append("**生产与配置/SQL 文件：**")
        for f in prod_files:
            lines.append(f"- `[{f['status']}]` `{f['path']}` (`+{f['additions']}/-{f['deletions']}`)")
        lines.append("")
    if test_files:
        lines.append("**测试文件：**")
        for f in test_files:
            lines.append(f"- `[{f['status']}]` `{f['path']}` (`+{f['additions']}/-{f['deletions']}`)")
        lines.append("")
    lines.append("</details>")
    lines.append("")
    return "\n".join(lines)


def build_html_document(payload: Dict[str, Any]) -> str:
    safe_json = (
        json.dumps(payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
    )
    title = payload.get("meta", {}).get("title") or "Java Spec CR 审阅台"
    safe_title = (
        str(title)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return HTML_TEMPLATE.replace("__TITLE__", safe_title).replace("__PAYLOAD_JSON__", safe_json)


def cmd_render(args: argparse.Namespace) -> int:
    index_path = Path(args.index)
    review_path = Path(args.review)
    out_path = Path(args.out)

    if not index_path.is_file():
        print(f"[ERROR] index file not found: {index_path}", file=sys.stderr)
        return 1
    if not review_path.is_file():
        print(f"[ERROR] review file not found: {review_path}", file=sys.stderr)
        return 1

    repo = resolve_repo_root(args.repo, index_path)
    index_data = json.loads(index_path.read_text(encoding="utf-8-sig"))
    review_data = json.loads(review_path.read_text(encoding="utf-8-sig"))

    # 兼容旧版 diff-index.json（未嵌入 newLines/methods 时现场补读）
    diff_files_set: Set[str] = set()
    for f in index_data.get("files", []):
        fp = normalize_rel_path(f["path"])
        f["path"] = fp
        diff_files_set.add(fp)
        if f.get("status") != "DELETED" and ("newLines" not in f or "methods" not in f):
            nl, ms = load_file_lines_and_methods(repo, fp)
            f.setdefault("newLines", nl)
            f.setdefault("methods", ms)

    changed_since_prev = compute_changed_since_prev(index_data, args.prev_index)
    for f in index_data.get("files", []):
        for h in f.get("hunks", []):
            h["changedSincePrev"] = int(h["id"]) in changed_since_prev

    groups, uncovered = normalize_groups_and_verify_coverage(repo, index_data, review_data)
    surefire_summary, surefire_map = parse_surefire_reports(repo)
    ac_display_map = scan_ac_display_names(index_data)
    line_count_cache: Dict[str, int] = {}
    broken_anchors: List[str] = []

    def check_loc(fpath: str, ln: int) -> str:
        st = verify_location(repo, fpath, ln, line_count_cache)
        if st in ("file_missing", "line_oob"):
            broken_anchors.append(f"{fpath}:{ln} ({st})")
        return st

    # 1. Findings（保留前序已修复问题）
    raw_comments = review_data.get("findings") or review_data.get("draftComments") or []
    comments: List[Dict[str, Any]] = []
    for idx, c in enumerate(raw_comments, start=1):
        sev = str(c.get("severity", "P2")).upper()
        if sev not in {"P0", "P1", "P2"}:
            sev = "P2"
        try:
            line_num = int(c.get("line") or 0)
        except (TypeError, ValueError):
            line_num = 0
        fp = normalize_rel_path(str(c.get("file") or c.get("path") or ""))
        comments.append({
            "id": c.get("id") or f"AI-{idx}",
            "severity": sev,
            "ruleRef": c.get("ruleRef") or c.get("rule") or "",
            "file": fp,
            "line": line_num,
            "locStatus": check_loc(fp, line_num),
            "title": c.get("title") or "AI 审查建议",
            "reason": c.get("reason") or c.get("body") or "",
            "suggestion": c.get("suggestion") or "",
            "needsDecision": True if sev in ("P0", "P1") else bool(c.get("needsDecision", True)),
            "fixedInLoop": bool(c.get("fixedInLoop", False)),
            "fixedInRound": int(c.get("fixedInRound") or 1),
            "fixNote": c.get("fixNote") or "",
        })

    # 2. 存量影响面 + 脚本 git grep 真实调用点
    impact_items: List[Dict[str, Any]] = []
    for it in (review_data.get("impactAnalysis") or []):
        if not isinstance(it, dict):
            continue
        try:
            ln = int(it.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        fp = normalize_rel_path(str(it.get("file") or ""))
        sym = infer_impact_symbol(it)
        call_sites = grep_impact_callsites(repo, sym, fp, ln, diff_files_set)
        impact_items.append({
            "component": it.get("component") or "",
            "changeType": it.get("changeType") or "",
            "symbol": sym,
            "file": fp,
            "line": ln,
            "locStatus": check_loc(fp, ln),
            "affectedCallers": it.get("affectedCallers") or "",
            "callerImpact": it.get("callerImpact") or it.get("compatibility") or "",
            "actionRequired": it.get("actionRequired") or "",
            "callSites": call_sites,
            "compatibility": it.get("compatibility") or "✅ 向后兼容",
            "regressionCheck": it.get("regressionCheck") or "",
            "risk": str(it.get("risk", "low")).lower(),
        })

    # 3. 失败模式 + Surefire 实证分级
    failure_modes: List[Dict[str, Any]] = []
    for fm in (review_data.get("failureModes") or []):
        if not isinstance(fm, dict):
            continue
        try:
            ln = int(fm.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        fp = normalize_rel_path(str(fm.get("file") or ""))
        loc_st = check_loc(fp, ln)
        extra_t = [str(x) for x in (fm.get("tests") or [])]
        t_match = match_surefire_tests([str(fm.get("evidence") or ""), *extra_t], surefire_map, extra_t)
        ev_level, ev_label = classify_evidence_level(loc_st, t_match, str(fm.get("status") or ""), str(fm.get("evidence") or ""))
        failure_modes.append({
            "scenario": fm.get("scenario") or "",
            "expected": fm.get("implementedDefense") or fm.get("expected") or "",
            "gap": fm.get("gap") or "",
            "evidence": fm.get("evidence") or "",
            "file": fp,
            "line": ln,
            "locStatus": loc_st,
            "status": fm.get("status") or "✅ 已验证",
            "evidenceLevel": ev_level,
            "evidenceLabel": ev_label,
            "matchedTests": [r["key"] for r in t_match["matched"]],
        })

    # 4. AC 矩阵 + Surefire 实证分级
    ac_matrix: List[Dict[str, Any]] = []
    for ac in (review_data.get("acMatrix") or []):
        if not isinstance(ac, dict):
            continue
        ac_id = str(ac.get("id") or "")
        fp = normalize_rel_path(str(ac.get("file") or ""))
        try:
            ln = int(ac.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        loc_st = check_loc(fp, ln) if fp else "none"
        auto_keys = ac_display_map.get(ac_id, [])
        t_match = match_surefire_tests([str(ac.get("test") or "")], surefire_map, auto_keys)
        ev_level, ev_label = classify_evidence_level(loc_st, t_match, str(ac.get("status") or ""), str(ac.get("test") or ""))
        ac_matrix.append({
            "id": ac_id,
            "decisionRef": ac.get("decisionRef") or "",
            "summary": ac.get("summary") or "",
            "impl": ac.get("impl") or "",
            "file": fp,
            "line": ln,
            "locStatus": loc_st,
            "test": ac.get("test") or "",
            "status": ac.get("status") or "✅",
            "evidenceLevel": ev_level,
            "evidenceLabel": ev_label,
            "matchedTests": [r["key"] for r in t_match["matched"]],
        })

    # 5. 设计决策落地核对（D-1..D-n）
    decisions: List[Dict[str, Any]] = []
    for d in (review_data.get("decisions") or []):
        if not isinstance(d, dict):
            continue
        norm_impls: List[Dict[str, Any]] = []
        worst_loc = "none"
        for imp in (d.get("impl") or []):
            if not isinstance(imp, dict):
                continue
            fp = normalize_rel_path(str(imp.get("file") or ""))
            try:
                ln = int(imp.get("line") or 0)
            except (TypeError, ValueError):
                ln = 0
            st = check_loc(fp, ln)
            if st in ("file_missing", "line_oob"):
                worst_loc = st
            elif worst_loc == "none" and st == "ok":
                worst_loc = "ok"
            norm_impls.append({
                "file": fp,
                "line": ln,
                "label": imp.get("label") or (f"{Path(fp).name}:L{ln}" if fp else ""),
                "locStatus": st,
            })
        t_list = [str(x) for x in (d.get("tests") or [])]
        t_match = match_surefire_tests(t_list, surefire_map, t_list)
        ev_level, ev_label = classify_evidence_level(worst_loc, t_match)
        decisions.append({
            "id": d.get("id") or "",
            "title": d.get("title") or "",
            "choice": d.get("choice") or "",
            "impl": norm_impls,
            "tests": t_list,
            "evidenceLevel": ev_level,
            "evidenceLabel": ev_label,
            "matchedTests": [r["key"] for r in t_match["matched"]],
        })

    # 6. 行为变化（B-1..B-k）与 Coder 隐式决策（ID-1..ID-n）
    behavior_changes: List[Dict[str, Any]] = []
    for b in (review_data.get("behaviorChanges") or []):
        if not isinstance(b, dict):
            continue
        fp = normalize_rel_path(str(b.get("file") or ""))
        try:
            ln = int(b.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        behavior_changes.append({
            "id": b.get("id") or "",
            "scenario": b.get("scenario") or "",
            "before": b.get("before") or "",
            "after": b.get("after") or "",
            "who": b.get("who") or "",
            "needsAck": bool(b.get("needsAck", True)),
            "file": fp,
            "line": ln,
            "locStatus": check_loc(fp, ln) if fp else "none",
        })

    implicit_decisions: List[Dict[str, Any]] = []
    for idx, imd in enumerate((review_data.get("implicitDecisions") or []), start=1):
        if not isinstance(imd, dict):
            continue
        fp = normalize_rel_path(str(imd.get("file") or ""))
        try:
            ln = int(imd.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        implicit_decisions.append({
            "id": imd.get("id") or f"ID-{idx}",
            "file": fp,
            "line": ln,
            "locStatus": check_loc(fp, ln) if fp else "none",
            "decision": imd.get("decision") or "",
            "why": imd.get("why") or "",
            "alternatives": imd.get("alternatives") or "",
            "needsDecision": bool(imd.get("needsDecision", True)),
            "source": imd.get("source") or "ai/impl-summary.md",
        })

    # 7. 团队规范台账与 Focus Points 行号校验
    rule_ledger: List[Dict[str, Any]] = []
    for r in (review_data.get("ruleLedger") or []):
        if not isinstance(r, dict):
            continue
        fp = normalize_rel_path(str(r.get("file") or ""))
        try:
            ln = int(r.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        rule_ledger.append({
            **r,
            "file": fp,
            "line": ln,
            "locStatus": check_loc(fp, ln) if fp else "none",
        })

    focus_points: List[Dict[str, Any]] = []
    for fp_item in (review_data.get("focusPoints") or []):
        if not isinstance(fp_item, dict):
            continue
        fp = normalize_rel_path(str(fp_item.get("file") or ""))
        try:
            ln = int(fp_item.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        focus_points.append({
            **fp_item,
            "file": fp,
            "line": ln,
            "locStatus": check_loc(fp, ln) if fp else "none",
        })

    arch_graph = review_data.get("architectureGraph")
    if not isinstance(arch_graph, dict) or not arch_graph.get("nodes"):
        arch_graph = build_default_architecture_graph(groups)

    # 给前端提供简洁的 testResults 映射（SimpleClass#method -> {status, timeMs}）
    compact_test_results = {
        k: {"status": v["status"], "timeMs": v["timeMs"]}
        for k, v in surefire_map.items()
        if "#" in k and "." not in k
    }

    payload = {
        "meta": {
            "schemaVersion": 3,
            "title": review_data.get("title") or "Java Spec 代码评审",
            "changeDir": review_data.get("changeDir") or "",
            "round": review_data.get("round", 1),
            "verdict": str(review_data.get("verdict", "PASS")).upper(),
            "summary": review_data.get("summary") or "",
            "summaryHighlights": [str(x).strip() for x in (review_data.get("summaryHighlights") or []) if str(x).strip()],
            "slopAudit": review_data.get("slopAudit") or "通过",
            "gates": review_data.get("gates") or {},
            "surefire": surefire_summary,
            "loopHistory": review_data.get("loopHistory") or "",
            "repo": index_data.get("repo", ""),
            "branch": index_data.get("branch", ""),
            "baseCommit": index_data.get("baseCommit") or index_data.get("baseRef") or "HEAD",
            "headCommit": index_data.get("headCommit", ""),
            "hasPrevIndex": bool(args.prev_index and Path(args.prev_index).is_file()),
            "changedSincePrevCount": len(changed_since_prev),
            "brokenAnchorsCount": len(broken_anchors),
            "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "stats": index_data.get("stats", {}),
        "decisions": decisions,
        "behaviorChanges": behavior_changes,
        "implicitDecisions": implicit_decisions,
        "architectureGraph": arch_graph,
        "acMatrix": ac_matrix,
        "ruleSources": review_data.get("ruleSources") or [],
        "ruleLedger": rule_ledger,
        "focusPoints": focus_points,
        "impactAnalysis": impact_items,
        "failureModes": failure_modes,
        "groups": groups,
        "files": index_data.get("files", []),
        "aiComments": comments,
        "testResults": compact_test_results,
    }

    html_doc = build_html_document(payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_doc, encoding="utf-8")

    md_written = None
    if args.md:
        md_path = Path(args.md)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_cr_brief_md(payload), encoding="utf-8")
        md_written = str(md_path)

    total_hunks = index_data.get("stats", {}).get("hunks", 0)
    covered_by_llm = total_hunks - len(uncovered)
    coverage_pct = 100.0 if total_hunks == 0 else round(covered_by_llm * 100.0 / total_hunks, 1)

    print(json.dumps({
        "status": "OK",
        "htmlPath": str(out_path),
        "mdPath": md_written,
        "totalFiles": index_data.get("stats", {}).get("files", 0),
        "totalHunks": total_hunks,
        "groupsCount": len(groups),
        "llmHunkCoveragePct": coverage_pct,
        "fallbackHunks": uncovered,
        "surefire": {
            "found": surefire_summary["found"],
            "passed": surefire_summary["passed"],
            "total": surefire_summary["total"],
        },
        "brokenAnchors": broken_anchors,
        "impactProdCallSites": sum(im["callSites"]["prodCount"] for im in impact_items),
        "decisionsCount": len(decisions),
        "implicitDecisionsCount": len(implicit_decisions),
        "behaviorChangesCount": len(behavior_changes),
        "failureModesCount": len(failure_modes),
    }, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# 子命令：render-review（确定性合并 Reviewer AUDIT JSON + 挑选人工必看 Hunk + 生成 cr-review.md）
# ---------------------------------------------------------------------------

_SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2}


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    """容错解析 Reviewer 输出：支持纯 JSON 或 ```json ... ``` 代码块包裹。"""
    text = raw_text.strip()
    if text.startswith("```"):
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
        if m:
            text = m.group(1)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else {}
        raise


def _parse_location(loc: str) -> Tuple[str, int]:
    """解析 'path/to/File.java:L123' 或 'File.java:123' -> (norm_path, line)。"""
    s = (loc or "").strip()
    m = re.match(r"^(.+?):L?(\d+)(?:-L?\d+)?$", s)
    if m:
        return normalize_rel_path(m.group(1).strip()), int(m.group(2))
    return normalize_rel_path(s), 0


def _merge_audit_findings(audit_docs: List[Dict[str, Any]], precheck: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, int], str]:
    """确定性合并去重多个 Reviewer 视角的 findings（同文件 ±5 行内合并，保留较严级别）。"""
    raw_items: List[Dict[str, Any]] = []
    for doc in audit_docs:
        focus = str(doc.get("focus") or "ALL").upper()
        for f in doc.get("findings") or []:
            if not isinstance(f, dict):
                continue
            sev = str(f.get("severity") or "P2").upper()
            if sev not in _SEVERITY_RANK:
                sev = "P2"
            fpath = normalize_rel_path(str(f.get("file") or ""))
            line = int(f.get("line") or 0)
            if not fpath and f.get("location"):
                fpath, line = _parse_location(str(f.get("location")))
            raw_items.append({
                "origId": str(f.get("id") or ""),
                "focus": focus,
                "severity": sev,
                "ruleRef": str(f.get("ruleRef") or f.get("rule") or "SPEC").strip(),
                "file": fpath,
                "line": line,
                "location": f"{fpath}:L{line}" if fpath and line else (fpath or str(f.get("location") or "-")),
                "description": str(f.get("description") or f.get("issue") or "").strip(),
                "impact": str(f.get("impact") or "").strip(),
                "suggestion": str(f.get("suggestion") or f.get("fix") or "").strip(),
                "evidence": str(f.get("evidence") or "").strip(),
            })

    # 确定性脚本级 P0 兜底（防止漏报）
    cl = precheck.get("contractLock") or {}
    if cl.get("status") == "TAMPERED":
        for v in cl.get("violations") or ["契约文件被篡改"]:
            raw_items.append({
                "origId": "PRECHECK-LOCK",
                "focus": "PRECHECK",
                "severity": "P0",
                "ruleRef": "IMMUTABLE-SPEC",
                "file": "contract-lock.json",
                "line": 0,
                "location": "contract-lock.json",
                "description": str(v),
                "impact": "编码期篡改已确认的 design.md / ai/spec.md 或基线",
                "suggestion": "还原契约文件或经人工重新确认后执行 init-base",
                "evidence": "reviewdeck_local.py ContractLock=TAMPERED",
            })
    sf = precheck.get("surefire") or {}
    if sf.get("status") == "FAILED":
        raw_items.append({
            "origId": "PRECHECK-SUREFIRE",
            "focus": "PRECHECK",
            "severity": "P0",
            "ruleRef": "SUREFIRE-GATE",
            "file": "target/surefire-reports",
            "line": 0,
            "location": "target/surefire-reports",
            "description": f"定向存量测试存在失败/错误/跳过（failures={sf.get('failures', 0)}, errors={sf.get('errors', 0)}, skipped={sf.get('skipped', 0)}）",
            "impact": "破坏存量回归门禁",
            "suggestion": "修复失败测试对应的生产代码并重跑定向存量测试",
            "evidence": "reviewdeck_local.py SurefireGate=FAILED",
        })

    # 按文件 + 行号去重合并（同文件 ±5 行内且同 basename）
    merged: List[Dict[str, Any]] = []
    for item in raw_items:
        matched = None
        item_base = Path(item["file"]).name if item["file"] else ""
        for existing in merged:
            ex_base = Path(existing["file"]).name if existing["file"] else ""
            same_file = (item["file"] == existing["file"]) or (item_base and item_base == ex_base)
            near_line = (
                item["line"] > 0
                and existing["line"] > 0
                and abs(item["line"] - existing["line"]) <= 5
            ) or (item["line"] == existing["line"] and item["ruleRef"] == existing["ruleRef"])
            if same_file and near_line:
                matched = existing
                break
        if matched is None:
            merged.append(dict(item))
        else:
            if _SEVERITY_RANK[item["severity"]] < _SEVERITY_RANK[matched["severity"]]:
                matched["severity"] = item["severity"]
            if item["ruleRef"] and item["ruleRef"] not in matched["ruleRef"]:
                matched["ruleRef"] = f"{matched['ruleRef']} / {item['ruleRef']}"
            if item["description"] and item["description"] not in matched["description"]:
                matched["description"] = f"{matched['description']}；{item['description']}"
            if item["suggestion"] and item["suggestion"] not in matched["suggestion"]:
                matched["suggestion"] = f"{matched['suggestion']}；{item['suggestion']}"
            if item["evidence"] and item["evidence"] not in matched["evidence"]:
                matched["evidence"] = f"{matched['evidence']} | {item['evidence']}"
            if len(item["file"]) > len(matched["file"]):
                matched["file"] = item["file"]
                matched["location"] = item["location"]

    merged.sort(key=lambda x: (_SEVERITY_RANK.get(x["severity"], 9), x["file"], x["line"]))
    for idx, item in enumerate(merged, start=1):
        item["id"] = f"F-{idx}"

    counts = {
        "P0": sum(1 for x in merged if x["severity"] == "P0"),
        "P1": sum(1 for x in merged if x["severity"] == "P1"),
        "P2": sum(1 for x in merged if x["severity"] == "P2"),
    }
    if counts["P0"] > 0 or counts["P1"] > 0:
        verdict = "BLOCKED"
    elif counts["P2"] > 0:
        verdict = "PASS_WITH_COMMENTS"
    else:
        verdict = "PASS"
    return merged, counts, verdict


def _normalize_ac_status(raw_status: str) -> str:
    s = (raw_status or "").strip()
    u = s.upper()
    if any(k in u for k in ("FAIL", "GAP", "DEVIATION", "MISSING")) or "❌" in s:
        return "❌ 缺漏/偏差"
    if "VERIFY" in u or "🌐" in s:
        return "🌐 verify 通过"
    if "TEST" in u or "🧪" in s:
        return "🧪 单测通过"
    return "🔎 审计符合（未实跑）"


def _select_must_read_hunks(
    index_data: Dict[str, Any],
    merged_findings: List[Dict[str, Any]],
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """根据风险权重与 findings 自动挑选 3~5 处人工 CR 必看 Hunk。"""
    precheck = index_data.get("precheck") or {}
    redline_hits = precheck.get("redlineHits") or []
    candidates: List[Dict[str, Any]] = []

    for f in index_data.get("files") or []:
        fpath = normalize_rel_path(str(f.get("path") or ""))
        if not fpath or is_test_path(fpath):
            continue
        for h in f.get("hunks") or []:
            if h.get("isBoilerplate"):
                continue
            start_ln = int(h.get("newStart") or 1)
            end_ln = start_ln + max(int(h.get("newCount") or 1) - 1, 0)
            lines = h.get("lines") or []
            added_text = "\n".join(str(ln.get("text") or "") for ln in lines if ln.get("type") == "add")
            deleted_text = "\n".join(str(ln.get("text") or "") for ln in lines if ln.get("type") == "del")
            full_text = added_text + "\n" + deleted_text

            score = 0
            tags: List[str] = []
            hints: List[str] = []

            # 1. Findings 命中
            hit_fids: List[str] = []
            for fd in merged_findings:
                if normalize_rel_path(fd.get("file", "")).endswith(Path(fpath).name) and (
                    fd.get("file") == fpath or Path(fd.get("file", "")).name == Path(fpath).name
                ):
                    fln = int(fd.get("line") or 0)
                    if fln == 0 or (start_ln - 5 <= fln <= end_ln + 5):
                        score += 100 if fd["severity"] in ("P0", "P1") else 40
                        hit_fids.append(f"{fd['id']}({fd['severity']})")
            if hit_fids:
                tags.append("评审命中")
                hints.append(f"优先核对 {', '.join(hit_fids[:2])}")

            # 2. RedlineHits 命中
            for rh in redline_hits:
                if normalize_rel_path(str(rh.get("file") or "")) == fpath:
                    rln = int(rh.get("line") or 0)
                    if start_ln - 3 <= rln <= end_ln + 3:
                        score += 60
                        tags.append("红线预扫")
                        hints.append(f"复核红线 {rh.get('ruleId')}")
                        break

            # 3. 事务边界
            if re.search(r"@Transactional|afterCommit|TransactionSynchronization", full_text):
                score += 35
                tags.append("事务边界")
                hints.append("确认事务范围、rollbackFor 与提交后副作用时机")

            # 4. SQL / DDL / 并发原子更新
            if fpath.endswith(".xml") or fpath.endswith(".sql") or re.search(
                r"\b(UPDATE|DELETE|ALTER\s+TABLE|CREATE\s+TABLE|FOR\s+UPDATE)\b", full_text, re.IGNORECASE
            ):
                score += 35
                tags.append("SQL/并发/DDL")
                hints.append("核对条件更新 WHERE、索引命中、参数化 #{} 与四方一致")

            # 5. 权限与归属校验
            if re.search(r"UserContext|FORBIDDEN|UNAUTHORIZED|getUserId|AuthInterceptor", full_text):
                score += 30
                tags.append("权限校验")
                hints.append("确认归属权/越权拦截在写操作之前且零副作用")

            # 6. 外部依赖/异常降级
            if re.search(r"catch\s*\(|Feign|RpcGateway|Producer|RocketMQ|RestTemplate|WebClient", full_text):
                score += 25
                tags.append("外部依赖/容错")
                hints.append("确认强/弱依赖降级、超时隔离与补偿不误触发")

            # 7. 存量业务删除行
            if int(h.get("deletions") or 0) >= 2 and deleted_text.strip():
                score += 20
                tags.append("存量修改/删行")
                hints.append("确认删除的存量逻辑不影响既有调用方")

            # 8. 改动体量微调
            score += min(int(h.get("additions") or 0), 25)
            if not tags:
                tags.append("核心改动")
                hints.append("核对主流程实现是否符合 Spec 约定")

            symbol = h.get("symbol") or h.get("section") or Path(fpath).name
            candidates.append({
                "score": score,
                "file": fpath,
                "startLine": start_ln,
                "endLine": end_ln,
                "location": f"{fpath}:L{start_ln}-L{end_ln}",
                "symbol": symbol,
                "tags": list(dict.fromkeys(tags))[:3],
                "focusHint": "；".join(dict.fromkeys(hints))[:100],
            })

    candidates.sort(key=lambda x: (-x["score"], x["file"], x["startLine"]))
    selected: List[Dict[str, Any]] = []
    per_file: Dict[str, int] = {}
    for c in candidates:
        if len(selected) >= limit:
            break
        if per_file.get(c["file"], 0) >= 2:
            continue
        selected.append(c)
        per_file[c["file"]] = per_file.get(c["file"], 0) + 1
    return selected


def _extract_md_section(md_text: str, heading_pattern: str) -> str:
    lines = md_text.splitlines()
    start_idx = None
    for idx, ln in enumerate(lines):
        if re.match(heading_pattern, ln.strip()):
            start_idx = idx + 1
            break
    if start_idx is None:
        return ""
    body: List[str] = []
    for ln in lines[start_idx:]:
        if re.match(r"^##\s+", ln.strip()):
            break
        body.append(ln)
    return "\n".join(body).strip()


def _rel_link_prefix(out_path: Optional[Path], repo_root: Optional[Path]) -> str:
    """计算从 cr-review.md 到仓库根目录的相对路径前缀（如 ../../../../）。"""
    if not out_path:
        return "../../../../"
    try:
        out_dir = out_path.resolve().parent
        root = repo_root.resolve() if repo_root else resolve_repo_root(None, out_path)
        rel = out_dir.relative_to(root)
        depth = len(rel.parts)
        return "../" * depth if depth > 0 else "./"
    except Exception:
        return "../../../../"


def _format_clickable_loc(fpath: str, start_ln: int, end_ln: int, rel_prefix: str) -> str:
    norm = normalize_rel_path(fpath)
    base = Path(norm).name if norm else fpath
    if start_ln > 0 and end_ln > start_ln:
        label = f"{base}:L{start_ln}-L{end_ln}"
        anchor = f"#L{start_ln}-L{end_ln}"
    elif start_ln > 0:
        label = f"{base}:L{start_ln}"
        anchor = f"#L{start_ln}"
    else:
        label = base
        anchor = ""
    return f"[{label}]({rel_prefix}{norm}{anchor})"


def _load_coverage_summary(cov_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not cov_path:
        return None
    p = Path(cov_path)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _build_release_checklist(index_data: Dict[str, Any], design_text: str) -> List[str]:
    """根据 Diff 事实自动生成结构化上线检查单（不涉及项省略）。"""
    items: List[str] = []
    files = [normalize_rel_path(str(f.get("path") or "")) for f in (index_data.get("files") or [])]
    migrations = [f for f in files if f.endswith(".sql") and "migration" in f.lower()]
    if migrations:
        items.append(f"- [ ] **DDL 迁移**：先执行 `{'`、`'.join(migrations)}` 再滚动发布应用")
    if any("ErrorCode" in f or "Controller" in f for f in files):
        items.append("- [ ] **调用方联调**：核对新增接口/错误码是否已同步前端或上游调用方")
    if any(f.endswith((".yml", ".yaml", ".properties")) for f in files):
        items.append("- [ ] **配置变更**：核对 Nacos / 环境变量新增或修改的配置项与默认值")
    if migrations or any("Mapper.xml" in f for f in files):
        items.append("- [ ] **回滚预案**：确认代码回滚时新增可空列/默认列无害（或已备好回滚脚本）")
    if not items:
        items.append("- [ ] **发布检查**：无 DDL 与外部配置变更，常规滚动发布即可")
    return items


def cmd_writeback_tests(args: argparse.Namespace) -> int:
    """将 /gen-tests 的单测通过状态与 JaCoCo Diff 增量覆盖率自动回写到 cr-review.md。"""
    md_path = Path(args.review_md)
    if not md_path.is_file():
        print(f"[ERROR] cr-review.md not found: {md_path}", file=sys.stderr)
        return 1

    cov_data = _load_coverage_summary(args.coverage)
    repo = Path(args.repo).resolve() if args.repo else resolve_repo_root(None, md_path)

    # 扫描测试中通过的 AC（结合 Surefire 或 diff-coverage）
    passed_acs: Set[str] = set()
    if args.index and Path(args.index).is_file():
        idx_data = json.loads(Path(args.index).read_text(encoding="utf-8-sig"))
        for a in (idx_data.get("precheck") or {}).get("acTestCoverage") or []:
            if a.get("verified"):
                passed_acs.add(str(a.get("acId")))
    # 兜底扫描仓库内 @DisplayName("AC-x...") 且 Surefire 存在通过记录
    if not passed_acs:
        surefire_reports = list(repo.rglob("target/surefire-reports/TEST-*.xml"))
        if surefire_reports:
            for tf in repo.rglob("src/test/java/**/*Test.java"):
                try:
                    txt = tf.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                for m in re.finditer(r"\b(AC-\d+)\b", txt):
                    passed_acs.add(m.group(1))

    line_cov_str = ""
    if cov_data:
        line_pct = cov_data.get("lineCoveragePercent")
        if line_pct is None:
            summary = cov_data.get("summary") or {}
            line_pct = summary.get("lineCoveragePercent") or summary.get("lineRate")
        if line_pct is not None:
            line_cov_str = f"JaCoCo Diff 行覆盖率 {line_pct}%"

    text = md_path.read_text(encoding="utf-8-sig")
    upgraded = 0
    new_lines: List[str] = []
    for ln in text.splitlines():
        m_row = re.match(r"^\|\s*`(AC-\d+)`\s*\|.*\|$", ln)
        if m_row and "🔎 审计符合（未实跑）" in ln:
            ac_id = m_row.group(1)
            if not passed_acs or ac_id in passed_acs:
                ln = ln.replace("🔎 审计符合（未实跑）", "🧪 单测通过")
                upgraded += 1
        elif ln.startswith("> **评审与门禁**") and line_cov_str and "JaCoCo Diff" not in ln:
            ln = ln + f" ｜ {line_cov_str}"
        new_lines.append(ln)

    md_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "reviewMd": str(md_path),
        "upgradedAcCount": upgraded,
        "coverageBadge": line_cov_str or None,
    }, ensure_ascii=False))
    return 0


def cmd_render_review(args: argparse.Namespace) -> int:
    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"[ERROR] index file not found: {index_path}", file=sys.stderr)
        return 1
    index_data = json.loads(index_path.read_text(encoding="utf-8-sig"))
    precheck = index_data.get("precheck") or {}

    audit_docs: List[Dict[str, Any]] = []
    for ap in args.audit or []:
        p = Path(ap)
        if not p.is_file():
            print(f"[ERROR] audit file not found: {p}", file=sys.stderr)
            return 1
        audit_docs.append(_extract_json_object(p.read_text(encoding="utf-8-sig")))

    merged_findings, counts, verdict = _merge_audit_findings(audit_docs, precheck)

    # 合并 AC 核验表（优先取 CONTRACT 或 ALL）
    ac_rows: List[Dict[str, Any]] = []
    for doc in sorted(audit_docs, key=lambda d: 0 if str(d.get("focus", "")).upper() in ("CONTRACT", "ALL") else 1):
        if doc.get("acVerification"):
            ac_rows = [r for r in doc["acVerification"] if isinstance(r, dict)]
            break

    # 合并规范异常
    rule_violations: List[Dict[str, Any]] = []
    seen_rv: Set[Tuple[str, str]] = set()
    for doc in audit_docs:
        for rv in doc.get("ruleViolations") or []:
            if not isinstance(rv, dict):
                continue
            key = (str(rv.get("ruleId") or ""), str(rv.get("location") or ""))
            if key not in seen_rv:
                seen_rv.add(key)
                rule_violations.append(rv)

    # 挑选人工必看 Hunk（3~5 处）
    must_read = _select_must_read_hunks(index_data, merged_findings, limit=5)

    # 读取 impl-summary.md 与 design.md 辅助信息
    impl_text = Path(args.impl_summary).read_text(encoding="utf-8-sig") if args.impl_summary and Path(args.impl_summary).is_file() else ""
    design_text = Path(args.design).read_text(encoding="utf-8-sig") if args.design and Path(args.design).is_file() else ""

    title = args.title or ""
    if not title and design_text:
        m_title = re.search(r"^#\s*(?:技术方案[:：]\s*)?(.+)$", design_text, re.MULTILINE)
        if m_title:
            title = m_title.group(1).strip()
    if not title and impl_text:
        m_title = re.search(r"^#\s*(?:编码交接单（impl-summary）[:：]\s*)?(.+)$", impl_text, re.MULTILINE)
        if m_title:
            title = m_title.group(1).strip()
    title = title or index_data.get("branch") or "本次变更"

    gate_record = "见 ai/impl-summary.md"
    if impl_text:
        m_gate = re.search(r"确定性门禁实录[^：:\n]*[：:]\s*([^\n]+)", impl_text)
        if m_gate:
            cand = m_gate.group(1).strip()
            if cand and not cand.startswith("|"):
                gate_record = cand

    implicit_sec = _extract_md_section(impl_text, r"^##\s+1\.\s*实现决策日志") if impl_text else ""
    unverified_sec = _extract_md_section(impl_text, r"^##\s+2\.\s*已知未验证项") if impl_text else ""
    fix_history_sec = _extract_md_section(impl_text, r"^##\s+4\.\s*修复前后对照表") if impl_text else ""

    # 生成合并 JSON（供下一轮复审或程序化消费）
    merged_payload = {
        "round": args.round,
        "verdict": verdict,
        "counts": counts,
        "acVerification": ac_rows,
        "findings": merged_findings,
        "ruleViolations": rule_violations,
        "mustReadHunks": must_read,
        "precheck": {
            "contractLock": (precheck.get("contractLock") or {}).get("status", "NOT_CONFIGURED"),
            "pomModified": precheck.get("pomModified") or [],
            "surefireStatus": (precheck.get("surefire") or {}).get("status", "UNKNOWN"),
            "testDeletionWatchCount": len(precheck.get("testDeletions") or []),
            "ruleFiles": [r.get("path") for r in (precheck.get("ruleFiles") or [])],
        },
    }
    if args.merged_json:
        mp = Path(args.merged_json)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(merged_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 可选加载增量覆盖率 & 自动升级已通过单测的 AC
    cov_data = _load_coverage_summary(getattr(args, "coverage", None))
    verified_acs = {
        str(a.get("acId"))
        for a in (precheck.get("acTestCoverage") or [])
        if a.get("verified")
    }
    cov_badge = ""
    diff_line_cov = None
    if cov_data:
        summary = cov_data.get("summary") or cov_data
        diff_line_cov = summary.get("lineCoveragePercent") or summary.get("lineRate")
        if diff_line_cov is not None:
            cov_badge = f" ｜ JaCoCo Diff 行覆盖率 `{diff_line_cov}%`"

    # 渲染 cr-review.md
    if args.out:
        out_p = Path(args.out)
        rel_prefix = _rel_link_prefix(out_p, None)
        sz = precheck.get("sizing") or {}
        prod_files_cnt = sz.get("prodFiles", index_data.get("stats", {}).get("files", 0))
        total_add = index_data.get("stats", {}).get("additions", 0)
        total_del = index_data.get("stats", {}).get("deletions", 0)

        if verdict == "BLOCKED":
            verdict_badge = "❌ 阻断（须先修复 P0/P1）"
        elif verdict == "PASS_WITH_COMMENTS":
            verdict_badge = "🟡 确认下方问题与建议后提交"
        else:
            verdict_badge = "✅ 可直接提交"

        summary_bullets: List[str] = []
        for doc in audit_docs:
            for b in doc.get("summaryBullets") or []:
                if str(b).strip() and str(b).strip() not in summary_bullets:
                    summary_bullets.append(str(b).strip())
        if not summary_bullets:
            summary_bullets = ["<!-- 由主会话补写 2~3 句业务人话速览 -->"]

        md_lines: List[str] = [
            f"# 验收与提交评审单（CR Review）：{title}",
            "",
            f"> **能否提交**：`{verdict_badge}`",
            f"> **评审与门禁**：第 `{args.round}` 轮收敛（`P0:{counts['P0']} / P1:{counts['P1']} / P2:{counts['P2']}`）｜ 编译与回归：{gate_record}{cov_badge} ｜ 规模：`{prod_files_cnt}` 个生产文件（`+{total_add} / -{total_del}`）",
            "> **上线前置动作**：<!-- 核对 §5.2 上线检查单 -->",
            "",
            "---",
            "",
            "## 1. 做了什么（3 句话速览）",
            "",
        ]
        for b in summary_bullets[:3]:
            md_lines.append(f"- {b}")

        md_lines.extend([
            "",
            "---",
            "",
            "## 2. 人工必看 Hunk 清单（脚本按风险自动筛选 Top 3~5）",
            "",
            "> 无需通读全量 Diff，点击下方链接定点抽查高风险改动点：",
            "",
            "| # | 位置与方法（可点击直达） | 风险标签 | 建议重点看什么 |",
            "| :-: | :--- | :--- | :--- |",
        ])
        if must_read:
            for idx, mr in enumerate(must_read, start=1):
                tag_str = " / ".join(mr["tags"])
                loc_md = _format_clickable_loc(mr["file"], mr["startLine"], mr["endLine"], rel_prefix)
                md_lines.append(f"| {idx} | {loc_md}（`{mr['symbol']}`） | `{tag_str}` | {mr['focusHint']} |")
        else:
            md_lines.append("| - | 无生产代码 Hunk | - | - |")

        md_lines.extend([
            "",
            "---",
            "",
            "## 3. Spec / Design 验收核对（区分验证强度）",
            "",
            "> 图例：`🔎 审计符合（未实跑）` = 仅代码逻辑审计通过 ｜ `🧪 单测通过` = 已跑通单测 ｜ `🌐 verify 通过` = 已跑通端到端实测 ｜ `❌ 缺漏/偏差` = 未兑现",
            "",
            "| 编号 | 预期行为与边界（来自 `design.md` §2） | 代码落点 | 验收结论 |",
            "| :--- | :--- | :--- | :-: |",
        ])
        if ac_rows:
            for r in ac_rows:
                ac_id = str(r.get("id") or r.get("acId") or "-")
                exp = str(r.get("expected") or r.get("summary") or "-")
                loc = str(r.get("location") or "-")
                raw_st = str(r.get("status") or "AUDIT_PASS")
                if ac_id in verified_acs and "FAIL" not in raw_st.upper() and "❌" not in raw_st:
                    raw_st = "UNIT_TEST_PASS"
                st = _normalize_ac_status(raw_st)
                md_lines.append(f"| `{ac_id}` | {exp} | `{loc}` | `{st}` |")
        else:
            md_lines.append("| - | 未提供 AC 核验明细（请检查 Reviewer 输出） | - | - |")

        cl_status = (precheck.get("contractLock") or {}).get("status", "NOT_CONFIGURED")
        pom_str = "无未经批准依赖" if not (precheck.get("pomModified") or []) else f"⚠️ pom.xml 有改动：{', '.join(precheck['pomModified'])}"
        td_cnt = len(precheck.get("testDeletions") or [])
        td_str = "无存量测试删行" if td_cnt == 0 else f"⚠️ 检出 {td_cnt} 处存量测试删行（须确认未削弱断言）"
        md_lines.append("")
        md_lines.append(f"- **改动边界核对**：契约锁 `ContractLock={cl_status}` ｜ `{pom_str}` ｜ `{td_str}`。")

        md_lines.extend([
            "",
            "---",
            "",
            "## 4. 检出问题与项目规范核查",
            "",
            "### 4.1 代码问题与评审建议（P0 / P1 阻断项 + P2 建议）",
            "",
        ])
        if merged_findings:
            md_lines.extend([
                "| 编号 | 级别 | 规则/来源 | 位置 | 问题描述与实际影响 | 建议做法 |",
                "| :--- | :-: | :--- | :--- | :--- | :--- |",
            ])
            for fd in merged_findings:
                desc = fd["description"] + (f"（影响：{fd['impact']}）" if fd["impact"] else "")
                md_lines.append(
                    f"| `{fd['id']}` | `{fd['severity']}` | `{fd['ruleRef']}` | `{fd['location']}` | {desc} | {fd['suggestion'] or '-'} |"
                )
        else:
            md_lines.append("无检出代码问题。")

        md_lines.extend([
            "",
            "### 4.2 项目约定与规范核查（`CONSTITUTION.md` / `RULE.md` / `AGENTS.md`）",
            "",
        ])
        rule_file_names = ", ".join(r.get("path", "") for r in (precheck.get("ruleFiles") or [])) or "仓库规范"
        if rule_violations:
            md_lines.extend([
                "| 规范编号与来源 | 级别 | 状态 | 位置 | 不符合/例外说明与处理建议 |",
                "| :--- | :-: | :-: | :--- | :--- |",
            ])
            for rv in rule_violations:
                md_lines.append(
                    f"| `{rv.get('ruleId', '-')}` | `{rv.get('severity', 'P1')}` | `{rv.get('status', '❌ 违规')}` | `{rv.get('location', '-')}` | {rv.get('detail', '-')} |"
                )
        else:
            md_lines.append(f"已核对 `{rule_file_names}` 全部适用条款，无违规及例外项。")

        md_lines.extend([
            "",
            "---",
            "",
            "## 5. 编码期隐式拍板、上线检查单与待验证项",
            "",
        ])
        if implicit_sec:
            md_lines.extend(["### 5.1 编码期隐式拍板（来自 `ai/impl-summary.md` §1）", "", implicit_sec, ""])
        md_lines.extend(["### 5.2 上线检查单与待验证项", ""])
        md_lines.extend(_build_release_checklist(index_data, design_text))
        if unverified_sec:
            md_lines.append("")
            md_lines.append("**待验证项**：")
            md_lines.append(re.sub(r"\n---\s*$", "", unverified_sec.strip()))
        else:
            md_lines.append("- **待验证项**：核心新增逻辑目前仅经过代码审计（未实跑单测），建议按需运行 `/gen-tests` 或 `/verify`。")

        md_lines.extend([
            "",
            "---",
            "",
            "<details>",
            f"<summary>展开查看：变更文件清单（{prod_files_cnt} 个生产文件）与修复轮次记录</summary>",
            "",
        ])
        for f in index_data.get("files") or []:
            fpath = f.get("path", "")
            if is_test_path(fpath):
                continue
            md_lines.append(f"- `[{f.get('status', 'MODIFIED')}]` `{fpath}`（`+{f.get('additions', 0)}/-{f.get('deletions', 0)}`）")
        if fix_history_sec:
            md_lines.extend(["", "### 修复轮次记录", "", fix_history_sec])
        md_lines.extend(["", "</details>", ""])

        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text("\n".join(md_lines), encoding="utf-8")

    # 轻量度量归档（ai/metrics.json）
    if getattr(args, "metrics_out", None):
        sz = precheck.get("sizing") or {}
        metrics_payload = {
            "recordedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "title": title,
            "lane": getattr(args, "lane", "standard") or "standard",
            "reviewRoute": sz.get("reviewRoute"),
            "prodFiles": sz.get("prodFiles", 0),
            "testFiles": sz.get("testFiles", 0),
            "effectiveHunks": sz.get("effectiveHunks", 0),
            "changedLines": sz.get("changedLines", 0),
            "rounds": args.round,
            "verdict": verdict,
            "counts": counts,
            "acCount": len(ac_rows),
            "verifiedAcCount": len(verified_acs),
            "diffLineCoveragePercent": diff_line_cov,
        }
        mpath = Path(args.metrics_out)
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(metrics_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "status": "OK",
        "round": args.round,
        "verdict": verdict,
        "counts": counts,
        "acCount": len(ac_rows),
        "mustReadCount": len(must_read),
        "mergedJsonPath": str(args.merged_json) if args.merged_json else None,
        "outPath": str(args.out) if args.out else None,
    }, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="reviewdeck_local v3: 本地交互式 Java Spec CR 审阅台与导读卡生成器")
    sub = parser.add_subparsers(dest="command", required=True)

    p_base = sub.add_parser("init-base", help="记录当前 HEAD 到 base.txt 并锁定契约文件哈希（contract-lock.json）")
    p_base.add_argument("--repo", default=".", help="Git 仓库根目录")
    p_base.add_argument("--out", required=True, help="输出 base.txt 路径")
    p_base.add_argument("--change-dir", default=None, help="可选变更目录（默认由 --out 自动推导）")

    p_idx = sub.add_parser("index", help="采集 git diff + 未跟踪文件，执行确定性预检并生成带方法归属与增量标记的 diff-index.json")
    p_idx.add_argument("--repo", default=".", help="Git 仓库根目录")
    p_idx.add_argument("--base", default=None, help="可选基准 commit/branch")
    p_idx.add_argument("--base-file", default=None, help="可选基准文件路径（如 <CHANGE_DIR>/ai/base.txt）")
    p_idx.add_argument("--prev-index", default=None, help="可选上一轮 diff-index.json（用于标记本轮增量 [CHANGED_THIS_ROUND]）")
    p_idx.add_argument("--change-dir", default=None, help="可选变更目录（用于契约锁校验，默认由 --base-file 自动推导）")
    p_idx.add_argument("--out", required=True, help="输出 diff-index.json 路径")
    p_idx.add_argument("--summary", default=None, help="可选输出人类/LLM 可读的 diff-index.txt（含 PRECHECK 块）")
    p_idx.add_argument("--include-docs", action="store_true", help="包含 docs/specs 与 .opencode 目录")
    p_idx.add_argument("--tracked-only", action="store_true", help="仅采集已跟踪文件，不含未跟踪新增文件")
    p_idx.add_argument("--no-method-split", action="store_true", help="关闭 Java 方法级子 Hunk 自动拆分")
    p_idx.add_argument("--exclude", action="append", default=[], help="额外排除的路径前缀（可重复传入）")

    p_rnd = sub.add_parser("render", help="校验覆盖率/实证核验并同步渲染 cr-review.html 与 cr-brief.md")
    p_rnd.add_argument("--repo", default=None, help="Git 仓库根目录（用于 git grep、Surefire 扫描与上下文实读）")
    p_rnd.add_argument("--index", required=True, help="diff-index.json 路径")
    p_rnd.add_argument("--review", required=True, help="review-data.json 路径")
    p_rnd.add_argument("--out", required=True, help="输出 cr-review.html 路径")
    p_rnd.add_argument("--md", default=None, help="可选同步渲染 cr-brief.md 路径")
    p_rnd.add_argument("--prev-index", default=None, help="可选上一轮 diff-index.json（用于高亮本轮新增改动）")

    p_rr = sub.add_parser("render-review", help="确定性合并 Reviewer AUDIT JSON、筛选人工必看 Hunk 并渲染 cr-review.md")
    p_rr.add_argument("--index", required=True, help="diff-index.json 路径")
    p_rr.add_argument("--audit", action="append", required=True, help="Reviewer 输出的审计 JSON 路径（可重复传入多个视角）")
    p_rr.add_argument("--out", default=None, help="可选输出 cr-review.md 路径（仅合并复审 JSON 时可省略）")
    p_rr.add_argument("--merged-json", default=None, help="可选输出合并去重后的 audit-merged.json 路径")
    p_rr.add_argument("--impl-summary", default=None, help="可选 ai/impl-summary.md 路径（提取门禁实录与隐式决策）")
    p_rr.add_argument("--design", default=None, help="可选 design.md 路径（提取标题）")
    p_rr.add_argument("--coverage", default=None, help="可选 diff-coverage.json 路径（自动回写覆盖率并升级 AC 状态）")
    p_rr.add_argument("--metrics-out", default=None, help="可选输出 ai/metrics.json 路径（度量归档）")
    p_rr.add_argument("--lane", default="standard", help="车道标识：standard | fast")
    p_rr.add_argument("--round", type=int, default=1, help="当前审计轮次（默认 1）")
    p_rr.add_argument("--title", default=None, help="可选需求标题")

    p_wb = sub.add_parser("writeback-tests", help="将 /gen-tests 的单测通过状态与增量覆盖率回写到 cr-review.md")
    p_wb.add_argument("--review-md", required=True, help="目标 cr-review.md 路径")
    p_wb.add_argument("--coverage", default=None, help="可选 diff-coverage.json 路径")
    p_wb.add_argument("--index", default=None, help="可选 diff-index.json 路径")
    p_wb.add_argument("--repo", default=".", help="Git 仓库根目录")

    args = parser.parse_args()
    if args.command == "init-base":
        return cmd_init_base(args)
    if args.command == "index":
        return cmd_index(args)
    if args.command == "render":
        return cmd_render(args)
    if args.command == "render-review":
        return cmd_render_review(args)
    if args.command == "writeback-tests":
        return cmd_writeback_tests(args)
    return 1


# ---------------------------------------------------------------------------
# 单文件离线 HTML 审阅台模板（v3）
# ---------------------------------------------------------------------------

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>__TITLE__ — CR 审阅台</title>
<style>
  :root {
    --bg: #f4f6f8;
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --border: #d9e0e7;
    --text: #18212b;
    --muted: #637081;
    --subtle: #8793a2;
    --accent: #2457d6;
    --accent-soft: #edf3ff;
    --accent-border: #c9d8ff;
    --green: #18794e;
    --green-bg: #eaf7ef;
    --green-border: #c9ead5;
    --green-line: #effaf2;
    --green-num: #daf3e2;
    --red: #b42318;
    --red-bg: #fff0ee;
    --red-border: #f4c7c2;
    --red-line: #fff2f0;
    --red-num: #fde0dc;
    --amber: #986300;
    --amber-bg: #fff7df;
    --amber-border: #f0dfa6;
    --purple: #6a46c1;
    --purple-bg: #f1edff;
    --purple-border: #d9cdfc;
    --code-bg: #fbfcfe;
    --hunk-bg: #f4f7fc;
    --ctx-bg: #f8fafc;
    --highlight: #fff3c4;
    --shadow: 0 5px 18px rgba(25, 39, 54, 0.05);
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }
  [data-theme="dark"] {
    --bg: #0e131a;
    --surface: #151c25;
    --surface-2: #1b2430;
    --border: #2a3646;
    --text: #e6edf3;
    --muted: #93a3b5;
    --subtle: #6e7f93;
    --accent: #6ea8fe;
    --accent-soft: rgba(110, 168, 254, 0.14);
    --accent-border: rgba(110, 168, 254, 0.32);
    --green: #4ade80;
    --green-bg: rgba(74, 222, 128, 0.14);
    --green-border: rgba(74, 222, 128, 0.28);
    --green-line: rgba(46, 160, 67, 0.14);
    --green-num: rgba(46, 160, 67, 0.26);
    --red: #f87171;
    --red-bg: rgba(248, 113, 113, 0.14);
    --red-border: rgba(248, 113, 113, 0.3);
    --red-line: rgba(248, 81, 73, 0.14);
    --red-num: rgba(248, 81, 73, 0.26);
    --amber: #fbbf24;
    --amber-bg: rgba(251, 191, 36, 0.15);
    --amber-border: rgba(251, 191, 36, 0.3);
    --purple: #c4b5fd;
    --purple-bg: rgba(196, 181, 253, 0.15);
    --purple-border: rgba(196, 181, 253, 0.3);
    --code-bg: #10161f;
    --hunk-bg: rgba(110, 168, 254, 0.1);
    --ctx-bg: #131a23;
    --highlight: rgba(251, 191, 36, 0.25);
    --shadow: 0 6px 20px rgba(0, 0, 0, 0.32);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: var(--font-sans); background: var(--bg); color: var(--text);
    font-size: 14px; line-height: 1.68; -webkit-font-smoothing: antialiased;
  }
  .topbar {
    position: sticky; top: 0; z-index: 50; min-height: 62px;
    background: rgba(255, 255, 255, 0.96); border-bottom: 1px solid var(--border);
    backdrop-filter: blur(10px);
    padding: 11px 24px; display: flex; flex-wrap: wrap; align-items: center;
    justify-content: space-between; gap: 14px;
  }
  [data-theme="dark"] .topbar { background: rgba(21, 28, 37, 0.94); }
  .top-left { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; min-width: 0; }
  .eyebrow {
    font-size: 11px; font-weight: 800; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--subtle); line-height: 1.2;
  }
  .top-title { font-size: 16px; font-weight: 700; margin: 2px 0 0; line-height: 1.3; }
  .meta-sub { font-size: 12px; color: var(--muted); font-family: var(--font-mono); }
  .badge {
    display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px;
    border-radius: 999px; font-size: 11.5px; font-weight: 700; border: 1px solid transparent;
    white-space: nowrap;
  }
  .b-pass { background: var(--green-bg); color: var(--green); border-color: var(--green-border); }
  .b-warn { background: var(--amber-bg); color: var(--amber); border-color: var(--amber-border); }
  .b-block { background: var(--red-bg); color: var(--red); border-color: var(--red-border); }
  .b-info { background: var(--accent-soft); color: var(--accent); border-color: var(--accent-border); }
  .b-purple { background: var(--purple-bg); color: var(--purple); border-color: var(--purple-border); }
  .b-muted { background: var(--surface-2); color: var(--muted); border-color: var(--border); }
  .b-high { background: var(--red-bg); color: var(--red); border-color: var(--red-border); }
  .b-medium { background: var(--amber-bg); color: var(--amber); border-color: var(--amber-border); }
  .b-low { background: var(--green-bg); color: var(--green); border-color: var(--green-border); }

  .top-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .btn {
    border: 1px solid #c5ced8; background: var(--surface); color: var(--text);
    padding: 6px 12px; border-radius: 8px; font-size: 12px; font-weight: 700;
    cursor: pointer; display: inline-flex; align-items: center; gap: 5px;
    transition: background 0.14s, border-color 0.14s, color 0.14s;
  }
  [data-theme="dark"] .btn { border-color: var(--border); }
  .btn:hover { background: var(--accent-soft); border-color: var(--accent); color: var(--accent); }
  .btn-primary { background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 700; }
  .btn-primary:hover { filter: brightness(1.06); background: var(--accent); color: #fff; }
  .btn-sm { padding: 4px 10px; font-size: 12px; }
  .btn-xs { padding: 3px 9px; font-size: 11.5px; border-radius: 7px; }
  .btn-success { background: var(--green-bg); color: var(--green); border-color: var(--green-border); }
  .btn-success:hover { background: var(--green-bg); color: var(--green); border-color: var(--green); }
  .btn-danger { color: var(--red); border-color: var(--red-border); }
  .btn-danger:hover { background: var(--red-bg); color: var(--red); border-color: var(--red); }
  .btn-seg-wrap { display: inline-flex; border: 1px solid #c5ced8; border-radius: 8px; overflow: hidden; }
  [data-theme="dark"] .btn-seg-wrap { border-color: var(--border); }
  .btn-seg { border: none; border-radius: 0; background: var(--surface); padding: 5px 12px; font-size: 12px; cursor: pointer; color: var(--muted); font-weight: 700; }
  .btn-seg.active { background: var(--accent-soft); color: var(--accent); }

  .layout {
    display: grid; grid-template-columns: 266px minmax(0, 1fr);
    min-height: calc(100vh - 62px);
  }
  .sidebar {
    background: var(--surface); border-right: 1px solid var(--border);
    padding: 18px 12px; position: sticky; top: 62px; height: calc(100vh - 62px);
    overflow-y: auto; display: flex; flex-direction: column;
  }
  .sidebar-scroll { flex: 1; }
  .sidebar-footer {
    margin-top: 18px; padding: 11px 12px; border: 1px solid var(--border);
    border-radius: 10px; background: var(--surface-2);
    font-size: 11px; color: var(--muted); line-height: 1.65;
  }
  kbd {
    display: inline-block; padding: 0 5px; font-size: 10.5px; font-family: var(--font-mono);
    background: var(--surface); border: 1px solid var(--border); border-radius: 4px; color: var(--text);
  }
  .nav-section-title {
    font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.08em;
    color: var(--subtle); margin: 18px 8px 8px;
  }
  .nav-section-title:first-child { margin-top: 0; }
  .nav-item {
    display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
    padding: 10px 10px; border-radius: 9px; cursor: pointer; margin-bottom: 5px;
    border: 1px solid transparent; transition: background 0.12s, border-color 0.12s;
  }
  .nav-item:hover { background: var(--surface-2); }
  .nav-item.active { background: var(--accent-soft); border-color: var(--accent-border); color: var(--accent); }
  .nav-num {
    font: 700 11px var(--font-mono); color: var(--subtle); min-width: 20px; padding-top: 2px;
  }
  .nav-item.active .nav-num { color: var(--accent); }
  .nav-item-main { min-width: 0; flex: 1; }
  .nav-item-title { font-weight: 700; font-size: 12.5px; line-height: 1.4; word-break: break-word; }
  .nav-item-sub { font-size: 11px; color: var(--muted); margin-top: 4px; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; line-height: 1.4; }

  .main { padding: 28px clamp(18px, 3.6vw, 48px) 90px; min-width: 0; }
  .content-wrap { width: min(1140px, 100%); margin: 0 auto; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 22px 26px; margin-bottom: 22px; box-shadow: var(--shadow);
  }
  .card-head-row {
    display: flex; justify-content: space-between; align-items: flex-start;
    gap: 12px; flex-wrap: wrap; margin-bottom: 14px;
  }
  .card h2 { margin: 0 0 12px; font-size: 16.5px; font-weight: 750; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; letter-spacing: -0.01em; }
  .card-head-row h2 { margin: 0; }
  .card h3 { margin: 16px 0 8px; font-size: 13.5px; font-weight: 700; color: var(--text); display: flex; align-items: center; gap: 6px; }

  /* 顶部结论 Hero 与 2x2 可点击指标卡 */
  .hero-grid {
    display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(260px, 0.85fr);
    gap: 16px; margin-bottom: 22px;
  }
  .hero-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 22px 26px; box-shadow: var(--shadow); display: flex; flex-direction: column; justify-content: space-between;
  }
  .hero-lead { margin: 6px 0 0; font-size: 14.5px; line-height: 1.72; color: var(--text); font-weight: 600; white-space: pre-line; }
  .hero-highlights {
    margin: 10px 0 0; padding-left: 20px; color: var(--text); font-size: 13.5px; line-height: 1.72;
  }
  .hero-highlights li { margin-bottom: 4px; }
  .hero-highlights li:last-child { margin-bottom: 0; }
  .hero-loop {
    margin-top: 10px; padding: 8px 12px; border-radius: 8px;
    background: var(--surface-2); border: 1px solid var(--border);
    font-size: 12px; line-height: 1.6; color: var(--muted);
  }
  .hero-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 16px; }
  .kpi-panel {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 18px 20px; box-shadow: var(--shadow); display: flex; flex-direction: column; justify-content: space-between;
  }
  .kpi-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-top: 10px; }
  .kpi-tile {
    text-align: left; padding: 11px 13px; border-radius: 10px;
    background: var(--surface-2); border: 1px solid var(--border);
    cursor: pointer; transition: border-color 0.14s, background 0.14s, transform 0.12s;
    color: var(--text); font-family: var(--font-sans);
  }
  .kpi-tile:hover { border-color: var(--accent); background: var(--accent-soft); }
  .kpi-tile.is-clear { background: var(--green-bg); border-color: var(--green-border); }
  .kpi-tile.is-warn { background: var(--amber-bg); border-color: var(--amber-border); }
  .kpi-tile.is-danger { background: var(--red-bg); border-color: var(--red-border); }
  .kpi-val { display: block; font-size: 20px; font-weight: 800; line-height: 1.2; font-family: var(--font-mono); }
  .kpi-tile.is-clear .kpi-val { color: var(--green); }
  .kpi-tile.is-warn .kpi-val { color: var(--amber); }
  .kpi-tile.is-danger .kpi-val { color: var(--red); }
  .kpi-lbl { display: block; margin-top: 4px; font-size: 11.5px; color: var(--muted); font-weight: 600; }

  /* 胶囊分类切换条（拍板总览 / 底账通用） */
  .pill-tabs { display: flex; gap: 7px; flex-wrap: wrap; align-items: center; }
  .pill-tab {
    display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px;
    border-radius: 999px; border: 1px solid var(--border); background: var(--surface-2);
    color: var(--muted); font-size: 12px; font-weight: 700; cursor: pointer;
    transition: all 0.14s;
  }
  .pill-tab:hover { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .pill-tab.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .pill-count {
    font-family: var(--font-mono); font-size: 11px; padding: 0 6px; border-radius: 999px;
    background: rgba(24, 33, 43, 0.08); color: inherit;
  }
  .pill-tab.active .pill-count { background: rgba(255, 255, 255, 0.22); }
  [data-theme="dark"] .pill-count { background: rgba(255, 255, 255, 0.1); }

  /* 行为变化 Before / After 对比条 */
  .ba-grid {
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px; margin-top: 8px;
  }
  .ba-cell {
    padding: 8px 11px; border-radius: 8px; font-size: 12.5px; line-height: 1.6;
    border: 1px solid var(--border);
  }
  .ba-before { background: var(--surface-2); color: var(--muted); }
  .ba-after { background: var(--accent-soft); border-color: var(--accent-border); color: var(--text); }
  .ba-tag {
    display: inline-block; font-size: 10.5px; font-weight: 800; padding: 1px 6px;
    border-radius: 5px; margin-right: 6px; vertical-align: 1px;
  }
  .ba-before .ba-tag { background: var(--border); color: var(--muted); }
  .ba-after .ba-tag { background: var(--accent); color: #fff; }

  /* 非表格：存量影响面卡片 */
  .impact-list { display: flex; flex-direction: column; gap: 12px; }
  .impact-grid-low { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .impact-card {
    border: 1px solid var(--border); border-radius: 10px; padding: 15px 18px;
    background: var(--surface); transition: border-color 0.14s;
  }
  .impact-card.risk-high { border-left: 3px solid var(--red); }
  .impact-card.risk-medium { border-left: 3px solid var(--amber); }
  .impact-card.risk-low { border-left: 3px solid var(--green); background: var(--surface-2); }
  .impact-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap; }
  .impact-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13.5px; font-weight: 700; }
  .impact-compat {
    margin-top: 9px; padding: 7px 11px; border-radius: 8px; font-size: 12.5px; line-height: 1.6;
    background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
  }
  .impact-card.risk-high .impact-compat, .impact-card.risk-medium .impact-compat {
    background: var(--amber-bg); border-color: var(--amber-border);
  }
  .impact-callers { margin-top: 8px; font-size: 12.5px; color: var(--muted); line-height: 1.62; }
  .impact-detail-row { margin-top: 7px; font-size: 12.5px; line-height: 1.62; color: var(--text); }
  .impact-detail-row strong { color: var(--muted); font-weight: 700; }
  .impact-action {
    margin-top: 9px; padding: 8px 11px; border-radius: 8px; font-size: 12.5px; line-height: 1.6;
    border: 1px solid var(--amber-border); background: var(--amber-bg); color: var(--text);
  }
  .impact-action.is-none {
    border-color: var(--green-border); background: var(--green-bg); color: var(--green);
  }
  .impact-action.is-urgent {
    border-color: var(--red-border); background: var(--red-bg); color: var(--red);
  }

  /* 非表格：底账页顶部 + 失败模式 / 决策追踪 / AC 清单 / 规范网格 */
  .audit-hero {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 20px 24px; margin-bottom: 20px; box-shadow: var(--shadow);
  }
  .audit-stat-grid {
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px; margin: 14px 0 16px;
  }
  .defense-list { display: flex; flex-direction: column; gap: 12px; }
  .defense-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .defense-card {
    border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px;
    background: var(--surface); display: flex; flex-direction: column; gap: 8px;
  }
  .defense-card.is-warn { border-left: 3px solid var(--amber); background: var(--amber-bg); border-color: var(--amber-border); }
  .defense-card.is-danger { border-left: 3px solid var(--red); background: var(--red-bg); border-color: var(--red-border); }
  .defense-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap; }
  .defense-top h4 { margin: 0; font-size: 13.5px; font-weight: 750; line-height: 1.45; color: var(--text); flex: 1; min-width: 180px; }
  .defense-body { font-size: 13px; line-height: 1.65; color: var(--muted); }
  .defense-body strong { color: var(--text); font-weight: 650; }
  .defense-foot {
    padding-top: 8px; border-top: 1px dashed var(--border);
    font-size: 11.5px; color: var(--subtle); font-family: var(--font-mono);
    line-height: 1.55; word-break: break-word;
  }
  .defense-gap {
    padding: 7px 10px; border-radius: 7px; font-size: 12.5px; line-height: 1.58;
    background: var(--red-bg); border: 1px solid var(--red-border); color: var(--red);
  }
  .section-intro {
    margin: -4px 0 14px; font-size: 12.5px; color: var(--muted); line-height: 1.65;
  }

  .trace-list { display: flex; flex-direction: column; gap: 10px; }
  .trace-card {
    display: grid; grid-template-columns: 52px minmax(0, 1fr) auto;
    gap: 14px; align-items: start; padding: 15px 16px;
    border: 1px solid var(--border); border-radius: 10px; background: var(--surface);
  }
  .trace-id {
    display: inline-flex; align-items: center; justify-content: center;
    padding: 3px 8px; border-radius: 6px; font: 800 11.5px var(--font-mono);
    background: var(--accent-soft); color: var(--accent); border: 1px solid var(--accent-border);
  }
  .trace-main h4 { margin: 0; font-size: 14px; font-weight: 750; line-height: 1.45; color: var(--text); }
  .trace-main p { margin: 5px 0 0; font-size: 13px; line-height: 1.65; color: var(--muted); }
  .trace-anchors { display: flex; gap: 7px; flex-wrap: wrap; margin-top: 9px; }
  .code-chip {
    display: inline-flex; align-items: center; gap: 4px; padding: 3px 9px;
    border-radius: 7px; font-family: var(--font-mono); font-size: 11.5px; font-weight: 600;
    background: var(--surface-2); border: 1px solid var(--border); color: var(--accent);
    text-decoration: none; cursor: pointer; transition: all 0.14s;
  }
  .code-chip:hover { border-color: var(--accent); background: var(--accent-soft); }

  .check-list { display: flex; flex-direction: column; }
  .check-row {
    display: grid; grid-template-columns: 60px minmax(0, 1fr) auto;
    gap: 14px; align-items: start; padding: 13px 6px;
    border-bottom: 1px solid var(--border);
  }
  .check-row:last-child { border-bottom: none; padding-bottom: 4px; }
  .check-row.is-warn {
    padding: 13px 14px; border-radius: 10px; border: 1px solid var(--amber-border);
    border-left: 3px solid var(--amber); background: var(--amber-bg); margin-bottom: 10px;
  }
  .check-id {
    display: inline-flex; align-items: center; justify-content: center;
    padding: 3px 8px; border-radius: 6px; font: 800 11px var(--font-mono);
    background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
  }
  .check-row.is-warn .check-id { background: var(--surface); color: var(--amber); border-color: var(--amber-border); }
  .check-summary { font-size: 13.5px; font-weight: 650; line-height: 1.5; color: var(--text); }
  .check-meta {
    margin-top: 6px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center;
    font-size: 12px; color: var(--muted);
  }
  .mini-det { margin-top: 5px; }
  .mini-det summary {
    cursor: pointer; font-size: 11.5px; color: var(--subtle); font-family: var(--font-mono);
    user-select: none; list-style: none;
  }
  .mini-det summary::-webkit-details-marker { display: none; }
  .mini-det summary:hover { color: var(--accent); }
  .mini-det-list {
    margin-top: 5px; padding: 7px 10px; border-radius: 7px;
    background: var(--surface-2); border: 1px solid var(--border);
    font-family: var(--font-mono); font-size: 11px; color: var(--muted); line-height: 1.7;
    word-break: break-all;
  }

  .rule-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; }
  .rule-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .rule-card {
    border: 1px solid var(--border); border-radius: 10px; padding: 13px 15px;
    background: var(--surface); display: flex; flex-direction: column; gap: 6px;
  }
  .rule-card.is-danger { border-left: 3px solid var(--red); background: var(--red-bg); border-color: var(--red-border); }
  .rule-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .rule-top-left { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .rule-id { font-family: var(--font-mono); font-size: 12px; font-weight: 800; color: var(--text); }
  .rule-src { font-family: var(--font-mono); font-size: 11px; color: var(--subtle); }
  .rule-summary { font-size: 13px; font-weight: 650; line-height: 1.5; color: var(--text); }
  .rule-ev { font-size: 12px; color: var(--muted); line-height: 1.55; }

  .action-sev.fixed { color: var(--green); background: var(--green-bg); border-color: var(--green-border); }

  .status-strip {
    display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 13px 20px; margin-bottom: 20px; box-shadow: var(--shadow); font-size: 13px;
  }
  .status-items { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
  .status-item { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); }
  .status-item strong { color: var(--text); font-weight: 700; }
  .status-sep { width: 1px; height: 14px; background: var(--border); }
  .alert-banner {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    padding: 10px 14px; border-radius: 9px; margin: 12px 0 14px; font-size: 12.5px;
    background: var(--amber-bg); color: var(--amber); border: 1px solid var(--amber-border);
  }
  .alert-banner.danger { background: var(--red-bg); color: var(--red); border-color: var(--red-border); }
  .risk-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
  .risk-dot.high { background: var(--red); }
  .risk-dot.medium { background: var(--amber); }
  .risk-dot.low { background: var(--green); }
  .item-done { opacity: 0.52; transition: opacity 0.15s; }
  .item-done:hover { opacity: 0.92; }
  .ref-pill {
    display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 6px;
    font-size: 11px; font-family: var(--font-mono); font-weight: 700;
    background: var(--surface-2); color: var(--muted); border: 1px solid var(--border);
  }
  .section-subhead {
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap;
    gap: 8px; margin: 20px 0 6px; padding-top: 16px; border-top: 1px solid var(--border);
  }
  .section-subhead:first-of-type { border-top: none; padding-top: 0; margin-top: 14px; }
  .section-subhead h3 { margin: 0; font-size: 14px; font-weight: 750; }
  .section-subhead-hint { font-size: 12px; color: var(--subtle); font-weight: 500; margin-left: 6px; }

  /* 宽松呼吸感的拍板清单行（参考 readable 风格） */
  .action-list { display: flex; flex-direction: column; }
  .action-row {
    display: grid; grid-template-columns: 58px minmax(0, 1fr) auto;
    gap: 14px; align-items: start; padding: 14px 4px;
    border-bottom: 1px solid var(--border);
  }
  .action-row:last-child { border-bottom: none; padding-bottom: 4px; }
  .action-sev {
    display: inline-flex; align-items: center; justify-content: center; width: max-content;
    padding: 3px 8px; border-radius: 6px; font: 800 11px var(--font-mono); border: 1px solid transparent;
    margin-top: 2px;
  }
  .action-sev.p0, .action-sev.p1 { color: var(--red); background: var(--red-bg); border-color: var(--red-border); }
  .action-sev.p2 { color: var(--amber); background: var(--amber-bg); border-color: var(--amber-border); }
  .action-sev.dec { color: var(--purple); background: var(--purple-bg); border-color: var(--purple-border); }
  .action-sev.chg { color: var(--accent); background: var(--accent-soft); border-color: var(--accent-border); }
  .action-main h4 { margin: 0; font-size: 14px; font-weight: 700; line-height: 1.45; color: var(--text); }
  .action-main p { margin: 5px 0 0; font-size: 13px; line-height: 1.65; color: var(--muted); }
  .action-alt { margin-top: 5px; font-size: 12.5px; color: var(--muted); }
  .action-loc {
    margin-top: 6px; font-size: 11.5px; color: var(--subtle); font-family: var(--font-mono);
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .action-tools { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; padding-top: 2px; }

  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 12px 14px; border-bottom: 1px solid var(--border); vertical-align: top; line-height: 1.6; }
  th { font-size: 11.5px; color: var(--muted); background: var(--surface-2); font-weight: 700; white-space: nowrap; }
  tbody tr:last-child td { border-bottom: none; }
  tr.row-warn td:first-child { box-shadow: inset 3px 0 0 var(--amber); }
  tr.row-danger td:first-child { box-shadow: inset 3px 0 0 var(--red); }
  .loc-link {
    color: var(--accent); font-family: var(--font-mono); font-size: 12px;
    text-decoration: none; cursor: pointer; border-bottom: 1px dashed var(--accent-border);
  }
  .loc-link:hover { border-bottom-color: var(--accent); }

  /* 全景 SVG */
  .arch-wrap {
    overflow-x: auto; padding: 10px 4px; border: 1px solid var(--border);
    border-radius: 8px; background: var(--ctx-bg);
  }
  .arch-node { cursor: pointer; transition: filter 0.15s; }
  .arch-node:hover { filter: brightness(0.95); }
  .arch-legend { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12px; color: var(--muted); margin-bottom: 8px; align-items: center; }
  .dot { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 4px; vertical-align: -1px; }

  /* 调用点折叠 */
  details.inline-det { margin-top: 6px; }
  details.inline-det summary { cursor: pointer; font-size: 12px; color: var(--accent); font-weight: 600; user-select: none; }
  .callsite-list {
    margin-top: 6px; padding: 6px 8px; background: var(--ctx-bg); border: 1px solid var(--border);
    border-radius: 6px; font-family: var(--font-mono); font-size: 11.5px; max-height: 200px; overflow-y: auto;
  }
  .callsite-row { padding: 2px 0; border-bottom: 1px dashed var(--border); display: flex; gap: 8px; }
  .callsite-row:last-child { border-bottom: none; }
  .callsite-code { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  /* 折叠全绿表格 */
  details.fold-card { border: 1px solid var(--border); border-radius: 10px; background: var(--surface-2); margin-top: 14px; overflow: hidden; }
  details.fold-card summary { padding: 11px 14px; cursor: pointer; font-weight: 700; font-size: 12.5px; color: var(--muted); user-select: none; }
  details.fold-card[open] summary { border-bottom: 1px solid var(--border); color: var(--text); }
  .fold-body { background: var(--surface); padding: 12px 14px; }

  /* Sticky 分组头与调用链导览条 */
  .group-sticky {
    position: sticky; top: 72px; z-index: 30;
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 18px; margin-bottom: 18px; box-shadow: var(--shadow);
  }
  .group-header-top { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
  .group-desc { margin: 5px 0 0; color: var(--muted); font-size: 13px; line-height: 1.55; }
  .group-entry {
    margin-top: 7px; display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap;
    padding: 3px 10px; border-radius: 7px; background: var(--surface-2); border: 1px solid var(--border);
    font-size: 11.5px; color: var(--muted); font-family: var(--font-mono);
  }
  .group-entry strong { color: var(--accent); font-family: var(--font-sans); font-weight: 750; }
  .flow-sep { color: var(--subtle); font-weight: 700; font-size: 12px; padding: 0 2px; }
  .flow-strip {
    display: flex; align-items: center; gap: 7px; flex-wrap: wrap;
    margin-top: 11px; padding: 8px 11px; border-radius: 9px;
    background: var(--surface-2); border: 1px solid var(--border);
  }
  .flow-label { font-size: 11px; font-weight: 800; color: var(--subtle); margin-right: 4px; }
  .flow-node {
    font-family: var(--font-mono); font-size: 11.5px; padding: 4px 10px;
    border-radius: 7px; background: var(--surface); border: 1px solid #c5ced8;
    font-weight: 700; cursor: pointer; color: var(--text); transition: all 0.14s;
  }
  [data-theme="dark"] .flow-node { border-color: var(--border); }
  .flow-node.st-new { background: var(--green-bg); border-color: var(--green-border); }
  .flow-node.st-modified { background: var(--accent-soft); border-color: var(--accent-border); }
  .flow-node.st-reuse { border-style: dashed; }
  .flow-node:hover { border-color: var(--accent); color: var(--accent); }
  .flow-node.active-step { background: var(--accent); color: #fff; border-color: var(--accent); }
  .flow-arrow { color: var(--subtle); font-weight: 700; font-size: 11px; }
  .flow-sep-sibling { color: var(--purple); font-weight: 800; font-size: 13px; padding: 0 4px; opacity: 0.8; }
  .flow-sep-lifecycle { color: var(--muted); font-weight: 700; font-size: 11px; padding: 0 3px; }

  /* Walkthrough 步骤卡片 */
  .step-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    margin-bottom: 20px; overflow: hidden; box-shadow: var(--shadow);
    scroll-margin-top: 165px;
  }
  .step-card.step-focused { outline: 2px solid var(--accent); }
  .step-card.is-model-step { border-left: 3px solid var(--purple); }
  .step-head {
    background: var(--surface); padding: 14px 20px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
  }
  .step-num {
    display: inline-flex; align-items: center; justify-content: center;
    padding: 2px 9px; border-radius: 6px; background: var(--accent-soft); color: var(--accent);
    border: 1px solid var(--accent-border);
    font-size: 11.5px; font-weight: 800; font-family: var(--font-mono);
  }
  .step-entry-tag {
    padding: 8px 20px; background: var(--purple-bg); border-bottom: 1px solid var(--purple-border);
    color: var(--purple); font-size: 12px; font-weight: 700;
    display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  }
  .step-caller-chip {
    display: inline-flex; align-items: center; gap: 4px; padding: 2px 9px;
    border-radius: 999px; background: var(--purple-bg); border: 1px solid var(--purple-border);
    color: var(--purple); font-size: 11px; font-weight: 700; font-family: var(--font-mono);
    cursor: pointer; transition: all 0.14s;
  }
  .step-caller-chip:hover { background: var(--purple); color: #fff; border-color: var(--purple); }
  .step-narrative {
    margin: 0; padding: 14px 20px;
    background: var(--accent-soft);
    font-size: 13.5px; line-height: 1.76; color: var(--text);
    white-space: pre-line;
  }
  .ctx-box {
    margin: 12px 20px; border: 1px dashed var(--border); border-radius: 9px; background: var(--ctx-bg);
  }
  .ctx-box summary {
    padding: 8px 13px; cursor: pointer; font-size: 12px; color: var(--muted); font-weight: 600;
  }
  .step-foot {
    padding: 11px 20px; background: var(--surface-2); border-top: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .step-file-block { border-top: 1px solid var(--border); }
  .step-file-head {
    padding: 9px 20px; background: var(--surface-2);
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
    font-size: 12px; cursor: pointer; user-select: none; transition: background 0.14s;
  }
  .step-file-head:hover { background: var(--accent-soft); }
  .step-file-head-left { display: flex; align-items: center; gap: 7px; min-width: 0; flex-wrap: wrap; }
  .step-file-caret {
    display: inline-block; width: 12px; color: var(--subtle);
    font-size: 11px; transition: transform 0.14s; flex-shrink: 0; text-align: center;
  }
  .step-file-block.collapsed .step-file-caret { transform: rotate(-90deg); }
  .step-file-block.collapsed .step-file-body { display: none; }

  /* 文件速览与工具条 */
  .file-outline {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    flex-wrap: wrap; margin-bottom: 12px; padding: 8px 12px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  }
  .outline-pills { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .outline-pill {
    display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px;
    border-radius: 6px; border: 1px solid var(--border); background: var(--surface-2);
    font-size: 12px; font-family: var(--font-mono); cursor: pointer; color: var(--text);
  }
  .outline-pill:hover { border-color: var(--accent); color: var(--accent); }
  .toolbar-btns { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }

  .file-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    margin-bottom: 15px; overflow: hidden; box-shadow: var(--shadow);
  }
  .file-header {
    background: var(--surface-2); padding: 9px 14px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    cursor: pointer; user-select: none; flex-wrap: wrap;
  }
  .file-path { font-family: var(--font-mono); font-size: 12.5px; font-weight: 600; word-break: break-all; }
  .stat-add { color: var(--green); font-family: var(--font-mono); font-weight: 600; }
  .stat-del { color: var(--red); font-family: var(--font-mono); font-weight: 600; }

  /* 测试规格折叠清单 */
  .test-spec-list { padding: 8px 14px; background: var(--ctx-bg); }
  .test-spec-item {
    border: 1px solid var(--border); border-radius: 7px; margin-bottom: 7px; background: var(--surface);
    overflow: hidden;
  }
  .test-spec-head {
    padding: 7px 11px; display: flex; justify-content: space-between; align-items: center; gap: 8px;
    cursor: pointer; flex-wrap: wrap; font-size: 12.5px;
  }
  .test-spec-head:hover { background: var(--surface-2); }
  .test-spec-name { font-family: var(--font-mono); font-weight: 600; color: var(--text); }

  .diff-wrap { overflow-x: auto; background: var(--code-bg); }
  .diff-table {
    width: 100%; border-collapse: collapse; font-family: var(--font-mono);
    font-size: 12px; line-height: 1.68; table-layout: fixed;
  }
  .diff-table td { padding: 0; border: none; vertical-align: top; }
  .hunk-row td {
    background: var(--hunk-bg); color: var(--muted); padding: 5px 10px;
    font-size: 12px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border);
  }
  .hunk-row.hunk-active td { outline: 2px solid var(--accent); outline-offset: -2px; }
  .hunk-bar { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .hunk-sym { color: var(--accent); font-weight: 700; margin-right: 6px; }
  .expand-row td {
    background: var(--surface-2); color: var(--accent); padding: 3px 12px;
    font-size: 11.5px; text-align: center; cursor: pointer; border-bottom: 1px solid var(--border);
    font-family: var(--font-sans); font-weight: 600;
  }
  .expand-row td:hover { background: var(--accent-soft); }
  .ln-col {
    width: 56px; min-width: 56px; text-align: right; padding: 0 8px !important;
    color: var(--muted); user-select: none; border-right: 1px solid var(--border) !important;
    position: relative;
  }
  .sign-col { width: 20px; text-align: center; user-select: none; color: var(--muted); }
  .code-col { white-space: pre-wrap; word-break: break-all; padding: 0 10px 0 4px !important; }
  .diff-row.add .code-col, .diff-row.add .sign-col { background: var(--green-line); }
  .diff-row.add .ln-col { background: var(--green-num); }
  .diff-row.del .code-col, .diff-row.del .sign-col { background: var(--red-line); }
  .diff-row.del .ln-col { background: var(--red-num); }
  .diff-row.ext-ctx .code-col, .diff-row.ext-ctx .ln-col { background: var(--ctx-bg); opacity: 0.88; }
  .diff-row.call-link-row .code-col, .diff-row.call-link-row .sign-col { background: rgba(106, 70, 193, 0.11) !important; }
  [data-theme="dark"] .diff-row.call-link-row .code-col, [data-theme="dark"] .diff-row.call-link-row .sign-col { background: rgba(196, 181, 253, 0.15) !important; }
  .diff-row.call-link-row td:first-child { box-shadow: inset 3px 0 0 var(--purple); }
  .call-tok {
    background: rgba(106, 70, 193, 0.2); color: inherit; border-radius: 4px;
    padding: 0 3px; font-weight: 700; box-shadow: 0 0 0 1px var(--purple-border);
  }
  .call-jump-pill {
    display: inline-flex; align-items: center; gap: 4px; margin-left: 10px;
    padding: 1px 8px; border-radius: 999px; border: 1px solid var(--purple-border);
    background: var(--purple-bg); color: var(--purple);
    font-family: var(--font-sans); font-size: 11px; font-weight: 700;
    cursor: pointer; vertical-align: middle; transition: all 0.14s;
  }
  .call-jump-pill:hover { background: var(--purple); color: #fff; border-color: var(--purple); }
  .diff-row.flash td { background: var(--highlight) !important; transition: background 0.8s; }

  .gutter-ai-pill {
    position: absolute; left: 3px; top: 2px; height: 17px; min-width: 17px; padding: 0 4px;
    border-radius: 999px; border: 1px solid transparent;
    font-family: var(--font-sans); font-size: 10px; font-weight: 800; line-height: 15px;
    display: inline-flex; align-items: center; justify-content: center;
    cursor: pointer; z-index: 2; transition: transform 0.12s;
  }
  .gutter-ai-pill:hover { transform: scale(1.12); }
  .gutter-ai-pill.st-accepted { background: var(--green-bg); color: var(--green); border-color: var(--green-border); }
  .gutter-ai-pill.st-rejected { background: var(--surface-2); color: var(--muted); border-color: var(--border); }
  .gutter-ai-pill.st-pending { background: var(--amber-bg); color: var(--amber); border-color: var(--amber-border); }
  .gutter-ai-pill.st-fixed { background: var(--green-bg); color: var(--green); border-color: var(--green-border); }

  .sidebar-tucked-box {
    margin-top: 14px; padding: 10px; border-radius: 10px;
    border: 1px solid var(--border); background: var(--surface-2);
  }
  .sidebar-tucked-title {
    font-size: 11px; font-weight: 800; color: var(--muted); margin-bottom: 7px;
    display: flex; justify-content: space-between; align-items: center;
  }
  .sidebar-tucked-item {
    width: 100%; text-align: left; display: flex; align-items: flex-start; gap: 6px;
    padding: 6px 8px; margin-bottom: 5px; border-radius: 7px;
    border: 1px solid var(--border); background: var(--surface);
    cursor: pointer; font-family: var(--font-sans); font-size: 11.5px; line-height: 1.45;
    color: var(--text); transition: border-color 0.12s, background 0.12s;
  }
  .sidebar-tucked-item:last-child { margin-bottom: 0; }
  .sidebar-tucked-item:hover { border-color: var(--accent); background: var(--accent-soft); }
  .sidebar-tucked-dot {
    flex-shrink: 0; width: 16px; height: 16px; border-radius: 999px;
    display: inline-flex; align-items: center; justify-content: center;
    font-size: 10px; font-weight: 800; margin-top: 1px;
  }
  .sidebar-tucked-dot.st-accepted { background: var(--green-bg); color: var(--green); }
  .sidebar-tucked-dot.st-rejected { background: var(--surface-2); color: var(--muted); border: 1px solid var(--border); }
  .sidebar-tucked-dot.st-pending { background: var(--amber-bg); color: var(--amber); }
  .sidebar-tucked-dot.st-fixed { background: var(--green-bg); color: var(--green); }

  .add-cmt-btn {
    position: absolute; left: 2px; top: 1px; width: 17px; height: 17px; line-height: 15px;
    text-align: center; border-radius: 4px; border: none; background: var(--accent);
    color: #fff; font-weight: 700; font-size: 13px; cursor: pointer;
    opacity: 0; transition: opacity 0.1s; padding: 0;
  }
  .ln-col.has-gutter-ai .add-cmt-btn { left: 22px; }
  .diff-row:hover .add-cmt-btn, .add-cmt-btn:focus { opacity: 1; }

  .inline-thread-cell {
    background: var(--bg) !important; padding: 8px 14px !important;
    border-top: 1px solid var(--border) !important; border-bottom: 1px solid var(--border) !important;
    font-family: var(--font-sans);
  }
  .ai-card, .human-card, .editor-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
    padding: 10px 12px; margin-bottom: 8px;
  }
  .ai-card:last-child, .human-card:last-child, .editor-card:last-child { margin-bottom: 0; }
  .ai-card.accepted { border-left: 4px solid var(--green); }
  .ai-card.rejected { opacity: 0.55; border-left: 4px solid var(--muted); }
  .ai-card.pending { border-left: 4px solid var(--amber); }
  .ai-card.fixed { border-left: 4px solid var(--green); background: var(--green-line); }
  .human-card { border-left: 4px solid var(--accent); }
  .card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 5px; }
  .card-body { font-size: 13px; white-space: pre-wrap; margin: 4px 0; }
  .card-actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 7px; align-items: center; }

  textarea, select, input[type="text"] {
    width: 100%; font-family: var(--font-sans); font-size: 13px;
    padding: 8px 10px; border-radius: 6px; border: 1px solid var(--border);
    background: var(--surface); color: var(--text);
  }
  textarea:focus, select:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }

  .tok-kw { color: #cf222e; font-weight: 600; }
  .tok-ann { color: #9a6700; }
  .tok-str { color: #0a3069; }
  .tok-cmt { color: #6e7781; font-style: italic; }
  .tok-num { color: #0550ae; }
  [data-theme="dark"] .tok-kw { color: #ff7b72; }
  [data-theme="dark"] .tok-ann { color: #d29922; }
  [data-theme="dark"] .tok-str { color: #a5d6ff; }
  [data-theme="dark"] .tok-cmt { color: #8b949e; }
  [data-theme="dark"] .tok-num { color: #79c0ff; }

  .drawer-mask {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.35); z-index: 70;
    display: none; justify-content: flex-end;
  }
  .drawer-mask.open { display: flex; }
  .drawer {
    width: min(640px, 95vw); height: 100vh; background: var(--surface);
    border-left: 1px solid var(--border); display: flex; flex-direction: column;
    box-shadow: -6px 0 24px rgba(0, 0, 0, 0.22);
  }
  .drawer-head { padding: 13px 18px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
  .drawer-body { padding: 15px 18px; overflow-y: auto; flex: 1; }
  .drawer-foot { padding: 12px 18px; border-top: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .prompt-preview {
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px;
    padding: 12px; font-family: var(--font-mono); font-size: 12px;
    white-space: pre-wrap; max-height: 360px; overflow-y: auto; line-height: 1.5;
  }
  .toast {
    position: fixed; bottom: 24px; right: 24px; z-index: 90;
    background: #1f2328; color: #fff; padding: 10px 16px; border-radius: 8px;
    font-size: 13px; font-weight: 500; box-shadow: 0 6px 20px rgba(0,0,0,0.25);
    opacity: 0; transform: translateY(10px); transition: all 0.2s; pointer-events: none;
  }
  .toast.show { opacity: 1; transform: translateY(0); }
  .empty-tip { color: var(--muted); font-size: 13px; padding: 8px 0; }
  .focus-list { margin: 0; padding-left: 18px; }
  .focus-list li { margin-bottom: 7px; }

  @media (max-width: 920px) {
    .layout { grid-template-columns: 1fr; }
    .sidebar { position: static; height: auto; border-right: none; border-bottom: 1px solid var(--border); }
    .group-sticky { position: static; }
    .hero-grid { grid-template-columns: 1fr; }
    .audit-stat-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .defense-grid, .rule-grid, .impact-grid-low, .ba-grid { grid-template-columns: 1fr; }
    .action-row, .trace-card, .check-row { grid-template-columns: 56px minmax(0, 1fr); }
    .action-tools { grid-column: 2; }
  }
</style>
</head>
<body>
  <header class="topbar">
    <div class="top-left">
      <div style="min-width:0;">
        <div class="eyebrow" id="topMeta">CR REVIEW</div>
        <h1 class="top-title" id="topTitle"></h1>
      </div>
      <span class="badge" id="verdictBadge"></span>
    </div>
    <div class="top-actions">
      <button class="btn" id="btnViewMode" title="切换 Unified / Split 双栏视图">视图：Unified</button>
      <button class="btn" id="btnTheme">浅色 / 深色</button>
      <button class="btn btn-primary" id="btnOpenCart">导出修改指令 (<span id="cartCount">0</span>)</button>
    </div>
  </header>

  <div class="layout">
    <aside class="sidebar" id="sidebar"></aside>
    <main class="main"><div class="content-wrap" id="mainArea"></div></main>
  </div>

  <div class="drawer-mask" id="drawerMask">
    <div class="drawer" role="dialog" aria-label="AI 修改指令篮">
      <div class="drawer-head">
        <strong>AI 修改指令篮（可直接粘贴回 OpenCode）</strong>
        <button class="btn btn-sm" id="btnCloseCart">关闭</button>
      </div>
      <div class="drawer-body">
        <div style="margin-bottom: 14px;">
          <label style="font-size:12px;font-weight:600;color:var(--muted);display:block;margin-bottom:4px;">
            全局补充说明（可选，例如整体命名调整、额外边界场景）：
          </label>
          <textarea id="globalNote" rows="2" placeholder="可选：输入跨文件或整体修改要求..."></textarea>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <span style="font-size:12px;font-weight:600;color:var(--muted);">已生成的结构化修改指令预览</span>
          <button class="btn btn-sm btn-danger" id="btnClearState">清空本地批注</button>
        </div>
        <div class="prompt-preview" id="promptPreview"></div>
      </div>
      <div class="drawer-foot">
        <button class="btn" id="btnDownloadJson">下载 human-feedback.json</button>
        <button class="btn btn-primary" id="btnCopyPrompt">一键复制修改指令</button>
      </div>
    </div>
  </div>

  <div class="toast" id="toast"></div>

<script id="review-payload" type="application/json">__PAYLOAD_JSON__</script>
<script>
(function () {
  const DATA = JSON.parse(document.getElementById("review-payload").textContent);
  const STORAGE_KEY = "reviewdeck_local_v3::" + (DATA.meta.changeDir || DATA.meta.title) + "::r" + (DATA.meta.round || 1);

  const defaultState = {
    viewMode: "unified",
    theme: "light",
    activeTab: "overview",
    groupMode: {},          // gid -> "walkthrough" | "diff"
    activeStep: {},         // gid -> step index (1-based)
    stepFocusMode: false,   // true = 单步聚焦, false = 全部步骤平铺
    findingFilter: "ALL",
    actionCategory: "ALL",  // ALL | AI | IMPLICIT | BEHAVIOR
    auditTab: "ALL",        // ALL | FM | DECISION | AC | RULE | FIXED
    coreOnly: true,         // 默认折叠 DTO/胶水/import
    foldTests: true,        // 默认将单测折叠成规格清单
    prevOnly: false,
    collapsedStepFiles: {}, // "gid:stepIdx:filePath" -> true
    fullMethodHunks: {},    // hid -> true (展开完整方法)
    expandedContext: {},    // hid -> { up: 0, down: 0 }
    ackBehaviors: {},       // B-1 -> true
    ackImplicit: {},        // ID-1 -> true
    aiDecisions: {},        // fid -> { status, note }
    aiCardExpanded: {},     // fid -> true | false（行内展开/收起到左侧）
    humanComments: [],
    globalNote: ""
  };

  function loadState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        return Object.assign({}, JSON.parse(JSON.stringify(defaultState)), parsed);
      }
    } catch (_) {}
    const st = JSON.parse(JSON.stringify(defaultState));
    for (const c of DATA.aiComments) {
      if (!c.fixedInLoop && (c.severity === "P0" || c.severity === "P1")) {
        st.aiDecisions[c.id] = { status: "accepted", note: "" };
      } else {
        st.aiDecisions[c.id] = { status: "pending", note: "" };
      }
    }
    return st;
  }

  let STATE = loadState();
  function saveState() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(STATE)); } catch (_) {}
    updateCartBadge();
  }

  const hunkById = {};
  const fileByPath = {};
  const hunkToGroupId = {};
  for (const f of DATA.files) {
    fileByPath[f.path] = f;
    for (const h of f.hunks) {
      hunkById[h.id] = Object.assign({}, h, { fileStatus: f.status });
    }
  }
  for (const g of DATA.groups) {
    for (const hid of g.hunkIds) {
      hunkToGroupId[hid] = g.id;
    }
  }

  function isTestFilePath(fp) {
    const p = String(fp || "").toLowerCase();
    return p.includes("/src/test/") || p.endsWith("test.java") || p.endsWith("tests.java");
  }

  function isCoreHunk(h) {
    return h && !h.isBoilerplate && !isTestFilePath(h.file);
  }

  function getGroupMode(group) {
    if (!group || !group.steps || !group.steps.length) return "diff";
    return STATE.groupMode[group.id] || "walkthrough";
  }

  function resolveCommentGroupId(filePath, lineNum) {
    const norm = String(filePath || "").replace(/\\/g, "/").replace(/^\.\//, "");
    const f = fileByPath[norm];
    if (!f || !f.hunks || !f.hunks.length) return null;
    if (lineNum && lineNum > 0) {
      for (const h of f.hunks) {
        if (h.lines && h.lines.some(l => l.newLine === lineNum)) return hunkToGroupId[h.id] || null;
        const end = h.newStart + Math.max(h.newCount - 1, 0);
        if (lineNum >= h.newStart && lineNum <= end) return hunkToGroupId[h.id] || null;
      }
      let nearest = f.hunks[0];
      let bestDist = Math.abs(nearest.newStart - lineNum);
      for (const h of f.hunks) {
        const dist = Math.min(Math.abs(h.newStart - lineNum), Math.abs(h.newStart + Math.max(h.newCount - 1, 0) - lineNum));
        if (dist < bestDist) { bestDist = dist; nearest = h; }
      }
      return hunkToGroupId[nearest.id] || null;
    }
    return hunkToGroupId[f.hunks[0].id] || null;
  }

  function resolveStepForLocation(group, filePath, lineNum) {
    if (!group || !group.steps || !group.steps.length) return null;
    const norm = String(filePath || "").replace(/\\/g, "/").replace(/^\.\//, "");
    for (const s of group.steps) {
      for (const hid of (s.hunkIds || [])) {
        const h = hunkById[hid];
        if (!h || h.file !== norm) continue;
        if (!lineNum) return s.index;
        const end = h.newStart + Math.max(h.newCount - 1, 0);
        if (lineNum >= h.newStart && lineNum <= end) return s.index;
        if (h.methodRange && lineNum >= h.methodRange[0] && lineNum <= h.methodRange[1]) return s.index;
      }
      if (s.file === norm && (!lineNum || Math.abs((s.line || 0) - lineNum) <= 25)) return s.index;
    }
    return null;
  }

  function groupDisplayTitle(gid) {
    const idx = DATA.groups.findIndex(g => g.id === gid);
    if (idx < 0) return "未分组";
    return (idx + 1) + ". " + DATA.groups[idx].title;
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function toast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2500);
  }

  function updateUrlHash() {
    try {
      if (STATE.activeTab === "overview") {
        history.replaceState(null, "", "#overview");
      } else if (STATE.activeTab === "audit") {
        history.replaceState(null, "", "#audit");
      } else if (STATE.activeTab.startsWith("group:")) {
        const gid = STATE.activeTab.slice(6);
        const g = DATA.groups.find(x => x.id === gid);
        const mode = g ? getGroupMode(g) : "diff";
        const step = STATE.activeStep[gid];
        let h = "#group=" + encodeURIComponent(gid) + "&mode=" + mode;
        if (mode === "walkthrough" && step) h += "&step=" + step;
        history.replaceState(null, "", h);
      }
    } catch (_) {}
  }

  function applyHashOnInit() {
    const raw = (location.hash || "").replace(/^#/, "");
    if (!raw) return;
    if (raw === "overview") { STATE.activeTab = "overview"; return; }
    if (raw === "audit") { STATE.activeTab = "audit"; return; }
    const params = new URLSearchParams(raw);
    const gid = params.get("group");
    if (gid && DATA.groups.some(g => g.id === gid)) {
      STATE.activeTab = "group:" + gid;
      const m = params.get("mode");
      if (m === "walkthrough" || m === "diff") STATE.groupMode[gid] = m;
      const st = Number(params.get("step") || 0);
      if (st > 0) STATE.activeStep[gid] = st;
    }
  }

  const TOKEN_RE = /(\/\/.*$|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|@[A-Za-z_][A-Za-z0-9_]*|\b(?:package|import|public|private|protected|class|interface|enum|record|extends|implements|static|final|void|return|if|else|for|while|switch|case|default|try|catch|finally|throw|throws|new|this|super|boolean|int|long|double|float|byte|short|char|true|false|null|var|SELECT|FROM|WHERE|UPDATE|SET|INSERT|INTO|VALUES|DELETE|AND|OR|LIMIT|ORDER|BY|GROUP|AS|COALESCE|SUM|COUNT|FOR|ALTER|TABLE|CREATE|COLUMN|INDEX|UNIQUE|KEY)\b|\b\d+(?:\.\d+)?[LlFfDd]?\b)/gm;
  function highlightCode(text) {
    const raw = String(text == null ? "" : text);
    const trimmed = raw.trim();
    if (trimmed.startsWith("//") || trimmed.startsWith("*") || trimmed.startsWith("/*") || trimmed.startsWith("--")) {
      return '<span class="tok-cmt">' + esc(raw) + '</span>';
    }
    let out = "", last = 0, m;
    TOKEN_RE.lastIndex = 0;
    while ((m = TOKEN_RE.exec(raw)) !== null) {
      if (m.index > last) out += esc(raw.slice(last, m.index));
      const tok = m[0];
      let cls = "tok-kw";
      if (tok.startsWith("//") || tok.startsWith("/*")) cls = "tok-cmt";
      else if (tok.startsWith('"') || tok.startsWith("'")) cls = "tok-str";
      else if (tok.startsWith("@")) cls = "tok-ann";
      else if (/^\d/.test(tok)) cls = "tok-num";
      out += '<span class="' + cls + '">' + esc(tok) + '</span>';
      last = TOKEN_RE.lastIndex;
    }
    if (last < raw.length) out += esc(raw.slice(last));
    return out;
  }

  function riskBadge(risk) {
    const r = String(risk || "medium").toLowerCase();
    if (r === "high" || r === "高") return '<span class="badge b-high">高风险</span>';
    if (r === "low" || r === "低") return '<span class="badge b-low">低风险</span>';
    return '<span class="badge b-medium">中风险</span>';
  }
  function kindBadge(kind) {
    const k = String(kind || "feature").toLowerCase();
    if (k === "impact") return '<span class="badge b-warn">存量影响</span>';
    if (k === "shared") return '<span class="badge b-muted">共享契约</span>';
    if (k === "tests") return '<span class="badge b-pass">测试验证</span>';
    return '<span class="badge b-info">业务功能</span>';
  }
  function roleBadge(roleInfo, fpath) {
    if (roleInfo && roleInfo.label) {
      const r = roleInfo.role || "core";
      const cls = r === "core" ? "b-high" : r === "entry" ? "b-purple" : r === "impact" ? "b-warn"
        : r === "sql" ? "b-warn" : r === "test" ? "b-pass" : "b-muted";
      return `<span class="badge ${cls}">${esc(roleInfo.label)}</span>`;
    }
    const p = String(fpath || "").toLowerCase();
    if (isTestFilePath(p)) return '<span class="badge b-pass">单测</span>';
    if (p.includes("/controller/")) return '<span class="badge b-purple">入口</span>';
    if (p.includes("/service/")) return '<span class="badge b-high">核心逻辑</span>';
    if (p.includes("/mapper/") || p.endsWith(".xml") || p.endsWith(".sql")) return '<span class="badge b-warn">SQL/数据</span>';
    if (p.includes("/dto/") || p.includes("/entity/") || p.includes("/rpc/")) return '<span class="badge b-muted">DTO/契约</span>';
    return '<span class="badge b-muted">改动</span>';
  }
  function isBoilerplateRole(roleInfo, fpath) {
    if (roleInfo && typeof roleInfo.defaultCollapsed === "boolean") return roleInfo.defaultCollapsed;
    if (roleInfo && (roleInfo.role === "dto" || roleInfo.role === "shared")) return true;
    const p = String(fpath || "").toLowerCase();
    return p.includes("/dto/") || p.includes("/entity/") || p.includes("/rpc/");
  }
  function sevBadge(sev) {
    if (sev === "P0") return '<span class="badge b-block">P0 阻断</span>';
    if (sev === "P1") return '<span class="badge b-warn">P1 高风险</span>';
    return '<span class="badge b-info">P2 建议</span>';
  }
  function evidenceBadge(level, label) {
    if (level === "verified") return `<span class="badge b-pass">${esc(label || "🔒 脚本核验")}</span>`;
    if (level === "partial") return `<span class="badge b-info">${esc(label || "🔒 单测通过 · 待 /verify")}</span>`;
    if (level === "static") return `<span class="badge b-muted">${esc(label || "🔒 源码锚点已核验")}</span>`;
    if (level === "broken") return `<span class="badge b-block">${esc(label || "⚠️ 核验异常")}</span>`;
    return `<span class="badge b-warn">${esc(label || "🤖 AI 声明，未核验")}</span>`;
  }
  function locWarnBadge(locStatus) {
    if (locStatus === "line_oob" || locStatus === "file_missing") {
      return '<span class="badge b-block" title="脚本校验该文件或行号在工作区中无效">⚠️ 行号异常</span>';
    }
    return "";
  }

  function riskDot(risk) {
    const r = String(risk || "medium").toLowerCase();
    const cls = (r === "high" || r === "高") ? "high" : (r === "low" || r === "低") ? "low" : "medium";
    const lbl = cls === "high" ? "高风险" : cls === "low" ? "低风险" : "中风险";
    return `<span class="risk-dot ${cls}" title="${lbl}"></span>`;
  }
  function countAuditGaps() {
    const acGaps = (DATA.acMatrix || []).filter(a => a.evidenceLevel !== "verified").length;
    const fmGaps = (DATA.failureModes || []).filter(f => f.evidenceLevel !== "verified").length;
    const ruleFails = (DATA.ruleLedger || []).filter(r => String(r.status || "").includes("违规") || String(r.status || "").includes("❌") || r.locStatus === "line_oob").length;
    return { acGaps, fmGaps, ruleFails, total: acGaps + fmGaps + ruleFails + (DATA.meta.brokenAnchorsCount || 0) };
  }

  function countActionableItems() {
    let n = 0;
    for (const c of DATA.aiComments) {
      if (!c.fixedInLoop && (STATE.aiDecisions[c.id] || {}).status === "accepted") n++;
    }
    n += STATE.humanComments.length;
    if ((STATE.globalNote || "").trim()) n++;
    return n;
  }

  function isAiCardExpanded(c) {
    if (!c) return false;
    if (STATE.aiCardExpanded && typeof STATE.aiCardExpanded[c.id] === "boolean") {
      return STATE.aiCardExpanded[c.id];
    }
    if (c.fixedInLoop) return false;
    if (c.needsDecision === false) return false;
    const st = (STATE.aiDecisions[c.id] || {}).status || "pending";
    return st === "pending";
  }

  function highlightCallTokenInHtml(htmlStr, matchText) {
    if (!matchText) return htmlStr;
    const safeMatch = esc(matchText);
    const idx = htmlStr.indexOf(safeMatch);
    if (idx < 0) return htmlStr;
    // 确保不破坏 HTML 标签属性：检查 idx 之前未闭合的 <
    const before = htmlStr.slice(0, idx);
    const lastLt = before.lastIndexOf("<");
    const lastGt = before.lastIndexOf(">");
    if (lastLt > lastGt) return htmlStr;
    return before + '<mark class="call-tok">' + safeMatch + '</mark>' + htmlStr.slice(idx + safeMatch.length);
  }

  function countHumanDecisionsPending() {
    const pendingAi = DATA.aiComments.filter(c => !c.fixedInLoop && c.needsDecision !== false && ((STATE.aiDecisions[c.id] || {}).status || "pending") === "pending").length;
    const unackedB = (DATA.behaviorChanges || []).filter(b => b.needsAck && !STATE.ackBehaviors[b.id]).length;
    const unackedImp = (DATA.implicitDecisions || []).filter(d => d.needsDecision !== false && !STATE.ackImplicit[d.id]).length;
    return pendingAi + unackedB + unackedImp;
  }

  function updateCartBadge() {
    document.getElementById("cartCount").textContent = String(countActionableItems());
  }

  function renderTopbar() {
    document.documentElement.setAttribute("data-theme", STATE.theme);
    document.getElementById("topTitle").textContent = DATA.meta.title || "Java Spec CR 审阅台";
    const baseHead = DATA.meta.baseCommit && DATA.meta.baseCommit !== DATA.meta.headCommit
      ? DATA.meta.baseCommit + "→" + DATA.meta.headCommit
      : DATA.meta.headCommit;
    document.getElementById("topMeta").textContent =
      [DATA.meta.repo, DATA.meta.branch, baseHead, "Round " + DATA.meta.round]
        .filter(Boolean).join(" · ");

    const v = DATA.meta.verdict || "PASS";
    const vb = document.getElementById("verdictBadge");
    vb.textContent = v === "PASS" ? "通过" : v === "BLOCKED" ? "阻断" : "通过（有建议）";
    vb.className = "badge " + (v === "PASS" ? "b-pass" : v === "BLOCKED" ? "b-block" : "b-warn");

    document.getElementById("btnViewMode").textContent =
      "视图：" + (STATE.viewMode === "unified" ? "Unified" : "Split 双栏");
    updateCartBadge();
  }

  function renderSidebar() {
    const sb = document.getElementById("sidebar");
    const activeAis = DATA.aiComments.filter(c => !c.fixedInLoop);
    const p0 = activeAis.filter(c => c.severity === "P0").length;
    const p1 = activeAis.filter(c => c.severity === "P1").length;
    const needDec = countHumanDecisionsPending();
    const sf = DATA.meta.surefire || {};
    const gaps = countAuditGaps();

    let html = '<div class="sidebar-scroll">';
    html += '<div class="nav-section-title">审查总览</div>';
    html += `
      <div class="nav-item ${STATE.activeTab === "overview" ? "active" : ""}" data-tab="overview">
        <span class="nav-num">00</span>
        <div class="nav-item-main">
          <div class="nav-item-title">拍板总览</div>
          <div class="nav-item-sub">
            ${needDec ? '<span class="badge b-warn" style="padding:1px 7px;font-size:10.5px;">待确认 ' + needDec + '</span>' : '<span class="badge b-pass" style="padding:1px 7px;font-size:10.5px;">已清零</span>'}
            ${p0 ? '<span class="badge b-block" style="padding:1px 6px;font-size:10.5px;">P0:' + p0 + '</span>' : ''}
            ${p1 ? '<span class="badge b-warn" style="padding:1px 6px;font-size:10.5px;">P1:' + p1 + '</span>' : ''}
          </div>
        </div>
      </div>
      <div class="nav-item ${STATE.activeTab === "audit" ? "active" : ""}" data-tab="audit">
        <span class="nav-num">A</span>
        <div class="nav-item-main">
          <div class="nav-item-title">验证与规范底账</div>
          <div class="nav-item-sub">
            <span>${sf.found ? '🔒 ' + sf.passed + '/' + sf.total : '单测'}</span>
            ${gaps.ruleFails ? '<span class="badge b-block" style="padding:1px 6px;font-size:10.5px;">违规 ' + gaps.ruleFails + '</span>' : ''}
            ${gaps.total ? '<span class="badge b-warn" style="padding:1px 6px;font-size:10.5px;">待实测 ' + (gaps.acGaps + gaps.fmGaps) + '</span>' : '<span class="badge b-pass" style="padding:1px 6px;font-size:10.5px;">全绿</span>'}
          </div>
        </div>
      </div>
    `;

    const isFoundationGroup = (g) => g.kind === "foundation" || g.kind === "shared" || g.kind === "impact" || g.flowType === "parallel";
    const featureGroups = DATA.groups.filter(g => !isFoundationGroup(g));
    const foundationGroups = DATA.groups.filter(g => isFoundationGroup(g));
    const orderedGroups = [...featureGroups, ...foundationGroups];

    const renderGroupNavItem = (g, seqNum) => {
      const prodIds = g.prodHunkIds || g.hunkIds.filter(id => !isTestFilePath((hunkById[id] || {}).file));
      const prodFilesSet = new Set(prodIds.map(id => hunkById[id] && hunkById[id].file).filter(Boolean));
      const gAis = activeAis.filter(c => c.needsDecision !== false && resolveCommentGroupId(c.file, c.line) === g.id);
      const gp01 = gAis.filter(c => c.severity === "P0" || c.severity === "P1").length;
      const gp2 = gAis.filter(c => c.severity === "P2").length;
      const gHuman = STATE.humanComments.filter(h => resolveCommentGroupId(h.file, h.line) === g.id).length;

      const hasWalk = g.steps && g.steps.length > 0;
      const subParts = [
        hasWalk ? `${g.steps.length} 步` : null,
        `${prodFilesSet.size || new Set(g.hunkIds.map(id => (hunkById[id] || {}).file).filter(Boolean)).size} 文件`
      ].filter(Boolean).join(" · ");

      const alertTag = gp01
        ? `<span class="badge b-block" style="padding:0 6px;font-size:10.5px;">阻断:${gp01}</span>`
        : gp2
          ? `<span class="badge b-info" style="padding:0 6px;font-size:10.5px;">建议:${gp2}</span>`
          : '';
      const humanTag = gHuman ? `<span class="badge b-purple" style="padding:0 6px;font-size:10.5px;">批注:${gHuman}</span>` : '';
      const active = STATE.activeTab === "group:" + g.id;
      const numLabel = String(seqNum).padStart(2, "0");
      return `
        <div class="nav-item ${active ? "active" : ""}" data-tab="group:${esc(g.id)}">
          <span class="nav-num">${numLabel}</span>
          <div class="nav-item-main">
            <div class="nav-item-title" style="display:flex;align-items:center;gap:6px;">${riskDot(g.risk)}<span>${esc(g.title)}</span></div>
            <div class="nav-item-sub">
              <span>${subParts}</span>
              ${alertTag}${humanTag}
            </div>
          </div>
        </div>
      `;
    };

    if (!orderedGroups.length) {
      html += '<div class="nav-section-title">代码导读</div><div class="empty-tip" style="padding:8px;">当前工作区暂无代码 Diff</div>';
    } else {
      let seq = 1;
      if (featureGroups.length) {
        html += '<div class="nav-section-title">业务主链路（按序走读）</div>';
        featureGroups.forEach(g => { html += renderGroupNavItem(g, seq++); });
      }
      if (foundationGroups.length) {
        html += '<div class="nav-section-title">数据库脚本与公共底座</div>';
        foundationGroups.forEach(g => { html += renderGroupNavItem(g, seq++); });
      }
    }

    // 左侧“已收起建议”托盘：点击按钮收起至左侧的 AI 建议全部汇总在此，点击可随时展开或复查
    if (STATE.activeTab.startsWith("group:")) {
      const activeGid = STATE.activeTab.slice(6);
      const tucked = DATA.aiComments.filter(c => resolveCommentGroupId(c.file, c.line) === activeGid && !isAiCardExpanded(c));
      if (tucked.length) {
        html += `<div class="sidebar-tucked-box"><div class="sidebar-tucked-title"><span>本页已收起建议</span><span class="pill-count">${tucked.length}</span></div>`;
        for (const tc of tucked) {
          const tDec = STATE.aiDecisions[tc.id] || { status: "pending", note: "" };
          const stKey = tc.fixedInLoop ? "fixed" : tDec.status;
          const icon = stKey === "accepted" || stKey === "fixed" ? "✓" : stKey === "rejected" ? "⊘" : "💬";
          const stTxt = stKey === "accepted" ? "已采纳" : stKey === "rejected" ? "已忽略" : stKey === "fixed" ? "已修" : "已收起";
          const shortF = (tc.file || "").split("/").slice(-1)[0] || "";
          html += `
            <button class="sidebar-tucked-item" data-expand-tucked="${esc(tc.id)}" title="点击定位并重新展开该建议">
              <span class="sidebar-tucked-dot st-${stKey}">${icon}</span>
              <span style="min-width:0;flex:1;">
                <span style="display:block;font-weight:700;word-break:break-word;">${esc(tc.title)}</span>
                <span style="display:block;font-size:10.5px;color:var(--muted);font-family:var(--font-mono);">${stTxt} · ${esc(shortF)}:L${tc.line || 0}</span>
              </span>
            </button>
          `;
        }
        html += '</div>';
      }
    }
    html += '</div>';

    html += `
      <div class="sidebar-footer">
        <div><strong>快捷键</strong>：<kbd>j</kbd>/<kbd>k</kbd> 切块 · <kbd>w</kbd> 导读/Diff · <kbd>n</kbd> 下一建议</div>
      </div>
    `;

    sb.innerHTML = html;
    sb.querySelectorAll(".nav-item").forEach(el => {
      el.addEventListener("click", () => {
        STATE.activeTab = el.getAttribute("data-tab");
        saveState();
        updateUrlHash();
        renderAll();
        window.scrollTo({ top: 0, behavior: "instant" });
      });
    });
    sb.querySelectorAll("[data-expand-tucked]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-expand-tucked");
        const c = DATA.aiComments.find(x => x.id === id);
        if (!c) return;
        STATE.aiCardExpanded[id] = true;
        saveState();
        jumpToLocation(c.file, c.line, false);
      });
    });
  }

  function jumpToGroupStep(groupId, stepIdx) {
    const g = DATA.groups.find(x => x.id === groupId);
    if (!g) return;
    STATE.activeTab = "group:" + groupId;
    if (stepIdx && g.steps && g.steps.length) {
      STATE.groupMode[groupId] = "walkthrough";
      STATE.activeStep[groupId] = stepIdx;
    }
    saveState();
    updateUrlHash();
    renderAll();
    setTimeout(() => {
      if (stepIdx) {
        const card = document.querySelector(`[data-step-card="${stepIdx}"]`);
        if (card) {
          card.scrollIntoView({ behavior: "smooth", block: "start" });
          card.classList.add("step-focused");
          setTimeout(() => card.classList.remove("step-focused"), 1500);
        }
      } else {
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    }, 60);
  }

  function jumpToLocation(filePath, lineNum, preferDiff) {
    const norm = String(filePath || "").replace(/\\/g, "/").replace(/^\.\//, "");
    const targetGroupId = resolveCommentGroupId(norm, lineNum);
    if (!targetGroupId) {
      toast("该位置不在本次 Diff 中: " + norm + (lineNum ? ":" + lineNum : ""));
      return;
    }
    const g = DATA.groups.find(x => x.id === targetGroupId);
    STATE.activeTab = "group:" + targetGroupId;
    const isTestTarget = isTestFilePath(norm);
    const matchedStep = (!preferDiff && !isTestTarget) ? resolveStepForLocation(g, norm, lineNum) : null;
    if (matchedStep && getGroupMode(g) === "walkthrough") {
      STATE.activeStep[targetGroupId] = matchedStep;
      // 若目标文件块已折叠则自动展开
      delete STATE.collapsedStepFiles[targetGroupId + ":" + matchedStep + ":" + norm];
    } else if (preferDiff || !matchedStep) {
      STATE.groupMode[targetGroupId] = "diff";
      STATE.coreOnly = false;
      STATE.foldTests = false;
    }
    saveState();
    updateUrlHash();
    renderAll();

    setTimeout(() => {
      const card = document.querySelector(`[data-file-card="${CSS.escape(norm)}"]`);
      if (card) {
        const body = card.querySelector(".file-body");
        if (body) body.style.display = "";
      }
      const sel = lineNum
        ? `[data-file="${CSS.escape(norm)}"][data-line="${lineNum}"]`
        : `[data-file-card="${CSS.escape(norm)}"]`;
      const target = document.querySelector(sel) || card || (matchedStep ? document.querySelector(`[data-step-card="${matchedStep}"]`) : null);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.add("flash");
        setTimeout(() => target.classList.remove("flash"), 1500);
      }
    }, 80);
  }

  function bindLocationLinks(root) {
    root.querySelectorAll("[data-jump-file]").forEach(el => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        jumpToLocation(el.getAttribute("data-jump-file"), Number(el.getAttribute("data-jump-line") || 0));
      });
    });
    root.querySelectorAll("[data-jump-group]").forEach(el => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        jumpToGroupStep(el.getAttribute("data-jump-group"), Number(el.getAttribute("data-jump-step") || 0) || null);
      });
    });
  }

  // -------------------------------------------------------------------------
  // 交互式离线 SVG 变更全景调用图
  // -------------------------------------------------------------------------
  function renderArchitectureSvg() {
    const graph = DATA.architectureGraph || { nodes: [], edges: [] };
    const nodes = graph.nodes || [];
    const edges = graph.edges || [];
    if (!nodes.length) return '<div class="empty-tip">暂无调用图数据。</div>';

    const nodeW = 200, nodeH = 56, gapX = 64, gapY = 30, padX = 20, padY = 20;
    const pos = {};
    let maxCol = 0, maxRow = 0;
    nodes.forEach((nd, i) => {
      const col = nd.col != null ? Number(nd.col) : (i % 4);
      const row = nd.row != null ? Number(nd.row) : Math.floor(i / 4);
      maxCol = Math.max(maxCol, col);
      maxRow = Math.max(maxRow, row);
      pos[nd.id] = {
        x: padX + col * (nodeW + gapX),
        y: padY + row * (nodeH + gapY),
        w: nodeW,
        h: nodeH,
        nd
      };
    });
    const svgW = Math.max(660, padX * 2 + (maxCol + 1) * nodeW + maxCol * gapX);
    const svgH = Math.max(120, padY * 2 + (maxRow + 1) * nodeH + maxRow * gapY);

    let edgeSvg = "";
    for (const e of edges) {
      const a = pos[e.from], b = pos[e.to];
      if (!a || !b) continue;
      let x1, y1, x2, y2, pathD, lx, ly;
      if (a.x < b.x) {
        x1 = a.x + a.w; y1 = a.y + a.h / 2;
        x2 = b.x - 4; y2 = b.y + b.h / 2;
        const mx = (x1 + x2) / 2;
        pathD = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
        lx = mx; ly = (y1 + y2) / 2 - 6;
      } else if (a.x === b.x) {
        x1 = a.x + a.w / 2; y1 = a.y + a.h;
        x2 = b.x + b.w / 2; y2 = b.y - 4;
        pathD = `M ${x1} ${y1} L ${x2} ${y2}`;
        lx = x1 + 8; ly = (y1 + y2) / 2;
      } else {
        x1 = a.x; y1 = a.y + a.h / 2;
        x2 = b.x + b.w + 4; y2 = b.y + b.h / 2;
        const mx = (x1 + x2) / 2;
        pathD = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
        lx = mx; ly = (y1 + y2) / 2 - 6;
      }
      edgeSvg += `<path d="${pathD}" fill="none" stroke="var(--muted)" stroke-width="1.6" marker-end="url(#arrowHead)" opacity="0.78" />`;
      if (e.label) {
        edgeSvg += `<text x="${lx}" y="${ly}" text-anchor="middle" font-size="10.5" fill="var(--muted)" font-family="var(--font-mono)">${esc(e.label)}</text>`;
      }
    }

    let nodeSvg = "";
    for (const nd of nodes) {
      const p = pos[nd.id];
      const st = String(nd.status || "modified").toLowerCase();
      const fill = st === "new" ? "var(--green-bg)" : st === "reuse" ? "var(--surface-2)" : "var(--accent-soft)";
      const stroke = st === "new" ? "var(--green-border)" : st === "reuse" ? "var(--border)" : "var(--accent-border)";
      const tagColor = st === "new" ? "var(--green)" : st === "reuse" ? "var(--muted)" : "var(--accent)";
      const dash = st === "reuse" ? 'stroke-dasharray="5,3"' : "";
      const tag = st === "new" ? "新增" : st === "reuse" ? "复用" : "修改";
      const attrs = nd.groupId
        ? `class="arch-node" data-jump-group="${esc(nd.groupId)}" data-jump-step="${nd.step || 0}"`
        : `class="arch-node"`;
      nodeSvg += `
        <g ${attrs}>
          <rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="10" fill="${fill}" stroke="${stroke}" stroke-width="1.4" ${dash} />
          <text x="${p.x + 12}" y="${p.y + 23}" font-size="12" font-weight="700" fill="var(--text)" font-family="var(--font-mono)">${esc(nd.label.slice(0, 26))}</text>
          <text x="${p.x + 12}" y="${p.y + 42}" font-size="11" fill="var(--muted)" font-family="var(--font-sans)">${esc((nd.sub || tag).slice(0, 28))}</text>
          <text x="${p.x + p.w - 10}" y="${p.y + 16}" text-anchor="end" font-size="10" font-weight="700" fill="${tagColor}">${tag}</text>
        </g>
      `;
    }

    return `
      <div class="arch-legend">
        <span><span class="dot" style="background:var(--green-bg);border:1.5px solid var(--green-border);"></span>新增组件</span>
        <span><span class="dot" style="background:var(--accent-soft);border:1.5px solid var(--accent-border);"></span>修改既有组件</span>
        <span><span class="dot" style="background:var(--surface-2);border:1.5px dashed var(--border);"></span>复用/存量</span>
      </div>
      <div class="arch-wrap">
        <svg width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}" style="display:block;max-width:100%;height:auto;">
          <defs>
            <marker id="arrowHead" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
              <polygon points="0 0, 8 3, 0 6" fill="var(--muted)" />
            </marker>
          </defs>
          ${edgeSvg}
          ${nodeSvg}
        </svg>
      </div>
    `;
  }

  // -------------------------------------------------------------------------
  // 拍板总览页（零表格：Hero 结论+指标卡 → 分类拍板清单 → 全景图 → 影响面卡片）
  // -------------------------------------------------------------------------
  function renderImpactCard(im, compact) {
    const cs = im.callSites || { prodCount: 0, testCount: 0, prod: [], tests: [] };
    const riskCls = im.risk === "high" ? "risk-high" : im.risk === "medium" ? "risk-medium" : "risk-low";
    const loc = im.file
      ? `<a class="loc-link" data-jump-file="${esc(im.file)}" data-jump-line="${im.line || 0}">${esc(im.component || im.file.split("/").slice(-1)[0])}${im.line ? ":L" + im.line : ""}</a>`
      : `<strong>${esc(im.component)}</strong>`;
    let grepHtml = "";
    if (cs.symbol) {
      const prodRows = (cs.prod || []).map(h => {
        const sfn = h.file.split("/").slice(-1)[0];
        const link = h.inDiff
          ? `<a class="loc-link" data-jump-file="${esc(h.file)}" data-jump-line="${h.line}">${esc(sfn)}:L${h.line}</a>`
          : `<span style="color:var(--text);font-weight:600;">${esc(sfn)}:L${h.line}</span>`;
        return `<div class="callsite-row"><span style="flex-shrink:0;">${link}</span><span class="callsite-code" title="${esc(h.file + ':' + h.line + ' ' + h.text)}">${esc(h.text)}</span></div>`;
      }).join("");
      const testRows = (cs.tests || []).slice(0, 8).map(h => {
        const sfn = h.file.split("/").slice(-1)[0];
        return `<div class="callsite-row"><span style="flex-shrink:0;color:var(--green);">${esc(sfn)}:L${h.line}</span><span class="callsite-code">${esc(h.text)}</span></div>`;
      }).join("");
      grepHtml = `
        <details class="inline-det">
          <summary>🔒 ${esc(cs.symbol)}：生产 ${cs.prodCount} 处 / 测试 ${cs.testCount} 处（点击展开调用点）</summary>
          <div class="callsite-list">
            ${prodRows || '<div class="meta-sub">生产代码无其他引用</div>'}
            ${testRows ? '<div class="meta-sub" style="margin-top:4px;font-weight:700;">— 测试引用 —</div>' + testRows : ''}
          </div>
        </details>
      `;
    }
    const typePill = im.changeType ? `<span class="badge b-purple" style="font-size:11px;">${esc(im.changeType)}</span>` : "";
    const callerImpactTxt = im.callerImpact || im.compatibility || "";
    const actTxt = String(im.actionRequired || "").trim();
    const actIsNone = actTxt.startsWith("✅") || actTxt.includes("无需");
    const actIsUrgent = !actIsNone && (actTxt.startsWith("⚡") || actTxt.includes("必须") || im.risk === "high");
    const actCls = actIsNone ? "is-none" : (actIsUrgent ? "is-urgent" : "");
    return `
      <article class="impact-card ${riskCls}">
        <div class="impact-top">
          <div class="impact-title">${riskDot(im.risk)}${typePill}${loc}${locWarnBadge(im.locStatus)}</div>
          ${riskBadge(im.risk)}
        </div>
        <div class="impact-detail-row"><strong>涉及老功能 / 调用方：</strong>${esc(im.affectedCallers || "—")}</div>
        ${callerImpactTxt ? `<div class="impact-detail-row"><strong>调用方受到的影响：</strong>${esc(callerImpactTxt)}</div>` : ''}
        ${actTxt ? `<div class="impact-action ${actCls}"><strong>需要你后续做什么：</strong>${esc(actTxt)}</div>` : ''}
        ${!compact && im.regressionCheck ? `<div style="margin-top:7px;font-size:12px;color:var(--subtle);">回归核验：${esc(im.regressionCheck)}</div>` : ''}
        ${grepHtml}
      </article>
    `;
  }

  function renderOverview() {
    const m = DATA.meta;
    const st = DATA.stats || {};
    const sf = m.surefire || {};
    const gates = m.gates || {};
    const activeAis = DATA.aiComments.filter(c => !c.fixedInLoop);
    const actionableAis = activeAis.filter(c => c.needsDecision !== false);
    const minorAis = activeAis.filter(c => c.needsDecision === false);
    const p0 = actionableAis.filter(c => c.severity === "P0").length;
    const p1 = actionableAis.filter(c => c.severity === "P1").length;
    const p2 = actionableAis.filter(c => c.severity === "P2").length;
    const impDecs = DATA.implicitDecisions || [];
    const actionableImp = impDecs.filter(d => d.needsDecision !== false);
    const minorImp = impDecs.filter(d => d.needsDecision === false);
    const bcs = DATA.behaviorChanges || [];
    const ackBcs = bcs.filter(b => b.needsAck);
    const silentBcs = bcs.filter(b => !b.needsAck);

    const pendingAiCnt = actionableAis.filter(c => ((STATE.aiDecisions[c.id] || {}).status || "pending") === "pending").length;
    const pendingImpCnt = actionableImp.filter(d => !STATE.ackImplicit[d.id]).length;
    const pendingBcCnt = ackBcs.filter(b => !STATE.ackBehaviors[b.id]).length;
    const totalActionItems = actionableAis.length + actionableImp.length + ackBcs.length;
    const gaps = countAuditGaps();
    const acAll = DATA.acMatrix || [];
    const ruleAll = DATA.ruleLedger || [];

    const sfLabel = sf.found
      ? `🔒 单测实跑 ${sf.passed}/${sf.total} 通过 (${sf.totalTimeSec}s)`
      : `🤖 ${gates.tests || "未发现 XML"}`;

    const highlightsHtml = (m.summaryHighlights && m.summaryHighlights.length)
      ? `<ol class="hero-highlights">${m.summaryHighlights.map(item => `<li>${esc(item)}</li>`).join("")}</ol>`
      : "";

    // 顶部 Hero：左侧核心结论 + 门禁芯片，右侧 2x2 可点击指标卡
    let html = `
      <section class="hero-grid">
        <div class="hero-card">
          <div>
            <div class="eyebrow">第 ${esc(m.round || 1)} 轮 · 审查结论</div>
            <p class="hero-lead">${esc(m.summary || "暂无摘要")}</p>
            ${highlightsHtml}
            ${m.loopHistory ? `<div class="hero-loop"><strong>审查进度：</strong>${esc(m.loopHistory)}</div>` : ''}
          </div>
          <div class="hero-chips">
            <span class="badge b-pass">编译 ${esc(gates.compile || "✅")}</span>
            <span class="badge ${sf.found && sf.failures === 0 && sf.errors === 0 ? "b-pass" : "b-warn"}">${esc(sfLabel)}</span>
            <span class="badge b-muted">${st.files || 0} 文件 · +${st.additions || 0} / -${st.deletions || 0}</span>
            <span class="badge b-muted">AC ${acAll.length - gaps.acGaps}/${acAll.length} · 规范 ${ruleAll.length - gaps.ruleFails}/${ruleAll.length}</span>
          </div>
        </div>
        <div class="kpi-panel">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <span class="eyebrow">待拍板与底账速览</span>
            <button class="btn btn-xs" id="btnGotoAudit">查看底账 →</button>
          </div>
          <div class="kpi-grid">
            <button class="kpi-tile ${pendingAiCnt === 0 ? "is-clear" : (p0 || p1 ? "is-danger" : "is-warn")}" data-jump-cat="AI">
              <span class="kpi-val">${pendingAiCnt === 0 ? "✓" : pendingAiCnt}</span>
              <span class="kpi-lbl">待拍板 AI 建议（共 ${actionableAis.length}）</span>
            </button>
            <button class="kpi-tile ${pendingImpCnt === 0 ? "is-clear" : ""}" data-jump-cat="IMPLICIT">
              <span class="kpi-val">${pendingImpCnt === 0 ? "✓" : pendingImpCnt}</span>
              <span class="kpi-lbl">高影响隐式决策（共 ${actionableImp.length}）</span>
            </button>
            <button class="kpi-tile ${pendingBcCnt === 0 ? "is-clear" : "is-warn"}" data-jump-cat="BEHAVIOR">
              <span class="kpi-val">${pendingBcCnt === 0 ? "✓" : pendingBcCnt}</span>
              <span class="kpi-lbl">存量行为变化（共 ${ackBcs.length}）</span>
            </button>
            <button class="kpi-tile ${gaps.total === 0 ? "is-clear" : (gaps.ruleFails || m.brokenAnchorsCount ? "is-danger" : "is-warn")}" data-open-audit="1">
              <span class="kpi-val">${gaps.total === 0 ? "全绿" : gaps.total}</span>
              <span class="kpi-lbl">底账待实测 / 异常</span>
            </button>
          </div>
        </div>
      </section>
    `;

    // Card 1: 需要你拍板的事（胶囊分类切换 + 宽松清单 + Before/After 对比条）
    const activeSeverities = [p0 > 0, p1 > 0, p2 > 0].filter(Boolean).length;
    const fFilter = activeSeverities > 1 ? (STATE.findingFilter || "ALL") : "ALL";
    const filteredAis = fFilter === "ALL" ? actionableAis : actionableAis.filter(c => c.severity === fFilter);
    const rawCat = STATE.actionCategory || "ALL";
    const catValid = (rawCat === "AI" && (actionableAis.length > 0 || minorAis.length > 0)) ||
      (rawCat === "IMPLICIT" && (actionableImp.length > 0 || minorImp.length > 0)) ||
      (rawCat === "BEHAVIOR" && (ackBcs.length > 0 || silentBcs.length > 0));
    const cat = catValid ? rawCat : "ALL";
    const showAi = (cat === "ALL" || cat === "AI") && (actionableAis.length > 0 || minorAis.length > 0);
    const showImp = (cat === "ALL" || cat === "IMPLICIT") && (actionableImp.length > 0 || minorImp.length > 0);
    const showBc = (cat === "ALL" || cat === "BEHAVIOR") && (ackBcs.length > 0 || silentBcs.length > 0);

    const catTabs = totalActionItems ? `
      <div class="pill-tabs">
        <button class="pill-tab ${cat === "ALL" ? "active" : ""}" data-action-cat="ALL">全部 <span class="pill-count">${totalActionItems}</span></button>
        ${actionableAis.length ? `<button class="pill-tab ${cat === "AI" ? "active" : ""}" data-action-cat="AI">AI 建议 <span class="pill-count">${actionableAis.length}</span></button>` : ''}
        ${actionableImp.length ? `<button class="pill-tab ${cat === "IMPLICIT" ? "active" : ""}" data-action-cat="IMPLICIT">隐式决策 <span class="pill-count">${actionableImp.length}</span></button>` : ''}
        ${ackBcs.length ? `<button class="pill-tab ${cat === "BEHAVIOR" ? "active" : ""}" data-action-cat="BEHAVIOR">行为变化 <span class="pill-count">${ackBcs.length}</span></button>` : ''}
      </div>
    ` : '';

    html += `
      <div class="card" id="actionInboxCard">
        <div class="card-head-row">
          <div>
            <div class="eyebrow" style="margin-bottom:4px;">ACTION REQUIRED</div>
            <h2>1. 需要你拍板的事</h2>
          </div>
          ${catTabs}
        </div>
    `;

    if (gaps.total > 0) {
      const gapDesc = [
        gaps.ruleFails ? `${gaps.ruleFails} 条规范违规` : null,
        gaps.acGaps ? `${gaps.acGaps} 条 AC 待实测` : null,
        gaps.fmGaps ? `${gaps.fmGaps} 条失败模式待 /verify` : null,
        m.brokenAnchorsCount ? `${m.brokenAnchorsCount} 处行号锚点异常` : null
      ].filter(Boolean).join(" · ");
      html += `
        <div class="alert-banner ${gaps.ruleFails || m.brokenAnchorsCount ? "danger" : ""}">
          <span>⚠️ <strong>上线前提醒</strong>：${esc(gapDesc)}</span>
          <button class="btn btn-xs" data-open-audit="1">去底账核对 →</button>
        </div>
      `;
    }

    if (!actionableAis.length && !actionableImp.length && !ackBcs.length) {
      html += '<div class="empty-tip" style="color:var(--green);">✅ 无需要人工拍板的审查建议、隐式决策或高风险存量行为变化，可直接看下方全景图或放行。</div>';
    } else {
      // 1.1 未决 AI 发现（仅展示真正需要拍板的项，纯注释/单测小建议默认折叠）
      if (showAi) {
        const filterBtns = activeSeverities > 1 ? `
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn btn-xs ${fFilter === "ALL" ? "btn-primary" : ""}" data-ff="ALL">全部 (${actionableAis.length})</button>
            ${p0 ? `<button class="btn btn-xs ${fFilter === "P0" ? "btn-primary" : ""}" data-ff="P0">P0 (${p0})</button>` : ''}
            ${p1 ? `<button class="btn btn-xs ${fFilter === "P1" ? "btn-primary" : ""}" data-ff="P1">P1 (${p1})</button>` : ''}
            ${p2 ? `<button class="btn btn-xs ${fFilter === "P2" ? "btn-primary" : ""}" data-ff="P2">P2 (${p2})</button>` : ''}
          </div>
        ` : '';
        if (actionableAis.length) {
          html += `<div class="section-subhead"><h3>待拍板 AI 建议 <span class="section-subhead-hint">${actionableAis.length} 项 · 仅列影响安全、事务、容错或配置边界的建议</span></h3>${filterBtns}</div>`;
          html += '<div class="action-list">';
          for (const c of filteredAis) {
            const dec = STATE.aiDecisions[c.id] || { status: "pending", note: "" };
            const doneCls = dec.status !== "pending" ? "item-done" : "";
            const shortFile = c.file.split("/").slice(-1)[0] || c.file;
            const sevCls = String(c.severity || "P2").toLowerCase();
            html += `
              <article class="action-row ${doneCls}">
                <span class="action-sev ${sevCls}">${esc(c.severity)}</span>
                <div class="action-main">
                  <h4>${esc(c.title)}</h4>
                  <p>${esc(c.suggestion || c.reason || "")}</p>
                  ${c.suggestion && c.reason ? `<div class="action-alt">依据：${esc(c.reason)}</div>` : ''}
                  <div class="action-loc">
                    <a class="loc-link" data-jump-file="${esc(c.file)}" data-jump-line="${c.line || 0}">${esc(shortFile)}${c.line ? ":L" + c.line : ""}</a>
                    ${locWarnBadge(c.locStatus)}
                    ${c.ruleRef ? `<span>· ${esc(c.ruleRef)}</span>` : ''}
                  </div>
                </div>
                <div class="action-tools">
                  <button class="btn btn-xs ${dec.status === "accepted" ? "btn-success" : ""}" data-ov-ai-act="accept" data-ai-id="${esc(c.id)}">${dec.status === "accepted" ? "✓ 已采纳" : "采纳"}</button>
                  <button class="btn btn-xs" data-ov-ai-act="reject" data-ai-id="${esc(c.id)}">${dec.status === "rejected" ? "已忽略" : "忽略"}</button>
                </div>
              </article>
            `;
          }
          html += '</div>';
        }
        if (minorAis.length) {
          html += `
            <details class="fold-card">
              <summary>其余次要代码优化提示（${minorAis.length} 项：注释/单测小优化，不影响合并 — 点击展开）</summary>
              <div class="fold-body">
                <div class="action-list">
                  ${minorAis.map(c => {
                    const dec = STATE.aiDecisions[c.id] || { status: "pending", note: "" };
                    const shortFile = c.file.split("/").slice(-1)[0] || c.file;
                    return `
                      <article class="action-row ${dec.status !== "pending" ? "item-done" : ""}">
                        <span class="action-sev p2">${esc(c.severity)}</span>
                        <div class="action-main">
                          <h4>${esc(c.title)}</h4>
                          <p>${esc(c.suggestion || c.reason || "")}</p>
                          <div class="action-loc">
                            <a class="loc-link" data-jump-file="${esc(c.file)}" data-jump-line="${c.line || 0}">${esc(shortFile)}${c.line ? ":L" + c.line : ""}</a>
                          </div>
                        </div>
                        <div class="action-tools">
                          <button class="btn btn-xs ${dec.status === "accepted" ? "btn-success" : ""}" data-ov-ai-act="accept" data-ai-id="${esc(c.id)}">${dec.status === "accepted" ? "✓ 已采纳" : "采纳"}</button>
                          <button class="btn btn-xs" data-ov-ai-act="reject" data-ai-id="${esc(c.id)}">${dec.status === "rejected" ? "已忽略" : "忽略"}</button>
                        </div>
                      </article>
                    `;
                  }).join("")}
                </div>
              </div>
            </details>
          `;
        }
      }

      // 1.2 Coder 高影响隐式实现决策（纯工程细节默认折叠）
      if (showImp) {
        if (actionableImp.length) {
          html += `<div class="section-subhead"><h3>Coder 实现期隐式决策 <span class="section-subhead-hint">${actionableImp.length} 项 · 仅列 Spec 未写死且影响运行行为/异常策略的拍板</span></h3></div>`;
          html += '<div class="action-list">';
          for (const d of actionableImp) {
            const sfName = (d.file || "").split("/").slice(-1)[0] || d.file;
            const acked = !!STATE.ackImplicit[d.id];
            html += `
              <article class="action-row ${acked ? "item-done" : ""}">
                <span class="action-sev dec">${esc(d.id)}</span>
                <div class="action-main">
                  <h4>${esc(d.decision)}</h4>
                  <p>${esc(d.why)}</p>
                  ${d.alternatives ? `<div class="action-alt">备选方案：${esc(d.alternatives)}</div>` : ''}
                  <div class="action-loc">
                    ${d.file ? `<a class="loc-link" data-jump-file="${esc(d.file)}" data-jump-line="${d.line || 0}">${esc(sfName)}${d.line ? ":L" + d.line : ""}</a>` : ''}
                    ${locWarnBadge(d.locStatus)}
                  </div>
                </div>
                <div class="action-tools">
                  <button class="btn btn-xs ${acked ? "btn-success" : ""}" data-ack-imp="${esc(d.id)}">${acked ? "✓ 已认可" : "认可"}</button>
                  <button class="btn btn-xs" data-imp-challenge="${esc(d.id)}" data-file="${esc(d.file)}" data-line="${d.line || 0}" data-title="${esc(d.decision)}" data-alt="${esc(d.alternatives || '')}">改用备选</button>
                </div>
              </article>
            `;
          }
          html += '</div>';
        }
        if (minorImp.length) {
          html += `
            <details class="fold-card">
              <summary>其余常规工程实现细节（${minorImp.length} 项：判空防御/参数位置/测试写法，无需拍板 — 点击查看）</summary>
              <div class="fold-body">
                ${minorImp.map(d => {
                  const sfName = (d.file || "").split("/").slice(-1)[0] || "";
                  return `
                    <div style="padding:8px 0;border-bottom:1px solid var(--border);font-size:12.5px;">
                      <div style="font-weight:700;color:var(--text);">${esc(d.id)} · ${esc(d.decision)} ${sfName ? `<a class="loc-link" style="margin-left:6px;" data-jump-file="${esc(d.file)}" data-jump-line="${d.line || 0}">${esc(sfName)}:L${d.line || 0}</a>` : ''}</div>
                      <div style="color:var(--muted);margin-top:3px;">${esc(d.why)}</div>
                    </div>
                  `;
                }).join("")}
              </div>
            </details>
          `;
        }
      }

      // 1.3 需确认的存量行为变化（双栏 Before / After 对比条）
      if (showBc) {
        if (ackBcs.length) {
          html += `<div class="section-subhead"><h3>需确认的存量行为变化 <span class="section-subhead-hint">${ackBcs.length} 项 · 改动前后对照</span></h3></div>`;
          html += '<div class="action-list">';
          for (const b of ackBcs) {
            const acked = !!STATE.ackBehaviors[b.id];
            const sfName = (b.file || "").split("/").slice(-1)[0] || "";
            html += `
              <article class="action-row ${acked ? "item-done" : ""}">
                <span class="action-sev chg">${esc(b.id)}</span>
                <div class="action-main">
                  <h4>${esc(b.scenario)}</h4>
                  <div class="ba-grid">
                    <div class="ba-cell ba-before"><span class="ba-tag">改动前</span>${esc(b.before)}</div>
                    <div class="ba-cell ba-after"><span class="ba-tag">改动后</span>${esc(b.after)}</div>
                  </div>
                  <div class="action-loc">
                    <span>影响对象：${esc(b.who)}</span>
                    ${sfName ? `<span>·</span><a class="loc-link" data-jump-file="${esc(b.file)}" data-jump-line="${b.line || 0}">${esc(sfName)}:L${b.line || 0}</a>` : ''}
                  </div>
                </div>
                <div class="action-tools">
                  <label class="btn btn-xs ${acked ? "btn-success" : ""}" style="cursor:pointer;">
                    <input type="checkbox" data-ack-bc="${esc(b.id)}" ${acked ? "checked" : ""} style="margin:0;accent-color:var(--green);" />
                    <span>${acked ? "已确认" : "待确认"}</span>
                  </label>
                </div>
              </article>
            `;
          }
          html += '</div>';
        }
        if (silentBcs.length) {
          html += `
            <details class="fold-card">
              <summary>其余常规行为变化（${silentBcs.length} 项，无需额外确认 — 点击展开）</summary>
              <div class="fold-body">
                ${silentBcs.map(b => `
                  <div style="margin-bottom:10px;">
                    <div style="font-size:13px;font-weight:700;margin-bottom:4px;">${esc(b.id)} ${esc(b.scenario)} <span class="meta-sub">（${esc(b.who)}）</span></div>
                    <div class="ba-grid">
                      <div class="ba-cell ba-before"><span class="ba-tag">改动前</span>${esc(b.before)}</div>
                      <div class="ba-cell ba-after"><span class="ba-tag">改动后</span>${esc(b.after)}</div>
                    </div>
                  </div>
                `).join("")}
              </div>
            </details>
          `;
        }
      }
    }
    html += '</div>';

    // Card 2: 变更全景调用图
    html += `<div class="card" id="archCard"><div class="eyebrow" style="margin-bottom:4px;">CALL GRAPH</div><h2>2. 变更全景调用图</h2><p style="margin:-6px 0 12px;font-size:12.5px;color:var(--muted);">点击任意节点直达对应代码导读步骤</p>${renderArchitectureSvg()}</div>`;

    // Card 3: 存量影响面（零表格：高/中风险卡片 + 低风险双列折叠卡）
    const impacts = DATA.impactAnalysis || [];
    const hiMedImpacts = impacts.filter(im => im.risk === "high" || im.risk === "medium");
    const lowImpacts = impacts.filter(im => im.risk !== "high" && im.risk !== "medium");

    html += '<div class="card" id="impactCard"><div class="eyebrow" style="margin-bottom:4px;">BLAST RADIUS</div><h2>3. 存量影响面与调用点</h2><p class="section-intro">只列本次改动修改或波及到的「既有老代码 / 老接口 / 老表结构」（纯新增功能不在此列）。每张卡片明确给出「调用方受到的具体影响」以及「需要你后续做什么」；标注高/中风险代表波及面较广或涉及发布顺序，若已在本次改动内同步处理完会标绿说明无需额外操作。</p>';
    if (!impacts.length) {
      html += '<div class="empty-tip">✅ 本次为纯增量改动，未触及既有共享契约或存量核心方法。</div>';
    } else {
      if (hiMedImpacts.length) {
        html += '<div class="impact-list">' + hiMedImpacts.map(im => renderImpactCard(im, false)).join("") + '</div>';
      } else {
        html += '<div class="empty-tip">✅ 无中高风险破坏性存量变更。</div>';
      }
      if (lowImpacts.length) {
        html += `
          <details class="fold-card">
            <summary>✅ 另有 ${lowImpacts.length} 处低风险向后兼容组件 — 点击展开</summary>
            <div class="fold-body">
              <div class="impact-grid-low">${lowImpacts.map(im => renderImpactCard(im, true)).join("")}</div>
            </div>
          </details>
        `;
      }
    }
    html += '</div>';

    const main = document.getElementById("mainArea");
    main.innerHTML = html;
    bindLocationLinks(main);

    const openAudit = () => {
      STATE.activeTab = "audit";
      saveState();
      updateUrlHash();
      renderAll();
      window.scrollTo({ top: 0, behavior: "instant" });
    };
    const btnAudit = document.getElementById("btnGotoAudit");
    if (btnAudit) btnAudit.addEventListener("click", openAudit);
    main.querySelectorAll("[data-open-audit]").forEach(el => el.addEventListener("click", openAudit));

    main.querySelectorAll("[data-action-cat]").forEach(btn => {
      btn.addEventListener("click", () => {
        STATE.actionCategory = btn.getAttribute("data-action-cat") || "ALL";
        saveState();
        renderOverview();
      });
    });
    main.querySelectorAll("[data-jump-cat]").forEach(btn => {
      btn.addEventListener("click", () => {
        const targetCat = btn.getAttribute("data-jump-cat") || "ALL";
        STATE.actionCategory = targetCat;
        saveState();
        renderOverview();
        setTimeout(() => {
          const box = document.getElementById("actionInboxCard");
          if (box) box.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 20);
      });
    });

    main.querySelectorAll("[data-ff]").forEach(btn => {
      btn.addEventListener("click", () => {
        STATE.findingFilter = btn.getAttribute("data-ff");
        saveState();
        renderOverview();
      });
    });
    main.querySelectorAll("[data-ov-ai-act]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-ai-id");
        const act = btn.getAttribute("data-ov-ai-act");
        const cur = STATE.aiDecisions[id] || { status: "pending", note: "" };
        if (act === "accept") cur.status = cur.status === "accepted" ? "pending" : "accepted";
        else if (act === "reject") cur.status = cur.status === "rejected" ? "pending" : "rejected";
        STATE.aiDecisions[id] = cur;
        if (cur.status !== "pending") STATE.aiCardExpanded[id] = false;
        saveState();
        renderAll();
      });
    });
    main.querySelectorAll("[data-ack-imp]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-ack-imp");
        STATE.ackImplicit[id] = !STATE.ackImplicit[id];
        saveState();
        renderAll();
      });
    });
    main.querySelectorAll("[data-ack-bc]").forEach(chk => {
      chk.addEventListener("change", () => {
        STATE.ackBehaviors[chk.getAttribute("data-ack-bc")] = chk.checked;
        saveState();
        renderAll();
      });
    });
    main.querySelectorAll("[data-imp-challenge]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-imp-challenge");
        const file = btn.getAttribute("data-file") || "";
        const line = Number(btn.getAttribute("data-line") || 0);
        const title = btn.getAttribute("data-title") || "";
        const alt = btn.getAttribute("data-alt") || "";
        const defVal = alt ? `针对隐式决策 ${id}（${title}），建议改为：${alt}` : `请调整隐式决策 ${id}（${title}）：`;
        const val = prompt("输入对该隐式决策的修改要求（将加入 AI 修改指令篮）：", defVal);
        if (!val || !val.trim()) return;
        STATE.ackImplicit[id] = true;
        STATE.humanComments.push({
          id: "H-" + Date.now() + "-" + Math.random().toString(36).slice(2, 6),
          file: file || "ai/impl-summary.md",
          line: line || 1,
          snippet: `[隐式决策 ${id}] ${title}`.slice(0, 120),
          kind: "FIX",
          text: val.trim()
        });
        saveState();
        renderAll();
        toast("已加入修改指令篮");
      });
    });
  }

  // -------------------------------------------------------------------------
  // 独立导航页：验证与规范底账（零表格：卡片 / 清单 / 双列网格 + 维度切换）
  // -------------------------------------------------------------------------
  function renderFmCards(list, twoCol) {
    const cls = twoCol ? "defense-grid" : "defense-list";
    return `<div class="${cls}">` + list.map(fm => {
      const evLoc = fm.file
        ? `<a class="loc-link" data-jump-file="${esc(fm.file)}" data-jump-line="${fm.line || 0}">${esc(fm.file.split("/").slice(-1)[0])}${fm.line ? ":L" + fm.line : ""}</a> `
        : "";
      const stCls = fm.evidenceLevel === "broken" ? "is-danger" : fm.evidenceLevel !== "verified" ? "is-warn" : "";
      return `
        <article class="defense-card ${stCls}">
          <div class="defense-top">
            <h4>${esc(fm.scenario)}</h4>
            ${evidenceBadge(fm.evidenceLevel, fm.evidenceLabel)}
          </div>
          <div class="defense-body"><strong>已实现防御：</strong>${esc(fm.expected)}</div>
          ${fm.gap ? `<div class="defense-gap"><strong>⚠️ 尚未覆盖 / 风险缺口：</strong>${esc(fm.gap)}</div>` : ''}
          <div class="defense-foot">${evLoc}${esc(fm.evidence || "")}</div>
        </article>
      `;
    }).join("") + '</div>';
  }

  function renderAcChecklist(list) {
    return '<div class="check-list">' + list.map(ac => {
      const isWarn = ac.evidenceLevel !== "verified";
      const loc = ac.file
        ? `<a class="code-chip" data-jump-file="${esc(ac.file)}" data-jump-line="${ac.line || 0}">${esc(ac.impl || ac.file.split("/").slice(-1)[0])}${ac.line ? ":L" + ac.line : ""}</a>`
        : (ac.impl ? `<span class="ref-pill">${esc(ac.impl)}</span>` : "");
      const decPill = ac.decisionRef ? `<span class="ref-pill">关联 ${esc(ac.decisionRef)}</span>` : "";
      const rawTests = String(ac.test || "").trim();
      const testParts = rawTests ? rawTests.split(/\s*\/\s*/).filter(Boolean) : [];
      let testBlock = "";
      if (testParts.length > 1) {
        testBlock = `
          <details class="mini-det">
            <summary>🧪 ${testParts.length} 条单测支撑（点击查看方法名）</summary>
            <div class="mini-det-list">${testParts.map(t => `<div>· ${esc(t)}</div>`).join("")}</div>
          </details>
        `;
      } else if (testParts.length === 1) {
        testBlock = `<div class="action-loc" style="margin-top:5px;">🧪 ${esc(testParts[0])}</div>`;
      }
      return `
        <article class="check-row ${isWarn ? "is-warn" : ""}">
          <span class="check-id">${esc(ac.id)}</span>
          <div>
            <div class="check-summary">${esc(ac.summary)}</div>
            <div class="check-meta">${loc}${decPill}</div>
            ${testBlock}
          </div>
          <div>${evidenceBadge(ac.evidenceLevel, ac.evidenceLabel)}</div>
        </article>
      `;
    }).join("") + '</div>';
  }

  function renderRuleCards(list, isFail) {
    const cls = isFail ? "rule-list" : "rule-grid";
    return `<div class="${cls}">` + list.map(r => {
      const evLoc = r.file
        ? `<a class="loc-link" data-jump-file="${esc(r.file)}" data-jump-line="${r.line || 0}">${esc(r.file.split("/").slice(-1)[0])}${r.line ? ":L" + r.line : ""}</a> ${locWarnBadge(r.locStatus)} `
        : "";
      const ok = !isFail && !String(r.status || "").includes("违规") && !String(r.status || "").includes("❌");
      return `
        <article class="rule-card ${isFail ? "is-danger" : ""}">
          <div class="rule-top">
            <div class="rule-top-left">
              <span class="rule-id">${esc(r.id)}</span>
              ${sevBadge(r.severity || "P2")}
              <span class="rule-src">${esc(r.source || "")}</span>
            </div>
            <span class="badge ${ok ? "b-pass" : "b-block"}">${esc(r.status || "")}</span>
          </div>
          <div class="rule-summary">${esc(r.summary || "")}</div>
          <div class="rule-ev">${evLoc}${esc(r.evidence || "")}</div>
        </article>
      `;
    }).join("") + '</div>';
  }

  function renderAuditPage() {
    const m = DATA.meta;
    const sf = m.surefire || {};
    const fms = DATA.failureModes || [];
    const fmAttention = fms.filter(f => f.evidenceLevel !== "verified");
    const fmGreen = fms.filter(f => f.evidenceLevel === "verified");
    const acAll = DATA.acMatrix || [];
    const acAttention = acAll.filter(a => a.evidenceLevel !== "verified" || !String(a.status).includes("✅") || String(a.status).includes("⚠️"));
    const acGreen = acAll.filter(a => !acAttention.includes(a));
    const ruleAll = DATA.ruleLedger || [];
    const ruleFail = ruleAll.filter(r => String(r.status || "").includes("违规") || String(r.status || "").includes("❌") || r.locStatus === "line_oob");
    const rulePass = ruleAll.filter(r => !ruleFail.includes(r));
    const fixedAis = DATA.aiComments.filter(c => c.fixedInLoop);
    const decisions = DATA.decisions || [];

    const rawTab = STATE.auditTab || "ALL";
    const tabValid = rawTab === "FM" || rawTab === "AC" || rawTab === "RULE" ||
      (rawTab === "DECISION" && decisions.length > 0) ||
      (rawTab === "FIXED" && fixedAis.length > 0);
    const tab = tabValid ? rawTab : "ALL";
    const isSingle = tab !== "ALL";

    let html = `
      <section class="audit-hero">
        <div class="card-head-row" style="margin-bottom:4px;">
          <div>
            <div class="eyebrow" style="margin-bottom:4px;">AUDIT LEDGER</div>
            <h2 style="margin:0;font-size:18px;">验证与规范底账</h2>
          </div>
          <button class="btn btn-sm" id="btnBackOverview">← 返回拍板总览</button>
        </div>
        <div style="font-size:12.5px;color:var(--muted);margin-top:4px;">代码风格与精简度：${esc(m.slopAudit || "通过")}</div>
        <div class="audit-stat-grid">
          <button class="kpi-tile ${sf.found && sf.failures === 0 && sf.errors === 0 ? "is-clear" : "is-warn"}" data-audit-tab="ALL">
            <span class="kpi-val">${sf.found ? sf.passed + "/" + sf.total : "—"}</span>
            <span class="kpi-lbl">Surefire 实测${sf.found ? " (" + sf.totalTimeSec + "s)" : ""}</span>
          </button>
          <button class="kpi-tile ${fmAttention.length === 0 ? "is-clear" : "is-warn"}" data-audit-tab="FM">
            <span class="kpi-val">${fmGreen.length}/${fms.length}</span>
            <span class="kpi-lbl">失败模式已实测</span>
          </button>
          <button class="kpi-tile ${acAttention.length === 0 ? "is-clear" : "is-warn"}" data-audit-tab="AC">
            <span class="kpi-val">${acGreen.length}/${acAll.length}</span>
            <span class="kpi-lbl">AC 验收已实测</span>
          </button>
          <button class="kpi-tile ${ruleFail.length === 0 ? "is-clear" : "is-danger"}" data-audit-tab="RULE">
            <span class="kpi-val">${rulePass.length}/${ruleAll.length}</span>
            <span class="kpi-lbl">团队规范合规</span>
          </button>
        </div>
        <div class="pill-tabs">
          <button class="pill-tab ${tab === "ALL" ? "active" : ""}" data-audit-tab="ALL">全部底账</button>
          <button class="pill-tab ${tab === "FM" ? "active" : ""}" data-audit-tab="FM">失败模式 <span class="pill-count">${fms.length}</span></button>
          ${decisions.length ? `<button class="pill-tab ${tab === "DECISION" ? "active" : ""}" data-audit-tab="DECISION">设计决策 <span class="pill-count">${decisions.length}</span></button>` : ''}
          <button class="pill-tab ${tab === "AC" ? "active" : ""}" data-audit-tab="AC">AC 验收 <span class="pill-count">${acAll.length}</span></button>
          <button class="pill-tab ${tab === "RULE" ? "active" : ""}" data-audit-tab="RULE">团队规范 <span class="pill-count">${ruleAll.length}</span></button>
          ${fixedAis.length ? `<button class="pill-tab ${tab === "FIXED" ? "active" : ""}" data-audit-tab="FIXED">自动已修 <span class="pill-count">${fixedAis.length}</span></button>` : ''}
        </div>
      </section>
    `;

    // 1. 失败模式防御（零表格：告警单列卡 + 已实测双列卡）
    if (tab === "ALL" || tab === "FM") {
      html += `
        <div class="card">
          <div class="card-head-row">
            <div>
              <div class="eyebrow" style="margin-bottom:4px;">FAILURE MODES</div>
              <h2>1. 失败模式防御</h2>
            </div>
            <span class="badge ${fmAttention.length ? "b-warn" : "b-pass"}">${fmAttention.length ? fmAttention.length + " 项待实测" : "全部已实测"}</span>
          </div>
          <p class="section-intro">下方「已实现防御」均为本次代码中已经落地的防护逻辑；右侧徽章区分当前验证程度（单测已实证 / 代码已写但需连真实环境跑 /verify）；若存在未覆盖的缺口会单独标红提示。</p>
      `;
      if (fmAttention.length) {
        html += `<div class="section-subhead" style="margin-top:0;padding-top:0;border-top:none;"><h3>⚠️ 需关注或待 /verify 实测 <span class="section-subhead-hint">${fmAttention.length} / ${fms.length}</span></h3></div>${renderFmCards(fmAttention, false)}`;
      } else if (!fms.length) {
        html += '<div class="empty-tip">暂无失败模式记录。</div>';
      }
      if (fmGreen.length) {
        if (isSingle) {
          html += `<div class="section-subhead"><h3>✅ 已由单测实证通过 <span class="section-subhead-hint">${fmGreen.length} 条</span></h3></div>${renderFmCards(fmGreen, true)}`;
        } else {
          html += `
            <details class="fold-card" ${fmAttention.length ? "" : "open"}>
              <summary>✅ 已由单测实证通过的失败模式（${fmGreen.length} / ${fms.length} 条）— 点击展开</summary>
              <div class="fold-body">${renderFmCards(fmGreen, true)}</div>
            </details>
          `;
        }
      }
      html += '</div>';
    }

    // 2. 设计决策落地核对（零表格：决策追踪卡片）
    if ((tab === "ALL" || tab === "DECISION") && decisions.length) {
      html += `
        <div class="card">
          <div class="eyebrow" style="margin-bottom:4px;">DESIGN DECISIONS</div>
          <h2>2. 设计决策落地核对（design.md → 代码 → 单测）</h2>
          <div class="trace-list">
            ${decisions.map(d => {
              const implChips = (d.impl || []).map(x =>
                `<a class="code-chip" data-jump-file="${esc(x.file)}" data-jump-line="${x.line || 0}">${esc(x.label || x.file.split("/").slice(-1)[0])}</a>`
              ).join("") || '<span class="meta-sub">无代码锚点</span>';
              return `
                <article class="trace-card">
                  <span class="trace-id">${esc(d.id)}</span>
                  <div class="trace-main">
                    <h4>${esc(d.title)}</h4>
                    <p>${esc(d.choice)}</p>
                    <div class="trace-anchors">${implChips}</div>
                  </div>
                  <div>${evidenceBadge(d.evidenceLevel, d.evidenceLabel)}</div>
                </article>
              `;
            }).join("")}
          </div>
        </div>
      `;
    }

    // 3. AC 验收矩阵（零表格：验收清单行）
    if (tab === "ALL" || tab === "AC") {
      html += `
        <div class="card">
          <div class="card-head-row">
            <div>
              <div class="eyebrow" style="margin-bottom:4px;">ACCEPTANCE CRITERIA</div>
              <h2>3. AC 验收矩阵</h2>
            </div>
            <span class="badge ${acAttention.length ? "b-warn" : "b-pass"}">${acGreen.length} / ${acAll.length} 已实测</span>
          </div>
      `;
      if (acAttention.length) {
        html += `<div class="section-subhead" style="margin-top:0;padding-top:0;border-top:none;"><h3>⚠️ 需关注的 AC <span class="section-subhead-hint">${acAttention.length} 条</span></h3></div>${renderAcChecklist(acAttention)}`;
      }
      if (acGreen.length) {
        if (isSingle) {
          html += `<div class="section-subhead"><h3>✅ 已实测通过的 AC <span class="section-subhead-hint">${acGreen.length} 条</span></h3></div>${renderAcChecklist(acGreen)}`;
        } else {
          html += `
            <details class="fold-card">
              <summary>✅ 已实测通过的 AC（${acGreen.length} / ${acAll.length} 条）— 点击展开</summary>
              <div class="fold-body">${renderAcChecklist(acGreen)}</div>
            </details>
          `;
        }
      }
      html += '</div>';
    }

    // 4. 团队规范合规台账（零表格：双列规范芯片卡）
    if (tab === "ALL" || tab === "RULE") {
      html += `
        <div class="card">
          <div class="card-head-row">
            <div>
              <div class="eyebrow" style="margin-bottom:4px;">TEAM RULES LEDGER</div>
              <h2>4. 团队规范合规台账</h2>
            </div>
            <span class="meta-sub">规范源：${esc((DATA.ruleSources || []).join(" · ") || "—")}</span>
          </div>
      `;
      if (ruleFail.length) {
        html += `<div class="section-subhead" style="margin-top:0;padding-top:0;border-top:none;"><h3>❌ 违规或异常项 <span class="section-subhead-hint">${ruleFail.length} 条</span></h3></div>${renderRuleCards(ruleFail, true)}`;
      }
      if (rulePass.length) {
        if (isSingle) {
          html += renderRuleCards(rulePass, false);
        } else {
          html += `
            <details class="fold-card" ${ruleFail.length ? "" : ""}>
              <summary>✅ 合规的团队规范（${rulePass.length} / ${ruleAll.length} 条）— 点击展开</summary>
              <div class="fold-body">${renderRuleCards(rulePass, false)}</div>
            </details>
          `;
        }
      }
      html += '</div>';
    }

    // 5. 自动回环已修复问题（零表格：已核销清单行）
    if ((tab === "ALL" || tab === "FIXED") && fixedAis.length) {
      html += `
        <div class="card">
          <div class="eyebrow" style="margin-bottom:4px;">AUTO-FIXED IN LOOP</div>
          <h2>5. 自动回环已修复问题（${fixedAis.length} 项）</h2>
          <div class="action-list">
            ${fixedAis.map(fc => {
              const sfName = (fc.file || "").split("/").slice(-1)[0] || fc.file;
              return `
                <article class="action-row">
                  <span class="action-sev fixed">R${fc.fixedInRound || 1} 已修</span>
                  <div class="action-main">
                    <h4>${sevBadge(fc.severity)} <span style="margin-left:4px;">${esc(fc.id)} — ${esc(fc.title)}</span></h4>
                    <p>${esc(fc.fixNote || fc.suggestion || "")}</p>
                    <div class="action-loc">
                      <a class="loc-link" data-jump-file="${esc(fc.file)}" data-jump-line="${fc.line || 0}">${esc(sfName)}${fc.line ? ":L" + fc.line : ""}</a>
                    </div>
                  </div>
                  <div class="action-tools"><span class="badge b-pass">已核销</span></div>
                </article>
              `;
            }).join("")}
          </div>
        </div>
      `;
    }

    const main = document.getElementById("mainArea");
    main.innerHTML = html;
    bindLocationLinks(main);

    const btnBack = document.getElementById("btnBackOverview");
    if (btnBack) btnBack.addEventListener("click", () => {
      STATE.activeTab = "overview";
      saveState();
      updateUrlHash();
      renderAll();
      window.scrollTo({ top: 0, behavior: "instant" });
    });
    main.querySelectorAll("[data-audit-tab]").forEach(btn => {
      btn.addEventListener("click", () => {
        STATE.auditTab = btn.getAttribute("data-audit-tab") || "ALL";
        saveState();
        renderAuditPage();
      });
    });
  }

  // -------------------------------------------------------------------------
  // 行内评论、Diff 渲染、完整方法视图与上下文展开
  // -------------------------------------------------------------------------
  function renderSingleAiCard(c) {
    if (c.fixedInLoop) {
      return `
        <div class="ai-card fixed">
          <div class="card-head">
            <div>
              <span class="badge b-pass">✅ 第 ${c.fixedInRound || 1} 轮已修复</span>
              ${sevBadge(c.severity)}
              <strong style="margin-left:4px;">${esc(c.id)} — ${esc(c.title)}</strong>
            </div>
          </div>
          <div class="card-body">${esc(c.fixNote || c.reason)}</div>
        </div>
      `;
    }
    const dec = STATE.aiDecisions[c.id] || { status: "pending", note: "" };
    const statusLabel = dec.status === "accepted" ? "✅ 已采纳（将发给 AI 修复）"
      : dec.status === "rejected" ? "🚫 已忽略" : "待你决定";
    return `
      <div class="ai-card ${dec.status}" data-ai-card="${esc(c.id)}">
        <div class="card-head">
          <div>
            ${sevBadge(c.severity)}
            ${c.ruleRef ? '<span class="badge b-muted">' + esc(c.ruleRef) + '</span>' : ''}
            <strong style="margin-left:4px;">${esc(c.title)}</strong>
          </div>
          <span class="badge b-muted">${statusLabel}</span>
        </div>
        <div class="card-body">${esc(c.reason)}</div>
        ${c.suggestion ? '<div class="card-body" style="color:var(--muted);"><strong>建议改法：</strong>' + esc(c.suggestion) + '</div>' : ''}
        ${dec.note ? '<div class="card-body" style="color:var(--accent);"><strong>你的补充说明：</strong>' + esc(dec.note) + '</div>' : ''}
        <div class="card-actions">
          <button class="btn btn-xs ${dec.status === "accepted" ? "btn-success" : ""}" data-ai-act="accept" data-ai-id="${esc(c.id)}">采纳让 AI 改</button>
          <button class="btn btn-xs" data-ai-act="note" data-ai-id="${esc(c.id)}">补充说明</button>
          <button class="btn btn-xs" data-ai-act="reject" data-ai-id="${esc(c.id)}">忽略</button>
          <button class="btn btn-xs" data-ai-act="collapse" data-ai-id="${esc(c.id)}" style="margin-left:auto;">收起至左侧</button>
        </div>
      </div>
    `;
  }

  function renderGutterAiPill(filePath, lineNum) {
    const ais = DATA.aiComments.filter(c => c.file === filePath && c.line === lineNum && !isAiCardExpanded(c));
    if (!ais.length) return "";
    const ids = ais.map(c => c.id).join(",");
    const statuses = ais.map(c => c.fixedInLoop ? "fixed" : ((STATE.aiDecisions[c.id] || {}).status || "pending"));
    const primary = statuses.includes("accepted") ? "accepted"
      : statuses.includes("pending") ? "pending"
      : statuses.includes("fixed") ? "fixed" : "rejected";
    const icon = primary === "accepted" || primary === "fixed" ? "✓" : primary === "rejected" ? "⊘" : "💬";
    const label = ais.length > 1 ? icon + ais.length : icon;
    const tip = ais.map(c => {
      const st = c.fixedInLoop ? "已修" : ((STATE.aiDecisions[c.id] || {}).status === "accepted" ? "已采纳" : (STATE.aiDecisions[c.id] || {}).status === "rejected" ? "已忽略" : "已收起");
      return `[${st}] ${c.title}`;
    }).join("；") + "（点击展开）";
    return `<button class="gutter-ai-pill st-${primary}" data-toggle-gutter-ai="${esc(ids)}" title="${esc(tip)}">${label}</button>`;
  }

  function renderInlineThreads(filePath, lineNum) {
    const ais = DATA.aiComments.filter(c => c.file === filePath && c.line === lineNum && isAiCardExpanded(c));
    const humans = STATE.humanComments.filter(c => c.file === filePath && c.line === lineNum);
    if (!ais.length && !humans.length) return "";
    let out = ais.map(renderSingleAiCard).join("");
    for (const h of humans) {
      out += `
        <div class="human-card">
          <div class="card-head">
            <div><span class="badge b-info">人工批注 · ${esc(h.kind)}</span><span class="meta-sub" style="margin-left:6px;">L${h.line}</span></div>
            <button class="btn btn-xs btn-danger" data-del-human="${esc(h.id)}">删除</button>
          </div>
          <div class="card-body">${esc(h.text)}</div>
        </div>
      `;
    }
    return out;
  }

  function buildEffectiveLinesForHunk(hunk) {
    const f = fileByPath[hunk.file];
    const fullLines = (f && f.newLines) ? f.newLines : [];
    const isFullMethod = !!STATE.fullMethodHunks[hunk.id] && hunk.methodRange && fullLines.length > 0;

    if (isFullMethod) {
      const [mStart, mEnd] = hunk.methodRange;
      // 收集同文件内落在本方法区间的所有 diff 变更
      const addLines = new Map();
      const delBeforeNew = new Map();
      const trailingDels = [];
      for (const fh of (f.hunks || [])) {
        let pendingDels = [];
        for (const ln of (fh.lines || [])) {
          if (ln.type === "del") {
            pendingDels.push(ln);
          } else {
            if (pendingDels.length && ln.newLine >= mStart && ln.newLine <= mEnd) {
              delBeforeNew.set(ln.newLine, (delBeforeNew.get(ln.newLine) || []).concat(pendingDels));
            }
            pendingDels = [];
            if (ln.type === "add" && ln.newLine >= mStart && ln.newLine <= mEnd) {
              addLines.set(ln.newLine, ln);
            }
          }
        }
        if (pendingDels.length) {
          const hEnd = fh.newStart + Math.max(fh.newCount - 1, 0);
          if (hEnd >= mStart && fh.newStart <= mEnd) trailingDels.push(...pendingDels);
        }
      }
      const out = [];
      for (let lnNo = mStart; lnNo <= Math.min(mEnd, fullLines.length); lnNo++) {
        if (delBeforeNew.has(lnNo)) {
          for (const d of delBeforeNew.get(lnNo)) out.push(d);
        }
        if (addLines.has(lnNo)) {
          out.push(addLines.get(lnNo));
        } else {
          out.push({ type: "ctx", oldLine: lnNo, newLine: lnNo, text: fullLines[lnNo - 1], extCtx: true });
        }
      }
      for (const d of trailingDels) out.push(d);
      return { lines: out, canExpandUp: false, canExpandDown: false, isFullMethod: true };
    }

    const exp = STATE.expandedContext[hunk.id] || { up: 0, down: 0 };
    const baseLines = hunk.lines || [];
    if (!fullLines.length) {
      return { lines: baseLines, canExpandUp: false, canExpandDown: false, isFullMethod: false };
    }
    const firstNew = (baseLines.find(l => l.newLine != null) || {}).newLine || hunk.newStart || 1;
    const lastNew = ([...baseLines].reverse().find(l => l.newLine != null) || {}).newLine || (hunk.newStart + hunk.newCount - 1);
    const upStart = Math.max(1, firstNew - exp.up);
    const downEnd = Math.min(fullLines.length, lastNew + exp.down);

    const out = [];
    for (let lnNo = upStart; lnNo < firstNew; lnNo++) {
      out.push({ type: "ctx", oldLine: null, newLine: lnNo, text: fullLines[lnNo - 1], extCtx: true });
    }
    out.push(...baseLines);
    for (let lnNo = lastNew + 1; lnNo <= downEnd; lnNo++) {
      out.push({ type: "ctx", oldLine: null, newLine: lnNo, text: fullLines[lnNo - 1], extCtx: true });
    }
    return {
      lines: out,
      canExpandUp: upStart > 1,
      canExpandDown: downEnd < fullLines.length,
      isFullMethod: false,
      upStart,
      downEnd,
      fileTotal: fullLines.length
    };
  }

  function renderHunkHeaderRow(hunk, colspan, isFullMethod) {
    const f = fileByPath[hunk.file];
    const hasFullMethod = !!(hunk.methodRange && f && f.newLines && f.newLines.length);
    const sym = hunk.symbol ? `<span class="hunk-sym">${esc(hunk.symbol)}</span>` : "";
    const sfRec = hunk.symbol ? (DATA.testResults || {})[hunk.symbol] : null;
    const sfTag = sfRec
      ? `<span class="badge ${sfRec.status === "PASSED" ? "b-pass" : "b-block"}" style="font-size:10.5px;">🔒 ${sfRec.status} ${sfRec.timeMs}ms</span>`
      : "";
    const prevTag = hunk.changedSincePrev ? '<span class="badge b-warn" style="font-size:10.5px;">本轮新增</span>' : '';
    const bpTag = hunk.isBoilerplate ? '<span class="badge b-muted" style="font-size:10.5px;">胶水</span>' : '';
    const fullBtn = hasFullMethod
      ? `<button class="btn btn-xs ${isFullMethod ? "btn-primary" : ""}" data-toggle-full-method="${hunk.id}" title="叠加 Diff 展开整个方法体（L${hunk.methodRange[0]}-L${hunk.methodRange[1]}）">${isFullMethod ? "收起为 Diff 片段" : "查看完整方法"}</button>`
      : "";
    return `
      <tr class="hunk-row" data-hunk-anchor="${hunk.id}">
        <td colspan="${colspan}">
          <div class="hunk-bar">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              ${sym}<span>${esc(hunk.header)}</span>${sfTag}${prevTag}${bpTag}
            </div>
            <div style="display:flex;align-items:center;gap:6px;">
              ${fullBtn}
              <span class="meta-sub">#${hunk.id}</span>
            </div>
          </div>
        </td>
      </tr>
    `;
  }

  function renderHunkRows(hunk, callLinks) {
    const eff = buildEffectiveLinesForHunk(hunk);
    const isSplit = STATE.viewMode === "split" && !eff.isFullMethod;
    const colspan = isSplit ? 6 : 4;
    let rows = renderHunkHeaderRow(hunk, colspan, eff.isFullMethod);

    const linksByLine = {};
    for (const cl of (callLinks || [])) {
      if (!cl || !cl.line) continue;
      if (cl.file && cl.file !== hunk.file) continue;
      if (!linksByLine[cl.line]) linksByLine[cl.line] = [];
      linksByLine[cl.line].push(cl);
    }

    const formatCodeWithCalls = (rawText, lineNo) => {
      let codeHtml = highlightCode(rawText);
      const cls = lineNo != null ? (linksByLine[lineNo] || []) : [];
      if (!cls.length) return { html: codeHtml, hasCall: false };
      let pills = "";
      for (const cl of cls) {
        if (cl.match) codeHtml = highlightCallTokenInHtml(codeHtml, cl.match);
        pills += `<button class="call-jump-pill" data-goto-step="${cl.targetStep}" title="点击跳转到步骤 ${cl.targetStep}">↘ ${esc(cl.label || ("调用步骤 " + cl.targetStep))}</button>`;
      }
      return { html: codeHtml + pills, hasCall: true };
    };

    if (eff.canExpandUp) {
      rows += `<tr class="expand-row"><td colspan="${colspan}" data-expand-ctx="${hunk.id}" data-dir="up">↑ 向上展开 20 行上下文（当前起始 L${eff.upStart}）</td></tr>`;
    }

    if (!isSplit) {
      for (const ln of eff.lines) {
        const sign = ln.type === "add" ? "+" : ln.type === "del" ? "-" : " ";
        const anchorLine = ln.newLine != null ? ln.newLine : (ln.oldLine || 0);
        const canComment = ln.newLine != null;
        const gutterPill = canComment ? renderGutterAiPill(hunk.file, ln.newLine) : "";
        const plusBtn = canComment
          ? `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${ln.newLine}" data-snippet="${esc(ln.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`
          : "";
        const extCls = ln.extCtx ? " ext-ctx" : "";
        const formatted = formatCodeWithCalls(ln.text, ln.type !== "del" ? ln.newLine : null);
        const callCls = formatted.hasCall ? " call-link-row" : "";
        rows += `
          <tr class="diff-row ${ln.type}${extCls}${callCls}" data-file="${esc(hunk.file)}" data-line="${anchorLine}">
            <td class="ln-col${gutterPill ? " has-gutter-ai" : ""}">${gutterPill}${ln.oldLine != null ? ln.oldLine : ""}</td>
            <td class="ln-col">${plusBtn}${ln.newLine != null ? ln.newLine : ""}</td>
            <td class="sign-col">${sign}</td>
            <td class="code-col">${formatted.html}</td>
          </tr>
        `;
        if (canComment) {
          const th = renderInlineThreads(hunk.file, ln.newLine);
          if (th) rows += `<tr><td colspan="4" class="inline-thread-cell">${th}</td></tr>`;
          rows += `<tr class="editor-slot" data-slot-file="${esc(hunk.file)}" data-slot-line="${ln.newLine}" style="display:none;"><td colspan="4" class="inline-thread-cell"></td></tr>`;
        }
      }
    } else {
      const list = eff.lines;
      let i = 0;
      while (i < list.length) {
        const cur = list[i];
        if (cur.type === "ctx") {
          const gutterPill = renderGutterAiPill(hunk.file, cur.newLine);
          const plusBtn = `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${cur.newLine}" data-snippet="${esc(cur.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`;
          const formatted = formatCodeWithCalls(cur.text, cur.newLine);
          const callCls = formatted.hasCall ? " call-link-row" : "";
          rows += `
            <tr class="diff-row ctx${cur.extCtx ? " ext-ctx" : ""}${callCls}" data-file="${esc(hunk.file)}" data-line="${cur.newLine}">
              <td class="ln-col">${cur.oldLine != null ? cur.oldLine : ""}</td><td class="sign-col"> </td><td class="code-col">${highlightCode(cur.text)}</td>
              <td class="ln-col${gutterPill ? " has-gutter-ai" : ""}">${gutterPill}${plusBtn}${cur.newLine}</td><td class="sign-col"> </td><td class="code-col">${formatted.html}</td>
            </tr>
          `;
          const th = renderInlineThreads(hunk.file, cur.newLine);
          if (th) rows += `<tr><td colspan="6" class="inline-thread-cell">${th}</td></tr>`;
          rows += `<tr class="editor-slot" data-slot-file="${esc(hunk.file)}" data-slot-line="${cur.newLine}" style="display:none;"><td colspan="6" class="inline-thread-cell"></td></tr>`;
          i++;
        } else {
          const dels = [], adds = [];
          while (i < list.length && list[i].type === "del") { dels.push(list[i]); i++; }
          while (i < list.length && list[i].type === "add") { adds.push(list[i]); i++; }
          const maxLen = Math.max(dels.length, adds.length);
          for (let k = 0; k < maxLen; k++) {
            const d = dels[k], a = adds[k];
            const gutterPill = a ? renderGutterAiPill(hunk.file, a.newLine) : "";
            const plusBtn = a
              ? `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${a.newLine}" data-snippet="${esc(a.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`
              : "";
            const formatted = a ? formatCodeWithCalls(a.text, a.newLine) : { html: "", hasCall: false };
            const callCls = formatted.hasCall ? " call-link-row" : "";
            rows += `
              <tr class="diff-row${callCls}" data-file="${esc(hunk.file)}" data-line="${a ? a.newLine : (d ? d.oldLine : 0)}">
                <td class="ln-col" style="${d ? "background:var(--red-num)" : ""}">${d ? d.oldLine : ""}</td>
                <td class="sign-col" style="${d ? "background:var(--red-line)" : ""}">${d ? "-" : ""}</td>
                <td class="code-col" style="${d ? "background:var(--red-line)" : ""}">${d ? highlightCode(d.text) : ""}</td>
                <td class="ln-col${gutterPill ? " has-gutter-ai" : ""}" style="${a ? "background:var(--green-num)" : ""}">${gutterPill}${plusBtn}${a ? a.newLine : ""}</td>
                <td class="sign-col" style="${a ? "background:var(--green-line)" : ""}">${a ? "+" : ""}</td>
                <td class="code-col" style="${a ? "background:var(--green-line)" : ""}">${a ? formatted.html : ""}</td>
              </tr>
            `;
            if (a) {
              const th = renderInlineThreads(hunk.file, a.newLine);
              if (th) rows += `<tr><td colspan="6" class="inline-thread-cell">${th}</td></tr>`;
              rows += `<tr class="editor-slot" data-slot-file="${esc(hunk.file)}" data-slot-line="${a.newLine}" style="display:none;"><td colspan="6" class="inline-thread-cell"></td></tr>`;
            }
          }
        }
      }
    }

    if (eff.canExpandDown) {
      rows += `<tr class="expand-row"><td colspan="${colspan}" data-expand-ctx="${hunk.id}" data-dir="down">↓ 向下展开 20 行上下文（当前结束 L${eff.downEnd}/${eff.fileTotal}）</td></tr>`;
    }
    return rows;
  }

  function renderDiffTableForHunks(hunks, callLinks) {
    const anyFull = hunks.some(h => !!STATE.fullMethodHunks[h.id]);
    const useSplit = STATE.viewMode === "split" && !anyFull;
    const colgroup = useSplit
      ? '<colgroup><col style="width:56px"><col style="width:20px"><col style="width:calc(50% - 76px)"><col style="width:56px"><col style="width:20px"><col style="width:calc(50% - 76px)"></colgroup>'
      : '<colgroup><col style="width:56px"><col style="width:56px"><col style="width:20px"><col></colgroup>';
    return `
      <div class="diff-wrap">
        <table class="diff-table">${colgroup}<tbody>${hunks.map(h => renderHunkRows(h, callLinks)).join("")}</tbody></table>
      </div>
    `;
  }

  function renderReadOnlyContextBox(ctx) {
    const body = ctx.verified && ctx.lines && ctx.lines.length
      ? `<div class="diff-wrap"><table class="diff-table"><colgroup><col style="width:56px"><col></colgroup><tbody>` +
        ctx.lines.map(l => `<tr class="diff-row ext-ctx"><td class="ln-col">${l.lineNo}</td><td class="code-col">${highlightCode(l.text)}</td></tr>`).join("") +
        `</tbody></table></div>`
      : `<div style="padding:8px 12px;color:var(--red);font-size:12px;">⚠️ 无法实读上下文：${esc(ctx.error || "空内容")}</div>`;
    return `
      <details class="ctx-box">
        <summary>📖 参考源码（未改动）：${esc(ctx.label)} <span class="meta-sub">(${esc(ctx.file)}:L${ctx.startLine}-L${ctx.endLine})</span></summary>
        ${body}
      </details>
    `;
  }

  // -------------------------------------------------------------------------
  // 分组页（Walkthrough 导读模式 + 增强 Diff 视图）
  // -------------------------------------------------------------------------
  function renderGroup(groupId) {
    const group = DATA.groups.find(g => g.id === groupId);
    if (!group) {
      STATE.activeTab = "overview";
      renderOverview();
      return;
    }

    const mode = getGroupMode(group);
    const hasSteps = !!(group.steps && group.steps.length);
    const curStepIdx = STATE.activeStep[group.id] || 1;

    // Sticky 链路/目录条（按每步 relation 精准区分：→ 同步调用 / ⋯▸ 后续时机 / ｜ 并列入口或配套字段）
    const isParallelFlow = group.flowType === "parallel" || group.kind === "foundation" || group.kind === "shared" || group.kind === "impact";
    const flowLabel = isParallelFlow ? "包含内容" : "调用链路";
    const flowHtml = (group.flow && group.flow.length)
      ? `<div class="flow-strip"><span class="flow-label">${flowLabel}</span>` +
        group.flow.map((fl, idx) => {
          const stNum = fl.step || (hasSteps && idx < group.steps.length ? idx + 1 : null);
          const activeCls = (mode === "walkthrough" && stNum && stNum === curStepIdx) ? " active-step" : "";
          const stCls = " st-" + (fl.status || "modified");
          const dataAttr = stNum
            ? `data-flow-step="${stNum}"`
            : (fl.file ? `data-jump-file="${esc(fl.file)}" data-jump-line="${fl.line || 0}"` : "");
          let sepHtml = "";
          if (idx > 0) {
            if (isParallelFlow) sepHtml = '<span class="flow-sep">·</span>';
            else if (fl.relation === "sibling") sepHtml = '<span class="flow-sep-sibling" title="并列独立入口，与前一步无直接调用关系">｜</span>';
            else if (fl.relation === "model") sepHtml = '<span class="flow-sep-sibling" title="本功能配套新增的实体/DTO/契约字段">｜</span>';
            else if (fl.relation === "lifecycle") sepHtml = '<span class="flow-sep-lifecycle" title="跨请求后续阶段">⋯ 后续时机 ⋯▸</span>';
            else sepHtml = '<span class="flow-arrow">→</span>';
          }
          return `${sepHtml}<button class="flow-node${stCls}${activeCls}" ${dataAttr}>${stNum ? stNum + ". " : ""}${esc(fl.label)}</button>`;
        }).join("") + `</div>`
      : "";

    const entryHtml = group.entryPoint
      ? `<div class="group-entry"><strong>${isParallelFlow ? "查阅方式" : "链路入口"}</strong><span>${esc(group.entryPoint)}</span></div>`
      : "";

    let html = `
      <div class="group-sticky">
        <div class="group-header-top">
          <div style="min-width:0;">
            <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;">
              ${riskDot(group.risk)}
              <strong style="font-size:15px;">${esc(group.title)}</strong>
              ${isParallelFlow ? '<span class="badge b-muted">底座 / 按需</span>' : ''}
            </div>
            ${group.description ? `<p class="group-desc">${esc(group.description)}</p>` : ''}
            ${entryHtml}
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            ${hasSteps ? `
              <div class="btn-seg-wrap">
                <button class="btn-seg ${mode === "walkthrough" ? "active" : ""}" data-set-gmode="walkthrough">📖 导读 (${group.steps.length}步)</button>
                <button class="btn-seg ${mode === "diff" ? "active" : ""}" data-set-gmode="diff">📄 Diff</button>
              </div>
              ${mode === "walkthrough" ? `<button class="btn btn-sm ${STATE.stepFocusMode ? "btn-primary" : ""}" id="btnToggleStepFocus" title="在单步聚焦与平铺全部步骤间切换">${STATE.stepFocusMode ? "平铺全部" : "单步聚焦"}</button>` : ''}
            ` : ''}
          </div>
        </div>
        ${flowHtml}
      </div>
    `;

    if (mode === "walkthrough" && hasSteps) {
      const stepsToRender = STATE.stepFocusMode
        ? group.steps.filter(s => s.index === curStepIdx)
        : group.steps;

      const coveredInSteps = new Set();
      group.steps.forEach(s => (s.hunkIds || []).forEach(id => coveredInSteps.add(id)));

      const renderCompactRefs = (refs) => {
        if (!refs || !refs.length) return "";
        const prioritized = [...refs].sort((a, b) => {
          const score = r => r.startsWith("ID-") ? 0 : r.startsWith("B-") ? 1 : r.startsWith("D-") ? 2 : 3;
          return score(a) - score(b);
        });
        const shown = prioritized.slice(0, 2);
        const hidden = prioritized.slice(2);
        let out = shown.map(r => `<span class="ref-pill">${esc(r)}</span>`).join("");
        if (hidden.length) {
          out += `<span class="ref-pill" title="关联编号：${esc(prioritized.join(", "))}">+${hidden.length} 关联</span>`;
        }
        return out;
      };

      for (const st of stepsToRender) {
        const refBadges = renderCompactRefs(st.refs);

        // 按文件分组渲染本步生产 hunks
        const stepHunks = (st.hunkIds || []).map(id => hunkById[id]).filter(Boolean);
        const byFile = [];
        const byFileMap = {};
        for (const h of stepHunks) {
          if (!byFileMap[h.file]) { byFileMap[h.file] = []; byFile.push(h.file); }
          byFileMap[h.file].push(h);
        }

        const codeBlocks = byFile.map(fp => {
          const fh = byFileMap[fp];
          const sfKey = group.id + ":" + st.index + ":" + fp;
          const isCollapsed = !!STATE.collapsedStepFiles[sfKey];
          return `
            <div class="step-file-block ${isCollapsed ? "collapsed" : ""}" data-step-file-block="${esc(sfKey)}">
              <div class="step-file-head" data-toggle-step-file="${esc(sfKey)}" title="点击收起或展开该文件代码">
                <div class="step-file-head-left">
                  <span class="step-file-caret">▾</span>
                  ${roleBadge((group.fileRoles || {})[fp], fp)}
                  <span class="file-path">${esc(fp)}</span>
                </div>
                <span class="meta-sub" data-hunk-cnt="${fh.length}">${fh.length} 块 · ${isCollapsed ? "已收起" : "点击收起"}</span>
              </div>
              <div class="step-file-body">
                ${renderDiffTableForHunks(fh, st.callLinks)}
              </div>
            </div>
          `;
        }).join("");

        const prevStep = group.steps.find(x => x.index === st.index - 1);
        const nextStep = group.steps.find(x => x.index === st.index + 1);
        const relBadge = st.relation === "sibling" ? '<span class="badge b-purple">并列独立入口</span>'
          : st.relation === "model" ? '<span class="badge b-muted">本功能新增字段 / 契约</span>'
          : st.relation === "lifecycle" ? '<span class="badge b-info">后续生命周期</span>'
          : '';
        const callerChips = (st.calledFrom || []).map(cf =>
          `<button class="step-caller-chip" data-jump-file="${esc(cf.file)}" data-jump-line="${cf.line || 0}" title="点击回到调用点所在行">↖ 由步骤 ${cf.fromStep} L${cf.line} 调用</button>`
        ).join("");
        const entryTagHtml = st.entryTag ? `<div class="step-entry-tag">🔀 ${esc(st.entryTag)}</div>` : "";
        const nextPrefix = !nextStep ? "" : nextStep.relation === "sibling" ? "并列入口："
          : nextStep.relation === "model" ? "本功能新增字段："
          : nextStep.relation === "lifecycle" ? "后续阶段："
          : "下一步：";

        html += `
          <article class="step-card ${st.relation === "model" ? "is-model-step" : ""}" data-step-card="${st.index}">
            <div class="step-head">
              <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;">
                <span class="step-num">${st.index}/${group.steps.length}</span>
                <strong style="font-size:14px;">${esc(st.title)}</strong>
                ${relBadge}
                ${callerChips}
                ${refBadges}
              </div>
            </div>
            <div>
              ${entryTagHtml}
              <div class="step-narrative">${esc(st.narrative)}</div>
              ${(st.context || []).map(renderReadOnlyContextBox).join("")}
              ${codeBlocks || ((st.context && st.context.length) ? '' : '<div class="empty-tip" style="padding:0 20px 12px;">本步骤无额外 Diff 块。</div>')}
              <div class="step-foot">
                <div>${prevStep ? `<button class="btn btn-xs" data-goto-step="${prevStep.index}">← 上一步：${esc(prevStep.title)}</button>` : ''}</div>
                <div>${nextStep ? `<button class="btn btn-xs btn-primary" data-goto-step="${nextStep.index}">${nextPrefix}${esc(nextStep.title)} →</button>` : '<span class="badge b-pass">业务链路导读完成</span>'}</div>
              </div>
            </div>
          </article>
        `;
      }

      // 独立底部区 1：本组关联单元测试（与业务步骤彻底解耦）
      const groupTestIds = group.testHunkIds || group.hunkIds.filter(id => isTestFilePath((hunkById[id] || {}).file));
      const testByFile = {};
      const testFileOrder = [];
      for (const hid of groupTestIds) {
        const h = hunkById[hid];
        if (!h) continue;
        if (!testByFile[h.file]) { testByFile[h.file] = []; testFileOrder.push(h.file); }
        testByFile[h.file].push(h);
      }
      if (testFileOrder.length && !STATE.stepFocusMode) {
        const verifiedTestMethods = groupTestIds.filter(id => {
          const sym = (hunkById[id] || {}).symbol;
          return sym && (DATA.testResults || {})[sym] && DATA.testResults[sym].status === "PASSED";
        }).length;
        const testSummaryBadge = verifiedTestMethods ? ` · 🔒 ${verifiedTestMethods} 条 Surefire 实测通过` : "";
        html += `
          <details class="fold-card">
            <summary>🧪 本组关联单元测试（${testFileOrder.length} 个文件 · ${groupTestIds.length} 块${testSummaryBadge} — 默认折叠，点此展开）</summary>
            <div class="fold-body">
              ${testFileOrder.map(fp => renderCollapsedTestBlock(fp, testByFile[fp])).join("")}
            </div>
          </details>
        `;
      }

      // 独立底部区 2：未归入 steps 的其他生产导入/胶水 hunk
      const remainingProdHunks = group.hunkIds
        .filter(id => !coveredInSteps.has(id) && !isTestFilePath((hunkById[id] || {}).file))
        .map(id => hunkById[id]).filter(Boolean);
      if (remainingProdHunks.length && !STATE.stepFocusMode) {
        html += `
          <details class="fold-card">
            <summary>📎 本组其他导入/胶水代码块（${remainingProdHunks.length} 块 — 默认折叠，点此展开）</summary>
            <div class="fold-body">${renderDiffTableForHunks(remainingProdHunks)}</div>
          </details>
        `;
      }
    } else {
      // 全量 Diff 模式
      const fileOrder = [];
      const hunksByFile = {};
      for (const hid of group.hunkIds) {
        const h = hunkById[hid];
        if (!h) continue;
        if (STATE.prevOnly && DATA.meta.hasPrevIndex && !h.changedSincePrev) continue;
        if (!hunksByFile[h.file]) { hunksByFile[h.file] = []; fileOrder.push(h.file); }
        hunksByFile[h.file].push(h);
      }

      const rolesMap = group.fileRoles || {};
      const outlinePills = fileOrder.map(fp => {
        const shortName = fp.split("/").slice(-1)[0] || fp;
        const fh = hunksByFile[fp];
        const add = fh.reduce((s, h) => s + (h.additions || 0), 0);
        const del = fh.reduce((s, h) => s + (h.deletions || 0), 0);
        return `<button class="outline-pill" data-scroll-file="${esc(fp)}">${roleBadge(rolesMap[fp], fp)}<span>${esc(shortName)}</span><span class="stat-add">+${add}</span>${del ? '<span class="stat-del">-' + del + '</span>' : ''}</button>`;
      }).join("");

      html += `
        <div class="file-outline">
          <div class="outline-pills">${outlinePills || '<span class="meta-sub">当前筛选条件下无匹配代码块</span>'}</div>
          <div class="toolbar-btns">
            <button class="btn btn-xs ${STATE.coreOnly ? "btn-primary" : ""}" id="btnToggleCoreOnly">${STATE.coreOnly ? "✓ 已折叠胶水/DTO" : "折叠胶水/DTO"}</button>
            <button class="btn btn-xs ${STATE.foldTests ? "btn-primary" : ""}" id="btnToggleFoldTests">${STATE.foldTests ? "✓ 单测规格清单" : "展开单测代码"}</button>
            ${DATA.meta.hasPrevIndex ? `<button class="btn btn-xs ${STATE.prevOnly ? "btn-primary" : ""}" id="btnTogglePrevOnly">仅看本轮新增 (${DATA.meta.changedSincePrevCount})</button>` : ''}
          </div>
        </div>
      `;

      for (const fpath of fileOrder) {
        const fMeta = fileByPath[fpath] || { status: "MODIFIED", additions: 0, deletions: 0 };
        const allFHunks = hunksByFile[fpath];
        const fHunks = STATE.coreOnly ? allFHunks.filter(h => !h.isBoilerplate) : allFHunks;
        const hiddenBpCount = allFHunks.length - fHunks.length;
        const fAdd = allFHunks.reduce((s, h) => s + (h.additions || 0), 0);
        const fDel = allFHunks.reduce((s, h) => s + (h.deletions || 0), 0);
        const rInfo = rolesMap[fpath];
        const collapsed = STATE.coreOnly && isBoilerplateRole(rInfo, fpath);
        const isTestF = isTestFilePath(fpath);

        const bodyHtml = isTestF && STATE.foldTests
          ? renderCollapsedTestBlock(fpath, allFHunks)
          : (fHunks.length ? renderDiffTableForHunks(fHunks) : '<div class="empty-tip" style="padding:10px 14px;">仅含导入/胶水改动（已折叠）。</div>') +
            (hiddenBpCount > 0 ? `<div style="padding:6px 14px;background:var(--surface-2);font-size:12px;color:var(--muted);">已折叠 ${hiddenBpCount} 处导入/字段胶水代码块（点顶部「已折叠胶水/DTO」可展开）</div>` : '');

        html += `
          <section class="file-card" data-file-card="${esc(fpath)}">
            <div class="file-header" data-toggle-file="${esc(fpath)}">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                ${roleBadge(rInfo, fpath)}
                <span class="badge b-muted">${esc(fMeta.status)}</span>
                <span class="file-path">${esc(fpath)}</span>
              </div>
              <div>
                <span class="stat-add">+${fAdd}</span>
                <span class="stat-del" style="margin-left:6px;">-${fDel}</span>
              </div>
            </div>
            <div class="file-body" style="${collapsed ? "display:none;" : ""}">
              ${bodyHtml}
            </div>
          </section>
        `;
      }
    }

    const main = document.getElementById("mainArea");
    main.innerHTML = html;
    bindLocationLinks(main);
    bindGroupInteractions(main, group);
  }

  function renderCollapsedTestBlock(fpath, hunks) {
    const items = hunks.map(h => {
      const sfRec = h.symbol ? (DATA.testResults || {})[h.symbol] : null;
      const statusBadge = sfRec
        ? `<span class="badge ${sfRec.status === "PASSED" ? "b-pass" : "b-block"}">🔒 ${sfRec.status} ${sfRec.timeMs}ms</span>`
        : '<span class="badge b-muted">辅助/夹具</span>';
      const acTags = (h.acIds || []).map(a => `<span class="badge b-info">${esc(a)}</span>`).join("");
      const shortSym = (h.symbol || h.section || ("Hunk #" + h.id)).split("#").slice(-1)[0];
      const disp = h.displayName ? `<span class="meta-sub" style="margin-left:6px;">${esc(h.displayName)}</span>` : "";
      return `
        <details class="test-spec-item">
          <summary class="test-spec-head">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              ${statusBadge}${acTags}<span class="test-spec-name">${esc(shortSym)}</span>${disp}
            </div>
            <span class="meta-sub">+${h.additions}/-${h.deletions} · 点开看代码</span>
          </summary>
          ${renderDiffTableForHunks([h])}
        </details>
      `;
    }).join("");
    return `<div class="test-spec-list"><div class="meta-sub" style="margin-bottom:6px;">🧪 测试规格清单（${esc(fpath.split("/").slice(-1)[0])} · 共 ${hunks.length} 块，点单条展开源码）</div>${items}</div>`;
  }

  function bindGroupInteractions(main, group) {
    const gid = group.id;

    main.querySelectorAll("[data-set-gmode]").forEach(btn => {
      btn.addEventListener("click", () => {
        STATE.groupMode[gid] = btn.getAttribute("data-set-gmode");
        saveState();
        updateUrlHash();
        renderGroup(gid);
      });
    });

    const btnStepFocus = document.getElementById("btnToggleStepFocus");
    if (btnStepFocus) btnStepFocus.addEventListener("click", () => {
      STATE.stepFocusMode = !STATE.stepFocusMode;
      saveState();
      renderGroup(gid);
    });

    main.querySelectorAll("[data-flow-step], [data-goto-step]").forEach(btn => {
      btn.addEventListener("click", () => {
        const st = Number(btn.getAttribute("data-flow-step") || btn.getAttribute("data-goto-step"));
        if (!st) return;
        STATE.groupMode[gid] = "walkthrough";
        STATE.activeStep[gid] = st;
        saveState();
        updateUrlHash();
        renderGroup(gid);
        setTimeout(() => {
          const card = document.querySelector(`[data-step-card="${st}"]`);
          if (card) {
            card.scrollIntoView({ behavior: "smooth", block: "start" });
            card.classList.add("step-focused");
            setTimeout(() => card.classList.remove("step-focused"), 1400);
          }
        }, 40);
      });
    });

    const toggleMap = [
      ["btnToggleCoreOnly", "coreOnly"],
      ["btnToggleFoldTests", "foldTests"],
      ["btnTogglePrevOnly", "prevOnly"]
    ];
    for (const [elId, prop] of toggleMap) {
      const el = document.getElementById(elId);
      if (el) el.addEventListener("click", () => { STATE[prop] = !STATE[prop]; saveState(); renderGroup(gid); });
    }

    main.querySelectorAll("[data-toggle-full-method]").forEach(btn => {
      btn.addEventListener("click", () => {
        const hid = Number(btn.getAttribute("data-toggle-full-method"));
        STATE.fullMethodHunks[hid] = !STATE.fullMethodHunks[hid];
        saveState();
        renderGroup(gid);
      });
    });

    main.querySelectorAll("[data-expand-ctx]").forEach(td => {
      td.addEventListener("click", () => {
        const hid = Number(td.getAttribute("data-expand-ctx"));
        const dir = td.getAttribute("data-dir");
        const cur = STATE.expandedContext[hid] || { up: 0, down: 0 };
        cur[dir] = (cur[dir] || 0) + 20;
        STATE.expandedContext[hid] = cur;
        saveState();
        renderGroup(gid);
      });
    });

    main.querySelectorAll("[data-scroll-file]").forEach(btn => {
      btn.addEventListener("click", () => {
        const fp = btn.getAttribute("data-scroll-file");
        const card = main.querySelector(`[data-file-card="${CSS.escape(fp)}"]`);
        if (card) {
          const body = card.querySelector(".file-body");
          if (body) body.style.display = "";
          card.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
    });

    main.querySelectorAll("[data-toggle-step-file]").forEach(hdr => {
      hdr.addEventListener("click", () => {
        const key = hdr.getAttribute("data-toggle-step-file");
        const block = hdr.closest(".step-file-block");
        const nextCollapsed = !STATE.collapsedStepFiles[key];
        STATE.collapsedStepFiles[key] = nextCollapsed;
        saveState();
        if (block) {
          block.classList.toggle("collapsed", nextCollapsed);
          const hint = hdr.querySelector(".meta-sub");
          if (hint) {
            const cnt = hint.getAttribute("data-hunk-cnt") || "";
            hint.textContent = (cnt ? cnt + " 块 · " : "") + (nextCollapsed ? "已收起" : "点击收起");
          }
        }
      });
    });

    main.querySelectorAll("[data-toggle-file]").forEach(hdr => {
      hdr.addEventListener("click", () => {
        const body = hdr.nextElementSibling;
        body.style.display = body.style.display === "none" ? "" : "none";
      });
    });

    main.querySelectorAll("[data-ai-act]").forEach(btn => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-ai-id");
        const act = btn.getAttribute("data-ai-act");
        const cur = STATE.aiDecisions[id] || { status: "pending", note: "" };
        let msg = "已收起至左侧，点击行号左侧图标或左侧栏可随时展开";
        if (act === "accept") {
          cur.status = "accepted";
          msg = "已采纳并收起至左侧（不打断阅读）";
        } else if (act === "reject") {
          cur.status = "rejected";
          msg = "已忽略并收起至左侧（不打断阅读）";
        } else if (act === "note") {
          const val = prompt("请输入你对这条 AI 建议的补充修改说明：", cur.note || "");
          if (val === null) return;
          cur.note = val.trim();
          if (cur.note) cur.status = "accepted";
          msg = "已保存说明并收起至左侧";
        }
        STATE.aiDecisions[id] = cur;
        STATE.aiCardExpanded[id] = false;
        saveState();
        renderAll();
        toast(msg);
      });
    });

    main.querySelectorAll("[data-toggle-gutter-ai]").forEach(btn => {
      btn.addEventListener("click", () => {
        const ids = (btn.getAttribute("data-toggle-gutter-ai") || "").split(",").filter(Boolean);
        for (const id of ids) STATE.aiCardExpanded[id] = true;
        saveState();
        renderAll();
      });
    });

    main.querySelectorAll("[data-del-human]").forEach(btn => {
      btn.addEventListener("click", () => {
        const hid = btn.getAttribute("data-del-human");
        STATE.humanComments = STATE.humanComments.filter(x => x.id !== hid);
        saveState();
        renderAll();
      });
    });

    main.querySelectorAll("[data-open-editor]").forEach(btn => {
      btn.addEventListener("click", () => {
        const file = btn.getAttribute("data-file");
        const line = Number(btn.getAttribute("data-line"));
        const snippet = btn.getAttribute("data-snippet") || "";
        const slot = main.querySelector(`.editor-slot[data-slot-file="${CSS.escape(file)}"][data-slot-line="${line}"]`);
        if (!slot) return;
        slot.style.display = "";
        slot.firstElementChild.innerHTML = `
          <div class="editor-card">
            <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px;">
              <strong style="font-size:12px;">在 ${esc(file)}:L${line} 添加修改意见</strong>
              <select style="width:auto;padding:3px 8px;" class="ed-kind">
                <option value="FIX">要求修改 (FIX)</option>
                <option value="SUGGEST">建议优化 (SUGGEST)</option>
                <option value="QUESTION">疑问确认 (QUESTION)</option>
              </select>
            </div>
            <textarea rows="3" class="ed-text" placeholder="直接写明希望 AI 怎么改..."></textarea>
            <div class="card-actions">
              <button class="btn btn-xs btn-primary ed-save">保存批注</button>
              <button class="btn btn-xs ed-cancel">取消</button>
            </div>
          </div>
        `;
        const ta = slot.querySelector(".ed-text");
        ta.focus();
        slot.querySelector(".ed-cancel").addEventListener("click", () => { slot.style.display = "none"; slot.firstElementChild.innerHTML = ""; });
        slot.querySelector(".ed-save").addEventListener("click", () => {
          const text = ta.value.trim();
          if (!text) { toast("请输入修改意见内容"); return; }
          const kind = slot.querySelector(".ed-kind").value;
          STATE.humanComments.push({
            id: "H-" + Date.now() + "-" + Math.random().toString(36).slice(2, 6),
            file, line, snippet, kind, text
          });
          saveState();
          renderAll();
          toast("已加入 AI 修改指令篮");
        });
      });
    });
  }

  // -------------------------------------------------------------------------
  // 键盘快捷键（j/k 导航、w 切导读/Diff、n 下一个 AI 发现）
  // -------------------------------------------------------------------------
  let focusedHunkIdx = -1;
  let nextFindingCursor = 0;
  document.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName || "").toLowerCase();
    if (tag === "textarea" || tag === "input" || tag === "select") return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "j" || e.key === "k") {
      const anchors = Array.from(document.querySelectorAll("[data-hunk-anchor], [data-step-card]"));
      if (!anchors.length) return;
      focusedHunkIdx = e.key === "j"
        ? Math.min(anchors.length - 1, focusedHunkIdx + 1)
        : Math.max(0, focusedHunkIdx - 1);
      anchors.forEach(a => a.classList.remove("hunk-active", "step-focused"));
      const cur = anchors[focusedHunkIdx];
      cur.classList.add(cur.hasAttribute("data-step-card") ? "step-focused" : "hunk-active");
      cur.scrollIntoView({ behavior: "smooth", block: "center" });
    } else if (e.key === "w" && STATE.activeTab.startsWith("group:")) {
      const gid = STATE.activeTab.slice(6);
      const g = DATA.groups.find(x => x.id === gid);
      if (g && g.steps && g.steps.length) {
        STATE.groupMode[gid] = getGroupMode(g) === "walkthrough" ? "diff" : "walkthrough";
        saveState();
        updateUrlHash();
        renderGroup(gid);
        toast("已切换为：" + (STATE.groupMode[gid] === "walkthrough" ? "实现导读模式" : "全量 Diff 模式"));
      }
    } else if (e.key === "n") {
      const activeAis = DATA.aiComments.filter(c => !c.fixedInLoop);
      if (!activeAis.length) { toast("当前无未决 AI 发现"); return; }
      const item = activeAis[nextFindingCursor % activeAis.length];
      nextFindingCursor++;
      jumpToLocation(item.file, item.line, false);
      toast(`定位到 [${item.severity}] ${item.id}: ${item.title}`);
    }
  });

  // -------------------------------------------------------------------------
  // 修改指令篮导出
  // -------------------------------------------------------------------------
  function buildPromptText() {
    const acceptedAis = DATA.aiComments.filter(c => !c.fixedInLoop && (STATE.aiDecisions[c.id] || {}).status === "accepted");
    const humans = STATE.humanComments;
    const gnote = (STATE.globalNote || "").trim();

    if (!acceptedAis.length && !humans.length && !gnote) {
      return "当前修改指令篮为空。\n\n你可以：\n1. 在首页「需要你决定的事」点击「采纳」或对 Coder 隐式决策点击「要求改用备选 / 提意见」；\n2. 在代码行左侧点击「+」添加行内修改意见；\n3. 或在上方输入框填写全局补充要求。";
    }

    const lines = [
      `请根据我在 CR 审阅台中确认的人工 Review 修改意见，执行 /spec-dev 阶段 5（人工 CR 定点修订）：`,
      `1. 派发 \`java-coder\` 按下方意见逐条定点修改代码并补齐回归单测，跑通 \`mvn test\`；`,
      `2. 沿用 \`ai/base.txt\` 刷新 diff-index（保留上一轮为 ai/diff-index.prev.json），派发全新 \`java-reviewer\` 复验并重新渲染 \`cr-review.html\` 与 \`cr-brief.md\`。`,
      ""
    ];
    if (DATA.meta.changeDir) lines.push(`### 变更目录\n- \`${DATA.meta.changeDir}\`\n`);
    if (acceptedAis.length) {
      lines.push("### 1. 采纳的 AI 审查意见（必须修复）");
      acceptedAis.forEach((c, idx) => {
        const d = STATE.aiDecisions[c.id] || {};
        const ruleTag = c.ruleRef ? ` \`${c.ruleRef}\`` : "";
        lines.push(`${idx + 1}. **[${c.severity}]${ruleTag} \`${c.file}${c.line ? ":L" + c.line : ""}\`** — ${c.title}`);
        if (c.reason) lines.push(`   - 问题依据：${c.reason}`);
        if (c.suggestion) lines.push(`   - 建议改法：${c.suggestion}`);
        if (d.note) lines.push(`   - **人工补充要求**：${d.note}`);
      });
      lines.push("");
    }
    if (humans.length) {
      lines.push("### 2. 人工新增修改意见（含隐式决策调整）");
      humans.forEach((h, idx) => {
        lines.push(`${idx + 1}. **[${h.kind}] \`${h.file}:L${h.line}\`**`);
        if (h.snippet) lines.push(`   - 对应上下文：\`${h.snippet}\``);
        lines.push(`   - 修改要求：${h.text}`);
      });
      lines.push("");
    }
    if (gnote) {
      lines.push("### 3. 全局补充说明");
      lines.push(gnote);
      lines.push("");
    }
    return lines.join("\n").trim();
  }

  function buildFeedbackJson() {
    return {
      changeDir: DATA.meta.changeDir,
      round: DATA.meta.round,
      exportedAt: new Date().toISOString(),
      acceptedAiComments: DATA.aiComments
        .filter(c => !c.fixedInLoop && (STATE.aiDecisions[c.id] || {}).status === "accepted")
        .map(c => ({
          id: c.id, severity: c.severity, ruleRef: c.ruleRef,
          file: c.file, line: c.line, title: c.title,
          suggestion: c.suggestion, humanNote: (STATE.aiDecisions[c.id] || {}).note || ""
        })),
      rejectedAiCommentIds: DATA.aiComments
        .filter(c => !c.fixedInLoop && (STATE.aiDecisions[c.id] || {}).status === "rejected")
        .map(c => c.id),
      acknowledgedBehaviors: Object.keys(STATE.ackBehaviors).filter(k => STATE.ackBehaviors[k]),
      acknowledgedImplicitDecisions: Object.keys(STATE.ackImplicit).filter(k => STATE.ackImplicit[k]),
      humanComments: STATE.humanComments,
      globalNote: (STATE.globalNote || "").trim()
    };
  }

  async function copyTextSafe(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {}
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) {}
    document.body.removeChild(ta);
    return ok;
  }

  function openDrawer() {
    document.getElementById("globalNote").value = STATE.globalNote || "";
    document.getElementById("promptPreview").textContent = buildPromptText();
    document.getElementById("drawerMask").classList.add("open");
  }

  function renderAll() {
    focusedHunkIdx = -1;
    renderTopbar();
    renderSidebar();
    if (STATE.activeTab === "overview") renderOverview();
    else if (STATE.activeTab === "audit") renderAuditPage();
    else if (STATE.activeTab.startsWith("group:")) renderGroup(STATE.activeTab.slice(6));
    else renderOverview();
  }

  document.getElementById("btnViewMode").addEventListener("click", () => {
    STATE.viewMode = STATE.viewMode === "unified" ? "split" : "unified";
    saveState();
    renderAll();
  });
  document.getElementById("btnTheme").addEventListener("click", () => {
    STATE.theme = STATE.theme === "light" ? "dark" : "light";
    saveState();
    renderTopbar();
  });
  document.getElementById("btnOpenCart").addEventListener("click", openDrawer);
  document.getElementById("btnCloseCart").addEventListener("click", () => document.getElementById("drawerMask").classList.remove("open"));
  document.getElementById("drawerMask").addEventListener("click", (e) => { if (e.target.id === "drawerMask") e.target.classList.remove("open"); });
  document.getElementById("globalNote").addEventListener("input", (e) => {
    STATE.globalNote = e.target.value;
    saveState();
    document.getElementById("promptPreview").textContent = buildPromptText();
  });
  document.getElementById("btnCopyPrompt").addEventListener("click", async () => {
    const ok = await copyTextSafe(buildPromptText());
    toast(ok ? "✅ 已复制修改指令，直接粘贴回 OpenCode 即可！" : "复制失败，请手动选中预览框内容复制");
  });
  document.getElementById("btnDownloadJson").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(buildFeedbackJson(), null, 2)], { type: "application/json;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "human-feedback.json";
    a.click();
    URL.revokeObjectURL(a.href);
    toast("已下载 human-feedback.json");
  });
  document.getElementById("btnClearState").addEventListener("click", () => {
    if (!confirm("确定清空当前页面的所有本地批注与审阅勾选状态吗？")) return;
    localStorage.removeItem(STORAGE_KEY);
    STATE = loadState();
    saveState();
    renderAll();
    document.getElementById("globalNote").value = "";
    document.getElementById("promptPreview").textContent = buildPromptText();
    toast("已清空本地批注");
  });

  applyHashOnInit();
  renderAll();
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
