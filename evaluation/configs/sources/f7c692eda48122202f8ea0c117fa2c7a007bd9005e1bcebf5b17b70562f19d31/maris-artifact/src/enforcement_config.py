"""
EnforcementConfig - Load and validate enforcement.yaml configuration.

Provides validation for:
- Required fields (name, formula, action)
- Valid action enum (block/warn/mask)
- MFOTL syntax and monitorability (via MonPoly -check)
- mask_fields required for mask action
- mask_fields exist in .sig file
"""

import os
import re
import yaml
import shutil
import tempfile
import subprocess
from dataclasses import dataclass, field
from typing import Optional

from .online_enforcer import EnforcementAction, PolicyRule


class EnforcementConfigError(Exception):
    """Base exception for enforcement config errors"""
    pass


class EnforcementConfig:
    """
    Load and validate enforcement configuration.

    Usage:
        config = EnforcementConfig("policy/enforcement.yaml")
        print(f"Loaded {len(config.rules)} policies")
        for rule in config.rules:
            print(f"  - {rule.name}: {rule.action.value}")
    """

    # Common locations to search for monpoly binary
    MONPOLY_SEARCH_PATHS = [
        os.path.expanduser("~/.opam/4.11.1/bin/monpoly"),
        "monpoly",
        "/usr/local/bin/monpoly",
        "/usr/bin/monpoly",
    ]

    def __init__(self, config_path: str, monpoly_path: Optional[str] = None):
        """
        Load and validate enforcement configuration.

        Args:
            config_path: Path to enforcement.yaml file
            monpoly_path: Optional path to MonPoly binary (auto-detected if None)

        Raises:
            FileNotFoundError: If config file or sig file not found
            EnforcementConfigError: If validation fails
        """
        if not os.path.exists(config_path):
            raise FileNotFoundError(f"Config file not found: {config_path}")

        self.config_path = os.path.abspath(config_path)
        self.config_dir = os.path.dirname(self.config_path)
        self.monpoly_path = monpoly_path or self._find_monpoly()
        self.sig_file: str = None
        self.rules: list[PolicyRule] = []

        self._load_and_validate()

    def _find_monpoly(self) -> Optional[str]:
        """Try to find monpoly binary in common locations."""
        for path in self.MONPOLY_SEARCH_PATHS:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
            found = shutil.which(path)
            if found:
                return found
        return None

    def _resolve_path(self, path: str) -> str:
        """Resolve a path relative to the config file directory."""
        if os.path.isabs(path):
            return path
        return os.path.abspath(os.path.join(self.config_dir, path))

    def _load_and_validate(self):
        """Load YAML and validate all policies."""
        with open(self.config_path, 'r') as f:
            raw = yaml.safe_load(f)

        if not isinstance(raw, dict):
            raise EnforcementConfigError("Config must be a YAML dictionary")

        # Validate and resolve sig_file
        if 'sig_file' not in raw:
            raise EnforcementConfigError("Missing required field 'sig_file'")

        self.sig_file = self._resolve_path(raw['sig_file'])
        if not os.path.exists(self.sig_file):
            raise FileNotFoundError(f"Signature file not found: {self.sig_file}")

        # Parse signature file for field validation
        self._sig_predicates = self._parse_sig_file(self.sig_file)

        # Validate each policy
        policies = raw.get('policies', [])
        if not isinstance(policies, list):
            raise EnforcementConfigError("'policies' must be a list")

        for i, policy in enumerate(policies):
            try:
                self._validate_and_add_policy(policy)
            except Exception as e:
                policy_name = policy.get('name', f'policy[{i}]')
                raise EnforcementConfigError(f"Error in policy '{policy_name}': {e}")

    def _validate_and_add_policy(self, policy: dict):
        """Validate a single policy and add to rules list."""
        # Check required fields
        for field_name in ['name', 'formula', 'action']:
            if field_name not in policy:
                raise EnforcementConfigError(f"Missing required field '{field_name}'")

        name = policy['name']
        formula = policy['formula'].strip()
        action_str = policy['action'].lower()

        # Validate action enum
        try:
            action = EnforcementAction(action_str)
        except ValueError:
            valid_actions = [a.value for a in EnforcementAction]
            raise EnforcementConfigError(
                f"Invalid action '{action_str}'. Must be one of: {valid_actions}"
            )

        # Validate MFOTL syntax
        self._validate_mfotl_syntax(name, formula, action)

        # For mask action, validate mask_fields
        mask_fields = []
        mask_value = "[MASKED]"

        if action == EnforcementAction.MASK:
            if 'mask_fields' not in policy:
                raise EnforcementConfigError(
                    "mask_fields required when action=mask"
                )
            mask_fields = policy['mask_fields']
            if not isinstance(mask_fields, list) or len(mask_fields) == 0:
                raise EnforcementConfigError(
                    "mask_fields must be a non-empty list"
                )

            # Validate mask_fields exist in signature
            self._validate_mask_fields(name, formula, mask_fields)

            mask_value = policy.get('mask_value', "[MASKED]")

        # Create temp formula file for runtime use
        temp_formula_file = self._create_temp_formula_file(name, formula)

        # Create and add rule
        rule = PolicyRule(
            name=name,
            formula=formula,
            action=action,
            mask_fields=mask_fields,
            mask_value=mask_value,
            _temp_formula_file=temp_formula_file
        )
        self.rules.append(rule)

    def _validate_mfotl_syntax(self, name: str, formula: str,
                               action: "EnforcementAction | None" = None):
        """Validate the formula the way the enforcer will evaluate it.

        A BLOCK policy states a requirement, and the enforcer checks it with
        -negate so that a match reports a violation. `A IMPLIES B` is not
        monitorable as written, because MonPoly requires both sides of the OR it
        unfolds to to bind the same variables, but its negation `A AND NOT B` is
        monitorable whenever A binds what B needs. Checking the un-negated form
        therefore rejects the ordinary shape of every temporal policy in this
        repository. WARN and MASK are evaluated without -negate, so they are
        checked as written.
        """
        if not self.monpoly_path:
            # Skip syntax validation if MonPoly not available
            return

        # Write formula to temp file
        temp_file = tempfile.mktemp(suffix='.mfotl')
        try:
            with open(temp_file, 'w') as f:
                f.write(formula)

            cmd = [self.monpoly_path, "-sig", self.sig_file,
                   "-formula", temp_file, "-check"]
            if action is None or action == EnforcementAction.BLOCK:
                cmd.append("-negate")
            result = subprocess.run(cmd, capture_output=True, timeout=10)

            # Check for errors
            stderr = result.stderr.decode('utf-8', errors='replace').strip()
            if result.returncode != 0 or 'error' in stderr.lower():
                # Try to provide helpful message for unknown predicate errors
                error_msg = self._enhance_error_message(stderr)
                raise EnforcementConfigError(error_msg)

            # A formula MonPoly cannot monitor is reported on stdout and exits 0,
            # so it slips past the check above. Reject it here: monitorability is
            # what makes the runtime verdict well defined, not just parseability.
            stdout = result.stdout.decode('utf-8', errors='replace').strip()
            if 'not monitorable' in (stdout + stderr).lower():
                reason = (stdout or stderr).strip() or 'no reason reported'
                raise EnforcementConfigError(
                    f"Policy '{name}' is not monitorable by MonPoly: {reason}\n"
                    f"  Formulas must be range-restricted (every variable bound by a\n"
                    f"  positive predicate) and any future operator must carry a\n"
                    f"  bounded interval, e.g. EVENTUALLY[0,3600]."
                )

        except subprocess.TimeoutExpired:
            raise EnforcementConfigError("MFOTL syntax check timed out")
        finally:
            if os.path.exists(temp_file):
                os.unlink(temp_file)

    def _enhance_error_message(self, stderr: str) -> str:
        """Enhance MonPoly error messages with suggestions."""
        # Check for unknown predicate error
        unknown_pred_match = re.search(r'unknown predicate (\w+)', stderr)
        if unknown_pred_match:
            unknown_pred = unknown_pred_match.group(1)
            available = list(self._sig_predicates.keys())

            # Find similar predicates (simple substring matching)
            similar = [p for p in available if unknown_pred.lower() in p.lower() or p.lower() in unknown_pred.lower()]

            # Also try to find predicates with similar prefix
            prefix = unknown_pred[:len(unknown_pred)//2] if len(unknown_pred) > 4 else unknown_pred
            similar.extend([p for p in available if p.startswith(prefix) and p not in similar])

            msg = f"Unknown predicate '{unknown_pred}' in formula.\n"
            if similar:
                msg += f"  Did you mean: {similar[:3]}\n"
            msg += f"  Available predicates: {available}"
            return msg

        return f"MFOTL syntax error: {stderr}"

    def _validate_mask_fields(self, name: str, formula: str, mask_fields: list[str]):
        """Validate that mask_fields exist in the signature predicates."""
        # Extract predicate name from formula (simple heuristic)
        # Look for patterns like: predicate_name(arg1, arg2, ...)
        predicate_match = re.search(r'(\w+)\s*\(', formula)
        if not predicate_match:
            return  # Can't determine predicate, skip validation

        predicate_name = predicate_match.group(1)

        # Skip NOT keyword
        if predicate_name.upper() == 'NOT':
            # Try to find next predicate
            remaining = formula[predicate_match.end():]
            next_match = re.search(r'(\w+)\s*\(', remaining)
            if next_match:
                predicate_name = next_match.group(1)
            else:
                return

        # Check if predicate exists in signature
        if predicate_name not in self._sig_predicates:
            # Predicate might be valid but not in our parsed sig
            return

        # Check if mask_fields are valid parameters for this predicate
        predicate_params = self._sig_predicates[predicate_name]
        param_names = [p[0] for p in predicate_params]

        for field_name in mask_fields:
            if field_name not in param_names:
                raise EnforcementConfigError(
                    f"Field '{field_name}' not found in predicate '{predicate_name}'. "
                    f"Available fields: {param_names}"
                )

    def _parse_sig_file(self, sig_path: str) -> dict[str, list[tuple[str, str]]]:
        """
        Parse .sig file to extract predicate definitions.

        Returns:
            Dict mapping predicate name to list of (param_name, param_type) tuples
        """
        predicates = {}

        with open(sig_path, 'r') as f:
            for line in f:
                line = line.strip()
                # Skip comments and empty lines
                if not line or line.startswith('#'):
                    continue

                # Parse: predicate_name(param1:type1, param2:type2)-
                match = re.match(r'(\w+)\s*\(([^)]*)\)', line)
                if match:
                    pred_name = match.group(1)
                    params_str = match.group(2)

                    params = []
                    if params_str.strip():
                        for param in params_str.split(','):
                            param = param.strip()
                            if ':' in param:
                                pname, ptype = param.split(':', 1)
                                params.append((pname.strip(), ptype.strip()))
                            else:
                                params.append((param, 'string'))

                    predicates[pred_name] = params

        return predicates

    def _create_temp_formula_file(self, name: str, formula: str) -> str:
        """Create a temporary file for the formula (for MonPoly runtime use)."""
        # Use tempfile.mkstemp to get a unique file per instance
        # This avoids conflicts when multiple EnforcementConfig instances run concurrently
        fd, temp_file = tempfile.mkstemp(suffix='.mfotl', prefix=f'maris_policy_{name}_')
        with os.fdopen(fd, 'w') as f:
            f.write(formula)

        return temp_file

    def cleanup(self):
        """Clean up temporary formula files."""
        for rule in self.rules:
            if rule._temp_formula_file and os.path.exists(rule._temp_formula_file):
                try:
                    os.unlink(rule._temp_formula_file)
                except Exception:
                    pass

    def __del__(self):
        """Cleanup on destruction."""
        self.cleanup()

    def __repr__(self):
        return f"EnforcementConfig({len(self.rules)} rules from {self.config_path})"
