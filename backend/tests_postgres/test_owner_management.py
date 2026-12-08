import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import owner


class FakeResult:
    def __init__(self, rows=None):
        self._rows = rows or []

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._rows[0] if self._rows else None


class FakeSession:
    def __init__(self, *results):
        self.results = list(results)
        self.statements = []
        self.committed = False

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params or {}))
        if self.results:
            return self.results.pop(0)
        return FakeResult()

    async def commit(self):
        self.committed = True


def test_owner_poi_list_is_scoped_to_authenticated_owner():
    owner_id = uuid4()
    poi_id = uuid4()
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "id": str(poi_id),
                    "name": "Cafe",
                    "description": "Tea",
                    "lat": 10.7,
                    "lng": 106.6,
                    "trigger_radius": 30,
                    "publication_status": "published",
                    "is_active": True,
                    "images": ["https://example.test/cafe.jpg"],
                    "audio_url": "https://example.test/cafe.mp3",
                }
            ]
        )
    )

    pois = asyncio.run(
        owner.pois_cua_toi(
            session,
            {"id": str(owner_id), "username": "owner@example.test"},
        )
    )

    sql, params = session.statements[0]
    assert params == {"owner_id": owner_id}
    assert "WHERE p.owner_id = :owner_id" in sql
    assert "p.publication_status" in sql
    assert "p.is_active" in sql
    assert "poi_images AS i" in sql
    assert "poi_localizations AS l" in sql
    assert pois == [
        {
            "id": str(poi_id),
            "name": "Cafe",
            "description": "Tea",
            "lat": 10.7,
            "lng": 106.6,
            "trigger_radius": 30,
            "publication_status": "published",
            "is_active": True,
            "images": ["https://example.test/cafe.jpg"],
            "audio_url": "https://example.test/cafe.mp3",
        }
    ]


def test_owner_submissions_include_review_note_and_submission_time():
    owner_id = uuid4()
    submitted_at = datetime(2026, 11, 10, 4, 30, tzinfo=UTC)
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "id": str(uuid4()),
                    "owner_id": str(owner_id),
                    "poi_id": None,
                    "data": {"name": "Cafe"},
                    "status": "rejected",
                    "admin_note": "Please revise the location",
                    "submitted_at": submitted_at,
                    "created_at": submitted_at,
                    "username": "owner@example.test",
                }
            ]
        )
    )

    submissions = asyncio.run(
        owner.submission_cua_toi(
            session,
            {"id": str(owner_id), "username": "owner@example.test"},
        )
    )

    sql, params = session.statements[0]
    assert params == {"owner_id": owner_id}
    assert "WHERE s.owner_id = :owner_id" in sql
    assert submissions[0]["status"] == "rejected"
    assert submissions[0]["admin_note"] == "Please revise the location"
    assert submissions[0]["submitted_at"] == submitted_at.isoformat()
    assert submissions[0]["created_at"] == submitted_at.isoformat()


def test_owner_localization_list_returns_only_localizations_for_owned_poi():
    owner_id = uuid4()
    poi_id = uuid4()
    updated_at = datetime(2026, 11, 10, 4, 30, tzinfo=UTC)
    session = FakeSession(
        FakeResult(
            rows=[
                {"id": poi_id, "name": "Quán", "description": "Món Việt"},
            ]
        ),
        FakeResult(
            rows=[
                {
                    "lang": "en",
                    "name": "Restaurant",
                    "description": "Vietnamese food",
                    "audio_url": None,
                    "audio_status": "queued",
                    "updated_at": updated_at,
                }
            ]
        ),
    )

    result = asyncio.run(
        owner.localizations_cua_toi(
            str(poi_id),
            session,
            {"id": str(owner_id), "username": "owner@example.test"},
        )
    )

    assert "owner_id = :owner_id" in session.statements[0][0]
    assert session.statements[0][1] == {"poi_id": poi_id, "owner_id": owner_id}
    assert session.statements[1][1] == {"poi_id": poi_id}
    assert result["source"] == {"lang": "vi", "name": "Quán", "description": "Món Việt"}
    assert result["localizations"][0]["lang"] == "en"
    assert result["localizations"][0]["updated_at"] == updated_at.isoformat()


