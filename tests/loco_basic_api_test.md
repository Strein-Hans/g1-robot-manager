# G1 运动控制 - 普通接口测试用例

> 测试目标: 验证 UI 通过 Flask API → SSH → g1_loco_client 链路对 12 个普通 RPC 接口的调用正确性  
> 测试环境: G1 机器人 192.168.123.164, master_service 运行中  
> 前提条件: **机器人电机已上电**，FSM ID ≠ 65535

---

## 测试用例列表

### TC-01: Start — 进入主运控

| 项目 | 内容 |
|------|------|
| 接口 | `Start()` |
| 前置 | FSM ID 为 0/1/4 等静态模式 |
| 步骤 | `POST /api/loco {"command":"Start"}` |
| 预期 | `exit_code=0`，1.5s 后 `fsm_id` 变为 `500`(常规运控) |

### TC-02: StandUp — 进入站立模式

| 项目 | 内容 |
|------|------|
| 接口 | `StandUp()` |
| 前置 | FSM ID 为 0/1/2/3/4 等静态模式 |
| 步骤 | `POST /api/loco {"command":"StandUp"}` |
| 预期 | `exit_code=0`，fsm_id 切换到相应站立模式 |

### TC-03: Squat — 进入下蹲模式

| 项目 | 内容 |
|------|------|
| 接口 | `Squat()` |
| 前置 | FSM ID 为 0/1/2/3/4 等静态模式 |
| 步骤 | `POST /api/loco {"command":"Squat"}` |
| 预期 | `exit_code=0`，fsm_id 变为 `2`(位控下蹲) |

### TC-04: Sit — 进入落座模式

| 项目 | 内容 |
|------|------|
| 接口 | `Sit()` |
| 前置 | FSM ID 为 0/1/2/3/4 等静态模式 |
| 步骤 | `POST /api/loco {"command":"Sit"}` |
| 预期 | `exit_code=0`，fsm_id 变为 `3`(位控落座) |

### TC-05: BalanceStand — 平衡站立

| 项目 | 内容 |
|------|------|
| 接口 | `BalanceStand()` |
| 前置 | FSM ID 为 500/501(运控模式) |
| 步骤 | `POST /api/loco {"command":"BalanceStand"}` |
| 预期 | `exit_code=0`，进入平衡站立(停止踏步) |

### TC-06: ZeroTorque — 零力矩模式

| 项目 | 内容 |
|------|------|
| 接口 | `ZeroTorque()` |
| 前置 | 任意可切换模式 |
| 步骤 | `POST /api/loco {"command":"ZeroTorque"}` |
| 预期 | `exit_code=0`，fsm_id 变为 `0`(零力矩)，电机无力输出 |
| 警告 | **机器人会失去平衡支撑! 请确保有人扶持或有悬挂保护** |

### TC-07: Damp — 阻尼模式

| 项目 | 内容 |
|------|------|
| 接口 | `Damp()` |
| 前置 | 任意可切换模式(阻尼是保底模式，始终可切换) |
| 步骤 | `POST /api/loco {"command":"Damp"}` |
| 预期 | `exit_code=0`，fsm_id 变为 `1`(阻尼) |
| 警告 | **机器人会变软下沉! 请确保有人扶持或有悬挂保护** |

### TC-08: Move — 三参数速度指令

| 项目 | 内容 |
|------|------|
| 接口 | `Move(vx, vy, vyaw)` |
| 前置 | FSM ID 为 500/501/801(运控/走跑模式) |
| 步骤 | `POST /api/loco {"command":"Move","params":{"vx":0.1,"vy":0,"vyaw":0}}` |
| 预期 | `exit_code=0`，机器人以 0.1m/s 前进，1 秒后自动停止 |

### TC-09: Move — 持续移动 + 停止

| 项目 | 内容 |
|------|------|
| 接口 | `Move(vx, vy, vyaw, continuous=true)` → `StopMove()` |
| 前置 | FSM ID 为 500/501/801 |
| 步骤 | 1. 发送 Move 含 `continuous=true` / 2. 3s 后发送 StopMove |
| 预期 | 持续移动直到 StopMove 生效 |

### TC-10: StopMove — 停止移动

| 项目 | 内容 |
|------|------|
| 接口 | `StopMove()` |
| 前置 | 正在移动中 |
| 步骤 | `POST /api/loco {"command":"StopMove"}` |
| 预期 | `exit_code=0`，速度指令归零 |

### TC-11: SwitchMoveMode — 持续移动模式切换

| 项目 | 内容 |
|------|------|
| 接口 | `SwitchMoveMode(flag)` |
| 前置 | FSM ID 为 500/501/801 |
| 步骤 | 分别发送 `flag=true` 和 `flag=false` |
| 预期 | `exit_code=0`，Move 行为在持续/1秒超时之间切换 |

### TC-12: ContinuousGait — 持续步态

| 项目 | 内容 |
|------|------|
| 接口 | `ContinuousGait(flag)` |
| 前置 | FSM ID 为 500/501/801 |
| 步骤 | 分别发送 `flag=true` 和 `flag=false` |
| 预期 | `exit_code=0`，持续踏步状态切换 |

---

## 执行计划

### 阶段 1: 不依赖运控 (只验证 CLI 调用链)

| 用例 | 依赖 | 风险 |
|------|------|------|
| TC-06 ZeroTorque | FSM=0/1/4 | 中 (失力) |
| TC-07 Damp | 无(保底模式) | 中 (下沉) |

### 阶段 2: 静态模式切换 (需电机上电)

| 用例 | 依赖 | 风险 |
|------|------|------|
| TC-02 StandUp | FSM=0/1/2/3/4 | 低 |
| TC-03 Squat | FSM=0/1/2/3/4 | 低 |
| TC-04 Sit | FSM=0/1/2/3/4 | 低 |

### 阶段 3: 运控模式 (需 Start 成功进入)

| 用例 | 依赖 | 风险 |
|------|------|------|
| TC-01 Start | TC-02 | 低 |
| TC-05 BalanceStand | TC-01 | 低 |
| TC-08 Move(3参数) | TC-01 | 低 |
| TC-11 SwitchMoveMode | TC-01 | 低 |
| TC-12 ContinuousGait | TC-01 | 低 |

### 阶段 4: 持续移动

| 用例 | 依赖 | 风险 |
|------|------|------|
| TC-09 Move(持续)+Stop | TC-01 | 低 |
| TC-10 StopMove | TC-09 | 低 |

---

## 当前状态

- **FSM ID**: 65535 (电机未上电)
- **结论**: 所有测试需等电机上电后方可执行
