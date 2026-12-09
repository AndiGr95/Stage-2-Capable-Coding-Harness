"""Edit-test-fix loop, the Stage 1 bug fix and the Stage 2 feature, with scripted model replies.
All checks run for real in the sandbox, including the protected acceptance tests."""

from conftest import load_task, needs_bwrap

from harness.sandbox import run_command
from harness.session import create_session, repo_path
from harness.tools import final_diff

pytestmark = needs_bwrap

FINISH = {"tool": "finish", "args": {"summary": "done"}}

RESTOCK_FIX = {"tool": "replace_in_file", "args": {
    "path": "inventory/domain.py",
    "old": "    def restock(self, quantity):\n        self.stock += quantity",
    "new": "    def restock(self, quantity):\n        if quantity <= 0:\n"
           "            raise ValueError(\"quantity must be positive\")\n        self.stock += quantity"}}

# A reference solution for the feature, as the model would write it.
FEATURE_EDITS = [
    {"tool": "replace_in_file", "args": {
        "path": "inventory/domain.py",
        "old": "    sku: str\n    quantity: int\n",
        "new": "    sku: str\n    quantity: int\n    expires_at: float | None = None\n"}},
    {"tool": "replace_in_file", "args": {
        "path": "inventory/repository.py",
        "old": "    def add_reservation(self, sku, quantity) -> Reservation:\n"
               "        reservation = Reservation(id=self._next_id, sku=sku, quantity=quantity)",
        "new": "    def add_reservation(self, sku, quantity, expires_at=None) -> Reservation:\n"
               "        reservation = Reservation(id=self._next_id, sku=sku, quantity=quantity,\n"
               "                                  expires_at=expires_at)"}},
    {"tool": "replace_in_file", "args": {
        "path": "inventory/service.py",
        "old": "    def reserve(self, sku, quantity):\n"
               "        product = self.repository.get_product(sku)\n"
               "        product.take(quantity)\n"
               "        return self.repository.add_reservation(sku, quantity)\n",
        "new": "    def reserve(self, sku, quantity, expires_at=None):\n"
               "        if expires_at is not None and (not isinstance(expires_at, (int, float)) or expires_at <= 0):\n"
               "            raise ValueError(\"expires_at must be a positive number\")\n"
               "        product = self.repository.get_product(sku)\n"
               "        product.take(quantity)\n"
               "        return self.repository.add_reservation(sku, quantity, expires_at)\n\n"
               "    def release_expired(self, now):\n"
               "        expired = [r for r in self.repository.list_reservations()\n"
               "                   if r.expires_at is not None and r.expires_at <= now]\n"
               "        for reservation in expired:\n"
               "            self.cancel(reservation.id)\n"
               "        return len(expired)\n"}},
]


def acceptance(session):
    return run_command(session["task"]["checks"]["acceptance"], repo_path(session), timeout=30, max_output=3000,
                       acceptance_dir=session["task"]["acceptance_dir"])


def test_failed_checks_guide_the_fix(config, run_scripted):
    session = create_session(load_task("fix_restock.json"), config)
    # 1st finish: nothing fixed yet -> checks fail -> 2nd try with the fix -> done.
    session, model = run_scripted(session, [FINISH, RESTOCK_FIX, FINISH])

    assert session["status"] == "done"
    assert session["counters"]["fix_retries"] == 1
    assert "NOT DONE: these checks failed" in session["steps"][0]["result"]
    assert "NOT DONE: these checks failed" in model.received[1][1]["content"]  # the model saw the failure
    assert {r["status"] for r in session["check_results"].values()} == {"passed"}


def test_loop_stops_after_max_fix_retries(config, run_scripted):
    session = create_session(load_task("fix_restock.json"), config)
    finishes = [{"tool": "finish", "args": {"summary": f"attempt {i}"}} for i in range(10)]
    session, model = run_scripted(session, finishes)

    assert session["status"] == "failed"
    assert len(model.received) == config["limits"]["max_fix_retries"] + 1
    assert session["check_results"]["acceptance"]["status"] == "failed"
    assert session["check_results"]["tests"]["status"] == "passed"  # regression tests still fine


def test_bug_fix_acceptance_fails_before_and_passes_after(config, run_scripted):
    session = create_session(load_task("fix_restock.json"), config)
    assert acceptance(session)["status"] == "failed"
    run_scripted(session, [RESTOCK_FIX, FINISH])
    assert session["status"] == "done"
    assert acceptance(session)["status"] == "passed"


def test_feature_check_fails_on_starting_code_for_the_expected_reason(session):
    result = acceptance(session)
    assert result["status"] == "failed"
    assert "expires_at" in result["output"]  # missing feature, not a broken setup


def test_feature_across_modules(session, run_scripted):
    session, _ = run_scripted(session, FEATURE_EDITS + [FINISH])

    assert session["status"] == "done"
    assert session["check_results"]["acceptance"]["status"] == "passed"   # feature check
    assert session["check_results"]["tests"]["status"] == "passed"        # existing callers / regression
    assert session["check_results"]["lint"]["status"] == "passed"
    changed, diff = final_diff(repo_path(session), session["start_commit"])
    for module in ["inventory/domain.py", "inventory/repository.py", "inventory/service.py"]:
        assert module in changed
    assert "def release_expired" in diff
