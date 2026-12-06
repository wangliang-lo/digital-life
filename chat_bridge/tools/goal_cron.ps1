if ($env:PYTHON_EXE) { $py = $env:PYTHON_EXE } else { $py = 'python' }
$root = 'PROJECT_ROOT\chat_bridge'
$log = Join-Path $root 'logs\goal_engine.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
& $py (Join-Path $root 'tools\goal_engine.py') --once *>> $log