def test_owner_localization_list_hides_pois_not_owned_by_the_user():
    session = FakeSession()

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.localizations_cua_toi(
                str(uuid4()),
                session,
                {"id": str(uuid4()), "username": "owner@example.test"},
            )
        )

    assert error.value.status_code == 404
    assert len(session.statements) == 1


def test_owner_can_save_a_localization_for_an_owned_poi(monkeypatch):
    owner_id = uuid4()
    poi_id = uuid4()
    session = FakeSession(FakeResult(rows=[{"id": poi_id, "name": "Quán", "description": ""}]))
    saved = []

    async def allow_request(*_args):
        return None

    async def save_localization(_db, target_poi, lang, name, description):
        saved.append((target_poi, lang, name, description))
        return {"poi_id": target_poi, "lang": lang, "name": name, "description": description}

    async def record_translation(*_args):
        return None

    monkeypatch.setattr(owner, "kiem_tra", allow_request)
    monkeypatch.setattr(owner, "luu_ban_dich", save_localization)
    monkeypatch.setattr(owner, "ghi_log_dich", record_translation)

    result = asyncio.run(
        owner.cap_nhat_localization_cua_toi(
            str(poi_id),
            owner.LocalizationYeuCau(
                lang="en",
                name="  Restaurant  ",
                description="  Vietnamese cuisine  ",
            ),
            None,
            session,
            {"id": str(owner_id), "username": "owner@example.test"},
        )
    )

    assert saved == [(poi_id, "en", "Restaurant", "Vietnamese cuisine")]
    assert result["lang"] == "en"


def test_owner_can_preview_translation_without_persisting_it(monkeypatch):
    owner_id = uuid4()
    poi_id = uuid4()
    session = FakeSession(FakeResult(rows=[{"id": poi_id, "name": "Quán", "description": "Món"}]))
    translated = []

    async def allow_request(*_args):
        return None

    async def preview_translation(name, description, lang):
        translated.append((name, description, lang))
        return {"name": "Restaurant", "description": "Dish"}

    monkeypatch.setattr(owner, "kiem_tra", allow_request)
    monkeypatch.setattr(owner, "translate_poi", preview_translation)

    result = asyncio.run(
        owner.xem_truoc_localization_cua_toi(
            str(poi_id),
            owner.LocalizationPreviewYeuCau(lang="en"),
            None,
            session,
            {"id": str(owner_id), "username": "owner@example.test"},
        )
    )

    assert translated == [("Quán", "Món", "en")]
    assert result == {
        "poi_id": str(poi_id),
        "lang": "en",
        "name": "Restaurant",
        "description": "Dish",
    }
    assert len(session.statements) == 1
    assert not session.committed


def test_owner_translation_failure_does_not_replace_existing_localization(monkeypatch):
    owner_id = uuid4()
    poi_id = uuid4()
    session = FakeSession(FakeResult(rows=[{"id": poi_id, "name": "Quán", "description": ""}]))

    async def allow_request(*_args):
        return None

    async def fail_translation(*_args):
        raise owner.TranslationProviderError("DeepL failed")

    async def unexpected_save(*_args):
        raise AssertionError("a failed translation must not be persisted")

    monkeypatch.setattr(owner, "kiem_tra", allow_request)
    monkeypatch.setattr(owner, "translate_poi", fail_translation)
    monkeypatch.setattr(owner, "luu_ban_dich", unexpected_save)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.dich_localization_cua_toi(
                str(poi_id),
                owner.LocalizationPreviewYeuCau(lang="ja"),
                None,
                session,
                {"id": str(owner_id), "username": "owner@example.test"},
            )
        )

    assert error.value.status_code == 502
    assert len(session.statements) == 1
    assert not session.committed


def test_reject_submission_requires_a_non_empty_reason():
    session = FakeSession()

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.tu_choi_submission(
                str(uuid4()),
                owner.XetDuyet(admin_note=" \t "),
                session,
                {"id": str(uuid4()), "username": "admin@example.test"},
            )
        )

    assert error.value.status_code == 400
    assert session.statements == []
    assert not session.committed


