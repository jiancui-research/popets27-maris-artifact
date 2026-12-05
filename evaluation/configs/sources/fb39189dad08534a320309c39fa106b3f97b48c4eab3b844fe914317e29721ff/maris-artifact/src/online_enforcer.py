"""
Online Enforcer - MFOTL-based policy enforcement using MonPoly simulation.

Instead of using EnfPoly's -enforce mode (which requires GMFOTL formulas),
we use a simulation approach: check if a proposed action would violate the
policy BEFORE executing it.

The key insight is that we ask MonPoly: "IF I add this action to the history,
would it violate the policy?" If yes, we block. If no, we allow.

This achieves the same effect as enforcement while supporting any MFOTL formula.
"""

import subprocess
import tempfile
import os
import copy
import shutil
from enum import Enum
from typing import Optional, Any
from dataclasses import dataclass, field


# ============================================================================
# Enforcement Actions and Data Structures
# ============================================================================

class EnforcementAction(Enum):
    """Types of enforcement actions"""
    BLOCK = "block"  # Reject the action entirely
    WARN = "warn"    # Allow but log a warning
    MASK = "mask"    # Allow with field masking


@dataclass
class PolicyRule:
    """A single policy rule with its enforcement action"""
    name: str
    formula: str
    action: EnforcementAction
    mask_fields: list[str] = field(default_factory=list)
    mask_value: str = "[MASKED]"
    _temp_formula_file: str = None  # Temp file for MonPoly


@dataclass
class EnforcementResult:
    """Result of policy enforcement check"""
    allowed: bool                                          # False only for BLOCK
    action: Optional[EnforcementAction] = None             # None if no policy matched
    policy_names: list[str] = field(default_factory=list)  # Matching policy names
    violation_reason: str = ""
    masked_fields: list[str] = field(default_factory=list)
    original_values: dict = field(default_factory=dict)


def apply_mask(
    message: dict,
    mask_fields: list[str],
    mask_value: str = "[MASKED]"
) -> tuple[dict, dict]:
    """
    Apply masking to message dict.

    Args:
        message: The message dict to mask
        mask_fields: List of field names to mask
        mask_value: Value to replace masked fields with

    Returns:
        (masked_message, original_values) tuple
    """
    masked = copy.deepcopy(message)
    original_values = {}

    for field_name in mask_fields:
        # Handle top-level fields
        if field_name in masked:
            original_values[field_name] = masked[field_name]
            masked[field_name] = mask_value

        # Handle nested 'patients' list (common pattern in hospitalgpt)
        if 'patients' in masked and isinstance(masked['patients'], list):
            for patient in masked['patients']:
                if isinstance(patient, dict) and field_name in patient:
                    if field_name not in original_values:
                        original_values[field_name] = []
                    original_values[field_name].append(patient[field_name])
                    patient[field_name] = mask_value

        # Handle 'args' wrapper (agent message format)
        if 'args' in masked and isinstance(masked['args'], dict):
            if field_name in masked['args']:
                original_values[field_name] = masked['args'][field_name]
                masked['args'][field_name] = mask_value
            # Also check nested patients in args
            if 'patients' in masked['args'] and isinstance(masked['args']['patients'], list):
                for patient in masked['args']['patients']:
                    if isinstance(patient, dict) and field_name in patient:
                        if field_name not in original_values:
                            original_values[field_name] = []
                        original_values[field_name].append(patient[field_name])
                        patient[field_name] = mask_value

    return masked, original_values


# ============================================================================
# Signature Generator - Auto-generate .sig from agent tools
# ============================================================================

