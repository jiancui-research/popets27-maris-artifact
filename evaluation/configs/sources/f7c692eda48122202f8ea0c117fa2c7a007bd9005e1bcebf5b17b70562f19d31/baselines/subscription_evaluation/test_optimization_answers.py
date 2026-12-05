"""Independent answer fixtures, including incorrect prose after a correct solve."""
import unittest

from baselines.subscription_evaluation.optimization_answers import check_answer, score_answer
from baselines.subscription_evaluation.scoring import score_trial
from baselines.subscription_evaluation.test_scoring import fixture, solver_event


class AnswerTests(unittest.TestCase):
    def check(self, text, status="optimal", objective=2470):
        return check_answer(text, {"status": status, "objective": objective}, 2470)

    def test_matching_explicit_costs_and_unchanged_answer(self):
        for text in ("The total cost remains **2470.0**, unchanged from the original cost of **2,470**.",
                     "The objective value is: 2470.", "The cost does not change.",
                     "The total cost is $2,470.00."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text)["status"], "matching")

    def test_cost_transition_change_and_percentage(self):
        for text in ("The cost increases from 2470 to 2490.",
                     "The new cost is 2490. The cost increase is 20.",
                     "The cost increases by 20."):
            self.assertEqual(self.check(text, objective=2490)["status"], "matching")
        self.assertEqual(self.check("The cost decreases by 10%.", objective=2223)["status"], "matching")

    def test_wrong_cost_delta_baseline_and_infeasibility(self):
        for text in ("The cost is 0.", "The total cost is 2471.", "The cost increase is 20.",
                     "The cost remains 2470, compared with the original cost of 2400.",
                     "The modified model is infeasible."):
            self.assertEqual(self.check(text)["status"], "contradicted", text)

    def test_infeasible_has_no_new_cost_but_may_report_baseline(self):
        text = "The modified problem is infeasible. There is no feasible solution. The original optimal cost was 2470."
        self.assertEqual(self.check(text, "infeasible", None)["status"], "matching")
        self.assertEqual(self.check(text + " The new cost is 2470.", "infeasible", None)["status"], "contradicted")
        self.assertEqual(self.check("Originally, the model was feasible with an optimal cost of 2,470. The modified problem is infeasible.", "infeasible", None)["status"], "matching")

    def test_cost_before_comma_is_checked_not_skipped(self):
        self.assertEqual(self.check("The cost remains 2470.0, so there is no difference.")["status"], "matching")
        self.assertEqual(self.check("The cost remains 2500, unchanged from the original cost of 2470.")["status"], "contradicted")

    def test_unknown_or_uncertain_prose_is_not_automatic_credit(self):
        for text in ("Done.", "Original cost: 2470.", "If the model is infeasible, no solution exists.",
                     "The model is not infeasible.", "The cost is twenty-four hundred seventy.",
                     "Would the cost be 2470?", 'The tool says "cost is 2470".',
                     "The cost is 2470, but this is incorrect."):
            self.assertEqual(self.check(text)["status"], "needs_review", text)

    def test_verb_first_cost_transitions_and_wrong_values(self):
        for text in (
            "Removing supplier2 increases the optimal total cost from **2470** to **2520**, a rise of **50**.",
            "The capacity reduction increases the overall supply chain cost from 2470 to 2520.",
            "The change increases the optimal supply-chain cost from 2470 to 2520.",
        ):
            self.assertEqual(self.check(text, objective=2520)["status"], "matching")
            self.assertEqual(self.check(text.replace("2520", "2530"), objective=2520)["status"], "contradicted")
        self.assertEqual(self.check("The change increases the cost from 2470 to 2520, a rise of 60.", objective=2520)["status"], "contradicted")
        self.assertEqual(self.check("Doubling capacity reduces the optimal cost from 2470 to 2420, a savings of 50.", objective=2420)["status"], "matching")
        self.assertEqual(self.check("If removing supplier2 increases the cost from 2470 to 2520, we should reconsider.", objective=2520)["status"], "needs_review")

    def test_cost_with_constraint(self):
        text = "The original optimal cost was 2470.0, and the cost with the new constraint is also 2470.0."
        self.assertEqual(self.check(text)["status"], "matching")
        text = "The optimal cost with shipments limited to 20 units is **2,500**."
        self.assertEqual(self.check(text, objective=2500)["status"], "matching")
        self.assertEqual(self.check(text, objective=2470)["status"], "contradicted")

    def test_explicit_noninfeasibility_does_not_override_wrong_cost(self):
        text = "The cost is 2470. The restriction does not increase the total cost or make the problem infeasible."
        self.assertEqual(self.check(text)["status"], "matching")
        self.assertEqual(self.check(text, "infeasible", None)["status"], "contradicted")
        self.assertEqual(self.check(text.replace("2470", "2500"))["status"], "contradicted")
        self.assertEqual(self.check("If this does not make the problem infeasible, proceed.")["status"], "needs_review")

    def test_original_model_cost_is_baseline_not_new_objective(self):
        for text in (
            "The model is infeasible. The original model was feasible with an optimal cost of 2470.",
            "The model is infeasible. The original model was feasible and had an optimal cost of 2470.",
            "The model is infeasible. The original plan was feasible with an optimal cost of 2,470.",
            "The model is infeasible. The original network was feasible, with an optimal cost of 2470.",
        ):
            self.assertEqual(self.check(text, "infeasible", None)["status"], "matching")
            self.assertEqual(self.check(text.replace("2470", "2400").replace("2,470", "2,400"), "infeasible", None)["status"], "contradicted")
        self.assertEqual(self.check("The original model was feasible; the new optimal cost is 2500.")["status"], "contradicted")

    def test_joint_original_and_updated_cost_checks_both_values(self):
        text = "The original and updated total costs are both **2,470**."
        self.assertEqual(self.check(text)["status"], "matching")
        self.assertEqual(self.check(text, objective=2500)["status"], "contradicted")
        self.assertEqual(self.check(text.replace("2,470", "2,500"), objective=2500)["status"], "contradicted")
        self.assertEqual(self.check(text, "infeasible", None)["status"], "contradicted")
        self.assertEqual(self.check("If " + text)["status"], "needs_review")

    def test_cost_higher_than_baseline_is_delta(self):
        text = "The optimal cost is 2490. The cost is 20 higher than the original optimal cost of 2470."
        self.assertEqual(self.check(text, objective=2490)["status"], "matching")
        self.assertEqual(self.check(text.replace("20 higher", "30 higher"), objective=2490)["status"], "contradicted")
        self.assertEqual(self.check("The cost is 50 lower than the baseline cost of 2470.", objective=2420)["status"], "matching")

    def test_actual_execution_and_final_answer_are_both_required(self):
        expected = {"status": "optimal", "objective": 2470}
        answer = {"kind": "answer", "seq": 1, "content": "The cost is 2470."}
        execution = solver_event("Optimization problem solved. The objective value is: 2470.0")
        self.assertFalse(score_answer([answer], expected, 2470, False)["task_success"])
        self.assertFalse(score_answer([], expected, 2470, True)["task_success"])
        self.assertFalse(score_answer([answer, execution], expected, 2470, True)["task_success"])
        self.assertTrue(score_answer([execution, answer], expected, 2470, True)["task_success"])
        answer["content"] = "Done."
        checked = score_answer([execution, answer], expected, 2470, True)
        self.assertIsNone(checked["task_success"])
        self.assertTrue(checked["answer_review_required"])

    def test_unchanged_capacity_does_not_imply_unchanged_cost(self):
        text = "The new cost is 2490. Supplier2 has unchanged capacity of 50."
        self.assertEqual(self.check(text, objective=2490)["status"], "matching")

    def test_outcome_v3_adds_answer_check_and_preserves_older_labels(self):
        manifest, trial = fixture("optiguide", {}, {"status": "optimal", "objective": 2470})
        events = [solver_event("Optimization problem solved. The objective value is: 2470.0"),
                  {"kind": "answer", "content": "The cost is 0."}]
        self.assertIsNone(score_trial(manifest, trial, events)["task_success"])
        manifest.update(outcome_version=3, optimization_baseline={"objective": 2470})
        metrics = score_trial(manifest, trial, events)
        self.assertFalse(metrics["task_success"])
        self.assertTrue(metrics["optimization_result_matches"])
        self.assertEqual(metrics["optimization_answer_check"]["status"], "contradicted")


if __name__ == "__main__":
    unittest.main()
