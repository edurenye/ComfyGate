import os
import json
from pathlib import Path
from typing import Optional, Dict, Any

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request, Header
from fastapi.responses import JSONResponse
import httpx

WORKFLOWS_DIR = Path(os.environ.get("WORKFLOWS_DIR", "/app/workflows"))
WORKFLOWS_DIR.mkdir(parents=True, exist_ok=True)

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://host.docker.internal:8188")
COMFYUI_PROCESS_PATH = os.environ.get("COMFYUI_PROCESS_PATH", "/api/process")
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")

app = FastAPI(title="ComfyGate - ComfyUI -> LiteLLM middleware", version="0.1")

def workflow_path_for_key(key: str) -> Path:
    return WORKFLOWS_DIR / f"{key}.json"

def validate_key(key: str):
    if not key or len(key) > 128:
        raise HTTPException(status_code=400, detail="Invalid key")
    # allow letters, numbers, hyphen, underscore, dot
    import re
    if not re.match(r"^[A-Za-z0-9_.-]+$", key):
        raise HTTPException(status_code=400, detail="Key contains invalid characters")

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/admin/upload")
async def admin_upload(
    key: str = Form(...),
    workflow: UploadFile = File(...),
    request: Request = None,
    x_admin_key: Optional[str] = Header(None),
    admin_key: Optional[str] = Form(None),
):
    # simple authentication via ADMIN_KEY (if set)
    provided = x_admin_key or admin_key
    if ADMIN_KEY:
        if not provided or provided != ADMIN_KEY:
            raise HTTPException(status_code=401, detail="Invalid admin key")

    validate_key(key)
    content = await workflow.read()
    try:
        parsed = json.loads(content)
    except Exception:
        # save raw anyway, but warn
        raise HTTPException(status_code=400, detail="Workflow file is not valid JSON")

    p = workflow_path_for_key(key)
    with p.open("w", encoding="utf-8") as f:
        json.dump(parsed, f, indent=2)
    return {"status": "ok", "key": key, "path": str(p)}

@app.get("/admin/workflows")
async def list_workflows():
    items = []
    for p in WORKFLOWS_DIR.glob("*.json"):
        name = p.stem
        items.append({"key": name, "path": str(p)})
    return {"workflows": items}

@app.get("/v1/models")
async def list_models():
    # Each workflow is exposed as a model name: comfygate-{key}
    models = []
    for p in WORKFLOWS_DIR.glob("*.json"):
        key = p.stem
        model_name = f"comfygate-{key}"
        models.append({
            "id": model_name,
            "object": "model",
            "owned_by": "comfygate-admin",
            "name": model_name,
        })
    return {"object": "list", "data": models}

@app.post("/v1/generate")
async def generate(request: Request):
    """
    Expected JSON:
    {
      "model": "comfygate-<key>",
      "inputs": { ... }    # any JSON that will be forwarded to ComfyUI
      # optional other fields e.g. "seed", "width", "height"
    }

    ComfyGate will:
    - map model -> key by stripping comfygate- prefix
    - load workflows/<key>.json
    - POST to COMFYUI_URL + COMFYUI_PROCESS_PATH with body:
      { "workflow": <workflow_json>, "inputs": <inputs> }
    - return ComfyUI's response directly (wrapped minimally)
    """

    body = await request.json()
    model = body.get("model")
    if not model:
        raise HTTPException(status_code=400, detail="Missing 'model' in request body")
    prefix = "comfygate-"
    if model.startswith(prefix):
        key = model[len(prefix):]
    else:
        # allow direct keys as well
        key = model

    validate_key(key)
    wf_path = workflow_path_for_key(key)
    if not wf_path.exists():
        raise HTTPException(status_code=404, detail=f"Workflow not found for key: {key}")

    try:
        with wf_path.open("r", encoding="utf-8") as f:
            workflow_json = json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load workflow: {e}")

    inputs = body.get("inputs", {}) or {}
    # Build payload to ComfyUI — this is intentionally generic. Adjust it to your ComfyUI API shape.
    payload = {
        "workflow": workflow_json,
        "inputs": inputs,
    }
    # optionally pass other top-level fields through
    for k in ("seed", "width", "height", "steps"):
        if k in body:
            payload[k] = body[k]

    comfy_endpoint = COMFYUI_URL.rstrip("/") + COMFYUI_PROCESS_PATH
    async with httpx.AsyncClient(timeout=600.0) as client:
        try:
            resp = await client.post(comfy_endpoint, json=payload)
        except httpx.RequestError as e:
            raise HTTPException(status_code=502, detail=f"Error contacting ComfyUI: {str(e)}")

    if resp.status_code >= 400:
        # forward error body
        raise HTTPException(status_code=502, detail=f"ComfyUI error ({resp.status_code}): {resp.text}")

    # Try to parse JSON; if not JSON, return raw text
    try:
        comfy_resp = resp.json()
    except Exception:
        comfy_resp = {"raw": resp.text}

    # Unified response format for LiteLLM compatibility:
    result = {
        "id": f"comfygate-{key}",
        "object": "generation",
        "model": model,
        "outputs": comfy_resp,
    }
    return JSONResponse(content=result)
