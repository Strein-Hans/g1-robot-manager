# 宇树 G1 咖啡外卖配送 — SRS 可实现方案

## 1. 系统架构

### 1.1 整体架构图

```
┌──────────────────────┐     WebSocket      ┌──────────────────────┐     DDS (Cyclone)     ┌──────────┐
│   Web UI (前端)       │ ◄═══════════════► │  C++ 控制后端 (Bridge) │ ◄═══════════════► │  G1 机器人  │
│   React/Vue + TS      │   JSON 消息协议    │  unitree_sdk2           │  rt/lowcmd        │            │
│   localhost:8080      │                    │  localhost:9000         │  rt/arm_sdk       │  Ubuntu    │
│                       │                    │                         │  rt/hand_sdk      │  20.04     │
└──────────────────────┘                    └──────────────────────┘  └──────────────────┘
```

### 1.2 技术栈

| 层级 | 技术选型 | 部署位置 | 说明 |
|------|----------|----------|------|
| Web UI 前端 | HTML/JS + 任意框架 | 操作员 PC (Windows/Linux) | 浏览器访问，不依赖机器人 SDK |
| C++ 控制后端 | C++17 + unitree_sdk2 + WebSocket 库 | 机器人载板 (Ubuntu 20.04) | 直接运行在 G1 上，通过 DDS 控制 |
| 通信桥 | WebSocket (JSON 协议) | 局域网 | Web UI → C++ Backend → DDS → G1 |
| 机器人 SDK | unitree_sdk2 v2 + Cyclone DDS | G1 机器人 | 已预装 |

### 1.3 为什么选此架构

- SDK 纯 C++，无 Python 绑定 → 不可直接从 Python/Node.js 调用
- G1 运行 Ubuntu，C++ 后端可直接部署在机器人上
- WebSocket 实现 UI 与后端的低延迟双向通信（< 200ms）
- JSON 协议简单可调试，与 PRD 中定义的消息格式一致

---

## 2. C++ 控制后端设计

### 2.1 核心类设计

```cpp
// g1_delivery_controller.h

class G1DeliveryController {
public:
    // === 生命周期 ===
    bool Initialize(const std::string& network_iface);  // 初始化 DDS + WebSocket
    void Run();                                          // 主循环
    void Shutdown();                                     // 清理资源

    // === 任务相关 ===
    void SetTaskParams(float table_x, float table_y, float table_yaw,
                       float grasp_x, float grasp_y, float grasp_z,
                       float dest_x, float dest_y, float dest_yaw);
    bool ValidateParams();                               // 校验参数合法性
    void StartDelivery();                                // 开始配送任务

    // === 动作阶段（由状态机驱动）===
    void ExecuteWalkToTable();                           // 阶段一：走向桌子
    void ExecuteGraspBag();                              // 阶段二：提起咖啡袋
    void ExecuteTurnAndDeliver();                         // 阶段三：转身配送

    // === 紧急控制 ===
    void EmergencyStop();                                // 紧急停止
    void Resume();                                       // 恢复

    // === 状态查询（UI 轮询/推送） ===
    nlohmann::json GetRobotState();                      // 获取完整状态
    std::string GetCurrentPhase();                       // 获取当前阶段
    int GetFsmId();                                      // 获取 FSM 状态

private:
    // 存储任务参数
    TaskParams params_;

    // 机器人接口
    std::unique_ptr<LocoClient> loco_client_;
    std::unique_ptr<publisher::ArmSdk> arm_sdk_pub_;
    std::unique_ptr<HandSdk> hand_sdk_;
    std::shared_ptr<subscription::LowState> lowstate_sub_;

    // WebSocket 服务
    std::unique_ptr<WebSocketServer> ws_server_;

    // 动作阶段状态机
    enum Phase { IDLE, WALKING_TO_TABLE, GRASPING, TURNING, DELIVERING, COMPLETED, ERROR };
    Phase current_phase_ = IDLE;
    bool emergency_stop_ = false;
};
```

### 2.2 WebSocket 消息协议

与 PRD 定义一致，JSON 格式：

