gradio_app.py
from __future__ import annotations

import gradio as gr
import time as ts
from config import settings
from orchestrator.workflow import Orchestrator


def launch_gradio(orchestrator: Orchestrator) -> None:
    def _apply_thresholds(drop: float, rise: float, volume: float) -> None:
        if drop is not None and drop > 0:
            settings.MAX_PERCENT_DROP = drop
        if rise is not None and rise > 0:
            settings.MAX_PERCENT_RISE = rise
        if volume is not None and volume > 0:
            settings.VOLUME_SPIKE_MULTIPLIER = volume

    def _start_watcher(drop, rise, volume):
        _apply_thresholds(drop, rise, volume)
        orchestrator.start()
        return "", "🟢 워치 실행 중", 0

    def _fetch_logs():
        lines = orchestrator.history_lines()
        if not lines:
            return "아직 이벤트가 감지되지 않았습니다.", "🟢 실행 중", 0

        return "\n".join(lines), "🟢 실행 중", len(lines)

    def _stop_watcher() -> tuple[str, str, int]:
        orchestrator.stop()
        lines = orchestrator.history_lines()
        history_text = "\n".join(lines)
        status = "⏹️ 워처가 중지되었습니다."
        return history_text, status, len(lines)

    def _clear_history() -> tuple[str, int]:
        orchestrator.clear_history()
        return "", 0

    def _poll_history(
        current_text: str, last_index: int
    ) -> tuple[str, int]:
        lines = orchestrator.history_lines()
        if last_index >= len(lines):
            return current_text or "", len(lines)

        new_lines = lines[last_index:]
        new_text = "\n".join(new_lines)
        combined = (current_text + "\n" + new_text).strip() if current_text else new_text
        return combined, len(lines)

    def _handle_question(
        question: str, history: list[dict]
    ):
        question = (question or "").strip()
        history = history or []
        if not question:
            yield history, ""
            return

        updated_history = history + [{"role": "user", "content": question}]
        assistant_entry = {"role": "assistant", "content": ""}
        updated_history.append(assistant_entry)
        yield updated_history, ""

        buffer = ""
        for chunk in orchestrator.answer_follow_up_stream(question):
            buffer += chunk
            assistant_entry["content"] = buffer
            yield updated_history, ""

        yield updated_history, ""

    custom_css = """
    .gradio-container {
        max-width: 960px;
        margin: 0 auto;
        padding: 0 24px;
    }
    """

    with gr.Blocks(title="시장 신호 에이전트", css=custom_css) as demo:
        gr.Markdown("## 시장 신호 에이전트")

        with gr.Row():
            drop_input = gr.Number(
                label="가격 하락 트리거 (%)",
                value=settings.MAX_PERCENT_DROP,
                precision=4,
            )
            rise_input = gr.Number(
                label="가격 상승 트리거 (%)",
                value=settings.MAX_PERCENT_RISE,
                precision=4,
            )
            volume_input = gr.Number(
                label="거래량 배수 트리거",
                value=settings.VOLUME_SPIKE_MULTIPLIER,
                precision=2,
            )

        summary_box = gr.Textbox(
            label="이벤트 요약 히스토리",
            placeholder="아직 이벤트가 감지되지 않았습니다.",
            lines=16,
        )
        summary_status = gr.Markdown("워처가 중지된 상태입니다.")
        history_index = gr.State(0)

        with gr.Row():
            start_button = gr.Button("Start")
            stop_button = gr.Button("Stop", variant="stop")
            clear_button = gr.Button("Clear")

        start_button.click(
            fn=_start_watcher,
            inputs=[drop_input, rise_input, volume_input],
            outputs=[summary_box, summary_status, history_index],
            queue=False,
        )

        stop_button.click(
            fn=_stop_watcher,
            inputs=None,
            outputs=[summary_box, summary_status, history_index],
            queue=False,
        )
        clear_button.click(
            fn=_clear_history,
            inputs=None,
            outputs=[summary_box, history_index],
            queue=False,
        )

        log_timer = gr.Timer(2.0)
        log_timer.tick(
            fn=_poll_history,
            inputs=[summary_box, history_index],
            outputs=[summary_box, history_index],
            queue=False,
        )

        gr.Markdown("토큰 소모를 줄이기 위해 최근 5개의 이벤트 히스토리만 참조합니다. 질문은 아래에 입력하세요.")
        chat_history = gr.Chatbot(label="대화 로그", height=300)
        prompt_box = gr.Textbox(label="질문 입력", placeholder="예) 이게 단기 조정인가요?")
        ask_button = gr.Button("질문 보내기")

        ask_button.click(
            fn=_handle_question,
            inputs=[prompt_box, chat_history],
            outputs=[chat_history, prompt_box],
            queue=True,
        )
        prompt_box.submit(
            fn=_handle_question,
            inputs=[prompt_box, chat_history],
            outputs=[chat_history, prompt_box],
            queue=True,
        )

    demo.launch()

