"""Une réponse « en_cours » : attendue, trop ancienne, ou perdue par un redémarrage de l'API."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.models.conversation import Message
from app.services import conversations


@pytest.mark.parametrize(("started", "asked", "status"), [
    (60, 1, "en_cours"),            # l'API tourne depuis 60 minutes, la question a 1 minute
    (60, 11, "panne"),              # plus de 10 minutes sans réponse
    (1, 2, "panne"),                # l'API a redémarré après la question
])
def test_unfinished_answer(monkeypatch, started, asked, status):
    now = datetime.now(UTC)
    monkeypatch.setattr(conversations, "SERVER_START", now - timedelta(minutes=started))
    message = Message(id=uuid4(), role="assistant", position=2, content="", status="en_cours", created_at=now - timedelta(minutes=asked))
    shown = conversations.as_json(message)
    assert shown["status"] == status
    assert shown["content"] == ("" if status == "en_cours" else conversations.LOST_ANSWER)
