if ($env:PYTHON_EXE) { $py = $env:PYTHON_EXE } else { $py = 'python' }
$root = 'PROJECT_ROOT\chat_bridge'
$log = Join-Path $root 'logs\life_flow.log'
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
& $py (Join-Path $root 'tools\life_flow.py') --once *>> $log
