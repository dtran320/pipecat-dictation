"""
Pipecat-compatible window control functions.
Uses the register_direct_function pattern (pipecat 0.0.102+) where schemas
are auto-generated from function signatures and docstrings.
"""

import asyncio
from typing import Optional

from window_control import WindowController

from pipecat.services.llm_service import FunctionCallParams
from pipecat.processors.frameworks.rtvi import RTVIServerMessageFrame

# Global controller instance (singleton)
_controller = None


def _get_controller() -> WindowController:
    """Get or create the global window controller."""
    global _controller
    if _controller is None:
        _controller = WindowController()
    return _controller


# ============================================================================
# Pipecat Direct Functions
# ============================================================================
#
# Each async function below serves as BOTH the handler AND the schema source.
# Pass them to ToolsSchema(standard_tools=[...]) and
# llm.register_direct_function(...) — no separate FunctionSchema needed.
# ============================================================================


async def list_windows(params: FunctionCallParams):
    """Get the list of all remembered windows that can receive text input."""
    controller = _get_controller()

    windows = []
    for name, info in controller.window_map.items():
        window_dict = {
            "name": name,
            "title": info.title or "Unknown",
            "class": info.wm_class or "Unknown",
            "is_last_used": name == controller.last_used_window,
        }
        windows.append(window_dict)

    windows.sort(key=lambda x: x["is_last_used"], reverse=True)

    result = {
        "success": True,
        "windows": windows,
        "count": len(windows),
        "last_used": controller.last_used_window or "none",
    }
    await params.result_callback(result)


async def remember_window(params: FunctionCallParams, name: str, wait_seconds: int = 3):
    """Remember/save the currently focused window with a custom name for later use.

    Args:
        name: A memorable name for this window (e.g., 'editor', 'terminal', 'browser')
        wait_seconds: Seconds to wait before capturing the window (default: 3)
    """
    # Notify frontend
    await params.llm.push_frame(
        RTVIServerMessageFrame(
            data={
                "type": "remember-window",
                "data": {"name": name, "seconds": wait_seconds},
            },
        )
    )
    await asyncio.sleep(0.1)

    controller = _get_controller()

    # Sanitize
    name = name.strip().lower()
    if not name:
        await params.result_callback({"success": False, "error": "Window name cannot be empty"})
        return

    try:
        success = controller.remember_window(name, wait_seconds)

        if success and name in controller.window_map:
            info = controller.window_map[name]
            await params.result_callback({
                "success": True,
                "name": name,
                "window": {
                    "title": info.title or "Unknown",
                    "class": info.wm_class or "Unknown",
                    "position": list(info.position) if info.position else None,
                },
                "message": f"Successfully saved window '{name}'",
            })
        else:
            await params.result_callback(
                {"success": False, "error": "Failed to capture window information"}
            )
    except Exception as e:
        await params.result_callback({"success": False, "error": str(e)})


async def send_text_to_window(
    params: FunctionCallParams,
    raw_text: str,
    edited_text: str,
    window_name: Optional[str] = None,
    send_newline: bool = True,
):
    """Send text to a specific remembered window.

    Args:
        raw_text: The literal text that was dictated, prior to any cleanup
        edited_text: The text to type into the window
        window_name: Name of the window to send text to (omit to use last focused window)
        send_newline: Whether to press Enter after sending the text (default: true)
    """
    # Notify frontend
    await params.llm.push_frame(
        RTVIServerMessageFrame(
            data={
                "type": "sent-text",
                "data": {
                    "edited_text": edited_text,
                    "raw_text": raw_text,
                    "window_name": window_name,
                },
            },
        )
    )

    controller = _get_controller()

    if not controller.window_map:
        await params.result_callback(
            {"success": False, "error": "No windows remembered. Use remember_window first."}
        )
        return

    if window_name and window_name not in controller.window_map:
        await params.result_callback({
            "success": False,
            "error": f"Window '{window_name}' not found",
            "available_windows": list(controller.window_map.keys()),
        })
        return

    try:
        # Special-case escape key
        if edited_text == "escape":
            controller.send_key_to_window("escape", window_name)
            await params.result_callback({
                "success": True,
                "message": "Escape sent to window",
                "window_used": window_name,
            })
            return

        controller.send_keystrokes_to_window(edited_text, window_name)

        if send_newline:
            controller.send_key_to_window("enter", window_name)

        target_window = window_name or controller.last_used_window or "default"

        await params.result_callback({
            "success": True,
            "message": f"Sent text to window '{target_window}'",
            "window_used": target_window,
            "text_length": len(edited_text),
            "newline_sent": send_newline,
        })
    except Exception as e:
        await params.result_callback({"success": False, "error": str(e)})


async def focus_window(params: FunctionCallParams, window_name: Optional[str] = None):
    """Focus/activate a specific remembered window.

    Args:
        window_name: Name of the window to focus (omit to focus last used window)
    """
    controller = _get_controller()

    if not controller.window_map:
        await params.result_callback({"success": False, "error": "No windows remembered"})
        return

    if window_name and window_name not in controller.window_map:
        await params.result_callback({
            "success": False,
            "error": f"Window '{window_name}' not found",
            "available_windows": list(controller.window_map.keys()),
        })
        return

    try:
        success = controller.focus_window(window_name)
        target = window_name or controller.last_used_window or "default"

        if success:
            await params.result_callback({
                "success": True,
                "message": f"Focused window '{target}'",
                "window_focused": target,
            })
        else:
            await params.result_callback(
                {"success": False, "error": f"Failed to focus window '{target}'"}
            )
    except Exception as e:
        await params.result_callback({"success": False, "error": str(e)})
