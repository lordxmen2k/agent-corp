"""Tests for the crutch counters in MessageBus.

Crutch counters log how often the kernel has to cover for the model.
High counts mean the prompts are not carrying their share.
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from agentkernel.bus import MessageBus


class TestCrutchCounters(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="ac-test-crutch-"))
        self.bus = MessageBus(self.tmpdir / "messages.jsonl")

    def test_crutches_start_at_zero(self):
        for k, v in self.bus.crutch_counters.items():
            self.assertEqual(v, 0, f"{k} should start at 0")

    def test_all_known_crutches_initialized(self):
        expected = {
            "auto_delegate",
            "planning_dedupe_block",
            "sales_red_decline",
            # v2.2.357: the kernel OVERRODE a Sales red verdict because
            # the company's policy forbids declining a job.
            "sales_red_overridden",
            # v2.2.357: the kernel REFUSED a model's update_task(declined)
            # because the company's policy forbids declining a job.
            "decline_refused",
            "deterministic_qc_fail",
            "deterministic_qc_check",
            "max_tool_calls_cap",
            "turn_stopped_forced",
            "revision_cap_escalation",
            "parent_id_normalized",
            # v2.2.309: a piece whose job is not in the store was NOT
            # dispatched -- it is an orphan, and no worker can finish work
            # that can never ship.
            "orphan_piece_not_dispatched",
            "auto_delivered_slow_ceo",
            "stall_detection_force_stop",
            "task_abandoned_barrier_cap",
            "repeat_prone_guard",
            "duplicate_fanout_blocked",
            # v2.2.209: the plan handed a piece to an ORCHESTRATOR -- the
            # reviewer -- which is a deadlock, so the plan is refused.
            # Live: the LumiGreet job 8205de8f.
            "orchestrator_assignment_refused",
            # v2.2.213: one piece claimed four of the job's files.
            "piece_too_broad_refused",
            "ceo_fanout_turn_end",
            "role_turn_end_on_send",
            # v2.2.125: the kernel watched the declared deliverable and
            # counted the times the worker replaced it.
            "deliverable_replaced",
            # v2.2.129: the hand-over was refused because the file was
            # still the version the QC rejected.
            "revision_handoff_refused",
            # v2.2.389: the WRITE was refused because the content says the
            # same thing as the bytes already on disk, and those bytes are
            # the ones the QC rejected. The same shape again -- the kernel
            # caught it at the write, before the reviewer could see them.
            "no_op_write_refused",
            # v2.2.133: the worker answered with prose and produced no
            # file. The kernel corrected it in-turn, re-dispatched the
            # piece, and failed the piece when the cap was reached.
            "piece_correction_given",
            "piece_redispatched",
            "piece_failed_no_work",
            # v2.2.345: a turn that ended (the model budget ran out) left
            # its piece RUNNING, and a piece in "running" is a zombie: the
            # delivery gate refuses to ship the job and the stall watchdog
            # sees nothing to do. The kernel failed it so the COO can
            # re-plan it -- the same shape as "piece_failed_no_work".
            "piece_failed_no_handover",
            # v2.2.246: a tool call that left the piece's file exactly as
            # it was. The kernel said so in the tool result, and the turn
            # no longer counted as progress.
            "piece_file_missing",
            # v2.2.247: a script refused because the piece's file was
            # still not on disk. The model had been told and chose to
            # look at the project instead of writing.
            "explore_instead_of_write",
            "ceo_task_id_corrected",
            # v2.2.360: the CEO named ANOTHER task and that task is the one
            # that changed -- the call landed where it was aimed.
            "ceo_task_id_named_another",
            # v2.2.360: the CEO named a task that does not exist, and the
            # kernel refused rather than changing a job it was not asked
            # to change.
            "unknown_task_refused",
            "duplicate_write_blocked",
            # v2.2.103: the kernel refused a re-draft of a file that was
            # already on disk while the deliverable SET was unfinished.
            # It is an intervention, not a statistic, and not a
            # deliverable-risk event: the refusal IS the rescue.
            "redraft_while_set_incomplete",
            # v2.2.142: the worker wrote a file that is NOT one of the
            # deliverable's files. Also an intervention, not a
            # deliverable-risk event: the refusal IS the rescue.
            "out_of_set_write_refused",
            # v2.2.144: the job was failed because the provider refused the
            # credential. An intervention, not a deliverable-risk event:
            # the outage is already counted by "provider_dead_key".
            "job_failed_dead_provider",
            # v2.2.12
            "backward_phase_blocked",
            # v2.2.41
            "phase_write_refused",
            # v2.2.390: a model tried to park a job for a person to decide.
            "parked_for_a_human",
            # v2.2.42
            "stall_recovery_gave_up",
            "stale_task_id_corrected",
            # v2.2.18
            "duplicate_qc_verdict_blocked",
            "stall_recovery_redelegate",
            # v2.2.23
            "terminal_subtask_backward_blocked",
            # v2.2.26
            "deliverable_path_corrected",
            # v2.2.32
            "draft_kept_best",
            "draft_replaced",
            "draft_rejected",
            # v2.2.33
            "model_time_budget_exhausted",
            # v2.2.34
            "all_final_passed_duplicate_blocked",
            # v2.2.35
            "crutch_budget_exceeded",
            "delivery_blocked_by_budget",
            # v2.2.162
            # The COO called submit_plan with no task id and the kernel
            # filled it in from the job the role was planning for.
            "submit_plan_task_id_filled_in",
            # v2.2.44
            "stale_subtask_pin_refused",
            "terminal_subtask_pin_refused",
            "cross_job_write_refused",
            "settled_write_refused",
            # v2.2.46
            "assignment_refused",
            # v2.2.54
            "model_response_truncated",
            "force_progress_takeover",
            # The kernel took over on the job again and again and the job
            # was STILL not right: it hit the takeover cap and stopped.
            "force_progress_cap_reached",
            "budget_auto_extend",
            "premature_delivery_blocked",
            "v3_phase_recovery",
            # v2.2.58
            "deliverable_incomplete_blocked",
            # v2.2.63
            "worker_guidance_cap_blocked",
            # v2.2.68
            "deliverable_inconsistent",
            # v2.2.71
            "subtask_settled_turn_end",
            # v2.2.76
            "stop_and_wait_turn_end",
            # v2.2.77
            "cross_job_file_refused",
            # v2.2.90
            "absolute_path_refused",
            "absolute_read_refused",
            # v2.2.139
            "submit_plan_failed",
            # v2.2.141: a provider refused the API KEY. The kernel
            # stopped calling it instead of retrying.
            "provider_dead_key",
            # v2.2.145: a provider's ACCOUNT is out of quota for now --
            # a periodic window, not a broken key. The same outage seen
            # from the two sides: the provider's, and the job's.
            "provider_periodic_limit",
            # v2.2.154: the provider does not serve one of the models in
            # the chain. The kernel skipped that link and carried on with
            # the next one -- a statistic about the chain, not about the
            # job, because the job was not lost.
            "provider_dead_model_link",
            "job_parked_periodic_limit",
            # v2.2.359: a job parked because the provider's window could
            # not take the request even after the prompt was trimmed to
            # fit. The operator can raise the window, so the job is
            # paused, not lost.
            "job_parked_window_too_small",
            # v2.2.146: a piece was failed because the deliverable is a
            # SET and the missing files could not be produced -- the
            # kernel's ask is capped per file, and past the cap it stops
            # asking and says so.
            "piece_failed_set_incomplete",
            # v2.2.152: the kernel let a delegation THROUGH because the
            # locked plan held a failed piece -- a plan that cannot
            # finish is not a lock on the job.
            "planning_dedupe_dead_plan",
            # v2.2.156: the provider cut the response off, but the answer
            # carried a COMPLETE call. The kernel ran that call instead of
            # throwing it away.
            "cut_off_action_executed",
            # v2.2.173: the hand-over of the file the QC rejected was
            # refused three times and the worker never redid the work, so
            # the piece failed and the COO was told to re-plan it. The
            # same shape as "piece_failed_no_work": the kernel stopped a
            # loop and the job's plan changed.
            "revision_handoff_refusal_capped",
            # v2.2.286: the refusal was the PROVIDER's, not the worker's.
            # The provider refused the turn, so the worker never got the
            # chance to rewrite the file. The refusal is recorded and
            # counted separately, so the customer's job is not charged
            # for the provider's rate limit.
            "revision_handoff_refused_by_provider",
            # v2.2.283: a reply that arrived AFTER its barrier window
            # closed was forwarded to the planner. The same shape again.
            "late_barrier_reply_forwarded",
            # v2.2.279: a PASS on the bytes the QC had already rejected was
            # refused. The kernel caught it before the piece could be
            # marked passed, so the job never shipped the rejected work:
            # the same shape as "revision_handoff_refused".
            "rejected_bytes_pass_refused",
            # v2.2.280: a PASS whose notes named nothing that was checked
            # was refused. Same shape again.
            "pass_without_a_reason_refused",
            # v2.2.312: a FAIL whose notes named NO DEFECT in the
            # deliverable was refused, and the reviewer was asked again.
            # Same shape again.
            "fail_without_a_defect_refused",
            # v2.2.312: the CAP on asking the reviewer again was reached
            # and the piece failed with the truth.
            "fail_without_a_defect_capped",
            # v2.2.380: a FAIL that said the deliverable does not start,
            # when the kernel's own import gate says the file imports
            # cleanly, was refused and the reviewer was asked again with
            # the fact. Same shape again.
            "fail_contradicting_the_import_check",
            # v2.2.380: the CAP on asking the reviewer again was reached
            # and the piece failed with the truth.
            "fail_contradicting_the_import_check_capped",
            # v2.2.336: a PASS whose notes said the review did not happen
            # was refused, and the reviewer was asked again. Same shape.
            "pass_without_a_review_refused",
            # v2.2.313: a plan that tried to take a file a worker was
            # writing had that item dropped.
            "plan_dropped_for_live_work",
            # v2.2.325: a plan that tried to REVIVE a file whose refusal
            # cap was spent had that item dropped.
            "plan_dropped_for_exhausted_file",
            # v2.2.337: a plan that tried to plan work for a file that OWES
            # NO WORK had that item dropped.
            "plan_dropped_for_a_file_that_is_not_owed",
            # v2.2.349: a plan that claimed a file this brief does not
            # declare had that item dropped.
            "undeclared_file_dropped",
            # v2.2.353: a plan that said it was a revision but named a
            # piece that does not exist.
            "plan_revision_of_a_name_that_is_not_a_piece",
            # v2.2.354: a DOCUMENT JOB HAS ONE OWNER. A plan that split a
            # one-file document into side files had those pieces dropped.
            "document_piece_dropped",
            # v2.2.358: a plan handed a worker a FOLDER as its file, so
            # the plan was refused and NOTHING started.
            "folder_shaped_piece_refused",
            # v2.2.361: the answer did not fit the room, so the kernel
            # gave the room back by giving up the TEACHING -- the
            # reasoning first, then the teaching in the tool schema,
            # then the teaching in the prompt.
            "room_given_back_for_the_reasoning",
            "room_given_back_for_the_tool_teaching",
            "room_given_back_for_the_prompt_teaching",
            # v2.2.339: a QC verdict that arrived on a piece that had
            # ALREADY been replaced. It is recorded; the piece stays
            # replaced.
            "verdict_on_a_dead_branch",
            # v2.2.314: a QC verdict that failed a piece while the rest of
            # the job was still WORKING did not ask for a re-plan -- the
            # ask waits for the job to be quiet.
            "qc_fail_deferred_until_quiet",
            # v2.2.290: the kernel asked the COO to re-plan a job whose
            # piece had failed. The ask is counted so the cap survives a
            # restart -- a cap that resets on a restart is not a cap.
            "replan_requested_for_failed_piece",
        }
        self.assertEqual(set(self.bus.crutch_counters.keys()), expected)

    def test_every_used_counter_is_registered(self):
        """A counter that is used but not registered is lost on restart.

        v2.2.54. The loader restores only known counter names, so an
        unregistered counter silently reset to zero on every restart. Five
        were in that state -- including ``model_response_truncated``, which
        is a deliverable-risk counter: a restart zeroed the risk count of a
        job whose document had been cut off, and the gate would have let
        it ship unattended.
        """
        import re
        from pathlib import Path

        kernel = Path(__file__).resolve().parents[1] / "agentkernel"
        used = set()
        for py in sorted(kernel.glob("*.py")):
            text = py.read_text(encoding="utf-8")
            used |= set(re.findall(
                r'crutch_counters\[\s*"([a-z0-9_]+)"\s*\]', text))
            used |= set(re.findall(
                r'count_crutch\(\s*"([a-z0-9_]+)"', text))
        missing = sorted(used - set(self.bus.crutch_counters.keys()))
        self.assertEqual(missing, [],
                         f"used but never registered: {missing}")

    def test_no_registered_counter_is_dead(self):
        """A registered counter that nothing increments is dead weight.

        It shows up in the operator's counter dump as a behaviour that
        never happened, and it hides the fact that the behaviour is
        unmeasured.

        v2.2.76 caught one: ``barrier_open_turn_end`` was registered in
        v2.2.76, then the SAME behaviour was re-countered under
        ``stop_and_wait_turn_end`` (the barrier refusal and the
        worker-guidance cap are one behaviour, so they get one counter).
        The old name stayed registered and nothing incremented it.
        """
        import re
        from pathlib import Path

        kernel = Path(__file__).resolve().parents[1] / "agentkernel"
        used = set()
        for py in sorted(kernel.glob("*.py")):
            text = py.read_text(encoding="utf-8")
            used |= set(re.findall(
                r'crutch_counters\[\s*"([a-z0-9_]+)"\s*\]', text))
            used |= set(re.findall(
                r'count_crutch\(\s*"([a-z0-9_]+)"', text))
        dead = sorted(set(self.bus.crutch_counters.keys()) - used)
        self.assertEqual(dead, [],
                         f"registered but never incremented: {dead}")

    def test_the_pin_refusals_are_statistics_not_interventions(self):
        """v2.2.45: one behaviour, one counter.

        A pin that named a ruled subtask and a duplicate write are the
        SAME behaviour seen from two sides: the worker wrote a file it
        had already written. The live PawPal job hit 20 interventions
        (budget 16) instead of 15 because both were counted, was parked
        for a human -- and its deliverable then scored 1.000 on every
        rubric dimension. A threshold that blocks good work is worse
        than no threshold.
        """
        from agentkernel.bus import STATISTIC_COUNTERS
        self.assertIn("terminal_subtask_pin_refused", STATISTIC_COUNTERS)
        self.assertIn("stale_subtask_pin_refused", STATISTIC_COUNTERS)
        # These two ARE interventions: the worker aimed at a file it had
        # no business writing.
        self.assertNotIn("cross_job_write_refused", STATISTIC_COUNTERS)
        self.assertNotIn("settled_write_refused", STATISTIC_COUNTERS)

    def test_the_budget_counts_the_duplicate_writes_only(self):
        with self.bus.crutch_scope("t-1"):
            for _ in range(7):
                self.bus.crutch_counters["duplicate_write_blocked"] = (
                    self.bus.crutch_counters["duplicate_write_blocked"] + 1)
            for _ in range(5):
                self.bus.crutch_counters["terminal_subtask_pin_refused"] = (
                    self.bus.crutch_counters["terminal_subtask_pin_refused"] + 1)
        self.assertEqual(self.bus.crutch_total_for("t-1"), 7)
        over, detail = self.bus.crutch_budget_exceeded("t-1")
        self.assertFalse(over, detail)

    def test_crutches_persist_to_kernel_state(self):
        self.bus.crutch_counters["auto_delegate"] = 5
        self.bus.crutch_counters["sales_red_decline"] = 2
        self.bus._save_state()

        # Reload into a fresh bus
        bus2 = MessageBus(self.tmpdir / "messages.jsonl")
        self.assertEqual(bus2.crutch_counters["auto_delegate"], 5)
        self.assertEqual(bus2.crutch_counters["sales_red_decline"], 2)
        # New counters not in saved state should stay at default
        self.assertEqual(bus2.crutch_counters["revision_cap_escalation"], 0)


if __name__ == "__main__":
    unittest.main()
