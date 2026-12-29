import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from fastapi import HTTPException

from app import gitlab


BASE = "https://gitlab.example.com"
SOURCE_SHA = "a" * 40
TARGET_SHA = "b" * 40
PROJECT = SimpleNamespace(gitlab_url=BASE, gitlab_id=42, url=f"{BASE}/team/app")


@pytest.fixture
def repository(monkeypatch):
    monkeypatch.setenv("REVIEW_GITLAB_URLS", BASE)
    monkeypatch.setenv("DEPLOYMENT_GITLAB_TOKENS", json.dumps({BASE: "read"}))
    monkeypatch.setenv("DEPLOYMENT_GITLAB_WRITE_TOKENS", json.dumps({f"{BASE}/42": "write"}))
    monkeypatch.setattr(gitlab, "sleep", lambda delay: None)

    def install(responses):
        calls = []
        pending = iter(responses)

        class Response:
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def read(self):
                return json.dumps(self.payload)

        def open_request(request, timeout):
            calls.append((request.full_url.split("/projects/42")[1], request.get_method(),
                          request.get_header("Private-token"), json.loads(request.data) if request.data else None))
            payload = next(pending)
            if isinstance(payload, int):
                raise HTTPError(request.full_url, payload, "", None, None)
            response = Response()
            response.payload = payload
            return response

        monkeypatch.setattr(gitlab, "build_opener", lambda *_: SimpleNamespace(open=open_request))
        return calls

    return install


def ref(name, sha):
    return {"name": name, "commit": {"id": sha}}


@pytest.mark.parametrize("status", ["mergeable", "conflict"])
def test_remote_merge_polls_and_only_updates_target_when_mergeable(repository, status):
    calls = repository([
        ref("feature", SOURCE_SHA), ref("main", TARGET_SHA), {"iid": 17},
        {"detailed_merge_status": "checking"}, {"detailed_merge_status": status},
        {"state": "merged" if status == "mergeable" else "closed"},
    ])
    if status == "mergeable":
        assert gitlab.merge_remote_branches(PROJECT, "feature", SOURCE_SHA, "main") == {"iid": 17}
        assert calls[-1] == ("/merge_requests/17/merge", "PUT", "write",
                             {"sha": SOURCE_SHA, "should_remove_source_branch": False, "squash": False})
    else:
        with pytest.raises(HTTPException, match="存在合并冲突.*已关闭") as error:
            gitlab.merge_remote_branches(PROJECT, "feature", SOURCE_SHA, "main")
        assert error.value.status_code == 409
        assert calls[-1] == ("/merge_requests/17", "PUT", "write", {"state_event": "close"})
        assert all(not path.endswith("/merge") for path, *_ in calls)
    assert [call[2] for call in calls] == ["read", "read", "write", "write", "write", "write"]


@pytest.mark.parametrize("checks", [6, 11])
def test_remote_merge_waits_for_slow_checks_then_uses_immediate_merge(repository, checks):
    statuses = [{"detailed_merge_status": "checking"}] * checks
    if checks < 11:
        statuses.append({"detailed_merge_status": "mergeable"})
    calls = repository([
        ref("feature", SOURCE_SHA), ref("main", TARGET_SHA), {"iid": 17},
        *statuses, {"state": "merged"},
    ])
    assert gitlab.merge_remote_branches(PROJECT, "feature", SOURCE_SHA, "main") == {"iid": 17}
    assert len([call for call in calls if call[:2] == ("/merge_requests/17", "GET")]) == len(statuses)
    assert calls[-1] == ("/merge_requests/17/merge", "PUT", "write",
                         {"sha": SOURCE_SHA, "should_remove_source_branch": False, "squash": False})


