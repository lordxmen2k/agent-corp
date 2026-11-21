"""v2.2.307: ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID.

Found LIVE, on the customer's own job, on the build that ships.

THE LIST WAS NEVER READ. IT WAS READ AS A DICT'S REPR.

The COO planned the customer's LumiGreet deliverable and wrote a piece
that owns THREE files -- the foundation layer::

    {"title": "foundation-db: domain.ts pure rules + config.ts env "
              "parsing + db.ts pool/transaction/migration runner",
     "spec": {"output_path": {"item": [
         "jobs/76197000-.../backend/src/domain.ts",
         "jobs/76197000-.../backend/src/config.ts",
         "jobs/76197000-.../backend/src/db.ts"]}, ...},
     "assigned_to": "Programmer"}

``{"item": [...]}`` is how MiniMax writes a LIST inside a structured tool
call -- the same ``item`` convention it uses in the XML it writes into the
text. The v2.2.306 inline reader reads that XML into a PLAIN list, so the
SAME content arrived in two shapes and the kernel read only one of them.

The reader that existed did ``str(spec.get("output_path") or "")`` and got
the dict's REPR -- ``{'item': [...]}`` -- as the name of a file. So:

* the worker was told to write a file called
  ``jobs/76197000-.../{'item': [...]}``, which cannot exist, and it
  spent its turn calling ``run_python`` instead;
* the piece could never finish;
* and the batch that carried the REST of the plan was REFUSED as a
  duplicate -- because the plan lock could not see that those files were
  still owed, so it answered "this is the plan you already submitted".

The job reached EIGHT of its twenty-eight files.

THE RULES.

1. A DICT WHOSE ONLY KEY IS ``item`` IS A LIST. The provider's own
   encoding, read in ONE place, so both channels agree.
2. THE RAW TEXT IS STILL THE PROVIDER'S (v2.2.304). Reading the shape
   never rewrites what is kept.
3. THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS -- ON EVERY CHANNEL. The
   coercion was wired into the inline reader only, so ``final: "false"``
   was the truthy STRING on one channel and the boolean on the other.
4. ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID. A plan item that
   names SEVERAL files is SPLIT by the kernel into one piece per file.
   The kernel is built around one file per piece: the worker is told one
   path, the QC rules on one file, the hand-over gates one file.
5. EVERY FILE THE PLAN NAMES GETS ITS OWN PIECE -- including a file the
   brief did not declare. It is work the plan asked for; it is simply not
   part of the deliverable, so it cannot make a batch invalid.

THE OLD CASES MUST KEEP WORKING.

* A plan item that names ONE file is left exactly as it was.
* A job that declares NO files is locked after one call, and a second
  call is still refused as a duplicate.
* A failed piece still gets its named replacement (v2.2.159).
* A plan that covers the brief in one call still locks the plan.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.bus import MessageBus  # noqa: E402
from agentkernel.task import Subtask, SubtaskState, Task, TaskState  # noqa: E402
from agentkernel.task_store import TaskStore  # noqa: E402
from agentkernel.tools import ToolContext  # noqa: E402

#: The twenty-eight files the LumiGreet brief declares. The live job's
#: contract, verbatim.
LUMIGREET_FILES = [
    "package.json", "package-lock.json",
    "frontend/index.html", "frontend/src/main.tsx", "frontend/src/App.tsx",
    "frontend/public/manifest.webmanifest", "frontend/public/sw.js",
    "backend/src/server.ts", "backend/src/routes.ts", "backend/src/domain.ts",
    "backend/src/config.ts", "backend/src/db.ts", "backend/src/worker.ts",
    "backend/src/scheduler.ts", "backend/src/push.ts",
    "backend/migrations/001_initial.sql", "infra/compose.production.yaml",
    "compose.yaml", ".env.example",
    "tests/unit/rules.test.ts", "tests/integration/api.test.ts",
    "tests/e2e/flows.spec.ts", "playwright.config.ts",
    ".github/workflows/ci.yml", ".github/workflows/deploy.yml",
    "README.md", "prompts/first-30.md", "docs/tone-guide.md",
]

#: The provider's own encoding of a list.
PROVIDER_LIST = {"item": ["a.ts", "b.ts"]}


def _plural_reader():
    """The reader of ALL the files a piece owns.

    It is looked up with ``getattr`` on purpose: this file must fail on
    ASSERTIONS on the tree that predates the fix, not on an import.
    """
    import agentkernel.paths as paths
    fn = getattr(paths, "piece_output_paths", None)
    assert fn is not None, (
        "the kernel has no reader of the files a piece owns -- "
        "paths.piece_output_paths is missing")
    return fn


def _provider_reader():
    """The reader of the provider's list encoding."""
    import agentkernel.model_client as mc
    fn = getattr(mc, "_provider_lists", None)
    assert fn is not None, (
        "the kernel has no reader of the provider's list encoding -- "
        "model_client._provider_lists is missing")
    return fn


