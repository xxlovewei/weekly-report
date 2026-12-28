"""从周报读取项目配置，审查上海时区前一天的 GitLab 提交并提交日报。"""

import argparse
import ast
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

SHANGHAI = timezone(timedelta(hours=8))
SEVERITIES = {"critical": "严重", "high": "高危", "medium": "中危", "low": "低危", "info": "提示"}
CATEGORIES = {
    "security": ("安全", "安全性"), "performance": ("性能", "性能"),
    "testability": ("测试", "可测试性"), "maintainability": ("可维护性", "代码质量"),
    "style": ("代码风格", "代码质量"), "bug": ("缺陷", "代码质量"),
}
TITLE_MAX_LENGTH = 150
REVIEW_BACKGROUND = f"""这是中文代码审查日报。每条审查意见的 content 必须用简体中文，依次包含三个独立段落：
问题标题：用一句完整的话概括具体缺陷，建议 20–60 个字，含空格和标点最多 {TITLE_MAX_LENGTH} 个字符。标题里只写问题本身，不附带风险、修复步骤、代码或长路径，不以省略号结尾。
风险说明：详细说明缺陷的触发条件和影响，必要时列出复现条件。
修改建议：说明改哪个位置、怎么改、为什么，并用中文说明建议代码的作用。
标识符、文件路径和代码保持原文。示例代码仅放在 suggestion_code，修改建议的中文说明仍须填写。
"""
REVIEW_FIELDS = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?\*{0,2}(问题标题|问题描述|风险说明|修改建议)\*{0,2}[：:][ \t]*\*{0,2}[ \t]*")
BLAME_HEADER = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64}) \d+ \d+(?: \d+)?")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_json(url, headers, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    headers = {**headers, **({"Content-Type": "application/json"} if body is not None else {})}
    with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=45) as response:
        return json.load(response)


def legacy_gitlab(path):
    # 复用既有本机凭据配置，只读取字符串赋值，避免执行旧流程。
    result = {}
    if path:
        for statement in ast.parse(Path(path).read_text(encoding="utf-8-sig")).body:
            if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Constant):
                continue
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in {"GITLAB_URL", "TOKEN"}:
                    result[target.id] = statement.value.value
    return result


