@echo off
rem Run one introspection probe tick (Task Scheduler, every 30 minutes).
cd /d PROJECT_ROOT\chat_bridge
python -u tools\introspect.py --once >> logs\introspect.out.log 2>&1
