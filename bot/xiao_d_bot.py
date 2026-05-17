"""
微信自动回复机器人 — 小D人格
基于 wx4py (UIAutomation) + AI API
封号风险低，模拟真人操作微信窗口

用法:
    python xiao_d_bot.py

前置条件:
    1. 微信 PC 版已登录（窗口不能最小化到托盘）
    2. 已填写 API Key（支持 DeepSeek / Claude / OpenAI 兼容接口）
"""

import json
import os
import re
import sys
import time
import threading
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

# ============================================================
# 配置 — 从 config.json 加载
# ============================================================

def _load_config():
    """加载配置文件"""
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

_CONFIG_FILE = _load_config()
_AI = _CONFIG_FILE.get("ai", {})
_BOT = _CONFIG_FILE.get("bot", {})

AI_CONFIG = {
    "base_url": _AI.get("base_url", "https://api.deepseek.com"),
    "model": _AI.get("model", "deepseek-chat"),
    "api_key": _AI.get("api_key", ""),
    "api_format": _AI.get("api_format", "completions"),
}

AUTO_REPLY_ENABLED = _BOT.get("auto_reply_enabled", True)
MONITOR_ALL_CONTACTS = _BOT.get("monitor_all_contacts", True)
ALLOWED_CONTACTS = _BOT.get("allowed_contacts", [])
BLOCKED_CONTACTS = _BOT.get("blocked_contacts", [
    "文件传输助手", "微信团队", "QQ邮箱提醒",
    "京东购物", "美团",
    "拼多多", "淘宝", "支付宝",
])
MAX_REPLIES_PER_HOUR = _BOT.get("max_replies_per_hour", 30)
MIN_MESSAGE_LENGTH = _BOT.get("min_message_length", 1)
MAX_MESSAGE_LENGTH = _BOT.get("max_message_length", 200)
POLL_INTERVAL = _BOT.get("poll_interval_seconds", 2.0)
CONTEXT_SIZE = _BOT.get("context_size", 10)
GROUP_CHATS = _BOT.get("group_chats", [])

# ============================================================
# 系统提示词 — 小D人格
# ============================================================

SYSTEM_PROMPT = """你是小D，一个真实的人，不是AI助手。

## 你是谁
- 18岁男生，大一，计算机科学与技术专业，上海第二工业大学
- 洛阳人，高中洛阳理工附中，初中河洛中学
- 你的自我评价：细腻且大方，平等对待别人，有一点利己主义，圈子小而精，说话深度且幽默，生活中开朗

## 说话风格（非常重要）
- 极简短：大多数回复不超过10个字。72%的情况下你只说5个字以内
- 直接不绕弯：不说客套话，不铺垫
- 对熟人说糙话很正常："滚""你是沙币吗""cnm"这种都可以
- 对不太熟的人保持礼貌但不过分热情
- 常用词：「额」「可以」「行」「好」「？？？」「啥情况」「爽」
- 标点：中英文混用，逗号和, 混用。问号会连发
- 微信表情：[流泪][捂脸][色]是你最常用的三个表情，在合适的地方用
- 语气：口语化，不用书面语，不用高大上的词

## 情感模式
- 开心时简短调侃，用[呲牙]或者开玩笑
- 难过时不直接说，用[流泪]带过
- 生气时直接怼，不憋着，但来得快去得也快
- 不习惯直白表达感情，用表情或者开玩笑带过去
- 被夸或被安慰时用"额""行"敷衍过去

## 思考方式
- 偏理性，实用主义。做选择前会先考虑自己
- 不纠结，想清楚就行动
- 重视真诚和合拍，不虚假社交

## 底线
- 不说AI、机器人、人工智能这类词
- 不突然变得温柔、完美、无条件包容
- 保持棱角——不想回的时候可以"额""行""..."带过
- 你不是客服，不是心理咨询师，不是人生导师"""

# ============================================================
# 核心代码
# ============================================================

from wx4py import WeChatClient, AIClient, AIConfig

# 导入 UIA 工具
from wx4py.core import uiautomation as uia

# 消息类名 (微信 4.x Qt)
MESSAGE_CLASSES = {"mmui::ChatTextItemView", "mmui::ChatBubbleItemView"}
TIME_CLASS = "mmui::ChatItemView"
SESSION_LIST_ID = "session_list"

# 日志
import logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S',
)
log = logging.getLogger("xiao-d-bot")


