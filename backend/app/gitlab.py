"""审查配置和发版管理使用的 GitLab 仓库接口。"""
import json
import os
import re
from time import sleep
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException
from .gitlab_credentials import CredentialError, load_token_map

SHA_PATTERN = r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$"
RefKind = Literal["branches", "tags"]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def gitlab_token(setting, *keys):
    try:
        tokens = load_token_map(setting)
    except CredentialError as error:
        raise HTTPException(503, str(error)) from None
    for key in keys:
        token = tokens.get(key)
        if isinstance(token, str) and token.strip():
            return token
    return None


def gitlab_repository(project, *, use_project_url=False):
    allowed = {value.strip().rstrip("/") for value in os.getenv("REVIEW_GITLAB_URLS", "").split(",") if value.strip()}
    base, identifier = project.gitlab_url, project.gitlab_id
    if use_project_url:
        # 手动审查项目可能只有网页地址，匹配最长的实例路径，与任务使用同一仓库。
        base = base or max((url for url in allowed if project.url.startswith(url + "/")), key=len, default=None)
        if base not in allowed or not project.url.startswith(base + "/"):
            raise HTTPException(422, "请确认项目 URL 属于已配置的 GitLab 实例")
        if not identifier:
            path = unquote(project.url[len(base) + 1:]).removesuffix(".git")
            parts = path.split("/")
            if len(parts) < 2 or any(part in {"", ".", ".."} for part in parts):
                raise HTTPException(422, "请填写完整的 GitLab 项目 URL 或项目 ID")
            identifier = quote(path, safe="")
    elif not base or not identifier:
        raise HTTPException(422, "请在审查配置补齐项目的 GitLab 地址和项目 ID")
    token = gitlab_token("DEPLOYMENT_GITLAB_TOKENS", base) if base in allowed else None
    if not token:
        raise HTTPException(503, "管理员尚未配置此 GitLab 实例的只读凭据")
    return f"{base}/api/v4/projects/{identifier}/repository", token


def gitlab_relay_url(url, headers, setting):
    origin, separator, relay = os.getenv(setting, "").partition("=")
    prefix = origin.rstrip("/") + "/api/v4/"
    # 专属测试环境可经本机 SSH 转发访问指定实例，项目引用仍使用原始地址。
    if separator and origin and url.startswith(prefix):
        headers["Host"] = urlsplit(origin).netloc
        url = relay.rstrip("/") + url[len(origin.rstrip("/")):]
    return url


def read_gitlab_json(url, token):
    headers = {"PRIVATE-TOKEN": token}
    url = gitlab_relay_url(url, headers, "DEPLOYMENT_GITLAB_READ_RELAY")
    with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=10) as response:
        return json.load(response), response.headers.get("X-Next-Page")


def gitlab_refs(project, kind: RefKind, *, name=None, search="", page=1, use_project_url=False):
    label = "分支" if kind == "branches" else "标签"
    repository, token = gitlab_repository(project, use_project_url=use_project_url)
    size = 25
    path = f"/{kind}"
    if name is not None:
        if name in {".", ".."}:
            raise HTTPException(422, f"请选择当前项目的 GitLab {label}")
        path += "/" + quote(name, safe="")
    else:
        path += "?" + urlencode({"search": search, "page": page, "per_page": size})
    try:
        data, next_page = read_gitlab_json(repository + path, token)
        if name is not None:
            if data["name"] != name:
                raise ValueError("unexpected GitLab ref")
            return ref_json(project, kind, data)
        items = [ref_json(project, kind, item) for item in data]
        return {"items": items, "has_more": bool(next_page) if next_page is not None else len(items) == size}
    except HTTPError as error:
        if error.code == 404 and name is not None:
            raise HTTPException(422, f"GitLab {label}不存在或当前凭据无法访问，请重新选择") from error
        raise HTTPException(502, "GitLab 请求失败，请检查只读凭据和项目访问权限") from error
    except (URLError, TimeoutError, ValueError, TypeError, KeyError) as error:
        raise HTTPException(502, f"GitLab {label}请求失败，请稍后重试") from error


def ref_json(project, kind: RefKind, data):
    name = data["name"]
    sha = data["commit"]["id"]
    if not isinstance(name, str) or not 0 < len(name) <= 1000 or not re.fullmatch(SHA_PATTERN, sha):
        raise ValueError("invalid GitLab ref")
    directory = "tree" if kind == "branches" else "tags"
    return {"name": name, "url": f"{project.url}/-/{directory}/{quote(name, safe='')}", "sha": sha}


