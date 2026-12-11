"""兩支 hook 共用的人類訊息過濾規則。"""
import re

REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
NOISE = re.compile(
    r"Another Claude session sent a message|<agent-message|SYSTEM NOTIFICATION|<task-notification|"
    r"Subagent hand-back|cross-session-message|plugin sent a message|session-scoped scheduled|"
    r"^(?:Stop hook feedback|PreToolUse hook|PostToolUse hook|UserPromptSubmit hook|"
    r"<command-name>|<local-command-stdout>)"
)


def human_text(text):
    """移除提醒與首尾空白；非人類訊息回傳空字串。"""
    text = REMINDER.sub("", text).strip()
    return "" if NOISE.search(text) else text
