# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Voice dictation assistant built on [Pipecat](https://pipecat.ai). Uses an LLM (OpenAI Realtime API) to convert speech into cleaned-up text and send it to target application windows. Includes a multi-window memory system, action sequence recording/playback, and Textual-based TUI interfaces.

## Commands

```bash
# Install dependencies
uv sync

# Run the main bot (WebRTC, opens http://localhost:7860)
export OPENAI_API_KEY=...
uv run bot-realtime-api.py

# Run with local macOS audio transport (no browser needed)
uv run bot-realtime-api.py -t local

# Run the dictation TUI (macOS local transport)
uv run tui_dictation.py --file bot-realtime-api.py

# Run the generic messages TUI
uv run tui_demo.py --file bot-realtime-api.py

# Window control CLI
uv run python window_control.py list
uv run python window_control.py add "my editor"
uv run python window_control.py test "my editor"
```

Build the macOS VPIO helper (one-time, requires Xcode CLI tools):
```bash
clang -dynamiclib -o macos/libvpio.dylib macos/vpio_helper.c \
  -framework AudioToolbox -framework AudioUnit
```

No test suite exists. No linter is configured.

## Environment Variables

- `OPENAI_API_KEY` - Required for all bot variants
- `DEEPGRAM_API_KEY`, `SPEECHMATICS_API_KEY`, `GOOGLE_API_KEY`, `CARTESIA_API_KEY` - Used by `bot.py` (non-realtime pipeline)
- `VPIO_LIB` - Override path to `libvpio.dylib` for local macOS transport
- `VPIO_DEBUG=1` - Log audio pacing metrics
- `TUI_NO_BOT=1` - Launch TUI without starting the bot (debug UI layout)

## Architecture

### Bot variants

| File | LLM | Transport | Notes |
|---|---|---|---|
| `bot-realtime-api.py` | OpenAI Realtime API (`gpt-realtime`) | WebRTC or local macOS | **Primary**. Single service handles STT+LLM+TTS. Prompt in `prompt-realtime-api.txt` |
| `bot-gpt5.py` | OpenAI Realtime (`gpt-realtime`) | WebRTC or local macOS | Uses `prompt-gpt5.txt`. Older context style (`OpenAIRealtimeLLMContext`) |
| `bot.py` | OpenAI/Google LLM + separate STT/TTS | Local macOS only | Non-realtime pipeline with discrete STT, LLM, TTS stages |

All bots follow the same pattern: define `run_bot(transport, runner_args)` (called by TUIs and local transport) and optionally `bot(runner_args)` (for `pipecat.runner.run` / Pipecat Cloud).

### Window control layer

- `window_control.py` - `WindowController` class: platform-aware window focus/keystroke injection (macOS via pynput, Linux/Wayland via ydotool, Linux/X11 via xdotool). Persists window map to `~/.pipecat-dictation/window_memory.json`.
- `pipecat_window_functions.py` - Wraps `WindowController` as Pipecat tool functions (`list_windows`, `remember_window`, `send_text_to_window`, `focus_window`). Uses a global singleton controller. Defines `FunctionSchema` objects and async handlers for registration with `llm.register_function()`.

### TUI layer

Two generations of TUI code coexist:

- **`tui.py`** - Original standalone TUI (`BotTUI`). Directly creates `LocalMacTransport`, manages bot lifecycle, RTVI message display. Self-contained.
- **`tui/` package** - Refactored reusable TUI framework:
  - `tui/core/base_app.py` - `BotTUIBase(App)`: base class handling transport lifecycle, bot runner, RTVI panel wiring, overlay toggling (Ctrl+L syslog, Ctrl+N RTVI, Ctrl+Y copy).
  - `tui/core/services/transport_manager.py` - Manages `LocalMacTransport` creation and event routing.
  - `tui/core/services/bot_runner.py` - Runs `bot_module.run_bot()` as an asyncio task with loguru redirection.
  - `tui/widgets/` - Reusable widgets: `TextListPanel`, `RTVIListPanel`, `SyslogPanel`, `InputBar`.
- **`tui_demo.py`** - Uses `tui/` framework. Generic messages view (User:/Bot: lines).
- **`tui_dictation.py`** - Uses `tui/` framework. Dictation-specific: split Dictated/Sent panels, countdown for window capture, mute toggle (F2).

### Prompt files

- `prompt-realtime-api.txt` - Dictation assistant system prompt for OpenAI Realtime API
- `prompt-gpt5.txt` - Stricter state-machine variant of the dictation prompt (GPT-5 specific)

Both define dictation modes (accumulate/immediate), editing pipelines (simple vs intensive), tool-calling policy, and silence/response rules.

### macOS local transport

- `macos/local_mac_transport.py` - `LocalMacTransport`: uses Apple VoiceProcessingIO for echo-cancelled audio capture/playback via ctypes bindings to `macos/libvpio.dylib`.
- `macos/vpio_helper.c` - C helper compiled into dylib. Runs a pacing thread for low-latency 16kHz mono PCM playback.

## Key Patterns

- **Pipecat pipelines** are built as linear lists of processors: `[transport.input(), ..., stt, context_aggregator.user(), llm, tts, transport.output(), context_aggregator.assistant()]`. Order matters.
- **Tool registration**: bot files call `llm.register_function("name", handler)` for each window control function. Schemas are defined in `pipecat_window_functions.py`.
- **RTVI protocol**: bots push `RTVIServerMessageFrame` for UI events (e.g. `sent-text`, `remember-window`). TUIs listen for these via transport message handlers.
- **Transport selection**: `-t local` flag triggers macOS `LocalMacTransport`; default is WebRTC via `pipecat.runner.run`.
- **Pipecat is installed from git main branch** (see `pyproject.toml`), so APIs may change.

## Platform Notes

- **macOS**: Python needs Accessibility + Input Monitoring permissions. Uses `pynput` for keystroke injection.
- **Linux/Wayland**: Requires `ydotool` (apt version, 0.1.8) + user in `input` group + GNOME "Window Calls" extension for window detection via gdbus.
- **Linux/X11**: Falls back to `xdotool` for window info, `pynput` or `ydotool` for input.
