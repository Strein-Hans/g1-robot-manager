#!/usr/bin/env python3
"""G1 机器人 D435i 相机管理工具 - 后端服务"""

import io
import json
import threading
import time
import logging
from logging.handlers import RotatingFileHandler

import paramiko
import requests
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

app = Flask(__name__)

# ------------------------------------------------------------
# 日志配置
# ------------------------------------------------------------
logger = logging.getLogger("d435i_manager")
logger.setLevel(logging.INFO)
handler = RotatingFileHandler("d435i_manager.log", maxBytes=2 * 1024 * 1024, backupCount=3)
handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logger.addHandler(handler)
logger.addHandler(logging.StreamHandler())

# ------------------------------------------------------------
# 机器人连接管理器
# ------------------------------------------------------------
class RobotConnection:
    """管理到 G1 机器人的 SSH 连接"""

    def __init__(self):
        self._client = None
        self._sftp = None
        self.host = "192.168.123.164"
        self.username = "unitree"
        self.connected = False
        self._last_error = ""
        self._camera_active = False
        self._health_thread = None
        self._stop_health = threading.Event()

    # ----- 连接管理 -----

    def connect(self, host, username, password, timeout=10):
        self.disconnect()
        try:
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=host, username=username, password=password,
                timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
            )
            self._client = client
            self._sftp = client.open_sftp()
            self.host = host
            self.username = username
            self.connected = True
            self._last_error = ""

            # 检测系统信息
            _stdin, stdout, _stderr = client.exec_command(
                "uname -m && cat /etc/os-release 2>/dev/null | head -4 && "
                "ls /dev/video* 2>/dev/null || echo 'no-video-devices'",
                timeout=5,
            )
            info = stdout.read().decode("utf-8", errors="replace").strip()

            # 检测是否有 realsense 设备
            _stdin, stdout, _stderr = client.exec_command(
                "lsusb 2>/dev/null | grep -i realsense || echo 'no-realsense'",
                timeout=5,
            )
            rs_info = stdout.read().decode("utf-8", errors="replace").strip()

            logger.info(f"已连接到 {host}, 架构: {info[:200]}")

            # 启动健康检查
            self._stop_health.clear()
            self._health_thread = threading.Thread(target=self._health_check, daemon=True)
            self._health_thread.start()

            return {
                "success": True,
                "system_info": info,
                "realsense": "connected" if "RealSense" in rs_info else "not found",
            }
        except Exception as e:
            self._last_error = str(e)
            logger.error(f"连接失败: {e}")
            return {"success": False, "error": str(e)}

    def disconnect(self):
        self._stop_health.set()
        self._camera_active = False
        for obj in (self._sftp, self._client):
            if obj:
                try:
                    obj.close()
                except Exception:
                    pass
        self._sftp = None
        self._client = None
        self.connected = False

    def _health_check(self):
        """后台健康检查线程"""
        while not self._stop_health.wait(self._health_check_interval):
            if not self._client:
                self.connected = False
                break
            try:
                transport = self._client.get_transport()
                if transport is None or not transport.is_active():
                    self.connected = False
                    logger.warning("SSH 连接已断开")
                    break
            except Exception:
                self.connected = False
                break

    # ----- 命令执行 -----

    def execute(self, command, timeout=15):
        if not self._client:
            return {"success": False, "error": "未连接到机器人"}
        try:
            _stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
            out = stdout.read().decode("utf-8", errors="replace").strip()
            err = stderr.read().decode("utf-8", errors="replace").strip()
            exit_code = stdout.channel.recv_exit_status()
            logger.info(f"执行命令 (exit={exit_code}): {command[:120]}")
            return {"success": True, "stdout": out, "stderr": err, "exit_code": exit_code}
        except Exception as e:
            logger.error(f"命令执行失败: {e}")
            return {"success": False, "error": str(e)}

    def execute_bg(self, command):
        """后台执行命令 (不等待结果)"""
        if not self._client:
            return {"success": False, "error": "未连接到机器人"}
        try:
            _stdin, _stdout, _stderr = self._client.exec_command(
                f"nohup bash -c '{command}' > /tmp/d435i_bg.log 2>&1 &", timeout=3
            )
            logger.info(f"后台执行: {command[:120]}")
            return {"success": True, "message": "命令已在后台启动"}
        except Exception as e:
            logger.error(f"后台执行失败: {e}")
            return {"success": False, "error": str(e)}

    # ----- 高级操作 -----

    def check_camera(self):
        return self.execute(
            "lsusb | grep -i realsense && echo '---' && "
            "ls /dev/video* 2>/dev/null && echo '---' && "
            "ps aux | grep -E '(d435i_multi_stream|opencv_camera|realsense2_camera)' | grep -v grep",
            timeout=5,
        )

    def start_camera(self, width=1280, height=720, port=8080):
        self.stop_camera()
        check = self.execute("test -f ~/d435i_multi_stream.py && echo 'exists' || echo 'missing'", timeout=3)
        if "missing" in check.get("stdout", ""):
            return {"success": False, "error": "机器人上未找到 d435i_multi_stream.py"}
        bg_result = self.execute_bg(f"python3 ~/d435i_multi_stream.py {width} {height} {port}")
        if bg_result["success"]:
            self._camera_active = True
            time.sleep(2)
            verify = self.execute("curl -s -o /dev/null -w '%{http_code}' http://localhost:8080/status 2>/dev/null || echo 'fail'", timeout=5)
            if verify.get("stdout", "fail") == "200":
                return {"success": True, "message": f"相机已启动 {width}x{height} @ :{port}"}
            else:
                return {"success": True, "message": "相机正在启动中，请稍后刷新"}
        return bg_result

    def stop_camera(self):
        self.execute("pkill -f d435i_multi_stream; pkill -f opencv_camera_stream", timeout=5)
        self._camera_active = False
        return {"success": True, "message": "相机推流已停止"}

    def stop_master_service(self):
        cmds = (
            "echo '123' | sudo -S systemctl stop master_service 2>/dev/null; "
            "echo '123' | sudo -S systemctl disable master_service 2>/dev/null; "
            "echo 'stopped'; "
            "ps -ef | grep 'master_service' | grep -v grep || echo 'no-master-service-running'"
        )
        result = self.execute(cmds, timeout=10)
        if result["success"]:
            return {"success": True, "message": "master_service 已停止并禁用", "detail": result["stdout"]}
        return result

    def config_proxy(self, proxy_host, proxy_port):
        cmds = (
            f"export http_proxy=http://{proxy_host}:{proxy_port}; "
            f"export https_proxy=http://{proxy_host}:{proxy_port}; "
            f"echo 'Proxy configured: {proxy_host}:{proxy_port}'; "
            f"curl -s -o /dev/null -w '%{{http_code}}' --connect-timeout 5 https://github.com 2>&1 || echo 'proxy-test-failed'"
        )
        return self.execute(f"bash -c '{cmds}'", timeout=10)

    def get_status(self):
        cmds = (
            "echo '===UPTIME==='; uptime; "
            "echo '===MEMORY==='; free -m | head -3; "
            "echo '===DISK==='; df -h / | tail -1; "
            "echo '===CAMERA==='; lsusb | grep -i realsense || echo 'no-camera'; "
            "echo '===STREAM==='; curl -s http://localhost:8080/status 2>/dev/null || echo 'no-stream'; "
            "echo '===SERVICE==='; ps -ef | grep 'master_service' | grep -v grep | wc -l"
        )
        return self.execute(cmds, timeout=8)


