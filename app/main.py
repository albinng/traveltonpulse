from fastapi import FastAPI

app = FastAPI(title="TraveltonPulse")


@app.get("/health")
def health():
    return {"ok": True}