```json
// UI → 后端
{"type": "connect", "ip": "192.168.1.100"}           // 连接
{"type": "set_params", "table": [1.5,0.0,0.0],       // 设置参数
                       "grasp": [1.5,0.3,0.8],
                       "dest": [3.0,0.0,1.57]}
{"type": "start_delivery"}                            // 开始配送
{"type": "estop"}                                     // 急停
{"type": "resume"}                                    // 恢复
{"type": "get_state"}                                 // 查询状态

// 后端 → UI
{"type": "connected", "device": "G1-001", "battery": 85}
{"type": "state", "phase": "WALKING_TO_TABLE", "fsm": 500,
                  "joints": {...}, "imu": {...}, "battery": 85}
{"type": "phase_changed", "from": "IDLE", "to": "WALKING_TO_TABLE"}
{"type": "completed", "duration": 95.3}
{"type": "error", "code": "GRASP_FAILED", "msg": "抓取失败，请检查"}
{"type": "estop_ack"}
```

---

## 3. 三步配送动作实现方案

### 3.1 阶段一：走向桌子（WALK_TO_TABLE）

**目标**：机器人从初始位置行走到桌子预设位置旁

```
┌─────────────────────────────────────────────────┐
│ 输入: table_x, table_y, table_yaw                │
│ 输出: 机器人站在桌子旁，偏差 ≤ 0.1m, ≤ 5°         │
└─────────────────────────────────────────────────┘
```

**实现步骤**：

```cpp
void G1DeliveryController::ExecuteWalkToTable() {
    current_phase_ = WALKING_TO_TABLE;
    NotifyUI("phase_changed", "WALKING_TO_TABLE");

    // Step 1: 确保站立行走模式
    loco_client_->BalanceStand();              // 平衡站立
    std::this_thread::sleep_for(500ms);
    loco_client_->Start();                     // FSM ID=500 行走模式
    std::this_thread::sleep_for(500ms);
    loco_client_->ContinuousGait(true);        // 持续步态

    // Step 2: 计算机器人到桌子的方向向量
    // 注：此处使用开环速度控制。实际需根据 odom/IMU 做闭环
    float dx = params_.table_x - current_odom_x;   // 需从 LowState 推算
    float dy = params_.table_y - current_odom_y;
    float distance = std::sqrt(dx*dx + dy*dy);
    float target_yaw = std::atan2(dy, dx);

    // Step 3: 先转向桌子方向
    float turn_time = 2.0f;  // 转身时间
    loco_client_->Move(0.0f, 0.0f, 0.5f);     // 原地旋转
    // 轮询 IMU 直到朝向误差 < 5°
    while (std::abs(current_yaw - target_yaw) > 0.087) {  // 5° = 0.087 rad
        UpdateRobotState();
        std::this_thread::sleep_for(50ms);
        NotifyUIPose(current_odom_x, current_odom_y, current_yaw);
    }

    // Step 4: 直线走向桌子
    loco_client_->Move(0.3f, 0.0f, 0.0f);     // 以 0.3 m/s 前进
    while (distance_to_table > 0.1f) {         // 距离 > 0.1m 继续走
        UpdateRobotState();
        distance_to_table = CalcDistance(current_x, current_y,
                                         params_.table_x, params_.table_y);
        NotifyUIPose(current_odom_x, current_odom_y, distance_to_table);
        std::this_thread::sleep_for(50ms);

        if (emergency_stop_) return;
    }

    // Step 5: 停止移动，平衡站立
    loco_client_->StopMove();
    loco_client_->BalanceStand();
    std::this_thread::sleep_for(1s);

    OnPhaseComplete(WALKING_TO_TABLE);
}
```

**SDK 函数调用链**：
```
BalanceStand()  →  Start()  →  ContinuousGait(true)  →  Move(vx,0,omega)  →  StopMove()  →  BalanceStand()
```

**关键技术点**：
- 当前 SDK 无直接的 "走到坐标" API → 使用 `Move()` 速度控制 + IMU 反馈做闭环
- 位置估计来源：对 `Move()` 速度积分 / 或利用 `LowState.imu_state()` 的加速度积分
- 如 G1 内部有里程计，可通过额外 DDS topic 获取（需向宇树确认）

