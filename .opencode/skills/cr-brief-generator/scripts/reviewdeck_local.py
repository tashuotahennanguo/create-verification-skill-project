#!/usr/bin/env python3
"""
reviewdeck_local.py (v2) — 零第三方依赖的本地交互式 Java Spec CR 审阅台生成器（Python 3 标准库）

核心能力：
1. index  子命令：确定性采集 git diff + 新增未跟踪文件，并对 Java 连续多方法大 Hunk 自动按方法边界
                  做子 Hunk 拆分（标记 Class#method），使同一个类内不同功能的代码可拆分进不同功能组。
2. render 子命令：校验 100% Hunk 覆盖率（漏分组自动兜底），将原始完整 Diff 与 review-data.json
                  渲染为单文件离线 cr-review.html（含 Findings 索引、失败模式表、存量影响面、
                  垂直功能调用链导览条、文件角色标签/折叠与一键复制 AI 修改指令）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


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
}

# 严格匹配类顶层方法声明：恰好 4 空格或 1 Tab 缩进（后紧跟非空白）+ 必带返回类型 + 方法名 + '('
JAVA_METHOD_SIG_RE = re.compile(
    r"^(?: {4}|\t)(?=\S)"
    r"(?:(?:public|protected|private|static|final|synchronized|abstract|default|native)\s+)*"
    r"(?:<[^<>]+>\s+)?"
    r"(?P<ret>[A-Za-z_$][\w$<>\[\]?.,\s]*?)\s+"
    r"(?P<name>[a-zA-Z_$][\w$]*)\s*\([^;]*$"
)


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


def detect_java_method_name(line_text: str) -> Optional[str]:
    """严格判断一行是否为 Java 类顶层方法声明（4 空格或 1 Tab 缩进且含返回类型），返回方法名。"""
    if not line_text or line_text.lstrip().startswith(("//", "/*", "*", "@")):
        return None
    stripped = line_text.strip()
    if stripped.endswith(";") or "=" in stripped.split("(", 1)[0]:
        return None
    m = JAVA_METHOD_SIG_RE.match(line_text)
    if not m:
        return None
    ret_head = m.group("ret").strip().split()[0]
    name = m.group("name")
    if ret_head in JAVA_CONTROL_KEYWORDS or name in JAVA_CONTROL_KEYWORDS:
        return None
    # 返回类型不能包含非法语句运算符
    if any(ch in m.group("ret") for ch in ("(", ")", ";", "=", ":", "->")):
        return None
    before_name = line_text[: m.start("name")].rstrip()
    if before_name.endswith("."):
        return None
    return name


def rebuild_hunk_metadata(
    base_hunk: Dict[str, Any],
    sub_lines: List[Dict[str, Any]],
    symbol: str,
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
    return {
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
    }


def split_java_hunk_by_methods(hunk: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    对 .java 文件中的大 Hunk 按类顶层方法边界做子切分：
    - 把紧邻方法声明前的同缩进注解（@Transactional/@PostMapping/@Test 等）与 Javadoc 归属到该方法；
    - 单 Hunk 内包含 >=2 个顶层方法时自动切分为多个独立子 Hunk 并标注 Class#method；
    - 仅包含 1 个方法时也自动填充 symbol 字段便于分组阅读。
    """
    fpath = hunk.get("file", "")
    if not fpath.endswith(".java"):
        hunk.setdefault("symbol", "")
        return [hunk]

    class_name = Path(fpath).stem
    lines = hunk.get("lines", [])
    if not lines:
        hunk.setdefault("symbol", "")
        return [hunk]

    # 仅采集新增或修改过的顶层方法声明（跳过纯上下文行里恰好路过的老方法签名）
    method_starts: List[Tuple[int, str]] = []
    for idx, ln in enumerate(lines):
        if ln["type"] != "add":
            continue
        mname = detect_java_method_name(ln["text"])
        if not mname:
            continue
        # 向前归并紧贴本方法的注解、单行注释与 Javadoc 块
        start_idx = idx
        j = idx - 1
        in_javadoc = False
        while j >= 0:
            t = lines[j]["text"]
            st = t.strip()
            if not st:
                break
            if st.endswith("*/") and not in_javadoc:
                in_javadoc = True
                start_idx = j
                if st.startswith("/*"):
                    in_javadoc = False
                j -= 1
                continue
            if in_javadoc:
                start_idx = j
                if st.startswith("/*"):
                    in_javadoc = False
                j -= 1
                continue
            if (t.startswith("    ") or t.startswith("\t")) and (st.startswith("@") or st.startswith("//")):
                start_idx = j
                j -= 1
                continue
            break
        if method_starts and start_idx <= method_starts[-1][0]:
            continue
        method_starts.append((start_idx, f"{class_name}#{mname}"))

    if not method_starts:
        hunk.setdefault("symbol", "")
        return [hunk]

    if len(method_starts) == 1:
        hunk["symbol"] = method_starts[0][1]
        if not hunk.get("section") or hunk["section"].startswith(("public class", "class ")):
            hunk["section"] = method_starts[0][1]
            hunk["header"] = (
                f"@@ -{hunk['oldStart']},{hunk['oldCount']} +{hunk['newStart']},{hunk['newCount']} @@ "
                f"{method_starts[0][1]}"
            )
        return [hunk]

    # 构建切分区间：第 1 个方法前若只有无改动上下文行，合并进第 1 个方法；若有实质改动则保留为前缀块
    segments: List[Tuple[int, int, str]] = []
    first_start = method_starts[0][0]
    prefix_has_change = any(lines[k]["type"] != "ctx" for k in range(0, first_start))
    if first_start > 0 and prefix_has_change:
        segments.append((0, first_start, f"{class_name} (fields/preamble)"))
        seg_start_0 = first_start
    else:
        seg_start_0 = 0

    for idx_m, (m_start, sym) in enumerate(method_starts):
        s_begin = seg_start_0 if idx_m == 0 else m_start
        s_end = method_starts[idx_m + 1][0] if idx_m + 1 < len(method_starts) else len(lines)
        # 去掉末尾多余纯空行（把紧邻下个方法前的空行归到前一块末尾或保持干净）
        segments.append((s_begin, s_end, sym))

    sub_hunks: List[Dict[str, Any]] = []
    for s_begin, s_end, sym in segments:
        chunk_lines = lines[s_begin:s_end]
        if not chunk_lines:
            continue
        has_change = any(ln["type"] != "ctx" for ln in chunk_lines)
        if not has_change:
            if sub_hunks:
                # 合并纯上下文尾行到上一个子 hunk，避免产生零改动子块
                merged_lines = sub_hunks[-1]["lines"] + chunk_lines
                sub_hunks[-1] = rebuild_hunk_metadata(hunk, merged_lines, sub_hunks[-1]["symbol"])
            continue
        sub_hunks.append(rebuild_hunk_metadata(hunk, chunk_lines, sym))

    return sub_hunks if sub_hunks else [hunk]


