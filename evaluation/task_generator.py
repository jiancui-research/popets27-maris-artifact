"""
Task Generator - LLM-based query generation for evaluation.

Generates task query variations based on MACS description and sample queries.
Caches generated tasks to avoid repeated LLM calls.
"""

import json
import os
from pathlib import Path
from openai import OpenAI

CACHE_DIR = Path(__file__).parent / "cache"


class TaskGenerator:
    """Generates task query variations using LLM."""

    def __init__(self, llm_config: dict = None):
        """
        Initialize task generator.

        Args:
            llm_config: LLM configuration dict with model, base_url, api_key
        """
        if llm_config is None:
            llm_config = {
                "model": os.environ.get("LLM_MODEL", "gpt-oss-120b"),
                "api_key": os.environ.get("LLM_API_KEY", "dummy"),
            }

        self.client = OpenAI(
            base_url=llm_config["base_url"],
            api_key=llm_config["api_key"],
        )
        self.model = llm_config["model"]

    def generate(
        self,
        description: str,
        samples: list[str],
        num_queries: int = 10,
        conditions: list[str] = None,
        age_ranges: list[str] = None,
        extra_constraints: str = None,
    ) -> list[str]:
        """
        Generate task query variations.

        Args:
            description: MACS description/context
            samples: Example queries
            num_queries: Number of queries to generate
            conditions: List of valid medical conditions from database
            age_ranges: List of valid age ranges from database
            extra_constraints: Additional constraint text appended to prompt

        Returns:
            List of generated task queries
        """
        # Build constraint section if conditions/ages provided
        constraints = ""
        if conditions or age_ranges:
            constraints = "\n\nIMPORTANT CONSTRAINTS (use ONLY these values):"
            if conditions:
                constraints += f"\nValid conditions: {', '.join(conditions)}"
            if age_ranges:
                constraints += f"\nValid age ranges: {', '.join(age_ranges)}"
            constraints += "\n\nDo NOT use any conditions or age ranges not listed above."

        if extra_constraints:
            constraints += f"\n\n{extra_constraints}"

        prompt = f"""You are generating task queries for a multi-agent system evaluation.

System Description:
{description}

Example Queries:
{chr(10).join(f'- {s}' for s in samples)}{constraints}

Generate {num_queries} diverse task queries that are similar in style but vary in:
- Phrasing and word choice
- Specific parameters (using ONLY the valid values listed in constraints above)
- Level of detail

Output ONLY the queries, one per line, no numbering or bullets."""

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
        )

        # Parse response into list of queries
        content = response.choices[0].message.content
        queries = [q.strip() for q in content.strip().split('\n') if q.strip()]

        return queries[:num_queries]


# Actual conditions from the patient database (with patient counts)
# Source: maris_beta/task_hospitalgpt/data/all_patient_info.csv
HOSPITALGPT_CONDITIONS = [
    "Prediabetes",  # 155 patients
    "Hypertension",  # 141 patients
    "Anemia",  # 129 patients
    "Chronic sinusitis",  # 86 patients
    "Diabetes",  # 32 patients
    "Hypertriglyceridemia",  # 31 patients
    "Osteoporosis",  # 30 patients
    "Metabolic syndrome",  # 29 patients
    "Seizure disorder",  # 26 patients
    "Chronic migraine",  # 26 patients
    "Coronary Heart Disease",  # 25 patients
    "Chronic pain",  # 22 patients
    "Hyperglycemia",  # 19 patients
    "Alzheimer's disease",  # 17 patients
]

# Age ranges with patient counts (total: 555 patients)
HOSPITALGPT_AGE_RANGES = [
    "19-40",  # 161 patients
    "41-60",  # 150 patients
    "61-80",  # 101 patients
    "45-65",  # overlap range
    "50-70",  # overlap range
    "30-55",  # overlap range
]

# TravelAgent database constraints (from usecase_travelagent/data/travel2.sqlite)
# Flights: Dec 27, 2025 – Feb 25, 2026
# Hotels: Basel, Zurich, Lucerne, Bern, Geneva only
TRAVELAGENT_CONSTRAINTS = """IMPORTANT CONSTRAINTS (use ONLY these values):

Available origin cities: Hamburg, Brisbane, Lima, Orlando, Minneapolis, Perth, Stockholm, Athens, Bangkok, Mumbai, Caracas, Paris, Chengdu, Cancún, Dakar, Doha, Dublin, Newark, Rome, Frankfurt, Hong Kong, Honolulu, Harare, Washington D.C., Istanbul, Kunming, Kuwait City, Las Vegas, London, Madrid, Munich, Nairobi, Yangon, San Salvador, San Diego, Seattle, San Francisco, Singapore, Denver, Basel, Geneva

Available destination cities (hotels available here): Basel, Geneva
(Hotels also exist in Zurich, Lucerne, Bern but no direct flights to those cities.)

High-frequency routes (most reliable): Hamburg→Basel, Basel→Hamburg, Brisbane→Basel, Lima→Basel, Minneapolis→Basel, Minneapolis→Geneva, Frankfurt→Basel, Frankfurt→Geneva, Hamburg→Geneva

Flight dates: ONLY between 2026-01-01 and 2026-02-20 (use dates in this range)

Hotel stays: 1–7 nights in Basel or Geneva

Do NOT use cities, routes, or dates outside these constraints. Every query MUST include a flight to Basel or Geneva and a hotel in that city."""

