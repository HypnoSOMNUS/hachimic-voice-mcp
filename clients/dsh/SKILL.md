---
name: hachimic-voice
description: Control real-time streaming TTS playback via the hachimic_voice MCP server (check backend status, switch tone styles or TTS backends, test voice output, or mute/stop playback).
---

# HachiMic Voice Control (DSH Skill)

Use the `hachimic_voice` MCP tools (`mcp__hachimic_voice__hachimic_speak`, `mcp__hachimic_voice__hachimic_stop`, `mcp__hachimic_voice__hachimic_status`) to manage spoken replies cleanly:

1. **Check status / voices**: Call `mcp__hachimic_voice__hachimic_status()` to report the active backend (`hachimic`, `openai`, or `system`), available voices, queue depth, and last playback latency.
2. **Speak aloud**: Call `mcp__hachimic_voice__hachimic_speak(text=..., style=..., voice=..., backend=..., interrupt=...)` with short, natural conversational phrasing (no Markdown symbols, code blocks, URLs, or tables).
   - Styles: `explain` (calm clear), `roast` (playful/lively), `gentle` (warm/soft), `default` (crisp short cue).
   - Backends: `auto` (default), `hachimic`, `openai`, `system`.
3. **Mute / stop**: Call `mcp__hachimic_voice__hachimic_stop()` immediately when the user asks to stop or mute, and stay silent until the user re-enables speech.
4. **Silent skip & privacy**: If `hachimic_speak` returns `status: "skipped"`, accept it silently without launching background services or exposing local tokens/API keys.