def test_reject_submission_updates_review_and_notifies_owner_atomically():
    submission_id = uuid4()
    owner_id = uuid4()
    reviewer_id = uuid4()
    session = FakeSession(
        FakeResult(rows=[{"id": submission_id, "owner_id": owner_id}]),
    )

    result = asyncio.run(
        owner.tu_choi_submission(
            str(submission_id),
            owner.XetDuyet(admin_note="  Update the address  "),
            session,
            {"id": str(reviewer_id), "username": "admin@example.test"},
        )
    )

    select_sql, select_params = session.statements[0]
    update_sql, update_params = session.statements[1]
    notification_sql, notification_params = session.statements[2]
    audit_sql, audit_params = session.statements[3]
    assert result == {"ok": True}
    assert "status = 'pending'" in select_sql
    assert select_params == {"submission_id": submission_id}
    assert "status = 'rejected'" in update_sql
    assert "admin_note = :admin_note" in update_sql
    assert "reviewed_by = :reviewer_id" in update_sql
    assert update_params == {
        "submission_id": submission_id,
        "reviewer_id": reviewer_id,
        "admin_note": "Update the address",
    }
    assert "INSERT INTO owner_notifications" in notification_sql
    assert notification_params["owner_id"] == owner_id
    assert notification_params["submission_id"] == submission_id
    assert notification_params["message"] == "Đề xuất POI bị từ chối: Update the address"
    assert "INSERT INTO audit_logs" in audit_sql
    assert audit_params["action"] == "poi:reject"
    assert session.committed


def test_reject_submission_returns_not_found_when_no_pending_record_exists():
    session = FakeSession()

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.tu_choi_submission(
                str(uuid4()),
                owner.XetDuyet(admin_note="Not accepted"),
                session,
                {"id": str(uuid4()), "username": "admin@example.test"},
            )
        )

    assert error.value.status_code == 404
    assert len(session.statements) == 1
    assert not session.committed


def test_owner_management_routes_have_expected_paths_and_methods():
    routes = {
        (method, route.path)
        for route in owner.router.routes
        for method in getattr(route, "methods", set())
    }

    assert ("GET", "/owner/pois") in routes
    assert ("GET", "/owner/pois/{poi_id}/localizations") in routes
    assert ("PUT", "/owner/pois/{poi_id}/localizations") in routes
    assert ("POST", "/owner/pois/{poi_id}/localizations/preview") in routes
    assert ("POST", "/owner/pois/{poi_id}/localizations/translate") in routes
    assert ("GET", "/owner/audio/tasks") in routes
    assert ("POST", "/owner/pois/{poi_id}/audio-tasks") in routes
    assert ("POST", "/owner/audio/tasks/{task_id}/retry") in routes
    assert ("POST", "/owner/submissions/{sid}/reject") in routes


def test_owner_audio_task_list_is_scoped_and_maps_status(monkeypatch):
    owner_id = uuid4()
    task_id = uuid4()
    updated_at = datetime(2026, 12, 1, tzinfo=UTC)
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "task_id": str(task_id),
                    "poi_id": str(uuid4()),
                    "poi_name": "Cafe",
                    "lang": "en",
                    "db_status": "failed",
                    "progress": 50,
                    "loi": "TTS failed",
                    "updated_at": updated_at,
                }
            ]
        )
    )

    async def resolve_owner(_db, _user):
        return owner_id

    monkeypatch.setattr(owner, "resolve_user_id", resolve_owner)

    result = asyncio.run(
        owner.audio_tasks_cua_toi(session, {"username": "owner@example.test"})
    )

    sql, params = session.statements[0]
    assert params == {"owner_id": owner_id}
    assert "JOIN pois AS p ON p.id = t.poi_id" in sql
    assert "WHERE p.owner_id = :owner_id" in sql
    assert result[0]["task_id"] == task_id.hex
    assert result[0]["status"] == "error"
    assert result[0]["updated_at"] == updated_at.isoformat()