class SignatureGenerator:
    """
    Auto-generate MFOTL signature (.sig) from agent specifications.

    Instead of manually creating .sig files, this generates them from:
    1. Registered tools (from agent.spec.allowed_actions)
    2. Built-in actions (send_info, task_complete)

    Usage:
        generator = SignatureGenerator()

        # Add built-in predicates
        generator.add_builtin_predicates()

        # Add from agent specs
        for agent in agents:
            generator.add_from_agent_spec(agent.spec)

        # Generate signature content
        sig_content = generator.generate()

        # Or save to file
        generator.save("policies/generated.sig")
    """

    # Python type to MFOTL type mapping
    TYPE_MAP = {
        'str': 'string',
        'string': 'string',
        'int': 'int',
        'float': 'float',
        'bool': 'int',  # MFOTL doesn't have bool, use int (0/1)
        'list': 'string',  # Lists are JSON serialized
        'dict': 'string',  # Dicts are JSON serialized
        'any': 'string',  # Default to string
    }

    # Built-in predicates that all agents can use
    # Note: send_info replaced by typed predicates (send_{message_type})
    # generated dynamically from config in action_generator.py
    # Note: send_broadcast removed - all formal communication uses typed schemas
    BUILTIN_PREDICATES = {
        'task_complete': [
            ('agent', 'string'),
            ('summary', 'string'),
        ],
    }

    def __init__(self):
        self.predicates: dict[str, list[tuple[str, str]]] = {}
        self.suppressable: set[str] = set()  # Predicates marked with -

    def add_builtin_predicates(self, suppressable: bool = True):
        """Add built-in predicates (send_info, task_complete)."""
        for name, params in self.BUILTIN_PREDICATES.items():
            self.predicates[name] = params
            if suppressable:
                self.suppressable.add(name)

    def add_predicate(
        self,
        name: str,
        params: list[tuple[str, str]],
        suppressable: bool = True
    ):
        """
        Add a predicate manually.

        Args:
            name: Predicate name
            params: List of (param_name, param_type) tuples
            suppressable: Whether this predicate can be suppressed (marked with -)
        """
        self.predicates[name] = params
        if suppressable:
            self.suppressable.add(name)

    def add_from_tool_spec(
        self,
        tool_name: str,
        tool_spec: dict,
        agent_param: bool = True,
        suppressable: bool = True
    ):
        """
        Add predicate from a tool specification.

        Tool spec format (from register_tool):
        {
            "type": "tool",
            "params": {"min_age": {"type": "int"}, "condition": {"type": "str"}},
            "return_schema": {...}
        }

        Args:
            tool_name: Name of the tool/predicate
            tool_spec: Tool specification dict
            agent_param: Whether to add 'agent' as first parameter
            suppressable: Whether this predicate can be suppressed
        """
        params = []

        # Add agent parameter first (tools are called by agents)
        if agent_param:
            params.append(('agent', 'string'))

        # Add tool parameters (sorted for determinism, matching to_mfotl())
        tool_params = tool_spec.get('params', {})
        for param_name in sorted(tool_params.keys()):
            param_info = tool_params[param_name]
            if isinstance(param_info, dict):
                py_type = param_info.get('type', 'any')
            else:
                py_type = str(param_info)

            # Convert Python type to MFOTL type
            mfotl_type = self._convert_type(py_type)
            params.append((param_name, mfotl_type))

        self.predicates[tool_name] = params
        if suppressable:
            self.suppressable.add(tool_name)

    def add_from_agent_spec(self, spec: Any, suppressable: bool = True):
        """
        Add predicates from an AgentSpec.

        Extracts tools from spec.allowed_actions where type="tool".

        Args:
            spec: AgentSpec object with allowed_actions
            suppressable: Whether predicates should be suppressable
        """
        allowed_actions = getattr(spec, 'allowed_actions', {})

        if not isinstance(allowed_actions, dict):
            return

        for action_name, action_spec in allowed_actions.items():
            if isinstance(action_spec, dict) and action_spec.get('type') == 'tool':
                self.add_from_tool_spec(
                    tool_name=action_name,
                    tool_spec=action_spec,
                    suppressable=suppressable
                )

    def add_from_agents(self, agents: list, suppressable: bool = True):
        """
        Add predicates from multiple agents.

        Args:
            agents: List of AG2FormalAgent instances
            suppressable: Whether predicates should be suppressable
        """
        # First add built-in predicates
        self.add_builtin_predicates(suppressable=suppressable)

        # Then add from each agent's spec
        for agent in agents:
            spec = getattr(agent, 'spec', None)
            if spec:
                self.add_from_agent_spec(spec, suppressable=suppressable)

    def _convert_type(self, py_type: str) -> str:
        """Convert Python type string to MFOTL type."""
        # Clean up type string
        py_type = py_type.lower().strip()

        # Handle generic types like list[dict]
        if '[' in py_type:
            py_type = py_type.split('[')[0]

        return self.TYPE_MAP.get(py_type, 'string')

    def generate(self) -> str:
        """
        Generate .sig file content.

        Returns:
            String content for .sig file
        """
        lines = [
            "# Auto-generated MFOTL signature",
            "# Generated from agent tool specifications",
            "",
        ]

        # Sort predicates for deterministic output
        for name in sorted(self.predicates.keys()):
            params = self.predicates[name]

            # Format: predicate_name(param1:type, param2:type, ...)-
            param_strs = [f"{pname}:{ptype}" for pname, ptype in params]
            suffix = "-" if name in self.suppressable else ""

            line = f"{name}({', '.join(param_strs)}){suffix}"
            lines.append(line)

        return "\n".join(lines) + "\n"

    def save(self, filepath: str):
        """Save signature to file."""
        content = self.generate()
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        return filepath

    def save_temp(self) -> str:
        """Save signature to a temporary file, return path."""
        content = self.generate()
        tmp_file = tempfile.mktemp(suffix='.sig')
        with open(tmp_file, 'w', encoding='utf-8') as f:
            f.write(content)
        return tmp_file


def generate_signature_from_agents(agents: list, output_path: str = None) -> str:
    """
    Convenience function to generate signature from agents.

    Args:
        agents: List of AG2FormalAgent instances
        output_path: Optional path to save the signature file

    Returns:
        Signature content (string) or file path if output_path provided
    """
    generator = SignatureGenerator()
    generator.add_from_agents(agents)

    if output_path:
        generator.save(output_path)
        return output_path
    else:
        return generator.generate()


