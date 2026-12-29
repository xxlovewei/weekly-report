from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.main import app  # 初始化应用路由
from app import deployments as d
from app.models import User, UserRoleLink


def test_history_and_memo_range(monkeypatch):
    # 独立内存库，只读历史数据，不连接 GitLab 或验收库。
    engine = create_engine("sqlite://")
    for model in (User, UserRoleLink, d.DeploymentVersion, d.DeploymentPlan, d.DeploymentMemo,
                  d.DeploymentMemoTarget, d.DeploymentItem):
        model.__table__.create(engine)
    project = SimpleNamespace(id=1, alias="测试", deployment_network="internal", deployment_level="regional")
    monkeypatch.setattr(d, "get_active_project", lambda db, key: project)
    monkeypatch.setattr(d, "lock_task_changes", lambda db: None)
    with Session(engine) as db:
        versions = [d.DeploymentVersion(project_id=1, number=n) for n in ("1.8.0", "1.9.0", "1.10.0", "2.0.0")]
        db.add_all(versions)
        for i, site in enumerate(("beijing", "shanghai", "wuhan", "jinan")):
            db.add(d.new_plan(project, site, versions[i], status="failed" if i == 3 else "succeeded",
                              upgrade_content=str(i)))
        db.add(d.new_plan(project, "xian", versions[2], status="succeeded", upgrade_content="重复"))
        for i, version in enumerate([*versions, None]):
            db.add(d.DeploymentMemo(project_id=1, network="internal", author_id=1, title=str(i), notes="",
                                    version=version, targets=[d.DeploymentMemoTarget(site="beijing")]))
        db.flush()
        assert [v["number"] for v in d.list_versions(1, published_only=True, db=db)] == ["1.10.0", "1.9.0", "1.8.0"]
        notes = d.release_notes(db, 1, "1.10.0")
        current = d.current_plan(db, project, "beijing")
        assert d.site_upgrade_content(notes, current) == "------------1.9.0------------\n1\n------------1.10.0------------\n2"
        assert d.site_upgrade_content(notes, d.current_plan(db, project, "shanghai")) == "2"
        plan = d.new_plan(project, "beijing", versions[2], from_version=current.version)
        assert [memo.title for memo in d.memo_candidates(db, plan).values()] == ["1", "2", "4"]
        request = d.PlansInput(project_id=1, sites=["guangzhou"], version_id=versions[2].id,
                               scheduled_at="2026-01-01T08:00:00+08:00")
        result = d.create_plans(request, actor=None, db=db)
        assert result[0]["upgrade_content"] == d.site_upgrade_content(notes, None)