def test_remote_merge_reports_server_policy_after_immediate_merge_refusal(repository):
    calls = repository([
        ref("feature", SOURCE_SHA), ref("main", TARGET_SHA), {"iid": 17},
        {"detailed_merge_status": "mergeable"}, 405,
        {"detailed_merge_status": "not_approved"}, {"state": "closed"},
    ])
    with pytest.raises(HTTPException, match="尚未获得所需审批.*已关闭") as error:
        gitlab.merge_remote_branches(PROJECT, "feature", SOURCE_SHA, "main")
    assert error.value.status_code == 409
    assert calls[-1] == ("/merge_requests/17", "PUT", "write", {"state_event": "close"})


@pytest.mark.parametrize("existing_sha", [None, SOURCE_SHA, TARGET_SHA])
def test_remote_tag_pins_commit_and_handles_existing_tags(repository, existing_sha):
    responses = [ref("feature", SOURCE_SHA)]
    responses += [ref("v1.0", SOURCE_SHA)] if existing_sha is None else [405, ref("v1.0", existing_sha)]
    calls = repository(responses)
    if existing_sha == TARGET_SHA:
        with pytest.raises(HTTPException, match="指向其他提交"):
            gitlab.create_remote_tag(PROJECT, "feature", SOURCE_SHA, "v1.0")
    else:
        assert gitlab.create_remote_tag(PROJECT, "feature", SOURCE_SHA, "v1.0")["sha"] == SOURCE_SHA
    assert calls[1] == ("/repository/tags", "POST", "write", {"tag_name": "v1.0", "ref": SOURCE_SHA})


def test_stale_source_blocks_remote_write(repository):
    calls = repository([ref("feature", TARGET_SHA)])
    with pytest.raises(HTTPException, match="提交已更新"):
        gitlab.create_remote_tag(PROJECT, "feature", SOURCE_SHA, "v1.0")
    assert len(calls) == 1 and calls[0][1:3] == ("GET", "read")


def test_instance_write_token_is_shared_within_the_configured_instance(repository, monkeypatch):
    other_base = "https://other.example.com"
    other_instance = SimpleNamespace(gitlab_url=other_base, gitlab_id=43, url=f"{other_base}/team/app")
    shared_project = SimpleNamespace(gitlab_url=BASE, gitlab_id=43, url=f"{BASE}/team/other")
    monkeypatch.setenv("REVIEW_GITLAB_URLS", f"{BASE},{other_base}")
    monkeypatch.setenv("DEPLOYMENT_GITLAB_TOKENS", json.dumps({BASE: "read", other_base: "other-read"}))
    monkeypatch.setenv("DEPLOYMENT_GITLAB_WRITE_TOKENS", json.dumps({BASE: "shared", f"{BASE}/42": "write"}))

    assert gitlab.writable_project(PROJECT)[1] == "write"
    assert gitlab.writable_project(shared_project) == (f"{BASE}/api/v4/projects/43", "shared")
    with pytest.raises(HTTPException, match="尚未配置.*写入凭据"):
        gitlab.writable_project(other_instance)


def test_read_relay_only_routes_the_configured_gitlab_origin(monkeypatch):
    relay = "http://host.docker.internal:19091"
    monkeypatch.setenv("DEPLOYMENT_GITLAB_READ_RELAY", f"{BASE}={relay}")
    seen = []

    class Response:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def read(self):
            return "[]"

    def open_request(request, timeout):
        seen.append((request.full_url, request.get_header("Host")))
        return Response()

    monkeypatch.setattr(gitlab, "build_opener", lambda *_: SimpleNamespace(open=open_request))
    resource = "/api/v4/projects/42/repository/branches?search=release%2F"
    gitlab.read_gitlab_json(BASE + resource, "test-read")
    gitlab.read_gitlab_json("https://other.example.com" + resource, "test-read")
    assert seen == [(relay + resource, "gitlab.example.com"), ("https://other.example.com" + resource, None)]