def process(command, repo, env, timeout):
    return subprocess.run(command, cwd=repo, env=env, timeout=max(1, timeout), check=True,
                          capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def safe_remote(value, gitlab_base):
    parsed = urlsplit(value)
    base = urlsplit(gitlab_base)
    return (parsed.scheme, parsed.netloc) == (base.scheme, base.netloc) and parsed.path.startswith(
        base.path.rstrip("/") + "/"
    ) and parsed.username is None and not parsed.query and not parsed.fragment and not any(c in value for c in "\r\n\\")


def sync_repo(project, repo, base, token, env, timeout):
    url = project["url"]
    if project.get("gitlab_url") not in (None, base) or not safe_remote(url, base):
        raise ValueError("项目地址与本机配置的 GitLab 实例不一致")
    project_path = unquote(urlsplit(url).path.removeprefix(urlsplit(base).path).strip("/")).removesuffix(".git")
    identifier = project.get("gitlab_id") or quote(project_path, safe="")
    metadata = read_json(f"{base}/api/v4/projects/{identifier}", {"PRIVATE-TOKEN": token})
    remote = metadata["http_url_to_repo"]
    if not safe_remote(remote, base):
        raise ValueError("GitLab 返回了非本实例的 Git 仓库地址")
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").is_dir():
        process(["git", "init", "--quiet", "--template="], repo, env, 30)
    auth = base64.b64encode(f"oauth2:{token}".encode()).decode()
    fetch_env = {**env, "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.extraHeader",
                 "GIT_CONFIG_VALUE_0": "Authorization: Basic " + auth,
                 "GIT_CONFIG_KEY_1": "http.followRedirects", "GIT_CONFIG_VALUE_1": "false"}
    process(["git", "fetch", "--quiet", "--no-tags", "--prune", "--", remote,
             "+refs/heads/*:refs/remotes/review/*"], repo, fetch_env, timeout)


def branch_commits(repo, env, day, project):
    start = datetime.combine(day, clock_time.min, SHANGHAI)
    end = start + timedelta(days=1) - timedelta(seconds=1)
    prefix = "refs/remotes/review/"
    refs = process(["git", "for-each-ref", "--format=%(refname)", prefix], repo, env, 60).splitlines()
    selected = set(project.get("review_branches", []))
    # 分开发布任务与周报服务时，旧接口仍使用原来的斜杠开关。
    exclusions_enabled = project.get("branch_exclusions_enabled", project.get("skip_slash_branches", True))
    excluded = [term for term in project.get("excluded_branch_substrings", ["/"]) if term] if exclusions_enabled else []
    result = defaultdict(list)
    for ref in refs:
        branch = ref.removeprefix(prefix)
        # 入选分支精确匹配，排除项按字面包含匹配；两种规则都通过才统计提交。
        if (selected and branch not in selected) or any(term in branch for term in excluded):
            continue
        args = ["git", "log", "--format=%H", f"--since-as-filter={start.isoformat()}", f"--until={end.isoformat()}", ref, "--"]
        for sha in process(args, repo, env, 60).splitlines():
            result[sha].append(branch)
    return result


def author_login(name, email, known):
    prefix = re.sub(r"^\d+-", "", email.partition("@")[0])
    for candidate in (name, prefix):
        if candidate.lower() in known:
            return known[candidate.lower()]
    return name or prefix


def merge_issue_author(repo, env, first_parent, sha, comment, known, deadline):
    path = comment.get("path")
    start = comment.get("start_line")
    end = comment.get("end_line") or start
    if not path or "\0" in path or type(start) is not int or type(end) is not int or not 0 < start <= end:
        return ""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return ""
    try:
        # 限定到相对目标分支新增的历史。边界行来自目标分支已有历史，不参与归属。
        output = process(["git", "blame", "--line-porcelain", "-L", f"{start},{end}",
                          f"{first_parent}..{sha}", "--", path], repo, env, min(20, remaining))
    except (OSError, subprocess.SubprocessError):
        return ""
    authors = set()
    name, email, boundary = "", "", True
    for line in output.split("\n"):
        if BLAME_HEADER.fullmatch(line):
            name, email, boundary = "", "", False
        elif line.startswith("author "):
            name = line.removeprefix("author ")
        elif line.startswith("author-mail "):
            email = line.removeprefix("author-mail ").strip("<>")
        elif line == "boundary":
            boundary = True
        elif line.startswith("\t") and not boundary:
            authors.add(author_login(name, email, known))
    # 一条问题只归属一人。缺少定位或涉及多人时，交给现有的无名氏通知处理。
    return authors.pop()[:250] if len(authors) == 1 else ""


def positive_signals(repo, sha, author, env):
    # 仅依据实际新增行给出可验证的评价，避免把未验证的代码改动描述为已通过测试。
    counts = defaultdict(int)
    for row in process(["git", "show", "--format=", "--numstat", "--first-parent", sha], repo, env, 45).splitlines():
        fields = row.split("\t", 2)
        if len(fields) != 3 or not fields[0].isdigit() or fields[0] == "0":
            continue
        path = fields[2].lower()
        if re.search(r"(^|/)(tests?|spec|__tests__)/|(?:[._](?:spec|test)\.|test_|test\.java$)", path):
            counts["测试相关文件"] += 1
        elif path.endswith((".md", ".rst", ".adoc")) or "/docs/" in path:
            counts["项目文档"] += 1
    return [f"补充或更新 {count} 个{label} · {sha[:8]} · 修改人：{author or '无名氏'}"
            for label, count in counts.items()]


def code_stats(repo, sha, env):
    """获取提交的代码变更统计（新增和删除行数）"""
    try:
        additions, deletions = 0, 0
        for row in process(["git", "show", "--format=", "--numstat", "--first-parent", sha], repo, env, 45).splitlines():
            fields = row.split("\t", 2)
            if len(fields) != 3:
                continue
            # 跳过二进制文件（显示为 - - filename）
            if fields[0] == "-" or fields[1] == "-":
                continue
            if fields[0].isdigit() and fields[1].isdigit():
                additions += int(fields[0])
                deletions += int(fields[1])
        return additions, deletions
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None


@contextmanager
def review_environment(env):
    # OCR 的语言设置随配置文件生效，任务使用临时副本以免影响其他 OCR 调用。
    with tempfile.TemporaryDirectory(prefix="zhoubao-ocr-") as folder:
        target = Path(folder) / ".opencodereview"
        target.mkdir()
        source = Path.home() / ".opencodereview"
        config = source / "config.json"
        settings = json.loads(config.read_text(encoding="utf-8-sig")) if config.is_file() else {}
        settings["language"] = "简体中文"
        (target / "config.json").write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        if (source / "rule.json").is_file():
            shutil.copyfile(source / "rule.json", target / "rule.json")
        background = Path(folder) / "review-context.md"
        background.write_text(REVIEW_BACKGROUND, encoding="utf-8")
        home_key = "USERPROFILE" if os.name == "nt" else "HOME"
        yield {**env, home_key: folder, "OCR_NO_UPDATE": "1"}, background


def finding_title(summary, risk, category, path):
    # 优先采用完整的首句；两段都没有合适的短句时，用文件及问题类型作简短标题。
    for value in (summary, risk):
        text = " ".join(value.split())
        sentence = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text, maxsplit=1)[0].strip(" #*")
        if 0 < len(sentence) <= TITLE_MAX_LENGTH and not sentence.endswith(("…", "...", "，", "、", "：", "；", ",", ":", ";")):
            return sentence
    label = CATEGORIES.get(category, ("代码", ""))[0]
    name = path.rsplit("/", 1)[-1]
    fallback = f"{name} 的{label}问题" if name else f"{label}审查问题"
    return fallback if len(fallback) <= TITLE_MAX_LENGTH else f"{label}审查问题"


