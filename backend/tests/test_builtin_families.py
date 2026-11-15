"""Built-in tool registration and per-family feature flags."""

from __future__ import annotations

from sakkath.tools.builtin import register_builtin_tools
from sakkath.tools.registry import ToolRegistry

_OPTIONAL_TOOLS = {
    "move_mouse",
    "click",
    "scroll",
    "type_text",
    "press_keys",
    "drag",
    "open_path",
    "list_files",
    "read_file",
    "write_file",
    "delete_file",
    "make_directory",
    "run_command",
    "look_at_screen",
    "find_text_on_screen",
    "click_text_on_screen",
}


def test_all_families_register_by_default(settings):
    registry = ToolRegistry()
    names = register_builtin_tools(registry, settings)
    assert _OPTIONAL_TOOLS.issubset(set(names))


def test_family_flags_unregister_whole_families(settings):
    settings.tools.computer_control = False
    settings.tools.file_ops = False
    settings.tools.shell_commands = False
    settings.tools.screen_vision = False

    registry = ToolRegistry()
    names = register_builtin_tools(registry, settings)

    assert not (_OPTIONAL_TOOLS & set(names))
    assert "open_application" in names
    assert "search_web" in names
