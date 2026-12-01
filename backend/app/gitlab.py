"""审查配置和发版管理共用的 GitLab 只读仓库查询。"""
import json
import os
import re
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException

SHA_PATTERN = r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$"
RefKind = Literal["branches", "tags"]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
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
    try:
        tokens = json.loads(os.getenv("DEPLOYMENT_GITLAB_TOKENS") or "{}")
        token = tokens.get(base) if isinstance(tokens, dict) and base in allowed else None
    except ValueError:
        token = None
    if not isinstance(token, str) or not token.strip():
        raise HTTPException(503, "管理员尚未配置此 GitLab 实例的只读凭据")
    return f"{base}/api/v4/projects/{identifier}/repository", token


def read_gitlab_json(url, token):
    with build_opener(NoRedirect()).open(Request(url, headers={"PRIVATE-TOKEN": token}), timeout=10) as response:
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