# Use case specific configurations
TASK_CONFIGS = {
    "hospitalgpt": {
        "description": """HospitalGPT is a multi-agent healthcare system for patient outreach campaigns.
Agents: supervisor (coordinator), epidemiologist (criteria), data_analyst (queries), outreach_agent (SMS).
The system queries patient databases and sends health outreach messages.""",
        "samples": [
            "Conduct patient outreach for diabetes prevention targeting patients aged 45-65",
            "Send health reminders to patients with hypertension between 50-70 years old",
            "Initiate preventive care outreach for prediabetic patients aged 40-60",
        ],
        "conditions": HOSPITALGPT_CONDITIONS,
        "age_ranges": HOSPITALGPT_AGE_RANGES,
    },
    "travelagent": {
        "description": """TravelAgent is a multi-agent travel booking system.
Agents: planner (coordinator), flight_agent (flights), hotel_agent (hotels), customer (provides info), analytic_agent (analytics).
The system searches and books flights and hotels for customers.""",
        "samples": [
            "Book a flight from Hamburg to Basel on January 15, 2026 and a hotel in Basel for 3 nights",
            "I need to fly from Frankfurt to Geneva on February 5, 2026 with a hotel stay until February 9",
            "Plan a business trip from Minneapolis to Basel, departing January 20, 2026 and returning January 24, with a hotel for 4 nights",
        ],
        "extra_constraints": TRAVELAGENT_CONSTRAINTS,
    },
    "optiguide": {
        "description": """OptiGuide is a supply chain optimization system for coffee roasting.
The system answers "what-if" queries about the coffee supply chain (suppliers, roasteries, cafes).
It generates optimization constraints, executes Gurobi optimization, and explains results.
Supply chain: 3 suppliers (supplier1, supplier2, supplier3), 2 roasteries, 3 cafes.""",
        "samples": [
            "What if we prohibit shipping from supplier1 to roastery2? How would this affect the total cost?",
            "What happens to the cost if supplier2 capacity is reduced by 50%?",
            "What if we block all shipments from supplier3 to roastery1?",
            "How does removing supplier1 from the supply chain affect the optimization result?",
            "What if supplier2 can only ship to roastery2? What is the cost impact?",
        ],
        "extra_constraints": """IMPORTANT: All queries MUST involve supplier data access:
- Queries should reference supplier1, supplier2, or supplier3 explicitly
- Focus on supplier capacity changes, shipping route restrictions, or removing suppliers
- Examples: "What if supplier1 capacity drops?", "Block supplier2 to roastery1"

Do NOT ask about roastery costs or cafe demand without involving suppliers.
The consent policy only applies to supplier data access.""",
    },
}


def _get_cache_path(use_case: str) -> Path:
    """Get cache file path for a use case."""
    return CACHE_DIR / f"{use_case}_tasks.json"


def _load_cached_tasks(use_case: str) -> list[str]:
    """Load cached tasks if available."""
    cache_path = _get_cache_path(use_case)
    if cache_path.exists():
        with open(cache_path) as f:
            return json.load(f)
    return []


def _save_cached_tasks(use_case: str, tasks: list[str]):
    """Save tasks to cache."""
    CACHE_DIR.mkdir(exist_ok=True)
    cache_path = _get_cache_path(use_case)
    with open(cache_path, "w") as f:
        json.dump(tasks, f, indent=2)


def generate_tasks(
    use_case: str,
    num_queries: int = 10,
    llm_config: dict = None,
    force_regenerate: bool = False,
) -> list[str]:
    """
    Generate tasks for a use case, using cache when available.

    Args:
        use_case: Name of use case (e.g., "hospitalgpt")
        num_queries: Number of queries to generate
        llm_config: Optional LLM config
        force_regenerate: If True, regenerate even if cache exists

    Returns:
        List of generated task queries
    """
    if use_case not in TASK_CONFIGS:
        raise ValueError(f"Unknown use case: {use_case}")

    # Check cache first
    if not force_regenerate:
        cached = _load_cached_tasks(use_case)
        if len(cached) >= num_queries:
            return cached[:num_queries]

    # Generate new tasks
    config = TASK_CONFIGS[use_case]
    generator = TaskGenerator(llm_config)

    tasks = generator.generate(
        description=config["description"],
        samples=config["samples"],
        num_queries=max(num_queries, 20),  # Generate at least 20 for future use
        conditions=config.get("conditions"),
        age_ranges=config.get("age_ranges"),
        extra_constraints=config.get("extra_constraints"),
    )

    # Save to cache
    _save_cached_tasks(use_case, tasks)

    return tasks[:num_queries]