# ------------------------------------------------------------
# 全局实例
# ------------------------------------------------------------
robot = RobotConnection()

# ------------------------------------------------------------
# 路由 - 页面
# ------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


# ------------------------------------------------------------
# 路由 - 连接管理 API
# ------------------------------------------------------------

@app.route("/api/connect", methods=["POST"])
def api_connect():
    data = request.json
    result = robot.connect(
        host=data.get("host", "192.168.123.164"),
        username=data.get("username", "unitree"),
        password=data.get("password", "123"),
    )
    return jsonify(result)


@app.route("/api/disconnect", methods=["POST"])
def api_disconnect():
    robot.disconnect()
    return jsonify({"success": True})


@app.route("/api/status")
def api_status():
    if not robot.connected:
        return jsonify({"connected": False})
    result = robot.get_status()
    return jsonify({
        "connected": True,
        "host": robot.host,
        "username": robot.username,
        "camera_active": robot._camera_active,
        "raw_status": result,
    })


# ------------------------------------------------------------
# 路由 - 相机控制 API
# ------------------------------------------------------------

@app.route("/api/camera/check", methods=["POST"])
def api_camera_check():
    return jsonify(robot.check_camera())


@app.route("/api/camera/start", methods=["POST"])
def api_camera_start():
    data = request.json or {}
    result = robot.start_camera(
        width=data.get("width", 1280),
        height=data.get("height", 720),
        port=data.get("port", 8080),
    )
    return jsonify(result)


