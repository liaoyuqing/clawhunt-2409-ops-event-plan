"""对外发送通道（本服务不调用它）。

需求明确「接口只产生复核队列草稿，不对外发送」，因此生成链路里没有任何调用点；
这里保留端口与可审计实现，测试用它断言调用次数为 0，避免以后误接发送逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    channel: str
    subject: str
    body: str


class OutboundChannel(Protocol):
    def send(self, message: OutboundMessage) -> None:
        ...


@dataclass(slots=True)
class RecordingOutboundChannel:
    """只记录不发送的实现：用于审计与测试断言「零发送」。"""

    calls: list[OutboundMessage] = field(default_factory=list)

    def send(self, message: OutboundMessage) -> None:
        self.calls.append(message)
