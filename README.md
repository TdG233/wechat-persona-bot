# 微信 AI 人格化自动回复系统

基于 Windows UIAutomation + LLM 的微信个人号自动回复机器人，从真实聊天记录蒸馏数字人格，实现以「自己」的方式自动回复消息。

## 架构概览

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐    ┌────────────┐
│  微信 4.x   │◄───│  wx4py (UIA) │───►│  DeepSeek   │───►│  微信 4.x  │
│  (消息源)    │    │  监听/发送    │    │  + Persona  │    │  (回复)    │
└─────────────┘    └──────────────┘    └─────────────┘    └────────────┘
                           │                    ▲
                           ▼                    │
                    ┌──────────────┐    ┌──────────────┐
                    │  Session     │    │  SKILL.md    │
                    │  Polling     │    │  System      │
                    │  (2s 轮询)   │    │  Prompt      │
                    └──────────────┘    └──────────────┘
```

## 技术栈

| 层 | 技术 | 说明 |
|---|------|------|
| **数据层** | WeFlow + Python | 微信 WCDB 解密 → JSONL → 分词/频次/时间分布分析 |
| **人格层** | Claude Code Skill | 双层 Prompt: Self Memory + Persona (5层行为模型) |
| **通信层** | wx4py (UIAutomation) | 非侵入式 Qt 控件交互，剪贴板+SendKeys 模拟输入 |
| **推理层** | DeepSeek Chat API | OpenAI-compatible /chat/completions，滑动窗口上下文 |

## 功能

- **私聊自动回复**：白名单模式，仅授权联系人可触发
- **群聊 @ 回复**：被 @ 时自动回复，支持 `reply_on_at` 机制
- **语音指令开关**：发送「小D闭嘴」关闭，「小D说话」开启
- **对话记忆**：滑动窗口保留最近 N 轮上下文
- **频率限制**：每小时回复上限，防止异常
- **零封号风险**：UIAutomation 模拟真人操作，不注入微信进程

## 快速开始

### 1. 导出聊天记录

使用 [WeFlow](https://github.com/hicccc77/WeFlow) 导出微信聊天记录为 ChatLab JSONL 格式。

### 2. 生成数字人格

使用 Claude Code 的 `/create-yourself` 技能，从聊天记录生成人格 Skill。

### 3. 配置并启动

```bash
git clone https://github.com/hicccc77/wechat-persona-bot.git
cd wechat-persona-bot
pip install wx4py

cp bot/config.example.json bot/config.json
# 编辑 bot/config.json，填入 DeepSeek API Key

python bot/xiao_d_bot.py
```

### 4. 配置说明 (config.json)

```json
{
    "ai": {
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key": "sk-xxxxxxxx"
    },
    "bot": {
        "allowed_contacts": ["TdG"],
        "group_chats": ["群聊名称"],
        "max_replies_per_hour": 30
    }
}
```

## 项目结构

```
wechat-persona-bot/
├── bot/
│   ├── xiao_d_bot.py        # 主程序
│   ├── config.example.json  # 配置模板
│   └── 启动小D.bat           # Windows 一键启动
├── persona/
│   ├── SKILL.md             # 完整人格 Skill
│   ├── self.md              # 自我记忆
│   └── persona.md           # 行为模型
├── tools/
│   └── analyze_chat.py      # 聊天记录分析脚本
├── .gitignore
└── README.md
```

## 工作原理

### 消息监听
- 私聊：通过 `session_list` ListControl 轮询会话列表，读取 `chat_message_list` 获取最新消息
- 群聊：通过 `WeChatGroupListener` 为每个群打开独立窗口，多窗口分时轮询

### 消息发送
- 剪贴板写入文本 → `SendKeys('{Enter}')` 发送
- 群聊通过独立子窗口发送，私聊通过当前聊天窗口直接发送

### 人格注入
- SKILL.md 作为 System Prompt 完整注入每次 API 调用
- 包含口头禅、标点习惯、表情偏好、情感模式、决策逻辑
- 滑动窗口保留最近对话上下文

## 安全

- **无进程注入**：不使用 DLL 注入、内存 Hook，纯 UIAutomation
- **无网络中间人**：不代理、不劫持微信网络请求
- **API Key 本地存储**：config.json 不提交到 Git
- **建议小号测试**：微信自动化违反用户协议，使用小号降低风险

## License

MIT
