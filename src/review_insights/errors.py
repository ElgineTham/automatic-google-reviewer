"""Exception types used across the package."""

NO_API_KEY_MESSAGE = "No API key found. Set the ANTHROPIC_API_KEY environment variable."


class InputError(ValueError):
    """Bad CSV file or bad argument values."""


class MissingAPIKeyError(Exception):
    """No API key available."""


class ExtractionError(Exception):
    """The LLM call failed or returned output that cannot be parsed."""
