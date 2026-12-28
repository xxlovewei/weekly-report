from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from .test_api import clean_db, client, mutate
from .test_meeting_assignments import current_week
from app.reviews import SHANGHAI
from app import gitlab


def test_project_branch_filters_use_current_repository_and_round_trip_to_worker(monkeypatch):
    admin, alice = client("admin"), client("alice")
    base = "https://git.example.com"
    payload = {"name": "Demo", "url": f"{base}/team/demo"}
    projects = "/api/reviews/projects"
    branches_url = "/api/reviews/gitlab/branches"
    monkeypatch.setenv("REVIEW_GITLAB_URLS", base)
    monkeypatch.setenv("DEPLOYMENT_GITLAB_TOKENS", '{"https://git.example.com":"test-only"}')
    monkeypatch.setenv("REVIEW_WORKER_TOKEN", "test-worker")
    calls = []

    def upstream(url, token):
        assert token == "test-only"
        path = urlsplit(url)
        assert path.path == "/api/v4/projects/team%2Fdemo/repository/branches"
        params = parse_qs(path.query)
        calls.append(params)
        names = ["main"] if params["page"] == ["1"] else ["release/1"]
        return [{"name": name, "commit": {"id": "a" * 40}} for name in names], "2" if names == ["main"] else ""

    monkeypatch.setattr(gitlab, "read_gitlab_json", upstream)
    assert alice.post(branches_url, json={"url": payload["url"]}).status_code == 403
    assert admin.post(branches_url, json={"url": base + ".other/team/demo"}).status_code == 422
    page = admin.post(branches_url, json={"url": payload["url"], "search": "release/", "page": 2}).json()
    assert [ref["name"] for ref in page["items"]] == ["release/1"] and not page["has_more"]
    assert calls[-1]["search"] == ["release/"]
    project = admin.post(projects, json=payload).json()
    path = f"{projects}/{project['id']}"
    assert project["branch_exclusions_enabled"] is True
    assert project["excluded_branch_substrings"] == ["/"] and project["review_branches"] == []
    changed = {**payload, "excluded_branch_substrings": [" / ", "old", " ", "/"],
               "review_branches": ["main", "release/1", "main"]}
    assert admin.put(path, json={**changed, "review_branches": ["main", "other"]}).status_code == 422
    saved = admin.put(path, json=changed).json()
    assert saved["excluded_branch_substrings"] == ["/", "old"] and saved["review_branches"] == ["main", "release/1"]

    # 已选分支保存后即使 GitLab 暂时离线，也能关闭排除、保留文本或取消选择。
    calls.clear()
    disabled = admin.put(path, json={**changed, "branch_exclusions_enabled": False}).json()
    assert disabled["branch_exclusions_enabled"] is False and disabled["skip_slash_branches"] is False
    assert disabled["excluded_branch_substrings"] == ["/", "old"]
    assert admin.put(path, json={**payload, "skip_slash_branches": False}).json() == disabled
    assert admin.delete(path).status_code == 200
    assert admin.put(projects, json={"projects": [payload]}).json() == [disabled]
    worker = admin.get("/api/reviews/worker/projects", headers={"Authorization": "Bearer test-worker"}).json()
    assert worker["projects"] == [disabled]
    assert admin.put(path, json={**payload, "review_branches": []}).json()["review_branches"] == []
    assert calls == []


def test_common_review_projects_are_shared_and_only_admin_can_change_them():
    admin, alice = client("admin"), client("alice")
    projects = "/api/reviews/projects"
    payload = {"name": "Demo", "url": "https://git.example.com/team/demo"}
    project = admin.post(projects, json={**payload, "visibility": "internal", "owner": "legacy-team"}).json()
    assert project["is_common"] is False
    path = f"{projects}/{project['id']}"
    day = "/api/reviews/days/2026-11-12"
    assert alice.get(day).json()["common_project_ids"] == []
    assert alice.patch(path, json={"is_common": True}).status_code == 403
    assert admin.patch(path, json={"is_common": True}).json()["is_common"] is True
    edited = admin.put(path, json={**payload, "alias": "新别名"}).json()
    assert edited["is_common"] is True
    assert (edited["visibility"], edited["owner"]) == ("internal", "legacy-team")
    assert alice.get(day).json()["common_project_ids"] == [project["id"]]
    assert admin.patch(path, json={"is_common": False}).json()["is_common"] is False
    assert alice.get(day).json()["common_project_ids"] == []


