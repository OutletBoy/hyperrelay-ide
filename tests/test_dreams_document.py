from __future__ import annotations

import unittest

from server.engine.identity import (
    build_default_dreams_markdown,
    compile_dreams_markdown,
    is_default_dreams_document,
    parse_dreams_markdown,
)


class TestDreamsDocument(unittest.TestCase):
    def test_default_template_parses_expected_sections(self) -> None:
        markdown = build_default_dreams_markdown("2026-03-09T00:00:00Z")
        document = parse_dreams_markdown(markdown)

        self.assertEqual(document.version, 1)
        self.assertEqual(document.last_updated, "2026-03-09T00:00:00Z")
        self.assertEqual(document.contributors, ("user",))
        self.assertEqual(document.schema, "dreams_v1")
        self.assertEqual(document.mission, "Build HyperRelay into a world-class AI IDE.")
        self.assertIn("Industry-standard architecture only", document.technical_north_stars)
        self.assertIn("Targeted tests before claiming success", document.quality_standards)
        self.assertIn("The AI should feel like a team, not a chatbot", document.product_vision)
        self.assertIn("Cursor-class editing ergonomics", document.inspirations)

    def test_compile_dreams_markdown_renders_prompt_block_and_signals(self) -> None:
        markdown = build_default_dreams_markdown("2026-03-09T00:00:00Z")
        compiled = compile_dreams_markdown(markdown)

        self.assertGreater(compiled.token_estimate, 0)
        self.assertTrue(compiled.source_hash)
        self.assertIn("[DREAMS]", compiled.rendered_text)
        self.assertIn("Mission: Build HyperRelay into a world-class AI IDE.", compiled.rendered_text)
        categories = [signal.category for signal in compiled.signals]
        self.assertIn("mission", categories)
        self.assertIn("technical", categories)
        self.assertIn("quality", categories)
        self.assertTrue(any("tests" in signal.tags for signal in compiled.signals if signal.category == "quality"))

    def test_default_template_detector_only_flags_canonical_starter_content(self) -> None:
        default_document = parse_dreams_markdown(build_default_dreams_markdown("2026-03-09T00:00:00Z"))
        customized_document = parse_dreams_markdown(
            "---\n"
            "version: 1\n"
            "last_updated: 2026-03-09T00:00:00Z\n"
            "contributors:\n"
            "  - user\n"
            "schema: dreams_v1\n"
            "---\n\n"
            "# Dreams & Aspirations\n\n"
            "## Mission\n"
            "Protect customized Dreams behind the compiled V2 identity path.\n\n"
            "## Technical North Stars\n"
            "- Industry-standard architecture only\n"
            "- Revertable mutations and audit trails everywhere\n"
            "- Fast, truthful context with low token waste\n\n"
            "## Quality Standards\n"
            "- Targeted tests before claiming success\n"
            "- No dead paths or placeholder UX\n"
            "- Keep docs in sync with live behavior\n\n"
            "## Product Vision\n"
            "- The AI should feel like a team, not a chatbot\n"
            "- Background work should stay safe, reversible, and legible\n\n"
            "## Inspirations\n"
            "- Windsurf-class streaming feel\n"
            "- Cursor-class editing ergonomics\n"
        )

        self.assertTrue(is_default_dreams_document(default_document))
        self.assertFalse(is_default_dreams_document(customized_document))

    def test_parser_degrades_gracefully_for_malformed_sections(self) -> None:
        markdown = """---
version: 2
last_updated: 2026-03-09T00:00:00Z
contributors:
  - tester
schema: dreams_v1
---

# Dreams & Aspirations

## Technical North Stars
Fast shipping without regressions

## Quality Standards
- Keep docs in sync
badly formatted line
- Add targeted tests
"""
        document = parse_dreams_markdown(markdown)

        self.assertEqual(document.version, 2)
        self.assertEqual(document.mission, "")
        self.assertEqual(document.technical_north_stars, ("Fast shipping without regressions",))
        self.assertEqual(document.quality_standards, ("Keep docs in sync", "Add targeted tests"))
        self.assertEqual(document.product_vision, ())
        self.assertEqual(document.inspirations, ())


if __name__ == "__main__":
    unittest.main()
