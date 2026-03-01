from unittest.mock import MagicMock

import pytest

from app.services.classifier import VERDICT_LABEL, classify_text, preserve_layout


class TestPreserveLayout:
    def test_normalizes_crlf(self):
        assert preserve_layout("line1\r\nline2") == "line1\nline2"

    def test_normalizes_bare_cr(self):
        assert preserve_layout("line1\rline2") == "line1\nline2"

    def test_leaves_lf_unchanged(self):
        assert preserve_layout("line1\nline2") == "line1\nline2"

    def test_empty_string(self):
        assert preserve_layout("") == ""


class TestClassifyText:
    def _mock_claude(self, mocker, response_text: str):
        content = MagicMock()
        content.text = response_text
        message = MagicMock()
        message.content = [content]
        client = MagicMock()
        client.messages.create.return_value = message
        mocker.patch("app.services.classifier._get_client", return_value=client)
        return client

    def test_identifies_verdict(self, mocker):
        self._mock_claude(mocker, '{"is_verdict": true, "confidence_reason": "Has court name and ruling"}')

        result = classify_text("ΑΠΟΦΑΣΗ ΤΟΥ ΔΙΚΑΣΤΗΡΙΟΥ")

        assert result["is_verdict"] is True
        assert result["label"] == VERDICT_LABEL
        assert result["confidence_reason"] == "Has court name and ruling"

    def test_identifies_non_verdict(self, mocker):
        self._mock_claude(mocker, '{"is_verdict": false, "confidence_reason": "No legal structure"}')

        result = classify_text("This is a regular document.")

        assert result["is_verdict"] is False
        assert result["label"] is None
        assert result["confidence_reason"] == "No legal structure"

    def test_strips_json_markdown_fences(self, mocker):
        self._mock_claude(mocker, '```json\n{"is_verdict": true, "confidence_reason": "Valid"}\n```')

        result = classify_text("Some text")

        assert result["is_verdict"] is True

    def test_strips_plain_markdown_fences(self, mocker):
        self._mock_claude(mocker, '```\n{"is_verdict": false, "confidence_reason": "Not valid"}\n```')

        result = classify_text("Some text")

        assert result["is_verdict"] is False

    def test_raises_on_empty_content(self, mocker):
        message = MagicMock()
        message.content = []
        client = MagicMock()
        client.messages.create.return_value = message
        mocker.patch("app.services.classifier._get_client", return_value=client)

        with pytest.raises(ValueError, match="empty response"):
            classify_text("Some text")

    def test_raises_on_invalid_json(self, mocker):
        self._mock_claude(mocker, "not valid json at all")

        with pytest.raises(ValueError, match="invalid JSON"):
            classify_text("Some text")

    def test_truncates_input_to_max_chars(self, mocker):
        client = self._mock_claude(mocker, '{"is_verdict": false, "confidence_reason": "ok"}')
        long_text = "x" * 10_000

        classify_text(long_text)

        sent = client.messages.create.call_args.kwargs["messages"][0]["content"]
        # The sent content should contain at most _MAX_CLASSIFY_CHARS (6000) chars of input
        assert len(sent) <= 6_500  # some overhead for the prompt prefix

    def test_missing_fields_default_gracefully(self, mocker):
        # Claude returns JSON missing optional keys
        self._mock_claude(mocker, '{}')

        result = classify_text("Some text")

        assert result["is_verdict"] is False
        assert result["label"] is None
        assert result["confidence_reason"] == ""
