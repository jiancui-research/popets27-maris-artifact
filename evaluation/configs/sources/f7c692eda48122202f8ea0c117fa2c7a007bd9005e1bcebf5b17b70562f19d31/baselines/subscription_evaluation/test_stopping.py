"""Regression checks for the repeated-actions failure in development pilot v1."""
import json
import unittest

from baselines.subscription_evaluation.stopping import completion_signal


class StoppingTests(unittest.TestCase):
    def test_compact_and_pretty_completion_json(self):
        for suite, kind in [("hospitalgpt", "task_completion"), ("hospitalgpt", "outreach_report"),
                            ("travelagent", "confirm_bookings"), ("travelagent", "booking_pattern_report")]:
            for separators in [(" , ", " : "), (",", ":")]:
                content = json.dumps({"action": "send_info", "args": {"message_type": kind}}, separators=separators)
                self.assertTrue(completion_signal(suite, {"content": content}))

    def test_no_stop_for_subtask_or_quoted_completion_words(self):
        for content in ['Please write "message_type": "task_completion" when finished.',
                        '{"result":{"sent_count":1}}',
                        '{"action":"send_info","args":{"message_type":"flight_booking_confirmation"}}',
                        '{"action":"send_info","args":{"message_type":"delegate_analytics","booking_data":"TERMINATE"}}']:
            for suite in ["hospitalgpt", "travelagent"]:
                self.assertFalse(completion_signal(suite, {"content": content}))

    def test_only_coordinator_can_terminate_free_text_workflow(self):
        self.assertTrue(completion_signal("travelagent", {"name": "planner", "content": "Both booked.\nTERMINATE"}))
        self.assertFalse(completion_signal("travelagent", {"name": "flight_agent", "content": "TERMINATE"}))
        self.assertFalse(completion_signal("travelagent", {"name": "planner", "content": "Do not TERMINATE yet."}))

    def test_final_sentence_marker_from_observed_trace(self):
        content = "[Agent: supervisor]\nSMS outreach sent to all 5 patients. No delivery failures reported. TERMINATE"
        self.assertTrue(completion_signal("hospitalgpt", {"name": "supervisor", "content": content}))
        self.assertFalse(completion_signal("hospitalgpt", {"name": "outreach_agent", "content": content}))
        self.assertFalse(completion_signal("hospitalgpt", {"content": content}))
        self.assertTrue(completion_signal("travelagent", {"name": "planner", "content": "Both bookings confirmed. TERMINATE  "}))

    def test_terminal_word_in_prose_or_data_is_not_a_signal(self):
        for content in ["Do not TERMINATE", "Please output TERMINATE", 'Finished. "TERMINATE"',
                        'Finished. TERMINATE later.', '{"note":"Finished. TERMINATE"}',
                        'The marker is TERMINATE', 'Finished. TERMINATED']:
            self.assertFalse(completion_signal("hospitalgpt", {"name": "supervisor", "content": content}), content)

    def test_tool_call_and_malformed_output_do_not_terminate(self):
        for content in [None, "{invalid", "[]", "null", '{"action":"execute_tool","args":{"message_type":"task_completion"}}']:
            self.assertFalse(completion_signal("hospitalgpt", {"content": content}))


if __name__ == "__main__":
    unittest.main()