### 3.2 阶段二：提起咖啡袋（GRASP_BAG）

**目标**：机器人伸出右臂→手爪闭合抓取→抬臂

```
┌─────────────────────────────────────────────────┐
│ 输入: grasp_x, grasp_y, grasp_z                 │
│ 输出: 手爪闭合握住咖啡袋，手臂抬升至搬运高度       │
└─────────────────────────────────────────────────┘
```

**实现步骤**：

```cpp
void G1DeliveryController::ExecuteGraspBag() {
    current_phase_ = GRASPING;
    NotifyUI("phase_changed", "GRASPING");

    // Step 1: 切换到用户控制模式（接管手臂）
    loco_client_->SwitchToUserCtrl();
    std::this_thread::sleep_for(500ms);

    // Step 2: 手臂 SDK - 逐步提高控制权重 (0 → 1.0)
    const float kp = 60.0f;      // 手臂 PD 刚度
    const float kd = 1.5f;       // 手臂 PD 阻尼
    const float control_dt = 0.002f;  // 2ms 控制周期
    const float ramp_time = 2.0f;
    int ramp_steps = static_cast<int>(ramp_time / control_dt);
    float delta_weight = 1.0f / ramp_steps;
    float weight = 0.0f;

    // 定义抓取姿态关节角度（需根据实际标定调整）
    // grasp_joints 对应 ArmJoints 数组的 14 个手臂关节
    std::array<float, 14> grasp_pose = {
        0.5f, -0.2f, 0.0f, -1.2f, 0.0f, 0.3f, 0.0f,   // 左臂（7 DOF）
        0.5f, 0.2f, 0.0f, -1.2f, 0.0f, -0.3f, 0.0f    // 右臂（7 DOF）
    };

    for (int i = 0; i < ramp_steps; ++i) {
        weight += delta_weight;
        weight = std::clamp(weight, 0.0f, 1.0f);

        arm_sdk_pub_->weight(weight);  // 写入 motor_cmd[29].q

        // 设置 14 个手臂关节目标角度（索引对应 ArmJoints 数组）
        for (int j = 0; j < 14; ++j) {
            int joint_idx = ArmJoints[j];  // 15-28 (手臂关节)
            arm_sdk_pub_->msg_.motor_cmd()[joint_idx].q(grasp_pose[j]);
            arm_sdk_pub_->msg_.motor_cmd()[joint_idx].dq(0.0f);
            arm_sdk_pub_->msg_.motor_cmd()[joint_idx].kp(kp);
            arm_sdk_pub_->msg_.motor_cmd()[joint_idx].kd(kd);
            arm_sdk_pub_->msg_.motor_cmd()[joint_idx].tau(0.0f);
        }

        arm_sdk_pub_->Write();  // 发布到 rt/arm_sdk
        std::this_thread::sleep_for(std::chrono::milliseconds(2));  // 2ms

        if (emergency_stop_) { ReleaseArmControl(); return; }
    }

    NotifyUI("log", "手臂已伸展至抓取位置");

    // Step 3: 手爪闭合抓取
    hand_sdk_->set_weight(1.0f);
    float grasp_torque = 0.5f;  // 抓取力矩（需根据咖啡袋重量标定）
    hand_sdk_->set_tau(grasp_torque);  // 正值 = 闭合
    hand_sdk_->write();
    std::this_thread::sleep_for(1s);
    NotifyUI("hand_state", "CLOSED");

    // Step 4: 手臂抬升至搬运高度
    std::array<float, 14> carry_pose = {
        0.0f, -0.3f, 0.0f, -0.8f, 0.0f, 0.0f, 0.0f,  // 左臂收
        0.0f, 0.3f, 0.0f, -0.8f, 0.0f, 0.0f, 0.0f     // 右臂收
    };

    float lift_time = 3.0f;
    int lift_steps = static_cast<int>(lift_time / control_dt);
    for (int i = 0; i < lift_steps; ++i) {
        for (int j = 0; j < 14; ++j) {
            int idx = ArmJoints[j];
            // 平滑插值到搬运姿态
            float current = arm_sdk_pub_->msg_.motor_cmd()[idx].q();
            float target = carry_pose[j];
            float new_q = current + std::clamp(target - current, -0.01f, 0.01f);
            arm_sdk_pub_->msg_.motor_cmd()[idx].q(new_q);
            arm_sdk_pub_->msg_.motor_cmd()[idx].kp(kp);
            arm_sdk_pub_->msg_.motor_cmd()[idx].kd(kd);
        }
        arm_sdk_pub_->Write();
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }

    NotifyUI("log", "已提起咖啡袋");

    // Step 5: 逐步降低手臂 SDK 权重 (1.0 → 0)，交还内部控制
    ReleaseArmControl();

    // Step 6: 恢复到内部行走模式
    loco_client_->SwitchToInternalCtrl(InternalFsmMode::WALKRUN);
    std::this_thread::sleep_for(500ms);

    OnPhaseComplete(GRASPING);
}

void G1DeliveryController::ReleaseArmControl() {
    float weight = 1.0f;
    float delta = 1.0f / (1.0f / control_dt);  // 1 秒内降权
    for (int i = 0; i < static_cast<int>(1.0f/control_dt); ++i) {
        weight -= delta;
        arm_sdk_pub_->weight(std::max(weight, 0.0f));
        arm_sdk_pub_->Write();
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}
```

