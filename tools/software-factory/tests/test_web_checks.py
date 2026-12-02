import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from web_checks import validate_web_ownership, verify_web

BUILD = "apps/desk/src/main.tsx"
UNIT = "apps/desk/tests/totals.test.ts"
BROWSER = "apps/desk/tests/review.spec.ts"


class WebChecks(unittest.TestCase):
    def test_ownership_does_not_include_gate_configuration_or_prior_tests(self):
        validate_web_ownership(
            [BUILD, "apps/desk/src/view.css"], [UNIT, BROWSER], {BUILD}
        )
        for item in (
            "apps/desk/package.json",
            "apps/desk/vite.config.ts",
            "apps/desk/src/../main.ts",
            "apps/desk/src/.hooks.ts",
            "apps/desk/src/logo.svg",
            "apps/desk/src/app.js",
        ):
            with self.assertRaises(ValueError):
                validate_web_ownership([item], [UNIT], set())
        for item in (
            UNIT,
            "apps/desk/tests/playwright.config.ts",
            "apps/desk/src/test.spec.ts",
        ):
            with self.assertRaises(ValueError):
                validate_web_ownership([BUILD], [item], {UNIT})

    def test_candidate_mount_and_gate_sequence(self):
        for complete, expected in [
            (False, ["typecheck", "unit"]),
            (True, ["typecheck", "unit", "build", "browser"]),
        ]:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for name in (BUILD, UNIT, BROWSER):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("fixture")
                (root / "apps/desk/package.json").write_text(
                    "candidate scripts are excluded"
                )
                gates = []

                def fake(argv, timeout, cleanup, gates=gates, root=root):
                    gates.append(argv[-1])
                    self.assertLessEqual(timeout, 90)
                    self.assertIn("--network=none", argv)
                    self.assertIn("--pull=never", argv)
                    self.assertIn("--cap-drop=ALL", argv)
                    self.assertIn("--read-only", argv)
                    self.assertIn("--entrypoint=/opt/desk/node", argv)
                    self.assertEqual(argv.count("--mount"), 1)
                    spec = argv[argv.index("--mount") + 1]
                    self.assertTrue(spec.endswith(",target=/candidate,readonly"))
                    temp = Path(spec.split("source=")[1].split(",")[0])
                    self.assertNotEqual(temp, root)
                    self.assertEqual({p.name for p in temp.iterdir()}, {"src", "tests"})
                    self.assertTrue((temp / "src/main.tsx").is_file())
                    self.assertFalse((temp / "package.json").exists())
                    return {"exit_code": 0, "output_tail": "fixture", "output_bytes": 7}

                with (
                    patch("web_checks._local_docker", return_value=["docker"]),
                    patch("web_checks._limited_run", side_effect=fake),
                ):
                    reports = verify_web(
                        root, image="sha256:" + "0" * 64, timeout=90, complete=complete
                    )
                self.assertEqual(gates, expected)
                self.assertEqual([r["argv"][-1] for r in reports], expected)

    def test_reject_mutable_image_and_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(ValueError, "full local image ID"):
                verify_web(root, image="latest", timeout=20, complete=False)
            (root / "apps/desk/src").mkdir(parents=True)
            (root / "apps/desk/tests").mkdir()
            (root / BUILD).write_text("fixture")
            (root / "apps/desk/src/drop.ts").symlink_to(root / BUILD)
            with (
                patch("web_checks._local_docker", return_value=["docker"]),
                patch("web_checks._limited_run") as run,
                self.assertRaisesRegex(ValueError, "symlinks"),
            ):
                verify_web(root, image="sha256:" + "0" * 64, timeout=20, complete=False)
            run.assert_not_called()
