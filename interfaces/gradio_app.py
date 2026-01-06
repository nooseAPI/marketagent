from __future__ import annotations
import gradio as gr
from config import settings


def launch_gradio(orchestrator):

    def _start_watcher(drop, rise, volume):
        orchestrator.apply_thresholds(drop, rise, volume)
        orchestrator.start()
        return "", "🟢 워처 실행 중", 0

    def _fetch_logs():
        lines = orchestrator.history_lines()
        if not lines:
            return "아직 이벤트가 감지되지 않았습니다.", "🟢 실행 중", 0
        return "\n".join(lines), "🟢 실행 중", len(lines)

    def _stop_watcher():
        orchestrator.stop()
        lines = orchestrator.history_lines()
        return "\n".join(lines), "⏹️ 워처가 중지되었습니다.", len(lines)

    def _clear_history():
        orchestrator.clear_history()
        return "", 0

    def _poll_history(current_text, last_index):
        lines = orchestrator.history_lines()
        if last_index >= len(lines):
            return current_text or "", len(lines)

        new_lines = lines[last_index:]
        combined = (
            (current_text + "\n" + "\n".join(new_lines)).strip()
            if current_text else "\n".join(new_lines)
        )
        return combined, len(lines)

    def _handle_question(question, history):
        question = (question or "").strip()
        history = history or []
        if not question:
            yield history, ""
            return

        updated = history + [{"role": "user", "content": question}]
        assistant = {"role": "assistant", "content": ""}
        updated.append(assistant)
        yield updated, ""

        buffer = ""
        for chunk in orchestrator.answer_follow_up_stream(question):
            buffer += chunk
            assistant["content"] = buffer
            yield updated, ""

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

        summary_box = gr.Textbox(lines=16, label="이벤트 요약 히스토리")
        summary_status = gr.Markdown("워처가 중지된 상태입니다.")
        history_index = gr.State(0)

        with gr.Row():
            start_button = gr.Button("Start")
            stop_button = gr.Button("Stop", variant="stop")
            clear_button = gr.Button("Clear")

        start_button.click(
            _start_watcher,
            inputs=[drop_input, rise_input, volume_input],
            outputs=[summary_box, summary_status, history_index],
        )

        stop_button.click(
            _stop_watcher,
            outputs=[summary_box, summary_status, history_index],
        )

        clear_button.click(
            _clear_history,
            outputs=[summary_box, history_index],
        )

        gr.Timer(2.0).tick(
            _poll_history,
            inputs=[summary_box, history_index],
            outputs=[summary_box, history_index],
        )

        chat = gr.Chatbot(height=300)
        prompt = gr.Textbox(label="질문 입력")
        send = gr.Button("질문 보내기")

        send.click(_handle_question, [prompt, chat], [chat, prompt])
        prompt.submit(_handle_question, [prompt, chat], [chat, prompt])

    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=True,
    )
