import plistlib
import unittest

from scripts.build_ios_shortcut import TOKEN_PLACEHOLDER, build_shortcut


def fields(parameter):
    return {
        item["WFKey"]["Value"]["string"]: item["WFValue"]
        for item in parameter["Value"]["WFDictionaryFieldValueItems"]
    }


def attachment(token_string):
    return next(iter(token_string["Value"]["attachmentsByRange"].values()))


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.shortcut = build_shortcut()
        self.actions = self.shortcut["WFWorkflowActions"]
        self.params = [action["WFWorkflowActionParameters"] for action in self.actions]

    def test_only_repository_and_branch_are_import_questions(self):
        questions = self.shortcut["WFWorkflowImportQuestions"]
        self.assertEqual([q["ActionIndex"] for q in questions], [0, 1])
        self.assertEqual([q["DefaultValue"] for q in questions], ["OWNER/REPO", "main"])
        for q in questions:
            self.assertIn(q["ParameterKey"], self.params[q["ActionIndex"]])

    def test_authentication_reads_the_personal_copy_without_a_runtime_prompt(self):
        self.assertEqual(self.actions[2]["WFWorkflowActionIdentifier"], "is.workflow.actions.gettext")
        self.assertEqual(self.params[2]["WFTextActionText"], TOKEN_PLACEHOLDER)
        self.assertNotIn("is.workflow.actions.ask", [a["WFWorkflowActionIdentifier"] for a in self.actions])
        request = self.params[3]
        self.assertEqual(request["WFHTTPMethod"], "POST")
        self.assertEqual(request["WFHTTPBodyType"], "JSON")
        url = request["WFURL"]
        self.assertEqual(
            url["Value"]["string"],
            "https://api.github.com/repos/\ufffc/actions/workflows/daily_dj.yml/dispatches",
        )
        self.assertEqual(attachment(url)["OutputUUID"], self.params[0]["UUID"])
        headers = fields(request["WFHTTPHeaders"])
        self.assertEqual(headers["Authorization"]["Value"]["string"], "Bearer \ufffc")
        self.assertEqual(attachment(headers["Authorization"])["OutputUUID"], self.params[2]["UUID"])
        self.assertEqual(headers["X-GitHub-Api-Version"]["Value"]["string"], "2026-03-10")
        body = fields(request["WFJSONValues"])
        self.assertEqual(attachment(body["ref"])["OutputUUID"], self.params[1]["UUID"])
        inputs = fields(body["inputs"]["Value"])
        self.assertIs(inputs["dry_run"]["Value"], False)
        self.assertIs(inputs["force"]["Value"], True)

    def test_response_drives_the_notification_and_alert(self):
        tail = [action["WFWorkflowActionIdentifier"].rsplit(".", 1)[-1] for action in self.actions[3:]]
        self.assertEqual(tail, ["downloadurl", "getvalueforkey", "conditional", "notification",
                                "conditional", "alert", "conditional"])
        self.assertEqual(self.params[4]["WFDictionaryKey"], "workflow_run_id")
        self.assertEqual(self.params[4]["WFInput"]["Value"]["OutputUUID"], self.params[3]["UUID"])
        self.assertEqual(self.params[5]["WFInput"]["Variable"]["Value"]["OutputUUID"], self.params[4]["UUID"])
        branches = [self.params[i] for i in (5, 7, 9)]
        self.assertEqual([branch["WFControlFlowMode"] for branch in branches], [0, 1, 2])
        self.assertEqual(len({branch["GroupingIdentifier"] for branch in branches}), 1)

    def test_binary_plist_round_trips(self):
        data = plistlib.dumps(self.shortcut, fmt=plistlib.FMT_BINARY)
        self.assertEqual(plistlib.loads(data), self.shortcut)


if __name__ == "__main__":
    unittest.main()
