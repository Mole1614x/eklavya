from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from backend.app import hosted_judge, judge_client
from backend.app.database import Base
from backend.app.models import (
    Problem, ProblemEvaluator, RankLevel, Submission, TestCase as Case, User,
    XPTransaction, UserProgress,
)


@pytest.fixture
def judge_db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(engine)
    monkeypatch.setattr(hosted_judge, "Session", session)
    monkeypatch.setattr(hosted_judge, "invalidate_public", lambda *args: None)
    monkeypatch.setattr(hosted_judge, "settings", lambda: SimpleNamespace(judge_mode="answers_only"))
    monkeypatch.setattr(judge_client, "settings", lambda: SimpleNamespace(judge_mode="answers_only"))
    monkeypatch.setattr(judge_client.client, "send_task", lambda *args, **kwargs: pytest.fail("Unexpected broker call"))
    with session() as db:
        db.add(User(id=1, email="test@example.com", username="qa", password_hash="unused"))
        db.add(RankLevel(slug="shishya", name="Shishya", min_xp=0, stars=0, position=0))
        for slug, kind, fmt in (
            ("choice", "multiple_choice", "MULTIPLE_CHOICE"),
            ("number", "numerical", "NUMERICAL"),
            ("python", None, "CODE"),
        ):
            db.add(Problem(slug=slug, title=slug, category="Programming", difficulty="Beginner",
                           format=fmt, topic="Test", tags=[], description="Test", constraints=[],
                           examples=[], choices=[]))
            if kind:
                db.add(ProblemEvaluator(problem_slug=slug, kind=kind, config={}))
        db.add(Case(problem_slug="choice", expected_output='"B"', is_hidden=True))
        db.add(Case(problem_slug="number", expected_output="2.5", tolerance=0.01, is_hidden=False))
        db.commit()
    yield session
    engine.dispose()


def add_submission(session, id, problem, answer, mode="SUBMIT", language="answer", **kwargs):
    with session() as db:
        db.add(Submission(id=id, user_id=1, problem_slug=problem, source_code=answer,
                          mode=mode, language=language, **kwargs))
        db.commit()


def test_correct_answer_awards_once_and_duplicate_is_noop(judge_db):
    add_submission(judge_db, "correct", "choice", " B ")
    judge_client.enqueue_submission("correct")
    judge_client.enqueue_submission("correct")
    with judge_db() as db:
        item = db.get(Submission, "correct")
        assert (item.status, item.verdict, item.passed_tests, item.total_tests) == ("FINISHED", "ACCEPTED", 1, 1)
        assert item.attempt_count == 1
        assert db.get(UserProgress, 1).solved_count == 1
        assert db.scalar(select(func.count(XPTransaction.id))) == 1


def test_wrong_answer_and_hidden_answer_not_disclosed(judge_db):
    add_submission(judge_db, "wrong", "choice", "A")
    judge_client.enqueue_submission("wrong")
    with judge_db() as db:
        item = db.get(Submission, "wrong")
        assert item.verdict == "WRONG_ANSWER"
        assert '"B"' not in item.output
        assert db.get(UserProgress, 1) is None


def test_numerical_tolerance_run_does_not_award(judge_db):
    add_submission(judge_db, "run", "number", "2.505", mode="RUN")
    judge_client.enqueue_submission("run")
    with judge_db() as db:
        assert db.get(Submission, "run").verdict == "ACCEPTED"
        assert db.get(UserProgress, 1) is None


@pytest.mark.parametrize("answer", ["NaN", "inf", "2 + 0.5", "__import__('os')"])
def test_number_is_literal_not_code(judge_db, answer):
    add_submission(judge_db, "literal", "number", answer)
    judge_client.enqueue_submission("literal")
    with judge_db() as db:
        assert db.get(Submission, "literal").verdict == "WRONG_ANSWER"


def test_backlog_recovery_grades_answers_and_rejects_code_truthfully(judge_db):
    add_submission(judge_db, "queued-answer", "choice", "B")
    add_submission(judge_db, "queued-code", "python", "print(42)", language="python")
    add_submission(judge_db, "cancel", "choice", "B", cancel_requested_at=datetime.now(timezone.utc))
    hosted_judge.recover_queued()
    with judge_db() as db:
        assert db.get(Submission, "queued-answer").verdict == "ACCEPTED"
        item = db.get(Submission, "queued-code")
        assert item.status == "SYSTEM_ERROR"
        assert item.source_code == "print(42)"
        assert "Isolated code execution is not configured" in item.output
        assert db.get(Submission, "cancel").status == "CANCELLED"


def test_worker_mode_still_uses_celery(monkeypatch):
    monkeypatch.setattr(judge_client, "settings", lambda: SimpleNamespace(judge_mode="worker"))
    calls = []
    monkeypatch.setattr(judge_client.client, "send_task", lambda *args, **kwargs: calls.append((args, kwargs)))
    judge_client.enqueue_submission("existing")
    judge_client.enqueue_dataset_practice("dataset")
    assert calls == [(("judge.evaluate",), {"args": ["existing"]}),
                     (("judge.dataset_practice",), {"args": ["dataset"]})]


@pytest.fixture
def python_demo_db(judge_db, monkeypatch):
    monkeypatch.setattr(hosted_judge, "settings", lambda: SimpleNamespace(judge_mode="hosted_demo"))
    monkeypatch.setattr(judge_client, "settings", lambda: SimpleNamespace(judge_mode="hosted_demo"))
    with judge_db() as db:
        db.add(Case(problem_slug="python", input_data="2\n", expected_output="4\n", is_hidden=False))
        db.add(Case(problem_slug="python", input_data="5\n", expected_output="10\n", is_hidden=True))
        db.commit()
    return judge_db


def test_demo_runs_public_sample_without_accessing_hidden_cases_or_awarding_xp(python_demo_db):
    add_submission(python_demo_db, "demo", "python", "print(4)", language="python", mode="RUN")
    judge_client.enqueue_submission("demo")
    with python_demo_db() as db:
        item = db.get(Submission, "demo")
        assert (item.status, item.verdict, item.total_tests, item.passed_tests) == ("FINISHED", "ACCEPTED", 1, 1)
        assert "public sample tests only" in item.output and "Output:\n4\n" in item.output
        assert db.get(UserProgress, 1) is None


def test_demo_wrong_answer_and_full_submit_remain_distinct(python_demo_db):
    add_submission(python_demo_db, "wrong-code", "python", "print(3)", language="python", mode="RUN")
    add_submission(python_demo_db, "submit-code", "python", "print(4)", language="python", mode="SUBMIT")
    judge_client.enqueue_submission("wrong-code")
    judge_client.enqueue_submission("submit-code")
    with python_demo_db() as db:
        assert db.get(Submission, "wrong-code").verdict == "WRONG_ANSWER"
        item = db.get(Submission, "submit-code")
        assert item.status == "SYSTEM_ERROR" and "Use Run" in item.output
        assert db.get(UserProgress, 1) is None
