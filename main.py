import uvicorn
from backend.config import PORT

if __name__ == "__main__":
    print(f"Starting BTechX Full-Stack Server at http://127.0.0.1:{PORT}")
    print(f"Login page: http://127.0.0.1:{PORT}/login.html")
    uvicorn.run("backend.app:app", host="127.0.0.1", port=PORT, reload=True, reload_dirs=["backend"])