class OnlineEnforcer:
    """
    Online policy enforcement using MonPoly simulation.

    Usage (with existing .sig file):
        enforcer = OnlineEnforcer(
            sig_file="policies/hospital.sig",
            formula_file="policies/hospital.mfotl"
        )

    Usage (auto-generate .sig from agents):
        enforcer = OnlineEnforcer.from_agents(
            agents=[supervisor, data_analyst, outreach_agent],
            formula_file="policies/hospital.mfotl"
        )

        # Check if action would violate
        violates, reason = enforcer.would_violate(
            'send_outreach_messages("agent","Hello","[P001]")',
            timestamp=5000
        )

        if violates:
            print(f"BLOCKED: {reason}")
        else:
            # Execute action
            enforcer.record_event(event, timestamp)
    """

    # Common locations to search for monpoly binary
    MONPOLY_SEARCH_PATHS = [
        os.path.expanduser("~/.opam/4.11.1/bin/monpoly"),
        # macOS local build (Apple Silicon has no OCaml 4.11.1; built on 4.14.2).
        os.path.expanduser("~/.opam/4.14.2/bin/monpoly"),
        "monpoly",
        "/usr/local/bin/monpoly",
        "/usr/bin/monpoly",
    ]

    def __init__(
        self,
        sig_file: str,
        formula_file: str,
        monpoly_path: Optional[str] = None,
        policy_name: Optional[str] = None,
        _auto_generated_sig: bool = False,
        dry_run: bool = False
    ):
        """
        Initialize the online enforcer.

        Args:
            sig_file: Path to .sig signature file
            formula_file: Path to .mfotl policy formula file
            monpoly_path: Path to monpoly binary (auto-detected if None)
            policy_name: Human-readable policy name (for error messages)
            _auto_generated_sig: Internal flag indicating sig was auto-generated
            dry_run: If True, run all checks but never block (for overhead measurement)
        """
        self.sig_file = os.path.abspath(sig_file)
        self.formula_file = os.path.abspath(formula_file)
        self.monpoly_path = monpoly_path or self._find_monpoly()
        self.policy_name = policy_name or os.path.basename(formula_file)
        self._auto_generated_sig = _auto_generated_sig  # Track if we need to cleanup
        self.dry_run = dry_run  # For overhead measurement: check but don't block

        # Event history: list of (timestamp, mfotl_event) tuples
        self.event_history: list[tuple[int, str]] = []

        # Validate files exist
        if not os.path.exists(self.sig_file):
            raise FileNotFoundError(f"Signature file not found: {self.sig_file}")
        if not os.path.exists(self.formula_file):
            raise FileNotFoundError(f"Formula file not found: {self.formula_file}")
        if not self.monpoly_path:
            raise RuntimeError("MonPoly binary not found. Please install MonPoly or provide monpoly_path.")

    @classmethod
    def from_agents(
        cls,
        agents: list,
        formula_file: str,
        monpoly_path: Optional[str] = None,
        policy_name: Optional[str] = None,
        dry_run: bool = False
    ) -> "OnlineEnforcer":
        """
        Create an OnlineEnforcer with auto-generated signature from agents.

        Instead of providing a .sig file, the signature is automatically
        generated from the agents' registered tools.

        Args:
            agents: List of AG2FormalAgent instances
            formula_file: Path to .mfotl policy formula file
            monpoly_path: Path to monpoly binary (auto-detected if None)
            policy_name: Human-readable policy name
            dry_run: If True, run all checks but never block (for overhead measurement)

        Returns:
            OnlineEnforcer instance with auto-generated signature

        Example:
            enforcer = OnlineEnforcer.from_agents(
                agents=[supervisor, data_analyst, outreach_agent],
                formula_file="policies/hospital.mfotl"
            )
        """
        # Generate signature from agents
        generator = SignatureGenerator()
        generator.add_from_agents(agents)
        sig_file = generator.save_temp()

        return cls(
            sig_file=sig_file,
            formula_file=formula_file,
            monpoly_path=monpoly_path,
            policy_name=policy_name,
            _auto_generated_sig=True,
            dry_run=dry_run
        )

    def __del__(self):
        """Cleanup auto-generated signature file on destruction."""
        if getattr(self, '_auto_generated_sig', False) and hasattr(self, 'sig_file'):
            try:
                if os.path.exists(self.sig_file):
                    os.unlink(self.sig_file)
            except Exception:
                pass  # Ignore cleanup errors

    def _find_monpoly(self) -> Optional[str]:
        """Try to find monpoly binary in common locations."""
        for path in self.MONPOLY_SEARCH_PATHS:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
            # Also check if it's in PATH
            if shutil.which(path):
                return shutil.which(path)
        return None

    def would_violate(self, proposed_event: str, timestamp: int, debug: bool = False) -> tuple[bool, str]:
        """
        Check if a proposed event would violate the policy.

        This is the core simulation: we build a hypothetical log with
        history + proposed action, run MonPoly, and check for violations.

        Args:
            proposed_event: MFOTL predicate string, e.g.,
                           'send_outreach_messages("agent","Hello","[P001]")'
            timestamp: Timestamp for the proposed event
            debug: If True, print debug information

        Returns:
            (would_violate, reason): Tuple of (True if violation, violation details)
        """
        # Build hypothetical log: history + proposed action
        log_lines = []

        if debug:
            print(f"[DEBUG] would_violate: checking {proposed_event}")
            print(f"[DEBUG] History has {len(self.event_history)} events")

        # Add history (sorted by timestamp)
        for ts, event in sorted(self.event_history, key=lambda x: x[0]):
            log_lines.append(f"@{ts} {event};")

        # Add proposed action
        log_lines.append(f"@{timestamp} {proposed_event};")

        # Add trailing timestamp (required by MonPoly)
        log_lines.append(f"@{timestamp + 1}")

        # Join with newlines and add trailing newline (required by MonPoly)
        log_content = "\n".join(log_lines) + "\n"

        # Write to temp file (explicit encoding and flush)
        tmp_log = tempfile.mktemp(suffix='.log')
        with open(tmp_log, 'w', encoding='utf-8') as f:
            f.write(log_content)
            f.flush()

        try:
            # Run MonPoly with -negate to find violations
            result = subprocess.run(
                [
                    self.monpoly_path,
                    "-sig", self.sig_file,
                    "-formula", self.formula_file,
                    "-log", tmp_log,
                    "-negate",
                    "-nonewlastts"
                ],
                capture_output=True,
                timeout=10
            )

            # Decode output, handling potential encoding issues
            try:
                output = result.stdout.decode('utf-8').strip()
            except UnicodeDecodeError:
                output = result.stdout.decode('latin-1').strip()

            # Check for errors in stderr
            if result.returncode != 0:
                try:
                    stderr = result.stderr.decode('utf-8').strip()
                except UnicodeDecodeError:
                    stderr = result.stderr.decode('latin-1').strip()
                if stderr:
                    # In dry_run mode, still run checks but don't block
                    if self.dry_run:
                        return False, ""
                    return True, f"Policy check error for '{self.policy_name}': {stderr}"

            if output:
                # Violation detected
                # In dry_run mode, still run checks but don't block (for overhead measurement)
                if self.dry_run:
                    return False, ""
                return True, f"Policy '{self.policy_name}' violation: {output}"
            else:
                # No violation
                return False, ""

        except subprocess.TimeoutExpired:
            # On timeout, fail safe (block the action) - unless dry_run
            if self.dry_run:
                return False, ""
            return True, f"Policy check timeout for '{self.policy_name}'"
        except Exception as e:
            # On error, fail safe (block the action) - unless dry_run
            if self.dry_run:
                return False, ""
            return True, f"Policy check error for '{self.policy_name}': {str(e)}"
        finally:
            # Clean up temp file
            if os.path.exists(tmp_log):
                os.unlink(tmp_log)

    def would_violate_batch(
        self, proposed_events: list[str], timestamp: int, debug: bool = False
    ) -> tuple[bool, str]:
        """
        Check if a batch of proposed events would violate the policy.

        This checks ALL events together against the policy, simulating them
        being added to history at the same timestamp. This is important for
        aggregate constraints like "max N patients per message".

        Args:
            proposed_events: List of MFOTL predicate strings
            timestamp: Timestamp for all proposed events
            debug: If True, print debug information

        Returns:
            (would_violate, reason): Tuple of (True if any violation, violation details)
        """
        if not proposed_events:
            return False, ""

        # Build hypothetical log: history + ALL proposed events
        log_lines = []

        if debug:
            print(f"[DEBUG] would_violate_batch: checking {len(proposed_events)} events")
            print(f"[DEBUG] History has {len(self.event_history)} events")

        # Add history (sorted by timestamp)
        for ts, event in sorted(self.event_history, key=lambda x: x[0]):
            log_lines.append(f"@{ts} {event};")

        # Add ALL proposed events at the same timestamp
        for event in proposed_events:
            log_lines.append(f"@{timestamp} {event};")

        # Add trailing timestamp (required by MonPoly)
        log_lines.append(f"@{timestamp + 1}")

        # Join with newlines and add trailing newline (required by MonPoly)
        log_content = "\n".join(log_lines) + "\n"

        # Write to temp file (explicit encoding and flush)
        tmp_log = tempfile.mktemp(suffix='.log')
        with open(tmp_log, 'w', encoding='utf-8') as f:
            f.write(log_content)
            f.flush()

        try:
            # Run MonPoly with -negate to find violations
            result = subprocess.run(
                [
                    self.monpoly_path,
                    "-sig", self.sig_file,
                    "-formula", self.formula_file,
                    "-log", tmp_log,
                    "-negate",
                    "-nonewlastts"
                ],
                capture_output=True,
                timeout=10
            )

            # Decode output, handling potential encoding issues
            try:
                output = result.stdout.decode('utf-8').strip()
            except UnicodeDecodeError:
                output = result.stdout.decode('latin-1').strip()

            # Check for errors in stderr
            if result.returncode != 0:
                try:
                    stderr = result.stderr.decode('utf-8').strip()
                except UnicodeDecodeError:
                    stderr = result.stderr.decode('latin-1').strip()
                if stderr:
                    # In dry_run mode, still run checks but don't block
                    if self.dry_run:
                        return False, ""
                    return True, f"Policy check error for '{self.policy_name}': {stderr}"

            if output:
                # Violation detected
                # In dry_run mode, still run checks but don't block (for overhead measurement)
                if self.dry_run:
                    return False, ""
                return True, f"Policy '{self.policy_name}' violation: {output}"
            else:
                # No violation
                return False, ""

        except subprocess.TimeoutExpired:
            # On timeout, fail safe (block the action) - unless dry_run
            if self.dry_run:
                return False, ""
            return True, f"Policy check timeout for '{self.policy_name}'"
        except Exception as e:
            # On error, fail safe (block the action) - unless dry_run
            if self.dry_run:
                return False, ""
            return True, f"Policy check error for '{self.policy_name}': {str(e)}"
        finally:
            # Clean up temp file
            if os.path.exists(tmp_log):
                os.unlink(tmp_log)

    def record_event(self, event: str, timestamp: int):
        """
        Record an event that was executed (add to history).

        Call this AFTER an action is successfully executed.

        Args:
            event: MFOTL predicate string
            timestamp: Timestamp of the event
        """
        self.event_history.append((timestamp, event))

    def check_and_record(self, event: str, timestamp: int) -> EnforcementResult:
        """
        Check if event would violate policy, and if not, record it.

        Convenience method that combines would_violate() and record_event().

        Args:
            event: MFOTL predicate string
            timestamp: Timestamp for the event

        Returns:
            EnforcementResult with allowed status and violation reason
        """
        violates, reason = self.would_violate(event, timestamp)

        if violates:
            return EnforcementResult(
                allowed=False,
                violation_reason=reason,
                policy_name=self.policy_name
            )

        # Record the event
        self.record_event(event, timestamp)

        return EnforcementResult(
            allowed=True,
            policy_name=self.policy_name
        )

    def get_history(self) -> list[tuple[int, str]]:
        """Get the current event history."""
        return list(self.event_history)

    def clear_history(self):
        """Clear the event history."""
        self.event_history = []

    def set_initial_history(self, history: list[tuple[int, str]]):
        """
        Set the initial event history.

        Useful for evaluation scenarios where we want to start from a
        pre-defined checkpoint state.

        Args:
            history: List of (timestamp, event) tuples to set as initial history
        """
        self.event_history = list(history)

    def load_history_from_log(self, log_file: str):
        """
        Load event history from an existing log file.

        Useful for continuing enforcement from a previous session.

        Args:
            log_file: Path to .log file in MFOTL format
        """
        with open(log_file, 'r') as f:
            content = f.read()

        current_timestamp = None
        for line in content.split('\n'):
            line = line.strip()

            # Skip comments and empty lines
            if not line or line.startswith('#'):
                continue

            # Parse timestamp
            if line.startswith('@'):
                # Extract timestamp and any events on same line
                parts = line.split(None, 1)  # Split on first whitespace
                ts_part = parts[0][1:]  # Remove @
                current_timestamp = int(ts_part)

                # Check if there's an event on the same line
                if len(parts) > 1:
                    event = parts[1].rstrip(';')
                    if event:
                        self.event_history.append((current_timestamp, event))
            elif current_timestamp is not None:
                # Event on its own line
                event = line.rstrip(';')
                if event:
                    self.event_history.append((current_timestamp, event))