def test_owner_can_create_audio_task_for_owned_localization(monkeypatch):
    poi_id = uuid4()
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "name": "Cafe",
                    "description": "A neighborhood cafe",
                    "audio_url": None,
                    "has_active_task": False,
                }
            ]
        )
    )
    queued = []

    async def poi_cua_owner(_db, requested_poi_id, _user):
        assert requested_poi_id == str(poi_id)
        return {"id": poi_id}

    async def no_rate_limit(*_args):
        return None

    async def enqueue(requested_poi_id, lang):
        queued.append((requested_poi_id, lang))
        return "new-task"

    monkeypatch.setattr(owner, "_poi_cua_owner", poi_cua_owner)
    monkeypatch.setattr(owner, "kiem_tra", no_rate_limit)
    monkeypatch.setattr(owner, "khoa_cho", lambda *_args: None)
    monkeypatch.setattr(owner.quan_ly_tasks, "xep_viec", enqueue)

    result = asyncio.run(
        owner.tao_audio_task_cua_toi(
            str(poi_id),
            owner.AudioTaskYeuCau(lang="en"),
            None,
            session,
            {"username": "owner@example.test"},
        )
    )

    sql, params = session.statements[0]
    assert params == {"poi_id": poi_id, "lang": "en"}
    assert "FROM poi_localizations AS l" in sql
    assert result == {
        "task_id": "new-task",
        "poi_id": str(poi_id),
        "lang": "en",
        "status": "queued",
    }
    assert queued == [(str(poi_id), "en")]


def test_owner_cannot_duplicate_an_active_audio_task(monkeypatch):
    poi_id = uuid4()
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "name": "Cafe",
                    "description": "A neighborhood cafe",
                    "audio_url": None,
                    "has_active_task": True,
                }
            ]
        )
    )

    async def poi_cua_owner(_db, _requested_poi_id, _user):
        return {"id": poi_id}

    async def should_not_enqueue(*_args):
        raise AssertionError("An active task must not be duplicated")

    monkeypatch.setattr(owner, "_poi_cua_owner", poi_cua_owner)
    monkeypatch.setattr(owner.quan_ly_tasks, "xep_viec", should_not_enqueue)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.tao_audio_task_cua_toi(
                str(poi_id),
                owner.AudioTaskYeuCau(lang="en"),
                None,
                session,
                {"username": "owner@example.test"},
            )
        )

    assert error.value.status_code == 409


def test_owner_retry_only_requeues_failed_owned_tasks(monkeypatch):
    owner_id = uuid4()
    poi_id = uuid4()
    task_id = uuid4()
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "poi_id": str(poi_id),
                    "lang": "ja",
                    "db_status": "failed",
                    "name": "Cafe",
                    "description": "A neighborhood cafe",
                    "audio_url": None,
                    "has_active_task": False,
                }
            ]
        )
    )
    queued = []

    async def resolve_owner(_db, _user):
        return owner_id

    async def no_rate_limit(*_args):
        return None

    async def enqueue(requested_poi_id, lang):
        queued.append((requested_poi_id, lang))
        return "retry-task"

    monkeypatch.setattr(owner, "resolve_user_id", resolve_owner)
    monkeypatch.setattr(owner, "kiem_tra", no_rate_limit)
    monkeypatch.setattr(owner, "khoa_cho", lambda *_args: None)
    monkeypatch.setattr(owner.quan_ly_tasks, "xep_viec", enqueue)

    result = asyncio.run(
        owner.thu_lai_audio_task_cua_toi(
            str(task_id),
            None,
            session,
            {"username": "owner@example.test"},
        )
    )

    sql, params = session.statements[0]
    assert params == {"task_id": task_id, "owner_id": owner_id}
    assert "JOIN pois AS p ON p.id = t.poi_id" in sql
    assert "p.owner_id = :owner_id" in sql
    assert result["previous_task_id"] == task_id.hex
    assert result["task_id"] == "retry-task"
    assert queued == [(str(poi_id), "ja")]


def test_owner_cannot_retry_a_task_that_is_not_failed(monkeypatch):
    task_id = uuid4()
    session = FakeSession(
        FakeResult(
            rows=[
                {
                    "poi_id": str(uuid4()),
                    "lang": "en",
                    "db_status": "processing",
                    "name": "Cafe",
                    "description": "A neighborhood cafe",
                    "audio_url": None,
                    "has_active_task": True,
                }
            ]
        )
    )

    async def resolve_owner(_db, _user):
        return uuid4()

    async def should_not_enqueue(*_args):
        raise AssertionError("A running task must not be queued again")

    monkeypatch.setattr(owner, "resolve_user_id", resolve_owner)
    monkeypatch.setattr(owner.quan_ly_tasks, "xep_viec", should_not_enqueue)

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            owner.thu_lai_audio_task_cua_toi(
                str(task_id),
                None,
                session,
                {"username": "owner@example.test"},
            )
        )

    assert error.value.status_code == 409