def finding(project_id, day, commit, comment, occurrence, *, author=None):
    content = (comment.get("content") or "").strip()
    parts = REVIEW_FIELDS.split(content)
    fields = {key: value.strip() for key, value in zip(parts[1::2], parts[2::2])}
    description = fields.get("问题描述", "")
    summary = fields.get("问题标题") or description
    risk = fields.get("风险说明") or parts[0].strip() or description or summary
    category = comment.get("category") or ""
    category_label, dimension = CATEGORIES.get(category, (category, "代码质量"))
    suggestion = fields.get("修改建议", "")
    path = comment.get("path") or ""
    title = finding_title(summary, risk, category, path)
    # 兼容旧格式的长描述，避免缩短标题时丢掉正文。
    long_description = description or summary
    if len(long_description) > TITLE_MAX_LENGTH and long_description not in risk:
        risk = f"{risk}\n\n{long_description}"
    anchor = (path, comment.get("start_line"), comment.get("end_line"), category)
    occurrence[anchor] += 1
    key = json.dumps([str(day), project_id, commit["sha"], anchor, occurrence[anchor]], ensure_ascii=False)
    return {
        "project_id": project_id, "fingerprint": hashlib.sha256(key.encode()).hexdigest(),
        "author": commit["author"] if author is None else author, "title": title,
        "severity": SEVERITIES.get(comment.get("severity"), "提示"), "category": category_label[:250],
        "dimension": dimension, "sha": commit["sha"], "commit_message": commit["message"],
        "path": path[:4000], "start_line": comment.get("start_line"), "end_line": comment.get("end_line"),
        "existing_code": (comment.get("existing_code") or "")[:30000], "risk": (risk or "OCR 未返回风险说明")[:30000], "suggestion": suggestion[:30000],
        "suggestion_code": (comment.get("suggestion_code") or "")[:30000],
    }


