# Yubi MarketMaker AI — React + Vite Frontend

Institutional dark-themed quantitative trading terminal UI for **Yubi MarketMaker AI** (Problem Statement 3 – Adversarial Market-Making Agent).

> **Note:** All trading logic, limit order book matching, risk guardrails, analytics, and SQLite persistence live strictly in the Python FastAPI backend (`http://127.0.0.1:8000`). This frontend only renders telemetry and dispatches commands over REST.

## Tech Stack

- **Framework:** React 18 + Vite 5 (JavaScript)
- **Routing:** `react-router-dom`
- **HTTP Client:** `axios` (configured via `VITE_API_BASE_URL`)
- **Charts & Icons:** `plotly.js`, `react-plotly.js`, `lucide-react`
- **Styling:** Custom CSS (`global.css`, `dashboard.css`, `components.css`) with deep navy glassmorphism

## Setup & Run Commands

### 1. Configure Environment
```powershell
cd frontend
Copy-Item .env.example .env
```

### 2. Install Dependencies
```powershell
npm install
```

### 3. Start the FastAPI Backend (from repository root, separate terminal)
```powershell
.\venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"
uvicorn marketmaker.api.routes:app --host 127.0.0.1 --port 8000
```

### 4. Start the React + Vite Dev Server
```powershell
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173` in your browser.

### 5. Production Build Check
```powershell
cd frontend
npm run build
```

