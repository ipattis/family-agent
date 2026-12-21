# Hosting Qwen4 locally on Apple Silicon

**Recommendation: run `Qwen4-35B-A3B` with [oMLX](https://github.com/jundot/omlx), using the `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` weights, installed with Homebrew *with custom Metal kernels and grammar support*. Run it as a LaunchAgent on `127.0.0.1:8000`.** `macos/install.sh` does all of this. (The weights repo was renamed from `...-oQ4e`; the old name still redirects. The local folder and model id stay `Qwen4-35B-A3B-oQ4e`.)

Fallback: llama.cpp's `llama-server` with `ggml-org/Qwen4-35B-A3B-GGUF` (Q8_0 on Macs with 64 GB or more) and MTP self-speculative decoding (`./macos/install.sh --llm llamacpp`).

## Why this setup

| Factor | What it means for this app |
|---|---|
| **Model** | `Qwen4-35B-A3B` is the open-weight Qwen4 release (Dec 2026, Apache-2.0). It is a mixture-of-experts model: about 35B parameters, but only about 3.8B are active per token, so it decodes at the speed of a small model with the quality of a mid-size one. It has native 1M-token context and accepts images, so it could later read flyers. |
| **MLX vs llama.cpp** | On Apple Silicon, MLX-based runtimes decode clearly faster than llama.cpp's Metal backend for short-to-medium prompts. Published gaps are about 1.4× for dense models and up to about 3× for MoE models. Ollama switched its Apple Silicon engine to MLX in 2026 for this reason. Our prompts are short: one email plus about 2k tokens of context. That is MLX's strongest case. |
| **oMLX over plain mlx-lm** | oMLX ships custom Metal kernels for Qwen4's new attention and gated-residual layers. It offers a paged SSD KV-cache (the shared system prompt is cached across emails), can pin the model in memory, serves an OpenAI-compatible `/v1` API with JSON-schema structured output, and has a native menu-bar manager. According to the Qwen4 launch post, upstream `mlx-lm` support for the language model was still landing at release. |
| **Quantization** | `oQ4e` (about 4.5 bits, roughly 20–24 GB of weights) loses very little accuracy on extraction tasks and leaves plenty of room on a Mac Studio. If you have 128 GB or more and want maximum fidelity, convert the BF16 checkpoint to 8-bit with oMLX or mlx-vlm. That gives a small quality gain and about 1.5× slower decoding. |
| **Thinking mode** | Qwen4 uses `reasoning_effort` (`off`/`low`/`high`/`xhigh`; the default is `high`). The app sends `chat_template_kwargs: {"reasoning_effort": "low"}` on each request (configurable in Settings). Extraction does not need long chains of thought, and `low` is several times faster than `high`. In oMLX you can also set this per model in the admin panel at `/admin`. |
| **Structured output** | The app asks for a strict JSON schema (`response_format: json_schema`). oMLX and llama-server constrain decoding to it, so malformed JSON is close to impossible. If a server rejects the schema, the client retries without it and parses defensively. |

### Rough expectations on a Mac Studio
These are community figures for Qwen4-35B-A3B at 4-bit on M-series chips: about 85 tok/s single-stream without speculative decoding, and about 150 tok/s with a drafter. The Qwen4 launch post reports llama.cpp with MTP (3 draft tokens) running about 22% faster than without it. A typical school email takes 2–6 s end to end, so a backlog of 75 emails finishes in a few minutes, and steady-state scans every 15 minutes are close to instant.

## Manual commands

```bash
# oMLX (recommended)
brew tap jundot/omlx https://github.com/jundot/omlx
xcodebuild -downloadComponent MetalToolchain           # full Xcode; the kernels compile with it
brew install jundot/omlx/omlx --with-custom-kernel --with-grammar
hf download mlx-community/Qwen4-35B-A3B-oQ4e-mtp --local-dir ~/models/Qwen4-35B-A3B-oQ4e
omlx serve --model-dir ~/models --host 127.0.0.1 --port 8000
#   → base URL http://127.0.0.1:8000/v1, model id "Qwen4-35B-A3B-oQ4e"
#   → in http://127.0.0.1:8000/admin (or ~/.omlx/model_settings.json): pin the model and turn on
#     trust_remote_code for it (see "Tokenizer code" below)

# llama.cpp (fallback; better than MLX for very long prompts > ~30k tokens)
brew install llama.cpp
llama-server -hf ggml-org/Qwen4-35B-A3B-GGUF:Q8_0 --host 127.0.0.1 --port 8080 \
  --jinja -c 65536 -ngl 999 -fa on --spec-type draft-mtp --spec-draft-n-max 3 \
  --chat-template-kwargs '{"reasoning_effort":"low"}'
#   → base URL http://127.0.0.1:8080/v1
```

Any other OpenAI-compatible server works too, such as LM Studio's MLX engine, Ollama 0.19+ or `mlx_lm.server`. Set its base URL and model id under **Settings → Local model**, then click **Test connection**.

## If the model server requires an API key

Create a separate [oMLX sub-key](https://github.com/jundot/omlx/blob/main/omlx/admin/routes.py) for Family Agent. It can run the model without giving Family Agent administrator access. Keep authentication enabled.

In **Settings → Local model**, enter the key and choose **Test Connection**. The test uses a sample prompt and the values on screen. It leaves the saved connection unchanged. Choose **Save** to store the key in Keychain, then **Scan Mail**. Family Agent retries mail that was waiting when the model rejected access. You can leave the Gmail connection and scan history in place.

If you route model requests through a tracing proxy, its logs can include the family context, email text and model replies. Review the proxy's logging and retention settings before adding an inbox.

## Tokenizer code
Qwen4's tokenizer and image processor are Python files inside the model repo (`tokenization_qwen4.py`, `processing_qwen4.py`, `encoding_qwen4.py`, `qwen4_detector.py`). The MLX conversion ships them byte-for-byte identical to the official `Qwen/Qwen4-35B-A3B` repo. oMLX only runs code bundled with a model when `trust_remote_code` is on for that model, and it is off by default. So without it the model fails to load with "contains custom code which must be executed". `macos/install.sh` turns it on for this one model only. The tokenizer also imports `xgrammar`, which is why oMLX is installed `--with-grammar`. Without it the load fails with "requires the following packages ... xgrammar". A plain `pip install xgrammar` into oMLX is not enough, because the formula also patches the macOS wheel so it loads.

To check the files against Qwen's yourself, compare `git hash-object ~/models/Qwen4-35B-A3B-oQ4e/*.py` with the `oid` values from `https://huggingface.co/api/models/Qwen/Qwen4-35B-A3B/tree/main`.

## Keeping it up 24/7
- The LaunchAgents use `KeepAlive`, so a crashed server restarts within 15 s.
- Run `sudo pmset -a sleep 0 disksleep 0 autorestart 1` so the Mac never sleeps and comes back after a power cut. Enable automatic login too, because LaunchAgents start with the user session.
- If the model server is down during a scan, the app does **not** mark emails as processed. They are retried on the next scan.

## Caveats
Qwen4 was released days before this was written, so tooling is moving fast. The command-line flags for oMLX and the llama.cpp MTP flags come from the projects' launch documentation and may change. If a flag is rejected, check `oMLX --help` or `llama-server --help`. The rest of the app only depends on the OpenAI `/v1/chat/completions` endpoint.

Sources: [Qwen4 launch post (Hugging Face)](https://huggingface.co/blog/qwen4), [QwenLM/Qwen4](https://github.com/QwenLM/Qwen4), [oMLX](https://github.com/jundot/omlx), [MLX vs llama.cpp on Apple Silicon](https://yage.ai/share/mlx-apple-silicon-en-20260331.html), [Ollama/LM Studio/MLX on Mac](https://computingforgeeks.com/ollama-lm-studio-mlx-mac/).
