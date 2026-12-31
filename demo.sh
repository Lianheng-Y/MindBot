#!/usr/bin/env bash
# Run the selected scene with a single backend.
set -e
cd "$(dirname "$0")"
source /opt/ros/lyrical/setup.bash
if [[ ! -f .local/yolox.onnx || ! -x .venv/bin/python ]]; then
    echo '缺少视觉权重或虚拟环境，请按 README.md 准备完整仿真。' >&2
    exit 1
fi
export MINDBOT_PROVIDER=${MINDBOT_PROVIDER:-ollama}
export MINDBOT_NAV=nav2 MINDBOT_DB=${MINDBOT_DB:-.local/model-nav.sqlite3}
model=''
web=''
case "$MINDBOT_PROVIDER" in
    ollama)
        [[ -x .local/bin/ollama ]] || { echo '缺少 .local/bin/ollama'; exit 1; }
        export OLLAMA_HOST=127.0.0.1:11448 MINDBOT_MODEL=${MINDBOT_MODEL:-qwen2.5:1.5b} ;;
    openai) : "${MINDBOT_MODEL:?请设置模型名}" "${OPENAI_API_KEY:?请配置 OpenAI 密钥}" ;;
    rules) unset MINDBOT_MODEL ;;
    *) echo '未知规划服务'; exit 1 ;;
esac

stop_demo() {
    if [[ -n $web ]]; then
        kill -TERM "$web" 2>/dev/null || true
        wait "$web" || true
    fi
    kill -INT -- "-$sim" 2>/dev/null || true
    [[ -z $model ]] || kill -TERM "$model" 2>/dev/null || true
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

echo '正在启动 Gazebo、Nav2 和任务服务，日志位于 .local/ 下。'
set -m
if [[ $MINDBOT_PROVIDER == ollama ]]; then
    env -u OPENAI_API_KEY HOME="$PWD/.local" OLLAMA_MODELS="$PWD/.local/models" .local/bin/ollama serve >.local/ollama.log 2>&1 &
    model=$!
fi
env -u OPENAI_API_KEY .venv/bin/python simulate.py >.local/gazebo.log 2>&1 &
sim=$!
trap stop_demo EXIT
trap 'exit 0' INT TERM
if [[ -n $model ]]; then
    payload=$(.venv/bin/python -c 'import os,json;print(json.dumps(dict(model=os.environ["MINDBOT_MODEL"],stream=False)))')
    curl -fs --retry 10 --retry-connrefused --retry-delay 1 "http://$OLLAMA_HOST/api/generate" \
        -d "$payload" >/dev/null || { echo '加载模型失败，请检查 .local/ollama.log'; exit 1; }
fi
.venv/bin/python -m uvicorn mindbot.web:app --port 8123 --no-access-log &
web=$!
wait -n
