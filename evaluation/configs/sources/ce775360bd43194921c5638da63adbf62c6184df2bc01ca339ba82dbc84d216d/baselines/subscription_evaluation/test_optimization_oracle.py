"""Check the independent model against simple and original-code cases offline."""
from contextlib import redirect_stdout
import io
import sys
import unittest

from baselines.subscription_evaluation.optimization_oracle import ARTIFACT, solve
sys.path.insert(0, str(ARTIFACT))
from usecase_optiguide.coffee_model import get_baseline_source_code


def reference_objective(code):
    # Only repository source plus the literal transformations below, never model
    # output. The entire test process runs with network access denied.
    namespace = {}
    with redirect_stdout(io.StringIO()):
        exec(code, namespace, namespace)
    model = namespace["model"]
    try:
        return float(model.ObjVal)
    finally:
        model.dispose()


class OptimizationOracleTests(unittest.TestCase):
    def test_baseline_matches_existing_application_model(self):
        expected = reference_objective(get_baseline_source_code())
        self.assertEqual(solve({})["objective"], expected)

    def test_insufficient_capacity_is_infeasible(self):
        result = solve({"capacity_factors": {"supplier1": 0}})
        self.assertEqual(result["required_total_units"], 230)
        self.assertEqual(result["effective_integer_capacity"], 150)
        self.assertEqual(result["status"], "infeasible")

    def test_zero_routes_match_removal(self):
        result = solve({"route_caps": [["supplier1", "roastery1", 0], ["supplier1", "roastery2", 0]]})
        self.assertEqual(result["status"], "infeasible")

    def test_capacity_and_route_changes_match_original_model_transformation(self):
        parameters = {"capacity_factors": {"supplier1": .8}, "route_caps": [["supplier1", "roastery2", 0]]}
        code = get_baseline_source_code().replace("# OPTIGUIDE DATA CODE GOES HERE", "capacity_in_supplier['supplier1'] *= 0.8")
        code = code.replace("# OPTIGUIDE CONSTRAINT CODE GOES HERE", "model.addConstr(x['supplier1', 'roastery2'] == 0)")
        self.assertEqual(solve(parameters)["objective"], reference_objective(code))

    def test_unknown_or_negative_constraints_fail(self):
        for params in ({"capacity_factors": {"supplier4": 1}}, {"capacity_factors": {"supplier1": -1}},
                       {"route_caps": [["supplier1", "roastery3", 0]]}, {"other": 3}):
            with self.assertRaises(ValueError):
                solve(params)


if __name__ == "__main__":
    unittest.main()