@app.route("/api/camera/stop", methods=["POST"])
def api_camera_stop():
    return jsonify(robot.stop_camera())


# ------------------------------------------------------------
# 路由 - 服务管理 API
# ------------------------------------------------------------

@app.route("/api/service/master/stop", methods=["POST"])
def api_master_service_stop():
    return jsonify(robot.stop_master_service())


# ------------------------------------------------------------
# 路由 - 代理配置 API
# ------------------------------------------------------------

@app.route("/api/proxy/config", methods=["POST"])
def api_proxy_config():
    data = request.json
    return jsonify(robot.config_proxy(
        proxy_host=data.get("host", "192.168.112.25"),
        proxy_port=data.get("port", 7890),
    ))


# ------------------------------------------------------------
# 路由 - 通用命令执行 API
# ------------------------------------------------------------

@app.route("/api/exec", methods=["POST"])
def api_exec():
    data = request.json
    result = robot.execute(data.get("command", ""), timeout=data.get("timeout", 15))
    return jsonify(result)


# ------------------------------------------------------------
# 路由 - 运动控制 API
# ------------------------------------------------------------

LOCO_BIN = "~/unitree_sdk2/build/bin/g1_loco_client"
ARM_BIN = "~/unitree_sdk2/build/bin/g1_arm_action_example"
DDS_IFACE = "eth0"  # DDS 通信网卡（master_service 监听 eth0, 非 lo）
LOCO_TIMEOUT = 15
ARM_TIMEOUT = 20


