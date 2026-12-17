#!/usr/bin/env bash
# Run the full lab demo with the project-local Ollama installation.
set -e
cd "$(dirname "$0")"
source /opt/ros/lyrical/setup.bash
if [[ ! -x .local/bin/ollama || ! -f .local/yolox.onnx || ! -x .venv/bin/python ]]; then
    echo '缺少本地模型服务、视觉权重或虚拟环境，请按 README.md 准备完整仿真。' >&2
    exit 1
fi
export OLLAMA_HOST=127.0.0.1:11448 MINDBOT_MODEL=qwen2.5:1.5b
export MINDBOT_NAV=nav2 MINDBOT_DB=.local/model-nav.sqlite3

stop_demo() {
    if [[ -n $web ]]; then
        kill -TERM "$web" 2>/dev/null || true
        wait "$web" || true
    fi
    kill -INT -- "-$sim" 2>/dev/null || true
    kill -TERM "$model" 2>/dev/null || true
    # ROS components can outlive the launch process. Only clean up our own group.
    for i in {1..60}; do
        kill -0 -- "-$sim" 2>/dev/null || break
        sleep .1
    done
    if kill -TERM -- "-$sim" 2>/dev/null; then
        sleep 1
        kill -KILL -- "-$sim" 2>/dev/null || true
    fi
    wait
}

echo '正在启动 Gazebo、Nav2 并加载模型，日志位于 .local/ 下。'
set -m
HOME="$PWD/.local" OLLAMA_MODELS="$PWD/.local/models" .local/bin/ollama serve >.local/ollama.log 2>&1 &
model=$!
.venv/bin/python simulate.py >.local/gazebo.log 2>&1 &
sim=$!
trap stop_demo EXIT
trap 'exit 0' INT TERM
curl -fs --retry 10 --retry-connrefused --retry-delay 1 "http://$OLLAMA_HOST/api/generate" \
    -d '{"model":"qwen2.5:1.5b","stream":false}' >/dev/null || { echo '加载模型失败，请检查 .local/ollama.log'; exit 1; }
.venv/bin/python -m uvicorn mindbot.web:app --port 8123 --no-access-log &
web=$!
wait -n