workflow.py
from __future__ import annotations

import threading
import time

from datetime import timedelta
from typing import List, Optional, Tuple

from agent.qa_agent import QaAgent
from watcher.agent import MarketWatcherAgent
from watcher.models import Event


class Orchestrator:
    """Watcher 이벤트를 로그로 변환하고 QaAgent와 UI/CLI를 중개한다."""

    def __init__(self, watcher: MarketWatcherAgent, qa_agent: QaAgent):
        self._watcher = watcher
        self._qa_agent = qa_agent
        self._latest_event: Optional[Event] = None
        self._latest_summary: Optional[str] = None
        self._history: List[Tuple[Event, str]] = []
        self._history_lock = threading.Lock()
        self._watch_thread: Optional[threading.Thread] = None
        self._stop_signal: Optional[threading.Event] = None

    def run_once(self) -> Optional[str]:
        """단일 이벤트를 처리해 요약 문자열을 반환한다."""
        event = next(self._watcher.watch())
        summary = self._build_event_summary(event)
        self._latest_event = event
        self._latest_summary = summary
        self._record_history(event, summary)
        return summary

    def start(self) -> None:
        #Event = next(self._watcher.watch())
        if self.is_running():
            return
        self._stop_signal = threading.Event()
        self._watch_thread = threading.Thread(
            target=self._watch_loop, args=(self._stop_signal,), daemon=True
        )
        self._watch_thread.start()
        
        #if self.is_running():
        #    return

        #self._record_history(
        #    Event.fake_system_event(),  # 또는 None 처리
        #    "🟢 Watcher started (이벤트 대기 중)"
        #)

        #self._stop_signal = threading.Event()
        #self._watch_thread = threading.Thread(
        #    target=self._watch_loop,
        #    args=(self._stop_signal,),
        #    daemon=True,
        #)
        #self._watch_thread.start()

    def stop(self) -> None:
        if self._stop_signal:
            self._stop_signal.set()
        if self._watch_thread:
            self._watch_thread.join(timeout=2)
        self._watch_thread = None
        self._stop_signal = None

    def is_running(self) -> bool:
        return self._watch_thread is not None and self._watch_thread.is_alive()

    def _watch_loop(self, stop_signal: threading.Event) -> None:
        last_heartbeat = time.time()

        for event in self._watcher.watch(stop_event=stop_signal):
            summary = self._build_event_summary(event)
            self._record_history(event, summary)

            # heartbeat (예: 10초)
            now = time.time()
            if now - last_heartbeat > 10:
                self._record_history(
                    event,
                    "⏱ Watcher alive (조건 충족 이벤트 대기 중)"
                )
                last_heartbeat = now

            if stop_signal.is_set():
                break

    def _record_history(self, event: Event, summary: str) -> None:
        with self._history_lock:
            self._history.append((event, summary))

    def event_history(self) -> List[Tuple[Event, str]]:
        with self._history_lock:
            return list(self._history)

    def clear_history(self) -> None:
        with self._history_lock:
            self._history.clear()
        self._latest_event = None
        self._latest_summary = None

    def history_lines(self) -> List[str]:
        with self._history_lock:
            return [summary for _, summary in self._history]

    def latest_event(self) -> Optional[Event]:
        return self._latest_event

    def answer_follow_up(self, question: str) -> str:
        chunks = []
        for chunk in self.answer_follow_up_stream(question):
            chunks.append(chunk)
        return "".join(chunks).strip()

    def answer_follow_up_stream(self, question: str):
        """최근 히스토리를 포함해 QaAgent 스트림을 호출한다."""
        enriched_question = self._inject_history(question)
        yield from self._qa_agent.stream_answer(enriched_question)

    def _inject_history(self, question: str) -> str:
        lines = self.history_lines()
        if not lines:
            return question
        history_text = "최근 이벤트 목록:\n" + "\n".join(lines[-5:])
        return f"{history_text}\n\n사용자 질문: {question}"

    def summaries_text(self) -> str:
        return "\n".join(self.history_lines())

    def _build_event_summary(self, event: Event) -> str:
        timestamp = (event.snapshot.timestamp + timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")
        symbol = _format_symbol(event.symbol)
        event_type = event.event_type.value
        change_pct = event.change_metrics.get("price_change_pct")
        volume_mult = event.change_metrics.get("volume_multiple")
        if change_pct is not None:
            direction = "상승" if change_pct > 0 else "하락" if change_pct < 0 else "변동 없음"
            metric_desc = f"직전 대비 {abs(change_pct):.2f}% {direction}했습니다."
        elif volume_mult is not None:
            metric_desc = f"거래량이 직전 대비 {volume_mult:.2f}배 증가했습니다."
        else:
            metric_desc = "조건을 충족한 이벤트입니다."
        return f"[{event_type}] [{timestamp}] [{symbol}] {metric_desc}"


def _format_symbol(symbol: str) -> str:
    symbol = symbol.upper()
    if len(symbol) > 4:
        base = symbol[:-4]
        quote = symbol[-4:]
        return f"{base}/{quote}"
    return symbol

agent.py
from __future__ import annotations

import logging
from typing import Iterable, Iterator, List, Optional
from threading import Event as ThreadEvent

from watcher.clients import build_default_client
from watcher.conditions import DEFAULT_CONDITIONS, Condition
from watcher.models import Event, MarketSnapshot

logger = logging.getLogger(__name__)


class MarketWatcherAgent:
    """거래소 스냅샷을 평가해 트리거 조건을 만족하면 Event를 생성한다."""

    def __init__(
        self,
        symbols: Iterable[str],
        conditions: Iterable[Condition] | None = None,
    ) -> None:
        self._symbols = list(symbols)
        self._client = build_default_client()
        self._cache: dict[str, MarketSnapshot] = {}
        self._conditions = list(conditions) if conditions else list(DEFAULT_CONDITIONS)

    def watch(self, stop_event: Optional[ThreadEvent] = None) -> Iterator[Event]:
        """클라이언트 스트림을 소비하면서 조건을 만족하는 이벤트를 순차적으로 반환한다."""
        for snapshot in self._client.stream_ticker(self._symbols, stop_event=stop_event):
            if stop_event and stop_event.is_set():
                print("watcher polling...")
                break
            previous = self._cache.get(snapshot.symbol)
            self._cache[snapshot.symbol] = snapshot
            if previous is None:
                logger.info(
                    "첫 스냅샷 수신: %s price=%.2f volume=%.2f",
                    snapshot.symbol,
                    snapshot.price,
                    snapshot.volume,
                )
                continue

            change_pct = snapshot.percent_change(previous)
            volume_ratio = snapshot.volume_ratio(previous)
            logger.info(
                "틱 업데이트: %s price=%.2f volume=%.2f Δ%%=%.5f volume×=%.3f",
                snapshot.symbol,
                snapshot.price,
                snapshot.volume,
                change_pct,
                volume_ratio,
            )

            for event in self._evaluate(snapshot, previous):
                logger.info("이벤트 발생: %s (%s)", event.symbol, event.event_type.value)
                yield event

    def _evaluate(
        self, current: MarketSnapshot, previous: MarketSnapshot
    ) -> List[Event]:
        """등록된 모든 조건을 실행해 Event 리스트를 만든다."""
        events: List[Event] = []
        for condition in self._conditions:
            event = condition(current, previous)
            if event:
                events.append(event)
        return events



