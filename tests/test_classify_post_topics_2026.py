"""Offline coverage for the Posts 2026 Decisions classifier."""

import json

import pytest

from utils.classify_post_topics_2026 import (
    Article, assignments, browse_articles, catalog_questions, classify,
    decision_request, integrate, sample_articles, validate_probabilities,
)


def test_full_resume_logs_results_and_integrates_with_refusals(tmp_path, capsys):
    posts = tmp_path / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)
    for title in ("Assigned", "Other", "Refused"):
        (posts / f"{title}.html").touch()

    questions, labels = catalog_questions()
    articles = browse_articles(tmp_path)
    paths = sorted(articles)
    state = {"version": 1, "items": {}}
    state_path = tmp_path / "state" / "post_topics_2026.json"

    def make_decision(body):
        title = body["input"][0]["content"][0]["data"]["title"]
        if title == "Refused":
            return {"answers": [{"type": "refusal", "name": "matematicas"}]}
        return {"answers": [
            {"type": "predicate", "name": question["name"],
             "probability": 0.9 if title == "Assigned" and question["name"] == "matematicas" else 0.0}
            for question in questions
        ]}

    classify(articles, paths, questions, state, state_path, make_decision,
             skip_refusals=True, labels=labels)
    transcript = capsys.readouterr().out
    assert "Assigned — Matemáticas" in transcript
    assert "Other — Otros" in transcript
    assert "Refused — API refused" in transcript

    saved = json.loads(state_path.read_text())
    classify(articles, paths, questions, saved, state_path,
             lambda _: pytest.fail("Resuming should reuse all prior decisions"),
             skip_refusals=True, labels=labels)
    integrate(tmp_path, articles, questions, saved)
    assert "2 classified, 1 refused" in capsys.readouterr().out


def test_mind_topic_takes_precedence_over_science_in_assignments():
    probabilities = {"ciencia_y_espacio": 0.95, "mente_y_cerebro": 0.65, "matematicas": 0.8}
    assert assignments(probabilities, 0.5) == ["matematicas", "mente_y_cerebro"]
    assert assignments(probabilities, 0.7) == ["ciencia_y_espacio", "matematicas"]


def test_catalog_and_payload():
    questions, labels = catalog_questions()
    article = Article("Posts/private.html", "2026-01", "Title", "")
    request = decision_request(article, questions)
    assert request["model"] == "gpt-6-luna"
    assert len(labels) == len(questions) == 26
    assert questions[-1]["name"] == "matematicas"
    assert "conjeturas, demostraciones y descubrimientos matemáticos" in request["questions"][-1]["instructions"]
    assert all(item["type"] == "predicate" for item in questions)
    assert request["input"][0]["content"][0]["data"] == {"title": "Title"}
    assert "private.html" not in json.dumps(request)


def test_browse_and_stratified_sample(tmp_path):
    root = tmp_path / "Posts" / "Posts 2026"
    root.mkdir(parents=True)
    for i, month in enumerate([1, 1, 1, 2, 2, 3]):
        (root / f"{i}.html").touch()
        (root / f"{i}.md").write_text(
            f"---\ndocflow_ingested_at: 2026-{month:02}-15T12:00:00Z\n"
            f"docflow_summary: Summary {i}\n---\n# Title {i}\n"
        )
    (root / "only-markdown.md").touch()
    (root / ".hidden.html").touch()
    state = tmp_path / "state"
    state.mkdir()
    (state / "reading.json").write_text(json.dumps({"items": {"Posts/Posts 2026/0.html": {}}}))
    articles = browse_articles(tmp_path)
    assert len(articles) == 5
    paths = sample_articles(articles, 3, 42)
    assert [articles[path].month for path in paths] == ["2026-01", "2026-02", "2026-03"]
    assert paths == sample_articles(dict(reversed(list(articles.items()))), 3, 42)
    assert articles["Posts/Posts 2026/1.html"].shared_input() == {
        "title": "Title 1", "summary": "Summary 1",
    }


@pytest.mark.parametrize("bad_answers", [
    [],
    [{"name": "other", "type": "predicate", "probability": 0.8}],
    [{"name": "a", "type": "refusal"}],
    [{"name": "a", "type": "predicate", "probability": True}],
    [{"name": "a", "type": "predicate", "probability": float("nan")}],
    [{"name": "a", "type": "predicate", "probability": 1.1}],
    [{"name": "a", "type": "predicate", "probability": 0.8}] * 2,
])
def test_invalid_decisions(bad_answers):
    with pytest.raises(ValueError):
        validate_probabilities({"answers": bad_answers}, {"a"})


def test_thresholds_and_limit():
    values = {"d": 0.6, "c": 0.5, "b": 0.7, "a": 0.7}
    assert assignments(values, 0.5) == ["a", "b", "d"]
    assert assignments(values, 0.7) == ["a", "b"]
    assert assignments(values, 0.8) == []


def test_resume_skips_saved_empty_assignments_and_revisits_changed_inputs(tmp_path):
    state_path = tmp_path / "state.json"
    paths = ["Posts/a.html", "Posts/b.html"]
    articles = {path: Article(path, "2026-01", path, "Summary") for path in paths}
    questions = [{"type": "predicate", "name": "topic", "instructions": "Topic"}]
    state = {"version": 1, "items": {}}
    calls = []

    def make_decision(payload):
        calls.append(payload)
        if len(calls) == 2:
            return {"answers": []}
        return {"answers": [{"name": "topic", "type": "predicate", "probability": 0.2}],
                "usage": {"input_tokens": 123}}

    with pytest.raises(ValueError):
        classify(articles, paths, questions, state, state_path, make_decision)
    state = json.loads(state_path.read_text())
    assert list(state["items"]) == paths[:1]
    assert state["items"][paths[0]]["topics"] == {"0.5": [], "0.7": []}
    classify(articles, paths, questions, state, state_path, make_decision)
    assert len(calls) == 3
    articles[paths[0]] = Article(paths[0], "2026-01", paths[0], "Updated summary")
    classify(articles, paths, questions, state, state_path, make_decision)
    assert len(calls) == 4
    questions[0]["instructions"] = "New definition"
    classify(articles, paths, questions, state, state_path, make_decision)
    assert len(calls) == 6