class _StubState:
    def __init__(self) -> None:
        self.calls: list = []


class _V2307Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_env = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = str(self.root)
        self.store = TaskStore(self.root / "tasks.json")
        self.task = Task.new(
            "LumiGreet: build the working web app",
            spec={"text": "LumiGreet is a production web app.",
                  "deliverable_spec": {
                      "required_files": list(LUMIGREET_FILES),
                      "entry": "compose.yaml",
                  },
                  "quality_bar": 0.9},
            created_by="OWNER")
        self.task.transition(TaskState.COO_ASSIGNED, by="kernel")
        self.store.save(self.task)
        self.bus = MessageBus(self.root / "messages.jsonl")
        self.bus._company_id = "c1"
        self.bus.set_task_store(self.store)
        self.bus._task_lookup_fn = self.store.get
        for role in ("OWNER", "COO", "Programmer", "Writer", "Integrator",
                     "Copywriter", "Designer"):
            self.bus.subscribe(role)
        self.ctx = ToolContext(
            role="COO", company_id="c1", bus=self.bus, tasks=self.store,
            state=_StubState(), meter=None, current_task_id=self.task.id,
            current_subtask_id=None,
        )

    def tearDown(self) -> None:
        self.bus.close()
        self.tmp.cleanup()
        if self._old_env is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_env

    # -- helpers -------------------------------------------------------
    def _plan_raw(self, args: dict) -> dict:
        from agentkernel.tools import _submit_plan
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_submit_plan.fn(args, self.ctx))
        finally:
            loop.close()

    def _plan(self, items: list) -> dict:
        return self._plan_raw({"task_id": self.task.id, "subtasks": items})

    def _item(self, name: str, role: str = "Programmer",
              final: bool = False, brief: str = "",
              shared_brief: str = "") -> dict:
        spec = {"assignment": "write %s" % name,
                "output_path": "jobs/%s/%s" % (self.task.id, name)}
        if brief:
            spec["brief"] = brief
        if shared_brief:
            spec["shared_brief"] = shared_brief
        return {"title": "Build %s" % name, "assigned_to": role,
                "depends_on": [], "final": final, "spec": spec}

    def _multi_file_item(self, names: list, role: str = "Programmer",
                         title: str = "Build the foundation layer",
                         final: bool = False) -> dict:
        """A plan item the way the provider writes one: a LIST of paths,
        in the provider's own encoding."""
        spec = {"assignment": "write %s" % ", ".join(names),
                "requirements": {"item": ["one requirement", "another"]},
                "output_path": {"item": [
                    "jobs/%s/%s" % (self.task.id, n) for n in names]}}
        return {"title": title, "assigned_to": role,
                "depends_on": [], "final": final, "spec": spec}

    def _pieces(self) -> list:
        return list(self.store.all_subtasks(parent_id=self.task.id))

    def _paths_of(self, sub) -> list:
        return _plural_reader()((sub.spec or {}), str(sub.deliverable_path or ""))


class TestTheProvidersListIsAList(_V2307Base):
    """Rule 1: a dict whose only key is ``item`` is a list."""

    def test_the_provider_encoding_is_read_as_a_list(self):
        read = _provider_reader()
        self.assertEqual(read(PROVIDER_LIST), ["a.ts", "b.ts"])

    def test_a_nested_provider_encoding_is_read_as_a_list(self):
        read = _provider_reader()
        self.assertEqual(read({"item": {"item": ["a.ts"]}}), ["a.ts"])

    def test_a_list_written_twice_is_one_list(self):
        read = _provider_reader()
        self.assertEqual(read([["a.ts", "b.ts"]]), ["a.ts", "b.ts"])

    def test_a_dict_with_other_keys_is_left_alone(self):
        read = _provider_reader()
        got = read({"item": ["a"], "other": "b"})
        self.assertEqual(got, {"item": ["a"], "other": "b"})

    def test_the_structured_channel_reads_the_encoding(self):
        """The arguments of a tool call are read, whatever channel they
        arrived on."""
        from agentkernel.model_client import _parse_tool_arguments
        raw = ('{"task_id": "t1", "subtasks": [{"spec": {"output_path": '
               '{"item": ["jobs/t1/a.ts", "jobs/t1/b.ts"]}}}]}')
        args, text = _parse_tool_arguments(raw)
        got = args["subtasks"][0]["spec"]["output_path"]
        self.assertEqual(got, ["jobs/t1/a.ts", "jobs/t1/b.ts"])

    def test_the_raw_text_is_still_the_providers(self):
        """Rule 2: reading the shape never rewrites what is kept."""
        from agentkernel.model_client import _parse_tool_arguments
        raw = '{"subtasks": [{"spec": {"output_path": {"item": ["a"]}}}]}'
        _args, text = _parse_tool_arguments(raw)
        self.assertEqual(text, raw)