def test_write_relay_is_opt_in_and_preserves_request_method(repository, monkeypatch):
    relay = "http://host.docker.internal:19091"
    monkeypatch.setenv("DEPLOYMENT_GITLAB_READ_RELAY", f"{BASE}={relay}")
    resource = "/api/v4/projects/42/repository/tags"
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def read(self):
            return "{}"

    def open_request(request, timeout):
        requests.append((request.full_url, request.get_method(), request.get_header("Host"), json.loads(request.data)))
        return Response()

    monkeypatch.setattr(gitlab, "build_opener", lambda *_: SimpleNamespace(open=open_request))
    gitlab.gitlab_request(BASE + resource, "write", "POST", tag_name="v1")
    monkeypatch.setenv("DEPLOYMENT_GITLAB_WRITE_RELAY", f"{BASE}={relay}")
    gitlab.gitlab_request(BASE + resource, "write", "POST", tag_name="v1")
    gitlab.gitlab_request("https://other.example.com" + resource, "write", "POST", tag_name="v1")
    assert requests == [
        (BASE + resource, "POST", None, {"tag_name": "v1"}),
        (relay + resource, "POST", "gitlab.example.com", {"tag_name": "v1"}),
        ("https://other.example.com" + resource, "POST", None, {"tag_name": "v1"}),
    ]


def test_release_tag_reuses_existing_without_write(repository):
    calls = repository([ref("v1.2.3", TARGET_SHA)])
    assert gitlab.release_tag(PROJECT, "v1.2.3")["sha"] == TARGET_SHA
    assert len(calls) == 1 and calls[0][1] == "GET"


def test_release_tag_uses_release_head(repository):
    project = SimpleNamespace(**vars(PROJECT), release_branch="stable")
    head = ref("stable", TARGET_SHA)
    calls = repository([404, head, head, ref("v1.2.3", TARGET_SHA)])
    assert gitlab.release_tag(project, "v1.2.3")["sha"] == TARGET_SHA
    assert calls[-1][3] == {"tag_name": "v1.2.3", "ref": TARGET_SHA}


def test_plan_release(repository):
    project = SimpleNamespace(**vars(PROJECT), development_branch="dev", release_branch="main")
    source, target = ref("dev", SOURCE_SHA), ref("main", TARGET_SHA)
    tag = ref("v1.2.3", TARGET_SHA)

    calls = repository([tag])
    with pytest.raises(HTTPException, match="已存在"):
        gitlab.plan_release(project, tag["name"], can_merge=True)
    assert len(calls) == 1 and calls[0][1] == "GET"

    # 相同提交、已包含开发分支这两种情况都直接打标。
    for checks in ([ref("dev", TARGET_SHA), target], [source, target, {"commits": []}]):
        calls = repository([404, *checks, target, tag])
        head, created = gitlab.plan_release(project, tag["name"], can_merge=True)
        assert head["sha"] == created["sha"] == TARGET_SHA
        assert [path for path, method, *_ in calls if method != "GET"] == ["/repository/tags"]

    checks = [404, source, target, {"commits": [{"id": SOURCE_SHA}]}, source, target, {"iid": 17}]
    repository(checks[:4])
    with pytest.raises(HTTPException, match="没有合并"):
        gitlab.plan_release(project, tag["name"], can_merge=False)

    calls = repository([*checks, {"has_conflicts": True}, {"state": "closed"}])
    with pytest.raises(HTTPException, match="合并冲突"):
        gitlab.plan_release(project, tag["name"], can_merge=True)
    assert all(path != "/repository/tags" for path, *_ in calls)

    merged = ref("main", SOURCE_SHA)
    calls = repository([*checks, {"detailed_merge_status": "mergeable"}, {"state": "merged"},
                        merged, merged, ref(tag["name"], SOURCE_SHA)])
    head, created = gitlab.plan_release(project, tag["name"], can_merge=True)
    assert head["sha"] == created["sha"] == calls[-1][-1]["ref"] == SOURCE_SHA

    repository([404, ref("dev", TARGET_SHA), target, target, 400, tag])
    with pytest.raises(HTTPException, match="已存在"):
        gitlab.plan_release(project, tag["name"], can_merge=True)