def failure_reason(item):
    # 网关原始报错可能包含请求正文或凭据，日报只发送已知类别。
    error = f"{item.get('classification', '')} {item.get('reason', '')}".lower()
    for pattern, label in (
        ("truncated_comment", "审查意见正文残缺，已跳过无效意见"),
        ("compression", "上下文压缩超过阈值"),
        ("timeout|timed out|deadline", "审查或模型请求超时"),
        ("429|rate.limit", "模型请求被限流"),
        ("context.length|context.window|too many tokens", "上下文超出模型限制"),
        ("budget", "审查预算耗尽"),
        ("cancel", "任务被取消"),
        ("401|403|unauthorized", "模型鉴权失败"),
        ("provider|gateway|connection|network|50[0234]", "模型服务或连接异常"),
        ("parse|invalid json", "模型结果解析失败"),
    ):
        if re.search(pattern, error):
            return label
    return "OCR 未提供可识别的失败原因"


def coverage(raw):
    return (raw.get("manifest") or {}).get("coverage") or {}


def validate_comments(raw):
    # 工具调用失败时 OCR 仍可能返回 complete，并把残缺的短句当作意见。
    # 只修正内存中的结果，磁盘原件保留供排查。
    failures = (raw.get("tool_calls") or {}).get("failure_by_tool") or {}
    if not failures.get("code_comment"):
        return
    valid, invalid = [], set()
    for comment in raw.get("comments") or []:
        body = (comment.get("content") or "").strip()
        if not body or (not comment.get("category") and not comment.get("severity")
                        and not REVIEW_FIELDS.search(body) and len(body) < 40):
            invalid.add(comment.get("path") or "")
        else:
            valid.append(comment)
    if not invalid:
        return
    data = coverage(raw)
    failed = list(data.get("failed") or [])
    seen = {item.get("path") for item in failed}
    failed.extend({"path": path, "classification": "truncated_comment"} for path in sorted(invalid - seen))
    raw["manifest"] = {**(raw.get("manifest") or {}), "coverage": {**data, "failed": failed}}
    raw.update(comments=valid, status="partial" if valid or len(failed) < len(data.get("selected") or []) else "failed")
    # 此类会话已被 OCR 标为完成，恢复原会话只会复用损坏的结果。
    raw.pop("session_id", None)


def attempt_summary(raw):
    data = coverage(raw)
    failed = data.get("failed") or []
    match = re.search(r"(\d+) of (\d+) selected item\(s\) failed", raw.get("message") or "")
    return {
        "status": raw.get("status") or "failed",
        "elapsed": ((raw.get("summary") or {}).get("elapsed") or "")[:80],
        "failed": len(failed) or (int(match[1]) if match else 0),
        "selected": len(data.get("selected") or []) or (int(match[2]) if match else 0),
        "error": raw.get("_error", ""),
        "files": [{"path": (item.get("path") or "")[:4000], "reason": failure_reason(item)}
                  for item in failed],
    }


def ocr_executable(ocr):
    # npm 的 Windows 启动器会依次拉起 cmd、Node 和 OCR。直接管理原生进程，
    # 避免超时只终止 cmd，子进程继续占用输出管道并阻塞补审。
    launcher = Path(ocr)
    if launcher.name.lower() == "ocr.cmd" and launcher.is_absolute():
        modules = launcher.parent / "node_modules"
        for root in (modules / "@alibaba-group/open-code-review/node_modules", modules):
            binaries = list(root.glob("@alibaba-group/ocr-win32-*/bin/opencodereview.exe"))
            if len(binaries) == 1 and binaries[0].is_file():
                return str(binaries[0])
    return ocr


