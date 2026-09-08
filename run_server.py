"""Start the swissnc web server: python run_server.py

Environment:
  SWISSNC_MODEL          model id reported by /api/config (default claude-fable-5-1)
  ANTHROPIC_API_KEY      presence is reported by /api/config
  SWISSNC_FAKE_PIPELINE  set to 1 to run a fake pipeline (UI/API testing without the orchestrator)
"""
import uvicorn

HOST = "127.0.0.1"
PORT = 8765

if __name__ == "__main__":
    print(f"swissnc server: http://{HOST}:{PORT}/  (API under /api)")
    uvicorn.run("swissnc.api.app:app", host=HOST, port=PORT, reload=False)