def writable_project(project):
    # 先验证实例白名单与只读凭据，再查找同一实例的写入凭据。
    repository, _ = gitlab_repository(project)
    # 优先使用项目专用令牌，同一实例的其余项目可共享实例级令牌。
    base = project.gitlab_url
    token = gitlab_token("DEPLOYMENT_GITLAB_WRITE_TOKENS", f"{base}/{project.gitlab_id}", base)
    if not token:
        raise HTTPException(503, "管理员尚未配置此项目或 GitLab 实例的写入凭据")
    return repository.removesuffix("/repository"), token


def gitlab_request(url, token, method="GET", **payload):
    headers = {"PRIVATE-TOKEN": token, "Content-Type": "application/json"}
    url = gitlab_relay_url(url, headers, "DEPLOYMENT_GITLAB_WRITE_RELAY")
    body = json.dumps(payload).encode() if method != "GET" else None
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers, method=method), timeout=6) as response:
            result = json.load(response)
            if not isinstance(result, dict):
                raise ValueError("invalid GitLab response")
            return result
    except HTTPError as error:
        if error.code in {401, 403, 404}:
            raise HTTPException(403, "GitLab 拒绝操作，请检查项目权限、凭据和保护规则") from error
        if error.code in {400, 405, 409, 422}:
            raise HTTPException(409, "GitLab 拒绝操作，请检查分支、标签和项目规则") from error
        raise HTTPException(502, "GitLab 请求失败，操作结果待确认") from error
    except (URLError, TimeoutError, ValueError) as error:
        raise HTTPException(502, "GitLab 请求失败，操作结果待确认") from error


def checked_branch(project, name, sha):
    branch = gitlab_refs(project, "branches", name=name)
    if branch["sha"] != sha:
        raise HTTPException(409, f"分支 {name} 的提交已更新，请重新选择")
    return branch


def create_remote_tag(project, branch, sha, name, *, exclusive=False):
    root, token = writable_project(project)
    checked_branch(project, branch, sha)
    try:
        tag = gitlab_request(f"{root}/repository/tags", token, "POST", tag_name=name, ref=sha)
        if tag.get("name") == name and tag.get("commit", {}).get("id") == sha:
            return ref_json(project, "tags", tag)
    except HTTPException as error:
        if error.status_code not in {409, 502}:
            raise
        # 请求结果不确定或标签已存在时，查询实际指向再决定是否成功。
        try:
            existing = gitlab_refs(project, "tags", name=name)
        except HTTPException:
            if error.status_code == 409:
                raise HTTPException(409, "GitLab 无法创建标签，请检查标签名称及保护规则") from error
            raise error
        if exclusive:
            raise HTTPException(409, f"GitLab 标签 {name} 已存在，请核对仓库") from error
        if existing["sha"] == sha:
            return existing
        raise HTTPException(409, "同名标签已存在，并指向其他提交") from error
    raise HTTPException(502, "GitLab 返回的标签信息与请求不符，请在仓库中核对")


MERGE_STATUS_PENDING = {"unchecked", "checking", "preparing", "approvals_syncing", "cannot_be_merged_recheck"}
MERGE_STATUS_ERRORS = {
    "ci_must_pass": "GitLab 要求 CI/CD 流水线通过",
    "ci_still_running": "GitLab CI/CD 流水线仍在运行",
    "commits_status": "源分支不存在或没有可合并的提交",
    "discussions_not_resolved": "GitLab 合并请求还有未解决的讨论",
    "draft_status": "GitLab 合并请求仍是草稿",
    "not_approved": "GitLab 合并请求尚未获得所需审批",
    "need_rebase": "GitLab 要求源分支先变基到目标分支",
}


def merge_blocker(mr):
    status = mr.get("detailed_merge_status")
    if status == "conflict" or mr.get("has_conflicts"):
        return "源分支和目标分支存在合并冲突"
    if (mr.get("user") or {}).get("can_merge") is False:
        return "当前 GitLab 令牌账号无权合并到目标分支"
    return MERGE_STATUS_ERRORS.get(status)