def review_commit(ocr, repo, sha, folder, env, review_env, background, timeout, first_parent=None):
    deadline = time.monotonic() + timeout
    folder.mkdir(parents=True, exist_ok=False)
    process(["git", "checkout", "--quiet", "--detach", "--force", sha], repo, env, min(90, timeout))
    # 合并审查以目标分支的合并前版本为基准，覆盖从源分支合入的变更。
    revision = ["--from", first_parent, "--to", sha] if first_parent else ["--commit", sha]
    command = [ocr_executable(ocr), "review", "--repo", str(repo), *revision, "--format", "json", "--audience", "agent",
               "--background-file", str(background), "--effort", "low", "--max-tokens", "40000",
               "--timeout", "12", "--concurrency", "4"]
    attempts = []
    best = None
    for number in (1, 2):
        remaining = int(deadline - time.monotonic())
        if number == 2 and remaining < 30:
            best["_retry_skipped"] = "日报剩余时间不足，未补审"
            break
        output = folder / f"{number}.json"
        try:
            try:
                # 多组串行排队可能超过首轮 15 分钟。仅进程超时后的补审放宽上限，
                # 避免以完全相同的时限重跑大提交，仍服从日报剩余预算。
                limit = 1500 if number == 2 and attempts[0]["error"] == "OCR 进程超时" else 900
                process([*command, "--output", str(output)], repo, review_env, min(limit, remaining))
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                # 部分完成时 CLI 也会返回非零退出码，优先解析原始结果。
                if not output.is_file():
                    raise
            raw = json.loads(output.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict) or raw.get("status") not in ("complete", "partial", "failed", "skipped"):
                raise ValueError("OCR 结果状态异常")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            error = "OCR 进程超时" if isinstance(exc, subprocess.TimeoutExpired) else "OCR 未返回有效结果"
            raw = {"status": "failed", "_error": error}
            (folder / f"{number}.error.json").write_text(json.dumps(raw), encoding="utf-8")
        validate_comments(raw)
        info = attempt_summary(raw)
        attempts.append(info)
        # 恢复会话会复用已完成项。补审进程异常时保留首轮有效意见。
        if best is None or info["status"] == "complete" or (
            info["status"] == "partial" and (
                attempts[0]["status"] == "failed" or info["failed"] <= attempts[0]["failed"]
            )
        ) or (best.get("_error") and info["files"]):
            if best and best.get("comments"):
                # 有些恢复结果只带新增意见。同一位置同一类别按返回顺序复用原有指纹。
                def anchor(comment):
                    return tuple(comment.get(k) for k in ("path", "start_line", "end_line", "category"))

                merged = list(best["comments"])
                counts = defaultdict(int)
                for comment in merged:
                    counts[anchor(comment)] += 1
                for comment in raw.get("comments") or []:
                    key = anchor(comment)
                    if counts[key]:
                        counts[key] -= 1
                    else:
                        merged.append(comment)
                raw["comments"] = merged
            best = raw
        if info["status"] not in ("partial", "failed"):
            break
        if raw.get("session_id"):
            command.extend(["--resume", raw["session_id"]])
    best["_attempts"] = attempts
    return best


def apply_review(commit, raw):
    for key in ("reason", "ocr_items_failed", "ocr_items_selected", "ocr_attempts"):
        commit.pop(key, None)
    info = attempt_summary(raw)
    comments = raw.get("comments") or []
    commit.update(ocr_comments=len(comments), ocr_elapsed=info["elapsed"])
    if info["failed"]:
        commit.update(ocr_items_failed=info["failed"], ocr_items_selected=info["selected"])
    if info["status"] == "complete":
        commit["status"] = "complete"
    elif info["status"] == "partial" or comments:
        commit.update(status="partial", reason="OCR 只完成了部分审查")
    elif info["status"] == "skipped":
        commit.update(status="skipped", reason="OCR 未选中可审查项")
    else:
        commit.update(status="failed", reason=info["error"] or "OCR 未完成审查")
    attempts = raw.get("_attempts", [info])
    if len(attempts) > 1 or commit["status"] in ("failed", "partial"):
        commit["ocr_attempts"] = attempts
        if raw.get("_retry_skipped"):
            commit["reason"] += " · " + raw["_retry_skipped"]
    return comments


