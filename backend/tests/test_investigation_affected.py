from __future__ import annotations

import unittest

from app.engine.repository_map import build_repository_map
from app.investigation.affected import affected_modules, check_first
from app.investigation.compare import ChangedFile

CONTENTS = {
    "backend/app/main.py": (
        "from app.api.routes import router\nfrom app.services.billing import charge\n"
    ),
    "backend/app/api/routes.py": (
        "from app.services.billing import charge\nrouter = object()\n"
    ),
    "backend/app/services/billing.py": "def charge():\n    return True\n",
    "backend/app/services/unused.py": "def unused():\n    return None\n",
    "backend/tests/test_billing.py": ("from app.services.billing import charge\n"),
}


def graph():
    repository_map = build_repository_map("repo-1", sorted(CONTENTS), CONTENTS)
    return repository_map.nodes, repository_map.edges


class AffectedModulesTests(unittest.TestCase):
    def test_changed_file_plus_direct_importers_with_reasons(self) -> None:
        nodes, edges = graph()
        affected = affected_modules(["backend/app/services/billing.py"], nodes, edges)
        by_path = {item.path: item.reason for item in affected}
        self.assertEqual(
            by_path["backend/app/services/billing.py"],
            "changed in the suspected deployment",
        )
        self.assertEqual(
            by_path["backend/app/main.py"],
            "imports changed file backend/app/services/billing.py",
        )
        self.assertEqual(
            by_path["backend/app/api/routes.py"],
            "imports changed file backend/app/services/billing.py",
        )
        self.assertIn("backend/tests/test_billing.py", by_path)
        self.assertNotIn("backend/app/services/unused.py", by_path)
        # Changed file is reported first.
        self.assertEqual(affected[0].path, "backend/app/services/billing.py")

    def test_renamed_file_keeps_dependents_of_old_path(self) -> None:
        nodes, edges = graph()
        affected = affected_modules(
            [
                ChangedFile(
                    path="backend/app/services/payments.py",
                    status="renamed",
                    previous_path="backend/app/services/billing.py",
                )
            ],
            nodes,
            edges,
        )
        paths = {item.path for item in affected}
        self.assertIn("backend/app/main.py", paths)
        self.assertIn("backend/app/api/routes.py", paths)

    def test_no_graph_evidence_means_no_mapping_claimed(self) -> None:
        nodes, edges = graph()
        self.assertEqual(affected_modules(["docs/new-page.md"], nodes, edges), [])
        self.assertEqual(affected_modules(["backend/app/main.py"], [], []), [])


class CheckFirstTests(unittest.TestCase):
    def test_entrypoints_before_most_connected(self) -> None:
        nodes, edges = graph()
        ordered = check_first(
            [
                "backend/app/services/billing.py",
                "backend/app/services/unused.py",
                "backend/app/api/routes.py",
                "backend/app/main.py",
            ],
            nodes,
            edges,
        )
        self.assertEqual(ordered[0], "backend/app/api/routes.py")
        self.assertEqual(ordered[1], "backend/app/main.py")
        # billing is connected, unused is not.
        self.assertLess(
            ordered.index("backend/app/services/billing.py"),
            ordered.index("backend/app/services/unused.py"),
        )

    def test_deterministic_without_graph(self) -> None:
        ordered = check_first(["b.py", "a.py"], [], [])
        self.assertEqual(ordered, ["a.py", "b.py"])


if __name__ == "__main__":
    unittest.main()
