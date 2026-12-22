@echo off
cd /d F:\FL\vowtune-song-funnel
echo Starting VowTune local preview on http://127.0.0.1:7895 ...
start "" http://127.0.0.1:7895
C:\veighna_studio\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 7895
