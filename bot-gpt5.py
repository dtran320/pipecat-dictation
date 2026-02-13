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
    handle_list_windows,
    handle_remember_window,
    handle_send_text_to_window,
    list_windows_schema,
    remember_window_schema,
    send_text_to_window_schema,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.services.openai_realtime.context import OpenAIRealtimeLLMContext
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.openai_realtime.openai import OpenAIRealtimeLLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import StopFrame, StartFrame, LLMRunFrame
from pipecat.processors.frame_processor import FrameDirection

load_dotenv(override=True)

# Load system instruction from file
with open("prompt-gpt5.txt", "r") as f:
    SYSTEM_INSTRUCTION = f.read()

# SYSTEM_INSTRUCTION = "Be a helpful assistant."

# Create tools schema with window control functions
tools = ToolsSchema(
    standard_tools=[
        list_windows_schema,
        remember_window_schema,
        send_text_to_window_schema,
    ]
)


# We store functions so objects (e.g. SileroVADAnalyzer) don't get
# instantiated. The function will be called when the desired transport gets
# selected.
transport_params = {
    "webrtc": lambda: TransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        vad_analyzer=SileroVADAnalyzer(),
    ),
}


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info("Starting bot")

    # OpenAI Realtime service handles STT, LLM, and TTS in one service
    realtime_llm = OpenAIRealtimeLLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        model="gpt-realtime",
    )

    # Register window control functions
    realtime_llm.register_function("list_windows", handle_list_windows)
    realtime_llm.register_function("remember_window", handle_remember_window)
    realtime_llm.register_function("send_text_to_window", handle_send_text_to_window)

    # Create OpenAI Realtime context
    context = OpenAIRealtimeLLMContext(
        [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": "Say hello!"},
        ],
        tools,
    )
    context_aggregator = realtime_llm.create_context_aggregator(context)

    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    pipeline = Pipeline(
        [
            transport.input(),  # Transport user input
            rtvi,
            context_aggregator.user(),
            realtime_llm,  # Handles STT, LLM, and TTS internally
            transport.output(),
            context_aggregator.assistant(),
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
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

    @rtvi.event_handler("on_client_message")
    async def on_client_message(rtvi, message):
        logger.info(f"!!! Client message: {message}")
        if message.type == "mute-unmute":
            mute = message.data.get("mute", True)
            if mute:
                await transport.input().process_frame(StopFrame(), FrameDirection.DOWNSTREAM)
            else:
                await transport.input().process_frame(StartFrame(), FrameDirection.DOWNSTREAM)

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
