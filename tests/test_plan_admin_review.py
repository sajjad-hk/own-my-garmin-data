from datetime import date

from planning import PlanRow, PlanView, fingerprint
import plan_admin

TODAY = date(2026, 10, 15)


def _view(id, day, *, source="generated", slug="s", workout_id=None, workout_name=None, skip=False,
          approved=None, protocol=None, library_name=None):
    row = PlanRow(id=id, scheduled_date=day, source=source, protocol_slug=slug if source == "generated" else None,
                  workout_id=workout_id, workout_name=workout_name, skip=skip, status="planned",
                  schedule_id=None, resolved_workout_id=None, enacted_date=None)
    fp = {"fresh": fingerprint(row, "h"), "stale": "old"}.get(approved)
    return PlanView(row, "h", fp, protocol, library_name)


STRENGTH = {"kind": "strength", "name": "Strength: pull/push basic", "description": None, "params": {"exercises": [
    {"category": "PULL_UP", "exercise": "PULL_UP", "sets": 4, "reps": 5},
    {"category": "BENCH_PRESS", "exercise": "DUMBBELL_BENCH_PRESS", "sets": 3, "reps": 8, "weight_kg": 10},
    {"category": "PLANK", "exercise": "PLANK", "sets": 2, "time_s": 45}]}}
HANG = {"kind": "other", "name": "Finger max hangs 10s", "description": None,
        "params": {"work_s": 10, "rest_s": 180, "reps": 5}}


def test_pending_rows_are_upcoming_unapproved_or_stale_and_not_skipped():
    views = [
        _view(1, date(2026, 10, 14)),                       # past
        _view(2, TODAY, approved="fresh"),                  # already approved
        _view(3, TODAY, approved="stale"),                  # stale -> shown
        _view(4, date(2026, 10, 16)),                       # unapproved -> shown
        _view(5, date(2026, 10, 17), skip=True),            # cancelled
    ]
    assert [v.row.id for v in plan_admin.pending_rows(views, TODAY)] == [3, 4]


def test_labels_are_short_and_readable():
    strength = plan_admin.label(_view(6, date(2026, 10, 18), protocol=STRENGTH))
    assert strength.startswith("  6  Sun 18 Oct  Strength: pull/push basic — 3 exercises")
    assert "PULL_UP 4×5" in strength and "DUMBBELL_BENCH_PRESS 3×8 @10kg" in strength and "{" not in strength
    hang = plan_admin.label(_view(5, date(2026, 10, 16), protocol=HANG, approved="stale"))
    assert "STALE" in hang and "10s on / 180s off ×5" in hang
    lib = plan_admin.label(_view(4, TODAY, source="library", workout_id=1231158443, library_name="Bear Essentials"))
    assert "Bear Essentials (library)" in lib


class _Runner:
    def __init__(self, codes):
        self.codes, self.calls = list(codes), []

    def __call__(self, cmd, **kwargs):
        self.calls.append(cmd)
        return type("R", (), {"returncode": self.codes.pop(0)})()


def test_publish_runs_seed_then_enact(monkeypatch):
    monkeypatch.setenv("SCHEDULER_DATABASE_URL", "postgresql://scheduler@x/db")
    run = _Runner([0, 0])
    assert plan_admin.publish(run=run) == 0
    assert [c[-1].rsplit("/", 1)[-1] for c in run.calls] == ["seed_workouts.py", "sync_schedule.py"]
    assert all(c[:2] == ["uv", "run"] and "--confirm" not in c for c in run.calls), "each script must show its dry run and ask"


def test_publish_stops_if_seed_fails(monkeypatch):
    monkeypatch.setenv("SCHEDULER_DATABASE_URL", "postgresql://scheduler@x/db")
    run = _Runner([1])
    assert plan_admin.publish(run=run) == 1
    assert len(run.calls) == 1, "don't schedule after a failed upload"


def test_publish_needs_the_scheduler_login(monkeypatch):
    monkeypatch.delenv("SCHEDULER_DATABASE_URL", raising=False)
    run = _Runner([])
    assert plan_admin.publish(run=run) == 1 and run.calls == []


