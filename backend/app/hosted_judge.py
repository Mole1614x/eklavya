"""Limited judge for hosts without an isolated execution worker.

Literal answers are graded here. In hosted_demo mode, a bounded Python subset
can interpret public console samples without executing arbitrary Python.
"""
import json
import logging
import math
from datetime import datetime, timezone

from sqlalchemy import select

from .cache import invalidate_public
from .config import settings
from .database import Session
from .gamification import award_submission
from .learning import record_daily_completion
from .models import DatasetPracticeRun, Problem, ProblemEvaluator, Submission, TestCase, User
from .python_demo import run_python_demo

logger = logging.getLogger(__name__)
ANSWER_KINDS = {"multiple_choice", "numerical"}
UNAVAILABLE = "Isolated code execution is not configured on this deployment. Your submission has been saved; try again when the judge is online."
DEMO_NOTICE = "Python demo — public sample tests only. No verified solve or XP."


def _finish(submission: Submission, verdict: str, output: str) -> None:
    submission.status = "SYSTEM_ERROR" if verdict == "SYSTEM_ERROR" else "FINISHED"
    submission.verdict = verdict
    submission.output = output
    submission.execution_ms = 0 if verdict in {"ACCEPTED", "WRONG_ANSWER"} else None
    submission.finished_at = datetime.now(timezone.utc)


def _matches_answer(kind: str, source: str, expected_json: str, tolerance: float | None) -> bool:
    expected = json.loads(expected_json)
    if kind == "multiple_choice":
        if not isinstance(expected, str):
            raise ValueError("Invalid multiple-choice fixture")
        return source.strip() == expected
    if kind != "numerical" or isinstance(expected, bool) or not isinstance(expected, (int, float)):
        raise ValueError("Invalid numerical fixture")
    if not math.isfinite(expected):
        raise ValueError("Non-finite numerical fixture")
    try:
        actual = float(source.strip())
    except ValueError:
        return False
    if not math.isfinite(actual):
        return False
    return actual == expected if tolerance is None else abs(actual - expected) <= tolerance


def _console_match(actual: str, expected: str, tolerance: float | None) -> bool:
    if tolerance is not None:
        try:
            return abs(float(actual.strip()) - float(expected.strip())) <= tolerance
        except ValueError:
            return False
    return actual.replace("\r\n", "\n").removesuffix("\n") == expected.replace("\r\n", "\n").removesuffix("\n")


def _grade_demo(db, item: Submission) -> bool:
    if settings().judge_mode != "hosted_demo" or item.language != "python":
        return False
    problem = db.execute(select(Problem.format, Problem.difficulty).where(Problem.slug == item.problem_slug)).one_or_none()
    if problem is None or tuple(problem) != ("CODE", "Beginner"):
        return False
    if item.mode != "RUN":
        _finish(item, "SYSTEM_ERROR", "Full coding submissions require the isolated judge. Use Run to try this beginner Python problem in demo mode.")
        return True
    item.started_at = datetime.now(timezone.utc)
    item.attempt_count += 1
    item.passed_tests = 0
    cases = list(db.scalars(select(TestCase).where(
        TestCase.problem_slug == item.problem_slug, TestCase.is_hidden.is_(False),
    ).order_by(TestCase.position, TestCase.id).limit(6)))
    item.total_tests = len(cases)
    if not cases or len(cases) > 5:
        _finish(item, "UNSUPPORTED_EVALUATOR", "This problem does not have a supported set of public demo cases.")
        return True
    elapsed = 0
    for case in cases:
        result = run_python_demo(item.source_code, case.input_data)
        elapsed += result.execution_ms
        if result.verdict != "COMPLETED":
            _finish(item, result.verdict, f"{DEMO_NOTICE}\n{result.output}")
            break
        if not _console_match(result.output, case.expected_output, case.tolerance):
            _finish(item, "WRONG_ANSWER", f"{DEMO_NOTICE}\nOutput:\n{result.output}")
            break
        item.passed_tests += 1
    else:
        _finish(item, "ACCEPTED", f"{DEMO_NOTICE}\nPublic samples passed.\nOutput:\n{result.output}")
    item.execution_ms = elapsed
    return True


