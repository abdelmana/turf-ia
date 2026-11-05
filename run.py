"""Lance l'application : python run.py [--port 8765]  puis ouvrir http://127.0.0.1:8765"""
import argparse

import uvicorn

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args()
    uvicorn.run("backend.app:app", host="127.0.0.1", port=a.port)