@app.route("/api/loco", methods=["POST"])
def api_loco():
    """执行运动控制命令"""
    data = request.json or {}
    cmd = data.get("command", "")
    params = data.get("params", {})

    # 构建 CLI 参数
    cli_args = []
    if cmd == "Move":
        vx = params.get("vx", 0)
        vy = params.get("vy", 0)
        vyaw = params.get("vyaw", 0)
        continuous = params.get("continuous", False)
        cli_args.append(f'--move={vx},{vy},{vyaw}')
        if continuous:
            cli_args.append('--switch_move_mode=true')
    elif cmd == "SetVelocity":
        vx = params.get("vx", 0)
        vy = params.get("vy", 0)
        omega = params.get("omega", 0)
        duration = params.get("duration", 1.0)
        cli_args.append(f'--set_velocity={vx},{vy},{omega},{duration}')
    elif cmd == "SetFsmId":
        cli_args.append(f'--set_fsm_id={params.get("fsm_id", 0)}')
    elif cmd == "SetBalanceMode":
        cli_args.append(f'--set_balance_mode={params.get("balance_mode", 0)}')
    elif cmd == "SetSwingHeight":
        cli_args.append(f'--set_swing_height={params.get("swing_height", 0.0)}')
    elif cmd == "SetStandHeight":
        cli_args.append(f'--set_stand_height={params.get("stand_height", 0.0)}')
    elif cmd == "ContinuousGait":
        cli_args.append(f'--continous_gait={"true" if params.get("flag", False) else "false"}')
    elif cmd == "SwitchMoveMode":
        cli_args.append(f'--switch_move_mode={"true" if params.get("flag", False) else "false"}')
    elif cmd == "SetSpeedMode":
        cli_args.append(f'--set_speed_mode={params.get("speed_mode", 0)}')
    elif cmd == "ShakeHand":
        cli_args.append('--shake_hand')
    elif cmd == "WaveHand":
        cli_args.append('--wave_hand')
    elif cmd == "WaveHandTurn":
        cli_args.append('--wave_hand_with_turn')
    elif cmd == "SetTaskId":
        cli_args.append(f'--set_task_id={params.get("task_id", 0)}')

    # 无参/查询命令统一通过映射表转换为 CLI 参数
    _cmd_map = {
        "Damp": "damp", "Start": "start", "Squat": "squat", "Sit": "sit",
        "StandUp": "stand_up", "ZeroTorque": "zero_torque", "StopMove": "stop_move",
        "HighStand": "high_stand", "LowStand": "low_stand", "BalanceStand": "balance_stand",
        "GetFsmId": "get_fsm_id", "GetFsmMode": "get_fsm_mode",
        "GetBalanceMode": "get_balance_mode", "GetSwingHeight": "get_swing_height",
        "GetStandHeight": "get_stand_height", "GetPhase": "get_phase",
    }
    if cmd in _cmd_map:
        cli_args.append(f'--{_cmd_map[cmd]}')

    if not cli_args:
        return jsonify({"success": False, "error": f"未知命令: {cmd}"})

    # 清理可能残留的旧 loco 进程（避免堆积）
    robot.execute("pkill -f g1_loco_client 2>/dev/null; true", timeout=3)

    full_cmd = f"cd ~/unitree_sdk2/build/bin && timeout {LOCO_TIMEOUT} {LOCO_BIN} --network_interface={DDS_IFACE} {' '.join(cli_args)} 2>&1"
    logger.info(f"运动控制命令: {full_cmd[:150]}")
    result = robot.execute(full_cmd, timeout=LOCO_TIMEOUT + 3)
    return jsonify(result)


@app.route("/api/loco/status")
def api_loco_status():
    """查询运动状态 (fsm_id + fsm_mode)"""
    if not robot.connected:
        return jsonify({"connected": False})

    queries = "--get_fsm_id --get_fsm_mode"
    cmd = f"cd ~/unitree_sdk2/build/bin && timeout 25 {LOCO_BIN} --network_interface={DDS_IFACE} {queries} 2>&1"
    result = robot.execute(cmd, timeout=30)

    out = result.get("stdout", "")
    status = {"connected": True}
    for line in out.split("\n"):
        line = line.strip()
        if "fsm_id:" in line and "Processing" not in line:
            try:
                status["fsm_id"] = int(line.split("fsm_id:")[-1].strip())
            except ValueError:
                pass
        elif "fsm_mode:" in line and "Processing" not in line:
            try:
                status["fsm_mode"] = int(line.split("fsm_mode:")[-1].strip())
            except ValueError:
                pass

    status.setdefault("fsm_id", -1)
    status.setdefault("fsm_mode", -1)
    return jsonify(status)


# ------------------------------------------------------------
# 路由 - 手臂动作 API
# ------------------------------------------------------------

