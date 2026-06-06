# G1 机器人综合管理工具 — 开发日志

> 日期: 2026-06-06  
> 项目路径: `E:\d435i_manager\`  
> 目标: 为 Unitree G1 机器人构建 Web 图形化管理界面，集成相机、运动控制、手臂动作三大模块

---

## 一、项目架构

```
E:\d435i_manager\
├── app.py                    # Flask 后端 (API + SSH 代理)
├── templates\
│   └── index.html            # 前端 UI (单页应用)
├── tests\
│   ├── loco_basic_api_test.md  # 运动控制测试用例
│   └── arm_action_test.md      # 手臂动作测试用例
├── requirements.txt          # Python 依赖
├── start.bat                 # Windows 一键启动
├── d435i_manager.log         # 运行日志
└── DEVELOPMENT_LOG.md        # 本文件
```

**技术栈**: Flask + Paramiko (SSH) + 原生 HTML/CSS/JS，单文件部署，debug 模式自动重载

**通信链路**: 浏览器 → Flask API → SSH(paramiko) → G1 机器人 (192.168.123.164) → DDS/CycloneDDS → 内置服务

---

## 二、三大功能模块

### 2.1 D435i 相机管理

| 功能 | 实现方式 |
|------|----------|
| 四路视频流 | RGB / Depth / Infra1 / Infra2 MJPEG 代理 |
| 画面切换 | 右上角下拉框，支持全部/单路切换 |
| 相机启停 | SSH 远程控制 `d435i_multi_stream.py` |
| 截图/全屏 | 单帧 JPEG 下载 + 全屏模态框 |

**机器人端**: `python3 ~/d435i_multi_stream.py 1280 720 8080` (pyrealsense2 + OpenCV)

### 2.2 运动控制

#### 模式切换
- 统一 FSM ID 下拉框 (11 个模式: 0/1/2/3/4/500/501/702/706/801/802)
- 调用 `SetFsmId(id)` → `g1_loco_client --network_interface=eth0 --set_fsm_id=N`

#### 方向控制 (D-Pad)
- 3×3 方向键网格 + 步速选择 (0.15~1.0 m/s)
- 键盘支持: W/S前后, A/D左右移, Q/E旋转, 空格停止
- 持续移动模式 / 持续步态 复选框

#### 实时状态
- FSM ID + FSM Mode 3 秒轮询
- 中文标签映射 (如 "802: 走跑运控")
- 电机未上电警告横幅 (FSM ID=65535)

#### 关键修复
- **网络接口**: DDS 通信需走 `eth0` 非 `lo`（master_service 监听 eth0）
- **CLI 参数映射**: 修复 `ZeroTorque` → `--zerotorque`(错) → `--zero_torque`(正确)

### 2.3 手臂动作

#### 预设动作 (23 个)
- 动态按钮网格，按 ID 调用 `ExecuteAction(id)` (阻塞执行)
- 恢复初始位姿(99) / 飞吻(11/12/13) / 平举(15) / 鼓掌(17) / 击掌(18) / 拥抱(19) / 比心(20/21) / 挥手(25/26) / 握手(27) / 拳击(28/29/30) 等

#### 示教动作 (动态获取)
- `ExecuteAction(name)` 非阻塞执行，支持 `StopCustomAction()` 停止
- 从机器人实时拉取列表: 腰鼓舞蹈(9.5s)、撒钱(8.1s) + 10 个录制动作
- "刷新列表"按钮更新可用动作

#### 错误码处理
- 7400: 话题被占用 | 7401: 手臂正举起 | 7402: ID不存在 | 7404: FSM不可触发
- `g1_arm_action_example -n eth0` 二进制已内置错误翻译

---

## 三、API 端点一览

| 端点 | 方法 | 功能 |
|------|------|------|
| `/api/connect` | POST | SSH 连接机器人 |
| `/api/disconnect` | POST | 断开连接 |
| `/api/health` | GET | 连接状态 |
| `/api/exec` | POST | 执行任意 SSH 命令 |
| `/api/status` | GET | 综合系统状态 |
| **相机** | | |
| `/api/camera/start` | POST | 启动相机推流 |
| `/api/camera/stop` | POST | 停止相机推流 |
| `/api/camera/check` | POST | 检查相机状态 |
| `/api/stream/{name}` | GET | 视频流代理 (color/depth/infra1/infra2) |
| `/api/snapshot/{name}` | GET | 单帧截图 |
| **运动控制** | | |
| `/api/loco` | POST | 执行运动控制命令 |
| `/api/loco/status` | GET | 查询 FSM 状态 |
| **手臂动作** | | |
| `/api/arm/actions` | GET | 获取动作列表 (预设+示教) |
| `/api/arm/execute` | POST | 执行动作 (id 或 name) |
| `/api/arm/stop` | POST | 停止示教动作 |
| **服务管理** | | |
| `/api/service/master/stop` | POST | 停止 master_service |
| `/api/proxy/config` | POST | 配置代理 |

---

## 四、测试结果

### 运动控制 (12 个测试用例)

| 编号 | 接口 | 结果 |
|------|------|------|
| TC-06 | `ZeroTorque()` | **通过** (fsm_id: 1→0) |
| TC-07 | `Damp()` | **通过** (fsm_id: 0→1) |
| TC-02 | `StandUp()` | **通过** (fsm_id: 1→4) |
| TC-01 | `Start()` | 部分通过 (RPC OK, 状态机拒绝) |
| TC-08 | `Move()` | **通过** (含多方向 + 边界值) |
| TC-10 | `StopMove()` | **通过** |
| TC-12 | `ContinuousGait()` | **通过** (fsm_mode 0↔1 验证) |
| TC-03 | `Squat()` | **通过** (fsm_id: 501→2) |
| TC-04~05,09,11 | 待执行 | — |

### 手臂动作

| 编号 | ID | 动作 | 结果 |
|------|-----|------|------|
| ARM-02 | 15 | 双手平举 | **通过** |

---

## 五、已知问题与待办

| 项目 | 状态 | 说明 |
|------|------|------|
| Flask 自动重载导致 SSH 断连 | 待修复 | debug 模式重启丢失 paramiko session |
| SSH session 超时 | 待优化 | 需加 keepalive 或自动重连 |
| 运动控制剩余测试 | 待执行 | TC-04/05/09/11 |
| 手臂动作全量测试 | 待执行 | ARM-00~27 |
| DDS 上肢控制接口 | 未实现 | 需自主开发 `/arm_sdk` 话题发布 |
| 关闭手臂动作服务 | 未实现 | `RobotStateClient::ServiceSwitch` |
