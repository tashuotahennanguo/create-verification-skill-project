#!/usr/bin/env python3
"""
diff_jacoco_coverage.py — 零第三方依赖的 JaCoCo + Git Diff 增量代码覆盖率核验工具（Python 3 标准库）

核心能力：
1. 基于 git diff（及未跟踪新文件）精确提取本次新增/修改的 src/main/java/**/*.java 1-based 行号；
2. 自动过滤无业务逻辑的壳类（Entity/DTO/VO/Enum/Config/Mapper 接口等，支持 --include-boilerplate 关闭过滤）；
3. 扫描全仓 **/target/site/jacoco/jacoco.xml，仅对「本次变更且属于可执行字节码行」统计：
   - 增量行覆盖率（Incremental Line Coverage）
   - 增量分支覆盖率（Incremental Branch Coverage）
   - 精确未覆盖行号 + 源码片段、部分覆盖分支行号 + 源码片段；
4. 对照 --min-line-cov（默认 80.0%）输出达标结论（退出码 0=达标，2=未达标，1=执行错误或缺少 JaCoCo 报告）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

BOILERPLATE_DIR_SEGMENTS = {
    "dto", "entity", "entities", "model", "models", "vo", "po", "bo",
    "config", "configuration", "constant", "constants", "enums", "exception", "exceptions",
}

BOILERPLATE_FILE_SUFFIXES = (
    "Application.java",
    "Properties.java",
    "Config.java",
    "Configuration.java",
    "Mapper.java",
    "ErrorCode.java",
    "Exception.java",
    "DTO.java",
    "Dto.java",
    "VO.java",
    "Vo.java",
    "Request.java",
    "Response.java",
    "Event.java",
)


def normalize_path(path: str) -> str:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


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


def extract_main_java_rel(rel_path: str) -> Optional[str]:
    norm = normalize_path(rel_path)
    marker = "src/main/java/"
    idx = norm.find(marker)
    if idx < 0 or not norm.endswith(".java"):
        return None
    return norm[idx + len(marker):]


def is_boilerplate_java(rel_path: str, full_path: Path) -> Tuple[bool, str]:
    norm = normalize_path(rel_path)
    parts = [p.lower() for p in Path(norm).parts[:-1]]
    fname = Path(norm).name
    for seg in parts:
        if seg in BOILERPLATE_DIR_SEGMENTS:
            return True, f"目录 `{seg}/`"
    for suf in BOILERPLATE_FILE_SUFFIXES:
        if fname.endswith(suf):
            return True, f"壳类后缀 `{suf}`"
    # 纯 Java interface（如 FeignClient / Mapper）无可执行方法体时跳过
    if full_path.is_file():
        try:
            head = full_path.read_text(encoding="utf-8-sig", errors="replace")[:3000]
            if re.search(r"\bpublic\s+(?:interface|enum|record)\s+", head) and "default " not in head:
                return True, "纯接口/枚举/record 声明"
        except OSError:
            pass
    return False, ""


def collect_changed_java_lines(
    repo: Path,
    base_ref: Optional[str],
    tracked_only: bool,
) -> Dict[str, Set[int]]:
    changed: Dict[str, Set[int]] = {}

    if base_ref:
        rc, diff_out, diff_err = run_git(repo, ["diff", "--unified=0", "--no-color", base_ref])
    else:
        rc, _, _ = run_git(repo, ["rev-parse", "--verify", "HEAD"])
        if rc == 0:
            rc, diff_out, diff_err = run_git(repo, ["diff", "--unified=0", "--no-color", "HEAD"])
        else:
            rc1, d1, e1 = run_git(repo, ["diff", "--cached", "--unified=0", "--no-color"])
            rc2, d2, e2 = run_git(repo, ["diff", "--unified=0", "--no-color"])
            rc = rc1 or rc2
            diff_out = (d1 + "\n" + d2).strip()
            diff_err = (e1 + "\n" + e2).strip()

    if rc != 0:
        raise RuntimeError(f"git diff 执行失败: {diff_err.strip()}")

    cur_file: Optional[str] = None
    for line in diff_out.splitlines():
        if line.startswith("+++ "):
            raw = line[4:].strip()
            if raw == "/dev/null":
                cur_file = None
                continue
            if raw.startswith("b/"):
                raw = raw[2:]
            norm = normalize_path(raw)
            cur_file = norm if extract_main_java_rel(norm) else None
            continue
        if cur_file and line.startswith("@@ "):
            m = HUNK_RE.match(line)
            if not m:
                continue
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count > 0:
                changed.setdefault(cur_file, set()).update(range(start, start + count))

    if not tracked_only:
        rc_u, untracked_out, _ = run_git(repo, ["ls-files", "--others", "--exclude-standard"])
        if rc_u == 0:
            for raw in untracked_out.splitlines():
                norm = normalize_path(raw.strip())
                if not norm or not extract_main_java_rel(norm):
                    continue
                fp = repo / norm
                if fp.is_file():
                    try:
                        total_lines = len(fp.read_text(encoding="utf-8-sig", errors="replace").splitlines())
                        if total_lines > 0:
                            changed[norm] = set(range(1, total_lines + 1))
                    except OSError:
                        continue

    return changed


def parse_jacoco_xmls(repo: Path) -> Tuple[List[str], Dict[str, Dict[int, Dict[str, int]]]]:
    """
    扫描全仓 **/target/site/jacoco/jacoco.xml。
    返回: (report_paths, { "com/pkg/Foo.java": { line_nr: {"mi":..,"ci":..,"mb":..,"cb":..} } })
    """
    xml_files = sorted(repo.rglob("target/site/jacoco/jacoco.xml"))
    reports: List[str] = []
    coverage_by_rel: Dict[str, Dict[int, Dict[str, int]]] = {}

    for xf in xml_files:
        try:
            rel_report = normalize_path(str(xf.resolve().relative_to(repo.resolve())))
        except ValueError:
            rel_report = normalize_path(str(xf))
        reports.append(rel_report)

        try:
            tree = ET.parse(xf)
            root = tree.getroot()
        except Exception:
            continue

        for pkg in root.findall("package"):
            pkg_name = normalize_path(pkg.attrib.get("name", "")).strip("/")
            for sf in pkg.findall("sourcefile"):
                sf_name = sf.attrib.get("name", "")
                if not sf_name:
                    continue
                key = f"{pkg_name}/{sf_name}" if pkg_name else sf_name
                line_map = coverage_by_rel.setdefault(key, {})
                for ln in sf.findall("line"):
                    try:
                        nr = int(ln.attrib.get("nr", "0"))
                        mi = int(ln.attrib.get("mi", "0"))
                        ci = int(ln.attrib.get("ci", "0"))
                        mb = int(ln.attrib.get("mb", "0"))
                        cb = int(ln.attrib.get("cb", "0"))
                    except ValueError:
                        continue
                    if nr <= 0:
                        continue
                    prev = line_map.get(nr)
                    if prev is None:
                        line_map[nr] = {"mi": mi, "ci": ci, "mb": mb, "cb": cb}
                    else:
                        # 多模块/多次合并取较高覆盖结果
                        line_map[nr] = {
                            "mi": min(prev["mi"], mi) if (prev["ci"] > 0 or ci > 0) else max(prev["mi"], mi),
                            "ci": max(prev["ci"], ci),
                            "mb": min(prev["mb"], mb) if (prev["cb"] > 0 or cb > 0) else max(prev["mb"], mb),
                            "cb": max(prev["cb"], cb),
                        }

    return reports, coverage_by_rel


def read_source_lines(full_path: Path) -> List[str]:
    if not full_path.is_file():
        return []
    try:
        return full_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []


def compute_diff_coverage(
    repo: Path,
    changed_lines_map: Dict[str, Set[int]],
    jacoco_map: Dict[str, Dict[int, Dict[str, int]]],
    include_boilerplate: bool,
) -> Dict[str, Any]:
    file_results: List[Dict[str, Any]] = []
    skipped_boilerplate: List[Dict[str, str]] = []
    missing_jacoco_files: List[str] = []

    total_exec_lines = 0
    total_cov_lines = 0
    total_branches = 0
    total_cov_branches = 0

    for rel_path in sorted(changed_lines_map.keys()):
        java_rel = extract_main_java_rel(rel_path)
        if not java_rel:
            continue
        full_path = repo / rel_path
        if not full_path.is_file():
            continue

        if not include_boilerplate:
            is_bp, bp_reason = is_boilerplate_java(rel_path, full_path)
            if is_bp:
                skipped_boilerplate.append({"file": rel_path, "reason": bp_reason})
                continue

        changed_nrs = sorted(changed_lines_map[rel_path])
        src_lines = read_source_lines(full_path)
        j_lines = jacoco_map.get(java_rel)

        if j_lines is None:
            missing_jacoco_files.append(rel_path)
            file_results.append({
                "file": rel_path,
                "status": "NO_JACOCO_DATA",
                "changedLinesCount": len(changed_nrs),
                "executableLines": 0,
                "coveredLines": 0,
                "lineCoveragePct": 0.0,
                "totalBranches": 0,
                "coveredBranches": 0,
                "branchCoveragePct": None,
                "uncoveredLines": [],
                "partialBranches": [],
            })
            continue

        exec_lines = 0
        cov_lines = 0
        f_branches = 0
        f_cov_branches = 0
        uncovered: List[Dict[str, Any]] = []
        partial_branches: List[Dict[str, Any]] = []

        for nr in changed_nrs:
            info = j_lines.get(nr)
            if info is None:
                continue
            mi, ci, mb, cb = info["mi"], info["ci"], info["mb"], info["cb"]
            if mi + ci <= 0:
                continue
            exec_lines += 1
            snippet = src_lines[nr - 1].strip() if 1 <= nr <= len(src_lines) else ""
            if ci > 0:
                cov_lines += 1
            else:
                uncovered.append({"line": nr, "code": snippet[:120]})

            if mb + cb > 0:
                f_branches += mb + cb
                f_cov_branches += cb
                if mb > 0:
                    partial_branches.append({
                        "line": nr,
                        "covered": cb,
                        "total": mb + cb,
                        "code": snippet[:120],
                    })

        total_exec_lines += exec_lines
        total_cov_lines += cov_lines
        total_branches += f_branches
        total_cov_branches += f_cov_branches

        line_pct = round((cov_lines / exec_lines) * 100.0, 2) if exec_lines > 0 else 100.0
        branch_pct = round((f_cov_branches / f_branches) * 100.0, 2) if f_branches > 0 else None

        file_results.append({
            "file": rel_path,
            "status": "OK",
            "changedLinesCount": len(changed_nrs),
            "executableLines": exec_lines,
            "coveredLines": cov_lines,
            "lineCoveragePct": line_pct,
            "totalBranches": f_branches,
            "coveredBranches": f_cov_branches,
            "branchCoveragePct": branch_pct,
            "uncoveredLines": uncovered,
            "partialBranches": partial_branches,
        })

    overall_line_pct = round((total_cov_lines / total_exec_lines) * 100.0, 2) if total_exec_lines > 0 else 100.0
    overall_branch_pct = round((total_cov_branches / total_branches) * 100.0, 2) if total_branches > 0 else None

    return {
        "summary": {
            "filesEvaluated": len(file_results),
            "skippedBoilerplateCount": len(skipped_boilerplate),
            "missingJacocoFilesCount": len(missing_jacoco_files),
            "executableChangedLines": total_exec_lines,
            "coveredChangedLines": total_cov_lines,
            "lineCoveragePct": overall_line_pct,
            "changedBranches": total_branches,
            "coveredChangedBranches": total_cov_branches,
            "branchCoveragePct": overall_branch_pct,
        },
        "files": file_results,
        "skippedBoilerplate": skipped_boilerplate,
        "missingJacocoFiles": missing_jacoco_files,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="JaCoCo + Git Diff 增量代码覆盖率核验工具")
    parser.add_argument("--repo", default=".", help="Git 仓库根目录（默认当前目录）")
    parser.add_argument("--base", default=None, help="可选 Git Diff 基准 ref/SHA（默认 HEAD）")
    parser.add_argument("--min-line-cov", type=float, default=80.0, help="增量行覆盖率最低门禁百分比（默认 80.0）")
    parser.add_argument("--min-branch-cov", type=float, default=0.0, help="可选增量分支覆盖率门禁百分比（默认 0.0 不强制）")
    parser.add_argument("--include-boilerplate", action="store_true", help="包含 DTO/Entity/Config 等壳类（默认自动过滤）")
    parser.add_argument("--tracked-only", action="store_true", help="仅统计已跟踪文件的 diff，不计未跟踪新文件")
    parser.add_argument("--json", dest="json_out", default=None, help="可选 JSON 报告输出路径")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    try:
        changed_map = collect_changed_java_lines(repo, args.base, args.tracked_only)
    except RuntimeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not changed_map:
        print("# JaCoCo Diff 增量覆盖率: 本次变更未涉及 src/main/java/**/*.java 业务代码，自动通过 (PASS)")
        return 0

    reports, jacoco_map = parse_jacoco_xmls(repo)
    if not reports:
        print(
            "[ERROR] 未找到任何 target/site/jacoco/jacoco.xml 报告。"
            "请先运行定向 Maven + JaCoCo 命令生成报告：\n"
            '  mvn -pl <module> -am org.jacoco:jacoco-maven-plugin:0.8.12:prepare-agent test '
            'org.jacoco:jacoco-maven-plugin:0.8.12:report "-Dtest=<TestClass>" "-Dsurefire.failIfNoSpecifiedTests=false"',
            file=sys.stderr,
        )
        return 1

    result = compute_diff_coverage(repo, changed_map, jacoco_map, args.include_boilerplate)
    s = result["summary"]

    line_pass = s["lineCoveragePct"] >= args.min_line_cov and s["missingJacocoFilesCount"] == 0
    branch_pass = (
        args.min_branch_cov <= 0.0
        or s["branchCoveragePct"] is None
        or s["branchCoveragePct"] >= args.min_branch_cov
    )
    overall_pass = line_pass and branch_pass
    status = "PASS" if overall_pass else "BELOW_THRESHOLD"

    result["gate"] = {
        "status": status,
        "minLineCovPct": args.min_line_cov,
        "minBranchCovPct": args.min_branch_cov,
        "jacocoReports": reports,
        "baseRef": args.base or "HEAD",
    }

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    # 输出可读摘要
    br_text = (
        f"{s['coveredChangedBranches']}/{s['changedBranches']} ({s['branchCoveragePct']:.1f}%)"
        if s["branchCoveragePct"] is not None
        else "无分支"
    )
    print(f"=== JaCoCo Diff 增量覆盖率报告 [{status}] ===")
    print(f"基准: {args.base or 'HEAD'} | JaCoCo 报告: {', '.join(reports)}")
    print(
        f"总体增量行覆盖率: {s['coveredChangedLines']}/{s['executableChangedLines']} "
        f"({s['lineCoveragePct']:.1f}%，门禁 >= {args.min_line_cov:.1f}%)"
    )
    print(f"总体增量分支覆盖率: {br_text}")
    print("")

    for fr in result["files"]:
        if fr["status"] == "NO_JACOCO_DATA":
            print(f"[MISSING_JACOCO] {fr['file']} (变更 {fr['changedLinesCount']} 行 — 未命中任何 jacoco.xml，请确认已为该模块跑 JaCoCo)")
            continue
        f_br = (
            f" | 分支 {fr['coveredBranches']}/{fr['totalBranches']} ({fr['branchCoveragePct']:.1f}%)"
            if fr["branchCoveragePct"] is not None
            else ""
        )
        print(
            f"- {fr['file']}: 行 {fr['coveredLines']}/{fr['executableLines']} "
            f"({fr['lineCoveragePct']:.1f}%){f_br}"
        )
        if fr["uncoveredLines"]:
            print("  未覆盖行:")
            for u in fr["uncoveredLines"][:25]:
                print(f"    L{u['line']}: {u['code']}")
            if len(fr["uncoveredLines"]) > 25:
                print(f"    ... 另有 {len(fr['uncoveredLines']) - 25} 行未覆盖")
        if fr["partialBranches"]:
            print("  未完全覆盖分支:")
            for pb in fr["partialBranches"][:15]:
                print(f"    L{pb['line']} [{pb['covered']}/{pb['total']}]: {pb['code']}")
            if len(fr["partialBranches"]) > 15:
                print(f"    ... 另有 {len(fr['partialBranches']) - 15} 处分支未全覆盖")

    if result["skippedBoilerplate"]:
        print("")
        print(f"已自动跳过无逻辑壳类 ({len(result['skippedBoilerplate'])} 个，加 --include-boilerplate 可纳入):")
        for sb in result["skippedBoilerplate"]:
            print(f"  - {sb['file']} ({sb['reason']})")

    return 0 if overall_pass else 2


if __name__ == "__main__":
    sys.exit(main())