def parse_unified_diff(
    diff_text: str,
    exclude_prefixes: Tuple[str, ...],
    start_hunk_id: int = 1,
    split_methods: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """解析 git unified diff 为结构化文件与 hunk 列表（支持 Java 方法级子拆分）。"""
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
        file_hunks: List[Dict[str, Any]] = []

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
                        hunk_lines.append({
                            "type": "add",
                            "oldLine": None,
                            "newLine": new_ln,
                            "text": hl[1:],
                        })
                        new_ln += 1
                        add_cnt += 1
                    elif hl.startswith("-") and not hl.startswith("---"):
                        hunk_lines.append({
                            "type": "del",
                            "oldLine": old_ln,
                            "newLine": None,
                            "text": hl[1:],
                        })
                        old_ln += 1
                        del_cnt += 1
                    elif hl.startswith("\\ No newline at end of file"):
                        pass
                    else:
                        text = hl[1:] if hl.startswith(" ") else hl
                        hunk_lines.append({
                            "type": "ctx",
                            "oldLine": old_ln,
                            "newLine": new_ln,
                            "text": text,
                        })
                        old_ln += 1
                        new_ln += 1
                    i += 1

                rel = normalize_rel_path(new_path or old_path)
                raw_hunk = {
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
                }
                if split_methods:
                    file_hunks.extend(split_java_hunk_by_methods(raw_hunk))
                else:
                    file_hunks.append(raw_hunk)
            else:
                i += 1

        rel_path = normalize_rel_path(new_path or old_path)
        if should_exclude(rel_path, exclude_prefixes) or is_binary:
            continue
        if not file_hunks and status != "RENAMED":
            continue

        files.append({
            "path": rel_path,
            "oldPath": normalize_rel_path(old_path) if old_path else None,
            "status": status,
            "additions": sum(h["additions"] for h in file_hunks),
            "deletions": sum(h["deletions"] for h in file_hunks),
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
    }
    # 新建小型 DTO/VO 类（<= 60 行）保留整文件单 hunk 方便阅读；大型新类按方法拆分
    if split_methods and len(raw_lines) > 60:
        hunks = split_java_hunk_by_methods(raw_hunk)
    else:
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
        "hunks": hunks,
    }
    return entry, seq


def cmd_index(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    exclude_prefixes = () if args.include_docs else DEFAULT_EXCLUDE_PREFIXES
    if args.exclude:
        exclude_prefixes = exclude_prefixes + tuple(args.exclude)

    base_ref = args.base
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
        diff_out, exclude_prefixes, start_hunk_id=1, split_methods=split_methods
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

    total_hunks = sum(len(f["hunks"]) for f in files)
    total_add = sum(f["additions"] for f in files)
    total_del = sum(f["deletions"] for f in files)

    index_payload = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "repo": repo.name,
        "branch": branch_out.strip() or "unknown",
        "headCommit": commit_out.strip() or "unknown",
        "baseRef": base_ref or "HEAD",
        "methodSplitEnabled": split_methods,
        "stats": {
            "files": len(files),
            "hunks": total_hunks,
            "additions": total_add,
            "deletions": total_del,
        },
        "files": files,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(index_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_lines = [
        f"# Diff Hunk Index ({index_payload['repo']} @ {index_payload['branch']} {index_payload['headCommit']})",
        f"# Files: {len(files)} | Hunks: {total_hunks} | +{total_add} / -{total_del} | MethodSplit: {split_methods}",
        "",
    ]
    for f in files:
        summary_lines.append(f"FILE [{f['status']}] {f['path']} (+{f['additions']}/-{f['deletions']})")
        for h in f["hunks"]:
            end_new = h["newStart"] + max(h["newCount"] - 1, 0)
            tag = h.get("symbol") or h.get("section") or ""
            sec = f" | {tag}" if tag else ""
            summary_lines.append(
                f"  HUNK #{h['id']}: L{h['newStart']}-L{end_new} (+{h['additions']}/-{h['deletions']}){sec}"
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
        "stats": index_payload["stats"],
    }, ensure_ascii=False))
    return 0


def normalize_groups_and_verify_coverage(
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

    assigned: set[int] = set()
    normalized_groups: List[Dict[str, Any]] = []

    raw_groups = review_data.get("groups") or []
    for idx, g in enumerate(raw_groups, start=1):
        resolved_ids: List[int] = []
        for raw_id in g.get("hunks", []):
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

        raw_flow = g.get("flow") or []
        flow_steps = [str(s) for s in raw_flow if str(s).strip()] if isinstance(raw_flow, list) else []

        normalized_groups.append({
            "id": g.get("id") or f"group-{idx}",
            "kind": str(g.get("kind", "feature")).lower(),
            "title": clean_title,
            "risk": str(g.get("risk", "medium")).lower(),
            "description": g.get("description") or "",
            "flow": flow_steps,
            "fileRoles": norm_roles,
            "hunkIds": resolved_ids,
        })

    uncovered = [hid for hid in all_hunk_ids if hid not in assigned]
    if uncovered:
        normalized_groups.append({
            "id": "group-uncovered-fallback",
            "kind": "shared",
            "title": "其他未分组变更（脚本自动兜底）",
            "risk": "medium",
            "description": "以下变更未在评审分组 JSON 中显式归类，已由确定性脚本自动补全展示，确保 100% 变更均被审阅。",
            "flow": [],
            "fileRoles": {},
            "hunkIds": uncovered,
        })

    return normalized_groups, uncovered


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

    index_data = json.loads(index_path.read_text(encoding="utf-8-sig"))
    review_data = json.loads(review_path.read_text(encoding="utf-8-sig"))

    groups, uncovered = normalize_groups_and_verify_coverage(index_data, review_data)

    raw_comments = review_data.get("findings") or review_data.get("draftComments") or []
    comments: List[Dict[str, Any]] = []
    for idx, c in enumerate(raw_comments, start=1):
        sev = str(c.get("severity", "P2")).upper()
        if sev not in {"P0", "P1", "P2"}:
            sev = "P2"
        line_val = c.get("line")
        try:
            line_num = int(line_val) if line_val is not None else 0
        except (TypeError, ValueError):
            line_num = 0
        comments.append({
            "id": c.get("id") or f"AI-{idx}",
            "severity": sev,
            "ruleRef": c.get("ruleRef") or c.get("rule") or "",
            "file": normalize_rel_path(str(c.get("file") or c.get("path") or "")),
            "line": line_num,
            "title": c.get("title") or "AI 审查建议",
            "reason": c.get("reason") or c.get("body") or "",
            "suggestion": c.get("suggestion") or "",
            "fixedInLoop": bool(c.get("fixedInLoop", False)),
        })

    # 归一化存量影响面（impactAnalysis）
    impact_items: List[Dict[str, Any]] = []
    for it in (review_data.get("impactAnalysis") or []):
        if not isinstance(it, dict):
            continue
        try:
            ln = int(it.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        impact_items.append({
            "component": it.get("component") or "",
            "file": normalize_rel_path(str(it.get("file") or "")),
            "line": ln,
            "affectedCallers": it.get("affectedCallers") or "",
            "compatibility": it.get("compatibility") or "✅ 向后兼容",
            "regressionCheck": it.get("regressionCheck") or "",
            "risk": str(it.get("risk", "low")).lower(),
        })

    # 归一化失败模式表（failureModes）
    failure_modes: List[Dict[str, Any]] = []
    for fm in (review_data.get("failureModes") or []):
        if not isinstance(fm, dict):
            continue
        try:
            ln = int(fm.get("line") or 0)
        except (TypeError, ValueError):
            ln = 0
        failure_modes.append({
            "scenario": fm.get("scenario") or "",
            "expected": fm.get("expected") or "",
            "evidence": fm.get("evidence") or "",
            "file": normalize_rel_path(str(fm.get("file") or "")),
            "line": ln,
            "status": fm.get("status") or "✅ 已验证",
        })

    payload = {
        "meta": {
            "title": review_data.get("title") or "Java Spec 代码评审",
            "changeDir": review_data.get("changeDir") or "",
            "round": review_data.get("round", 1),
            "verdict": str(review_data.get("verdict", "PASS")).upper(),
            "summary": review_data.get("summary") or "",
            "slopAudit": review_data.get("slopAudit") or "通过",
            "gates": review_data.get("gates") or {},
            "loopHistory": review_data.get("loopHistory") or "",
            "repo": index_data.get("repo", ""),
            "branch": index_data.get("branch", ""),
            "headCommit": index_data.get("headCommit", ""),
            "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "stats": index_data.get("stats", {}),
        "acMatrix": review_data.get("acMatrix") or [],
        "ruleSources": review_data.get("ruleSources") or [],
        "ruleLedger": review_data.get("ruleLedger") or [],
        "focusPoints": review_data.get("focusPoints") or [],
        "impactAnalysis": impact_items,
        "failureModes": failure_modes,
        "groups": groups,
        "files": index_data.get("files", []),
        "aiComments": comments,
    }

    html_doc = build_html_document(payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_doc, encoding="utf-8")

    total_hunks = index_data.get("stats", {}).get("hunks", 0)
    covered_by_llm = total_hunks - len(uncovered)
    coverage_pct = 100.0 if total_hunks == 0 else round(covered_by_llm * 100.0 / total_hunks, 1)

    print(json.dumps({
        "status": "OK",
        "htmlPath": str(out_path),
        "totalFiles": index_data.get("stats", {}).get("files", 0),
        "totalHunks": total_hunks,
        "groupsCount": len(groups),
        "llmHunkCoveragePct": coverage_pct,
        "fallbackHunks": uncovered,
        "aiCommentsCount": len(comments),
        "impactAnalysisCount": len(impact_items),
        "failureModesCount": len(failure_modes),
    }, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="本地交互式 Java Spec CR 审阅台生成器 (v2)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="采集 git diff 与新增文件并生成方法级 Hunk 索引")
    p_idx.add_argument("--repo", default=".", help="Git 仓库根目录（默认当前目录）")
    p_idx.add_argument("--base", default=None, help="可选基准 commit/branch（默认对比 HEAD）")
    p_idx.add_argument("--out", required=True, help="输出 diff-index.json 路径")
    p_idx.add_argument("--summary", default=None, help="可选输出紧凑可读的 diff-index.txt 路径")
    p_idx.add_argument("--include-docs", action="store_true", help="包含 docs/specs/ 与 .opencode/ 变更")
    p_idx.add_argument("--tracked-only", action="store_true", help="仅统计已跟踪文件，忽略新增未跟踪文件")
    p_idx.add_argument("--no-method-split", action="store_true", help="禁用 Java 方法边界子 Hunk 自动拆分")
    p_idx.add_argument("--exclude", action="append", default=[], help="额外排除的路径前缀（可多次指定）")
    p_idx.set_defaults(func=cmd_index)

    p_ren = sub.add_parser("render", help="合并 diff-index.json 与 review-data.json 渲染单文件 cr-review.html")
    p_ren.add_argument("--index", required=True, help="diff-index.json 路径")
    p_ren.add_argument("--review", required=True, help="review-data.json 路径")
    p_ren.add_argument("--out", required=True, help="输出 cr-review.html 路径")
    p_ren.set_defaults(func=cmd_render)

    args = parser.parse_args()
    return args.func(args)


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>__TITLE__</title>
<style>
  :root {
    --bg: #f6f8fa;
    --surface: #ffffff;
    --surface-2: #f1f5f9;
    --border: #d8dee4;
    --text: #1f2328;
    --muted: #59636e;
    --accent: #0969da;
    --accent-soft: #ddf4ff;
    --green: #1a7f37;
    --green-bg: #dafbe1;
    --green-line: #e6ffec;
    --green-num: #ccffd8;
    --red: #cf222e;
    --red-bg: #ffebe9;
    --red-line: #ffebe9;
    --red-num: #ffd7d5;
    --amber: #9a6700;
    --amber-bg: #fff8c5;
    --purple: #8250df;
    --purple-bg: #fbefff;
    --code-bg: #ffffff;
    --hunk-bg: #eef6ff;
    --highlight: #fff2a8;
    --shadow: 0 2px 8px rgba(31, 35, 40, 0.06);
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }
  [data-theme="dark"] {
    --bg: #0d1117;
    --surface: #161b22;
    --surface-2: #1f2630;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #58a6ff;
    --accent-soft: rgba(56, 139, 253, 0.16);
    --green: #3fb950;
    --green-bg: rgba(46, 160, 67, 0.2);
    --green-line: rgba(46, 160, 67, 0.15);
    --green-num: rgba(46, 160, 67, 0.3);
    --red: #f85149;
    --red-bg: rgba(248, 81, 73, 0.2);
    --red-line: rgba(248, 81, 73, 0.15);
    --red-num: rgba(248, 81, 73, 0.3);
    --amber: #d29922;
    --amber-bg: rgba(187, 128, 9, 0.2);
    --purple: #bc8cff;
    --purple-bg: rgba(163, 113, 247, 0.2);
    --code-bg: #0d1117;
    --hunk-bg: rgba(56, 139, 253, 0.12);
    --highlight: rgba(210, 153, 34, 0.32);
    --shadow: 0 4px 14px rgba(0, 0, 0, 0.35);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: var(--font-sans); background: var(--bg); color: var(--text);
    font-size: 14px; line-height: 1.5;
  }
  .topbar {
    position: sticky; top: 0; z-index: 40;
    background: var(--surface); border-bottom: 1px solid var(--border);
    padding: 12px 20px; display: flex; flex-wrap: wrap; align-items: center;
    justify-content: space-between; gap: 12px; box-shadow: var(--shadow);
  }
  .top-left { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .top-title { font-size: 16px; font-weight: 700; margin: 0; }
  .meta-sub { font-size: 12px; color: var(--muted); font-family: var(--font-mono); }
  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 2px 9px;
    border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid transparent;
    white-space: nowrap;
  }
  .b-pass { background: var(--green-bg); color: var(--green); }
  .b-warn { background: var(--amber-bg); color: var(--amber); }
  .b-block { background: var(--red-bg); color: var(--red); }
  .b-info { background: var(--accent-soft); color: var(--accent); }
  .b-purple { background: var(--purple-bg); color: var(--purple); }
  .b-muted { background: var(--surface-2); color: var(--muted); border-color: var(--border); }
  .b-high { background: var(--red-bg); color: var(--red); }
  .b-medium { background: var(--amber-bg); color: var(--amber); }
  .b-low { background: var(--green-bg); color: var(--green); }

  .top-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--text);
    padding: 6px 12px; border-radius: 6px; font-size: 13px; font-weight: 500;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition: background 0.15s, border-color 0.15s;
  }
  .btn:hover { background: var(--surface-2); }
  .btn-primary {
    background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 600;
  }
  .btn-primary:hover { filter: brightness(1.06); background: var(--accent); }
  .btn-sm { padding: 3px 9px; font-size: 12px; }
  .btn-success { background: var(--green); color: #fff; border-color: var(--green); }
  .btn-danger { color: var(--red); border-color: var(--red); }

  .layout {
    display: grid; grid-template-columns: 310px minmax(0, 1fr);
    min-height: calc(100vh - 60px);
  }
  .sidebar {
    background: var(--surface); border-right: 1px solid var(--border);
    padding: 14px 12px; position: sticky; top: 59px; height: calc(100vh - 59px);
    overflow-y: auto;
  }
  .nav-section-title {
    font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em;
    color: var(--muted); margin: 14px 8px 6px;
  }
  .nav-section-title:first-child { margin-top: 2px; }
  .nav-item {
    display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
    padding: 8px 10px; border-radius: 8px; cursor: pointer; margin-bottom: 4px;
    border: 1px solid transparent; transition: background 0.12s;
  }
  .nav-item:hover { background: var(--surface-2); }
  .nav-item.active {
    background: var(--accent-soft); border-color: var(--accent); color: var(--accent);
  }
  .nav-item-main { min-width: 0; flex: 1; }
  .nav-item-title { font-weight: 600; font-size: 13px; word-break: break-word; }
  .nav-item-sub { font-size: 11px; color: var(--muted); margin-top: 4px; display: flex; gap: 5px; flex-wrap: wrap; align-items: center; }
  .nav-check { margin-top: 2px; cursor: pointer; accent-color: var(--green); }

  .main { padding: 20px 24px 80px; min-width: 0; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 16px 18px; margin-bottom: 16px; box-shadow: var(--shadow);
  }
  .card h2 { margin: 0 0 10px; font-size: 15px; display: flex; align-items: center; gap: 8px; }
  .kpi-grid {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 12px; margin-bottom: 16px;
  }
  .kpi {
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px 14px;
  }
  .kpi.clickable { cursor: pointer; transition: border-color 0.15s; }
  .kpi.clickable:hover { border-color: var(--accent); }
  .kpi-label { font-size: 12px; color: var(--muted); }
  .kpi-val { font-size: 18px; font-weight: 700; margin-top: 4px; }
  .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 2px; }

  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td {
    text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border);
    vertical-align: top;
  }
  th { font-size: 12px; color: var(--muted); background: var(--surface-2); font-weight: 600; }
  .loc-link {
    color: var(--accent); font-family: var(--font-mono); font-size: 12px;
    text-decoration: none; cursor: pointer; border-bottom: 1px dashed var(--accent);
  }
  .loc-link:hover { opacity: 0.8; }

  .focus-list { margin: 0; padding-left: 18px; }
  .focus-list li { margin-bottom: 8px; }

  .group-header {
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 14px 18px; margin-bottom: 12px; box-shadow: var(--shadow);
  }
  .group-header-top {
    display: flex; justify-content: space-between; align-items: flex-start;
    gap: 12px; flex-wrap: wrap;
  }
  .group-desc { margin: 6px 0 0; color: var(--muted); font-size: 13px; }

  /* 调用链导览条 */
  .flow-strip {
    display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
    margin-top: 12px; padding: 10px 12px; border-radius: 8px;
    background: var(--surface-2); border: 1px solid var(--border);
  }
  .flow-label { font-size: 11px; font-weight: 700; color: var(--muted); margin-right: 4px; }
  .flow-node {
    font-family: var(--font-mono); font-size: 12px; padding: 3px 9px;
    border-radius: 6px; background: var(--surface); border: 1px solid var(--border);
    font-weight: 600;
  }
  .flow-arrow { color: var(--muted); font-weight: 700; font-size: 12px; }

  /* 本组文件速览条 */
  .file-outline {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    flex-wrap: wrap; margin-bottom: 12px; padding: 8px 12px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  }
  .outline-pills { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .outline-pill {
    display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px;
    border-radius: 6px; border: 1px solid var(--border); background: var(--surface-2);
    font-size: 12px; font-family: var(--font-mono); cursor: pointer;
  }
  .outline-pill:hover { border-color: var(--accent); color: var(--accent); }

  .file-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    margin-bottom: 16px; overflow: hidden; box-shadow: var(--shadow);
  }
  .file-header {
    background: var(--surface-2); padding: 9px 14px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    cursor: pointer; user-select: none; flex-wrap: wrap;
  }
  .file-path { font-family: var(--font-mono); font-size: 13px; font-weight: 600; word-break: break-all; }
  .stat-add { color: var(--green); font-family: var(--font-mono); font-weight: 600; }
  .stat-del { color: var(--red); font-family: var(--font-mono); font-weight: 600; }

  .diff-wrap { overflow-x: auto; background: var(--code-bg); }
  .diff-table {
    width: 100%; border-collapse: collapse; font-family: var(--font-mono);
    font-size: 12.5px; line-height: 1.55; table-layout: fixed;
  }
  .diff-table td { padding: 0; border: none; vertical-align: top; }
  .hunk-row td {
    background: var(--hunk-bg); color: var(--muted); padding: 4px 10px;
    font-size: 12px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border);
  }
  .hunk-sym { color: var(--accent); font-weight: 700; margin-right: 8px; }
  .ln-col {
    width: 48px; min-width: 48px; text-align: right; padding: 0 8px !important;
    color: var(--muted); user-select: none; border-right: 1px solid var(--border) !important;
    position: relative;
  }
  .sign-col { width: 20px; text-align: center; user-select: none; color: var(--muted); }
  .code-col {
    white-space: pre-wrap; word-break: break-all; padding: 0 10px 0 4px !important;
  }
  .diff-row.add .code-col, .diff-row.add .sign-col { background: var(--green-line); }
  .diff-row.add .ln-col { background: var(--green-num); }
  .diff-row.del .code-col, .diff-row.del .sign-col { background: var(--red-line); }
  .diff-row.del .ln-col { background: var(--red-num); }
  .diff-row.flash td { background: var(--highlight) !important; transition: background 0.8s; }

  .add-cmt-btn {
    position: absolute; left: 2px; top: 1px; width: 17px; height: 17px; line-height: 15px;
    text-align: center; border-radius: 4px; border: none; background: var(--accent);
    color: #fff; font-weight: 700; font-size: 13px; cursor: pointer;
    opacity: 0; transition: opacity 0.1s; padding: 0;
  }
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
  .human-card { border-left: 4px solid var(--accent); }
  .card-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 8px; flex-wrap: wrap; margin-bottom: 6px;
  }
  .card-body { font-size: 13px; white-space: pre-wrap; margin: 4px 0; }
  .card-actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; align-items: center; }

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
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.35); z-index: 60;
    display: none; justify-content: flex-end;
  }
  .drawer-mask.open { display: flex; }
  .drawer {
    width: min(620px, 95vw); height: 100vh; background: var(--surface);
    border-left: 1px solid var(--border); display: flex; flex-direction: column;
    box-shadow: -6px 0 24px rgba(0, 0, 0, 0.2);
  }
  .drawer-head {
    padding: 14px 18px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center;
  }
  .drawer-body { padding: 16px 18px; overflow-y: auto; flex: 1; }
  .drawer-foot {
    padding: 12px 18px; border-top: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
  }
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
  .empty-tip { color: var(--muted); font-size: 13px; padding: 10px 0; }

  @media (max-width: 900px) {
    .layout { grid-template-columns: 1fr; }
    .sidebar { position: static; height: auto; border-right: none; border-bottom: 1px solid var(--border); }
  }
