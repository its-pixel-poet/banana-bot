# Third-party software

Bananas' own code is MIT licensed (see LICENSE). It copies no code from other projects; it installs
and uses these packages, each under its own licence. Setup downloads them from their official sources.

| Package | Used for | Licence |
|---|---|---|
| [discord.js](https://github.com/discordjs/discord.js) and [@discordjs/voice](https://github.com/discordjs/discord.js/tree/main/packages/voice) | Discord bot, voice receive and playback (with DAVE end-to-end encryption) | Apache-2.0 |
| [prism-media](https://github.com/amishshah/prism-media), [opusscript](https://github.com/abalabahaha/opusscript), [@noble/ciphers](https://github.com/paulmillr/noble-ciphers) | Opus audio and voice encryption | Apache-2.0, MIT, MIT |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and the [Whisper](https://github.com/openai/whisper) model weights | Local speech-to-text | MIT |
| [Microsoft Presidio](https://github.com/microsoft/presidio) and [spaCy](https://github.com/explosion/spaCy) (with `en_core_web_lg`) | Finding and removing personal details | MIT |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) (`piper-tts`) | Local text-to-speech | GPL-3.0 (installed as a separate package, not bundled) |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) | The voice Bananas speaks with (runs offline, downloaded once by setup) | Apache-2.0 (model) and MIT (kokoro-onnx) |
| [eSpeak NG](https://github.com/espeak-ng/espeak-ng) (`espeakng-loader`) and [phonemizer](https://github.com/bootphon/phonemizer) | Turn text into sounds for Kokoro | GPL-3.0 (installed as separate packages, not bundled) |
| Piper voice `en_US-lessac-medium` | The backup voice | See the voice's MODEL_CARD downloaded next to it in `models/` |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), [uvicorn](https://github.com/encode/uvicorn), [pydantic](https://github.com/pydantic/pydantic), [NumPy](https://github.com/numpy/numpy) | Local MCP server and helpers | MIT, BSD-3-Clause, MIT, BSD-3-Clause |
| [Claude Code](https://github.com/anthropics/claude-code) | The thinking: answers and minutes, on your own Claude login | Anthropic's terms (installed separately) |
| NVIDIA cuBLAS / cuDNN wheels | GPU speed-up for Whisper | NVIDIA licence (installed separately) |
