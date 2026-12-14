import unittest

from tkui.theme import audit, load_themes


class AppearanceTests(unittest.TestCase):
    def test_bundled_themes_pass_tkui_audit(self):
        for theme_id, theme in load_themes().items():
            problems = audit(theme)
            self.assertEqual(problems, [], f"{theme_id}: {problems}")
