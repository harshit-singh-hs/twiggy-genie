"""Voice messages, with a scripted Gemini. A number in the script is an HTTP error."""

import json

import httpx2
import pytest

from app.db import SessionLocal
from app.genie import voice


def heard(words: str) -> str:
    return json.dumps({"someone_speaks": bool(words), "words": words})


@pytest.fixture
def listen(make_user, monkeypatch):
    """listen(*answers) sends a recording and returns the API's response. 'listen.asked' is what Gemini got."""
    user = make_user()

    def send(*answers, sound=b"sound", mime_type="audio/webm;codecs=opus"):
        script, send.asked = iter(answers), []

        async def fake_post(self, url, json):
            send.asked.append((url, json))
            send.connections = SessionLocal.kw["bind"].pool.checkedout()
            answer, request = next(script), httpx2.Request("POST", url)
            if isinstance(answer, int):
                return httpx2.Response(answer, request=request)
            data = {"candidates": [{"content": {"parts": [{"text": answer}]}}]}
            return httpx2.Response(200, json=data, request=request)

        monkeypatch.setattr(httpx2.AsyncClient, "post", fake_post)
        files = {"audio": ("voice", sound, mime_type)}
        return user.client.post("/api/genie/listen", files=files, headers=user.headers)

    return send


def test_words_come_back_as_text(listen):
    response = listen(heard(" Haan, kar do. "))
    assert response.status_code == 200 and response.json() == {"text": "Haan, kar do."}
    recording = listen.asked[0][1]["contents"][0]["parts"][0]["inlineData"]
    assert recording == {"mimeType": "audio/webm", "data": "c291bmQ="}


def test_no_database_connection_is_held_while_listening(listen):
    listen(heard("hello"))
    assert listen.connections == 0


@pytest.mark.parametrize("first_answer", [429, 400, "not json"])
def test_second_model_takes_over(listen, first_answer):
    assert listen(first_answer, heard("a dosa")).json() == {"text": "a dosa"}
    assert [url for url, _ in listen.asked] == [voice.URL.format(model) for model in voice.MODELS]


@pytest.mark.parametrize("answers, options, status, code", [
    ([heard("")], {}, 422, "NOTHING_HEARD"),
    ([503, 503], {}, 503, "VOICE_BUSY"),
    ([], {"mime_type": "image/png"}, 415, "NOT_AUDIO"),
    ([], {"sound": b"x" * 2_000_001}, 413, "RECORDING_TOO_LONG"),
])  # fmt: skip
def test_problems_are_explained(listen, answers, options, status, code):
    response = listen(*answers, **options)
    assert response.status_code == status and response.json()["error"]["code"] == code


def test_login_is_needed(client):
    assert client.post("/api/genie/listen", files={"audio": ("voice", b"x", "audio/webm")}).status_code == 401
