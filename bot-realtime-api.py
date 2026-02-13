#
# Copyright (c) 2024–2025, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

import asyncio
import os
import sys

from dotenv import load_dotenv
from loguru import logger

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat_window_functions import (
    list_windows,
    remember_window,
    send_text_to_window,
)
from pipecat.frames.frames import StartFrame, StopFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.openai.realtime.llm import (
    InputAudioNoiseReduction,
    InputAudioTranscription,
    OpenAIRealtimeLLMService,
    SemanticTurnDetection,
    SessionProperties,
)
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor


load_dotenv(override=True)

# Load system instruction from file
with open("prompt-realtime-api.txt", "r") as f:
    SYSTEM_INSTRUCTION = f.read()

# Create tools schema — direct functions serve as both handler and schema source
tools = ToolsSchema(
    standard_tools=[
        list_windows,
        remember_window,
        send_text_to_window,
    ]
)


# We store functions so objects (e.g. SileroVADAnalyzer) don't get
# instantiated. The function will be called when the desired transport gets
# selected.
transport_params = {
    "webrtc": lambda: TransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
    ),
}


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info("Starting bot")

    session_properties = SessionProperties(
        input_audio_transcription=InputAudioTranscription(),
        turn_detection=SemanticTurnDetection(),
        input_audio_noise_reduction=InputAudioNoiseReduction(type="near_field"),
        instructions=SYSTEM_INSTRUCTION,
    )

    llm = OpenAIRealtimeLLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        session_properties=session_properties,
        start_audio_paused=False,
        model="gpt-realtime",
    )

    # Register window control functions (direct function pattern)
    llm.register_direct_function(list_windows)
    llm.register_direct_function(remember_window)
    llm.register_direct_function(send_text_to_window)

    context = LLMContext(
        [{"role": "user", "content": "Say hello!"}],
        tools,
    )

    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)

    # Manual RTVI setup — needed for on_client_message event handler
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    pipeline = Pipeline(
        [
            transport.input(),
            user_aggregator,
            rtvi,
            llm,
            transport.output(),
            assistant_aggregator,
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[RTVIObserver(rtvi)],
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await task.queue_frames([user_aggregator.get_context_frame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

    # Handle client-message mute/unmute from TUI
    @transport.event_handler("on_app_message")
    async def on_app_message(_transport, message):  # noqa: ANN001
        try:
            if not isinstance(message, dict):
                return
            if message.get("type") != "client-message":
                return
            data = message.get("data") or {}
            if data.get("t") != "llm-input":
                return
            d = data.get("d") or {}
            if d.get("type") != "mute-unmute":
                return
            mute = bool(d.get("mute"))
            if mute:
                await transport.input().process_frame(StopFrame(), FrameDirection.DOWNSTREAM)
                logger.info("Input muted via client-message")
            else:
                await transport.input().process_frame(StartFrame(), FrameDirection.DOWNSTREAM)
                logger.info("Input unmuted via client-message")
        except Exception:
            logger.exception("Error handling client-message (mute-unmute)")

    # Also support typed client messages surfaced via RTVI
    @rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        try:
            if getattr(message, "type", None) != "mute-unmute":
                return
            mute = bool(getattr(message, "data", {}).get("mute"))
            if mute:
                await transport.input().process_frame(StopFrame(), FrameDirection.DOWNSTREAM)
                logger.info("Input muted via RTVI client-message")
            else:
                await transport.input().process_frame(StartFrame(), FrameDirection.DOWNSTREAM)
                logger.info("Input unmuted via RTVI client-message")
        except Exception:
            logger.exception("Error handling RTVI client-message (mute-unmute)")

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)

    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Main bot entry point compatible with Pipecat Cloud."""
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    # look for '-t' 'local' in sys.argv and run the bot directly
    if any(a == "-t" and b == "local" for a, b in zip(sys.argv, sys.argv[1:])):
        print("Using local transport")

        from macos.local_mac_transport import (
            LocalMacTransport,
            LocalMacTransportParams,
        )
        from pipecat.audio.vad.silero import SileroVADAnalyzer

        params = LocalMacTransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(),
        )
        transport = LocalMacTransport(params=params)
        asyncio.run(run_bot(transport, RunnerArguments()))
        sys.exit(0)

    else:
        from pipecat.runner.run import main

        main()