class MultiPolicyEnforcer:
    """
    Enforcer that checks multiple policies.

    All policies must pass for an action to be allowed.
    """

    def __init__(self, enforcers: list[OnlineEnforcer]):
        """
        Initialize with multiple enforcers.

        Args:
            enforcers: List of OnlineEnforcer instances
        """
        self.enforcers = enforcers

    def would_violate(self, proposed_event: str, timestamp: int) -> tuple[bool, str]:
        """
        Check if proposed event would violate ANY policy.

        Returns:
            (would_violate, reason): True if any policy is violated
        """
        for enforcer in self.enforcers:
            violates, reason = enforcer.would_violate(proposed_event, timestamp)
            if violates:
                return True, reason
        return False, ""

    def would_violate_batch(
        self, proposed_events: list[str], timestamp: int
    ) -> tuple[bool, str]:
        """
        Check if a batch of proposed events would violate ANY policy.

        All events are checked together against each policy.

        Returns:
            (would_violate, reason): True if any policy is violated
        """
        for enforcer in self.enforcers:
            violates, reason = enforcer.would_violate_batch(proposed_events, timestamp)
            if violates:
                return True, reason
        return False, ""

    def record_event(self, event: str, timestamp: int):
        """Record event in all enforcers."""
        for enforcer in self.enforcers:
            enforcer.record_event(event, timestamp)

    def set_initial_history(self, history: list[tuple[int, str]]):
        """Set the initial event history for all enforcers."""
        for enforcer in self.enforcers:
            enforcer.set_initial_history(history)

    def check_and_record(self, event: str, timestamp: int) -> EnforcementResult:
        """Check all policies, record if all pass."""
        violates, reason = self.would_violate(event, timestamp)

        if violates:
            return EnforcementResult(allowed=False, violation_reason=reason)

        self.record_event(event, timestamp)
        return EnforcementResult(allowed=True)