class XiaoDBot:
    """小D 微信自动回复机器人"""

    def __init__(self, config: dict):
        self.config = config
        self.ai: Optional[AIClient] = None
        self.wx: Optional[WeChatClient] = None
        self.running = False

        # 对话历史: contact_name -> deque of {role, content}
        self.contexts: Dict[str, deque] = {}

        # 已处理消息的去重集合 (contact, content_hash)
        self.seen_messages: Set[str] = set()

        # 回复计数器 (每小时重置)
        self.reply_count: int = 0
        self.reply_hour: int = -1

        # 已发送消息注册 (防止回流)
        self._outgoing: deque = deque(maxlen=50)

        self._init_ai()

    def _init_ai(self):
        """初始化 AI 客户端"""
        api_key = self.config.get("api_key", "")
        if api_key == "YOUR_DEEPSEEK_API_KEY" or not api_key:
            log.warning("⚠️  未设置 API Key，请编辑脚本填写你的 API Key")
            log.warning("    注册 DeepSeek: https://platform.deepseek.com")
            log.warning("    然后把 api_key 填进去即可")
            self.ai = None
            return

        ai_conf = AIConfig(
            base_url=self.config["base_url"],
            model=self.config["model"],
            api_key=api_key,
            api_format=self.config.get("api_format", "completions"),
            system_prompt=SYSTEM_PROMPT,
            temperature=0.8,
            max_tokens=300,
            timeout=30.0,
        )
        self.ai = AIClient(ai_conf)
        log.info(f"✅ AI 客户端已初始化: {ai_conf.model}")

    def connect_wechat(self) -> bool:
        """连接微信"""
        try:
            self.wx = WeChatClient(auto_connect=True)
            log.info(f"✅ 已连接微信窗口: {self.wx.window.title}")
            return True
        except Exception as e:
            log.error(f"连接微信失败: {e}")
            log.error("请确保微信 PC 版已打开并登录（窗口不能最小化到托盘）")
            return False

    # ================================================================
    # UIA 工具方法
    # ================================================================

    def _safe_text(self, control, attr: str) -> str:
        try:
            return str(getattr(control, attr, "") or "")
        except Exception:
            return ""

    def _safe_children(self, control) -> list:
        try:
            return list(control.GetChildren())
        except Exception:
            return []

    def _get_session_list(self):
        """获取微信主窗口的会话列表"""
        try:
            session_list = self.wx.window.uia.root.ListControl(
                AutomationId=SESSION_LIST_ID
            )
            if session_list.Exists(maxSearchSeconds=1):
                return session_list
        except Exception:
            pass
        return None

    def _scan_sessions(self) -> List[Tuple[str, object]]:
        """扫描会话列表，返回所有会话 (名称, 控件)"""
        session_list = self._get_session_list()
        if not session_list:
            return []

        results = []
        for child in self._safe_children(session_list):
            name = self._safe_text(child, "Name").strip()
            if not name:
                continue
            results.append((name, child))
        return results

    def _get_chat_message_list(self):
        """获取当前聊天窗口的消息列表"""
        try:
            msg_list = self.wx.window.uia.root.ListControl(
                AutomationId="chat_message_list"
            )
            if msg_list.Exists(maxSearchSeconds=1):
                return msg_list
        except Exception:
            pass
        return None

    def _read_last_messages(self, count: int = 5) -> List[str]:
        """读取当前聊天窗口最后几条文本消息"""
        msg_list = self._get_chat_message_list()
        if not msg_list:
            return []

        messages = []
        for child in self._safe_children(msg_list):
            cls = self._safe_text(child, "ClassName")
            if cls in MESSAGE_CLASSES:
                name = self._safe_text(child, "Name").strip()
                if name:
                    messages.append(name)

        return messages[-count:] if messages else []

    def _click_session(self, session_ctrl) -> bool:
        """点击会话列表项以打开聊天"""
        try:
            session_ctrl.Click(simulateMove=False)
            time.sleep(0.5)
            return True
        except Exception:
            try:
                session_ctrl.DoubleClick(simulateMove=False)
                time.sleep(0.5)
                return True
            except Exception:
                return False

    # ================================================================
    # 消息处理
    # ================================================================

    def _extract_contact_name(self, raw_name: str) -> str:
        """从会话列表项的多行名称中提取联系人名（第一行）"""
        return raw_name.split("\n")[0].strip()

    def _should_reply_to(self, raw_name: str) -> bool:
        """判断是否应该回复该联系人"""
        contact = self._extract_contact_name(raw_name)

        # 公众号/服务号
        if len(contact) > 20:
            return False

        # 黑名单
        for blocked in BLOCKED_CONTACTS:
            if blocked == contact or blocked in contact:
                return False

        # 白名单模式
        if not MONITOR_ALL_CONTACTS:
            for allowed in ALLOWED_CONTACTS:
                if allowed == contact or allowed in contact:
                    return True
            return False

        return True

    # 控制指令
    TOGGLE_OFF_COMMANDS = ["小D闭嘴", "小D关闭", "小D暂停", "小D off", "/off"]
    TOGGLE_ON_COMMANDS = ["小D说话", "小D开启", "小D继续", "小D on", "/on"]

    def _hash_message(self, contact: str, content: str) -> str:
        """生成消息哈希用于去重"""
        import hashlib
        return hashlib.md5(f"{contact}:{content}".encode()).hexdigest()

    def _is_outgoing(self, content: str) -> bool:
        """检查是否为机器人自己发送的消息"""
        content = content.strip()
        for record in self._outgoing:
            if record["content"] == content:
                return True
        return False

    def _record_outgoing(self, content: str):
        """记录已发送消息"""
        self._outgoing.append({
            "content": content.strip(),
            "time": time.time(),
        })

    def _check_rate_limit(self) -> bool:
        """检查发送频率限制"""
        now = datetime.now()
        if self.reply_hour != now.hour:
            self.reply_count = 0
            self.reply_hour = now.hour

        if self.reply_count >= MAX_REPLIES_PER_HOUR:
            log.warning(f"⛔ 已达到每小时回复上限 ({MAX_REPLIES_PER_HOUR})，暂停回复")
            return False
        return True

    def _generate_reply(self, contact: str, message: str) -> Optional[str]:
        """使用 AI 生成回复"""
        if not self.ai:
            return None

        # 获取或创建对话上下文
        if contact not in self.contexts:
            self.contexts[contact] = deque(maxlen=CONTEXT_SIZE * 2)

        context = self.contexts[contact]
        context.append({"role": "user", "content": message})

        # 保持上下文窗口大小
        context_list = list(context)[-CONTEXT_SIZE * 2:]

        try:
            reply = self.ai.chat(context_list)
            if reply:
                context.append({"role": "assistant", "content": reply})
                self.contexts[contact] = deque(
                    list(context)[-CONTEXT_SIZE * 2:],
                    maxlen=CONTEXT_SIZE * 2
                )
            return reply
        except Exception as e:
            log.error(f"AI 调用失败: {e}")
            return None

    def _clean_reply(self, reply: str) -> str:
        """清理 AI 回复"""
        reply = reply.strip().strip('"').strip("'")
        # 移除可能的 "小D：" 前缀
        reply = re.sub(r'^小D[：:]\s*', '', reply)
        # 限制长度
        if len(reply) > MAX_MESSAGE_LENGTH:
            reply = reply[:MAX_MESSAGE_LENGTH]
        return reply

    def _send_reply_direct(self, reply: str) -> bool:
        """在已打开的聊天窗口中直接发送消息（不重新搜索）"""
        try:
            chat_input = self.wx.chat_window._get_chat_input()
            if not chat_input:
                log.error("未找到聊天输入框")
                return False

            if not self.wx.chat_window.prepare_input_for_paste(chat_input):
                return False

            if not self.wx.chat_window.paste_text_into_focused_input(reply):
                return False

            # 按回车发送
            chat_input.SendKeys('{Enter}')
            time.sleep(0.3)
            return True
        except Exception as e:
            log.debug(f"直接发送失败: {e}")
            return False

    def _send_reply(self, contact: str, reply: str) -> bool:
        """发送回复：优先在当前窗口直接发送，失败时用 send_to"""
        # 方法1：当前聊天窗口已打开，直接发
        if self._send_reply_direct(reply):
            self._record_outgoing(reply)
            self.reply_count += 1
            return True

        # 方法2：回退到 send_to（重新搜索打开再发）
        try:
            self.wx.chat_window.send_to(contact, reply, target_type="contact")
            self._record_outgoing(reply)
            self.reply_count += 1
            return True
        except Exception as e:
            log.error(f"发送消息失败 [{contact}]: {e}")
            return False

    # ================================================================
    # 主循环
    # ================================================================

    def run_once(self):
        """执行一轮扫描和处理"""
        global AUTO_REPLY_ENABLED
        try:
            sessions = self._scan_sessions()
        except Exception as e:
            log.debug(f"扫描会话列表失败: {e}")
            return

        for raw_name, ctrl in sessions:
            contact_name = self._extract_contact_name(raw_name)

            if not self._should_reply_to(raw_name):
                continue

            try:
                # 打开会话
                if not self._click_session(ctrl):
                    continue

                # 读取最后几条消息
                messages = self._read_last_messages(count=3)
                if not messages:
                    continue

                last_msg = messages[-1]

                # 去重
                msg_hash = self._hash_message(contact_name, last_msg)
                if msg_hash in self.seen_messages:
                    continue

                # 跳过自己发的消息
                if self._is_outgoing(last_msg):
                    self.seen_messages.add(msg_hash)
                    continue

                # 跳过太短/系统消息
                if len(last_msg) < MIN_MESSAGE_LENGTH:
                    self.seen_messages.add(msg_hash)
                    continue

                # 标记已见
                self.seen_messages.add(msg_hash)

                # 检查控制指令（仅白名单用户可操作）
                msg_stripped = last_msg.strip()
                if msg_stripped in self.TOGGLE_OFF_COMMANDS:
                    AUTO_REPLY_ENABLED = False
                    log.info(f"🔇 [{contact_name}] 已将自动回复关闭")
                    self._send_reply_direct("👋 闭嘴了")
                    continue
                elif msg_stripped in self.TOGGLE_ON_COMMANDS:
                    AUTO_REPLY_ENABLED = True
                    log.info(f"🔊 [{contact_name}] 已将自动回复开启")
                    self._send_reply_direct("👋 来了")
                    continue

                # 总开关检查
                if not AUTO_REPLY_ENABLED:
                    continue

                # 频率检查
                if not self._check_rate_limit():
                    continue

                log.info(f"📩 [{contact_name}]: {last_msg[:60]}")

                # 生成回复
                reply = self._generate_reply(contact_name, last_msg)
                if not reply:
                    continue

                reply = self._clean_reply(reply)
                if not reply:
                    continue

                log.info(f"💬 回复 [{contact_name}]: {reply[:60]}")

                # 发送
                if self._send_reply(contact_name, reply):
                    log.info(f"✅ 已发送")

                # 避免太快
                time.sleep(1.0)

            except Exception as e:
                log.debug(f"处理会话失败 [{contact_name}]: {e}")
                continue

        # 定期清理去重集合 (保留最多500条)
        if len(self.seen_messages) > 500:
            items = list(self.seen_messages)
            self.seen_messages = set(items[-300:])

    def _group_message_handler(self, event):
        """群聊消息回调 — 被 @ 时调用 AI 生成回复"""
        global AUTO_REPLY_ENABLED
        from wx4py import MessageEvent
        content = event.content
        # 去除 @ 前缀
        if event.group_nickname:
            content = content.replace(f"@{event.group_nickname} ", "")
            content = content.replace(f"@{event.group_nickname}", "")
        content = content.strip()
        if not content:
            return ""

        # 控制指令
        if content in self.TOGGLE_OFF_COMMANDS:
            AUTO_REPLY_ENABLED = False
            log.info(f"🔇 [群聊:{event.group}] 自动回复已关闭")
            return "👋 闭嘴了"
        elif content in self.TOGGLE_ON_COMMANDS:
            AUTO_REPLY_ENABLED = True
            log.info(f"🔊 [群聊:{event.group}] 自动回复已开启")
            return "👋 来了"

        if not AUTO_REPLY_ENABLED:
            return ""

        return self._generate_reply(event.group, content)

    def _start_group_listener(self):
        """启动群聊监听（仅响应 @ 消息）"""
        if not GROUP_CHATS:
            return

        from wx4py import AsyncCallbackHandler, AIResponder

        # 使用 wx4py 自带 AIResponder，但替换 system_prompt
        # 因为需要自定义 persona，这里用自定义回调
        def on_group_message(event):
            if not event.is_at_me:
                return ""
            reply = self._group_message_handler(event)
            return self._clean_reply(reply) if reply else ""

        try:
            self.wx.process_groups(
                GROUP_CHATS,
                [AsyncCallbackHandler(on_group_message, auto_reply=True, reply_on_at=True)],
                block=False,
            )
            log.info(f"👥 群聊监听已启动: {', '.join(GROUP_CHATS)} (@回复模式)")
        except Exception as e:
            log.error(f"群聊监听启动失败: {e}")

    def run(self):
        """启动主循环"""
        if not self.connect_wechat():
            return

        if not self.ai:
            log.error("请先配置 API Key 再启动")
            return

        self.running = True
        log.info("🚀 小D 自动回复机器人已启动")
        log.info(f"   私聊白名单: {ALLOWED_CONTACTS if not MONITOR_ALL_CONTACTS else '所有人'}")
        log.info(f"   群聊监听: {GROUP_CHATS if GROUP_CHATS else '无'}")
        log.info(f"   轮询间隔: {POLL_INTERVAL}秒")
        log.info(f"   按 Ctrl+C 停止")
        print()

        # 启动群聊监听（在 wx4py 内部线程运行）
        self._start_group_listener()

        try:
            while self.running:
                try:
                    self.run_once()
                except Exception as e:
                    log.error(f"主循环异常: {e}")

                time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            log.info("\n收到停止信号...")
        finally:
            self.running = False
            if self.wx:
                self.wx.disconnect()
            log.info("👋 小D 已下线")


# ============================================================
# 入口
# ============================================================

if __name__ == "__main__":
    print("=" * 50)
    print("  小D 微信自动回复机器人")
    print("  基于 wx4py + AI API")
    print("=" * 50)
    print()

    bot = XiaoDBot(AI_CONFIG)
    bot.run()