def test_daily_report_is_retry_safe_and_syncs_issue_status_with_weekly_task(monkeypatch):
    admin, alice, bob = client("admin"), client("alice"), client("bob")
    projects = "/api/reviews/projects"
    payload = {"name": "Demo", "url": "https://git.example.com/team/demo", "owner": "team"}
    assert alice.post(projects, json=payload).status_code == 403
    project = admin.post(projects, json=payload).json()
    assert project["alias"] == "Demo" and project["skip_slash_branches"] is True
    monkeypatch.setenv("REVIEW_WORKER_TOKEN", "local-test-worker-token")
    worker = "/api/reviews/worker"
    worker_headers = {"Authorization": "Bearer local-test-worker-token"}
    assert admin.get(f"{worker}/projects").status_code == 401
    assert admin.get(f"{worker}/projects", headers=worker_headers).json()["projects"] == [project]
    assert admin.get(f"{worker}/projects", headers=worker_headers).json()["ocr_attempts"] is True

    project_id = project["id"]
    issue = {"project_id": project_id, "fingerprint": "a" * 64, "author": "alice", "title": "检查空值",
             "severity": "高危", "sha": "abcd", "commit_message": "commit", "risk": "可能抛异常"}
    data = {"report_date": "2026-11-12", "commit_date": "2026-11-11", "model": "model", "duration_seconds": 14,
            "projects": [{"project_id": project_id, "alias": project["alias"], "commits": [], "positives": ["增加单元测试"]}],
            "issues": [issue, {**issue, "fingerprint": "b" * 64, "author": "unknown", "severity": "低危"},
                       {**issue, "fingerprint": "c" * 64, "severity": "低危"},
                       {**issue, "fingerprint": "d" * 64, "severity": "低危"}]}
    attempts = [{"status": "partial", "elapsed": "2m", "selected": 2, "failed": 1, "error": "",
                 "files": [{"path": "src/test.py", "reason": "任务被取消"}]},
                {"status": "complete", "elapsed": "1m", "selected": 2, "failed": 0, "files": [], "error": ""}]
    data["projects"][0]["commits"] = [{"sha": "abcd", "author": "alice", "title": "测试",
                                       "status": "complete", "ocr_attempts": attempts}]
    assert admin.post(f"{worker}/reports", json=data, headers=worker_headers).status_code == 200
    day = "/api/reviews/days/2026-11-12"
    marks = "/api/calendar/marks?year=2026&scope=review-records"
    empty_report = {**data, "report_date": "2026-11-13", "commit_date": "2026-11-12", "issues": []}
    assert admin.post(f"{worker}/reports", json=empty_report, headers=worker_headers).status_code == 200
    assert alice.get(f"{marks}&month=11").json() == ["2026-11-12", "2026-11-13"]
    assert alice.get(f"{marks}&month=11&include_issue_counts=true").json() == [
        {"date": "2026-11-12", "issue_count": 4},
        {"date": "2026-11-13", "issue_count": 0},
    ]
    assert alice.get(f"{marks}&month=10&include_issue_counts=true").json() == []
    daily = alice.get(day).json()
    assert daily["summary"]["model"] == "model"
    assert daily["summary"]["projects"][0]["commits"][0]["ocr_attempts"] == attempts
    mine, unknown, completed, ignored = daily["issues"]
    assert mine["mine"] and mine["author_name"] == "小王" and unknown["anonymous"]
    issue_path = f"/api/reviews/issues/{mine['id']}"
    week = f"/api/weeks/{current_week()}"
    board = "/api/board-tasks"
    assert alice.post(f"{issue_path}/task").status_code == 200
    assert bob.post(f"{issue_path}/task").status_code == 200
    assert bob.get(board).json()["tasks"] == []
    assert alice.get(week).json()["tasks"] == []
    assert bob.patch(issue_path, json={"status": "已完成"}).status_code == 403
    card, = alice.get(board).json()["tasks"]
    assert (card["state"], card["category_name"], card["name"], card["review_issue_id"]) == (
        "inbox", "改bug", f"修改bugISSUE-{mine['id']:02d}", mine["id"])
    move = f"{board}/{card['id']}/status"
    assert alice.patch(move, json={"state": "in_progress", "revision": card["revision"],
                                   "week_start": current_week().isoformat()}).status_code == 200
    weekly = alice.get(week).json()
    task, = weekly["tasks"]
    assert (task["category_name"], task["task_group"], task["description"]) == ("改bug", card["name"], "检查空值")
    assert task["work_days"] == [] and task["review_issue_id"] == mine["id"]
    assert alice.patch(issue_path, json={"status": "忽略", "notes": "  "}).status_code == 422
    assert alice.patch(issue_path, json={"status": "忽略", "notes": "误报"}).status_code == 200
    assert alice.get(week).json()["tasks"][0]["status"] == "忽略"
    task_path = f"{week}/tasks/{task['id']}"
    assert mutate(alice, "PATCH", task_path, weekly["revision"], {"status": "已完成"}).status_code == 409
    assert mutate(alice, "PATCH", task_path, weekly["revision"] + 1, {"status": "已完成"}).status_code == 200
    assert alice.patch(issue_path, json={"notes": "追加备注"}).json()["status"] == "已完成"
    assert alice.get(week).json()["revision"] == weekly["revision"] + 2
    data["issues"][0].update(title="检查缺少的空值判断", risk="缺少判空时会抛异常", suggestion="调用前先判断参数是否为空。")
    assert admin.post(f"{worker}/reports", json=data, headers=worker_headers).status_code == 200
    updated = alice.get(day).json()["issues"]
    assert len(updated) == 4 and updated[0]["id"] == mine["id"] and updated[0]["status"] == "已完成"
    assert updated[0]["notes"] == "追加备注" and updated[0]["task_added"]
    detail = alice.get(issue_path).json()
    assert detail == {**updated[0], "project_alias": project["alias"]}
    assert updated[0]["title"] == "检查缺少的空值判断" and updated[0]["suggestion"] == "调用前先判断参数是否为空。"
    current_card, = alice.get(board).json()["tasks"]
    deleted = alice.delete(f"{board}/{current_card['id']}",
                           params={"revision": current_card["revision"], "week_start": current_week()})
    assert deleted.status_code == 200
    assert alice.get(issue_path).json()["task_added"] is False
    assert alice.get(day).json()["issues"][0]["task_added"] is False
    assert alice.post(f"{issue_path}/task").status_code == 200
    assert bob.post(f"{issue_path}/task").status_code == 200
    replacement, = alice.get(board).json()["tasks"]
    assert replacement["id"] != current_card["id"] and replacement["review_issue_id"] == mine["id"]
    assert replacement["state"] == "done" and replacement["has_current_detail"]
    assert bob.get(board).json()["tasks"] == []
    assert alice.get(issue_path).json()["task_added"] is True
    assert alice.get(day).json()["issues"][0]["task_added"] is True
    for entry, status, column in ((unknown, "40%", "in_progress"), (completed, "已完成", "done")):
        path = f"/api/reviews/issues/{entry['id']}"
        assert alice.patch(path, json={"status": status}).status_code == 200
        for _ in range(2):
            assert alice.post(f"{path}/task").status_code == 200
        added_card, = (item for item in alice.get(board).json()["tasks"] if item["review_issue_id"] == entry["id"])
        added_detail, = (item for item in alice.get(week).json()["tasks"] if item["board_task_id"] == added_card["id"])
        assert added_card["state"] == column and added_card["has_current_detail"]
        assert added_detail["status"] == status and added_detail["work_days"] == [datetime.now(SHANGHAI).isoweekday()]
    ignored_path = f"/api/reviews/issues/{ignored['id']}"
    assert alice.patch(ignored_path, json={"status": "忽略"}).status_code == 200
    assert alice.post(f"{ignored_path}/task").status_code == 422
    alice_messages = alice.get("/api/notifications").json()["items"]
    assert len(alice_messages) == 1 and alice_messages[0]["target"] == {"date": "2026-11-12"}
    assert admin.patch(f"{projects}/{project_id}", json={"is_common": True}).status_code == 200
    assert alice.get(day).json()["common_project_ids"] == [project_id]
    assert admin.delete(f"{projects}/{project_id}").status_code == 200
    assert admin.get(projects).json() == []
    historical = alice.get(day).json()
    assert historical["projects"] == {str(project_id): "Demo"}
    assert historical["common_project_ids"] == []
    assert historical["summary"]["projects"][0]["project_url"] == payload["url"]

    next_week = current_week() + timedelta(days=7)
    monkeypatch.setattr("app.main.current_work_week", lambda: next_week)
    resumed = mutate(alice, "POST", f"/api/weeks/{next_week}/add-in-progress", 0).json()
    resumed_task, = resumed["tasks"]
    assert (resumed_task["review_issue_id"], resumed_task["status"], resumed_task["description"]) == (unknown["id"], "40%", "")


