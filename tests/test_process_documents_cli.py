#!/usr/bin/env python3
"""Tests for process_documents CLI selection."""
import sys
from types import SimpleNamespace
import pytest
import process_documents
from pipeline_manager import TARGET_HANDLERS


def run_main(monkeypatch, tmp_path, args):
    calls = []

    class DummyProcessor:
        def __init__(self, base_dir, year):
            pass

        def process_all(self):
            calls.append("all")
            return True

        def process_podcasts(self):
            calls.append("podcasts")
            return []

        def process_tweets_pipeline(self, *, log_empty_conversion=True):
            calls.append("tweets")
            return []

        def process_web_urls(self):
            calls.append("urls")
            return []

        def process_pdfs(self):
            calls.append("pdfs")
            return []

        def process_images(self):
            calls.append("images")
            return []

        def process_markdown(self):
            calls.append("md")
            return []

        def register_all_files(self):
            calls.append("register")

        def process_targets(self, targets, *, log_empty_tweets=True, retry_only=False):
            if retry_only:
                calls.append("retry-only")
            for target in targets:
                handler_name = TARGET_HANDLERS[target]
                handler = getattr(self, handler_name)
                if target == "tweets":
                    handler(log_empty_conversion=log_empty_tweets)
                else:
                    handler()
            self.register_all_files()
            return True

    monkeypatch.setattr(process_documents, "DocumentProcessor", DummyProcessor)
    monkeypatch.setattr(process_documents.cfg, "BASE_DIR", tmp_path)
    monkeypatch.setenv("DOCPIPE_YEAR", "2025")

    monkeypatch.setattr(sys, "argv", ["process_documents.py", *args])
    process_documents.main()
    return calls


def test_no_args_shows_help_and_exits(monkeypatch, tmp_path, capsys):
    # Without arguments, it should show help and exit with code 2.
    monkeypatch.setattr(process_documents.cfg, "BASE_DIR", tmp_path)
    monkeypatch.setenv("DOCPIPE_YEAR", "2025")
    monkeypatch.setattr(sys, "argv", ["process_documents.py"]) 
    with pytest.raises(SystemExit) as e:
        process_documents.main()
    assert e.value.code == 2
    captured = capsys.readouterr()
    assert "usage:" in captured.err.lower()


def test_selective_processing(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, ["urls", "tweets", "pdfs", "md"])
    assert calls == ["urls", "tweets", "pdfs", "md", "register"]


def test_retry_only_dispatches_to_the_tweet_pipeline(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, ["tweets", "--retry-only"])
    assert calls == ["retry-only", "tweets", "register"]


def test_retry_only_rejects_other_targets(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["process_documents.py", "tweets", "urls", "--retry-only"])
    with pytest.raises(SystemExit) as exc:
        process_documents.parse_args()
    assert exc.value.code == 2
    assert "--retry-only requires the tweets target on its own" in capsys.readouterr().err


def test_all_processing(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, ["all"])
    assert calls == ["all"]


def test_process_images(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, ["images"])
    assert calls == ["images", "register"]


def test_default_year_without_env(monkeypatch):
    monkeypatch.delenv("DOCPIPE_YEAR", raising=False)
    monkeypatch.setattr(process_documents.cfg, "_system_year", lambda: 2026)
    args = SimpleNamespace(year=None)

    assert process_documents.get_year_from_args_and_env(args) == 2026