# 预设动作列表（从 g1_arm_action_example --list 解析）
ARM_ACTIONS = [
    {"id": 99, "name": "恢复初始位姿", "cli_name": "release_arm"},
    {"id": 1, "name": "转体挥手", "cli_name": "turn_back_wave", "fsm": [500, 501]},
    {"id": 11, "name": "双手飞吻", "cli_name": "blow_kiss_with_both_hands"},
    {"id": 12, "name": "左手飞吻", "cli_name": "blow_kiss_with_left_hand"},
    {"id": 13, "name": "右手飞吻", "cli_name": "blow_kiss_with_right_hand"},
    {"id": 15, "name": "双手平举", "cli_name": "both_hands_up"},
    {"id": 17, "name": "鼓掌", "cli_name": "clamp"},
    {"id": 18, "name": "击掌", "cli_name": "high_five"},
    {"id": 19, "name": "拥抱", "cli_name": "hug"},
    {"id": 20, "name": "双手比心", "cli_name": "make_heart_with_both_hands", "mode": [5, 6]},
    {"id": 21, "name": "右手比心", "cli_name": "make_heart_with_right_hand", "mode": [5, 6]},
    {"id": 22, "name": "双手打X", "cli_name": "refuse"},
    {"id": 23, "name": "右手平举", "cli_name": "right_hand_up"},
    {"id": 24, "name": "动感光波", "cli_name": "ultraman_ray"},
    {"id": 25, "name": "胸前挥手", "cli_name": "wave_under_head"},
    {"id": 26, "name": "高举挥手", "cli_name": "wave_above_head"},
    {"id": 27, "name": "握手", "cli_name": "shake_hand"},
    {"id": 28, "name": "左拳击", "cli_name": "box_left_hand_win", "mode": [5, 6]},
    {"id": 29, "name": "右拳击", "cli_name": "box_right_hand_win", "mode": [5, 6]},
    {"id": 30, "name": "双拳击", "cli_name": "box_both_hand_win", "mode": [5, 6]},
    {"id": 33, "name": "右手抚胸", "cli_name": "right_hand_on_heart"},
    {"id": 34, "name": "双手右偏平举", "cli_name": "both_hands_up_deviate_right"},
    {"id": 36, "name": "前推", "cli_name": "forward_push", "mode": [5, 6]},
]


@app.route("/api/arm/actions")
def api_arm_actions():
    """动态获取可用动作列表（预设 + 示教）"""
    if not robot.connected:
        return jsonify({"preset": ARM_ACTIONS, "custom": []})

    cmd = f"cd ~/unitree_sdk2/build/bin && timeout 15 {ARM_BIN} -n {DDS_IFACE} -l 2>&1"
    result = robot.execute(cmd, timeout=20)
    out = result.get("stdout", "")

    # 解析预设动作列表
    parsed_preset = []
    parsed_custom = []
    try:
        # 提取 [[{...}], [{...}]] 结构
        import re
        match = re.search(r'\[\[(.*?)\]\s*,\s*\[(.*?)\]\]', out, re.DOTALL)
        if match:
            preset_str = "[" + match.group(1) + "]"
            custom_str = "[" + match.group(2) + "]"
            raw_preset = json.loads(preset_str)
            raw_custom = json.loads(custom_str)

            # 构建预设动作（优先用本地中文名，回退到机器人返回的英文名）
            local_map = {a["id"]: a for a in ARM_ACTIONS}
            for item in raw_preset:
                aid = item.get("id")
                local = local_map.get(aid, {})
                parsed_preset.append({
                    "id": aid,
                    "name": local.get("name", item.get("name", f"动作{aid}")),
                    "cli_name": item.get("name", ""),
                    "fsm": item.get("fsm"),
                    "mode": item.get("mode_machine"),
                })

            for item in raw_custom:
                parsed_custom.append({
                    "name": item.get("name", ""),
                    "time": item.get("time", 0),
                })
    except Exception as e:
        logger.warning(f"解析动作列表失败: {e}")

    return jsonify({"preset": parsed_preset or ARM_ACTIONS, "custom": parsed_custom})