def test_merge_issue_notifications_follow_issue_authors(monkeypatch):
    admin, alice, bob = client("admin"), client("alice"), client("bob")
    project = admin.post("/api/reviews/projects", json={"name": "Demo", "url": "https://git.example.com/team/demo"}).json()
    monkeypatch.setenv("REVIEW_WORKER_TOKEN", "local-test-worker-token")
    headers = {"Authorization": "Bearer local-test-worker-token"}
    sha = "a" * 40
    issue = {"project_id": project["id"], "title": "调用前检查参数", "severity": "中危",
             "sha": sha, "commit_message": "Merge feature", "risk": "检查参数可避免异常"}
    report = {"report_date": "2026-12-03", "commit_date": "2026-12-02", "model": "model", "duration_seconds": 1,
              "projects": [{"project_id": project["id"], "alias": "Demo", "positives": [],
                            "commits": [{"sha": sha, "author": "admin", "title": "Merge feature", "status": "complete"}]}],
              "issues": [{**issue, "fingerprint": "1" * 64, "author": "alice"},
                         {**issue, "fingerprint": "2" * 64, "author": "bob"}]}
    worker = "/api/reviews/worker/reports"
    assert admin.post(worker, json=report, headers=headers).status_code == 200
    assert len(alice.get("/api/notifications").json()["items"]) == 1
    assert len(bob.get("/api/notifications").json()["items"]) == 1
    assert admin.get("/api/notifications").json()["items"] == []
    # 无法确定具体作者的问题由管理员接收。同日重投不重复提醒已有收件人。
    report["issues"].append({**issue, "fingerprint": "3" * 64, "author": ""})
    assert admin.post(worker, json=report, headers=headers).status_code == 200
    for user in (admin, alice, bob):
        assert len(user.get("/api/notifications").json()["items"]) == 1