def prune_runs(cache):
    # 只清理专用目录中超过 14 天的运行记录，历史日报和待投递文件独立保留。
    root = cache / "ocr-runs"
    for day in root.glob("????-??-??"):
        if not day.is_dir() or day.is_symlink() or day.is_junction():
            continue
        for run in day.glob("*/*/*"):
            if (run.name.isdigit() and run.is_dir() and not run.is_symlink() and not run.is_junction()
                    and run.resolve().is_relative_to(root.resolve())
                    and run.stat().st_mtime < time.time() - 14 * 86400):
                shutil.rmtree(run, ignore_errors=True)


def collect(projects, day, report_day, cache, base, token, ocr, env, known, review_env, background):
    started = time.monotonic()
    deadline = started + int(os.environ.get("REVIEW_BUDGET_SECONDS", "2700"))
    summaries, issues, models = [], [], set()
    for project in projects:
        project_id = project["id"]
        summary = {"project_id": project_id, "alias": project["alias"], "commits": [], "positives": []}
        summaries.append(summary)
        if time.monotonic() >= deadline:
            summary["error"] = "超过日报审查时长预算，未读取项目"
            continue
        repo = cache / f"project-{project_id}"
        try:
            sync_repo(project, repo, base, token, env, min(480, deadline - time.monotonic()))
            commits = branch_commits(repo, env, day, project)
        except ValueError as error:
            summary["error"] = str(error)
            continue
        except (OSError, subprocess.SubprocessError):
            summary["error"] = "无法获取 GitLab 项目或提交，请检查仓库权限和网络连接"
            continue
        for sha, branches in commits.items():
            commit = {"sha": sha, "branches": branches, "author": "", "title": "", "status": "failed"}
            summary["commits"].append(commit)
            try:
                parents, name, email, title, message = process(
                    ["git", "show", "-s", "--format=%P%x00%an%x00%ae%x00%s%x00%B", sha], repo, env, 30,
                ).split("\0", 4)
                parents = parents.split()
                first_parent = parents[0] if len(parents) > 1 else None
                author = author_login(name, email, known)[:250]
                commit.update(author=author, title=title[:5000])
                summary["positives"].extend(positive_signals(repo, sha, author, env))
                # 获取代码变更统计
                additions, deletions = code_stats(repo, sha, env)
                if additions is not None:
                    commit["additions"] = additions
                if deletions is not None:
                    commit["deletions"] = deletions
                remaining = int(deadline - time.monotonic())
                if remaining < 30:
                    commit.update(status="skipped", reason="超过日报审查时长预算")
                    continue
                folder = cache / "ocr-runs" / str(report_day) / str(project_id) / sha / str(time.time_ns())
                raw = review_commit(ocr, repo, sha, folder, env, review_env, background, remaining, first_parent)
                model = (raw.get("llm") or {}).get("model")
                if model:
                    models.add(model)
                comments = apply_review(commit, raw)
                occurrence = defaultdict(int)
                for comment in comments:
                    assignee = merge_issue_author(repo, env, first_parent, sha, comment, known, deadline) if first_parent else None
                    issues.append(finding(project_id, report_day, {**commit, "message": message[:10000]},
                                          comment, occurrence, author=assignee))
            except (OSError, subprocess.SubprocessError, ValueError):
                commit["reason"] = "Git 或 OCR 运行失败或超时"
    return {"report_date": report_day.isoformat(), "commit_date": day.isoformat(),
            "duration_seconds": round(time.monotonic() - started), "model": "、".join(sorted(models))[:400] or "未取得模型信息",
            "projects": summaries, "issues": issues}


