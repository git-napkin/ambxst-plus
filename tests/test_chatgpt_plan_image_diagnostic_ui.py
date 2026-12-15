import unittest
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "modules/widgets/config/AiPanel.qml"


class PlanImageDiagnosticUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PANEL.read_text(encoding="utf-8")

    def test_pilot_is_disabled_and_check_is_reachable_only_from_button(self):
        self.assertIn("readonly property bool planImageDiagnosticPilotEnabled: false", self.source)
        self.assertIn("onClicked: root.startPlanImageDiagnostic()", self.source)
        self.assertEqual(self.source.count("startPlanImageDiagnostic()"), 2)
        self.assertIn("if (!planImageDiagnosticPilotEnabled || authBusy)", self.source)
        self.assertIn('Component.onCompleted: root.runPlanCommand(["status"])', self.source)
        startup = re.search(r"Component\.onCompleted:([^\n]+)", self.source).group(1)
        self.assertIn('["status"]', startup)
        self.assertNotIn("image-diagnostic", startup)
        self.assertNotIn("startPlanImageDiagnostic", startup)
        self.assertEqual(self.source.count('runPlanCommand(["image-diagnostic"'), 1)

    def test_user_copy_describes_synthetic_image_and_excludes_screenshots(self):
        self.assertIn("one generated test image", self.source)
        self.assertIn("using the selected ChatGPT plan", self.source)
        self.assertIn("never sends a desktop screenshot", self.source)
        self.assertIn("No check runs on startup, route change, or tool call", self.source)

    def test_result_bound_to_account_model_route_and_expiry_and_cleared_on_changes(self):
        for field in ("client_id", "subject", "model", "route"):
            self.assertIn(f"scope.{field}", self.source)
        self.assertIn("Number(result.expires_at || 0) > Date.now() / 1000", self.source)
        self.assertIn("function onCurrentModelChanged()", self.source)
        self.assertIn("root.invalidatePlanImageDiagnostic()", self.source)
        self.assertIn('result.state === "signed_out"', self.source)
        self.assertIn("clearPlanImageDiagnostic(qsTr(\"Signed out · previous image check cleared\"))", self.source)
        self.assertIn("Image check expired", self.source)


if __name__ == "__main__":
    unittest.main()
