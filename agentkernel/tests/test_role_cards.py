"""Regression tests: the role cards and the tool allowlist are ONE list.

v2.2.43. The Programmer's turn died on its first message, every
time, with:

    AttributeError: 'str' object has no attribute 'get'
      at render_worker_prompt, agent.py _build_context

Its role card describes `output` as a paragraph, while the renderer
assumed a mapping. The role had never worked, and the live eval found
it: the `reconcile-wallet-docs` brief went to the Programmer and the
job sat there forever with a subtask in `running` and nothing in the
logs but a traceback.

The same fix uncovered a second copy of the same list. Each card
carries its own `tools:` list, and the rendered prompt says "You may
use only: ..." from it -- while the KERNEL enforces a different list,
`ROLE_TOOL_ALLOWLIST`. They had drifted:

* six cards listed `read_messages`, a tool that does not exist;
* the Programmer's card listed `shell`, `apply_patch` and
  `submit_plan` (which it does not have) and omitted `update_task`,
  `send_message` and `run_python` (which it does);
* the Designer's card omitted `read_file` and the two image tools;
* three roles had NO allowlist entry at all, and a role with no entry
  gets EVERY tool -- which quietly broke the guarantee that a worker
  cannot do another role's job.

The rules these tests pin down:

* every card renders -- whatever shape its fields are in;
* a prose `output` is guidance, not a format, and is not lost;
* the prompt's TOOLS line is the allowlist, exactly;
* every card's own list matches the allowlist;
* every role in the catalog has an allowlist entry.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentkernel.prompts import ROLE_TOOL_ALLOWLIST  # noqa: E402
from agentkernel.role_cards import (  # noqa: E402
    load_catalog,
    render_worker_prompt,
)
from agentkernel.tools import BUILTIN_TOOLS  # noqa: E402


REAL_TOOLS = {t.name for t in BUILTIN_TOOLS}


class TestEveryCardRenders(unittest.TestCase):
    def test_no_card_crashes_the_renderer(self) -> None:
        for role, card in sorted(load_catalog().items()):
            try:
                prompt = render_worker_prompt(card)
            except Exception as e:  # noqa: BLE001
                self.fail(f"{role} does not render: {type(e).__name__}: {e}")
            self.assertIn(role, prompt)

    def test_a_prose_output_is_guidance_not_a_format(self) -> None:
        card = {"role": "Prose", "kind": "worker",
                "output": "Always write a file.\nThen say what you did."}
        prompt = render_worker_prompt(card)
        self.assertIn("Required output format: md.", prompt)
        self.assertIn("Always write a file.", prompt)

    def test_a_bare_output_token_is_a_format(self) -> None:
        card = {"role": "Bare", "kind": "worker", "output": "csv"}
        prompt = render_worker_prompt(card)
        self.assertIn("Required output format: csv.", prompt)

    def test_a_mapping_output_keeps_its_format_and_fields(self) -> None:
        card = {"role": "Mapped", "kind": "worker",
                "output": {"format": "csv", "required_fields": ["a", "b"]}}
        prompt = render_worker_prompt(card)
        self.assertIn("Required output format: csv", prompt)
        self.assertIn("a, b", prompt)

    def test_a_card_with_no_output_still_renders(self) -> None:
        prompt = render_worker_prompt({"role": "Bare2", "kind": "worker"})
        self.assertIn("Required output format: md.", prompt)


class TestTheAllowlistIsTheOnlyList(unittest.TestCase):
    def test_every_role_in_the_catalog_has_an_allowlist_entry(self) -> None:
        missing = [r for r in load_catalog() if r not in ROLE_TOOL_ALLOWLIST]
        self.assertEqual(missing, [],
                         "a role with no allowlist entry gets EVERY tool")

    def test_every_card_list_matches_the_allowlist(self) -> None:
        drifted = []
        for role, card in sorted(load_catalog().items()):
            allowed = ROLE_TOOL_ALLOWLIST.get(role)
            if allowed is None:
                continue
            if set(card.get("tools") or []) != set(allowed):
                drifted.append((role, sorted(card.get("tools") or []),
                                sorted(allowed)))
        self.assertEqual(drifted, [],
                         "the card's tools list and the allowlist must be one list")

    def test_the_prompt_lists_exactly_the_allowlist(self) -> None:
        for role, card in sorted(load_catalog().items()):
            allowed = ROLE_TOOL_ALLOWLIST.get(role)
            if allowed is None:
                continue
            prompt = render_worker_prompt(card)
            self.assertIn(f"You may use only: {', '.join(sorted(allowed))}.",
                          prompt, role)

    def test_the_prompt_names_no_tool_that_does_not_exist(self) -> None:
        """`read_messages` was in six cards and `image_variations` was
        in the Designer's allowlist. Neither is a tool the kernel can
        hand over.

        A capability tool (`image_generate`, `text_generate`,
        `tts_generate`, `video_generate`) only exists when the company
        has that capability, so the prompt may name one and the model
        finds out in a single call. A tool that cannot exist at all is a
        lie.
        """
        capability_tools = {"image_generate", "text_generate", "tts_generate",
                            "video_generate"}
        for role, card in sorted(load_catalog().items()):
            allowed = ROLE_TOOL_ALLOWLIST.get(role)
            if allowed is None:
                continue
            for tool in allowed:
                self.assertIn(
                    tool, REAL_TOOLS | capability_tools,
                    f"{role} may be allowed to call {tool}, "
                    "which is not a tool the kernel can ever hand over")

    def test_a_worker_cannot_call_a_tool_it_does_not_have(self) -> None:
        """The Programmer's card used to advertise shell and apply_patch."""
        prompt = render_worker_prompt(load_catalog()["Programmer"])
        self.assertNotIn("shell", prompt)
        self.assertNotIn("apply_patch", prompt)
        self.assertNotIn("submit_plan", prompt)
        # and the tools its workflow needs ARE listed
        self.assertIn("update_task", prompt)
        self.assertIn("send_message", prompt)


class TestTheProgrammerWorks(unittest.TestCase):
    def test_the_programmer_card_renders(self) -> None:
        prompt = render_worker_prompt(load_catalog()["Programmer"])
        self.assertIn("You are a Programmer", prompt)
        self.assertIn("write_file", prompt)

    def test_the_programmer_keeps_its_output_guidance(self) -> None:
        """The prose that used to live in `output:` must not be lost."""
        prompt = render_worker_prompt(load_catalog()["Programmer"])
        self.assertIn("Always write a file at the workspace", prompt)


if __name__ == "__main__":
    unittest.main()