def submit_report(worker, headers, report, config):
    # 旧版接口禁止未知字段。只转换发送副本，保留本地完整补审记录。
    if not config.get("ocr_attempts"):
        report = json.loads(json.dumps(report))
        for project in report["projects"]:
            for commit in project["commits"]:
                attempts = commit.pop("ocr_attempts", [])
                if not attempts:
                    continue
                notes = [commit.get("reason", "")]
                for label, attempt in zip(("首审", "补审"), attempts):
                    result = {"complete": "完成", "partial": "部分完成", "failed": "失败", "skipped": "跳过"}
                    notes.append(label + result.get(attempt["status"], "异常"))
                    notes.append(attempt["error"])
                    notes.extend(f"{Path(f['path']).name}：{f['reason']}" for f in attempt["files"])
                commit["reason"] = " · ".join(filter(None, notes))[:2000]
    return read_json(f"{worker}/reports", headers, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-date", type=date.fromisoformat, default=datetime.now(SHANGHAI).date())
    parser.add_argument("--rebuild", action="store_true", help="重新运行指定日报的 OCR")
    args = parser.parse_args()
    url = os.environ.get("REVIEW_SYSTEM_URL", "").rstrip("/")
    worker_token = os.environ.get("REVIEW_WORKER_TOKEN", "")
    if not url or not worker_token:
        raise RuntimeError("缺少 REVIEW_SYSTEM_URL 或 REVIEW_WORKER_TOKEN")
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment or (
        parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"})
    ):
        raise RuntimeError("周报写入地址应使用 HTTPS，或使用本机回环地址")
    default_legacy = Path.home() / "code-review" / "daily_fetch.py"
    legacy_source = os.environ.get("REVIEW_GITLAB_LEGACY_SOURCE", str(default_legacy) if default_legacy.is_file() else "")
    legacy = legacy_gitlab(legacy_source) if not (os.environ.get("REVIEW_GITLAB_URL") and os.environ.get("REVIEW_GITLAB_TOKEN")) else {}
    gitlab = os.environ.get("REVIEW_GITLAB_URL", legacy.get("GITLAB_URL", "")).rstrip("/")
    token = os.environ.get("REVIEW_GITLAB_TOKEN", legacy.get("TOKEN", ""))
    cache = Path(os.environ.get("REVIEW_WORK_DIR", Path.home() / "zhoubao-review")).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    prune_runs(cache)
    headers = {"Authorization": "Bearer " + worker_token}
    worker = f"{url}/api/reviews/worker"
    # 有待写入结果时优先重投，接口故障恢复后无需重新消耗 OCR 调用。
    config = None
    for pending in sorted(cache.glob("*.pending.json")):
        config = config or read_json(f"{worker}/projects", headers)
        submit_report(worker, headers, json.loads(pending.read_text(encoding="utf-8")), config)
        pending.replace(pending.with_name(pending.name.replace(".pending.json", ".json")))
    completed = cache / f"{args.report_date}.json"
    if completed.exists() and not args.rebuild:
        print(f"{args.report_date} 日报已写入")
        return
    config = config or read_json(f"{worker}/projects", headers)
    projects = config["projects"]
    if projects and (not gitlab or not token):
        raise RuntimeError("缺少本机 GitLab 实例地址或只读访问令牌")
    ocr = os.environ.get("REVIEW_OCR_PATH") or shutil.which("ocr.cmd" if os.name == "nt" else "ocr")
    if projects and not ocr:
        raise RuntimeError("找不到 OCR 可执行文件，请检查 PATH 或 REVIEW_OCR_PATH")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("REVIEW_", "GIT_CONFIG_"))}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    known = {name.lower(): name for name in config["usernames"]}
    with review_environment(env) as (review_env, background):
        report = collect(projects, args.report_date - timedelta(days=1), args.report_date, cache, gitlab, token, ocr,
                         env, known, review_env, background)
    pending = cache / f"{args.report_date}.pending.json"
    temp = pending.with_suffix(".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    temp.replace(pending)
    submit_report(worker, headers, report, config)
    pending.replace(completed)
    print(f"{args.report_date} 日报已写入 · {len(projects)} 个项目 · {len(report['issues'])} 个问题")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        # 网络错误仅打印类型/状态，不打印请求头、凭据或 Git 子进程输出。
        print(f"周报代码审查失败：{type(error).__name__} {getattr(error, 'code', '')} "
              f"{error if isinstance(error, RuntimeError) else ''}", file=sys.stderr)
        raise SystemExit(1)
