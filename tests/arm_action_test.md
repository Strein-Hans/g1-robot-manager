# G1 手臂动作 - 全量测试用例

> 测试目标: 验证 23 个预设手臂动作 + 停止/恢复功能的 API 调用链路  
> 前提条件: FSM ID 为 500/501/801（运控模式），周围安全、预留足够展示空间  
> 安全规则: **每个动作执行前必须经用户确认**

---

## 测试用例

### 阶段 0: 前置检查

| 编号 | 用例 | 步骤 | 预期 |
|------|------|------|------|
| ARM-00 | FSM 状态检查 | `GET /api/loco/status` | fsm_id ∈ {500, 501, 801} |
| ARM-00b | 获取动作列表 | `GET /api/arm/actions` | 返回 23 个预设动作 |

### 阶段 1: 基础动作（无 FSM 子限制）

| 编号 | ID | 动作名 | CLI 名 | 备注 |
|------|-----|--------|--------|------|
| ARM-01 | 99 | 恢复初始位姿 | release_arm | 安全复位，始终可调用 |
| ARM-02 | 15 | 双手平举 | both_hands_up | 持续动作，需 ID 99 恢复 |
| ARM-03 | 17 | 鼓掌 | clamp | |
| ARM-04 | 18 | 击掌 | high_five | |
| ARM-05 | 19 | 拥抱 | hug | |
| ARM-06 | 22 | 双手打X | refuse | |
| ARM-07 | 23 | 右手平举 | right_hand_up | 持续动作 |
| ARM-08 | 24 | 动感光波 | ultraman_ray | |
| ARM-09 | 25 | 胸前挥手 | wave_under_head | |
| ARM-10 | 26 | 高举挥手 | wave_above_head | |
| ARM-11 | 27 | 握手 | shake_hand | 需等待 10s |
| ARM-12 | 11 | 双手飞吻 | blow_kiss_with_both_hands | |
| ARM-13 | 12 | 左手飞吻 | blow_kiss_with_left_hand | |
| ARM-14 | 13 | 右手飞吻 | blow_kiss_with_right_hand | |
| ARM-15 | 33 | 右手抚胸 | right_hand_on_heart | |
| ARM-16 | 34 | 双手右偏平举 | both_hands_up_deviate_right | |

### 阶段 2: 需 FSM [500, 501] 的动作

| 编号 | ID | 动作名 | CLI 名 | 备注 |
|------|-----|--------|--------|------|
| ARM-17 | 1 | 转体挥手 | turn_back_wave | 仅 500/501 |

### 阶段 3: 需 mode_machine [5, 6] 的动作

| 编号 | ID | 动作名 | CLI 名 | 备注 |
|------|-----|--------|--------|------|
| ARM-18 | 20 | 双手比心 | make_heart_with_both_hands | 持续动作 |
| ARM-19 | 21 | 右手比心 | make_heart_with_right_hand | 持续动作 |
| ARM-20 | 28 | 左拳击 | box_left_hand_win | |
| ARM-21 | 29 | 右拳击 | box_right_hand_win | |
| ARM-22 | 30 | 双拳击 | box_both_hand_win | |
| ARM-23 | 36 | 前推 | forward_push | |

### 阶段 4: 控制接口

| 编号 | 用例 | 步骤 | 预期 |
|------|------|------|------|
| ARM-24 | StopCustomAction | `POST /api/arm/stop` | exit_code=0，手臂回初始位姿 |
| ARM-25 | 持续动作恢复 | 执行 ID 15 → 再执行 ID 99 | 手臂从平举恢复到初始 |

### 阶段 5: 错误码验证（可选）

| 编号 | 用例 | 前置 | 预期错误 |
|------|------|------|----------|
| ARM-26 | 无效 ID | 任意 | 7402 (动作ID不存在) |
| ARM-27 | 错误 FSM | FSM ≠ 500/501/801 | 7404 (当前FsmID不可触发) |

---

## 执行计划

```
阶段0: ARM-00 → 确认 FSM 状态
阶段1: ARM-01 (ID 99 复位) → ARM-02~16 (基础动作)
阶段2: ARM-17 (转体挥手)
阶段3: ARM-18~23 (mode 5/6 动作)  
阶段4: ARM-24~25 (停止/恢复)
阶段5: ARM-26~27 (错误码，可选)
```

## API 调用格式

```
# 执行动作
POST /api/arm/execute {"id": 99}

# 停止自定义动作
POST /api/arm/stop

# 获取动作列表
GET /api/arm/actions
```

## 注意事项

- 每个动作执行前弹出确认框，用户点击"确定"后才会发送
- 持续动作（15/20/21/23/34）执行后需用 ID 99 恢复
- 握手(ID 27) 持续约 10 秒
- 部分动作在 801(走跑运控) 下仅 fsm_mode 0/3 可用
- 执行前确认周围无障碍物，机器人有足够活动空间