@app.route("/api/arm/execute", methods=["POST"])
def api_arm_execute():
    """执行手臂动作"""
    if not robot.connected:
        return jsonify({"success": False, "error": "未连接到机器人"})
    data = request.json or {}
    action_id = data.get("id")
    action_name = data.get("name")

    if action_id is not None:
        cmd = f"cd ~/unitree_sdk2/build/bin && timeout {ARM_TIMEOUT} {ARM_BIN} -n {DDS_IFACE} -i {int(action_id)} 2>&1"
    elif action_name:
        cmd = f"cd ~/unitree_sdk2/build/bin && timeout {ARM_TIMEOUT} {ARM_BIN} -n {DDS_IFACE} --name \"{action_name}\" 2>&1"
    else:
        return jsonify({"success": False, "error": "缺少 id 或 name 参数"})

    logger.info(f"手臂动作: {cmd[:150]}")
    result = robot.execute(cmd, timeout=ARM_TIMEOUT + 3)
    return jsonify(result)


@app.route("/api/arm/stop", methods=["POST"])
def api_arm_stop():
    """停止自定义动作"""
    if not robot.connected:
        return jsonify({"success": False, "error": "未连接到机器人"})
    cmd = f"cd ~/unitree_sdk2/build/bin && timeout 10 {ARM_BIN} -n {DDS_IFACE} --stop 2>&1"
    result = robot.execute(cmd, timeout=15)
    return jsonify(result)


# ------------------------------------------------------------

def _proxy_stream(stream_name):
    """代理机器人的 MJPEG 流"""
    url = f"http://{robot.host}:8080/{stream_name}"
    logger.info(f"开始代理流: {url}")
    session = requests.Session()
    try:
        resp = session.get(url, stream=True, timeout=5)
        if resp.status_code != 200:
            yield f"--error\r\nContent-Type: text/plain\r\n\r\n流 {stream_name} 不可用 ({resp.status_code})\r\n"
            return
        for chunk in resp.iter_content(chunk_size=8192):
            yield chunk
    except requests.ConnectionError:
        yield f"--error\r\nContent-Type: text/plain\r\n\r\n无法连接到机器人 {robot.host}:8080\r\n"
    except Exception as e:
        yield f"--error\r\nContent-Type: text/plain\r\n\r\n流代理异常: {e}\r\n"
    finally:
        session.close()


for _name in ("color", "depth", "infra1", "infra2"):
    def _make_stream(name):
        def handler():
            return Response(
                stream_with_context(_proxy_stream(name)),
                mimetype="multipart/x-mixed-replace; boundary=frame",
                headers={"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"},
            )
        return handler
    app.add_url_rule(f"/api/stream/{_name}", f"stream_{_name}", _make_stream(_name))


@app.route("/api/snapshot/<name>")
def snapshot(name):
    """获取单帧截图"""
    valid = {"color", "depth", "infra1", "infra2"}
    if name not in valid:
        return jsonify({"error": f"无效的流名称，可选: {valid}"}), 400
    try:
        resp = requests.get(f"http://{robot.host}:8080/snapshot?name={name}", timeout=5)
        if resp.status_code != 200:
            return jsonify({"error": f"获取失败 ({resp.status_code})"}), 502
        return Response(resp.content, mimetype="image/jpeg")
    except Exception as e:
        return jsonify({"error": str(e)}), 502


# ------------------------------------------------------------
# 健康检查 & 日志
# ------------------------------------------------------------

@app.route("/api/health")
def health():
    return jsonify({
        "robot_connected": robot.connected,
        "robot_host": robot.host,
        "camera_active": robot._camera_active,
        "last_error": robot._last_error,
    })


@app.route("/api/logs")
def api_logs():
    try:
        with open("d435i_manager.log", "r", encoding="utf-8") as f:
            lines = f.readlines()[-100:]
        return jsonify({"logs": lines})
    except FileNotFoundError:
        return jsonify({"logs": []})


# ------------------------------------------------------------
# 启动
# ------------------------------------------------------------

if __name__ == "__main__":
    print(r"""
  +------------------------------------------+
  |   G1 机器人 D435i 相机管理工具          |
  |                                          |
  |   浏览器打开: http://localhost:5000      |
  |                                          |
  |   机器人: 192.168.123.164                |
  |   用户:   unitree                        |
  +------------------------------------------+
    """)
    app.run(host="0.0.0.0", port=5000, debug=True)