class TestTheSchemaIsHonouredOnEveryChannel(_V2307Base):
    """Rule 3: the tool's own schema says what a field is."""

    #: The schema of ``submit_plan``, as the kernel offers it.
    TOOLS = [{
        "type": "function",
        "function": {
            "name": "submit_plan",
            "parameters": {
                "type": "object",
                "properties": {
                    "subtasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "final": {"type": "boolean"},
                                "depends_on": {
                                    "type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                },
            },
        },
    }]

    def _channel_read(self, raw: str):
        """What a channel actually builds: ONE reader for the arguments."""
        from agentkernel.model_client import _tool_call_from
        return _tool_call_from("submit_plan", raw, self.TOOLS)

    def test_a_string_boolean_becomes_a_boolean(self):
        call = self._channel_read('{"subtasks": [{"final": "false"}]}')
        self.assertIs(call.arguments["subtasks"][0]["final"], False)

    def test_a_string_true_becomes_a_boolean(self):
        call = self._channel_read('{"subtasks": [{"final": "true"}]}')
        self.assertIs(call.arguments["subtasks"][0]["final"], True)

    def test_the_provider_list_is_read_on_this_channel_too(self):
        call = self._channel_read(
            '{"subtasks": [{"spec": {"output_path": {"item": ["a.ts"]}}}]}')
        got = call.arguments["subtasks"][0]["spec"]["output_path"]
        self.assertEqual(got, ["a.ts"])

    def test_the_raw_text_is_kept_on_this_channel_too(self):
        raw = '{"subtasks": [{"final": "true"}]}'
        call = self._channel_read(raw)
        self.assertEqual(call.raw_arguments, raw)


class TestOneFileOneOwner(_V2307Base):
    """Rule 4: a plan item that names SEVERAL files is split."""

    def test_a_multi_file_item_becomes_one_piece_per_file(self):
        names = ["backend/src/domain.ts", "backend/src/config.ts",
                 "backend/src/db.ts"]
        out = self._plan([self._multi_file_item(names)])
        self.assertNotIn("error", out, out)
        pieces = self._pieces()
        self.assertEqual(len(pieces), 3, "one piece per file: %s" % out)
        for piece in pieces:
            got = self._paths_of(piece)
            self.assertEqual(len(got), 1,
                             "a piece owns ONE file, not %s" % got)
            self.assertTrue(got[0].startswith("jobs/%s/" % self.task.id))
            self.assertFalse(got[0].startswith("jobs/%s/{" % self.task.id),
                             "the path is not a dict's repr: %s" % got[0])

    def test_every_split_piece_owns_a_declared_file(self):
        names = ["backend/src/domain.ts", "backend/src/config.ts"]
        self._plan([self._multi_file_item(names)])
        owned = sorted(self._paths_of(p)[0].split("/", 2)[-1]
                       for p in self._pieces())
        self.assertEqual(owned, sorted(names))

    def test_the_split_pieces_keep_the_assignment(self):
        names = ["backend/src/domain.ts", "backend/src/config.ts"]
        self._plan([self._multi_file_item(names)])
        for piece in self._pieces():
            self.assertIn("backend/src/", str((piece.spec or {}).get("assignment")))

    def test_the_split_pieces_have_distinct_titles(self):
        names = ["backend/src/domain.ts", "backend/src/config.ts"]
        out = self._plan([self._multi_file_item(names)])
        titles = [p.title for p in self._pieces()]
        self.assertEqual(len(set(titles)), 2, "titles: %s" % titles)

    def test_a_single_file_item_is_untouched(self):
        out = self._plan([self._item("package.json")])
        self.assertNotIn("error", out, out)
        pieces = self._pieces()
        self.assertEqual(len(pieces), 1)
        self.assertEqual(pieces[0].title, "Build package.json")
        self.assertEqual(
            self._paths_of(pieces[0])[0],
            "jobs/%s/package.json" % self.task.id)

    def test_every_file_the_plan_names_gets_its_own_piece(self):
        """Rule 5: EVERY file the plan names is work the plan asked for.

        The live plan asked for ``infra/Caddyfile``, which the brief does
        not declare. That file is still written -- it is simply not part
        of the deliverable, so it cannot make a batch invalid.
        """
        names = ["backend/src/domain.ts", "infra/Caddyfile"]
        self._plan([self._multi_file_item(names)])
        pieces = self._pieces()
        self.assertEqual(len(pieces), 2,
                         "one piece per named file: %s"
                         % [p.title for p in pieces])
        owned = sorted(self._paths_of(p)[0].split("/", 2)[-1]
                       for p in pieces)
        self.assertEqual(owned, sorted(names))

    def test_the_shipper_of_a_split_set_is_one_piece(self):
        names = ["backend/src/domain.ts", "backend/src/config.ts"]
        self._plan([self._multi_file_item(names, final=True)])
        finals = [p for p in self._pieces() if p.final]
        self.assertEqual(len(finals), 1,
                         "there is ONE shippable piece: %s"
                         % [p.title for p in self._pieces()])


class TestThePlanLockSeesEveryFile(_V2307Base):
    """The plan lock waits for the plan that COVERS the brief -- and it
    can only see the files if the list is read."""

    def test_a_batch_that_adds_the_rest_of_the_plan_is_accepted(self):
        first = self._plan([self._item("package.json")])
        self.assertNotIn("error", first, first)
        second = self._plan([
            self._multi_file_item(["backend/src/domain.ts",
                                   "backend/src/config.ts",
                                   "backend/src/db.ts"]),
        ])
        self.assertNotIn("already_submitted", second,
                         "the batch was refused as a duplicate: %s" % second)
        self.assertNotIn("error", second, second)

    def test_a_batch_that_names_a_file_the_brief_does_not_declare_is_accepted(self):
        """A file the brief does not declare is extra work, not a second
        owner of something -- so it cannot make the batch invalid."""
        self._plan([self._item("package.json")])
        second = self._plan([
            self._multi_file_item(["backend/src/domain.ts",
                                   "infra/Caddyfile"]),
        ])
        self.assertNotIn("already_submitted", second,
                         "the batch was refused as a duplicate: %s" % second)

    def test_a_batch_that_adds_nothing_is_still_a_duplicate(self):
        self._plan([self._item("package.json")])
        second = self._plan([self._item("package.json")])
        self.assertIn("already_submitted", second)

    def test_a_job_with_no_declared_files_is_locked_after_one_call(self):
        self.task.spec = {"text": "no contract"}
        self.store.save(self.task)
        first = self._plan([self._item("package.json")])
        self.assertNotIn("already_submitted", first, first)
        second = self._plan([self._item("package.json")])
        self.assertIn("already_submitted", second)


class TestTheDeclaredAccounting(_V2307Base):
    """A piece that owns SEVERAL files owns ALL of them."""

    def test_a_multi_file_piece_owns_every_file_it_names(self):
        from agentkernel.paths import owed_declared_files
        names = ["backend/src/domain.ts", "backend/src/config.ts",
                 "backend/src/db.ts"]
        self._plan([self._multi_file_item(names)])
        owed = owed_declared_files(self.store, self.task.id, LUMIGREET_FILES)
        owed_names = {str(o.get("file")) for o in owed}
        for name in names:
            self.assertNotIn(
                name, owed_names,
                "%s is owned by a piece, so it is not owed" % name)

    def test_a_file_nobody_owns_is_still_owed(self):
        from agentkernel.paths import owed_declared_files
        self._plan([self._item("package.json")])
        owed = owed_declared_files(self.store, self.task.id, LUMIGREET_FILES)
        owed_names = {str(o.get("file")) for o in owed}
        self.assertIn("compose.yaml", owed_names)
        self.assertNotIn("package.json", owed_names)


class TestTheOldCasesStillHold(_V2307Base):
    def test_a_plan_with_a_bad_role_is_still_refused_by_role(self):
        out = self._plan([self._item("package.json", role="Wizard")])
        self.assertIn("error", out)
        self.assertIn("assignable_roles", out)

    def test_a_duplicate_title_is_still_refused(self):
        out = self._plan([self._item("package.json"),
                          self._item("package-lock.json")])
        self.assertNotIn("error", out, out)
        second = self._plan([self._item("compose.yaml"),
                              self._item(".env.example")])
        self.assertNotIn("error", second, second)

    def test_the_piece_keeps_its_own_brief(self):
        item = self._item("package.json", brief="MY OWN BRIEF")
        self._plan([item])
        piece = self._pieces()[0]
        self.assertEqual(str((piece.spec or {}).get("brief")), "MY OWN BRIEF")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