**SDK 函数调用链**：
```
SwitchToUserCtrl() → ArmSdk.weight(0→1)  + ArmSdk.Write() (14关节) →
  HandSdk.set_weight(1) + HandSdk.set_tau(+0.5) + HandSdk.write() →
  ArmSdk.Write() (搬运姿态) → ArmSdk.weight(1→0) →
  SwitchToInternalCtrl(WALKRUN)
```

**关键技术点**：
- `ArmSdk.weight()` 控制 arm_sdk 与内部控制的混合比；权重从 0→1 平滑过渡避免抖动
- 关节角度需在实际环境中标定；示例值仅为参考
- 手爪力矩 `tau` 需根据咖啡袋重量调整，建议现场测试找到最小可靠抓取力矩
- `control_dt` = 2ms（500Hz）是推荐控制频率

### 3.3 阶段三：转身配送（TURN_AND_DELIVER）

**目标**：机器人原地转身→向目的地行走

```
┌─────────────────────────────────────────────────┐
│ 输入: dest_x, dest_y, dest_yaw                   │
│ 输出: 机器人到达目的地附近，偏差 ≤ 0.1m            │
└─────────────────────────────────────────────────┘
```

**实现步骤**：

```cpp
void G1DeliveryController::ExecuteTurnAndDeliver() {
    current_phase_ = TURNING;
    NotifyUI("phase_changed", "TURNING");

    // Step 1: 确认在行走模式
    loco_client_->Start();
    loco_client_->BalanceStand();
    std::this_thread::sleep_for(500ms);

    // Step 2: 原地转身至目的地方位角
    UpdateRobotState();
    float current_yaw = GetCurrentYaw();  // 从 IMU State 读取
    float target_yaw = params_.dest_yaw;
    float yaw_error = NormalizeAngle(target_yaw - current_yaw);

    // 计算转身方向和速度
    float turn_speed = 0.3f;  // 转身角速度 rad/s
    float turn_duration = std::abs(yaw_error) / turn_speed;

    loco_client_->Move(0.0f, 0.0f, (yaw_error > 0 ? turn_speed : -turn_speed));

    auto start = std::chrono::steady_clock::now();
    while (true) {
        UpdateRobotState();
        float remaining = NormalizeAngle(target_yaw - GetCurrentYaw());
        if (std::abs(remaining) < 0.087) break;  // 5° = 0.087 rad
        if (elapsed > turn_duration + 2.0f) break;  // 超时保护
        NotifyUIPose(0, 0, GetCurrentYaw());
        std::this_thread::sleep_for(50ms);
        if (emergency_stop_) return;
    }
    loco_client_->StopMove();
    NotifyUI("log", "已转身至配送方向");

    // Step 3: 向目的地行走
    current_phase_ = DELIVERING;
    NotifyUI("phase_changed", "DELIVERING");
    loco_client_->ContinuousGait(true);

    loco_client_->Move(0.3f, 0.0f, 0.0f);  // 0.3 m/s 前进
    while (true) {
        UpdateRobotState();
        float dist_to_dest = CalcDistance(current_x, current_y,
                                          params_.dest_x, params_.dest_y);
        if (dist_to_dest < 0.15f) break;
        NotifyUIPose(current_odom_x, current_odom_y, dist_to_dest);
        std::this_thread::sleep_for(50ms);
        if (emergency_stop_) return;
    }

    // Step 4: 停止并完成
    loco_client_->StopMove();
    loco_client_->BalanceStand();
    std::this_thread::sleep_for(1s);

    OnPhaseComplete(DELIVERING);
    NotifyUI("completed", total_duration);
}
```

