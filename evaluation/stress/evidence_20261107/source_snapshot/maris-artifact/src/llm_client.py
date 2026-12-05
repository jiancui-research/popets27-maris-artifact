"""
LLM Client Interface for FormalAgent

Provides a simple interface for LLM integration with structured output support.
"""

from typing import Any, Optional, Protocol
from abc import ABC, abstractmethod
import json


class LLMClient(Protocol):
    """
    Protocol for LLM clients.
    Any LLM client that implements this interface can be used with FormalAgent.
    """

    def create(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        response_format: Optional[dict[str, Any]] = None,
        **kwargs: Any
    ) -> dict[str, Any]:
        """
        Create a completion from messages.

        Args:
            messages: List of message dicts (role, content)
            tools: Optional list of tool definitions
            response_format: Optional response format (e.g., {"type": "json_object"})
            **kwargs: Additional parameters

        Returns:
            Response dict with 'content' or 'tool_calls'
        """
        ...


class OpenAILLMClient:
    """
    OpenAI-compatible LLM client.
    Requires 'openai' package to be installed.

    Supports:
    1. Basic chat completions
    2. Tool/function calling
    3. Structured output (JSON mode)

    Example 1 - Basic:
        from openai import OpenAI
        client = OpenAI()
        completion = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "user", "content": "Hello!"}
            ]
        )

    Example 2 - Tool calling:
        tools = [{
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Get weather",
                "parameters": {...}
            }
        }]
        completion = client.chat.completions.create(
            model="gpt-4o",
            messages=[...],
            tools=tools
        )
    """

    def __init__(
        self,
        model: str = "gpt-4o",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        **default_kwargs: Any
    ):
        """
        Args:
            model: Model name (e.g., "gpt-4o", "gpt-4", "gpt-3.5-turbo")
            api_key: OpenAI API key (or set OPENAI_API_KEY env var)
            base_url: Optional base URL for OpenAI-compatible APIs
            **default_kwargs: Default parameters for all requests (temperature, etc.)
        """
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError(
                "OpenAI package not installed. Install with: pip install openai"
            )

        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self.default_kwargs = default_kwargs

    def create(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        response_format: Optional[dict[str, Any]] = None,
        **kwargs: Any
    ) -> dict[str, Any]:
        """
        Call OpenAI Chat Completions API.

        Args:
            messages: List of message dicts with 'role' and 'content'
                     Supported roles: "system", "user", "assistant", "tool"
            tools: Optional list of tool definitions in OpenAI format:
                   [{"type": "function", "function": {"name": "...", "description": "...", "parameters": {...}}}]
            response_format: Optional response format, e.g., {"type": "json_object"}
            **kwargs: Additional parameters (temperature, max_tokens, etc.)

        Returns:
            Dict with 'role', 'content', and optionally 'tool_calls'
        """
        # Merge default kwargs
        params = {**self.default_kwargs, **kwargs}

        # Build request parameters
        request_params = {
            "model": self.model,
            "messages": messages,
            **params
        }

        # Add tools if provided
        if tools:
            request_params["tools"] = tools
            # Auto-enable tool choice if not specified
            if "tool_choice" not in request_params:
                request_params["tool_choice"] = "auto"

        # Add response format (for JSON mode)
        if response_format:
            request_params["response_format"] = response_format

        # Call OpenAI API
        response = self.client.chat.completions.create(**request_params)

        # Extract message from response
        message = response.choices[0].message

        # Convert to standard dict format
        result = {
            "role": "assistant",
            "content": message.content
        }

        # Add tool calls if present
        if hasattr(message, "tool_calls") and message.tool_calls:
            result["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": tc.type,
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments  # JSON string
                    }
                }
                for tc in message.tool_calls
            ]

        # Add finish reason for debugging
        result["finish_reason"] = response.choices[0].finish_reason

        return result

    def create_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        **kwargs: Any
    ) -> dict[str, Any]:
        """
        Convenience method for tool calling.
        Same as create() but tools parameter is required.

        Example:
            tools = [{
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get current weather",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "location": {"type": "string"}
                        },
                        "required": ["location"]
                    }
                }
            }]

            result = client.create_with_tools(
                messages=[{"role": "user", "content": "What's the weather in Paris?"}],
                tools=tools
            )

            if "tool_calls" in result:
                for tool_call in result["tool_calls"]:
                    # Execute the tool
                    function_name = tool_call["function"]["name"]
                    arguments = json.loads(tool_call["function"]["arguments"])
                    # ... execute function ...
        """
        return self.create(messages=messages, tools=tools, **kwargs)
