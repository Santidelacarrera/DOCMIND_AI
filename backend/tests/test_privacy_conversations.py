"""Ley N° 21.719 endpoints with private conversations (mejora 33): the export opens each sealed turn for
its own user, shows a turn that fails to open as unreadable instead of failing the whole export, the
erasure removes conversations with their messages, and an API key cannot act as a person here."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, select

from app import conversations
from app.core import settings
from app.db import SessionLocal
from app.models import (
    Conversation,
    ConversationMessage,
    OrganizationMember,
    QueryHistory,
    Role,
    User,
)

KEY = SecretStr("privacy-test-conversation-secret-2026")


def _user_id(email: str) -> uuid.UUID:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user is not None
        return user.id


def _seed_conversation(org: uuid.UUID, user: uuid.UUID, turns: list[tuple[str, str]], *, corrupt_seq: int | None = None) -> uuid.UUID:
    conv_id = uuid.uuid4()
    with SessionLocal.begin() as db:
        db.add(Conversation(id=conv_id, organization_id=org, user_id=user))
        db.flush()
        for seq, (role, text) in enumerate(turns, start=1):
            payload = conversations.seal(org, conv_id, seq, role, {"text": text})
            if seq == corrupt_seq:  # one flipped byte: the tag no longer matches
                payload = payload[:-1] + bytes([payload[-1] ^ 0x01])
            db.add(ConversationMessage(organization_id=org, conversation_id=conv_id, seq=seq, role=role, payload=payload))
    return conv_id


def _count(model: Any, conv_id: uuid.UUID) -> int:
    column = model.id if model is Conversation else model.conversation_id
    with SessionLocal() as db:
        return int(db.scalar(select(func.count()).select_from(model).where(column == conv_id)) or 0)


def test_export_opens_the_users_turns_and_marks_an_unreadable_one(register: Any, client: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(settings(), "conversation_encryption_key", KEY)
    assert conversations.enabled()
    acct = register()
    org = uuid.UUID(acct.org)
    conv_id = _seed_conversation(
        org, _user_id(acct.email),
        [("user", "¿Cuál es el plazo?"), ("assistant", "30 días [1]."), ("user", "¿Y la multa?")],
        corrupt_seq=3,
    )

    res = client.get(f"/api/v1/privacy/me/export?organization_id={acct.org}", headers={"Authorization": f"Bearer {acct.token}"})

    assert res.status_code == 200
    exported = {c["id"]: c for c in res.json()["conversations"]}
    turns = exported[str(conv_id)]["turns"]
    assert [(t["seq"], t["role"], t["text"]) for t in turns] == [
        (1, "user", "¿Cuál es el plazo?"),
        (2, "assistant", "30 días [1]."),
        (3, "user", "[unreadable]"),
    ]
    assert "created_at" in turns[0] and "created_at" not in turns[2]


def test_export_lists_conversations_without_their_text_when_the_key_is_not_set(register: Any, client: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(settings(), "conversation_encryption_key", KEY)
    acct = register()
    conv_id = _seed_conversation(uuid.UUID(acct.org), _user_id(acct.email), [("user", "texto privado")])
    monkeypatch.setattr(settings(), "conversation_encryption_key", None)

    res = client.get(f"/api/v1/privacy/me/export?organization_id={acct.org}", headers={"Authorization": f"Bearer {acct.token}"})

    assert res.status_code == 200
    exported = {c["id"]: c for c in res.json()["conversations"]}
    assert exported[str(conv_id)]["turns"] == []
    assert "texto privado" not in res.text


def test_export_never_includes_another_users_conversation(register: Any, client: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(settings(), "conversation_encryption_key", KEY)
    owner, other = register(), register()
    conv_id = _seed_conversation(uuid.UUID(owner.org), _user_id(owner.email), [("user", "solo del dueño")])

    res = client.get(f"/api/v1/privacy/me/export?organization_id={other.org}", headers={"Authorization": f"Bearer {other.token}"})

    assert res.status_code == 200
    assert str(conv_id) not in {c["id"] for c in res.json()["conversations"]}
    assert "solo del dueño" not in res.text


def test_erasure_removes_the_users_conversations_and_their_messages(register: Any, client: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(settings(), "conversation_encryption_key", KEY)
    acct, other = register(), register()
    mine = _seed_conversation(uuid.UUID(acct.org), _user_id(acct.email), [("user", "a"), ("assistant", "b")])
    theirs = _seed_conversation(uuid.UUID(other.org), _user_id(other.email), [("user", "c")])

    res = client.delete(f"/api/v1/privacy/me/history?organization_id={acct.org}", headers={"Authorization": f"Bearer {acct.token}"})

    assert res.status_code == 200
    assert res.json()["conversations_deleted"] == 1
    assert _count(Conversation, mine) == 0 and _count(ConversationMessage, mine) == 0
    assert _count(Conversation, theirs) == 1 and _count(ConversationMessage, theirs) == 1


def test_an_api_key_cannot_export_or_erase_a_persons_data(register: Any, client: Any) -> None:
    acct = register()
    created = client.post(
        f"/api/v1/api-keys?organization_id={acct.org}&name=privacy",
        json=["documents:read"],
        headers={"Authorization": f"Bearer {acct.token}"},
    )
    assert created.status_code == 201
    key = {"Authorization": f"Bearer {created.json()['key']}"}

    exported = client.get(f"/api/v1/privacy/me/export?organization_id={acct.org}", headers=key)
    erased = client.delete(f"/api/v1/privacy/me/history?organization_id={acct.org}", headers=key)

    assert exported.status_code == 403 and "USER_SESSION_REQUIRED" in exported.text
    assert erased.status_code == 403 and "USER_SESSION_REQUIRED" in erased.text


def _join(org: uuid.UUID, user: uuid.UUID) -> None:
    with SessionLocal.begin() as db:
        db.add(OrganizationMember(organization_id=org, user_id=user, role=Role.member))


def _seed_query(org: uuid.UUID, user: uuid.UUID, question: str) -> None:
    with SessionLocal.begin() as db:
        db.add(QueryHistory(organization_id=org, user_id=user, question=question, answer_preview="",
                            abstained=False, mode="generative", citations=[], document_ids=[]))


def _queries(org: uuid.UUID, user: uuid.UUID) -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count()).select_from(QueryHistory)
                             .where(QueryHistory.organization_id == org, QueryHistory.user_id == user)) or 0)


def test_two_members_of_one_organization_export_and_erase_only_their_own(register: Any, client: Any, monkeypatch: Any) -> None:
    """Security and QA on #170: across organizations the organization filter alone would pass; two
    members of the same organization are where a missing filter on the user would show."""
    monkeypatch.setattr(settings(), "conversation_encryption_key", KEY)
    owner, colleague = register(), register()
    org = uuid.UUID(owner.org)
    owner_id, colleague_id = _user_id(owner.email), _user_id(colleague.email)
    _join(org, colleague_id)
    owners_conv = _seed_conversation(org, owner_id, [("user", "pregunta del dueño")])
    colleagues_conv = _seed_conversation(org, colleague_id, [("user", "pregunta de la colega")])
    _seed_query(org, owner_id, "historial del dueño")
    _seed_query(org, colleague_id, "historial de la colega")
    colleague_headers = {"Authorization": f"Bearer {colleague.token}"}

    for acct, mine, theirs in [(owner, owners_conv, colleagues_conv), (colleague, colleagues_conv, owners_conv)]:
        res = client.get(f"/api/v1/privacy/me/export?organization_id={owner.org}",
                         headers={"Authorization": f"Bearer {acct.token}"})
        assert res.status_code == 200
        body = res.json()
        ids = {c["id"] for c in body["conversations"]}
        assert str(mine) in ids and str(theirs) not in ids
        assert len(body["query_history"]) == 1  # the owner, an admin, does not get the member's either

    assert "pregunta del dueño" not in client.get(
        f"/api/v1/privacy/me/export?organization_id={owner.org}", headers=colleague_headers).text

    erased = client.delete(f"/api/v1/privacy/me/history?organization_id={owner.org}", headers=colleague_headers)

    assert erased.status_code == 200
    assert erased.json()["conversations_deleted"] == 1 and erased.json()["queries_deleted"] == 1
    assert _count(Conversation, colleagues_conv) == 0 and _queries(org, colleague_id) == 0
    assert _count(Conversation, owners_conv) == 1 and _count(ConversationMessage, owners_conv) == 1
    assert _queries(org, owner_id) == 1