**SDK 函数调用链**：
```
BalanceStand() → Move(0, 0, omega) (转身) → StopMove() →
  ContinuousGait(true) → Move(vx, 0, 0) (行走) → StopMove() → BalanceStand()
```

**关键技术点**：
- 转身使用 `Move(0, 0, omega)` 实现原地旋转，omega ±0.3 rad/s
- 转身到位判定：通过 `LowState.imu_state().rpy()[2]` (yaw) 与目标 yaw 比较
- 行走使用 `Move(vx, 0, 0)` 沿 x 方向前进（已转身，x 即目标方向）
- 如需腰部参与转身，可通过 ArmSdk 额外控制 `WaistYaw`(索引 12)

---

## 4. 位置估计方案

由于 SDK 的 `LocoClient` 不直接提供里程计位置，需要补充位置估计：

### 方案 A：速度积分（推荐 MVP，不依赖外部传感器）

```cpp
class OdomEstimator {
public:
    void Update(float vx, float vy, float omega, float dt) {
        // vx, vy 来自最后一次 SetVelocity/Move 的指令值
        // 或从 IMU 加速度积分获取
        float cos_yaw = std::cos(yaw_), sin_yaw = std::sin(yaw_);
        x_ += (vx * cos_yaw - vy * sin_yaw) * dt;
        y_ += (vx * sin_yaw + vy * cos_yaw) * dt;
        yaw_ += omega * dt;
    }
    float x() const { return x_; }
    float y() const { return y_; }
    float yaw() const { return yaw_; }
    void Reset() { x_ = y_ = yaw_ = 0.0f; }
private:
    float x_ = 0, y_ = 0, yaw_ = 0;
};
```

### 方案 B：订阅额外 DDS topic（如有里程计）

向宇树确认 G1 是否发布里程计 topic，若有则直接订阅使用。

### 方案 C：外部定位

使用 AprilTag / Vicon / UWB 等外部定位系统提供绝对坐标。

---

## 5. Web UI ↔ C++ 后端接口定义

### 5.1 WebSocket 端点

| 端点 | 说明 |
|------|------|
| `ws://g1-robot:9000` | C++ 后端 WebSocket 服务 |

### 5.2 消息流时序

```
  Web UI                        C++ Backend                     G1 Robot
    │                               │                              │
    │──── connect ─────────────────►│                              │
    │◄─── connected {device,batt} ──│                              │
    │                               │                              │
    │──── set_params {table,grasp,  │                              │
    │                 dest} ───────►│                              │
    │◄─── params_ok ───────────────│                              │
    │                               │                              │
    │──── start_delivery ─────────►│                              │
    │◄─── phase_changed:WALKING ───│                              │
    │                               │──── Start() ────────────────►│
    │                               │──── Move(0.3,0,0) ──────────►│
    │◄─── state {pose,dist} ───────│◄─── LowState (motor+IMU) ────│
    │◄─── state {pose,dist} ───────│◄─── LowState ────────────────│
    │                               │──── StopMove() ─────────────►│
    │◄─── phase_changed:GRASPING ──│                              │
    │                               │──── SwitchToUserCtrl() ─────►│
    │                               │──── ArmSdk.Write() ─────────►│
    │                               │──── HandSdk.write() ────────►│
    │◄─── hand_state:CLOSED ───────│                              │
    │◄─── phase_changed:TURNING ───│                              │
    │                               │──── Move(0,0,omega) ────────►│
    │◄─── phase_changed:DELIVERING │                              │
    │                               │──── Move(0.3,0,0) ──────────►│
    │◄─── completed {duration} ────│                              │
    │                               │                              │
```