def grade_hosted_submission(submission_id: str) -> None:
    # Serialize awards per learner before locking the submission. All verdicts
    # and progression changes commit together; duplicate deliveries are no-ops.
    accepted = False
    with Session() as db:
        user_id = db.scalar(select(Submission.user_id).where(Submission.id == submission_id))
        if user_id is None:
            return
        db.scalar(select(User.id).where(User.id == user_id).with_for_update())
        item = db.scalar(select(Submission).where(Submission.id == submission_id).with_for_update())
        if item is None or item.status != "QUEUED":
            return
        if item.cancel_requested_at is not None:
            item.status = item.verdict = "CANCELLED"
            item.output = "Submission cancelled before evaluation."
            item.finished_at = datetime.now(timezone.utc)
            db.commit()
            return
        evaluator = db.get(ProblemEvaluator, item.problem_slug)
        if evaluator is None or evaluator.kind not in ANSWER_KINDS or item.language != "answer":
            if evaluator is not None or not _grade_demo(db, item):
                _finish(item, "SYSTEM_ERROR", UNAVAILABLE)
            db.commit()
            return
        item.started_at = datetime.now(timezone.utc)
        item.attempt_count += 1
        item.passed_tests = 0
        cases = list(db.scalars(select(TestCase).where(
            TestCase.problem_slug == item.problem_slug,
            *([] if item.mode == "SUBMIT" else [TestCase.is_hidden.is_(False)]),
        ).order_by(TestCase.position, TestCase.id)))
        item.total_tests = len(cases)
        if not cases:
            _finish(item, "UNSUPPORTED_EVALUATOR", "No selected test cases are available. Submit an answer to be graded.")
        else:
            try:
                for case in cases:
                    tolerance = case.tolerance if case.tolerance is not None else (evaluator.config or {}).get("tolerance")
                    if not _matches_answer(evaluator.kind, item.source_code, case.expected_output, tolerance):
                        _finish(item, "WRONG_ANSWER", "The answer did not match the expected result.")
                        break
                    item.passed_tests += 1
                else:
                    _finish(item, "ACCEPTED", "All selected test cases passed.")
                    accepted = True
            except (ValueError, TypeError, OverflowError):
                _finish(item, "SYSTEM_ERROR", "This question has an invalid evaluator configuration.")
        if accepted and item.mode == "SUBMIT":
            award_submission(db, item)
            record_daily_completion(db, item)
        db.commit()
    if accepted:
        invalidate_public("leaderboard", "contest")


def unavailable_dataset_run(run_id: str) -> None:
    with Session() as db:
        item = db.scalar(select(DatasetPracticeRun).where(DatasetPracticeRun.id == run_id).with_for_update())
        if item is not None and item.status == "QUEUED":
            item.status = "SYSTEM_ERROR"
            item.output = UNAVAILABLE
            item.finished_at = datetime.now(timezone.utc)
            db.commit()


def recover_queued(limit: int = 100) -> None:
    """Bound startup recovery; preserve rows and never execute arbitrary Python."""
    if settings().judge_mode not in {"answers_only", "hosted_demo"}:
        return
    with Session() as db:
        submissions = list(db.scalars(select(Submission.id).where(Submission.status == "QUEUED").order_by(Submission.created_at).limit(limit)))
        runs = list(db.scalars(select(DatasetPracticeRun.id).where(DatasetPracticeRun.status == "QUEUED").order_by(DatasetPracticeRun.created_at).limit(limit)))
    for ids, handler in ((submissions, grade_hosted_submission), (runs, unavailable_dataset_run)):
        for item_id in ids:
            try:
                handler(item_id)
            except Exception:
                logger.warning("Could not recover queued judge item %s", item_id)
    logger.info("Hosted judge recovery examined %d submissions and %d dataset runs", len(submissions), len(runs))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    recover_queued()
