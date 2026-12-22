# MySQL Fix Log

Index of fixes applied during MySQL (8.4.4 LTS) verification.

| Fix ID | Title | Scope | Changed Files | Triggered By |
|---|---|---|---|---|
| **FIX-001** | Prohibit Function Calls / CONCAT inside MySQL SIGNAL SET MESSAGE_TEXT | **SHARED** | `src/unsql/runtime/planner.py` | MY-3 |

---

### FIX-001: Prohibit Function Calls / CONCAT inside MySQL SIGNAL SET MESSAGE_TEXT [SHARED]
- Triggered by: MY-3 Run 2
- Symptom: Model generated `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = CONCAT('Insufficient stock for product ', ...);`, causing `(1064, "You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for the right syntax to use near '('Insufficient stock for product '")`.
- Root cause: Unlike PostgreSQL `RAISE EXCEPTION` or Oracle `RAISE_APPLICATION_ERROR`, MySQL `SIGNAL ... SET MESSAGE_TEXT` grammar strictly accepts string literals or declared local variables, not expressions or function calls.
- Change: `src/unsql/runtime/planner.py` — updated Section 5, Section 11, and `SingleStepPlanner.propose_plan` for `engine_name == "mysql"` to mandate plain string literals in `SIGNAL ... SET MESSAGE_TEXT` and explicitly forbid `CONCAT(...)`.
- Scope: SHARED (prompt guidance in `planner.py`).
- Regression test: Verified via MySQL test and stress suite rerun.
- Could affect: MySQL and MariaDB trigger definitions with SIGNAL.
- Gate rerun after fix: `uv run python scripts/run_mysql_phase_a.py --case MY-3 --runs 3`.
- Commit: Pending.