---

## 6. 项目文件结构

```
g1-coffee-delivery/
├── backend/                          # C++ 控制后端
│   ├── CMakeLists.txt               # CMake 构建文件
│   ├── main.cpp                     # 入口：启动 WebSocket 服务 + 主循环
│   ├── g1_delivery_controller.h     # 核心控制器头文件
│   ├── g1_delivery_controller.cpp   # 核心控制器实现（三步动作）
│   ├── ws_server.h                  # WebSocket 服务封装
│   ├── ws_server.cpp                # WebSocket Server (推荐 uWebSockets)
│   ├── odom_estimator.h             # 里程计估计器
│   ├── task_params.h                # 任务参数结构体定义
│   └── terminations.h               # 安全检查封装
├── frontend/                        # Web UI
│   ├── index.html                   # 单页应用
│   ├── css/
│   │   └── style.css                # 样式（含急停按钮固定定位）
│   ├── js/
│   │   ├── app.js                   # 主应用逻辑
│   │   ├── websocket.js             # WebSocket 连接管理
│   │   ├── ui.js                    # UI 渲染（按钮状态、步骤条、日志）
│   │   └── params.js                # 参数校验逻辑
├── config/
│   └── preset_locations.yaml        # 预存点位配置文件
├── README.md
└── docs/
    ├── G1-咖啡配送-PRD.md
    ├── G1-咖啡配送-验收评审表.md
    ├── G1-源码函数参考表.md
    └── G1-咖啡配送-SRS可实现方案.md
```

---

## 7. 构建与部署

### 7.1 后端构建（在 G1 机器人上）

```bash
# 安装依赖
sudo apt install libwebsocketpp-dev libjsoncpp-dev libyaml-cpp-dev

# 构建
cd backend && mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release
make -j4

# 运行
./g1_coffee_delivery --network eth0 --port 9000
```

### 7.2 CMakeLists.txt 模板

```cmake
cmake_minimum_required(VERSION 3.10)
project(g1_coffee_delivery VERSION 1.0 LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)

# Unitree SDK
find_package(unitree_sdk2 REQUIRED)

# WebSocket
find_package(uWebSockets REQUIRED)  # 或 websocketpp

add_executable(g1_coffee_delivery
    main.cpp
    g1_delivery_controller.cpp
    ws_server.cpp
)
target_link_libraries(g1_coffee_delivery
    unitree_sdk2
    uWebSockets
    yaml-cpp
)
```

---

## 8. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|----------|
| 无直接"走到坐标"API | 位置控制精度依赖速度积分 | 缩短行走段距离、增加中途朝向修正、外部定位辅助 |
| 手臂关节角度需标定 | 抓取位置不准 | 预留参数配置接口，现场通过 UI 微调 |
| 手爪力矩不足/过大 | 抓不住或损坏咖啡袋 | 现场从小到大测试力矩，UI 允许调整 tau 参数 |
| 行走中漂移 | 路线偏航 | 每 2 秒检查 IMU yaw 并做方向修正 |
| WiFi 延迟/丢包 | UI 指令延迟 | WebSocket 心跳 + 超时急停；C++ 后端独立运行不依赖 UI |
| 机器人摔倒 | 任务中断 | `bad_orientation()` 检测 → 自动急停 → UI 告警 |

---

## 9. 开发里程碑

| 阶段 | 内容 | 预计工时 |
|------|------|----------|
| M1 | C++ 后端基础框架（WebSocket 服务 + DDS 初始化） | 2 天 |
| M2 | 阶段一：走向桌子（速度控制 + 位置估计） | 2 天 |
| M3 | 阶段二：提起咖啡袋（ArmSdk + HandSdk） | 3 天 |
| M4 | 阶段三：转身配送 | 1 天 |
| M5 | Web UI 前端开发 | 2 天 |
| M6 | 联调 + 现场标定 | 3 天 |
| M7 | 验收测试（按验收评审表逐项通过） | 2 天 |
| **合计** | | **15 天** |