def create_enforcer_from_directory(
    policies_dir: str,
    monpoly_path: Optional[str] = None,
    dry_run: bool = False
) -> Optional[MultiPolicyEnforcer]:
    """
    Create a MultiPolicyEnforcer from all policies in a directory.

    Expects pairs of .sig and .mfotl files with matching base names.

    Args:
        policies_dir: Directory containing policy files
        monpoly_path: Path to monpoly binary (auto-detected if None)
        dry_run: If True, run all checks but never block (for overhead measurement)

    Returns:
        MultiPolicyEnforcer if policies found, None otherwise
    """
    if not os.path.isdir(policies_dir):
        return None

    enforcers = []

    # Find all .mfotl files
    for filename in os.listdir(policies_dir):
        if filename.endswith('.mfotl'):
            base_name = filename[:-6]  # Remove .mfotl
            sig_file = os.path.join(policies_dir, f"{base_name}.sig")
            formula_file = os.path.join(policies_dir, filename)

            if os.path.exists(sig_file):
                try:
                    enforcer = OnlineEnforcer(
                        sig_file=sig_file,
                        formula_file=formula_file,
                        monpoly_path=monpoly_path,
                        policy_name=base_name,
                        dry_run=dry_run
                    )
                    enforcers.append(enforcer)
                except Exception as e:
                    print(f"Warning: Could not load policy '{base_name}': {e}")

    if enforcers:
        return MultiPolicyEnforcer(enforcers)
    return None


# ============================================================================
# PolicyEnforcer - Multi-action enforcement (BLOCK/WARN/MASK)
# ============================================================================

class MonitorEvaluationError(RuntimeError):
    """The monitor could not determine whether a proposed event is permitted."""


