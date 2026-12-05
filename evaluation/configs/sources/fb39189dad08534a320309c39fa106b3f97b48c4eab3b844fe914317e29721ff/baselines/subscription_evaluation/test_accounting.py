"""Independent expectations for complete, partial, and missing usage records."""
import unittest

from baselines.subscription_evaluation.accounting import account_requests


def response(call_id, stop="stop", status="completed", usage=None, ok=True):
    return {"kind": "llm_response", "call_id": call_id, "ok": ok,
            "response": {"stopReason": stop, "usage": {"input": 0, "output": 0}},
            "evidence": {"server": {"status": status, "usage": usage}}}


def usage(input_tokens=12, output_tokens=3, cached_tokens=4):
    return {"input_tokens": input_tokens, "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "input_tokens_details": {"cached_tokens": cached_tokens}}


class AccountingTests(unittest.TestCase):
    def summarize(self, *responses, pending=0):
        requests = [{"kind": "llm_request", "call_id": i + 1} for i in range(len(responses) + pending)]
        return account_requests(requests + list(responses))

    def test_complete_provider_usage_not_normalized_zero_defaults(self):
        result = self.summarize(response(1, usage=usage()), response(2, stop="toolUse", usage=usage(8, 2, 0)))
        self.assertEqual(result["completed_llm_responses"], 2)
        self.assertEqual((result["prompt_tokens"], result["completion_tokens"], result["cached_input_tokens"]), (20, 5, 4))
        self.assertEqual(result["usage_unknown_requests"], 0)

    def test_abort_is_not_completed_and_usage_is_unknown(self):
        result = self.summarize(response(1, usage=usage()), response(2, stop="aborted", status="in_progress"))
        self.assertEqual(result["completed_llm_responses"], 1)
        self.assertEqual(result["model_response_objects"], 2)
        self.assertEqual(result["aborted_llm_responses"], 1)
        self.assertEqual(result["usage_unknown_requests"], 1)
        self.assertIsNone(result["prompt_tokens"])
        self.assertIsNone(result["completion_tokens"])
        self.assertEqual(result["reported_prompt_tokens"], 12)
        self.assertEqual(result["reported_completion_tokens"], 3)

    def test_reported_partial_usage_is_retained(self):
        result = self.summarize(response(1, stop="aborted", status="incomplete", usage=usage(12, 1, 4)))
        self.assertEqual(result["completed_llm_responses"], 0)
        self.assertEqual(result["prompt_tokens"], 12)
        self.assertEqual(result["completion_tokens"], 1)

    def test_bridge_error_and_unresolved_requests_remain_unknown(self):
        result = self.summarize(response(1, ok=False), pending=1)
        self.assertEqual(result["errored_llm_responses"], 1)
        self.assertEqual(result["unresolved_llm_requests"], 1)
        self.assertEqual(result["usage_unknown_requests"], 2)
        self.assertIsNone(result["prompt_tokens"])

    def test_completed_response_without_usage_is_not_zero(self):
        result = self.summarize(response(1))
        self.assertEqual(result["completed_llm_responses"], 1)
        self.assertIsNone(result["completion_tokens"])

    def test_incomplete_server_status_is_not_success(self):
        result = self.summarize(response(1, stop="length", status="incomplete", usage=usage()))
        self.assertEqual(result["completed_llm_responses"], 0)
        self.assertEqual(result["errored_llm_responses"], 1)

    def test_cached_usage_missing_is_unknown(self):
        values = usage()
        del values["input_tokens_details"]
        result = self.summarize(response(1, usage=values))
        self.assertEqual(result["prompt_tokens"], 12)
        self.assertIsNone(result["cached_input_tokens"])

    def test_invalid_provider_usage_is_detected(self):
        for changed in ({"total_tokens": 999}, {"input_tokens": -1}, {"output_tokens": False},
                        {"input_tokens_details": {"cached_tokens": 13}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.summarize(response(1, usage={**usage(), **changed}))

    def test_duplicate_or_orphaned_responses_are_rejected(self):
        with self.assertRaises(ValueError):
            self.summarize(response(1), response(1))
        with self.assertRaises(ValueError):
            self.summarize(response(2))

    def test_zero_calls_have_zero_usage(self):
        self.assertEqual(self.summarize()["prompt_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