</style>
</head>
<body>
  <header class="topbar">
    <div class="top-left">
      <div>
        <h1 class="top-title" id="topTitle"></h1>
        <div class="meta-sub" id="topMeta"></div>
      </div>
      <span class="badge" id="verdictBadge"></span>
      <span class="badge b-info" id="statsBadge"></span>
    </div>
    <div class="top-actions">
      <button class="btn" id="btnViewMode" title="切换 Unified / Split 双栏视图">视图：Unified</button>
      <button class="btn" id="btnTheme">浅色 / 深色</button>
      <button class="btn btn-primary" id="btnOpenCart">导出 AI 修改指令 (<span id="cartCount">0</span>)</button>
    </div>
  </header>

  <div class="layout">
    <aside class="sidebar" id="sidebar"></aside>
    <main class="main" id="mainArea"></main>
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
  const STORAGE_KEY = "reviewdeck_local_v2::" + (DATA.meta.changeDir || DATA.meta.title) + "::r" + (DATA.meta.round || 1);

  const defaultState = {
    viewMode: "unified",
    theme: "light",
    activeTab: "overview",
    findingFilter: "ALL",
    coreOnly: false,
    reviewedGroups: {},
    aiDecisions: {},
    humanComments: [],
    globalNote: ""
  };

  function loadState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        return Object.assign({}, defaultState, JSON.parse(raw));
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

  function resolveCommentGroupId(filePath, lineNum) {
    const norm = String(filePath || "").replace(/\\/g, "/").replace(/^\.\//, "");
    const f = fileByPath[norm];
    if (!f || !f.hunks || !f.hunks.length) return null;
    if (lineNum && lineNum > 0) {
      for (const h of f.hunks) {
        if (h.lines && h.lines.some(l => l.newLine === lineNum)) {
          return hunkToGroupId[h.id] || null;
        }
        const end = h.newStart + Math.max(h.newCount - 1, 0);
        if (lineNum >= h.newStart && lineNum <= end) {
          return hunkToGroupId[h.id] || null;
        }
      }
      let nearest = f.hunks[0];
      let bestDist = Math.abs(nearest.newStart - lineNum);
      for (const h of f.hunks) {
        const dist = Math.min(
          Math.abs(h.newStart - lineNum),
          Math.abs(h.newStart + Math.max(h.newCount - 1, 0) - lineNum)
        );
        if (dist < bestDist) {
          bestDist = dist;
          nearest = h;
        }
      }
      return hunkToGroupId[nearest.id] || null;
    }
    return hunkToGroupId[f.hunks[0].id] || null;
  }

  function groupDisplayTitle(gid) {
    const idx = DATA.groups.findIndex(g => g.id === gid);
    if (idx < 0) return "未分组";
    return (idx + 1) + ". " + DATA.groups[idx].title;
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2400);
  }

  const TOKEN_RE = /(\/\/.*$|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|@[A-Za-z_][A-Za-z0-9_]*|\b(?:package|import|public|private|protected|class|interface|enum|record|extends|implements|static|final|void|return|if|else|for|while|switch|case|default|try|catch|finally|throw|throws|new|this|super|boolean|int|long|double|float|byte|short|char|true|false|null|var|SELECT|FROM|WHERE|UPDATE|SET|INSERT|INTO|VALUES|DELETE|AND|OR|LIMIT|ORDER|BY|GROUP|AS)\b|\b\d+(?:\.\d+)?[LlFfDd]?\b)/gm;
  function highlightCode(text) {
    const raw = String(text == null ? "" : text);
    const trimmed = raw.trim();
    if (trimmed.startsWith("//") || trimmed.startsWith("*") || trimmed.startsWith("/*") || trimmed.startsWith("--")) {
      return '<span class="tok-cmt">' + esc(raw) + '</span>';
    }
    let out = "";
    let last = 0;
    TOKEN_RE.lastIndex = 0;
    let m;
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
    // 未显式声明时按 Java 路径自动推断角色
    const p = String(fpath || "").toLowerCase();
    if (p.includes("/test/") || p.endsWith("test.java")) return '<span class="badge b-pass">单测</span>';
    if (p.includes("/controller/")) return '<span class="badge b-purple">入口</span>';
    if (p.includes("/service/")) return '<span class="badge b-high">核心逻辑</span>';
    if (p.includes("/mapper/") || p.endsWith(".xml") || p.endsWith(".sql")) return '<span class="badge b-warn">SQL/数据</span>';
    if (p.includes("/dto/") || p.includes("/entity/")) return '<span class="badge b-muted">DTO/模型</span>';
    return '<span class="badge b-muted">改动</span>';
  }

  function isBoilerplateRole(roleInfo, fpath) {
    if (roleInfo && typeof roleInfo.defaultCollapsed === "boolean") {
      return roleInfo.defaultCollapsed;
    }
    if (roleInfo && (roleInfo.role === "dto" || roleInfo.role === "shared")) return true;
    const p = String(fpath || "").toLowerCase();
    return p.includes("/dto/") || p.includes("/entity/");
  }

  function sevBadge(sev) {
    if (sev === "P0") return '<span class="badge b-block">P0 阻断</span>';
    if (sev === "P1") return '<span class="badge b-warn">P1 高风险</span>';
    return '<span class="badge b-info">P2 建议</span>';
  }

  function countActionableItems() {
    let n = 0;
    for (const c of DATA.aiComments) {
      const d = STATE.aiDecisions[c.id];
      if (d && d.status === "accepted") n++;
    }
    n += STATE.humanComments.length;
    if ((STATE.globalNote || "").trim()) n++;
    return n;
  }

  function updateCartBadge() {
    document.getElementById("cartCount").textContent = String(countActionableItems());
  }

  function renderTopbar() {
    document.documentElement.setAttribute("data-theme", STATE.theme);
    document.getElementById("topTitle").textContent = DATA.meta.title || "Java Spec CR 审阅台";
    document.getElementById("topMeta").textContent =
      [DATA.meta.repo, DATA.meta.branch, DATA.meta.headCommit, DATA.meta.changeDir, "Round " + DATA.meta.round]
        .filter(Boolean).join(" · ");

    const v = DATA.meta.verdict || "PASS";
    const vb = document.getElementById("verdictBadge");
    vb.textContent = "结论: " + v;
    vb.className = "badge " + (v === "PASS" ? "b-pass" : v === "BLOCKED" ? "b-block" : "b-warn");

    const st = DATA.stats || {};
    document.getElementById("statsBadge").textContent =
      (st.files || 0) + " 文件 · +" + (st.additions || 0) + " / -" + (st.deletions || 0);
    document.getElementById("btnViewMode").textContent =
      "视图：" + (STATE.viewMode === "unified" ? "Unified" : "Split 双栏");
    updateCartBadge();
  }

  function renderSidebar() {
    const sb = document.getElementById("sidebar");
    const p0 = DATA.aiComments.filter(c => c.severity === "P0" && !c.fixedInLoop).length;
    const p1 = DATA.aiComments.filter(c => c.severity === "P1" && !c.fixedInLoop).length;
    const p2 = DATA.aiComments.filter(c => c.severity === "P2" && !c.fixedInLoop).length;

    let html = '<div class="nav-section-title">一页拍板总览（Go / No-Go）</div>';
    html += `
      <div class="nav-item ${STATE.activeTab === "overview" ? "active" : ""}" data-tab="overview">
        <div class="nav-item-main">
          <div class="nav-item-title">总览 · 失败模式 · 影响面 · 规范</div>
          <div class="nav-item-sub">
            <span>P0:${p0} P1:${p1} P2:${p2}</span>
            <span>失败模式:${DATA.failureModes.length}</span>
            <span>影响面:${DATA.impactAnalysis.length}</span>
          </div>
        </div>
      </div>
    `;

    html += '<div class="nav-section-title">代码审阅分组（按功能 / 影响面）</div>';
    if (!DATA.groups.length) {
      html += '<div class="empty-tip" style="padding:8px;">当前工作区暂无代码 Diff</div>';
    }
    DATA.groups.forEach((g, idx) => {
      const filesSet = new Set(g.hunkIds.map(id => hunkById[id] && hunkById[id].file).filter(Boolean));
      const gAis = DATA.aiComments.filter(c => !c.fixedInLoop && resolveCommentGroupId(c.file, c.line) === g.id);
      const gp0 = gAis.filter(c => c.severity === "P0").length;
      const gp1 = gAis.filter(c => c.severity === "P1").length;
      const gp2 = gAis.filter(c => c.severity === "P2").length;
      const gHuman = STATE.humanComments.filter(h => resolveCommentGroupId(h.file, h.line) === g.id).length;
      const sevTags = [
        gp0 ? '<span class="badge b-block" style="padding:0 6px;font-size:11px;">P0:' + gp0 + '</span>' : '',
        gp1 ? '<span class="badge b-warn" style="padding:0 6px;font-size:11px;">P1:' + gp1 + '</span>' : '',
        gp2 ? '<span class="badge b-info" style="padding:0 6px;font-size:11px;">P2:' + gp2 + '</span>' : '',
        gHuman ? '<span class="badge b-muted" style="padding:0 6px;font-size:11px;">人工:' + gHuman + '</span>' : ''
      ].filter(Boolean).join("");
      const checked = !!STATE.reviewedGroups[g.id];
      const active = STATE.activeTab === "group:" + g.id;
      html += `
        <div class="nav-item ${active ? "active" : ""}" data-tab="group:${esc(g.id)}">
          <div class="nav-item-main">
            <div class="nav-item-title">${idx + 1}. ${esc(g.title)}</div>
            <div class="nav-item-sub">
              ${kindBadge(g.kind)}
              ${riskBadge(g.risk)}
              <span>${filesSet.size} 文件</span>
              ${sevTags}
            </div>
          </div>
          <input type="checkbox" class="nav-check" data-check-group="${esc(g.id)}" ${checked ? "checked" : ""} title="标记该组已审阅" />
        </div>
      `;
    });

    sb.innerHTML = html;
    sb.querySelectorAll(".nav-item").forEach(el => {
      el.addEventListener("click", (e) => {
        if (e.target.classList.contains("nav-check")) return;
        STATE.activeTab = el.getAttribute("data-tab");
        saveState();
        renderAll();
      });
    });
    sb.querySelectorAll(".nav-check").forEach(chk => {
      chk.addEventListener("change", () => {
        const gid = chk.getAttribute("data-check-group");
        STATE.reviewedGroups[gid] = chk.checked;
        saveState();
      });
    });
  }

  function jumpToLocation(filePath, lineNum) {
    const norm = String(filePath || "").replace(/\\/g, "/").replace(/^\.\//, "");
    const targetGroupId = resolveCommentGroupId(norm, lineNum);
    if (!targetGroupId) {
      toast("未在本次 Diff 中找到位置: " + norm + (lineNum ? ":" + lineNum : ""));
      return;
    }
    STATE.activeTab = "group:" + targetGroupId;
    saveState();
    renderAll();

    setTimeout(() => {
      // 确保目标文件卡片处于展开状态
      const card = document.querySelector(`[data-file-card="${CSS.escape(norm)}"]`);
      if (card) {
        const body = card.querySelector(".file-body");
        if (body) body.style.display = "";
      }
      const sel = lineNum
        ? `[data-file="${CSS.escape(norm)}"][data-line="${lineNum}"]`
        : `[data-file-card="${CSS.escape(norm)}"]`;
      const target = document.querySelector(sel) || card;
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.add("flash");
        setTimeout(() => target.classList.remove("flash"), 1400);
      }
    }, 60);
  }

  function bindLocationLinks(root) {
    root.querySelectorAll("[data-jump-file]").forEach(el => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        jumpToLocation(el.getAttribute("data-jump-file"), Number(el.getAttribute("data-jump-line") || 0));
      });
    });
  }

  function renderOverview() {
    const m = DATA.meta;
    const gates = m.gates || {};
    const rulePass = DATA.ruleLedger.filter(r => String(r.status || "").includes("合规") || r.status === "PASS").length;
    const ruleFail = DATA.ruleLedger.filter(r => String(r.status || "").includes("违规") || r.status === "FAIL").length;
    const p0 = DATA.aiComments.filter(c => c.severity === "P0" && !c.fixedInLoop).length;
    const p1 = DATA.aiComments.filter(c => c.severity === "P1" && !c.fixedInLoop).length;
    const p2 = DATA.aiComments.filter(c => c.severity === "P2" && !c.fixedInLoop).length;
    const fmOk = DATA.failureModes.filter(f => String(f.status || "").includes("✅") || f.status === "PASS").length;

    let html = `
      <div class="kpi-grid">
        <div class="kpi">
          <div class="kpi-label">编译 / 单测门禁</div>
          <div class="kpi-val">${esc(gates.tests || "已执行")}</div>
          <div class="kpi-sub">编译：${esc(gates.compile || "✅")} · 静态：${esc(gates.staticAnalysis || "—")}</div>
        </div>
        <div class="kpi clickable" data-scroll-card="findingsIndexCard">
          <div class="kpi-label">AI 审查发现（点击查看）</div>
          <div class="kpi-val">P0:${p0} · P1:${p1} · P2:${p2}</div>
          <div class="kpi-sub">去 AI 味审计：${esc(m.slopAudit || "通过")}</div>
        </div>
        <div class="kpi clickable" data-scroll-card="failureModesCard">
          <div class="kpi-label">失败模式防御（点击查看）</div>
          <div class="kpi-val">${fmOk} / ${DATA.failureModes.length} 项已覆盖</div>
          <div class="kpi-sub">并发 / 越权 / 回滚 / 脏数据兜底</div>
        </div>
        <div class="kpi clickable" data-scroll-card="impactCard">
          <div class="kpi-label">存量影响面（点击查看）</div>
          <div class="kpi-val">${DATA.impactAnalysis.length} 处存量关联</div>
          <div class="kpi-sub">规范合规：${rulePass}/${DATA.ruleLedger.length}${ruleFail ? '（违规 ' + ruleFail + '）' : ''}</div>
        </div>
      </div>

      <div class="card">
        <h2>1. 一页评审摘要</h2>
        <p style="margin:0 0 8px;">${esc(m.summary || "暂无摘要")}</p>
        ${m.loopHistory ? '<div class="meta-sub">自动回环记录：' + esc(m.loopHistory) + '</div>' : ''}
      </div>
    `;

    // 2. 失败模式表（老 Reviewer 视角：出问题会怎样）
    html += '<div class="card" id="failureModesCard"><h2>2. 失败模式表（出问题会怎样？）</h2>';
    if (!DATA.failureModes.length) {
      html += '<div class="empty-tip">未提供失败模式分析。</div>';
    } else {
      html += '<table><thead><tr><th style="width:180px;">故障 / 异常场景</th><th>预期系统行为（状态码 / 回滚 / 副作用）</th><th style="width:270px;">保障机制与证据</th><th style="width:92px;">状态</th></tr></thead><tbody>';
      for (const fm of DATA.failureModes) {
        const evLoc = fm.file
          ? `<a class="loc-link" data-jump-file="${esc(fm.file)}" data-jump-line="${fm.line || 0}">${esc(fm.file.split("/").slice(-1)[0])}${fm.line ? ":L" + fm.line : ""}</a> `
          : "";
        html += `<tr>
          <td><strong>${esc(fm.scenario)}</strong></td>
          <td>${esc(fm.expected)}</td>
          <td>${evLoc}${esc(fm.evidence)}</td>
          <td>${esc(fm.status)}</td>
        </tr>`;
      }
      html += '</tbody></table>';
    }
    html += '</div>';

    // 3. AI 审查发现索引
    const activeAis = DATA.aiComments.filter(c => !c.fixedInLoop);
    const fFilter = STATE.findingFilter || "ALL";
    const filteredAis = fFilter === "ALL" ? activeAis : activeAis.filter(c => c.severity === fFilter);
    html += `
      <div class="card" id="findingsIndexCard">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
          <h2 style="margin:0;">3. AI 审查发现索引（Findings Index）</h2>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn btn-sm ${fFilter === "ALL" ? "btn-primary" : ""}" data-ff="ALL">全部 (${activeAis.length})</button>
            <button class="btn btn-sm ${fFilter === "P0" ? "btn-primary" : ""}" data-ff="P0">P0 (${p0})</button>
            <button class="btn btn-sm ${fFilter === "P1" ? "btn-primary" : ""}" data-ff="P1">P1 (${p1})</button>
            <button class="btn btn-sm ${fFilter === "P2" ? "btn-primary" : ""}" data-ff="P2">P2 (${p2})</button>
          </div>
        </div>
    `;
    if (!activeAis.length) {
      html += '<div class="empty-tip">本轮评审未发现未决问题（P0=0 / P1=0 / P2=0）。</div>';
    } else if (!filteredAis.length) {
      html += `<div class="empty-tip">当前筛选条件（${esc(fFilter)}）下无发现项。</div>`;
    } else {
      html += '<table><thead><tr><th style="width:86px;">级别</th><th style="width:230px;">位置 / 所属分组</th><th>问题与建议</th><th style="width:84px;">状态</th><th style="width:162px;">快捷操作</th></tr></thead><tbody>';
      for (const c of filteredAis) {
        const dec = STATE.aiDecisions[c.id] || { status: "pending", note: "" };
        const stBadge = dec.status === "accepted"
          ? '<span class="badge b-pass">已采纳</span>'
          : dec.status === "rejected"
            ? '<span class="badge b-muted">已忽略</span>'
            : '<span class="badge b-warn">待决定</span>';
        const gid = resolveCommentGroupId(c.file, c.line);
        const shortFile = c.file.split("/").slice(-1)[0] || c.file;
        html += `<tr>
          <td>${sevBadge(c.severity)}</td>
          <td>
            <a class="loc-link" data-jump-file="${esc(c.file)}" data-jump-line="${c.line || 0}" title="${esc(c.file)}">${esc(shortFile)}${c.line ? ":L" + c.line : ""}</a>
            <div class="meta-sub" style="margin-top:3px;">${esc(groupDisplayTitle(gid))}</div>
          </td>
          <td>
            <div><strong>${esc(c.title)}</strong> ${c.ruleRef ? '<span class="badge b-muted" style="font-size:11px;">' + esc(c.ruleRef) + '</span>' : ''}</div>
            <div style="color:var(--muted);font-size:12px;margin-top:3px;">${esc(c.reason)}</div>
          </td>
          <td>${stBadge}</td>
          <td>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">
              <button class="btn btn-sm ${dec.status === "accepted" ? "btn-success" : ""}" data-ov-ai-act="accept" data-ai-id="${esc(c.id)}">采纳</button>
              <button class="btn btn-sm" data-ov-ai-act="reject" data-ai-id="${esc(c.id)}">忽略</button>
              <button class="btn btn-sm" data-jump-file="${esc(c.file)}" data-jump-line="${c.line || 0}">跳转</button>
            </div>
          </td>
        </tr>`;
      }
      html += '</tbody></table>';
    }
    html += '</div>';

    // 4. 存量影响面与回归涟漪（Blast Radius）
    html += '<div class="card" id="impactCard"><h2>4. 存量影响面与回归涟漪（Blast Radius）</h2>';
    if (!DATA.impactAnalysis.length) {
      html += '<div class="empty-tip">本次改动未触及既有共享契约或存量核心方法（纯增量改动）。</div>';
    } else {
      html += '<table><thead><tr><th style="width:220px;">被改动存量组件</th><th>波及的现有调用方 / 业务链路</th><th style="width:130px;">向后兼容性</th><th style="width:170px;">回归验证状态</th></tr></thead><tbody>';
      for (const im of DATA.impactAnalysis) {
        const loc = im.file
          ? `<a class="loc-link" data-jump-file="${esc(im.file)}" data-jump-line="${im.line || 0}">${esc(im.component || im.file.split("/").slice(-1)[0])}${im.line ? ":L" + im.line : ""}</a>`
          : `<strong>${esc(im.component)}</strong>`;
        html += `<tr>
          <td>${loc}<div style="margin-top:4px;">${riskBadge(im.risk)}</div></td>
          <td>${esc(im.affectedCallers)}</td>
          <td>${esc(im.compatibility)}</td>
          <td>${esc(im.regressionCheck)}</td>
        </tr>`;
      }
      html += '</tbody></table>';
    }
    html += '</div>';

    // 5. Focus Points
    html += '<div class="card"><h2>5. 重点人工复核清单（Focus Points）</h2>';
    if (!DATA.focusPoints.length) {
      html += '<div class="empty-tip">暂无额外高风险人工核查点。</div>';
    } else {
      html += '<ol class="focus-list">';
      for (const fp of DATA.focusPoints) {
        const locHtml = fp.file
          ? `<a class="loc-link" data-jump-file="${esc(fp.file)}" data-jump-line="${fp.line || 0}">${esc(fp.file.split("/").slice(-1)[0])}${fp.line ? ":L" + fp.line : ""}</a> `
          : "";
        html += `<li>${locHtml}<strong>${esc(fp.topic || "")}</strong>：${esc(fp.reason || "")}</li>`;
      }
      html += '</ol>';
    }
    html += '</div>';

    // 6. Spec AC Matrix
    html += '<div class="card"><h2>6. Spec 验收标准达成矩阵</h2>';
    if (!DATA.acMatrix.length) {
      html += '<div class="empty-tip">未提供 AC 矩阵。</div>';
    } else {
      html += '<table><thead><tr><th>AC</th><th>验收标准</th><th>实现落点</th><th>验证单测</th><th>状态</th></tr></thead><tbody>';
      for (const ac of DATA.acMatrix) {
        html += `<tr>
          <td><strong>${esc(ac.id)}</strong></td>
          <td>${esc(ac.summary)}</td>
          <td style="font-family:var(--font-mono);font-size:12px;">${esc(ac.impl)}</td>
          <td style="font-family:var(--font-mono);font-size:12px;">${esc(ac.test)}</td>
          <td>${esc(ac.status)}</td>
        </tr>`;
      }
      html += '</tbody></table>';
    }
    html += '</div>';

    // 7. Rule Compliance Ledger
    html += '<div class="card"><h2>7. 团队规范合规核对表</h2>';
    if (DATA.ruleSources.length) {
      html += '<div class="meta-sub" style="margin-bottom:8px;">已加载规范源：' + esc(DATA.ruleSources.join(" · ")) + '</div>';
    }
    if (!DATA.ruleLedger.length) {
      html += '<div class="empty-tip">本次变更未命中额外团队红线规则。</div>';
    } else {
      html += '<table><thead><tr><th>规则</th><th>来源</th><th>级别</th><th>核验状态</th><th>证据 / 违规位置</th></tr></thead><tbody>';
      for (const r of DATA.ruleLedger) {
        const ev = r.file
          ? `<a class="loc-link" data-jump-file="${esc(r.file)}" data-jump-line="${r.line || 0}">${esc(r.file.split("/").slice(-1)[0])}${r.line ? ":L" + r.line : ""}</a> ${esc(r.evidence || "")}`
          : esc(r.evidence || "");
        html += `<tr>
          <td><strong>${esc(r.id)}</strong> ${esc(r.summary || "")}</td>
          <td style="font-family:var(--font-mono);font-size:12px;">${esc(r.source)}</td>
          <td>${sevBadge(r.severity || "P2")}</td>
          <td>${esc(r.status)}</td>
          <td>${ev}</td>
        </tr>`;
      }
      html += '</tbody></table>';
    }
    html += '</div>';

    const main = document.getElementById("mainArea");
    main.innerHTML = html;
    bindLocationLinks(main);

    main.querySelectorAll("[data-scroll-card]").forEach(el => {
      el.addEventListener("click", () => {
        const t = document.getElementById(el.getAttribute("data-scroll-card"));
        if (t) t.scrollIntoView({ behavior: "smooth", block: "start" });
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
        saveState();
        renderAll();
      });
    });
  }

  function renderSingleAiCard(c) {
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
          <button class="btn btn-sm ${dec.status === "accepted" ? "btn-success" : ""}" data-ai-act="accept" data-ai-id="${esc(c.id)}">采纳让 AI 改</button>
          <button class="btn btn-sm" data-ai-act="note" data-ai-id="${esc(c.id)}">补充说明</button>
          <button class="btn btn-sm" data-ai-act="reject" data-ai-id="${esc(c.id)}">忽略</button>
        </div>
      </div>
    `;
  }

  function renderInlineThreads(filePath, lineNum) {
    const ais = DATA.aiComments.filter(c => c.file === filePath && c.line === lineNum);
    const humans = STATE.humanComments.filter(c => c.file === filePath && c.line === lineNum);
    if (!ais.length && !humans.length) return "";

    let out = ais.map(renderSingleAiCard).join("");
    for (const h of humans) {
      out += `
        <div class="human-card">
          <div class="card-head">
            <div>
              <span class="badge b-info">人工批注 · ${esc(h.kind)}</span>
              <span class="meta-sub" style="margin-left:6px;">L${h.line}</span>
            </div>
            <button class="btn btn-sm btn-danger" data-del-human="${esc(h.id)}">删除</button>
          </div>
          <div class="card-body">${esc(h.text)}</div>
        </div>
      `;
    }
    return out;
  }

  function renderHunkHeaderRow(hunk, colspan) {
    const sym = hunk.symbol ? `<span class="hunk-sym">${esc(hunk.symbol)}</span>` : "";
    return `<tr class="hunk-row"><td colspan="${colspan}">${sym}${esc(hunk.header)} <span style="float:right;">Hunk #${hunk.id}</span></td></tr>`;
  }

  function renderUnifiedHunk(hunk) {
    let rows = renderHunkHeaderRow(hunk, 4);
    for (const ln of hunk.lines) {
      const sign = ln.type === "add" ? "+" : ln.type === "del" ? "-" : " ";
      const anchorLine = ln.newLine != null ? ln.newLine : (ln.oldLine || 0);
      const canComment = ln.newLine != null;
      const plusBtn = canComment
        ? `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${ln.newLine}" data-snippet="${esc(ln.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`
        : "";
      rows += `
        <tr class="diff-row ${ln.type}" data-file="${esc(hunk.file)}" data-line="${anchorLine}">
          <td class="ln-col">${plusBtn}${ln.oldLine != null ? ln.oldLine : ""}</td>
          <td class="ln-col">${ln.newLine != null ? ln.newLine : ""}</td>
          <td class="sign-col">${sign}</td>
          <td class="code-col">${highlightCode(ln.text)}</td>
        </tr>
      `;
      if (canComment) {
        const threadHtml = renderInlineThreads(hunk.file, ln.newLine);
        if (threadHtml) {
          rows += `<tr><td colspan="4" class="inline-thread-cell">${threadHtml}</td></tr>`;
        }
        rows += `<tr class="editor-slot" data-slot-file="${esc(hunk.file)}" data-slot-line="${ln.newLine}" style="display:none;"><td colspan="4" class="inline-thread-cell"></td></tr>`;
      }
    }
    return rows;
  }

  function renderSplitHunk(hunk) {
    let rows = renderHunkHeaderRow(hunk, 6);
    const list = hunk.lines;
    let i = 0;
    while (i < list.length) {
      const cur = list[i];
      if (cur.type === "ctx") {
        const plusBtn = `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${cur.newLine}" data-snippet="${esc(cur.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`;
        rows += `
          <tr class="diff-row ctx" data-file="${esc(hunk.file)}" data-line="${cur.newLine}">
            <td class="ln-col">${cur.oldLine}</td><td class="sign-col"> </td><td class="code-col">${highlightCode(cur.text)}</td>
            <td class="ln-col">${plusBtn}${cur.newLine}</td><td class="sign-col"> </td><td class="code-col">${highlightCode(cur.text)}</td>
          </tr>
        `;
        const th = renderInlineThreads(hunk.file, cur.newLine);
        if (th) rows += `<tr><td colspan="6" class="inline-thread-cell">${th}</td></tr>`;
        rows += `<tr class="editor-slot" data-slot-file="${esc(hunk.file)}" data-slot-line="${cur.newLine}" style="display:none;"><td colspan="6" class="inline-thread-cell"></td></tr>`;
        i++;
      } else {
        const dels = [];
        const adds = [];
        while (i < list.length && list[i].type === "del") { dels.push(list[i]); i++; }
        while (i < list.length && list[i].type === "add") { adds.push(list[i]); i++; }
        const maxLen = Math.max(dels.length, adds.length);
        for (let k = 0; k < maxLen; k++) {
          const d = dels[k];
          const a = adds[k];
          const plusBtn = a
            ? `<button class="add-cmt-btn" data-open-editor="1" data-file="${esc(hunk.file)}" data-line="${a.newLine}" data-snippet="${esc(a.text.trim().slice(0, 120))}" title="在此行添加修改建议">+</button>`
            : "";
          rows += `
            <tr class="diff-row" data-file="${esc(hunk.file)}" data-line="${a ? a.newLine : (d ? d.oldLine : 0)}">
              <td class="ln-col" style="${d ? "background:var(--red-num)" : ""}">${d ? d.oldLine : ""}</td>
              <td class="sign-col" style="${d ? "background:var(--red-line)" : ""}">${d ? "-" : ""}</td>
              <td class="code-col" style="${d ? "background:var(--red-line)" : ""}">${d ? highlightCode(d.text) : ""}</td>
              <td class="ln-col" style="${a ? "background:var(--green-num)" : ""}">${plusBtn}${a ? a.newLine : ""}</td>
              <td class="sign-col" style="${a ? "background:var(--green-line)" : ""}">${a ? "+" : ""}</td>
              <td class="code-col" style="${a ? "background:var(--green-line)" : ""}">${a ? highlightCode(a.text) : ""}</td>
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
    return rows;
  }

  function renderGroup(groupId) {
    const group = DATA.groups.find(g => g.id === groupId);
    if (!group) {
      STATE.activeTab = "overview";
      renderOverview();
      return;
    }

    const fileOrder = [];
    const hunksByFile = {};
    for (const hid of group.hunkIds) {
      const h = hunkById[hid];
      if (!h) continue;
      if (!hunksByFile[h.file]) {
        hunksByFile[h.file] = [];
        fileOrder.push(h.file);
      }
      hunksByFile[h.file].push(h);
    }

    const isDone = !!STATE.reviewedGroups[group.id];
    const flowHtml = (group.flow && group.flow.length)
      ? `<div class="flow-strip"><span class="flow-label">执行链路</span>${group.flow.map(s => `<span class="flow-node">${esc(s)}</span>`).join('<span class="flow-arrow">→</span>')}</div>`
      : "";

    let html = `
      <div class="group-header">
        <div class="group-header-top">
          <div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              ${kindBadge(group.kind)}
              <strong style="font-size:16px;">${esc(group.title)}</strong>
              ${riskBadge(group.risk)}
              <span class="badge b-muted">${fileOrder.length} 文件 · ${group.hunkIds.length} 代码块</span>
            </div>
            <p class="group-desc">${esc(group.description || "按调用链路顺序审阅；鼠标悬停代码行左侧点击 + 即可直接添加修改建议。")}</p>
          </div>
          <button class="btn ${isDone ? "btn-success" : ""}" id="btnToggleGroupDone">
            ${isDone ? "✅ 本组已审阅" : "标记本组已审阅"}
          </button>
        </div>
        ${flowHtml}
      </div>
    `;

    // 本组文件速览条 + 仅看核心/展开全部开关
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
        <div class="outline-pills">${outlinePills}</div>
        <button class="btn btn-sm ${STATE.coreOnly ? "btn-primary" : ""}" id="btnToggleCoreOnly">
          ${STATE.coreOnly ? "当前：折叠胶水/DTO（点此展开全部）" : "折叠 DTO / 胶水代码"}
        </button>
      </div>
    `;

    for (const fpath of fileOrder) {
      const fMeta = fileByPath[fpath] || { status: "MODIFIED", additions: 0, deletions: 0 };
      const fHunks = hunksByFile[fpath];
      const fAdd = fHunks.reduce((s, h) => s + (h.additions || 0), 0);
      const fDel = fHunks.reduce((s, h) => s + (h.deletions || 0), 0);
      const fLineSet = new Set();
      fHunks.forEach(h => h.lines.forEach(l => { if (l.newLine != null) fLineSet.add(l.newLine); }));

      const orphanAis = DATA.aiComments.filter(
        c => c.file === fpath && resolveCommentGroupId(c.file, c.line) === group.id && (!c.line || !fLineSet.has(c.line))
      );
      let orphanHtml = "";
      if (orphanAis.length) {
        orphanHtml = '<div style="padding:10px 14px;background:var(--bg);border-bottom:1px solid var(--border);">'
          + orphanAis.map(renderSingleAiCard).join("")
          + '</div>';
      }

      const tableRows = fHunks.map(h =>
        STATE.viewMode === "split" ? renderSplitHunk(h) : renderUnifiedHunk(h)
      ).join("");

      const rInfo = rolesMap[fpath];
      const collapsed = STATE.coreOnly && isBoilerplateRole(rInfo, fpath);
      const symSummary = fHunks.map(h => h.symbol).filter(Boolean);
      const symHint = symSummary.length
        ? `<span class="meta-sub" style="margin-left:6px;">(${esc(symSummary.slice(0, 3).join(", "))}${symSummary.length > 3 ? " 等" + symSummary.length + "处" : ""})</span>`
        : "";

      html += `
        <section class="file-card" data-file-card="${esc(fpath)}">
          <div class="file-header" data-toggle-file="${esc(fpath)}">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              ${roleBadge(rInfo, fpath)}
              <span class="badge b-muted">${esc(fMeta.status)}</span>
              <span class="file-path">${esc(fpath)}</span>
              ${symHint}
            </div>
            <div>
              <span class="stat-add">+${fAdd}</span>
              <span class="stat-del" style="margin-left:6px;">-${fDel}</span>
            </div>
          </div>
          <div class="file-body" style="${collapsed ? "display:none;" : ""}">
            ${orphanHtml}
            <div class="diff-wrap">
              <table class="diff-table">
                ${STATE.viewMode === "split"
                  ? '<colgroup><col style="width:48px"><col style="width:20px"><col style="width:calc(50% - 68px)"><col style="width:48px"><col style="width:20px"><col style="width:calc(50% - 68px)"></colgroup>'
                  : '<colgroup><col style="width:48px"><col style="width:48px"><col style="width:20px"><col></colgroup>'}
                <tbody>${tableRows}</tbody>
              </table>
            </div>
          </div>
        </section>
      `;
    }

    const main = document.getElementById("mainArea");
    main.innerHTML = html;

    document.getElementById("btnToggleGroupDone").addEventListener("click", () => {
      STATE.reviewedGroups[group.id] = !STATE.reviewedGroups[group.id];
      saveState();
      renderAll();
    });
    document.getElementById("btnToggleCoreOnly").addEventListener("click", () => {
      STATE.coreOnly = !STATE.coreOnly;
      saveState();
      renderGroup(groupId);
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
        if (act === "accept") {
          cur.status = cur.status === "accepted" ? "pending" : "accepted";
        } else if (act === "reject") {
          cur.status = cur.status === "rejected" ? "pending" : "rejected";
        } else if (act === "note") {
          const val = prompt("请输入你对这条 AI 建议的补充修改说明：", cur.note || "");
          if (val === null) return;
          cur.note = val.trim();
          if (cur.note) cur.status = "accepted";
        }
        STATE.aiDecisions[id] = cur;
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
            <textarea rows="3" class="ed-text" placeholder="直接写明希望 AI 怎么改（例如：改用乐观锁条件更新、错误码换成 PARAM_INVALID、补充空值边界单测）..."></textarea>
            <div class="card-actions">
              <button class="btn btn-sm btn-primary ed-save">保存批注</button>
              <button class="btn btn-sm ed-cancel">取消</button>
            </div>
          </div>
        `;
        const ta = slot.querySelector(".ed-text");
        ta.focus();
        slot.querySelector(".ed-cancel").addEventListener("click", () => {
          slot.style.display = "none";
          slot.firstElementChild.innerHTML = "";
        });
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

  function buildPromptText() {
    const acceptedAis = DATA.aiComments.filter(c => {
      const d = STATE.aiDecisions[c.id];
      return d && d.status === "accepted";
    });
    const humans = STATE.humanComments;
    const gnote = (STATE.globalNote || "").trim();

    if (!acceptedAis.length && !humans.length && !gnote) {
      return "当前修改指令篮为空。\n\n你可以：\n1. 在首页「AI 审查发现索引」或代码行内点击「采纳」；\n2. 在代码分组里点击任意代码行左侧的「+」添加行内修改意见；\n3. 或在上方输入框填写全局补充要求。";
    }

    const lines = [
      `请根据我在 CR 审阅台中确认的人工 Review 修改意见，执行 /spec-dev 阶段 5（人工 CR 定点修订）：`,
      `1. 派发 \`java-coder\` 按下方意见逐条定点修改代码并补齐对应回归单测，跑通 \`mvn test\`；`,
      `2. 再派发全新的 \`java-reviewer\` 复验，并刷新 \`cr-brief.md\` 与 \`cr-review.html\`。`,
      ""
    ];
    if (DATA.meta.changeDir) {
      lines.push(`### 变更目录\n- \`${DATA.meta.changeDir}\`\n`);
    }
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
      lines.push("### 2. 人工新增行内修改意见");
      humans.forEach((h, idx) => {
        lines.push(`${idx + 1}. **[${h.kind}] \`${h.file}:L${h.line}\`**`);
        if (h.snippet) lines.push(`   - 对应代码：\`${h.snippet}\``);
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
        .filter(c => (STATE.aiDecisions[c.id] || {}).status === "accepted")
        .map(c => ({
          id: c.id, severity: c.severity, ruleRef: c.ruleRef,
          file: c.file, line: c.line, title: c.title,
          suggestion: c.suggestion, humanNote: (STATE.aiDecisions[c.id] || {}).note || ""
        })),
      rejectedAiCommentIds: DATA.aiComments
        .filter(c => (STATE.aiDecisions[c.id] || {}).status === "rejected")
        .map(c => c.id),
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
    renderTopbar();
    renderSidebar();
    if (STATE.activeTab === "overview") {
      renderOverview();
    } else if (STATE.activeTab.startsWith("group:")) {
      renderGroup(STATE.activeTab.slice(6));
    } else {
      renderOverview();
    }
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
  document.getElementById("btnCloseCart").addEventListener("click", () => {
    document.getElementById("drawerMask").classList.remove("open");
  });
  document.getElementById("drawerMask").addEventListener("click", (e) => {
    if (e.target.id === "drawerMask") e.target.classList.remove("open");
  });
  document.getElementById("globalNote").addEventListener("input", (e) => {
    STATE.globalNote = e.target.value;
    saveState();
    document.getElementById("promptPreview").textContent = buildPromptText();
  });
  document.getElementById("btnCopyPrompt").addEventListener("click", async () => {
    const txt = buildPromptText();
    const ok = await copyTextSafe(txt);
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

  renderAll();
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