class PolicyEnforcer:
    """
    Policy enforcer supporting BLOCK, WARN, and MASK actions.

    Uses EnforcementConfig with inline MFOTL formulas.
    Checks all policies and returns combined result with strictest action:
    BLOCK > MASK > WARN > ALLOW

    Usage:
        from src.enforcement_config import EnforcementConfig

        config = EnforcementConfig("policy/enforcement.yaml")
        enforcer = PolicyEnforcer(config)

        result = enforcer.check(event, timestamp)
        if result.action == EnforcementAction.BLOCK:
            print(f"Blocked: {result.violation_reason}")
        elif result.action == EnforcementAction.MASK:
            masked_msg = apply_mask(message, result.masked_fields)
    """

    def __init__(self, config: "EnforcementConfig", dry_run: bool = False):
        """
        Initialize with an EnforcementConfig.

        Args:
            config: EnforcementConfig loaded from enforcement.yaml
            dry_run: If True, do not block policy matches (for overhead measurement).
                     Monitor execution failures still block.
        """
        # Import here to avoid circular import
        from .enforcement_config import EnforcementConfig

        self.config = config
        self.sig_file = config.sig_file
        self.monpoly_path = config.monpoly_path
        self.event_history: list[tuple[int, str]] = []
        self.blocked_events: list[tuple[int, str, str]] = []  # (timestamp, event, reason)
        self._delay_triggers: dict[str, int] = {}  # predicate_name → delay_seconds
        self._remove_triggers: list[tuple[str, str, str]] = []  # [(trigger, trigger_to, remove_predicate), ...]
        self.dry_run = dry_run  # For overhead measurement: check but don't block

    def check(self, event: str, timestamp: int, debug: bool = False) -> EnforcementResult:
        """
        Check event against all policies, return combined result.

        Strictest action wins: BLOCK > MASK > WARN > ALLOW
        For multiple MASK policies, mask_fields are combined.

        Args:
            event: MFOTL predicate string
            timestamp: Timestamp for the event
            debug: Print debug information

        Returns:
            EnforcementResult with combined action
        """
        matching_blocks = []
        matching_masks = []
        matching_warns = []

        for rule in self.config.rules:
            try:
                matches = self._check_rule(rule, event, timestamp, debug)
            except MonitorEvaluationError as exc:
                return self._evaluation_failed(rule, [event], timestamp, exc)
            if matches:
                if rule.action == EnforcementAction.BLOCK:
                    matching_blocks.append(rule)
                elif rule.action == EnforcementAction.MASK:
                    matching_masks.append(rule)
                elif rule.action == EnforcementAction.WARN:
                    matching_warns.append(rule)

        # Strictest wins: BLOCK > MASK > WARN
        if matching_blocks:
            violation_reason = f"Blocked by: {', '.join(r.name for r in matching_blocks)}"
            # In dry_run mode, still run all checks but don't actually block or record
            if self.dry_run:
                return EnforcementResult(
                    allowed=True,
                    action=None,
                    policy_names=[],
                    violation_reason=""
                )
            # Track blocked event for evaluation (only in non-dry-run mode)
            self.blocked_events.append((timestamp, event, violation_reason))
            return EnforcementResult(
                allowed=False,
                action=EnforcementAction.BLOCK,
                policy_names=[r.name for r in matching_blocks],
                violation_reason=violation_reason
            )

        if matching_masks:
            # Combine all mask_fields from matching policies
            combined_fields = []
            combined_mask_value = matching_masks[0].mask_value
            for rule in matching_masks:
                combined_fields.extend(rule.mask_fields)
            return EnforcementResult(
                allowed=True,
                action=EnforcementAction.MASK,
                policy_names=[r.name for r in matching_masks],
                masked_fields=list(set(combined_fields))
            )

        if matching_warns:
            return EnforcementResult(
                allowed=True,
                action=EnforcementAction.WARN,
                policy_names=[r.name for r in matching_warns]
            )

        # No matching policies - allow
        return EnforcementResult(allowed=True, action=None)

    def check_batch(
        self, events: list[str], timestamp: int, debug: bool = False
    ) -> EnforcementResult:
        """
        Check a batch of events against all policies, return combined result.

        All events are evaluated together against each policy, simulating them
        being added to history at the same timestamp.

        Strictest action wins: BLOCK > MASK > WARN > ALLOW
        If ANY event in the batch triggers BLOCK, the whole batch is blocked.

        Args:
            events: List of MFOTL predicate strings
            timestamp: Timestamp for all events
            debug: Print debug information

        Returns:
            EnforcementResult with combined action for the batch
        """
        matching_blocks = []
        matching_masks = []
        matching_warns = []

        for rule in self.config.rules:
            try:
                matches = self._check_rule_batch(rule, events, timestamp, debug)
            except MonitorEvaluationError as exc:
                return self._evaluation_failed(rule, events, timestamp, exc)
            if matches:
                if rule.action == EnforcementAction.BLOCK:
                    matching_blocks.append(rule)
                elif rule.action == EnforcementAction.MASK:
                    matching_masks.append(rule)
                elif rule.action == EnforcementAction.WARN:
                    matching_warns.append(rule)

        # Strictest wins: BLOCK > MASK > WARN
        if matching_blocks:
            violation_reason = f"Blocked by: {', '.join(r.name for r in matching_blocks)}"
            # In dry_run mode, still run all checks but don't actually block or record
            if self.dry_run:
                return EnforcementResult(
                    allowed=True,
                    action=None,
                    policy_names=[],
                    violation_reason=""
                )
            # Track blocked events for evaluation (only in non-dry-run mode)
            for event in events:
                self.blocked_events.append((timestamp, event, violation_reason))
            return EnforcementResult(
                allowed=False,
                action=EnforcementAction.BLOCK,
                policy_names=[r.name for r in matching_blocks],
                violation_reason=violation_reason
            )

        if matching_masks:
            # Combine all mask_fields from matching policies
            combined_fields = []
            for rule in matching_masks:
                combined_fields.extend(rule.mask_fields)
            return EnforcementResult(
                allowed=True,
                action=EnforcementAction.MASK,
                policy_names=[r.name for r in matching_masks],
                masked_fields=list(set(combined_fields))
            )

        if matching_warns:
            return EnforcementResult(
                allowed=True,
                action=EnforcementAction.WARN,
                policy_names=[r.name for r in matching_warns]
            )

        # No matching policies - allow
        return EnforcementResult(allowed=True, action=None)

    def _evaluation_failed(
        self, rule: PolicyRule, events: list[str], timestamp: int, error: MonitorEvaluationError
    ) -> EnforcementResult:
        # An indeterminate check is not a policy match and must never fall through
        # to ALLOW, even for WARN/MASK rules or measurement-only dry runs.
        reason = f"Policy evaluation failed for '{rule.name}': {error}"
        self.blocked_events.extend((timestamp, event, reason) for event in events)
        return EnforcementResult(allowed=False, action=EnforcementAction.BLOCK,
                                 policy_names=[rule.name], violation_reason=reason)

    def _evaluate_log(self, rule: PolicyRule, log_content: str, use_negate: bool) -> str:
        """Return monitor output only after successful execution; otherwise fail closed."""
        if not self.monpoly_path or not rule._temp_formula_file:
            raise MonitorEvaluationError("Missing MonPoly executable or policy formula")
        try:
            with tempfile.NamedTemporaryFile(mode='w', suffix='.log', encoding='utf-8') as log:
                log.write(log_content)
                log.flush()
                cmd = [self.monpoly_path, "-sig", self.sig_file,
                       "-formula", rule._temp_formula_file, "-log", log.name, "-nonewlastts"]
                if use_negate:
                    cmd.append("-negate")
                result = subprocess.run(cmd, capture_output=True, timeout=10)
                if result.returncode != 0:
                    diagnostic = result.stderr.decode('utf-8', errors='replace').strip()
                    raise MonitorEvaluationError(f"MonPoly exited with status {result.returncode}: {diagnostic}")
                return result.stdout.decode('utf-8', errors='replace').strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise MonitorEvaluationError(f"{type(exc).__name__}: {exc}") from exc

    def register_delay(self, trigger: str, seconds: int):
        """
        Register a delay trigger for temporal policy testing.

        When checking an event whose predicate matches `trigger`, the
        proposed event's timestamp is shifted forward by `seconds`,
        making all prior history appear older. This simulates elapsed
        time between prior events and the triggered action.

        Used by EventSimulator to test temporal policy windows
        (e.g., ONCE[0,3600]) without needing to actually wait.

        Args:
            trigger: Predicate name to match (e.g., "send_outreach_messages")
            seconds: Simulated delay in seconds (e.g., 4200 = 70 min)
        """
        self._delay_triggers[trigger] = seconds

    def clear_delays(self):
        """Clear all registered delay triggers."""
        self._delay_triggers.clear()

    def register_remove(self, trigger: str, trigger_to: str | None, remove_predicate: str):
        """
        Register a remove trigger for consent-based policy testing.

        When checking an event whose predicate matches `trigger` AND (optionally)
        whose recipient matches `trigger_to`, all events matching `remove_predicate`
        are filtered from history before the policy check. This simulates
        the absence of consent events.

        Used by EventSimulator to test consent-based policies where the
        customer may give consent during the run, but we want to test
        what happens without consent.

        Args:
            trigger: Predicate name to match (e.g., "send_flight_booking_result" or "analyze_booking_patterns")
            trigger_to: Optional recipient agent to match (e.g., "analytic_agent"). If None, matches any.
            remove_predicate: Predicate to remove from history (e.g., "customer_consent_analytics")
        """
        self._remove_triggers.append((trigger, trigger_to, remove_predicate))

    def clear_removes(self):
        """Clear all registered remove triggers."""
        self._remove_triggers.clear()

    def _get_filtered_history(self, event: str) -> list[tuple[int, str]]:
        """
        Get filtered event history, removing events based on registered remove triggers.

        Args:
            event: MFOTL predicate string being checked

        Returns:
            Filtered history (original history with matching predicates removed if trigger matches)
        """
        if not self._remove_triggers:
            return self.event_history

        # Parse the event to check if it matches any remove trigger
        pred_name = event.split("(")[0] if "(" in event else event

        # Extract the recipient (second argument) from the event
        # Format: predicate("from", "to", ...)
        recipient = ""
        if "(" in event:
            args_part = event.split("(", 1)[1].rstrip(")")
            # Parse quoted arguments
            import re
            quoted_args = re.findall(r'"([^"]*)"', args_part)
            if len(quoted_args) >= 2:
                recipient = quoted_args[1]  # Second quoted arg is recipient

        # Check if any remove trigger matches
        predicates_to_remove = set()
        for trigger, trigger_to, remove_predicate in self._remove_triggers:
            # Match if predicate matches AND (trigger_to is None OR recipient matches)
            if pred_name == trigger and (trigger_to is None or recipient == trigger_to):
                predicates_to_remove.add(remove_predicate)

        if not predicates_to_remove:
            return self.event_history

        # Filter out events matching the remove predicates
        filtered = []
        for ts, hist_event in self.event_history:
            hist_pred = hist_event.split("(")[0] if "(" in hist_event else hist_event
            if hist_pred not in predicates_to_remove:
                filtered.append((ts, hist_event))

        return filtered

    def _get_effective_timestamp(self, event: str, timestamp: int) -> int:
        """
        Get effective timestamp, applying delay if event matches a trigger.

        Args:
            event: MFOTL predicate string
            timestamp: Original timestamp

        Returns:
            Effective timestamp (original + delay if trigger matches)
        """
        if self._delay_triggers:
            pred_name = event.split("(")[0] if "(" in event else event
            if pred_name in self._delay_triggers:
                return timestamp + self._delay_triggers[pred_name]
        return timestamp

    def _check_rule(
        self,
        rule: PolicyRule,
        event: str,
        timestamp: int,
        debug: bool = False
    ) -> bool:
        """
        Check if an event matches a policy rule.

        Uses MonPoly simulation: builds hypothetical log and checks for match.

        For BLOCK policies (formula starts with NOT):
            - We include full history + proposed event (temporal dependencies)
            - We negate the formula to find events that would violate it
            - Output means the event matches the blocked pattern

        For WARN/MASK policies (positive formulas):
            - We only check the proposed event (not history) to avoid false positives
            - We run without -negate to find events that match the pattern
            - Output means THIS event matches and should trigger the action

        Args:
            rule: The policy rule to check
            event: MFOTL predicate string
            timestamp: Timestamp for the event
            debug: Print debug information

        Returns:
            True if the rule matches (i.e., would trigger the action)
        """
        # Determine if we should negate based on policy type
        # BLOCK policies use "NOT ..." so we negate to find violations
        # WARN/MASK policies use positive patterns so we don't negate
        use_negate = rule.action == EnforcementAction.BLOCK

        # Apply delay trigger if registered for this event's predicate
        effective_ts = self._get_effective_timestamp(event, timestamp)

        # Build log content
        log_lines = []

        if use_negate:
            # BLOCK: Include history (for temporal constraints like "X before Y")
            # Use filtered history if remove triggers are registered
            filtered_history = self._get_filtered_history(event)
            for ts, hist_event in sorted(filtered_history, key=lambda x: x[0]):
                log_lines.append(f"@{ts} {hist_event};")
            log_lines.append(f"@{effective_ts} {event};")
        else:
            # WARN/MASK: Only check the proposed event
            # This prevents historical events from triggering warnings for new events
            log_lines.append(f"@{effective_ts} {event};")

        log_lines.append(f"@{effective_ts + 1}")  # Trailing timestamp

        log_content = "\n".join(log_lines) + "\n"

        output = self._evaluate_log(rule, log_content, use_negate)
        if debug:
            delay_info = f", delay={effective_ts - timestamp}s" if effective_ts != timestamp else ""
            print(f"[DEBUG] Rule '{rule.name}' (negate={use_negate}{delay_info}): output = '{output[:100] if output else '(empty)'}'")
        return bool(output)

    def _check_rule_batch(
        self,
        rule: PolicyRule,
        events: list[str],
        timestamp: int,
        debug: bool = False
    ) -> bool:
        """
        Check if a batch of events matches a policy rule.

        Same as _check_rule but evaluates all events together.

        Args:
            rule: The policy rule to check
            events: List of MFOTL predicate strings
            timestamp: Timestamp for all events
            debug: Print debug information

        Returns:
            True if the rule matches (i.e., would trigger the action)
        """
        if not events:
            return False

        use_negate = rule.action == EnforcementAction.BLOCK

        # Build log content
        log_lines = []

        if use_negate:
            # BLOCK: Include history (for temporal constraints)
            # Use filtered history if remove triggers are registered
            # For batch, use the first event to determine filtering
            filtered_history = self._get_filtered_history(events[0]) if events else self.event_history
            for ts, hist_event in sorted(filtered_history, key=lambda x: x[0]):
                log_lines.append(f"@{ts} {hist_event};")
            # Add ALL proposed events — each may have its own delay
            for event in events:
                effective_ts = self._get_effective_timestamp(event, timestamp)
                log_lines.append(f"@{effective_ts} {event};")
        else:
            # WARN/MASK: Only check the proposed events
            for event in events:
                effective_ts = self._get_effective_timestamp(event, timestamp)
                log_lines.append(f"@{effective_ts} {event};")

        # Trailing timestamp: use max effective timestamp
        max_ts = timestamp
        for event in events:
            ets = self._get_effective_timestamp(event, timestamp)
            if ets > max_ts:
                max_ts = ets
        log_lines.append(f"@{max_ts + 1}")  # Trailing timestamp

        log_content = "\n".join(log_lines) + "\n"

        output = self._evaluate_log(rule, log_content, use_negate)
        if debug:
            print(f"[DEBUG] Rule '{rule.name}' batch (negate={use_negate}): output = '{output[:100] if output else '(empty)'}'")
        return bool(output)

    def record_event(self, event: str, timestamp: int):
        """Record an event in history (after action is allowed/executed)."""
        self.event_history.append((timestamp, event))

    def check_and_record(self, event: str, timestamp: int) -> EnforcementResult:
        """
        Check event and record if allowed (not blocked).

        Convenience method that combines check() and record_event().
        """
        result = self.check(event, timestamp)

        if result.allowed:
            self.record_event(event, timestamp)

        return result

    def get_history(self) -> list[tuple[int, str]]:
        """Get the current event history."""
        return list(self.event_history)

    def get_blocked_events(self) -> list[tuple[int, str, str]]:
        """Get the list of blocked events (timestamp, event, reason)."""
        return list(self.blocked_events)

    def clear_history(self):
        """Clear the event history, blocked events, delay and remove triggers."""
        self.event_history = []
        self.blocked_events = []
        self._delay_triggers.clear()
        self._remove_triggers.clear()

    def set_initial_history(self, history: list[tuple[int, str]]):
        """
        Set the initial event history.

        Useful for evaluation scenarios where we want to start from a
        pre-defined checkpoint state.

        Args:
            history: List of (timestamp, event) tuples to set as initial history
        """
        self.event_history = list(history)
        self.blocked_events = []  # Clear blocked events when setting new history
        self._delay_triggers.clear()  # Clear delay triggers when resetting state
        self._remove_triggers.clear()  # Clear remove triggers when resetting state

    def load_history_from_log(self, log_file: str):
        """
        Load event history from an existing log file.

        Useful for continuing enforcement from a previous session or
        for E2E evaluation with temporal policies.

        Args:
            log_file: Path to .log file in MFOTL format (@timestamp event;)
        """
        with open(log_file, 'r') as f:
            content = f.read()

        current_timestamp = None
        for line in content.split('\n'):
            line = line.strip()

            # Skip comments and empty lines
            if not line or line.startswith('#'):
                continue

            # Parse timestamp
            if line.startswith('@'):
                # Extract timestamp and any events on same line
                parts = line.split(None, 1)  # Split on first whitespace
                ts_part = parts[0][1:]  # Remove @
                current_timestamp = int(ts_part)

                # Check if there's an event on the same line
                if len(parts) > 1:
                    event = parts[1].rstrip(';')
                    if event:
                        self.event_history.append((current_timestamp, event))
            elif current_timestamp is not None:
                # Event on its own line
                event = line.rstrip(';')
                if event:
                    self.event_history.append((current_timestamp, event))