def test_pair_block_summary_names_both_sides():
    pair = {"sets": 3, "pair": [
        {"category": "ROW", "exercise": "DUMBBELL_ROW", "reps": 10, "weight_kg": 12, "rest_s": 30, "note": "L"},
        {"category": "ROW", "exercise": "DUMBBELL_ROW", "reps": 10, "weight_kg": 12, "rest_s": 90, "note": "R"}]}
    assert plan_admin._exercise_summary(pair) == "DUMBBELL_ROW L/R 3×10 @12kg"
    superset = {"sets": 4, "pair": [{"category": "PULL_UP", "exercise": "PULL_UP", "reps": 5},
                                    {"category": "PUSH_UP", "exercise": "PUSH_UP", "time_s": 30}]}
    assert plan_admin._exercise_summary(superset) == "PULL_UP 4×5 + PUSH_UP 4×30s"


def test_malformed_pair_falls_back_to_the_name():
    bad = {"kind": "strength", "name": "Odd", "description": None,
           "params": {"exercises": [{"sets": 3, "pair": [{"exercise": "DUMBBELL_ROW", "reps": 10}]}]}}
    assert "Odd" in plan_admin.label(_view(7, TODAY, protocol=bad))


def _enacted(view, *, status="scheduled", enacted=True):
    from dataclasses import replace
    row = replace(view.row, status=status, enacted_date=view.row.scheduled_date if enacted else None,
                  schedule_id=1 if enacted else None, resolved_workout_id=2 if enacted else None)
    return type(view)(row, view.proto_hash, fingerprint(row, "h") if view.approved_fingerprint else None,
                      view.protocol, view.library_name)


def test_calendar_report_says_plainly_what_is_and_is_not_going_to_garmin():
    views = [
        _view(1, date(2026, 10, 14), approved="fresh"),                 # past: left out
        _enacted(_view(2, TODAY, approved="fresh", protocol=HANG)),
        _view(3, date(2026, 10, 16), approved="fresh"),
        _view(4, date(2026, 10, 17)),
        _view(5, date(2026, 10, 18), approved="stale"),
        _view(6, date(2026, 10, 19), approved="fresh", skip=True),
    ]
    lines = plan_admin.calendar_report(views, TODAY)
    assert len(lines) == 5 and not any(l.lstrip().startswith("1 ") for l in lines)
    by_id = {int(l.split()[0]): l for l in lines}
    assert "on your Garmin calendar" in by_id[2] and "Finger max hangs" in by_id[2]
    assert "approved, not published yet" in by_id[3]
    assert "NOT approved" in by_id[4]
    assert "changed since approval" in by_id[5]
    assert "skipped" in by_id[6]


def test_needs_publish_only_when_something_is_waiting_for_garmin():
    on_cal = _enacted(_view(2, TODAY, approved="fresh"))
    assert not plan_admin.needs_publish([on_cal, _view(4, TODAY), _view(5, TODAY, approved="stale")], TODAY)
    assert plan_admin.needs_publish([on_cal, _view(3, TODAY, approved="fresh")], TODAY)
    cancelled = _enacted(_view(6, TODAY, approved="fresh", skip=True))
    assert plan_admin.needs_publish([cancelled], TODAY), "a skipped row still on the calendar must be removed"
    assert not plan_admin.needs_publish([_view(7, TODAY, approved="fresh", skip=True)], TODAY)


class _Conn:
    def __init__(self):
        self.sql = []

    def execute(self, sql, args=None):
        self.sql.append(sql)
        return type("C", (), {"rowcount": 1})()

    def commit(self):
        pass


def test_review_warns_loudly_when_nothing_is_approved(monkeypatch, capsys):
    rows = [_view(30, TODAY, protocol=STRENGTH), _view(31, date(2026, 10, 18), protocol=HANG)]
    monkeypatch.setattr(plan_admin.planning, "load_plan", lambda conn, since: rows)
    plan_admin.review(_Conn(), lambda c: [], lambda c: [], lambda s: True, today=TODAY)
    out = capsys.readouterr().out
    assert "Nothing approved" in out and "NOT go to your Garmin calendar" in out
    assert " 30 " in out and " 31 " in out


def test_review_names_rows_left_unapproved(monkeypatch, capsys):
    rows = [_view(30, TODAY, protocol=STRENGTH), _view(31, date(2026, 10, 18), protocol=HANG)]
    monkeypatch.setattr(plan_admin.planning, "load_plan", lambda conn, since: rows)
    monkeypatch.setattr(plan_admin, "approve_views", lambda conn, views, note: [f"approved plan {v.row.id}" for v in views])
    plan_admin.review(_Conn(), lambda c: [30], lambda c: [], lambda s: True, today=TODAY)
    out = capsys.readouterr().out
    assert "approved plan 30" in out
    assert "Not approved" in out and " 31 " in out.split("Not approved", 1)[1]
