"""Ollama adapter: localhost only, JSON-schema responses, PDF pages rendered locally."""
import base64
import io
import json
import time
import urllib.error
import urllib.request
from functools import lru_cache

from .client import Usage

BASE = "http://127.0.0.1:11434"


def request(path, payload=None, timeout=5):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        # Ignore environment proxy settings for this strictly local connection.
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read(2000).decode(errors="replace")
        raise RuntimeError(f"Local model request failed ({e.code}): {detail}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError("Cannot reach Ollama on this PC. Install/start Ollama, then use Check connection in AI setup.") from e


def model_status():
    try:
        with request("/api/tags") as response:
            models = json.load(response).get("models", [])
        return {"connected": True, "models": [m["name"] for m in models], "error": ""}
    except Exception as e:
        return {"connected": False, "models": [], "error": str(e)}


@lru_cache(maxsize=8)
def pdf_images(encoded):
    import pypdfium2 as pdfium
    images = []
    doc = pdfium.PdfDocument(base64.b64decode(encoded))
    try:
        if len(doc) > 8:
            raise ValueError("This build accepts at most 8 drawing pages per PDF. Split the drawing and run each part separately.")
        for i in range(len(doc)):
            page = doc[i]
            bitmap = page.render(scale=min(3, 2400 / max(page.get_size())))
            try:
                im = bitmap.to_pil().convert("RGB")
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                images.append(base64.b64encode(buf.getvalue()).decode())
            finally:
                bitmap.close()
                page.close()
    finally:
        doc.close()
    return tuple(images)


class LocalLLM:
    def __init__(self, model, log=None):
        self.model = model
        self.log = log or (lambda _: None)
        self.usage = Usage()

    def structured(self, name, schema, system, content, effort=None):
        if 'cloud' in self.model.lower():
            raise ValueError('Cloud models are disabled in this local-only build.')
        with request('/api/show', {'model': self.model}) as response:
            info = json.load(response)
        if info.get('remote_host') or info.get('remote_model'):
            raise ValueError('The selected Ollama model delegates to a remote service. Select a local vision model.')
        texts, images = [], []
        for block in content:
            if block["type"] == "text":
                texts.append(block["text"])
            elif block["type"] == "image":
                images.append(block["source"]["data"])
            elif block["type"] == "document":
                pages = pdf_images(block["source"]["data"])
                texts.append(f"Drawing {block.get('title', '')}: {len(pages)} page images, in page order.")
                images.extend(pages)
        if len(images) > 12:
            raise ValueError("At most 12 drawing images/pages per job in this build.")
        texts.append("Return one concise JSON object matching this schema. Omit optional fields when not applicable. "
                     "Do not repeat features or notes. End immediately after the JSON object.\n"
                     + json.dumps(schema.model_json_schema(), separators=(',', ':')))
        message = {"role": "user", "content": "\n\n".join(texts)}
        if images:
            message["images"] = images
        self.log(f"{name}: running {self.model} locally ({len(images)} image/page inputs)")
        t0 = time.monotonic()
        output_budget = 2000 if name in ('critic', 'drawing_review') else 6000
        payload = {"model": self.model, "messages": [{"role": "system", "content": system}, message],
                   "format": schema.model_json_schema(), "stream": False,
                   "options": {"temperature": 0.2, "repeat_penalty": 1.1, "num_ctx": 16384, "num_predict": output_budget}}
        with request("/api/chat", payload, timeout=600) as response:
            result = json.load(response)
        if result.get("error"):
            raise RuntimeError(result["error"])
        if result.get("done_reason") == "length":
            raise RuntimeError(f"{name}: model response exceeded its output budget. No partial result accepted.")
        elapsed = time.monotonic() - t0
        self.usage.calls += 1
        self.usage.seconds += elapsed
        self.usage.input_tokens += result.get("prompt_eval_count", 0)
        self.usage.output_tokens += result.get("eval_count", 0)
        self.usage.log.append({"call": name, "model": self.model, "seconds": round(elapsed, 1)})
        self.log(f"{name}: completed in {elapsed:.1f}s")
        return schema.model_validate_json(result["message"]["content"])