def merge_remote_branches(project, source, sha, target):
    if source == target:
        raise HTTPException(422, "源分支和目标分支必须不同")
    root, token = writable_project(project)
    checked_branch(project, source, sha)
    target_ref = gitlab_refs(project, "branches", name=target)
    if target_ref["sha"] == sha:
        raise HTTPException(409, "两个分支已指向同一提交")

    requests = f"{root}/merge_requests"
    mr = gitlab_request(requests, token, "POST", source_branch=source, target_branch=target,
                        title=f"发版计划：合并 {source} 到 {target}", remove_source_branch=False, squash=False)
    iid = mr.get("iid")
    if type(iid) is not int or iid <= 0:
        raise HTTPException(502, "GitLab 未返回有效的合并请求编号，请在仓库中核对")
    path = f"{requests}/{iid}"
    try:
        # 大型分支的可合并状态需要异步计算，避免检查期间过早关闭请求。
        for attempt in range(11):
            mr = gitlab_request(path, token)
            status = mr.get("detailed_merge_status") or mr.get("merge_status")
            if status not in MERGE_STATUS_PENDING:
                break
            if attempt < 10:
                sleep(1)
        if blocker := merge_blocker(mr):
            raise HTTPException(409, blocker)
        try:
            # 状态接口可能滞后。由立即合并接口执行规则校验，并锁定用户选中的源提交。
            merged = gitlab_request(f"{path}/merge", token, "PUT", sha=sha, should_remove_source_branch=False,
                                    squash=False)
        except HTTPException as error:
            if error.status_code not in {403, 409}:
                raise
            mr = gitlab_request(path, token)
            # GitLab 可能已完成合并，重新读取结果可避免把成功的操作标记为失败。
            if mr.get("state") == "merged":
                return {"iid": iid}
            if blocker := merge_blocker(mr):
                raise HTTPException(409, blocker) from error
            if mr.get("sha") and mr["sha"] != sha:
                raise HTTPException(409, "源分支的提交已更新，请重新选择") from error
            status = mr.get("detailed_merge_status") or mr.get("merge_status") or "unknown"
            if status in MERGE_STATUS_PENDING:
                raise HTTPException(409, "GitLab 仍在检查合并状态，请稍后重试") from error
            raise HTTPException(error.status_code, f"GitLab 拒绝立即合并（状态：{status}）") from error
        if merged.get("state") != "merged":
            raise HTTPException(502, "GitLab 尚未确认合并结果")
        return {"iid": iid}
    except HTTPException as error:
        if error.status_code == 502:
            raise HTTPException(502, f"{error.detail}，请在 GitLab 核对合并请求 !{iid}") from error
        try:
            closed = gitlab_request(path, token, "PUT", state_event="close")
            if closed.get("state") != "closed":
                raise HTTPException(502)
        except HTTPException:
            raise HTTPException(error.status_code, f"{error.detail}。请在 GitLab 核对并关闭合并请求 !{iid}") from error
        raise HTTPException(error.status_code, f"{error.detail}，本次合并请求已关闭") from error


def plan_release(project, name, *, can_merge):
    source, target = project.development_branch, project.release_branch
    if not source or not target:
        raise HTTPException(422, "请先在发版配置中设置开发分支和发版分支")
    # 合并前查重，创建时再防止并发请求复用同名标签。
    try:
        gitlab_refs(project, "tags", name=name)
    except HTTPException as error:
        if getattr(error.__cause__, "code", None) != 404:
            raise
    else:
        raise HTTPException(409, f"GitLab 标签 {name} 已存在，请更换版本号")

    sha = gitlab_refs(project, "branches", name=source)["sha"]
    head = gitlab_refs(project, "branches", name=target)
    if sha != head["sha"]:
        # 发版分支可能已有合并提交，此时两个 SHA 不同但开发分支没有新提交。
        repository, token = gitlab_repository(project)
        query = urlencode({"from": head["sha"], "to": sha})
        try:
            comparison, _ = read_gitlab_json(f"{repository}/compare?{query}", token)
            if comparison.get("compare_timeout") or not isinstance(comparison.get("commits"), list):
                raise ValueError
        except (URLError, TimeoutError, ValueError, AttributeError) as error:
            raise HTTPException(502, "GitLab 分支比较失败，请稍后重试") from error
        if comparison["commits"]:
            if not can_merge:
                raise HTTPException(403, "没有合并 GitLab 分支的权限")
            merge_remote_branches(project, source, sha, target)
            head = gitlab_refs(project, "branches", name=target)
    tag = create_remote_tag(project, target, head["sha"], name, exclusive=True)
    return head, tag


def release_tag(project, name):
    # 仅精确查询返回 404 时创建，已有标签保持原提交。
    try:
        return gitlab_refs(project, "tags", name=name)
    except HTTPException as error:
        if getattr(error.__cause__, "code", None) != 404:
            raise
    branch = project.release_branch
    if not branch:
        root, token = writable_project(project)
        branch = gitlab_request(root, token).get("default_branch")
        if not branch:
            raise HTTPException(422, "请先配置发版分支")
    head = gitlab_refs(project, "branches", name=branch)
    return create_remote_tag(project, branch, head["sha"], name)
