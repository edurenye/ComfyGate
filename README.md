# ComfyGate

ComfyGate is a small middleware designed to connect a ComfyUI instance to LiteLLM via LiteLLM's "custom_llm_server" provider. Admins can upload ComfyUI workflow files and assign a key to each workflow. Those keys are exposed to LiteLLM as model names. When LiteLLM calls the middleware to generate images, ComfyGate executes the corresponding workflow on ComfyUI and returns the result.

This repo includes:
- docker-compose.yml (service: comfygate)
- server/ (FastAPI app)
- workflows/ (mounted volume where uploaded workflows are stored)

Important configuration:
- COMFYUI_URL: base URL of your ComfyUI instance (default: http://host.docker.internal:8188)
- COMFYUI_PROCESS_PATH: endpoint path on the ComfyUI server that will accept a workflow + inputs (default: /api/process)
- ADMIN_KEY: (optional) a simple API key to protect admin upload endpoints.

Note: ComfyUI's HTTP API and the structure of workflow payloads differ across versions and user setups. ComfyGate is intentionally written as a flexible pass-through: it loads a workflow JSON and forwards it together with "inputs" to COMFYUI. If your ComfyUI requires a different shape, update the mapping in server/app/main.py accordingly.

Getting started (local)
1. Create a .env with configuration (see .env.example).
2. Put or upload workflow JSON files into ./workflows (via UI endpoint or by placing files there).
3. Start:
   docker compose up --build

API endpoints
- POST /admin/upload
  - form fields: key (string), workflow (file), admin_key (string or header X-Admin-Key)
  - Saves file to ./workflows/{key}.json

- GET /admin/workflows
  - Lists uploaded workflow keys

- GET /v1/models
  - Returns JSON list of models. Each uploaded workflow key is exposed as a model id: comfygate-{key}

- POST /v1/generate
  - JSON body: { "model": "comfygate-mykey", "inputs": { ... } }
  - ComfyGate will map the model name to workflows/mykey.json and POST to COMFYUI_URL + COMFYUI_PROCESS_PATH with JSON:
    { "workflow": <workflow-json>, "inputs": <inputs> }
  - The ComfyUI response is forwarded back to the caller.

LiteLLM provider config example
LiteLLM supports a custom LLM server. Configure LiteLLM to point to ComfyGate's host URL (e.g. http://localhost:8080) — the provider expects endpoints like those above. Example (pseudo):

providers:
  custom_llm_server:
    url: "http://localhost:8080"
    # When your uploaded workflow keys are "cat-generator", "landscape-v1"
    # the model name passed to LiteLLM should be "comfygate-cat-generator" etc.

Example usage in practice:
- Upload workflow with key "cat-generator" (saved to workflows/cat-generator.json).
- LiteLLM lists models via GET /v1/models and sees "comfygate-cat-generator".
- LiteLLM calls POST /v1/generate with {"model":"comfygate-cat-generator","inputs":{"prompt":"a calico kitten"}}.
- ComfyGate looks up workflows/cat-generator.json, posts to ComfyUI, and returns generated images.

Extending / customizing
- If your ComfyUI expects a different payload for execution, edit server/app/main.py to transform the call payload appropriately.
- Add authentication, HTTPS, or task queue (Celery/RQ) for long-running runs.