def test_transfer_notification_access_filters_and_read_state():
    admin, alice, bob = client("admin"), client("alice"), client("bob")
    week_start = current_week()
    week = f"/api/weeks/{week_start}"
    state = mutate(alice, "POST", f"{week}/tasks", 0).json()
    task_id = state["tasks"][0]["id"]
    bob_id = alice.get("/api/task-transfer-recipients").json()[0]["id"]
    assert mutate(alice, "POST", f"{week}/tasks/{task_id}/transfer", state["revision"], {"user_id": bob_id}).status_code == 200
    path = "/api/notifications"
    message, = bob.get(path).json()["items"]
    board_task, = bob.get("/api/board-tasks").json()["tasks"]
    assert message["target"] == {"board_task": board_task["id"]} and message["is_read"] is False
    assert alice.patch(f"{path}/{message['id']}", json={"is_read": True}).status_code == 404
    assert alice.get(f"{path}?all_users=true").status_code == 403
    assert bob.get(f"{path}/unread").json() == {"count": 1}
    assert bob.patch(f"{path}/{message['id']}", json={"is_read": True}).status_code == 200
    assert bob.get(f"{path}/unread").json() == {"count": 0}
    overview, = admin.get(path, params={"all_users": True, "is_read": True, "kind": "转交任务"}).json()["items"]
    assert overview["recipient"] == "小李" and "target" not in overview
    assert admin.get(path, params={"all_users": True, "day": "2000-01-01"}).json()["total"] == 0
    assert bob.patch(f"{path}/{message['id']}", json={"is_read": False}).status_code == 200
    assert bob.get(f"{path}/unread").json() == {"count": 1}
