"""Unified built-in & custom slash command catalog, resolution, and templating."""

from .catalog import (
    BUILTIN_COMMAND_IDS,
    BUILTIN_COMMANDS,
    BUILTIN_COMMANDS_BY_ID,
    TEMPLATE_VARIABLES,
    BuiltinCommandSpec,
    CommandTemplateVariable,
    ResolvedCommand,
    is_command_assigned_to_agent,
    is_command_override_default,
    normalize_command_id,
    render_command_template,
    resolve_bypass_stop_gate_commands,
    resolve_commands_for_agent,
    resolve_effective_commands,
    resolve_primary_entry_agent,
    sanitize_command_slug,
)

__all__ = [
    "BUILTIN_COMMANDS",
    "BUILTIN_COMMANDS_BY_ID",
    "BUILTIN_COMMAND_IDS",
    "TEMPLATE_VARIABLES",
    "BuiltinCommandSpec",
    "CommandTemplateVariable",
    "ResolvedCommand",
    "is_command_assigned_to_agent",
    "is_command_override_default",
    "normalize_command_id",
    "render_command_template",
    "resolve_bypass_stop_gate_commands",
    "resolve_commands_for_agent",
    "resolve_effective_commands",
    "resolve_primary_entry_agent",
    "sanitize_command_slug",
]
