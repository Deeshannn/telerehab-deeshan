# Telerehab: edge, fog and cloud

Vision-based upper-limb telerehabilitation, Group 22, University of Peradeniya.

Follow the implementation guide phase by phase. Short version for one computer:

1. `cloud/`: create `.env`, then `docker compose up -d --build`
2. `fog/`: create `.env`, run `scripts/make-certs.sh IP`, then `docker compose up -d --build`
3. `edge/`: create `.venv` and `.env`, then `python -m uvicorn app.main:app --port 8000`
4. `edge/.venv/bin/python tests/e2e/drill.py` breaks the system on purpose and checks that nothing is lost
